"""`testharness.toml` の読み込み。リポジトリごとの差（試験の種類・流し方・結果の読み方・掃除の見分け方）はすべてここへ書く。

```toml
[harness]
repo = "MyRepo"                  # 省略: git の origin の名前 → フォルダ名
store = "~/.local/share/testharness/MyRepo"   # 省略可（これが既定）
timeout = 60                     # 全体の上限（分）
case_timeout = 300               # 1 件が止まったときにスタックを出すまで（秒。{case_timeout} で command へ渡せる）
scope_prefix = "cdtest-"         # systemd の scope の名前の頭（掃除が自分のものを見分ける）
tmp_prefix = "cd-test-"          # 一時の置き場の名前の頭（/tmp/<tmp_prefix>…）
protect = ["app-strata"]         # このフォルダ名の下のプロセスは掃除で絶対に止めない（本番・常駐）
env_path_keys = ["TMPDIR"]       # 環境変数の中の置き場のパス（消えていれば孤児の証拠）
base_branch = "main"             # 失敗の振り分けで「前から落ちるか」を見る基準のブランチ（T2）
base_stale_days = 3              # この日数より古い基準の結果は「古い」とみなす
base_links = [".venv"]           # `run --base` の作業場所（git worktree）へ symlink する置き場（無ければ飛ばす。終わりに symlink だけ外す）

[[sweep.shape]]                  # 掃除の対象にしてよい「試験の形」の追加（pytest・playwright・node --test は既定で入る）
name = "proxy"
match = "app\\.maintenance\\.egress_proxy"
tmp_arg = "--uds"                # この引数の値が /tmp の下なら孤児の証拠

[suite.backend]
command = ["{python}", "-m", "pytest", "-q", "--junitxml={out}/junit.xml"]   # 試験へ渡す引数はこの後ろへ足される
cwd = "backend"                  # 設定のあるフォルダから見た位置
result = "junit:{out}/*.xml"     # junit:<glob> | tap[:<glob>]（glob なしは標準出力）| exit-code（コマンド 1 つを 1 件）
timeout = 60                     # この suite の上限（分。省略は [harness] の値）
ports = ["MY_PORT"]              # 空いた番号を取って、この名前の環境変数で渡す
artifacts = ["test-results/**/*.zip"]   # 失敗のときに集めるファイル（cwd からの glob）
strip_prefix = ["backend/"]      # 試験の引数の先頭がこれなら外す（cwd を変えるので）
own_tmpdir = true                # false: TMPDIR を実行ごとの置き場へ差し替えない（Unix ソケットの経路が 100 字を超える試験など。{tmp} は使える）
dump_on_timeout = true           # 上限で止める前に SIGABRT を送る（faulthandler が全スレッドのスタックを出す）
[suite.backend.env]
unset = ["CONTROL_DECK_CONFIG"]  # 外す変数。それ以外のキーは「追加する変数」
FOO = "bar"
tests = ["backend/tests/test_*.py"]   # この suite の試験ファイルの glob（`--affected` の振り分け。T5）
[suite.backend.rerun]            # 失敗の流し直し（T2 で使う）。mode = ids（失敗の id を引数へ）| grep（arg の後ろへ「|」でつなぐ）| whole
mode = "ids"                     # ids は pytest の形（a.b.c::name）を a/b/c.py::name へ直して渡す
[suite.backend.sweep]
match = ["extra-regex"]          # この suite の掃除の対象にしてよい形の追加
```
[catalog]                        # 試験の目録（T3）。試験の説明（目的・評価・対象）の読み先と、対象の照合の元
tests = ["backend/tests/test_*.py", "frontend/e2e/*.spec.ts"]   # 試験ファイルの glob（設定のフォルダから）。*.test.toml が横にあれば先に読む
exclude = ["backend/tests/conftest.py"]
ids_command = ["{python}", "-m", "app.maintenance.test_ids"]    # 省略可。標準出力の JSON: {"ids": {"feature": [...], "route": [...]}, "inferred": {"feature:id": ["試験のパス"]}}
ids_cwd = "backend"
ids_unset = ["CONTROL_DECK_CONFIG"]
similar = 0.5                    # 重複の候補にする目的の文の近さ（文字の 2 つ組の Jaccard。0〜1）
[affected]                       # 変更に関係する試験だけを流す（T5。選び方は affected.py の冒頭）
always = ["backend/tests/test_smoke.py"]   # いつも流す要の試験
full_if = ["backend/tests/**/conftest.py", "backend/requirements*.txt"]   # 変えたら全部
ignore = ["docs/**", "**/*.md"]  # 試験に影響しない変更
unmapped = "full"                # どの規則にも当たらない変更は全部へ倒す（ignore で無視）
map_command = ["{python}", "-m", "app.maintenance.affected_map"]   # 機能の地図（省略可）
map_cwd = "backend"
py_roots = ["backend"]
js_roots = ["frontend"]
js_alias = { "@/" = "frontend/src/" }
full_max_age_hours = 24          # 関門: main の全部の実行がこれより古ければ注意
strategy = "staged"              # staged: 変えたブロックの試験（1 次）から、使う側へ 1 段ずつ広げる（条件は affected.py）| simple: import の和だけ
hubs = ["backend/app/main.py", "backend/tests/conftest.py"]   # 組み立ての要。ここが import する先は辺にしない
record_max_age_days = 7          # ブロックの合格の記録（指紋・時刻）がこれより古ければ「記録が古い」
[[affected.block]]               # ブロック（機能かモジュールの単位）。map_command の blocks と合わせて使う。当たらないコードは module:<フォルダ>
id = "feature:diagnostics"
paths = ["backend/app/diagnostics/**"]
command の中で置き換わる語: {python}（ハーネスを動かしている python）・{root}（設定のフォルダ）・{out}（実行ごとの出力の置き場）・{tmp}（実行ごとの一時の置き場）・{run_id}・{case_timeout}。
"""
from __future__ import annotations

