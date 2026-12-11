"""P2 の分割（計画 §11.1・§11.4）: layouttext の座標の読み順でチャンクを作り、現代語の層を一対一に持つ。

- 入力は docextract.from_layouttext が返すレイアウト（読み順は reading_order が座標から決める。NDL の ORDER は信用しない）。
- チャンクの text は **L0（原文）のまま**（OCR の誤り・〓 もそのまま）。現代語の層は modern（atlas_modern の規則・edits で原文へ戻せる）。
- チャンクはコマをまたがない。見出しは新しいチャンクの先頭になる。locator = {pid, koma, lines[[x,y,w,h]], heading, heading_level, page[w,h]}。
- 章（chapters）は P3 の単位。見出し（レベル 2 以下）で区切り、長い章は CHAPTER_MAX 字ごとに分ける。
"""
from __future__ import annotations

from app.knowledge import atlas_modern

SPLIT_VER = 2            # 分け方を変えたら上げる（2: NDL の段組を段ごとに読む）
CHUNK_CHARS = 700
CHUNKS_MAX = 5000        # Noesis の入口の上限
LINES_PER_LOCATOR = 400
CHAPTER_MAX = 12000


def _box(b: list[float]) -> list[int]:
    return [int(b[0]), int(b[1]), int(round(b[2] - b[0])), int(round(b[3] - b[1]))]


def chunks_from_layout(layout: dict, *, pid: str = "", max_chars: int = CHUNK_CHARS) -> list[dict]:
    """[{text, modern, edits, locator}]。text が原文・modern が現代語の層。"""
    out: list[dict] = []
    heading, level = "", 0
    for page in layout.get("pages", []):
        koma = int(page.get("koma", page.get("n", 0)))
        buf: list[tuple[str, list[float]]] = []
        size = 0
        head_level = 0          # このチャンクの先頭が見出しのとき、その（一番上の）見出しのレベル。0 は見出しで始まらない
        only_heads = True       # いまの buf が見出しだけ（続く見出し・本文と同じチャンクにまとめる）

        def flush() -> None:
            nonlocal buf, size, head_level, only_heads
            if not buf:
                return
            text = "\n".join(t for t, _ in buf)
            m = atlas_modern.modernize(text)
            loc = {"pid": pid, "koma": koma, "lines": [_box(b) for _, b in buf[:LINES_PER_LOCATOR]], "heading": heading, "heading_level": head_level,
                   "page": [int(page.get("w") or 0), int(page.get("h") or 0)]}
            out.append({"text": text, "modern": m["text"], "edits": m["edits"], "locator": loc})
            buf, size, head_level, only_heads = [], 0, 0, True

        for block in page.get("blocks", []):
            if block.get("t") not in ("text", "heading"):
                continue
            lines = [(ln["text"], ln["bbox"]) for ln in block.get("lines", []) if str(ln.get("text") or "").strip()]
            if not lines:
                continue
            if block["t"] == "heading":
                if not only_heads:
                    flush()
                heading, level = " ".join(str(block.get("text") or "").split()), int(block.get("level") or 2)
                if not buf or only_heads:
                    head_level = min(head_level or level, level)
            for t, b in lines:
                if buf and size + len(t) + 1 > max_chars:
                    flush()
                buf.append((t, b))
                size += len(t) + 1
                if block["t"] != "heading":
                    only_heads = False
            if size >= max_chars * 0.6 and block["t"] == "text":
                flush()
        flush()
        if len(out) >= CHUNKS_MAX:
            return out[:CHUNKS_MAX]
    return out


def chunks_from_text(text: str, *, max_chars: int = CHUNK_CHARS, ref: str = "") -> list[dict]:
    """レイアウトの無い本（手元の PDF・EPUB の本文）。段落（空行）を max_chars までまとめる。座標は無い。"""
    out: list[dict] = []
    buf: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal buf, size
        if buf:
            t = "\n".join(buf)
            m = atlas_modern.modernize(t)
            out.append({"text": t, "modern": m["text"], "edits": m["edits"], "locator": {"ref": ref, "ord": len(out)}})
            buf, size = [], 0

    for para in (p.strip() for p in text.replace("\r\n", "\n").split("\n\n")):
        if not para:
            continue
        while len(para) > max_chars * 2:      # 改行のない長い段落は文字数で切る
            if buf:
                flush()
            buf.append(para[:max_chars])
            flush()
            para = para[max_chars:]
        if buf and size + len(para) + 1 > max_chars:
            flush()
        buf.append(para)
        size += len(para) + 1
        if len(out) >= CHUNKS_MAX:
            return out[:CHUNKS_MAX]
    flush()
    return out[:CHUNKS_MAX]


def chapters(chunks: list[dict], *, max_chars: int = CHAPTER_MAX) -> list[dict]:
    """P3 の単位。[{title, start, end（チャンクの範囲。end は含まない）, chars}]。見出しレベル 2 以下で区切り、長い章は max_chars ごとに分ける。"""
    out: list[dict] = []
    cur: dict | None = None
    for i, c in enumerate(chunks):
        loc = c.get("locator") or {}
        new_chapter = bool(loc.get("heading_level")) and 0 < int(loc["heading_level"]) <= 2
        too_big = cur is not None and cur["chars"] + len(c["text"]) > max_chars
        if cur is None or new_chapter or too_big:
            if cur is not None:
                out.append(cur)
            cur = {"title": str(loc.get("heading") or "") or (cur["title"] if cur else ""), "start": i, "end": i, "chars": 0}
        cur["end"] = i + 1
        cur["chars"] += len(c["text"])
    if cur is not None:
        out.append(cur)
    return out
