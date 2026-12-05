"""RunPod の「使えるもの目録」: 用途ごとに、動かせる公開の重み × 必要な VRAM × 適した GPU（実カタログの価格・在庫）× Pod か Serverless か を 1 表にする。

利用者の依頼（2026-12-04）「どういう判断で Pod やサーバーレスを選んだらいいのか、どういうものが使えるのか。カタログにして Models に追加」。
- 元データは下の ENTRIES（コードの中の表・版つき）。重みの大きさは Hugging Face の公開メタデータ（safetensors の dtype 別パラメータ数）から
  「パラメータ数 × dtype のバイト数」で計算した値で、推測の数字は入れない。分からない欄は None（画面は「未確認」）。
- 必要な VRAM の目安は runpod_lifecycle.estimate_vram_gb と同じ式（重み × 1.2 ＋ 2 GB）。実測ではなく見積り。
- 価格・在庫は実カタログ（runpod_lifecycle.gpu_catalog。GET /v2/catalog/gpus）。鍵が無い・読めないときは価格なしの目録だけ返す。
- 準備は既存の runpod_lifecycle.prepare を通る（区分の許可リスト・1 日の上限・同時 Pod 数・チームの上限。ここでは回避しない）。
- 通信は runpod_lifecycle（runpod._request）だけ。このモジュールは新しい宛先を足さない。
"""
from __future__ import annotations

from typing import Any

from app.models_mgmt import runpod, runpod_lifecycle as life
from app.models_mgmt.runpod import RunpodError

CATALOG_VERSION = "2026-12-05"
MAX_GPUS = 4                          # 自動の準備が組む GPU の枚数の上限（runpod_lifecycle.decide と同じ）
SERVERLESS_WEIGHT_GB_MAX = 40.0       # これを超える重みは Serverless を勧めない（起動のたびに重みを読むので待ちが長い・方針）
POD_HOURS_DEFAULT = 2.0
SERVERLESS_HOURS_DEFAULT = 0.5

SOURCES = {
    "hf_models": "https://huggingface.co/zai-org",
    "runpod_pricing": "https://docs.runpod.io/pods/pricing",
    "runpod_vllm": "https://docs.runpod.io/serverless/vllm/get-started",
}

USES = {"chat": "チャット", "code": "コード生成", "embedding": "埋め込み", "image": "画像生成"}


def _gb(*parts: tuple[float, float]) -> float:
    """重みの大きさ（GB・10^9）。parts は (パラメータ数, 1 パラメータのバイト数)。"""
    return round(sum(n * b for n, b in parts) / 1e9, 1)


def _entry(**kw: Any) -> dict:
    return {"serve": True, "kind": "chat", "serve_note": "", "weights_gb": None, "params_b": None, "active_b": None, "license": "", "notes": "", **kw}


