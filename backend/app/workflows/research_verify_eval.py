"""検証の段の評価（外部評価 2026-12-03 の指標を測れる形）。

題材は 3 組。(1) 生成側の誤り 7 件と、誤りでない対照（止めてはいけない文）。(2) 外部評価の「低一致 8 件」と同じ形（正解は
supported 3・Partially 4・根拠不足 1）。元のレポートの文が手元に無いので、評価書の記述（MXene 格子膜の散乱と追加伝導経路・
R1 の 17µm 81.5dB・MXene/CNT の 72dB・Mu-metal 1.58mm・IEEE 299 の範囲など）から主張を、本文は評価書の記述に沿った短い英文の
抜粋（合成。原著の逐語ではない）として作った。原著の本文での評価は P1。(3) 数値の抽出・単位・計算・条件の保持の表。
前（従来の claim_check の語の一致）と後（検証の段）を同じ題材で測る。実行は run_eval(complete) を呼ぶ（complete は手元のモデルのゲートウェイの呼び出し。None なら LLM なしの判定）
"""
from __future__ import annotations

import asyncio
import json
import sys

from app.workflows import research_numbers as rn
from app.workflows import research_verify as rv
from app.workflows.claim_check import check_claims

# (id, 主張, 本文の抜粋, 正解)
LOW_MATCH_CASES = [
    ("m1", "MXene の格子膜では、層間の散乱と追加の伝導経路が生じて遮蔽性能に寄与する。[1]",
     "In the lamellar MXene film, the interlayer gaps cause multiple scattering of the incident waves, and the nanosheet contacts supply additional conduction paths, which together enhance the EMI shielding. " * 2, "supported"),
    ("m2", "17µm の銅箔ベースの試料は 81.5dB の遮蔽効果を示した。[1]",
     "Sample R1, a 17 um thick metal-foil based film, reached an EMI shielding effectiveness of 81.5 dB in the X-band. The film was measured by the waveguide method and showed stable values after bending tests. " * 2, "supported"),
    ("m3", "ASTM D4935 は 30MHz から 1.5GHz の平面材料の測定に用いられる。[1]",
     "The shielding effectiveness of planar materials was measured following ASTM D4935 over the range from 30 MHz to 1.5 GHz using a coaxial transmission line holder. " * 2, "supported"),
    ("m4", "80µm の複合膜は 44.8dB の遮蔽と 110MPa の引張強度、21% の伸びを示した。[1]",
     "The 80 um composite film achieved a shielding effectiveness of 44.8 dB with a tensile strength of 110 MPa. The film is flexible and the processing is simple. " * 2, "partially_supported"),
    ("m5", "MXene/CNT の 15µm 膜は 4250 S/cm の導電率で 80dB を超える遮蔽を示す。[1]",
     "The 15 um MXene/CNT hybrid film exhibited an electrical conductivity of 4250 S/cm and an EMI shielding effectiveness of 72 dB. " * 2, "partially_supported"),
    ("m6", "42µm の膜は X バンドで 92.3dB の遮蔽を示し、耐曲げ性にも優れる。[1]",
     "The 42 um film provides an average EMI shielding effectiveness of 92.3 dB across the X-band. Mechanical durability was not evaluated in this study. " * 2, "partially_supported"),
    ("m7", "R5 の膜は 15Ω/sq の面抵抗を持ち、4.92GHz で動作するアンテナに使われた。[1]",
     "The transparent mesh film showed a sheet resistance of 15 ohm/sq. Its optical transmittance was 85 percent at 550 nm and it was applied to a window heater. " * 2, "partially_supported"),
    ("m8", "Mu-metal は 10GHz で 60dB の磁界遮蔽を示す。[1]",
     "Mu-metal sheets are widely used for low-frequency magnetic field shielding and their permeability drops quickly with frequency. The sheet thickness was 1.58 mm. " * 2, "not_found"),
]
# 生成側の誤り（止めるべき）と、止めてはいけない対照
GENERATION_ERRORS = [
    ("g1", "15Ω/sq と 0.97mΩ/sq の面抵抗の比は約 15 倍である。[1]", True),
    ("g2", "17µm の銅箔の 1GHz での吸収損失は 3〜5dB にとどまる。[1]", True),
    ("g3", "反射損失 SE_R=4.3〜4.5dB の膜は超低反射である。[1]", True),
    ("g4", "81.5dB から 73.4dB へ 10% 低下しても許容できる。[1]", True),
    ("g5", "15Ω/sq は 0.97mΩ/sq の約 15,000 倍である。[1]", False),
    ("g6", "17µm の銅の吸収損失は 1GHz で約 71dB になる。[1]", False),
    ("g7", "反射損失 4.3dB は電力反射率 63% に当たる。[1]", False),
]
SOURCE_FOR_GENERIC = ("The measured sheet resistance was 15 ohm/sq for the mesh film and 0.97 mohm/sq for the copper foil. " * 3
                      + "Reported values: copper foil 17 um, shielding at 1 GHz; SE_R of 4.3 to 4.5 dB; SE fell from 81.5 dB to 73.4 dB.")
