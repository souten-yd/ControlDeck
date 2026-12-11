"""技術の体系（docs/PLAN-knowledge-atlas.md）の波 1 の試験。

目的: (1) 判定シートの種類 public_domain（保護期間満了は公開・本文あり／許諾・裁定は書誌だけ）が入口と同じ結果になること、
(2) NDL の layouttext が docextract のレイアウトへ変わること（読み順・見出し・CONF・目次）、
(3) 旧字体・OCR の空白の正規化が索引と問いの両方に効き、新字体の問いで旧字体の本文が引けること、
(4) Deep Research の情報源 knowledge と CLI が同じ串刺し検索を呼び、守りの区分（consumer）が効くこと。
評価: 見本（NDL の実データ）で、新字体の問いが旧字体の本文を引け、正規化を外すと引けなくなる。守る資料は cloud の結果に出ず、人（human）には出る。
対象: feature:knowledge, route:search-unified, file:backend/app/knowledge/policy_sheet.py, file:backend/app/knowledge/docextract.py, file:backend/app/knowledge/kanjivar.py, file:backend/app/knowledge/search_cli.py
根拠: 計画 §4.3・§5・§10。見本は tests/fixtures/ndl/（国立国会図書館デジタルコレクション・PDM。1025358 『電気機械変圧器及非同期機』）。
"""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import pytest

from app.config import data_dir
from app.knowledge import docextract, intake, kanjivar, policy_sheet as ps, store, textproc

NDL = Path(__file__).parent / "fixtures" / "ndl"


@pytest.fixture(autouse=True)
def fresh():
    from app.knowledge import storage

    shutil.rmtree(data_dir() / "knowledge", ignore_errors=True)
    storage.config_path().unlink(missing_ok=True)
    storage._cache = None
    store._schema_ready.clear()
    yield
    store._schema_ready.clear()