# 重みの大きさは各モデルの safetensors のメタデータ（HF の API・2026-12-05 に閲覧）から計算した。
# F8_E4M3=1 バイト・BF16=2 バイト・F32=4 バイト。
ENTRIES: list[dict] = [
    _entry(id="glm-5.3-flash", use=["chat", "code"], model="zai-org/GLM-5.3-Flash", title="GLM-5.3 Flash（FP8）", family="GLM",
           params_b=321.3, active_b=18, quant="FP8",
           weights_gb=_gb((314_396_639_232, 1), (6_926_096_640, 2), (295_518, 4)), license="MIT",
           source="https://huggingface.co/zai-org/GLM-5.3-Flash",
           notes="320B 総数・18B 有効の MoE。公式は vLLM での配信（vllm serve）を案内。重みが大きいので GPU を複数枚使う（H200・B200 級で 4 枚）"),
    _entry(id="glm-5.3", use=["chat", "code"], model="zai-org/GLM-5.3", title="GLM-5.3（FP8）", family="GLM",
           params_b=753.3, quant="FP8",
           weights_gb=_gb((751_226_191_872, 1), (2_103_729_152, 2), (19_456, 4)), license="glm-5.3（other）",
           source="https://huggingface.co/zai-org/GLM-5.3", serve=False,
           serve_note="重みが 755 GB 級で、自動の準備が組める GPU 4 枚では足りません（8 枚の Pod が要る。手動の作成が必要）",
           notes="フルサイズ。ControlDeck の自動の準備の対象外"),
    _entry(id="glm-5.4", use=["chat", "code"], model="", title="GLM-5.4", family="GLM", quant="", license="",
           source="https://letsdatascience.com/news/zai-launches-glm-54-its-first-loop-transformer-flagship-7b50e4c7", serve=False,
           serve_note="重みが公開されていません（2026-12-05 時点の zai-org の Hugging Face に無い。Z.ai の API／Coding Plan で提供）。RunPod では動かせません",
           notes="公開された時点で行を足します"),
    _entry(id="qwen3.8-27b", use=["chat", "code"], model="Qwen/Qwen3.8-27B-FP8", title="Qwen3.8 27B（FP8）", family="Qwen",
           params_b=27.8, quant="FP8", weights_gb=_gb((24_699_207_680, 1), (3_082_220_272, 2)), license="apache-2.0",
           source="https://huggingface.co/Qwen/Qwen3.8-27B-FP8",
           notes="画像も読める（image-text-to-text）。GPU 1 枚で動く中でもっとも手頃"),
    _entry(id="qwen4-35b-a3b", use=["chat", "code"], model="Qwen/Qwen4-35B-A3B-FP8", title="Qwen4 35B-A3B（FP8）", family="Qwen",
           params_b=56.8, active_b=3, quant="FP8", weights_gb=_gb((53_498_019_840, 1), (3_325_241_968, 2)), license="apache-2.0",
           source="https://huggingface.co/Qwen/Qwen4-35B-A3B-FP8",
           notes="有効 3B の MoE。保存された重みの総数は 56.8B（画像の部品を含む）。2026-12-03 公開で、手元の評価はまだ"),
    _entry(id="qwen3.8-2.4t", use=["chat", "code"], model="Qwen/Qwen3.8-2.4T-A95B-FP8", title="Qwen3.8 2.4T-A95B（FP8）", family="Qwen",
           params_b=2446.2, active_b=95, quant="FP8", weights_gb=_gb((2_396_591_751_168, 1), (49_590_974_336, 2)), license="qwen3.8-max（other）",
           source="https://huggingface.co/Qwen/Qwen3.8-2.4T-A95B-FP8", serve=False,
           serve_note="重みが 2.5 TB 級で、RunPod の単一の Pod に載りません"),
    _entry(id="qwen3-4b-instruct", use=["chat", "code"], model="Qwen/Qwen3-4B-Instruct-2507-FP8", title="Qwen3 4B Instruct 2507（FP8）", family="Qwen",
           params_b=4.4, quant="FP8", weights_gb=_gb((3_633_315_840, 1), (778_108_416, 2)), license="apache-2.0", kind="chat",
           source="https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507-FP8",
           notes="仕組みを安く試すための小さなモデル。16 GB 級の GPU 1 枚で動く（RTX A4000・L4 など）"),
    _entry(id="qwen3-14b-fp8", use=["chat", "code"], model="Qwen/Qwen3-14B-FP8", title="Qwen3 14B（FP8）", family="Qwen",
           params_b=14.8, quant="FP8", weights_gb=_gb((13_212_057_600, 1), (1_556_249_600, 2)), license="apache-2.0", kind="chat",
           source="https://huggingface.co/Qwen/Qwen3-14B-FP8",
           notes="24 GB 級の GPU 1 枚で動く中での上限（RTX 4090 など）"),
    _entry(id="qwen3-embedding-0.6b", use=["embedding"], model="Qwen/Qwen3-Embedding-0.6B", title="Qwen3 Embedding 0.6B（BF16）", family="Qwen",
           params_b=0.6, quant="BF16", weights_gb=_gb((595_776_512, 2)), license="apache-2.0", kind="embedding",
           source="https://huggingface.co/Qwen/Qwen3-Embedding-0.6B",
           notes="埋め込み。vLLM は埋め込みモデルを自動で見分けて /v1/embeddings で答える（vLLM の資料）。実機での確認は「試しに動かす」で行う"),
    _entry(id="qwen3-embedding-8b", use=["embedding"], model="Qwen/Qwen3-Embedding-8B", title="Qwen3 Embedding 8B（BF16）", family="Qwen",
           params_b=7.6, quant="BF16", weights_gb=_gb((7_567_295_488, 2)), license="apache-2.0", kind="embedding",
           source="https://huggingface.co/Qwen/Qwen3-Embedding-8B",
           notes="埋め込みは手元の GPU でも十分動く（Models の Embed）。RunPod は大量の一括処理のときだけ"),
    _entry(id="qwen-image-2.1", use=["image"], model="Qwen/Qwen-Image-2.1", title="Qwen-Image 2.1（BF16）", family="Qwen",
           params_b=7.1, quant="BF16", weights_gb=_gb((7_115_124_736, 2)), license="qwen-research（研究用途）",
           source="https://huggingface.co/Qwen/Qwen-Image-2.1", serve=False,
           serve_note="diffusers のモデルで vLLM（OpenAI 互換）では配信できません。画像は手元の MediaForge を使います（目録のみ）",
           notes="ライセンスは研究用途。商用は別に確認"),
]
_BY_ID = {e["id"]: e for e in ENTRIES}


