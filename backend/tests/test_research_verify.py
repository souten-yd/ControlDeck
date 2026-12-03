"""DeepResearch の検証の段（数値・物理式の決定論の検査、主張の判定、予算の予約、品質の関門）。

目的: 外部評価（2026-12-03）で見つかった生成側の数値の誤り（比の 1000 倍・反射損失と反射率の混同・銅箔の吸収損失の過小評価・
dB の割合）を止めること、正しい言い換えを落とさないこと、架空の引用を通さないこと、検索の予算を段ごとに予約すること。
評価: 誤りは contradicted で関門が「要確認」を返し、正しい主張（式で導ける・原文に明記）は止めない。
対象: file:backend/app/workflows/research_verify.py, file:backend/app/workflows/research_numbers.py, route:mcp-research
根拠: 2026-12-03 利用者の DeepResearch 外部評価（EMI 遮蔽材料・411 主張。15Ω/sq 対 0.97mΩ/sq を約 15 倍・17µm 銅箔 1GHz を 3〜5dB と誤記）。
"""
import asyncio
import json

from app.workflows import research_numbers as rn
from app.workflows import research_verify as rv


def run(coro):
    return asyncio.run(coro)


def test_numeric_checks_catch_the_evaluated_errors():
    assert rn.check_ratio_claims("15Ω/sq と 0.97mΩ/sq の比は約 15 倍")[0].computed["recomputed"] > 15000
    assert rn.check_ratio_claims("15Ω/sq は 0.97mΩ/sq の約 15,000 倍") == []
    assert abs(rn.absorption_loss_db(17e-6, 1e9) - 70.7) < 1
    assert rn.check_absorption_underestimate("17µm の銅箔の吸収損失は 1GHz で 3dB")
    assert abs(rn.reflectance_from_loss_db(4.3) - 0.63) < 0.01
    assert rn.check_reflection_confusion("反射損失 SE_R=4.3dB で超低反射")
    assert abs(rn.db_drop_power_factor(81.5, 73.4) - 6.46) < 0.05
    conflicts = rn.find_inconsistencies(["15Ω/sq と 0.97mΩ/sq の比は約 15 倍", "15Ω/sq は 0.97mΩ/sq の約 15,000 倍"])
    assert conflicts and conflicts[0]["values"] == [15.0, 15000.0]


def test_budget_is_reserved_per_stage_and_collection_cannot_spend_verification():
    assert rv.allocate_budget(24) == {"overview": 5, "quantitative": 7, "origin": 4, "gap_fill": 5, "contradiction": 3}
    assert sum(rv.allocate_budget(17).values()) == 17
    ledger = rv.BudgetLedger(24)
    taken = sum(ledger.take("overview") for _ in range(40))
    assert taken == 16 and ledger.left("gap_fill") == 5 and ledger.left("contradiction") == 3
    assert rv.BudgetLedger(6).left("gap_fill") == 0  # 小さい上限では検証へ予約しない（従来どおり）


def test_judge_derived_contradicted_and_paraphrase_supported():
    source = [{"title": "p", "url": "https://doi.org/z", "snippet": "The film shows multiple scattering between layers and additional conduction paths. " * 4}]

    async def complete(messages, *, max_tokens, response_format=None):
        return json.dumps({"verdict": "supported", "quote": "additional conduction paths", "missing_conditions": [], "reason": "明記"})
    gate = asyncio.Semaphore(1)
    ok = run(rv.judge_claim({"id": "c1", "text": "層間の散乱と追加の伝導経路が生じる", "cited": [1]}, source, complete, gate))
    assert ok["verdict"] == "supported" and ok["facets"]["source_tier"] == "paper"
    derived = run(rv.judge_claim({"id": "c2", "text": "17µm の銅の吸収損失は 1GHz で約 71dB", "cited": [1]}, source, complete, gate))
    assert derived["verdict"] == "derived" and derived["derivation"]["value"] > 70
    bad = run(rv.judge_claim({"id": "c3", "text": "17µm の銅の吸収損失は 1GHz で 4dB", "cited": [1]}, source, complete, gate))
    assert bad["verdict"] == "contradicted" and bad["facets"]["technical_accuracy"] == "error"


def test_fabricated_quote_and_invalid_citation_are_flagged():
    source = [{"title": "p", "url": "https://x.example/a", "snippet": "The measured shielding effectiveness was 72 dB for the film. " * 4}]

    async def complete(messages, *, max_tokens, response_format=None):
        return json.dumps({"verdict": "supported", "quote": "this sentence does not exist in the source text", "missing_conditions": [], "reason": ""})
    gate = asyncio.Semaphore(1)
    res = run(rv.judge_claim({"id": "c1", "text": "膜の遮蔽効果は 72 dB だった", "cited": [1]}, source, complete, gate))
    assert "fabricated_quote" in res["flags"] and res["verdict"] != "supported"
    res = run(rv.judge_claim({"id": "c2", "text": "遮蔽効果は 72 dB だった", "cited": [9]}, source, complete, gate))
    assert "invalid_citation" in res["flags"]
    assert rv.quality_gate([res], [], [])["status"] == "needs_review"


