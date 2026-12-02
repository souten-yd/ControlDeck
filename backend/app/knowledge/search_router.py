"""資料の串刺し検索 API: GET /api/v1/search（2026-12-02）。中身は knowledge/unified_search（route_map: search-unified）。

引数: q・types（news,patent,standard,paper,general,thing,event。省略で全部）・from/to（日付 YYYY[-MM[-DD]]）・publisher・assignee・section（CPC の大分類 A〜H）・
source（local・noesis）・sort（relevance・newest）・page・per_page・fields（title,abstract,claims,problem,solution,effects,body,scope,number）・claims（independent|all）・collection（範囲の指定。繰り返し可）。
戻り: items・facets・took_ms・timing_ms（内訳）・notes・total・page・pages・query。権限は knowledge の閲覧（workflows.run）と同じ。監査は語でなく長さだけ。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.database import get_db
from app.knowledge import search_index, unified_search
from app.models import User
from app.security.deps import require_permission

router = APIRouter(tags=["search"])
VIEW = Depends(require_permission("workflows.run"))


@router.get("/search")
async def search(
        request: Request, q: str = Query(min_length=1, max_length=500), types: str = Query("", max_length=120),
        date_from: str = Query("", alias="from", max_length=10), date_to: str = Query("", alias="to", max_length=10),
        publisher: str = Query("", max_length=120), assignee: str = Query("", max_length=300), section: str = Query("", max_length=1),
        source: str = Query("", pattern="^(|local|noesis)$"), sort: str = Query("relevance", pattern="^(relevance|newest)$"),
        page: int = Query(1, ge=1, le=100), per_page: int = Query(20, ge=1, le=50),
        fields: str = Query("", max_length=120), claims: str = Query("all", pattern="^(all|independent)$"),
        collection: list[str] = Query(default=[]), user: User = VIEW, db: Session = Depends(get_db)):
    try:
        bad = [f for f in fields.split(",") if f.strip() and f.strip() not in search_index.FIELDS]
        if bad:
            raise unified_search.SearchError(f"fields に未知の欄があります: {bad}。{list(search_index.FIELDS)} から選びます")
        params = unified_search.Params(
            q=q, types=unified_search.parse_types(types), date_from=unified_search._date(date_from), date_to=unified_search._date(date_to),
            publisher=publisher, assignee=assignee, section=section.upper(), source=source, sort=sort, page=page, per_page=per_page,
            collections=tuple(collection), consumer="human", user_id=user.id,
            fields=tuple(f.strip() for f in fields.split(",") if f.strip()), claims=claims)
        out = await unified_search.search(params)
    except unified_search.SearchError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    out = {k: v for k, v in out.items() if not k.startswith("_")}
    audit.record(db, "knowledge.search", user=user, resource_type="knowledge", result="success", request=request,
                 metadata={"query_len": len(q), "types": out["query"]["types"], "count": out["total"], "noesis": out["query"]["noesis_used"],
                           "took_ms": out["took_ms"]})
    return out
