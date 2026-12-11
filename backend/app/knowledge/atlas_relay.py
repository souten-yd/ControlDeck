"""技術の体系（Knowledge Atlas）の中継: /api/v1/knowledge/atlas/*（2026-12-11。設計 docs/design-knowledge-atlas.md §7・計画 §10）。

ブラウザは Noesis の連携の鍵を持たない。体系の画面は、ここ（ControlDeck）が `news/hub_link.call` の 1 本で Noesis の atlas の API を呼んで返す。
通信の道は増やさない（route_map: ext-news-hub-link）。ここは「口の対応表」と「守りの絞り込み」だけを持つ。

## 決まり
- **範囲は公開だけ**: Noesis へは `include_vault` を一度も渡さない（ブラウザから来た値は捨てる）。金庫の分野の根拠は、体系の画面に出ない
  （守る資料は既存の Knowledge と同じく、手元の LLM の経路でしか触れない）。読む権限は Knowledge の閲覧（workflows.run）と同じ。
- **書くのは 3 つだけ**（本の「深く読む」の列に入れる・外す・「取り込む」に直す）。権限は workflows.edit・監査 knowledge.atlas.*。選別（triage）・mentions・claims など
  PC の係が書き戻す口は中継しない。
- **理由の分かる失敗**: つながっていない・届かないは 503（文言つき）、Noesis が断った・古い Noesis は 502／404。画面は 503 を「Noesis につながっていません」の空の枠にする。
- 通信は同期の httpx なので `asyncio.to_thread` に出す（イベントループを止めない）。ページの画像も同じ口からだけ取る（NDL へは直接行かない）。
- 本の詳細（目次）は、Noesis に `GET /atlas/books/{pid}` が無い間、文書 id（一覧の行の `id`）から `GET /knowledge/documents/books/{id}` を引く。
  一覧を中継したときに pid → id を覚えておき（小さな LRU）、画面は id を知っていれば `?id=` でも渡す。
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections import OrderedDict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.database import get_db
from app.models import User
from app.news import hub_link
from app.security.deps import require_permission

logger = logging.getLogger("control_deck.knowledge.atlas_relay")

router = APIRouter(prefix="/knowledge/atlas", tags=["knowledge-atlas"])
VIEW = Depends(require_permission("workflows.run"))
EDIT = Depends(require_permission("workflows.edit"))

HEADERS = {"X-Requested-With": "Noesis"}
TIMEOUT = 10.0
IMAGE_TIMEOUT = 45.0       # 画像は Noesis が NDL から 1 枚取りに行くことがある（礼儀の待ちを含む）
PID_RE = re.compile(r"^\d{1,12}$")
BOOK_FIELDS = ("title", "volume", "authors", "publisher", "year", "ndc", "ndc9", "ndlc", "ndlsh", "rights", "access", "stage", "text_format", "text_status", "error", "koma_count", "priority",
               "triage", "ocr", "toc", "attribution", "pid")
NOT_LINKED = "Noesis につながっていません。体系は Noesis に置いています（設定 › ニュース › Noesis でつなぎます）"

_ids: "OrderedDict[str, int]" = OrderedDict()      # pid → 文書 id（本の詳細を引くため。一覧を中継したときに覚える）
_IDS_MAX = 5000


def _remember(items: object) -> None:
    for row in items if isinstance(items, list) else []:
        if isinstance(row, dict) and isinstance(row.get("id"), int) and isinstance(row.get("pid"), str) and PID_RE.match(row["pid"]):
            _ids[row["pid"]] = row["id"]
            _ids.move_to_end(row["pid"])
    while len(_ids) > _IDS_MAX:
        _ids.popitem(last=False)


def _pid(pid: str) -> str:
    if not PID_RE.match(pid):
        raise HTTPException(status_code=422, detail="PID は数字だけです")
    return pid


def _fail(exc: hub_link.HubError) -> HTTPException:
    """Noesis の失敗を、画面が分けて見せられる状態へ。つながらない・届かない → 503。Noesis が断った → 502。古い Noesis（口が無い）→ 404。"""
    s = exc.status
    if s == 0:
        return HTTPException(status_code=503, detail=f"Noesis に届きません。{exc.message[:160]}")
    if s in (401, 403):
        return HTTPException(status_code=502, detail="Noesis が認証を断りました。設定でつなぎ直してください")
    if s in (404, 405):
        return HTTPException(status_code=404, detail=exc.message[:200] or "Noesis にその口・項目がありません（Noesis の更新が要るかもしれません）")
    if s in (400, 409, 422):
        return HTTPException(status_code=s, detail=exc.message[:300])
    return HTTPException(status_code=502, detail=f"Noesis が失敗を返しました（{s}）。{exc.message[:160]}")


def _check_linked() -> None:
    if not hub_link.ready():
        raise HTTPException(status_code=503, detail=NOT_LINKED)


def _call(method: str, path: str, *, params: dict | None = None, json_body: dict | None = None, raw: bool = False, timeout: float = TIMEOUT):
    _check_linked()
    clean = {k: v for k, v in (params or {}).items() if v not in (None, "") and k != "include_vault"}      # 鍵の範囲は公開だけ。ブラウザの include_vault は捨てる
    try:
        return hub_link.call(method, path, params=clean or None, json_body=json_body, headers=HEADERS, raw=raw, timeout=timeout)
    except hub_link.HubError as exc:
        raise _fail(exc) from None


async def _get(path: str, params: dict | None = None, *, timeout: float = TIMEOUT) -> Any:
    return await asyncio.to_thread(lambda: _call("GET", path, params=params, timeout=timeout))


# ---- 読む ----

@router.get("/status")
async def status(user: User = VIEW):
    """取り込みの帯・空の判定。つながっていないときも 200 で {linked: false} を返す（体系タブの空の枠が 1 回の問いで決まる）。"""
    if not hub_link.ready():
        return {"linked": False, "reason": "not_linked", "message": NOT_LINKED}
    try:
        out = await _get("/atlas/status")
    except HTTPException as exc:
        if exc.status_code == 503:
            return {"linked": False, "reason": "unreachable", "message": str(exc.detail)}
        raise
    return {"linked": True, **(out if isinstance(out, dict) else {})}


@router.get("/taxonomy")
async def taxonomy(scheme: str = Query("field", pattern="^(field|ndc|ndc9|ndlc|ndlsh)$"), user: User = VIEW):
    return await _get("/atlas/taxonomy", {"scheme": scheme})


@router.get("/fields/{code}/concepts")
async def field_concepts(code: str, limit: int = Query(50, ge=1, le=200), cursor: str = Query("", max_length=20), sub: str = Query("", max_length=40), user: User = VIEW):
    if not re.match(r"^[A-Za-z0-9_.\-]{1,40}$", code):
        raise HTTPException(status_code=422, detail="分野のコードが正しくありません")
    return await _get(f"/atlas/fields/{code}/concepts", {"limit": limit, "cursor": cursor, "sub": sub})


@router.get("/concepts/{concept_id}")
async def concept(concept_id: int, include_hidden: int = Query(0, ge=0, le=1), user: User = VIEW):
    return await _get(f"/atlas/concepts/{int(concept_id)}", {"include_hidden": include_hidden or None})


@router.get("/concepts/{concept_id}/books")
async def concept_books(concept_id: int, decade: int | None = Query(None, ge=0, le=3000), cursor: str = Query("", max_length=20), limit: int = Query(50, ge=1, le=200), user: User = VIEW):
    out = await _get(f"/atlas/concepts/{int(concept_id)}/books", {"decade": decade, "cursor": cursor, "limit": limit})
    _remember(out.get("items") if isinstance(out, dict) else None)
    return out


@router.get("/books")
async def books(field: str = Query("", max_length=40), sub: str = Query("", max_length=40), q: str = Query("", max_length=200), stage: str = Query("", pattern="^(|P[0-5])$"),
                cursor: str = Query("", max_length=400), limit: int = Query(50, ge=1, le=200), user: User = VIEW):
    out = await _get("/atlas/books", {"field": field, "sub": sub, "q": q, "stage": stage, "cursor": cursor, "limit": limit})
    _remember(out.get("items") if isinstance(out, dict) else None)
    return out


@router.get("/books/{pid}")
async def book(pid: str, id: int | None = Query(None, ge=1), user: User = VIEW):
    """本 1 冊の書誌と目次（meta の決まった欄だけ）。文書 id（id か、一覧を中継したときに覚えた物）から Noesis の文書を引く。"""
    _pid(pid)
    doc_id = id or _ids.get(pid)
    if doc_id is None:
        try:
            out = await _get(f"/atlas/books/{pid}")      # Noesis が本 1 冊の口を持ったとき
            return _book_view(pid, out if isinstance(out, dict) else {})
        except HTTPException as exc:
            if exc.status_code == 404:
                raise HTTPException(status_code=404, detail="この本の書誌を引くには、一覧から開くか、Noesis の更新が要ります") from None
            raise
    out = await _get(f"/knowledge/documents/books/{int(doc_id)}")
    return _book_view(pid, out if isinstance(out, dict) else {}, doc_id=int(doc_id))


def _book_view(pid: str, doc: dict, *, doc_id: int | None = None) -> dict:
    meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else doc
    view = {k: meta.get(k) for k in BOOK_FIELDS if k in meta}
    view.update({"pid": pid, "id": doc_id or doc.get("id"), "title": doc.get("title") or meta.get("title") or ""})
    view.setdefault("toc", [])
    return view


@router.get("/books/{pid}/concepts")
async def book_concepts(pid: str, user: User = VIEW):
    return await _get(f"/atlas/books/{_pid(pid)}/concepts")


@router.get("/books/{pid}/page/{koma}/text")
async def page_text(pid: str, koma: int, user: User = VIEW):
    if koma < 1 or koma > 100000:
        raise HTTPException(status_code=422, detail="コマの番号が正しくありません")
    return await _get(f"/knowledge/books/{_pid(pid)}/page/{koma}/text")


@router.get("/books/{pid}/page/{koma}")
async def page_image(pid: str, koma: int, w: int | None = Query(None, ge=64, le=2400), cached_only: int = Query(0, ge=0, le=1), user: User = VIEW):
    """ページの画像（JPEG）。置き場に無ければ Noesis が NDL から 1 枚取る（取っている間は 202）。cached_only=1 は置き場だけ（無ければ 204）。"""
    if koma < 1 or koma > 100000:
        raise HTTPException(status_code=422, detail="コマの番号が正しくありません")
    response = await asyncio.to_thread(lambda: _call("GET", f"/knowledge/books/{_pid(pid)}/page/{koma}", params={"w": w, "cached_only": cached_only or None}, raw=True, timeout=IMAGE_TIMEOUT))
    if response.status_code in (202, 204):
        headers = {"Retry-After": response.headers.get("retry-after", "2")} if response.status_code == 202 else {}
        return Response(status_code=response.status_code, headers=headers)
    return Response(content=response.content, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400"})


@router.get("/suggest")
async def suggest(q: str = Query("", max_length=100), limit: int = Query(8, ge=1, le=20), user: User = VIEW):
    out = await _get("/atlas/suggest", {"q": q, "limit": limit})
    return out


# ---- 書く（3 つだけ） ----

class PriorityBody(BaseModel):
    target: str = Field(default="P5", pattern="^P[1-5]$")


@router.post("/books/{pid}/priority")
async def priority_set(pid: str, request: Request, body: PriorityBody | None = None, user: User = EDIT, db: Session = Depends(get_db)):
    """「この本を深く読む」（最優先の列へ）。応答に列の位置。確認なしで入る（取り消せる・破壊的でない）。"""
    _pid(pid)
    out = await asyncio.to_thread(lambda: _call("POST", f"/atlas/books/{pid}/priority", json_body={"target": (body or PriorityBody()).target}))
    audit.record(db, "knowledge.atlas.priority_set", user=user, resource_type="atlas_book", resource_id=pid, request=request)
    return out


@router.delete("/books/{pid}/priority")
async def priority_unset(pid: str, request: Request, user: User = EDIT, db: Session = Depends(get_db)):
    _pid(pid)
    out = await asyncio.to_thread(lambda: _call("DELETE", f"/atlas/books/{pid}/priority"))
    audit.record(db, "knowledge.atlas.priority_unset", user=user, resource_type="atlas_book", resource_id=pid, request=request)
    return out


@router.post("/books/{pid}/include")
async def include(pid: str, request: Request, user: User = EDIT, db: Session = Depends(get_db)):
    """選別で「保留」「取り込まない」になった本を、取り込む流れへ戻す。"""
    _pid(pid)
    out = await asyncio.to_thread(lambda: _call("POST", f"/atlas/books/{pid}/include"))
    audit.record(db, "knowledge.atlas.include", user=user, resource_type="atlas_book", resource_id=pid, request=request)
    return out