def vram_need_gb(weights_gb: float | None) -> float | None:
    """必要な VRAM の目安（GB）: 重み × 1.2 ＋ 2（runpod_lifecycle.estimate_vram_gb と同じ式）。重みが分からなければ None。"""
    return round(weights_gb * 1.2 + 2, 1) if weights_gb else None


EVAL_VRAM_MAX_GB = 24.0              # 「試しに動かす」の対象: 必要 VRAM の目安がこれ以下（24 GB 級の GPU 1 枚）


def eval_ok(row: dict) -> bool:
    need = vram_need_gb(row["weights_gb"])
    return bool(row["serve"] and need is not None and need <= EVAL_VRAM_MAX_GB)


def entry(entry_id: str) -> dict:
    row = _BY_ID.get(entry_id)
    if row is None:
        raise RunpodError("目録にその行がありません")
    return row


def guide() -> dict:
    """Pod か Serverless かの選び方（画面の 1 行の説明と、エキスパートの詳細）。数字は RunPod の公式の資料にあるものだけ。"""
    return {
        "one_line": "続けて使う・長い作業は Pod、たまに短く使うだけなら Serverless。使い終わったら ControlDeck が止めます。",
        "rules": [
            {"when": "連続して使う・30 分以上の作業・重みが大きい（40 GB 超）", "choose": "pod",
             "why": "Pod は 1 秒単位の課金で、起動すれば待ちなく答える。使い終わったら止める（止めた Pod のディスクだけ課金・コンテナのディスクは無料）。"},
            {"when": "間欠・短い（数回の質問・数分）で、重みが小さい", "choose": "serverless",
             "why": "worker は最小 0 なので使っていない間の課金はない。ただし冷えた起動は数分かかる（RunPod の資料）。"},
            {"when": "守る資料（機密・未公開・規格など）・区分が分からない", "choose": "none",
             "why": "RunPod へは送らない（public・open・dev の資料だけ）。手元の GPU で処理する。"},
        ],
        "details": [
            "課金: Pod は計算もディスクも 1 秒単位。ネットワークボリュームは時間単位で 1 GB あたり月 0.07 ドル（1 TB 未満）。",
            "起動の待ち: Serverless の新しい endpoint は初期化に数分（RunPod の資料）。Pod はモデルの重みを取得して読み込む時間が要る（大きさ次第。ControlDeck は設定の待ち時間 cold_start_wait_s まで待つ）。",
            "費用の守り: 1 日の上限・同時に動かす Pod の数・チームごとの上限を、準備の前に必ず確かめる。収まらなければ作らない。",
            "止め方: Pod は使われないまま一定の分で止め（チームの設定で決める）、止まったまま 24 時間で削除する。期限を過ぎた Pod も削除する。",
            "GPU の選び方: 必要な VRAM（重み × 1.2 ＋ 2 GB）を満たす中で単価がいちばん安い GPU（在庫が無ければ次）。1 枚で足りなければ最大 4 枚。",
        ],
        "sources": SOURCES,
    }


