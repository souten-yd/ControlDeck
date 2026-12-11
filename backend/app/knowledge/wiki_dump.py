"""Wikipedia（jawiki）のダンプから「概念の辞書」を作る変換の道具（計画 docs/PLAN-knowledge-atlas.md §14 の 1・2 番）。

流れ（段ごとに中間ファイルを残す。work ディレクトリは `/data2tb/archives/wikimedia/work/<名前>/`）:
  scan    SQL ダンプ（page・redirect・page_props・langlinks・categorylinks・linktarget）を **自前の字句解析で読む**（DB へ流し込まない・実行しない）。tables.pkl
  select  重点の根のカテゴリから、深さの上限つきでカテゴリの木をたどって記事を選ぶ。selected.pkl
  extract 記事の XML（bz2）を 2 本までの並列で読み、選んだ記事だけ冒頭の段落を取る。leads.jsonl
  build   別名（リダイレクト＋旧字体を新字体へ寄せた形）・英語版の題・QID・分野の候補・定義を 1 記事 1 行にまとめる。concepts.jsonl
  stats   選んだ数・分野ごとの数・旧用語の結び付けの試し。
  push    Noesis へ概念を冪等に送る（`--dry-run` は件数だけ。既定の宛先は本番を向けない）。

ダンプは信頼しない入力として扱う: SQL は INSERT の値の並びだけを正規表現で読み、他の文は見ない。展開物は work に置き、台本は
このリポジトリに置く。ライセンスは CC BY-SA 4.0（出典の URL と as_of を各概念が持つ。手元での利用に限る）。
"""
from __future__ import annotations

import bz2
import gzip
import html
import json
import os
import pickle
import re
import resource
import sys
import time
import unicodedata
from array import array
from collections import defaultdict, deque
from pathlib import Path
from typing import Iterator

from app.knowledge.kanjivar import to_shinjitai

DUMP_DATE = "20261201"
AS_OF = DUMP_DATE
LICENSE = "CC BY-SA 4.0"
DUMP_DIR = Path("/data2tb/archives/wikimedia/jawiki-20261201")
WORK_ROOT = Path("/data2tb/archives/wikimedia/work")
SITE = "https://ja.wikipedia.org/wiki/"


def dump_file(table: str) -> Path:
    return DUMP_DIR / f"jawiki-{DUMP_DATE}-{table}.sql.gz"


# ---------------------------------------------------------------- SQL ダンプの字句解析

_FIELD = rb"(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?|NULL|'(?:[^'\\]|\\.)*')"
_CREATE_COL = re.compile(rb"^\s+`(\w+)`\s+(\w+)")
_ESC = {b"n": "\n", b"r": "\r", b"t": "\t", b"0": "\0", b"b": "\b", b"Z": "\x1a"}
_UNESC = re.compile(rb"\\(.)", re.S)


def _unescape(raw: bytes) -> str:
    if b"\\" in raw:
        raw = _UNESC.sub(lambda m: _ESC.get(m.group(1), m.group(1).decode("latin1")).encode() if m.group(1) in _ESC else m.group(1), raw)
    return raw.decode("utf-8", "replace")


def table_columns(table: str) -> list[tuple[str, str]]:
    """CREATE TABLE の列（名前, 型）。新旧どちらの形でも、ダンプ自身の宣言に合わせる（categorylinks が linktarget 経由かどうかもここで分かる）。"""
    cols: list[tuple[str, str]] = []
    with gzip.open(dump_file(table), "rb") as fh:
        inside = False
        for line in fh:
            if line.startswith(b"CREATE TABLE"):
                inside = True
                continue
            if inside:
                m = _CREATE_COL.match(line)
                if m:
                    cols.append((m.group(1).decode(), m.group(2).decode().lower()))
                elif line.lstrip().startswith((b"PRIMARY", b"UNIQUE", b"KEY", b")")):
                    break
            if line.startswith(b"INSERT INTO"):
                break
    return cols


def read_rows(table: str, stats: dict | None = None) -> Iterator[tuple]:
    """INSERT 文の値の並びを 1 行ずつ返す（数値は int・float、NULL は None、文字列は str）。値だけを読み、SQL としては実行しない。
    1 行でも形が合わなければ例外にする（黙って読み落とさない）。stats があれば rows（読んだ行数）を足す。"""
    cols = table_columns(table)
    if not cols:
        raise ValueError(f"{table}: CREATE TABLE が読めません")
    n = len(cols)
    row_re = re.compile(rb"\(" + rb",".join([_FIELD] * n) + rb"\)")
    rows = 0
    with gzip.open(dump_file(table), "rb") as fh:
        for line in fh:
            if line.startswith(b"INSERT INTO"):
                pos = line.index(b" VALUES") + 7
                while pos < len(line) and line[pos:pos + 1] in b" \n":
                    pos += 1
            elif line.startswith(b"("):
                pos = 0
            else:
                continue
            end = len(line.rstrip(b"\r\n"))
            while pos < end:
                m = row_re.match(line, pos)
                if m is None:
                    raise ValueError(f"{table}: 読めない行があります: {line[pos:pos + 120]!r}")
                vals = []
                for raw in m.groups():
                    if raw == b"NULL":
                        vals.append(None)
                    elif raw[:1] == b"'":
                        vals.append(_unescape(raw[1:-1]))
                    elif b"." in raw or b"e" in raw or b"E" in raw:
                        vals.append(float(raw))
                    else:
                        vals.append(int(raw))
                rows += 1
                yield tuple(vals)
                pos = m.end()
                if pos < end and line[pos:pos + 1] in b",;":
                    pos += 1
                elif pos < end:
                    raise ValueError(f"{table}: 行の区切りが不正です: {line[pos:pos + 60]!r}")
    if stats is not None:
        stats["rows"] = stats.get("rows", 0) + rows


