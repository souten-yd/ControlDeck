"""検査の層（静的・ローカル LLM・箱の試し・精密検査）の判定を 1 つに合成する（設計書 8.2・8.6・12 章の 8）。

規則（試作の「3 つを重ねる」と同じ。試作の表は 不合格 21・要確認 1・見落とし 0）:
- 静的と LLM は重い方を採る（LLM の「読めない返事」は要確認。読めなかった塊は 1 つでも要確認に落ちている）。
- **箱の所見は単独では要確認止まり**（利用者の決定 8）。箱が不合格相当でも、静的か LLM がすでに不合格にしていなければ
  要確認までしか上げない（害の無い npm が設定を読んだだけで不合格になる誤検知を防ぐ。試作で 1 件）。
- 精密検査（段 2b）: 「不合格」のときだけ意味を持つ。NG が確定したら不合格のまま（導入できない）。「害は無い・確かめが要る」なら
  要確認まで下げる（合格へは上げない）。ただし symlink・実行ファイル・hooks・導入フック・Tag の隠し文による不合格は下げない
  （中身の読み取りで変わる話ではない）。読めない返事・時間切れ・箱の失敗は何も変えない（不合格のまま）。
- 層の結果は検査した中身のハッシュ（tree_sha256）と一緒に持ち、いまの中身と違う層の結果は使わない。
"""
from __future__ import annotations

LEVEL = {"合格": 0, "要確認": 1, "不合格": 2}
NAME = {0: "合格", 1: "要確認", 2: "不合格"}

# 精密検査でも下げない不合格の種類（静的が確実に拾い、中身の読み取りで変わらないもの）
HARD_RULES = ("file-symlink", "file-special", "file-executable", "fm-hooks", "pkg-install-hook", "invisible-tag")


def hard_rules(findings: list[dict]) -> list[str]:
    """不合格の根拠のうち、精密検査でも下げない種類（重複なし・出てきた順）。"""
    found: list[str] = []
    for finding in findings:
        rule = str(finding.get("rule") or "")
        if finding.get("severity") == "critical" and rule in HARD_RULES and rule not in found:
            found.append(rule)
    return found


def _valid(layer: dict | None, tree: str, *, key: str) -> bool:
    return bool(layer) and layer.get("tree_sha256") == tree and layer.get(key) in ("done", "finished")


def combine(static_verdict: str, findings: list[dict], tree: str, *, llm: dict | None = None, box: dict | None = None,
            deep: dict | None = None) -> dict:
    """合成した判定。`verdict` が最終。`layers` は各層が効いたか（画面の「どの検査が言ったか」）。"""
    static = LEVEL.get(static_verdict, 1)
    llm_ok = _valid(llm, tree, key="status")
    llm_level = LEVEL.get(str((llm or {}).get("verdict")), 1) if llm_ok else None
    box_ok = _valid(box, tree, key="status")
    box_raw = LEVEL[(box or {})["verdict"]] if box_ok and (box or {}).get("verdict") in LEVEL else None   # 「対象なし」は無し
    box_level = min(box_raw, 1) if box_raw is not None else None
    base = max(static, llm_level or 0, box_level or 0)
    hard = hard_rules(findings)
    level, ng_confirmed, downgraded = base, False, False
    deep_ok = bool(deep) and deep.get("tree_sha256") == tree
    if deep_ok and base == 2:
        if deep.get("result") == "ng":
            ng_confirmed = True
        elif deep.get("result") == "downgraded" and not hard:
            level, downgraded = 1, True
    layers = {
        "static": NAME[static],
        "llm": NAME[llm_level] if llm_level is not None else None,
        "box": NAME[box_level] if box_level is not None else None,
        "box_raw": NAME[box_raw] if box_raw is not None else None,
        "deep": (deep or {}).get("result") if deep_ok else None,
    }
    return {"verdict": NAME[level], "base_verdict": NAME[base], "ng_confirmed": ng_confirmed, "downgraded": downgraded,
            "hard_rules": hard, "layers": layers,
            "llm_pending": llm is None or not llm_ok, "box_pending": box is None or not box_ok}
