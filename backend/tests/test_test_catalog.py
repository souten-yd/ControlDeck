"""テストの目録の決まりを守らせる。

目的: 新しいテストファイルに「何を・なぜ確かめるか」（目的と根拠）を書かせ、docs/test-catalog.md から
重複を探せるようにする。根拠: 2026-11-17 の利用者の決まり（同じ項目を確かめるテストを増やさず、
目録を元に統廃合する）。目的の書かれていない既存のファイルは下の一覧にだけ残し、一覧は減らす一方にする。
"""
import ast
from pathlib import Path

TESTS = Path(__file__).parent

# 目的（ファイル冒頭の docstring）が未記入の既存ファイル。書いたら一覧から消す（新しく足さない）。
LEGACY_WITHOUT_PURPOSE = {
    "test_addon_agent_mcp.py",
    "test_runtime_policy.py",
    "test_session_lifetime.py",
    "test_systemd_unit.py",
    "test_terminal_automation.py",
    "test_terminals.py",
    "test_workflows.py",
}


def _purpose(path: Path) -> str:
    return (ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or "").strip()


def test_every_new_test_file_states_its_purpose():
    missing = {p.name for p in TESTS.glob("test_*.py") if not _purpose(p)}
    new = sorted(missing - LEGACY_WITHOUT_PURPOSE)
    assert not new, f"テストファイルの冒頭に目的と根拠の docstring を書いてください: {new}"


def test_legacy_list_only_shrinks():
    """目的を書いた（または消した）ファイルは一覧から外す。一覧に残ったままだと、次に未記入へ戻っても気づけない。"""
    stale = sorted(name for name in LEGACY_WITHOUT_PURPOSE
                   if not (TESTS / name).exists() or _purpose(TESTS / name))
    assert not stale, f"LEGACY_WITHOUT_PURPOSE から外してください: {stale}"


def test_catalog_renders():
    from app.maintenance.test_catalog import render

    text = render()
    assert text.startswith("# テストの目録") and "test_test_catalog.py" in text