def _u(s: str) -> str:
    """ページ名の下線を空白へ（MediaWiki の保存形 → 表示形）。"""
    return s.replace("_", " ")


# ---------------------------------------------------------------- scan

def scan(work: Path, log=print) -> dict:
    """SQL ダンプの 6 表を読み、後の段が使う小さな表にまとめる。"""
    t0 = time.time()
    out: dict = {"as_of": AS_OF}
    ns0: dict[int, str] = {}
    ns14: dict[int, str] = {}
    is_redir: set[int] = set()
    cnt: dict = {}
    cols = [c for c, _ in table_columns("page")]
    ix = {c: i for i, c in enumerate(cols)}
    for r in read_rows("page", cnt):
        ns = r[ix["page_namespace"]]
        if ns == 0:
            ns0[r[ix["page_id"]]] = _u(r[ix["page_title"]])
            if r[ix["page_is_redirect"]]:
                is_redir.add(r[ix["page_id"]])
        elif ns == 14:
            ns14[r[ix["page_id"]]] = _u(r[ix["page_title"]])
    log(f"page: {cnt['rows']:,} 行 ns0={len(ns0):,} ns14={len(ns14):,} redirect={len(is_redir):,} ({time.time() - t0:.0f}s)")
    out["page_rows"] = cnt["rows"]

    cols = [c for c, _ in table_columns("redirect")]
    ix = {c: i for i, c in enumerate(cols)}
    redirect: dict[int, str] = {}      # 別名のページ id → 行き先（ns0 の題）。節への転送（rd_fragment あり）は別の概念なので入れない
    for r in read_rows("redirect"):
        if r[ix["rd_namespace"]] == 0 and not r[ix["rd_interwiki"]] and not r[ix["rd_fragment"]]:
            redirect[r[ix["rd_from"]]] = _u(r[ix["rd_title"]])
    log(f"redirect: {len(redirect):,} ({time.time() - t0:.0f}s)")

    qid: dict[int, str] = {}
    cols = [c for c, _ in table_columns("page_props")]
    ix = {c: i for i, c in enumerate(cols)}
    for r in read_rows("page_props"):
        if r[ix["pp_propname"]] == "wikibase_item" and r[ix["pp_page"]] in ns0:
            qid[r[ix["pp_page"]]] = r[ix["pp_value"]]
    log(f"wikibase_item: {len(qid):,} ({time.time() - t0:.0f}s)")

    en: dict[int, str] = {}
    cols = [c for c, _ in table_columns("langlinks")]
    ix = {c: i for i, c in enumerate(cols)}
    for r in read_rows("langlinks"):
        if r[ix["ll_lang"]] == "en" and r[ix["ll_from"]] in ns0:
            en[r[ix["ll_from"]]] = r[ix["ll_title"]]
    log(f"langlinks en: {len(en):,} ({time.time() - t0:.0f}s)")

    cols = [c for c, _ in table_columns("linktarget")]
    ix = {c: i for i, c in enumerate(cols)}
    lt14: dict[int, str] = {}
    for r in read_rows("linktarget"):
        if r[ix["lt_namespace"]] == 14:
            lt14[r[ix["lt_id"]]] = _u(r[ix["lt_title"]])
    log(f"linktarget ns14: {len(lt14):,} ({time.time() - t0:.0f}s)")

    cols = [c for c, _ in table_columns("categorylinks")]
    ix = {c: i for i, c in enumerate(cols)}
    out["categorylinks_columns"] = cols
    if "cl_target_id" not in ix:
        raise ValueError(f"categorylinks が linktarget 経由の形ではありません: {cols}")
    sub_parent: list[str] = []      # subcat の辺（親のカテゴリ題, 子のカテゴリ題）
    sub_child: list[str] = []
    page_from = array("I")
    page_cat = array("I")      # ns0 の記事 × カテゴリ（linktarget の id）
    cnt = {}
    for r in read_rows("categorylinks", cnt):
        typ, frm, tgt = r[ix["cl_type"]], r[ix["cl_from"]], r[ix["cl_target_id"]]
        if typ == "subcat":
            if frm in ns14 and tgt in lt14:
                sub_parent.append(lt14[tgt])
                sub_child.append(ns14[frm])
        elif typ == "page" and frm in ns0 and frm not in is_redir and tgt in lt14:
            page_from.append(frm)
            page_cat.append(tgt)
    log(f"categorylinks: {cnt['rows']:,} 行 subcat={len(sub_parent):,} ns0 記事×カテゴリ={len(page_from):,} ({time.time() - t0:.0f}s)")
    out["categorylinks_rows"] = cnt["rows"]
    out.update(ns0=ns0, is_redir=is_redir, redirect=redirect, qid=qid, en=en, lt14=lt14, sub_parent=sub_parent, sub_child=sub_child,
               page_from=page_from, page_cat=page_cat)
    with open(work / "tables.pkl", "wb") as fh:
        pickle.dump(out, fh, protocol=pickle.HIGHEST_PROTOCOL)
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out