import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_NAME = "testharness.toml"
DEFAULT_SHAPES = (
    {"name": "pytest", "match": r"(?:-m\s+pytest\b|/pytest(?:\s|$)|\bpy\.test\b)"},
    {"name": "Playwright", "match": r"(?i)playwright"},
    {"name": "node --test", "match": r"\bnode\b.*--test\b"},
)


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Policy:
    scope_prefix: str = "thtest-"
    tmp_prefix: str = "th-test-"
    protect: tuple[str, ...] = ()
    env_path_keys: tuple[str, ...] = ("TMPDIR",)
    shapes: tuple[dict, ...] = DEFAULT_SHAPES


@dataclass(frozen=True)
class Suite:
    name: str
    command: tuple[str, ...]
    cwd: str = "."
    env_set: dict = field(default_factory=dict)
    env_unset: tuple[str, ...] = ()
    result: str = "exit-code"
    timeout: float | None = None
    ports: tuple[str, ...] = ()
    artifacts: tuple[str, ...] = ()
    strip_prefix: tuple[str, ...] = ()
    dump_on_timeout: bool = False
    own_tmpdir: bool = True
    rerun: dict = field(default_factory=dict)
    tests: tuple[str, ...] = ()          # この suite が流す試験ファイルの glob（`--affected` が選んだ試験を suite へ振り分ける）
    sweep_match: tuple[str, ...] = ()


@dataclass(frozen=True)
class CatalogConfig:
    tests: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    ids_command: tuple[str, ...] = ()
    ids_cwd: str = "."
    ids_unset: tuple[str, ...] = ()
    similar: float = 0.5


@dataclass(frozen=True)
class AffectedConfig:
    always: tuple[str, ...] = ()         # いつも流す要の試験（glob。少数）
    full_if: tuple[str, ...] = ()        # 変えたら全部を流す共通の土台（glob）
    ignore: tuple[str, ...] = ()         # 試験に影響しない変更（glob。docs など）
    unmapped: str = "full"               # どの規則にも当たらない変更: full（全部）| ignore
    map_command: tuple[str, ...] = ()    # 機能の地図（標準入力に変えたファイルの JSON → owners・inferred。affected.py の冒頭）
    map_cwd: str = "."
    map_unset: tuple[str, ...] = ()
    py_roots: tuple[str, ...] = ()       # Python のモジュールの根（import の解決）
    js_roots: tuple[str, ...] = ()
    js_alias: dict = field(default_factory=dict)    # {"@/": "frontend/src/"}
    use_inferred: bool = True            # 機能の地図の推定の試験を足すか
    full_max_age_hours: float = 24.0     # 関門: main の全部の実行がこれより古ければ注意
    strategy: str = "staged"             # staged（ブロックの段で広げる）| simple（import の和だけ）
    blocks: tuple = ()                   # ((id, (glob, …)), …)。map_command の blocks と合わせて使う。どれにも当たらないコードは module:<フォルダ> のブロック
    record_max_age_days: float = 7.0     # ブロックの合格の記録がこれより古ければ「古い」
    hubs: tuple[str, ...] = ()           # 組み立ての要（main・conftest）。これらが import する先は「読まれる」辺にしない（全部の試験が間接に読むため。import の失敗は always と毎晩が拾う）


@dataclass(frozen=True)
class Config:
    root: Path
    repo: str
    store: Path
    timeout: float
    case_timeout: int
    policy: Policy
    suites: dict[str, Suite]
    base_branch: str = "main"
    base_stale_days: float = 3.0
    base_links: tuple[str, ...] = ()
    catalog: CatalogConfig = CatalogConfig()
    affected: AffectedConfig = AffectedConfig()