def _shape_hint(row: dict) -> str:
    """この行の勧める形。重みが大きい行は Pod（方針）。"""
    w = row.get("weights_gb")
    return "pod" if w is None or w > SERVERLESS_WEIGHT_GB_MAX else "serverless"


def _plan_for(row: dict, shape: str, catalogs: dict[str, list[dict]]) -> dict | None:
    """この行・この形でいちばん安い構成（decide の結果を縮める）。カタログが無い・足りない・在庫が無いときは理由つき。"""
    need = vram_need_gb(row["weights_gb"])
    cat = catalogs.get("POD" if shape == "pod" else "SERVERLESS")
    if cat is None:
        return {"ok": False, "reason": "RunPod の価格・在庫を読めていません（鍵が未設定か通信できません）"}
    hours = POD_HOURS_DEFAULT if shape == "pod" else SERVERLESS_HOURS_DEFAULT
    plan = life.decide(model=row["model"], catalog=cat, vram_gb=need, duration_min=hours * 60, shape=shape, max_candidates=8)
    best = plan["candidates"][0] if plan["candidates"] else None
    if best is None:
        return {"ok": False, "reason": plan["reason"], "need_gb": need}
    return {"ok": True, "gpu_id": best["gpu_id"], "gpu": best["name"], "count": best["count"], "vram_gb": best["vram_gb"],
            "rate_per_hr": best["rate_per_hr"], "cloud": best["cloud"], "need_gb": need,
            # 必要 VRAM を満たす GPU の候補（安い順・在庫つき）。画面・チームの設定で選べる（既定は先頭＝最安）
            "options": [{k: c[k] for k in ("gpu_id", "name", "count", "vram_gb", "rate_per_hr", "availability", "cloud")} for c in plan["candidates"]]}


async def _catalogs() -> tuple[dict[str, list[dict]], str]:
    out: dict[str, list[dict]] = {}
    note = ""
    if not runpod.settings()["key_set"]:
        return out, "RunPod の API キーが未設定なので、価格・在庫は出ません（目録の内容だけ）"
    for product in ("POD", "SERVERLESS"):
        try:
            out[product] = await life.gpu_catalog(product=product)
        except RunpodError as exc:
            note = f"価格・在庫を読めませんでした: {exc}"
    return out, note


def _measured() -> dict[str, dict]:
    """試しに動かした履歴（runpod_eval.history＝新しい順）から、行ごとの最新の成功の実測（tok/s・起動秒・GPU）。"""
    out: dict[str, dict] = {}
    for rec in runpod.eval_log():
        eid = rec.get("entry_id")
        if eid and eid not in out and rec.get("ok"):
            out[eid] = {k: rec.get(k) for k in ("tok_s", "startup_s", "infer_s", "dims", "gpu", "at")}
    return out


async def build() -> dict:
    """目録の 1 表（行ごとに Pod・Serverless の構成と時間単価・費用の目安）と、選び方、今日の上限の状況。"""
    catalogs, note = await _catalogs()
    cfg = runpod.settings()
    rows = []
    measured = _measured()
    for row in ENTRIES:
        item = {k: row[k] for k in ("id", "use", "model", "title", "family", "params_b", "active_b", "quant", "weights_gb", "license",
                                      "source", "serve", "kind", "serve_note", "notes")}
        item["vram_need_gb"] = vram_need_gb(row["weights_gb"])
        item["measured"] = measured.get(row["id"])          # 試しに動かした実測（最新の成功）。無ければ None
        item["eval_ok"] = eval_ok(row)
        item["recommended_shape"] = _shape_hint(row) if row["serve"] else ""
        item["plans"] = {}
        if row["serve"]:
            for shape in ("pod", "serverless"):
                plan = _plan_for(row, shape, catalogs)
                if plan and plan.get("ok"):
                    hours = POD_HOURS_DEFAULT if shape == "pod" else SERVERLESS_HOURS_DEFAULT
                    plan["est_usd"] = round(plan["rate_per_hr"] * (hours + (0.25 if shape == "pod" else 0.0)), 2)   # Pod は起動の 15 分を足す（decide と同じ）
                    plan["hours"] = hours
                item["plans"][shape] = plan
        rows.append(item)
    limit = cfg["daily_limit_usd"]
    return {"version": CATALOG_VERSION, "uses": USES, "rows": rows, "guide": guide(), "live_note": note, "live": bool(catalogs),
            "key_set": cfg["key_set"], "daily_limit_usd": limit, "spend_today": round(runpod.spend_today(), 4),
            "remaining_usd": None if limit is None else round(max(0.0, limit - runpod.spend_today()), 2),
            "max_pods": cfg["max_pods"], "idle_stop_min": cfg["idle_stop_min"]}


