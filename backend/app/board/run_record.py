"""実行が終わったときの掲示板への記録（段 1 の残り）: 担当範囲の外の編集の監査・環境（env）・費用（cost）。

- 呼び出し元は `commander/team_runner._worker`（実行の終わりに 1 回・ロックの外）。板の仕事に結び付いていない実行は何もしない（swarm の claim の結び付き、
  または担い手が自分で board_claim した仕事のブランチ `task/<uid24>-<token>`）。失敗しても実行の結果には影響させない。
- **env**: どの機械（ホスト名）・どの CLI・モデル・アカウント名（鍵は載せない）・RunPod か・実行の秒・終了コード。
- **cost**: 課金の種類（subscription＝Claude・Codex の定額、openrouter、runpod、zen＝OpenCode の Zen・Go、local）・トークン・
  金額（openrouter・zen は実額。定額は API 換算の目安として `api_equivalent_usd`）・定額の上限の消費（5 時間・週の使用率と、同じアカウントの前回からの増え分）・
  RunPod は今日の使用額（`runpod.spend_today`）。仕事ごとに集計できるよう task_uid を付ける（板の outcome の仕事の流れに並ぶ）。
- 書く前に必ず guard を通す（資料の区分・秘密らしい値・守る資料の指紋）。本文は数と名前だけで自由な文を持たない（範囲外の監査の文だけ例外で、ファイル名だけ）。
- 担当範囲の外の編集は message（scope_violation）で記録する。監査は実行の後なので記録だけ（巻き戻さない）。モード off なら見ない。
"""
from __future__ import annotations

import logging
import socket
from datetime import datetime, timezone

from app.board import guard, outbox, scope_guard, settings, swarm_claim

logger = logging.getLogger("control_deck.board.run_record")

MATERIAL = {"kind": "public_source", "shard": "news"}
_last_quota: dict[str, dict] = {}
FILES_MAX = 12


def billing_of(member: dict) -> str:
    if member.get("runpod"):
        return "runpod"
    cli = str(member.get("cli") or "")
    if cli in ("claude", "codex"):
        return "subscription"
    text = f"{member.get('model') or ''} {member.get('account') or ''}".lower()
    if "openrouter" in text:
        return "openrouter"
    if text.strip().startswith(("opencode-go/", "opencode/")) or " opencode-go/" in text:
        return "zen"
    return "local"


def _quota(member: dict) -> dict:
    """定額の上限の消費（終了時の使用率と、同じアカウントの前回の記録からの増え分）。取れなければ空。"""
    cli, account = str(member.get("cli") or ""), str(member.get("account") or "default")
    try:
        from app.commander import usage

        now = usage.usage_for(cli, account)
    except Exception:  # noqa: BLE001
        return {}
    if not now:
        return {}
    cur = {k: (now.get(k) or {}).get("used_percent") for k in ("five_hour", "seven_day")}
    out = {"five_hour_pct": cur["five_hour"], "seven_day_pct": cur["seven_day"]}
    prev = _last_quota.get(f"{cli}:{account}")
    if prev:
        for k, name in (("five_hour", "five_hour_delta_pct"), ("seven_day", "seven_day_delta_pct")):
            if isinstance(cur[k], (int, float)) and isinstance(prev.get(k), (int, float)) and cur[k] >= prev[k]:
                out[name] = round(cur[k] - prev[k], 1)      # 窓が戻った（下がった）ときは増え分を出さない
    _last_quota[f"{cli}:{account}"] = cur
    return {k: v for k, v in out.items() if v is not None}


def env_body(member: dict, seconds: float, code: object, work: str = "") -> dict:
    body = {"host": socket.gethostname()[:60], "cli": str(member.get("cli") or "")[:20], "model": str(member.get("model") or "")[:80],
            "account": str(member.get("account") or "default")[:40], "billing": billing_of(member), "runpod": bool(member.get("runpod")),
            "seconds": round(float(seconds or 0), 1), "exit": code if isinstance(code, int) else None}
    return {**body, **({"work": work} if work else {})}