def peak_rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


# ---------------------------------------------------------------- wikitext → 冒頭の段落

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_REF = re.compile(r"<ref\b[^>]*?/>|<ref\b[^>]*>.*?</ref>", re.S | re.I)
_BLOCK_TAGS = re.compile(r"<(math|gallery|source|syntaxhighlight|code|pre|nowiki|score|timeline|imagemap|noinclude|includeonly)\b[^>]*>.*?</\1>", re.S | re.I)
_TAG = re.compile(r"</?[a-zA-Z][^>]*>")
_TPL = re.compile(r"\{\{[^{}]*\}\}")
_TABLE = re.compile(r"\{\|.*?\|\}", re.S)
_FILE_LINE = re.compile(r"^\s*\[\[(?:ファイル|画像|File|Image|Media|メディア)\s*:.*$", re.M | re.I)
_LINK = re.compile(r"\[\[(?:[^\[\]|]*\|)?([^\[\]|]*)\]\]")
_EXTLINK = re.compile(r"\[(?:https?:)?//\S+(?:\s+([^\]]*))?\]")
_QUOTES = re.compile(r"'{2,5}")
_LANG_TPL = re.compile(r"^(?:lang(?:-[a-z]+)?|en|lang-en-short)$", re.I)
_EMPTY_PAREN = re.compile(r"[（(][\s、,，;；]*[）)]")
_SPACE = re.compile(r"[ \t　]+")


def _tpl_repl(m: re.Match) -> str:
    """テンプレートは基本的に捨てる。ただし言語表記（{{lang|en|x}}・{{lang-en|x}}）は中身の語だけ残す（定義に英語名が入る）。"""
    body = m.group(0)[2:-2]
    parts = body.split("|")
    name = parts[0].strip().lower()
    if name == "lang" and len(parts) >= 3:
        return parts[2].strip()
    if name.startswith("lang-") and len(parts) >= 2 and "=" not in parts[1]:
        return parts[1].strip()
    return ""


def clean_wikitext(text: str) -> str:
    """wikitext の素朴な除去: コメント・参照・テンプレート・表・ファイル行・リンクの記法・強調・HTML タグ。"""
    t = _COMMENT.sub("", text)
    t = _REF.sub("", t)
    t = _BLOCK_TAGS.sub("", t)
    t = _TABLE.sub("", t)
    for _ in range(12):
        t2 = _TPL.sub(_tpl_repl, t)
        if t2 == t:
            break
        t = t2
    t = re.sub(r"\{\{|\}\}", "", t)
    t = _FILE_LINE.sub("", t)
    t = _LINK.sub(r"\1", t)
    t = _EXTLINK.sub(lambda m: m.group(1) or "", t)
    t = _QUOTES.sub("", t)
    t = _TAG.sub("", t)
    t = html.unescape(t)
    t = _EMPTY_PAREN.sub("", t)
    return t


def lead_paragraph(wikitext: str, max_chars: int = 700) -> str:
    """記事の冒頭の段落（最初の見出しより前の、本文らしい最初の段落）。無ければ ""。"""
    head = re.split(r"^==", wikitext, maxsplit=1, flags=re.M)[0]
    cleaned = clean_wikitext(head)
    for para in re.split(r"\n\s*\n|\n", cleaned):
        p = _SPACE.sub(" ", para).strip()
        if len(p) < 20 or p[0] in "|*#:;!=_<>{}" or p.startswith(("Category:", "カテゴリ:")):
            continue
        return p[:max_chars]
    return ""


def definition_of(lead: str, max_chars: int = 260) -> str:
    """冒頭の段落の先頭 1〜2 文（句点で区切る。長ければ 1 文）。"""
    if not lead:
        return ""
    sents = re.findall(r"[^。]+。?", lead)
    out = ""
    for s in sents[:2]:
        if out and len(out) + len(s) > max_chars:
            break
        out += s
    return out[:max_chars].strip()


# ---------------------------------------------------------------- 記事の XML（bz2 multistream）

