"""目的: コンパニオン機器（M5 StopWatch）が Noesis のニュースと知識の地図を見る口（app/companion/news.py・kgmap.py と /api/v1/companion/device/news・kgmap）の試験。外へ通信しない（hub_route.read を偽物に差し替える）。
  ①ニュースの一覧（分野をまたいで 1 枚目ずつ・見出し/出所/時刻/要約/記事 id）②Noesis が落ちているときは理由つきの 503（機器が画面に出せる detail）
  ③地図の PNG は 466×466 で、円の外は黒・隣の一覧が JSON で返る（id で呼び直せる）・名前でも引ける ④非公開の物・辺は描かない ⑤機器の鍵が無ければ 401
  ⑥読み上げは区切りごとの生 PCM（X-Chunks）・読むだけ（POST は読むだけと決まった API だけ・confidential=false）
評価: 偽物のハブに届いた要求（メソッド・道・引数）と、返した PNG の寸法・画素・ヘッダを見る。実機・実 Noesis は PR に記録。
対象: file:backend/app/companion/news.py, file:backend/app/companion/kgmap.py, api:GET /companion/device/news, api:GET /companion/device/news/{article_id}/speech, api:GET /companion/device/kgmap, api:GET /companion/device/kgmap/neighbors
根拠: 2026-12-05 利用者「Noesis のニュースとか、地図とか見られない？」→「地図は知識の地図のこと」。機器は秘密の会話も可だが、Noesis の資料の区分は既存どおり（公開だけ）。"""
from __future__ import annotations

import io

import pytest
from PIL import Image
from sqlalchemy import select

from app.companion import kgmap, news, service, talk
from app.database import SessionLocal
from app.models import CompanionDevice, CompanionPairing
from app.news import hub_link, hub_route
from app.news import noesis_view as nv
from tests.conftest import CSRF_HEADERS

STATION = {"week": "2026-11-30", "fields": [
    {"id": "llm", "name": "ローカル LLM", "flow": "流れ", "cards": [
        {"key": "a", "headline": "llama.cpp が新しい量子化に対応", "summary": "量子化の新方式が入りました。速度が上がります。", "date": "2026-12-05", "last_at": "2026-12-05T01:30:00Z", "source": "Example",
         "article_ids": [101], "things": [{"id": 72, "name": "llama.cpp", "type": "software"}, {"id": 5, "name": "GGUF", "type": "tech"}]},
        {"key": "b", "headline": "二枚目のニュース", "summary": "", "date": "2026-12-05", "article_ids": [102], "things": [{"id": 72, "name": "llama.cpp", "type": "software"}]}]},
    {"id": "gpu", "name": "GPU", "flow": "流れ", "cards": [
        {"key": "c", "headline": "新しい GPU が出た", "summary": "性能が上がった。", "date": "2026-12-04", "article_ids": [201], "things": []},
        {"key": "x", "headline": "記事 id の無いカード", "summary": "x", "date": "2026-12-04", "things": []}]}]}
NAMES = ["GGUF", "量子化", "ROCm", "Vulkan", "HIP", "CUDA", "Metal", "SYCL", "OpenCL", "Qwen", "Gemma", "Llama", "多すぎる 13 番目"]
NEIGHBORS = {"seeds": [{"id": 72, "name": "llama.cpp", "type": "software", "article_count": 40, "sensitivity": "public"}],
             "levels": [{"depth": 1, "nodes": [{"id": 100 + i, "name": n, "type": ["tech", "software", "org", "model"][i % 4], "article_count": 3, "sensitivity": "public"} for i, n in enumerate(NAMES)]
                         + [{"id": 999, "name": "非公開の物", "type": "tech", "sensitivity": "confidential"}],
                         "edges": [{"id": i, "source": 72, "target": 100 + i, "type": ["uses", "supports", "replaces", "competes", "part_of"][i % 5], "confidence": 0.9 - i * 0.02, "evidence_count": 3, "sensitivity": "public"}
                                   for i in range(len(NAMES))]
                         + [{"id": 90, "source": 72, "target": 999, "type": "uses", "confidence": 1.0, "evidence_count": 9, "sensitivity": "public"},
                            {"id": 91, "source": 100, "target": 101, "type": "cites", "confidence": 0.5, "evidence_count": 1, "sensitivity": "public"}]}]}
