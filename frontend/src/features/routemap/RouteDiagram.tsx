/** ルートの図（SVG）。ノード＝元・先、辺＝ルート。外部の図の部品は使わず、診断のグラフと同じく自前で描く。
 * 辺の色は道（channel）、守りの無い辺は点線＋赤い「!」、守りがあれば丸に印の数（エキスパートでは印の文字）。 */
import { useMemo } from "react";
import { CHANNEL_STROKE, edgePath, GUARD_GLYPH, layoutNodes, shortLabel, type RmRoute, type RouteMapData } from "./model";

export type Selection = { kind: "route" | "node"; id: string } | null;

export function RouteDiagram({ data, routes, selection, onSelect, compact = false, expert = false, testId }: {
  data: RouteMapData; routes: RmRoute[]; selection: Selection; onSelect: (s: Selection) => void; compact?: boolean; expert?: boolean; testId?: string;
}) {
  const layout = useMemo(() => (compact
    ? layoutNodes(routes, data, { width: 320, boxW: 96, rowH: 28, boxH: 20 })
    : layoutNodes(routes, data, { width: 960, boxW: 232, rowH: 32, boxH: 24 })), [routes, data, compact]);
  const edges = useMemo(() => {
    const seen = new Map<string, number>();
    return routes.map((r) => {
      const a = layout.byId.get(r.src);
      const b = layout.byId.get(r.dst);
      if (!a || !b) return null;
      const key = `${r.src}>${r.dst}`;
      const n = seen.get(key) ?? 0;
      seen.set(key, n + 1);
      return { route: r, ...edgePath(a, b, layout, (n % 2 ? 1 : -1) * Math.ceil(n / 2) * 2.5) };
    }).filter((e): e is NonNullable<typeof e> => e !== null);
  }, [routes, layout]);

  // 選んだものとつながる辺・箱だけ濃く、ほかは薄くする
  const activeRoutes = new Set<string>();
  const activeNodes = new Set<string>();
  if (selection?.kind === "route") {
    const r = routes.find((x) => x.id === selection.id);
    if (r) { activeRoutes.add(r.id); activeNodes.add(r.src); activeNodes.add(r.dst); }
  } else if (selection?.kind === "node") {
    activeNodes.add(selection.id);
    for (const r of routes) if (r.src === selection.id || r.dst === selection.id) { activeRoutes.add(r.id); activeNodes.add(r.src); activeNodes.add(r.dst); }
  }
  const dim = selection !== null;
  const font = compact ? 9 : 12;
  const maxChars = compact ? 8 : 18;

  if (!routes.length) return <p className="text-xs text-zinc-500">条件に合うルートはありません</p>;
  return (
    <svg viewBox={`-6 0 ${layout.width + 12} ${layout.height}`} role="group" aria-label="ルートの図" data-testid={testId}
      className="block h-auto w-full select-none" style={{ maxWidth: "100%" }}>
      <g fill="none">
        {edges.map(({ route, d }) => {
          const on = activeRoutes.has(route.id);
          const fade = dim ? (on ? "opacity-100" : "opacity-10") : "opacity-45";
          return (
            <g key={route.id}>
              <path d={d} strokeWidth={on ? 3 : route.guards.length ? 1.2 : 1.8} strokeDasharray={route.guards.length ? undefined : "5 3"}
                className={`${CHANNEL_STROKE[route.channel] ?? "stroke-zinc-400"} ${fade}`} />
              <path d={d} strokeWidth={compact ? 12 : 9} className="cursor-pointer stroke-transparent" pointerEvents="stroke"
                data-route={route.id} onClick={() => onSelect({ kind: "route", id: route.id })}>
                <title>{`${route.id}: ${route.carries}`}</title>
              </path>
            </g>
          );
        })}
      </g>
      {edges.map(({ route, mx, my }) => {
        const on = activeRoutes.has(route.id);
        const fade = dim && !on ? "opacity-20" : "";
        if (!route.guards.length) {
          return (
            <g key={`m-${route.id}`} className={fade} pointerEvents="none">
              <circle cx={mx} cy={my} r={compact ? 5 : 6.5} className="fill-red-500" />
              <text x={mx} y={my + (compact ? 3 : 4)} textAnchor="middle" fontSize={compact ? 8 : 10} fontWeight={700} className="fill-white">!</text>
            </g>
          );
        }
        const label = expert && !compact ? route.guards.map((g) => GUARD_GLYPH[g] ?? "?").join("") : String(route.guards.length);
        const w = compact ? 12 : Math.max(16, label.length * 10 + 8);
        return (
          <g key={`m-${route.id}`} className={fade} pointerEvents="none">
            <rect x={mx - w / 2} y={my - 7} width={w} height={14} rx={7} className="fill-white stroke-zinc-400 dark:fill-zinc-900 dark:stroke-zinc-500" strokeWidth={1} />
            <text x={mx} y={my + 3.5} textAnchor="middle" fontSize={compact ? 8 : 9.5} className="fill-zinc-600 dark:fill-zinc-300">{label}</text>
          </g>
        );
      })}
      {layout.nodes.map((n) => {
        const on = activeNodes.has(n.id);
        const selected = selection?.kind === "node" && selection.id === n.id;
        return (
          <g key={n.id} transform={`translate(${n.x} ${n.y})`} role="button" tabIndex={0} data-node={n.id} aria-label={n.label}
            aria-pressed={selected} className={`cursor-pointer outline-none focus-visible:[&>rect]:stroke-accent-600 ${dim && !on ? "opacity-35" : ""}`}
            onClick={() => onSelect({ kind: "node", id: n.id })}
            onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect({ kind: "node", id: n.id }); } }}>
            <title>{n.label}</title>
            <rect width={layout.boxW} height={layout.boxH} rx={6}
              className={`${selected ? "fill-accent-50 stroke-accent-600 dark:fill-accent-600/20" : "fill-white stroke-zinc-300 dark:fill-zinc-900 dark:stroke-zinc-700"}`} strokeWidth={selected ? 2 : 1} />
            <text x={layout.boxW / 2} y={layout.boxH / 2 + font * 0.35} textAnchor="middle" fontSize={font} className="fill-zinc-800 dark:fill-zinc-100">{shortLabel(n.label, maxChars)}</text>
          </g>
        );
      })}
    </svg>
  );
}