def cost_body(member: dict, usage: dict | None, work: str = "") -> dict:
    usage = usage or {}
    billing = billing_of(member)
    amount = round(float(usage.get("cost_usd") or 0), 6)
    body: dict = {"billing": billing, "tokens_in": int(usage.get("input_tokens") or 0), "tokens_out": int(usage.get("output_tokens") or 0)}
    if billing == "subscription":
        body["api_equivalent_usd"] = amount        # 定額なので実際の支払いではない（API の単価で見た目安）
        body["quota"] = _quota(member)
    elif billing in ("openrouter", "zen"):
        body["cost_usd"] = amount
    elif billing == "runpod":
        try:
            from app.models_mgmt import runpod

            body["runpod_spend_today_usd"] = round(runpod.spend_today(), 4)      # 1 日の累計（実行ごとの按分はしない）
        except Exception:  # noqa: BLE001
            pass
    return {**body, **({"work": work} if work else {})}


def _post(kind: str, uid: str, task_uid: str, body: dict, member: dict) -> bool:
    texts = guard.strings(body)
    guard.check_secret(texts)
    guard.check_class(MATERIAL)
    if kind == "message":
        guard.check_content_sync(texts)
    return outbox.enqueue({"uid": uid, "kind": kind, "sens": "public", "schema_v": 1, "author": {"cli": str(member.get("cli") or "nexarch")[:20], "role": "worker"},
                           "body": body, "refs": [], "task_uid": task_uid, "thread": "", "token": None, "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})


def _target(team_id: str, task_id: int, cwd) -> tuple[str, list[str], str, str]:
    """(板の仕事の uid, 担当範囲, まとめの鍵, 結び付きの種類)。結び付かなければ uid は空。"""
    link = swarm_claim.link_of(team_id, task_id)
    if link:
        return link["uid"], list(link.get("paths") or []), f"team:{team_id}", "swarm"
    found = scope_guard.lookup_by_branch(scope_guard.branch_of(cwd))
    return (found["uid"], list(found.get("paths") or []), "", "claim") if found else ("", [], "", "")


def after_run(team_id: str, task_id: int, member: dict, result: dict, cwd, stopped: bool = False) -> dict:
    """実行の終わりの記録。戻り: 書いた物の要約（試験用）。"""
    uid, paths, work, via = _target(team_id, task_id, cwd)
    if not uid:
        return {}
    state = result.get("state")
    usage = dict(state.usage) if state is not None and getattr(state, "usage", None) else {}
    code = result.get("exit")
    failing = bool(result.get("launch_error")) or (isinstance(code, int) and code != 0) or bool(getattr(state, "is_error", False))
    outcome = "stopped" if stopped else ("failed" if failing else "ok")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    base = f"{uid[:30]}-{team_id}-{task_id}-{stamp}"
    done: dict = {"uid": uid, "via": via, "outcome": outcome}
    try:
        _post("env", f"env-{base}", uid, env_body(member, float(result.get("seconds") or 0), code, work), member)
        _post("cost", f"cost-{base}", uid, cost_body(member, usage, work), member)
        done["env_cost"] = True
    except guard.Refused as exc:
        logger.info("環境・費用を板へ書けませんでした: %s", exc)
    if settings.scope_mode() != "off" and paths:
        outside = scope_guard.audit(cwd, paths)
        if outside:
            mode = settings.scope_mode()
            body = {"text": f"担当範囲の外のファイルが変わりました（{'止める設定でしたが実行後の監査で検出' if mode == 'block' else '警告'}）: " + ", ".join(outside[:FILES_MAX]) + (f" ほか {len(outside) - FILES_MAX} 件" if len(outside) > FILES_MAX else ""),
                    "scope_violation": True, "scope": paths[:10], "files": outside[:FILES_MAX], "mode": mode, **({"work": work} if work else {})}
            try:
                _post("message", f"scope-{base}", uid, body, member)
                done["violations"] = outside
            except guard.Refused as exc:
                logger.info("担当範囲の外の編集を板へ書けませんでした: %s", exc)
            logger.warning("担当範囲の外の編集: 仕事 %s %s", uid, outside[:FILES_MAX])
    if via == "swarm":
        swarm_claim.finish_run(team_id, task_id, outcome)
    return done
