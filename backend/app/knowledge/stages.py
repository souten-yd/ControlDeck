"""段の版の記録（取り込みの統廃合 段 2・棚卸し 10.2 / D11）。

文書ごとに「どの版の読み（parser）・分割（splitter＋大きさ）・埋め込み（モデル）・方針（policy）で作ったか」と各段の完了印を
doc_stages 表に持つ。書くのは入口（intake.write が文書と同じトランザクション）だけ。
版が変わったら、変わった段以降だけを rebuild が選べる（``rebuild --changed-only``）。記録の無い古い文書は
「版が分からない」ので版による作り直しの対象にしない（今までの rebuild の検査＝欠けた埋め込みなどはそのまま働く）。

版を上げるとき: 読み・分割の結果が変わる修正をしたら、ここの番号を 1 上げる（上げ忘れると古い文書が作り直しの対象にならない）。
"""
from __future__ import annotations

import json

from app.knowledge import store

PARSER_VER = {"pdf": 2, "text": 1, "epub": 1}
SPLITTER_VER = {"paragraph": 1, "clause": 1, "recursive": 1, "markdown": 1, "parent_child": 1, "chapter": 1}
# 段の順。変わった段が最初に当たる段以降を作り直す（方針 → 読み → 分割 → 埋め込み）
ORDER = ("policy", "parse", "split", "embed")


def describe(parser: str, splitter: str, **params) -> dict:
    """入口へ渡す段の記録（読みと分割。方針と埋め込みの版は intake.write が付ける）。"""
    return {"parser": parser, "parser_ver": PARSER_VER.get(parser, 1), "splitter": splitter,
            "splitter_ver": SPLITTER_VER.get(splitter, 1), "splitter_params": params}


def get(shard: str, doc_id: int) -> dict | None:
    conn = store.connect(shard)
    try:
        row = conn.execute("SELECT * FROM doc_stages WHERE doc_id=?", (doc_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    out = dict(row)
    out["splitter_params"] = json.loads(out["splitter_params"] or "{}")
    return out


def stale_stage(rec: dict | None, *, embed_model: str, policy_ver: int) -> str | None:
    """記録と今の版を比べ、最初に古くなっている段（ORDER）を返す。記録が無ければ None（版は分からない）。"""
    if rec is None:
        return None
    if int(rec["policy_ver"]) != policy_ver:
        return "policy"
    if rec["parser"] and int(rec["parser_ver"]) != PARSER_VER.get(rec["parser"], 1):
        return "parse"
    if rec["splitter"] and int(rec["splitter_ver"]) != SPLITTER_VER.get(rec["splitter"], 1):
        return "split"
    if rec["embed_done"] and rec["embed_model"] and rec["embed_model"] != embed_model:
        return "embed"
    return None


# ---- Atlas（知識の体系）の段。取り込みの段（上の ORDER）とは別に、文書ごとに「どの版で選別・現代語の層・知識を作ったか」を持つ ----
# 版の正は atlas_worker.versions()（プロンプト・分割・現代語の規則・古さの規則の版から作る）。ここは「飛ばす・作り直す」の判定だけを持つ。
ATLAS_ORDER = ("triage", "p2", "p3")


def atlas_stale(done: dict | None, current: dict) -> list[str]:
    """作り直す Atlas の段（順）。済んだ段の版が今の版と同じなら飛ばし、違う・無い段から後ろ（先の段は前の段の結果を使うので）を返す。"""
    done = done or {}
    for i, stage in enumerate(ATLAS_ORDER):
        if done.get(stage) != current.get(stage):
            return list(ATLAS_ORDER[i:])
    return []
