"""許可したスキルを担い手へ渡す（設計書 6.3・段 4）。

- **OpenCode へは、台本も渡すが入でも、スキルごとの `grants.opencode_scripts` を利用者が明示したときだけ台本を渡す**（OpenCode の箱は外へ直接出られ、
  スキルごとの外への許可・断った宛先の検知が効かないため。既存の記録は台本なしに読み替える。箱の Claude・Codex は `grants.scripts` のとおり）。
- **誰に渡すか**は、許可のときに決めた範囲（`grants.scope`: opencode・cli_box ほか）。範囲に無い担い手には渡さない。
- **台本も渡すか**は `grants.scripts`。切のとき（要確認の既定）は、`scripts/`・実行できるファイル（実行ビット・先頭が `#!`・
  台本の拡張子）を除いた写しを渡す。写しは `<data>/skills/delivered/<id>/<ハッシュ>/`（OpenCode はこの置き場を読み取りで見せ、
  箱の Claude・Codex は実行ごとの HOME へ写して読み取り専用でつなぐ）。
- **渡す直前にハッシュを照らす**。導入のときの中身と合わなければ渡さず、自動で無効にする（段 1 の仕組み）。
- 担い手ごとの拡張（hooks・allowed-tools など仕様に無い frontmatter）は、箱の Claude・Codex へ渡す写しで落とす（6.1）。
"""

from __future__ import annotations

import dataclasses
import logging
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.skills import registry, scan

logger = logging.getLogger(__name__)

SCRIPT_DIRS = frozenset({"scripts", "bin"})
SCRIPT_SUFFIXES = frozenset({".py", ".sh", ".bash", ".zsh", ".fish", ".ps1", ".bat", ".cmd", ".rb", ".pl", ".php", ".lua"})
SPEC_KEYS = ("name", "description", "license", "compatibility", "metadata")     # 正本に残す frontmatter
LEGACY_GRANTS = {"scope": list(registry.DEFAULT_SCOPE), "scripts": True}         # 許可の範囲を記録する前の導入（これまでどおり渡す）


@dataclass(frozen=True)
class Delivered:
    skill_id: str
    path: Path              # 渡す置き場（台本を除いた写しのことがある）
    scripts: bool           # 台本も渡すか
    tree_sha256: str        # 導入のときの中身のハッシュ（記録用）
    expect_hash: str        # path の中身のハッシュ（写したあとに照らす。空なら照らさない）
    egress: tuple[str, ...] = ()    # このスキルが許可された外への宛先（渡した実行の箱の proxy にだけ足す。既定は空）


def is_script(rel: Path, path: Path) -> bool:
    """台本・実行できるファイルか（scripts/ の中・実行ビット・`#!` で始まる・台本の拡張子）。"""
    if any(part.lower() in SCRIPT_DIRS for part in rel.parts[:-1]) or rel.suffix.lower() in SCRIPT_SUFFIXES:
        return True
    try:
        if path.stat().st_mode & 0o111:
            return True
        with path.open("rb") as handle:
            return handle.read(2) == b"#!"
    except OSError:
        return True


def has_scripts(source: Path) -> bool:
    """除く対象（台本・実行できるファイル・symlink）があるか。無ければ写しを作らず本体（や写し）をそのまま渡せる。"""
    for path in source.rglob("*"):
        if path.is_symlink() or (path.is_file() and is_script(path.relative_to(source), path)):
            return True
        if path.is_dir() and path.name.lower() in SCRIPT_DIRS:
            return True
    return False


def copy_tree(source: Path, target: Path, *, drop_scripts: bool, mode: int = 0o644) -> int:
    """source を target へ写す（symlink は写さない）。drop_scripts なら台本を除く。除いた数を返す。"""
    dropped = 0
    target.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.rglob("*")):
        rel = path.relative_to(source)
        if path.is_symlink():
            dropped += 1
            continue
        if path.is_dir():
            if not (drop_scripts and rel.name.lower() in SCRIPT_DIRS):
                (target / rel).mkdir(parents=True, exist_ok=True)
            continue
        if not path.is_file():
            dropped += 1
            continue
        if drop_scripts and is_script(rel, path):
            dropped += 1
            continue
        destination = target / rel
        if drop_scripts and any(part.lower() in SCRIPT_DIRS for part in rel.parts[:-1]):
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
        destination.chmod(mode)
    return dropped


