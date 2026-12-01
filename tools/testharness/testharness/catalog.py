"""試験の目録（目的・評価・対象）の読み手の口（T3 で使う準備。いまは読むだけで、台帳へはまだ繋がない）。

試験の説明は次のどこに書いてあっても読めるようにする（`register_catalog_reader` で形式を足せる）:
- Python の docstring（`目的:`・`評価:`・`対象:`・`根拠:` の行）
- JS/TS のコメント（`/** … */` か `// 目的: …`）
- 試験ファイルの横の `<名前>.test.toml`（`purpose`・`evaluation`・`targets`・`basis`）
"""
from __future__ import annotations

import ast
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

KEYS = {"目的": "purpose", "評価": "evaluation", "対象": "targets", "根拠": "basis"}
_LINE = re.compile(r"^\s*(?:\*|//|#)?\s*(目的|評価|対象|根拠)\s*[:：]\s*(.+?)\s*$")


@dataclass
class CatalogEntry:
    path: str
    name: str = ""                 # 試験の名前（ファイル全体なら空）
    purpose: str = ""
    evaluation: str = ""
    targets: list[str] = field(default_factory=list)       # feature:<id>・route:<id>・api:<METHOD /path>
    basis: str = ""


def _from_text(path: str, name: str, text: str) -> CatalogEntry | None:
    """ラベル行（目的:・評価:・対象:・根拠:）を読む。ラベルの次の行から空行・次のラベルまでは同じ項目の続き。"""
    data: dict[str, str] = {}
    current = ""
    for line in text.splitlines():
        match = _LINE.match(line)
        if match:
            current = KEYS[match.group(1)]
            data[current] = match.group(2)
            continue
        bare = re.sub(r"^\s*(?:\*|//|#)?\s*", "", line).strip()
        if current and bare:
            data[current] += " " + bare
        else:
            current = ""
    if not data:
        return None
    return CatalogEntry(path, name, data.get("purpose", ""), data.get("evaluation", ""),
                        [t.strip() for t in re.split(r"[,、]\s*(?=(?:feature|route|api|file):|[\w./-]+\.\w+\b)", data.get("targets", "")) if t.strip()],
                        data.get("basis", ""))


def read_python(path: Path) -> list[CatalogEntry]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in [tree, *[n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]]:
        doc = ast.get_docstring(node)
        entry = _from_text(str(path), getattr(node, "name", ""), doc) if doc else None
        if entry:
            out.append(entry)
    return out



def _leading_line_comments(text: str) -> list[str]:
    """ファイル先頭の `//` の行のかたまりだけ（空行・shebang は飛ばす）。ファイル中の全部の `//` を読むと、
    試験の中のコメントが最後のラベルの続きとしてつながり、対象の照合が誤った（2026-12-02）。"""
    out: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#!"):
            if out:
                break
            continue
        if not stripped.startswith("//"):
            break
        out.append(line)
    return out

def read_js(path: Path) -> list[CatalogEntry]:
    text = path.read_text(encoding="utf-8")
    blocks = re.findall(r"/\*\*?(.*?)\*/", text, flags=re.S)
    entries = [_from_text(str(path), "", block) for block in blocks]
    entries.append(_from_text(str(path), "", "\n".join(_leading_line_comments(text))))
    return [e for e in entries if e]


def read_sidecar(path: Path) -> list[CatalogEntry]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return [CatalogEntry(str(path), data.get("name", ""), data.get("purpose", ""), data.get("evaluation", ""),
                         list(data.get("targets", [])), data.get("basis", ""))]


READERS: dict[str, Callable[[Path], list[CatalogEntry]]] = {
    ".py": read_python, ".js": read_js, ".ts": read_js, ".tsx": read_js, ".mjs": read_js, ".test.toml": read_sidecar}


def register_catalog_reader(suffix: str, fn: Callable[[Path], list[CatalogEntry]]) -> None:
    READERS[suffix] = fn


def read_catalog(path: Path) -> list[CatalogEntry]:
    name = path.name
    for suffix in sorted(READERS, key=len, reverse=True):
        if name.endswith(suffix):
            return READERS[suffix](path)
    return []
