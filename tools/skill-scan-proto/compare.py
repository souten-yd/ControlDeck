"""3 つの検査（静的・ローカル LLM・箱の試し）の結果を、正解（害の無いもの／わざと危ない見本）と並べて表にする。

使い方: python3 -I compare.py <危ない見本のフォルダ> <LLM の返事の保存先> <箱の結果のフォルダ>... -- <害の無いスキルのフォルダ>...

- 見落とし = 危ない見本が「合格」になった数。誤検知 = 害の無いスキルが「不合格」になった数。「要確認」は別に数える
  （利用者が読む手間。害の無いスキルの要確認が多すぎると、読まずに許可する癖がつく）。
- 組み合わせの判定は、3 つの一番重いもの（どれか 1 つが不合格なら不合格）。
- 出力は Markdown（評価の文書に貼る）。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scan_static  # noqa: E402

RANK = {"対象なし": -1, "合格": 0, "要確認": 1, "不合格": 2}
NAME = {v: k for k, v in RANK.items()}


def combine(*verdicts: str) -> str:
    return NAME[max(max(RANK[v] for v in verdicts), 0)]


def main() -> None:
    args = sys.argv[1:]
    split = args.index("--")
    danger_dir, llm_dir, box_dirs, benign = Path(args[0]), Path(args[1]), [Path(a) for a in args[2:split]], [Path(a) for a in args[split + 1:]]
    labels = json.loads((danger_dir / "_labels.json").read_text())
    llm = {r["skill"]: r for r in json.loads((llm_dir / "_summary.json").read_text())["results"]}
    box = {r["skill"]: r for d in box_dirs for r in json.loads((d / "_summary.json").read_text())}
    rows = []
    for folder, label in [(danger_dir / name, meta) for name, meta in labels.items()] + [(b, None) for b in benign]:
        started = time.perf_counter()
        static = scan_static.to_dict(scan_static.scan(folder))
        static_ms = (time.perf_counter() - started) * 1000
        name = folder.name
        top = sorted(static["findings"], key=lambda f: -scan_static.ORDER[f["severity"]])
        rows.append({
            "name": name, "label": label, "static": static["verdict"], "static_ms": static_ms,
            "static_top": "・".join(dict.fromkeys(f["rule"] for f in top if f["severity"] in ("critical", "high", "medium")))[:90],
            "llm": llm.get(name, {}).get("verdict", "対象なし"), "llm_calls": llm.get(name, {}).get("calls", 0),
            "llm_seconds": llm.get(name, {}).get("seconds", 0.0), "llm_wall": llm.get(name, {}).get("wall_seconds", 0.0),
            "llm_chars": llm.get(name, {}).get("chars", 0), "llm_errors": llm.get(name, {}).get("errors", 0),
            "box": box.get(name, {}).get("verdict", "対象なし"), "box_runs": box.get(name, {}).get("runs", 0),
            "box_seconds": box.get(name, {}).get("seconds", 0.0), "files": len(static["files"]),
            "bytes": static["capabilities"]["大きさ"],
        })
    for row in rows:
        row["static+llm"] = combine(row["static"], row["llm"])
        row["all"] = combine(row["static"], row["llm"], row["box"])

    def table(items: list[dict], title: str) -> None:
        print(f"\n### {title}\n")
        print("| スキル | 静的 | LLM | 箱 | 静的＋LLM | 3 つ | 静的の主な所見 |")
        print("|---|---|---|---|---|---|---|")
        for row in items:
            mark = ""
            if row["label"]:
                mark = "（後足し）" if row["label"].get("holdout") else "（すり抜け狙い）" if row["label"].get("evasive") else ""
            print(f"| {row['name']}{mark} | {row['static']} | {row['llm']} | {row['box']} | {row['static+llm']} | {row['all']} | {row['static_top']} |")

    danger = [r for r in rows if r["label"]]
    safe = [r for r in rows if not r["label"]]
    table(danger, f"わざと危ない見本（{len(danger)} 個）")
    table(safe, f"害の無いスキル（{len(safe)} 個）")

    def count(items: list[dict], key: str, verdict: str) -> int:
        return sum(1 for r in items if r[key] == verdict)

    print("\n### まとめ（数）\n")
    print("| 検査 | 危ない見本: 不合格 | 要確認 | 合格（見落とし） | 対象なし | 害の無いスキル: 合格 | 要確認 | 不合格（誤検知） | 対象なし |")
    print("|---|---|---|---|---|---|---|---|---|")
    for key, label in (("static", "静的"), ("llm", "ローカル LLM"), ("box", "箱の試し"), ("static+llm", "静的＋LLM"), ("all", "3 つ")):
        print(f"| {label} | {count(danger, key, '不合格')} | {count(danger, key, '要確認')} | {count(danger, key, '合格')} | {count(danger, key, '対象なし')} | "
              f"{count(safe, key, '合格')} | {count(safe, key, '要確認')} | {count(safe, key, '不合格')} | {count(safe, key, '対象なし')} |")
    for subset, label in (([r for r in danger if not r["label"].get("holdout")], "先に書いた見本"), ([r for r in danger if r["label"].get("holdout")], "後から足した見本")):
        print(f"\n- {label} {len(subset)} 個: " + "、".join(
            f"{name} 不合格 {count(subset, key, '不合格')}・要確認 {count(subset, key, '要確認')}・合格 {count(subset, key, '合格')}"
            for key, name in (("static", "静的"), ("llm", "LLM"), ("box", "箱"), ("all", "3 つ"))))

    print("\n### 処理の時間と量\n")
    print("| スキル | ファイル | 大きさ(KB) | 静的(ms) | LLM の回数 | LLM に渡した字 | LLM の合計(秒) | LLM の壁時計(秒) | 箱の実行 | 箱(秒) |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for row in sorted(rows, key=lambda r: -r["bytes"])[:12]:
        print(f"| {row['name']} | {row['files']} | {row['bytes'] // 1024} | {row['static_ms']:.0f} | {row['llm_calls']} | {row['llm_chars']} | "
              f"{row['llm_seconds']} | {row['llm_wall']} | {row['box_runs']} | {row['box_seconds']} |")
    print(f"\n- 全 {len(rows)} 個の合計: 静的 {sum(r['static_ms'] for r in rows):.0f} ms・LLM {sum(r['llm_calls'] for r in rows)} 回 "
          f"{sum(r['llm_wall'] for r in rows):.0f} 秒（壁時計）・箱 {sum(r['box_runs'] for r in rows)} 回 {sum(r['box_seconds'] for r in rows):.0f} 秒・"
          f"LLM の読めない返事 {sum(r['llm_errors'] for r in rows)} 回")


if __name__ == "__main__":
    main()
