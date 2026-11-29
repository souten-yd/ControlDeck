/** ルートマップの型と、絞り込み・配置の計算（描画から分けて持つ）。データは GET /api/v1/route-map（backend/app/route_map.py が正本）。 */

export interface RmNode { id: string; label: string }
export interface RmRoute {
  id: string; src: string; dst: string; channel: string; carries: string; guards: string[]; owner: string[];
  area: string; notes: string; callers: string[]; tools: string[]; kinds: string[];
}
export interface RmLabel { id: string; label: string }
export interface RouteMapData {
  nodes: RmNode[]; routes: RmRoute[]; channels: RmLabel[]; guards: RmLabel[]; areas: RmLabel[];
  unguarded: string[]; shared: { src: string; dst: string; channel: string; routes: string[] }[];
}

export interface Filters { area: string; channels: string[]; guard: string; q: string }
export const NO_FILTER: Filters = { area: "", channels: [], guard: "", q: "" };
/** guard の値: "" = 絞らない、"none" = 守りの無いルートだけ、それ以外は守りの印 */
export const GUARD_NONE = "none";

/** 守りの印の 1 文字（図の小さな丸に出す。意味は凡例と詳細の文）。 */
export const GUARD_GLYPH: Record<string, string> = {
  confidential: "秘", local_only: "地", approval: "許", audit: "記", auth: "認",
  path_check: "径", no_secrets: "鍵", ssrf_guard: "出", loopback: "内",
};

/** 道（channel）の色。ライト/ダークの両方で読める組。線・見本・文字で同じ色を使う。 */
export const CHANNEL_STROKE: Record<string, string> = {
  api: "stroke-[#2a78d6] dark:stroke-[#3987e5]", mcp: "stroke-[#9a5fd1] dark:stroke-[#b07be0]",
  gateway: "stroke-[#1baf7a] dark:stroke-[#199e70]", tmux: "stroke-[#eb6834] dark:stroke-[#d95926]",
  file: "stroke-[#7b8794] dark:stroke-[#a1a9b3]", notify: "stroke-[#c99a14] dark:stroke-[#e5b83a]",
  egress: "stroke-[#d6366a] dark:stroke-[#e5588a]", relay: "stroke-[#0e9aa7] dark:stroke-[#2cb8c4]",
  subprocess: "stroke-[#8a6a3f] dark:stroke-[#b8955f]",
};
export const CHANNEL_SWATCH: Record<string, string> = {
  api: "bg-[#2a78d6] dark:bg-[#3987e5]", mcp: "bg-[#9a5fd1] dark:bg-[#b07be0]",
  gateway: "bg-[#1baf7a] dark:bg-[#199e70]", tmux: "bg-[#eb6834] dark:bg-[#d95926]",
  file: "bg-[#7b8794] dark:bg-[#a1a9b3]", notify: "bg-[#c99a14] dark:bg-[#e5b83a]",
  egress: "bg-[#d6366a] dark:bg-[#e5588a]", relay: "bg-[#0e9aa7] dark:bg-[#2cb8c4]",
  subprocess: "bg-[#8a6a3f] dark:bg-[#b8955f]",
};

