"""現代語の層（計画 §11.4 の 1: 表記の現代化。規則だけ・機械的・意味を変えない・LLM なし）。

L0（原文）は一字も変えずに持ち、知識（L2 以上）と検索はこの層で書く。ここは 1 つの純粋な関数 `modernize` だけを持つ。
どの字がどう変わったかを `edits` に残し、`revert` で現代語の層から原文を完全に戻せる（試験が往復を確かめる）。

対象は次の 5 つ。**語の辞書は持たない**（足し継ぎをしない）。仮名の並びと、文字の対応表と、閉じた機能語の表だけで決める。
  1. 空白: 日本語の文字の間の OCR の空白を除く（textproc.compact_cjk と同じ）
  2. 踊り字: ゝ ゞ ヽ ヾ を直前の仮名で置き換える（直前が仮名でなければ触らない）
  3. 旧字体 → 新字体: kanjivar の 1 字ずつの表
  4. カタカナ交じり文 → ひらがな交じり文: 送り仮名と助詞の**閉じた機能語の表**にある並びだけ。外来語のカタカナは残す
  5. 歴史的仮名遣い → 現代仮名遣い: 下の規則 H1〜H8。**誤変換しやすい規則は入れていない**（backend/tests/test_atlas_modern.py に、入れない規則と
     その反例を試験として残してある。例: 「くわ → か」は くわしい・くわえる・くわだてる を壊すので入れない／「づ → ず」は 近づく を壊す／
     「かう・まう・たう・らう → こう・もう・とう・ろう」は 買う・舞う・習う（ならう）を壊す）

仮名遣いの規則（ひらがなだけに適用する。カタカナの語は触らない）:
  H1 ゐ → い・ゑ → え
  H2 い段の仮名 +「やう」→ その仮名 +「ょう」（しやう → しょう・ひやう → ひょう・ぢやう → じょう）／それ以外の「やう」→「よう」（やうに → ように）
  H3 「せう・てう・れう・けう・へう・めう・べう・げう・ぜう・でう」→「しょう・ちょう・りょう・きょう・ひょう・みょう・びょう・ぎょう・じょう・じょう」
     （でせう → でしょう・ませう → ましょう）
  H4 「さう」→「そう」・「だらう」→「だろう」
  H5 「くわん」→「かん」・「ぐわん」→「がん」（これらの並びは現代語に無い）
  H6 漢字 +「ふ・ひ・へ」の活用語尾 → 「う・い・え」（言ふ → 言う・思ひて → 思いて・考へて → 考えて）。**直後の仮名が活用の続きの表にあるときだけ**
     （助詞の「へ」「ひ…」で始まる仮名の語を壊さないため。「東京へ行く」「ひとり」は変えない）
  H7 漢字 +「は」+「れ・せ・ざ」→「わ」（行はれる → 行われる）、漢字 +「は」+「ず」+（に・、・。・て・し・ん・文の終わり）→「わ」（行はず → 行わず。「彼はずっと」は変えない）
  H8 「いふ」→「いう」（直後が活用の続きの表にあるとき。「いふく」は変えない）
"""
from __future__ import annotations

import difflib
import re

from app.knowledge.kanjivar import to_shinjitai

VERSION = 1      # 規則を変えたら上げる（doc_stages の版。済んだ層は版が同じなら作り直さない）

_CJK = r"぀-ヿ㐀-䶿一-鿿豈-﫿々〆"
_GAP = re.compile(r"(?<=[%s])[ \t　]+(?=[%s])" % (_CJK, _CJK))
_KANJI = "一-鿿㐀-䶿豈-﫿々〆"

# ---- 踊り字 ----
_HIRA_VOICE = {c: v for c, v in zip("かきくけこさしすせそたちつてとはひふへほ", "がぎぐげござじずぜぞだぢづでどばびぶべぼ")}
_KATA_VOICE = {chr(ord(k) + 0x60): chr(ord(v) + 0x60) for k, v in _HIRA_VOICE.items()}


def _odori(text: str) -> str:
    out: list[str] = []
    for ch in text:
        prev = out[-1] if out else ""
        if ch == "ゝ" and "ぁ" <= prev <= "ゖ":
            out.append(prev)
        elif ch == "ゞ" and "ぁ" <= prev <= "ゖ":
            out.append(_HIRA_VOICE.get(prev, prev))
        elif ch == "ヽ" and "ァ" <= prev <= "ヶ":
            out.append(prev)
        elif ch == "ヾ" and "ァ" <= prev <= "ヶ":
            out.append(_KATA_VOICE.get(prev, prev))
        else:
            out.append(ch)
    return "".join(out)


# ---- カタカナ交じり文 → ひらがな交じり文 ----
# 閉じた機能語の表（内容語の辞書ではない）。助詞と、漢字のあとの活用語尾。1 つの連なりは「最大 2 語」まで
# （テスト・ヘルツ・メモ のような外来語がたまたま表の仮名だけでできていても、3 語以上は変えない。コイル・ルート・ケーブルは表の外）。
_PARTICLES = ("ヲ", "ニ", "ハ", "ガ", "ノ", "ト", "デ", "ヘ", "モ", "ヤ", "ヨリ", "カラ", "マデ", "ホド", "ナド", "ダケ", "ノミ", "コト", "トモ", "ニテ", "トハ", "ニハ", "ニモ", "ヲバ", "ニヨリ")
_ENDINGS = ("ル", "ス", "ク", "ズ", "ヌ", "ミ", "ム", "メ", "ケ", "レ", "リ", "ラ", "シ", "セ", "タ", "テ", "キ", "ヒ", "ブ", "ベ", "ジ", "ゼ", "ゲ", "ギ", "ジテ",
            "ナリ", "ナル", "ナク", "ナキ", "ナシ", "アル", "アリ", "スル", "セシ", "シテ", "サレ", "シタ", "セル", "スレ", "ナラ", "デアル", "ズシテ", "ベシ", "ベキ", "セバ")
