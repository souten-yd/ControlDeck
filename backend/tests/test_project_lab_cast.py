"""目的: Project Lab「声と立ち絵」が、プロジェクトの中だけに保存し、作業列で順に回り、確認待ちから採用／別の候補／作り直しまで進めること。
評価: SonicForge・MediaForge・VLM は偽物（cast_exec.executors）に差し替える。人物の取り込み・パス脱出の拒否・声（候補4→選ぶ→試作→採用／別の候補／作り直し・同名の声は消さず失敗）・立ち絵（4案→選ぶ→別の案／作り直し→採用）・新しい人物（立ち絵→説明文→声）・再起動からの復旧・Irodori の注意（日本語・長さ・〈〉の独白を外す）を確かめる。
根拠: 2026-12-09 利用者の依頼（声と立ち絵の見直しを画面のボタンだけで回す）。本番の Add-on は試験で使わない（AGENTS.md）。
対象: feature:project-lab, file:backend/app/project_lab/cast_flow.py, file:backend/app/project_lab/cast_store.py, file:backend/app/project_lab/cast_router.py, file:backend/app/project_lab/cast_bulk.py
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.project_lab import cast_exec, cast_flow, cast_store, service
from tests.conftest import CSRF_HEADERS

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class FakeExecutors:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.voices: dict[str, str] = {}
        self.deleted: list[str] = []
        self.seq = 0
        self.fail_image = False
        self.sizes: list = []
        self.reject: dict[str, int] = {}
        self.describe_answer = "説明文: 28歳の女性。落ち着いた中音で、ゆっくり話す。\n読む文: ここから先は、私が案内します。"

    async def voice_cast(self, user, payload, *, subject):
        self.calls.append(("voice_cast", payload))
        stage = payload["stage"]
        if stage == "design":
            rows = [{"index": i + 1, "seed": s, "status": "ok", "asset_id": f"asset:v{payload['seeds'][0]}-{i}",
                     "sec": 6.0, "f0_median_hz": 200.0, "violations": [], "cer": 0.05 * i}
                    for i, s in enumerate(payload["seeds"][:payload["candidates"]])]
            return {"stage": "design", "candidates": rows, "chosen_asset_id": rows[1]["asset_id"], "reason": "テスト"}
        if stage == "preset":
            self.seq += 1
            voice_id = f"voice:{self.seq:036d}"
            self.voices[voice_id] = payload["voice_name"]
            return {"stage": "preset", "voice_id": voice_id}
        lines = []
        for i, l in enumerate(payload["lines"]):
            left = self.reject.get(l["key"], 0)
            if left:   # 関門を通らない行（reject[key] 回まで）
                self.reject[l["key"]] = left - 1
                lines.append({"key": l["key"], "text": l["text"], "status": "rejected", "asset_id": f"asset:r{i}", "cer": 0.9,
                              "reason": "誤り率が高い", "attempts": [{"asset_id": f"asset:r{i}", "cer": 0.9, "reason": "誤り率が高い"}]})
                continue
            lines.append({"key": l["key"], "text": l["text"], "status": "ok", "asset_id": f"asset:t{i}", "cer": 0.02,
                          "attempts": [{"asset_id": f"asset:t{i}", "cer": 0.02, "added_ratio": 1.0, "spoken_sec": 3.0}]})
        return {"stage": "synth", "lines": lines, "ok_count": len(lines), "rejected_count": 0}

    async def voice_list(self, user):
        return [{"voice_id": k, "name": v} for k, v in self.voices.items()]

    async def voice_delete(self, user, voice_id):
        self.deleted.append(voice_id)
        self.voices.pop(voice_id, None)

    clone_fail = False

    async def voice_clone(self, user, *, name, path, ref_text, model=""):
        self.calls.append(("voice_clone", name, str(path), ref_text, model))
        if self.clone_fail:
            raise cast_exec.ExecError("clone できません")
        self.seq += 1
        voice_id = f"voice:{self.seq:036d}"
        self.voices[voice_id] = name
        return {"voice_id": voice_id, "engine": "tts.irodori"}

    heard: dict[str, str] = {}

    async def transcribe(self, user, path):
        self.calls.append(("transcribe", str(path)))
        return self.heard.get(Path(path).stem, "")

    def read_grant(self, user, path):
        self.calls.append(("grant", str(path)))
        return "grant:00000000-0000-0000-0000-000000000001"

    async def image_job(self, user, *, operation, intent, seed, grant_id, size=None):
        self.calls.append(("image", operation, intent, seed, grant_id))
        self.sizes.append(size)
        if self.fail_image:
            raise cast_exec.ExecError("画像を作れません")
        return f"asset_{seed:032d}"

    async def fetch(self, user, addon, asset_id, *, subject):
        return PNG if addon == cast_exec.MEDIA else WAV

    async def describe(self, prompt, image, model=""):
        self.calls.append(("describe", prompt))
        return self.describe_answer, "fake-vlm"

    llm_fail = False

    async def llm_text(self, system, prompt, model=""):
        self.calls.append(("llm", system, prompt, model))
        if self.llm_fail:
            raise cast_exec.ExecError("手元の LLM が使えません")
        if "声の演出家" in system:
            return "35歳の女性。低めで落ち着いた、少し色気のある大人の声。ゆっくり話す。", "fake-llm"
        return "Same character as the reference portrait, but 60 years old, male, white hair. Keep the exact same art style.", "fake-llm"


@pytest.fixture()
def env(admin_client, tmp_path, monkeypatch):
    cast_flow.reset_for_tests()
    root = tmp_path / "CodeDEV"
    project = root / "demo"
    (project / "art").mkdir(parents=True)
    (project / "art" / "a.png").write_bytes(PNG)
    (project / "art" / "lines.json").write_text(json.dumps(
        ["分かってる。", "〈心の声〉ここは危ない", "連れている避難民は四十六人。冬を越す屋根がいる。", "読め。", "もう一度言う。", "最後の台詞です。"],
        ensure_ascii=False), encoding="utf-8")
    cast = {"characters": [
        {"id": "p1", "name": "架空の甲", "role": "司令官", "gender": "男", "age": 43, "image": "art/a.png",
         "caption": "43歳の男性。低くかすれた声。", "ref_text": "灰の傭兵団の代表だ。受け入れろとは言わない。", "lines": "art/lines.json"},
        {"id": "p2", "name": "架空の乙", "gender": "女", "age": 30, "image": "art/a.png",
         "caption": "30歳の女性。落ち着いた声。", "ref_text": "こちら通信室、聞こえますか。応答をください。"}]}
    (project / "art" / "cast-src.json").write_text(json.dumps(cast, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(service, "project_root", lambda: root.resolve())
    fake = FakeExecutors()
    monkeypatch.setattr(cast_exec, "executors", fake)
    monkeypatch.setattr(cast_flow, "kick", lambda: None)   # 列は試験が自分で回す（drain）
    monkeypatch.setattr(cast_exec, "availability", lambda permissions, *, image=False: None)   # Add-on は使える前提（使えない場合は専用の試験）
    r = admin_client.post("/api/v1/project-lab/projects/demo/cast/import", json={"path": "art/cast-src.json"},
                          headers=CSRF_HEADERS)
    assert r.status_code == 200, r.text
    yield admin_client, project, fake
    cast_flow.reset_for_tests()


BASE = "/api/v1/project-lab/projects/demo/cast"


def _post(client, path, body=None, method="post"):
    r = getattr(client, method)(BASE + path, json=body if body is not None else {}, headers=CSRF_HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def _run():
    asyncio.run(cast_flow.drain())


def _person(client, pid="p1"):
    return client.get(f"{BASE}/people/{pid}").json()


def _submit(client, pid, **request):
    _post(client, f"/people/{pid}/request", request, method="put")
    out = _post(client, f"/people/{pid}/submit")
    _enqueue_from_state(client, pid)
    return out


def _enqueue_from_state(client, pid):
    """kick を無効にしているので、API が列へ入れた分は _PENDING に入っている。"""
    return None


def test_import_rejects_escape_and_bad_shape(env, tmp_path):
    client, project, _ = env
    for bad in ("../x.json", "/etc/passwd", "art/missing.json", "art/a.png"):
        r = client.post(BASE + "/import", json={"path": bad}, headers=CSRF_HEADERS)
        assert r.status_code == 422, bad
    (project / "art" / "bad.json").write_text(json.dumps({"characters": [{"id": "../x"}]}), encoding="utf-8")
    assert client.post(BASE + "/import", json={"path": "art/bad.json"}, headers=CSRF_HEADERS).status_code == 422
    (project / "art" / "evil.json").write_text(json.dumps({"characters": [{"id": "z", "image": "../../etc/x.png"}]}))
    assert client.post(BASE + "/import", json={"path": "art/evil.json"}, headers=CSRF_HEADERS).status_code == 422
    overview = client.get(BASE).json()
    assert [p["person"]["id"] for p in overview["people"]] == ["p1", "p2"]
    assert overview["counts"] == {"idle": 2}


def test_unauthenticated_and_file_endpoint(env):
    client, project, _ = env
    r = client.get(f"{BASE}/file", params={"path": "art/a.png"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    # 作り直しは同じ名前へ上書きするので、毎回 ETag で確かめさせる（古い立ち絵が出た・2026-12-09）。画面が付ける v は受け流す
    assert r.headers["cache-control"] == "private, no-cache" and r.headers.get("etag")
    assert client.get(f"{BASE}/file", params={"path": "art/a.png", "v": "2026-12-09T21:29:28+0900"}).status_code == 200
    assert client.get(f"{BASE}/file", params={"path": "../x.png"}).status_code == 404
    assert client.get(f"{BASE}/file", params={"path": "art/lines.json"}).status_code == 404   # 媒体だけ
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as anonymous:
        assert anonymous.get(BASE).status_code == 401
        assert anonymous.post(BASE + "/people/p1/submit", headers=CSRF_HEADERS).status_code in (401, 403)


def test_voice_full_flow_design_trial_adopt(env):
    client, project, fake = env
    _post(client, "/people/p1/request", {"fix": "voice", "gender": "女", "age": 35, "note": "低めで色っぽく"}, method="put")
    assert _person(client)["status"] == "draft"
    view = _post(client, "/people/p1/submit")
    assert view["request"]["locked"] and view["status"] == "submitted"
    assert _post_locked_edit_refused(client)
    _run()
    view = _person(client)
    assert view["status"] == "review"
    voice = view["flow"]["voice"]
    assert voice["stage"] == "select" and len(voice["candidates"]) == 4 and voice["recommended"] == 1
    design = [c for c in fake.calls if c[0] == "voice_cast" and c[1]["stage"] == "design"][0][1]
    assert design["character"]["caption"].startswith("35歳の女性")   # 先頭の歳・性別だけ直る
    assert voice["caption_by"] == {"by": "llm", "model": "fake-llm"}   # メモは手元の LLM が説明文へ反映する
    assert any(c[0] == "llm" and "低めで色っぽく" in c[2] for c in fake.calls)
    for cand in voice["candidates"]:
        assert (project / cand["file"]).is_file()
        assert cand["file"].startswith(".controldeck/cast/rounds/p1/voice-1/")
    _post(client, "/people/p1/voice/star", {"index": 3})
    _post(client, "/people/p1/voice/pick", {"index": 2})
    _run()
    trial = _person(client)["flow"]["voice"]["trial"]
    texts = [row["text"] for row in trial["lines"]]
    assert len(texts) == 4 and not any("〈" in t for t in texts)
    assert trial["excluded"] and "独白" in trial["excluded"][0]["reason"]
    assert fake.voices and list(fake.voices.values()) == ["demo-p1-trial"]
    # 句読点だけ変えて読み直す（同じ仮の声を使い回す）
    _post(client, "/people/p1/voice/retrial", {"mode": "punctuation"})
    _run()
    again = _person(client)["flow"]["voice"]["trial"]
    assert again["variant"] == 1 and again["lines"][0]["text"] == texts[0]
    spoken = [c for c in fake.calls if c[0] == "voice_cast" and c[1]["stage"] == "synth"][-1][1]["lines"][0]["text"]
    assert spoken != texts[0] and texts[0].rstrip("。") in spoken
    assert len(fake.voices) == 1
    _post(client, "/people/p1/voice/adopt")
    _run()
    view = _person(client)
    assert view["status"] == "done" and view["flow"]["voice"]["stage"] == "adopted"
    assert list(fake.voices.values()) == ["demo-p1"] and len(fake.deleted) == 1
    adopted = project / ".controldeck/cast/adopted/p1"
    record = json.loads((adopted / "voice.json").read_text(encoding="utf-8"))
    assert record["voice_name"] == "demo-p1" and (project / record["sample"]).is_file()
    assert view["current"]["voice"]["voice_name"] == "demo-p1"
    assert [h["kind"] for h in view["history"]][-2:] == ["adopt", "accept"]   # 採用の後、全台詞の作り直しは既定では積まない（auto_lines_after_adopt）
    # 別プロジェクトや CodeDEV の他の場所には何も書かれていない
    assert not (project.parent / ".controldeck").exists()


def test_caption_falls_back_to_rule_when_llm_is_down_and_user_edit_wins(env):
    client, project, fake = env
    fake.llm_fail = True
    _submit(client, "p1", fix="voice", gender="女", age=35, note="低めで")
    _run()
    voice = _person(client)["flow"]["voice"]
    assert voice["caption_by"]["by"] == "rule" and "追加の注文" in voice["caption_used"] and voice["caption_used"].startswith("35歳の女性")
    _post(client, "/people/p1/voice/caption", {"caption": "35歳の女性。自分で直した説明文です。"}, method="put")
    _post(client, "/people/p1/voice/redo", {"note": ""})
    _run()
    voice = _person(client)["flow"]["voice"]
    assert voice["caption_by"] == {"by": "user"} and voice["caption_used"].endswith("自分で直した説明文です。")


def test_image_prompt_is_written_by_local_llm_and_editable(env):
    client, project, fake = env
    _submit(client, "p1", fix="image", age=60, gender="男", note="白髪にして")
    _run()
    image = _person(client)["flow"]["image"]
    assert image["prompt_by"] == {"by": "llm", "model": "fake-llm"} and "white hair" in image["prompt"]
    assert any("white hair" in c[2] for c in fake.calls if c[0] == "image")
    _post(client, "/people/p1/image/prompt", {"prompt": "Edited by the user."}, method="put")
    _post(client, "/people/p1/image/redo", {"note": ""})
    _run()
    assert any(c[2].startswith("Edited by the user.") for c in fake.calls if c[0] == "image")


def test_cast_settings_model_is_passed_to_llm(env):
    client, project, fake = env
    _post(client, "/settings", {"llm_model": "my-local-model"}, method="put")
    _submit(client, "p1", fix="image", age=60, gender="男")
    _run()
    assert [c for c in fake.calls if c[0] == "llm"][0][3] == "my-local-model"


def _post_locked_edit_refused(client) -> bool:
    r = client.put(BASE + "/people/p1/request", json={"fix": "image"}, headers=CSRF_HEADERS)
    return r.status_code in (409, 422)


def test_voice_other_and_redo_change_seed_and_clean_trial_voice(env):
    client, project, fake = env
    _submit(client, "p1", fix="voice")
    _run()
    first = _person(client)["flow"]["voice"]
    _post(client, "/people/p1/voice/pick", {"index": 1})
    _run()
    assert len(fake.voices) == 1
    _post(client, "/people/p1/voice/other")
    _run()
    voice = _person(client)["flow"]["voice"]
    assert voice["stage"] == "select" and voice["chosen"] is None and not fake.voices and len(fake.deleted) == 1
    _post(client, "/people/p1/voice/pick", {"index": 3})
    _run()
    _post(client, "/people/p1/voice/redo", {"note": "もっと低く"})
    _run()
    voice = _person(client)["flow"]["voice"]
    assert voice["stage"] == "select" and voice["round"] == 2 and not fake.voices
    assert [c["seed"] for c in voice["candidates"]] != [c["seed"] for c in first["candidates"]]
    assert any(c[0] == "llm" and "もっと低く" in c[2] for c in fake.calls)
    assert voice["candidates"][0]["file"].startswith(".controldeck/cast/rounds/p1/voice-2/")


def test_voice_adopt_refuses_when_same_name_exists(env):
    client, project, fake = env
    fake.voices["voice:other"] = "demo-p1"
    _submit(client, "p1", fix="voice")
    _run()
    _post(client, "/people/p1/voice/pick", {"index": 1})
    _run()
    _post(client, "/people/p1/voice/adopt")
    _run()
    view = _person(client)
    assert view["flow"]["voice"]["stage"] == "trial" and "同じ名前" in view["flow"]["voice"]["error"]
    assert "voice:other" in fake.voices and "voice:other" not in fake.deleted   # 消さない
    assert view["status"] != "done" and view["has_error"]


def test_image_flow_four_candidates_other_redo_adopt(env):
    client, project, fake = env
    _submit(client, "p1", fix="image", age=60, gender="男", note="白髪にする")
    _run()
    image = _person(client)["flow"]["image"]
    assert image["stage"] == "select" and len(image["candidates"]) == 4 and image["mode"] == "edit"
    edit = [c for c in fake.calls if c[0] == "image"]
    assert len(edit) == 4 and all(c[1] == "image.edit" and c[4].startswith("grant:") for c in edit)
    assert "60 years old" in edit[0][2] and "Keep the exact same art style" in edit[0][2]
    assert len({c[3] for c in edit}) == 4
    assert fake.sizes and all(size and size[1] > size[0] for size in fake.sizes)   # 正方形にしない（縦長の既定）
    grants = [c for c in fake.calls if c[0] == "grant"]
    assert Path(grants[0][1]).resolve().is_relative_to(project.resolve())
    _post(client, "/people/p1/image/pick", {"index": 2})
    assert _person(client)["flow"]["image"]["stage"] == "picked"
    _post(client, "/people/p1/image/other")
    assert _person(client)["flow"]["image"]["stage"] == "select"
    _post(client, "/people/p1/image/pick", {"index": 1})
    _post(client, "/people/p1/image/redo", {"note": "もう少し若く"})
    _run()
    image = _person(client)["flow"]["image"]
    assert image["round"] == 2 and len(image["candidates"]) == 4 and image["stage"] == "select"
    assert image["candidates"][0]["file"].startswith(".controldeck/cast/rounds/p1/image-2/")
    assert any("もう少し若く" in c[2] for c in fake.calls if c[0] == "image")
    _post(client, "/people/p1/image/pick", {"index": 3})
    _post(client, "/people/p1/image/adopt")
    view = _person(client)
    assert view["status"] == "done" and (project / view["current"]["image"]["file"]).is_file()
    assert (project / "art" / "a.png").read_bytes() == PNG   # ゲームの素材（元の絵）には触らない


def test_image_failure_then_retry(env):
    client, project, fake = env
    fake.fail_image = True
    _submit(client, "p1", fix="image", age=50)
    _run()
    view = _person(client)
    assert view["has_error"] and view["flow"]["image"]["error"]
    fake.fail_image = False
    _post(client, "/people/p1/retry", {"target": "image"})
    _run()
    assert _person(client)["flow"]["image"]["stage"] == "select"


def test_either_done_with_one_and_match_is_done_at_once(env):
    client, project, fake = env
    out = _submit(client, "p2", fix="match")
    assert out["status"] == "done"
    _submit(client, "p1", fix="either")
    _run()
    _post(client, "/people/p1/image/pick", {"index": 1})
    _post(client, "/people/p1/image/adopt")
    assert _person(client)["status"] == "done"


def test_new_person_flow_profile_image_describe_voice(env):
    client, project, fake = env
    r = client.post(BASE + "/people", json={"id": "n1", "name": "新人", "gender": "女", "age": 28, "role": "通信士",
                                            "personality": "冷静", "look": "短い黒髪", "speech_style": "丁寧"},
                    headers=CSRF_HEADERS)
    assert r.status_code == 201
    assert client.post(BASE + "/people", json={"id": "n1"}, headers=CSRF_HEADERS).status_code == 422
    _submit(client, "n1")
    _run()
    view = _person(client, "n1")
    assert view["flow"]["image"]["mode"] == "generate"
    assert [c for c in fake.calls if c[0] == "image"][0][1] == "image.generate"
    assert view["flow"]["image"]["prompt_by"]["by"] == "llm"
    _post(client, "/people/n1/image/pick", {"index": 1})
    _post(client, "/people/n1/image/adopt")
    _run()
    view = _person(client, "n1")
    assert view["flow"]["describe"]["stage"] == "ready" and view["status"] == "review"
    assert view["flow"]["describe"]["caption"].startswith("28歳の女性")
    _post(client, "/people/n1/describe", {"caption": "28歳の女性。柔らかい低めの声。"}, method="put")
    _post(client, "/people/n1/describe/confirm")
    _run()
    view = _person(client, "n1")
    assert view["flow"]["voice"]["stage"] == "select"
    saved = cast_store.find_person(project, "n1")
    assert saved["caption"].startswith("28歳の女性。柔らかい") and saved["ref_text"]


def test_recover_marks_running_failed_and_requeues_queued(env, tmp_path):
    client, project, fake = env
    _submit(client, "p1", fix="voice")
    cast_flow.reset_for_tests()
    with cast_store.mutate(project) as state:
        state["people"]["p1"]["flow"]["voice"]["job"]["state"] = "running"
    assert asyncio.run(cast_flow.recover_all()) == 0
    view = _person(client)
    assert "再起動" in view["flow"]["voice"]["error"] and view["has_error"]
    _post(client, "/people/p1/retry", {"target": "voice"})
    cast_flow.reset_for_tests()
    assert asyncio.run(cast_flow.recover_all()) == 1   # queued は列へ戻る
    _run()
    assert _person(client)["flow"]["voice"]["stage"] == "select"


def test_irodori_lint_and_line_filter():
    person = {"caption": "A calm voice, 40 years old man", "ref_text": "短い"}
    texts = [w["text"] for w in cast_flow.lint_person(person, None)]
    assert any("日本語" in t for t in texts) and any("歳と性別" in t for t in texts) and any("15〜40" in t for t in texts)
    assert cast_flow.lint_person({"caption": "43歳の男性。低い声。", "ref_text": "灰の傭兵団の代表だ。受け入れろとは言わない。"}, None) == []
    assert cast_flow.line_problem("〈独白〉聞こえる") and cast_flow.line_problem("普通の台詞です。") is None
    assert cast_flow.line_problem("★★★★★★★★★★★") is not None
    assert len({cast_flow.punctuation_variant("行くぞ、急げ。", i) for i in range(4)}) == 4
    assert cast_flow.retarget_caption("43歳の男性、元傭兵。低い声。", "女", 35) == "35歳の女性、元傭兵。低い声。"


def test_paths_never_leave_project(tmp_path):
    project = (tmp_path / "p").resolve()
    project.mkdir()
    (tmp_path / "out").mkdir()
    (project / "link").symlink_to(tmp_path / "out")
    for bad in ("../x", "/abs", "a/../../x", "link/x.png", "a\\b", "~/x"):
        with pytest.raises(cast_store.CastError):
            cast_store.safe_relative(project, bad)


def test_import_candidates_lists_cast_json_only(env):
    """目的: 取り込みの欄でパスを手で打たずに選べる（本番で初期値 cast.json と置いた名前が違い「見つかりません」になった 12/09）。
    根拠: 人物の台帳の形の JSON だけを浅い順に出し、隠しフォルダ・台帳でない JSON・symlink は出さない。"""
    client, project, _ = env
    (project / "cast.json").write_text(json.dumps([{"id": "q1", "name": "架空の丙"}], ensure_ascii=False), encoding="utf-8")
    (project / "package.json").write_text(json.dumps({"name": "x"}), encoding="utf-8")
    (project / ".controldeck" / "cast").mkdir(parents=True, exist_ok=True)
    (project / ".controldeck" / "hidden.json").write_text(json.dumps({"characters": [{"id": "h"}]}), encoding="utf-8")
    (project / "link.json").symlink_to(project / "cast.json")
    items = client.get(BASE + "/import-candidates").json()["items"]
    assert items == [{"path": "cast.json", "people": 1}, {"path": "art/cast-src.json", "people": 2}]


# ---- 声のプリセット（正本）----

def _adopt_voice(client, pick=2):
    _post(client, "/people/p1/voice/pick", {"index": pick})
    _run()
    _post(client, "/people/p1/voice/adopt")
    _run()


def test_adopt_writes_preset_and_index_and_versions(env):
    """目的: 採用が presets/<id>.json（正本）と index.json に残り、再採用で前の版の音と JSON が v<N>/ へ移って版が増える。根拠: 利用者 12/09「声のプリセットは Project Lab に保管して欲しい」。上書きで前の声が失われていた。"""
    client, project, fake = env
    _submit(client, "p1", fix="voice")
    _run()
    _adopt_voice(client)
    presets = project / ".controldeck/cast/presets"
    p1 = json.loads((presets / "p1.json").read_text(encoding="utf-8"))
    assert p1["version"] == 1 and p1["voice_name"] == "demo-p1" and p1["candidate"] == 2
    assert p1["caption_source"]["by"] and p1["previous"] == [] and p1["sample"].endswith("voice-sample.wav")
    assert (project / p1["sample"]).is_file() and all((project / row["file"]).is_file() for row in p1["lines"] if row["file"])
    index = json.loads((presets / "index.json").read_text(encoding="utf-8"))
    assert [(r["id"], r["version"], r["voice_name"]) for r in index["presets"]] == [("p1", 1, "demo-p1")]
    first_voice = p1["voice_id"]
    # 再採用: 前の版の音と JSON は v1/ へ移り、版が増える。前の声は消え、新しい見本で作り直す
    _post(client, "/people/p1/cancel")
    _submit(client, "p1", fix="voice")
    _run()
    _adopt_voice(client, pick=3)
    p2 = json.loads((presets / "p1.json").read_text(encoding="utf-8"))
    assert p2["version"] == 2 and p2["voice_id"] != first_voice and first_voice in fake.deleted
    assert len(p2["previous"]) == 1 and p2["previous"][0]["version"] == 1
    old = p2["previous"][0]
    assert old["sample"].startswith(".controldeck/cast/adopted/p1/v1/") and (project / old["sample"]).is_file()
    assert (project / ".controldeck/cast/adopted/p1/v1/voice.json").is_file()
    assert (project / p2["sample"]).is_file() and p2["sample"] != old["sample"]
    legacy = json.loads((project / ".controldeck/cast/adopted/p1/voice.json").read_text(encoding="utf-8"))
    assert legacy["voice_id"] == p2["voice_id"]
    view = _person(client)
    assert view["preset"]["version"] == 2 and view["current"]["voice"]["version"] == 2
    assert list(fake.voices.values()) == ["demo-p1"]


def test_existing_adoption_is_imported_into_presets(env):
    """目的: presets が無く adopted/<id>/voice.json だけがある既存の採用を、一覧の読み込みで取り込む。根拠: 本番の採用済み（ChaosHead f0_9）は presets 導入前に作られた。"""
    client, project, _ = env
    folder = project / ".controldeck/cast/adopted/p2"
    (folder / "lines").mkdir(parents=True)
    (folder / "voice-sample.wav").write_bytes(WAV)
    (folder / "lines/line-1.wav").write_bytes(WAV)
    (folder / "voice.json").write_text(json.dumps({
        "voice_name": "demo-p2", "voice_id": "voice:old", "caption": "30歳の女性。", "ref_text": "こちら通信室。",
        "seed": 7, "round": 1, "at": "2026-12-09T16:00:00+0900",
        "sample": ".controldeck/cast/adopted/p2/voice-sample.wav",
        "lines": [{"text": "あ", "file": ".controldeck/cast/adopted/p2/lines/line-1.wav"}]}, ensure_ascii=False), encoding="utf-8")
    overview = client.get(BASE).json()
    assert [p["id"] for p in overview["presets"]] == ["p2"]
    preset = overview["presets"][0]
    assert preset["version"] == 1 and preset["voice_id"] == "voice:old" and preset["gender"] == "女" and preset["name"] == "架空の乙"
    assert (project / ".controldeck/cast/presets/index.json").is_file()
    assert client.get(BASE).json()["presets"][0]["version"] == 1   # 2 回目は作り直さない


def test_sonic_status_and_reregister(env):
    """目的: SonicForge の声の有無を present/missing で返し、無いときは保管した見本の音から同じ名前で作り直して voice_id を書き換える（版は増えない）。根拠: 声の実体が消えると戻す道が無かった。"""
    client, project, fake = env
    _submit(client, "p1", fix="voice")
    _run()
    _adopt_voice(client)
    voice_id = _person(client)["preset"]["voice_id"]
    status = client.get(BASE + "/presets/sonic-status").json()
    assert status["ok"] and status["status"] == {"p1": "present"}
    # 声の実体が消えた
    fake.voices.clear()
    assert client.get(BASE + "/presets/sonic-status").json()["status"] == {"p1": "missing"}
    _post(client, "/people/p1/voice/reregister")
    _run()
    view = _person(client)
    new_id = view["preset"]["voice_id"]
    assert new_id != voice_id and fake.voices == {new_id: "demo-p1"} and view["preset"]["version"] == 1
    call = [c for c in fake.calls if c[0] == "voice_clone"][0]
    assert call[1] == "demo-p1" and call[2].endswith("adopted/p1/voice-sample.wav") and call[3]
    assert not view["flow"]["voice"]["error"] and view["history"][-1]["kind"] == "reregister"
    assert client.get(BASE + "/presets/sonic-status").json()["status"] == {"p1": "present"}
    # 既にあるなら何もしない
    n = len([c for c in fake.calls if c[0] == "voice_clone"])
    _post(client, "/people/p1/voice/reregister")
    _run()
    assert len([c for c in fake.calls if c[0] == "voice_clone"]) == n


def test_reregister_refuses_same_name_other_voice_and_reports_failure(env):
    """目的: 同名の別の声があるときは消さず失敗にし、clone の失敗は画面へ理由つきで出す。プリセットが無い人は断る。根拠: 既存の決まり（別の声を勝手に消さない）。"""
    client, project, fake = env
    _submit(client, "p1", fix="voice")
    _run()
    _adopt_voice(client)
    fake.voices.clear()
    fake.voices["voice:other"] = "demo-p1"
    _post(client, "/people/p1/voice/reregister")
    _run()
    view = _person(client)
    assert "同じ名前" in view["flow"]["voice"]["error"] and "voice:other" in fake.voices and not fake.deleted[1:]
    assert not [c for c in fake.calls if c[0] == "voice_clone"]
    assert client.get(BASE + "/presets/sonic-status").json()["status"] == {"p1": "name_conflict"}
    fake.voices.clear()
    fake.clone_fail = True
    _post(client, "/people/p1/retry", {"target": "voice"})
    _run()
    assert "clone できません" in _person(client)["flow"]["voice"]["error"]
    # プリセットが無い人物は断る
    r = client.post(BASE + "/people/p2/voice/reregister", json={}, headers=CSRF_HEADERS)
    assert r.status_code == 422


# ---- 全台詞の作り直し ----

def _lines_json(project, count, extra=None):
    items = [{"id": f"l{i + 1}", "text": f"これは{i + 1}番目の台詞です。"} for i in range(count)]
    items += extra or []
    (project / "art" / "lines.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")


def _synth_calls(fake):
    return [c[1] for c in fake.calls if c[0] == "voice_cast" and c[1]["stage"] == "synth"]


def test_lines_rebuild_runs_in_chunks_of_20_and_reports(env):
    """目的: 採用の後、全台詞を 20 行ずつ読み直し、行ごとの判定を lines-report.json に残す。独白は読ませず外す。
    落ちた行は句読点だけ変えて 2 回まで読み直し、それでも落ちたら要確認で残す。根拠: 利用者 12/09（全台詞の作り直しと ASR 自動評価）。"""
    client, project, fake = env
    _post(client, "/settings", {"auto_lines_after_adopt": True}, method="put")   # 採用の後の自動の作り直しは設定で入れる
    _lines_json(project, 44, [{"id": "m1", "text": "〈ここは危ない〉", "kind": "monologue"}, {"id": "c1", "text": "ぎゃあ", "kind": "cry"}])
    _submit(client, "p1", fix="voice")
    _run()
    _post(client, "/people/p1/voice/pick", {"index": 2})
    _run()
    fake.reject.update({"l3": 1, "l7": 5})   # 試作の後に仕込む。l3 は 2 回目で通る・l7 は落ち続ける
    before = len(_synth_calls(fake))
    _post(client, "/people/p1/voice/adopt")
    _run()
    calls = _synth_calls(fake)[before:]
    assert [len(c["lines"]) for c in calls if len(c["lines"]) > 2] == [20, 20, 4]   # 読み直し（落ちた行だけ）は小さい呼び出し
    assert all(len(c["lines"]) <= 20 and c["attempts"] == 1 for c in calls)
    report = json.loads((project / ".controldeck/cast/adopted/p1/lines-report.json").read_text(encoding="utf-8"))
    rows = {r["id"]: r for r in report["rows"]}
    assert report["complete"] and len(rows) == 46
    assert rows["m1"]["status"] == "skipped" and rows["c1"]["status"] == "skipped" and not rows["m1"]["file"]
    assert rows["l3"]["status"] == "ok" and rows["l3"]["attempts"] == 2
    assert rows["l7"]["status"] == "review" and rows["l7"]["attempts"] == 3 and rows["l7"]["reason"] and rows["l7"]["file"]
    assert rows["l1"]["status"] == "ok" and (project / rows["l1"]["file"]).is_file()
    assert rows["l1"]["file"].endswith("adopted/p1/lines/l1.wav")
    # 句読点だけ変えた読み直し（言葉は変えない）
    l7_texts = [x["text"] for c in calls for x in c["lines"] if x["key"] == "l7"]
    assert len(l7_texts) == 3 and len(set(l7_texts)) == 3
    view = _person(client)
    summary = view["lines_summary"]
    assert (summary["ok"], summary["review"], summary["skipped"], summary["total"]) == (43, 1, 2, 46)
    assert summary["progress"] == {"done": 44, "total": 44} and summary["complete"]
    full = client.get(BASE + "/people/p1/lines").json()
    assert len(full["report"]["rows"]) == 46
    assert len(view["lines"]) <= 20   # 一覧の応答には全部は載せない
    assert view["preset"]["lines_report"]["review"] == 1


def test_lines_reread_one_line_with_readings_and_versions_move(env):
    """目的: 要確認の行だけを読みの辞書つきで読み直せる。再採用では前の版の台詞と報告が v<N>/ へ移る。
    根拠: 利用者 12/09。presets の版と同じ扱い。"""
    client, project, fake = env
    _post(client, "/settings", {"auto_lines_after_adopt": True}, method="put")   # 採用の後の自動の作り直しは設定で入れる
    _lines_json(project, 5)
    _submit(client, "p1", fix="voice")
    _run()
    fake.reject["l2"] = 10
    _adopt_voice(client)
    adopted = project / ".controldeck/cast/adopted/p1"
    rows = {r["id"]: r for r in json.loads((adopted / "lines-report.json").read_text(encoding="utf-8"))["rows"]}
    assert rows["l2"]["status"] == "review"
    fake.reject.clear()
    n = len(_synth_calls(fake))
    _post(client, "/people/p1/lines/rebuild", {"only": ["l2"], "readings": ["dict-a"]})
    _run()
    calls = _synth_calls(fake)[n:]
    assert len(calls) == 1 and [x["key"] for x in calls[0]["lines"]] == ["l2"] and calls[0]["reading_dictionaries"] == ["dict-a"]
    rows = {r["id"]: r for r in json.loads((adopted / "lines-report.json").read_text(encoding="utf-8"))["rows"]}
    assert rows["l2"]["status"] == "ok" and rows["l2"]["attempts"] == 4 and rows["l1"]["status"] == "ok" and len(rows) == 5
    # 再採用: 前の版の台詞は v1/ へ
    _post(client, "/people/p1/cancel")
    _submit(client, "p1", fix="voice")
    _run()
    _adopt_voice(client, pick=3)
    assert (adopted / "v1/lines-report.json").is_file() and (adopted / "v1/lines/l1.wav").is_file()
    new = json.loads((adopted / "lines-report.json").read_text(encoding="utf-8"))
    assert new["version"] == 2 and (adopted / "lines/l1.wav").is_file()
    preset = _person(client)["preset"]
    assert preset["lines_report"]["path"].endswith("adopted/p1/lines-report.json")
    assert preset["previous"][0]["lines_report"]["path"].endswith("adopted/p1/v1/lines-report.json")


def test_lines_cancel_and_large_line_list_loaded(env):
    """目的: 順番待ちの作業は取り消せ、台詞の一覧は 20 行を超えても全部読む（試作は先頭の 4 行のまま）。根拠: 利用者 12/09。"""
    client, project, fake = env
    _post(client, "/settings", {"auto_lines_after_adopt": True}, method="put")   # 採用の後の自動の作り直しは設定で入れる
    _lines_json(project, 120)
    _submit(client, "p1", fix="voice")
    _run()
    _adopt_voice(client)
    assert len(json.loads((project / ".controldeck/cast/adopted/p1/lines-report.json").read_text(encoding="utf-8"))["rows"]) == 120
    assert [len(c["lines"]) for c in fake_trial_lines(fake)] == [4]   # 試作は先頭の 4 行の 1 回だけ
    _post(client, "/people/p1/lines/rebuild", {})
    assert _person(client)["lines_summary"]["job"]["state"] == "queued"
    _post(client, "/people/p1/lines/cancel")
    assert _person(client)["lines_summary"]["job"] is None
    _run()   # 取り消した作業は動かない
    r = client.post(BASE + "/people/p2/lines/rebuild", json={}, headers=CSRF_HEADERS)
    assert r.status_code == 422   # 採用した声が無い


def fake_trial_lines(fake):
    return [c for c in _synth_calls(fake) if len(c["lines"]) <= 4 and c["lines"][0]["key"] == "l1" and len(c["lines"]) == 4]


# ---- 全員の台詞（取り込み・一覧・まとめての操作） ----

def _asr_cast(project):
    """p1: 今の音と過去の ASR 評価つき（ok 2・rejected 1・unchecked 1・外す 1）。p2: 声が SonicForge に無い。"""
    art = project / "art"
    for name in ("a1", "a2", "a3", "a4"):
        (art / f"{name}.wav").write_bytes(WAV)
    (art / "ref.wav").write_bytes(WAV)
    items = [
        {"id": "l1", "text": "状況を報告する。", "audio": "art/a1.wav", "asr": {"status": "ok", "cer": 0.0, "heard": "状況を報告する", "misread": []}},
        {"id": "l2", "text": "三番ゲート、閉鎖します。", "audio": "art/a2.wav",
         "asr": {"status": "rejected", "cer": 0.4, "heard": "三番ゲート、平和します", "misread": ["閉鎖→平和"]}},
        {"id": "l3", "text": "了解。", "audio": "art/a3.wav", "asr": {"status": "ok", "cer": 0.0}},
        {"id": "l4", "text": "もう一度言う。", "audio": "art/a4.wav", "asr": {"status": "unchecked"}},
        {"id": "m1", "text": "〈ここは危ない〉", "kind": "monologue"},
    ]
    (art / "lines.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    (art / "lines-p2.json").write_text(json.dumps([{"id": "x1", "text": "こちら通信室。"}], ensure_ascii=False), encoding="utf-8")
    cast = json.loads((art / "cast-src.json").read_text(encoding="utf-8"))
    cast["characters"][0]["voice_audio"] = "art/ref.wav"
    cast["characters"][1]["lines"] = "art/lines-p2.json"
    (art / "cast-src.json").write_text(json.dumps(cast, ensure_ascii=False), encoding="utf-8")
    return None


def _reimport(client):
    r = client.post(BASE + "/import", json={"path": "art/cast-src.json"}, headers=CSRF_HEADERS)
    assert r.status_code == 200, r.text


def test_import_existing_voices_as_version_zero_with_asr_report(env):
    """目的: 採用した声が無い人物に、SonicForge の既存の声を名前の決まりで探して版 0 で登録し、台詞の asr を lines-report（版 0）に直す。
    声は作り直さない（synth を呼ばない）。根拠: 利用者 12/09「修正した 1 人ではなく、全体は？」。"""
    client, project, fake = env
    _asr_cast(project)
    _reimport(client)
    fake.voices["voice:aaa"] = "pre-p1"
    r = client.post(BASE + "/voices/import", json={"prefix": ""}, headers=CSRF_HEADERS)
    assert r.status_code == 422   # 接頭辞が空
    out = _post(client, "/voices/import", {"prefix": "pre-"})
    assert [i["id"] for i in out["imported"]] == ["p1"] and out["missing"] == ["p2"] and out["imported"][0]["rows"] == 5
    assert not [c for c in fake.calls if c[0] == "voice_cast"]
    preset = json.loads((project / ".controldeck/cast/presets/p1.json").read_text(encoding="utf-8"))
    assert preset["version"] == 0 and preset["voice_id"] == "voice:aaa" and preset["imported_voice"] and preset["sample"] == "art/ref.wav"
    report = json.loads((project / ".controldeck/cast/adopted/p1/lines-report.json").read_text(encoding="utf-8"))
    rows = {r["id"]: r for r in report["rows"]}
    assert report["version"] == 0 and report["complete"]
    assert (rows["l1"]["status"], rows["l2"]["status"], rows["l4"]["status"], rows["m1"]["status"]) == ("ok", "review", "pending", "skipped")
    assert rows["l2"]["misread"] == ["閉鎖→平和"] and rows["l2"]["heard"] and rows["l1"]["file"] == "art/a1.wav"
    # 設定に接頭辞が残り、2 回目は「もうある」。評価は GPU を使わず一覧に出る
    again = _post(client, "/voices/import", {})
    assert again["has_preset"] == ["p1"] and again["missing"] == ["p2"] and again["imported"] == []
    ov = client.get(BASE + "/lines/overview").json()
    assert ov["voice_prefix"] == "pre-"
    p1 = ov["people"][0]
    assert (p1["id"], p1["ok"], p1["review"], p1["pending"], p1["skipped"], p1["version"], p1["imported_voice"]) == ("p1", 2, 1, 1, 1, 0, True)
    assert ov["total"]["people"] == 2 and ov["total"]["review"] == 1 and ov["total"]["with_voice"] == 1
    # 同名の声が 2 つあれば選ばない
    fake.voices["voice:bbb"] = "pre-p2"
    fake.voices["voice:ccc"] = "pre-p2"
    assert _post(client, "/voices/import", {})["ambiguous"] == ["p2"]
    # 元の素材（voice_audio）は採用しても動かさない。版 0 は previous へ残り、版は 1 になる
    _submit(client, "p1", fix="voice")
    _run()
    _adopt_voice(client)
    assert (project / "art/ref.wav").is_file()
    new = _person(client)["preset"]
    assert new["version"] == 1 and new["previous"][0]["version"] == 0 and new["previous"][0]["sample"] == "art/ref.wav"
    assert (project / ".controldeck/cast/adopted/p1/v0/lines-report.json").is_file()


def test_accept_review_line_counts_undo_and_refusals(env):
    """目的: 要確認の行を人が聞いて「これでよい」にすると合格として数えられ（人物・一覧・合計が同じ数え方）、取り消すと元に戻る。
    音の無い行・要確認でない行・作業中は断る。根拠: 利用者 12/09「要確認項目を OK にする方法がない」。"""
    client, project, fake = env
    _asr_cast(project)
    _reimport(client)
    fake.voices["voice:aaa"] = "pre-p1"
    _post(client, "/voices/import", {"prefix": "pre-"})
    path = project / ".controldeck/cast/adopted/p1/lines-report.json"
    before = client.get(BASE + "/lines/overview").json()
    assert (before["people"][0]["ok"], before["people"][0]["review"], before["total"]["review"]) == (2, 1, 1)
    # 音の無い読み飛ばし・合格済み・存在しない行は断る
    assert client.post(BASE + "/people/p1/lines/m1/accept", headers=CSRF_HEADERS).status_code == 422
    assert client.post(BASE + "/people/p1/lines/l1/accept", headers=CSRF_HEADERS).status_code == 422
    assert client.post(BASE + "/people/p1/lines/zz/accept", headers=CSRF_HEADERS).status_code == 422
    assert client.post(BASE + "/people/p1/lines/l2/accept/undo", headers=CSRF_HEADERS).status_code == 422   # まだ受け入れていない
    _post(client, "/people/p1/lines/l2/accept")
    saved = {r["id"]: r for r in json.loads(path.read_text(encoding="utf-8"))["rows"]}
    row = saved["l2"]
    assert row["status"] == "ok" and row["accepted"]["by"] == "human" and row["accepted"]["prev_status"] == "review"
    prev_reason = row["accepted"]["prev_reason"]
    assert prev_reason and row["misread"] == ["閉鎖→平和"]   # 元の判定は消さない
    after = client.get(BASE + "/lines/overview").json()
    assert (after["people"][0]["ok"], after["people"][0]["review"], after["total"]["review"]) == (3, 0, 0)
    summary = _person(client)["lines_summary"]
    assert (summary["ok"], summary["review"]) == (3, 0)
    # 取り消すと元の判定へ戻る
    _post(client, "/people/p1/lines/l2/accept/undo")
    back = {r["id"]: r for r in json.loads(path.read_text(encoding="utf-8"))["rows"]}["l2"]
    assert back["status"] == "review" and "accepted" not in back and back["reason"] == prev_reason
    assert client.get(BASE + "/lines/overview").json()["people"][0]["review"] == 1
    # 作業中は断る（途中の報告を上書きしない）
    _post(client, "/people/p1/lines/rebuild", {})
    assert client.post(BASE + "/people/p1/lines/l2/accept", headers=CSRF_HEADERS).status_code in (409, 422)
    # 権限: 未ログインは通らない
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as anonymous:
        assert anonymous.post(BASE + "/people/p1/lines/l2/accept", headers=CSRF_HEADERS).status_code in (401, 403)


def test_bulk_reread_review_rebuild_and_cancel(env):
    """目的: まとめての操作は人ごとに列へ積み、見積り（人数・行数・時間）を先に出す。要確認だけ読み直す・全台詞を作り直す・取り消す。
    根拠: 利用者 12/09。GPU は 1 本の列のまま。"""
    client, project, fake = env
    _asr_cast(project)
    _reimport(client)
    fake.voices["voice:aaa"] = "pre-p1"
    _post(client, "/voices/import", {"prefix": "pre-"})
    plan = _post(client, "/lines/bulk/plan", {"action": "review"})
    assert [(p["id"], p["rows"]) for p in plan["people"]] == [("p1", 1)] and plan["seconds"] == 5
    assert plan["excluded"][0]["id"] == "p2" and "声" in plan["excluded"][0]["reason"]
    assert client.post(BASE + "/lines/bulk/plan", json={"action": "bogus"}, headers=CSRF_HEADERS).status_code == 422
    n = len(_synth_calls(fake))
    made = _post(client, "/lines/bulk", {"action": "review"})
    assert made["queued"] == [{"id": "p1", "kind": "lines_rebuild"}]
    _run()
    calls = _synth_calls(fake)[n:]
    assert len(calls) == 1 and [x["key"] for x in calls[0]["lines"]] == ["l2"] and calls[0]["voice_id"] == "voice:aaa"
    rows = {r["id"]: r for r in client.get(BASE + "/people/p1/lines").json()["report"]["rows"]}
    assert rows["l2"]["status"] == "ok" and rows["l2"]["file"].endswith("adopted/p1/lines/l2.wav")
    assert rows["l1"]["file"] == "art/a1.wav" and rows["l4"]["status"] == "pending"   # 他の行は前のまま
    # 全台詞の作り直し（選んだ人だけ）。読ませる行は 4（独白を除く）
    plan = _post(client, "/lines/bulk/plan", {"action": "rebuild", "ids": ["p1", "p2"]})
    assert plan["rows"] == 4 and plan["seconds"] == 20
    n = len(_synth_calls(fake))
    made = _post(client, "/lines/bulk", {"action": "rebuild", "ids": ["p1"]})
    assert [q["id"] for q in made["queued"]] == ["p1"]
    # 作業が積んである人は二重に積まない
    assert _post(client, "/lines/bulk/plan", {"action": "rebuild", "ids": ["p1"]})["excluded"][0]["reason"].startswith("台詞の作業の途中")
    assert _post(client, "/lines/bulk/cancel")["stopped"] == 1
    _run()
    assert len(_synth_calls(fake)) == n   # 取り消した作業は動かない
    r = client.post(BASE + "/lines/bulk", json={"action": "rebuild", "ids": ["zz"]}, headers=CSRF_HEADERS)
    assert r.status_code == 422


def test_bulk_rebuild_without_selection_targets_only_stale_lines(env):
    """目的: 人を選ばずに「全台詞を作り直す」を押したとき、全員（ChaosHead なら約 2,200 行・3 時間）ではなく、
    声を採用し直したのに台詞が前の声のままの人だけを対象にする。取り込んだ声（版 0）の人は対象外。
    根拠: 利用者 12/09「全台詞を作り直すは、作り直しの項目だけ作り直す感じですよね？」。"""
    from app.project_lab import cast_bulk

    client, project, fake = env
    _asr_cast(project)
    _reimport(client)
    fake.voices["voice:aaa"] = "pre-p1"
    _post(client, "/voices/import", {"prefix": "pre-"})   # p1 は取り込んだ声（版 0）で、台詞の報告も版 0
    plan = _post(client, "/lines/bulk/plan", {"action": "rebuild"})
    assert plan["people"] == [] and any("人を選んで" in x["reason"] for x in plan["excluded"])
    assert _post(client, "/lines/bulk/plan", {"action": "rebuild", "ids": ["p1"]})["rows"] == 4   # 選べば作り直せる
    assert cast_bulk.lines_stale({"voice_id": "voice:x", "version": 2}, {"version": 1}) is True
    assert cast_bulk.lines_stale({"voice_id": "voice:x", "version": 2}, {"version": 2}) is False
    assert cast_bulk.lines_stale({"voice_id": "voice:x", "version": 1}, None) is True
    assert cast_bulk.lines_stale({"voice_id": "voice:x", "version": 0}, None) is False
    assert client.get(BASE + "/lines/overview").json()["total"]["stale"] == 0


def test_bulk_asr_reevaluates_without_synth(env):
    """目的: 今の音を作り直さず ASR だけで評価し直す（synth を呼ばない）。誤読の箇所と聞こえた文を残す。根拠: 利用者 12/09。"""
    client, project, fake = env
    _asr_cast(project)
    _reimport(client)
    fake.heard.update({"a1": "状況を報告する。", "a2": "三番ゲート、閉鎖します。", "a3": "了解をしました、本当にそうです", "a4": ""})
    plan = _post(client, "/lines/bulk/plan", {"action": "asr", "ids": ["p1"]})
    assert plan["rows"] == 4 and [p["id"] for p in plan["people"]] == ["p1"]
    _post(client, "/lines/bulk", {"action": "asr", "ids": ["p1"]})
    _run()
    assert not _synth_calls(fake) and len([c for c in fake.calls if c[0] == "transcribe"]) == 4
    view = _person(client)
    rows = {r["id"]: r for r in client.get(BASE + "/people/p1/lines").json()["report"]["rows"]}
    assert rows["l1"]["status"] == "ok" and rows["l2"]["status"] == "ok" and rows["l2"]["heard"]
    assert rows["l3"]["status"] == "review" and rows["l4"]["status"] == "review" and rows["l4"]["cer"] == 1.0
    assert rows["m1"]["status"] == "skipped"
    assert view["lines_summary"]["ok"] == 2 and view["lines_summary"]["review"] == 2
    # 声が無い人は、台詞に今の音が無ければ対象にならない
    ex = _post(client, "/lines/bulk/plan", {"action": "asr", "ids": ["p2"]})["excluded"]
    assert ex[0]["id"] == "p2" and "audio" in ex[0]["reason"]


def test_asr_judge_and_clean_asr():
    from app.project_lab.cast_store import clean_asr

    assert cast_flow.asr_judge("三番ゲート、閉鎖します。", "三番ゲート閉鎖します")["status"] == "ok"
    bad = cast_flow.asr_judge("三番ゲート、閉鎖します。", "三番ゲート、平和します")
    assert bad["status"] == "rejected" and bad["misread"] == ["閉鎖→平和"] and 0.15 < bad["cer"] < 0.5
    assert cast_flow.asr_judge("短い。", "短い。あとから足された長い言葉が続きます")["status"] == "rejected"
    assert clean_asr(None) is None and clean_asr({"status": "??"})["status"] == "unchecked"
    assert clean_asr({"status": "ok", "cer": -1, "misread": "x"}) == {"status": "ok", "cer": None, "heard": "", "misread": []}


# ---- 見直し（2026-12-09）: 軽い要約・まとめての「台詞を作る」（todo）・採用後の自動の作り直しの設定 ----

def _snapshot(root):
    return sorted((str(p.relative_to(root)), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file())


def test_summary_is_read_only_and_empty_project_has_no_cast_dir(env, monkeypatch):
    """目的: 帯・一覧の大きなボタン用の要約は何も書かない（声を使わないプロジェクトに .controldeck を作らない）。
    根拠: 設計書 6-1。Project Lab を開いただけでプロジェクトを汚さない。"""
    client, project, _fake = env
    root = project.parent
    (root / "empty").mkdir()
    before = _snapshot(root)
    data = client.get(BASE + "/summary").json()
    assert data["people"] == 2 and data["with_voice"] == 0 and data["lines"]["running"] is None
    empty = client.get("/api/v1/project-lab/projects/empty/cast/summary").json()
    assert empty["people"] == 0 and empty["lines"]["todo"]["people"] == 0
    assert _snapshot(root) == before
    assert not (root / "empty" / ".controldeck").exists()
    # 担い手（SonicForge・MediaForge）が使えるかも返す（画面が声・立ち絵のボタンを出し分ける。判定は cast_exec.availability）
    assert client.get(BASE + "/summary").json()["addons"]["sonic"] == {"ok": True, "state": "ok"}
    monkeypatch.setattr(cast_exec, "availability", lambda permissions, *, image=False: "SonicForge（声）が入っていません。設定の機能から入れて、有効にして起動してください")
    got = client.get(BASE + "/summary").json()["addons"]
    assert got["sonic"] == {"ok": False, "state": "missing"}


def test_todo_targets_stale_missing_incomplete_and_rejects_ids(env):
    """目的: 一覧の大きなボタン（action=todo）の対象が、声を変えた人（stale）・台詞がまだ無い人（missing）・途中で止まった人（incomplete）
    の 3 通りで合い、声の無い人・作業中の人・ids 付きは対象外（422）。first_time は版 1 以上の台詞の報告が無いときだけ真。
    根拠: 設計書 6-2・8 章 A。"""
    from app.project_lab import cast_presets

    client, project, fake = env
    _asr_cast(project)
    _reimport(client)
    fake.voices["voice:aaa"] = "pre-p1"
    _post(client, "/voices/import", {"prefix": "pre-"})   # p1: 取り込んだ声（版 0）・台詞の報告（版 0・完了）
    s = _post(client, "/lines/bulk/plan", {"action": "todo"})
    assert s["people"] == [] and s["first_time"] is True
    assert client.get(BASE + "/summary").json()["lines"]["todo"]["people"] == 0
    report_path = project / ".controldeck/cast/adopted/p1/lines-report.json"
    saved = report_path.read_text(encoding="utf-8")
    # missing: 取り込んだ声で報告がまだ無い
    report_path.unlink()
    todo = client.get(BASE + "/summary").json()["lines"]["todo"]
    assert (todo["people"], todo["rows"], todo["missing"], todo["stale"], todo["incomplete"], todo["names"]) == (1, 4, 1, 0, 0, ["架空の甲"])
    plan = _post(client, "/lines/bulk/plan", {"action": "todo"})
    assert [(p["id"], p["why"], p["rows"]) for p in plan["people"]] == [("p1", "missing", 4)]
    assert any(x["id"] == "p2" for x in plan["excluded"])   # 声の無い人は対象外
    # incomplete: 前の作り直しが途中で止まった
    rep = json.loads(saved)
    rep["complete"] = False
    report_path.write_text(json.dumps(rep), encoding="utf-8")
    assert client.get(BASE + "/summary").json()["lines"]["todo"]["incomplete"] == 1
    # stale: 声を採用し直した（版 1）のに台詞は版 0 のまま
    preset_path = cast_presets.presets_dir(project) / "p1.json"
    preset = json.loads(preset_path.read_text(encoding="utf-8"))
    preset["version"] = 1
    preset_path.write_text(json.dumps(preset), encoding="utf-8")
    rep["complete"] = True
    report_path.write_text(json.dumps(rep), encoding="utf-8")
    sm = client.get(BASE + "/summary").json()["lines"]
    assert sm["todo"]["stale"] == 1 and sm["todo"]["incomplete"] == 0
    view = _person(client)
    assert view["lines_stale"] is True and view["needs_lines"] is True and view["lines_summary"]["version"] == 0
    # ids は受けない
    r = client.post(BASE + "/lines/bulk/plan", json={"action": "todo", "ids": ["p1"]}, headers=CSRF_HEADERS)
    assert r.status_code == 422
    # 押す: 積んだ人は進みの箱の分母になり、積んだ後は対象から外れる
    made = _post(client, "/lines/bulk", {"action": "todo"})
    assert made["queued"] == [{"id": "p1", "kind": "lines_rebuild"}]
    running = client.get(BASE + "/summary").json()["lines"]["running"]
    assert running["people_total"] == 1 and running["people_done"] == 0 and running["current"]["id"] == "p1"
    assert client.get(BASE + "/summary").json()["lines"]["todo"]["people"] == 0
    _run()
    after = client.get(BASE + "/summary").json()["lines"]
    assert after["running"] is None and after["first_time"] is False and after["todo"]["people"] == 0


def test_adopt_queues_lines_only_when_setting_is_on(env):
    """目的: 声を採用しても全台詞の作り直しは既定では積まない（1 人ずつ直す間、次の人の候補作りを待たせない）。
    設定 auto_lines_after_adopt が true のときだけ積む。根拠: 設計書 7-1・司令塔の決定。"""
    client, project, fake = env
    assert client.get(BASE + "/settings").json()["auto_lines_after_adopt"] is False
    _submit(client, "p1", fix="voice")
    _run()
    _post(client, "/people/p1/voice/pick", {"index": 2})
    _run()
    _post(client, "/people/p1/voice/adopt")
    _run()
    view = _person(client)
    assert view["lines_summary"] is None and "lines_rebuild" not in [h["kind"] for h in view["history"]]
    assert view["needs_lines"] is True and view["lines_stale"] is True   # 台詞は無い → 一覧の大きなボタンの対象
    assert client.get(BASE + "/summary").json()["lines"]["todo"]["stale"] == 1
    assert _post(client, "/settings", {"auto_lines_after_adopt": True}, method="put")["auto_lines_after_adopt"] is True
# ---------------------------------------------------------------- MCP の道具（cast_tools）

def _local(client):
    """MCP の口だけを載せた loopback の client（agent_mcp は loopback からだけ受ける）。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.addons import agent_mcp
    from app.database import SessionLocal, get_db

    app = FastAPI()
    app.include_router(agent_mcp.router, prefix="/api/v1")

    def database():
        with SessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = database
    return TestClient(app)


