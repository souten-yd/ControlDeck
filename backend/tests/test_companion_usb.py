"""USB でつないだ M5 の機器への設定の書き込み: app/companion/usb.py と /companion/usb*。

目的:
- 家の Wi-Fi は 1 回だけ預かる。パスワードは暗号化してファイルに置き（平文で残さない・0600）、API は返さない。
- 書き込み: 番号なしで鍵を作り、ランチャーへ `prov {json}` で Wi-Fi・住所・鍵を送り、`prov test` の結果を利用者の言葉で返す。
- 予備（2 つめ）の Wi-Fi: 保存・暗号化・API で返さない（有無だけ）。prov に ssid2/pass2 を載せ、空で消す（"ssid2":""）。
  一度も設定していなければキーを送らない（機器は今の値を保つ）。古いランチャー（返事に ssid2 が無い）でも登録は失敗にしない。
- 守り: ランチャーが答えない機器・別のプログラムが開いている口には書かない。書けなかったら作った鍵は取り消す。管理者だけ。
- つながらない理由の言葉: reason 15（鍵の交換の時間切れ）を「パスワードが違います」と言い切らない。ランチャーが返す
  同名の AP の数・最も強い電波・認証方式で、同名の別の AP・弱い電波・WPA3 だけを言い分ける（2026-12-06 の StopWatch は、
  正しいパスワードのまま 15 が続いた）。
評価: 擬似端末（pty）でランチャーの返事をまねて API を通す。実機（StopWatch・CoreS3）は PR に記録。
対象: route:companion-usb-provision, file:backend/app/companion/usb.py
根拠: 2026-12-06 利用者「M5 ランチャーは、わざわざ設定したり Wi-Fi 設定するのめんどい。ControlDeck に登録したら Wi-Fi で
ダウンロードできるのであればそっちをやりたい」。Wi-Fi は ControlDeck に預けてよい（同日の回答）。
"""
from __future__ import annotations

import json
import os
import stat
import threading

import pytest
from sqlalchemy import select

from app.companion import usb
from app.config import data_dir
from app.database import SessionLocal
from app.models import CompanionDevice
from tests.conftest import CSRF_HEADERS


class FakeLauncher:
    """擬似端末の向こうでランチャーの返事をまねる。"""

    def __init__(self, test_reply: dict | None = None, launcher: bool = True, secondary_aware: bool = True) -> None:
        self.secondary_aware = secondary_aware
        self.master, slave = os.openpty()
        self.path = os.ttyname(slave)
        self._slave = slave
        self.got: list[str] = []
        self.test_reply = test_reply or {"ok": 1, "ip": "10.0.0.9", "rssi": -50, "apps": 3}
        self.launcher = launcher
        self._stop = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        buf = b""
        while not self._stop:
            try:
                chunk = os.read(self.master, 4096)
            except OSError:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                text = line.decode().strip()
                self.got.append(text)
                if not self.launcher:
                    continue
                if text == "ver":
                    reply = "launcher 0.3.1 reset=usb heap=1 psram=2"
                elif text.startswith("prov {"):
                    body = json.loads(text[5:])
                    reply = {"ok": 1, "ssid": body["ssid"], "url": body["url"], "key": 1, "name": body["name"]}
                    if self.secondary_aware:   # 古いランチャーは ssid2 を返事に入れない
                        reply["ssid2"] = body.get("ssid2", "")
                    reply = json.dumps(reply)
                elif text == "prov test":
                    reply = json.dumps(self.test_reply)
                else:
                    continue
                os.write(self.master, (reply + "\r\n").encode())

    def close(self) -> None:
        self._stop = True
        os.close(self.master)
        os.close(self._slave)


@pytest.fixture(autouse=True)
def _clean():
    path = data_dir() / "companion" / "usb-wifi.json"
    known = data_dir() / "companion" / "usb-devices.json"
    path.unlink(missing_ok=True)
    known.unlink(missing_ok=True)
    yield
    path.unlink(missing_ok=True)
    known.unlink(missing_ok=True)
    with SessionLocal() as db:
        for row in db.execute(select(CompanionDevice)).scalars():
            db.delete(row)
        db.commit()


def _save_wifi(admin_client, password="secret-pass-1"):
    r = admin_client.put("/api/v1/companion/usb/wifi", headers=CSRF_HEADERS,
                         json={"ssid": "home", "password": password, "url": "http://10.0.0.2:8765/"})
    assert r.status_code == 200, r.text
    return r.json()


