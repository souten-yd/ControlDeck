"""開発の文脈（knowledge/dev_context.py。S4・docs/PLAN-sim-knowledge.md §8）の試験。検索は差し替える（外へ出ない）。

目的: 依頼の文を既存の串刺し検索に通し、点数が近い文書だけを「関連する知識」「完了の条件」として担い手へ渡す部品が、
(1) verified のベンチマークだけを完了の条件にし、reference は知識だけにする、
(2) 読むだけの参照の実装に「写さない」を付ける、
(3) 近いものが無い・検索が壊れた・遅いときは何も足さず依頼を止めない、
(4) **語で発動しない**（同じ文書が返れば、どんな言い回しの依頼でも同じ結果。「シミュレーション」の語が無くても足される）、
(5) OpenCode の依頼の前の順序を変えず、設定で切れる、(6) Nexarch の依頼書の欄を消さず後ろへ足す、ことを守る。
根拠: 語の表で発動すると、言い回しの違いで知識が付かず、分野の外では誤って付く（利用者 2026-12-12「ワード固定はやめて」）。
完了の条件に reference が混ざると、根拠の無い基準で合否が決まる。read_only（GPL）の実装を写すと義務が生じる。
"""
import asyncio

import pytest

from app.knowledge import dev_context as dc
from app.simbench import catalog

HI = 0.0246      # Noesis の 1 位（1.5/61）
LOW = 0.0100     # 下限未満


def item(ident, title, final, excerpt=""):
    return {"ident": ident, "title": title, "ref": "noesis:x", "excerpt": excerpt, "score": {"final": final}}


def fake_search(items):
    async def search(params):
        search.params = params
        return {"items": items}
    return search


def verified_id():
    return next(b.id for b in catalog.load_all() if b.status == "verified")


def reference_id():
    return next(b.id for b in catalog.load_all() if b.status == "reference")


def run(coro):
    return asyncio.run(coro)


def sample():
    return [
        item(f"simbench:{verified_id()}", "検証用の問題", HI),
        item(f"simbench:{reference_id()}", "参考の問題", HI * 0.99),
        item("simref:vedderb/bldc:motor_control/foc_math.c#L1-50", "VESC の観測器", HI * 0.98, "【読んで学ぶだけ。アプリへ写さない（GPL の義務が生じる）】"),
        item("simref:simplefoc/Arduino-FOC:src/FOCMotor.cpp", "SimpleFOC の loopFOC", HI * 0.97),
        item("theory:x", "永久磁石同期電動機の dq 変換", HI * 0.96, "dq 座標系では…"),
        item("simbench:fluid-unknown", "遠い話", LOW),
    ]


def test_picks_knowledge_and_only_verified_as_condition(monkeypatch):
    monkeypatch.setattr(dc, "_manifest", lambda: {"simplefoc/Arduino-FOC": "copyable"})
    ctx = run(dc.build("インバータの電流制御の推定器を検証したい", search_fn=fake_search(sample())))
    assert ctx.state == "ok"
    assert [p.ident for p in ctx.conditions] == [f"simbench:{verified_id()}"]
    # reference は知識の欄にだけ（合否に使わない）
    assert f"simbench:{reference_id()}" in ctx.knowledge_text and "合否には使わない" in ctx.knowledge_text
    assert f"simbench:{reference_id()}" not in ctx.conditions_text
    assert dc.KNOWLEDGE_HEAD in ctx.text and dc.CONDITION_HEAD in ctx.text
    assert f"./deck.sh simbench judge {verified_id()} <結果の JSON>" in ctx.conditions_text
    assert "simbench:fluid-unknown" not in ctx.text            # 点数が遠いものは入らない
    assert len(ctx.text) <= dc.MAX_CHARS


def test_read_only_reference_is_marked_do_not_copy(monkeypatch):
    monkeypatch.setattr(dc, "_manifest", lambda: {"simplefoc/Arduino-FOC": "copyable"})
    ctx = run(dc.build("x", search_fn=fake_search(sample())))
    lines = {p.ident: l for p in ctx.knowledge for l in ctx.knowledge_text.splitlines() if p.ident and p.ident in l}
    assert "読んで学ぶだけ・写さない" in lines["simref:vedderb/bldc:motor_control/foc_math.c#L1-50"]
    assert "写してよい" in lines["simref:simplefoc/Arduino-FOC:src/FOCMotor.cpp"]


def test_unknown_copy_class_falls_back_to_read_only(monkeypatch):
    # 区分を確認できない参照の実装は「写さない」側へ倒す
    monkeypatch.setattr(dc, "_manifest", lambda: {})
    ctx = run(dc.build("x", search_fn=fake_search([item("simref:a/b:c.py", "題", HI)])))
    assert "写さない" in ctx.knowledge_text and dc.UNCHECKED_NOTE in ctx.knowledge_text


@pytest.mark.parametrize("search", [
    fake_search([]),
    fake_search([item("simbench:" + "x", "遠い", LOW)]),
])
def test_nothing_close_adds_nothing(search):
    ctx = run(dc.build("ログイン画面の文言を直して", search_fn=search))
    assert ctx.text == "" and ctx.state == "empty"