def _resolve(entry_id: str, shape: str, hours: float | None, gpu_id: str | None) -> tuple[dict, str, float]:
    row = entry(entry_id)
    if not row["serve"]:
        raise RunpodError(row["serve_note"] or "この行は自動の準備の対象外です")
    if shape not in ("pod", "serverless"):
        raise RunpodError("形は pod か serverless です")
    h = float(hours) if hours else (POD_HOURS_DEFAULT if shape == "pod" else SERVERLESS_HOURS_DEFAULT)
    if not 0.05 <= h <= life.MAX_POD_HOURS:
        raise RunpodError(f"見込み時間は 0.05〜{life.MAX_POD_HOURS:g} 時間です")
    return row, shape, h


async def estimate(*, entry_id: str, shape: str, hours: float | None = None, gpu_id: str | None = None) -> dict:
    """「この構成で用意する」の前の見積り（何も作らない）。費用の見込み・今日の残り・1 日の上限・収まるか。"""
    row, shape, h = _resolve(entry_id, shape, hours, gpu_id)
    catalogs, note = await _catalogs()
    cat = catalogs.get("POD" if shape == "pod" else "SERVERLESS")
    if cat is None:
        raise RunpodError(note or "価格・在庫を読めません")
    cfg = runpod.settings()
    limit = cfg["daily_limit_usd"]
    if not limit:
        raise RunpodError(runpod.NEED_LIMIT)
    await life._ensure_spend()  # noqa: SLF001 - 今日の使用額を最新にする（読めなければ断る）
    remaining = max(0.0, limit - runpod.spend_today())
    plan = life.decide(model=row["model"], catalog=cat, vram_gb=vram_need_gb(row["weights_gb"]), duration_min=h * 60,
                       remaining_usd=remaining, shape=shape, gpu_id=gpu_id or None)
    best = plan["candidates"][0] if plan["candidates"] else None
    return {"ok": bool(plan["ok"]), "reason": plan["reason"], "entry_id": entry_id, "model": row["model"], "shape": shape, "hours": h,
            "gpu": best["name"] if best else "", "gpu_id": best["gpu_id"] if best else "", "count": best["count"] if best else 0,
            "rate_per_hr": best["rate_per_hr"] if best else None, "est_usd": plan["est_usd"],
            "remaining_usd": round(remaining, 2), "limit_usd": limit, "spent_usd": round(runpod.spend_today(), 4),
            "need_gb": plan["vram_gb"]}


async def prepare(*, entry_id: str, shape: str, hours: float | None, gpu_id: str | None, data_class: str | None, confirm: bool) -> dict:
    """「この構成で用意する」。confirm=true（見積りを見せて利用者が確かめた）のときだけ作る。守りは runpod_lifecycle.prepare の中。"""
    row, shape, h = _resolve(entry_id, shape, hours, gpu_id)
    if confirm is not True:
        raise RunpodError("見積りを確かめてから用意してください（confirm が要ります）")
    return await life.prepare(model=row["model"], duration_min=h * 60, data_class=data_class, vram_gb=vram_need_gb(row["weights_gb"]),
                              shape=shape, gpu_id=gpu_id or None)
