"""結果の読み手（差し替えられる形）。試験の道具が出す結果を、道具に依らない CaseResult の一覧へ。

最初から JUnit XML・TAP・終了コードの 3 つ。JUnit なら pytest（--junitxml）・Playwright（junit reporter）・jest（jest-junit）・
vitest（--reporter=junit）・go（go-junit-report）・cargo-nextest（junit）・Maven・phpunit がそのまま読める。
新しい形式は `register_reader("名前", 関数)` で足す（関数は `(arg, ctx) -> list[CaseResult]`）。toml の `result = "名前:arg"` で選ぶ。
"""
from __future__ import annotations

import glob
import hashlib
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

ATTACHMENT = re.compile(r"\[\[ATTACHMENT\|([^\]]+)\]\]")


@dataclass
class CaseResult:
    case_id: str
    outcome: str                  # passed | failed | skipped | flaky
    duration: float = 0.0
    message: str = ""
    fingerprint: str = ""
    attachments: list[str] = field(default_factory=list)   # 失敗に結び付いたファイル（Playwright の trace・画面写真）


@dataclass
class ReadContext:
    suite: str
    exit_code: int | None
    duration: float
    cwd: Path
    out_dir: Path            # {out}
    output_path: Path        # 標準出力・標準エラーの全文（tap が読む）


# ------------------------------------------------------------------ 指紋

_NOISE = (
    (re.compile(r"0x[0-9a-fA-F]+"), "0xN"),
    (re.compile(r"\b[0-9a-fA-F]{8,}\b"), "H"),
    (re.compile(r"/tmp/\S+"), "/tmp/P"),
    (re.compile(r"\d+(?:\.\d+)?"), "N"),
    (re.compile(r"\s+"), " "),
)


def fingerprint(message: str) -> str:
    """誤りの文から数字・番地・16 進・一時のパスを除いた hash（12 桁）。同じ原因の失敗をまとめる印。空の誤りは空。"""
    text = (message or "").strip()
    if not text:
        return ""
    head = " ".join(text.splitlines()[:3])[:400]
    for pattern, repl in _NOISE:
        head = pattern.sub(repl, head)
    return hashlib.sha1(head.strip().lower().encode("utf-8")).hexdigest()[:12]


def _first_line(text: str, limit: int = 300) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:limit]
    return ""


# ------------------------------------------------------------------ JUnit

def parse_junit(xml_text: str) -> list[CaseResult]:
    root = ET.fromstring(xml_text)
    out: list[CaseResult] = []
    for node in root.iter("testcase"):
        classname = node.get("classname") or ""
        name = node.get("name") or ""
        case_id = f"{classname}::{name}" if classname else name
        problem = node.find("failure") if node.find("failure") is not None else node.find("error")
        flake = node.find("flakyFailure") if node.find("flakyFailure") is not None else node.find("flakyError")
        source = problem if problem is not None else flake
        message = ""
        if source is not None:
            message = _first_line(source.get("message") or "") or _first_line(source.text or "") or ("error" if problem is not None else "")
        outcome = "failed" if problem is not None else "flaky" if flake is not None else "skipped" if node.find("skipped") is not None else "passed"
        attachments: list[str] = []
        for tag in ("system-out", "system-err"):
            for stream in node.findall(tag):
                attachments.extend(ATTACHMENT.findall(stream.text or ""))
        out.append(CaseResult(case_id, outcome, float(node.get("time") or 0), message,
                              fingerprint(message) if outcome in ("failed", "flaky") else "", attachments))
    return out


def read_junit(arg: str, ctx: ReadContext) -> list[CaseResult]:
    pattern = arg if Path(arg).is_absolute() else str(ctx.cwd / arg)
    cases: list[CaseResult] = []
    for path in sorted(glob.glob(pattern, recursive=True)):
        cases.extend(parse_junit(Path(path).read_text(encoding="utf-8", errors="replace")))
    return cases


# ------------------------------------------------------------------ TAP

_TAP = re.compile(r"^(\s*)(not ok|ok)\s+\d+\s*(?:-\s*)?(.*)$")


def parse_tap(text: str) -> list[CaseResult]:
    """TAP 13/14（node --test・prove・bats）。`# SKIP`・`# TODO` は飛ばし。YAML の `duration_ms`・`error`・`message` を読む。"""
    cases: list[CaseResult] = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = _TAP.match(line)
        if not match:
            continue
        _indent, status, rest = match.groups()
        name, _, directive = rest.partition(" # ")
        name = name.strip() or "(no name)"
        outcome = "passed" if status == "ok" else "failed"
        if re.match(r"(?i)(skip|todo)", directive.strip()):
            outcome = "skipped"
        duration, message = 0.0, ""
        if index + 1 < len(lines) and lines[index + 1].strip() == "---":
            for extra in lines[index + 2:index + 60]:
                stripped = extra.strip()
                if stripped == "...":
                    break
                if stripped.startswith("duration_ms:"):
                    try:
                        duration = float(stripped.split(":", 1)[1]) / 1000
                    except ValueError:
                        pass
                elif not message and stripped.split(":", 1)[0] in ("error", "message"):
                    message = stripped.split(":", 1)[1].strip().strip("'\"")[:300]
        if outcome == "failed" and not message:
            message = "not ok"
        cases.append(CaseResult(name, outcome, duration, message, fingerprint(message) if outcome == "failed" else ""))
    return cases


def read_tap(arg: str, ctx: ReadContext) -> list[CaseResult]:
    if not arg:
        return parse_tap(ctx.output_path.read_text(encoding="utf-8", errors="replace")) if ctx.output_path.exists() else []
    pattern = arg if Path(arg).is_absolute() else str(ctx.cwd / arg)
    cases: list[CaseResult] = []
    for path in sorted(glob.glob(pattern, recursive=True)):
        cases.extend(parse_tap(Path(path).read_text(encoding="utf-8", errors="replace")))
    return cases


# ------------------------------------------------------------------ 終了コード

def read_exit_code(_arg: str, ctx: ReadContext) -> list[CaseResult]:
    """コマンド 1 つを 1 件として扱う（結果の形式を持たない試験・シェルのスクリプト）。"""
    ok = ctx.exit_code == 0
    message = ""
    if not ok and ctx.output_path.exists():
        lines = [line for line in ctx.output_path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
        message = (lines[-1][:300] if lines else "") or f"exit {ctx.exit_code}"
    return [CaseResult(ctx.suite, "passed" if ok else "failed", ctx.duration, message, "" if ok else fingerprint(message))]


READERS: dict[str, Callable[[str, ReadContext], list[CaseResult]]] = {"junit": read_junit, "tap": read_tap, "exit-code": read_exit_code}


def register_reader(name: str, fn: Callable[[str, ReadContext], list[CaseResult]]) -> None:
    READERS[name] = fn


def read_results(spec: str, ctx: ReadContext) -> list[CaseResult]:
    name, _, arg = spec.partition(":")
    reader = READERS.get(name)
    if reader is None:
        raise ValueError(f"結果の読み手 {name!r} はありません（{', '.join(sorted(READERS))}）")
    return reader(arg, ctx)
