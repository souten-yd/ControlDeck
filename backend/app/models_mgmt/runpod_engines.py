"""RunPod の「エンジン」: vLLM（今）のほかに、Strata・Maya（重みの一部を RAM・SSD に置いて大きなモデルを GPU 1 枚で動かす）を Pod で動かす試作。

利用者の依頼（2026-12-05）「RunPod も、単純に GPU 3 枚とかそういうんじゃなくて、Strata とか Maya とかを使って大きなモデルを動かせるように」。
- 設計と調べた結果・出典・未確認の点は docs/design-runpod-strata-maya.md。**既定は使わない**（設定 engines_enabled）。
- Strata: 公式の Docker イメージ（ghcr.io/niko1221/strata:<版>-cuda13）をそのまま Pod のイメージにする。起動の台本は環境変数
  （FAMILY・MODEL・API_KEY・CONTEXT・PARALLEL）だけで、重みは /data（ネットワークボリュームがあればそこ）へ初回に取得する。
  Pod の鍵は ControlDeck が Pod ごとに作った乱数（vLLM と同じ道）。`--access` は Pod の中では使わず、外へは RunPod の口（*.proxy.runpod.net）だけ。
- Maya: 公式のイメージが無い（docs/DOCKER.md「自前で作る」）。自前のイメージを用意するまで Pod は作らない（理由を目録の行に出す）。
- Serverless: 試作では対応しない（理由は shape_support の 1 行）。
- 通信は新しい宛先を足さない（runpod_lifecycle.create_pod → runpod._request と Pod の中継だけ）。
"""
from __future__ import annotations

import re
from typing import Any

from app.models_mgmt import runpod
from app.models_mgmt.runpod import RunpodError

STRATA_IMAGE = "ghcr.io/niko1221/strata:latest-cuda13"      # 版を固定したいときは 0.2.27-cuda13 のように（公式: latest-<flavor> が最新を追う）
STRATA_PORT = 8080
STRATA_DATA_PATH = "/data"
_SAFE_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
NEEDS_FLAG = "エンジン（Strata・Maya）の行は試作です。設定で「エンジンを使う」にすると使えます（既定は使いません）"


def is_engine(row: dict) -> bool:
    return str(row.get("engine") or "vllm") != "vllm"


def shape_support(row: dict, *, serverless_weight_max: float) -> dict[str, dict]:
    """行ごとの「Pod」「Serverless」の可否と理由（画面の切り替えがそのまま読む。ok が False なら reason は 1 行）。"""
    if not row.get("serve"):
        why = row.get("serve_note") or "この行は自動の準備の対象外です"
        return {"pod": {"ok": False, "reason": why}, "serverless": {"ok": False, "reason": why}}
    engine = str(row.get("engine") or "vllm")
    if engine == "vllm":
        weights = row.get("weights_gb")
        long_cold = weights is None or weights > serverless_weight_max
        return {"pod": {"ok": True, "reason": ""},
                "serverless": {"ok": True, "reason": "重みが大きく、冷えた起動が長い（Pod 向き）" if long_cold else ""}}
    serverless = {"ok": False, "reason": (
        f"{engine.capitalize()} は Serverless 未対応（試作）: Queue の worker は handler 方式で、Load balancing の worker は /ping と PORT を持つ"
        f"自前のイメージが要り、重み（約 {row.get('weights_gb') or '?'} GB）の読み込みが冷えた起動のたびに課金されるため")}
    if engine == "maya":
        return {"pod": {"ok": False, "reason": "Maya は公式のイメージが無く（自前で作る）、このリポジトリは自前のイメージを持ちません。作ったら設定へ"},
                "serverless": serverless}
    if not runpod.settings()["engines_enabled"]:
        return {"pod": {"ok": False, "reason": NEEDS_FLAG}, "serverless": serverless}
    return {"pod": {"ok": True, "reason": ""}, "serverless": serverless}


def launch_spec(row: dict) -> dict[str, Any]:
    """Pod の起動の台本（イメージ・環境変数・ポート・ボリュームの位置・必要な RAM）。鍵は含めない（create_pod が Pod ごとに足す）。"""
    engine = str(row.get("engine") or "vllm")
    if engine != "strata":
        raise RunpodError(shape_support(row, serverless_weight_max=0)["pod"]["reason"] or "この行のエンジンは用意できません")
    if not runpod.settings()["engines_enabled"]:
        raise RunpodError(NEEDS_FLAG)
    family, quant = str(row.get("strata_family") or ""), str(row.get("strata_model") or "")
    if not _SAFE_RE.match(family) or not _SAFE_RE.match(quant):
        raise RunpodError("Strata の系列・量子化の指定が正しくありません")
    env = {"FAMILY": family, "MODEL": quant, "CONTEXT": str(row.get("context") or "32k"), "PARALLEL": "1", "TUNE": "skip"}
    return {"engine": "strata", "image": STRATA_IMAGE, "port": STRATA_PORT, "env": env, "key_env": "API_KEY",
            "volume_path": STRATA_DATA_PATH, "min_ram_gb": int(row.get("ram_gb") or 0) or None, "disk_gb": int(row.get("disk_gb") or 60),
            "ready_wait_s": int(row.get("ready_wait_s") or 1500)}
