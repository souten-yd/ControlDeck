"""jawiki のダンプから概念の辞書を作る変換（app/knowledge/wiki_dump.py）。

目的:
- SQL ダンプは信頼しない入力として、INSERT の値だけを字句解析で読むこと（文字列の中の `'`・`\\'`・`\\n`・NULL・小数・1 行に複数の行・文の中の DROP TABLE を実行しない）。
  形の合わない行は黙って読み落とさず ValueError にすること。CREATE TABLE の列に合わせること（categorylinks が linktarget 経由の形）。
- wikitext の素朴な除去（テンプレート・参照・リンク・ファイル行・強調）と、冒頭の定義 1〜2 文を取ること。言語表記のテンプレートは中身の語だけ残す。
- カテゴリの木は深さの上限・循環・ハブ・人物／組織の分類を守って記事を選び、分野の候補を深さ順に付けること。
- 辞書の行は別名（リダイレクト＋旧字体を新字体へ寄せた形）・QID・英語版の題・ライセンス・出典の URL・as_of を持ち、旧用語が別名と字体の寄せで正しい概念に当たること。
- push は 500 件ずつ・冪等な形で送り、--dry-run は送らず、宛先が無ければ本番へは送らないこと。
- multistream の範囲読みが、stream 境界で止まり、範囲の外のページを返さないこと。
評価: 合成の小さなダンプ・小さな表で、期待の行・件数・例外を確かめる（外へ通信しない）。
対象: file:backend/app/knowledge/wiki_dump.py
根拠: docs/PLAN-knowledge-atlas.md §14（2026-12-11 利用者「ダンプとって良い」）。ダンプは信頼しない入力（取得したデータは実行しない・自前の字句解析で読む）。
"""
from __future__ import annotations

import bz2
import gzip
import json
import pickle

import pytest

from app.knowledge import wiki_dump as w


def _dump(tmp_path, monkeypatch, table: str, create: str, body: str):
    monkeypatch.setattr(w, "DUMP_DIR", tmp_path)
    with gzip.open(tmp_path / f"jawiki-{w.DUMP_DATE}-{table}.sql.gz", "wb") as fh:
        fh.write((f"-- dump\nDROP TABLE IF EXISTS `{table}`;\nCREATE TABLE `{table}` (\n{create}\n) ENGINE=InnoDB;\nLOCK TABLES `{table}` WRITE;\n{body}\n").encode())


def test_sql_values_parsed_not_executed(tmp_path, monkeypatch):
    create = "  `a` int(8) NOT NULL,\n  `b` varbinary(255) NOT NULL,\n  `c` double DEFAULT NULL,\n  `d` varbinary(32) DEFAULT NULL,\n  PRIMARY KEY (`a`)"
    body = ("INSERT INTO `t` VALUES\n(1,'it\\'s a \\\\ test\\nline',0.5,NULL),\n(2,'DROP TABLE page; --',-3,'x');\n"
            "INSERT INTO `t` VALUES (3,'変圧器',1e-3,''),(4,'(括弧),カンマ',2,NULL);\n")
    _dump(tmp_path, monkeypatch, "t", create, body)
    cnt: dict = {}
    rows = list(w.read_rows("t", cnt))
    assert rows == [(1, "it's a \\ test\nline", 0.5, None), (2, "DROP TABLE page; --", -3, "x"), (3, "変圧器", 0.001, ""), (4, "(括弧),カンマ", 2, None)]
    assert cnt["rows"] == 4
    assert [c for c, _ in w.table_columns("t")] == ["a", "b", "c", "d"]


def test_sql_malformed_row_is_an_error_not_skipped(tmp_path, monkeypatch):
    _dump(tmp_path, monkeypatch, "t", "  `a` int(8) NOT NULL,\n  `b` varbinary(255) NOT NULL,\n  PRIMARY KEY (`a`)", "INSERT INTO `t` VALUES\n(1,'ok'),\n(2,'broken,\n")
    with pytest.raises(ValueError):
        list(w.read_rows("t"))


def test_wikitext_lead_and_definition():
    text = ("{{Otheruses|x}}\n{{Infobox foo\n|a=b\n}}\n[[ファイル:A.png|thumb|図 [[内部リンク]]]]\n"
            "'''変圧器'''（へんあつき、{{lang-en|transformer}}）は、[[電磁誘導]]を利用して[[交流]]の[[電圧|電圧]]を変換する[[電気機器]]<ref name=a>出典</ref>。"
            "[http://example.com 外部]に詳しい。第二文である。第三文。\n\n== 構造 ==\n本文\n")
    lead = w.lead_paragraph(text)
    assert lead.startswith("変圧器（へんあつき、transformer）は、電磁誘導を利用して交流の電圧を変換する電気機器。")
    assert "<ref" not in lead and "{{" not in lead and "[[" not in lead
    d = w.definition_of(lead)
    assert d.count("。") == 2 and "第三文" not in d
    assert w.lead_paragraph("{{x}}\n== 見出し ==\n本文だけ") == ""      # 見出しより前に段落が無ければ空
    assert w.clean_wikitext("A&amp;B（、）") == "A&B"      # HTML 実体・空の括弧