def test_numeric_guard_downgrades_supported_with_wrong_number():
    source = [{"title": "p", "url": "https://doi.org/q", "snippet": "The MXene/CNT film exhibited an EMI shielding effectiveness of 72 dB. " * 4}]

    async def complete(messages, *, max_tokens, response_format=None):
        return json.dumps({"verdict": "supported", "quote": "EMI shielding effectiveness of 72 dB", "missing_conditions": [], "reason": ""})
    res = run(rv.judge_claim({"id": "c1", "text": "MXene/CNT 膜は 80 dB の遮蔽効果を示す", "cited": [1]}, source, complete, asyncio.Semaphore(1)))
    assert res["verdict"] == "partially_supported"


def test_verify_report_blocks_unfixable_error_and_passes_clean_report():
    sources = [{"title": "p", "url": "https://doi.org/z", "snippet": "Copper foil of 17 um. Sheet resistance 15 ohm/sq versus 0.97 mohm/sq. " * 6}]

    async def complete(messages, *, max_tokens, response_format=None):
        if response_format:
            return json.dumps({"verdict": "not_found", "quote": "", "missing_conditions": [], "reason": ""})
        return messages[-1]["content"].split("レポート:\n")[-1]  # 直せない校正者（そのまま返す）
    bad = "15Ω/sq と 0.97mΩ/sq の面抵抗の比は約 15 倍である。[1]\n\n17µm の銅箔の吸収損失は 1GHz で約 71dB になる。[1]"
    out = run(rv.verify_report(bad, sources, complete=complete))
    assert out["counts"]["derived"] == 1
    assert "約 15 倍" not in out["report"].split("## 検証の結果")[0]  # 直せなかった誤りは削る
    clean = "17µm の銅の吸収損失は 1GHz で約 71dB になる。[1]"
    out = run(rv.verify_report(clean, sources, complete=complete))
    assert out["gate"]["status"] == "passed" and "（計算:" in out["report"]


def test_followup_search_uses_reserved_budget_only():
    sources = [{"title": "p", "url": "https://doi.org/z", "snippet": "unrelated text about something else entirely. " * 6}]
    queries: list[str] = []

    async def search(q):
        queries.append(q)
        return [{"title": "n", "url": f"https://doi.org/new{len(queries)}", "snippet": "The film reached a shielding effectiveness of 44.8 dB. " * 6}]

    async def complete(messages, *, max_tokens, response_format=None):
        return json.dumps({"verdict": "supported" if "44.8" in messages[-1]["content"] and "新" not in messages[0]["content"] else "not_found",
                           "quote": "", "missing_conditions": [], "reason": ""})
    ledger = rv.BudgetLedger(24)
    report = "複合膜は 44.8 dB の遮蔽を示した。[1]\n\n別の膜は 31.2 dB の遮蔽を示した。[1]\n\n三つ目は 55.5 dB の遮蔽を示した。[1]\n\n" + "四つ目は 12.3 dB の遮蔽を示した。[1]\n\n" * 3 + "五つ目は 22.2 dB。[1]\n\n六つ目は 33.3 dB の遮蔽。[1]\n\n七つ目は 66.6 dB の遮蔽。[1]"
    out = run(rv.verify_report(report, sources, complete=complete, ledger=ledger, search=search))
    assert ledger.used["gap_fill"] <= 5 and ledger.used["contradiction"] <= 3 and sum(ledger.used[s] for s in rv.COLLECT_STAGES) == 0
    assert out["new_sources"] and len(out["sources"]) > 1


def test_verdicts_are_written_in_the_saved_research_shape(monkeypatch):
    """#891 の形（label は小文字 7 値・scores は 4 軸の 0〜1・by）で research.set_verdicts へ渡す。"""
    import sys
    import types

    calls = {}
    fake = types.ModuleType("app.knowledge.research")
    fake.get = lambda ref: {"claims": [{"text": "17µm の銅の吸収損失は 1GHz で 4dB である。"}, {"text": "層の間で波が散乱する。"}, {"text": "無関係"}]}
    from app.knowledge import research as real

    fake.claim_id = real.claim_id
    fake.set_verdicts = lambda ref, v: calls.update(ref=ref, v=v) or {"ref": ref, "counts": {}}
    monkeypatch.setitem(sys.modules, "app.knowledge.research", fake)
    import app.knowledge as knowledge
    monkeypatch.setattr(knowledge, "research", fake, raising=False)
    claims = [{"id": "c1", "text": "17µm の銅の吸収損失は 1GHz で 4dB である", "verdict": "contradicted", "reasons": ["約 71dB"],
               "facets": {"support": 0.0, "source_reliability": 0.9, "technical_accuracy": "error", "applicability": "ok"}},
              {"id": "c2", "text": "層の間で波が散乱する", "verdict": "supported", "reasons": [],
               "facets": {"support": 1.0, "source_reliability": 0.9, "technical_accuracy": "unchecked", "applicability": "conditions_missing"}}]
    out = rv.write_verdicts("research:1", claims)   # sid の無い古い検証の結果: 文字列で結ぶ（読み込みだけ）。結び付かない文は not_checked で残る
    assert out["written"] == 3 and out["by_text"] == 2 and out["not_checked"] == 1 and calls["ref"] == "research:1"
    first, second, third = calls["v"]
    assert third["label"] == "not_checked" and third["checks"]["link"] == "none"
    assert first["id"] == real.claim_id("17µm の銅の吸収損失は 1GHz で 4dB である。") and first["label"] == "contradicted" and first["scores"]["technical_accuracy"] == 0.0
    assert second["label"] == "supported" and second["scores"]["applicability"] == 0.5
    assert set(first["scores"]) <= set(rv.FACETS) and first["by"] == "deep_research_verify"
