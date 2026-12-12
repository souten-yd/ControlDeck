"""機器（M5）のセーブの保管と同期の口: app/companion/saves.py。

目的:
- 版の管理: base_rev が合えば rev+1、違えば 409（現在の rev・sha を返す）。同じ sha は何もしない。force は食い違いでも最新にする。
- 履歴: 直近 10 版だけ残し、古い束は消える。restore は前の版を新しい最新にし、前の最新は履歴に残る。
- 検査: 先頭 CDSV・ver=1・sha256 一致・64KB まで。app 名は [a-z0-9_-]{1,32}。パスは置き場の外へ出ない。
- 持ち主: 同じ持ち主の機器は同じセーブを見る。他の持ち主のセーブは機器にも画面にも見えない。
- 監査: companion.save.put・companion.save.restore を残す（no-op・409 は残さない）。
評価: API で確かめる（機器の鍵・ログインした持ち主）。
対象: api:PUT /api/v1/companion/device/saves/{app}, api:GET /api/v1/companion/device/saves, api:POST /api/v1/companion/saves/{app}/{rev}/restore, file:backend/app/companion/saves.py
根拠: 2026-12-12 利用者「セーブデータは SD や ControlDeck に送れるようにし、機器間で自動同期したい」。両方で遊んだときも
何も失わない（直近 10 版・画面から戻せる）ことと、他人のセーブに触れないことが要る。
"""
from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import select

from app.companion import saves
from app.database import SessionLocal
from app.models import AuditLog
from tests.conftest import CSRF_HEADERS
from tests.test_companion import _auth, _pair, _reset, _wipe  # noqa: F401  (autouse の _reset を使う)

API = "/api/v1/companion"


def bundle(tag: str = "a", size: int = 0) -> bytes:
    return b"CDSV\x01\x00\x00\x00" + tag.encode() + b"\x00" * size


def put(client, key, app, data, base_rev=0, force=False, sha=None):
    return client.put(f"{API}/device/saves/{app}?base_rev={base_rev}" + ("&force=1" if force else ""), content=data,
                      headers={**_auth(key), "X-Sha256": sha or hashlib.sha256(data).hexdigest(),
                               "Content-Type": "application/octet-stream"})


@pytest.fixture()
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(saves, "base", lambda: tmp_path / "saves")
    return tmp_path / "saves"


def _actions(name):
    with SessionLocal() as db:
        return [r for r in db.execute(select(AuditLog).where(AuditLog.action == name)).scalars()]


def test_put_conflict_noop_force_and_get(admin_client, store):
    key = _pair(admin_client)["key"]
    r = put(admin_client, key, "chaos", bundle("1"), 0)
    assert r.status_code == 200 and r.json() == {"rev": 1}
    r = put(admin_client, key, "chaos", bundle("2"), 0)           # 古い base_rev
    assert r.status_code == 409 and r.json()["rev"] == 1 and len(r.json()["sha256"]) == 64
    assert put(admin_client, key, "chaos", bundle("2"), 1).json() == {"rev": 2}
    assert put(admin_client, key, "chaos", bundle("2"), 0).json() == {"rev": 2}   # 同じ sha は何もしない（base_rev を問わない）
    assert put(admin_client, key, "chaos", bundle("3"), 0, force=True).json() == {"rev": 3}
    g = admin_client.get(f"{API}/device/saves/chaos/data", headers=_auth(key))
    assert g.content == bundle("3") and g.headers["x-save-rev"] == "3"
    assert g.headers["x-sha256"] == hashlib.sha256(bundle("3")).hexdigest()
    lst = admin_client.get(f"{API}/device/saves", headers=_auth(key)).json()["saves"]
    assert [(s["app"], s["rev"]) for s in lst] == [("chaos", 3)]
    assert {"sha256", "size", "updated_at", "device"} <= set(lst[0])
    assert len(_actions("companion.save.put")) == 3             # no-op と 409 は残さない
    assert admin_client.get(f"{API}/device/saves/none/data", headers=_auth(key)).status_code == 404


