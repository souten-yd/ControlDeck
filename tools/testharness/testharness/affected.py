"""変更に関係する試験だけを選ぶ（段 T5）。`tests run --affected`・`tests affected [--explain]`。標準ライブラリだけ・リポジトリ固有のことは toml の `[affected]` へ。

選び方は次の和（どれか 1 つでも当たれば選ぶ。理由を `Selection.tests[パス]` に残す）:
  1. 変えた試験ファイルそのもの
  2. import のつながり: Python は ast で静的に import を辿り（`importlib.import_module("x.y")`・`monkeypatch.setattr("x.y.z", …)` のような
     モジュール名の文字列も辺にする）、変えたモジュールを直接か間接に読む試験。JS/TS は相対 import・別名（`js_alias`）を辿る。
     コードが別のファイルのパスを文字列で持つ（試験がソースやデータを読む）ときは「パスの言及」も辺にする
  3. 目録の「対象」（`file:` `feature:` `route:` `api:`）が、変えたファイルかその持ち主に当たる試験
  4. 機能の地図の推定（`map_command` が出す `inferred`: 機能 → 試験）
  5. `[affected] always`（いつも流す要の試験）
安全の網: `full_if` に当たるファイルを変えた・差分を取れない・`map_command` が失敗・どの規則にも当たらない変更（unmapped = "full" のとき）は全部へ倒す。

`map_command` の約束: 標準入力に変えたファイルの JSON 配列（リポジトリからの相対パス）を受け、標準出力に
`{"owners": {"<ファイル>": ["feature:x", "route:y", "api:GET /p"]}, "inferred": {"feature:x": ["試験のパス"]}, "blocks": {"feature:x": ["glob"]}}` を出す
（staged では入力が「変えたファイル＋コードの全ファイル」。blocks はブロックの切り方で、toml の `[[affected.block]]` と合わせて使う）。

方式 staged（既定。利用者の方針 2026-12-02「変更範囲に該当する 1 次までの試験を実施し、2 次以降は評価範囲に収まっていなければ順次広げる」）:
  ブロック = 機能かモジュール。1 次 = 変えたブロックを直接確かめる試験（目録の対象・推定・import の直接）・変えた試験・always。
  2 次以降 = 変えたブロックを使うブロック（import の逆向きを 1 段ずつ）の試験。広げる条件: (a) 外への口が変わった（公開の関数・クラス・属性・経路の形を ast で比べる。
  1 次から 2 次へ全部）(b) 1 次で落ちた（実行中に 1 段ずつ）(c) その段のブロックの合格の記録（台帳 block_passes: 指紋・時刻・流した範囲）が無い・指紋が違う・古い（そのブロックだけ）。
  どれにも当たらなければその段で止める（理由を explain に）。
"""
from __future__ import annotations