SEEDS = {"items": [{"id": 5, "name": "GGUF", "type": "tech", "article_count": 9, "sensitivity": "public"}]}


class Hub:
    def __init__(self, **over):
        self.calls, self.over = [], over

    def __call__(self, method, path, **kw):
        self.calls.append((method, path, kw))
        if path in self.over:
            value = self.over[path]
            if isinstance(value, Exception):
                raise value
            return value
        return {"/station": STATION, "/graph/neighbors": NEIGHBORS, "/graph/seeds": SEEDS,
                "/items/301": {"id": 301, "title": "T", "title_ja": "古い記事", "summary_ja": "読み上げの要約です。", "sensitivity": "public"},
                "/retrieve/seeds": {"items": [{"kind": "entity", "id": 72, "name": "llama.cpp", "type": "software", "score": 0.9, "sensitivity": "public"}]}}[path]


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    from app.security.rate_limit import api_rate_limiter

    api_rate_limiter.clear()
    nv.reset(), kgmap.reset(), news.reset()
    for model in (CompanionDevice, CompanionPairing):
        with SessionLocal() as db:
            for row in db.execute(select(model)).scalars():
                db.delete(row)
            db.commit()
    yield
    nv.reset(), kgmap.reset(), news.reset()


@pytest.fixture
def hub(monkeypatch):
    def install(**over):
        h = Hub(**over)
        monkeypatch.setattr(hub_route, "read", h)
        return h

    return install


@pytest.fixture
def key(admin_client):
    code = admin_client.post("/api/v1/companion/pairing-codes", headers=CSRF_HEADERS).json()["code"]
    return admin_client.post("/api/v1/companion/device/pair", json={"code": code, "name": "試験機", "firmware": "t"}).json()["key"]


def _get(admin_client, key, path, **kw):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as bare:      # Cookie 無し。機器の鍵だけ
        return bare.get(f"/api/v1/companion/device{path}", headers={"Authorization": f"Bearer {key}"} if key else {}, **kw)


def test_news_list_round_robins_fields_and_skips_cards_without_article_id(admin_client, key, hub):
    hub()
    r = _get(admin_client, key, "/news?limit=8")
    assert r.status_code == 200
    items = r.json()["items"]
    assert [i["id"] for i in items] == [101, 201, 102]      # 分野の 1 枚目ずつ → 2 枚目。記事 id の無いカードは入れない
    first = items[0]
    assert first["headline"].startswith("llama.cpp") and first["source"] == "Example" and first["summary"] and first["when"] and first["things"][0]["name"] == "llama.cpp"
    assert len(_get(admin_client, key, "/news?limit=1").json()["items"]) == 1


def test_news_when_noesis_is_down_returns_reason(admin_client, key, hub):
    hub(**{"/station": hub_link.HubError("届かない", 0)})
    r = _get(admin_client, key, "/news")
    assert r.status_code == 503 and "Noesis に届きません" in r.json()["detail"]
    hub(**{"/station": hub_link.HubError("未接続", 409)})
    assert "つながっていません" in _get(admin_client, key, "/news").json()["detail"]


def test_device_key_required(admin_client, hub):
    hub()
    for path in ("/news", "/news/101/speech", "/kgmap", "/kgmap/neighbors"):
        assert _get(admin_client, None, path).status_code == 401
        assert _get(admin_client, "cdk_wrong", path).status_code == 401


