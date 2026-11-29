"""開発用の見本データ（app/devdata）。

目的: 本物の守るデータ（案件・アイデア・規格）を開発の環境へ入れず、架空の見本で特許・規格の機能を中身の入った状態で
動かせること。見本は決定的で、本番の data には入らず、本物の置き場を開かず、規格は本物と同じ入口（intake）を通ること。
根拠: 2026-11-29 利用者「秘密データがあると Claude や Codex が特許・規格の UI・コードを改善できない。ユーザーには全く負担がない状況に」。
自動投入は検証用インスタンス（CONTROL_DECK_ISOLATED=1）の起動時だけ。試験は空の data_dir を持つ子プロセスで確かめる（共有の試験用 data を汚さない）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]


def _env(tmp: Path, *, isolated: bool, data_dir: Path | None = None) -> dict:
    cfg = tmp / "config.yaml"
    cfg.write_text(f"data_dir: {data_dir or tmp / 'data'}\nserver:\n  host: 127.0.0.1\n  port: 18991\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CONTROL_DECK_")}
    env.update(CONTROL_DECK_CONFIG=str(cfg), CONTROL_DECK_DB_URL=f"sqlite:///{tmp / 't.db'}", PYTHONPATH=str(BACKEND))
    if isolated:
        env["CONTROL_DECK_ISOLATED"] = "1"
    return env


def _mk(base: Path, name: str) -> Path:
    path = base / name
    path.mkdir()
    return path


def _run(code: str, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=180)


SEED_AND_DUMP = """
import json
from app.bootstrap import init_db
init_db()
from app import devdata
from app.devdata import seed
summary = devdata.auto_seed()
from app.knowledge import standards, store, protection
from app.patents import store as p
out = {"summary": summary, "cases": [c["title"] for c in p.list_cases()],
       "standards": [(s["designation"], s["status"], s["storage"], s["ai_use"]) for s in standards.list_standards()],
       "collections": {c["collection"]: (c["documents"], protection.is_protected_collection(c["collection"]))
                       for c in store.list_collections()},
       "gazettes": [g["number"] for g in seed.public_gazettes()]}
print("JSON:" + json.dumps(out, ensure_ascii=False))
"""


def _dump(proc: subprocess.CompletedProcess) -> dict:
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(next(line for line in proc.stdout.splitlines() if line.startswith("JSON:"))[5:])


def test_auto_seed_fills_an_empty_isolated_instance_with_fictional_data(tmp_path):
    out = _dump(_run(SEED_AND_DUMP, _env(tmp_path, isolated=True)))
    assert out["summary"]["seeded"] is True
    assert len(out["cases"]) == 4 and all("架空" in t for t in out["cases"])
    assert len(out["gazettes"]) >= 20 and all("2099" in n for n in out["gazettes"])      # 実在の公報の番号ではない
    docs = out["collections"]
    assert docs["patent-sources"] == [24, False]                                          # 公開の公報は守らない
    assert docs["demo-own-ideas"][1] is True and docs["standards"][1] is True             # アイデア・規格は守る側
    names = {s[0]: s for s in out["standards"]}
    assert set(names) >= {"DEMO-STD 0001:2026", "DEMO-STD 0001:2020", "DEMO-STD 0004:2026"}
    assert names["DEMO-STD 0001:2020"][1] == "superseded"                                 # 版の入れ替わりも本物の道で動く
    assert names["DEMO-STD 0001:2026"][2:] == ["shared_server", "local_only"]             # 契約の許諾 → 判定の値
    assert names["DEMO-STD 0003:2026"][2:] == ["metadata_only", "prohibited"]             # 経路が未記録 → 閉じる


def test_seed_is_deterministic_and_idempotent(tmp_path):
    a = _dump(_run(SEED_AND_DUMP, _env(_mk(tmp_path, "a"), isolated=True)))
    again = _run(SEED_AND_DUMP, _env(tmp_path / "a", isolated=True))
    assert _dump(again)["summary"]["seeded"] is False                                     # 空でなければ何もしない
    b = _dump(_run(SEED_AND_DUMP, _env(_mk(tmp_path, "b"), isolated=True)))
    assert a["gazettes"] == b["gazettes"] and a["cases"] == b["cases"] and a["standards"] == b["standards"]   # 同じ種から同じデータ


def test_nothing_is_seeded_unless_isolated(tmp_path):
    out = _dump(_run(SEED_AND_DUMP, _env(tmp_path, isolated=False)))
    assert out["summary"] is None and out["cases"] == [] and out["standards"] == []


def test_production_data_dir_is_refused(tmp_path):
    """本番の data（リポジトリの隣の data・設定の既定）を指すときは、検証用の旗があっても何もしない・手動でも拒む。"""
    from app.devdata import guard

    repo_data = guard.cfg.REPO_ROOT.parent / "data"
    assert guard.is_production_data(repo_data) and guard.is_production_data(repo_data / "knowledge")
    assert guard.is_production_data(Path("/data1tb/ControlDeck/data"))
    assert not guard.is_production_data(tmp_path / "data")
    # 子プロセスで、data_dir が本番の置き場の設定なら auto_seed は何も書かず、seed_all は例外にする
    # （本番の data は作らない: 実際には存在しなくてもよい別名の置き場でなく、ガード関数の判定だけを確かめる）
    code = """