import ast
import fnmatch
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from testharness import catalogtool
from testharness.config import Config

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", ".mypy_cache", ".pytest_cache", "test-results", "playwright-report"}
PY, JS = (".py",), (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
JS_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\(\s*)["']([^"'\n]+)["']""")
DOTTED = re.compile(r"^[A-Za-z_]\w*(?:\.\w+)+$")


def glob_regex(pattern: str) -> re.Pattern:
    """`**` は階層をまたぐ・`*` は 1 階層の中。`dir/**` は dir の下の全部。"""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(out + r"\Z")


def matches(patterns, path: str) -> str:
    """当たった最初のパターン（無ければ空）。"""
    for pattern in patterns:
        if glob_regex(pattern).match(path):
            return pattern
    return ""


@dataclass
class Selection:
    full: bool = False
    full_reasons: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    unmapped: list[str] = field(default_factory=list)
    tests: dict[str, list[str]] = field(default_factory=dict)      # 選んだ試験ファイル → 理由
    universe: list[str] = field(default_factory=list)             # 試験ファイルの全部
    by_suite: dict[str, list[str]] = field(default_factory=dict)  # suite → 選んだ試験ファイル（full のときは空）
    base_ref: str = ""
    notes: list[str] = field(default_factory=list)
    strategy: str = "simple"
    stages: list[dict] = field(default_factory=list)       # staged: [{"k","blocks","tests","why"}]。1 次から、広げた順
    stop_reason: str = ""                                    # staged: なぜその段で止めたか
    ctx: object = None                                       # staged: (b) 1 次で落ちたときに広げ直すための状態（next_stage）

    def to_json(self) -> dict:
        return {"full": self.full, "full_reasons": self.full_reasons, "changed": self.changed, "ignored": self.ignored, "unmapped": self.unmapped,
                "selected": len(self.tests), "universe": len(self.universe), "tests": self.tests, "base_ref": self.base_ref, "notes": self.notes,
                "strategy": self.strategy, "stages": self.stages, "stop_reason": self.stop_reason}


# ------------------------------------------------------------------ 差分

def _git(root: Path, *args: str) -> tuple[int, str]:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return done.returncode, done.stdout


def resolve_base(root: Path, base: str) -> str:
    """比べる元（origin/<base> があればそれ・無ければ <base>）と HEAD の merge-base。取れなければ空。"""
    for ref in (f"origin/{base}", base):
        code, out = _git(root, "rev-parse", "--verify", "--quiet", ref)
        if code == 0 and out.strip():
            code, mb = _git(root, "merge-base", ref, "HEAD")
            if code == 0 and mb.strip():
                return mb.strip()
    return ""


def changed_files(root: Path, base: str) -> tuple[list[str] | None, str]:
    """base（ブランチ名・commit）との差分のファイル名（作業場所の未コミット・未追跡も含む。設定のフォルダからの相対）。取れなければ (None, 理由)。"""
    mb = base if re.fullmatch(r"[0-9a-f]{40}", base) else resolve_base(root, base)
    if not mb:
        return None, f"基準 {base!r} との merge-base を取れない"
    code, out = _git(root, "diff", "--name-only", "--no-renames", "--relative", mb)
    if code != 0:
        return None, "git diff に失敗"
    names = [line for line in out.splitlines() if line]
    code, extra = _git(root, "ls-files", "--others", "--exclude-standard")
    if code == 0:
        names += [line for line in extra.splitlines() if line]
    return sorted(n for n in dict.fromkeys(names) if not (set(n.split("/")) & SKIP_DIRS) and not n.endswith(".pyc")), mb


# ------------------------------------------------------------------ 依存の辺

def _walk(root: Path, base: str, suffixes: tuple[str, ...]) -> list[str]:
    out = []
    start = root / base
    for dirpath, dirnames, filenames in os.walk(start):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if name.endswith(suffixes):
                out.append(Path(dirpath, name).relative_to(root).as_posix())
    return out


class Graph:
    """ファイル → ファイルの依存（読む側 → 読まれる側）と、各ファイルの文章（言及の検索用）。"""

    def __init__(self, root: Path, cfg: Config):
        self.root, self.cfg = root, cfg
        a = cfg.affected
        self.deps: dict[str, set[str]] = {}
        self.text: dict[str, str] = {}
        self.py_modules: dict[str, str] = {}            # モジュール名 → ファイル
        self.py_root_of: dict[str, str] = {}            # ファイル → その py_root
        for base in a.py_roots:
            for rel in _walk(root, base, PY):
                self.py_root_of[rel] = base
                inner = Path(rel).relative_to(base).with_suffix("").as_posix().replace("/", ".")
                self.py_modules[inner.removesuffix(".__init__")] = rel
        self.js_files = {rel for base in a.js_roots for rel in _walk(root, base, JS)}
        for rel in [*self.py_root_of, *self.js_files]:
            try:
                self.text[rel] = (root / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                self.text[rel] = ""
        for rel in self.py_root_of:
            self.deps[rel] = self._py_deps(rel)
        for rel in self.js_files:
            self.deps[rel] = self._js_deps(rel)
        for rel in list(self.deps):                    # 組み立ての要が import する先は辺にしない（conftest は全部の試験が読むため、辿ると全部が選ばれる）
            if matches(a.hubs, rel):
                self.deps[rel] = set()

    # --- Python
    def _module_and_parents(self, name: str) -> set[str]:
        """名前に当たるモジュールと、その親のパッケージ（import すると親の __init__ も動く）。"""
        out, parts = set(), name.split(".")
        for i in range(1, len(parts) + 1):
            hit = self.py_modules.get(".".join(parts[:i]))
            if hit:
                out.add(hit)
        return out

    def _py_deps(self, rel: str) -> set[str]:
        out: set[str] = set()
        try:
            tree = ast.parse(self.text[rel])
        except (SyntaxError, ValueError):
            return out
        base = self.py_root_of[rel]
        inner = Path(rel).relative_to(base).with_suffix("").as_posix().replace("/", ".")
        package = inner.removesuffix(".__init__") if inner.endswith("__init__") else inner.rpartition(".")[0]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    out |= self._module_and_parents(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    parts = package.split(".") if package else []
                    parts = parts[:len(parts) - (node.level - 1)] if node.level > 1 else parts
                    root_name = ".".join([*parts, *([node.module] if node.module else [])])
                else:
                    root_name = node.module or ""
                if root_name:
                    out |= self._module_and_parents(root_name)
                for alias in node.names:
                    out |= self._module_and_parents(f"{root_name}.{alias.name}" if root_name else alias.name)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and DOTTED.match(node.value):
                parts = node.value.split(".")
                for i in range(len(parts), 0, -1):          # 最も長く当たる前方一致（setattr("a.b.c.fn") の a.b.c）
                    if ".".join(parts[:i]) in self.py_modules:
                        out |= self._module_and_parents(".".join(parts[:i]))
                        break
        # conftest.py は同じフォルダと下の試験の全部が（pytest が）読む
        folder = Path(rel).parent
        while True:
            conf = (folder / "conftest.py").as_posix()
            if conf in self.py_root_of and conf != rel:
                out.add(conf)
            if folder.as_posix() in (".", base) or folder == folder.parent:
                break
            folder = folder.parent
        out.discard(rel)
        return out

    # --- JS/TS
    def _js_resolve(self, rel: str, spec: str) -> str:
        cand = ""
        for prefix, target in self.cfg.affected.js_alias.items():
            if spec.startswith(prefix):
                cand = (target.rstrip("/") + "/" + spec[len(prefix):]).strip("/")
        if not cand and spec.startswith("."):
            cand = os.path.normpath((Path(rel).parent / spec).as_posix()).replace(os.sep, "/")
        if not cand:
            return ""
        for suffix in ("", *JS, *[f"/index{e}" for e in JS]):
            if cand + suffix in self.js_files:
                return cand + suffix
        stem = re.sub(r"\.(?:js|jsx|mjs|cjs)$", "", cand)          # TS が `./x.js` と書いて x.ts を指す形
        for suffix in JS:
            if stem + suffix in self.js_files:
                return stem + suffix
        return ""

    def _js_deps(self, rel: str) -> set[str]:
        out = {self._js_resolve(rel, m.group(1)) for m in JS_IMPORT.finditer(self.text[rel])}
        out.discard("")
        out.discard(rel)
        return out

    # --- 言及・逆引き
    def mentions(self, path: str, tests: set[str] | frozenset = frozenset()) -> list[str]:
        """この（変えた）ファイルのパスを文字列で持つファイル。ソース・データを開く試験・コードを拾う。"""
        base = path.rsplit("/", 1)[-1]
        tokens = {path}
        for root_dir in (*self.cfg.affected.py_roots, *self.cfg.affected.js_roots):
            if path.startswith(root_dir.rstrip("/") + "/"):
                tokens.add(path[len(root_dir.rstrip("/")) + 1:])
        tokens = {t for t in tokens if "/" in t}
        names = {base} if not path.endswith(PY + JS) and len(base) >= 6 else set()      # データ・設定（skills.json など）は名前だけでも、試験の中に限って拾う
        return [rel for rel, text in self.text.items() if rel != path and (any(t in text for t in tokens) or (rel in tests and any(n in text for n in names)))]

    def reverse(self) -> dict[str, set[str]]:
        rev: dict[str, set[str]] = {}
        for src, targets in self.deps.items():
            for t in targets:
                rev.setdefault(t, set()).add(src)
        return rev


def reach(rev: dict[str, set[str]], seeds: dict[str, str]) -> dict[str, tuple[str, str]]:
    """seeds（ファイル → 理由）から逆向きの辺を辿って、読む側の全部。{ファイル: (最初の変更, 経路)}。"""
    found: dict[str, tuple[str, str]] = {}
    queue = []
    for node, why in seeds.items():
        found[node] = (why, node)
        queue.append(node)
    while queue:
        node = queue.pop(0)
        origin, chain = found[node]
        for parent in sorted(rev.get(node, ())):
            if parent not in found:
                found[parent] = (origin, f"{parent} → {chain}" if chain.count("→") < 3 else chain)
                queue.append(parent)
    return found


# ------------------------------------------------------------------ 機能の地図

def run_map(cfg: Config, changed: list[str]) -> tuple[dict | None, str]:
    a = cfg.affected
    if not a.map_command:
        return {"owners": {}, "inferred": {}, "blocks": {}}, ""
    command = [part.replace("{python}", os.environ.get("TESTHARNESS_PYTHON") or sys.executable).replace("{root}", str(cfg.root)) for part in a.map_command]
    env = {k: v for k, v in os.environ.items() if k not in a.map_unset}
    try:
        done = subprocess.run(command, cwd=cfg.root / a.map_cwd, env=env, input=json.dumps(changed), capture_output=True, text=True, timeout=180, check=False)
        if done.returncode != 0:
            return None, f"map_command が失敗（終了コード {done.returncode}）: {done.stderr.strip()[-200:]}"
        data = json.loads(done.stdout)
        return {"owners": dict(data.get("owners", {})), "inferred": dict(data.get("inferred", {})), "blocks": dict(data.get("blocks", {}))}, ""
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        return None, f"map_command を読めない: {exc}"


# ------------------------------------------------------------------ ブロック

class Blocks:
    """ブロック（機能かモジュールの単位）。定義は toml の `[[affected.block]]` と map_command の `blocks`。どれにも当たらない
    コード（py_roots・js_roots の下）は `module:<フォルダ>`。試験側のファイル（試験・conftest・試験の置き場）はブロックに入れない。"""

    def __init__(self, cfg: Config, defs: dict[str, list[str]], test_side: set[str], test_dirs: list[str]):
        self.cfg, self.test_side, self.test_dirs = cfg, test_side, test_dirs
        merged = {b: list(p) for b, p in cfg.affected.blocks}
        for b, p in defs.items():
            merged.setdefault(b, []).extend(p)
        self.defs = {b: [(pat, len(pat.replace("*", "")), glob_regex(pat)) for pat in pats] for b, pats in merged.items()}
        self.roots = tuple("" if r in (".", "") else r.rstrip("/") + "/" for r in (*cfg.affected.py_roots, *cfg.affected.js_roots))
        self._cache: dict[str, str] = {}

    def is_test_side(self, path: str) -> bool:
        return path in self.test_side or path.rsplit("/", 1)[-1] == "conftest.py" or any(path.startswith(d) for d in self.test_dirs)

    def assign(self, path: str) -> str:
        if path in self._cache:
            return self._cache[path]
        out = ""
        if not self.is_test_side(path):
            best = -1
            for block, pats in self.defs.items():
                for _, spec, rx in pats:
                    if spec > best and rx.match(path):
                        best, out = spec, block
            if not out and path.startswith(self.roots):
                out = "module:" + (path.rsplit("/", 1)[0] if "/" in path else ".")
        self._cache[path] = out
        return out

    def members(self, files: list[str]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for f in files:
            b = self.assign(f)
            if b:
                out.setdefault(b, []).append(f)
        return out


def repo_files(root: Path) -> list[str]:
    code, out = _git(root, "ls-files", "--cached", "--others", "--exclude-standard")
    names = [n for n in out.splitlines() if n and not (set(n.split("/")) & SKIP_DIRS)] if code == 0 else []
    return sorted(n for n in names if (root / n).is_file())


def fingerprints(root: Path, members: dict[str, list[str]]) -> dict[str, str]:
    """ブロックごとの中身の指紋（全ファイルの (パス, sha256) の合成の sha256）。"""
    import hashlib
    out = {}
    for block, files in members.items():
        h = hashlib.sha256()
        for f in sorted(files):
            try:
                h.update(f.encode() + b"\0" + hashlib.sha256((root / f).read_bytes()).digest())
            except OSError:
                continue
        out[block] = h.hexdigest()
    return out


def _iface_py(text: str) -> str:
    """外への口（公開の関数・クラスの形・クラスの属性＝DB の表・設定の項目・デコレータ＝API の経路）。関数の中身は見ない。"""
    tree = ast.parse(text)
    parts: list[str] = []

    def visit(body, prefix: str, in_class: bool) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (not node.name.startswith("_") or node.name.startswith("__")):
                parts.append(f"def {prefix}{node.name}|{ast.dump(node.args)}|{[ast.dump(d) for d in node.decorator_list]}|{ast.dump(node.returns) if node.returns else ''}")
            elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                parts.append(f"class {prefix}{node.name}|{[ast.dump(b) for b in node.bases]}|{[ast.dump(d) for d in node.decorator_list]}")
                visit(node.body, f"{prefix}{node.name}.", True)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and not node.target.id.startswith("_"):
                parts.append(f"ann {prefix}{node.target.id}|{ast.dump(node.annotation)}|{ast.dump(node.value) if in_class and node.value else ''}")
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name) and not t.id.startswith("_"):
                        parts.append(f"set {prefix}{t.id}|{ast.dump(node.value) if in_class else ''}")
            elif isinstance(node, (ast.If, ast.Try)):
                visit(node.body, prefix, in_class)

    visit(tree.body, "", False)
    return "\n".join(parts)


def _removed(old: str, new: str) -> bool:
    """前にあった口（行）が、いまは無い・形が違う。足しただけ（既存の読み手は壊れない）は変えたと数えない。"""
    return bool(set(old.splitlines()) - set(new.splitlines()))


def interface_changed(root: Path, mb: str, path: str) -> str:
    """外への口が変わったか。変わった理由（空なら変わっていない）。ファイルを消した・読めない・コードでない形式は「変わった」とみなす（安全側）。"""
    if not mb:
        return "基準が無いので安全側"
    new = root / path
    if not new.exists():
        return "ファイルを消した"
    code, old = _git(root, "show", f"{mb}:./{path}")
    if code != 0:
        return ""                                                        # 新しいファイル: 既存の読み手はまだ居ない
    text = new.read_text(encoding="utf-8", errors="replace")
    try:
        if path.endswith(PY):
            return "公開の関数・クラス・属性・経路の形が変わった（消した・引数や型や経路が違う）" if _removed(_iface_py(old), _iface_py(text)) else ""
        if path.endswith(JS):
            grab = lambda t: [line.strip() for line in t.splitlines() if line.lstrip().startswith("export ")]
            return "export の形が変わった（消した・違う）" if set(grab(old)) - set(grab(text)) else ""
    except (SyntaxError, ValueError):
        return "解析できない（安全側）"
    return "コード以外の形式（安全側）"


# ------------------------------------------------------------------ 選ぶ

def test_universe(cfg: Config) -> dict[str, str]:
    """試験ファイル → suite 名。suite の `tests` の glob に当たったもの（最初の suite が取る）。"""
    out: dict[str, str] = {}
    for suite in cfg.suites.values():
        for pattern in suite.tests:
            head = pattern.split("*", 1)[0].rsplit("/", 1)[0] or "."
            for rel in _walk(cfg.root, head, PY + JS):
                if rel not in out and glob_regex(pattern).match(rel):
                    out[rel] = suite.name
    return out


def test_dirs(cfg: Config) -> list[str]:
    dirs = []
    for suite in cfg.suites.values():
        for pattern in suite.tests:
            head = pattern.split("*", 1)[0].rsplit("/", 1)[0]
            if head and head + "/" not in dirs:
                dirs.append(head + "/")
    return dirs


def block_state(cfg: Config, graph: Graph, universe: dict[str, str], files: dict, owners_all: dict, inferred: dict, block_defs: dict, all_files: list[str]):
    """(Blocks, ブロック→ファイル, ブロック→指紋, ブロック→使う側, ブロック→直接確かめる試験)。"""
    blocks = Blocks(cfg, {b: list(p) for b, p in block_defs.items()}, set(universe), test_dirs(cfg))
    members = blocks.members(all_files)
    fps = fingerprints(cfg.root, members)
    users: dict[str, set[str]] = {}
    for src, targets in graph.deps.items():
        bs = blocks.assign(src)
        for t in targets:
            bd = blocks.assign(t)
            if bs and bd and bs != bd:
                users.setdefault(bd, set()).add(bs)
    direct = _declared_block_tests(cfg, files, owners_all, blocks, members, inferred)
    for t in universe:                                                      # import の直接
        for d in graph.deps.get(t, ()):
            b = blocks.assign(d)
            if b:
                direct.setdefault(b, set()).add(t)
    return blocks, members, fps, users, direct


def load_state(cfg: Config):
    """いまの作業場所のブロック状態（記録・`tests blocks` 用）。map_command が失敗したら None。"""
    graph = Graph(cfg.root, cfg)
    universe = test_universe(cfg)
    all_files = repo_files(cfg.root)
    data, err = run_map(cfg, [f for f in all_files if f in graph.text])
    if data is None:
        return None
    files = {rel: catalogtool.read_file(cfg.root, cfg.root / rel) for rel in universe if (cfg.root / rel).is_file()}
    blocks, members, fps, users, direct = block_state(cfg, graph, universe, files, data["owners"], data["inferred"], data["blocks"], all_files)
    return {"blocks": blocks, "members": members, "fps": fps, "users": users, "direct": direct, "universe": universe}


@dataclass
class Ctx:
    """staged の広げ直し用。"""
    blocks: Blocks
    users: dict[str, set[str]]                  # ブロック → それを使うブロック
    direct: dict[str, set[str]]                 # ブロック → それを直接確かめる試験
    fps: dict[str, str]
    valid: object                               # (ブロック, 指紋) → bool
    seen: set[str]
    frontier: set[str]
    universe: dict[str, str]


def _declared_block_tests(cfg, files, owners_all, blocks, members, inferred) -> dict[str, set[str]]:
    """ブロック → 目録の対象・機能の推定で確かめる試験。"""
    direct: dict[str, set[str]] = {}
    by_tag: dict[str, set[str]] = {}
    for path, tags in owners_all.items():
        b = blocks.assign(path)
        if b:
            for tag in tags:
                by_tag.setdefault(tag, set()).add(b)
    for rel, tf in files.items():
        for target in tf.targets:
            kind, value = catalogtool.split_target(target)
            if kind == "file":
                rx = glob_regex(value)
                for b, fs in members.items():
                    if any(rx.match(f) or f.startswith(value.rstrip("/") + "/") for f in fs):
                        direct.setdefault(b, set()).add(rel)
            else:
                tag = f"{kind}:{value}"
                for b in ({tag} if tag in members else set()) | by_tag.get(tag, set()):
                    direct.setdefault(b, set()).add(rel)
    if cfg.affected.use_inferred:
        for tag, tests in inferred.items():
            if tag in members:
                for rel in tests:
                    direct.setdefault(tag, set()).add(rel)
    return direct


def _next_stage(ctx: Ctx, *, force: bool, why_force: str) -> tuple[list[str], dict[str, set[str]], str]:
    """frontier のブロックを使う側。force なら全部、でなければ「記録が無い・古い」ブロックだけ。(広げたブロック, ブロック→試験, 理由)。"""
    users = sorted({u for b in ctx.frontier for u in ctx.users.get(b, ())} - ctx.seen)
    if not users:
        return [], {}, "使う側のブロックが無い"
    if force:
        chosen, why = users, why_force
    else:
        chosen = [u for u in users if not ctx.valid(u, ctx.fps.get(u, ""))]
        why = f"記録が無い・古いブロック {len(chosen)}/{len(users)} 件だけ（残りは指紋が前回の合格と同じで期限内）"
        if not chosen:
            return [], {}, f"使う側 {len(users)} ブロックは全部、合格の記録が有効（指紋が同じ・期限内）なので止める"
    ctx.seen |= set(chosen)
    ctx.frontier = set(chosen)
    return chosen, {b: ctx.direct.get(b, set()) for b in chosen}, why


def select(cfg: Config, changed: list[str] | None, *, why_none: str = "", map_data: dict | None = None, graph: Graph | None = None,
           mb: str = "", valid=None, strategy: str | None = None, failed_tests: set[str] | None = None) -> Selection:
    """変えたファイルの一覧から試験を選ぶ。changed が None（差分を取れない）なら全部。map_data を渡せば map_command を流さない（試験・評価用）。
    strategy: staged（既定。ブロックの段で広げる）| simple。valid(ブロック, 指紋)→bool は合格の記録の有効さ（無ければ全部「記録が無い」）。
    failed_tests: 1 次で落ちた試験（これがあれば (b) で 1 段広げる。評価用）。"""
    a = cfg.affected
    strategy = strategy or a.strategy
    sel = Selection(changed=list(changed or []), strategy=strategy, base_ref=mb)
    universe = test_universe(cfg)
    sel.universe = sorted(universe)
    if changed is None:
        sel.full, sel.full_reasons = True, [f"差分を取れない（{why_none}）→ 全部"]
        return sel

    def add(path: str, reason: str) -> None:
        if path in universe:
            reasons = sel.tests.setdefault(path, [])
            if reason not in reasons and len(reasons) < 6:
                reasons.append(reason)

    live = [c for c in changed if (cfg.root / c).exists()]
    for path in changed:
        pattern = matches(a.full_if, path)
        if pattern:
            sel.full_reasons.append(f"{path} は共通の土台（full_if: {pattern}）→ 全部")
    if sel.full_reasons:
        sel.full = True
        return sel
    for path in a.always:
        for rel in sorted(universe):
            if glob_regex(path).match(rel):
                add(rel, "いつも流す（always）")
    work: list[str] = []
    for path in changed:
        if matches(a.ignore, path):
            sel.ignored.append(path)
        else:
            work.append(path)
    graph = graph or Graph(cfg.root, cfg)
    staged = strategy == "staged"
    all_files = repo_files(cfg.root) if staged else []
    if map_data is None:
        map_data, err = run_map(cfg, sorted(set(work) | ({f for f in all_files if f in graph.text} if staged else set())))
        if map_data is None:
            sel.full, sel.full_reasons = True, [f"{err} → 全部"]
            return sel
    owners_all = {p: list(t) for p, t in map_data.get("owners", {}).items()}
    inferred = map_data.get("inferred", {})
    files = {rel: catalogtool.read_file(cfg.root, cfg.root / rel) for rel in universe if (cfg.root / rel).is_file()}
    covered: set[str] = set()
    seeds: dict[str, str] = {}
    for path in work:
        tags = owners_all.get(path, [])
        if path in universe:
            add(path, "変えた試験そのもの")
            covered.add(path)
        if path in graph.deps or path in graph.text:
            seeds[path] = path
            covered.add(path)
        for rel in graph.mentions(path, frozenset(universe)):
            seeds.setdefault(rel, path)
            graph.deps.setdefault(rel, set()).add(path)             # 言及は「読んでいる」辺として扱う
            covered.add(path)
        if tags:
            covered.add(path)
        for rel, tf in files.items():
            for target in tf.targets:
                kind, value = catalogtool.split_target(target)
                if kind == "file":
                    if glob_regex(value).match(path) or path.startswith(value.rstrip("/") + "/") or path == value:
                        add(rel, f"対象 file:{value} が {path} に当たる")
                        covered.add(path)
                elif target in tags or f"{kind}:{value}" in tags:
                    add(rel, f"対象 {kind}:{value} が {path} の持ち主")
                    covered.add(path)
        if a.use_inferred:
            for tag in tags:
                if tag.startswith("feature:"):
                    for rel in inferred.get(tag, []):
                        add(rel, f"機能の地図: {tag}（{path}）の推定の試験")
    sel.unmapped = [p for p in work if p not in covered]
    if sel.unmapped and a.unmapped == "full":
        sel.full = True
        sel.full_reasons = [f"どの規則にも当たらない変更 {len(sel.unmapped)} 件（例: {', '.join(sel.unmapped[:3])}）→ 全部（unmapped=full）"]
        return sel
    rev = graph.reverse()
    if not staged:
        for rel, (origin, chain) in reach(rev, seeds).items():
            if rel in universe:
                add(rel, f"{origin} を読む（{chain}）" if chain != rel else f"{origin} を直接読む／言及する")
        return _finish(sel, universe)
    # ---- staged: 変えたブロック（1 次）→ 使う側へ 1 段ずつ
    blocks, members, fps, users, direct = block_state(cfg, graph, universe, files, owners_all, inferred, map_data.get("blocks", {}), all_files)
    # 段ごとの「直接確かめる試験」は、変更から辿れるファイル（逆向きの閉包）を import している試験に絞る（ブロックの他のファイルだけを読む試験は含めない）。
    # 目録の対象・機能の地図の推定は、ブロックの単位のまま。
    closure = set(reach(rev, {**{p: p for p in work if p in graph.deps or p in graph.text}, **seeds}))
    direct = _declared_block_tests(cfg, files, owners_all, blocks, members, inferred)
    for t in universe:
        for d in graph.deps.get(t, ()):
            if d in closure:
                b = blocks.assign(d)
                if b:
                    direct.setdefault(b, set()).add(t)
    changed_blocks = sorted({blocks.assign(p) for p in work if blocks.assign(p)})
    ifaces = {p: interface_changed(cfg.root, mb, p) for p in work if blocks.assign(p)}
    ifaces = {p: why for p, why in ifaces.items() if why}
    # 試験側・ブロックの無いファイルの変更は、読む試験を全部辿る（段にできない）
    for rel, (origin, chain) in reach(rev, {p: p for p in work if not blocks.assign(p) and (p in graph.deps or p in graph.text)}).items():
        add(rel, f"{origin} を読む（試験側・ブロック外: {chain}）" if chain != rel else f"{origin} を直接読む")
    for rel, (origin, chain) in reach(rev, {r: o for r, o in seeds.items() if blocks.assign(o) == ""}).items():
        if rel in universe:
            add(rel, f"{origin} を読む（{chain}）")
    stage1: dict[str, list[str]] = {}
    for b in changed_blocks:
        for t in direct.get(b, ()):
            add(t, f"1 次: ブロック {b} を直接確かめる")
            stage1.setdefault(b, []).append(t)
    sel.stages.append({"k": 1, "blocks": changed_blocks, "tests": sorted(set(sel.tests)), "why": "変えたブロックを直接確かめる試験・変えた試験・いつも流す試験"})
    ctx = Ctx(blocks, users, direct, fps, valid or (lambda b, fp: False), set(changed_blocks), set(changed_blocks), universe)
    force_why = ""
    if ifaces:
        first = next(iter(ifaces))
        force_why = f"(a) 外への口が変わった（{first}: {ifaces[first]}）ので使う側を全部"
    if failed_tests:
        force_why = "(b) 1 次で落ちた ので使う側を全部"
    k = 1
    while True:
        chosen, tests_by, why = _next_stage(ctx, force=bool(force_why) and k == 1 or bool(failed_tests) and k == 1, why_force=force_why)
        if not chosen:
            sel.stop_reason = f"段 {k} で止めた: {why}"
            break
        k += 1
        got = sorted({t for ts in tests_by.values() for t in ts})
        for b, ts in tests_by.items():
            for t in ts:
                add(t, f"{k} 次: ブロック {b}（{changed_blocks[0] if changed_blocks else ''} を使う側）を確かめる")
        sel.stages.append({"k": k, "blocks": chosen, "tests": got, "why": why})
        if k >= 20:
            sel.stop_reason = "段が深すぎる（20）ので止めた"
            break
    sel.ctx = ctx
    sel.notes.append(f"ブロック: 変更 {len(changed_blocks)} 件（{', '.join(changed_blocks[:5])}）・外への口の変更 {len(ifaces)} 件")
    return _finish(sel, universe)


def _finish(sel: Selection, universe: dict[str, str]) -> Selection:
    for rel in sorted(sel.tests):
        sel.by_suite.setdefault(universe[rel], []).append(rel)
    return sel


def expand_failed(sel: Selection, ran: set[str]) -> list[str]:
    """(b) 1 次で落ちたとき: いまの frontier の使う側を 1 段広げて、まだ流していない試験を返す（無ければ空）。"""
    ctx: Ctx | None = sel.ctx
    if ctx is None:
        return []
    chosen, tests_by, why = _next_stage(ctx, force=True, why_force="(b) 落ちた試験があるので使う側を全部")
    new = sorted({t for ts in tests_by.values() for t in ts} - ran)
    if chosen:
        sel.stages.append({"k": len(sel.stages) + 1, "blocks": chosen, "tests": new, "why": why})
    for t in new:
        sel.tests.setdefault(t, []).append(f"{len(sel.stages)} 次: (b) 落ちたので広げた")
    return new if chosen else []


def explain(sel: Selection) -> str:
    lines = [f"基準 {sel.base_ref[:10] or '-'} からの変更 {len(sel.changed)} 件（除外 {len(sel.ignored)}・規則に当たらない {len(sel.unmapped)}）  方式: {sel.strategy}"]
    if sel.full:
        lines.append(f"判定: 全部を流す（試験 {len(sel.universe)} 件）")
        lines += [f"  理由: {r}" for r in sel.full_reasons]
        return "\n".join(lines)
    lines.append(f"判定: 選んだ試験 {len(sel.tests)} / {len(sel.universe)} 件（{100 * len(sel.tests) / max(len(sel.universe), 1):.0f}%）")
    for n in sel.notes:
        lines.append(f"  {n}")
    for st in sel.stages:
        lines.append(f"  段 {st['k']}: ブロック {len(st['blocks'])} 件・試験 {len(st['tests'])} 件 — {st['why']}")
        if st["blocks"]:
            lines.append(f"      ブロック: {', '.join(st['blocks'][:8])}{' …' if len(st['blocks']) > 8 else ''}")
    if sel.stop_reason:
        lines.append(f"  {sel.stop_reason}。実行中に試験が落ちたら (b) でもう 1 段広げます")
    for suite, tests in sel.by_suite.items():
        lines.append(f"  {suite}: {len(tests)} 件")
    for rel in sorted(sel.tests):
        lines.append(f"  {rel}")
        lines += [f"      ・{r}" for r in sel.tests[rel]]
    if sel.unmapped:
        lines.append(f"規則に当たらない変更（unmapped=ignore のため無視）: {', '.join(sel.unmapped[:8])}")
    return "\n".join(lines)


# ------------------------------------------------------------------ 合格の記録

def case_file(case_id: str, universe: dict[str, str], _cache: dict | None = None) -> str:
    """台帳の case_id（`tests.test_x::name`・`x.spec.ts::name`）→ 試験ファイル。分からなければ空。"""
    head = case_id.split("::", 1)[0].split(" › ", 1)[0]
    if head.endswith(PY + JS) or "/" in head:
        want = "/" + head.lstrip("./")
    else:
        want = "/" + head.replace(".", "/") + ".py"
    for rel in universe:
        if ("/" + rel).endswith(want):
            return rel
    return ""


def passes_for(state: dict, cases: list[tuple[str, str]], *, full: bool, suites: set[str] | None = None) -> list[dict]:
    """実行の結果（(case_id, outcome)）から、合格したブロックの記録。直接確かめる試験が全部流れて 1 つも落ちていないブロックだけ。
    試験の無いブロックは、全部の実行が 1 つも落ちなかったときだけ（scope は空）。suites を渡すと、その suite の試験だけを「直接確かめる試験」として数える
    （backend の実行で、画面の E2E は流れていないのでブロックの合格の条件にしない。記録の scope に流した試験が残る）。"""
    universe, ran, failed = state["universe"], set(), set()
    cache: dict[str, str] = {}
    for case_id, outcome in cases:
        head = case_id.split("::", 1)[0]
        if head not in cache:
            cache[head] = case_file(case_id, universe)
        rel = cache[head]
        if not rel or outcome == "skipped":
            continue
        ran.add(rel)
        if outcome == "failed":
            failed.add(rel)
    rows = []
    for block, fp in state["fps"].items():
        tests = {t for t in state["direct"].get(block, set()) if suites is None or universe.get(t) in suites}
        if tests:
            if tests <= ran and not (tests & failed):
                rows.append({"block": block, "fingerprint": fp, "scope": sorted(tests)})
        elif full and not failed:
            rows.append({"block": block, "fingerprint": fp, "scope": []})
    return rows
