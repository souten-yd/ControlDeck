"""スキルの台帳の向き先（skills/ledger.py）の試験。Noesis は模擬（hub_link.call を差し替える）。

目的: ①フラグが無い・local の間は今までの state.json のまま（既定は今のまま） ②移行は dry-run が既定で何も書かず、apply で写して照合し、フラグは変えない
③switch で noesis へ向きを変えると state.json は退避され（消えない）、読み書きは台帳へ向く。local へ戻すと台帳の中身が state.json へ戻る ④Noesis が止まっていても、読みは写しで続き、書き換え（導入など）は
ファイルを動かす前に断る。ただし停止スイッチと「無効にする」は手元に先に書いて効かせ、届いたら台帳へ写す（守りを弱めない） ⑤使った記録は noesis のときだけ送り箱へ入る。
根拠: docs/PLAN-board-and-skills.md の 3.4・10 の 7（Noesis が長く止まっても今のスキルは使い続け、新しい導入だけ止める）・利用者の決定（台帳は Noesis の中・移したら独自の台帳は消す）2026-12-03/05。
"""
from __future__ import annotations

import json

import pytest

from app.news import hub_link
from app.skills import catalog, ledger, registry


class FakeNoesis:
    def __init__(self):
        self.sections = {s: {} for s in (*ledger.SECTIONS, "kill_switch")}
        self.rev = 0
        self.up = True
        self.calls = []

    def __call__(self, method, path, json_body=None, timeout=None, **kw):
        self.calls.append((method, path))
        if not self.up:
            raise hub_link.HubError("届きません", 0)
        if path == "/skills/ledger/state" and method == "GET":
            return {"rev": self.rev, "sections": json.loads(json.dumps(self.sections)), "migrated": None}
        if path == "/skills/ledger/state" and method == "PUT":
            if json_body["base_rev"] != self.rev:
                raise hub_link.HubError("[stale_rev] ずれ", 409)
            for sec, items in json_body["changes"].items():
                for k, v in items.items():
                    if v is None:
                        self.sections[sec].pop(k, None)
                    else:
                        self.sections[sec][k] = v
            self.rev += 1
            return {"rev": self.rev, "changed": 1}
        if path == "/skills/ledger/migrate":
            assert ledger.digest_of(json_body["state"]) == json_body["digest"]
            self.sections = json.loads(json.dumps(json_body["state"]))
            self.rev += 1
            return {"status": "migrated"}
        raise AssertionError(path)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "data_dir", lambda: tmp_path)
    fake = FakeNoesis()
    monkeypatch.setattr(hub_link, "call", fake)
    monkeypatch.setattr(hub_link, "ready", lambda state=None: True)
    ledger._cache.update(at=0.0, state=None, rev=None, down_until=0.0)
    monkeypatch.setattr(ledger, "READ_TTL", 0.0)
    from app.board import outbox
    monkeypatch.setattr(outbox, "data_dir", lambda: tmp_path)
    outbox.forget()
    yield tmp_path, fake
    outbox.forget()


def bundled() -> str:
    return catalog.BUNDLED[0].id


def test_default_is_local_and_state_json_unchanged(env):
    # 目的: フラグが無い間は今までどおり（Noesis へ一切通信しない）
    root, fake = env
    assert ledger.mode() == "local"
    registry.install(bundled())
    assert (root / "skills" / "state.json").exists()
    assert fake.calls == []


def test_migrate_dry_run_then_apply_then_switch_and_back(env):
    # 目的: dry-run は書かず、apply は写して照合しフラグは local のまま、switch で向きが変わり state.json は退避、local へ戻すと台帳の中身が state.json へ戻る
    root, fake = env
    registry.install(bundled())
    before = json.loads((root / "skills" / "state.json").read_text())
    plan = ledger.migrate()
    assert plan["status"] == "dry-run" and fake.rev == 0
    with pytest.raises(ledger.LedgerError):
        ledger.switch("noesis")      # 写す前は切り替えられない
    res = ledger.migrate(apply=True)
    assert res["verified"] and ledger.mode() == "local" and fake.rev == 1
    ledger.switch("noesis")
    assert ledger.mode() == "noesis" and not (root / "skills" / "state.json").exists() and (root / "skills" / "state.json.migrated").exists()
    assert registry.status(bundled())["installed"] is True      # 台帳から読む
    registry.set_enabled(bundled(), False)      # 書くのは台帳（PUT）
    assert fake.sections["installed"][bundled()]["enabled"] is False
    ledger.switch("local")
    back = json.loads((root / "skills" / "state.json").read_text())
    assert back["installed"][bundled()]["enabled"] is False and back["installed"][bundled()]["tree_sha256"] == before["installed"][bundled()]["tree_sha256"]