def _mcp(admin_client, project="demo"):
    from app.addons import agent_mcp
    from app.database import SessionLocal
    from app.models import User

    with SessionLocal() as db:
        user = db.query(User).first()
        token = agent_mcp.issue_opencode_token(user.id, "cast-tools", project_id=project)
    return {"Authorization": f"Bearer {token}", "X-Requested-With": "ControlDeck"}


def _call(_c, headers, name, arguments):
    r = _local(_c).post("/api/v1/addons/agent-mcp/call", json={"name": name, "arguments": arguments}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_mcp_cast_tools_listed_only_with_project(env):
    from app.addons import agent_mcp

    client, _project, _ = env
    names = {t["name"] for t in _local(client).get("/api/v1/addons/agent-mcp/tools", headers=_mcp(client)).json()["tools"]}
    assert set(agent_mcp.CAST_TOOLS) <= names
    from app.addons import agent_mcp as am
    from app.database import SessionLocal
    from app.models import User
    with SessionLocal() as db:
        token = am.issue_opencode_token(db.query(User).first().id, "no-project")
    plain = {"Authorization": f"Bearer {token}", "X-Requested-With": "ControlDeck"}
    assert not set(agent_mcp.CAST_TOOLS) & {t["name"] for t in _local(client).get("/api/v1/addons/agent-mcp/tools", headers=plain).json()["tools"]}


def test_mcp_import_reports_all_errors_and_warnings(env):
    client, project, _ = env
    h = _mcp(client)
    (project / "art" / "bad.json").write_text(json.dumps({"characters": [{"id": "a", "gender": "x"}, {"id": "../b"}, {"id": "c", "image": "../../e.png"}]}))
    out = _call(client, h, "control_deck.project_cast_import", {"relative_path": "art/bad.json"})
    assert out["imported"] == 0 and len(out["errors"]) == 3
    out = _call(client, h, "control_deck.project_cast_import", {"relative_path": "../x.json"})
    assert out["imported"] == 0 and out["errors"]
    out = _call(client, h, "control_deck.project_cast_import", {"relative_path": "art/cast-src.json"})
    assert out["imported"] == 2 and out["url"] == "/project-lab/demo/cast"
    (project / "art" / "warn.json").write_text(json.dumps({"characters": [{"id": "w1", "caption": "A deep voice", "ref_text": "短い"}]}))
    warned = _call(client, h, "control_deck.project_cast_import", {"relative_path": "art/warn.json"})
    assert warned["imported"] == 1 and {w["field"] for w in warned["warnings"]} == {"caption", "ref_text"}


def test_mcp_request_then_status_and_no_adopt_tool(env):
    from app.addons import agent_mcp

    client, _project, fake = env
    h = _mcp(client)
    out = _call(client, h, "control_deck.project_cast_request",
                {"person_id": "p1", "fix": "voice", "gender": "女", "age": 35, "note": "低め", "caption": "35歳の女性。低めの落ち着いた声。"})
    assert out["accepted"] and out["queued"] == ["voice_design"] and out["url"].endswith("/cast/p1")
    assert cast_flow.queue_snapshot("demo")["waiting"] == 1
    again = _call(client, h, "control_deck.project_cast_request", {"person_id": "p1", "fix": "voice"})
    assert again.get("is_error")
    bad = _call(client, h, "control_deck.project_cast_request", {"person_id": "p2", "fix": "adopt"})
    assert bad.get("is_error")
    st = _call(client, h, "control_deck.project_cast_status", {})
    assert st["people"] == 2 and st["rows"][0]["id"] == "p1" and st["rows"][0]["status"] == "submitted"
    detail = _call(client, h, "control_deck.project_cast_status", {"person_id": "p1"})
    assert detail["person"]["caption"].startswith("35歳") and detail["person"]["request"]["locked"]
    assert not any("adopt" in n for n in agent_mcp.CAST_TOOLS)
    other = _call(client, h, "control_deck.project_cast_status", {"person_id": "zz"})
    assert other.get("is_error")


def test_mcp_lines_start_needs_matching_estimate(env):
    client, project, _ = env
    h = _mcp(client)
    plan = _call(client, h, "control_deck.project_cast_lines", {"action": "plan", "mode": "asr"})
    assert plan["people"] == 0 and plan["excluded"] >= 1
    refused = _call(client, h, "control_deck.project_cast_lines", {"action": "start", "mode": "asr"})
    assert refused.get("is_error")
    mismatch = _call(client, h, "control_deck.project_cast_lines", {"action": "start", "mode": "asr", "expect_people": 5, "expect_rows": 9})
    assert mismatch.get("is_error") and cast_flow.queue_snapshot("demo")["waiting"] == 0
    ok = _call(client, h, "control_deck.project_cast_lines", {"action": "start", "mode": "asr", "expect_people": 0, "expect_rows": 0})
    assert ok["queued"] == 0


def test_unavailable_sonicforge_blocks_queue_tools_and_skill(env, monkeypatch):
    """SonicForge が無い・無効・止まっているとき、作業列へ積まず、MCP の書く道具は一覧に出ず、スキルは使えない扱い。"""
    from app.addons import agent_mcp
    from app.skills import execution as skill_execution
    from app.skills.catalog import BY_ID

    client, _project, _ = env
    reason = "SonicForge（声）が入っていません。設定の機能から入れて、有効にして起動してください"
    monkeypatch.setattr(cast_exec, "availability", lambda permissions, *, image=False: reason)
    before = len(cast_flow.queue_snapshot("demo")["pending"])
    client.put(BASE + "/people/p1/request", json={"fix": "voice"}, headers=CSRF_HEADERS)   # 下書きは保存できる
    r = client.post(BASE + "/people/p1/submit", headers=CSRF_HEADERS)
    assert r.status_code == 409 and "SonicForge" in r.json()["detail"]
    assert client.post(BASE + "/lines/bulk", json={"action": "asr"}, headers=CSRF_HEADERS).status_code == 409
    assert len(cast_flow.queue_snapshot("demo")["pending"]) == before
    assert _person(client)["status"] == "draft"   # 受け付けられていない（固定されない）
    h = _mcp(client)
    names = {t["name"] for t in _local(client).get("/api/v1/addons/agent-mcp/tools", headers=h).json()["tools"]}
    assert agent_mcp.CAST_STATUS_TOOL in names
    assert not names & {agent_mcp.CAST_IMPORT_TOOL, agent_mcp.CAST_REQUEST_TOOL, agent_mcp.CAST_LINES_TOOL}
    called = _call(client, h, agent_mcp.CAST_REQUEST_TOOL, {"person_id": "p2", "fix": "voice"})
    assert called["is_error"] and "SonicForge" in called["error"]
    st = _call(client, h, agent_mcp.CAST_STATUS_TOOL, {})
    assert st["sonicforge_ready"] is False and "SonicForge" in st["unavailable"]
    # スキル: 要る Add-on が使えない環境では ready にならない（effective にならず渡されない）
    assert BY_ID["controldeck-cast-voice"].execution is not None
    from app.addons import registry
    monkeypatch.setattr(registry, "status", lambda addon_id: {"enabled": False})
    assert skill_execution.check(BY_ID["controldeck-cast-voice"])["state"] == "unavailable"


def test_mediaforge_missing_refuses_image_request_only(env, monkeypatch):
    client, _project, _ = env
    reason = "MediaForge（立ち絵）が無効です。"
    monkeypatch.setattr(cast_exec, "availability", lambda permissions, *, image=False: reason if image else None)
    h = _mcp(client)
    refused = _call(client, h, "control_deck.project_cast_request", {"person_id": "p1", "fix": "both"})
    assert refused["is_error"] and "MediaForge" in refused["error"]
    assert client.put(BASE + "/people/p1/request", json={"fix": "image"}, headers=CSRF_HEADERS).status_code == 200
    assert client.post(BASE + "/people/p1/submit", headers=CSRF_HEADERS).status_code == 409
    ok = _call(client, h, "control_deck.project_cast_request", {"person_id": "p2", "fix": "voice"})
    assert ok["accepted"]


def test_portrait_canvas_keeps_the_source_aspect(tmp_path):
    """目的: 立ち絵の作り直しが元の絵の縦横比で描かれる（寸法を渡さないと MediaForge は正方形で描き、
    縦長の立ち絵が横に広がった・2026-12-09 利用者の指摘）。根拠: 元の 437×709 → 長い辺 1024 の縦長・16 の倍数。"""
    from PIL import Image

    tall = tmp_path / "tall.png"
    Image.new("RGBA", (437, 709)).save(tall)
    w, h = cast_flow.portrait_canvas(tall)
    assert h == 1024 and w % 16 == 0 and abs(w / h - 437 / 709) < 0.02
    wide = tmp_path / "wide.png"
    Image.new("RGB", (1600, 900)).save(wide)
    assert cast_flow.portrait_canvas(wide)[0] == 1024
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not an image")
    assert cast_flow.portrait_canvas(broken) == cast_flow.DEFAULT_PORTRAIT
    assert cast_flow.portrait_canvas(None) == cast_flow.DEFAULT_PORTRAIT


def test_long_only_candidate_is_not_rejected():
    """目的: 長いだけ（10 秒超）の候補は落とさない（読み間違い 0 の 13.6 秒が 4 本とも落ち、「性別と年齢を確かめて」と出た・2026-12-09 利用者）。
    根拠: 長さは使えるかどうかに関わらない。短すぎ・性別の高さは今までどおり落とす。"""
    long_only = {"file": "a.wav", "sec": 13.6, "violations": ["長さ"], "cer": 0.0, "index": 1}
    short = {"file": "b.wav", "sec": 2.5, "violations": ["長さ"], "cer": 0.0, "index": 2}
    gender = {"file": "c.wav", "sec": 13.6, "violations": ["長さ", "性別の高さ"], "cer": 0.0, "index": 3}
    assert cast_flow.hard_violations(long_only) == []
    assert cast_flow.hard_violations(short) == ["長さ"]
    assert cast_flow.hard_violations(gender) == ["性別の高さ"]
    assert not cast_flow._all_rejected({"candidates": [long_only, long_only | {"index": 4}]})
    assert cast_flow._all_rejected({"candidates": [short, gender]})
    assert cast_flow.pick_recommended([gender, long_only]) == 1