def test_kgmap_png_is_466_square_black_outside_circle_and_lists_neighbors(admin_client, key, hub):
    h = hub()
    r = _get(admin_client, key, "/kgmap?entity=72")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.headers["x-center-id"] == "72"
    img = Image.open(io.BytesIO(r.content))
    assert img.size == (466, 466)
    rgb = img.convert("RGB")
    assert all(rgb.getpixel(p) == (0, 0, 0) for p in ((0, 0), (465, 0), (0, 465), (465, 465), (20, 60)))      # 丸い画面の外（四隅）は黒
    assert any(rgb.getpixel((x, 233)) != (0, 0, 0) for x in range(100, 366))      # 中に描いてある
    nb = _get(admin_client, key, "/kgmap/neighbors?entity=72").json()
    assert nb["center"]["id"] == 72 and len(nb["neighbors"]) == kgmap.MAX_NEIGHBORS
    names = [n["name"] for n in nb["neighbors"]]
    assert "非公開の物" not in names and "多すぎる 13 番目" not in names and nb["neighbors"][0]["name"] == "GGUF"
    assert {"id", "name", "type", "rel", "rel_label"} <= set(nb["neighbors"][0])
    posts = [c for c in h.calls if c[1] == "/graph/neighbors"]
    assert len(posts) == 1 and posts[0][2]["json_body"]["confidential"] is False      # PNG と一覧で Noesis へ 1 回・公開の範囲


def test_kgmap_resolves_name_and_defaults_to_todays_prominent_thing(admin_client, key, hub):
    h = hub()
    assert _get(admin_client, key, "/kgmap?entity=llama.cpp").headers["x-center-id"] == "72"
    kgmap.reset()
    r = _get(admin_client, key, "/kgmap")      # 今日のニュースで最も出てくる物（llama.cpp は 2 枚のカードに付く）
    assert r.status_code == 200 and r.headers["x-center-id"] == "72"
    assert all(c[0] == "GET" or c[1] in ("/graph/neighbors", "/retrieve/seeds") for c in h.calls)      # 読むだけの API だけ


def test_kgmap_unknown_name_is_404_and_noesis_down_is_503(admin_client, key, hub):
    hub(**{"/retrieve/seeds": {"items": []}})
    assert _get(admin_client, key, "/kgmap?entity=nothing").status_code == 404
    kgmap.reset()
    hub(**{"/graph/neighbors": hub_link.HubError("down", 0)})
    r = _get(admin_client, key, "/kgmap?entity=72")
    assert r.status_code == 503 and "届きません" in r.json()["detail"]


def test_kgmap_hides_nonpublic_center(admin_client, key, hub):
    hub(**{"/graph/neighbors": {"seeds": [{"id": 1, "name": "秘", "type": "tech", "sensitivity": "confidential"}], "levels": []}})
    assert _get(admin_client, key, "/kgmap?entity=1").status_code == 503


def test_news_speech_returns_pcm_chunks(admin_client, key, hub, monkeypatch):
    hub()
    spoken = []

    async def synth(text, *_args, **_kw):
        spoken.append(text)
        return b"\x01\x00" * 50

    monkeypatch.setattr(talk, "synthesize_pcm", synth)
    _get(admin_client, key, "/news")
    r = _get(admin_client, key, "/news/101/speech?n=0")
    assert r.status_code == 200 and r.content == b"\x01\x00" * 50 and r.headers["x-sample-rate"] == "24000" and int(r.headers["x-chunks"]) >= 1
    assert "llama.cpp" in spoken[0]
    from urllib.parse import unquote
    assert unquote(r.headers["x-chunk-text"]) == " ".join(spoken[0].split()) and r.headers["x-chunk-text"].isascii()  # 字幕は読み上げた区切りと同じ文字
    assert _get(admin_client, key, f"/news/101/speech?n={r.headers['x-chunks']}").status_code == 404
    # 一覧に無い記事は Noesis から 1 件読む
    r2 = _get(admin_client, key, "/news/301/speech")
    assert r2.status_code == 200 and "古い記事" in spoken[-1]


def test_render_handles_long_japanese_names_and_zero_neighbors():
    data = {"center": {"id": 1, "name": "とても長い名前の中心の物でも二行に収まる", "type": "org"}, "neighbors": [], "side_edges": []}
    assert Image.open(io.BytesIO(kgmap.render(data))).size == (466, 466)
    data["neighbors"] = [{"id": i + 2, "name": "非常に長い名前の隣の物" * 2, "type": "tech", "rel": "uses", "rel_label": "使う", "confidence": 0.5} for i in range(12)]
    assert Image.open(io.BytesIO(kgmap.render(data))).size == (466, 466)
