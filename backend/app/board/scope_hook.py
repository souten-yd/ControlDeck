#!/usr/bin/env python3
"""担当範囲の外の編集を止める／警告する hook（標準ライブラリだけ。箱の中の Claude Code の PreToolUse から呼ばれる）。

- 使い方: `python3 scope_hook.py <scope_dir>`（stdin に PreToolUse の JSON）。`scope_dir` は ControlDeck が箱へ読み取りで見せるフォルダ。
- 担当範囲の引き方（`resolve`）: ①`active.json`（実行に結び付けた固定の範囲）②作業場の git のブランチ `task/<uid24>-<token>` に対応する `<uid24>.json`（担い手が自分で board_claim したとき）。
  どちらも無ければ何もしない（掲示板の仕事でない実行を邪魔しない）。範囲の `paths` が空なら制限なし。
- 動き（`config.json` の mode）: `block` は deny（理由つき）、`warn` は通して警告を担い手の文脈へ入れる、`off` は何もしない。記録は実行の後に ControlDeck が git の差分で取る（箱の中からは書けない）。
- 見る道具: Edit・Write・MultiEdit・NotebookEdit（file_path・notebook_path）と apply_patch の本文（`*** Update File:` など）。シェルの書き込みは読めないので対象外（実行後の差分の監査が拾う）。
- 作業場の外のパスは見ない（箱の隔離の仕事）。判定の関数は ControlDeck 側（board/scope_guard）の試験と共有する。
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import sys

PATCH_FILE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File:\s*(.+?)\s*$|^\*\*\* Move to:\s*(.+?)\s*$", re.M)
BRANCH = re.compile(r"^task/([A-Za-z0-9._:-]{1,24})-\d+$")


def edited_paths(payload: dict) -> list[str]:
    inp = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    out = [str(inp[k]) for k in ("file_path", "notebook_path", "path") if isinstance(inp.get(k), str) and inp.get(k)]
    for key in ("command", "patch", "input"):
        text = inp.get(key)
        if isinstance(text, str) and "*** " in text:
            out += [a or b for a, b in PATCH_FILE.findall(text)]
    return out


def relative(path: str, cwd: str) -> str | None:
    """作業場からの相対パス。作業場の外は None。"""
    root = os.path.realpath(cwd or ".")
    full = os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path))
    if full != root and not full.startswith(root + os.sep):
        return None
    return os.path.relpath(full, root).replace(os.sep, "/")


def in_scope(paths: list[str], rel: str) -> bool:
    """担当の宣言（ファイル・ディレクトリ・* を含む形）に入るか。paths が空なら制限なし。"""
    if not paths:
        return True
    for raw in paths:
        p = re.sub(r"^(\./)+", "", str(raw).strip()).rstrip("/")
        if not p:
            continue
        if any(c in p for c in "*?["):
            if fnmatch.fnmatch(rel, p):
                return True
        elif rel == p or rel.startswith(p + "/"):
            return True
    return False


def _branch(cwd: str) -> str:
    try:
        out = subprocess.run(["git", "-C", cwd, "symbolic-ref", "--short", "-q", "HEAD"], capture_output=True, text=True, timeout=3, check=False)
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _load(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def resolve(scope_dir: str, cwd: str) -> dict | None:
    active = _load(os.path.join(scope_dir, "active.json"))
    if active is not None:
        return active
    m = BRANCH.match(_branch(cwd))
    return _load(os.path.join(scope_dir, m.group(1) + ".json")) if m else None


def decide(scope_dir: str, payload: dict) -> tuple[str, str]:
    """("allow"|"warn"|"deny", 理由)。"""
    mode = str((_load(os.path.join(scope_dir, "config.json")) or {}).get("mode") or "warn")
    if mode == "off":
        return "allow", ""
    cwd = str(payload.get("cwd") or os.getcwd())
    scope = resolve(scope_dir, cwd)
    if scope is None:
        return "allow", ""
    paths = [str(p) for p in scope.get("paths") or []]
    outside = []
    for raw in edited_paths(payload):
        rel = relative(raw, cwd)
        if rel is not None and not in_scope(paths, rel):
            outside.append(rel)
    if not outside:
        return "allow", ""
    why = f"この仕事の担当範囲（{', '.join(paths[:6])}）の外です: {', '.join(outside[:4])}。範囲を広げるなら board_post で理由を書き、配り手に頼んでください"
    return ("deny" if mode == "block" else "warn"), why


def main(argv: list[str], stdin_text: str) -> tuple[int, str]:
    try:
        payload = json.loads(stdin_text or "{}")
        verdict, why = decide(argv[1], payload if isinstance(payload, dict) else {})
    except Exception:  # noqa: BLE001 - hook の不具合で作業を止めない
        return 0, ""
    if verdict == "allow":
        return 0, ""
    event = {"hookEventName": "PreToolUse"}
    if verdict == "deny":
        event.update(permissionDecision="deny", permissionDecisionReason=why)
    else:
        event.update(additionalContext="警告: " + why)
    return 0, json.dumps({"hookSpecificOutput": event}, ensure_ascii=False)


if __name__ == "__main__":
    code, text = main(sys.argv, sys.stdin.read())
    if text:
        print(text)
    sys.exit(code)
