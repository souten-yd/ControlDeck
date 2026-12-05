"""DeepResearch 段 4「引用」（設定 dr_citation）。

目的: 照合で支持されない主張の引用を別の出典で付け直す・付け直せなければ外して弱める・一部だけ支持は文言を根拠に合わせる・各主張の根拠の箇所を返す。
推測で引用を付けない・数値を直さない。フラグ切（既定）では今までと同じ出力。
評価: 模擬の LLM で、付け直し・外す＋弱める・文言を合わせる（不正な言い直しは採らない）・切のとき同一出力を確かめる。
対象: file:backend/app/workflows/research_citation_stage.py, file:backend/app/workflows/research_verify.py, route:mcp-research
根拠: docs/PLAN-deepresearch-product-level.md 段 4（基準値で C.Acc 平均 0.42 が最も弱かった）。
"""
import asyncio
import json

from app.workflows import research_citation_stage as rcs
from app.workflows import research_verify as rv

A = "The MXene film showed shielding effectiveness of 45 dB at thickness 2.25 um in the X band. " * 3
B = "Unrelated paragraph about copper foil roughness and surface treatment of laminates. " * 3
C = "Graphene film shielding was measured at 30 dB, a modest value compared with MXene. " * 3
SOURCES = [{"title": "a", "url": "u1", "snippet": B}, {"title": "b", "url": "u2", "snippet": A}, {"title": "c", "url": "u3", "snippet": C}]


def run(coro):
    return asyncio.run(coro)


def make_complete(rewrite=None):
    async def complete(messages, *, max_tokens, response_format=None):
        user = messages[-1]["content"]
        if response_format is None:
            if "言い直して" in user:
                return rewrite or ""
            return user   # 英訳など
        ok = "45 dB" in user and "MXene film showed" in user and "copper foil roughness" not in user
        if "Graphene" in user and "30 dB" in user and "グラフェン" in user:
            return json.dumps({"verdict": "partially_supported", "quote": "Graphene film shielding was measured at 30 dB", "missing_conditions": [], "reason": ""})
        return json.dumps({"verdict": "supported" if ok else "not_found", "quote": "The MXene film showed shielding effectiveness of 45 dB" if ok else "",
                           "missing_conditions": [], "reason": ""})
    return complete


REPORT = "MXene 薄膜は厚さ 2.25 um の X バンドで 45 dB の遮蔽効果を示した。[1]"


def test_reattach_to_another_source_and_evidence_position():
    out = run(rv.verify_report(REPORT, SOURCES, complete=make_complete(), citation_stage=True))
    body = out["report"].split("## 検証の結果")[0]
    assert "[2]" in body and "[1]" not in body
    rec = out["citation_stage"]
    assert rec["reattached"] == 1 and rec["llm_calls"] >= 1
    ev = [c for c in out["claims"] if c.get("citation_action") == "reattached"][0]["evidence"]
    assert ev["n"] == 2 and ev["at"] == A.find(ev["quote"]) >= 0


def test_unfindable_claim_keeps_body_and_goes_to_separate_list():
    srcs = [SOURCES[0], {"title": "x", "url": "u9", "snippet": B + " more"}]
    rep = "MXene 薄膜は厚さに対して高い遮蔽効果を示し、X バンドの用途に向く。[1]"
    out = run(rv.verify_report(rep, srcs, complete=make_complete(), citation_stage=True))
    body = out["report"].split("## 検証の結果")[0]
    assert "根拠は確認できていません" not in body and "食い違う可能性" not in body       # 本文へ文言を挿入しない
    assert out["citation_stage"]["unsupported"] == 1 and out["citation_stage"]["reattached"] == 0
    assert [u["text"][:10] for u in out["unsupported_claims"]] == ["MXene 薄膜は厚"]
    assert "### 根拠を確認できなかった主張" in out["report"].split("## 検証の結果")[1]   # 別の一覧（検証の結果）に残る


def test_partial_support_wording_aligned_and_bad_rewrite_rejected():
    rep = "グラフェン膜は 30 dB の遮蔽効果を示し、MXene より大幅に優れる。[3]"
    good = "グラフェン膜は 30 dB の遮蔽効果を示した。[3]"
    out = run(rv.verify_report(rep, SOURCES, complete=make_complete(good), citation_stage=True))
    assert good in out["report"] and out["citation_stage"]["aligned"] == 1
    bad = "グラフェン膜は 99 dB の遮蔽効果を示した。[3]"   # 新しい数値は採らない
    out = run(rv.verify_report(rep, SOURCES, complete=make_complete(bad), citation_stage=True))
    assert "99" not in out["report"] and out["citation_stage"]["aligned"] == 0 and out["citation_stage"]["partial_kept"] == 1


def test_flag_off_is_identical_to_before():
    off = run(rv.verify_report(REPORT, SOURCES, complete=make_complete()))
    default = run(rv.verify_report(REPORT, SOURCES, complete=make_complete(), citation_stage=False))
    assert off["report"] == default["report"] and off["citation_stage"] is None
    assert "根拠は確認できていません" not in off["report"] and off["unsupported_claims"] == [] and not any("evidence" in c for c in off["claims"])
