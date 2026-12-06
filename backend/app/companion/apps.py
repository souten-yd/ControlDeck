"""時計のランチャーへ配るアプリの目録と、GitHub Release の取り込み。設計は docs/design-companion-stopwatch.md 12 章。

置き場は firmware.py（kind ごと）。ここは「どのアプリを・どの repo から取り込めるか」の表と、取り込みの照合だけ。
取り込みは管理者が画面で押したときだけ（自動で外へ取りに行かない）。時計は GitHub と話さない（LAN の ControlDeck だけ）。
"""
from __future__ import annotations

import hashlib
import json
import re

from fastapi import HTTPException

from app.companion import firmware
from app.web_collector import egress

# 取り込める repo の表（ここに無い repo へは取りに行かない）。launcher は記録のみ（repo なし）。
APPS: dict[str, dict] = {
    "companion": {"name": "ControlDeck コンパニオン", "repo": "souten-yd/ControlDeckWatchCompanion", "device": True},
    "chaoswatch": {"name": "ChaosWatch", "repo": "souten-yd/ChaosWatch", "device": True},
    "splashbox": {"name": "SplashBox", "repo": "souten-yd/SplashBox", "device": True},
    "launcher": {"name": "ランチャー", "repo": "", "device": False},
}
ASSET = "firmware.bin"
MANIFEST = "manifest.json"
_NAME = re.compile(r"^[A-Za-z0-9._-]{1,80}\.bin$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_TAG_VERSION = re.compile(r"(\d{1,3}\.\d{1,3}\.\d{1,3})$")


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


def catalog() -> list[dict]:
    """機器へ配る目録（登録済みで device のものだけ）。"""
    out = []
    for app_id, spec in APPS.items():
        meta = firmware.info(app_id) if spec["device"] else None
        if meta:
            out.append({"id": app_id, "name": spec["name"], "version": meta["version"], "size": meta["size"],
                        "sha256": meta["sha256"], "min_launcher": meta.get("min_launcher", "0.0.0"), "url": f"/api/v1/companion/device/apps/{app_id}/bin", "notes": meta.get("notes", "")})
    return out


def listing() -> list[dict]:
    """画面の一覧（未登録も含む）。"""
    return [{"id": i, "name": s["name"], "repo": s["repo"], "importable": bool(s["repo"]), "device": s["device"],
             "latest": firmware.info(i)} for i, s in APPS.items()]


def import_latest(app_id: str) -> dict:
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
    expected: dict[str, str] = {}      # 出どころ → sha256（全部一致しなければ登録しない）
    version = ""
    m = _TAG_VERSION.search(str(release.get("tag_name") or ""))
    if m:
        version = m.group(1)
    # 配るのはランチャー用の bin（<id>-launcher.bin）。単体用（firmware.bin）は manifest が無い古い Release だけ。
    names = [f"{app_id}-launcher.bin"]
    if MANIFEST in assets:
        raw = _get(_asset_url(assets[MANIFEST], repo), egress.GITHUB_DOWNLOAD, 100_000)
        try:
            manifest = json.loads(raw)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="manifest.json を読めません") from exc
        if not isinstance(manifest, dict) or manifest.get("id") != app_id:
            raise HTTPException(status_code=422, detail="manifest の id が違います（このアプリの Release ではありません）")
        named = str(manifest.get("file") or manifest.get("bin") or "")
        if named:
            if not _NAME.match(named):
                raise HTTPException(status_code=422, detail="manifest の bin の名前が不正です")
            names.insert(0, named)
        if manifest.get("sha256"):
            expected["manifest"] = str(manifest["sha256"]).lower()
        if manifest.get("version"):
            version = str(manifest["version"])
    else:
        names.append(ASSET)
    asset = next((assets[n] for n in names if n in assets), None)
    if asset is None:
        raise HTTPException(status_code=422, detail=f"Release に {names[0]} がありません")
    digest = str(asset.get("digest") or "")
    if digest.startswith("sha256:"):
        expected["Release の digest"] = digest[7:].lower()
    if not expected:
        raise HTTPException(status_code=422, detail="照合に使う sha256（digest か manifest）がありません")
    if any(not _SHA.match(v) for v in expected.values()) or len(set(expected.values())) != 1:
        raise HTTPException(status_code=422, detail="Release の sha256 が食い違っています")
    data = _get(_asset_url(asset, repo), egress.GITHUB_DOWNLOAD, firmware.MAX_BYTES)
    actual = hashlib.sha256(data).hexdigest()
    if actual != next(iter(expected.values())):
        raise HTTPException(status_code=422, detail="sha256 が一致しません。登録しません")
    return firmware.publish(version, data, app_id, notes=str(release.get("name") or release.get("tag_name") or ""))


def _asset_url(asset: dict, repo: str) -> str:
    url = str(asset.get("browser_download_url") or "")
    if not url.startswith(f"https://github.com/{repo}/releases/download/"):
        raise HTTPException(status_code=422, detail="資産の取得先が repo の Release ではありません")
    return url
