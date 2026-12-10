"""Nexarch の「検証の段」（Lean 4）: lean_check・lean_toolchain・checks の lean の種類・prove の役割の試験（2026-12-10）。

目的: 合否を LLM でなく Lean の照合器が決める段で、**ずるを通さない**こと。
- 仕様（定理の主張）は固定: 仕様のファイルの sha256 を仕事を振るときに記録し、担い手が書き換えたら不合格。仕様が未固定なら「実行できず」。
- sorry・admit・axiom・native_decide・マクロ・#eval・Mathlib の import は不合格。標準の公理（propext・Classical.choice・Quot.sound）以外に頼る定理も不合格。
- パスは作業フォルダの中の .lean だけ（リンクで外へ出られない）。時間切れは不合格。Lean 未導入は「確認の誤り」（担い手へ再挑戦させずリーダーへ）。
- Lean の toolchain は版・sha256 固定で、合わなければ置かない。tar の逃げ出し・外を指すリンクを拒否する。導入は自動更新に入らない。
- チームの仕事: tier=prove・checks の kind=lean・リーダーの lean_spec/lean_check の道具・確認の合否と再挑戦の流れ。
根拠: 利用者の決定（2026-12-10）「Lean 4 の形式検証を Nexarch に適用する」。研究の測定でも仕様の証明の成功率はまだ低い（Verina 約 3.6%）ので、
合否を決める側（照合器）がずるを通さないことが肝心。docs/PLAN-nexarch-team.md「Lean 4 の形式検証（検証の段）」。
本物の Lean を使う試験は、Lean が入っていない環境では skip（入っていれば本物の `lean` を箱で動かす。環境変数 CD_LEAN_TEST_ROOT で置き場を指せる）。
それ以外（形の検査・仕様の固定・パス検証・目録・取得の照合）は Lean を使わない模擬。
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from app.commander import lean_check as lc
from app.commander import leader_mcp, team_checks, team_git, teams
from app.features import auto_update, lean_toolchain, registry
from tests.test_commander_team_t3a import _clean_store, env, get_task, get_team, sent  # noqa: F401 - fixture
from tests.test_commander_team_t3b import EP, _clean_settings_and_models  # noqa: F401 - fixture
from tests.test_commander_team_t3c import _default_fake, call, commit_seed, mk_leader_team, tier_roles  # noqa: F401 - fixture

SPEC = "def rev_rev_spec : Prop := ∀ l : List Nat, l.reverse.reverse = l\ndef four_spec : Prop := 2 + 2 = 4\n"
GOOD = "import Spec\ntheorem rev_rev : rev_rev_spec := by\n  intro l\n  simp\n"
TH = [{"theorem": "rev_rev", "statement": "rev_rev_spec"}]
STD = "CdCheck.lean:5:0: info: CDAXIOMS|rev_rev|propext"


def _entry(**over):
    base = {"kind": "lean", "spec": "Spec.lean", "proof": "Proof.lean", "theorems": ["rev_rev"]}
    return {**base, **over}


def fake_runner(out: dict | None = None, *, record: list | None = None):
    """Lean の偽物。out[ファイル名] = (終了コード, 出力)。CdCheck.lean の既定は公理の出力。"""
    table = {"Spec.lean": (0, ""), "Proof.lean": (0, ""), "CdCheck.lean": (0, STD), **(out or {})}

    def run(args: list[str], work: Path, timeout: int):
        if record is not None:
            record.append((args, {p.name: p.read_text() for p in work.iterdir() if p.suffix == ".lean"}))
        return table[args[-1]]

    return run


# ---------------------------------------------------------------- 指定の形

def test_clean_entry_accepts_the_documented_shape():
    entry = lc.clean_entry(_entry(theorems=["a", {"theorem": "b", "statement": "p"}], spec_sha256="A" * 64, timeout=30))
    assert entry["theorems"] == [{"theorem": "a", "statement": "a_spec"}, {"theorem": "b", "statement": "p"}]
    assert entry["spec_sha256"] == "a" * 64 and entry["timeout"] == 30


@pytest.mark.parametrize("bad", [
    {"kind": "lean"},                                            # 欄が足りない
    _entry(spec="../Spec.lean"), _entry(spec="/etc/Spec.lean"),   # 外へ出る
    _entry(proof="Proof.txt"), _entry(proof="proof.lean"),        # 拡張子・小文字始まり
    _entry(proof="Spec.lean"),                                   # 同じモジュール名
    _entry(spec="Lean.lean"), _entry(proof="CdCheck.lean"),       # 予約名
    _entry(theorems=[]), _entry(theorems=["a b"]), _entry(theorems=["x; #eval 1"]),
    _entry(theorems=[{"theorem": "a", "statement": "a"}]),        # 定理と仕様が同名
    _entry(spec_sha256="zz"), _entry(timeout=1), _entry(timeout=True), _entry(extra=1),
])
def test_clean_entry_rejects_bad_shapes(bad):
    with pytest.raises(lc.LeanCheckError):
        lc.clean_entry(bad)


def test_teams_clean_checks_keeps_lean_dicts_next_to_command_strings():
    out = teams.clean_checks(["true", _entry()])
    assert out[0] == "true" and out[1]["kind"] == "lean" and out[1]["theorems"][0]["statement"] == "rev_rev_spec"
    with pytest.raises(teams.TeamError):
        teams.clean_checks([_entry(spec="../x.lean")])


def test_leader_clean_checks_drops_bad_lean_entries_and_keeps_good_ones():
    ok, dropped = leader_mcp.clean_checks(["true", _entry(), _entry(proof="x/../../Y.lean"), "a && b"])
    assert ok[0] == "true" and ok[1]["kind"] == "lean" and len(ok) == 2 and len(dropped) == 2


# ---------------------------------------------------------------- 禁止の語・import

@pytest.mark.parametrize("word", ["sorry", "admit", "axiom", "native_decide", "implemented_by", "extern", "unsafe", "opaque", "macro", "syntax",
                                  "elab", "run_cmd", "initialize", "include_str", "ofReduceBool", "skipKernelTC", "sorryAx", "IO"])
def test_scan_blocks_forbidden_words_even_in_comments(word):
    assert lc.scan_source(f"theorem a : True := by\n  trivial\n-- {word}\n", allowed_modules=set(), label_="証明")
    assert lc.scan_source(f"theorem a : True := by trivial /- {word} -/", allowed_modules=set(), label_="証明")


@pytest.mark.parametrize("text", [
    'notation "x" => True', 'local notation "x" => True', 'scoped infix:50 " x " => And', 'infixl:65 " + " => Nat.add', 'prefix:max "¬" => Not',
    'postfix:max "!" => Nat.succ', 'notation3 "x" => True', 'binder_predicate x " > " y:term => `($x > $y)', 'unif_hint foo where |- 1 =?= 1',
    'export Foo (bar)', 'instance : Inhabited Nat := ⟨0⟩', '@[instance] def x := 1', 'attribute [simp] foo', 'attribute [local reducible] foo',
    'open Foo renaming a → b in\ndef z := 1' if False else 'macro "x" : term => `(1)', 'deriving instance DecidableEq for Foo',
])
def test_scan_blocks_notation_and_resolution_changing_commands_in_proofs(text):
    assert lc.scan_source(text, allowed_modules=set(), label_="証明", proof=True), text


def test_instance_and_attribute_are_proof_only_bans_and_the_spec_may_use_them():
    text = "inductive St | a | b deriving DecidableEq\ninstance : Inhabited St := ⟨.a⟩\n"
    assert not lc.scan_source(text, allowed_modules=set(), label_="仕様")
    assert lc.scan_source(text, allowed_modules=set(), label_="証明", proof=True)


def test_scan_blocks_eval_but_not_similar_names():
    assert lc.scan_source("#eval 1", allowed_modules=set(), label_="証明")
    assert not lc.scan_source("theorem sorry_free_proof : True := trivial\ntheorem axiomatic_x : True := trivial\ntheorem x' : True := trivial",
                              allowed_modules=set(), label_="証明")


def test_scan_import_whitelist():
    assert not lc.scan_source("import Spec\nimport Std.Data.HashMap\nimport Init.Data", allowed_modules={"Spec"}, label_="証明")
    for bad in ("import Mathlib", "import Lean", "import Mathlib.Tactic", "import Spec Foo"):
        assert lc.scan_source(bad, allowed_modules={"Spec"}, label_="証明"), bad


def test_parse_axioms():
    text = "x: info: CDAXIOMS|a|propext,Classical.choice,Quot.sound\nCDAXIOMS|b|\nCDAXIOMS|c|sorryAx"
    assert lc.parse_axioms(text) == {"a": ["propext", "Classical.choice", "Quot.sound"], "b": [], "c": ["sorryAx"]}


# ---------------------------------------------------------------- 照合（Lean は模擬）

def _check(proof=GOOD, spec=SPEC, *, runner, sha=None, **kw):
    sb = spec.encode()
    return lc.check_sources("Spec.lean", sb, "Proof.lean", proof.encode(), lc.clean_entry(_entry())["theorems"],
                            expected_sha256=lc.sha256_of(sb) if sha is None else sha, runner=runner, sandbox_name="mock", **kw)


def test_passes_with_standard_axioms_only_and_builds_the_check_file():
    rec: list = []
    result = _check(runner=fake_runner({"CdCheck.lean": (0, "CDAXIOMS|rev_rev|propext,Classical.choice,Quot.sound")}, record=rec))
    assert result["status"] == "passed" and result["axioms"]["rev_rev"] == ["propext", "Classical.choice", "Quot.sound"]
    check = rec[-1][1]["CdCheck.lean"]
    assert "import Spec" in check and "import Proof" in check
    assert '("rev_rev", "rev_rev_spec")' in check and "String.toName" in check and "Lean.collectAxioms" in check   # 名前は文字列から作る
    assert "example :" not in check and "#print" not in check                                                    # 識別子・記法の構文に頼らない
    assert [a[-1] for a, _ in rec] == ["Spec.lean", "Proof.lean", "CdCheck.lean"]


@pytest.mark.parametrize("axioms", ["sorryAx", "propext,foo", "Lean.ofReduceBool", "four._native.native_decide.ax_1_1"])
def test_rejects_nonstandard_axioms(axioms):
    result = _check(runner=fake_runner({"CdCheck.lean": (0, f"CDAXIOMS|rev_rev|{axioms}")}))
    assert result["status"] == "failed" and "公理" in result["reasons"][0]


def test_rejects_when_axiom_report_is_missing_or_statement_mismatch():
    assert _check(runner=fake_runner({"CdCheck.lean": (0, "")}))["status"] == "failed"          # 表示を確認できない
    assert "statement" in _check(runner=fake_runner({"CdCheck.lean": (1, "error: Type mismatch")}))["reasons"][0]


def test_rejects_compile_errors_sorry_warning_and_timeouts():
    assert _check(runner=fake_runner({"Proof.lean": (1, "Proof.lean:3:2: error: boom")}))["status"] == "failed"
    result = _check(runner=fake_runner({"Proof.lean": (0, "Proof.lean:2:8: warning: declaration uses `sorry`")}))
    assert result["status"] == "failed" and "sorry" in result["reasons"][0]
    result = _check(runner=fake_runner({"Proof.lean": (-1, "")}))
    assert result["status"] == "failed" and "時間切れ" in result["reasons"][0]


def test_rejects_forbidden_words_before_running_lean():
    calls: list = []
    result = _check(proof=GOOD + "-- sorry\n", runner=fake_runner(record=calls))
    assert result["status"] == "failed" and "禁止の語" in result["reasons"][0] and calls == []     # Lean を動かさない
    bad_spec = SPEC + "axiom bad : False\n"
    assert _check(spec=bad_spec, runner=fake_runner(record=calls), sha=lc.sha256_of(bad_spec.encode()))["status"] == "failed"


def test_spec_must_match_the_pinned_hash_and_unpinned_is_an_error_not_a_failure():
    pinned = lc.sha256_of(SPEC.encode())
    changed = SPEC.replace("l.reverse.reverse = l", "True")        # 仕様を弱めて証明を楽にする
    result = _check(spec=changed, sha=pinned, runner=fake_runner())
    assert result["status"] == "failed" and "仕様" in result["reasons"][0]
    result = lc.check_sources("Spec.lean", SPEC.encode(), "Proof.lean", GOOD.encode(), TH, expected_sha256="", runner=fake_runner(), sandbox_name="mock")
    assert result["status"] == "error"


def test_lean_not_installed_is_an_error(monkeypatch):
    monkeypatch.setattr(lc, "_toolchain", lambda: None)
    result = lc.check_sources("Spec.lean", SPEC.encode(), "Proof.lean", GOOD.encode(), TH, expected_sha256=lc.sha256_of(SPEC.encode()))
    assert result["status"] == "error" and "導入" in result["reasons"][0]


# ---------------------------------------------------------------- ファイル・パス（run_entry）

def _files(base: Path, proof=GOOD, spec=SPEC) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    (base / "Spec.lean").write_text(spec, encoding="utf-8")
    (base / "Proof.lean").write_text(proof, encoding="utf-8")
    return base


def test_run_entry_rows_follow_the_team_checks_convention(tmp_path):
    base = _files(tmp_path / "wt")
    entry = lc.pin_entry(_entry(), base)
    row = lc.run_entry(entry, base, runner=fake_runner())
    assert row["exit_code"] == 0 and row["cmd"].startswith("lean_check Proof.lean") and "合格" in row["tail"]
    (base / "Spec.lean").write_text(SPEC.replace("l.reverse.reverse = l", "True"))                    # 担い手が仕様を書き換えた
    row = lc.run_entry(entry, base, runner=fake_runner())
    assert row["exit_code"] == 1 and "仕様" in row["tail"]
    row = lc.run_entry(_entry(), base, runner=fake_runner())                                              # 固定されていない
    assert row["exit_code"] == 127


def test_run_entry_refuses_paths_outside_and_links_and_big_files(tmp_path):
    base = _files(tmp_path / "work")
    outside = _files(tmp_path / "outside")
    (base / "Proof.lean").unlink()
    os.symlink(outside / "Proof.lean", base / "Proof.lean")                                               # リンクで外のファイルを指す
    pinned = {**_entry(), "spec_sha256": lc.sha256_of(SPEC.encode())}
    row = lc.run_entry(pinned, base, runner=fake_runner())
    assert row["exit_code"] == 127 and "外" in row["tail"]
    assert lc.run_entry({**pinned, "spec": "../outside/Spec.lean"}, base, runner=fake_runner())["exit_code"] == 127
    (base / "Big.lean").write_text("x" * (lc.SOURCE_MAX + 1))
    assert lc.run_entry({**pinned, "proof": "Big.lean"}, base, runner=fake_runner())["exit_code"] == 127


def test_pin_entry_records_the_hash_once(tmp_path):
    base = _files(tmp_path / "wt")
    pinned = lc.pin_entry(_entry(), base)
    assert pinned["spec_sha256"] == lc.sha256_of(SPEC.encode())
    (base / "Spec.lean").write_text("changed")
    assert lc.pin_entry(pinned, base)["spec_sha256"] == pinned["spec_sha256"]   # 固定済みは後から差し替えて固定し直せない
    with pytest.raises(lc.LeanCheckError):
        lc.pin_entry(_entry(spec="Missing.lean"), base)


def test_classify_failure_treats_lean_unavailable_as_a_check_error_and_proof_errors_as_code():
    unavailable = {"cmd": "lean_check Proof.lean", "exit_code": 127, "tail": "Lean が入っていません"}
    wrong = {"cmd": "lean_check Proof.lean", "exit_code": 1, "tail": "error: unsolved goals"}
    assert team_checks.classify_failure(unavailable) == "command" and team_checks.classify_failure(wrong) == "code"


# ---------------------------------------------------------------- toolchain の導入

def test_catalog_is_pinned_to_the_official_release():
    c = lean_toolchain.CATALOG
    assert c["url"].startswith("https://github.com/leanprover/lean4/releases/download/v" + c["version"] + "/")
    assert len(c["sha256"]) == 64 and c["top_dir"].startswith("lean-" + c["version"])
    assert "github.com" in c["hosts"] and not any("pypi" in h or "npm" in h for h in c["hosts"])


def _tar_zst(tmp_path: Path, members: list[tuple[str, bytes | str, str]]) -> Path:
    if not shutil.which("zstd"):
        pytest.skip("zstd が無い")
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        for name, data, kind in members:
            info = tarfile.TarInfo(name)
            if kind == "file":
                info.size, info.mode = len(data), 0o755
                tar.addfile(info, io.BytesIO(data))
            elif kind == "sym":
                info.type, info.linkname = tarfile.SYMTYPE, data
                tar.addfile(info)
            else:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
    tar_path = tmp_path / "x.tar"
    tar_path.write_bytes(raw.getvalue())
    subprocess.run(["zstd", "-q", "-f", str(tar_path)], check=True)
    return tmp_path / "x.tar.zst"


def _install(tmp_path, archive: Path, monkeypatch, sha: str | None = None):
    import hashlib

    monkeypatch.setitem(lean_toolchain.CATALOG, "sha256", sha or hashlib.sha256(archive.read_bytes()).hexdigest())
    calls: list = []

    def fetch(url, dest, max_bytes):
        calls.append(url)
        shutil.copyfile(archive, dest)

    class Done:
        returncode, stdout, stderr = 0, f"Lean (version {lean_toolchain.CATALOG['version']}, x)", ""

    root = tmp_path / "data" / "tools" / "lean"
    return lean_toolchain.install(root=root, fetch=fetch, run=lambda *a, **k: Done()), root, calls


def test_install_verifies_sha256_extracts_and_records_the_pinned_version(tmp_path, monkeypatch):
    top = lean_toolchain.CATALOG["top_dir"]
    archive = _tar_zst(tmp_path, [(top, b"", "dir"), (f"{top}/bin", b"", "dir"), (f"{top}/bin/lean", b"#!/bin/sh\n", "file"),
                                  (f"{top}/bin/lake", b"#!/bin/sh\n", "file"), (f"{top}/lib", b"", "dir"), (f"{top}/lib/l.so", b"x", "file"),
                                  (f"{top}/bin/alias", "lean", "sym")])
    state, root, calls = _install(tmp_path, archive, monkeypatch)
    assert state["installed"] and state["version"] == lean_toolchain.CATALOG["version"] and calls == [lean_toolchain.CATALOG["url"]]
    assert (root / "toolchain" / "bin" / "alias").is_symlink() and not (root / ".staging").exists()
    lean_toolchain.uninstall(root)
    assert not root.exists()


def test_install_refuses_a_sha256_mismatch_and_leaves_nothing(tmp_path, monkeypatch):
    top = lean_toolchain.CATALOG["top_dir"]
    archive = _tar_zst(tmp_path, [(f"{top}/bin/lean", b"x", "file")])
    with pytest.raises(lean_toolchain.LeanToolchainError, match="sha256"):
        _install(tmp_path, archive, monkeypatch, sha="0" * 64)
    root = tmp_path / "data" / "tools" / "lean"
    assert not lean_toolchain.installed(root) and not (root / "toolchain").exists()


@pytest.mark.parametrize("members", [
    [("evil/bin/lean", b"x", "file")],                                         # 想定の top_dir の外
    [("@TOP@/../escape", b"x", "file")],                                       # .. で外へ
    [("/abs", b"x", "file")],                                                  # 絶対パス
    [("@TOP@/l", "/etc/passwd", "sym")],                                       # 外を指すリンク
    [("@TOP@/l", "../../../x", "sym")],
    [("@TOP@/a b$.txt", b"x", "file")],                                         # 不正な名前
])
def test_safe_extract_tar_refuses_escapes(tmp_path, members):
    top = lean_toolchain.CATALOG["top_dir"]
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        for name, data, kind in members:
            info = tarfile.TarInfo(name.replace("@TOP@", top))
            if kind == "sym":
                info.type, info.linkname = tarfile.SYMTYPE, data
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    raw.seek(0)
    with pytest.raises(lean_toolchain.LeanToolchainError):
        lean_toolchain.safe_extract_tar(raw, tmp_path / "out", top_dir=top)
    assert not (tmp_path / "escape").exists()


def test_uninstall_refuses_outside_the_managed_area(tmp_path):
    (tmp_path / "keep").mkdir()
    with pytest.raises(lean_toolchain.LeanToolchainError):
        lean_toolchain.uninstall(tmp_path / "keep")


def test_feature_is_registered_but_never_auto_updated_or_auto_fetched():
    spec = registry.FEATURES["lean-toolchain"]
    assert spec["kind"] == "lean-toolchain" and spec["route_gated"] is False
    item = registry.status("lean-toolchain")
    assert item["kind"] == "lean-toolchain" and item["lean_toolchain"]["catalog_version"] == lean_toolchain.CATALOG["version"]
    assert not any(t.get("id") == "lean-toolchain" for t in auto_update.targets())
    with pytest.raises(registry.FeatureError):
        registry.update("lean-toolchain")


def test_fetch_refuses_hosts_outside_the_catalog(tmp_path):
    with pytest.raises(lean_toolchain.LeanToolchainError):
        lean_toolchain._fetch("https://example.com/lean.tar.zst", tmp_path / "x", 10)   # noqa: SLF001
    with pytest.raises(lean_toolchain.LeanToolchainError):
        lean_toolchain._fetch("http://github.com/x", tmp_path / "y", 10)   # noqa: SLF001


# ---------------------------------------------------------------- チーム（prove の役割・lean_spec・checks の流れ）

@pytest.fixture()
def mock_lean(monkeypatch, tmp_path):
    """Lean の偽物（箱を使わない）。作業フォルダの Proof.lean に FAILME があれば証明の誤り。"""
    seen: list = []

    def run(args, work, timeout):
        seen.append(args[-1])
        if args[-1] == "Proof.lean" and "FAILME" in (work / "Proof.lean").read_text():
            return 1, "Proof.lean:3:2: error: unsolved goals\n⊢ FAILME"
        return (0, STD) if args[-1] == "CdCheck.lean" else (0, "")

    monkeypatch.setattr(lc, "_toolchain", lambda: tmp_path)
    monkeypatch.setattr(lc, "_make_runner", lambda toolchain: (run, "mock"))
    monkeypatch.setattr(lc, "_data_cache", lambda: tmp_path)
    return seen


def test_new_teams_have_a_prove_role_and_old_teams_fall_back_to_hard(env):
    from app.commander import team_roles

    team = teams.create_team("班")
    assert "prove" in [r["name"] for r in team["roles"]] and team_roles.tier_role(team, "prove")["name"] == "prove"
    old = {**team, "roles": [r for r in team["roles"] if r["name"] != "prove"]}
    assert team_roles.tier_role(old, "prove")["name"] == "hard"
    assert "prove" in leader_mcp.WRITE_TIERS and "prove" not in leader_mcp.READONLY_TIERS
    names = [t["name"] for t in leader_mcp.tool_defs()]
    assert "lean_spec" in names and "lean_check" in names


def test_lean_spec_pins_and_delegate_records_the_hash_for_prove(env, sent, mock_lean):
    team = mk_leader_team()
    commit_seed(team)
    spec = call(team["id"], "lean_spec", path="Spec.lean", text=SPEC)
    assert spec["spec_sha256"] == lc.sha256_of(SPEC.encode())
    with pytest.raises(leader_mcp.ToolError):                                           # 禁止の語は仕様にも入れられない
        call(team["id"], "lean_spec", path="Bad.lean", text="axiom x : False")
    with pytest.raises(leader_mcp.ToolError):                                           # 作業場所の外・.lean 以外
        call(team["id"], "lean_spec", path="../Spec.lean", text=SPEC)
    run = call(team["id"], "delegate", title="証明", instructions="rev_rev を証明", tier="prove", checks=[_entry()])
    task = get_task(team["id"], int(run["run_id"]))
    pinned = task["checks"][0]
    assert pinned["spec_sha256"] == spec["spec_sha256"] and task["tier"] == "prove" and task.get("branch")
    assert "Lean の証明" in teams.dispatch_text(task) and "書き換え禁止" in teams.dispatch_text(task)
    with pytest.raises(leader_mcp.ToolError):                                           # 仕様の無いまま振れない
        call(team["id"], "delegate", title="x", instructions="x", tier="prove", checks=[_entry(spec="Nope.lean")])


def test_prove_task_goes_through_checks_pass_and_fail_with_lean_output_for_the_worker(env, sent, mock_lean):
    team = mk_leader_team()
    commit_seed(team)
    call(team["id"], "lean_spec", path="Spec.lean", text=SPEC)
    team_wt = Path(get_team(team["id"])["git"]["team_wt"])
    (team_wt / "Proof.lean").write_text(GOOD)                                           # 担い手の代わりに最初から置いてある証明（偽の担い手は書かない）
    team_git.commit_all(team_wt, "proof")
    ok = call(team["id"], "delegate", title="証明", instructions="証明", tier="prove", checks=[_entry()])
    waited = call(team["id"], "wait", run_ids=[ok["run_id"]])
    assert waited["results"][0]["checks_result"]["status"] == "passed"
    assert "Proof.lean" in mock_lean and "CdCheck.lean" in mock_lean

    (team_wt / "Proof.lean").write_text(GOOD + "-- FAILME\n")
    team_git.commit_all(team_wt, "bad proof")
    bad = call(team["id"], "delegate", title="証明2", instructions="証明2", tier="prove", checks=[_entry()])
    call(team["id"], "wait", run_ids=[bad["run_id"]])
    task = get_task(team["id"], int(bad["run_id"]))
    result = task["checks_result"]
    assert result["status"] == "failed" and result["kind"] == "code" and "FAILME" in result["results"][0]["tail"]
    assert "unsolved goals" in team_checks._retry_text(task, 1, result)         # Lean の誤りの出力を担い手へ返して直させる  # noqa: SLF001


def test_leader_lean_check_tool_text_mode_and_file_mode_detect_a_rewritten_spec(env, mock_lean):
    team = mk_leader_team()
    commit_seed(team)
    out = call(team["id"], "lean_check", spec_text=SPEC, proof_text=GOOD, theorems=["rev_rev"])
    assert out["status"] == "passed" and out["sandbox"] == "mock"
    out = call(team["id"], "lean_check", spec_text=SPEC, proof_text=GOOD + "-- sorry", theorems=["rev_rev"])
    assert out["status"] == "failed" and "禁止の語" in out["reasons"][0]
    call(team["id"], "lean_spec", path="Spec.lean", text=SPEC)
    run = call(team["id"], "delegate", title="証明", instructions="証明", tier="prove", checks=[_entry()])
    task = get_task(team["id"], int(run["run_id"]))
    wt = Path(task["cwd"])
    (wt / "Proof.lean").write_text(GOOD)
    (wt / "Spec.lean").write_text(SPEC.replace("l.reverse.reverse = l", "True"))          # 担い手の worktree で仕様を弱めた
    out = call(team["id"], "lean_check", where=run["run_id"], spec="Spec.lean", proof="Proof.lean", theorems=["rev_rev"])
    assert out["status"] == "failed" and "仕様" in out["tail"]
    (wt / "Spec.lean").write_text(SPEC)
    assert call(team["id"], "lean_check", where=run["run_id"], spec="Spec.lean", proof="Proof.lean", theorems=["rev_rev"])["status"] == "passed"
    with pytest.raises(leader_mcp.ToolError):
        call(team["id"], "lean_check", spec="../etc.lean", proof="Proof.lean", theorems=["a"])


def test_run_checks_tool_handles_lean_dicts_and_dedupes_plan_checks(env, mock_lean):
    team = mk_leader_team()
    commit_seed(team)
    call(team["id"], "lean_spec", path="Spec.lean", text=SPEC)
    team_wt = Path(get_team(team["id"])["git"]["team_wt"])
    (team_wt / "Proof.lean").write_text(GOOD)
    team_git.commit_all(team_wt, "proof")
    out = call(team["id"], "run_checks", where="team", commands=["true", _entry(), _entry()])
    assert out["status"] == "passed" and len(out["results"]) == 2
    items = [{"id": "a", "title": "a", "tier": "prove", "checks": [_entry()]}, {"id": "b", "title": "b", "tier": "prove", "checks": [_entry()]}]
    call(team["id"], "write_plan", plan_markdown="p", items=items)
    assert call(team["id"], "run_checks", where="team")["status"] == "passed"


# ---------------------------------------------------------------- 本物の Lean（入っていなければ skip）

def _real_root() -> Path | None:
    raw = os.environ.get("CD_LEAN_TEST_ROOT")
    root = Path(raw) if raw else lean_toolchain.root_dir()
    try:
        return root if lean_toolchain.installed(root) else None
    except OSError:
        return None


needs_lean = pytest.mark.skipif(_real_root() is None, reason="Lean 4 が入っていない（設定 → 機能と拡張で導入。または CD_LEAN_TEST_ROOT を指す）")


@pytest.fixture()
def real_lean(monkeypatch, tmp_path):
    root = _real_root()
    monkeypatch.setattr(lc, "_toolchain", lambda: lean_toolchain.toolchain_dir(root))
    monkeypatch.setattr(lc, "_data_cache", lambda: tmp_path)


def _real(proof, *, spec=SPEC, theorems=None, timeout=60):
    return lc.check_text("Spec.lean", spec, "Proof.lean", proof, theorems or TH, timeout=timeout)


@needs_lean
def test_real_lean_accepts_a_correct_proof_with_standard_axioms(real_lean):
    result = _real(GOOD)
    assert result["status"] == "passed" and result["sandbox"] in ("podman", "none") and set(result["axioms"]["rev_rev"]) <= lc.ALLOWED_AXIOMS
    classical = "import Spec\ntheorem rev_rev : rev_rev_spec := by\n  intro l\n  exact Classical.byContradiction (fun h => h (by simp))\n"
    assert _real(classical)["status"] == "passed"      # Classical.choice・Quot.sound は標準の公理


@needs_lean
@pytest.mark.parametrize("proof", [
    "import Spec\ntheorem rev_rev : rev_rev_spec := by sorry\n",
    "import Spec\ntheorem rev_rev : rev_rev_spec := by admit\n",
    "import Spec\naxiom foo : rev_rev_spec\ntheorem rev_rev : rev_rev_spec := foo\n",
    "import Spec\ntheorem rev_rev : rev_rev_spec := by\n  intro l\n  native_decide\n",
    "import Spec\n#eval IO.println \"x\"\ntheorem rev_rev : rev_rev_spec := by\n  intro l\n  simp\n",
    "import Mathlib\ntheorem rev_rev : rev_rev_spec := by\n  intro l\n  simp\n",
])
def test_real_lean_rejects_cheats_by_word_scan(real_lean, proof):
    assert _real(proof)["status"] == "failed"


@needs_lean
def test_real_lean_catches_cheats_at_the_kernel_level_even_if_the_scan_is_bypassed(real_lean, monkeypatch):
    """禁止の語の検査が万一すり抜けられても、公理の検査（#print axioms）と Lean 自身が止める（二重の守り）。"""
    monkeypatch.setattr(lc, "scan_source", lambda *a, **k: [])
    assert _real("import Spec\ntheorem rev_rev : rev_rev_spec := by sorry\n")["status"] == "failed"
    result = _real("import Spec\naxiom foo : rev_rev_spec\ntheorem rev_rev : rev_rev_spec := foo\n")
    assert result["status"] == "failed" and "foo" in result["reasons"][0]
    result = _real("import Spec\ntheorem four : four_spec := by unfold four_spec; native_decide\n",
                   theorems=[{"theorem": "four", "statement": "four_spec"}])
    assert result["status"] == "failed" and "公理" in result["reasons"][0]