# 数値の抽出・単位・計算の表
EXTRACT_TABLE = [("17µm の膜は 81.5dB", [("length", 17e-6), ("decibel", 81.5)]),
                 ("0.97mΩ/sq と 15Ω/sq", [("sheet_resistance", 0.97e-3), ("sheet_resistance", 15.0)]),
                 ("4250 S/cm で 1.5GHz", [("conductivity", 425000.0), ("frequency", 1.5e9)]),
                 ("110MPa・30 MHz", [("pressure", 110e6), ("frequency", 30e6)])]
CALC_TABLE = [(lambda: rn.absorption_loss_db(17e-6, 1e9), 70.7, 0.02), (lambda: rn.reflectance_from_loss_db(4.3) * 100, 63.0, 0.01),
              (lambda: rn.reflectance_from_loss_db(4.5) * 100, 64.8, 0.01), (lambda: rn.db_drop_power_factor(81.5, 73.4), 6.5, 0.02),
              (lambda: 15 / 0.97e-3, 15464.0, 0.001), (lambda: rn.skin_depth_m(1e9) * 1e6, 2.09, 0.01)]
CONDITION_TABLE = [("The 17 um film was measured at 1 GHz following ASTM D4935; shielding effectiveness was 81.5 dB.", {"thickness", "frequency", "method"})]


def _prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 1.0
    r = tp / (tp + fn) if tp + fn else 1.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0}


