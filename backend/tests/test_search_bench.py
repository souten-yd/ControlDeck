"""検索の評価の物差し（tests/bench/search_bench.py）の部品の試験。物差しが狂うと、後で改善案の採否を誤るので、指標の計算・問いの集まりの形・判定器の採点を固定する。

目的: 指標（Recall・MRR・nDCG・重複率・種類の偏り）と DeepResearch の決定論の検査（数値・倍率・架空の引用）が定義どおりに出ること。
根拠: 2026-12-02 の検索の全面見直しで、入口ごとに同じ問い・同じ指標で測る必要があった。守る資料の文を問いに入れない決まりもここで確かめる。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from tests.bench import search_bench as B

QUESTIONS = Path(B.__file__).with_name("search_questions.json")
GOLD = Path(B.__file__).with_name("search_dr_gold.json")


def item(title: str, number: str = "", kind: str = "patent") -> dict:
    return {"title": title, "number": number, "kind": kind}


def test_score_items_recall_mrr_ndcg_follow_the_definitions():
    units = [{"N:" + B.nkey("US1")}, {"N:" + B.nkey("US2")}]
    items = [item("x"), item("US1 a", "US1"), item("y"), item("US2 b", "US2")]
    s = B.score_items(items, units)
    assert s["recall10"] == 1.0 and s["recall5"] == 1.0 and s["first"] == 2 and s["mrr"] == 0.5
    ideal = 1 + 1 / 1.5849625
    assert abs(s["ndcg10"] - (1 / 1.5849625 + 1 / 2.321928) / ideal) < 1e-3


def test_recall_denominator_is_min_of_units_and_k():
    units = [{"T:" + B.tkey(f"t{i}")} for i in range(8)]
    items = [item(f"t{i}") for i in range(3)]
    assert B.score_items(items, units)["recall5"] == 3 / 5


def test_duplicates_and_kind_stats():
    items = [item("A", "US1"), item("A copy", "US1"), item("B"), item("b"), item("C", kind="news")]
    assert B.score_items(items, [{"N:X"}])["dup_rate"] == 2 / 5
    k = B.kind_stats(items, "patent")
    assert k["off_type"] == 1 / 5 and k["kinds"] == {"patent": 4, "news": 1}


def test_news_unit_matches_any_title_alias_once():
    unit = {"T:" + B.tkey("Hello World"), "T:" + B.tkey("Hello  world!")}
    s = B.score_items([item("hello world"), item("Hello world!")], [unit])
    assert s["found"] == 1 and s["recall10"] == 1.0


def test_aggregate_counts_errors_as_zero_and_skips_unresolved():
    per = [{"recall5": 1, "recall10": 1, "mrr": 1, "ndcg10": 1, "dup_rate": 0, "ms": 10, "off_type": None, "err": ""},
           {"recall5": 0, "recall10": 0, "mrr": 0, "ndcg10": 0, "dup_rate": 0, "ms": 30, "off_type": None, "err": "boom"},
           {"resolved": False, "recall5": 0, "recall10": 0, "mrr": 0, "ndcg10": 0, "dup_rate": 0, "ms": 1, "off_type": None, "err": ""}]
    a = B.aggregate(per)
    assert a["n"] == 2 and a["recall10"] == 0.5 and a["errors"] == 1 and a["unresolved"] == 1


def test_question_file_is_well_formed_and_uses_public_material_only():
    qs = B.load_questions(QUESTIONS)
    ids = [q["id"] for q in qs]
    assert len(ids) == len(set(ids))
    types = {q["type"] for q in qs}
    assert {"patent", "standard", "news", "thing", "event", "cross", "web"} <= types
    for entry_types in (("patent",), ("standard",), ("news",)):
        assert sum(1 for q in qs if q["type"] in entry_types) >= 20
    for q in qs:
        assert q["q"].strip() and q["lang"] in ("ja", "en")
        assert q["type"] == "web" and q["key_points"] or q["relevant"]
    text = json.dumps(qs, ensure_ascii=False)
    assert not re.search(r"ESD|クランプ|chat-|confidential|守る資料", text)


def test_every_entry_has_questions_and_a_route():
    qs = B.load_questions(QUESTIONS)
    for name, e in B.ENTRIES.items():
        assert e.route and sum(1 for q in qs if e.applies(q)) >= 10, name


def test_numeric_accuracy_and_ratio_check_are_deterministic():
    assert B.numeric_accuracy("17 µm の銅箔は 81.5 dB", "foil 17 um ... 81.5 dB") == (2, 2)
    assert B.numeric_accuracy("80 dB を超える", "SE of 72 dB") == (0, 1)
    assert B.ratio_check("15 Ω/sq と 0.97 mΩ/sq の比は約 15 倍") == (1, 1)
    assert B.ratio_check("15 Ω/sq と 0.97 mΩ/sq の比は約 15,464 倍") == (1, 0)
    assert B.ratio_check("特に数値の比較はない。") == (0, 0)


def test_fabricated_citations_flags_out_of_range_numbers_and_unknown_urls():
    sources = [{"url": "https://a.example/x"}, {"url": "https://b.example/y"}]
    assert B.fabricated_citations("主張 [1] と [2]。https://a.example/x", sources) == []
    assert B.fabricated_citations("主張 [3]。https://c.example/z", sources) == ["[3]", "https://c.example/z"]


def test_judge_scores_precision_recall_on_the_unsupported_side():
    pairs = [("Supported", "Supported"), ("Supported", "NotFound"), ("NotFound", "NotFound"), ("Contradicted", "Supported"), ("Unverifiable", "Unverifiable")]
    s = B.judge_scores(pairs)
    assert s["precision"] == round(2 / 3, 3) and s["recall"] == round(2 / 3, 3)
    assert s["insufficient_detection"] == 1.0 and s["supported_kept"] == 0.5


def test_cited_claims_pair_sentences_with_their_source():
    sources = [{"title": "T1", "snippet": "body one"}, {"title": "T2", "snippet": "body two"}]
    claims, invalid = B.cited_claims("これは十分に長い主張の文です、出典あり [2]。範囲外の番号を引用する十分に長い主張の文です [5]。短い [1]。", sources)
    assert claims[0]["source"] == 2 and "body two" in claims[0]["evidence"] and invalid == [5]


def test_gold_seed_covers_every_verdict_label():
    items = json.loads(GOLD.read_text(encoding="utf-8"))["items"]
    assert {i["label"] for i in items} == set(B.VERDICTS)
