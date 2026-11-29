/** ルートマップ: 情報の伝達ルート（誰から・どの道で・どこへ・何が・どんな守りで）を図と一覧で見る。
 * 正本は backend/app/route_map.py（GET /api/v1/route-map）。画面は読むだけ。
 * 根拠: 2026-11-29 利用者「ルートマップって可視化できないか？」「同じ機能なのに別のルートが発生しないように」。
 * 普段は要約と図、細かい項目（owner のファイル・呼び出し元・道具・備考・同じ組）はエキスパートで開く。 */
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { PageHeader } from "../components/PageHeader";
import { Skeleton } from "../components/ui";
import { ExpertHint, ExpertSwitch, useExpert } from "../components/ExpertSwitch";
import { RouteDiagram, type Selection } from "../features/routemap/RouteDiagram";
import {
  CHANNEL_SWATCH, filterRoutes, GUARD_GLYPH, GUARD_NONE, NO_FILTER, shortLabel,
  type Filters, type RmRoute, type RouteMapData,
} from "../features/routemap/model";

const chip = (on: boolean) => `min-h-11 rounded-full border px-3 text-xs font-medium ${on
  ? "border-accent-600 bg-accent-50 text-accent-700 dark:bg-accent-600/15 dark:text-accent-300"
  : "border-zinc-300 text-zinc-600 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-300 dark:hover:bg-zinc-800"}`;

function Swatch({ channel }: { channel: string }) {
  return <span aria-hidden className={`inline-block h-2.5 w-2.5 shrink-0 rounded-full ${CHANNEL_SWATCH[channel] ?? "bg-zinc-400"}`} />;
}

function Guards({ route, data, full = false }: { route: RmRoute; data: RouteMapData; full?: boolean }) {
  if (!route.guards.length) {
    return <span className="rounded bg-red-50 px-1.5 text-[11px] font-semibold text-red-700 dark:bg-red-500/10 dark:text-red-400">守りなし</span>;
  }
  const label = new Map(data.guards.map((g) => [g.id, g.label]));
  if (!full) {
    return <span className="inline-flex gap-0.5">{route.guards.map((g) => (
      <span key={g} title={label.get(g)} className="inline-flex h-5 min-w-5 items-center justify-center rounded-full border border-zinc-300 px-1 text-[10px] text-zinc-600 dark:border-zinc-600 dark:text-zinc-300">{GUARD_GLYPH[g] ?? "?"}</span>
    ))}</span>;
  }
  return <ul className="space-y-0.5">{route.guards.map((g) => (
    <li key={g} className="text-xs"><span className="mr-1 inline-flex h-5 min-w-5 items-center justify-center rounded-full border border-zinc-300 px-1 text-[10px] dark:border-zinc-600">{GUARD_GLYPH[g] ?? "?"}</span><code>{g}</code> <span className="text-zinc-500">{label.get(g)}</span></li>
  ))}</ul>;
}

