"""機器へ出す「知識の地図」（Noesis の知識グラフの 1 つの物とその近く）を 466×466 の PNG に描く。

2026-12-05 利用者「ノイシスの知識の地図を時計で見られない？」。読む道は News の画面と同じ news/noesis_view（hub_route.read。読むだけ・公開の区分だけ）。
新しい通信の道は作らない。描くのは venv の Pillow だけ・日本語は手元のシステムのフォント（Noto Sans CJK）。外から取得しない。

- 中心 = 引数の物（名前か id）。省くと「今日のニュースで目立つ物」（今週の流れのカードに付く物のうち出てくる回数が多いもの。無ければ地図の入り口の候補）。
- 近い隣は最大 MAX_NEIGHBORS（確かさ×根拠の数の順）。線の色は Noesis の REL_COLOR（frontend/src/api/kg.ts と同じ値）・点の色は物の種類。
- 丸い画面なので、すべて円の内側（半径 R）に収める。黒地。
- 機器は応答の隣の一覧（neighbors）で次の物へ移る（名前か id ではなく id で呼ぶ）。
"""
from __future__ import annotations

import io
import math
import threading
import time
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.news import noesis_view

SIZE = 466
SCALE = 2                        # 2 倍で描いて縮める（線と文字の縁をなめらかに）
R = 226                          # 円の内側（画面は 233）
MAX_NEIGHBORS = 12
CACHE_SECONDS = 120.0
CACHE_MAX = 16

# Noesis の frontend/src/api/kg.ts の REL_COLOR と同じ値。
REL_COLOR = {"uses": "#2563eb", "supports": "#0d9488", "replaces": "#d97706", "competes": "#dc2626", "part_of": "#7c3aed", "implements": "#0891b2", "cites": "#65a30d",
             "contradicts": "#be185d", "made_by": "#b45309", "develops": "#4d7c0f", "co_occurs": "#71717a", "other": "#a1a1aa"}
REL_LABEL = {"uses": "使う", "supports": "対応する", "replaces": "置き換える", "competes": "競う", "part_of": "一部", "implements": "実装する", "cites": "引用する",
             "contradicts": "矛盾する", "made_by": "作った組織", "develops": "開発する", "co_occurs": "一緒に出る", "other": "その他の関係"}
# 暗い地で読める点の色（News の画面の THING_COLOR_DARK と同じ値）。
THING_COLOR = {"model": "#7aa2f7", "software": "#4fd1c5", "org": "#e0a458", "person": "#f28fb8", "tech": "#b79cff", "product": "#5ec8e0", "game": "#a3d977",
               "policy": "#f08080", "place": "#9ca3af", "other": "#8b93a7"}

FONT_PATHS = ("/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
              "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJKjp-Regular.otf",
              "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf", "/usr/share/fonts/truetype/takao-gothic/TakaoPGothic.ttf")


class NoFont(Exception):
    pass


@lru_cache(maxsize=8)
def _font(px: int) -> ImageFont.FreeTypeFont:
    for path in FONT_PATHS:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, px, index=0)
            except OSError:
                continue
    raise NoFont("日本語のフォントが手元にありません")


_lock = threading.Lock()
_cache: dict[str, tuple[float, dict]] = {}


def _rgb(hex_color: str, k: float = 1.0) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(min(255, int(int(h[i:i + 2], 16) * k)) for i in (0, 2, 4))  # type: ignore[return-value]


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n - 1] + "…"


# ---- 中心の決め方 ----

def pick_default() -> dict:
    """今日のニュースで目立つ物: 今週の流れのカードに付く物の出現回数が最多（同数なら先に出たもの）。無ければ地図の入り口の候補の先頭。"""
    counts: dict[int, list] = {}
    try:
        for field in noesis_view.today().get("fields", []):
            for card in field.get("cards", []):
                for t in card.get("things", []):
                    row = counts.setdefault(t["id"], [0, t])
                    row[0] += 1
    except noesis_view.Unavailable:
        raise
    if counts:
        best = max(counts.values(), key=lambda r: r[0])
        return {"id": best[1]["id"], "name": best[1]["name"], "type": best[1]["type"]}
    seeds = noesis_view.graph_seeds(1)
    if not seeds:
        raise noesis_view.Unavailable("empty", "目立つ物がまだありません")
    return seeds[0]


def resolve(entity: str) -> dict:
    entity = (entity or "").strip()
    if not entity:
        return pick_default()
    if entity.isdigit():
        return {"id": int(entity), "name": "", "type": ""}
    found = noesis_view.find_thing(entity)
    if found is None:
        raise noesis_view.Unavailable("not_found", f"「{entity[:30]}」という物は見つかりません")
    return found


# ---- 周りの取り方 ----

def build(entity: str) -> dict:
    """{"center", "neighbors"[{id,name,type,rel,rel_label}], "edges"（描く辺）}。同じ物は 2 分覚える（PNG と一覧を別々に呼ばれても Noesis へは 1 回）。"""
    ref = resolve(entity)
    key = str(ref["id"])
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    data = noesis_view.graph_neighbors(ref["id"])
    center = data["center"]
    best: dict[int, dict] = {}
    for e in data["edges"]:
        if center["id"] not in (e["source"], e["target"]):
            continue
        other = e["target"] if e["source"] == center["id"] else e["source"]
        score = (e["confidence"] or 0.1) * (1 + min(e["evidence_count"], 20) / 5)
        if other not in best or score > best[other]["score"]:
            best[other] = {**e, "score": score, "other": other}
    nodes = {n["id"]: n for n in data["nodes"]}
    ranked = [b for b in sorted(best.values(), key=lambda b: -b["score"]) if b["other"] in nodes and b["other"] != center["id"]][:MAX_NEIGHBORS]
    neighbors = [{"id": b["other"], "name": nodes[b["other"]]["name"], "type": nodes[b["other"]]["type"], "rel": b["type"] if b["type"] in REL_COLOR else "other",
                  "rel_label": REL_LABEL.get(b["type"], REL_LABEL["other"]), "confidence": b["confidence"]} for b in ranked]
    shown = {n["id"] for n in neighbors}
    side = [e for e in data["edges"] if e["source"] in shown and e["target"] in shown][:10]      # 隣どうしのつながり（薄く）
    out = {"center": center, "neighbors": neighbors, "side_edges": side}
    with _lock:
        _cache[key] = (now, out)
        while len(_cache) > CACHE_MAX:
            _cache.pop(min(_cache, key=lambda k: _cache[k][0]))
    return out


