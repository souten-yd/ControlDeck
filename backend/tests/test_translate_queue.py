"""目的: 資料の全文の翻訳キュー（knowledge/translate_queue.py・translate_router.py）の試験。LLM は全部模擬。

守ること:
- 塊ごとに保存して完了まで進む。原文（body）は一切変わらない。進み具合（塊の数・済んだ数・見込み）が返る。
- 一時停止→再開は済んだ塊から続く（訳した塊を訳し直さない）。サーバーの再起動（メモリを捨てる）後、実行中だった物は自動で続きから。
- 停止しても済んだ訳は残る。待ちの並び（優先度・上へ・先頭へ）が実行の順になる。
- 対話が LLM を使っている間は待避（理由つき）、終わって idle_seconds 空いたら自動で戻る。
- 購入した規格など AI に入力できない資料（local_llm=False・prohibited）は入れる前に日本語の理由で断る（API は 422）。
- 再翻訳: 全部も指定の塊だけも。モデルを変えられ、前の訳は prev に 1 世代だけ残る。
根拠: 2026-12-04 利用者「図書や規格の英語文は原文を残しておくが、訳文の生成もしてほしい。時間がかかるなら、サーバー側へキュー。
中断・再開・停止・再翻訳・LLM 利用時の一時待避も」。扱いは判定シート（meta.policy）どおり。
"""
from __future__ import annotations

import asyncio
import shutil

import pytest

from app.config import data_dir