function Detail({ data, selection, routes, onSelect, onClose }: {
  data: RouteMapData; selection: Selection; routes: RmRoute[]; onSelect: (s: Selection) => void; onClose: () => void;
}) {
  const expert = useExpert();
  const names = useMemo(() => new Map(data.nodes.map((n) => [n.id, n.label])), [data]);
  const channelLabel = (id: string) => data.channels.find((c) => c.id === id)?.label ?? id;
  if (!selection) return null;
  const header = (title: string) => (
    <div className="mb-2 flex items-start gap-2">
      <h2 className="min-w-0 flex-1 break-words text-sm font-semibold">{title}</h2>
      <button type="button" onClick={onClose} aria-label="詳細を閉じる" className="min-h-11 shrink-0 rounded-xl px-3 text-xs text-zinc-500 hover:bg-zinc-100 dark:hover:bg-zinc-800">閉じる</button>
    </div>
  );
  const shell = "sticky bottom-3 z-20 max-h-[46vh] overflow-y-auto rounded-2xl border border-zinc-300 bg-white p-4 shadow-lg dark:border-zinc-700 dark:bg-zinc-900";
  if (selection.kind === "node") {
    const mine = data.routes.filter((r) => r.src === selection.id || r.dst === selection.id);
    return (
      <section data-testid="route-detail" aria-label="ノードの詳細" className={shell}>
        {header(names.get(selection.id) ?? selection.id)}
        <p className="mb-2 text-xs text-zinc-500">このノードを通るルート {mine.length} 本{mine.length !== routes.filter((r) => r.src === selection.id || r.dst === selection.id).length ? "（絞り込みの外も含む）" : ""}</p>
        <ul className="space-y-1">
          {mine.map((r) => (
            <li key={r.id}>
              <button type="button" onClick={() => onSelect({ kind: "route", id: r.id })} className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2 text-left text-xs hover:bg-zinc-100 dark:hover:bg-zinc-800">
                <Swatch channel={r.channel} />
                <span className="min-w-0 flex-1 break-words">{r.src === selection.id ? "→ " : "← "}{shortLabel(names.get(r.src === selection.id ? r.dst : r.src) ?? "", 30)}<span className="ml-1 text-zinc-500">{r.id}</span></span>
                {!r.guards.length && <span className="shrink-0 text-red-600">!</span>}
              </button>
            </li>
          ))}
        </ul>
      </section>
    );
  }
  const r = data.routes.find((x) => x.id === selection.id);
  if (!r) return null;
  const group = data.shared.find((g) => g.routes.includes(r.id));
  return (
    <section data-testid="route-detail" aria-label="ルートの詳細" className={shell}>
      {header(r.id)}
      <p className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
        <button type="button" className="underline" onClick={() => onSelect({ kind: "node", id: r.src })}>{shortLabel(names.get(r.src) ?? r.src, 40)}</button>
        <span aria-hidden>→</span>
        <button type="button" className="underline" onClick={() => onSelect({ kind: "node", id: r.dst })}>{shortLabel(names.get(r.dst) ?? r.dst, 40)}</button>
        <span className="inline-flex items-center gap-1 rounded-full bg-zinc-100 px-2 py-0.5 dark:bg-zinc-800"><Swatch channel={r.channel} />{channelLabel(r.channel)}</span>
      </p>
      <dl className="space-y-2 text-xs">
        <div><dt className="font-semibold text-zinc-500">流れるもの</dt><dd className="break-words">{r.carries}</dd></div>
        <div><dt className="font-semibold text-zinc-500">守り</dt><dd><Guards route={r} data={data} full /></dd></div>
        {!r.guards.length && <p className="rounded-lg bg-red-50 p-2 text-red-700 dark:bg-red-500/10 dark:text-red-400">守りがありません。秘密の印・許可・パスの検査などが要らないか確かめてください。</p>}
        {expert && <>
          {r.notes && <div><dt className="font-semibold text-zinc-500">備考</dt><dd className="break-words">{r.notes}</dd></div>}
          <div><dt className="font-semibold text-zinc-500">owner のファイル</dt><dd><ul className="space-y-0.5">{r.owner.map((p) => <li key={p}><code className="break-all text-[11px]">{p}</code></li>)}</ul></dd></div>
          {r.callers.length > 0 && <div><dt className="font-semibold text-zinc-500">呼び出し元（x-control-deck-client）</dt><dd className="break-words">{r.callers.join("・")}</dd></div>}
          {r.tools.length > 0 && <div><dt className="font-semibold text-zinc-500">MCP の道具</dt><dd><ul>{r.tools.map((t) => <li key={t}><code className="break-all text-[11px]">{t}</code></li>)}</ul></dd></div>}
          {r.kinds.length > 0 && <div><dt className="font-semibold text-zinc-500">通知の種類</dt><dd className="break-words">{r.kinds.join("・")}</dd></div>}
          {group && <div><dt className="font-semibold text-zinc-500">同じ元・先・道のルート（統廃合の候補）</dt><dd className="flex flex-wrap gap-1">{group.routes.filter((id) => id !== r.id).map((id) => (
            <button key={id} type="button" onClick={() => onSelect({ kind: "route", id })} className="min-h-11 rounded-lg border border-zinc-300 px-2 text-[11px] dark:border-zinc-700">{id}</button>))}</dd></div>}
        </>}
      </dl>
      <ExpertHint className="mt-3" items={["owner のファイル", "呼び出し元・道具・通知の種類", "備考", "同じ元・先・道のルート"]} />
    </section>
  );
}

