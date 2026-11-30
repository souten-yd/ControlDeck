"""目的: ControlDeck の一般（公開）の知識を Noesis へ移す道具（app/knowledge/noesis_migrate.py・計画 N4）の試験。Noesis は模擬（hub_link.call を差し替える）で、本物の Noesis・本番の DB には触れない。

根拠: 2026-11-30 利用者の依頼（N4: 一般の公開の知識だけを Noesis の公開の分野へ。特許・規格・自分のアイデア・守る資料は読まない・移さない。冪等・再開・dry_run・元は書かない・件数と中身の指紋で照合）。
守ること:
- 区分が公開でない・conversation・ai_use が allowed でない・守る資料（ControlDeck の protection の判定）は移さない。公開でない文書は中身を読まない。
- dry_run は書かない。再実行は同じ内容を送らない（目録の指紋で判定）。元の DB は読み取り専用で、変わらない。
- 埋め込みは全チャンクが指定のモデルと同じときだけ持ち込み、違えば作り直しの印。
- 中身の指紋の作りは Noesis（shardstore.doc_fingerprint）と同じ（固定値で縛る。Noesis 側の試験も同じ値）。
- 本番の Noesis（--linked）へは --confirm-production が無いと書かない。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3

import numpy as np
import pytest

from app.knowledge import noesis_migrate as nm
from app.knowledge import store
from app.news import hub_link

GOLDEN_FP = "93af4ba8c0f943115008d7a9373b9bb0ae433053e8766a740f8fbde768680bbb"      # Noesis 側 tests/test_knowledge_shards.py と同じ
GOLDEN_META_FP = "042c33cdea1b5cfdebda7b690e7063b9fab2fcd764c19559c40fe742d3dcbe75"
MODEL = "embed-bge-m3"


def _make_db(path, rows):
    conn = sqlite3.connect(path)
    conn.executescript(store.SCHEMA)
    conn.execute(store.STAGES_DDL)
    for t, c in store._LATE_COLUMNS.items():  # noqa: SLF001
        for n, d in c:
            if n not in {r[1] for r in conn.execute(f"PRAGMA table_info({t})")}:
                conn.execute(f"ALTER TABLE {t} ADD COLUMN {n} {d}")
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(tok)")
    colls = {}
    for r in rows:
        if r["coll"] not in colls:
            colls[r["coll"]] = conn.execute("INSERT INTO collections(name, kind, sensitivity, created, updated) VALUES(?,?,?,0,0)", (r["coll"], r.get("ckind", "general"), r.get("csens", "public"))).lastrowid
        did = conn.execute("INSERT INTO documents(collection_id, ext_id, title, source, url, sensitivity, basis, meta, chunk_count, created, updated, ai_use) VALUES(?,?,?,?,?,?,?,?,?,1.5,2.5,?)",
                           (colls[r["coll"]], r.get("ext"), r.get("title", "題"), "src", "http://x", r.get("sens", "public"), "source_fact", json.dumps(r.get("meta", {})), len(r["chunks"]), r.get("ai", "allowed"))).lastrowid
        conn.execute("INSERT INTO bodies VALUES(?,?)", (did, "本文 " + r.get("title", "題")))
        for i, text in enumerate(r["chunks"]):
            cid = conn.execute("INSERT INTO chunks(doc_id, collection_id, idx, text, parent, locator) VALUES(?,?,?,?,?,?)", (did, colls[r["coll"]], i, text, None, '{"page": 1}')).lastrowid
            conn.execute("INSERT INTO chunks_fts(rowid, tok) VALUES(?,?)", (cid, text))
            if r.get("model"):
                conn.execute("INSERT INTO vectors VALUES(?,?,?,?)", (cid, r["model"], 4, np.array([1, 2, 3, 4 + i], dtype=np.float32).tobytes()))
    conn.commit()
    conn.close()


@pytest.fixture
def src(tmp_path):
    p = tmp_path / "general.sqlite3"
    _make_db(p, [
        {"coll": "pub", "ext": "a", "title": "公開A", "chunks": ["あ1", "あ2"], "model": MODEL},
        {"coll": "pub", "ext": "b b", "title": "公開B", "chunks": ["い1"], "model": "other-model"},
        {"coll": "pub", "ext": None, "title": "公開C", "chunks": ["う1"]},
        {"coll": "chat-1", "ckind": "conversation", "csens": "confidential", "ext": "c", "sens": "confidential", "chunks": ["秘密の会話"]},
        {"coll": "priv", "csens": "confidential", "ext": "d", "sens": "confidential", "chunks": ["機密"]},
        {"coll": "pub", "ext": "e", "ai": "local_only", "chunks": ["局所"]},
        {"coll": "pub", "ext": "f", "ai": "prohibited", "chunks": ["禁止"]},
        {"coll": "pub", "ext": "g", "title": "守る", "meta": {"policy": {"v": 1, "protected": True, "sensitivity": "public", "ai_use": "allowed", "store_fulltext": True}}, "chunks": ["方針で守る"]},
    ])
    return p


class FakeNoesis:
    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.posts = 0
        self.down = False

    def call(self, method, path, *, url=None, token=None, json_body=None, params=None, **_kw):
        if self.down:
            raise hub_link.HubError("届きません", 0)
        if path.startswith("/knowledge/manifest/"):
            ids = sorted(self.docs)
            rows = [self._row(i) for i in ids][int(params["after_id"]):int(params["after_id"]) + int(params["limit"])]
            after = int(params["after_id"]) + len(rows)
            return {"docs": rows, "next_after": after if after < len(ids) and len(rows) == int(params["limit"]) else None}
        assert method == "POST" and path == "/knowledge/documents"
        self.posts += 1
        b = json_body
        before = self.docs.get(b["ident"])
        self.docs[b["ident"]] = b
        return {"created": before is None, "unchanged": before == b}

    def _row(self, ident):
        b = self.docs[ident]
        return {"id": 0, "ident": ident, "fp": nm.fingerprint(b["kind"], b["title"], b["url"], b["source"], b["body"], b["chunks"]), "meta_fp": nm.meta_fingerprint(b["meta"]),
                "n_vecs": len(b["vectors"] or []), "sensitivity": "public", "ai_use": b["policy"]["ai_use"]}


@pytest.fixture
def noesis(monkeypatch):
    fake = FakeNoesis()
    # 目録の id は並びの添字に置き換える（ページの試験のため。実物は docs.id）
    monkeypatch.setattr(hub_link, "call", fake.call)
    return fake


def target():
    return nm.Target("http://127.0.0.1:18791", "tok")


def test_fingerprints_match_the_noesis_spec():
    """指紋の作りは Noesis と同じ固定値（片方だけ変わったら両方の試験が落ちる）。"""
    assert nm.fingerprint("other", "題", "", "s", "本文", [{"text": "a", "locator": {"page": 1}}, {"text": "b"}]) == GOLDEN_FP
    assert nm.meta_fingerprint({"controldeck": {"a": 1, "b": [1, "日"]}}) == GOLDEN_META_FP


def test_only_public_unprotected_documents_are_selected_and_source_is_untouched(src):
    """公開・allowed・守る資料でない文書だけを選び、理由を数える。公開でない文書の中身は読まない。元の DB は読み取り専用で変わらない。"""
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    rep = nm.run(src, None, embed_model=MODEL)
    assert rep["mode"] == "dry_run" and rep["selected"] == 3
    assert rep["skipped"] == {"ai_use:local_only": 1, "ai_use:prohibited": 1, "protected": 1} and rep["excluded_not_public"] == 2 + 0
    assert rep["embed"] == {"carried": 1, "rebuild": 1, "none": 1}
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before
    conn = nm.open_ro(src)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM documents")


def test_dry_run_writes_nothing_and_apply_is_idempotent_and_resumable(src, noesis):
    """dry_run は書かない・apply は 3 件・再実行は送らない（同じ指紋）・欠けた分だけ続きから送る。"""
    rep = nm.run(src, target(), embed_model=MODEL)
    assert rep["plan"] == {"new": 3, "update": 0, "same": 0} and noesis.posts == 0
    rep = nm.run(src, target(), apply=True, embed_model=MODEL)
    assert rep["written"] == {"created": 3, "updated": 0, "unchanged": 0, "failed": 0} and noesis.posts == 3
    sent = noesis.docs["controldeck:pub/a"]
    assert sent["policy"]["ai_use"] == "allowed" and len(sent["vectors"]) == 2 and sent["meta"]["controldeck"]["embed"]["state"] == "carried"
    assert noesis.docs["controldeck:pub/b%20b"]["vectors"] is None and noesis.docs["controldeck:pub/b%20b"]["meta"]["controldeck"]["embed"]["state"] == "rebuild"
    rep = nm.run(src, target(), apply=True, embed_model=MODEL)
    assert rep["plan"]["same"] == 3 and noesis.posts == 3
    del noesis.docs["controldeck:pub/a"]
    rep = nm.run(src, target(), apply=True, embed_model=MODEL)
    assert rep["plan"] == {"new": 1, "update": 0, "same": 2} and noesis.posts == 4


def test_verify_reports_ok_missing_and_mismatch(src, noesis):
    """照合: 全部入れば ok・全体の指紋が一致。欠け・中身の違いを検出する。"""
    nm.run(src, target(), apply=True, embed_model=MODEL)
    ok = nm.verify(src, target(), embed_model=MODEL)
    assert ok["ok"] and ok["expected"] == 3 and ok["matched"] == 3 and ok["fingerprint_source"] == ok["fingerprint_noesis"]
    noesis.docs["controldeck:pub/a"]["chunks"][0]["text"] = "改ざん"
    del noesis.docs["controldeck:pub/doc3"]
    bad = nm.verify(src, target(), embed_model=MODEL)
    assert not bad["ok"] and bad["mismatch_count"] == 1 and bad["missing_count"] == 1


def test_copy_public_copies_only_public_rows(src, tmp_path):
    """写し（検証用）は公開の行だけ。会話・機密・守る資料の文字列は写しのどこにも無い。"""
    out = tmp_path / "copy" / "general.sqlite3"
    res = nm.copy_public(src, out, embed_model=MODEL)
    assert res["copied"]["documents"] == 3 and res["copied"]["chunks"] == 4
    raw = out.read_bytes()
    for secret in ("秘密の会話", "機密", "方針で守る", "局所", "禁止"):
        assert secret.encode() not in raw
    again = nm.run(out, None, embed_model=MODEL)
    assert again["selected"] == 3 and again["embed"] == {"carried": 1, "rebuild": 1, "none": 1}
    with pytest.raises(nm.MigrateError):
        nm.copy_public(src, out)


def test_production_requires_confirmation_and_unreachable_stops(src, noesis, capsys):
    """本番（--linked）へは --confirm-production が無いと書かない。届かないときは 3 回で中断する。"""
    assert nm.main(["apply", "--source-db", str(src), "--linked", "--embed-model", MODEL]) == 2
    assert noesis.posts == 0
    assert nm.main(["apply", "--source-db", str(src), "--embed-model", MODEL]) == 2      # 宛先なし
    noesis.down = True
    with pytest.raises(nm.MigrateError):
        nm.run(src, target(), apply=True, embed_model=MODEL)


def test_ident_survives_noesis_normalization():
    """Noesis の入口は識別子の中の URL・DOI・arXiv を別の形へ正規化する（実データで 4 件が衝突した）。符号化した識別子は正規化で変わらない。"""
    for ext in ("https://arxiv.org/abs/2506.13771", "https://doi.org/10.1145/3828523.3857112", "10.1126/scisignal.aef1375", "https://github.com/a/b"):
        ident = nm.ident_of("news", ext, 1)
        assert "/" not in ident.split("/", 1)[1] and ":" not in ident.split(":", 1)[1]
    assert nm.ident_of("pub", "a b", 1) == "controldeck:pub/a%20b" and nm.ident_of("pub", None, 7) == "controldeck:pub/doc7"