def test_search_failure_and_timeout_are_empty_not_errors(monkeypatch):
    async def boom(params):
        raise RuntimeError("down")

    async def slow(params):
        await asyncio.sleep(1)

    ctx = run(dc.build("x", search_fn=boom))
    assert ctx.text == "" and ctx.state == "failed"
    monkeypatch.setattr(dc, "SEARCH_TIMEOUT_S", 0.01)
    ctx = run(dc.build("x", search_fn=slow))
    assert ctx.text == "" and ctx.state == "timeout" and ctx.took_ms >= 0


def test_does_not_depend_on_wording(monkeypatch):
    # 同じ文書が返れば、言い回しが違っても（「シミュレーション」の語が無くても）同じ結果。依頼の語は選びに使わない。
    monkeypatch.setattr(dc, "_manifest", lambda: {"simplefoc/Arduino-FOC": "copyable"})
    a = run(dc.build("インバータの電流制御の推定器を検証したい", search_fn=fake_search(sample())))
    b = run(dc.build("センサレス制御のモデルを作って", search_fn=fake_search(sample())))
    assert a.text and a.text == b.text
    assert "シミュレーション" not in "インバータの電流制御の推定器を検証したい センサレス制御のモデルを作って"
    # 検索へは依頼の文がそのまま渡る（語の加工・分野の指定をしない）
    s = fake_search(sample())
    run(dc.build("センサレス制御のモデルを作って", search_fn=s))
    assert s.params.q == "センサレス制御のモデルを作って" and s.params.types == dc.SEARCH_TYPES


def test_relative_cut_hides_weak_hits_next_to_a_strong_one():
    strong = [item("a:1", "強い", 0.06), item("b:2", "弱い", HI)]
    ctx = run(dc.build("x", search_fn=fake_search(strong)))
    assert [p.title for p in ctx.knowledge] == ["強い"]


def test_text_limit():
    many = [item(f"simref:o/r:{i}.py", "題" * 70, HI, "抜" * 200) for i in range(3)] + \
           [item(f"d:{i}", "概念" * 40, HI, "説明" * 80) for i in range(3)]
    ctx = run(dc.build("x", search_fn=fake_search(many)))
    assert 0 < len(ctx.text) <= dc.MAX_CHARS


def test_enrich_brief_appends_and_keeps_existing(monkeypatch):
    monkeypatch.setattr(dc, "_manifest", lambda: {})
    ctx = run(dc.build("x", search_fn=fake_search(sample())))
    out = dc.enrich_brief({"goal": "g", "acceptance": "利用者が書いた条件", "background": "背景"}, ctx)
    assert out["acceptance"].startswith("利用者が書いた条件\n\n") and "simbench judge" in out["acceptance"]
    assert out["background"].startswith("背景\n\n") and dc.KNOWLEDGE_HEAD in out["background"]
    assert out["goal"] == "g"
    # 何も足す物が無ければ変わらない・欄が空でも足せる
    assert dc.enrich_brief({"goal": "g"}, dc.DevContext()) == {"goal": "g"}
    assert "simbench judge" in dc.enrich_brief({"goal": "g"}, ctx)["acceptance"]
    # 足すと上限を超える欄は足さない（元を消さない）
    long = "あ" * 5900
    assert dc.enrich_brief({"goal": "g", "acceptance": long}, ctx)["acceptance"] == long


def test_code_preface_order_and_setting(monkeypatch):
    from app.workflows import chat_persist as cp

    parts = cp._code_preface(["L"], "H", "R", "D", ["A"], "DOC")
    assert parts == ["L", "H", "R", "D", "A", "DOC"]
    assert cp._code_preface(["L"], "", "", "", [], "") == ["L"]

    from app.integrations.opencode import provider
    assert provider.DEFAULT_SETTINGS["dev_context"] is True


def test_chat_note_empty_when_nothing_close(monkeypatch):
    from app.workflows import chat_persist as cp

    async def empty(task, **kw):
        return dc.DevContext()

    monkeypatch.setattr(dc, "build", empty)

    class J:
        def log(self, *a, **k): ...

    buf = {"meta": {}}
    assert run(cp._dev_context_note(J(), buf, "x")) == "" and "dev_context" not in buf["meta"]

    async def some(task, **kw):
        return run_ctx

    run_ctx = dc.DevContext(knowledge=[dc.Pick("d:1", "題", "doc", HI)], knowledge_text="## 関連する知識（第二の脳）\n- a", took_ms=12.0)
    monkeypatch.setattr(dc, "build", some)
    assert run(cp._dev_context_note(J(), buf, "x")).startswith("## 関連する知識") and buf["meta"]["dev_context"]["knowledge"] == ["d:1"]


def test_nexarch_request_enriched_and_switchable(monkeypatch):
    from app.addons import agent_mcp
    from app.integrations.opencode import provider

    async def some(task, **kw):
        return dc.DevContext(conditions=[dc.Pick("simbench:a", "題", "benchmark", HI, status="verified")],
                             knowledge_text=dc.KNOWLEDGE_HEAD + "\n- k", conditions_text=dc.CONDITION_HEAD + "\n- c")

    monkeypatch.setattr(dc, "build", some)
    monkeypatch.setattr(provider, "get_settings", lambda: {"dev_context": True})
    out = run(agent_mcp._with_dev_context({"goal": "g", "acceptance": "既存"}))
    assert out["acceptance"] == "既存\n\n- c" and out["background"].endswith("- k")
    monkeypatch.setattr(provider, "get_settings", lambda: {"dev_context": False})
    assert run(agent_mcp._with_dev_context({"goal": "g"})) == {"goal": "g"}