_KATA_RUN = re.compile("[ァ-ヶーヽヾ・]+")      # ー・を含めるので、ルート・ケーブル は 1 つの連なり（表の外）になる
_BEFORE_PARTICLE = re.compile(r"[%s0-9０-９A-Za-zＡ-Ｚａ-ｚ)）\]］〕」』]$" % _KANJI)


def _tiles(run: str, allowed: tuple[str, ...]) -> bool:
    """run が allowed の語だけで、最大 2 語に分けられるか。"""
    def go(s: str, n: int) -> bool:
        if not s:
            return True
        if n == 0:
            return False
        return any(s.startswith(t) and go(s[len(t):], n - 1) for t in allowed)
    return go(run, 2)


def _is_katakana_mixed(text: str) -> bool:
    kata = len(re.findall("[ァ-ヶ]", text))
    hira = len(re.findall("[ぁ-ゖ]", text))
    return kata >= 1 and hira <= 0.25 * (kata + hira) and bool(re.search("[%s]" % _KANJI, text))


def _kata_to_hira(run: str) -> str:
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" and c not in "ヵヶ" else c for c in run)


def _katakana_mixed(text: str) -> str:
    if not _is_katakana_mixed(text):
        return text
    out: list[str] = []
    last = 0
    for m in _KATA_RUN.finditer(text):
        run = m.group(0)
        before = text[:m.start()]
        # 直前が（変えた）仮名なら、同じ連なりの続き。そうでなければ漢字・数字・英字・閉じ括弧のあと
        attached = bool(_BEFORE_PARTICLE.search("".join(out) + text[last:m.start()]))
        convert = False
        if attached:
            after_kanji = bool(re.search("[%s]$" % _KANJI, before))
            allowed = _PARTICLES + _ENDINGS if after_kanji else _PARTICLES
            convert = _tiles(run, allowed)
        out.append(text[last:m.start()])
        out.append(_kata_to_hira(run) if convert else run)
        last = m.end()
    out.append(text[last:])
    return "".join(out)


# ---- 歴史的仮名遣い ----
_I_ROW = "いきしちにひみりぎじびぴゐ"
_CONT = "てたつまられしなずぬのことにがもはをべやば、。"          # 「ふ」「いふ」の直後に活用の続きとして現れる仮名・句読点
_CONT_HI = "てたつまられしずぬこがをやばはもの、。"                    # 「ひ」（ひと・ひな・ひに は語頭の ひ の可能性があるので入れない）
_CONT_HE = "てばずぬたるられさせしま"                                  # 「へ」（助詞の へ の直後に来にくい仮名だけ。句読点は入れない）


def _history_kana(text: str) -> str:
    t = text.replace("ゐ", "い").replace("ゑ", "え")
    t = re.sub(r"ぢやう", "じょう", t)
    t = re.sub("([%s])やう" % _I_ROW, lambda m: m.group(1) + "ょう", t)
    t = t.replace("やう", "よう")
    for old, new in (("せう", "しょう"), ("てう", "ちょう"), ("れう", "りょう"), ("けう", "きょう"), ("へう", "ひょう"), ("めう", "みょう"),
                     ("べう", "びょう"), ("げう", "ぎょう"), ("ぜう", "じょう"), ("でう", "じょう")):
        t = t.replace(old, new)
    t = t.replace("だらう", "だろう").replace("さう", "そう")
    t = t.replace("くわん", "かん").replace("ぐわん", "がん")
    t = re.sub("(?<=[%s])ふ(?=[%s]|$)" % (_KANJI, _CONT), "う", t)
    t = re.sub("(?<=[%s])ひ(?=[%s]|$)" % (_KANJI, _CONT_HI), "い", t)
    t = re.sub("(?<=[%s])へ(?=[%s])" % (_KANJI, _CONT_HE), "え", t)
    t = re.sub("(?<=[%s])は(?=[れせざ])" % _KANJI, "わ", t)
    t = re.sub("(?<=[%s])は(?=ず(?:[にてしん、。]|$))" % _KANJI, "わ", t)
    t = re.sub("いふ(?=[%s]|$)" % _CONT, "いう", t)
    return t


def _compact(text: str) -> str:
    return _GAP.sub("", text)


def modernize_text(text: str) -> str:
    """表記の現代化（文字列だけを返す）。"""
    if not text:
        return ""
    t = _compact(text)
    t = _odori(t)
    t = to_shinjitai(t)
    t = _katakana_mixed(t)
    return _history_kana(t)


def modernize(text: str) -> dict:
    """表記の現代化。{"text": 現代語の層, "edits": [[原文の位置, 原文の字, 現代語の位置, 現代語の字], ...], "changed": 変えた箇所の数}。
    edits は revert で原文を戻すのに足りる（変えていない所は載せない）。"""
    modern = modernize_text(text or "")
    if modern == (text or ""):
        return {"text": modern, "edits": [], "changed": 0}
    sm = difflib.SequenceMatcher(None, text, modern, autojunk=False)
    edits = [[i1, text[i1:i2], j1, modern[j1:j2]] for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal"]
    return {"text": modern, "edits": edits, "changed": len(edits)}


def revert(modern: str, edits: list[list]) -> str:
    """現代語の層と edits から原文を戻す（可逆であることの確認と、画面の「原文」切り替えの検算に使う）。"""
    out = modern
    for _i, orig, j, new in sorted(edits, key=lambda e: e[2], reverse=True):
        out = out[:j] + orig + out[j + len(new):]
    return out
