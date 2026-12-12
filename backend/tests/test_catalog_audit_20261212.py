"""Models の目録の点検（2026-12-12）で足した直しの試験。

Maya の probe が 1 回の目録で 1 回だけ・キャッシュされること、取れない Maya の行が押す前に分かること、
Strata の手の表の判定が必要メモリで 1 か所に決まること、出典と確認日が行に出ること。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.models_mgmt import maya_s, runtime_catalog as rc

FIX = Path(__file__).parent / "fixtures"
RAM, VRAM = 91.8, 31.9


def _fixture() -> dict:
    return json.loads((FIX / "maya-catalog-1.1.84.json").read_text())


def _quant(**kw) -> dict:
    base = {"family": "glm", "setup_id": "x-maya", "tier": "Maya-X", "quant": "Q", "size_gb": 50.0, "memory_gb": 50,
            "repo": "owner/Repo", "model": "GLM-5.3-Flash", "blockers": [], "registered": "", "folder_name": ""}
    return {**base, **kw}


@pytest.fixture
def maya(monkeypatch):
    """Maya の probe を数える偽物に差し替える（本物の subprocess は走らせない）。"""
    state = {"calls": 0, "data": _fixture()}

    def fake_catalog(folder=""):
        state["calls"] += 1
        return state["data"]

    maya_s.clear_catalog_cache()
    monkeypatch.setattr(maya_s, "installed", lambda: True)
    monkeypatch.setattr(maya_s, "catalog", fake_catalog)
    yield state
    maya_s.clear_catalog_cache()


def _entries(maya_state, quants, memory=None):
    maya_state["data"] = {"memory": memory or {"ram_gb": 60.0, "vram_gb": 30.0}, "quants": quants}
    maya_s.clear_catalog_cache()
    return {e.id: e for e in rc._maya_entries()}


def test_maya_row_shape_comes_from_probe(maya):
    """目的: Maya の行が probe の値（repo・大きさ・必要メモリ・登録済み・出典）をそのまま持つこと。

    根拠: 点検 A9。_maya_entries を直接見る試験が無かった。推測の値を足さない（checked は不明なので None）。
    """
    rows = {e.id: e for e in rc._maya_entries()}
    row = rows["glm-maya-m"]
    assert (row.repo, row.size_gib, row.memory_gib, row.acquire, row.supported) == (
        "peasantsmith/GLM-5.3-Flash-Maya-GGUF", 116.0, 116.0, "maya", True)
    assert rows["deepseek-maya-xs"].registered == "maya-deepseek-xs"
    api = row.api_row("fits")
    assert api["source_url"] == "https://huggingface.co/peasantsmith/GLM-5.3-Flash-Maya-GGUF"
    assert api["checked"] is None


def test_maya_fit_boundary_is_capacity_minus_headroom(maya):
    """目的: 「載る」の境界が RAM＋VRAM−8GB（以下が載る・超えると遅い）であること。

    根拠: Maya は使うエキスパートを GPU と RAM に置き、足りない分を SSD から読む（超えても動くが遅い）。
    """
    cap = 60.0 + 30.0 - rc.MAYA_HEADROOM_GB
    rows = _entries(maya, [_quant(setup_id="a", memory_gb=cap), _quant(setup_id="b", memory_gb=cap + 1),
                           _quant(setup_id="c", memory_gb=None)])
    assert (rows["a"].fit, rows["b"].fit, rows["c"].fit) == ("fits", "slow", "unknown")


def test_maya_rows_that_cannot_be_fetched_say_why_before_pressing(maya):
    """目的: 複数 repo・error・blockers・未公開の行が supported=False と日本語の理由で出ること。

    根拠: maya_s.py の取得の拒否（multi_repo・error・blockers）と同じ条件。押してから失敗させない。
    error の行を「まだ公開されていません」と誤表示しない。
    """
    rows = _entries(maya, [
        _quant(setup_id="multi", multi_repo=["a/x", "b/y"]),
        _quant(setup_id="err", error="boom", size_gb=0),
        _quant(setup_id="block", blockers=["tokenizers が必要です"]),
        _quant(setup_id="unpub", published=False, size_gb=0),
        _quant(setup_id="ok"),
    ])
    assert not rows["multi"].supported and "複数の repo" in rows["multi"].reason
    assert not rows["err"].supported and "公開" not in rows["err"].reason and rows["err"].reason
    assert not rows["block"].supported and "tokenizers" in rows["block"].reason
    assert not rows["unpub"].supported and "公開されていません" in rows["unpub"].reason
    assert rows["ok"].supported and rows["ok"].reason == ""
    variant = {v["id"]: v for m in rc.models_for("maya", RAM, VRAM, list(rows.values())) for v in m["variants"]}
    assert variant["multi"]["acquire"] == "none" and "複数の repo" in variant["multi"]["reason"]


def test_maya_probe_is_cached_and_dropped_after_registry_change(maya):
    """目的: 2 回目の目録では probe を呼ばず、登録の変更（_save_registry）のあとは呼ぶこと。

    根拠: probe は subprocess で最大 180 秒。画面を開くたびに走らせない（Strata の strata_live と同じ 6 時間）。
    """
    maya_s.clear_catalog_cache()
    rc._maya_entries()
    rc._maya_entries()
    assert maya["calls"] == 1
    maya_s.clear_catalog_cache()          # _save_registry が呼ぶのと同じ
    rc._maya_entries()
    assert maya["calls"] == 2


def test_maya_save_registry_clears_cache(maya, tmp_path, monkeypatch):
    """目的: 登録・削除（_save_registry）が実際にキャッシュを捨てること。根拠: 登録済みの表示が古いままになる。"""
    monkeypatch.setattr(maya_s, "_registry_path", lambda: tmp_path / "reg.json")
    maya_s.catalog_cached()
    maya_s._save_registry([])
    maya_s.catalog_cached()
    assert maya["calls"] == 2


def test_maya_probe_failure_is_not_retried_for_a_while(monkeypatch):
    """目的: probe が失敗したら 10 分は再試行せず、目録は空の Maya で出ること。根拠: 画面のたびに 180 秒待たせない。"""
    calls = {"n": 0}

    def broken(folder=""):
        calls["n"] += 1
        raise maya_s.MayaError("読めない")

    maya_s.clear_catalog_cache()
    monkeypatch.setattr(maya_s, "installed", lambda: True)
    monkeypatch.setattr(maya_s, "catalog", broken)
    assert rc._maya_entries() == [] and rc._maya_entries() == []
    assert calls["n"] == 1
    maya_s.clear_catalog_cache()


def test_api_payload_probes_maya_once(maya, monkeypatch):
    """目的: GET /models/catalog 1 回で Maya の probe が 1 回だけ走ること（entries と models で 2 回走らせない）。"""
    from app.models_mgmt import strata_catalog, strata_live

    monkeypatch.setattr(strata_live, "rows", lambda **kw: None)
    monkeypatch.setattr(strata_catalog, "machine_gib", lambda: (RAM, VRAM))
    maya_s.clear_catalog_cache()
    payload = rc.api_payload()
    assert maya["calls"] == 1
    block = next(b for b in payload["runtimes"] if b["id"] == "maya")
    assert block["entries"] and block["models"]


def test_strata_hand_table_fit_uses_required_memory(monkeypatch):
    """目的: 手の表の Strata の判定がダウンロード量でなく必要メモリ（strata_catalog.fit）であること。

    根拠: qwen/q2_0 はダウンロード 66GB・必要メモリ 37.6GB。RAM 64＋VRAM 31.9 なら必要メモリでは「載る」。
    ダウンロード量で判定すると「遅い」と誤って出ていた（点検 A4）。
    """
    from app.models_mgmt import strata_catalog, strata_live

    monkeypatch.setattr(strata_live, "rows", lambda **kw: None)
    monkeypatch.setattr(strata_catalog, "machine_gib", lambda: (64.0, 31.9))
    monkeypatch.setattr(strata_catalog, "has_nvidia_gpu", lambda: False)
    rows = {e.id: e for e in rc.entries_for("strata")}
    assert rows["qwen/q2_0"].fit == "fits" == rc._fit_for(rows["qwen/q2_0"], 64.0, 31.9)
    assert rows["qwen/iq3_s"].fit == "fits"                     # 大きさ null でもメモリ 54.8 で判定できる
    for entry in rows.values():
        if entry.memory_gib and entry.source == "catalog":
            assert entry.fit == {"fits": "fits", "tight": "tight", "no": "no"}[
                strata_catalog.fit(entry.family, entry.quantization, 64.0, 31.9)], entry.id


def test_strata_hand_table_fit_boundaries(monkeypatch):
    """目的: 必要メモリの 1.1 倍以上で載る・以上で tight・未満で no（strata_catalog.fit）が手の表の行にも出ること。"""
    from app.models_mgmt import strata_catalog, strata_live

    monkeypatch.setattr(strata_live, "rows", lambda **kw: None)
    monkeypatch.setattr(strata_catalog, "has_nvidia_gpu", lambda: False)
    for ram, vram, expected in ((37.6 * 1.1, 0.0, "fits"), (37.6, 0.0, "tight"), (37.5, 0.0, "no")):
        monkeypatch.setattr(strata_catalog, "machine_gib", lambda r=ram, v=vram: (r, v))
        row = next(e for e in rc.entries_for("strata") if e.id == "qwen/q2_0")
        assert row.fit == expected, (ram, expected)


def test_strata_third_party_rows_follow_the_quantization_rule(monkeypatch):
    """目的: 手で足した第三者の Strata の行（HF）が GSQ-RCO・UD-*・Q8_0 の決まりに合うこと。

    根拠: 決まり「Strata は GSQ-RCO・Unsloth UD-*・Q8_0 だけ」。決まりは手で足した行にだけかける
    （Strata 本体が出す公式の行は本体の提供なので対象外）。手の表・live のどちらでも同じ行が出る。
    """
    from app.models_mgmt import strata_catalog, strata_live

    monkeypatch.setattr(strata_catalog, "has_nvidia_gpu", lambda: False)
    for source in (None, json.loads((FIX / "strata-catalog-0.2.27.json").read_text())):
        monkeypatch.setattr(strata_live, "rows", lambda s=source, **kw: s)
        hf_rows = [e for e in rc.entries_for("strata") if e.source == "hf"]
        assert hf_rows
        for entry in hf_rows:
            quant = entry.quantization.casefold()
            ok = (quant.startswith("gsq-rco") or quant.startswith("ud-") or quant == "q8_0"
                  or quant in ("iq2_xs", "iq3_xxs", "iq3_s") and "gsq-rco" in entry.repo.casefold()
                  or quant in ("iq2_xs", "iq3_xxs", "iq3_s") and entry.files == ())   # Swift 版（GSQ-RCO のフォルダ）
            assert ok, entry.id


def test_every_api_row_has_source_url_or_none_and_checked_format():
    """目的: 全行に source_url（HF の repo から作れる行だけ）と checked（YYYY-MM-DD か null）が出ること。

    根拠: 点検 B2。出典の無い行を推測で埋めない。repo のある行は必ずリンクを持つ。
    """
    import re

    for spec in rc.RUNTIMES:
        for entry in rc.entries_for(spec["id"]):
            row = entry.api_row("unknown")
            if entry.repo:
                assert row["source_url"] == f"https://huggingface.co/{entry.repo}", entry.id
            else:
                assert row["source_url"] is None
            assert row["checked"] is None or re.fullmatch(r"\d{4}-\d\d-\d\d", row["checked"]), entry.id
    assert all(e.checked for e in rc.entries_for("radiance"))
