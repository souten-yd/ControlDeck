"""資料を選んで消す（ごみ箱つき）。`DELETE /knowledge/documents/{ref}`・`POST /knowledge/documents/delete|restore`・`GET /knowledge/trash`。

- 消した文書は、同じ分野（shard）の隠しコレクション `__trash_<shard>__`（kind=trash）へ移す。文書の id（= ref）は変わらず、
  断片・埋め込み・原本・図表・識別子はそのまま付いてくる。一覧・検索（find・/search・番号）・AI の文脈・Noesis への同期は
  コレクションの一覧（store.list_collections が trash を返さない）か trash の除外で外れる。meta に deleted_at を持つ。
- 30 日後（RETENTION_DAYS。2026-12-05 に 7 日から延ばした＝置き場ごと消した事故のため）に毎日の掃除（sweep）が本当に消す。消すのは既存の store.delete_document（断片・埋め込み・索引・リンク）と、
  どの文書も使わなくなった原本・図表の blob。戻すときは元のコレクションへ（無ければ作り直す）。
- 扱いの判定（守る資料か）はここでは持たない。守る資料も同じ権限（knowledge の編集）で消せる。Noesis へ送った文書は、
  同期の候補（noesis_migrate.candidates）が trash を除くので、次の同期で取り下げの列（noesis_docs_sync.retract）に入る。
"""
from __future__ import annotations

import json
import logging
import time

from app.knowledge import documents, store

logger = logging.getLogger("control_deck.knowledge.trash")

TRASH_KIND = "trash"
RETENTION_DAYS = 30
MAX_REFS = 500
DELETABLE_SHARDS = ("general", "patents", "standards")
RESERVED_PREFIX = "__trash_"
_SWEEP_EVERY = 24 * 3600
_last_sweep = [0.0]


def trash_name(shard: str) -> str:
    return f"{RESERVED_PREFIX}{shard}__"


def _parse(refs: list[str]) -> dict[str, list[int]]:
    if not refs:
        raise store.KnowledgeError("消す資料が選ばれていません")
    if len(refs) > MAX_REFS:
        raise store.KnowledgeError(f"一度に消せるのは {MAX_REFS} 件までです")
    by_shard: dict[str, list[int]] = {}
    for ref in dict.fromkeys(refs):
        shard, doc_id = documents.parse_ref(ref)
        if shard not in DELETABLE_SHARDS:
            raise store.KnowledgeError(f"この分野の資料は消せません: {ref}")
        by_shard.setdefault(shard, []).append(doc_id)
    return by_shard


