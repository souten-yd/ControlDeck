"""出力とベンチマークの基準値を比べ、量ごとの差・許容・合否と全体の合否を返す。

決まり:
- reference の問題は合否を「参考」で返し、全体の合否に入れない（overall = "reference"）。
- 数表は点ごとの差の max_abs か rms を、問題の定義（compare）で比べる。rel は基準値の同じ指標で割る。
- series_error（センサレスの「真の値 − 推定値」）は時系列 2 本から max / rms / steady_bias を比べる。
- 許容ちょうどは合格（境界を含む）。出力が足りない・形が違う量は不合格。
"""
from __future__ import annotations

import math
from typing import Any

from . import catalog

_EPS = 1e-12  # 許容ちょうどの浮動小数の揺れを吸収


def _within(error: float, tol: catalog.Tolerance, scale: float) -> bool:
    limit = tol.value if tol.type == "abs" else tol.value * scale
    return error <= limit * (1 + _EPS) + 1e-300


def _norm(values: list[float], compare: str) -> float:
    if compare == "rms":
        return math.sqrt(sum(v * v for v in values) / len(values))
    return max(abs(v) for v in values)


def _row(q: catalog.Quantity, error: float | None, tol: catalog.Tolerance | None, passed: bool | None, note: str = "", metric: str = "") -> dict[str, Any]:
    return {
        "name": q.name + (f".{metric}" if metric else ""),
        "unit": q.unit,
        "error": error,
        "tolerance": None if tol is None else {"type": tol.type, "value": tol.value},
        "passed": passed,  # None = 比べられない（基準値か許容が無い）
        "note": note,
    }


def _judge_scalar(q: catalog.Quantity, out: Any) -> dict[str, Any]:
    if q.reference is None or q.tolerance is None:
        return _row(q, None, q.tolerance, None, "基準値か許容が無い（参考）")
    if isinstance(out, bool) or not isinstance(out, (int, float)) or not math.isfinite(out):
        return _row(q, None, q.tolerance, False, "出力が数ではない")
    err = abs(float(out) - q.reference)
    return _row(q, err, q.tolerance, _within(err, q.tolerance, abs(q.reference)))


def _judge_table(q: catalog.Quantity, out: Any) -> dict[str, Any]:
    if q.reference is None or q.tolerance is None:
        return _row(q, None, q.tolerance, None, "基準値か許容が無い（参考）")
    ref = q.reference
    if not isinstance(out, list) or len(out) != len(ref) or not all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in out
    ):
        return _row(q, None, q.tolerance, False, f"出力は長さ {len(ref)} の数のリストが要る")
    diffs = [float(o) - r for o, r in zip(out, ref)]
    err = _norm(diffs, q.compare)
    return _row(q, err, q.tolerance, _within(err, q.tolerance, _norm(ref, q.compare)), f"compare={q.compare}")


def series_errors(true: list[float], est: list[float], steady_from: float = 0.8) -> dict[str, float]:
    """真の値 − 推定値 の時系列から 最大・RMS・定常の偏差（末尾 steady_from 以降の平均の絶対値）を返す。"""
    if len(true) != len(est) or len(true) < 2:
        raise ValueError("true と estimated は同じ長さ（2 点以上）が要る")
    if not 0 <= steady_from < 1:
        raise ValueError("steady_from は 0 以上 1 未満")
    e = [t - s for t, s in zip(true, est)]
    start = int(len(e) * steady_from)
    tail = e[start:] or e[-1:]
    return {
        "max": max(abs(v) for v in e),
        "rms": math.sqrt(sum(v * v for v in e) / len(e)),
        "steady_bias": abs(sum(tail) / len(tail)),
    }


def _judge_series(q: catalog.Quantity, out: Any) -> list[dict[str, Any]]:
    assert q.metrics
    try:
        if not isinstance(out, dict):
            raise ValueError("出力は {true: [...], estimated: [...]} が要る")
        got = series_errors(out["true"], out["estimated"], float(out.get("steady_from", 0.8)))
    except (KeyError, TypeError, ValueError) as exc:
        return [_row(q, None, tol, False, f"出力の形が不正: {exc}", m) for m, tol in q.metrics.items()]
    rows = []
    for m, tol in q.metrics.items():
        rows.append(_row(q, got[m], tol, _within(got[m], tol, 1.0), "", m))
    return rows


def judge(benchmark_id: str, outputs: dict[str, Any], directory=None) -> dict[str, Any]:
    """合否を返す。overall: pass / fail / reference（参考。合否に使わない）。"""
    b = catalog.get(benchmark_id, directory)
    rows: list[dict[str, Any]] = []
    for q in b.quantities:
        if q.name not in outputs:
            rows.append(_row(q, None, q.tolerance, False if b.status == "verified" else None, "出力に無い"))
            continue
        if q.kind == "scalar":
            rows.append(_judge_scalar(q, outputs[q.name]))
        elif q.kind == "table":
            rows.append(_judge_table(q, outputs[q.name]))
        else:
            rows.extend(_judge_series(q, outputs[q.name]))
    extra = sorted(set(outputs) - {q.name for q in b.quantities})
    if b.status == "reference":
        overall = "reference"
    else:
        overall = "pass" if rows and all(r["passed"] is True for r in rows) else "fail"
    return {
        "benchmark_id": b.id,
        "status": b.status,
        "overall": overall,
        "counts_toward_gate": b.status == "verified",
        "quantities": rows,
        "unused_outputs": extra,
    }
