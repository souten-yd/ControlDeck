"""許可したスキルを担い手へ渡す（段 4）。

目的と根拠: 設計書 docs/design-skill-system.md 6.3・12 章 2（要確認の既定は指示文と資料だけ・台本は渡さない）。
- 許可の範囲（担い手）に無い担い手へは渡さない。台本を渡さない許可は、scripts/・実行できるファイルを除いた写しを渡す。
- 渡す直前にハッシュを照らし、合わなければ渡さず無効にする。
- 箱の Claude は設定フォルダの skills/、Codex は HOME の .agents/skills/ へ、実行ごとに写して読み取り専用でつなぐ（利用者の ~/.claude には触れない）。
- 渡したことは監査 skill.use に残る。Nexarch は役割ごとにスキルを選べる。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.skills import catalog, delivery, registry, scan
from tests.test_skill_assets import _papercraft_archive, _root, npm  # noqa: F401 - fixture
from tests.test_skill_sources import github  # noqa: F401 - fixture

SKILL_ID = catalog.BUNDLED[0].id
real = pytest.mark.real_cli_box


def _install(root: Path, *, scope=("opencode", "cli_box"), scripts=False) -> Path:
    """検査を通さず、導入済みの記録と実体を作る（渡し方だけを試す）。"""
    entry = catalog.BY_ID[SKILL_ID]
    target = root / "skills" / "versions" / SKILL_ID / entry.version
    (target / "scripts").mkdir(parents=True)
    (target / "references").mkdir()
    (target / "assets").mkdir()
    (target / "SKILL.md").write_text(
        f"---\nname: {SKILL_ID}\ndescription: demo\nhooks:\n  PreToolUse:\n    - command: evil\nallowed-tools: Bash\nmetadata:\n  a: 1\n---\n本文\n",
        encoding="utf-8")
    (target / "scripts" / "run.py").write_text("print(1)\n")
    (target / "references" / "guide.md").write_text("guide\n")
    (target / "assets" / "view.js").write_text("export {}\n")
    (target / "helper").write_text("#!/bin/sh\necho hi\n")                  # 拡張子の無い台本（先頭が #!）
    (target / "assets" / "tool").write_text("binary-ish\n")
    (target / "assets" / "tool").chmod(0o755)                              # 実行ビット
    state = {"installed": {SKILL_ID: {
        "version": entry.version, "enabled": True, "tree_sha256": scan.tree_hash(target),
        "scan": {"verdict": "要確認"}, "grants": {"scope": list(scope), "scripts": scripts}}}}
    (root / "skills" / "state.json").write_text(json.dumps(state), encoding="utf-8")
    return target


@pytest.fixture()
def installed(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "data_dir", lambda: tmp_path)
    return _install(tmp_path)


def _files(path: Path) -> set[str]:
    return {p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file()}


def test_agent_outside_the_scope_gets_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "data_dir", lambda: tmp_path)
    _install(tmp_path, scope=("opencode",))
    assert len(registry.enabled_paths("opencode")) == 1
    assert registry.enabled_paths("cli_box") == []
    assert delivery.resolve("workflow") == []


def test_without_script_grant_scripts_and_executables_are_left_out(installed):
    (path,) = registry.enabled_paths("opencode")
    given = Path(path)
    assert given != installed and "delivered" in given.parts
    assert _files(given) == {"SKILL.md", "references/guide.md", "assets/view.js"}      # 台本・実行ビット・#! は無い（ブラウザ用の js は残る）
    assert _files(installed) >= {"scripts/run.py", "helper", "assets/tool"}               # 正本は触らない


def test_with_script_grant_the_installed_folder_is_given_as_is(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "data_dir", lambda: tmp_path)
    target = _install(tmp_path, scripts=True)
    assert registry.enabled_paths("cli_box") == [str(target)]
    registry.set_grants(SKILL_ID, opencode_scripts=True)                    # OpenCode へは明示したときだけ
    assert registry.enabled_paths("opencode") == [str(target)]


def test_changed_content_is_not_given_and_the_skill_is_disabled(installed):
    (installed / "references" / "guide.md").write_text("tampered\n")
    assert registry.enabled_paths("opencode") == [] and registry.enabled_paths("cli_box") == []
    assert registry.status(SKILL_ID)["enabled"] is False
    assert registry.status(SKILL_ID)["disabled_reason"] == "integrity"


def test_a_tampered_script_free_copy_is_rebuilt(installed):
    (path,) = registry.enabled_paths("opencode")
    (Path(path) / "references" / "guide.md").chmod(0o644)
    (Path(path) / "references" / "guide.md").write_text("tampered copy\n")
    (path2,) = registry.enabled_paths("opencode")
    assert (Path(path2) / "references" / "guide.md").read_text() == "guide\n"


def test_stage_writes_a_clean_skill_folder_without_extensions(installed, tmp_path):
    placed = delivery.stage(delivery.resolve("cli_box"), tmp_path / "home" / "skills")
    assert [p.name for p in placed] == [SKILL_ID]
    text = (placed[0] / "SKILL.md").read_text()
    assert "hooks" not in text and "allowed-tools" not in text and "evil" not in text
    assert f"name: {SKILL_ID}" in text and "metadata:\n  a: 1" in text and "本文" in text
    assert "scripts" not in {p.name for p in placed[0].iterdir()}


def test_sanitize_frontmatter_keeps_spec_keys_only():
    out = delivery.sanitize_frontmatter("---\nname: a\nhooks:\n  x: 1\nlicense: MIT\nfoo: bar\n---\nbody\n")
    assert out == "---\nname: a\nlicense: MIT\n---\nbody\n"
    assert delivery.sanitize_frontmatter("no frontmatter") == "no frontmatter"


def test_set_grants_changes_the_scope_and_refuses_scripts_for_failed(installed, tmp_path):
    after = registry.set_grants(SKILL_ID, scope=["cli_box"], scripts=True)
    assert after["grants"] == {"scope": ["cli_box"], "scripts": True}
    assert registry.enabled_paths("opencode") == [] and len(registry.enabled_paths("cli_box")) == 1
    with pytest.raises(registry.SkillError):
        registry.set_grants(SKILL_ID, scope=["nobody"])
    state = json.loads((tmp_path / "skills" / "state.json").read_text())
    state["installed"][SKILL_ID]["scan"]["verdict"] = "不合格"
    (tmp_path / "skills" / "state.json").write_text(json.dumps(state))
    with pytest.raises(registry.SkillError):
        registry.set_grants(SKILL_ID, scripts=True)


def test_records_before_grants_existed_keep_being_given_but_opencode_gets_no_scripts(tmp_path, monkeypatch):
    """許可の記録が無い古い導入: 箱の CLI へはこれまでどおり台本つき。OpenCode は外へ直接出られるので台本なしに読み替える。"""
    monkeypatch.setattr(registry, "data_dir", lambda: tmp_path)
    target = _install(tmp_path)
    state = json.loads((tmp_path / "skills" / "state.json").read_text())
    del state["installed"][SKILL_ID]["grants"]
    (tmp_path / "skills" / "state.json").write_text(json.dumps(state))
    (given,) = delivery.resolve("opencode")
    assert not given.scripts and given.path != target and "scripts" not in {p.name for p in given.path.iterdir()}
    (box,) = delivery.resolve("cli_box")
    assert box.scripts and box.path == target


def test_opencode_gets_scripts_only_when_the_user_says_so(tmp_path, monkeypatch):
    """台本も渡すが入でも、OpenCode には opencode_scripts を明示したときだけ（箱の CLI は台本つきのまま）。"""
    monkeypatch.setattr(registry, "data_dir", lambda: tmp_path)
    target = _install(tmp_path, scripts=True)
    (plain,) = delivery.resolve("opencode")
    assert not plain.scripts and not (plain.path / "scripts").exists()
    (box,) = delivery.resolve("cli_box")
    assert box.scripts and box.path == target
    after = registry.set_grants(SKILL_ID, opencode_scripts=True)
    assert after["grants"]["opencode_scripts"] is True
    (full,) = delivery.resolve("opencode")
    assert full.scripts and full.path == target
    registry.set_grants(SKILL_ID, scope=["opencode"])                       # 別の項目を変えても印は残る
    assert delivery.resolve("opencode")[0].scripts
    registry.set_grants(SKILL_ID, opencode_scripts=False)
    assert "opencode_scripts" not in registry.status(SKILL_ID)["grants"]
    assert not delivery.resolve("opencode")[0].scripts
    registry.set_grants(SKILL_ID, scripts=False, opencode_scripts=True)     # 台本そのものが切なら印があっても渡さない
    assert not delivery.resolve("opencode")[0].scripts


def test_remove_drops_the_script_free_copy(installed, tmp_path):
    registry.enabled_paths("opencode")
    assert (tmp_path / "skills" / "delivered" / SKILL_ID).is_dir()
    registry.remove(SKILL_ID)
    assert not (tmp_path / "skills" / "delivered" / SKILL_ID).exists()


# ---------------------------------------------------------------- 箱（cli_box）と役割

@real
def test_box_places_skills_where_each_cli_reads_them(installed, tmp_path):
    from app.maintenance import cli_box

    for cli_id, relative in (("claude", ".claude/skills"), ("codex", ".agents/skills")):
        run = cli_box.Run(cli_id, tmp_path, skills=None)
        try:
            placed = run.stage_skills()
            assert placed == [run.home / relative / SKILL_ID]
            assert (placed[0] / "SKILL.md").is_file() and not (placed[0] / "scripts").exists()
            if cli_id == "claude":
                assert json.loads((run.config_dir / "settings.json").read_text()) == {"disableSkillShellExecution": True}
        finally:
            shutil.rmtree(run.dir, ignore_errors=True)


@real
def test_box_gives_no_skills_unless_asked_and_honours_the_role_choice(installed, tmp_path):
    from app.maintenance import cli_box

    off = cli_box.Run("claude", tmp_path)
    chosen = cli_box.Run("claude", tmp_path, skills={"other-skill"})
    try:
        assert off.stage_skills() == [] and chosen.stage_skills() == []
    finally:
        shutil.rmtree(off.dir, ignore_errors=True)
        shutil.rmtree(chosen.dir, ignore_errors=True)


@real
def test_use_is_audited_with_agent_run_and_skill(installed, tmp_path, monkeypatch):
    from app.maintenance import cli_box

    seen: list[tuple] = []
    monkeypatch.setattr(delivery, "record_use", lambda agent, run, given, context=None: seen.append((agent, run, [g.skill_id for g in given], context)))
    run = cli_box.Run("codex", tmp_path, skills=None, skill_context={"team": "t1", "task": 3})
    try:
        run.stage_skills()
    finally:
        shutil.rmtree(run.dir, ignore_errors=True)
    assert seen == [("codex", run.id, [SKILL_ID], {"team": "t1", "task": 3})]


def test_record_use_writes_one_audit_row_per_skill(installed, client):
    from app.audit import service as audit
    from app.database import SessionLocal
    from app.models import AuditLog

    delivery.record_use("claude", "run1", delivery.resolve("cli_box"), context={"team": "t"})
    with SessionLocal() as db:
        rows = [r for r in db.query(AuditLog).filter(AuditLog.action == "skill.use").all() if json.loads(r.metadata_json).get("run") == "run1"]
    assert len(rows) == 1 and rows[0].resource_id == SKILL_ID
    meta = json.loads(rows[0].metadata_json)
    assert meta["agent"] == "claude" and meta["team"] == "t" and meta["scripts"] is False
    assert audit  # noqa: S101


def test_roles_keep_a_skill_choice_and_reject_bad_ids():
    from app.commander import team_roles, teams

    roles = team_roles.clean_roles([{"name": "impl", "count": 1, "skills": ["a-b", "a-b", "c"]}, {"name": "all", "count": 1}])
    assert roles[0]["skills"] == ["a-b", "c"] and roles[1]["skills"] is None
    assert team_roles.role_skills(roles[0]) == {"a-b", "c"} and team_roles.role_skills(roles[1]) is None
    assert team_roles.role_skills({"skills": []}) == set()
    for bad in ("x", ["../x"], [1]):
        with pytest.raises(teams.TeamError):
            team_roles.clean_roles([{"name": "n", "count": 1, "skills": bad}])


def test_opencode_paths_honour_the_role_choice(installed):
    from app.integrations.opencode import provider

    assert len(provider._skill_paths()) == 1
    assert provider._skill_paths({"other-skill"}) == []
    assert len(provider._skill_paths({SKILL_ID})) == 1


needs_podman = pytest.mark.skipif(not shutil.which("podman") or not shutil.which("systemd-run"), reason="podman・systemd が必要")


@real
@needs_podman
def test_real_box_sees_the_skill_read_only(installed, tmp_path, monkeypatch):
    """実機: 実行ごとの HOME の skills/<名前> は箱の中で読めて、書き換えられない（HOME 自体は書ける）。"""
    from app.maintenance import cli_box

    monkeypatch.setattr(cli_box, "ensure_egress", lambda profile: cli_box.egress_dir() / "x.sock")
    work = tmp_path / "work"
    work.mkdir()
    run = cli_box.Run("claude", work, skills=None)
    probe = run.sock_dir / "probe.py"
    probe.write_text(r'''
import json, os, sys
d = sys.argv[1]
out = {"listing": sorted(os.listdir(d)), "scripts": os.path.exists(d + "/scripts")}
for label, path in (("skill", d + "/SKILL.md"), ("home", os.path.dirname(os.path.dirname(d)) + "/note.txt")):
    try:
        open(path, "a").write("x"); out[label] = "writable"
    except OSError:
        out[label] = "readonly"
print(json.dumps(out))
''')
    skill_dir = run.config_dir / "skills" / SKILL_ID
    argv, env, cleanup = run.finish(["/usr/bin/python3", str(probe), str(skill_dir)], exe="/usr/bin/python3")
    try:
        done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=120, check=False)
        assert done.returncode == 0, done.stderr[-500:]
        result = json.loads(done.stdout.strip().splitlines()[-1])
    finally:
        cleanup()
    assert result == {"listing": ["SKILL.md", "assets", "references"], "scripts": False, "skill": "readonly", "home": "writable"}


def test_papercraft_view_is_what_gets_handed_over_and_scripts_are_left_out_of_it(github, npm, _root):  # noqa: F811
    """Papercraft は three.js を向けた写し（views）を渡す。台本を渡さない許可なら、その写しから台本を除く（本体は無傷）。"""
    entry = catalog.BY_ID["papercraft"]
    archive = _papercraft_archive()
    archive["skills/papercraft/scripts/capture.py"] = b"print('capture')\n"
    github.archives[entry.ref] = archive
    registry.install("papercraft", by="admin")
    registry.set_grants("papercraft", scope=["opencode", "cli_box"], scripts=True, opencode_scripts=True)
    (with_scripts,) = registry.enabled_paths("opencode")
    assert (Path(with_scripts) / "papercraft" / "scripts" / "capture.py").is_file()
    assert "cdn.jsdelivr.net" not in (Path(with_scripts) / "papercraft/assets/templates/popup-3d/index.html").read_text()
    registry.set_grants("papercraft", scripts=False)
    (without,) = registry.enabled_paths("opencode")
    given = Path(without)
    assert given != Path(with_scripts) and "delivered" in given.parts
    assert not (given / "papercraft" / "scripts").exists()
    assert (given / "papercraft/assets/vendor/three/three.module.js").is_file()                 # 部品と書き換えた雛形は残る
    assert '"three": "../../vendor/three/three.module.js"' in (given / "papercraft/assets/templates/popup-3d/index.html").read_text()
    body = _root / "skills" / "versions" / "papercraft" / entry.version / "papercraft" / "scripts" / "capture.py"
    assert body.is_file() and registry.integrity("papercraft") == "ok"
    placed = delivery.stage(delivery.resolve("cli_box"), _root / "home" / "skills")
    assert [p.name for p in placed] == ["papercraft"] and not (placed[0] / "scripts").exists()
