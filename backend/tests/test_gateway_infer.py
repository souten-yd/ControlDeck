"""ゲートウェイの埋め込み・reranker・音声認識・音声合成の口（gateway_infer）と、ノードへの振り分け・守り・内部の呼び出し側。

目的:
(1) POST /llm/v1/embeddings（OpenAI 互換）・/rerank（Cohere／Jina 互換）・/audio/transcriptions・/audio/speech の形と、ゲートウェイの鍵（Bearer）
(2) この機械で動かすときは llm_admission の受け入れを通ること（呼ばれたらロードする方式は ensure_ready のまま）
(3) 登録したノードへの振り分け（チャットと同じ node_router）。埋め込みは次元の違うノードへ振らない（索引が壊れる）
(4) 守る資料（機密の印・音声）は手元（home_lan）のノードだけ。external へは出さず、全部落ちていれば 503
(5) rag・時計・音声入力は、この機械で使えるなら今までの道、無いときだけノード（同じ結果）
根拠: 2026-12-05 API サーバ化の点検（司令塔が Mac でも推論 PC の bge-m3・ruri・Parakeet・Supertonic を使う）。
対象: feature:ai-gateway, file:backend/app/models_mgmt/gateway_infer.py, file:backend/app/models_mgmt/node_router.py
評価: 模擬のノード・模擬のランタイム（別ポートの実 HTTP サーバ）。実モデルは呼ばない。
"""
from __future__ import annotations

import asyncio
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from fastapi import HTTPException

from app.models_mgmt import gateway, gateway_infer, llm_admission, node_router, nodes
from tests.conftest import CSRF_HEADERS  # noqa: F401

API = "/api/v1/llm/v1"
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt mock-wav"


class MockNode:
    def __init__(self, infer: dict, dim: int = 4, tts: bytes = WAV):
        self.infer, self.dim, self.tts = infer, dim, tts
        self.hits: list[str] = []
        self.auth: list[str] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, data, ctype="application/json"):
                self.send_response(code)
                self.send_header("content-type", ctype)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                if self.path == "/v1/models":
                    return self._send(200, json.dumps({"object": "list", "data": [{"id": "chat-x"}]}).encode())
                if self.path.startswith("/v1/models?kind=infer"):
                    rows = [{"id": k, "role": v["role"], "dim": v.get("dim", 0)} for k, v in outer.infer.items()]
                    return self._send(200, json.dumps({"object": "list", "data": rows}).encode())
                self._send(200, b"{}")

            def do_POST(self):  # noqa: N802
                outer.hits.append(self.path)
                outer.auth.append(self.headers.get("authorization", ""))
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                if self.path == "/v1/embeddings":
                    n = len(json.loads(body)["input"])
                    data = [{"object": "embedding", "index": i, "embedding": [0.5] * outer.dim} for i in range(n)]
                    return self._send(200, json.dumps({"object": "list", "data": data}).encode())
                if self.path == "/v1/rerank":
                    docs = json.loads(body)["documents"]
                    res = [{"index": i, "relevance_score": 1.0 - i / 10} for i in range(len(docs))]
                    return self._send(200, json.dumps({"results": res}).encode())
                if self.path == "/v1/audio/transcriptions":
                    return self._send(200, json.dumps({"text": "node-text"}).encode())
                if self.path == "/v1/audio/speech":
                    return self._send(200, outer.tts, "audio/wav")
                self._send(404, b"{}")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def mk(monkeypatch, tmp_path):
    made: list[MockNode] = []
    nodes.reset()
    node_router.reset()
    for n in nodes.list_nodes():
        nodes.delete(n["id"])
    monkeypatch.setattr(gateway_infer, "_dims_path", lambda: tmp_path / "dims.json")
    monkeypatch.setattr(gateway_infer, "local_state", lambda model, role: None)
    monkeypatch.setattr(gateway_infer, "_default_local", lambda role: "")

    def make(infer, name, *, trust="home_lan", dim=4, key="k-node"):
        m = MockNode(infer, dim=dim)
        made.append(m)
        node = nodes.create(name=name, base_url=m.url, api_key=key, trust=trust, trust_ack=trust == "home_lan", slots=2)
        asyncio.run(nodes.probe(node))
        return m

    yield make
    for n in nodes.list_nodes():
        nodes.delete(n["id"])
    nodes.reset()
    node_router.reset()
    for m in made:
        m.close()


