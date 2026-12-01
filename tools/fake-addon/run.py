from __future__ import annotations

import os

import uvicorn

from app import app


if __name__ == "__main__":
    # 9130 は本番の MediaForge が使う。./deck.sh e2e は FAKE_ADDON_PORT で別の空きポートへ起こす。
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("FAKE_ADDON_PORT", "9130")), log_level="info")
