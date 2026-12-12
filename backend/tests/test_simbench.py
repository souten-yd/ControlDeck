"""シミュレーション検証用ベンチマーク（app/simbench）の試験。

目的: 注文で作ったシミュレーションの正確さを「機械が決める合否」で担保する土台（docs/PLAN-sim-knowledge.md §2）が、
(1) 本の形を壊さず、(2) 根拠のある問題だけを合否に使い、(3) 境界・参考・センサレスの形を正しく判定することを守る。
根拠: 基準値や許容を黙って緩める・参考の問題が合否に混ざる・出典の無い問題が verified を名乗る、のどれも
開発の完了の条件を無意味にする。
"""
import json
import math

import pytest

from app.simbench import catalog, cli, judge as J


def _all():
    return catalog.load_all()


# --- 本の形 ---------------------------------------------------------------

def test_all_yaml_pass_schema_and_ids_unique():
    # 目的: 全問が形の検査（Pydantic）を通り、ファイル名と id が一致し、重複が無い。最初の 15 問・各分野 5 問。
    benches = _all()
    ids = [b.id for b in benches]
    assert len(ids) == len(set(ids)) == 15
    for dom in ("fluid", "em", "motor"):
        assert sum(b.domain == dom for b in benches) == 5


def test_verified_have_primary_source_or_derivation():
    # 目的: verified は一次の出典（URL・確かめた日つき）か、解析解の導出を持つ。根拠: 出典の無い値を合否に使わない。
    for b in _all():
        if b.status != "verified":
            continue
        primary = [s for s in b.sources if s.kind == "primary" and s.checked != "unchecked"]
        assert primary or (b.analytic and b.derivation), b.id
        for q in b.quantities:
            tols = list(q.metrics.values()) if q.metrics else [q.tolerance]
            assert all(t and t.basis for t in tols), (b.id, q.name)


def test_every_benchmark_has_concepts_and_license_note():
    # 目的: 概念の札（日本語・英語）と利用条件の注記が全問にある。後の段で Noesis の概念の網へつなぐため。
    for b in _all():
        assert b.concepts.ja and b.concepts.en and b.license_note, b.id


def test_reference_explains_what_is_missing():
    # 目的: reference の問題は、足りないものを書いている（reference のまま放置しない）。
    for b in _all():
        if b.status == "reference":
            assert b.missing, b.id


def test_dfg_2d1_values_match_official_page():
    # 目的: 司令塔が FeatFlow の公式ページで確かめた値から外れていない。
    q = {x.name: x.reference for x in catalog.get("fluid-dfg-cylinder-2d1").quantities}
    assert q == {"C_D": 5.57953523384, "C_L": 0.010618948146, "delta_p": 0.11752016697}


def test_verified_without_basis_is_rejected(tmp_path):
    # 目的: 許容の根拠が無い量を持つ verified は読み込みで拒否される。
    src = (catalog.BENCH_DIR / "fluid-poiseuille-couette.yaml").read_text(encoding="utf-8")
    bad = src.replace('basis: "解析解 G H²/(12μ)。同上"', "basis: null")
    assert bad != src
    (tmp_path / "fluid-poiseuille-couette.yaml").write_text(bad, encoding="utf-8")
    with pytest.raises(ValueError):
        catalog.load_all(tmp_path)


def test_search_by_domain_concept_status():
    # 目的: 分野・概念（日本語/英語）・状態で絞れる。
    assert {b.id for b in catalog.search(domain="motor")} >= {"motor-pmsm-dq-steady"}
    assert [b.id for b in catalog.search(concept="キャビティ")] == ["fluid-cavity-ghia-re100"]
    assert [b.id for b in catalog.search(concept="lid-driven cavity")] == ["fluid-cavity-ghia-re100"]
    assert all(b.status == "reference" for b in catalog.search(status="reference"))


# --- 合否の判定 -----------------------------------------------------------

def _ref(bid):
    return {q.name: q.reference for q in catalog.get(bid).quantities}


def test_judge_pass_with_exact_reference():
    # 目的: 基準値そのものを出せば全体が合格。
    r = J.judge("fluid-dfg-cylinder-2d1", _ref("fluid-dfg-cylinder-2d1"))
    assert r["overall"] == "pass" and r["counts_toward_gate"] is True


def test_judge_fail_when_out_of_tolerance():
    # 目的: 許容を超えた量が 1 つあれば全体が不合格で、どの量かが分かる。
    out = _ref("fluid-dfg-cylinder-2d1")
    out["C_D"] *= 1.02  # 許容 1% を超える
    r = J.judge("fluid-dfg-cylinder-2d1", out)
    assert r["overall"] == "fail"
    assert [x["name"] for x in r["quantities"] if x["passed"] is False] == ["C_D"]


def test_judge_boundary_is_inclusive():
    # 目的: 許容ちょうどは合格、わずかに超えれば不合格（境界）。C_D の相対許容 1% で見る。
    out = _ref("fluid-dfg-cylinder-2d1")
    out["C_D"] *= 1.01
    assert J.judge("fluid-dfg-cylinder-2d1", out)["overall"] == "pass"
    out["C_D"] = _ref("fluid-dfg-cylinder-2d1")["C_D"] * 1.0101
    assert J.judge("fluid-dfg-cylinder-2d1", out)["overall"] == "fail"


def test_judge_missing_or_bad_output_fails():
    # 目的: 出力が足りない・数でない量は不合格（黙って通さない）。
    out = _ref("fluid-dfg-cylinder-2d1")
    del out["C_L"]
    assert J.judge("fluid-dfg-cylinder-2d1", out)["overall"] == "fail"
    out = _ref("fluid-dfg-cylinder-2d1")
    out["C_D"] = float("nan")
    assert J.judge("fluid-dfg-cylinder-2d1", out)["overall"] == "fail"