def find_config(start: Path | None = None) -> Path:
    """start（既定はカレント）から上へ向かって testharness.toml を探す。"""
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / CONFIG_NAME).is_file():
            return folder / CONFIG_NAME
    raise ConfigError(f"{CONFIG_NAME} が見つかりません（{here} から上を探しました。--config で指定できます）")


def _repo_name(root: Path) -> str:
    try:
        done = subprocess.run(["git", "-C", str(root), "config", "--get", "remote.origin.url"], capture_output=True, text=True, timeout=10, check=False)
        url = done.stdout.strip() if done.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        url = ""
    return (url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git") if url else "") or root.name


def _strs(value, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ConfigError(f"{what} は文字列の配列にしてください")
    return tuple(value)


def _catalog(raw: dict) -> CatalogConfig:
    return CatalogConfig(tests=_strs(raw.get("tests", []), "catalog.tests"), exclude=_strs(raw.get("exclude", []), "catalog.exclude"),
                         ids_command=_strs(raw.get("ids_command", []), "catalog.ids_command"), ids_cwd=str(raw.get("ids_cwd", ".")),
                         ids_unset=_strs(raw.get("ids_unset", []), "catalog.ids_unset"), similar=float(raw.get("similar", 0.5)))


def _affected(raw: dict) -> AffectedConfig:
    mode = str(raw.get("unmapped", "full"))
    if mode not in ("full", "ignore"):
        raise ConfigError("affected.unmapped は full か ignore にしてください")
    return AffectedConfig(
        always=_strs(raw.get("always", []), "affected.always"), full_if=_strs(raw.get("full_if", []), "affected.full_if"),
        ignore=_strs(raw.get("ignore", []), "affected.ignore"), unmapped=mode, map_command=_strs(raw.get("map_command", []), "affected.map_command"),
        map_cwd=str(raw.get("map_cwd", ".")), map_unset=_strs(raw.get("map_unset", []), "affected.map_unset"),
        py_roots=_strs(raw.get("py_roots", []), "affected.py_roots"), js_roots=_strs(raw.get("js_roots", []), "affected.js_roots"),
        js_alias={str(k): str(v) for k, v in dict(raw.get("js_alias", {})).items()}, use_inferred=bool(raw.get("use_inferred", True)),
        full_max_age_hours=float(raw.get("full_max_age_hours", 24)), strategy=str(raw.get("strategy", "staged")),
        blocks=tuple((str(b["id"]), _strs(b.get("paths", []), "affected.block.paths")) for b in raw.get("block", [])),
        record_max_age_days=float(raw.get("record_max_age_days", 7)), hubs=_strs(raw.get("hubs", []), "affected.hubs"))


def load(path: Path | None = None) -> Config:
    path = (path or find_config()).resolve()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path} を読めません: {exc}") from exc
    root = path.parent
    h = data.get("harness", {})
    repo = h.get("repo") or _repo_name(root)
    store = Path(h.get("store") or f"~/.local/share/testharness/{repo}").expanduser()
    shapes = list(DEFAULT_SHAPES) + [dict(s) for s in data.get("sweep", {}).get("shape", [])]
    policy = Policy(h.get("scope_prefix", "thtest-"), h.get("tmp_prefix", "th-test-"), _strs(h.get("protect", []), "protect"),
                    _strs(h.get("env_path_keys", ["TMPDIR"]), "env_path_keys"), tuple(shapes))
    suites: dict[str, Suite] = {}
    for name, raw in data.get("suite", {}).items():
        if "command" not in raw:
            raise ConfigError(f"suite.{name} に command がありません")
        env = dict(raw.get("env", {}))
        unset = _strs(env.pop("unset", []), f"suite.{name}.env.unset")
        suites[name] = Suite(
            name=name, command=_strs(raw["command"], f"suite.{name}.command"), cwd=raw.get("cwd", "."), env_set={k: str(v) for k, v in env.items()},
            env_unset=unset, result=raw.get("result", "exit-code"), timeout=raw.get("timeout"), ports=_strs(raw.get("ports", []), "ports"),
            artifacts=_strs(raw.get("artifacts", []), "artifacts"), strip_prefix=_strs(raw.get("strip_prefix", []), "strip_prefix"),
            dump_on_timeout=bool(raw.get("dump_on_timeout", False)), own_tmpdir=bool(raw.get("own_tmpdir", True)), rerun=dict(raw.get("rerun", {})), tests=_strs(raw.get("tests", []), "tests"),
            sweep_match=_strs(raw.get("sweep", {}).get("match", []), "sweep.match"))
    if not suites:
        raise ConfigError(f"{path} に [suite.<名前>] がありません")
    return Config(root, repo, store, float(h.get("timeout", 60)), int(h.get("case_timeout", 300)), policy, suites,
                  base_branch=str(h.get("base_branch", "main")), base_stale_days=float(h.get("base_stale_days", 3)),
                  base_links=_strs(h.get("base_links", []), "base_links"), catalog=_catalog(data.get("catalog", {})), affected=_affected(data.get("affected", {})))
