"""Noesis の道具（noesis_search・noesis_read・noesis_changes）の物差し「道具の届き」。LLM は使わない（決まった手順で道具を呼ぶだけ）。

測るもの（問いごと・全体）: 正解の根拠に道具の結果が **届いたか**・道具の呼び出し回数・返した文字数。LLM の判定（正答・引用）はこの段ではしない（後の段）。
問い 30 件は `tests/data/noesis_tools_eval.json`（公開の記事・物だけ。守る資料は入れない）。evidence のどれか 1 つが結果の文に出れば「届いた」
（title=題の一部・thing=物の名前・url=URL の一部・text=結果の文の一部。照合は NFKC・大小無視）。

手順（新）: noesis_search(問い) → 先頭 2 行の ref を noesis_read(concise) → 問いに thing があれば noesis_changes(thing, metric)。
手順（旧）: 旧 `news_knowledge`（物のカード＋根拠の記事の題 8 件・1 回）。旧は消したので、基準は旧コードで本物のハブへ流した値を `tests/data/noesis_tools_baseline.json` に固定してある
（`--legacy <旧 hub_expand.py>` で作り直せる）。

段 2（2026-12-02）: 食い違い・変化の問い 10 件（`tests/data/noesis_tools_eval_s2.json`・category=conflict 5・watch 5）を足した。conflict は「両方の値が結果に出る」（require_all）で届き、
watch は 1 つ出れば届き。**前**＝段 1 の道具（changes は変化だけ・view=changes）・**後**＝段 2（view=all。食い違いも返す）。`--s2` で 10 件だけ流す。
問いは本物のハブの写し（読むだけ）から作る。`--live-url <URL> --token-file <path>` は、Noesis の評価用の写し（別ポート・本番ではない）を直に読む（本番の DB・常駐には触れない）。

使い方: `python -m app.knowledge.noesis_tools_eval --fake`（偽物のハブ。試験・手順の確認）／ `--live`（本物のハブ・読むだけ）／ `--legacy <path> --live`（基準を作る）。
偽物のハブ（FakeNoesis）は、問いの evidence から作った小さな Noesis（API の形は本物と同じ）。本物との結合は別に確かめる。
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path
from types import SimpleNamespace

from app.knowledge import noesis_tools

DATA = Path(__file__).resolve().parents[2] / "tests" / "data"
QUESTIONS_PATH = DATA / "noesis_tools_eval.json"
S2_PATH = DATA / "noesis_tools_eval_s2.json"
BASELINE_PATH = DATA / "noesis_tools_baseline.json"
READ_TOP = 2


def load_questions(path: Path = QUESTIONS_PATH) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["questions"]


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text or "")).casefold()


def judge(question: dict, texts: list[str]) -> list[str]:
    """届いた evidence（"type:value" の一覧）。空なら届かなかった。"""
    blob = _norm("\n".join(texts))
    return [f"{e['type']}:{e['value']}" for e in question["evidence"] if _norm(e["value"]) in blob]


def reached(question: dict, hit: list[str]) -> bool:
    """届いたか。require_all の問い（食い違い: 両方の値が出ること）は全部、それ以外は 1 つでも。"""
    return len(hit) == len(question["evidence"]) if question.get("require_all") else bool(hit)


def _visible(result: dict) -> str:
    """判定に使う文（道具が呼び出し元の問いの語をそのまま返す欄 thing・name・ref は除く）。"""
    return "\n".join(str(result.get(k) or "") for k in ("text", "numbers", "conflicts", "title", "url", "error"))


def run_new(question: dict, call, view: str = "all") -> dict:
    """新しい手順。call(tool, arguments) -> dict。view=changes は段 1 の道具（変化だけ）、all は段 2（食い違いも）。"""
    results: list[tuple[str, dict]] = []

    def go(tool: str, args: dict) -> dict:
        out = call(tool, args)
        results.append((tool, out))
        return out

    found = go(noesis_tools.SEARCH_TOOL, {"query": question["question"]})
    refs = [m.group(1) for line in str(found.get("text", "")).splitlines() if (m := re.match(r"^([dtea]\d+) ", line))][:READ_TOP]
    for ref in refs:
        go(noesis_tools.READ_TOOL, {"ref": ref, "detail": "concise"})
    if question.get("thing"):
        args = {"thing": question["thing"], **({"metric": question["metric"]} if question.get("metric") else {}), **({"since": question["since"]} if question.get("since") else {}),
                **({"view": view} if view != "all" else {})}
        go(noesis_tools.CHANGES_TOOL, args)
    return _summarize(question, results)


def _summarize(question: dict, results: list[tuple[str, dict]]) -> dict:
    texts = [_visible(r) for _, r in results]
    hit = judge(question, texts)
    return {"id": question["id"], "category": question["category"], "reached": reached(question, hit), "hit": hit, "calls": len(results),
            "chars": sum(len(json.dumps(r, ensure_ascii=False)) for _, r in results), "errors": sum(1 for _, r in results if r.get("is_error"))}


def run_legacy(question: dict, news_cards) -> dict:
    out = news_cards(question["question"])
    text = out.get("text", "") + "\n" + "\n".join(f"{s['title']} {s['source']} {s['published_at']}" for s in out.get("sources", []))
    hit = judge(question, [text])
    return {"id": question["id"], "category": question["category"], "reached": bool(hit), "hit": hit, "calls": 1, "chars": len(json.dumps(out, ensure_ascii=False)), "errors": 0}


def aggregate(rows: list[dict]) -> dict:
    def part(sel: list[dict]) -> dict:
        n = max(1, len(sel))
        return {"n": len(sel), "reached": sum(1 for r in sel if r["reached"]), "reach_rate": round(sum(1 for r in sel if r["reached"]) / n, 3),
                "calls_avg": round(sum(r["calls"] for r in sel) / n, 2), "chars_avg": round(sum(r["chars"] for r in sel) / n), "errors": sum(r["errors"] for r in sel)}

    cats = sorted({r["category"] for r in rows})
    return {"all": part(rows), "by_category": {c: part([r for r in rows if r["category"] == c]) for c in cats}}


def evaluate_new(call, questions: list[dict] | None = None, view: str = "all") -> dict:
    rows = [run_new(q, call, view) for q in (questions or load_questions())]
    return {"rows": rows, **aggregate(rows)}


def evaluate_legacy(news_cards, questions: list[dict] | None = None) -> dict:
    rows = [run_legacy(q, news_cards) for q in (questions or load_questions())]
    return {"rows": rows, **aggregate(rows)}


def hub_call(tool: str, arguments: dict) -> dict:
    return noesis_tools.run(tool, arguments)


def baseline() -> dict | None:
    try:
        return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ---- 偽物のハブ（API の形は本物と同じ。evidence から作る） ----

class FakeNoesis:
    """hub_link.call の差し替え。問いの evidence の title を記事・出来事に、thing を物に、text を /watch/changes の文にする。語の重なりで探す。"""

    def __init__(self, questions: list[dict] | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.docs: dict[int, dict] = {}
        self.things: dict[int, dict] = {}
        self.events: dict[int, dict] = {}
        self.changes_text: dict[int, str] = {}
        self.conflicts: dict[int, dict] = {}
        for qi, q in enumerate(questions or load_questions(), start=1):
            for ei, e in enumerate(q["evidence"]):
                key = qi * 10 + ei
                if e["type"] == "title":
                    self.docs[key] = {"id": key, "title": e["value"] + " 〜" + q["question"], "source": "偽の出どころ", "published_at": "2026-11-25T00:00:00Z", "url": f"https://example.test/{key}"}
                    self.events[key] = {"id": key, "title": e["value"] + " 〜" + q["question"], "n_articles": 3, "n_sources": 2, "first_at": "2026-11-24T00:00:00Z", "last_at": "2026-11-26T00:00:00Z"}
                elif e["type"] == "url":
                    self.docs[key] = {"id": key, "title": "記事 " + q["question"], "source": "偽の出どころ", "published_at": "2026-11-25T00:00:00Z", "url": "https://" + e["value"]}
                elif e["type"] == "thing":
                    self.things[key] = {"id": key, "name": e["value"], "type": "tech", "article_count": 5}
            if q.get("thing"):
                tid = qi * 10 + 9
                self.things[tid] = {"id": tid, "name": q["thing"], "type": "software", "article_count": 40}
                extra = " ".join(e["value"] for e in q["evidence"] if e["type"] == "text")
                self.changes_text[tid] = f"# {q['thing']} (#{tid}): 2026-11-24 以降の変化\n## 新しい主張\n- {extra}"
                if q.get("conflict"):      # 食い違い（値が違う 2 つの記事）。変化の文には出さず、/watch/conflicts だけが返す
                    c = q["conflict"]
                    self.changes_text[tid] = f"# {q['thing']} (#{tid}): 2026-11-24 以降の変化"
                    self.conflicts[tid] = {"thing": {"id": tid, "name": q["thing"]}, "n_groups": 1, "groups": [{"kind": "price", "metric": c["metric"], "last_at": "2026-11-26", "entries": [
                        {"value": v, "at": "2026-11-26", "title": f"出どころ {i} の報道"} for i, v in enumerate(c["values"])]}]}

    @staticmethod
    def _terms(text: str) -> set[str]:
        norm = _norm(text)
        words = set(re.findall(r"[a-z0-9.+#]{2,}", norm))
        for run in re.findall(r"[ぁ-んァ-ヴー一-龥]+", norm):
            words |= {run[i:i + 2] for i in range(len(run) - 1)}
        return words

    def _match(self, rows: dict[int, dict], key: str, q: str, limit: int) -> list[tuple[float, dict]]:
        want = self._terms(q)
        scored = [(len(want & self._terms(r[key])) / max(1, len(want)), r) for r in rows.values()]
        return sorted([s for s in scored if s[0] > 0], key=lambda s: (-s[0], s[1]["id"]))[:limit]

    def __call__(self, method: str, path: str, **kw):
        self.calls.append((method, path))
        if path == "/retrieve/seeds":
            body = kw["json_body"]
            assert body["confidential"] is False
            items = []
            for score, d in self._match(self.docs, "title", body["q"], body["limit"]):
                items.append({"kind": "document", "id": d["id"], "article_id": d["id"] + 100000, "title": d["title"], "url": d["url"], "source": d["source"], "published_at": d["published_at"],
                              "sensitivity": "public", "score": score, "position": {"snippet": d["title"][:40]}})
            for score, t in self._match(self.things, "name", body["q"], body["limit"]):
                items.append({"kind": "entity", "id": t["id"], "name": t["name"], "type": t["type"], "article_count": t["article_count"], "last_seen": "2026-11-30T00:00:00Z", "sensitivity": "public",
                              "score": score, "match": {"via": "name_exact", "terms": [t["name"]]}})
            for score, e in self._match(self.events, "title", body["q"], body["limit"]):
                items.append({"kind": "event", **e, "published_at": e["first_at"], "sensitivity": "public", "has_primary": False, "score": score})
            want = set(body["kinds"])
            return {"items": [i for i in items if i["kind"] in want], "truncated": False}
        if path.startswith("/items/"):
            d = self.docs.get(int(path.rsplit("/", 1)[1]) - 100000)      # 記事 id で読む（偽物は文書 id + 100000）
            if d is None:
                raise noesis_tools.hub_link.HubError("そのアイテムは見つかりません", 404)
            return {"id": d["id"], "ref": f"d{d['id']}", "url": d["url"], "title": d["title"], "title_ja": None, "source": d["source"], "kind": "news", "published_at": d["published_at"],
                    "summary": "偽の要約", "summary_ja": "", "gist": "", "body": None, "body_chars": 0, "truncated": False, "lang": "en", "topics": [], "entities": [], "events": [], "claims": [],
                    "dup_of": None, "sensitivity": "public"}
        if path == "/things/context":
            ids = kw["json_body"]["ids"]
            return {"items": [{**self.things[i], "status": "stable", "definition": "偽の概要", "relations": {}, "facts": []} for i in ids if i in self.things]}
        if path.startswith("/events/"):
            e = self.events.get(int(path.rsplit("/", 1)[1]))
            if e is None:
                raise noesis_tools.hub_link.HubError("そのイベントは見つかりません", 404)
            return {**e, "summary": "", "entities": [], "articles": [], "origins": []}
        if path == "/knowledge/search":
            return {"hits": []}
        if path == "/watch/changes":
            assert kw["params"]["thing"], "見張りの一覧を引いてはいけない"
            return SimpleNamespace(text=self.changes_text.get(int(kw["params"]["thing"]), "変化なし"))
        if path == "/watch/conflicts":
            assert kw["params"]["thing"], "見張りの一覧を引いてはいけない"
            item = self.conflicts.get(int(kw["params"]["thing"]))
            return {"items": [item] if item else []}
        if path == "/metrics/compare":
            return SimpleNamespace(text="# 偽\n- stars / 条件の記載なし: 136783count")
        raise AssertionError(path)


def _format(result: dict, title: str) -> str:
    a = result["all"]
    lines = [f"## {title}", "", "| 区分 | 問い | 届いた | 届き率 | 呼び出し（平均） | 文字（平均） | 誤り |", "|---|---|---|---|---|---|---|",
             f"| 全体 | {a['n']} | {a['reached']} | {a['reach_rate']:.0%} | {a['calls_avg']} | {a['chars_avg']} | {a['errors']} |"]
    for cat, v in result["by_category"].items():
        lines.append(f"| {cat} | {v['n']} | {v['reached']} | {v['reach_rate']:.0%} | {v['calls_avg']} | {v['chars_avg']} | {v['errors']} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fake", action="store_true", help="偽物のハブで手順を流す")
    mode.add_argument("--live", action="store_true", help="本物のハブ（保存したつなぎ・読むだけ）")
    ap.add_argument("--live-url", help="--live で、保存したつなぎでなく、この URL の Noesis（評価用の写し・本番ではない）を直に読む")
    ap.add_argument("--token-file", help="--live-url の読み取りトークンを書いたファイル")
    ap.add_argument("--s2", action="store_true", help="段 2 の問い 10 件（食い違い・変化）だけ流す")
    ap.add_argument("--view", choices=("all", "changes"), default="all", help="changes=段 1 の道具（変化だけ）・all=段 2（食い違いも）")
    ap.add_argument("--legacy", help="旧 hub_expand.py のパス（news_cards を含む版）。指定すると旧の手順で測る")
    ap.add_argument("--out", help="結果の JSON の保存先")
    args = ap.parse_args(argv)
    questions = load_questions(S2_PATH) if args.s2 else None
    if args.fake:
        from app.news import hub_link

        hub_link.call = FakeNoesis(questions)      # type: ignore[assignment]
        hub_link.ready = lambda state=None: True      # type: ignore[assignment]
    if args.live_url:
        from functools import partial

        from app.news import hub_link, hub_route

        token = Path(args.token_file).read_text(encoding="utf-8").strip()
        call = partial(hub_link.call, url=args.live_url.rstrip("/"), token=token)
        hub_route.read = lambda method, path, source=None, **kw: call(method, path, **kw)      # type: ignore[assignment]
        hub_route.read_other_groups = lambda *a, **k: []      # type: ignore[assignment]
        hub_link.ready = lambda state=None: True      # type: ignore[assignment]
    if args.legacy:
        import importlib.util

        spec = importlib.util.spec_from_file_location("legacy_hub_expand", args.legacy)
        mod = importlib.util.module_from_spec(spec)      # type: ignore[arg-type]
        spec.loader.exec_module(mod)      # type: ignore[union-attr]
        result, title = evaluate_legacy(mod.news_cards), "旧 news_knowledge"
    else:
        result, title = evaluate_new(hub_call, questions, args.view), "noesis 3 本（" + ("段 2: 変化と食い違い" if args.view == "all" else "段 1: 変化だけ") + "）"
    print(_format(result, title))
    if args.out:
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
