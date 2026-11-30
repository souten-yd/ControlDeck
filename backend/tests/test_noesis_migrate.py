"""目的: ControlDeck の一般（公開）の知識を Noesis へ移す道具（app/knowledge/noesis_migrate.py・計画 N4）の試験。Noesis は模擬（hub_link.call を差し替える）で、本物の Noesis・本番の DB には触れない。

根拠: 2026-11-30 利用者の依頼（N4: 一般の公開の知識だけを Noesis の公開の分野へ。特許・規格・自分のアイデア・守る資料は読まない・移さない。冪等・再開・dry_run・元は書かない・件数と中身の指紋で照合）。
守ること:
- 区分が公開でない・conversation・ai_use が allowed でない・守る資料（ControlDeck の protection の判定）は移さない。公開でない文書は中身を読まない。
- dry_run は書かない。再実行は同じ内容を送らない（目録の指紋で判定）。元の DB は読み取り専用で、変わらない。
- 埋め込みは全チャンクが指定のモデルと同じときだけ持ち込み、違えば作り直しの印。
- 中身の指紋の作りは Noesis（shardstore.doc_fingerprint）と同じ（固定値で縛る。Noesis 側の試験も同じ値）。
- 本番の Noesis（--linked）へは --confirm-production が無いと書かない。
機密版（2026-11-30 利用者の決定: 機密 298 件を Noesis の金庫へ。--sensitivity confidential）:
- 機密だけを選ぶ（公開は読まない）。会話の添付も移し、会話の印を meta に残す。守る資料（ai_use が allowed でない・方針が protected）は移さず件数だけ。
- 金庫の分野へだけ書く（向きの取り違え・vault の範囲が無い・分野が無いは書かない）。Noesis が local_only に上げる区分でも冪等・照合が通る。purge は道具が入れた文書だけ消す。
- 金庫の文書が公開の検索・LLM の入口・vault の無い鍵に出ないことは Noesis 側の試験（tests/test_knowledge_shards.py）が縛る。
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
        self.ids: dict[str, int] = {}
        self.vault_scope = True      # 連携の鍵に vault の範囲があるか（無ければ金庫の分野は 403）
        self.shards = {"general": False, "general_vault": True, "patents_vault": True}

    def call(self, method, path, *, url=None, token=None, json_body=None, params=None, **_kw):
        if self.down:
            raise hub_link.HubError("届きません", 0)
        if path == "/knowledge/shards":
            if (params or {}).get("include_vault") and not self.vault_scope:
                raise hub_link.HubError("vault が要ります", 403)
            return {"shards": [{"id": k, "vault": v} for k, v in self.shards.items() if not v or (params or {}).get("include_vault")]}
        shard = path.rsplit("/", 1)[-1] if path.startswith("/knowledge/manifest/") else (json_body or {}).get("shard")
        if self.shards.get(shard) and not ((params or {}).get("include_vault") or (json_body or {}).get("include_vault")):
            raise hub_link.HubError("金庫は include_vault が要ります", 403)      # 実物は金庫の分野なら書き込みで自動に vault を要求する。ここでは付け忘れを検出する
        if path.startswith("/knowledge/manifest/"):
            rows = [self._row(k) for k in sorted(self.docs, key=self._id) if self._id(k) > int(params["after_id"])][:int(params["limit"])]
            return {"docs": rows, "next_after": rows[-1]["id"] if len(rows) == int(params["limit"]) else None}
        if method == "DELETE":
            doc_id = int(path.rsplit("/", 1)[-1])
            ident = next((k for k in self.docs if self._id(k) == doc_id), None)
            assert ident is not None and params.get("include_vault") == "true"
            del self.docs[ident]
            return {"ok": True}
        assert method == "POST" and path == "/knowledge/documents"
        self.posts += 1
        b = json_body
        before = self.docs.get(b["ident"])
        self.docs[b["ident"]] = b
        return {"created": before is None, "unchanged": before == b}

    def _id(self, ident):
        return self.ids.setdefault(ident, len(self.ids) + 1)

    def _row(self, ident):
        b = self.docs[ident]
        return {"id": self._id(ident), "ident": ident, "fp": nm.fingerprint(b["kind"], b["title"], b["url"], b["source"], b["body"], b["chunks"]), "meta_fp": nm.meta_fingerprint(b["meta"]),
                "n_vecs": len(b["vectors"] or []), "sensitivity": "confidential" if self.shards.get(b["shard"]) else "public",
                "ai_use": "local_only" if self.shards.get(b["shard"]) else b["policy"]["ai_use"]}


@pytest.fixture
def noesis(monkeypatch):
    fake = FakeNoesis()
    # 目録の id は並びの添字に置き換える（ページの試験のため。実物は docs.id）
    monkeypatch.setattr(hub_link, "call", fake.call)
    return fake


def target():
    return nm.Target("http://127.0.0.1:18791", "tok")


def vtarget():
    return nm.Target("http://127.0.0.1:18791", "tok", nm.VAULT_SHARD, vault=True)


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


# ---- 機密（confidential）→ 金庫の分野（2026-11-30 利用者の決定。会話の添付も移す・守る資料は移さない） ----

@pytest.fixture
def vsrc(tmp_path):
    p = tmp_path / "general.sqlite3"
    chat_meta = {"chat": 1}
    _make_db(p, [
        {"coll": "papers", "ext": "p1", "sens": "confidential", "title": "機密論文", "chunks": ["秘1", "秘2"], "model": MODEL},
        {"coll": "chat-abc", "ckind": "conversation", "csens": "confidential", "ext": "a1", "sens": "confidential", "meta": chat_meta, "chunks": ["添付の秘密"]},
        {"coll": "chat-abc", "ckind": "conversation", "csens": "confidential", "ext": None, "sens": "confidential", "chunks": ["添付2"]},
        {"coll": "chat-zzz", "ckind": "general", "csens": "confidential", "ext": "z1", "sens": "confidential", "chunks": ["別の会話"], "model": "other-model"},
        {"coll": "papers", "ext": "lo", "sens": "confidential", "ai": "local_only", "chunks": ["局所の機密"]},
        {"coll": "papers", "ext": "pr", "sens": "confidential", "ai": "prohibited", "chunks": ["禁止の機密"]},
        {"coll": "papers", "ext": "pp", "sens": "confidential", "title": "守る", "meta": {"policy": {"v": 1, "protected": True, "sensitivity": "confidential", "ai_use": "allowed", "store_fulltext": True}}, "chunks": ["方針で守る機密"]},
        {"coll": "pub", "ext": "open", "title": "公開", "chunks": ["公開の本文"]},
    ])
    return p


def test_confidential_selection_takes_chat_attachments_and_skips_protected(vsrc):
    """機密だけを選ぶ（公開は読まない）。会話の添付（collection chat-*）は移す。守る資料（ai_use が allowed でない・方針が protected）は移さず件数だけ数える。会話の印が meta に残る。"""
    rep = nm.run(vsrc, None, embed_model=MODEL, sensitivity="confidential")
    assert rep["sensitivity"] == "confidential" and rep["target_shard"] == "general_vault"
    assert rep["selected"] == 4 and rep["skipped"] == {"ai_use:local_only": 1, "ai_use:prohibited": 1, "protected": 1} and rep["excluded_not_confidential"] == 1
    assert rep["embed"] == {"carried": 1, "rebuild": 1, "none": 2}
    conn = nm.open_ro(vsrc)
    items, _, _ = nm.select(conn, embed_model=MODEL, sensitivity="confidential")
    by = {i.ident: i for i in items}
    chat = by["controldeck:chat-abc/a1"].payload
    assert chat["shard"] == "general_vault" and chat["policy"]["sensitivity"] == "confidential"
    assert chat["meta"]["controldeck"]["conversation"] == {"collection": "chat-abc", "id": "abc"} and chat["meta"]["controldeck"]["collection_kind"] == "conversation"
    assert "conversation" not in by["controldeck:papers/p1"].payload["meta"]["controldeck"]
    # 公開の移行は従来どおり会話・機密を選ばず、公開の文書の meta は変わらない
    pub = nm.run(vsrc, None, embed_model=MODEL)
    assert pub["selected"] == 1 and pub["target_shard"] == "general"


def test_confidential_apply_writes_only_to_vault_idempotent_and_verifies(vsrc, noesis):
    """金庫へ書く（include_vault つき）。再実行は送らない・欠けた分だけ続きから・照合は全体の指紋まで一致。Noesis が local_only に上げる区分でも「同じ」と判定する。"""
    rep = nm.run(vsrc, vtarget(), embed_model=MODEL, sensitivity="confidential")
    assert rep["plan"] == {"new": 4, "update": 0, "same": 0} and noesis.posts == 0
    rep = nm.run(vsrc, vtarget(), apply=True, embed_model=MODEL, sensitivity="confidential")
    assert rep["written"] == {"created": 4, "updated": 0, "unchanged": 0, "failed": 0}
    assert all(d["shard"] == "general_vault" for d in noesis.docs.values())
    assert nm.run(vsrc, vtarget(), apply=True, embed_model=MODEL, sensitivity="confidential")["plan"]["same"] == 4 and noesis.posts == 4
    del noesis.docs["controldeck:papers/p1"]
    assert nm.run(vsrc, vtarget(), apply=True, embed_model=MODEL, sensitivity="confidential")["plan"] == {"new": 1, "update": 0, "same": 3}
    ok = nm.verify(vsrc, vtarget(), embed_model=MODEL, sensitivity="confidential")
    assert ok["ok"] and ok["expected"] == 4 and ok["matched"] == 4 and ok["fingerprint_source"] == ok["fingerprint_noesis"]
    noesis.docs["controldeck:chat-abc/a1"]["chunks"][0]["text"] = "改ざん"
    assert nm.verify(vsrc, vtarget(), embed_model=MODEL, sensitivity="confidential")["mismatch_count"] == 1


def test_direction_and_scope_guards(vsrc, noesis):
    """向きの取り違えを断る: 機密を公開の分野へ・公開を金庫へは書かない。連携の鍵に vault が無ければ（403）理由つきで断る。分野が無い・向きが違う分野も書かない。"""
    with pytest.raises(nm.MigrateError):
        nm.run(vsrc, nm.Target("http://127.0.0.1:18791", "tok", "general"), apply=True, embed_model=MODEL, sensitivity="confidential")
    with pytest.raises(nm.MigrateError):
        nm.run(vsrc, vtarget(), apply=True, embed_model=MODEL, sensitivity="public")
    assert nm.main(["plan", "--source-db", str(vsrc), "--sensitivity", "confidential", "--target-shard", "general"]) == 2
    noesis.vault_scope = False
    with pytest.raises(nm.MigrateError, match="allow_vault"):
        nm.run(vsrc, vtarget(), apply=True, embed_model=MODEL, sensitivity="confidential")
    noesis.vault_scope = True
    del noesis.shards["general_vault"]
    with pytest.raises(nm.MigrateError, match="ありません"):
        nm.run(vsrc, vtarget(), apply=True, embed_model=MODEL, sensitivity="confidential")
    noesis.shards["general_vault"] = False      # 金庫でない分野 → 向きが違う
    with pytest.raises(nm.MigrateError):
        nm.run(vsrc, vtarget(), apply=True, embed_model=MODEL, sensitivity="confidential")
    assert noesis.posts == 0


def test_copy_confidential_copies_only_selected_rows(vsrc, tmp_path):
    """機密の写し（検証用）は選んだ機密の行だけ。公開・守る資料・ai_use が allowed でない文書の文字列は写しのどこにも無い。"""
    out = tmp_path / "copy" / "general.sqlite3"
    res = nm.copy_public(vsrc, out, embed_model=MODEL, sensitivity="confidential")
    assert res["copied"]["documents"] == 4
    raw = out.read_bytes()
    for other in ("公開の本文", "方針で守る機密", "局所の機密", "禁止の機密"):
        assert other.encode() not in raw
    assert nm.run(out, None, embed_model=MODEL, sensitivity="confidential")["selected"] == 4


def test_purge_removes_only_migrated_documents_and_can_be_rerun(vsrc, noesis, capsys):
    """戻し方: purge はこの道具が入れた文書（controldeck:）だけを金庫の分野から消す。手で入れた文書は残り、元の DB は変わらず、消したあと移行をやり直せる。本番（--linked）は --confirm-production が要る。"""
    nm.run(vsrc, vtarget(), apply=True, embed_model=MODEL, sensitivity="confidential")
    noesis.docs["note:hand-made"] = {**next(iter(noesis.docs.values())), "ident": "note:hand-made"}      # 手で入れた文書
    before = hashlib.sha256(vsrc.read_bytes()).hexdigest()
    res = nm.purge(vtarget())
    assert res["found"] == 4 and res["deleted"] == 4 and res["failed"] == 0 and list(noesis.docs) == ["note:hand-made"]
    assert hashlib.sha256(vsrc.read_bytes()).hexdigest() == before
    assert nm.run(vsrc, vtarget(), apply=True, embed_model=MODEL, sensitivity="confidential")["plan"] == {"new": 4, "update": 0, "same": 0}
    assert nm.main(["purge", "--sensitivity", "confidential", "--linked"]) == 2      # --confirm-production が無い