EN = "".join(f"Section {n}. The inverter comprises a switching element and a controller configured to reduce loss. " * 14 + "\n\n" for n in range(6))
OK_POLICY = {"protected": True, "sensitivity": "confidential", "ai_use": "local_only", "local_llm": True, "cloud_llm": "no", "kind": "book", "shard": "general"}
NG_POLICY = {"protected": True, "sensitivity": "confidential", "ai_use": "prohibited", "local_llm": False, "cloud_llm": "no", "kind": "standard", "shard": "standards"}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    from app.knowledge import storage, store, translate_queue as tq

    shutil.rmtree(data_dir() / "knowledge", ignore_errors=True)
    storage.config_path().unlink(missing_ok=True)
    storage._cache = None
    store._schema_ready.clear()
    tq._reset_memory()
    monkeypatch.setattr(tq, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(tq, "_probe", lambda: 0)
    yield
    tq._reset_memory()


class Mock:
    def __init__(self, monkeypatch):
        from app.knowledge import doc_translate

        self.calls: list[tuple[str, str]] = []
        self.hook = None
        self.model = "model-a"

        class Target:
            gateway_managed = True
            base_url = "http://127.0.0.1:9/v1"

        me = self

        async def target_for(model=""):
            t = Target()
            t.model = model or me.model
            return t

        async def translate_chunk(target, src, request):
            me.calls.append((target.model, src))
            if me.hook:
                await me.hook(len(me.calls))
            await asyncio.sleep(0)
            return f"訳{len(me.calls)}:インバータは損失を減らす。"

        monkeypatch.setattr(doc_translate, "target_for", target_for)
        monkeypatch.setattr(doc_translate, "translate_chunk", translate_chunk)


def _doc(policy=OK_POLICY, shard="general", body=EN, ext="b1") -> str:
    from app.knowledge import store

    if store.find_collection("lit") is None:
        store.create_collection("lit", shard=shard, kind="book")
    d = store.add_document("lit", [store.NewChunk(body[:200])], ext_id=ext, body=body, title="Book", meta={"policy": policy},
                           ai_use=policy["ai_use"])
    return f"{shard}:{d['doc_id']}"


def _enqueue(ref, **kw):
    from app.knowledge import documents, translate_queue as tq

    return tq.enqueue_sync(ref, documents.get_document(ref), documents.document_text(ref), kw.get("start", 0), kw.get("end"),
                           kw.get("model", ""), kw.get("priority", 0), 1)


def _item(i):
    from app.knowledge import translate_queue as tq

    return tq._view(tq._find(i))  # noqa: SLF001


def _run_all():
    from app.knowledge import translate_queue as tq

    async def go():
        while await tq.process_next():
            pass

    asyncio.run(go())


def test_runs_to_completion_keeps_original_and_reports_progress(monkeypatch):
    from app.knowledge import documents

    mock = Mock(monkeypatch)
    ref = _doc()
    before = documents.document_text(ref)
    item = _enqueue(ref)
    assert item["state"] == "queued" and item["chunks_total"] >= 2 and item["chunks_done"] == 0 and item["eta_seconds"] > 0
    _run_all()
    done = _item(item["id"])
    assert done["state"] == "done" and done["chunks_done"] == done["chunks_total"] and done["eta_seconds"] is None
    assert len(mock.calls) == item["chunks_total"]
    assert documents.document_text(ref) == before                              # 原文は不変
    assert len(documents.get_document(ref)["meta"]["translations_ja"]) == item["chunks_total"]


def test_pause_resumes_from_finished_chunks(monkeypatch):
    from app.knowledge import translate_queue as tq

    mock = Mock(monkeypatch)
    ref = _doc()
    item = _enqueue(ref)
    n = item["chunks_total"]

    async def hook(count):
        if count == 2:
            tq.pause(item["id"])
            await asyncio.sleep(0.05)      # 取り消されるまで待つ（この塊は捨てられる）

    mock.hook = hook
    _run_all()
    mid = _item(item["id"])
    assert mid["state"] == "paused" and mid["chunks_done"] == 1
    mock.hook = None
    tq.resume(item["id"])
    _run_all()
    assert _item(item["id"])["state"] == "done"
    assert len(mock.calls) == n + 1                                            # 止めた塊の 1 回だけ余分。済んだ塊は訳し直さない


def test_stop_keeps_finished_translations(monkeypatch):
    from app.knowledge import documents, translate_queue as tq

    mock = Mock(monkeypatch)
    ref = _doc()
    item = _enqueue(ref)

    async def hook(count):
        if count == 3:
            tq.stop(item["id"])
            await asyncio.sleep(0.05)

    mock.hook = hook
    _run_all()
    assert _item(item["id"])["state"] == "stopped"
    assert len(documents.get_document(ref)["meta"]["translations_ja"]) == 2


def test_restart_resumes_running_items_automatically(monkeypatch):
    from app.knowledge import translate_queue as tq

    mock = Mock(monkeypatch)
    ref = _doc()
    item = _enqueue(ref)
    n = item["chunks_total"]

    async def hook(count):
        if count == 2:
            raise asyncio.CancelledError()      # サーバーの停止（利用者の操作ではない）

    mock.hook = hook
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(tq.process_next())
    assert _item(item["id"])["state"] == "running"             # 台帳は実行中のまま残る
    tq._reset_memory()                                          # 再起動: メモリを捨てて台帳のファイルから読む
    mock.hook = None
    assert tq.recover_on_start() == 1
    paused = _enqueue(_doc(ext="b2"))["id"]
    tq.pause(paused)
    _run_all()
    assert _item(item["id"])["state"] == "done" and _item(paused)["state"] == "paused"   # 一時停止は戻さない
    assert len(mock.calls) == n + 1          # 中断された塊の 1 回だけ余分


def test_order_priority_and_move(monkeypatch):
    from app.knowledge import translate_queue as tq

    Mock(monkeypatch)
    a, b, c = (_enqueue(_doc(ext=f"x{k}"))["id"] for k in range(3))
    tq.move(c, "top")
    assert [i["id"] for i in tq.list_items()][:3] == [c, a, b]
    tq.move(c, "down")
    assert [i["id"] for i in tq.list_items()][:3] == [a, c, b]
    tq.set_priority(b, 5)
    assert tq._pick()["id"] == b                                # 優先度が先


def test_yields_while_others_use_llm_then_returns_after_idle(monkeypatch):
    from app.knowledge import translate_queue as tq

    Mock(monkeypatch)
    now = {"t": 100.0}
    busy = {"n": 1}
    monkeypatch.setattr(tq, "_clock", lambda: now["t"])
    monkeypatch.setattr(tq, "_probe", lambda: busy["n"])
    tq.set_settings({"idle_seconds": 60})
    item = _enqueue(_doc())

    async def go():
        task = asyncio.create_task(tq.process_next())
        await asyncio.sleep(0.1)
        v = _item(item["id"])
        assert v["state"] == "yielded" and "対話" in v["wait_reason"] and v["chunks_done"] == 0
        busy["n"] = 0
        now["t"] += 30                                          # 30 秒ではまだ戻らない
        await asyncio.sleep(0.1)
        v = _item(item["id"])
        assert v["state"] == "yielded" and "秒" in v["wait_reason"]
        now["t"] += 40                                          # 60 秒を超えたので自動で戻る
        await asyncio.wait_for(task, 5)

    asyncio.run(go())
    assert _item(item["id"])["state"] == "done"


def test_prohibited_documents_are_refused_in_japanese(monkeypatch):
    from app.knowledge import translate_queue as tq

    Mock(monkeypatch)
    ref = _doc(NG_POLICY, shard="general", ext="s1")
    with pytest.raises(tq.QueueError) as exc:
        _enqueue(ref)
    assert exc.value.status == 422 and "AI に入力できない" in str(exc.value)
    assert tq.list_items() == []


def test_retranslate_all_or_selected_with_model_change_keeps_one_previous_generation(monkeypatch):
    from app.knowledge import documents, doc_translate, translate_queue as tq

    mock = Mock(monkeypatch)
    ref = _doc()
    item = _enqueue(ref)
    _run_all()
    doc = documents.get_document(ref)
    text = documents.document_text(ref)
    _, _, chunks = doc_translate.plan_range(text)
    first = doc_translate.cached(doc, chunks[0])
    second = doc_translate.cached(doc, chunks[1])
    calls = len(mock.calls)
    tq.retranslate(item["id"], [1], "model-b", doc, text)
    _run_all()
    assert len(mock.calls) == calls + 1 and mock.calls[-1][0] == "model-b"
    doc = documents.get_document(ref)
    new = doc_translate.cached(doc, chunks[0])
    assert new["model"] == "model-b" and new["prev"]["ja"] == first["ja"] and new["prev"]["model"] == "model-a"
    assert doc_translate.cached(doc, chunks[1]) == second                       # 指定しなかった塊はそのまま
    tq.retranslate(item["id"], None, None, doc, text)                           # 全部
    _run_all()
    again = doc_translate.cached(documents.get_document(ref), chunks[0])
    assert again["prev"]["model"] == "model-b" and "prev" not in again["prev"]  # 1 世代だけ


def test_api_refuses_prohibited_and_lists(admin_client, monkeypatch):
    Mock(monkeypatch)
    from app.knowledge import translate_queue as tq

    ng = _doc(NG_POLICY, shard="general", ext="s2")
    r = admin_client.post("/api/v1/knowledge/translate-queue", json={"ref": ng}, headers={"X-Requested-With": "ControlDeck"})
    assert r.status_code == 422 and "AI に入力できない" in r.json()["detail"]
    info = admin_client.get(f"/api/v1/knowledge/documents/{ng}/translate-info").json()
    assert info["allowed"] is False and info["reason"]
    assert admin_client.get(f"/api/v1/knowledge/documents/{ng}/translation").status_code == 422
    ok = _doc(ext="b9")
    r = admin_client.post("/api/v1/knowledge/translate-queue", json={"ref": ok}, headers={"X-Requested-With": "ControlDeck"})
    assert r.status_code == 201
    listing = admin_client.get("/api/v1/knowledge/translate-queue").json()
    assert [i["ref"] for i in listing["items"]] == [ok] and listing["status"]["settings"]["idle_seconds"] == 60
    assert tq.list_items()