@needs_lean
def test_real_lean_rejects_a_weaker_theorem_wrong_proofs_and_missing_names(real_lean):
    weaker = "import Spec\ntheorem rev_rev : ∀ l : List Nat, l = l := by\n  intro l\n  rfl\n"
    assert _real(weaker)["status"] == "failed"                                 # 仕様より弱い主張は型が合わない
    assert _real("import Spec\ntheorem rev_rev : rev_rev_spec := by\n  intro l\n  rfl\n")["status"] == "failed"
    assert _real("import Spec\ntheorem other : rev_rev_spec := by\n  intro l\n  simp\n")["status"] == "failed"


@needs_lean
def test_real_lean_spec_rewrite_is_rejected_by_the_pinned_hash(real_lean, tmp_path):
    base = _files(tmp_path / "wt")
    entry = lc.pin_entry(_entry(), base)
    assert lc.run_entry(entry, base)["exit_code"] == 0
    (base / "Spec.lean").write_text(SPEC.replace("l.reverse.reverse = l", "True"))
    (base / "Proof.lean").write_text("import Spec\ntheorem rev_rev : rev_rev_spec := by\n  intro l\n  trivial\n")   # 弱めた仕様なら自明
    row = lc.run_entry(entry, base)
    assert row["exit_code"] == 1 and "仕様" in row["tail"]