def _xml(name: str) -> str:
    return (NDL / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------- 1. 判定シート public_domain

def test_public_domain_is_public_allowed_with_fulltext():
    d = ps.decide(ps.Facts(kind="public_domain"))
    assert (d.sensitivity, d.ai_use, d.store_fulltext, d.protected) == ("public", "allowed", True, False)
    assert d.cloud_llm == "yes" and d.noesis_sync == "public" and d.embed and d.local_llm
    assert "c-public-domain" in d.reasons


def test_public_domain_bibliography_only_keeps_no_fulltext():
    d = ps.decide(ps.Facts(kind="public_domain", bibliography_only=True))
    assert (d.sensitivity, d.ai_use, d.store_fulltext) == ("public", "allowed", False)
    assert not d.embed and not d.local_vlm            # 本文が無いので埋め込み・画像の読みへ進めない
    assert "c-public-domain-biblio" in d.reasons


def test_public_domain_rows_have_reason_and_basis():
    rows = {r["id"]: r for r in ps.rows()}
    for rid in ("c-public-domain", "c-public-domain-biblio"):
        assert rows[rid]["why"] and "PLAN-knowledge-atlas" in rows[rid]["basis"]


def test_admit_decides_store_fulltext_from_the_sheet_for_non_standards():
    intake.create_collection("ndl", policy_kind="public_domain")
    full = intake.admit("ndl", kind="public_domain")
    assert full.store_fulltext and full.sensitivity == "public" and full.ai_use == "allowed" and not full.policy["protected"]
    biblio = intake.admit("ndl", kind="public_domain", bibliography_only=True)
    assert not biblio.store_fulltext and biblio.embed_allowed is False
    # 書誌だけの資料は題名などの断片（locator.kind=metadata）以外を書かない・渡さなければ断る
    with pytest.raises(store.KnowledgeError):
        intake.write(biblio, [store.NewChunk("本文")], title="書誌だけ")
    out = intake.write(biblio, [store.NewChunk("題名 著者 出版者", locator={"kind": "metadata"})], title="書誌だけ", body="本文は持たない")
    assert out["doc_id"]
    # 既存の種類は今までどおり本文を持つ
    assert intake.admit("ndl", kind="document").store_fulltext


# ---------------------------------------------------------------- 2. layouttext → レイアウト

def test_layouttext_title_page_keeps_reading_order_headings_and_toc():
    layout = docextract.from_layouttext(_xml("1025358_0000009.xml"), pid="1025358")
    page = layout["pages"][0]
    assert page["n"] == 9 and page["koma"] == 9 and page["unit"] == "px" and (page["w"], page["h"]) == (4048.0, 2864.0)
    flow = [b for b in page["blocks"] if b["t"] in ("heading", "text")]
    ys = [b["bbox"][1] for b in flow]
    assert ys == sorted(ys) and all(b["order"] is not None for b in flow)       # 読み順は座標（Y の順）。ORDER は残すだけ
    heads = [(b["level"], b["text"]) for b in page["blocks"] if b["t"] == "heading"]
    assert heads[0] == (2, "變壓器及び非同期機") and (1, "第一編 變 壓 器") in heads and (2, "第一章 變壓器の原理及び構造") in heads
    assert all(0.0 < b["conf"] <= 1.0 for b in page["blocks"])
    assert [t["title"] for t in layout["toc"]][:3] == ["變壓器及び非同期機", "第一編 變 壓 器", "第一章 變壓器の原理及び構造"]
    assert {t["koma"] for t in layout["toc"]} == {9} and layout["pid"] == "1025358"
    body = next(b for b in page["blocks"] if b["t"] == "text")
    assert body["text"].startswith("變壓器は或る交流電壓") and body["lines"][0]["bbox"][2] > body["lines"][0]["bbox"][0]


def test_layouttext_formula_page_orders_by_order_and_marks_furniture_figures_and_geta():
    layout = docextract.from_layouttext([(20, _xml("1025358_0000020.xml"))])
    page = layout["pages"][0]
    assert page["n"] == 20
    flow = [b for b in page["blocks"] if b["t"] in ("text", "heading")]
    assert page["spread"] and not page["vertical"]
    # NDL の ORDER は信じない: Y=434 の行（ORDER 5）が Y=499 の式（ORDER 0）より先。左のページ（X<2024）を先に全部読み、そのあと右
    first = flow[0]
    assert first["lines"][0]["bbox"][1] == 434 and first["lines"][0]["order"] == 5 and first["text"].startswith("と見る")
    sides = [b["side"] for b in flow]
    assert sides == sorted(sides)                                       # L が全部終わってから R
    left = [b["bbox"][1] for b in flow if b["side"] == "L"]
    assert left == sorted(left)
    kinds = [b["t"] for b in page["blocks"]]
    assert kinds.count("figure") == 4 and kinds.count("furniture") == 3
    assert any(b.get("role") == "caption" and "圖" in b["text"] for b in page["blocks"])
    assert layout["ocr"]["geta_ratio"] > 0.01                          # 数式の 〓（判読できない字）の割合
    assert 0.5 < layout["ocr"]["conf_mean"] < 1.0
    # 柱・ノンブルは検索の断片に入らない（furniture）。小見出し「b. …」は目次の深さの外
    assert layout["toc"] == []
    # 既存の再構成（HTML）がそのまま使える
    html = docextract.rebuild_html(layout, 20, fig_url=lambda f: None, mode="flow")
    assert "鐵心" in html


def test_layouttext_pages_are_merged_in_koma_order():
    layout = docextract.from_layouttext([(20, _xml("1025358_0000020.xml")), (9, _xml("1025358_0000009.xml"))], pid="1025358")
    assert [p["n"] for p in layout["pages"]] == [9, 20] and layout["page_count"] == 2
    assert layout["toc"][0]["koma"] == 9


def test_reading_order_vertical_spread_reads_right_page_first_columns_right_to_left():
    def col(x, text, w=40, h=600):
        return {"type": "本文", "bbox": [x, 100, x + w, 100 + h], "conf": 0.9, "text": text}

    lines = [col(300, "左頁の右の列"), col(100, "左頁の左の列"), col(1700, "右頁の右の列"), col(1500, "右頁の左の列")]
    layout = docextract.from_layouttext({"koma": 5, "w": 2000, "h": 1000, "lines": lines})
    page = layout["pages"][0]
    assert page["vertical"] and page["spread"] and page["n"] == 5
    assert [ln["text"] for b in page["blocks"] for ln in b["lines"]] == ["右頁の右の列", "右頁の左の列", "左頁の右の列", "左頁の左の列"]


def test_layouttext_accepts_line_dicts_like_noesis_page_text_and_matches_xml():
    xml_layout = docextract.from_layouttext(_xml("1025358_0000020.xml"))
    page = xml_layout["pages"][0]
    lines = [{"type": b["ndl_type"], "bbox": ln["bbox"], "conf": ln["conf"], "text": ln["text"]}
             for b in page["blocks"] if b["t"] in ("text", "heading") for ln in b["lines"]]
    layout = docextract.from_layouttext((20, lines))
    texts = lambda lay: [ln["text"] for b in lay["pages"][0]["blocks"] if b["t"] in ("text", "heading") for ln in b["lines"]]
    assert texts(layout) == texts(xml_layout) and layout["pages"][0]["n"] == 20


def test_layouttext_page_number_is_read_from_imagename():
    layout = docextract.from_layouttext(_xml("1025358_0000020.xml"))
    assert layout["pages"][0]["n"] == 20


# ---------------------------------------------------------------- 3. 正規化

def test_shinjitai_table_is_general_not_a_word_list():
    assert kanjivar.to_shinjitai("變壓器鐵心圖增發裝兩邊勵磁電流") == "変圧器鉄心図増発装両辺励磁電流"
    assert len(kanjivar.SHINJITAI) > 350
    assert all(len(k) == 1 and len(v) == 1 for k, v in ((chr(c), v) for c, v in kanjivar.SHINJITAI.items()))
    assert kanjivar.to_shinjitai("") == "" and kanjivar.to_shinjitai("変圧器") == "変圧器"
    # 中国語の簡体字・語の置き換えは入れない
    assert "濾" not in "".join(kanjivar.SHINJITAI.values()) and chr(0x6FFE) not in {chr(c) for c in kanjivar.SHINJITAI}


def test_shinjitai_data_file_is_a_clean_one_to_one_table():
    import json

    path = Path(kanjivar.__file__).with_name("data") / "kyuji_shinji.json"
    table = json.loads(path.read_text(encoding="utf-8"))
    assert all(len(k) == 1 and len(v) == 1 and k != v for k, v in table.items())     # 1 字→1 字・向きは旧→新
    assert not set(table) & set(table.values())                                       # 連鎖しない（旧字体が別の字の新字体になっていない）
    assert len(table) > 350
    assert {chr(c): v for c, v in kanjivar.SHINJITAI.items()} == table


def test_geta_counting():
    assert kanjivar.count_geta("〓+d〓=〓sin0") == 3
    assert kanjivar.geta_ratio("〓〓ab") == 0.5 and kanjivar.geta_ratio("") == 0.0


def test_content_fingerprints_do_not_fold_variants():
    """引用の照合・内容の指紋（patents/judge._flat → content_guard）は文字そのまま。検索の正規化の影響で指紋の値が変わらない。"""
    from app.patents import judge

    assert textproc.normalize("變壓器", fold_variants=False) == "變壓器" and textproc.normalize("變壓器") == "変圧器"
    assert judge._flat("變 壓 器。") == "變壓器"


def test_index_and_query_go_through_the_same_folding():
    assert textproc.index_text("變壓器") == textproc.index_text("変圧器")
    assert textproc.parse_query("變壓器") == textproc.parse_query("変圧器")
    # OCR の空白: 索引の側は詰める（「と見る ことができ る から」）。問いの側の空白は AND の区切りのまま
    assert "でき" in textproc.index_text("ことができ る から").split() and "きる" in textproc.index_text("ことができ る から").split()
    assert textproc.compact_cjk("鐵心 のある 場合 abc def") == "鐵心のある場合 abc def"
    assert " AND " in textproc.parse_query("変圧器 原理")
    from app.knowledge import search_index

    assert search_index.fold("變壓器") == search_index.fold("変圧器")


def _register_sample_book():
    intake.create_collection("ndl", policy_kind="public_domain")
    layout = docextract.from_layouttext(_xml("1025358_0000009.xml"), pid="1025358")
    chunks = []
    for b in layout["pages"][0]["blocks"]:
        if b["t"] in ("text", "heading"):
            chunks.append(store.NewChunk(b["text"], locator={"pid": "1025358", "koma": 9, "heading": b["t"] == "heading",
                                                             "lines": [ln["bbox"] for ln in b["lines"]]}))
    adm = intake.admit("ndl", kind="public_domain")
    return intake.write(adm, chunks, title="電気機械変圧器及非同期機", body="")


def test_new_kanji_query_finds_old_kanji_page_and_old_query_too():
    _register_sample_book()
    for q in ("変圧器", "變壓器", "交流電圧", "送配電事業"):
        hits = store.search(["ndl"], q, mode="fulltext")
        assert hits and any("變壓器" in h["text"] or "交流電壓" in h["text"] for h in hits), q


def test_without_folding_the_new_kanji_query_misses_the_old_kanji_page(monkeypatch):
    """正規化の前（旧字体のまま索引・問い）の状態: 新字体の問いは当たらない。これが正規化を足した理由。"""
    monkeypatch.setattr(textproc, "to_shinjitai", lambda t: t)
    _register_sample_book()
    assert not store.search(["ndl"], "変圧器", mode="fulltext")
    assert store.search(["ndl"], "變壓器", mode="fulltext")


def test_search_results_carry_book_location_from_chunk_locator():
    from app.knowledge import context, unified_search

    _register_sample_book()
    out = asyncio.run(unified_search.search(unified_search.Params(q="変圧器", consumer="human", rerank=False, translate=False)))
    books = [it["book"] for it in out["items"] if it["book"]]
    assert books and set(books[0]) == {"pid", "koma", "chapter", "heading", "lines"} and books[0]["pid"] == "1025358" and books[0]["koma"] == 9
    assert all("book" in it for it in out["items"])                     # 本でない結果は空 {}
    built, ranked = asyncio.run(context.search_and_build("変圧器", consumer="cloud", budget_chars=4000))
    assert any(src["book"].get("pid") == "1025358" for src in built.sources)
    # Noesis の行の book はそのまま通る（欄が無ければ空）
    c = unified_search.Cand(ref="noesis:k:books/1", type="book", origin=["noesis"], row={"book": {"pid": "9", "koma": 3}})
    assert unified_search.book_of(c)["pid"] == "9" and unified_search.book_of(unified_search.Cand(ref="x", type="general")) == {}


# ---------------------------------------------------------------- 4. Deep Research の情報源・CLI

def _register_secret_doc():
    store.create_collection("secret", sensitivity="confidential")
    store.add_document("secret", [store.NewChunk("機密の変圧器の設計メモ")], title="社内メモ", ai_use="local_only", sensitivity="confidential")


def test_knowledge_search_for_deep_research_hides_protected_from_cloud():
    from app.workflows import research_tools

    _register_sample_book()
    _register_secret_doc()
    found = asyncio.run(research_tools.knowledge_search("変圧器", 8, consumer="cloud"))
    titles = [s["title"] for s in found]
    assert any("変圧器" in t or "非同期機" in t for t in titles) and "社内メモ" not in titles
    assert all(s["source"] == "Knowledge" and s["kind"] == "document" and s["meta"]["ref"] for s in found)
    human = asyncio.run(research_tools.knowledge_search("変圧器", 8, consumer="human"))
    assert "社内メモ" in [s["title"] for s in human]
    assert asyncio.run(research_tools.knowledge_search("  ", 8)) == []


def test_deep_research_knows_the_knowledge_source_and_default_consumer_is_cloud():
    from app.workflows import deep_research, research_tools

    enum = deep_research.PLAN_SCHEMA["properties"]["source_types"]["items"]["enum"]
    assert "knowledge" in enum
    # 秘密の会話の範囲でもクラウドのモデルなら cloud
    assert research_tools.knowledge_consumer("https://api.example.com/v1", "gpt-x") == "cloud"


def test_cli_search_one_line_per_hit_and_respects_consumer(capsys):
    from app.knowledge import search_cli

    _register_sample_book()
    _register_secret_doc()
    assert search_cli.main(["変圧器", "--limit", "5"]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out and all(line.count(" | ") == 3 for line in out)
    assert any("電気機械変圧器及非同期機" in line for line in out) and not any("社内メモ" in line for line in out)
    assert search_cli.main(["変圧器", "--consumer", "human"]) == 0
    assert "社内メモ" in capsys.readouterr().out
    assert search_cli.main(["變壓器", "--json"]) == 0 and '"items"' in capsys.readouterr().out
    assert search_cli.main(["変圧器", "--field", "nope"]) == 1


def test_reading_order_vertical_two_tiers_reads_upper_tier_before_lower():
    """目的: 縦書きの上下 2 段組を、上の段を右から左へ読み切ってから下の段へ進む（根拠: 2026-12-12 の E1 で 1337771『電気工作物規程』の
    上下の段の行が交互に混ざり、P3 の引用 210 件のうち 184 件が A の照合で落ちた）。段の切れ目はどの行も通らない Y の帯。"""
    def col(x, y, text, h=700):
        return {"type": "本文", "bbox": [x, y, x + 60, y + h], "conf": 0.9, "text": text}

    upper = [col(900 - 80 * i, 100, f"上{i}") for i in range(4)]
    lower = [col(900 - 80 * i, 900, f"下{i}") for i in range(4)]
    head = {"type": "本文", "bbox": [980, 100, 1040, 1600], "conf": 0.9, "text": "通しの題"}      # 両段にまたがる行は上の段に入る
    lines = [x for pair in zip(lower, upper) for x in pair] + [head]
    layout = docextract.from_layouttext({"koma": 3, "w": 1100, "h": 1800, "lines": lines})
    page = layout["pages"][0]
    assert page["vertical"] and not page["spread"]
    assert [ln["text"] for b in page["blocks"] for ln in b["lines"]] == ["通しの題", "上0", "上1", "上2", "上3", "下0", "下1", "下2", "下3"]


def test_reading_order_horizontal_two_columns_reads_left_column_first_but_keeps_tables_by_row():
    """目的: 横書きの左右 2 段組は左の段を読み切ってから右の段（行ごとに左右が混ざらない）。表（狭い列）は段と見なさず行の順のまま。"""
    def row(x, y, text, w=400):
        return {"type": "本文", "bbox": [x, y, x + w, y + 40], "conf": 0.9, "text": text}

    left = [row(100, 100 + 60 * i, f"左{i}") for i in range(4)]
    right = [row(600, 100 + 60 * i, f"右{i}") for i in range(4)]
    layout = docextract.from_layouttext({"koma": 4, "w": 1100, "h": 1600, "lines": left + right})
    assert [ln["text"] for b in layout["pages"][0]["blocks"] for ln in b["lines"]] == [f"左{i}" for i in range(4)] + [f"右{i}" for i in range(4)]

    body = [row(100, 100, "本文の行", w=900)]
    table = [row(100 + 160 * c, 200 + 60 * r, f"{r}{c}", w=60) for r in range(3) for c in range(6)]
    layout = docextract.from_layouttext({"koma": 5, "w": 1100, "h": 1600, "lines": body + table})
    texts = [ln["text"] for b in layout["pages"][0]["blocks"] for ln in b["lines"]]
    assert texts == ["本文の行"] + [f"{r}{c}" for r in range(3) for c in range(6)]