def _trash_collection(conn, shard: str) -> int:
    row = conn.execute("SELECT id FROM collections WHERE name=?", (trash_name(shard),)).fetchone()
    if row:
        return int(row[0])
    now = time.time()
    return int(conn.execute(
        "INSERT INTO collections(name, kind, sensitivity, config, description, legacy_source, created, updated) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (trash_name(shard), TRASH_KIND, "confidential", "{}", "ごみ箱（30 日後に消える）", "", now, now)).lastrowid)


def _meta(raw) -> dict:
    try:
        meta = json.loads(raw or "{}")
    except json.JSONDecodeError:
        meta = {}
    return meta if isinstance(meta, dict) else {}


def _reindex(shards) -> None:
    """串刺し検索の欄の索引（search_index）から、消した・戻した文書を外す・入れ直す（少し待ってまとめて差分だけ）。"""
    from app.knowledge import search_index

    for shard in shards:
        search_index.after_write(shard)


def trash(refs: list[str], *, now: float | None = None) -> dict:
    """文書をごみ箱へ移す。返り: {trashed: [ref], missing: [ref]}。存在しない・もうごみ箱にある ref は missing。"""
    now = time.time() if now is None else now
    trashed: list[str] = []
    missing: list[str] = []
    for shard, ids in _parse(refs).items():
        if not store.shard_path(shard).exists():
            missing += [f"{shard}:{i}" for i in ids]
            continue
        conn = store.connect(shard)
        try:
            conn.execute("BEGIN IMMEDIATE")
            tid = _trash_collection(conn, shard)
            moved = False
            for doc_id in ids:
                row = conn.execute(
                    "SELECT d.collection_id, d.ext_id, d.meta, c.name, c.kind, c.sensitivity, c.config FROM documents d "
                    "JOIN collections c ON c.id=d.collection_id WHERE d.id=?", (doc_id,)).fetchone()
                if row is None or int(row["collection_id"]) == tid:
                    missing.append(f"{shard}:{doc_id}")
                    continue
                meta = _meta(row["meta"])
                meta["deleted_at"] = now
                meta["trash"] = {"from": row["name"], "kind": row["kind"], "sensitivity": row["sensitivity"],
                                 "config": row["config"], "ext_id": row["ext_id"], "deleted_at": now}
                conn.execute("UPDATE documents SET collection_id=?, ext_id=NULL, meta=?, updated=? WHERE id=?",
                             (tid, json.dumps(meta, ensure_ascii=False), now, doc_id))
                conn.execute("UPDATE chunks SET collection_id=? WHERE doc_id=?", (tid, doc_id))
                trashed.append(f"{shard}:{doc_id}")
                moved = True
            if moved:
                store._bump_vectors(conn)   # noqa: SLF001 - 埋め込みの行列は断片の所属コレクションで絞る。読み直させる
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
    _reindex({r.split(":")[0] for r in trashed})
    return {"trashed": trashed, "missing": missing}


def restore(refs: list[str]) -> dict:
    """ごみ箱から元のコレクションへ戻す。返り: {restored: [ref], missing: [ref], conflicts: [ref]}。"""
    restored: list[str] = []
    missing: list[str] = []
    conflicts: list[str] = []
    for shard, ids in _parse(refs).items():
        if not store.shard_path(shard).exists():
            missing += [f"{shard}:{i}" for i in ids]
            continue
        conn = store.connect(shard)
        try:
            conn.execute("BEGIN IMMEDIATE")
            tid = _trash_collection(conn, shard)
            moved = False
            for doc_id in ids:
                row = conn.execute("SELECT collection_id, meta FROM documents WHERE id=?", (doc_id,)).fetchone()
                if row is None or int(row["collection_id"]) != tid:
                    missing.append(f"{shard}:{doc_id}")
                    continue
                meta = _meta(row["meta"])
                info = meta.pop("trash", {}) or {}
                meta.pop("deleted_at", None)
                dest = conn.execute("SELECT id FROM collections WHERE name=?", (info.get("from") or "",)).fetchone()
                if dest is None:   # 元のコレクションが無くなっていたら作り直す
                    now = time.time()
                    name = info.get("from") or f"restored-{shard}"
                    dest_id = int(conn.execute(
                        "INSERT INTO collections(name, kind, sensitivity, config, description, legacy_source, created, updated) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (name, info.get("kind") or "general", info.get("sensitivity") or "confidential",
                         info.get("config") or "{}", "", "", now, now)).lastrowid)
                else:
                    dest_id = int(dest[0])
                ext_id = info.get("ext_id")
                if ext_id is not None and conn.execute(
                        "SELECT 1 FROM documents WHERE collection_id=? AND ext_id=?", (dest_id, ext_id)).fetchone():
                    conflicts.append(f"{shard}:{doc_id}")   # 同じ識別子の文書が入り直している
                    continue
                conn.execute("UPDATE documents SET collection_id=?, ext_id=?, meta=?, updated=? WHERE id=?",
                             (dest_id, ext_id, json.dumps(meta, ensure_ascii=False), time.time(), doc_id))
                conn.execute("UPDATE chunks SET collection_id=? WHERE doc_id=?", (dest_id, doc_id))
                restored.append(f"{shard}:{doc_id}")
                moved = True
            if moved:
                store._bump_vectors(conn)   # noqa: SLF001
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
    _reindex({r.split(":")[0] for r in restored})
    return {"restored": restored, "missing": missing, "conflicts": conflicts}


def list_trash(*, now: float | None = None) -> list[dict]:
    """ごみ箱の中（新しく消した順）。画面のごみ箱が使う。守る資料の題名も出る（資料の一覧と同じ見え方）。"""
    from app.knowledge import library

    now = time.time() if now is None else now
    out: list[dict] = []
    for shard in DELETABLE_SHARDS:
        if not store.shard_path(shard).exists():
            continue
        conn = store.connect(shard)
        try:
            sql = library._SQL.replace("WHERE c.kind NOT IN ('conversation', 'trash')", "WHERE c.kind='trash'")   # noqa: SLF001
            for r in conn.execute(sql):
                row = library._row(shard, r)   # noqa: SLF001
                meta = _meta(conn.execute("SELECT meta FROM documents WHERE id=?", (r["id"],)).fetchone()[0])
                deleted = float(meta.get("deleted_at") or 0)
                out.append({"ref": row["ref"], "category": row["category"], "number": row.get("number") or "",
                            "title": row.get("title_ja") or row.get("title") or "", "sensitivity": row["sensitivity"],
                            "from": (meta.get("trash") or {}).get("from", ""), "deleted_at": deleted,
                            "purge_at": deleted + RETENTION_DAYS * 86400,
                            "days_left": max(0, int((deleted + RETENTION_DAYS * 86400 - now) // 86400) + 1)})
        finally:
            conn.close()
    return sorted(out, key=lambda r: -r["deleted_at"])


def _blob_users(sha: str) -> bool:
    """どこかの文書が、この blob（原本・図表・抽出）を使っているか。"""
    for shard in store.SHARDS:
        if not store.shard_path(shard).exists():
            continue
        conn = store.connect(shard)
        try:
            if conn.execute("SELECT 1 FROM document_assets WHERE sha256=? LIMIT 1", (sha,)).fetchone() or \
                    conn.execute("SELECT 1 FROM documents WHERE sha256=? LIMIT 1", (sha,)).fetchone():
                return True
        finally:
            conn.close()
    return False


def _drop_blob(sha: str) -> None:
    from app.knowledge import storage

    info = store.blob_info(sha)
    if info is None:
        return
    shard, row = info
    names = {row["location"], *storage.backup_targets()}
    for name in names:
        try:
            path = storage.blob_dir(name) / sha[:2] / sha
        except storage.StorageError:
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("原本のファイルを消せませんでした: %s", path)
    conn = store.connect(shard)
    try:
        conn.execute("DELETE FROM blobs WHERE sha256=?", (sha,))
        conn.commit()
    finally:
        conn.close()


def purge(refs: list[str]) -> int:
    """ごみ箱の文書を本当に消す（ごみ箱の中のものだけ）。消した件数を返す。"""
    done = 0
    for shard, ids in _parse(refs).items():
        if not store.shard_path(shard).exists():
            continue
        ref = store.find_collection(trash_name(shard))
        if ref is None:
            continue
        for doc_id in ids:
            conn = store.connect(shard)
            try:
                if conn.execute("SELECT 1 FROM documents WHERE id=? AND collection_id=?", (doc_id, ref.id)).fetchone() is None:
                    continue
                shas = {r[0] for r in conn.execute("SELECT sha256 FROM document_assets WHERE doc_id=?", (doc_id,))}
                shas |= {r[0] for r in conn.execute("SELECT sha256 FROM documents WHERE id=? AND sha256<>''", (doc_id,))}
            finally:
                conn.close()
            if store.delete_document(ref.name, doc_id):
                done += 1
                for sha in shas:
                    if sha and not _blob_users(sha):
                        _drop_blob(sha)
    if done:
        _reindex(set(_parse(refs)))
    return done


def sweep(*, now: float | None = None) -> int:
    """保存の期間（30 日）を過ぎたごみ箱の文書を本当に消す。毎日の掃除（news_loop が tick 経由で呼ぶ）。"""
    now = time.time() if now is None else now
    due: list[str] = []
    for item in list_trash(now=now):
        if item["purge_at"] <= now:
            due.append(item["ref"])
    for start in range(0, len(due), MAX_REFS):
        purge(due[start:start + MAX_REFS])
    return len(due)


async def tick() -> None:
    """24 時間に 1 回、掃除する（失敗は握る）。"""
    import asyncio

    if time.monotonic() - _last_sweep[0] < _SWEEP_EVERY and _last_sweep[0]:
        return
    _last_sweep[0] = time.monotonic()
    try:
        count = await asyncio.to_thread(sweep)
        if count:
            logger.info("ごみ箱の資料を %s 件、本当に消しました", count)
    except Exception:  # noqa: BLE001
        logger.exception("ごみ箱の掃除に失敗しました")


# ---- 置き場（コレクション）ごと消す・戻す（2026-12-05 利用者「置き場を全部削除したら本が完全に消えた。不具合では？」） ----
# 置き場の削除も文書の削除と同じごみ箱（上の trash / restore）を通す。中身の文書をごみ箱へ移し、利用者が作った置き場は空になった行を消す
# （戻すと trash.restore が同じ名前・設定で作り直す）。本・規格・ニュースのような決まった置き場（collection_groups.FIXED）は、
# 置き場そのものを残して中身だけをごみ箱へ入れる（コードが自動で作り直す物で、消しても勝手に空で戻り、本の取り込み口などが前提にしているため）。
# 守る資料・規格も同じ後始末（文書の meta.policy＝判定シートの記録はそのまま付いて動き、完全に消すのは purge だけ）。

def _collection_docs(name: str) -> tuple[str, list[dict]]:
    ref = store.find_collection(name)
    if ref is None or name.startswith(RESERVED_PREFIX):
        raise store.KnowledgeError(f"コレクションがありません: {name}")
    if ref.shard not in DELETABLE_SHARDS:
        raise store.KnowledgeError("ニュースの置き場は集め直せる写しなので、ここからは消せません（ニュースの設定から）")
    conn = store.connect(ref.shard)
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, sensitivity, ai_use, meta FROM documents WHERE collection_id=? ORDER BY id", (ref.id,))]
    finally:
        conn.close()
    return ref.shard, rows


def preview_collection(name: str) -> dict:
    """置き場を消すと何がごみ箱へ入るか（件数と種類。本文は読まない・書き込まない）。画面の確認に出す。"""
    from app.knowledge import collection_groups, policy_sheet

    shard, rows = _collection_docs(name)
    ref = store.require_collection(name)
    protected = books = standards = 0
    conn = store.connect(shard)
    try:
        chunks = int(conn.execute("SELECT COUNT(*) FROM chunks WHERE collection_id=?", (ref.id,)).fetchone()[0])
    finally:
        conn.close()
    for r in rows:
        meta = _meta(r["meta"])
        doc = {"shard": shard, "sensitivity": r["sensitivity"], "ai_use": r["ai_use"], "meta": meta, "collection": name}
        protected += 1 if policy_sheet.read(doc).get("protected", True) else 0      # 扱いの判定は判定シートだけが決める（読むだけ）
        books += 1 if ref.kind == "book" or meta.get("category") == "book" else 0
        standards += 1 if shard == "standards" else 0
    fixed = collection_groups.is_fixed(name)
    return {"collection": name, "documents": len(rows), "chunks": chunks, "protected": protected, "books": books, "standards": standards,
            "fixed": fixed, "keeps_collection": fixed, "retention_days": RETENTION_DAYS}


def trash_collection(name: str, *, now: float | None = None) -> dict:
    """置き場の中身をごみ箱へ。決まった置き場は置き場を残し、そうでなければ空になった置き場の行も消す。"""
    from app.knowledge import collection_groups

    info = preview_collection(name)
    shard, rows = _collection_docs(name)
    refs = [f"{shard}:{r['id']}" for r in rows]
    done: list[str] = []
    for start in range(0, len(refs), MAX_REFS):
        done += trash(refs[start:start + MAX_REFS], now=now)["trashed"]
    removed = False
    if not collection_groups.is_fixed(name):
        _, left = _collection_docs(name)
        if not left:
            store.delete_collection(name)     # 中身はもうごみ箱にある（空の行だけを消す）
            removed = True
    return {**info, "trashed": len(done), "collection_removed": removed}


def restore_collection(name: str) -> dict:
    """ごみ箱の中から、元の置き場が name の文書をすべて戻す（置き場が無ければ作り直される）。"""
    refs = [i["ref"] for i in list_trash() if i["from"] == name]
    if not refs:
        raise store.KnowledgeError("ごみ箱にこの置き場の資料はありません")
    out = {"restored": [], "missing": [], "conflicts": []}
    for start in range(0, len(refs), MAX_REFS):
        part = restore(refs[start:start + MAX_REFS])
        for k in out:
            out[k] += part[k]
    return out


def trashed_collections(items: list[dict] | None = None) -> list[dict]:
    """ごみ箱の中身を、元の置き場ごとにまとめる（置き場ごと戻す入口）。"""
    groups: dict[str, dict] = {}
    for it in (list_trash() if items is None else items):
        g = groups.setdefault(it["from"] or "", {"collection": it["from"], "count": 0, "deleted_at": 0.0, "purge_at": 0.0, "days_left": 0})
        g["count"] += 1
        g["deleted_at"] = max(g["deleted_at"], it["deleted_at"])
        g["purge_at"] = max(g["purge_at"], it["purge_at"])
        g["days_left"] = max(g["days_left"], it["days_left"])
    return sorted((g for g in groups.values() if g["collection"]), key=lambda g: -g["deleted_at"])