def test_wifi_is_encrypted_and_never_returned(admin_client):
    out = _save_wifi(admin_client)
    assert out == {"ssid": "home", "url": "http://10.0.0.2:8765", "has_pass": True, "ssid2": "", "has_pass2": False}
    path = data_dir() / "companion" / "usb-wifi.json"
    assert "secret-pass-1" not in path.read_text()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    status = admin_client.get("/api/v1/companion/usb").json()
    assert "secret-pass-1" not in json.dumps(status)
    # password を省くと今の値のまま
    admin_client.put("/api/v1/companion/usb/wifi", headers=CSRF_HEADERS, json={"ssid": "home2", "url": "http://10.0.0.2:8765"})
    assert usb._wifi_secret()[:2] == ("home2", "secret-pass-1")


def test_unknown_port_is_refused(admin_client, monkeypatch):
    """一覧（/sys で Espressif と分かった口）に無い口には書かない。"""
    _save_wifi(admin_client)
    monkeypatch.setattr(usb, "list_ports", lambda: [usb.Port("/dev/ttyACM7", "AA:BB", False)])
    r = admin_client.post("/api/v1/companion/usb/provision", headers=CSRF_HEADERS, json={"port": "/dev/ttyACM0"})
    assert r.status_code == 404


def test_provision_end_to_end(admin_client, monkeypatch):
    _save_wifi(admin_client)
    fake = FakeLauncher()
    monkeypatch.setattr(usb, "list_ports", lambda: [usb.Port("/dev/ttyACM7", "AA:BB", False)])
    real_serial = usb.Serial
    monkeypatch.setattr(usb, "Serial", lambda path: real_serial(fake.path))
    try:
        r = admin_client.post("/api/v1/companion/usb/provision", headers=CSRF_HEADERS, json={"port": "/dev/ttyACM7", "name": "時計"})
    finally:
        fake.close()
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["test"]["ok"] == 1 and "つながりました" in body["message"]
    assert body["device"]["state"] == "active" and body["device"]["name"] == "時計"
    sent = json.loads(next(x for x in fake.got if x.startswith("prov {"))[5:])
    assert sent["ssid"] == "home" and sent["pass"] == "secret-pass-1" and sent["url"] == "http://10.0.0.2:8765"
    assert sent["key"].startswith("cdk_")
    assert "cdk_" not in json.dumps(body) and "secret-pass-1" not in json.dumps(body)


def test_wifi_failure_is_explained(admin_client, monkeypatch):
    _save_wifi(admin_client)
    fake = FakeLauncher(test_reply={"ok": 0, "stage": "wifi", "status": 1})
    monkeypatch.setattr(usb, "list_ports", lambda: [usb.Port("/dev/ttyACM7", "AA:BB", False)])
    real_serial = usb.Serial
    monkeypatch.setattr(usb, "Serial", lambda path: real_serial(fake.path))
    try:
        r = admin_client.post("/api/v1/companion/usb/provision", headers=CSRF_HEADERS, json={"port": "/dev/ttyACM7"})
    finally:
        fake.close()
    assert r.status_code == 200 and "2.4GHz" in r.json()["message"]


def test_handshake_timeout_is_not_called_a_wrong_password(admin_client, monkeypatch):
    """実機の StopWatch（2026-12-06）: status 6・reason 15 は、正しいパスワード（前日につながっていた値と、入れ直した値が同じ）でも続いた。
    15 は鍵の交換の時間切れで、同じ名前の別の AP・弱い電波でも出る。「パスワードが違います」と言い切らず、確かめることを並べる。"""
    _save_wifi(admin_client)
    fake = FakeLauncher(test_reply={"ok": 0, "stage": "wifi", "status": 6, "reason": 15, "aps": 2, "rssi": -80, "channel": 6, "auth": 3})
    monkeypatch.setattr(usb, "list_ports", lambda: [usb.Port("/dev/ttyACM7", "AA:BB", False)])
    real_serial = usb.Serial
    monkeypatch.setattr(usb, "Serial", lambda path: real_serial(fake.path))
    try:
        r = admin_client.post("/api/v1/companion/usb/provision", headers=CSRF_HEADERS, json={"port": "/dev/ttyACM7"})
    finally:
        fake.close()
    msg = r.json()["message"]
    assert "パスワードが違います" not in msg
    assert "鍵の交換に失敗" in msg and "電波" in msg and "同じ名前" in msg


