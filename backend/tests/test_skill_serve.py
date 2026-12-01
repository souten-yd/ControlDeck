"""スキルを道具・差し込みで担い手へ渡す（段 6）。

目的と根拠: 設計書 docs/design-skill-system.md 6.3・11 章 段 6・12 章 5〜6。
- 許可の範囲に無い担い手には、目録にも本文にも資料にも出さない。
- 台本（scripts/・実行ビット・#!）は、台本を渡す許可があっても、目録の資料・skill_read のどちらにも出さない。
- 目録は件数＋最大 MAX_LIST 行。範囲外の相対パス・symlink は読ませない。
- 手元のフォルダから入れたスキルはクラウドのモデルへ出さない（ローカルのモデルだけ）。クラウドへ返す本文は守る資料の関所を通す。
- 本文・資料を返したときだけ監査 skill.use を残す。Workflow は選んだスキルの本文だけを差し込み、使えなければ止める。
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path

import pytest

from app.skills import catalog, deep_check, registry, serve
from tests.test_skill_delivery import SKILL_ID, _install

ALL = ("assistant", "mcp", "workflow")


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def installed(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "data_dir", lambda: tmp_path)
    return _install(tmp_path, scope=ALL, scripts=True)         # 台本を渡す許可があっても、道具は台本を出さない


def _as_folder(monkeypatch):
    entry = dataclasses.replace(catalog.BY_ID[SKILL_ID], source="folder")
    monkeypatch.setattr(registry, "all_entries", lambda: [entry])


def test_agent_outside_the_scope_gets_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "data_dir", lambda: tmp_path)
    _install(tmp_path, scope=("opencode", "assistant"))
    assert serve.has_any("assistant") and not serve.has_any("mcp") and not serve.has_any("workflow")
    assert serve.list_text("mcp", local=True)[0].startswith("使えるスキルはありません")
    with pytest.raises(serve.ServeError):
        run(serve.load_text("mcp", SKILL_ID, local=True))
    with pytest.raises(serve.ServeError):
        run(serve.read_text("workflow", SKILL_ID, "references/guide.md", local=True))
    with pytest.raises(serve.ServeError):
        run(serve.workflow_system_text([SKILL_ID], local=True))


def test_list_is_count_plus_capped_rows(installed, monkeypatch):
    text, info = serve.list_text("assistant", local=True)
    assert info["count"] == 1 and f"- {SKILL_ID}: demo" in text and text.startswith("使えるスキル 1 件")
    base = serve.items("assistant", local=True)[0]
    many = [dataclasses.replace(base, name=f"s{n}") for n in range(serve.MAX_LIST + 5)]
    monkeypatch.setattr(serve, "items", lambda agent, *, local, only=None: many)
    text, info = serve.list_text("assistant", local=True)
    assert info == {"count": serve.MAX_LIST + 5, "shown": serve.MAX_LIST}
    assert len([ln for ln in text.splitlines() if ln.startswith("- ")]) == serve.MAX_LIST and "ほか 5 件" in text
    assert serve.list_text("assistant", local=True, query="s24")[1]["count"] == 1


def test_load_gives_clean_body_and_no_script_in_resources(installed):
    text, info = run(serve.load_text("assistant", SKILL_ID, local=True))
    assert "本文" in text and "hooks" not in text and "allowed-tools" not in text and "evil" not in text
    assert "references/guide.md" in text and "assets/view.js" in text
    assert "scripts/run.py" not in text and "helper" not in text and "assets/tool" not in text
    assert info["skill"] == SKILL_ID


def test_read_gives_a_resource_but_never_scripts_or_outside_paths(installed, tmp_path):
    assert run(serve.read_text("mcp", SKILL_ID, "references/guide.md", local=True))[0] == "guide\n"
    for bad in ("scripts/run.py", "helper", "assets/tool"):          # 台本・#! で始まる・実行ビット
        with pytest.raises(serve.ServeError) as caught:
            run(serve.read_text("mcp", SKILL_ID, bad, local=True))
        assert caught.value.code == "script"
    for bad in ("../../state.json", "/etc/passwd", "references/../../x", "nothing.md", ""):
        with pytest.raises(serve.ServeError):
            run(serve.read_text("mcp", SKILL_ID, bad, local=True))
    (installed / "references" / "link.md").symlink_to(tmp_path / "skills" / "state.json")
    with pytest.raises(serve.ServeError):
        run(serve.read_text("mcp", SKILL_ID, "references/link.md", local=True))


def test_folder_skill_is_never_given_to_a_cloud_model(installed, monkeypatch):
    _as_folder(monkeypatch)
    assert serve.items("assistant", local=False) == [] and serve.list_text("assistant", local=False)[1]["count"] == 0
    with pytest.raises(serve.ServeError) as caught:
        run(serve.load_text("assistant", SKILL_ID, local=False))
    assert caught.value.code == "local_only"
    with pytest.raises(serve.ServeError) as caught:
        run(serve.workflow_system_text([SKILL_ID], local=False))
    assert caught.value.code == "local_only"
    assert run(serve.load_text("assistant", SKILL_ID, local=True))[1]["skill"] == SKILL_ID       # ローカルのモデルには渡せる
    assert "本文" in run(serve.workflow_system_text([SKILL_ID], local=True))


def test_cloud_body_passes_the_protected_material_gate(installed, monkeypatch):
    seen: list[list[str]] = []

    async def refuse(texts):
        seen.append(texts)
        raise deep_check.Refused("守る資料の写しを含む")

    monkeypatch.setattr(deep_check, "guard_outgoing", refuse)
    for call in (lambda: serve.load_text("mcp", SKILL_ID, local=False),
                 lambda: serve.read_text("mcp", SKILL_ID, "references/guide.md", local=False),
                 lambda: serve.workflow_system_text([SKILL_ID], local=False)):
        with pytest.raises(serve.ServeError) as caught:
            run(call())
        assert caught.value.code == "protected"
    assert len(seen) == 3
    run(serve.load_text("mcp", SKILL_ID, local=True))               # ローカルのモデルは関所を通さない
    assert len(seen) == 3


def test_use_is_audited_only_when_content_is_returned(installed, client):
    from app.database import SessionLocal
    from app.models import AuditLog

    def rows(tag):
        with SessionLocal() as db:
            return [json.loads(r.metadata_json) for r in db.query(AuditLog).filter(AuditLog.action == "skill.use").all()
                    if json.loads(r.metadata_json).get("run") == tag]

    serve.list_text("assistant", local=True)
    assert rows("conv:s6") == []                                     # 目録だけでは残さない
    run(serve.record("assistant", "conv:s6", SKILL_ID, local=True, tool="load"))
    (meta,) = rows("conv:s6")
    assert meta["agent"] == "assistant" and meta["tool"] == "load" and meta["scripts"] is False


def test_workflow_injects_only_the_selected_body(installed):
    text = run(serve.workflow_system_text([SKILL_ID], local=True))
    assert "本文" in text and "references/guide.md" not in text and "evil" not in text
    assert run(serve.workflow_system_text([], local=True)) == ""
    with pytest.raises(serve.ServeError) as caught:
        run(serve.workflow_system_text(["no-such-skill"], local=True))
    assert caught.value.code == "not_found"


def test_node_llm_adds_selected_skill_to_system(installed):
    from app.workflows import nodes

    out = run(nodes._with_skills("基本の指示", {"skills": [SKILL_ID]}, "http://127.0.0.1:1/v1", "m"))
    assert out.startswith("基本の指示") and "本文" in out
    assert run(nodes._with_skills("x", {}, "http://127.0.0.1:1/v1", "m")) == "x"
    with pytest.raises(nodes.NodeError) as caught:
        run(nodes._with_skills("x", {"skills": ["nope"]}, "http://127.0.0.1:1/v1", "m"))
    assert caught.value.code == "SKILL_UNAVAILABLE"