from app.devdata import guard, seed
from pathlib import Path
import app.config as cfg
cfg.get_config().data_dir = str(cfg.REPO_ROOT.parent / "data")
assert guard.is_production_data()
assert seed.auto_seed() is None
try:
    seed.seed_all()
except guard.ProductionDataError:
    print("JSON:" + '"refused"')
"""
    proc = _run(code, _env(tmp_path, isolated=True))
    assert proc.returncode == 0, proc.stderr[-1500:]
    assert 'JSON:"refused"' in proc.stdout


def test_generator_opens_no_path_outside_its_own_data_dir(tmp_path):
    """見本の生成が開くファイル・DB は、今の data_dir（と DB・Python 自身・設定）だけ。本番の data は開かない。"""
    code = """
import builtins, json, sqlite3
opened = []
_open, _connect = builtins.open, sqlite3.connect
def spy_open(file, *a, **k):
    opened.append(str(file)); return _open(file, *a, **k)
def spy_connect(database, *a, **k):
    opened.append(str(database)); return _connect(database, *a, **k)
builtins.open, sqlite3.connect = spy_open, spy_connect
from app.bootstrap import init_db
init_db()
from app import devdata
devdata.auto_seed()
print("JSON:" + json.dumps(sorted(set(opened))))
"""
    proc = _run(code, _env(tmp_path, isolated=True))
    assert proc.returncode == 0, proc.stderr[-1500:]
    opened = json.loads(next(l for l in proc.stdout.splitlines() if l.startswith("JSON:"))[5:])
    data = str(tmp_path)
    risky = [p for p in opened if p.startswith("/") and "/data1tb/ControlDeck/data" in p]
    assert not risky and any(p.startswith(data) for p in opened)


def test_conversations_include_a_locked_one_owned_by_the_user(client, admin_client):
    from app.database import SessionLocal
    from app.devdata import seed_conversations
    from app.models import Conversation, User
    from sqlalchemy import select

    with SessionLocal() as db:
        user = db.execute(select(User)).scalars().first()
    assert seed_conversations(user.id) == 2
    assert seed_conversations(user.id) == 0                                               # 2 回目は増やさない
    with SessionLocal() as db:
        mine = db.execute(select(Conversation).where(Conversation.owner_user_id == user.id,
                                                      Conversation.title.like("見本:%"))).scalars().all()
    assert sorted(c.confidential_at is not None for c in mine) == [False, True]