def test_finalize_removes_backup_only(env):
    # 目的: 退避した古い state.json は finalize まで残り、finalize で初めて消える（独自の台帳を残さない）
    root, fake = env
    registry.install(bundled())
    ledger.migrate(apply=True)
    ledger.switch("noesis")
    assert (root / "skills" / "state.json.migrated").exists()
    assert ledger.finalize()["removed"] == ["state.json.migrated"]
    assert not (root / "skills" / "state.json.migrated").exists()


def test_noesis_down_reads_continue_but_changes_refused_before_touching_files(env):
    # 目的: Noesis が止まっても今のスキルは使い続ける（読み）。新しい導入は、ファイルを動かす前に断る
    root, fake = env
    ids = [e.id for e in catalog.BUNDLED]
    registry.install(ids[0])
    ledger.migrate(apply=True)
    ledger.switch("noesis")
    assert len(registry.enabled_paths()) == 1
    fake.up = False
    ledger._cache.update(at=0.0, state=None, down_until=0.0)
    assert len(registry.enabled_paths()) == 1      # 写しで続く
    other = ids[1] if len(ids) > 1 else ids[0]
    with pytest.raises(registry.SkillError):
        registry.install(other) if other != ids[0] else registry.set_enabled(ids[0], True)
    if other != ids[0]:
        assert not (root / "skills" / "versions" / other).exists()


def test_kill_switch_and_auto_disable_work_offline_and_sync_later(env):
    # 目的: 守りを強める書き込み（停止スイッチ・無効化）は、台帳に届かなくても手元で先に効き、届いたら台帳へ写る
    root, fake = env
    registry.install(bundled())
    ledger.migrate(apply=True)
    ledger.switch("noesis")
    fake.up = False
    ledger._cache.update(at=0.0, state=None, down_until=0.0)
    registry.set_kill_switch(True, "t")
    assert registry.kill_switch()["on"] is True      # 手元の上書きが効く
    registry._auto_disable(bundled(), "integrity")
    assert registry.status(bundled())["enabled"] is False
    fake.up = True
    ledger._cache.update(at=0.0, state=None, down_until=0.0)
    registry.set_kill_switch(True, "t")      # 次の書き込みで台帳へ写る
    assert fake.sections["kill_switch"]["global"]["on"] is True
    assert fake.sections["installed"][bundled()]["enabled"] is False
    assert not (root / "skills" / "ledger-overlay.json").exists()


def test_use_records_only_in_noesis_mode_and_through_outbox(env):
    # 目的: 使った記録は noesis のときだけ板の skill_use として送り箱へ入る（local では何もしない）
    from app.board import outbox
    from app.skills.delivery import Delivered
    root, fake = env
    registry.install(bundled())
    d = [Delivered(bundled(), root, False, "a" * 64, "")]
    ledger.record_use("opencode", "run1", d)
    assert outbox.status()["pending"] == 0
    ledger.migrate(apply=True)
    ledger.switch("noesis")
    ledger.record_use("opencode", "run1", d)
    ledger.record_result("opencode", "run1", [bundled()], "blocked")
    assert outbox.status()["pending"] == 2
    rows = outbox._db().execute("SELECT body FROM posts ORDER BY seq").fetchall()
    first = json.loads(rows[0][0])
    assert first["kind"] == "skill_use" and first["sens"] == "public" and first["body"]["skill"] == bundled() and first["body"]["outcome"] == "delivered"
    assert json.loads(rows[1][0])["body"]["outcome"] == "blocked"
