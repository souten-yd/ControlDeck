"""開発の物差し（`./deck.sh dev-metrics`、app/maintenance/dev_metrics.py）。計画 docs/PLAN-board-and-skills.md 段 0。

目的: ① 関門の記録（q-*.log）から PR ごとの回数・不合格・ぶつかり・実行中の run の除外・Noesis の `N#` 行の除外を正しく読む
② マージ後 7 日以内に同じファイルを触る「直し」の PR を元の PR に結ぶ（8 日後・生成物・docs・共有の登録簿・直しでない題名は結ばない）
③ 試験の台帳の同じ指紋が「解決の印」の後に出たら再発、印が無ければ連続の失敗で再発に数えない ④ 取れない源は 0 でなく「未計測」
⑤ 利用者の訂正の記録の入口が追記でき、仕事ごとの直しに入る。
評価: 模擬データだけで期待の数が出る（外へは出ない。gh は差し替えた関数）。
対象: file:backend/app/maintenance/dev_metrics.py
根拠: 2026-12-04 利用者「掲示板などの計画はプロジェクトに記録し、開発を始めて」。対策の前に基準の値を取らないと効果を言えない（段 0）。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime

from app.maintenance import dev_metrics as dm

LOG = """=== 17:09 #902 開始
nothing to commit, working tree clean
判定: 合格（新しく落ちた 0・揺れの新顔 0・期限切れの隔離 0）
#902 MERGED
=== 17:19 #902 終了
=== 17:20 #903 開始
判定: 不合格（この変更で新しく落ちた 1 件）
#903 OPEN
=== 17:30 #903 終了
=== 17:31 #903 開始
#903 ぶつかり: backend/app/main.py
=== 17:32 #903 終了
=== 23:50 #903 開始
判定: 合格（新しく落ちた 0）
#903 MERGED
=== 00:05 #903 終了
=== 00:10 #904 開始
走行中
"""


def test_parse_gate_log_counts_runs_verdicts_and_skips_unfinished():
    runs = dm.parse_gate_log(LOG, datetime(2026, 12, 4, 0, 12))
    assert [(r.pr, r.verdict) for r in runs] == [(902, "pass"), (903, "fail"), (903, "conflict"), (903, "pass")]
    assert runs[1].reason == "この変更で新しく落ちた 1 件" and runs[2].reason.startswith("ぶつかり: backend/app/main.py")
    assert runs[3].state == "MERGED"
    assert runs[3].at.date() == date(2026, 12, 3)  # 日付は更新日から逆算（23:50 は前日）


def test_read_gate_runs_ignores_noesis_lines_and_missing_dir(tmp_path):
    assert dm.read_gate_runs(tmp_path / "none") == []
    (tmp_path / "q-1.log").write_text(LOG)
    (tmp_path / "n169.log").write_text("N#169 検査1: 合格\n")
    assert len(dm.read_gate_runs(tmp_path)) == 4


def _pr(n, title, merged, files):
    return {"number": n, "title": title, "merged_at": merged, "files": files}


def test_post_merge_fix_links_only_same_code_file_within_7_days():
    prs = [_pr(1, "機能 A", "2026-12-01T00:00:00Z", ["a.py", "docs/x.md", "docs/test-catalog.md"]),
           _pr(2, "fix: A の誤り", "2026-12-03T00:00:00Z", ["a.py"]),                     # 結ぶ
           _pr(3, "fix: 文書だけ", "2026-12-03T00:00:00Z", ["docs/x.md"]),                 # docs は結ばない
           _pr(4, "fix: 9 日後", "2026-12-12T00:00:00Z", ["a.py"]),                        # 7 日を超える
           _pr(5, "機能 B", "2026-12-03T00:00:00Z", ["a.py"]),                             # 直しの題名でない
           _pr(6, "fix: 生成物", "2026-12-03T00:00:00Z", ["docs/test-catalog.md"])]        # 生成物は同じとは言わない
    assert dm.link_post_merge_fixes(prs) == {1: [2]}


def test_hotspot_files_are_not_a_link():
    prs = [_pr(i, "機能", f"2026-12-0{1 + i % 2}T00:00:00Z", ["registry.py", f"f{i}.py"]) for i in range(1, 12)]
    prs.append(_pr(99, "fix: 登録簿だけ", "2026-12-05T00:00:00Z", ["registry.py"]))
    assert "registry.py" in dm.hotspot_files(prs)
    assert dm.link_post_merge_fixes(prs) == {}


def _ledger(occ, passes=None, fixed=None):
    return {"occurrences": [{"fp": f, "case": c, "branch": b, "ts": t} for f, c, b, t in occ], "passes": passes or {}, "fixed": fixed or {}}


def test_recurrence_needs_a_resolution_between_failures():
    consecutive = _ledger([("F", "t::a", "b", 100), ("F", "t::a", "b", 200)])
    assert dm.count_recurrences(consecutive) == []                                   # 解決の印が無い連続の失敗は再発でない
    passed = _ledger([("F", "t::a", "b", 100), ("F", "t::a", "b", 300)], passes={("t::a", "b"): [200]})
    assert [r["ts"] for r in dm.count_recurrences(passed)] == [300]
    other_branch_pass = _ledger([("F", "t::a", "b", 100), ("F", "t::a", "b", 300)], passes={("t::a", "x"): [200]})
    assert dm.count_recurrences(other_branch_pass) == []                             # 別 branch の合格は解決でない
    fixed = _ledger([("F", "t::a", "b", 100), ("F", "t::a", "c", 300)], fixed={"F": [200]})
    assert len(dm.count_recurrences(fixed)) == 1                                     # 台帳が fixed にした後の再発


def test_read_fingerprint_events_from_ledger_and_flaky_excluded(tmp_path):
    db = tmp_path / "results.sqlite3"
    conn = sqlite3.connect(db)
    conn.executescript("""
    CREATE TABLE runs (run_id TEXT, branch TEXT, started REAL);
    CREATE TABLE cases (run_id TEXT, case_id TEXT, outcome TEXT, fingerprint TEXT);
    CREATE TABLE failures (fingerprint TEXT, status TEXT, moved_at REAL);
    INSERT INTO runs VALUES ('r1','b',100),('r2','b',200),('r3','b',300);
    INSERT INTO cases VALUES ('r1','t::a','failed','F'),('r2','t::a','passed',''),('r3','t::a','failed','F'),('r3','t::z','flaky','G');
    """)
    conn.commit(); conn.close()
    data = dm.read_fingerprint_events(db)
    assert len(data["occurrences"]) == 2 and [r["ts"] for r in dm.count_recurrences(data)] == [300]
    assert dm.read_fingerprint_events(tmp_path / "none.sqlite3") is None


def test_events_record_and_missing_is_unmeasured(tmp_path):
    path = dm.events_path(tmp_path)
    assert dm.read_events(path) is None
    dm.record_event(path, 11, "correction", "利用者が直した", ts=datetime(2026, 12, 2, 12).timestamp())
    dm.record_event(path, "12", "user_edit", ts=datetime(2026, 12, 2, 13).timestamp())
    with path.open("a") as fh:
        fh.write("壊れた行\n")
    assert [e["kind"] for e in dm.read_events(path)] == ["correction", "user_edit"]
    try:
        dm.record_event(path, 1, "other")
        raise AssertionError
    except ValueError:
        pass


def test_compute_weekly_values_and_unmeasured():
    today = date(2026, 12, 4)  # W49
    runs = dm.parse_gate_log(LOG, datetime(2026, 12, 4, 0, 12))
    prs = [_pr(902, "機能", "2026-12-03T10:00:00Z", ["a.py"]), _pr(903, "機能", "2026-12-03T11:00:00Z", ["b.py"]),
           _pr(905, "fix: a", "2026-12-04T01:00:00Z", ["a.py"]), _pr(800, "古い機能", "2026-11-25T10:00:00Z", ["c.py"])]
    events = [{"ts": datetime(2026, 12, 3, 9).timestamp(), "work_id": "903", "kind": "correction"}]
    r = dm.compute(weeks=2, today=today, gate_runs=runs, prs=prs, ledger=None, events=events)
    w = r["weeks"][-1]
    assert (w["prs_merged"], w["gate_measured_prs"], w["gate_fails"], w["gate_conflicts"], w["rework_prs"]) == (3, 2, 1, 1, 1)
    # 902: 直し 0 は 1 回で通ったが、マージ後 905 が同じ a.py を直した → 1。903: 不合格 1・ぶつかり 1 で max(1, 2)=2、訂正 1 → 3
    assert w["visible_fixes"] == 4 and w["first_pass"] == 0 and w["first_pass_rate"] == 0.0
    assert w["post_merge_fix_prs"] == 1 and w["corrections"] == 1 and w["cost"] == dm.UNMEASURED
    assert w["recurrences"] is None and w["recurrence_rate"] is None                  # 台帳なし = 未計測（0 ではない）
    old = r["weeks"][0]
    assert old["prs_merged"] == 1 and old["gate_measured_prs"] == 0 and old["first_pass_rate"] is None  # 古い週は関門の記録が無い
    assert any("台帳" in u for u in r["unmeasured"]) and any("費用" in u for u in r["unmeasured"])
    assert "未計測" in dm.render_table(r)


def test_fetch_merged_prs_uses_injected_runner_and_splits_full_windows():
    calls = []

    class Out:
        def __init__(self, s): self.stdout = s

    def run(cmd, **kw):
        calls.append(cmd[cmd.index("--search") + 1])
        rows = [{"number": 1, "title": "t", "mergedAt": "2026-12-01T00:00:00Z", "files": [{"path": "a.py"}]}]
        return Out(json.dumps(rows))

    prs = dm.fetch_merged_prs("o/r", date(2026, 12, 1), date(2026, 12, 2), run=run, page=60)
    assert prs == [{"number": 1, "title": "t", "merged_at": "2026-12-01T00:00:00Z", "files": ["a.py"]}] and calls
    calls.clear()
    dm.fetch_merged_prs("o/r", date(2026, 12, 1), date(2026, 12, 2), run=run, page=1)
    assert len(calls) > 1  # 上限に達した窓は割って取り直す
