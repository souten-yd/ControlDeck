"""公開の特許・規格を Noesis の知識の分野へ送る定期の同期（2026-12-02 利用者「Noesis への同期と検索、横断検索などもお願いします」）。

送る道の本体は knowledge/noesis_migrate（run・verify。差分だけ・冪等・再開できる・元は読み取り専用）。ここはそれを **いつ・どの分野を・どう戻すか** で包むだけ（新しい通信の道・判定は作らない）。
- 分野: patents（公開の公報 → Noesis の patents_public）・standards（米国政府の公開規格 → standards_public）。一般（general）は N4 の移行の道具で別に移す。
- 守り: 公開かつ AI 利用可のものだけ（判定は protection・noesis_migrate.classify）。案件・アイデア・購入した規格・区分が公開でないものは読まない。送る先は連携の鍵の公開の範囲だけ（金庫の分野へは書かない）。
- 取り下げ: 一度送った文書が、元で消えた・守る資料に変わった（条件を満たさなくなった）ときは、この道具が入れた文書（識別子 controldeck:）に限り Noesis からも消す（墓標は Noesis が残す）。
  元の DB が読めない・消す数が異様に多い（Noesis の半分超かつ 5 件超）ときは消さず止める（元の取り違えで全件が消えないように）。
- 設定: news.hub.features.docs_sync（既定は切）。切のときは tick は何もしない。手動は POST /api/news/hub/docs-sync（Job。dry_run=true なら書かない計画だけ）。
- 状態: data_dir/noesis-docs-sync/state.json（分野ごとの最後の実行・件数・エラー）。画面・診断は status() を読む。
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time

from app.config import data_dir
from app.knowledge import noesis_migrate as nm
from app.knowledge import store
from app.news import hub_link

logger = logging.getLogger("control_deck.knowledge.noesis_docs_sync")

DOMAINS = ("patents", "standards")
INTERVAL_SECONDS = 3600.0
RETRACT_LIMIT_RATIO = 0.5
RETRACT_LIMIT_MIN = 5
_lock = threading.Lock()
_last_try = [0.0]


def _path():
    p = data_dir() / "noesis-docs-sync"
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    return p / "state.json"


def _read() -> dict:
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(state: dict) -> None:
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(_path())


def enabled() -> bool:
    from app.news import settings as news_settings

    return bool(news_settings.load()["hub"]["features"].get("docs_sync")) and hub_link.ready()


def status() -> dict:
    state = _read()
    return {"enabled": enabled(), "domains": {d: state.get(d) for d in DOMAINS}, "interval_minutes": int(INTERVAL_SECONDS // 60)}


def retract(source_db, target: nm.Target, domain: str, embed_model: str, *, apply: bool) -> dict:
    """元で消えた・条件を満たさなくなった文書を、Noesis から取り下げる（この道具が入れたものだけ）。apply=False は数えるだけ。"""
    conn = nm.open_ro(source_db)
    try:
        items, _skipped, _n = nm.select(conn, embed_model=embed_model, domain=domain, target_shard=target.shard)
    finally:
        conn.close()
    keep = {it.ident for it in items}
    theirs = target.manifest()
    extra = {i: row for i, row in theirs.items() if i not in keep}
    out = {"candidates": len(extra), "deleted": 0, "failed": 0, "held": ""}
    if not extra:
        return out
    if len(extra) > RETRACT_LIMIT_MIN and len(extra) > RETRACT_LIMIT_RATIO * len(theirs):
        out["held"] = f"取り下げが多すぎます（{len(extra)}/{len(theirs)} 件）。元の取り違えかもしれないので止めました。確かめて手で実行してください"
        return out
    if not apply:
        return out
    for ident, row in extra.items():
        try:
            target.call("DELETE", f"/knowledge/documents/{target.shard}/{int(row['id'])}")
            out["deleted"] += 1
        except hub_link.HubError as exc:
            out["failed"] += 1
            logger.info("取り下げに失敗しました（%s）: %s", ident, exc.message)
    return out


def sync_domain(domain: str, *, apply: bool = True, target: nm.Target | None = None, source_db=None, progress=None, embed_model: str | None = None) -> dict:
    """1 分野を送る（同期。スレッドで呼ぶ）。target を渡さなければ、つないでいる本番の Noesis の公開の分野。戻りは run() の報告＋取り下げ。"""
    if domain not in DOMAINS:
        raise nm.MigrateError(f"分野は {', '.join(DOMAINS)} のどれかです")
    dom = nm.domain_of(domain)
    embed = nm._default_embed_model() if embed_model is None else embed_model  # noqa: SLF001
    source = source_db or store.shard_path(dom.source)
    if not nm.Path(source).is_file():      # この分野の DB がまだ無い（取り込み前）。何もしない
        return {"domain": domain, "skipped": "no_source", "selected": 0}
    target = target or nm.Target(None, None, dom.target)
    report = nm.run(source, target, apply=apply, embed_model=embed, progress=progress, domain=domain)
    if report.get("remote_error"):
        return {**report, "retract": None}
    report["retract"] = retract(source, target, domain, embed, apply=apply)
    return report


def run_all(*, apply: bool = True, domains=DOMAINS, progress=None, target_for=None, source_for=None) -> dict:
    """分野ごとに送る。1 分野の失敗で他を止めない。実行の状態を state.json へ残す。target_for・source_for は検証用（分野名 → 宛先・元の DB）。"""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "skipped": "running", "domains": {}}
    try:
        state = _read()
        out: dict = {}
        for d in domains:
            started = time.time()
            try:
                rep = sync_domain(d, apply=apply, target=target_for(d) if target_for else None, source_db=source_for(d) if source_for else None, progress=progress)
                keys = ("selected", "skipped", "plan", "written", "errors", "retract", "remote_error", "elapsed_sec")
                row = {"at": hub_link.now_iso(), "mode": "apply" if apply else "dry_run", "ok": not rep.get("errors") and not rep.get("remote_error"), **{k: rep[k] for k in keys if k in rep}}
            except (nm.MigrateError, hub_link.HubError) as exc:
                row = {"at": hub_link.now_iso(), "mode": "apply" if apply else "dry_run", "ok": False, "error": (getattr(exc, "message", None) or str(exc))[:200]}
            row["seconds"] = round(time.time() - started, 1)
            out[d] = row
            if apply:
                state[d] = row
        if apply:
            _write(state)
        return {"ok": all(r["ok"] for r in out.values()), "skipped": "", "domains": out}
    finally:
        _lock.release()


async def run_job(job, *, dry_run: bool = False, domains=DOMAINS) -> dict:
    """Job の本体。進み具合を Job に出す。"""
    def progress(message: str) -> None:
        logger.info("Noesis への文書の同期: %s", message)

    result = await asyncio.to_thread(run_all, apply=not dry_run, domains=tuple(domains), progress=progress)
    return result


async def tick() -> None:
    """見張り（news/hub_sync.tick が呼ぶ）。切なら何もしない。間隔が来ていれば送る。失敗は握る。"""
    if not enabled():
        return
    now = time.monotonic()
    if _last_try[0] and now - _last_try[0] < INTERVAL_SECONDS:
        return
    _last_try[0] = now
    try:
        result = await asyncio.to_thread(run_all)
        if not result.get("ok") and not result.get("skipped"):
            logger.warning("Noesis への文書の同期に失敗した分野があります: %s", {d: r.get("error") or r.get("errors") for d, r in result["domains"].items() if not r.get("ok")})
    except Exception:  # noqa: BLE001 - 1 回の失敗で見張りを止めない
        logger.exception("Noesis への文書の同期に失敗しました")