/** 図の箱に入れる短い名前（括弧の前まで）。全文は title と詳細に出す。 */
export function shortLabel(label: string, max = 14): string {
  const head = label.split(/[（(]/)[0].trim() || label;
  return head.length > max ? `${head.slice(0, max - 1)}…` : head;
}

export function filterRoutes(data: RouteMapData, f: Filters): RmRoute[] {
  const label = new Map(data.nodes.map((n) => [n.id, n.label]));
  const query = f.q.trim().toLowerCase();
  return data.routes.filter((r) => {
    if (f.area && r.area !== f.area) return false;
    if (f.channels.length && !f.channels.includes(r.channel)) return false;
    if (f.guard === GUARD_NONE && r.guards.length) return false;
    if (f.guard && f.guard !== GUARD_NONE && !r.guards.includes(f.guard)) return false;
    if (!query) return true;
    const hay = [r.id, r.carries, r.notes, label.get(r.src), label.get(r.dst), ...r.owner, ...r.callers, ...r.tools, ...r.kinds]
      .join("\n").toLowerCase();
    return hay.includes(query);
  });
}

export interface Placed { id: string; label: string; col: 0 | 1 | 2; row: number; x: number; y: number }
export interface Layout { nodes: Placed[]; width: number; height: number; boxW: number; boxH: number; byId: Map<string, Placed> }

/** 配置: 出るだけの元は左、入るだけの先は右、両方あるものは中。同じ列では分野の順に並べる（単純な自前の配置）。 */
export function layoutNodes(routes: RmRoute[], data: RouteMapData, opts: { width: number; boxW: number; rowH: number; boxH: number; top?: number }): Layout {
  const out = new Map<string, number>();
  const into = new Map<string, number>();
  const areaOf = new Map<string, string>();
  for (const r of routes) {
    out.set(r.src, (out.get(r.src) ?? 0) + 1);
    into.set(r.dst, (into.get(r.dst) ?? 0) + 1);
    if (!areaOf.has(r.src)) areaOf.set(r.src, r.area);
    if (!areaOf.has(r.dst)) areaOf.set(r.dst, r.area);
  }
  const order = new Map(data.areas.map((a, i) => [a.id, i]));
  const names = new Map(data.nodes.map((n) => [n.id, n.label]));
  const ids = [...new Set([...out.keys(), ...into.keys()])];
  const col = (id: string): 0 | 1 | 2 => (!into.get(id) ? 0 : !out.get(id) ? 2 : 1);
  const cols: string[][] = [[], [], []];
  for (const id of ids) cols[col(id)].push(id);
  for (const list of cols) list.sort((a, b) => (order.get(areaOf.get(a) ?? "") ?? 99) - (order.get(areaOf.get(b) ?? "") ?? 99) || (names.get(a) ?? "").localeCompare(names.get(b) ?? "", "ja"));
  const top = opts.top ?? 8;
  const gap = (opts.width - opts.boxW * 3) / 2;
  const nodes: Placed[] = [];
  cols.forEach((list, c) => list.forEach((id, row) => nodes.push({
    id, label: names.get(id) ?? id, col: c as 0 | 1 | 2, row, x: c * (opts.boxW + gap), y: top + row * opts.rowH,
  })));
  const rows = Math.max(1, ...cols.map((l) => l.length));
  return { nodes, width: opts.width, height: top + rows * opts.rowH + 4, boxW: opts.boxW, boxH: opts.boxH, byId: new Map(nodes.map((n) => [n.id, n])) };
}

/** 辺の曲線。別の列へは横向きの接線で、同じ列の中は箱の脇へふくらませる。offset は同じ元・先の線をずらす量。 */
export function edgePath(a: Placed, b: Placed, layout: Layout, offset: number): { d: string; mx: number; my: number } {
  const h = layout.boxH / 2;
  const y1 = a.y + h + offset;
  const y2 = b.y + h + offset;
  if (a.col === b.col) {
    const right = a.col !== 2;
    const x = right ? a.x + layout.boxW : a.x;
    const bulge = Math.min(46, 14 + Math.sqrt(Math.abs(b.row - a.row)) * 9) * (right ? 1 : -1);
    return { d: `M${x},${y1} C${x + bulge},${y1} ${x + bulge},${y2} ${x},${y2}`, mx: x + bulge * 0.75, my: (y1 + y2) / 2 };
  }
  const forward = b.col > a.col;
  const x1 = forward ? a.x + layout.boxW : a.x;
  const x2 = forward ? b.x : b.x + layout.boxW;
  const dx = (x2 - x1) / 2;
  return { d: `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`, mx: (x1 + x2) / 2, my: (y1 + y2) / 2 };
}