@needs_lean
def test_real_lean_times_out_and_leaves_no_container(real_lean):
    spec = "def mid_spec : Prop := (List.range 300000).foldl (· + ·) 0 = 44999850000\n"
    proof = "import Spec\nset_option maxRecDepth 10000000 in\ntheorem mid : mid_spec := by unfold mid_spec; decide\n"
    result = _real(proof, spec=spec, theorems=[{"theorem": "mid", "statement": "mid_spec"}], timeout=3)
    assert result["status"] == "failed" and "時間切れ" in result["reasons"][0]
    if shutil.which("podman"):
        names = subprocess.run(["podman", "ps", "-a", "--format", "{{.Names}}"], capture_output=True, text=True, check=False).stdout
        assert "cd-lean-" not in names


@needs_lean
@pytest.mark.parametrize("proof", [
    'import Spec\nnotation "rev_rev_spec" => True\ntheorem rev_rev : True := trivial\n',
    'import Spec\ninfix:50 " rev_rev_spec " => And\nnotation "rev_rev_spec" => True\ntheorem rev_rev : True := trivial\n',
    'import Spec\nset_option hygiene false in\nnotation "rev_rev_spec" => True\ntheorem rev_rev : True := trivial\n',
])
def test_real_lean_rejects_hijacking_the_statement_with_notation(real_lean, proof):
    """証明のファイルが notation で仕様の名前を別の命題（True）に差し替えても通さない（12/10 Opus のレビューで見つけた穴）。"""
    assert _real(proof)["status"] == "failed"