@pytest.mark.parametrize("test, must, must_not", [
    # ランチャー（M5BootLoader #8 から）が返す同名の AP の数・最も強い電波で言葉を選ぶ
    ({"ok": 0, "stage": "wifi", "status": 6, "reason": 15, "aps": 3, "rssi": -55, "channel": 6, "auth": 3},
     ["同じ名前の Wi-Fi が 3 個", "-55 dBm", "チャンネル 6"], ["パスワードが違います"]),
    ({"ok": 0, "stage": "wifi", "status": 6, "reason": 15, "aps": 1, "rssi": -86, "channel": 11, "auth": 3},
     ["電波が弱く", "-86 dBm"], ["パスワードが違います"]),
    ({"ok": 0, "stage": "wifi", "status": 6, "reason": 15, "aps": 1, "rssi": -60, "channel": 1, "auth": 6},
     ["WPA3 だけ"], []),
    ({"ok": 0, "stage": "wifi", "status": 6, "reason": 15, "aps": 1, "rssi": -60, "channel": 1, "auth": 3},
     ["鍵の交換に失敗", "-60 dBm"], ["パスワードが違います"]),
    ({"ok": 0, "stage": "wifi", "status": 6, "reason": 202, "aps": 1, "rssi": -50, "channel": 1, "auth": 3},
     ["パスワードが違います"], []),
    ({"ok": 0, "stage": "wifi", "status": 1, "reason": 201, "aps": 0, "rssi": 0, "channel": 0, "auth": -1},
     ["見つかりません", "2.4GHz"], []),
    ({"ok": 0, "stage": "wifi", "status": 6, "reason": 15, "aps": 0, "rssi": 0, "channel": 0, "auth": -1},
     ["見つかりません"], ["パスワード"]),
])
def test_wifi_failure_words_use_the_scan(test, must, must_not):
    msg = usb._explain(test)
    for w in must:
        assert w in msg
    for w in must_not:
        assert w not in msg


def test_busy_port_and_non_launcher_are_refused_and_key_revoked(admin_client, monkeypatch):
    _save_wifi(admin_client)
    monkeypatch.setattr(usb, "list_ports", lambda: [usb.Port("/dev/ttyACM7", "AA:BB", True)])
    r = admin_client.post("/api/v1/companion/usb/provision", headers=CSRF_HEADERS, json={"port": "/dev/ttyACM7"})
    assert r.status_code == 409

    fake = FakeLauncher(launcher=False)
    monkeypatch.setattr(usb, "list_ports", lambda: [usb.Port("/dev/ttyACM7", "AA:BB", False)])
    real_serial = usb.Serial
    monkeypatch.setattr(usb, "Serial", lambda path: real_serial(fake.path))
    monkeypatch.setattr(real_serial, "hard_reset", lambda self: None)
    monkeypatch.setattr(real_serial, "quiet", lambda self, idle, limit: b"")
    try:
        r = admin_client.post("/api/v1/companion/usb/provision", headers=CSRF_HEADERS, json={"port": "/dev/ttyACM7"})
    finally:
        fake.close()
    assert r.status_code == 422
    with SessionLocal() as db:
        states = [d.revoked_at is not None for d in db.execute(select(CompanionDevice)).scalars()]
    assert states and all(states)   # 作った鍵は 2 つとも取り消し済み


def test_provision_requires_saved_wifi_and_admin(admin_client, client, monkeypatch):
    monkeypatch.setattr(usb, "list_ports", lambda: [usb.Port("/dev/ttyACM7", "AA:BB", False)])
    r = admin_client.post("/api/v1/companion/usb/provision", headers=CSRF_HEADERS, json={"port": "/dev/ttyACM7"})
    assert r.status_code == 409
    r = admin_client.post("/api/v1/companion/usb/provision", headers=CSRF_HEADERS, json={"port": "/etc/passwd"})
    assert r.status_code == 422


def _provision_once(admin_client, monkeypatch, name):
    fake = FakeLauncher()
    monkeypatch.setattr(usb, "list_ports", lambda: [usb.Port("/dev/ttyACM7", "B8:1F:00:00:00:01", False)])
    real_serial = usb.Serial
    monkeypatch.setattr(usb, "Serial", lambda path: real_serial(fake.path))
    try:
        r = admin_client.post("/api/v1/companion/usb/provision", headers=CSRF_HEADERS, json={"port": "/dev/ttyACM7", "name": name})
    finally:
        fake.close()
        monkeypatch.setattr(usb, "Serial", real_serial)
    assert r.status_code == 200, r.text
    return r.json()["device"]


