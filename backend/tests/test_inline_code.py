"""インラインコードのアプリ作成と、テスト実行（WS /apps/test-run/stream）。非ストリームの POST /apps/test-run は退役（呼び手が無く、WS と同じ仕事）。"""
from tests.conftest import CSRF_HEADERS


def test_create_app_with_inline_python_code(admin_client):
    r = admin_client.post(
        "/api/v1/apps",
        json={"name": "inline", "application_type": "python_script", "python_path": "/usr/bin/python3", "code": "print('hi')\n"},
        headers=CSRF_HEADERS,
    )
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    assert r.json()["script_path"].endswith(f"app-{aid}.py")
    # コード読み出し
    r = admin_client.get(f"/api/v1/apps/{aid}/code")
    assert r.status_code == 200
    assert r.json()["managed"] is True
    assert "print('hi')" in r.json()["code"]
    # 編集（コード更新）
    r = admin_client.patch(f"/api/v1/apps/{aid}", json={"code": "print('updated')\n"}, headers=CSRF_HEADERS)
    assert r.status_code == 200
    assert "updated" in admin_client.get(f"/api/v1/apps/{aid}/code").json()["code"]
    admin_client.delete(f"/api/v1/apps/{aid}", headers=CSRF_HEADERS)


def _stream(client, payload: dict) -> list[dict]:
    """WS /apps/test-run/stream へ 1 回送り、閉じるまでのメッセージを集める。"""
    import json

    out: list[dict] = []
    with client.websocket_connect("/api/v1/apps/test-run/stream") as ws:
        ws.send_text(json.dumps(payload))
        while True:
            try:
                msg = json.loads(ws.receive_text())
            except Exception:  # noqa: BLE001 - 閉じたら終わり
                break
            out.append(msg)
            if msg.get("type") in ("exit", "error"):
                break
    return out


def test_test_run_stream_python(admin_client):
    """目的: コードを流すと標準出力が届き、終了コード 0 で閉じる。"""
    msgs = _stream(admin_client, {"application_type": "python_script", "python_path": "/usr/bin/python3", "code": "print(2+3)"})
    assert "".join(m.get("data", "") for m in msgs if m.get("type") == "stdout").strip() == "5"
    assert msgs[-1]["type"] == "exit" and msgs[-1].get("code") == 0


def test_test_run_stream_captures_exit_code(admin_client):
    """目的: 失敗した終了コードがそのまま届く。"""
    msgs = _stream(admin_client, {"application_type": "python_script", "python_path": "/usr/bin/python3", "code": "raise SystemExit(3)"})
    assert msgs[-1]["type"] == "exit" and msgs[-1].get("code") == 3


def test_test_run_stream_rejects_without_login(client):
    """目的: 未ログインではコードが走らない。"""
    client.cookies.clear()
    msgs = []
    try:
        msgs = _stream(client, {"application_type": "shell_script", "code": "echo x"})
    except Exception:  # noqa: BLE001 - 認証で拒否されて接続自体が閉じる
        pass
    assert not any(m.get("type") in ("start", "stdout") for m in msgs)
