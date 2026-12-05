"""機器の診断と画面の写しの置き場。**読む関数はここの `read_device` 1 つ**（API・画面・司令塔（本番の venv から）が同じ関数で読む）。

- 診断: 機器が状態の更新のついでに送る（追加の起床なし）。機器ごとに直近 50 件を `data/companion/diag/<id>.json` に持つ（1 件 8KiB まで・
  知っている項目だけ残す）。話した内容・Wi-Fi のパスワード・鍵は項目に無い。
- 画面の写し: 「画面を撮る」の頼み（`data/companion/diag/<id>.shot` の有無）→ 次に機器が起きたとき縮小した PNG を送る →
  `data/companion/shots/<id>.png`（最新の 1 枚だけ）。秘密の会話の表示中でも写る。写しは持ち主のローカルの ControlDeck の中だけで、
  外へ出す道は無い（取れるのは管理者の Cookie の API だけ）。
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

from app.config import data_dir

KEEP = 50
MAX_REPORT_BYTES = 8 * 1024
MAX_SHOT_BYTES = 200 * 1024
_PNG = b"\x89PNG\r\n\x1a\n"
_lock = threading.Lock()
# 残す項目（入れ子は 1 段まで）。それ以外は捨てる
_KEYS = {"fw", "uptime_s", "reset", "panic", "battery", "wifi", "mem", "screen", "rec", "play", "errors", "ota", "boot_count", "kind", "slots", "ledger", "ui", "status_calls"}


def _root() -> Path:
    return data_dir() / "companion"


def _safe_id(device_id: str) -> str:
    if not device_id.isalnum() or len(device_id) > 40:
        raise HTTPException(status_code=404, detail="機器が見つかりません")
    return device_id


def _file(device_id: str) -> Path:
    return _root() / "diag" / f"{_safe_id(device_id)}.json"


def _request_file(device_id: str) -> Path:
    return _root() / "diag" / f"{_safe_id(device_id)}.shot"


def shot_path(device_id: str) -> Path:
    return _root() / "shots" / f"{_safe_id(device_id)}.png"


def _clip(value, depth=0):
    if isinstance(value, str):
        return value[:160]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, list) and depth < 2:
        return [_clip(v, depth + 1) for v in value[:60]]
    if isinstance(value, dict) and depth < 2:
        return {str(k)[:24]: _clip(v, depth + 1) for k, v in list(value.items())[:24]}
    return None


def sanitize(report: dict) -> dict:
    clean = {k: _clip(v) for k, v in report.items() if k in _KEYS}
    if len(json.dumps(clean, ensure_ascii=False)) > MAX_REPORT_BYTES:
        raise HTTPException(status_code=413, detail="診断が大きすぎます")
    return clean


def _load(device_id: str) -> list[dict]:
    try:
        data = json.loads(_file(device_id).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def record(device_id: str, report: dict) -> dict:
    clean = sanitize(report)
    clean["received_at"] = datetime.now(timezone.utc).isoformat()
    with _lock:
        items = (_load(device_id) + [clean])[-KEEP:]
        path = _file(device_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    return clean


def request_shot(device_id: str) -> None:
    path = _request_file(device_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(int(time.time())), encoding="utf-8")


def shot_requested(device_id: str) -> bool:
    return _request_file(device_id).is_file()


def store_shot(device_id: str, data: bytes) -> dict:
    if not data.startswith(_PNG):
        raise HTTPException(status_code=422, detail="PNG ではありません")
    if len(data) > MAX_SHOT_BYTES:
        raise HTTPException(status_code=413, detail="写しが大きすぎます")
    path = shot_path(device_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    _request_file(device_id).unlink(missing_ok=True)
    return {"size": len(data)}


def read_device(device_id: str, limit: int = 10) -> dict:
    """機器の診断（直近 limit 件・古い順）・最新の要約・画面の写しの有無。API・画面・司令塔が使う唯一の読み口。"""
    reports = _load(device_id)
    latest = reports[-1] if reports else None
    shot = shot_path(device_id)
    errors: list = []
    for r in reversed(reports):
        errors = r.get("errors") or []
        if errors:
            break
    summary = None
    if latest:
        battery = latest.get("battery") or {}
        wifi = latest.get("wifi") or {}
        mem = latest.get("mem") or {}
        summary = {"fw": latest.get("fw"), "uptime_s": latest.get("uptime_s"), "reset": latest.get("reset"),
                   "battery_pct": battery.get("pct"), "battery_mv": battery.get("mv"), "charging": battery.get("charging"),
                   "rssi": wifi.get("rssi"), "wifi_fail": wifi.get("fail"), "heap_free": mem.get("heap"),
                   "psram_free": mem.get("psram"), "last_error": errors[-1] if errors else None,
                   "ota": latest.get("ota"), "received_at": latest.get("received_at")}
    return {"device_id": device_id, "count": len(reports), "summary": summary, "reports": reports[-max(1, min(limit, KEEP)):],
            "screenshot": ({"size": shot.stat().st_size, "at": datetime.fromtimestamp(shot.stat().st_mtime, timezone.utc).isoformat()}
                           if shot.is_file() else None),
            "shot_requested": shot_requested(device_id)}