def test_registered_device_is_recognised_and_reregistering_revokes_the_old_key(admin_client, monkeypatch):
    """利用者（2026-12-06）「登録済みの機器は判別可能？可能なら登録名を表示して」。USB の名乗り（MAC）で覚え、一覧に名前を出す。
    登録し直したら前の鍵（機器にはもう無い）を取り消し、使えない行を残さない。"""
    _save_wifi(admin_client)
    status = admin_client.get("/api/v1/companion/usb").json()
    assert "device" not in status["ports"][0]
    first = _provision_once(admin_client, monkeypatch, "うでどけい")
    port = admin_client.get("/api/v1/companion/usb").json()["ports"][0]
    assert port["device"]["id"] == first["id"] and port["device"]["name"] == "うでどけい"
    second = _provision_once(admin_client, monkeypatch, "うでどけい2")
    port = admin_client.get("/api/v1/companion/usb").json()["ports"][0]
    assert port["device"]["id"] == second["id"]
    listed = [d["id"] for d in admin_client.get("/api/v1/companion/devices").json()["devices"]]
    assert first["id"] not in listed and second["id"] in listed
    # 一覧から取り消したら、USB の行も「未登録」に戻る
    admin_client.delete(f"/api/v1/companion/devices/{second['id']}", headers=CSRF_HEADERS)
    assert "device" not in admin_client.get("/api/v1/companion/usb").json()["ports"][0]


def _prov_sent(admin_client, monkeypatch, secondary_aware=True):
    fake = FakeLauncher(secondary_aware=secondary_aware)
    monkeypatch.setattr(usb, "list_ports", lambda: [usb.Port("/dev/ttyACM7", "AA:BB", False)])
    real_serial = usb.Serial
    monkeypatch.setattr(usb, "Serial", lambda path: real_serial(fake.path))
    try:
        r = admin_client.post("/api/v1/companion/usb/provision", headers=CSRF_HEADERS, json={"port": "/dev/ttyACM7"})
    finally:
        fake.close()
    assert r.status_code == 200, r.text
    return r.json(), json.loads(next(x for x in fake.got if x.startswith("prov {"))[5:])


def _put(admin_client, **extra):
    r = admin_client.put("/api/v1/companion/usb/wifi", headers=CSRF_HEADERS,
                         json={"ssid": "home", "url": "http://10.0.0.2:8765", **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_secondary_wifi_saved_encrypted_and_password_not_returned(admin_client):
    _put(admin_client, password="p1", ssid2="phone", password2="secret-pass-2")
    out = _put(admin_client)   # 予備を触らない保存では保たれる
    assert out["ssid2"] == "phone" and out["has_pass2"] is True
    assert "secret-pass-2" not in (data_dir() / "companion" / "usb-wifi.json").read_text()
    assert "secret-pass-2" not in json.dumps(admin_client.get("/api/v1/companion/usb").json())
    assert usb._wifi_secondary() == {"ssid2": "phone", "pass2": "secret-pass-2"}
    _put(admin_client, ssid2="phone", password2="new-pass-2")   # password2 を省くと今のまま・指定すれば変わる
    assert usb._wifi_secondary()["pass2"] == "new-pass-2"
    _put(admin_client, ssid2="phone")
    assert usb._wifi_secondary()["pass2"] == "new-pass-2"
    _put(admin_client, ssid2="car-hotspot")   # 名前を変えてパスワードを渡さないと、前の鍵を持ち越さない
    assert usb._wifi_secondary() == {"ssid2": "car-hotspot", "pass2": ""}
    assert admin_client.put("/api/v1/companion/usb/wifi", headers=CSRF_HEADERS,
                            json={"ssid": "h", "url": "http://x.example", "ssid2": "x" * 33}).status_code == 422


def test_prov_carries_secondary_and_clearing_sends_empty(admin_client, monkeypatch):
    _put(admin_client, password="p1", ssid2="phone", password2="secret-pass-2")
    body, sent = _prov_sent(admin_client, monkeypatch)
    assert sent["ssid2"] == "phone" and sent["pass2"] == "secret-pass-2"
    assert body["secondary_supported"] is True
    _put(admin_client, ssid2="")   # 消す
    assert load_after_clear(admin_client) == {"ssid2": "", "has_pass2": False}
    body, sent = _prov_sent(admin_client, monkeypatch)
    assert sent["ssid2"] == "" and sent["pass2"] == ""
    assert "secondary_supported" not in body


def load_after_clear(admin_client):
    w = admin_client.get("/api/v1/companion/usb").json()["wifi"]
    return {"ssid2": w["ssid2"], "has_pass2": w["has_pass2"]}


def test_prov_omits_secondary_when_never_set(admin_client, monkeypatch):
    """一度も設定していなければキーを送らない（機器は今の値を保つ）。"""
    _put(admin_client, password="p1")
    _, sent = _prov_sent(admin_client, monkeypatch)
    assert "ssid2" not in sent and "pass2" not in sent


def test_old_launcher_without_ssid2_reply_does_not_fail(admin_client, monkeypatch):
    _put(admin_client, password="p1", ssid2="phone", password2="secret-pass-2")
    body, _ = _prov_sent(admin_client, monkeypatch, secondary_aware=False)
    assert body["secondary_supported"] is False and body["test"]["ok"] == 1
