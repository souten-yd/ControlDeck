"""ベンチマークの本（benchmarks/*.yaml）を読み、形を検査し、引けるようにする。

決まり（docs/PLAN-sim-knowledge.md §2・§4）:
- 状態は 2 つ。verified = 一次の出典（または解析解の導出）で基準値を確かめ、許容誤差に根拠がある。
  reference = 二次情報だけ、または許容誤差の根拠が無い。参考であり合否には使わない。
- 基準値は事実として持ち出典を必ず付ける。利用条件の無い資料はファイルを同梱せず、数値・URL・取り方だけを持つ。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

BENCH_DIR = Path(__file__).parent / "benchmarks"

Domain = Literal["fluid", "em", "motor"]
Status = Literal["verified", "reference"]


class Tolerance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["rel", "abs"]
    value: float = Field(ge=0)
    # 許容の根拠。空なら根拠なし（その量は verified の問題では使えない）。
    basis: str | None = None


class Quantity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    unit: str = ""
    # scalar: 数 1 つ／table: 点ごとの数表（x と reference が同じ長さ）／series_error: 真値と推定値の時系列の誤差指標
    kind: Literal["scalar", "table", "series_error"] = "scalar"
    reference: float | list[float] | None = None
    x: list[float] | None = None
    x_name: str = ""
    # table の比べ方。max_abs = 点ごとの差の最大、rms = 差の二乗平均平方根。rel は基準値の同じ指標で割る。
    compare: Literal["max_abs", "rms"] = "max_abs"
    tolerance: Tolerance | None = None
    # series_error: 指標（max / rms / steady_bias）ごとの許容
    metrics: dict[Literal["max", "rms", "steady_bias"], Tolerance] | None = None
    note: str = ""

    @model_validator(mode="after")
    def _shape(self) -> "Quantity":
        if self.kind == "scalar":
            if self.reference is not None and not isinstance(self.reference, (int, float)):
                raise ValueError(f"{self.name}: scalar の基準値は数 1 つ")
        elif self.kind == "table":
            if self.reference is not None:
                if not isinstance(self.reference, list) or not self.reference:
                    raise ValueError(f"{self.name}: table の基準値は数のリスト")
                if self.x is not None and len(self.x) != len(self.reference):
                    raise ValueError(f"{self.name}: x と基準値の長さが違う")
        else:
            if self.reference is not None:
                raise ValueError(f"{self.name}: series_error は基準値を持たない（真値は出力で受ける）")
            if not self.metrics:
                raise ValueError(f"{self.name}: series_error には metrics が要る")
        return self


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str
    kind: Literal["primary", "secondary"]
    checked: str  # 確かめた日（YYYY-MM-DD）。未確認なら空にせず "unchecked"
    what: str = ""  # 何を確かめたか


class Concepts(BaseModel):
    """概念の札。ja[i] と en[i] は同じ概念の日英の名前（組）。Noesis へは「名前＝ja・別名＝en」で 1 つの概念にそろえて送る（同じ綴りなら同じ名前を並べる）。"""
    model_config = ConfigDict(extra="forbid")
    ja: list[str]
    en: list[str]

    @model_validator(mode="after")
    def _paired(self) -> "Concepts":
        if len(self.ja) != len(self.en):
            raise ValueError(f"概念の札の ja と en は同じ長さ（ja[i] と en[i] が同じ概念）: {len(self.ja)} と {len(self.en)}")
        return self


class Benchmark(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    domain: Domain
    title: str
    status: Status
    cost: Literal["trivial", "light", "medium", "heavy"]
    definition: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    quantities: list[Quantity]
    sources: list[Source]
    concepts: Concepts
    license_note: str
    # 解析解の問題: 式そのものが基準。導出と検算の点を持つ。
    analytic: bool = False
    derivation: str | None = None
    # 足りないもの（reference の理由・原典との突き合わせなど）
    missing: str | None = None

    @model_validator(mode="after")
    def _status_rules(self) -> "Benchmark":
        if len({q.name for q in self.quantities}) != len(self.quantities):
            raise ValueError("量の名前が重複している")
        if self.status == "verified":
            has_primary = any(s.kind == "primary" for s in self.sources)
            if not (has_primary or (self.analytic and self.derivation)):
                raise ValueError("verified には一次の出典か、解析解の導出が要る")
            for q in self.quantities:
                if q.reference is None and q.kind != "series_error":
                    raise ValueError(f"verified の {q.name} に基準値が無い")
                tols = list(q.metrics.values()) if q.metrics else [q.tolerance]
                if any(t is None or not t.basis for t in tols):
                    raise ValueError(f"verified の {q.name} に許容の根拠が無い")
        return self


def _load_file(path: Path) -> Benchmark:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    bench = Benchmark.model_validate(data)
    if bench.id != path.stem:
        raise ValueError(f"{path.name}: id（{bench.id}）とファイル名が違う")
    return bench


def load_all(directory: Path | None = None) -> list[Benchmark]:
    """全問を読み、形を検査する。1 問でも壊れていれば例外（どのファイルかを含む）。"""
    out = []
    for path in sorted((directory or BENCH_DIR).glob("*.yaml")):
        try:
            out.append(_load_file(path))
        except Exception as exc:  # noqa: BLE001 - ファイル名を付けて投げ直す
            raise ValueError(f"{path.name}: {exc}") from exc
    return out


def get(benchmark_id: str, directory: Path | None = None) -> Benchmark:
    for b in load_all(directory):
        if b.id == benchmark_id:
            return b
    raise KeyError(benchmark_id)


def search(
    domain: str | None = None,
    concept: str | None = None,
    status: str | None = None,
    directory: Path | None = None,
) -> list[Benchmark]:
    """分野・概念の札（日本語か英語、部分一致・大文字小文字無視）・状態で絞る。"""
    result = []
    for b in load_all(directory):
        if domain and b.domain != domain:
            continue
        if status and b.status != status:
            continue
        if concept:
            c = concept.lower()
            if not any(c in t.lower() for t in b.concepts.ja + b.concepts.en):
                continue
        result.append(b)
    return result