def _h():
    return {"Authorization": f"Bearer {gateway.get_api_key(create=True)}"}


# ---- 鍵 ----
@pytest.mark.parametrize("path,kw", [("/embeddings", {"json": {"input": "a"}}), ("/rerank", {"json": {"query": "q", "documents": ["d"]}}),
                                     ("/audio/transcriptions", {"files": {"file": ("a.wav", b"x")}}),
                                     ("/audio/speech", {"json": {"input": "a"}})])
def test_all_four_need_the_gateway_key(client, path, kw):
    assert client.post(API + path, **kw).status_code in (401, 503)
    assert client.post(API + path, headers={"Authorization": "Bearer wrong"}, **kw).status_code in (401, 503)


# ---- この機械: 形と受け入れ ----
class Runtime:
    """模擬のローカルのランタイム（llama-server の埋め込み・rerank）。"""

    def __init__(self):
        outer = self
        self.seen: list[tuple[str, dict]] = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):  # noqa: N802
                payload = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)))
                outer.seen.append((self.path, payload))
                if self.path.endswith("/embeddings"):
                    out = {"data": [{"embedding": [1.0, 2.0, 3.0]} for _ in payload["input"]]}
                else:   # llama-server の /rerank は index 順でない並びで返す
                    out = {"results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.2}, {"index": 2, "relevance_score": 0.5}]}
                data = json.dumps(out).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture()
def local_runtime(monkeypatch, mk):
    rt = Runtime()
    admits: list[str] = []

    class Adm:
        async def release(self):
            admits.append("release")

    async def fake_admit(alias, request, **kw):
        admits.append(alias)
        return Adm()

    monkeypatch.setattr(llm_admission, "admit", fake_admit)
    inst = {"alias": "bge-local", "port": rt.port, "loaded": True, "role": "embedding"}
    monkeypatch.setattr(gateway_infer, "local_state", lambda model, role: (True, 1) if model in ("bge-local", "rr-local") else None)
    monkeypatch.setattr(gateway_infer, "_instance", lambda alias, role: {**inst, "alias": alias, "role": role})
    yield rt, admits
    rt.server.shutdown()
    rt.server.server_close()


def test_embeddings_local_shape_admission_and_dim_learning(client, local_runtime):
    rt, admits = local_runtime
    r = client.post(API + "/embeddings", headers=_h(), json={"model": "bge-local", "input": ["a", "b"]})
    assert r.status_code == 200
    body = r.json()
    assert [len(d["embedding"]) for d in body["data"]] == [3, 3]
    assert admits == ["bge-local", "release"]          # 受け入れ（調停・借り受け・起動の確認）を通って返す
    assert rt.seen[0][0] == "/v1/embeddings"
    assert gateway_infer.known_dim("bge-local") == 3   # 次元を覚える（次元の違うノードへ振らないため）
    assert client.post(API + "/embeddings", headers=_h(), json={"model": "bge-local", "input": 5}).status_code == 422


def test_rerank_local_cohere_jina_shape(client, local_runtime):
    r = client.post(API + "/rerank", headers=_h(), json={
        "model": "rr-local", "query": "q", "documents": ["a", {"text": "b"}, "c"], "top_n": 2, "return_documents": True})
    assert r.status_code == 200
    results = r.json()["results"]
    assert [x["index"] for x in results] == [1, 2] and results[0]["relevance_score"] == 0.9   # 点の高い順・top_n 件
    assert results[0]["document"] == {"text": "b"}
    assert client.post(API + "/rerank", headers=_h(), json={"query": "", "documents": ["a"]}).status_code == 422
    assert client.post(API + "/rerank", headers=_h(), json={"query": "q", "documents": []}).status_code == 422


def test_rerank_gpu_ruri_worker_path(client, monkeypatch, mk):
    from app.workflows import cpu_reranker

    monkeypatch.setattr(gateway_infer, "local_state", lambda model, role: (False, 1) if model == "ruri-reranker-gpu" else None)

    async def fake_score(query, docs, *, model_id, max_tokens=None, **kw):
        return [0.1, 0.8, 0.4][: len(docs)]

    monkeypatch.setattr(cpu_reranker, "score", fake_score)
    r = client.post(API + "/rerank", headers=_h(), json={"model": "ruri-reranker-gpu", "query": "q", "documents": ["a", "b", "c"], "top_n": 1})
    assert r.status_code == 200 and [x["index"] for x in r.json()["results"]] == [1]


def test_speech_local_formats_and_voice_fallback(client, monkeypatch, mk):
    from app.speech import supertonic

    seen = {}

    async def fake_synth(text, *, voice, lang, speed, steps):
        seen.update(voice=voice, lang=lang, speed=speed)
        return WAV

    monkeypatch.setattr(gateway_infer, "local_state", lambda model, role: (True, 1) if role == "tts" else None)
    monkeypatch.setattr(supertonic, "ready", lambda: True)
    monkeypatch.setattr(supertonic, "synthesize", fake_synth)
    r = client.post(API + "/audio/speech", headers=_h(), json={"model": "tts-1", "input": "こんにちは", "voice": "alloy", "speed": 9, "response_format": "wav"})
    assert r.status_code == 200 and r.content == WAV and r.headers["content-type"].startswith("audio/wav")
    assert seen["voice"] in ("F1", "F2", "F3", "F4", "F5", "M1", "M2", "M3", "M4", "M5") and seen["speed"] == 2.0 and seen["lang"] == "ja"
    assert client.post(API + "/audio/speech", headers=_h(), json={"input": "a", "response_format": "ogg"}).status_code == 422


def test_transcriptions_local_and_size_limit(client, monkeypatch, mk):
    from app.workflows import asr

    monkeypatch.setattr(gateway_infer, "local_state", lambda model, role: (True, 1) if role == "asr" else None)
    monkeypatch.setattr(asr, "is_ready", lambda: True)

    async def fake_local(upload):
        assert await upload.read() == b"abc"
        return {"text": "こんにちは", "language": "ja", "model": "Haas"}

    monkeypatch.setattr(asr, "transcribe_local", fake_local)
    r = client.post(API + "/audio/transcriptions", headers=_h(), files={"file": ("a.wav", b"abc", "audio/wav")}, data={"model": "whisper-1"})
    assert r.status_code == 200 and r.json()["text"] == "こんにちは"
    monkeypatch.setattr(gateway_infer, "MAX_AUDIO_BYTES", 2)
    r = client.post(API + "/audio/transcriptions", headers=_h(), files={"file": ("a.wav", b"abc", "audio/wav")})
    assert r.status_code == 413


# ---- ノードへの振り分けと守り ----
def test_models_infer_listing_is_separate_from_chat(client, monkeypatch, mk):
    monkeypatch.setattr(gateway_infer, "local_models", lambda: [{"id": "bge", "object": "model", "role": "embedding", "dim": 3}])
    r = client.get(API + "/models?kind=infer", headers=_h())
    assert r.json()["data"][0]["role"] == "embedding"
    assert all(x.get("role") != "embedding" for x in client.get(API + "/models", headers=_h()).json()["data"])


def test_embeddings_routed_to_node_with_node_key(client, mk):
    m = mk({"bge-r": {"role": "embedding", "dim": 4}}, "mac")
    r = client.post(API + "/embeddings", headers=_h(), json={"model": "bge-r", "input": ["a"]})
    assert r.status_code == 200 and len(r.json()["data"][0]["embedding"]) == 4
    assert m.hits == ["/v1/embeddings"] and m.auth == ["Bearer k-node"]     # 呼び出し元の鍵ではなくノードの鍵
    assert gateway_infer.known_dim("bge-r") == 4


def test_embeddings_never_go_to_a_node_with_another_dimension(client, mk):
    gateway_infer.learn_dim("bge-r", 4)
    wrong = mk({"bge-r": {"role": "embedding", "dim": 8}}, "wrong-dim", dim=8)
    r = client.post(API + "/embeddings", headers=_h(), json={"model": "bge-r", "input": ["a"]})
    assert r.status_code == 409 and wrong.hits == []                         # 次元の違うノードしか無ければ振らず断る
    right = mk({"bge-r": {"role": "embedding", "dim": 4}}, "right-dim", dim=4)
    r = client.post(API + "/embeddings", headers=_h(), json={"model": "bge-r", "input": ["a"]})
    assert r.status_code == 200 and right.hits == ["/v1/embeddings"] and wrong.hits == []


def test_unadvertised_dimension_is_checked_on_the_answer(client, mk):
    gateway_infer.learn_dim("bge-r", 4)
    liar = mk({"bge-r": {"role": "embedding", "dim": 0}}, "liar", dim=16)      # 次元を申告せず、違う長さで返す
    honest = mk({"bge-r": {"role": "embedding", "dim": 0}}, "honest", dim=4)
    nodes.state("honest").stat.ema = 900.0                                    # liar が先に試される
    r = client.post(API + "/embeddings", headers=_h(), json={"model": "bge-r", "input": ["a"]})
    assert r.status_code == 200 and len(r.json()["data"][0]["embedding"]) == 4 and honest.hits
    assert len(liar.hits) + len(honest.hits) >= 1


def test_protected_requests_only_reach_hand_nodes(client, mk):
    ext = mk({"bge-r": {"role": "embedding", "dim": 4}}, "ext", trust="external")
    headers = {**_h(), gateway.CONFIDENTIAL_HEADER: "1"}
    r = client.post(API + "/embeddings", headers=headers, json={"model": "bge-r", "input": ["secret"]})
    assert r.status_code == 503 and ext.hits == []                             # 守る資料はクラウド・外のノードへ回さず失敗
    hand = mk({"bge-r": {"role": "embedding", "dim": 4}}, "hand")
    r = client.post(API + "/embeddings", headers=headers, json={"model": "bge-r", "input": ["secret"]})
    assert r.status_code == 200 and hand.hits and ext.hits == []
    # 守る区分を名乗る要求も同じ
    r = client.post(API + "/rerank", headers={**_h(), "x-data-class": "standard"}, json={"model": "x", "query": "q", "documents": ["d"]})
    assert r.status_code in (404, 503)


def test_rerank_and_audio_routed_and_audio_is_always_protected(client, mk):
    ext = mk({"rr": {"role": "reranker"}, gateway_infer.ASR_MODEL: {"role": "asr"}, gateway_infer.TTS_MODEL: {"role": "tts"}}, "ext", trust="external")
    r = client.post(API + "/rerank", headers=_h(), json={"model": "rr", "query": "q", "documents": ["a", "b"]})
    assert r.status_code == 200 and ext.hits == ["/v1/rerank"]                 # 公開の rerank は external へも可（チャットと同じ）
    r = client.post(API + "/audio/transcriptions", headers=_h(), files={"file": ("a.wav", b"abc", "audio/wav")})
    assert r.status_code == 503 and "/v1/audio/transcriptions" not in ext.hits  # 音声は中身を照合できないので手元だけ
    hand = mk({gateway_infer.ASR_MODEL: {"role": "asr"}, gateway_infer.TTS_MODEL: {"role": "tts"}}, "hand")
    r = client.post(API + "/audio/transcriptions", headers=_h(), files={"file": ("a.wav", b"abc", "audio/wav")}, data={"language": "ja"})
    assert r.status_code == 200 and r.json()["text"] == "node-text" and hand.hits == ["/v1/audio/transcriptions"]
    r = client.post(API + "/audio/speech", headers=_h(), json={"input": "こんにちは", "response_format": "wav"})
    assert r.status_code == 200 and r.content == WAV


# ---- 内部の呼び出し側 ----
def test_rag_embed_uses_node_when_machine_lacks_model_and_matches_direct(mk, monkeypatch):
    from app.models_mgmt import local_llm
    from app.workflows import rag

    mk({"bge-r": {"role": "embedding", "dim": 4}}, "mac")
    monkeypatch.setattr(local_llm, "find", lambda alias: None)
    out = asyncio.run(rag.embed(["a", "b"], "http://127.0.0.1:9/v1", "bge-r", ""))
    assert [v.tolist() for v in out] == [[0.5] * 4, [0.5] * 4]                  # 直に叩いたときと同じ形・値（float32 の配列）
    assert out[0].dtype.name == "float32"


def test_rag_embed_same_machine_keeps_the_existing_road(mk, monkeypatch):
    """同じ機械にあるモデルは今までの道（ensure_ready → post_llm）。ノードは見ない。"""
    from app.models_mgmt import llama, local_llm, runtime_policy
    from app.workflows import rag

    mk({"bge-l": {"role": "embedding", "dim": 4}}, "mac")
    monkeypatch.setattr(local_llm, "find", lambda alias: {"alias": alias})
    calls = []

    async def fake_post(base_url, model, path, payload, **kw):
        calls.append(path)
        return httpx.Response(200, json={"data": [{"embedding": [1.0, 2.0]}]})

    async def ready(base_url, **kw):
        return True

    monkeypatch.setattr(rag, "post_llm", fake_post)
    monkeypatch.setattr(llama, "ensure_ready_by_base_url", ready)
    monkeypatch.setattr(runtime_policy, "ensure_gpu_profile", lambda **kw: None)
    out = asyncio.run(rag.embed(["a"], "http://127.0.0.1:9/v1", "bge-l", ""))
    assert calls == ["/embeddings"] and out[0].tolist() == [1.0, 2.0]


def test_rag_rerank_falls_back_to_node_only_without_local(mk, monkeypatch):
    from app.models_mgmt import llama
    from app.workflows import cpu_reranker, rag

    m = mk({"rr": {"role": "reranker"}}, "mac")
    monkeypatch.setattr(cpu_reranker, "choose", lambda fast: "gpu")
    monkeypatch.setattr(llama, "find_role_instance", lambda role: None)
    matches = [{"text": f"d{i}"} for i in range(6)]
    out = asyncio.run(rag._rerank("q", matches, 2))
    assert [x["text"] for x in out] == ["d0", "d1"] and out[0]["rerank_engine"] == "node" and m.hits == ["/v1/rerank"]
    # ノードが無ければ従来どおり検索の順
    for n in nodes.list_nodes():
        nodes.delete(n["id"])
    assert asyncio.run(rag._rerank("q", matches, 2)) == matches[:2]


def test_asr_and_tts_internal_use_node_only_when_not_installed_locally(mk, monkeypatch):
    from starlette.datastructures import Headers, UploadFile

    from app.speech import supertonic
    from app.workflows import asr

    hand = mk({gateway_infer.ASR_MODEL: {"role": "asr"}, gateway_infer.TTS_MODEL: {"role": "tts"}}, "hand")
    monkeypatch.setattr(asr, "is_ready", lambda: False)
    monkeypatch.setattr(supertonic, "ready", lambda: False)
    up = UploadFile(file=io.BytesIO(b"abc"), filename="a.wav", headers=Headers({"content-type": "audio/wav"}))
    assert asyncio.run(asr.transcribe_local(up))["text"] == "node-text"
    assert asyncio.run(gateway_infer.remote_speech("こんにちは", voice="F2", speed=1.2, lang="ja")) == WAV
    assert hand.hits == ["/v1/audio/transcriptions", "/v1/audio/speech"]
    for n in nodes.list_nodes():
        nodes.delete(n["id"])
    up2 = UploadFile(file=io.BytesIO(b"abc"), filename="a.wav", headers=Headers({"content-type": "audio/wav"}))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(asr.transcribe_local(up2))
    assert exc.value.status_code == 409


def test_same_machine_overhead_is_negligible(mk, monkeypatch):
    """速さ: 同じ機械の埋め込みで増えるのは remote 判定 1 回だけ（nodes.json は更新時刻が同じなら使い回す）。"""
    import time

    from app.models_mgmt import local_llm
    from app.workflows import rag

    monkeypatch.setattr(local_llm, "find", lambda alias: {"alias": alias})
    start = time.perf_counter()
    for _ in range(2000):
        assert asyncio.run(rag._remote_only_embedding("bge-l")) is False
    per_call_ms = (time.perf_counter() - start) / 2000 * 1000
    assert per_call_ms < 1.0, per_call_ms
