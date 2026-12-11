"""目的: 現代語の層（knowledge/atlas_modern.py・計画 §11.4 の 1 の表記の現代化）と、P2 のチャンク（atlas_chunks.py）の試験。ネットへ出ない。

守ること:
- 規則だけ（LLM なし・語の辞書なし）。変えた箇所は edits に残り、revert で原文へ完全に戻せる（原文は一字も変えずに持つための検算）。
- 入れてはいけない規則（誤変換しやすいもの）を、反例の試験として残す（くわ・づ・かう・ならう・外来語のカタカナ・助詞の へ・ひとり・彼はずっと）。
- 実データの見本（tests/fixtures/ndl の 1025358『電気機械変圧器及非同期機』）で、旧字体・空白・仮名遣いが現代語になり、数式の 〓 と数値は原文のまま残る。
- P2 のチャンクは座標の読み順で、チャンクはコマをまたがず、原文と現代語の層が一対一。章は見出しで区切る。
根拠: 2026-12-11 計画 §11.4（原文は一字も変えない・知識は現代語の層で書く）・利用者「誤変換しやすい規則は入れない」。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.knowledge import atlas_chunks, atlas_modern, docextract

FX = Path(__file__).parent / "fixtures" / "ndl"


def m(text: str) -> str:
    return atlas_modern.modernize_text(text)


@pytest.mark.parametrize("src,want", [
    ("變壓器の鐵心", "変圧器の鉄心"),                          # 旧字体 → 新字体（1 字ずつの表）
    ("ことができ る から 〓+d〓=2〓fd'", "ことができるから 〓+d〓=2〓fd'"),      # OCR の空白（日本語の文字の間）だけ除く（〓・英数との境の空白は残す）。数式・〓 は原文のまま
    ("すゝむ いよゝ", "すすむいよよ"),                         # 踊り字
    ("ゐる ゑ", "いるえ"),
    ("やうに ようす", "ようにようす"),
    ("きやう しやうゆ ぢやう", "きょうしょうゆじょう"),          # い段 + やう → ょう
    ("でせう ませう さうして", "でしょうましょうそうして"),
    ("くわん ぐわん", "かんがん"),
])
def test_kana_rules(src, want):
    assert m(src) == want


def test_okurigana_rules_need_a_kanji_and_a_continuation():
    assert m("言ふ。") == "言う。"
    assert m("思ひて") == "思いて"
    assert m("考へて") == "考えて"
    assert m("行はれる 行はず") == "行われる行わず"
    assert m("いふこと") == "いうこと"


@pytest.mark.parametrize("src", [
    "くわしい", "くわえる", "くわだてる", "鍬", "近づく", "気づく", "買う", "舞う", "習う", "ならう", "たう",   # くわ・づ・かう・まう・ならう は現代語にある。規則に入れない
    "東京へ行く", "東京へ。", "ひとり", "ひなまつり", "彼はずっと", "彼はなぜ", "するはずです", "ひかり",       # 助詞の へ・語頭の ひ・は+ず（ずっと）を壊さない
    "いふく", "ヱビスビール",
])
def test_rules_that_would_break_modern_words_are_not_applied(src):
    assert m(src) == src


def test_katakana_mixed_converts_only_particles_and_endings_not_loanwords():
    assert m("電氣ヲ通ジテ變壓器ノ鐵心ニ") == "電気を通じて変圧器の鉄心に"
    assert m("一ヶ年ヲ經過シタル後") == "一ヶ年を経過したる後"
    # 外来語のカタカナは残す。表の仮名だけでできた 3 語以上の連なり（テスト・ヘルツ）や、ー・表の外の仮名を含む語（コイル・ボルト・ケーブル・ルート）は変えない
    for src in ("電壓テスト", "周波數ヘルツ", "鐵心コイル", "銅ボルト", "電氣ケーブル", "回路ルート"):
        out = m(src)
        assert any(w in out for w in ("テスト", "ヘルツ", "コイル", "ボルト", "ケーブル", "ルート")), (src, out)


def test_katakana_is_left_alone_in_modern_hiragana_text():
    # ひらがなが主の文（今の文）では、漢字のあとのカタカナも触らない
    assert m("変圧器のコイルをトランスに巻く") == "変圧器のコイルをトランスに巻く"
    assert m("電圧テストを行う") == "電圧テストを行う"


def test_revert_restores_the_original_exactly():
    for src in ("電氣ヲ通ジテ變壓器ノ鐵心ニ", "でせう さうして", "すゝむ", "ことができ る から", "兩邊から 〓=〓sin0 を減 じ", "思ひて考へて言ふ。行はれる", ""):
        r = atlas_modern.modernize(src)
        assert atlas_modern.revert(r["text"], r["edits"]) == src
        assert r["changed"] == len(r["edits"])
    assert atlas_modern.modernize("そのまま")["edits"] == []


def test_fixture_examples_five_conversions():
    """実データの見本（コマ 9・20）の行が、規則で現代語になる（原文の 〓・数式・数値は変わらない）。"""
    xml = (FX / "1025358_0000020.xml").read_text(encoding="utf-8")
    layout = docextract.from_layouttext([(20, xml)], pid="1025358")
    lines = [ln["text"] for p in layout["pages"] for b in p["blocks"] for ln in b.get("lines", [])]
    got = {ln: m(ln) for ln in lines}
    assert got["兩邊から 〓=〓sin0 を減 じ"] == "両辺から 〓=〓sin0 を減じ"
    assert got["と見る ことができ る から"] == "と見ることができるから"
    assert got["b. 鐵心のある場合"] == "b. 鉄心のある場合"
    assert got["〓+d〓=〓sin0+〓cos0d"] == "〓+d〓=〓sin0+〓cos0d"          # 数式は一字も変わらない
    xml9 = (FX / "1025358_0000009.xml").read_text(encoding="utf-8")
    l9 = docextract.from_layouttext([(9, xml9)], pid="1025358")
    texts9 = [ln["text"] for p in l9["pages"] for b in p["blocks"] for ln in b.get("lines", [])]
    assert any("變壓器" in t and "変圧器" in m(t) for t in texts9)
    assert any("變へ" in t and "変え" in m(t) for t in texts9)      # 漢字 + へ（活用語尾）→ え


def _fixture_layout():
    srcs = [(20, (FX / "1025358_0000020.xml").read_text(encoding="utf-8")), (9, (FX / "1025358_0000009.xml").read_text(encoding="utf-8"))]
    return docextract.from_layouttext(srcs, pid="1025358")


def test_chunks_follow_reading_order_one_to_one_with_modern_layer():
    chunks = atlas_chunks.chunks_from_layout(_fixture_layout(), pid="1025358")
    assert [c["locator"]["koma"] for c in chunks] == sorted(c["locator"]["koma"] for c in chunks)          # コマ順・コマをまたがない
    for c in chunks:
        assert c["locator"]["pid"] == "1025358" and c["locator"]["lines"] and all(len(b) == 4 for b in c["locator"]["lines"])
        assert atlas_modern.revert(c["modern"], c["edits"]) == c["text"]          # 現代語の層は原文と一対一（原文へ戻せる）
        assert len(c["text"]) <= atlas_chunks.CHUNK_CHARS + 200
    flat = "\n".join(c["text"] for c in chunks)
    assert "〓" in flat and "變壓器" in flat          # L0 は一字も変えない（旧字体・〓 がそのまま）
    assert "変圧器" in "\n".join(c["modern"] for c in chunks)


def test_chapters_split_at_headings_and_by_size():
    chunks = atlas_chunks.chunks_from_layout(_fixture_layout(), pid="1025358")
    chs = atlas_chunks.chapters(chunks)
    assert chs and chs[0]["start"] == 0 and chs[-1]["end"] == len(chunks)
    big = [{"text": "あ" * 700, "modern": "あ" * 700, "edits": [], "locator": {}} for _ in range(40)]
    parts = atlas_chunks.chapters(big)
    assert len(parts) >= 2 and all(p["chars"] <= atlas_chunks.CHAPTER_MAX for p in parts)


def test_chunks_from_text_for_books_without_layout():
    text = "\n\n".join(f"段落{i}。" + "本文" * 100 for i in range(8))
    chunks = atlas_chunks.chunks_from_text(text, ref="general:1")
    assert len(chunks) >= 2 and all(c["locator"]["ref"] == "general:1" for c in chunks)
    assert "".join(c["text"] for c in chunks).replace("\n", "") == text.replace("\n", "")