function RouteRow({ route, data, selected, onSelect }: { route: RmRoute; data: RouteMapData; selected: boolean; onSelect: (s: Selection) => void }) {
  const names = useMemo(() => new Map(data.nodes.map((n) => [n.id, n.label])), [data]);
  return (
    <li>
      <button type="button" data-route-row={route.id} onClick={() => onSelect({ kind: "route", id: route.id })} aria-pressed={selected}
        className={`flex min-h-11 w-full flex-col gap-0.5 rounded-lg px-2 py-1.5 text-left text-xs ${selected ? "bg-accent-50 dark:bg-accent-600/15" : "hover:bg-zinc-100 dark:hover:bg-zinc-800"}`}>
        <span className="flex min-w-0 items-center gap-1.5">
          <Swatch channel={route.channel} />
          <span className="min-w-0 flex-1 break-words font-medium">{shortLabel(names.get(route.src) ?? route.src, 22)} → {shortLabel(names.get(route.dst) ?? route.dst, 22)}</span>
          <Guards route={route} data={data} />
        </span>
        <span className="line-clamp-2 break-words text-zinc-500">{route.carries}</span>
      </button>
    </li>
  );
}

export default function RouteMapPage() {
  const expert = useExpert();
  const { data, error } = useQuery({ queryKey: ["route-map"], queryFn: () => api<RouteMapData>("/route-map"), staleTime: 5 * 60_000, refetchOnWindowFocus: false });
  const [filters, setFilters] = useState<Filters>(NO_FILTER);
  const [selection, setSelection] = useState<Selection>(null);
  const routes = useMemo(() => (data ? filterRoutes(data, filters) : []), [data, filters]);
  const set = (patch: Partial<Filters>) => setFilters((f) => ({ ...f, ...patch }));
  const toggleChannel = (id: string) => set({ channels: filters.channels.includes(id) ? filters.channels.filter((c) => c !== id) : [...filters.channels, id] });
  const filtered = filters.area !== "" || filters.channels.length > 0 || filters.guard !== "" || filters.q.trim() !== "";
  const byArea = useMemo(() => (data ? data.areas.map((a) => ({ area: a, routes: routes.filter((r) => r.area === a.id) })).filter((g) => g.routes.length) : []), [data, routes]);

  return (
    <div className="mx-auto max-w-5xl space-y-4 p-4 pb-24 sm:p-6">
      <PageHeader title="ルートマップ" description="情報がどこから・どの道で・どこへ流れ、どんな守りを通るかを見る地図です。正本は backend/app/route_map.py（手で写していません）" />
      <div className="flex flex-wrap items-center gap-2">
        <Link to="/diagnostics" className="min-h-11 content-center rounded-xl px-3 text-sm text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800">← Diagnostics</Link>
        <ExpertSwitch className="ml-auto" />
      </div>
      {error && !data && <p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-700 dark:bg-red-500/10 dark:text-red-400">ルートマップを読み込めませんでした: {error instanceof Error ? error.message : String(error)}</p>}
      {!data ? (!error && <Skeleton className="h-64" />) : (<>
        <div className="grid grid-cols-3 gap-2 text-center" data-testid="route-summary">
          <div className="rounded-xl border border-zinc-200 p-2 dark:border-zinc-800"><p className="text-lg font-semibold tabular-nums">{data.routes.length}</p><p className="text-[11px] text-zinc-500">ルート</p></div>
          <button type="button" onClick={() => set({ guard: filters.guard === GUARD_NONE ? "" : GUARD_NONE })} aria-pressed={filters.guard === GUARD_NONE}
            className={`min-h-11 rounded-xl border p-2 ${data.unguarded.length ? "border-red-300 dark:border-red-500/40" : "border-zinc-200 dark:border-zinc-800"}`}>
            <p className={`text-lg font-semibold tabular-nums ${data.unguarded.length ? "text-red-600 dark:text-red-400" : ""}`}>{data.unguarded.length}</p><p className="text-[11px] text-zinc-500">守りのないルート</p></button>
          <div className="rounded-xl border border-zinc-200 p-2 dark:border-zinc-800"><p className="text-lg font-semibold tabular-nums">{data.nodes.length}</p><p className="text-[11px] text-zinc-500">ノード</p></div>
        </div>

        <div className="space-y-2">
          <input type="search" value={filters.q} onChange={(e) => set({ q: e.target.value })} placeholder="検索（id・流れるもの・ファイル・ノード名）" aria-label="ルートを検索"
            className="min-h-11 w-full rounded-xl border border-zinc-300 bg-white px-3 text-sm dark:border-zinc-700 dark:bg-zinc-900" />
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="分野で絞る">
            <button type="button" className={chip(filters.area === "")} aria-pressed={filters.area === ""} onClick={() => set({ area: "" })}>すべて</button>
            {data.areas.map((a) => <button key={a.id} type="button" className={chip(filters.area === a.id)} aria-pressed={filters.area === a.id} onClick={() => set({ area: filters.area === a.id ? "" : a.id })}>{a.label}</button>)}
          </div>
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="道で絞る">
            {data.channels.map((c) => <button key={c.id} type="button" className={`${chip(filters.channels.includes(c.id))} inline-flex items-center gap-1.5`} aria-pressed={filters.channels.includes(c.id)} onClick={() => toggleChannel(c.id)}><Swatch channel={c.id} />{c.label}</button>)}
          </div>
          {expert && (
            <label className="flex items-center gap-2 text-xs text-zinc-600 dark:text-zinc-300">守りで絞る
              <select value={filters.guard} onChange={(e) => set({ guard: e.target.value })} aria-label="守りで絞る"
                className="min-h-11 min-w-0 flex-1 rounded-xl border border-zinc-300 bg-white px-2 dark:border-zinc-700 dark:bg-zinc-900">
                <option value="">すべて</option><option value={GUARD_NONE}>守りなし</option>
                {data.guards.map((g) => <option key={g.id} value={g.id}>{GUARD_GLYPH[g.id]} {g.id}: {g.label}</option>)}
              </select>
            </label>
          )}
          <p className="flex flex-wrap items-center gap-2 text-xs text-zinc-500" aria-live="polite" data-testid="route-count">
            {routes.length} / {data.routes.length} 本を表示
            {!filtered && <span>全体は線が重なります。分野・道で絞るか、箱を押してください</span>}
            {filtered && <button type="button" onClick={() => { setFilters(NO_FILTER); setSelection(null); }} className="min-h-11 rounded-lg px-2 text-accent-700 dark:text-accent-300">絞り込みを解除</button>}
          </p>
        </div>

        <details className="rounded-xl border border-zinc-200 px-3 py-2 text-xs dark:border-zinc-800">
          <summary className="min-h-8 cursor-pointer font-medium">凡例（色・点線・守りの印）</summary>
          <div className="mt-2 space-y-2">
            <p className="flex flex-wrap gap-x-3 gap-y-1">{data.channels.map((c) => <span key={c.id} className="inline-flex items-center gap-1"><Swatch channel={c.id} />{c.label}</span>)}</p>
            <p><span className="inline-flex h-4 w-4 items-center justify-center rounded-full bg-red-500 text-[10px] font-bold text-white">!</span> 点線の線＝守りのないルート。守りがあるルートは丸の数字（エキスパートでは印の文字）。</p>
            {expert && <ul className="grid gap-0.5 sm:grid-cols-2">{data.guards.map((g) => <li key={g.id}><span className="mr-1 inline-flex h-5 min-w-5 items-center justify-center rounded-full border border-zinc-300 px-1 text-[10px] dark:border-zinc-600">{GUARD_GLYPH[g.id]}</span><code>{g.id}</code> <span className="text-zinc-500">{g.label}</span></li>)}</ul>}
          </div>
        </details>

        {/* 広い画面: 全体の図 */}
        <section className="hidden rounded-2xl border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900 sm:block" aria-label="全体の図">
          <div className="mb-1 flex justify-between px-1 text-[11px] text-zinc-500"><span>元</span><span>中継</span><span>先</span></div>
          <RouteDiagram data={data} routes={routes} selection={selection} onSelect={setSelection} expert={expert} testId="route-diagram" />
        </section>

        {/* 小さい画面: 分野ごとの小さな図と「元 → 先」の一覧 */}
        <div className="space-y-2 sm:hidden" data-testid="route-areas">
          {byArea.map(({ area, routes: list }) => (
            <details key={area.id} open={filters.area === area.id || !!filters.q.trim()} className="rounded-xl border border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900">
              <summary className="flex min-h-11 cursor-pointer items-center gap-2 px-3 text-sm font-medium">
                <span className="min-w-0 flex-1">{area.label}</span>
                <span className="rounded-full bg-zinc-100 px-2 text-[11px] text-zinc-500 dark:bg-zinc-800">{list.length}</span>
                {list.some((r) => !r.guards.length) && <span className="rounded-full bg-red-50 px-2 text-[11px] font-semibold text-red-700 dark:bg-red-500/10 dark:text-red-400">守りなし {list.filter((r) => !r.guards.length).length}</span>}
              </summary>
              <div className="space-y-2 px-2 pb-3">
                <RouteDiagram data={data} routes={list} selection={selection} onSelect={setSelection} compact testId={`route-diagram-${area.id}`} />
                <ul>{list.map((r) => <RouteRow key={r.id} route={r} data={data} selected={selection?.kind === "route" && selection.id === r.id} onSelect={setSelection} />)}</ul>
              </div>
            </details>
          ))}
          {!byArea.length && <p className="text-xs text-zinc-500">条件に合うルートはありません</p>}
        </div>

        {/* 広い画面の一覧: エキスパートで開く */}
        {expert ? (
          <section className="hidden rounded-2xl border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900 sm:block" aria-label="ルートの一覧">
            <h2 className="mb-1 text-sm font-semibold">ルートの一覧（{routes.length}）</h2>
            <ul className="grid gap-x-4 lg:grid-cols-2">{routes.map((r) => <RouteRow key={r.id} route={r} data={data} selected={selection?.kind === "route" && selection.id === r.id} onSelect={setSelection} />)}</ul>
          </section>
        ) : <ExpertHint className="hidden sm:flex" items={["ルートの一覧", "守りの印で絞る", "owner のファイル・呼び出し元・道具", "同じ元・先・道のルート"]} />}

        {expert && data.shared.length > 0 && (
          <section className="rounded-2xl border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900" aria-label="同じ元・先・道のルート">
            <h2 className="mb-1 text-sm font-semibold">同じ元・先・道のルートの組（{data.shared.length}）</h2>
            <p className="mb-2 text-xs text-zinc-500">別々の実装なら統廃合の候補（docs/route-consolidation.md）。同じ関数・出口・守りを通る書き分けだけなら、そのままで構いません。</p>
            <ul className="space-y-1 text-xs">{data.shared.map((g) => (
              <li key={`${g.src}-${g.dst}-${g.channel}`} className="flex flex-wrap items-center gap-1.5"><Swatch channel={g.channel} />
                <span className="font-medium">{shortLabel(data.nodes.find((n) => n.id === g.src)?.label ?? g.src, 18)} → {shortLabel(data.nodes.find((n) => n.id === g.dst)?.label ?? g.dst, 18)}</span>
                {g.routes.map((id) => <button key={id} type="button" onClick={() => setSelection({ kind: "route", id })} className="min-h-11 rounded-lg border border-zinc-300 px-2 text-[11px] dark:border-zinc-700">{id}</button>)}</li>))}</ul>
          </section>
        )}

        <Detail data={data} selection={selection} routes={routes} onSelect={setSelection} onClose={() => setSelection(null)} />
      </>)}
    </div>
  );
}