def sanitize_frontmatter(text: str) -> str:
    """frontmatter を仕様の項目だけにする（hooks・allowed-tools などの拡張を担い手へ渡さない）。"""
    match = re.match(r"\A(---[ \t]*\r?\n)(.*?\r?\n)(---[ \t]*(?:\r?\n|\Z))", text, re.S)
    if not match:
        return text
    kept: list[str] = []
    keep = False
    for line in match.group(2).splitlines(keepends=True):
        top = re.match(r"([A-Za-z0-9_-]+)\s*:", line)
        if top:
            keep = top.group(1) in SPEC_KEYS
        elif line.strip() and not line[0].isspace() and not line.startswith("-"):
            keep = False
        if keep:
            kept.append(line)
    return match.group(1) + "".join(kept) + match.group(3) + text[match.end():]


def skill_folders(root: Path, skill_id: str) -> list[tuple[str, Path]]:
    """root の中の「SKILL.md のあるフォルダ」と、担い手へ見せる名前。root 自身にあれば名前は skill_id。"""
    if (root / "SKILL.md").is_file():
        return [(skill_id, root)]
    found: list[tuple[str, Path]] = []
    for document in sorted(root.glob("*/SKILL.md")) + sorted(root.glob("*/*/SKILL.md")):
        found.append((document.parent.name, document.parent))
    return found


def wants_scripts(grants: dict, agent: str) -> bool:
    """この担い手へ台本も渡すか。OpenCode の箱は外へ直接出られる（許可リストの関所を通らない）ので、
    「台本も渡す」が入でも、利用者が `opencode_scripts` を明示したスキルにだけ渡す（既存の許可の記録は台本なしに読み替える）。"""
    if not grants.get("scripts", True):
        return False
    return bool(grants.get("opencode_scripts")) if agent == "opencode" else True


def _grants(record: dict) -> dict:
    grants = record.get("grants")
    return grants if isinstance(grants, dict) and "scope" in grants else LEGACY_GRANTS


def _delivered_dir(skill_id: str) -> Path:
    return registry._contained(registry.skills_root() / "delivered" / skill_id)      # noqa: SLF001


def _stripped(entry, record: dict, installed: Path, *, view: Path | None = None) -> Delivered:
    """台本を除いた写し（なければ作る）。導入した中身のハッシュを写す直前に照らし、写した後の中身のハッシュも持つ。
    view があれば、渡す写し（skills/views.py。Papercraft の three.js を向けた写し）から除く（本体のハッシュは照らし済み）。"""
    tree = str(record.get("tree_sha256") or "")
    plain = view or (registry._contained(installed / "runtime") if entry.adapter else installed)    # noqa: SLF001
    if not has_scripts(plain):                                    # 除くものが無ければ写さない（そのまま渡す）
        return Delivered(entry.id, plain, False, tree, tree if plain is installed else "")
    key = f"v-{view.name}" if view else f"{tree[:16] or 'unrecorded'}{'-adapter' if entry.adapter else ''}"
    base = _delivered_dir(entry.id)
    target, marker = base / key, base / f"{key}.sha"
    if target.is_dir() and marker.is_file() and scan.tree_hash(target) == marker.read_text(encoding="utf-8").strip():
        return Delivered(entry.id, target, False, tree, marker.read_text(encoding="utf-8").strip())
    base.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".build-", dir=base))
    try:
        full = work / "full"
        shutil.copytree(view or installed, full, symlinks=True)
        if not view and tree and scan.tree_hash(full) != tree:    # 写している間に書き換わった
            raise registry.SkillError("導入した中身と写しが一致しません")
        source = full / "runtime" if entry.adapter and not view else full
        out = work / "out"
        copy_tree(source, out, drop_scripts=True, mode=0o444)
        digest = scan.tree_hash(out)
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        out.replace(target)
        marker.write_text(digest, encoding="utf-8")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    for old in base.iterdir():                                    # 古い写しは回収する
        if old.name not in {key, f"{key}.sha"}:
            shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)
    return Delivered(entry.id, target, False, tree, digest)


