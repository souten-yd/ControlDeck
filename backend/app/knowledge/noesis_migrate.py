"""ControlDeck の一般（公開）の知識を Noesis の公開の分野へ移す道具（計画 N4。docs/PLAN-integrated-knowledge.md 1.6）。

利用者の決まり（2026-11-30）: 移すのは **一般（公開）の分野だけ**。特許・規格・自分のアイデア・守る資料（protected・prohibited・区分が公開でないもの）は **読まない・移さない**。
- 守るかどうかの判定は ControlDeck の関所（knowledge/protection.is_protected_doc・intake.effective_policy）をそのまま使う。**新しい判定を書かない**。
  区分が公開でない文書は SQL の段階で読まない（件数だけ数える）。会話の資料（kind=conversation）・ai_use が allowed でないものも移さない。
- 移すもの: 文書（題・URL・出どころ）・本文（保存が許されたもの）・分割（チャンクと位置）・方針（policy）・段の版（doc_stages）。埋め込みは、**全チャンクが指定のモデル
  （--embed-model）と同じなら持ち込み**、違えば Noesis 側で作り直す印（meta.controldeck.embed.state=rebuild）だけを付けて持ち込まない。
- Noesis へは **POST /knowledge/documents（入口 intake を通る）** だけで書く（直書きしない）。通信は news/hub_link.call の 1 本（新しい外への道を作らない。ルートマップ ext-news-hub-link）。
- 冪等・再開できる: 先に Noesis の目録（GET /knowledge/manifest/{分野}）を読み、中身の指紋・meta の指紋・埋め込みの数が同じ文書は送らない。同じ内容の再送は Noesis の入口も何もしない（unchanged）。
- 元の ControlDeck の DB は **読み取り専用で開く**（mode=ro。消さない・書かない・スキーマも触らない）。
- 照合（verify）: 元の選んだ文書と Noesis の目録を、件数・文書ごとの中身の指紋（sha256）・埋め込みの数・区分で突き合わせ、全体の指紋（sha256）も出す。
- **本番の Noesis へは、--linked と --confirm-production を両方付けたときだけ書く**。既定は明示した URL（検証用の別のポート）と鍵のファイル（--token-file）。鍵は表示しない。

使い方（隔離して流す。CONTROL_DECK_CONFIG は外す）:
  env -u CONTROL_DECK_CONFIG .venv/bin/python -m app.knowledge.noesis_migrate copy-public --source-db 本番の general.sqlite3 --out 写し.sqlite3     # 公開の行だけを写す
  env -u CONTROL_DECK_CONFIG .venv/bin/python -m app.knowledge.noesis_migrate plan   --source-db 写し.sqlite3 [--target-url URL --token-file F]   # dry_run（書かない）
  env -u CONTROL_DECK_CONFIG .venv/bin/python -m app.knowledge.noesis_migrate apply  --source-db 写し.sqlite3 --target-url URL --token-file F
  env -u CONTROL_DECK_CONFIG .venv/bin/python -m app.knowledge.noesis_migrate verify --source-db 写し.sqlite3 --target-url URL --token-file F
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import numpy as np

from app.knowledge import intake, protection, store
from app.news import hub_link

SOURCE_SHARD = "general"       # N4 の対象は一般の分野だけ（特許・規格は N5・N6）
TARGET_SHARD = "general"       # Noesis の公開の分野（registry.BUILTIN の general）
IDENT_PREFIX = "controldeck"
META_VERSION = 1
# Noesis の入口（knowledge/intake.py）の上限。入口が黙って切り詰めると中身の指紋が合わなくなるので、送る前にここで切り、切った件数を数える
TITLE_MAX, URL_MAX, SOURCE_MAX, CHUNK_MAX, CHUNKS_MAX, BODY_MAX, META_MAX = 400, 1000, 120, 8000, 5000, 5_000_000, 8000
IDENT_MAX = 300
VEC_DIGITS = 6
PAGE = 500
POST_TIMEOUT = 180.0


class MigrateError(Exception):
    """利用者に見せてよい理由つきの失敗。"""


# ---- 中身の指紋（Noesis の knowledge/shardstore.doc_fingerprint と同じ作り。両方の試験が同じ固定値で縛る） ----

def fingerprint(kind: str, title: str, url: str, source: str, body: str | None, chunks: list[dict]) -> str:
    payload = {"k": kind, "t": title, "u": url, "s": source, "b": body or "", "c": [{"x": c["text"], "l": c.get("locator") or {}} for c in chunks]}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def meta_fingerprint(meta: dict) -> str:
    return hashlib.sha256(json.dumps(meta or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def ident_of(collection: str, ext_id: str | None, doc_id: int) -> str:
    """Noesis での文書の識別子。ext_id があればそれ（資料集の中で一意）、無ければ文書の id（その DB の中でだけ安定）。空白などは % で符号化する（入口の形に合わせる）。"""
    # Noesis の入口は識別子の中の URL・DOI・arXiv を見つけて別の形（doi:・arxiv:）へ正規化する。別の文書と衝突しないよう、/ : @ なども符号化して、中を探されても当たらない形にする
    tail = quote(str(ext_id) if ext_id not in (None, "") else f"doc{doc_id}", safe="_-.~")
    ident = f"{IDENT_PREFIX}:{collection}/{tail}"
    if len(ident) > IDENT_MAX:
        ident = f"{ident[:IDENT_MAX - 17]}~{hashlib.sha1(ident.encode()).hexdigest()[:16]}"
    return ident


# ---- 元の DB（読み取り専用） ----

def open_ro(path) -> sqlite3.Connection:
    """元の DB を読み取り専用で開く。スキーマを足さない・WAL の設定もしない（store.connect は使わない）。"""
    p = Path(path)
    if not p.is_file():
        raise MigrateError(f"元の DB がありません: {p}")
    conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def classify(row: sqlite3.Row) -> str | None:
    """移してよいか。None は移してよい、文字列は移さない理由。判定は ControlDeck の関所（protection・intake）に任せる。"""
    if row["ckind"] == "conversation":
        return "conversation"
    if row["sensitivity"] != "public":
        return "not_public"
    if row["ai_use"] != "allowed":
        return f"ai_use:{row['ai_use']}"
    doc = {"shard": SOURCE_SHARD, "sensitivity": row["sensitivity"], "ai_use": row["ai_use"], "meta": row["meta"], "collection": row["cname"]}
    if protection.is_protected_doc(doc):
        return "protected"
    return None


def candidates(conn: sqlite3.Connection):
    """区分が公開の文書の行（中身は読まない。meta は方針の判定に要る）。公開でない文書は読まない。"""
    return conn.execute("SELECT d.id, d.collection_id, d.ext_id, d.title, d.source, d.url, d.sha256, d.sensitivity, d.basis, d.meta, d.chunk_count, d.created, d.updated, d.ai_use, "
                        "c.name AS cname, c.kind AS ckind FROM documents d JOIN collections c ON c.id = d.collection_id WHERE d.sensitivity = ? ORDER BY d.id", ("public",))


def count_non_public(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM documents WHERE sensitivity != 'public'").fetchone()[0])


@dataclass
class Item:
    ident: str
    doc_id: int
    payload: dict
    fp: str
    meta_fp: str
    n_vecs: int
    embed_state: str
    clamped: int = 0
    skip: str = ""
    extra: dict = field(default_factory=dict)


def _clamp(text: str, limit: int) -> tuple[str, int]:
    return (text[:limit], 1) if len(text) > limit else (text, 0)


def _stages(conn: sqlite3.Connection, doc_id: int) -> dict | None:
    if not _has_table(conn, "doc_stages"):
        return None
    r = conn.execute("SELECT * FROM doc_stages WHERE doc_id = ?", (doc_id,)).fetchone()
    if r is None:
        return None
    out = {k: r[k] for k in r.keys() if k not in ("doc_id", "updated")}
    try:
        out["splitter_params"] = json.loads(out.get("splitter_params") or "{}")
    except ValueError:
        out["splitter_params"] = {}
    return out


def build(conn: sqlite3.Connection, row: sqlite3.Row, *, embed_model: str, target_shard: str = TARGET_SHARD) -> Item:
    """文書 1 件を Noesis の POST /knowledge/documents の形にする（読むだけ）。入口の上限を超える文書は skip に理由を入れる。"""
    ident = ident_of(row["cname"], row["ext_id"], int(row["id"]))
    policy = intake.effective_policy({"shard": SOURCE_SHARD, "sensitivity": row["sensitivity"], "ai_use": row["ai_use"], "meta": row["meta"], "collection": row["cname"]})
    store_fulltext = policy.get("store_fulltext") is not False
    clamped = 0
    title, c = _clamp(str(row["title"] or row["source"] or ""), TITLE_MAX)
    clamped += c
    url, c = _clamp(str(row["url"] or ""), URL_MAX)
    clamped += c
    source, c = _clamp(str(row["source"] or ""), SOURCE_MAX)
    clamped += c
    body_row = conn.execute("SELECT text FROM bodies WHERE doc_id = ?", (row["id"],)).fetchone()
    body = body_row[0] if body_row and store_fulltext and body_row[0] else None
    if body is not None and len(body) > BODY_MAX:
        return Item(ident, int(row["id"]), {}, "", "", 0, "none", skip="body_too_large")
    crow = conn.execute("SELECT id, idx, text, parent, locator FROM chunks WHERE doc_id = ? ORDER BY idx, id", (row["id"],)).fetchall()
    if len(crow) > CHUNKS_MAX:
        return Item(ident, int(row["id"]), {}, "", "", 0, "none", skip="too_many_chunks")
    vecs: dict[int, tuple[str, int, bytes]] = {}
    ids = [r["id"] for r in crow]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for v in conn.execute(f"SELECT chunk_id, model, dim, vec FROM vectors WHERE chunk_id IN ({','.join('?' * len(part))})", part):
            vecs[int(v["chunk_id"])] = (v["model"], int(v["dim"]), v["vec"])
    chunks, vectors, models, blank = [], [], set(), 0
    for r in crow:
        text = str(r["text"] or "")
        if not text.strip():
            blank += 1      # 入口は空のチャンクを断る。位置と埋め込みを揃えるため、そのチャンクごと送らない
            continue
        text, c = _clamp(text, CHUNK_MAX)
        clamped += c
        try:
            loc = json.loads(r["locator"] or "{}")
        except ValueError:
            loc = {}
        loc = loc if isinstance(loc, dict) else {}
        if r["parent"]:
            loc = {**loc, "parent": r["parent"]}
        chunks.append({"text": text, "locator": loc})
        vecs_one = vecs.get(int(r["id"]))
        if vecs_one is None:
            vectors.append(None)
        else:
            models.add(vecs_one[0])
            vectors.append(np.frombuffer(vecs_one[2], dtype=np.float32)[:vecs_one[1]])
    if not store_fulltext:
        chunks = [c for c in chunks if (c["locator"] or {}).get("kind") == "metadata"]    # 保存が許されない文書は題名などの断片だけ（入口と同じ規則）
        vectors = []
    carried = bool(vectors) and all(v is not None for v in vectors) and models == {embed_model} and bool(embed_model)
    if not vectors or not any(v is not None for v in vectors):
        embed = {"state": "none", "model": "", "target_model": embed_model}
    elif carried:
        embed = {"state": "carried", "model": embed_model, "dim": int(len(vectors[0])), "target_model": embed_model}
    else:
        embed = {"state": "rebuild", "model": ",".join(sorted(m or "(未記録)" for m in models)), "target_model": embed_model}
    send_vectors = [[round(float(x), VEC_DIGITS) for x in v] for v in vectors] if carried else None
    own = []
    if _has_table(conn, "identifiers"):
        own = [{"scheme": r["scheme"], "value": r["value"], "edition": r["edition"]}
               for r in conn.execute("SELECT scheme, value, edition FROM identifiers WHERE doc_id = ? AND own = 1 ORDER BY id LIMIT 20", (row["id"],))]
    cd = {"v": META_VERSION, "collection": row["cname"], "collection_kind": row["ckind"], "ext_id": row["ext_id"], "doc_id": int(row["id"]), "basis": row["basis"],
          "created": row["created"], "updated": row["updated"], "sha256": row["sha256"], "policy": policy, "stages": _stages(conn, int(row["id"])), "embed": embed,
          "blank_chunks_dropped": blank, "identifiers": own}
    meta = {"controldeck": cd}
    if len(json.dumps(meta, ensure_ascii=False)) > META_MAX:
        cd["identifiers"] = []
    pol = {"ai_use": "allowed", "store_fulltext": store_fulltext, "sensitivity": "public", "basis": str(row["basis"] or "source_fact"),
           "decision": {"by": "controldeck-n4", "policy_v": policy.get("v"), "protected": bool(policy.get("protected"))}}
    payload = {"shard": target_shard, "ident": ident, "kind": "other", "title": title, "url": url, "source": source, "meta": meta, "body": body if store_fulltext else None,
               "chunks": chunks, "vectors": send_vectors, "policy": pol}
    return Item(ident, int(row["id"]), payload, fingerprint("other", title, url, source, payload["body"], chunks), meta_fingerprint(meta),
                len(send_vectors or []), embed["state"], clamped)


def select(conn: sqlite3.Connection, *, embed_model: str, limit: int = 0):
    """移す文書を順に返す（Item）。移さない文書は理由を数える。戻りの (items, skipped, non_public)。"""
    items, skipped = [], {}
    for row in candidates(conn):
        why = classify(row)
        if why:
            skipped[why] = skipped.get(why, 0) + 1
            continue
        item = build(conn, row, embed_model=embed_model)
        if item.skip:
            skipped[item.skip] = skipped.get(item.skip, 0) + 1
            continue
        items.append(item)
        if limit and len(items) >= limit:
            break
    return items, skipped, count_non_public(conn)


# ---- Noesis ----

class Target:
    """Noesis の宛先。url・token を渡さなければ、つないで確かめた本番の Noesis（hub_link の保存した値）。"""

    def __init__(self, url: str | None = None, token: str | None = None, shard: str = TARGET_SHARD) -> None:
        if bool(url) != bool(token):
            raise MigrateError("宛先の URL と鍵は両方を渡してください（片方だけは使えません）")
        self.url = hub_link.normalize_url(url) if url else None
        self.token = token
        self.shard = shard

    @property
    def production(self) -> bool:
        return self.url is None

    def call(self, method: str, path: str, **kw):
        return hub_link.call(method, path, url=self.url, token=self.token, **kw)

    def manifest(self) -> dict[str, dict]:
        """この道具が入れた文書（識別子が controldeck: で始まるもの）の目録。ident → 行。"""
        out, after = {}, 0
        while True:
            page = self.call("GET", f"/knowledge/manifest/{self.shard}", params={"after_id": after, "limit": PAGE})
            for d in page.get("docs", []):
                if str(d.get("ident", "")).startswith(IDENT_PREFIX + ":"):
                    out[d["ident"]] = d
            after = page.get("next_after")
            if not after:
                return out


def read_token(path: str) -> str:
    try:
        token = Path(path).expanduser().read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise MigrateError(f"鍵のファイルを読めません: {exc.strerror}") from None
    if not token:
        raise MigrateError("鍵のファイルが空です")
    return token


def _same(item: Item, theirs: dict) -> bool:
    return (theirs.get("fp") == item.fp and theirs.get("meta_fp") == item.meta_fp and int(theirs.get("n_vecs") or 0) == item.n_vecs
            and theirs.get("sensitivity") == "public" and theirs.get("ai_use") == "allowed")


def _summary(items: list[Item]) -> dict:
    states: dict[str, int] = {}
    for it in items:
        states[it.embed_state] = states.get(it.embed_state, 0) + 1
    return {"embed": states, "chunks": sum(len(it.payload["chunks"]) for it in items), "body_chars": sum(len(it.payload["body"] or "") for it in items),
            "clamped_fields": sum(it.clamped for it in items), "payload_bytes": sum(len(json.dumps(it.payload, ensure_ascii=False)) for it in items),
            "collections": sorted({it.payload["meta"]["controldeck"]["collection"] for it in items})}


def run(source_db, target: Target | None, *, apply: bool = False, embed_model: str = "", limit: int = 0, progress=None) -> dict:
    """計画（apply=False。dry_run）または移行。Noesis の目録で、新規・更新・同じ（送らない）に分ける。再実行しても同じ結果になる。"""
    started = time.monotonic()
    if apply and target is None:
        raise MigrateError("書き込むには宛先（Target）が要ります")
    conn = open_ro(source_db)
    try:
        items, skipped, non_public = select(conn, embed_model=embed_model, limit=limit)
    finally:
        conn.close()
    report = {"mode": "apply" if apply else "dry_run", "source_shard": SOURCE_SHARD, "target_shard": target.shard if target else TARGET_SHARD, "selected": len(items), "skipped": skipped,
              "excluded_not_public": non_public, **_summary(items)}
    theirs: dict[str, dict] = {}
    if target is not None:
        try:
            theirs = target.manifest()
        except hub_link.HubError as exc:
            if apply:
                raise MigrateError(f"Noesis の目録を読めません（{exc.message}）") from None
            report["remote_error"] = exc.message
            target = None
    plan = {"new": 0, "update": 0, "same": 0}
    todo = []
    for it in items:
        old = theirs.get(it.ident)
        kind = "same" if old is not None and _same(it, old) else "update" if old is not None else "new"
        plan[kind] += 1
        if kind != "same":
            todo.append(it)
    report["plan"] = plan if target is not None else None
    if not apply:
        report["elapsed_sec"] = round(time.monotonic() - started, 2)
        return report
    done = {"created": 0, "updated": 0, "unchanged": 0, "failed": 0}
    errors: list[dict] = []
    for n, it in enumerate(todo, 1):
        try:
            res = target.call("POST", "/knowledge/documents", json_body=it.payload, timeout=POST_TIMEOUT)
        except hub_link.HubError as exc:
            done["failed"] += 1
            errors.append({"ident": it.ident, "error": exc.message[:200], "status": exc.status})
            if exc.status == 0 and sum(1 for e in errors if e["status"] == 0) >= 3:
                errors.append({"ident": "", "error": "Noesis に届かないため中断しました（再実行すると続きから進みます）", "status": 0})
                break
            continue
        if res.get("ident") not in (None, it.ident):
            done["failed"] += 1      # Noesis が識別子を書き換えた（別の文書と衝突しうる）。入れた文書は消さず、報告する
            errors.append({"ident": it.ident, "error": f"Noesis が識別子を {res.get('ident')} へ書き換えました", "status": 0})
            continue
        if res.get("unchanged"):
            done["unchanged"] += 1
        elif res.get("created"):
            done["created"] += 1
        else:
            done["updated"] += 1
        if progress and n % 50 == 0:
            progress(f"{n}/{len(todo)}")
    report["written"] = done
    report["errors"] = errors[:20]
    report["elapsed_sec"] = round(time.monotonic() - started, 2)
    return report


def verify(source_db, target: Target, *, embed_model: str = "") -> dict:
    """照合: 元の選んだ文書と Noesis の目録を、件数・文書ごとの中身の指紋・埋め込みの数・区分・meta で突き合わせる。全体の指紋（sha256）も出す。"""
    conn = open_ro(source_db)
    try:
        items, skipped, non_public = select(conn, embed_model=embed_model)
    finally:
        conn.close()
    theirs = target.manifest()
    expected = {it.ident: it for it in items}
    missing = sorted(i for i in expected if i not in theirs)
    mismatch = []
    for ident, it in expected.items():
        t = theirs.get(ident)
        if t is None:
            continue
        bad = [k for k, ok in (("fp", t.get("fp") == it.fp), ("meta_fp", t.get("meta_fp") == it.meta_fp), ("n_vecs", int(t.get("n_vecs") or 0) == it.n_vecs),
                               ("sensitivity", t.get("sensitivity") == "public"), ("ai_use", t.get("ai_use") == "allowed")) if not ok]
        if bad:
            mismatch.append({"ident": ident, "fields": bad})
    extra = sorted(i for i in theirs if i not in expected)      # Noesis にあって、元の選んだ集合に無い（元で消された・条件が変わった）。消さない
    agg_src = hashlib.sha256("\n".join(f"{i}\t{expected[i].fp}" for i in sorted(expected)).encode()).hexdigest()
    agg_dst = hashlib.sha256("\n".join(f"{i}\t{theirs[i].get('fp', '')}" for i in sorted(expected) if i in theirs).encode()).hexdigest()
    ok = not missing and not mismatch and agg_src == agg_dst
    return {"ok": ok, "expected": len(expected), "noesis": len(theirs), "matched": len(expected) - len(missing) - len(mismatch), "missing": missing[:20], "missing_count": len(missing),
            "mismatch": mismatch[:20], "mismatch_count": len(mismatch), "extra_in_noesis": extra[:20], "extra_count": len(extra), "fingerprint_source": agg_src, "fingerprint_noesis": agg_dst,
            "skipped": skipped, "excluded_not_public": non_public}


# ---- 公開の行だけの写しを作る（検証用） ----

def copy_public(source_db, out_db, *, embed_model: str = "", limit: int = 0) -> dict:
    """元の DB から、移す条件（select と同じ判定）を通る文書だけを、新しい DB ファイルへ写す。区分が公開でない行は読まない。元は読み取り専用。
    検証用の隔離環境で、本番の DB に触れずに移行と検索を試すために使う。写し先は data/knowledge/general.sqlite3 と同じ形（store.SCHEMA）。"""
    out = Path(out_db)
    if out.exists():
        raise MigrateError(f"写し先が既にあります（上書きしません）: {out}")
    src = open_ro(source_db)
    try:
        items, skipped, non_public = select(src, embed_model=embed_model, limit=limit)
        doc_ids = [it.doc_id for it in items]
    finally:
        src.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    dst = sqlite3.connect(out)
    try:
        dst.executescript(store.SCHEMA)
        dst.execute(store.STAGES_DDL)
        for table, cols in store._LATE_COLUMNS.items():  # noqa: SLF001 - 同じ形にするため（store が持つ「後から足した列」）
            have = {r[1] for r in dst.execute(f"PRAGMA table_info({table})")}
            for name, decl in cols:
                if name not in have:
                    dst.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
        dst.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(tok, tokenize='unicode61 remove_diacritics 0')")
        dst.close()
        dst = sqlite3.connect(f"file:{out}", uri=True)
        dst.execute("ATTACH DATABASE ? AS src", (f"file:{Path(source_db)}?mode=ro",))
        has_stages = dst.execute("SELECT 1 FROM src.sqlite_master WHERE type='table' AND name='doc_stages'").fetchone() is not None
        has_idents = dst.execute("SELECT 1 FROM src.sqlite_master WHERE type='table' AND name='identifiers'").fetchone() is not None
        dst.execute("CREATE TEMP TABLE pick(id INTEGER PRIMARY KEY)")
        dst.executemany("INSERT INTO pick VALUES (?)", [(i,) for i in doc_ids])
        dst.execute("INSERT INTO collections SELECT * FROM src.collections WHERE id IN (SELECT collection_id FROM src.documents WHERE id IN (SELECT id FROM pick))")
        dst.execute("INSERT INTO documents (id, collection_id, ext_id, title, source, url, sha256, sensitivity, basis, meta, chunk_count, created, updated, ai_use) "
                    "SELECT id, collection_id, ext_id, title, source, url, sha256, sensitivity, basis, meta, chunk_count, created, updated, ai_use FROM src.documents WHERE id IN (SELECT id FROM pick)")
        dst.execute("INSERT INTO bodies SELECT * FROM src.bodies WHERE doc_id IN (SELECT id FROM pick)")
        dst.execute("INSERT INTO chunks SELECT * FROM src.chunks WHERE doc_id IN (SELECT id FROM pick)")
        dst.execute("INSERT INTO chunks_fts(rowid, tok) SELECT rowid, tok FROM src.chunks_fts WHERE rowid IN (SELECT id FROM chunks)")
        dst.execute("INSERT INTO vectors SELECT * FROM src.vectors WHERE chunk_id IN (SELECT id FROM chunks)")
        if has_stages:
            dst.execute("INSERT INTO doc_stages SELECT * FROM src.doc_stages WHERE doc_id IN (SELECT id FROM pick)")
        if has_idents:
            dst.execute("INSERT INTO identifiers SELECT * FROM src.identifiers WHERE doc_id IN (SELECT id FROM pick)")
        dst.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('vec_gen', '1')")
        dst.commit()
        counts = {t: dst.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("collections", "documents", "chunks", "vectors", "bodies")}
    finally:
        dst.close()
    return {"out": str(out), "copied": counts, "skipped": skipped, "excluded_not_public": non_public}


# ---- CLI ----

def _target_from(args) -> Target | None:
    if args.target_url:
        if not args.token_file:
            raise MigrateError("--target-url には --token-file が要ります")
        return Target(args.target_url, read_token(args.token_file), args.target_shard)
    if args.linked:
        if args.command == "apply" and not args.confirm_production:
            raise MigrateError("つないでいる本番の Noesis へ書くには --confirm-production が要ります（試すときは --target-url で検証用の Noesis を指定してください）")
        return Target(None, None, args.target_shard)
    if args.command in ("apply", "verify"):
        raise MigrateError("宛先を指定してください（--target-url と --token-file。本番は --linked）")
    return None


def _default_embed_model() -> str:
    try:
        from app.workflows import rag

        return str(rag._merged({})["embed_model"])  # noqa: SLF001
    except Exception:  # noqa: BLE001 - 設定が読めなければ、持ち込まず「作り直し」の印にする
        return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="noesis_migrate", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("plan", "apply", "verify", "copy-public"):
        p = sub.add_parser(name)
        p.add_argument("--source-db", default="", help="元の general.sqlite3（既定は設定の知識の置き場）。読み取り専用で開く")
        p.add_argument("--embed-model", default=None, help="Noesis 側の埋め込みのモデル名。全チャンクがこれと同じなら持ち込む（既定は ControlDeck の RAG の設定）")
        if name == "copy-public":
            p.add_argument("--out", required=True)
            p.add_argument("--limit", type=int, default=0, help="写す件数の上限（検証用。先頭から）")
            continue
        p.add_argument("--target-url", default="")
        p.add_argument("--token-file", default="")
        p.add_argument("--target-shard", default=TARGET_SHARD)
        p.add_argument("--linked", action="store_true", help="つないでいる本番の Noesis を宛先にする")
        if name != "verify":
            p.add_argument("--limit", type=int, default=0)
        if name == "apply":
            p.add_argument("--confirm-production", action="store_true")
    args = ap.parse_args(argv)
    try:
        source = args.source_db or str(store.shard_path(SOURCE_SHARD))
        embed = args.embed_model if args.embed_model is not None else _default_embed_model()
        if args.command == "copy-public":
            result = copy_public(source, args.out, embed_model=embed, limit=args.limit)
        else:
            target = _target_from(args)
            if args.command == "verify":
                result = verify(source, target, embed_model=embed)
            else:
                result = run(source, target, apply=args.command == "apply", embed_model=embed, limit=args.limit, progress=lambda m: print(m, file=sys.stderr))
    except (MigrateError, hub_link.HubError) as exc:
        print(f"失敗: {getattr(exc, 'message', None) or exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result.get("ok", True) and not result.get("errors") else 1


if __name__ == "__main__":
    raise SystemExit(main())