def test_table_compare_max_abs():
    # 目的: 数表は点ごとの差の最大で比べる。1 点だけ許容超えでも不合格。
    ref = _ref("fluid-poiseuille-couette")
    out = {"u_profile": list(ref["u_profile"]), "u_mean": ref["u_mean"]}
    assert J.judge("fluid-poiseuille-couette", out)["overall"] == "pass"
    out["u_profile"][2] += 0.0011
    assert J.judge("fluid-poiseuille-couette", out)["overall"] == "fail"
    out["u_profile"] = out["u_profile"][:3]  # 長さ違い
    assert J.judge("fluid-poiseuille-couette", out)["overall"] == "fail"


def test_table_compare_rms(tmp_path):
    # 目的: compare: rms の問題では二乗平均平方根で比べる（最大では落ちる差が、RMS では通る）。
    src = (catalog.BENCH_DIR / "fluid-poiseuille-couette.yaml").read_text(encoding="utf-8")
    (tmp_path / "fluid-poiseuille-couette.yaml").write_text(src.replace("compare: max_abs", "compare: rms"), encoding="utf-8")
    ref = _ref("fluid-poiseuille-couette")
    prof = list(ref["u_profile"])
    prof[2] += 0.0015  # 最大差 0.0015 > 0.001 だが RMS は 0.0015/√5=0.00067
    out = {"u_profile": prof, "u_mean": ref["u_mean"]}
    assert J.judge("fluid-poiseuille-couette", out, tmp_path)["overall"] == "pass"
    assert J.judge("fluid-poiseuille-couette", out)["overall"] == "fail"


def test_reference_status_never_counts_toward_gate():
    # 目的: reference の問題は、基準どおりでも大きく外れても overall は "reference"（合否に入らない）。
    ref = _ref("fluid-cavity-ghia-re100")
    for out in (ref, {"u_centerline": [9.0] * 17}, {}):
        r = J.judge("fluid-cavity-ghia-re100", out)
        assert r["overall"] == "reference" and r["counts_toward_gate"] is False
    # 基準値の無い量（Modelica）も落ちずに参考で返る
    r = J.judge("motor-modelica-machines-example", {"torque_trace_rms_error": 1.0})
    assert r["overall"] == "reference" and r["quantities"][0]["passed"] is None


# --- センサレスの誤差の形 --------------------------------------------------

def test_series_errors_metrics():
    # 目的: 真の値 − 推定値の 最大・RMS・定常の偏差 を正しく出す。
    true = [0.0] * 10
    est = [1.0, -1.0] + [0.1] * 8  # 誤差 = -est
    m = J.series_errors(true, est, steady_from=0.8)
    assert m["max"] == pytest.approx(1.0)
    assert m["rms"] == pytest.approx(math.sqrt((2 * 1.0 + 8 * 0.01) / 10))
    assert m["steady_bias"] == pytest.approx(0.1)


def test_sensorless_judge_reference_shows_per_metric_result():
    # 目的: センサレスは時系列 2 本を受け、指標ごとの合否を返す（問題は reference なので全体は参考）。
    n = 100
    true = [0.01 * i for i in range(n)]
    good = {"angle_error_rad": {"true": true, "estimated": [t - 0.01 for t in true]}}
    r = J.judge("motor-sensorless-error", good)
    rows = {x["name"]: x for x in r["quantities"]}
    assert rows["angle_error_rad.max"]["passed"] is True
    assert rows["angle_error_rad.steady_bias"]["error"] == pytest.approx(0.01)
    assert rows["speed_error_rad_s"]["passed"] is None  # 出力なし（参考の問題なので不合格にはしない）
    bad = {"angle_error_rad": {"true": true, "estimated": [t - 0.5 for t in true]}}
    rows = {x["name"]: x for x in J.judge("motor-sensorless-error", bad)["quantities"]}
    assert rows["angle_error_rad.max"]["passed"] is False
    assert J.judge("motor-sensorless-error", bad)["overall"] == "reference"
    # 形の違い（長さ不一致）は不合格行になる
    r = J.judge("motor-sensorless-error", {"angle_error_rad": {"true": [0, 1], "estimated": [0]}})
    assert not any(x["passed"] for x in r["quantities"] if x["name"].startswith("angle"))


# --- CLI ------------------------------------------------------------------

def test_cli_list_show_judge(tmp_path, capsys):
    # 目的: deck.sh simbench の本体。list/show/judge が動き、不合格は終了コード 1、不明な id は 2。
    assert cli.main(["list", "--domain", "em"]) == 0
    assert "em-team7" in capsys.readouterr().out
    assert cli.main(["show", "motor-svpwm-linear-limit"]) == 0
    assert json.loads(capsys.readouterr().out)["id"] == "motor-svpwm-linear-limit"
    good = tmp_path / "g.json"
    good.write_text(json.dumps(_ref("motor-svpwm-linear-limit")))
    assert cli.main(["judge", "motor-svpwm-linear-limit", str(good)]) == 0
    capsys.readouterr()
    bad = tmp_path / "b.json"
    bad.write_text(json.dumps({"v_phase_peak_max": 1.0, "v_line_peak_max": 1.0, "gain_vs_spwm": 1.0}))
    assert cli.main(["judge", "motor-svpwm-linear-limit", str(bad)]) == 1
    assert cli.main(["show", "nope"]) == 2
