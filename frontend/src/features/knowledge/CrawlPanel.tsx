/** Knowledge › 資料 ›「取り込みと設定」の「サイトを巡回して集める」（Web 収集 W3）。既定は閉じる。
 *  毎回使う操作（URL・始める・止める・再開）と、要対応の印（サイトに止められた・上限）だけを出し、上限の数値・要求数・ページの一覧はエキスパートの中。 */
import { useState } from "react";
import { useExpert } from "../../components/ExpertSwitch";
import { useAuth, useToasts } from "../../stores";
import { useCrawlActions, useCrawlPages, useCrawls, type Crawl } from "../../api/webCollector";
import { Fold } from "../news/settingsUi";

const input = "min-h-11 w-full rounded-xl border border-zinc-300 bg-white px-3 text-sm dark:border-zinc-700 dark:bg-zinc-900";
const btn = "min-h-11 rounded-xl border border-zinc-300 px-3 text-xs font-medium hover:border-zinc-400 disabled:opacity-40 dark:border-zinc-700";
const STATE: Record<string, [string, string]> = {
  active: ["巡回中", "text-accent-700 dark:text-accent-300"], paused: ["止まっています", "text-amber-600 dark:text-amber-400"],
  finished: ["終わりました", "text-zinc-500"], cancelled: ["取り消しました", "text-zinc-400"],
};

function Pages({ id }: { id: string }) {
  const { data } = useCrawlPages(id, true);
  if (!data) return null;
  return (
    <ul className="max-h-48 space-y-1 overflow-y-auto text-xs" data-testid="crawl-pages">
      {data.length === 0 && <li className="text-zinc-400">まだ取れたページはありません</li>}
      {data.map((p) => <li key={p.url} className="truncate text-zinc-600 dark:text-zinc-300" title={p.url}>{p.title || p.url} <span className="text-zinc-400">{p.chars} 文字</span></li>)}
    </ul>
  );
}

function Row({ c, can }: { c: Crawl; can: boolean }) {
  const expert = useExpert();
  const act = useCrawlActions();
  const show = useToasts((s) => s.show);
  const [open, setOpen] = useState(false);
  const [label, tone] = c.running ? STATE.active : (STATE[c.state] ?? STATE.finished);
  const fail = (e: unknown) => show(e instanceof Error ? e.message : "できませんでした", "error");
  const host = (() => { try { return new URL(c.root).host; } catch { return c.root; } })();
  const resumable = !c.running && (c.state === "paused" || c.state === "finished" || c.state === "active") && c.counts.queued !== undefined;
  return (
    <li className="space-y-1 rounded-xl border border-zinc-200 p-3 dark:border-zinc-700" data-testid="crawl-row">
      <div className="flex items-center gap-2">
        <button type="button" className="min-w-0 flex-1 text-left" onClick={() => setOpen(!open)} aria-expanded={open}>
          <p className="truncate text-sm font-semibold">{host}</p>
          <p className="num text-xs text-zinc-500"><span className={tone} data-testid="crawl-state">{label}</span> · {c.done} / {c.total} 件 · 保存 {c.saved} 件</p>
        </button>
        {can && c.running && <button className={btn} disabled={act.stop.isPending} onClick={() => act.stop.mutate(c.id, { onError: fail })}>止める</button>}
        {can && resumable && <button className={btn} disabled={act.resume.isPending} onClick={() => act.resume.mutate(c.id, { onError: fail })}>再開</button>}
        {can && c.state !== "cancelled" && c.state !== "finished" && <button className={`${btn} text-red-600`} disabled={act.cancel.isPending} onClick={() => act.cancel.mutate(c.id, { onError: fail })}>取り消す</button>}
      </div>
      {c.note && <p className="text-xs text-amber-600 dark:text-amber-400" data-testid="crawl-note">{c.note}</p>}
      {open && <Pages id={c.id} />}
      {expert && (
        <p className="num text-[11px] text-zinc-400" data-testid="crawl-usage">
          上限 {c.limits.max_pages} ページ・深さ {c.limits.max_depth}・間隔 {c.limits.interval} 秒 / 要求 {c.usage.requests} 回・{(c.usage.bytes / 1024).toFixed(0)} KiB・{c.usage.elapsed} 秒
        </p>
      )}
    </li>
  );
}

export function CrawlPanel() {
  const can = useAuth((s) => s.can)("workflows.edit");
  const expert = useExpert();
  const { data } = useCrawls();
  const act = useCrawlActions();
  const show = useToasts((s) => s.show);
  const [url, setUrl] = useState("");
  const [pages, setPages] = useState(50);
  const [depth, setDepth] = useState(2);
  const [interval, setInterval_] = useState(2);
  const go = () => act.start.mutate({ url: url.trim(), max_pages: pages, max_depth: depth, interval }, {
    onSuccess: () => { setUrl(""); show("巡回を始めました"); },
    onError: (e) => show(e instanceof Error ? e.message : "始められませんでした", "error"),
  });
  return (
    <div className="mt-4">
      <Fold id="crawl" title="サイトを巡回して集める">
        <p className="text-xs text-zinc-500">指定した公開サイトの同じ場所だけを、robots.txt を守って少しずつ読みます。取れた本文はこの画面で見られます（Knowledge へは自動で入れません）。</p>
        {can && (
          <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); if (url.trim()) go(); }}>
            <div className="flex gap-2">
              <input className={input} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://example.com/docs/" inputMode="url" aria-label="巡回するサイトの URL" data-testid="crawl-url" />
              <button type="submit" disabled={!url.trim() || act.start.isPending} className="min-h-11 shrink-0 rounded-xl bg-accent-600 px-4 text-sm font-medium text-white disabled:opacity-40" data-testid="crawl-start">始める</button>
            </div>
            {expert && (
              <div className="grid grid-cols-3 gap-2 text-xs text-zinc-500" data-testid="crawl-limits">
                <label>ページ数<input type="number" min={1} max={200} className={input} value={pages} onChange={(e) => setPages(Number(e.target.value))} /></label>
                <label>深さ<input type="number" min={0} max={3} className={input} value={depth} onChange={(e) => setDepth(Number(e.target.value))} /></label>
                <label>間隔（秒）<input type="number" min={1} max={30} className={input} value={interval} onChange={(e) => setInterval_(Number(e.target.value))} /></label>
              </div>
            )}
          </form>
        )}
        {(data ?? []).length > 0 && <ul className="space-y-2" data-testid="crawl-list">{data!.map((c) => <Row key={c.id} c={c} can={can} />)}</ul>}
      </Fold>
    </div>
  );
}
