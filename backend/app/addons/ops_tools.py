"""本番の操作の道具（control_deck.ops_*）。第 1 段: 見る 6・操作 5。

道は 1 本: ここは「どの道具が何をするか」を決めるだけで、実際の処理は既存の関所を呼ぶ
（更新・戻し = maintenance/self_update、診断・秘密の伏せ = diagnostics/report、バックアップ = deck.sh backup）。
新しい更新の道・秘密の伏せの道を作らない（AGENTS.md「道は関所に集める」）。

許可の強制は 3 重（箱の中の AI が自分で外せない）:
1. 箱の中継（maintenance/sandbox_gateway.py）が、capability `ops` を持つ箱にだけ道具を通す。
2. agent_mcp が、`x-control-deck-sandbox`（中継が付ける。箱は付けられない）の箱が `ops` を持ち、
   かつトークンの持ち主が settings.manage を持つときだけ一覧に出し・呼ばせる。AI チームの担い手のトークンは使えない。
3. 操作は unit・版・対象を固定の集合に絞り、shell を使わない（配列の argv）。

根拠: 2026-11-29 利用者「本番更新したらもう動かなくなって手動で何とかしないといけないのが面倒」（v0.223 で更新の確認が壊れ、
Claude が手で v0.224 を入れた）。docs/PLAN-agent-production-tools.md に目録。
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

OPS_STATUS_TOOL = "control_deck.ops_status"
OPS_HEALTH_TOOL = "control_deck.ops_health"
OPS_LOGS_TOOL = "control_deck.ops_logs"
OPS_RESOURCES_TOOL = "control_deck.ops_resources"
OPS_HISTORY_TOOL = "control_deck.ops_history"
OPS_GIT_TOOL = "control_deck.ops_git"
OPS_RESTART_TOOL = "control_deck.ops_restart"
OPS_UPDATE_TOOL = "control_deck.ops_update"
OPS_ROLLBACK_TOOL = "control_deck.ops_rollback"
OPS_BACKUP_CREATE_TOOL = "control_deck.ops_backup_create"
OPS_BACKUP_LIST_TOOL = "control_deck.ops_backup_list"

READ_TOOLS = (OPS_STATUS_TOOL, OPS_HEALTH_TOOL, OPS_LOGS_TOOL, OPS_RESOURCES_TOOL, OPS_HISTORY_TOOL, OPS_GIT_TOOL, OPS_BACKUP_LIST_TOOL)
# 監査に残す（本番の状態を変える）道具
MUTATING_TOOLS = (OPS_RESTART_TOOL, OPS_UPDATE_TOOL, OPS_ROLLBACK_TOOL, OPS_BACKUP_CREATE_TOOL)
OPS_TOOLS = READ_TOOLS + MUTATING_TOOLS

WEB_UNIT = "control-deck-web.service"
NOESIS_UNIT = "qnapnewshub.service"
# 再起動してよい unit（固定）と、Add-on の常駐（cdapp-*）。更新・戻しの一時ジョブ・Project の実行・箱の中継は含めない。
RESTART_UNITS = {WEB_UNIT: "ControlDeck 本体", NOESIS_UNIT: "Noesis"}
_CDAPP = re.compile(r"^cdapp-[A-Za-z0-9_.-]{1,80}\.service$")
_LOG_UNIT = re.compile(r"^(control-deck-|cdapp-|cd-)[\w.@-]{1,100}\.(service|scope)$")
_SECONDS_LIMIT = 24 * 60
LOG_MAX_LINES = 500
LOG_MAX_CHARS = 60_000
BACKUP_KEEP_LIST = 30
_RELEASE = re.compile(r"^ControlDeck_v[0-9]+\.[0-9]+(?:\.[0-9]+)?$")


class OpsError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _run(argv: list[str], *, timeout: int = 30, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """配列の argv だけ（shell を使わない）。失敗は OpsError にして、標準エラーの中身は返さない（URL・鍵が混ざりうる）。"""
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False,
                              stdin=subprocess.DEVNULL, cwd=cwd)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OpsError(502, f"操作を実行できないか、時間切れです: {Path(argv[0]).name}") from exc


def _redact(text: str) -> str:
    from app.diagnostics.report import redact

    return redact(text)


def _repo() -> Path:
    from app.config import REPO_ROOT

    return REPO_ROOT


# ------------------------------------------------------------------ 入力の検査
def _only(arguments: dict[str, Any], allowed: set[str]) -> None:
    extra = set(arguments) - allowed
    if extra:
        raise OpsError(422, f"知らない引数です: {', '.join(sorted(map(str, extra)))}")


def _int(arguments: dict[str, Any], key: str, *, low: int, high: int, default: int) -> int:
    value = arguments.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise OpsError(422, f"{key} は {low}〜{high} の整数です")
    return value


def _bool(arguments: dict[str, Any], key: str, default: bool = False) -> bool:
    value = arguments.get(key, default)
    if not isinstance(value, bool):
        raise OpsError(422, f"{key} は true / false です")
    return value


def _reason(arguments: dict[str, Any]) -> str:
    value = arguments.get("reason")
    if not isinstance(value, str) or not 3 <= len(value.strip()) <= 200:
        raise OpsError(422, "reason（なぜ行うか。3〜200 文字）を渡してください。監査に残ります")
    return _redact(value.strip())


def _unit_arg(arguments: dict[str, Any], allowed: Any) -> str:
    unit = arguments.get("unit")
    if not isinstance(unit, str) or not allowed(unit):
        raise OpsError(403, "許可された unit ではありません")
    return unit


def restart_allowed(unit: str) -> bool:
    return unit in RESTART_UNITS or bool(_CDAPP.fullmatch(unit))


def log_allowed(unit: str) -> bool:
    return unit in RESTART_UNITS or bool(_LOG_UNIT.fullmatch(unit))


# ------------------------------------------------------------------ 見る
def _unit_state(unit: str) -> dict[str, Any]:
    result = _run(["systemctl", "--user", "show", unit, "-p", "LoadState", "-p", "ActiveState", "-p", "SubState",
                   "-p", "NRestarts", "-p", "ActiveEnterTimestamp", "-p", "MainPID"], timeout=10)
    values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    return {"unit": unit, "load": values.get("LoadState", ""), "active": values.get("ActiveState", ""),
            "sub": values.get("SubState", ""), "restarts": int(values.get("NRestarts") or 0),
            "since": values.get("ActiveEnterTimestamp", ""), "pid": int(values.get("MainPID") or 0)}


def _managed_units() -> list[str]:
    result = _run(["systemctl", "--user", "list-units", "--all", "--no-legend", "--plain", "--type=service"], timeout=10)
    found = {WEB_UNIT, NOESIS_UNIT}
    for line in result.stdout.splitlines():
        name = line.split(None, 1)[0] if line.strip() else ""
        if _CDAPP.fullmatch(name) or re.fullmatch(r"control-deck-strata-[\w.-]+\.service|cd-[\w.@-]+\.service", name):
            found.add(name)
    return sorted(found)


def _listening_ports() -> list[dict[str, Any]]:
    result = _run(["ss", "-ltnH"], timeout=10)
    ports: dict[int, str] = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 4 and ":" in parts[3]:
            host, _, port = parts[3].rpartition(":")
            if port.isdigit():
                ports[int(port)] = "loopback" if host.strip("[]") in ("127.0.0.1", "::1") else "all"
    return [{"port": port, "scope": scope} for port, scope in sorted(ports.items())][:80]


def status(arguments: dict[str, Any]) -> dict:
    _only(arguments, set())
    from app.config import get_config
    from app.diagnostics import report as diagnostics_report
    from app.maintenance import self_update

    version = diagnostics_report._version()
    units = [_unit_state(unit) for unit in _managed_units()]
    return {
        "controldeck": {"commit": version.get("commit"), "describe": version.get("describe"), "branch": version.get("branch"),
                        "port": int(get_config().server.port), "update_job": self_update._saved_state().get("phase", "")},
        "units": units,
        "problems": [u["unit"] for u in units if u["load"] == "loaded" and u["active"] not in ("active", "activating")
                     and not (u["active"] == "inactive" and u["sub"] == "dead" and u["unit"].startswith("control-deck-strata-"))],
        "ports": _listening_ports(),
    }


def _http_get(url: str) -> tuple[int, dict | None, str]:
    import httpx

    started = time.monotonic()
    try:
        with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as client:
            reply = client.get(url)
    except httpx.HTTPError as exc:
        return 0, None, f"接続できません ({type(exc).__name__})"
    try:
        body = reply.json()
    except ValueError:
        body = None
    return reply.status_code, body if isinstance(body, dict) else None, f"{(time.monotonic() - started) * 1000:.0f}ms"


def health(arguments: dict[str, Any]) -> dict:
    """宛先は 127.0.0.1 の固定のパスだけ（引数で URL を渡せない）。"""
    _only(arguments, set())
    from app.config import get_config
    from app.news.hub_discovery import LOCAL_URL

    base = f"http://127.0.0.1:{int(get_config().server.port)}"
    checks = {"controldeck_health": f"{base}/api/v1/health", "controldeck_meta": f"{base}/api/v1/meta",
              "controldeck_page": f"{base}/", "noesis_health": f"{LOCAL_URL}/api/v1/health"}
    out: dict[str, Any] = {}
    for name, url in checks.items():
        code, body, note = _http_get(url)
        entry: dict[str, Any] = {"status": code, "note": note}
        if name.endswith("_health") and body is not None:
            entry["ok"] = body.get("ok") is True or body.get("status") == "ok"
            entry["version"] = str(body.get("version") or "")[:40]
        else:
            entry["ok"] = code == 200
        out[name] = entry
    out["ok"] = all(item["ok"] for key, item in out.items() if key != "noesis_health")   # Noesis は無くても本体の健康には数えない
    return out


def logs(arguments: dict[str, Any]) -> dict:
    _only(arguments, {"unit", "minutes", "lines", "contains", "priority"})
    unit = _unit_arg(arguments, log_allowed)
    minutes = _int(arguments, "minutes", low=1, high=_SECONDS_LIMIT, default=30)
    lines = _int(arguments, "lines", low=1, high=LOG_MAX_LINES, default=200)
    contains = arguments.get("contains", "")
    if not isinstance(contains, str) or len(contains) > 100 or "\x00" in contains:
        raise OpsError(422, "contains は 100 文字までの文字列です")
    priority = arguments.get("priority", "")
    if priority not in ("", "err", "warning", "info"):
        raise OpsError(422, "priority は err / warning / info のどれかです")
    argv = ["journalctl", "--user", "-u", unit, "--since", f"-{minutes}min", "-n", str(LOG_MAX_LINES), "--no-pager", "-o", "short-iso"]
    if priority:
        argv += ["-p", priority]
    result = _run(argv, timeout=30)
    rows = result.stdout.splitlines()
    if contains:                      # 固定の文字列で絞る（正規表現にしない）。大小は区別しない
        needle = contains.lower()
        rows = [row for row in rows if needle in row.lower()]
    rows = rows[-lines:]
    text = _redact("\n".join(rows))
    truncated = len(text) > LOG_MAX_CHARS
    return {"unit": unit, "minutes": minutes, "lines": len(rows), "truncated": truncated, "log": text[-LOG_MAX_CHARS:]}


def resources(arguments: dict[str, Any]) -> dict:
    _only(arguments, set())
    from app.config import data_dir
    from app.diagnostics import procstats

    load = os.getloadavg()
    memory: dict[str, float] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            key, _, rest = line.partition(":")
            if key in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
                memory[key] = round(int(rest.split()[0]) / 1024 / 1024, 2)     # GiB
    except (OSError, ValueError):
        pass
    gpu: dict[str, Any] | None = None
    try:
        from app.monitoring.gpu import detect_provider

        sample = detect_provider().sample()
        if sample:
            gpu = {key: sample.get(key) for key in ("name", "utilization_percent", "vram_used_bytes", "vram_total_bytes", "temperature_c")}
    except Exception:  # noqa: BLE001 — GPU が読めなくても他は返す
        gpu = None
    return {"cpus": os.cpu_count(), "load_avg": [round(v, 2) for v in load], "memory_gib": memory,
            "disks": procstats.mount_free(["/", str(data_dir()), str(_repo())]), "gpu": gpu}


def history(arguments: dict[str, Any]) -> dict:
    _only(arguments, {"limit", "check_latest"})
    from app.maintenance import self_update

    limit = _int(arguments, "limit", low=1, high=30, default=10)
    refresh = _bool(arguments, "check_latest")
    current = self_update.status(refresh=refresh)
    names = self_update._release_names() if refresh else {}
    items = []
    for item in self_update.history()[:limit]:
        entry = {k: v for k, v in item.items() if k != "error"}
        entry["error"] = _redact(str(item.get("error") or ""))[:300]
        entry["old_release"] = names.get(str(item.get("old_sha") or ""), "")
        entry["new_release"] = names.get(str(item.get("new_sha") or ""), "")
        items.append(entry)
    return {"current": {k: current.get(k) for k in ("current_sha", "current_release_tag", "release_tag", "remote_sha",
                                                     "update_available", "can_update", "error")},
            "job": {k: v for k, v in (current.get("job") or {}).items() if k in ("phase", "step", "kind", "target_sha", "old_sha", "new_sha", "error")},
            "history": items}


def git_state(arguments: dict[str, Any]) -> dict:
    """本番の checkout の状態（読むだけ。fetch・pull・checkout はしない）。"""
    _only(arguments, set())
    repo = _repo()

    def git(*args: str) -> str:
        return _run(["git", "-C", str(repo), *args], timeout=15).stdout.strip()

    dirty = [line[3:] for line in git("status", "--porcelain", "--untracked-files=no").splitlines()]
    ahead_behind = git("rev-list", "--left-right", "--count", "HEAD...@{upstream}").split()
    return {"branch": git("branch", "--show-current"), "head": git("rev-parse", "HEAD"),
            "subject": _redact(git("log", "-1", "--format=%s"))[:200], "describe": git("describe", "--tags", "--always"),
            "dirty_files": dirty[:30], "dirty_count": len(dirty),
            "ahead": int(ahead_behind[0]) if len(ahead_behind) == 2 and ahead_behind[0].isdigit() else None,
            "behind": int(ahead_behind[1]) if len(ahead_behind) == 2 and ahead_behind[1].isdigit() else None,
            "worktrees": [line.split()[0].rsplit("/", 1)[-1] for line in git("worktree", "list").splitlines() if line.strip()][:30]}


# ------------------------------------------------------------------ バックアップ
def _backup_root() -> Path:
    from app.config import data_dir

    return data_dir().resolve() / "backups" / "ops"


def backup_list(arguments: dict[str, Any]) -> dict:
    _only(arguments, set())
    from app.config import data_dir

    items = []
    for kind, folder, pattern in (("ops", _backup_root(), "*.tar.gz"), ("update", data_dir().resolve() / "updates", "backup-*/*.tar.gz")):
        for path in folder.glob(pattern) if folder.is_dir() else []:
            try:
                stat = path.stat()
            except OSError:
                continue
            items.append({"kind": kind, "name": f"{path.parent.name}/{path.name}", "size_mb": round(stat.st_size / 2**20, 1),
                          "created_at": int(stat.st_mtime)})
    items.sort(key=lambda item: -item["created_at"])
    return {"backups": items[:BACKUP_KEEP_LIST], "total": len(items)}


def backup_create(arguments: dict[str, Any]) -> dict:
    """deck.sh backup（DB・設定・暗号鍵・unit）。中身は返さない・箱へ出さない（名前と大きさだけ）。"""
    _only(arguments, {"reason"})
    _reason(arguments)
    out = _backup_root()
    out.mkdir(parents=True, mode=0o700, exist_ok=True)
    # data/updates/backup-* は「計画どおりの再起動」の印（restarts.py）なので、そこへは作らない
    result = _run(["bash", str(_repo() / "deck.sh"), "backup", str(out)], timeout=600)
    if result.returncode:
        raise OpsError(502, "バックアップに失敗しました。ターミナルで ./deck.sh backup を確かめてください")
    newest = max(out.glob("*.tar.gz"), key=lambda p: p.stat().st_mtime, default=None)
    if newest is None:
        raise OpsError(502, "バックアップの出力が見つかりません")
    return {"created": True, "name": f"{out.name}/{newest.name}", "size_mb": round(newest.stat().st_size / 2**20, 1)}


# ------------------------------------------------------------------ 操作
def restart(arguments: dict[str, Any]) -> dict:
    _only(arguments, {"unit", "reason"})
    unit = _unit_arg(arguments, restart_allowed)
    _reason(arguments)
    from app.maintenance import self_update

    if _unit_state(unit)["load"] != "loaded":
        raise OpsError(404, "その unit はこの機械にありません")
    if unit == WEB_UNIT:
        if self_update._saved_state().get("phase") in ("scheduled", "running"):
            raise OpsError(409, "更新または戻しが進行中です。終わってから再起動してください")
        # 自分自身（この要求を処理中の本体）を止めるので、少し遅らせて独立のジョブから行う
        name = f"control-deck-ops-restart-{int(time.time())}"
        result = _run(["systemd-run", "--user", "--collect", "--unit", name, "--on-active=3s",
                       "systemctl", "--user", "restart", unit], timeout=15)
        if result.returncode:
            raise OpsError(502, "再起動のジョブを開始できません")
        return {"scheduled": True, "unit": unit, "note": "約 3 秒後に再起動します。20〜60 秒後に ops_status・ops_health で確かめてください"}
    result = _run(["systemctl", "--user", "restart", unit], timeout=120)
    if result.returncode:
        raise OpsError(502, "再起動に失敗しました。ops_logs で原因を確かめてください")
    return {"restarted": True, "state": _unit_state(unit)}


def update(arguments: dict[str, Any]) -> dict:
    """最新の正式 Release へ更新（self_update の手順: バックアップ → ff-only → build → 再起動 → 健康確認 → 失敗なら自動で戻す）。"""
    _only(arguments, {"reason", "expected_release", "dry_run"})
    reason = _reason(arguments)
    dry = _bool(arguments, "dry_run")
    expected = arguments.get("expected_release", "")
    if expected and (not isinstance(expected, str) or not _RELEASE.fullmatch(expected)):
        raise OpsError(422, "expected_release は ControlDeck_vX.Y の形です")
    from app.maintenance import self_update

    current = self_update.status(refresh=True)
    if current["error"] or not current["can_update"]:
        raise OpsError(409, current["error"] or "更新できない環境です")
    plan = {"current_release": current["current_release_tag"], "release": current["release_tag"],
            "update_available": current["update_available"], "target_sha": current["remote_sha"]}
    if expected and expected != current["release_tag"]:
        raise OpsError(409, f"最新の Release は {current['release_tag']} です（指定: {expected}）。確かめ直してください")
    if dry or not current["update_available"]:
        return {"started": False, "dry_run": dry, "plan": plan, "reason": reason,
                "note": "最新です" if not current["update_available"] else "dry_run のため始めていません"}
    try:
        started = self_update.start(current["remote_sha"], release_tag=current["release_tag"])
    except self_update.SelfUpdateError as exc:
        raise OpsError(409, str(exc)) from exc
    return {"started": True, "plan": plan, "unit": started["unit"],
            "note": "独立のジョブで更新します。本体は途中で再起動します。1〜3 分後に ops_history で結果を確かめてください（失敗なら自動で元の版へ戻ります）"}


def rollback(arguments: dict[str, Any]) -> dict:
    _only(arguments, {"reason", "target", "dry_run"})
    reason = _reason(arguments)
    dry = _bool(arguments, "dry_run")
    target = arguments.get("target", "previous")
    if not isinstance(target, str) or not (target == "previous" or _RELEASE.fullmatch(target)):
        raise OpsError(422, "target は previous か ControlDeck_vX.Y です")
    from app.maintenance import auto_update, self_update

    try:
        plan = self_update.rollback_target(target)
    except self_update.SelfUpdateError as exc:
        raise OpsError(409, str(exc)) from exc
    warning = ""
    try:
        if auto_update.get_settings().get("enabled"):
            warning = "自動更新が有効です。戻した後、次の確認で再び最新の版へ上がる場合があります。利用者に伝えてください"
    except Exception:  # noqa: BLE001
        warning = ""
    if dry:
        return {"started": False, "dry_run": True, "plan": plan, "reason": reason, "warning": warning}
    try:
        started = self_update.start_rollback(plan["target_sha"], release_tag=plan["release_tag"])
    except self_update.SelfUpdateError as exc:
        raise OpsError(409, str(exc)) from exc
    return {"started": True, "plan": plan, "unit": started["unit"], "warning": warning,
            "note": "バックアップを取ってから戻します。1〜3 分後に ops_history で結果を確かめてください（失敗なら元の版へ戻ります）"}


_HANDLERS = {
    OPS_STATUS_TOOL: status, OPS_HEALTH_TOOL: health, OPS_LOGS_TOOL: logs, OPS_RESOURCES_TOOL: resources,
    OPS_HISTORY_TOOL: history, OPS_GIT_TOOL: git_state, OPS_BACKUP_LIST_TOOL: backup_list,
    OPS_RESTART_TOOL: restart, OPS_UPDATE_TOOL: update, OPS_ROLLBACK_TOOL: rollback, OPS_BACKUP_CREATE_TOOL: backup_create,
}


def run(name: str, arguments: dict[str, Any]) -> dict:
    handler = _HANDLERS.get(name)
    if handler is None:
        raise OpsError(404, "ops toolが見つかりません")
    return handler(arguments)


# ------------------------------------------------------------------ 一覧（道具の契約）
def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict:
    return {"type": "object", "additionalProperties": False, "required": required or [], "properties": properties}


_REASON = {"type": "string", "minLength": 3, "maxLength": 200, "description": "なぜ行うか（監査に残る）"}
_DRY = {"type": "boolean", "description": "true なら計画だけ返し、何も始めない"}


def tool_definitions() -> list[dict[str, Any]]:
    return [
        {"name": OPS_STATUS_TOOL, "description": "本番の全体の状態: ControlDeck の版・管理下の unit（ControlDeck・Noesis・Add-on・ランタイム）の稼働と再起動回数・待ち受けポート・止まっている unit。不調のときの最初の一手。",
         "inputSchema": _schema({})},
        {"name": OPS_HEALTH_TOOL, "description": "内部の健康確認（ControlDeck の health・meta・画面・Noesis の health。宛先は 127.0.0.1 の固定）。",
         "inputSchema": _schema({})},
        {"name": OPS_LOGS_TOOL, "description": "管理下の unit のログ（journal）。期間・行数・文字・重大度で絞る。鍵・トークンは伏せる。守る資料の中身が見えても写さない。",
         "inputSchema": _schema({"unit": {"type": "string", "description": "例: control-deck-web.service / qnapnewshub.service / cdapp-*.service"},
                                 "minutes": {"type": "integer", "minimum": 1, "maximum": _SECONDS_LIMIT, "description": "何分前から（既定 30）"},
                                 "lines": {"type": "integer", "minimum": 1, "maximum": LOG_MAX_LINES, "description": "最大の行数（既定 200）"},
                                 "contains": {"type": "string", "maxLength": 100, "description": "この文字を含む行だけ（大小無視）"},
                                 "priority": {"type": "string", "enum": ["err", "warning", "info"]}}, ["unit"])},
        {"name": OPS_RESOURCES_TOOL, "description": "資源: CPU の負荷・メモリ・ディスクの空き・GPU の VRAM。", "inputSchema": _schema({})},
        {"name": OPS_HISTORY_TOOL, "description": "Release と更新・戻しの履歴（新しい順。自動か手動か・前後の版・成否）と、いまの更新の状態。",
         "inputSchema": _schema({"limit": {"type": "integer", "minimum": 1, "maximum": 30},
                                 "check_latest": {"type": "boolean", "description": "true なら GitHub の最新 Release も確かめる（外へ 1 回出る）"}})},
        {"name": OPS_GIT_TOOL, "description": "本番の checkout の git の状態（読むだけ）: ブランチ・HEAD・未コミットの変更・origin との差・worktree。更新が止まるときの原因（main でない・汚れ）を見る。",
         "inputSchema": _schema({})},
        {"name": OPS_BACKUP_LIST_TOOL, "description": "バックアップの一覧（名前・大きさ・時刻だけ。中身は返さない）。", "inputSchema": _schema({})},
        {"name": OPS_BACKUP_CREATE_TOOL, "description": "バックアップを作る（DB・設定・暗号鍵・unit）。戻せる操作。大きな操作の前に使う。",
         "inputSchema": _schema({"reason": _REASON}, ["reason"])},
        {"name": OPS_RESTART_TOOL, "description": "許可した unit の再起動（ControlDeck 本体・Noesis・Add-on の常駐）。原因が分かってから使う。本体は約 3 秒後に再起動する。",
         "inputSchema": _schema({"unit": {"type": "string"}, "reason": _REASON}, ["unit", "reason"])},
        {"name": OPS_UPDATE_TOOL, "description": "本体を最新の正式 Release へ更新する（バックアップ → 更新 → 健康確認 → 失敗なら自動で元の版へ）。dry_run で入る版を先に確かめる。",
         "inputSchema": _schema({"reason": _REASON, "expected_release": {"type": "string", "description": "ControlDeck_vX.Y。最新がこれでなければ断る"}, "dry_run": _DRY}, ["reason"])},
        {"name": OPS_ROLLBACK_TOOL, "description": "前の版へ戻す（バックアップ → 戻す → 健康確認 → 失敗なら元へ）。DB の移行を含む範囲は断る。dry_run で戻し先を先に確かめる。",
         "inputSchema": _schema({"reason": _REASON, "target": {"type": "string", "description": "previous（既定）か ControlDeck_vX.Y"}, "dry_run": _DRY}, ["reason"])},
    ]


def reachable(host: str, port: int) -> bool:   # 試験・診断用の小さな補助（外へは出ない: 呼ぶのは 127.0.0.1 だけ）
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False