def _tables():
    cats = {  # 親 → 子
        "電気工学": ["電気回路", "電気工学者", "ハブ", "日本の電気工学"], "電気回路": ["増幅回路"], "増幅回路": ["電気工学"], "ハブ": [f"子{i}" for i in range(200)],
        "子0": ["ハブの孫"], "日本の電気工学": ["日本の発電所"], "数学": ["代数学"],
    }
    sp, sc = [], []
    for p, cs in cats.items():
        for c in cs:
            sp.append(p)
            sc.append(c)
    lt = {1: "電気工学", 2: "電気回路", 3: "増幅回路", 4: "ハブ", 5: "日本の電気工学", 6: "1950年生", 7: "代数学", 8: "子0", 9: "ハブの孫"}
    pages = {10: "電流", 11: "トランジスタ増幅回路", 12: "電気回路の一覧", 13: "ある人物", 14: "ハブの記事", 15: "代数群", 16: "孫の記事", 17: "日本の話"}
    pf, pc = [10, 11, 12, 13, 13, 14, 15, 16, 17], [1, 3, 2, 1, 6, 4, 7, 9, 5]
    from array import array

    return {"sub_parent": sp, "sub_child": sc, "lt14": lt, "ns0": pages, "page_from": array("I", pf), "page_cat": array("I", pc)}


def test_select_depth_cycle_hub_and_person(monkeypatch):
    roots = {"elec": {"field": "electrical.electrical_electronics", "depth": 2, "focus": True, "roots": ["電気工学", "存在しない根"], "why": "t"},
             "math": {"field": "math.mathematics", "depth": 1, "focus": True, "roots": ["数学"], "why": "t"}}
    monkeypatch.setattr(w, "ROOTS", roots)
    r = w.select_articles(_tables(), log=lambda *a: None)
    arts = {p: a for p, a in r["articles"].items()}
    assert arts[10][0] == ("elec", 0)      # 根の直下（循環の 電気工学 → … → 電気工学 は訪問済みで止まる）
    assert arts[11][0] == ("elec", 2)      # 深さ 2（電気回路 → 増幅回路）
    assert 12 not in arts      # 「…の一覧」
    assert 13 not in arts      # 人物（1950年生）の分類に入る記事
    assert 14 in arts and arts[14][0][1] == 1      # ハブ（子が多い）自身は選ぶが、先へは広げない（深さ 1 の「ハブ」→ 子は載らない）
    assert 16 not in arts      # ハブの孫
    assert 17 not in arts      # 「日本の…」の分類は広げない
    assert arts[15][0] == ("math", 1) and r["stats"]["missing_roots"] == ["存在しない根"]


def _concepts(tmp_path):
    rows = [{"page_id": 1, "title": "変圧器", "aliases": ["変壓器", "トランス (電気)"], "en_title": "Transformer", "qid": "Q11019", "fields": ["electrical.electrical_electronics"],
             "domains": [{"domain": "electrical_electronics", "depth": 0}], "depth": 0, "definition": "電圧を変える機器。", "as_of": "20261201", "license": "CC BY-SA 4.0",
             "source_url": "https://ja.wikipedia.org/wiki/変圧器", "revision": "1"},
            {"page_id": 2, "title": "誘導電動機", "aliases": ["感應電動機", "感応電動機"], "en_title": "", "qid": "", "fields": ["electrical.electrical_electronics"],
             "domains": [{"domain": "electrical_electronics", "depth": 2}], "depth": 2, "definition": "", "as_of": "20261201", "license": "CC BY-SA 4.0", "source_url": "u", "revision": ""}]
    (tmp_path / "concepts.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def test_fold_and_legacy_lookup(tmp_path):
    assert w.fold_forms("變壓器") == "変圧器" and w.fold_forms("変圧器") == "変圧器"
    _concepts(tmp_path)
    r = w.legacy_eval(tmp_path / "concepts.jsonl")
    got = {x["query"]: x for x in r["rows"]}
    assert got["變壓器"]["hit"] and got["感應電動機"]["hit"]      # 別名または字体の寄せで当たる
    assert not got["瓦斯"]["found"] and r["hit"] == 2


def test_push_dry_run_batches_and_no_default_destination(tmp_path, monkeypatch, capsys):
    _concepts(tmp_path)
    assert w.push(tmp_path, dry_run=True) == {"rows": 1, "batches": 1, "created": 0, "linked": 0, "updated": 0, "aliases_added": 0, "skipped": 0, "aliases": 2}      # 既定は核（深さ 1 まで）だけ
    sent = []

    def call(method, path, json_body=None):
        sent.append((method, path, json_body))
        return {"created": len(json_body["concepts"]), "linked": 0, "updated": 0, "aliases_added": 3, "skipped": []}

    out = w.push(tmp_path, max_depth=2, dry_run=False, call=call)
    assert out["rows"] == 2 and out["created"] == 2 and len(sent) == 1 and sent[0][1] == "/atlas/concepts/bulk"
    assert sent[0][2]["concepts"][0]["license"] == "CC BY-SA 4.0" and sent[0][2]["concepts"][0]["page_id"] == 1
    assert w.main(["push", "--work", str(tmp_path)]) == 2      # 宛先なし → 送らない
    assert "宛先がありません" in capsys.readouterr().err


def test_stream_pages_stops_at_range_end(tmp_path):
    def page(i):
        return f"<page><title>t{i}</title><ns>0</ns><id>{i}</id></page>\n".encode()

    streams = [b"<mediawiki>" + page(1) + page(2), page(3) + page(4), page(5)]
    blob = b"".join(bz2.compress(s) for s in streams)
    offs = [0, len(bz2.compress(streams[0])), len(bz2.compress(streams[0])) + len(bz2.compress(streams[1]))]
    path = tmp_path / "x.xml.bz2"
    path.write_bytes(blob)
    ids = lambda a, b: [int(p.split(b"<id>")[1].split(b"</id>")[0]) for p in w._stream_pages(path, a, b)]  # noqa: E731
    assert ids(offs[0], offs[1]) == [1, 2]
    assert ids(offs[1], offs[2]) == [3, 4]
    assert ids(offs[1], None) == [3, 4, 5]
