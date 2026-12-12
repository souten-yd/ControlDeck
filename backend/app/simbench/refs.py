"""参照の実装の索引（refs.yaml の表）→ Noesis の文書（分野 software・種類 code_ref・ident ``simref:<owner>/<repo>:<path>``）。

repo の全ファイルは送らず、表で選んだ箇所（ファイル、または行の範囲）だけを送る。区分（copyable／read_only）・ライセンス・コミットは写しの MANIFEST.csv が正。
read_only（GPL など）は本文の先頭に「読んで学ぶだけ。アプリへ写さない」の注記を入れ、meta にも ``copy_class``・``read_only`` を持つ（開発の道具が見分ける）。
写しの中のコードは**読むだけ**で、実行しない。
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

import yaml

from app.simbench.noesis_push import Doc, PushError, chunk_lines, concept_names, concept_pairs, public_policy

REFS_YAML = Path(__file__).parent / "refs.yaml"
SIM_REFS_ROOT = Path("/data2tb/archives/sim-refs")
SHARD = "software"
KIND = "code_ref"
MAX_CHARS = 40000
READ_ONLY_NOTE = "読んで学ぶだけ。アプリへ写さない（GPL の義務が生じる）"
COPY_CLASSES = ("copyable", "read_only")
DOMAIN_JA = {"fluid": "流体", "em": "電磁気", "motor": "モータ制御"}
BASIS = "OSS の公開コードの索引（抜粋）。ライセンスの区分（copy_class）は meta に持つ。判定シートの種類 public_source（公開・AI 利用可）"


def load_table(path: Path | None = None) -> dict:
    data = yaml.safe_load((path or REFS_YAML).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("repos"), dict):
        raise PushError("refs.yaml の形が正しくありません（repos が要ります）")
    return data


def load_manifest(root: Path | None = None) -> dict[str, dict]:
    path = (root or SIM_REFS_ROOT) / "MANIFEST.csv"
    with path.open(encoding="utf-8", newline="") as f:
        return {r["repo"]: r for r in csv.DictReader(f)}


def spdx_list(license_text: str) -> list[str]:
    """MANIFEST のライセンス欄（「CC-BY-3.0(教材)+BSD-3-Clause(コード)」「GPL-2.0/LGPL-2.1」など）から識別子を取り出す。"""
    cleaned = re.sub(r"\([^)]*\)", "", license_text)
    return [p.strip() for p in re.split(r"[+/]", cleaned) if p.strip()]


def items(table: dict) -> list[tuple[str, dict, dict]]:
    """(repo, repo の項目, 箇所) の並び（表の順）。"""
    return [(repo, spec, it) for repo, spec in table["repos"].items() for it in spec["items"]]


def ident_of(repo: str, item: dict) -> str:
    path = str(item["path"])
    rng = item.get("lines")
    return f"simref:{repo}:{path}" + (f"#L{rng[0]}-{rng[1]}" if rng else "")


def notebook_text(raw: str) -> str:
    """ノートブックの文章とコードのセルだけを読める形にする（出力・画像は捨てる）。"""
    nb = json.loads(raw)
    out = []
    for cell in nb.get("cells", []):
        src = cell.get("source", "")
        src = "".join(src) if isinstance(src, list) else str(src)
        if not src.strip():
            continue
        out.append(f"[{'説明' if cell.get('cell_type') == 'markdown' else 'コード'}]\n{src.rstrip()}")
    return "\n\n".join(out)


def read_excerpt(file: Path, lines: list[int] | None, max_chars: int) -> tuple[str, int, int, bool]:
    """(本文, 始まりの行, 終わりの行, 切り詰めたか)。ノートブックは変換後の行で数える。読むだけ。"""
    raw = file.read_text(encoding="utf-8", errors="replace").replace("\x00", "")
    text = notebook_text(raw) if file.suffix == ".ipynb" else raw
    rows = text.split("\n")
    a, b = (lines[0], lines[1]) if lines else (1, len(rows))
    if a < 1 or b < a or b > len(rows):
        raise PushError(f"行の範囲が写しの長さと合いません: {file.name} {a}-{b}（全 {len(rows)} 行）")
    body = "\n".join(rows[a - 1:b])
    if len(body) > max_chars:
        body = body[:max_chars]
        b = a + body.count("\n")
        return body, a, b, True
    return body, a, b, False


def document(repo: str, spec: dict, item: dict, manifest: dict[str, dict], root: Path | None = None) -> Doc:
    root = root or SIM_REFS_ROOT
    m = manifest.get(repo)
    if m is None:
        raise PushError(f"MANIFEST.csv に {repo} がありません")
    if m["copy_class"] not in COPY_CLASSES:
        raise PushError(f"{repo} の区分が不明です: {m['copy_class']}")
    read_only = m["copy_class"] == "read_only"
    path = str(item["path"])
    file = root / spec["dir"] / path
    if not file.is_file():
        raise PushError(f"写しにありません: {file}")
    excerpt, a, b, truncated = read_excerpt(file, item.get("lines"), int(item.get("max_chars") or MAX_CHARS))
    repo_c, item_c = spec.get("concepts", {}), item.get("concepts", {})
    pairs = concept_pairs((repo_c.get("ja", []), repo_c.get("en", [])), (item_c.get("ja", []), item_c.get("en", [])))      # ja[i] と en[i] が同じ概念（長さが違えば PushError）
    concepts_ja, concepts_en = [p[0] for p in pairs], [p[1] for p in pairs]
    commit, spdx = m["commit"], spdx_list(m["license"])
    where = f"{path}（行 {a}–{b}）" if item.get("lines") or truncated else path
    head = [f"参照の実装: {item['title']}", f"repo: {repo}（コミット {commit[:12]}）／ ファイル: {where}",
            f"ライセンス: {m['license']}（SPDX: {', '.join(spdx)}）／ 区分: {m['copy_class']}"]
    if read_only:
        head.insert(0, f"【{READ_ONLY_NOTE}】")
    head += [f"分野: {DOMAIN_JA[spec['domain']]}", f"選んだ理由: {item['why']}",
             f"概念の札（日）: {'、'.join(concept_names(concepts_ja))}", f"概念の札（英）: {', '.join(concept_names(concepts_en))}"]
    if read_only:
        head.append("使い方: 考え方・構造・式の対応を読んで学ぶ。コードや構造をそのままアプリへ写さない。写してよい実装は同じ概念の copyable の索引から選ぶ。")
    tail = "（ここまでが選んだ箇所。以降は切り詰め。全体は repo の同じパスを見る）" if truncated else ""
    header = "\n".join(head)
    body = header + "\n\n--- 原文（抜粋） ---\n" + excerpt + ("\n" + tail if tail else "")
    chunks = [{"text": header, "locator": {"kind": "header", "path": path}}]
    chunks += [{"text": t, "locator": {"kind": "code", "path": path, "line_start": s, "line_end": e}} for t, s, e in chunk_lines(excerpt, first_line=a)]
    url = f"https://github.com/{repo}/blob/{commit}/{path}" + (f"#L{a}-L{b}" if item.get("lines") else "")
    abstract = ("【" + READ_ONLY_NOTE + "】" if read_only else "") + f"{repo} の {path}。{item['why']}（{m['license']}）"
    meta: dict[str, Any] = {
        "repo": repo, "commit": commit, "path": path, "lines": [a, b], "truncated": truncated, "license": m["license"], "license_spdx": spdx,
        "copy_class": m["copy_class"], "read_only": read_only, "domain": spec["domain"], "why": item["why"], "archive_date": m["date"],
        "concepts": {"ja": concept_names(concepts_ja), "en": concept_names(concepts_en)},
    }
    payload = {"shard": SHARD, "ident": ident_of(repo, item), "kind": KIND, "title": f"{item['title']}（{repo}）"[:400], "url": url[:1000], "source": f"{repo}@{commit[:10]}",
               "published_at": m["date"], "version": commit, "abstract": abstract[:6000], "meta": meta, "body": body, "chunks": chunks,
               "policy": public_policy(BASIS, {"copy_class": m["copy_class"], "license": m["license"], "target_shard": SHARD})}
    return Doc(payload, pairs)


def documents(repo: str | None = None, *, table: dict | None = None, root: Path | None = None) -> list[Doc]:
    table = table or load_table()
    manifest = load_manifest(root)
    return [document(r, spec, it, manifest, root) for r, spec, it in items(table) if not repo or r == repo]