def test_keeps_only_last_ten_versions(admin_client, store):
    key = _pair(admin_client)["key"]
    for i in range(12):
        assert put(admin_client, key, "g", bundle(str(i)), i).json() == {"rev": i + 1}
    files = sorted(p.name for p in store.rglob("*.cdsv"))
    assert len(files) == 10 and "1.cdsv" not in files and "2.cdsv" not in files and "12.cdsv" in files
    hist = admin_client.get(f"{API}/saves").json()["saves"][0]["versions"]
    assert [v["rev"] for v in hist] == list(range(12, 2, -1))
    assert admin_client.get(f"{API}/saves/g/1").status_code == 404


def test_restore_makes_old_version_latest_and_keeps_previous(admin_client, store):
    key = _pair(admin_client)["key"]
    put(admin_client, key, "g", bundle("old"), 0)
    put(admin_client, key, "g", bundle("new"), 1)
    assert admin_client.get(f"{API}/saves/g/1").content == bundle("old")
    r = admin_client.post(f"{API}/saves/g/1/restore", headers=CSRF_HEADERS)
    assert r.status_code == 200 and r.json()["rev"] == 3 and r.json()["restored_from"] == 1
    assert admin_client.get(f"{API}/device/saves/g/data", headers=_auth(key)).content == bundle("old")
    assert admin_client.get(f"{API}/saves/g/2").content == bundle("new")       # 前の最新は履歴に残る
    assert len(_actions("companion.save.restore")) == 1
    assert admin_client.post(f"{API}/saves/g/99/restore", headers=CSRF_HEADERS).status_code == 404


@pytest.mark.parametrize("data,sha,code", [
    (b"XXXX\x01\x00\x00\x00", None, 400),                          # magic
    (b"CDSV\x02\x00\x00\x00", None, 400),                          # ver
    (b"CDSV\x01\x00\x00\x00", "0" * 64, 400),                      # sha 不一致
    (b"CDSV\x01\x00\x00\x00", "", 400),                            # sha 無し
    (b"CDSV\x01\x00\x00\x00" + b"\x00" * (64 * 1024), None, 413),  # 64KB 超
])
def test_bad_bundles_are_refused(admin_client, store, data, sha, code):
    key = _pair(admin_client)["key"]
    r = admin_client.put(f"{API}/device/saves/g?base_rev=0", content=data,
                         headers={**_auth(key), "X-Sha256": hashlib.sha256(data).hexdigest() if sha is None else sha})
    assert r.status_code == code
    assert not list(store.rglob("*.cdsv"))


def test_exactly_64kb_is_accepted(admin_client, store):
    key = _pair(admin_client)["key"]
    data = b"CDSV\x01\x00\x00\x00" + b"\x00" * (64 * 1024 - 8)
    assert put(admin_client, key, "g", data, 0).status_code == 200


@pytest.mark.parametrize("name", ["UPPER", "a" * 33, "a.b", "a b", "x%2e%2e"])
def test_bad_app_names_are_refused(admin_client, store, name):
    key = _pair(admin_client)["key"]
    assert put(admin_client, key, name, bundle(), 0).status_code == 400
    assert admin_client.get(f"{API}/device/saves/{name}/data", headers=_auth(key)).status_code == 400


def test_path_cannot_leave_the_store(store):
    from fastapi import HTTPException

    for owner in ("..", "a/b", ""):
        with pytest.raises(HTTPException):
            saves.put(owner, "g", bundle(), hashlib.sha256(bundle()).hexdigest(), 0, False, "d")


def test_other_owner_cannot_see_saves(admin_client, store):
    key = _pair(admin_client)["key"]
    put(admin_client, key, "g", bundle("mine"), 0)
    assert saves.list_latest("someone-else") == []
    with pytest.raises(Exception):
        saves.read("someone-else", "g")
    other = store / "someone-else" / "g"
    other.mkdir(parents=True)
    # 他の持ち主の置き場にだけ有る束は、この持ち主の一覧・取り出しに出ない
    saves.put("someone-else", "h", bundle("theirs"), hashlib.sha256(bundle("theirs")).hexdigest(), 0, False, "d")
    names = [s["app"] for s in admin_client.get(f"{API}/saves").json()["saves"]]
    assert names == ["g"]
    assert admin_client.get(f"{API}/saves/h/1").status_code == 404
