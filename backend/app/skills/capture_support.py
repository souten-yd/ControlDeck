"""Papercraft の capture.py（画面写真・動画を撮る台本）が、箱の中で動くかの調べ（段 5）。

capture.py は Python の Playwright・Chrome・ffmpeg（動画は ffmpeg/ffprobe。numpy・Pillow は他の台本）が要る。箱は
ホストの /usr・/etc・/opt を読み取り専用で見せるだけの空のルートなので（maintenance/sandbox.container_argv）、実際の箱と同じ
引数でネットワークの無い箱を 1 回起こし、その中から見えるものを数える。無ければ「この担い手では使えない」と画面に出す。
ブラウザ・playwright・ffmpeg の新しい取得はしない（調べるだけ）。Python の playwright とブラウザは、機能「箱の Python の Playwright」
（features/playwright_browsers.py の box_*）を入れて有効にすると箱の中に見える（PYTHONPATH で渡る。この調べも同じ環境で動かす）。結果は 10 分覚える。
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
from pathlib import Path

TTL_SECONDS = 600
_CACHE: dict = {}
_LOCK = threading.Lock()

_PROBE = r"""
import importlib.util, json, os, shutil
def has(m):
    try: return importlib.util.find_spec(m) is not None
    except Exception: return False
def exe(n):
    p = shutil.which(n)
    return bool(p and os.access(p, os.X_OK))
def own_browser():
    # 機能「箱の Python の Playwright」のブラウザ（playwright が自分で決める置き場）が実在するか。capture.py は channel=chrome が
    # 失敗したときこれで起動する
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            return os.path.exists(p.chromium.executable_path)
    except Exception:
        return False
print(json.dumps({"playwright": has("playwright"), "numpy": has("numpy"), "pillow": has("PIL"),
                  "chrome": exe("google-chrome") or exe("google-chrome-stable") or exe("chromium") or (has("playwright") and own_browser()),
                  "ffmpeg": exe("ffmpeg"), "ffprobe": exe("ffprobe")}))
"""
_NEEDED = {"playwright": "Python の playwright", "chrome": "Chrome", "ffmpeg": "ffmpeg", "ffprobe": "ffprobe"}
_ALTERNATIVE = "箱の Python の Playwright は、設定 → 機能と拡張 → 「箱の Python の Playwright」で導入できます。画面の確認は箱の画面確認係（ui-verify のブラウザ）で行ってください。ブラウザなどの新しい取得はしません。"


def _run_box() -> dict:
    """実際の箱と同じ引数（ネットワークなし）で probe を動かす。"""
    from app.maintenance import sandbox

    with tempfile.TemporaryDirectory(prefix="cd-capture-probe-") as tmp:
        # -I にしない（PYTHONPATH で渡る箱の Python の Playwright を見るため）。作業場所は空の一時フォルダ
        argv = sandbox.container_argv(["python3", "-c", _PROBE], workdir=Path(tmp), writable=[Path(tmp)],
                                      env={"PATH": sandbox.tool_path(), "HOME": tmp, **sandbox._playwright_env()},  # noqa: SLF001
                                      network="none")
        result = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or "箱を起こせませんでした")[-300:])
    return json.loads(result.stdout.strip().splitlines()[-1])


def evaluate(found: dict) -> dict:
    missing = [label for key, label in _NEEDED.items() if not found.get(key)]
    if missing:
        return {"state": "unavailable", "found": found, "missing": missing,
                "message": f"この担い手（箱）では capture.py は使えません（無いもの: {'、'.join(missing)}）。{_ALTERNATIVE}"}
    return {"state": "ready", "found": found, "missing": [],
            "message": "capture.py に要るもの（playwright・Chrome・ffmpeg）が箱の中にあります。"}


def forget() -> None:
    """機能「箱の Python の Playwright」を入れた・消した・切り替えたあとに、覚えた結果を捨てる。"""
    with _LOCK:
        _CACHE.clear()


def probe(*, refresh: bool = False) -> dict:
    with _LOCK:
        cached = _CACHE.get("value")
        if cached and not refresh and time.monotonic() - cached["at"] < TTL_SECONDS:
            return cached["result"]
        try:
            result = {**evaluate(_run_box()), "checked_in": "box"}
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            result = {"state": "unknown", "found": {}, "missing": [], "checked_in": "none",
                      "message": f"箱の中を調べられませんでした（{str(exc)[:120]}）。capture.py が使えるかは未確認です。{_ALTERNATIVE}"}
        _CACHE["value"] = {"at": time.monotonic(), "result": result}
        return result