def resolve(agent: str, only: set[str] | None = None) -> list[Delivered]:
    """この担い手へ渡すスキル。有効・実体あり・ハッシュが合う・実行の前提が整っている・範囲に担い手がある、ものだけ。

    only があれば、その id だけ（Nexarch の役割ごとの選択）。"""
    out: list[Delivered] = []
    state = registry._read_state()                                  # noqa: SLF001
    killed = bool((state.get("kill_switch") or {}).get("on"))       # 外から入れたスキルを全部止める（同梱は残す）
    for entry in registry.all_entries():
        record = (state.get("installed") or {}).get(entry.id) or {}
        if not record.get("enabled") or (only is not None and entry.id not in only):
            continue
        if killed and entry.source != "bundled":
            continue
        version = str(record.get("version") or "")
        if not version:
            continue
        path = registry._install_dir(entry.id, version)             # noqa: SLF001
        if not path.is_dir():
            continue
        if registry.integrity(entry.id) == "mismatch":
            # 置いた後に書き換わった。渡さず、無効にして残す（調べられるようにファイルは消さない）。
            registry._auto_disable(entry.id, "integrity")           # noqa: SLF001
            continue
        if registry._readiness(entry, path)["state"] != "ready":    # noqa: SLF001
            continue
        grants = _grants(record)
        if agent not in grants.get("scope", []):
            continue
        tree = str(record.get("tree_sha256") or "")
        with_scripts = wants_scripts(grants, agent)
        try:
            if entry.overlay == "papercraft-offline":
                # 本体は上流のまま。渡すのは、雛形の three.js の読み込み先を置き場へ向けた写し（skills/views.py）。台本の除外もこの写しに効かせる
                from app.skills import views

                view = views.ensure(entry.id, path, tree, "papercraft", "three")
                out.append(Delivered(entry.id, view, True, tree, "") if with_scripts else _stripped(entry, record, path, view=view))
            elif with_scripts:
                root = registry._contained(path / "runtime") if entry.adapter else path     # noqa: SLF001
                out.append(Delivered(entry.id, root, True, tree, "" if entry.adapter else tree))
            else:
                out.append(_stripped(entry, record, path))
        except (OSError, registry.SkillError, ValueError, RuntimeError):
            logger.exception("skillを渡せません: %s", entry.id)
            continue
        hosts = tuple(str(h) for h in grants.get("egress") or [])
        if hosts and out and out[-1].skill_id == entry.id:
            out[-1] = dataclasses.replace(out[-1], egress=hosts)
    return out


def paths(agent: str, only: set[str] | None = None) -> list[str]:
    return [str(item.path) for item in resolve(agent, only)]


def stage(deliveries: list[Delivered], target_root: Path, *, sanitize: bool = True) -> list[Path]:
    """箱の HOME へ置くスキルのフォルダ（`<target_root>/<名前>/`）を作り、そのパスを返す（呼び出し側が読み取り専用でつなぐ）。

    写した後に中身のハッシュを照らし、合わなければそのスキルは置かない（渡さない）。"""
    placed: list[Path] = []
    taken: set[str] = set()
    for item in deliveries:
        if not item.path.is_dir():
            continue
        for name, folder in skill_folders(item.path, item.skill_id):
            if name in taken or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name):
                continue
            destination = target_root / name
            try:
                copy_tree(folder, destination, drop_scripts=not item.scripts)
                if item.expect_hash and folder is item.path and scan.tree_hash(destination) != item.expect_hash:
                    raise registry.SkillError("写しの中身が一致しません")
            except (OSError, registry.SkillError):
                shutil.rmtree(destination, ignore_errors=True)
                logger.warning("skillを箱へ置けませんでした: %s", item.skill_id)
                continue
            document = destination / "SKILL.md"
            if sanitize and document.is_file():
                document.write_text(sanitize_frontmatter(document.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
            taken.add(name)
            placed.append(destination)
    return placed


def record_use(agent: str, run: str, deliveries: list[Delivered], *, context: dict | None = None) -> None:
    """渡したことを監査 `skill.use` に 1 件ずつ残す（どの担い手・どの実行・どのスキル）。失敗しても実行は止めない。"""
    if not deliveries:
        return
    from app.skills import watch

    watch.begin_run(agent, run, [item.skill_id for item in deliveries])     # 関所の断りを、動いている実行のスキルへ結ぶため
    try:
        from app.audit import service as audit
        from app.database import SessionLocal

        with SessionLocal() as db:
            for item in deliveries:
                audit.record(db, "skill.use", username="skills", resource_type="skill", resource_id=item.skill_id,
                             metadata={"agent": agent, "run": run, "scripts": item.scripts,
                                       "tree_sha256": item.tree_sha256, **(context or {})})
    except Exception:  # noqa: BLE001 - 監査の失敗で実行を止めない
        logger.exception("skill.use の監査記録に失敗しました")
    from app.skills import ledger

    ledger.record_use(agent, run, deliveries, context=context)      # 台帳（Noesis）の使った記録。noesis のときだけ・失敗しても実行は止めない


__all__ = ["Delivered", "resolve", "paths", "stage", "record_use", "skill_folders", "is_script", "sanitize_frontmatter"]
