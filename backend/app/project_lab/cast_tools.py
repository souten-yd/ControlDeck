"""AI アシスタント（MCP）が Project Lab「声と立ち絵」を使う道具 4 本: import・status・request・lines。agent_mcp.py から呼ぶ。

- プロジェクトは **token の claims（project_id）から決める**。引数では受けない（別のプロジェクトは触れない。project_input_grant と同じ）。
- 権限は画面の API（cast_router.py）と同じ: 見る・見積りは project_lab.view、取り込み・依頼・開始は project_lab.run と workflows.run。
- **人の確認は道具にしない**: 候補を選ぶ・聴いて採用する・取り消すのは画面だけ（採用の道具は無い）。agent は人物を決めて依頼を出し、
  利用者に画面の直接のリンクを渡して聴いてもらう。
- 重い処理は列へ積むだけ（GPU の作業は cast_flow の作業列が 1 本ずつ回す）。道具の呼び出し自体は軽く、結果は件数＋最大 5 行に絞る。
  そのため子エージェントへは分けない（provider.py の _SUBAGENT_TOOLS は GPU を直に要求する sonic.* / media.scene.* だけ。ここは主の会話に載せる）。
- 誤りは is_error＋fix の本文で返す（HTTP の 422 を握り潰す橋で「request failed」だけにならないように）。
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.audit import service as audit
from app.models import User
from app.project_lab import cast_bulk, cast_exec, cast_flow, cast_store
from app.project_lab.cast_store import CastError

logger = logging.getLogger("control_deck.project_lab.cast_tools")

IMPORT_TOOL = "control_deck.project_cast_import"
STATUS_TOOL = "control_deck.project_cast_status"
REQUEST_TOOL = "control_deck.project_cast_request"
LINES_TOOL = "control_deck.project_cast_lines"
TOOLS = (IMPORT_TOOL, STATUS_TOOL, REQUEST_TOOL, LINES_TOOL)
# 作業列へ積む・台帳を書く道具（読み取りの担い手には渡さない）
WRITE_TOOLS = frozenset({IMPORT_TOOL, REQUEST_TOOL, LINES_TOOL})

ROWS_MAX = 5            # 一覧で返す行の上限の既定（件数は別に返す）
LIMIT_MAX = 50
STATUS_LABEL = {"idle": "未着手", "draft": "下書き", "submitted": "受付（順番待ち）", "working": "作業中",
                "review": "確認待ち（画面で聴いて決める）", "done": "完了"}
STATUS_ORDER = ("review", "working", "submitted", "draft", "idle", "done")
REQUEST_FIX = ("voice", "image", "both")
LINES_MODES = ("rebuild", "review", "asr")
LINES_ACTIONS = ("plan", "start")


def cast_url(project_id: str, pid: str = "") -> str:
    """画面の直接のリンク（ControlDeck の相対パス。人物を渡せばその人物の画面）。"""
    return f"/project-lab/{project_id}/cast" + (f"/{pid}" if pid else "")


def error_result(error: str, fix: str) -> dict[str, Any]:
    return {"is_error": True, "error": error, "fix": fix}


def _clip(text: object, n: int = 160) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


# ---------------------------------------------------------------- 定義

def definitions(project_id: object, permissions: set[str]) -> list[dict[str, Any]]:
    """token にプロジェクトがあるときだけ出す。権限ごとに出し分ける。"""
    if not isinstance(project_id, str) or "project_lab.view" not in permissions:
        return []
    # 書く道具は SonicForge（声）が入っていて有効で sonic.voice.cast が使えるときだけ出す。状態の読み取りは常に出す（理由を返す）
    can_run = {"project_lab.run", "workflows.run"}.issubset(permissions) and cast_exec.availability(permissions) is None
    pid = {"type": "string", "minLength": 1, "maxLength": 64, "description": "人物 id（cast.json の id）。例: p1"}
    tools: list[dict[str, Any]] = []
    if can_run:
        tools.append({
            "name": IMPORT_TOOL,
            "description": (
                "このプロジェクトの中の cast.json（人物の台帳。形は docs/project-lab-cast.md）を検証して取り込む。"
                "誤りがあれば 1 件も取り込まず、人物ごとの誤りの一覧を返す（直して呼び直す）。"
                "返り値: {imported, errors[], warnings[], url}。warnings は Irodori の注意（歳と性別の書き出し・ref_text 15〜40 字・日本語）。"
                "既存の人物の状態は id が同じなら残る。例: {\"relative_path\": \"cast/cast.json\"}"
            ),
            "inputSchema": {"type": "object", "additionalProperties": False, "required": ["relative_path"], "properties": {
                "relative_path": {"type": "string", "minLength": 1, "maxLength": 512,
                                  "description": "プロジェクトの中の cast.json の相対パス。例: cast/cast.json"}}},
        })
    tools.append({
        "name": STATUS_TOOL,
        "description": (
            "声と立ち絵の状態（読み取り専用）。人物ごとの状態（未着手・下書き・受付・作業中・確認待ち・完了）・採用した声の版・"
            "台詞の合格／要確認／外した／未評価の数・台詞が古い（声を採用し直したのに台詞が前の声）・失敗の理由、と作業列。"
            f"一覧は確認待ち・作業中を先に最大 {ROWS_MAX} 件（limit で 1〜{LIMIT_MAX}）。person_id を渡すとその人物の詳細。"
            "例: {\"status\": \"review\"} {\"person_id\": \"p1\"}"
        ),
        "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
            "person_id": pid,
            "status": {"type": "string", "enum": list(STATUS_ORDER), "description": "この状態の人物だけ"},
            "stale_lines": {"type": "boolean", "description": "true なら台詞が古い人物だけ"},
            "limit": {"type": "integer", "minimum": 1, "maximum": LIMIT_MAX, "description": f"返す行数（既定 {ROWS_MAX}）"}}},
    })
    if can_run:
        tools.append({
            "name": REQUEST_TOOL,
            "description": (
                "人物 1 人に直す依頼を出す。画面の「受け付ける」と同じ道（受け付けると内容は固定され、作業列へ入る）。"
                "fix は voice（声）・image（立ち絵）・both。caption（声の説明文。日本語の自然文で先頭に歳と性別）・ref_text（読む文 15〜40 字）を"
                "直接渡せる。候補を選ぶ・聴いて採用するのは人の確認で、画面でしかできない（この道具は採用しない）。"
                "出したら利用者へ返り値の url を渡して聴いてもらう。受付済みの人物は断る（画面で取り消す）。"
                "例: {\"person_id\": \"p1\", \"fix\": \"voice\", \"gender\": \"男\", \"age\": 43, \"caption\": \"43歳の男性。低くかすれた声で、短く言い切る。\"}"
            ),
            "inputSchema": {"type": "object", "additionalProperties": False, "required": ["person_id", "fix"], "properties": {
                "person_id": pid,
                "fix": {"type": "string", "enum": list(REQUEST_FIX), "description": "直す方。voice・image・both"},
                "gender": {"type": "string", "enum": ["男", "女", "中性"], "description": "正解の性別（省略で台帳のまま）"},
                "age": {"type": "integer", "minimum": 1, "maximum": 120, "description": "正解の年齢（省略で台帳のまま）"},
                "note": {"type": "string", "maxLength": 600, "description": "声・絵への注文（日本語）"},
                "caption": {"type": "string", "maxLength": 1000, "description": "声の説明文を直接渡す。日本語の自然文で先頭に歳と性別"},
                "ref_text": {"type": "string", "maxLength": 400, "description": "見本として読ませる文（15〜40 字の日本語の台詞）"},
                "image_prompt": {"type": "string", "maxLength": 4000, "description": "立ち絵の指示文を自分で書くとき（省略で自動）"}}},
        })
    if can_run:
        tools.append({
            "name": LINES_TOOL,
            "description": (
                "全員の台詞のまとめての作業。action=plan は見積り（対象の人数・行数・見込み秒・対象外の理由）だけで何も積まない。"
                "action=start は作業列へ積む。start は見積りの値（expect_people・expect_rows）を渡さないと断る（確かめずに大量に積まない）。"
                "mode: rebuild=全台詞を作り直す（person_ids を省くと「声を採用し直したのに台詞が前の声のまま」の人だけ。全員は person_ids で選ぶ）・"
                "review=要確認の行だけ読み直す・asr=今の音を聞き取りで評価し直す（作り直さない）。"
                "例: {\"action\": \"plan\", \"mode\": \"rebuild\"} → {\"action\": \"start\", \"mode\": \"rebuild\", \"expect_people\": 3, \"expect_rows\": 42}"
            ),
            "inputSchema": {"type": "object", "additionalProperties": False, "required": ["action", "mode"], "properties": {
                "action": {"type": "string", "enum": list(LINES_ACTIONS)},
                "mode": {"type": "string", "enum": list(LINES_MODES)},
                "person_ids": {"type": "array", "maxItems": 200, "items": pid, "description": "対象の人物（省略で、modeごとの既定の対象）"},
                "expect_people": {"type": "integer", "minimum": 0, "maximum": 200, "description": "start のとき必須。plan の people の人数"},
                "expect_rows": {"type": "integer", "minimum": 0, "maximum": 400000, "description": "start のとき必須。plan の rows"}}},
        })
    return tools


# ---------------------------------------------------------------- 実行

def _need(permissions: set[str], name: str) -> str | None:
    """足りない権限（画面の API と同じ）。無ければ None。"""
    if name == STATUS_TOOL:
        return None if "project_lab.view" in permissions else "project_lab.view"
    for perm in ("project_lab.view", "project_lab.run", "workflows.run"):
        if perm not in permissions:
            return perm
    return None


def _audit(db: Session, user: User, request: Any, project_id: str, action: str, pid: str = "", **extra: Any) -> None:
    audit.record(db, f"project_lab.cast.{action}", user=user, resource_type="project_lab_cast",
                 resource_id=f"{project_id}/{pid}" if pid else project_id, request=request,
                 metadata={"project_id": project_id, "person": pid, "via": "agent_mcp", **extra})


def _unknown(args: dict[str, Any], allowed: set[str]) -> dict[str, Any] | None:
    extra = sorted(set(args) - allowed)
    return error_result(f"使えない引数です: {', '.join(extra)}", f"引数は {sorted(allowed)} だけです") if extra else None


async def run(name: str, args: dict[str, Any], *, project_id: object, user: User, permissions: set[str],
              db: Session, request: Any) -> dict[str, Any]:
    from fastapi import HTTPException

    if not isinstance(project_id, str) or name not in TOOLS:
        raise HTTPException(status_code=404, detail="project cast toolが見つかりません")
    missing = _need(permissions, name)
    if missing:
        raise HTTPException(status_code=404, detail="project cast toolが見つかりません")   # 有無を教えない（権限が無いと道具も出ない）
    if name != STATUS_TOOL:
        reason = await asyncio.to_thread(cast_exec.availability, permissions)
        if reason:   # 一覧からは外してあるが、古い一覧で呼ばれたときも断る
            return error_result(reason, "声と立ち絵は SonicForge が要ります。設定の機能から入れて有効にし、起動してから呼び直してください")
    try:
        project = await asyncio.to_thread(cast_store.project_dir, project_id)
        if name == IMPORT_TOOL:
            return await _import(project, project_id, args, user, db, request)
        if name == STATUS_TOOL:
            out = await asyncio.to_thread(_status, project, project_id, args)
            reason = await asyncio.to_thread(cast_exec.availability, permissions)
            out["sonicforge_ready"] = reason is None
            if reason:
                out["unavailable"] = f"{reason}。状態は読めますが、依頼・台詞の作業は出せません"
            return out
        if name == REQUEST_TOOL:
            return await _request(project, project_id, args, user, db, request, permissions)
        return await _lines(project, project_id, args, user, db, request)
    except CastError as exc:
        return error_result(str(exc), "引数と台帳の状態を確かめてください（project_cast_status で今の状態を読めます）")


# ---- import ----

def _warnings(project: Path, limit: int = 20) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for person in cast_store.load_cast(project):
        for warn in cast_flow.lint_person(person, None):
            out.append({"id": person["id"], "field": warn["field"], "text": warn["text"]})
    return out[:limit]


async def _import(project: Path, project_id: str, args: dict[str, Any], user: User, db: Session, request: Any) -> dict[str, Any]:
    bad = _unknown(args, {"relative_path"})
    if bad:
        return bad
    path = args.get("relative_path")
    if not isinstance(path, str) or not path or len(path) > 512:
        return error_result("relative_path は 1〜512 文字の文字列です", "例: cast/cast.json（プロジェクトの中の相対パス）")
    _raw, errors = await asyncio.to_thread(cast_store.collect_cast_errors, project, path)
    if errors:
        return {"imported": 0, "errors": errors[:ROWS_MAX * 4], "error_count": len(errors), "warnings": [], "url": cast_url(project_id)}
    people = await asyncio.to_thread(cast_store.import_cast, project, path)
    _audit(db, user, request, project_id, "import", count=len(people))
    warnings = await asyncio.to_thread(_warnings, project)
    return {"imported": len(people), "errors": [], "warnings": warnings, "url": cast_url(project_id)}


# ---- status ----

def _stage(flow: dict[str, Any], target: str) -> str | None:
    fl = flow.get(target) or {}
    return fl.get("stage")


def _row(view: dict[str, Any], lines: dict[str, Any] | None) -> dict[str, Any]:
    person, flow = view["person"], view.get("flow") or {}
    preset = view.get("preset") or {}
    errors = [f"{t}: {_clip(fl.get('error'), 100)}" for t, fl in flow.items() if fl.get("error")]
    row: dict[str, Any] = {
        "id": person["id"], "name": person.get("name") or person["id"], "status": view["status"],
        "label": STATUS_LABEL.get(view["status"], view["status"]),
        "voice_stage": _stage(flow, "voice"), "image_stage": _stage(flow, "image"),
        "voice_version": preset.get("version") if preset.get("voice_id") else None,
    }
    if errors:
        row["error"] = errors[0]
    if lines:
        row["lines"] = {k: lines.get(k, 0) for k in ("ok", "review", "skipped", "pending", "total")}
        row["lines_stale"] = bool(lines.get("stale"))
    return row


def _status(project: Path, project_id: str, args: dict[str, Any]) -> dict[str, Any]:
    bad = _unknown(args, {"person_id", "status", "stale_lines", "limit"})
    if bad:
        return bad
    limit = args.get("limit", ROWS_MAX)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= LIMIT_MAX:
        return error_result(f"limit は 1〜{LIMIT_MAX} の整数です", "省略すると 5 件です")
    want = args.get("status")
    if want is not None and want not in STATUS_ORDER:
        return error_result("status が不正です", f"{list(STATUS_ORDER)} のどれか")
    listing = cast_flow.list_view(project, project_id)
    overview = cast_bulk.overview(project)
    by_lines = {r["id"]: r for r in overview["people"]}
    views = {v["person"]["id"]: v for v in listing["people"]}
    queue = listing["queue"]
    summary = {"url": cast_url(project_id), "people": len(views), "counts": listing["counts"],
               "review_count": listing["review_count"], "lines_total": overview["total"],
               "queue": {"waiting": queue.get("waiting", 0), "current": queue.get("current")}}
    pid = args.get("person_id")
    if pid is not None:
        pid = cast_store.person_id(pid)
        view = views.get(pid)
        if view is None:
            return error_result(f"人物が見つかりません: {pid}", "project_cast_status（引数なし）で人物の一覧を見てください")
        detail = _row(view, by_lines.get(pid))
        person = view["person"]
        detail.update(
            url=cast_url(project_id, pid), gender=person.get("gender"), age=person.get("age"),
            caption=_clip(person.get("caption"), 300), ref_text=person.get("ref_text"),
            request=({k: (view["request"] or {}).get(k) for k in ("fix", "gender", "age", "note", "locked")} if view.get("request") else None),
            warnings=view.get("warnings") or [], all_voice_candidates_rejected=view.get("all_rejected"),
            history=[{"kind": h.get("kind"), "at": h.get("at")} for h in (view.get("history") or [])[-5:]])
        for target, fl in (view.get("flow") or {}).items():
            cands = fl.get("candidates") or []
            detail.setdefault("flows", {})[target] = {
                "stage": fl.get("stage"), "round": fl.get("round"), "job": (fl.get("job") or {}).get("state"),
                "error": _clip(fl.get("error"), 160) or None, "candidates": len(cands),
                "rejected": sum(1 for c in cands if cast_flow.hard_violations(c))}
        return {**summary, "person": detail}
    rows = [_row(v, by_lines.get(i)) for i, v in views.items()]
    if want is not None:
        rows = [r for r in rows if r["status"] == want]
    if args.get("stale_lines") is True:
        rows = [r for r in rows if r.get("lines_stale")]
    rows.sort(key=lambda r: (not r.get("error"), STATUS_ORDER.index(r["status"]), r["id"]))
    return {**summary, "matched": len(rows), "rows": rows[:limit], "more": max(0, len(rows) - limit)}


# ---- request ----

async def _request(project: Path, project_id: str, args: dict[str, Any], user: User, db: Session, request: Any, permissions: set[str]) -> dict[str, Any]:
    bad = _unknown(args, {"person_id", "fix", "gender", "age", "note", "caption", "ref_text", "image_prompt"})
    if bad:
        return bad
    pid = cast_store.person_id(args.get("person_id"))
    fix = args.get("fix")
    if fix not in REQUEST_FIX:
        return error_result("fix が不正です", f"{list(REQUEST_FIX)} のどれか。候補を選ぶ・採用は画面でしかできません")
    person = await asyncio.to_thread(cast_store.find_person, project, pid)
    if fix in ("image", "both") or person.get("origin") == "new":
        reason = await asyncio.to_thread(cast_exec.availability, permissions, image=True)
        if reason:
            return error_result(reason, "立ち絵は MediaForge が要ります。入れて有効にするか、fix=voice で出してください")
    body: dict[str, Any] = {"fix": fix}
    for key in ("gender", "age", "note", "image_prompt"):
        if args.get(key) is not None:
            body[key] = args[key]
    fields = {k: args[k] for k in ("caption", "ref_text") if args.get(k) is not None}

    def apply() -> list[str]:
        # 受付済みのときは台帳も触らない（先に断る）
        state = cast_store.load_state(project)
        ps = state["people"].get(pid)
        person = cast_store.find_person(project, pid)
        if ps and (ps.get("request") or {}).get("locked") and cast_flow.derive_status(person, ps) != "done":
            raise CastError("受付済みの依頼があります。画面で取り消してから出し直してください")
        if fields:
            cast_store.update_person(project, pid, fields)
        cast_flow.save_request(project, pid, body)
        return cast_flow.submit(project, project_id, pid, user.id)

    queued = await asyncio.to_thread(apply)
    _audit(db, user, request, project_id, "agent_request", pid, fix=fix)
    for kind in queued:
        cast_flow.enqueue(project_id, pid, kind, user.id)
    if queued:
        cast_flow.kick()
    person = await asyncio.to_thread(cast_store.find_person, project, pid)
    return {"accepted": True, "person_id": pid, "fix": fix, "queued": queued, "url": cast_url(project_id, pid),
            "warnings": cast_flow.lint_person(person, None),
            "next": "作業が終わると確認待ちになります。url を利用者へ渡し、画面で候補を聴いて選び・採用してもらってください（道具では採用できません）"}


# ---- lines ----

def _plan_view(made: dict[str, Any]) -> dict[str, Any]:
    people = made["people"]
    return {"mode": made["action"], "people": len(people), "rows": made["rows"], "seconds": made["seconds"],
            "sample": [{"id": p["id"], "name": p["name"], "rows": p["rows"]} for p in people[:ROWS_MAX]],
            "more": max(0, len(people) - ROWS_MAX),
            "excluded": len(made["excluded"]),
            "excluded_sample": [{"id": e["id"], "reason": e["reason"]} for e in made["excluded"][:ROWS_MAX]]}


async def _lines(project: Path, project_id: str, args: dict[str, Any], user: User, db: Session, request: Any) -> dict[str, Any]:
    bad = _unknown(args, {"action", "mode", "person_ids", "expect_people", "expect_rows"})
    if bad:
        return bad
    action, mode, ids = args.get("action"), args.get("mode"), args.get("person_ids")
    if action not in LINES_ACTIONS or mode not in LINES_MODES:
        return error_result("action か mode が不正です", f"action は {list(LINES_ACTIONS)}・mode は {list(LINES_MODES)}")
    if ids is not None and (not isinstance(ids, list) or not ids or len(ids) > 200):
        return error_result("person_ids は 1〜200 件の配列です", "省略すると mode ごとの既定の対象です")
    plan = await asyncio.to_thread(cast_bulk.plan, project, mode, ids)
    plan.pop("_only", None)
    view = _plan_view(plan)
    if action == "plan":
        return {**view, "url": cast_url(project_id), "next": "積むなら action=start に expect_people と expect_rows を同じ値で渡す"}
    people, rows = args.get("expect_people"), args.get("expect_rows")
    if isinstance(people, bool) or isinstance(rows, bool) or not isinstance(people, int) or not isinstance(rows, int):
        return error_result("start には expect_people と expect_rows が要ります", f"先に action=plan を呼び、people={view['people']}・rows={view['rows']} を確かめて渡してください")
    if (people, rows) != (view["people"], view["rows"]):
        return error_result(f"見積りと違います（今の見積り: {view['people']} 人・{view['rows']} 行）", "今の見積りを確かめ直して、同じ値を渡してください。何も積んでいません")
    if not view["people"]:
        return {**view, "queued": 0, "url": cast_url(project_id)}
    made = await asyncio.to_thread(cast_bulk.start, project, project_id, mode, ids, user.id)
    _audit(db, user, request, project_id, f"lines_bulk_{mode}", people=len(made["people"]), rows=made["rows"])
    for pid, kind in made["queued"]:
        cast_flow.enqueue(project_id, pid, kind, user.id)
    if made["queued"]:
        cast_flow.kick()
    return {**_plan_view(made), "queued": len(made["queued"]), "url": cast_url(project_id)}
