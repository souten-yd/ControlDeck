"""時計のランチャーへ配るアプリの目録と、GitHub Release の取り込み。設計は docs/design-companion-stopwatch.md 12 章。

置き場は firmware.py（kind ごと）。ここは「どのアプリを・どの repo から取り込めるか」の表と、取り込みの照合だけ。
取り込みは管理者が画面で押したとき、と、機器が目録を問い合わせたとき（2026-12-07 利用者の指定。refresh_on_query・
アプリごとに REFRESH_SECONDS に 1 回まで・同時に 1 本だけ・版が変わったときだけ取り込む）。時計は GitHub と話さない（LAN の ControlDeck だけ）。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Callable

from fastapi import HTTPException

from app.companion import firmware
from app.web_collector import egress

# 取り込める repo の表（ここに無い repo へは取りに行かない）。launcher は GitHub からは取り込まず（repo なし）、管理者の PUT /firmware?kind=launcher で登録し /device/launcher で配る。
# boards: 機種 → Release の資産の既定の名前（ランチャーから起動して戻れる bin）。manifest の file・boards の file が優先。
# 表に無い機種の bin は取り込まない（例 SplashBox v0.2.0 の splashbox-cores3.bin は単体用でランチャーへ戻れない）。
APPS: dict[str, dict] = {
    "companion": {"name": "ControlDeck コンパニオン", "repo": "souten-yd/ControlDeckWatchCompanion", "device": True,
                  "boards": {"stopwatch": "companion-launcher.bin"}},
    "chaoswatch": {"name": "ChaosWatch", "repo": "souten-yd/ChaosWatch", "device": True,
                   "boards": {"stopwatch": "chaoswatch-launcher.bin", "cores3": "chaoswatch-cores3-launcher.bin"}},
    "splashbox": {"name": "SplashBox", "repo": "souten-yd/SplashBox", "device": True,
                  "boards": {"stopwatch": "splashbox-launcher.bin", "cores3": "splashbox-cores3-launcher.bin"}},
    "chaoshead": {"name": "ChaosHead", "repo": "souten-yd/ChaosHead", "device": True,
                  "sd_last": ["ChaosHead/voice/index.bin", "ChaosHead/voice/catalog.json", "ChaosHead/manifest.json", "ChaosHead/manifest.bin"],
                  "sd_root": "/",      # 素材の置き場の中に ChaosHead/ があり、CoreS3 の SD では /ChaosHead/... に置く古い形
                  "boards": {"stopwatch": "chaoshead-stopwatch-launcher.bin", "cores3": "chaoshead-cores3-launcher.bin"}},
    "launcher": {"name": "ランチャー", "repo": "", "device": False, "boards": {}},
}


def sd_root(app_id: str) -> str:
    """素材（data/）を SD のどこへ置くか。表に sd_root が無ければ /apps/<id>/data。"""
    return str(APPS.get(app_id, {}).get("sd_root") or f"/apps/{app_id}/data")


def sd_last(app_id: str) -> list[str]:
    """SD へ後から（この順で）置くファイルの相対パス。manifest のように「最後に置いて初めて完了」になるもの。既定は空。"""
    return list(APPS.get(app_id, {}).get("sd_last") or [])


BOARD_NAMES = {"stopwatch": "StopWatch", "cores3": "CoreS3"}
ASSET = "firmware.bin"
MANIFEST = "manifest.json"
_NAME = re.compile(r"^[A-Za-z0-9._-]{1,80}\.bin$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
ICON_BYTES = 32 * 32 * 2        # 32×32 の RGB565（リトルエンディアン）
_TAG_VERSION = re.compile(r"(\d{1,3}\.\d{1,3}\.\d{1,3})$")
log = logging.getLogger(__name__)

# 目録の問い合わせで新しい Release を取り込む（試験では conftest が切る）
AUTO_REFRESH = True
REFRESH_SECONDS = 600          # アプリごとに GitHub を見る間隔の下限
WAIT_SECONDS = 3.0             # 機器の問い合わせを待たせる上限（越えたら今の目録を返し、取り込みは裏で続ける）
RETRY_AFTER = 3                # 「更新中」の返事で、機器へ伝える問い合わせ直しの間隔（秒）
UPDATE_MAX_SECONDS = 100.0     # 1 アプリの確認・取り込みがこれを越えたら、機器へは updating=false を返す（機器側は 120 秒で諦める）
ABANDON_SECONDS = 600.0        # 裏の仕事がこれを越えて固まっていたら見捨てる（新しい仕事を許す。古い仕事の報告は無視）
_checked: dict[str, float] = {}
_state_lock = threading.Lock()
_job: dict | None = None       # 動いている裏の仕事 {gen, thread, started, phase, app, version, phase_started}（_state_lock の下だけで触る）
_gen = 0


def fetch(url: str, hosts: tuple[str, ...], limit: int) -> bytes:
    """外への取得の唯一の出口（試験はここを差し替える）。固定ホスト・https・リダイレクトの各段を検査。"""
    return egress.pinned_get_sync(url, hosts=hosts, limit=limit,
                                  headers={"Accept": "application/vnd.github+json, application/octet-stream",
                                           "User-Agent": "ControlDeck-Companion"})


def _get(url: str, hosts: tuple[str, ...], limit: int) -> bytes:
    try:
        return fetch(url, hosts, limit)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"GitHub から取得できませんでした: {type(exc).__name__}") from exc


def catalog(board: str = firmware.BOARD) -> list[dict]:
    """機器へ配る目録（登録済みで device のもの・その機種の bin があるものだけ）。知らない機種には何も配らない。
    各項目に board を入れる: 新しいランチャーは自分の機種と違う項目（board なしは StopWatch 扱い）を捨てる。
    ＝ board を知らない古い ControlDeck が StopWatch 用を CoreS3 へ返しても、CoreS3 は入れない。"""
    if board not in firmware.BOARDS:
        return []
    suffix = "" if board == firmware.BOARD else f"?board={board}"     # StopWatch は今までの URL のまま（古いランチャー）
    out = []
    for app_id, spec in APPS.items():
        meta = firmware.info(app_id, board) if spec["device"] else None
        if meta:
            out.append({"id": app_id, "name": spec["name"], "board": board, "version": meta["version"], "size": meta["size"],
                        "sha256": meta["sha256"], "min_launcher": meta.get("min_launcher", "0.0.0"),
                        "url": f"/api/v1/companion/device/apps/{app_id}/bin{suffix}", "notes": meta.get("notes", ""),
                        **{k: meta[k] for k in ("icon", "color") if meta.get(k)}})
    return out


def listing() -> list[dict]:
    """画面の一覧（未登録も含む）。latest は StopWatch 用（古い画面の互換）、boards は機種ごと（対応しない機種は出さない）。"""
    out = []
    for i, s in APPS.items():
        boards = {b: firmware.info(i, b) for b in firmware.BOARDS if b in s["boards"] or firmware.info(i, b)}
        out.append({"id": i, "name": s["name"], "repo": s["repo"], "importable": bool(s["repo"]), "device": s["device"],
                    "latest": firmware.info(i), "boards": boards})
    return out


def _manifest(assets: dict, repo: str, app_id: str) -> dict | None:
    if MANIFEST not in assets:
        return None
    raw = _get(_asset_url(assets[MANIFEST], repo), egress.GITHUB_DOWNLOAD, 100_000)
    try:
        manifest = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="manifest.json を読めません") from exc
    if not isinstance(manifest, dict) or manifest.get("id") != app_id:
        raise HTTPException(status_code=422, detail="manifest の id が違います（このアプリの Release ではありません）")
    if manifest.get("boards") is not None and not isinstance(manifest["boards"], dict):
        raise HTTPException(status_code=422, detail="manifest の boards が不正です")
    return manifest


def _look(app_id: str, *sources: dict | None) -> dict[str, str]:
    """manifest の icon・color を、形を確かめて返す（ランチャーのホームの絵。docs/app-guide.md 5.1）。
    sources は優先順（機種ごとの段 → 上の段）。形が違う値は捨てて警告だけ（取り込みは止めない）。"""
    out: dict[str, str] = {}
    for key in ("color", "icon"):
        for src in sources:
            if not isinstance(src, dict) or src.get(key) is None:
                continue
            value = src[key]
            ok = False
            if key == "color":
                ok = isinstance(value, str) and bool(_COLOR.match(value))
            elif isinstance(value, str) and len(value) == 2732:
                try:
                    ok = len(base64.b64decode(value, validate=True)) == ICON_BYTES
                except (binascii.Error, ValueError):
                    ok = False
            if ok:
                out[key] = value
                break
            log.warning("時計のアプリの manifest の %s の形が違うので捨てました: %s", key, app_id)
    return out


def _named(entry: dict) -> str:
    named = str(entry.get("file") or entry.get("bin") or "")
    if named and not _NAME.match(named):
        raise HTTPException(status_code=422, detail="manifest の bin の名前が不正です")
    return named


def import_latest(app_id: str) -> dict[str, dict]:
    """最新の Release から、表の機種ごとの bin を取り込む。返すのは 機種 → 登録した版。

    manifest の形は 2 つとも読む:
      古い形 `{"id","version","size","sha256"[,"file"]}` … 上の段は StopWatch 用。
      新しい形 上に加えて `"boards": {"cores3": {"file","sha256","size"}, ...}` … 機種ごと（その機種では上の段より優先）。
    機種ごとに Release の digest と manifest の sha256 の両方（あるもの）と照合し、全部が合ったときだけ全部を登録する。
    既定の名前の資産が無い機種は飛ばす（その機種には配らない）。manifest が名指しした資産が無ければ取り込まない。"""
    spec = APPS.get(app_id)
    if spec is None or not spec["repo"]:
        raise HTTPException(status_code=422, detail="取り込めないアプリです（許可した repo の表にありません）")
    repo = spec["repo"]
    try:
        release = json.loads(_get(f"https://api.github.com/repos/{repo}/releases/latest", egress.GITHUB_API, 2_000_000))
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Release の応答を読めません") from exc
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        raise HTTPException(status_code=422, detail="正式な Release がありません")
    assets = {a.get("name"): a for a in release.get("assets") or [] if isinstance(a, dict)}
    version = ""
    m = _TAG_VERSION.search(str(release.get("tag_name") or ""))
    if m:
        version = m.group(1)
    manifest = _manifest(assets, repo, app_id)
    if manifest and manifest.get("version"):
        version = str(manifest["version"])
    # 配るのはランチャー用の bin。単体用（firmware.bin）は manifest が無い古い Release の StopWatch だけ。
    plans: list[tuple[str, dict, dict[str, str], dict[str, str]]] = []     # (機種, 資産, 出どころ → sha256, ホームの絵と色)
    for board, default in spec["boards"].items():
        names = [default]
        expected: dict[str, str] = {}
        entry = (manifest.get("boards") or {}).get(board) if manifest else None
        named = ""
        if isinstance(entry, dict):
            named = _named(entry)
            if entry.get("sha256"):
                expected["manifest"] = str(entry["sha256"]).lower()
        elif manifest and board == firmware.BOARD:
            named = _named(manifest)
            if manifest.get("sha256"):
                expected["manifest"] = str(manifest["sha256"]).lower()
        elif manifest is None and board == firmware.BOARD:
            names.append(ASSET)
        if named:
            names.insert(0, named)
        asset = next((assets[n] for n in names if n in assets), None)
        if asset is None:
            if named:
                raise HTTPException(status_code=422, detail=f"Release に {named} がありません（manifest が名指ししています）")
            continue
        digest = str(asset.get("digest") or "")
        if digest.startswith("sha256:"):
            expected["Release の digest"] = digest[7:].lower()
        if not expected:
            raise HTTPException(status_code=422, detail=f"照合に使う sha256（digest か manifest）がありません: {asset.get('name')}")
        if any(not _SHA.match(v) for v in expected.values()) or len(set(expected.values())) != 1:
            raise HTTPException(status_code=422, detail=f"Release の sha256 が食い違っています: {asset.get('name')}")
        plans.append((board, asset, expected, _look(app_id, entry if isinstance(entry, dict) else None, manifest)))
    if not plans:
        want = "・".join(spec["boards"].values())
        raise HTTPException(status_code=422, detail=f"Release に {want} がありません")
    notes = str(release.get("name") or release.get("tag_name") or "")
    got: list[tuple[str, bytes]] = []
    for board, asset, expected, look in plans:
        data = _get(_asset_url(asset, repo), egress.GITHUB_DOWNLOAD, firmware.MAX_BYTES)
        if hashlib.sha256(data).hexdigest() != next(iter(expected.values())):
            raise HTTPException(status_code=422, detail=f"sha256 が一致しません（{BOARD_NAMES.get(board, board)}）。登録しません")
        firmware.check(version, data, app_id, board)
        got.append((board, data, look))
    return {board: firmware.publish(version, data, app_id, notes=notes, board=board, look=look) for board, data, look in got}


def _release_version(app_id: str) -> str:
    """最新の正式 Release の版（tag の末尾の x.y.z）。軽い問い合わせだけで、bin は取らない。"""
    release = json.loads(_get(f"https://api.github.com/repos/{APPS[app_id]['repo']}/releases/latest", egress.GITHUB_API, 2_000_000))
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        return ""
    m = _TAG_VERSION.search(str(release.get("tag_name") or ""))
    return m.group(1) if m else ""


def refresh(board: str, audit: Callable[[str, str, dict], None] | None = None,
            progress: Callable[[str, str, str], None] | None = None) -> list[str]:
    """その機種へ配るアプリのうち、間隔の過ぎたものの最新 Release を見て、登録した版と違えば取り込む。返すのは取り込んだ id。
    失敗は記録して飛ばす（目録はそのまま返す）。manifest の版が tag と違う Release は、取り込んでも版が合わないので、
    同じ間隔でしか見直さない。progress(段階, id, 版) は「確認中」「取り込み中」を伝える（機器へ「更新中」を返すため）。"""
    done: list[str] = []
    now = time.monotonic()
    for app_id, spec in APPS.items():
        if not spec["repo"] or board not in spec["boards"]:
            continue
        if now - _checked.get(app_id, -1e9) < REFRESH_SECONDS:
            continue
        _checked[app_id] = now
        try:
            current = firmware.info(app_id, board)
            if progress:
                progress("checking", app_id, "")
            version = _release_version(app_id)
            if not version or (current and current.get("version") == version):
                continue
            if progress:
                progress("importing", app_id, version)
            boards = import_latest(app_id)
            done.append(app_id)
            if audit:
                audit(app_id, "companion.app.auto_import",
                      {"version": version, "boards": {b: m["sha256"] for b, m in boards.items()}, "trigger": board})
        except Exception as exc:     # 外の失敗で目録を止めない
            detail = str(getattr(exc, "detail", "") or type(exc).__name__)[:200]
            log.warning("時計のアプリの自動取り込みに失敗: %s %s", app_id, detail)
            if audit:
                audit(app_id, "companion.app.auto_import_failed", {"reason": detail})
    return done


def update_status() -> dict:
    """目録の返事へ足す「更新中」の知らせ。裏の仕事が動いていて、1 アプリの段階が UPDATE_MAX_SECONDS 以内なら
    {"updating": True, "retry_after": 秒[, "update": {"id", "version"}]}（update は取り込みの段階だけ）、でなければ {"updating": False}。
    状態を読むだけで、仕事は起こさない。"""
    with _state_lock:
        job = _job
        if job is None or not job["thread"].is_alive() or time.monotonic() - job["phase_started"] > UPDATE_MAX_SECONDS:
            return {"updating": False}
        out: dict = {"updating": True, "retry_after": RETRY_AFTER}
        if job["phase"] == "importing":
            out["update"] = {"id": job["app"], "version": job["version"]}
        return out


def refresh_on_query(board: str, audit: Callable[[str, str, dict], None] | None = None) -> dict:
    """機器の目録の問い合わせから呼ぶ。裏の仕事は同時に 1 本だけ。新しく起こしたときだけ WAIT_SECONDS 待つ（済めば新しい目録を返せる）。
    仕事が動いている間の問い合わせは何も起こさず待たず、状態（update_status）だけ返す＝問い合わせ直しが確認の間隔の判定を壊さない。
    固まった仕事（ABANDON_SECONDS 超）は見捨てて新しく起こす（古い仕事の報告は世代が違うので無視）。"""
    global _job, _gen
    if not AUTO_REFRESH or board not in firmware.BOARDS:
        return {"updating": False}
    with _state_lock:
        job = _job
        if job is not None and job["thread"].is_alive() and time.monotonic() - job["started"] <= ABANDON_SECONDS:
            job = None
            started = False
        else:
            _gen += 1
            gen = _gen

            def progress(phase: str, app_id: str, version: str) -> None:
                with _state_lock:
                    if _job is not None and _job["gen"] == gen:
                        _job.update(phase=phase, app=app_id, version=version, phase_started=time.monotonic())

            def run() -> None:
                global _job
                try:
                    refresh(board, audit, progress)
                finally:
                    with _state_lock:
                        if _job is not None and _job["gen"] == gen:
                            _job = None

            now = time.monotonic()
            worker = threading.Thread(target=run, name="companion-app-refresh", daemon=True)
            job = _job = {"gen": gen, "thread": worker, "started": now, "phase": "checking", "app": "", "version": "", "phase_started": now}
            worker.start()   # 鍵の中で起こす（起こす前の隙に別の問い合わせが「止まっている」と見て 2 本目を起こさないように）
            started = True
    if started:
        job["thread"].join(WAIT_SECONDS)
    return update_status()


def _asset_url(asset: dict, repo: str) -> str:
    url = str(asset.get("browser_download_url") or "")
    if not url.startswith(f"https://github.com/{repo}/releases/download/"):
        raise HTTPException(status_code=422, detail="資産の取得先が repo の Release ではありません")
    return url