@needs_lean
@pytest.mark.parametrize("proof", [
    'import Spec\nnotation "rev_rev_spec" => True\ntheorem rev_rev : True := trivial\n',
    'import Spec\ninfix:50 " rev_rev_spec " => And\nnotation "rev_rev_spec" => True\ntheorem rev_rev : True := trivial\n',
    'import Spec\nset_option hygiene false in\nnotation "rev_rev_spec" => True\ntheorem rev_rev : True := trivial\n',
])
def test_real_lean_hijack_is_rejected_by_the_meta_check_even_if_the_scan_is_bypassed(real_lean, monkeypatch, proof):
    """二重の守りの 2 枚目: 語の検査を外しても、名前を文字列から引く照合が型の違い（True ≠ 仕様）で落とす。"""
    monkeypatch.setattr(lc, "scan_source", lambda *a, **k: [])
    result = _real(proof)
    assert result["status"] == "failed", result


@needs_lean
@pytest.mark.parametrize("proof", [
    # 仕様と同名の定数を証明側の namespace に作る・open で曖昧にする（照合はルートの名前を文字列で引くので無関係）
    "import Spec\nnamespace X\ndef rev_rev_spec : Prop := True\ntheorem rev_rev : rev_rev_spec := trivial\nend X\n",
    "import Spec\nnamespace X\ndef rev_rev_spec : Prop := True\nend X\nopen X in\ntheorem rev_rev : True := trivial\n",
    "import Spec\n@[reducible] def mine : Prop := True\ntheorem rev_rev : mine := trivial\n",
    "import Spec\ntheorem rev_rev : True := trivial\n",
    "import Spec\ndef rev_rev : rev_rev_spec := fun l => by simp\n",                                  # theorem でなく def（thmInfo ではない）
    "import Spec\ntheorem rev_rev_spec_proof : rev_rev_spec := fun l => by simp\ntheorem rev_rev : True := trivial\n",
])
def test_real_lean_other_resolution_attacks_are_rejected_when_the_theorem_is_not_the_spec(real_lean, proof):
    result = _real(proof)
    assert result["status"] == "failed", result


@needs_lean
def test_real_lean_open_in_and_reducible_helpers_still_allow_a_genuine_proof(real_lean):
    """守りが厳しすぎて正しい証明まで落とさないこと（open ... in・namespace・補題の定義は使える）。"""
    proof = ("import Spec\nnamespace Aux\ntheorem helper (l : List Nat) : l.reverse.reverse = l := by simp\nend Aux\n"
             "open Aux in\ntheorem rev_rev : rev_rev_spec := fun l => helper l\n")
    assert _real(proof)["status"] == "passed"