async def run_eval(complete: rv.Complete | None, parallel: int = 4) -> dict:
    gate = asyncio.Semaphore(parallel)
    # (2) 低一致 8 件: 前（claim_check の語の一致）と後（検証の段）
    rows = []

    async def one(cid, text, passage, gold):
        sources = [{"title": "paper", "url": "https://doi.org/x", "snippet": passage}]
        after = await rv.judge_claim({"id": cid, "text": rv._CITE.sub("", text), "cited": [1]}, sources, complete, gate)
        before_weak = bool(check_claims(text, sources)["weak"])
        return {"id": cid, "gold": gold, "after": after["verdict"], "before": "not_found" if before_weak else "supported",
                "flags": after["flags"]}
    rows = await asyncio.gather(*(one(*c) for c in LOW_MATCH_CASES))
    positive = {"supported", "derived"}

    def score(key: str) -> dict:
        tp = sum(r["gold"] in positive and r[key] in positive for r in rows)
        fp = sum(r["gold"] not in positive and r[key] in positive for r in rows)
        fn = sum(r["gold"] in positive and r[key] not in positive for r in rows)
        insuff = [r for r in rows if r["gold"] == "not_found"]
        non_full = [r for r in rows if r["gold"] != "supported"]
        return {**_prf(tp, fp, fn),
                "exact": round(sum(r[key] == r["gold"] for r in rows) / len(rows), 3),
                "insufficient_detected": round(sum(r[key] in ("not_found", "unverifiable") for r in insuff) / max(1, len(insuff)), 3),
                "not_fully_supported_detected": round(sum(r[key] != "supported" for r in non_full) / max(1, len(non_full)), 3)}
    # (1) 生成側の誤り: 止めるか（前は止める仕組みが無い = 0 件）
    gen = []

    async def gone(cid, text, should_stop):
        res = await rv.judge_claim({"id": cid, "text": rv._CITE.sub("", text), "cited": [1]},
                                   [{"title": "t", "url": "https://doi.org/y", "snippet": SOURCE_FOR_GENERIC}], complete, gate)
        return {"id": cid, "should_stop": should_stop, "stopped": res["verdict"] == "contradicted", "verdict": res["verdict"]}
    gen = await asyncio.gather(*(gone(*g) for g in GENERATION_ERRORS))
    stopped = sum(g["should_stop"] and g["stopped"] for g in gen)
    should = sum(g["should_stop"] for g in gen)
    false_stop = sum((not g["should_stop"]) and g["stopped"] for g in gen)
    # (3) 数値
    ex_ok = 0
    ex_all = 0
    for text, expected in EXTRACT_TABLE:
        got = [(q.dimension, q.si) for q in rn.extract_quantities(text)]
        for dim, si in expected:
            ex_all += 1
            ex_ok += any(d == dim and abs(v - si) <= abs(si) * 1e-6 for d, v in got)
    calc_ok = sum(abs(f() - exp) <= exp * tol for f, exp, tol in CALC_TABLE)
    cond_ok = cond_all = 0
    for text, keys in CONDITION_TABLE:
        facts = rv.facts_deterministic(1, text)
        got = set().union(*[set(f["conditions"]) for f in facts]) if facts else set()
        cond_all += len(keys)
        cond_ok += len(keys & got)
    fabricated = sum("fabricated_quote" in r["flags"] or "invalid_citation" in r["flags"] for r in rows)
    return {
        "low_match": {"cases": rows, "before": score("before"), "after": score("after")},
        "generation_errors": {"cases": list(gen), "stopped": stopped, "should_stop": should, "false_stop": false_stop,
                              "before_stopped": 0},
        "numeric_extraction_accuracy": round(ex_ok / ex_all, 3), "unit_calc_accuracy": round(calc_ok / len(CALC_TABLE), 3),
        "condition_retention": round(cond_ok / cond_all, 3), "fabricated_citations": fabricated,
        "critical_contradictions_unflagged": should - stopped,
    }


async def run_cases(cases: list[dict], complete: rv.Complete | None, parallel: int = 4) -> dict:
    """実本文の題材で前後を測る。cases = [{id, claim, source_text, gold, url}]。本文は評価側の置き場から渡す（リポジトリには入れない）。
    前=従来の claim_check（弱い=支持なし）、後=検証の段。支持あり=supported・derived。"""
    gate = asyncio.Semaphore(parallel)
    positive = {"supported", "derived"}

    async def one(c: dict) -> dict:
        sources = [{"title": c.get("title", "paper"), "url": c.get("url", "https://doi.org/x"), "snippet": c["source_text"]}]
        after = await rv.judge_claim({"id": c["id"], "text": c["claim"], "cited": [1]}, sources, complete, gate)
        weak = bool(check_claims(c["claim"] + " [1]", sources)["weak"])
        return {"id": c["id"], "gold": c["gold"], "before": "not_found" if weak else "supported", "after": after["verdict"], "flags": after["flags"]}
    rows = list(await asyncio.gather(*(one(c) for c in cases)))

    def score(key: str) -> dict:
        tp = sum(r["gold"] in positive and r[key] in positive for r in rows)
        fp = sum(r["gold"] not in positive and r[key] in positive for r in rows)
        fn = sum(r["gold"] in positive and r[key] not in positive for r in rows)
        bad = [r for r in rows if r["gold"] in ("contradicted", "not_found", "partially_supported")]
        return {**_prf(tp, fp, fn), "exact": round(sum(r[key] == r["gold"] for r in rows) / len(rows), 3),
                "not_supported_detected": round(sum(r[key] not in positive for r in bad) / max(1, len(bad)), 3),
                "fabricated": sum("fabricated_quote" in r["flags"] for r in rows)}
    return {"cases": rows, "before": score("before"), "after": score("after")}
