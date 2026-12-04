"""Deep Research 段 1（資料の渡し方）の回帰試験。

目的: 本文の先頭 6,000 字切りをやめ、関連する塊・学びのメモ・章ごとの渡し分け・文脈超過の切り詰め・探索の停止が働くこと、
および context_mode=False では従来の挙動のままであること（段ごとに入・切で物差しを比べるため）。
根拠: docs/PLAN-deepresearch-product-level.md 段 1（OSS 調査 1・2・3・6）。模擬の LLM・取得だけを使い、外へは出ない。
"""
import asyncio
import json

from app.workflows import research_context as rc
from app.workflows.deep_research import run_deep_research

NEEDLE = "ニッケル合金の透磁率は 4,321 である"


def run(coro):
    return asyncio.run(coro)


def test_validate_note_rejects_bad_refs_marks_and_numbers():
    passages = {1: "銅の導電率は 5.8e7 S/m で、厚み 35 um。", 2: "別の資料"}
    assert rc.validate_note({"text": "導電率は 5.8e7 S/m[1]", "refs": [1]}, passages) == {"text": "導電率は 5.8e7 S/m", "refs": [1]}
    assert rc.validate_note({"text": "導電率は 5.8e7 S/m", "refs": [1]}, passages)            # 印が無くても refs があれば通る
    assert rc.validate_note({"text": "x [2]", "refs": [1]}, passages) is None                # 印の集合と refs の食い違い
    assert rc.validate_note({"text": "x", "refs": [9]}, passages) is None                     # 範囲外の番号
    assert rc.validate_note({"text": "導電率は 9.9e9 S/m", "refs": [1]}, passages) is None    # 引用先に無い数値
    assert rc.validate_note({"text": "x", "refs": []}, passages) is None


def test_pick_passages_finds_text_beyond_first_6000_chars():
    text = ("無関係な文です。" * 1500) + NEEDLE + "。" + ("別の無関係な文です。" * 500)
    assert text.index(NEEDLE) > 6000
    picked = run(rc.pick_passages("ニッケル合金の透磁率", text, 1500))
    assert NEEDLE in picked and len(picked) <= 1500 + 400


def test_complete_shrinking_retries_only_on_context_errors():
    sizes = []

    async def complete(messages, **kw):
        sizes.append(len(messages[0]["content"]))
        if len(sizes) < 3:
            raise RuntimeError("request exceeds the available context size")
        return "ok"

    out = run(rc.complete_shrinking(complete, lambda sc: [{"role": "user", "content": "x" * int(1000 * sc)}], max_tokens=10))
    assert out == "ok" and sizes == [1000, 600, 350]

    async def broken(messages, **kw):
        raise ValueError("boom")

    try:
        run(rc.complete_shrinking(broken, lambda sc: [{"role": "user", "content": "x"}], max_tokens=10))
        raise AssertionError("should raise")
    except ValueError:
        pass


def _harness(prompts, *, overflow_first=False, fetch_text=None):
    state = {"overflow": overflow_first}

    async def complete(messages, *, max_tokens, response_format=None):
        name = (response_format or {}).get("name")
        if name == "deep_research_plan":
            return json.dumps({"objective": "合金の透磁率", "sub_questions": ["透磁率は", "比較は"], "search_queries": ["alloy permeability", "alloy data"],
                               "evaluation_criteria": [], "source_types": ["web"]})
        if name == "deep_research_assessment":
            return json.dumps({"sufficient": False, "coverage_score": 40, "gaps": [], "contradictions": [], "next_queries": ["alloy more"]})
        if name == "deep_research_notes":
            return json.dumps({"notes": [{"text": f"{NEEDLE}[1]", "refs": [1]}, {"text": "根拠の無い数値 99999[1]", "refs": [1]}]})
        prompts.append(messages[-1]["content"])
        if state["overflow"]:
            state["overflow"] = False
            raise RuntimeError("context length exceeded")
        return "## 分析\n\n透磁率を確認した。[1][2]\n\n比較した。[1][3]\n<!-- CONTROLDECK_SECTION_COMPLETE -->"

    async def web(query, limit):
        if "more" in query:
            return []          # 2 ラウンド目は新しい資料が出ない
        return [{"title": f"W{i}", "url": f"https://w{i}.test/a", "snippet": "要約 " * 60} for i in range(4)]

    async def academic(query, limit):
        return []

    async def fetch(url, limit):
        base = fetch_text or (("無関係な文です。" * 1500) + NEEDLE + "。" + ("別の文です。" * 300))
        return base[:limit]

    return complete, web, academic, fetch


def test_context_mode_passes_relevant_chunks_notes_and_stops_when_nothing_new():
    prompts: list[str] = []
    complete, web, academic, fetch = _harness(prompts)
    result = run(run_deep_research("合金の透磁率", complete=complete, web_search=web, academic_search=academic, page_fetch=fetch,
                                   verify=False, context_mode=True, max_rounds=4))
    r = result["research"]
    assert r["rounds"] == 2 and any("新しい資料が出なかった" in x for x in r["coverage_limits"])   # 新しい情報が出なければ止まる
    assert r["notes"]["calls"] == 1 and r["notes"]["raw"] == 2 and r["notes"]["kept"] == 1         # 数値が根拠に無いメモは捨てられる
    section_prompts = [p for p in prompts if "章だけを書いて" in p]
    assert len(section_prompts) >= 6
    assert all(NEEDLE in p for p in section_prompts)                    # 6,000 字より後ろの塊が渡る
    assert all("学びのメモ" in p for p in section_prompts)
    ctx = r["citation_metrics"]["context"]
    assert ctx["notes"] == 1 and ctx["notes_refs"] >= 1
    assert all("fulltext" not in s and len(str(s.get("snippet", ""))) <= 12_000 for s in result["sources"])


def test_legacy_mode_cuts_at_6000_and_makes_no_note_calls():
    prompts: list[str] = []
    complete, web, academic, fetch = _harness(prompts)
    result = run(run_deep_research("合金の透磁率", complete=complete, web_search=web, academic_search=academic, page_fetch=fetch,
                                   verify=False, context_mode=False, max_rounds=2))
    assert result["research"]["notes"] is None
    assert not any(NEEDLE in p for p in prompts if "章だけを書いて" in p)


def test_context_overflow_in_section_retries_with_less_material():
    prompts: list[str] = []
    complete, web, academic, fetch = _harness(prompts, overflow_first=True)
    result = run(run_deep_research("合金の透磁率", complete=complete, web_search=web, academic_search=academic, page_fetch=fetch,
                                   verify=False, context_mode=True, max_rounds=2))
    assert result["research"]["citation_metrics"]["completed_sections"] == 6
    sizes = [len(p) for p in prompts if "章だけを書いて" in p]
    assert min(sizes[:2]) < max(sizes)   # 超過後のやり直しは小さい
