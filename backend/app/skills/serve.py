"""許可したスキルを、道具・差し込みで担い手へ渡す（設計書 6.3・段 6）。

- 担い手: `assistant`（AI アシスタントの会話）・`mcp`（ControlDeck の MCP を話す箱の外の CLI）・`workflow`（LLM ノード）。
  誰に出すかは許可の範囲（`grants.scope`）。範囲に無い担い手には目録にも出さず、本文も資料も返さない（`delivery.resolve` が決める）。
- **3 段の読み込み**: `skill_list`（名前と短い説明だけ・件数＋最大 MAX_LIST 行）→ `skill_load`（SKILL.md の本文）→ `skill_read`（資料 1 つ）。
- **台本は渡さない**: scripts/・bin/・実行ビット・`#!`・台本の拡張子は、目録の資料にも出さず `skill_read` でも読ませない
  （この担い手には台本を動かす場が無い。台本が要る仕事は箱の OpenCode へ）。本文は frontmatter を仕様の項目だけにして渡す。
- **クラウドのモデルへ渡す前の関所**: ① 手元のフォルダから入れたスキル（`source == "folder"`）は、クラウドのモデルへは目録にも本文にも出さない
  （ローカルのモデルだけ）。② 本文・資料を守る資料の指紋（`models_mgmt/content_guard`）へ通し、写しがあれば断る（照合できないときも断る）。
  相手のモデルが分からない MCP はクラウドとみなす。
- 使ったこと（本文・資料を返したとき）は監査 `skill.use`（担い手・会話/実行・スキル・どの道具か）に残す。目録だけでは残さない。
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from app.skills import delivery, registry

logger = logging.getLogger(__name__)

AGENTS = ("assistant", "mcp", "workflow")
MAX_LIST = 20                  # 目録の行数の上限（Code Mode の決まり: 件数＋最大 N 行。文脈を増やさない）
MAX_DESCRIPTION = 160          # 目録の 1 行の説明の長さ
MAX_BODY = 40_000              # 本文を返す上限（文字）
MAX_RESOURCE = 30_000          # 資料 1 つの上限（文字）
MAX_RESOURCE_BYTES = 400_000   # これを超える資料は読まない
MAX_RESOURCE_ROWS = 40         # 本文の末尾に添える資料の一覧の行数
MAX_WORKFLOW_TOTAL = 60_000    # Workflow の LLM ノードへ差し込む本文の合計
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

REFUSAL_FOLDER = "手元のフォルダから入れたスキルは、クラウドのモデルへは渡しません（ローカルのモデルだけで使えます）"


class ServeError(Exception):
    """渡せない理由（モデルへ文として返せる）。"""

    def __init__(self, message: str, code: str = "unavailable") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Item:
    name: str                  # 道具で指す名前（SKILL.md のあるフォルダ名）
    delivered: delivery.Delivered
    folder: Path
    source: str                # catalog.SkillEntry.source
    description: str


def _describe(text: str) -> str:
    import yaml

    if not text.startswith("---"):
        return ""
    try:
        loaded = yaml.safe_load(text.split("---", 2)[1])
    except (yaml.YAMLError, IndexError, ValueError):
        return ""
    value = loaded.get("description") if isinstance(loaded, dict) else ""
    return " ".join(str(value or "").split())


def has_any(agent: str) -> bool:
    """この担い手へ出せる（有効・範囲に担い手がある）スキルが 1 つでもあるか。状態の記録だけを読む軽い確認
    （会話の道具を足すかの判定に毎回使う。ハッシュの照合は実際に返すときの `delivery.resolve` がする）。"""
    if agent not in AGENTS:
        return False
    for record in (registry._read_state().get("installed") or {}).values():      # noqa: SLF001
        if isinstance(record, dict) and record.get("enabled") and agent in delivery._grants(record).get("scope", []):    # noqa: SLF001
            return True
    return False


def items(agent: str, *, local: bool, only: set[str] | None = None) -> list[Item]:
    """この担い手へ出すスキル（フォルダ単位）。ローカルのモデルでなければ手元のフォルダのスキルを除く。"""
    if agent not in AGENTS:
        return []
    sources = {entry.id: entry.source for entry in registry.all_entries()}
    out: list[Item] = []
    taken: set[str] = set()
    for item in delivery.resolve(agent, only):
        source = sources.get(item.skill_id, "")
        if not local and source == "folder":
            continue
        for name, folder in delivery.skill_folders(item.path, item.skill_id):
            if name in taken or not NAME_RE.fullmatch(name) or not (folder / "SKILL.md").is_file():
                continue
            try:
                head = (folder / "SKILL.md").read_text(encoding="utf-8", errors="replace")[:4000]
            except OSError:
                continue
            taken.add(name)
            out.append(Item(name, dataclasses.replace(item, scripts=False), folder, source, _describe(delivery.sanitize_frontmatter(head))))
    return out


def _find(agent: str, name: str, *, local: bool) -> Item:
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise ServeError("name は skill_list に出た名前を、そのまま指定してください", "bad_name")
    for item in items(agent, local=local):
        if item.name == name:
            return item
    if not local and any(item.name == name and item.source == "folder" for item in items(agent, local=True)):
        raise ServeError(REFUSAL_FOLDER, "local_only")
    raise ServeError(f"使えるスキルに {name} はありません。skill_list で名前を確かめてください", "not_found")


def _resource_files(folder: Path) -> list[str]:
    """資料（SKILL.md 以外・台本でない文字のファイル）の相対パス。"""
    found: list[str] = []
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(folder)
        if rel.as_posix() == "SKILL.md" or delivery.is_script(rel, path):
            continue
        found.append(rel.as_posix())
    return found


# ---------------------------------------------------------------- 1 段目: 目録
def list_text(agent: str, *, local: bool, query: str = "") -> tuple[str, dict]:
    """使えるスキルの目録。件数＋最大 MAX_LIST 行（名前と短い説明だけ）。query があれば名前・説明に含むものだけ。"""
    rows = items(agent, local=local)
    query = (query or "").strip().lower()[:100]
    if query:
        rows = [r for r in rows if query in r.name.lower() or query in r.description.lower()]
    total = len(rows)
    if not total:
        return ("使えるスキルはありません" + ("（条件に合うものがありません）" if query else "") + "。"), {"count": 0}
    shown = rows[:MAX_LIST]
    lines = [f"使えるスキル {total} 件" + (f"（先頭 {len(shown)} 件）" if total > len(shown) else "") + "。本文は skill_load で読めます。"]
    lines += [f"- {r.name}: {(r.description[:MAX_DESCRIPTION] or '（説明なし）')}" for r in shown]
    if total > len(shown):
        lines.append(f"ほか {total - len(shown)} 件。query に語を渡すと絞れます。")
    return "\n".join(lines), {"count": total, "shown": len(shown)}


# ---------------------------------------------------------------- 2・3 段目: 本文・資料
async def _guard(texts: list[str], *, local: bool, skills: list[str] | None = None) -> None:
    """クラウドのモデルへ渡す本文は、守る資料の写しを含まないことを確かめる（照合できないときも断る）。"""
    if local:
        return
    from app.skills import deep_check

    try:
        await deep_check.guard_outgoing(texts)
    except deep_check.Refused as exc:
        if skills:
            from app.skills import watch

            watch.note_gate_denied("守る資料の指紋", "skill_serve", skills=skills)
        raise ServeError(str(exc), "protected") from exc


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n…（{len(text) - limit} 文字を省略しました）"


def _skill_body(item: Item) -> str:
    try:
        raw = (item.folder / "SKILL.md").read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ServeError("SKILL.md を読めません", "unreadable") from exc
    return delivery.sanitize_frontmatter(raw)


async def load_text(agent: str, name: str, *, local: bool) -> tuple[str, dict]:
    """スキルの本文（SKILL.md）。末尾に読める資料の一覧（台本は含めない）を添える。"""
    item = _find(agent, name, local=local)
    body = _clip(_skill_body(item), MAX_BODY)
    resources = _resource_files(item.folder)
    if resources:
        shown = resources[:MAX_RESOURCE_ROWS]
        more = f"\n（ほか {len(resources) - len(shown)} 件）" if len(resources) > len(shown) else ""
        body += "\n\n---\n読める資料（skill_read の path に指定）:\n" + "\n".join(f"- {p}" for p in shown) + more
    await _guard([body], local=local, skills=[item.delivered.skill_id])
    return body, {"skill": item.delivered.skill_id, "name": item.name, "chars": len(body)}


async def read_text(agent: str, name: str, path: str, *, local: bool) -> tuple[str, dict]:
    """スキルの資料 1 つ。スキルの中の文字のファイルだけ（台本・symlink・外への相対パスは読ませない）。"""
    item = _find(agent, name, local=local)
    if not isinstance(path, str) or not path.strip() or len(path) > 300 or "\x00" in path:
        raise ServeError("path は skill_load の資料の一覧にある相対パスを指定してください", "bad_path")
    rel = Path(path.strip())
    if rel.is_absolute() or ".." in rel.parts:
        raise ServeError("path はスキルの中の相対パスだけです", "bad_path")
    target = item.folder / rel
    try:
        resolved = target.resolve(strict=True)
    except OSError:
        raise ServeError(f"{path} という資料はありません", "not_found") from None
    root = item.folder.resolve()
    walk = item.folder
    linked = False
    for part in rel.parts:
        walk = walk / part
        linked = linked or walk.is_symlink()
    if linked or root not in resolved.parents or not resolved.is_file():
        raise ServeError(f"{path} という資料はありません", "not_found")
    inner = resolved.relative_to(root)
    if delivery.is_script(inner, resolved):
        raise ServeError("台本・実行できるファイルは、この担い手へは渡しません（台本が要る作業は OpenCode へ任せてください）", "script")
    try:
        if resolved.stat().st_size > MAX_RESOURCE_BYTES:
            raise ServeError("大きすぎて読めません", "too_large")
        data = resolved.read_bytes()
    except OSError as exc:
        raise ServeError("資料を読めません", "unreadable") from exc
    if b"\x00" in data[:4096]:
        raise ServeError("文字のファイルではないので読めません", "binary")
    text = _clip(data.decode("utf-8", errors="replace"), MAX_RESOURCE)
    if inner.as_posix() == "SKILL.md":
        text = delivery.sanitize_frontmatter(text)
    await _guard([text], local=local, skills=[item.delivered.skill_id])
    return text, {"skill": item.delivered.skill_id, "name": item.name, "path": inner.as_posix(), "chars": len(text)}


# ---------------------------------------------------------------- Workflow の LLM ノード（中身を差し込む）
async def workflow_system_text(selected: list[str], *, local: bool) -> str:
    """ノードの設定で選んだスキルの本文だけ（目録・資料・台本は入れない）。選んだものが使えなければ ServeError
    （フローは再現できることが大事なので、黙って抜かない）。"""
    chosen = [str(s).strip() for s in selected if str(s).strip()]
    if not chosen:
        return ""
    available = items("workflow", local=True)       # 範囲・有効・ハッシュは resolve が見る。クラウド可否は下で個別に断る
    parts: list[str] = []
    used: list[Item] = []
    for skill_id in dict.fromkeys(chosen):
        group = [i for i in available if i.delivered.skill_id == skill_id]
        if not group:
            raise ServeError(f"スキル {skill_id} は使えません（無効・未導入、または許可の範囲に Workflow がありません）", "not_found")
        if not local and group[0].source == "folder":
            raise ServeError(f"スキル {skill_id}: {REFUSAL_FOLDER}", "local_only")
        for item in group:
            parts.append(f"## スキル: {item.name}\n{_skill_body(item)}")
            used.append(item)
    text = _clip("\n\n".join(parts), MAX_WORKFLOW_TOTAL)
    await _guard([text], local=local, skills=[i.delivered.skill_id for i in used])
    await asyncio.to_thread(audit_use, "workflow", "", used, tool="inject")
    return "次のスキルの指示に従って作業してください。\n\n" + text


# ---------------------------------------------------------------- 監査
def audit_use(agent: str, run: str, used: list[Item], *, tool: str, context: dict | None = None) -> None:
    """監査 `skill.use`（担い手・会話/実行・スキル・どの道具か）。台本は渡していないので scripts は常に false。"""
    delivery.record_use(agent, run, [i.delivered for i in used], context={"tool": tool, **(context or {})})


async def record(agent: str, run: str, name: str, *, local: bool, tool: str, context: dict | None = None) -> None:
    """本文・資料を返したスキルを監査へ（失敗しても返事は止めない）。"""
    try:
        used = [i for i in items(agent, local=local) if i.name == name]
        await asyncio.to_thread(audit_use, agent, run, used, tool=tool, context=context)
    except Exception:  # noqa: BLE001
        logger.exception("skill.use の監査記録に失敗しました")


# ---------------------------------------------------------------- 道具の定義（会話・MCP で共通の説明）
TOOL_LIST, TOOL_LOAD, TOOL_READ = "skill_list", "skill_load", "skill_read"
DESCRIPTIONS = {
    TOOL_LIST: ("使えるスキル（専門の手順書）の目録を返す。名前と短い説明だけ。依頼に合いそうなスキルがあるか迷うとき・"
                f"「使えるスキルを教えて」と聞かれたときに使う。件数が多いときは先頭 {MAX_LIST} 件だけ返すので、query で絞る。"),
    TOOL_LOAD: "skill_list に出たスキルの本文（SKILL.md の指示）を読む。依頼に合うスキルを見つけたら、作業の前に 1 回読んで従う。末尾に読める資料の一覧が付く。",
    TOOL_READ: "スキルの資料（references/ などの文字のファイル）を 1 つ読む。skill_load の末尾の一覧にある path だけ。台本（scripts/）は読めない。",
}