def reset() -> None:
    with _lock:
        _cache.clear()


# ---- 描く ----

def _positions(n: int) -> list[tuple[float, float]]:
    """隣の置き場所。6 つまでは 1 周、多いときは内側・外側を交互にして文字が重ならないようにする。"""
    cx = cy = SIZE / 2
    out = []
    for i in range(n):
        ang = -math.pi / 2 + 2 * math.pi * i / max(n, 1)
        r = 128 if n <= 6 else (108 if i % 2 == 0 else 170)
        out.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return out


def render(data: dict) -> bytes:
    s = SCALE
    big = SIZE * s
    img = Image.new("RGB", (big, big), (0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = cy = big / 2
    # 丸い縁
    d.ellipse((cx - R * s, cy - R * s, cx + R * s, cy + R * s), outline=(30, 34, 44), width=2 * s)
    center, neighbors = data["center"], data["neighbors"]
    pos = _positions(len(neighbors))
    where = {center["id"]: (SIZE / 2, SIZE / 2)}
    for n, p in zip(neighbors, pos):
        where[n["id"]] = p

    def P(p: tuple[float, float]) -> tuple[float, float]:
        return p[0] * s, p[1] * s

    for e in data.get("side_edges", []):
        a, b = where.get(e["source"]), where.get(e["target"])
        if a and b:
            d.line((*P(a), *P(b)), fill=_rgb(REL_COLOR.get(e["type"], REL_COLOR["other"]), 0.35), width=1 * s)
    for n, p in zip(neighbors, pos):
        d.line((*P(where[center["id"]]), *P(p)), fill=_rgb(REL_COLOR[n["rel"]]), width=int(round((2 + 2 * min(1.0, n["confidence"])) * s)))

    # 点（中心は大きく）
    cc = THING_COLOR.get(center["type"], THING_COLOR["other"])
    d.ellipse((cx - 17 * s, cy - 17 * s, cx + 17 * s, cy + 17 * s), fill=_rgb(cc), outline=(255, 255, 255), width=2 * s)
    for n, p in zip(neighbors, pos):
        x, y = P(p)
        d.ellipse((x - 8 * s, y - 8 * s, x + 8 * s, y + 8 * s), fill=_rgb(THING_COLOR.get(n["type"], THING_COLOR["other"])), outline=(0, 0, 0), width=1 * s)

    # 文字（隣は点の外側へ。円の内側へ収め、先に置いた文字と重ならないよう少しずらす）
    font = _font((17 if len(neighbors) > 8 else 20) * s)
    placed: list[tuple[float, float, float, float]] = []

    def inside(box: tuple[float, float, float, float]) -> bool:
        x0, y0, x1, y1 = box
        return all(math.hypot(px - cx, py - cy) <= (R - 3) * s for px in (x0, x1) for py in (y0, y1))

    def free(box: tuple[float, float, float, float]) -> bool:
        return not any(box[0] < o[2] and box[2] > o[0] and box[1] < o[3] and box[3] > o[1] for o in placed)

    def label(text: str, x: float, y: float, fill: tuple[int, int, int], f: ImageFont.FreeTypeFont, tries: tuple[tuple[int, int], ...]) -> None:
        x, y = x * s, y * s
        w = d.textlength(text, font=f)
        h = f.size * 1.25
        for dx, dy in tries:
            bx, by = x + dx * s - w / 2, y + dy * s - h / 2
            box = (bx, by, bx + w, by + h)
            if inside(box) and free(box):
                break
        else:
            dx, dy = tries[0]
            bx, by = x + dx * s - w / 2, y + dy * s - h / 2
            bx = min(max(bx, cx - R * s * 0.9), cx + R * s * 0.9 - w)
            box = (bx, by, bx + w, by + h)
        placed.append(box)
        d.text((box[0], box[1] - f.size * 0.08), text, font=f, fill=fill, stroke_width=2 * s, stroke_fill=(0, 0, 0))

    big_font = _font(26 * s)
    name = center["name"] or "?"
    # 中心の名前は点の下（長ければ 2 行）
    lines = [name] if d.textlength(name, font=big_font) <= 250 * s else [name[:len(name) // 2], name[len(name) // 2:]]
    for i, line in enumerate(lines[:2]):
        label(_clip(line, 12), cx / s, cy / s + (40 + 29 * i), (255, 255, 255), big_font, ((0, 0),))
    for n, p in zip(neighbors, pos):
        ang = math.atan2(p[1] - SIZE / 2, p[0] - SIZE / 2)
        t = _clip(n["name"], 10)
        up, side = math.sin(ang), math.cos(ang)
        tries = ((int(side * 6), int(up * 22 + (-4 if up < 0 else 0))), (0, 24), (0, -24), (int(side * 30), 0), (int(-side * 30), 0), (0, 40), (0, -40))
        label(t, p[0], p[1], (230, 232, 238), font, tries)

    out = img.resize((SIZE, SIZE), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()