def _index_offsets(index_path: Path) -> list[int]:
    offs: set[int] = set()
    with bz2.open(index_path, "rt", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            offs.add(int(line.split(":", 1)[0]))
    return sorted(offs)


def _stream_pages(path: Path, start: int, end: int | None) -> Iterator[bytes]:
    """multistream の [start, end) の範囲（境界は stream の先頭）を展開し、<page>…</page> を 1 つずつ返す。メモリは 1 つのバッファ分。"""
    with open(path, "rb") as fh:
        fh.seek(start)
        pos = start
        buf = b""
        dec = bz2.BZ2Decompressor()
        while True:
            if end is not None and pos >= end:
                return
            chunk = fh.read(1 << 20)
            if not chunk:
                return
            while chunk:
                buf += dec.decompress(chunk)
                ended = dec.eof
                if ended:
                    used = len(chunk) - len(dec.unused_data)
                    chunk = dec.unused_data
                    dec = bz2.BZ2Decompressor()
                else:
                    used, chunk = len(chunk), b""
                pos += used
                while True:
                    a = buf.find(b"<page>")
                    if a < 0:
                        buf = buf[-6:]
                        break
                    e = buf.find(b"</page>", a)
                    if e < 0:
                        buf = buf[a:]
                        break
                    yield buf[a:e + 7]
                    buf = buf[e + 7:]
                if ended and end is not None and pos >= end:
                    return


def extract_range(args: tuple) -> tuple[int, int]:
    """1 つの範囲を読み、選んだ記事（id が wanted にあるもの）の冒頭を out（jsonl）へ書く。(読んだ頁数, 書いた数)。"""
    xml_path, start, end, wanted_path, out_path = args
    import xml.etree.ElementTree as ET

    wanted = pickle.load(open(wanted_path, "rb"))
    seen = wrote = 0
    id_re = re.compile(rb"<id>(\d+)</id>")
    with open(out_path, "w", encoding="utf-8") as out:
        for blk in _stream_pages(Path(xml_path), start, end):
            seen += 1
            m = id_re.search(blk, 0, 600)
            if not m or int(m.group(1)) not in wanted:
                continue
            try:
                el = ET.fromstring(blk)
            except ET.ParseError:
                continue
            if el.findtext("ns") != "0" or el.find("redirect") is not None:
                continue
            rev = el.find("revision")
            text = rev.findtext("text") if rev is not None else ""
            lead = lead_paragraph(text or "")
            out.write(json.dumps({"id": int(m.group(1)), "lead": lead, "rev": rev.findtext("id") if rev is not None else ""}, ensure_ascii=False) + "\n")
            wrote += 1
    return seen, wrote


# ---------------------------------------------------------------- select（カテゴリの木から記事を選ぶ）

# 根のカテゴリの表: 分野の候補（Noesis atlas の分野・小分野の符号）→ (根のカテゴリ, 深さの上限, 理由)。重点の 9 分野（計画 §15）と、その外の自然科学・工学（深さ 2 の浅い取り）。
# カテゴリ名は 2026-12-01 のダンプで存在を確かめたもの（接頭辞「Category:」は付けない）。深さ 0 = 根そのもの。
FOCUS = ("software", "math", "electrical_electronics", "electromagnetism", "thermal", "fluid", "aerodynamics", "mechanics", "structure")
ROOTS: dict[str, dict] = {
    "software": {"field": "electrical.information_engineering", "depth": 2, "focus": True,
                 "roots": ["ソフトウェア工学", "ソフトウェア開発", "プログラミング言語", "アルゴリズム", "データ構造", "計算機科学", "オペレーティングシステム", "データベース", "コンピュータネットワーク", "プログラミング"],
                 "why": "計算機・プログラムの概念の本体。『ソフトウェア』『コンピュータ』は個別の製品・企業が多いので根にしない"},
    "math": {"field": "math.mathematics", "depth": 2, "focus": True,
             "roots": ["数学", "数学の分野", "代数学", "解析学", "幾何学", "数論", "数理論理学", "確率論", "統計学", "離散数学", "微分積分学", "線型代数学", "数値解析", "集合論", "数学の定理"],
             "why": "数学の分野の木。定理・概念の名前が記事の題になる"},
    "electrical_electronics": {"field": "electrical.electrical_electronics", "depth": 2, "focus": True,
                               "roots": ["電気工学", "電子工学", "電気回路", "電力工学", "電子部品", "半導体", "電気機器", "電力機器", "発電機", "発電", "送電"],
                               "why": "電力・回路・機器・電子。旧用語（變壓器・感應電動機）の橋になる"},
    "electromagnetism": {"field": "physics.electromagnetism", "depth": 2, "focus": True, "roots": ["電磁気学", "電磁波", "電気理論"], "why": "電場・磁場・電磁波・電気の理論"},
    "thermal": {"field": "physics.thermal", "depth": 2, "focus": True, "roots": ["熱力学", "伝熱", "熱工学", "熱機関", "内燃機関", "蒸気機関"], "why": "熱力学・伝熱・熱機関"},
    "fluid": {"field": "mechanical.fluid", "depth": 2, "focus": True, "roots": ["流体力学", "流体機械"], "why": "流れの力学・流体機械"},
    "aerodynamics": {"field": "mechanical.aerospace", "depth": 2, "focus": True, "roots": ["空気力学", "航空工学", "航空宇宙工学"], "why": "翼まわりの流れ・飛行機・ロケット（記事は少ないので浅く）"},
    "mechanics": {"field": "mechanical.mechanics", "depth": 2, "focus": True, "roots": ["力学", "古典力学", "固体力学", "連続体力学", "機械要素", "材料力学"], "why": "力と運動・材料の強さ・機械要素"},
    "structure": {"field": "civil_arch.structure", "depth": 2, "focus": True, "roots": ["構造力学", "構造工学", "建築構造", "耐震工学"], "why": "骨組み・建物・橋の強さと変形"},
    # 重点の外の自然科学・工学（浅く取る。計画 §15: 外は書誌が中心。ここは辞書として名前を結ぶのが目的）
    "other_physics": {"field": "physics.basics", "depth": 2, "focus": False, "roots": ["物理学", "量子力学", "光学", "音響学", "原子物理学", "素粒子物理学", "物性物理学"], "why": "物理学の他の分野"},
    "other_chemistry": {"field": "chemistry", "depth": 2, "focus": False, "roots": ["化学"], "why": "化学"},
    "other_earth_astro": {"field": "earth_astro", "depth": 1, "focus": False, "roots": ["天文学", "地球科学"], "why": "天文・地球科学"},
    "other_materials": {"field": "materials", "depth": 2, "focus": False, "roots": ["材料工学"], "why": "材料"},
    "other_engineering": {"field": "mechanical", "depth": 1, "focus": False, "roots": ["機械工学", "制御工学", "通信工学", "土木工学", "情報理論", "情報工学"], "why": "機械・制御・通信・土木・情報の周辺"},
}
HUB_MAX_CHILDREN = 150      # 子カテゴリがこれより多い（根以外の）カテゴリは広がりすぎなので、その先へはたどらない
# 人物・組織・歴史・地域・作品などの分類は、概念ではない記事を連れてくるので、たどらない・記事も選ばない
EXCLUDE_CAT = re.compile(
    r"(^|の)(日本|アメリカ(合衆国)?|中国|ドイツ|フランス|イギリス|ソビエト連邦|ロシア|イタリア|韓国|台湾|各国)(の|$)|各国|国別|年代|出身|人物|者$|者の|[^子]家$|技術者|研究者|科学者|"
    r"企業|会社|メーカー|ブランド|賞$|受賞|団体|組織|研究所|大学|学会|作品|登場|歴史|史$|年表|スタブ|テンプレート|一覧|ウィキ|曖昧|削除|画像|ファイル|"
    r"リダイレクト|雑誌|書籍|文献|映画|ゲーム|アニメ|漫画|玩具|音楽|架空|フィクション|事故|事件|災害|論争|批判|訴訟|特許|規格|標準|"
    r"[0-9０-９]{3,4}年|世紀|生まれ|没|^Category|"
    # 個別の機体・機械・天体・建物・製品（概念ではなく実例）の分類
    r"エンジン|機関車|航空機|旅客機|戦闘機|ヘリコプター|自動車|オートバイ|ロケット|人工衛星|探査機|宇宙機|宇宙船|小惑星|恒星|銀河|星雲|星座|彗星|系外惑星|"
    r"城|教会|寺院|神社|宮殿|橋$|橋梁$|ダム$|ビル$|タワー|競技場|空港|鉄道|軍用|兵器|艦|ソフトウェア製品|フリーソフトウェア|商用ソフトウェア|アプリケーション|ウェブサービス|サイト$|ウェブ")
PERSON_PAGE_CAT = re.compile(r"生$|没$|人物|学者|技術者|研究者|発明家|科学者|数学者|物理学者|エンジニア|プログラマ|関係者|曖昧さ回避|^Template")


# 題で分かる組織・出来事（カテゴリで落ちなかった分）
ORG_TITLE = re.compile(r"(学会|研究所|研究院|研究センター|大学|協会|株式会社|有限会社|製作所|事件$|事故$|賞$|選手権|大会$|規格$|条約$|訴訟|サーバー$|攻略|テロ)")
CORE_DEPTH = 1      # 深さ 0〜1 は「核」（精度が高い）。2 は「広め」（カテゴリが緩く、実例・製品・組織が混じる。評価で別に数える）


def select_articles(tables: dict, log=print) -> dict:
    """カテゴリの木を根から深さの上限つきで（幅優先・循環は訪問済みで止める・ハブは広げない）たどり、記事に分野の候補を付ける。
    戻り値: {"articles": {page_id: [(domain, depth), ...]}, "per_domain": {...}, "categories": {domain: n}, "stats": {...}}。"""
    kids: dict[str, list[str]] = defaultdict(list)
    for p, c in zip(tables["sub_parent"], tables["sub_child"]):
        kids[p].append(c)
    all_cats = set(kids) | set(tables["sub_child"])
    reached: dict[str, dict[str, int]] = {}      # 分野 → {カテゴリ名: 深さ}
    missing: list[str] = []
    for dom, spec in ROOTS.items():
        dist: dict[str, int] = {}
        q: deque[tuple[str, int]] = deque()
        for r in spec["roots"]:
            if r not in all_cats:
                missing.append(r)
                continue
            dist[r] = 0
            q.append((r, 0))
        while q:
            c, d = q.popleft()
            if d >= spec["depth"]:
                continue
            ch = kids.get(c, ())
            if d > 0 and len(ch) > HUB_MAX_CHILDREN:
                continue      # ハブは広げない（根の直下の記事は残す）
            for k in ch:
                if k in dist or EXCLUDE_CAT.search(k):
                    continue
                dist[k] = d + 1
                q.append((k, d + 1))
        reached[dom] = dist
        log(f"  {dom}: カテゴリ {len(dist):,}")
    lt = tables["lt14"]
    cat_dom: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for dom, dist in reached.items():
        for c, d in dist.items():
            cat_dom[c].append((dom, d))
    person_ids = {i for i, t in lt.items() if PERSON_PAGE_CAT.search(t)}
    ns0 = tables["ns0"]
    best: dict[int, dict[str, int]] = {}
    banned: set[int] = set()
    for pid, cid in zip(tables["page_from"], tables["page_cat"]):
        if cid in person_ids:
            banned.add(pid)
            continue
        hit = cat_dom.get(lt[cid])
        if hit:
            cur = best.setdefault(pid, {})
            for dom, d in hit:
                if d < cur.get(dom, 99):
                    cur[dom] = d
    order = {d: i for i, d in enumerate(ROOTS)}
    articles: dict[int, list[tuple[str, int]]] = {}
    dropped = defaultdict(int)
    for pid, doms in best.items():
        title = ns0.get(pid, "")
        if pid in banned:
            dropped["person_or_disambig"] += 1
        elif ORG_TITLE.search(title):
            dropped["org_or_event_title"] += 1
        elif title.startswith("一覧") or "一覧" in title[-4:] or title.endswith(("の一覧", "の年表")):
            dropped["list"] += 1
        else:
            articles[pid] = sorted(doms.items(), key=lambda x: (x[1], order[x[0]]))
    per_domain: dict[str, dict] = {}
    for dom in ROOTS:
        mine = [a for a in articles.values() if a[0][0] == dom]      # 主の分野（最も浅い）
        anyd = [a for a in articles.values() if any(d == dom for d, _ in a)]
        per_domain[dom] = {"primary": len(mine), "candidate": len(anyd), "categories": len(reached[dom])}
    stats = {"articles": len(articles), "dropped": dict(dropped), "missing_roots": missing}
    log(f"選んだ記事: {len(articles):,}（落とした {dict(dropped)}、見つからない根 {missing}）")
    return {"articles": articles, "per_domain": per_domain, "stats": stats, "reached_counts": {d: len(v) for d, v in reached.items()}}


# ---------------------------------------------------------------- extract（2 本までの並列）

def extract(work: Path, xml_path: Path | None = None, workers: int = 2, log=print) -> dict:
    """選んだ記事の冒頭を leads-N.jsonl に書く。索引の stream 境界で範囲を等分し、workers（最大 2）で読む。"""
    import multiprocessing as mp

    workers = max(1, min(2, workers))
    xml_path = xml_path or DUMP_DIR / f"jawiki-{DUMP_DATE}-pages-articles-multistream.xml.bz2"
    sel = pickle.load(open(work / "selected.pkl", "rb"))
    wanted_path = work / "wanted.pkl"
    with open(wanted_path, "wb") as fh:
        pickle.dump(set(sel["articles"]), fh)
    offs = _index_offsets(DUMP_DIR / f"jawiki-{DUMP_DATE}-pages-articles-multistream-index.txt.bz2")
    size = xml_path.stat().st_size
    cuts = [offs[len(offs) * i // workers] for i in range(workers)] + [None]
    jobs = [(str(xml_path), cuts[i], cuts[i + 1], str(wanted_path), str(work / f"leads-{i}.jsonl")) for i in range(workers)]
    log(f"extract: streams={len(offs):,} 範囲={[(a, b) for _, a, b, *_ in jobs]} size={size:,}")
    if workers == 1:
        res = [extract_range(jobs[0])]
    else:
        with mp.get_context("fork").Pool(workers) as pool:
            res = pool.map(extract_range, jobs, chunksize=1)
    seen = sum(r[0] for r in res)
    wrote = sum(r[1] for r in res)
    log(f"extract: 読んだ頁 {seen:,} 書いた {wrote:,}")
    return {"pages_seen": seen, "leads": wrote, "wanted": len(sel["articles"])}


# ---------------------------------------------------------------- build（概念の辞書の JSONL）

def article_url(title: str) -> str:
    from urllib.parse import quote

    return SITE + quote(title.replace(" ", "_"), safe="/:()_,")


def fold_forms(name: str) -> str:
    """旧字体を新字体へ寄せた形（変わらなければ同じ文字列）。"""
    return to_shinjitai(unicodedata.normalize("NFKC", name))


def build(work: Path, log=print) -> dict:
    """tables.pkl・selected.pkl・leads-*.jsonl から concepts.jsonl（1 記事 1 行）を作る。"""
    t = pickle.load(open(work / "tables.pkl", "rb"))
    sel = pickle.load(open(work / "selected.pkl", "rb"))
    leads: dict[int, dict] = {}
    for p in sorted(work.glob("leads-*.jsonl")):
        for line in open(p, encoding="utf-8"):
            d = json.loads(line)
            leads[d["id"]] = d
    ns0 = t["ns0"]
    by_title = {ns0[p]: p for p in sel["articles"]}
    aliases: dict[int, list[str]] = defaultdict(list)
    for src, dst in t["redirect"].items():
        pid = by_title.get(dst)
        if pid is not None and src in ns0 and ns0[src] != dst:
            aliases[pid].append(ns0[src])
    n = 0
    with open(work / "concepts.jsonl", "w", encoding="utf-8") as out:
        for pid, doms in sorted(sel["articles"].items()):
            title = ns0[pid]
            names: list[str] = []
            seen = {title}
            redirects = sorted(set(aliases.get(pid, [])) - {title})
            for a in [title] + redirects:      # 旧字体を新字体へ寄せた形も別名にする（問いの側も同じ寄せを通る）。題の寄せた形を先頭に
                for form in (a, fold_forms(a)):
                    if form not in seen:
                        names.append(form)
                        seen.add(form)
            names = names[:MAX_ALIASES]      # 単位の表記ゆれなど、別名が数百ある記事は先頭だけ（Noesis の受け口の上限 60 の内側）
            lead = leads.get(pid, {}).get("lead", "")
            rec = {"page_id": pid, "title": title, "aliases": names, "en_title": t["en"].get(pid, ""), "qid": t["qid"].get(pid, ""),
                   "fields": [ROOTS[d]["field"] for d, _ in doms], "domains": [{"domain": d, "depth": dep} for d, dep in doms],
                   "depth": doms[0][1], "definition": definition_of(lead), "as_of": AS_OF, "license": LICENSE, "source_url": article_url(title),
                   "revision": leads.get(pid, {}).get("rev", "")}
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    log(f"build: {n:,} 概念 → {work / 'concepts.jsonl'}")
    return {"concepts": n}


# ---------------------------------------------------------------- stats・旧用語の試し

# 旧用語（旧字体・旧い言い方）→ 受け入れる現行の題。範囲は重点の分野の旧い資料（戦前の工学書）に出る語。
LEGACY_TESTS: list[tuple[str, tuple[str, ...]]] = [
    ("變壓器", ("変圧器",)), ("感應電動機", ("誘導電動機", "感応電動機")), ("瓦斯", ("ガス", "気体")), ("瓦斯機関", ("ガスエンジン", "ガス機関", "内燃機関")),
    ("蒸汽", ("蒸気",)), ("發電機", ("発電機",)), ("電氣", ("電気",)), ("鐵", ("鉄",)), ("壓力", ("圧力",)), ("熱傳導", ("熱伝導",)),
    ("眞空管", ("真空管",)), ("變電所", ("変電所",)), ("磁氣", ("磁気",)), ("電壓", ("電圧",)), ("蒸汽機關", ("蒸気機関",)), ("發電所", ("発電所",)),
    ("函數", ("関数",)), ("三角函數", ("三角関数",)), ("熱力學", ("熱力学",)), ("流體", ("流体",)), ("彈性", ("弾性",)), ("應力", ("応力",)),
    ("衝擊波", ("衝撃波",)), ("蓄電器", ("コンデンサ", "コンデンサー")), ("汽罐", ("ボイラー",)), ("發動機", ("エンジン", "内燃機関", "原動機")),
]


def _key(s: str) -> str:
    from app.knowledge import kanjivar  # noqa: F401

    return "".join(ch for ch in unicodedata.normalize("NFKC", to_shinjitai(s)).casefold() if ch.isalnum())


def legacy_eval(concepts_path: Path) -> dict:
    """旧用語を、別名（リダイレクト）と字体の寄せだけで概念に結べるかを測る。hit は正しい概念に当たった数、found は何かに当たった数。"""
    index: dict[str, list[str]] = defaultdict(list)
    with open(concepts_path, encoding="utf-8") as fh:
        for line in fh:
            c = json.loads(line)
            for name in [c["title"]] + c["aliases"]:
                index[_key(name)].append(c["title"])
    rows = []
    for q, ok in LEGACY_TESTS:
        got = sorted(set(index.get(_key(q), [])))
        rows.append({"query": q, "expected": list(ok), "got": got[:5], "hit": any(g in ok or g.split(" (")[0] in ok for g in got), "found": bool(got)})
    return {"n": len(rows), "hit": sum(r["hit"] for r in rows), "found": sum(r["found"] for r in rows), "rows": rows}


def stats(work: Path) -> dict:
    """選んだ数・分野ごとの数・深さの内訳・QID/英題/定義の有無・別名の数・旧用語の試し。"""
    per: dict[str, dict] = {d: {"primary": 0, "candidate": 0, "core": 0} for d in ROOTS}
    n = qid = en = defi = alias_total = core = 0
    sizes = []
    with open(work / "concepts.jsonl", encoding="utf-8") as fh:
        for line in fh:
            c = json.loads(line)
            n += 1
            qid += bool(c["qid"])
            en += bool(c["en_title"])
            defi += bool(c["definition"])
            alias_total += len(c["aliases"])
            core += c["depth"] <= CORE_DEPTH
            for i, d in enumerate(c["domains"]):
                per[d["domain"]]["candidate"] += 1
                per[d["domain"]]["primary"] += i == 0
                per[d["domain"]]["core"] += d["depth"] <= CORE_DEPTH
    files = {p.name: p.stat().st_size for p in work.iterdir() if p.is_file()}
    return {"concepts": n, "core_depth_le1": core, "with_qid": qid, "with_en": en, "with_definition": defi, "aliases": alias_total, "per_domain": per, "files": files,
            "legacy": legacy_eval(work / "concepts.jsonl")}


# ---------------------------------------------------------------- push（Noesis へ冪等に）

BATCH = 500
MAX_ALIASES = 50


def iter_concepts(work: Path, max_depth: int = CORE_DEPTH) -> Iterator[dict]:
    with open(work / "concepts.jsonl", encoding="utf-8") as fh:
        for line in fh:
            c = json.loads(line)
            if c["depth"] <= max_depth:
                yield c


def push(work: Path, *, max_depth: int = CORE_DEPTH, dry_run: bool = True, call=None, limit: int = 0, log=print) -> dict:
    """概念を 500 件ずつ POST /atlas/concepts/bulk へ送る。call(method, path, json_body=...) は送り先（試験では模擬）。dry_run は件数だけ。
    本番（保存した連携）へは、呼び出し側が明示したときだけ（CLI の --production）。"""
    total = {"rows": 0, "batches": 0, "created": 0, "linked": 0, "updated": 0, "aliases_added": 0, "skipped": 0, "aliases": 0}
    batch: list[dict] = []

    def flush() -> None:
        if not batch:
            return
        total["batches"] += 1
        if not dry_run:
            res = call("POST", "/atlas/concepts/bulk", json_body={"concepts": list(batch)})
            for k in ("created", "linked", "updated", "aliases_added"):
                total[k] += int(res.get(k, 0))
            total["skipped"] += len(res.get("skipped", []))
        batch.clear()

    for c in iter_concepts(work, max_depth):
        if limit and total["rows"] >= limit:
            break
        total["rows"] += 1
        total["aliases"] += len(c["aliases"])
        batch.append({k: c[k] for k in ("title", "aliases", "qid", "en_title", "definition", "source_url", "as_of", "license", "fields")} | {"page_id": c["page_id"]})
        if len(batch) >= BATCH:
            flush()
            if total["batches"] % 20 == 0:
                log(f"  {total['rows']:,} 件")
    flush()
    return total


# ---------------------------------------------------------------- CLI

def _new_work(name: str | None) -> Path:
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    w = WORK_ROOT / (name or time.strftime("run-%Y%m%d-%H%M%S"))
    w.mkdir(parents=True, exist_ok=True)
    return w


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="wiki-concepts", description="jawiki のダンプから概念の辞書を作り、Noesis へ送る")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="scan → select → extract → build（作業は WORK_ROOT/<name>/）")
    b.add_argument("--work", help="作業ディレクトリの名前（既定は日時）。既に scan 済みなら --from で途中から")
    b.add_argument("--from", dest="start", choices=["scan", "select", "extract", "build"], default="scan")
    b.add_argument("--workers", type=int, default=2)
    s = sub.add_parser("stats", help="選んだ数・分野ごとの数・旧用語の試し")
    s.add_argument("--work", required=True)
    p = sub.add_parser("push", help="Noesis へ概念を送る（--dry-run は件数だけ）")
    p.add_argument("--work", required=True)
    p.add_argument("--max-depth", type=int, default=CORE_DEPTH, help="分野の木の深さの上限（既定 1 = 核）。2 は広め（ノイズが増える）")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--url", help="試験用の Noesis の URL（--token-env と一緒に）")
    p.add_argument("--token-env", help="連携の鍵を入れた環境変数の名前")
    p.add_argument("--production", action="store_true", help="つないだ本番の Noesis へ送る（司令塔だけが使う）")
    p.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)
    if os.nice(0) < 19:
        os.nice(19 - os.nice(0))      # 重い処理は nice 19

    if a.cmd == "build":
        work = _new_work(a.work)
        t0 = time.time()
        steps = ["scan", "select", "extract", "build"]
        for step in steps[steps.index(a.start):]:
            ts = time.time()
            if step == "scan":
                scan(work)
            elif step == "select":
                tables = pickle.load(open(work / "tables.pkl", "rb"))
                res = select_articles(tables)
                with open(work / "selected.pkl", "wb") as fh:
                    pickle.dump(res, fh)
                (work / "select-stats.json").write_text(json.dumps({"per_domain": res["per_domain"], "stats": res["stats"]}, ensure_ascii=False, indent=1), encoding="utf-8")
            elif step == "extract":
                extract(work, workers=a.workers)
            else:
                build(work)
            print(f"[{step}] {time.time() - ts:.0f}s peak_rss={peak_rss_mb():.0f}MB", flush=True)
        print(json.dumps({"work": str(work), "elapsed_s": round(time.time() - t0), "peak_rss_mb_self": round(peak_rss_mb())}, ensure_ascii=False))
        return 0
    work = Path(a.work) if "/" in a.work else WORK_ROOT / a.work
    if a.cmd == "stats":
        print(json.dumps(stats(work), ensure_ascii=False, indent=1))
        return 0
    call = None
    if not a.dry_run:
        from app.news import hub_link

        if a.url:
            token = os.environ.get(a.token_env or "")
            if not token:
                print("環境変数に鍵がありません", file=sys.stderr)
                return 2
            url = hub_link.normalize_url(a.url)

            def call(method, path, **kw):  # noqa: E306
                return hub_link.call(method, path, url=url, token=token, **kw)
        elif a.production:
            call = hub_link.call
        else:
            print("宛先がありません。--dry-run、--url と --token-env（試験）、--production（本番・司令塔だけ）のどれかを指定してください", file=sys.stderr)
            return 2
    print(json.dumps(push(work, max_depth=a.max_depth, dry_run=a.dry_run, call=call, limit=a.limit), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
