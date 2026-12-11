/** Knowledge の「体系」タブ（設計 docs/design-knowledge-atlas.md §1）。分野（2 段）→ 分野の中身（概念｜本）→ 概念の札。
 *  1280px（1024px〜）は 3 列で、分野と中身は画面に付いて残る。それより狭い幅は 1 列の掘り下げ（分野 → 中身 → 札）。
 *  場所は URL に持つ: ?tab=atlas&field=&sub=&view=books&concept=&doc=ndl:<PID>&bid=&koma=&ev=。
 *  Noesis につながっていないとき・本がまだ無いときは空の枠。取り込みの帯は動いている・止まった・失敗のときだけ。 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../../api/client";
import { isUnavailable, useAtlasStatus, useConcepts, useFieldBooks, useSuggest, useTaxonomy, type AtlasStatus, type BookRow, type FieldNode } from "../../../api/atlas";
import { ExpertHint, useExpert } from "../../../components/ExpertSwitch";
import { IconChevronLeft, IconSearch } from "../../../components/icons";
import { EmptyState, primaryButtonClass, secondaryButtonClass, SegmentedTabs, Skeleton } from "../../../components/ui";
import { BookDetail, NDL_REF } from "./BookDetail";
import { ConceptCardView } from "./ConceptCard";
import type { Box } from "./PageText";
import { authorsLine, card, cardTitle, linkButton, Pill, rowButton, StageMark } from "./parts";

type Patch = (next: Record<string, string | null>, replace?: boolean) => void;
const RECENT_KEY = "control-deck:atlas-recent", FIELD_KEY = "control-deck:atlas-field";

function useWide(): boolean {
  const [wide, setWide] = useState(() => typeof window !== "undefined" && window.matchMedia("(min-width: 1024px)").matches);
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1024px)");
    const on = () => setWide(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return wide;
}
const readJson = <T,>(key: string, fallback: T): T => { try { return JSON.parse(localStorage.getItem(key) ?? "") as T; } catch { return fallback; } };

/** 取り込みの帯（動いているとき・止まったとき・失敗のときだけ。何も無ければ出さない）。 */
function StatusBand({ s }: { s: AtlasStatus }) {
  const expert = useExpert();
  const today = new Date().toISOString().slice(0, 10);
  const doneKey = `control-deck:atlas-done:${today}`;
  const seen = useRef(Boolean(typeof localStorage !== "undefined" && localStorage.getItem(doneKey)));
  useEffect(() => () => { if (s.state === "done_today") { try { localStorage.setItem(doneKey, "1"); } catch { /* 保存できない端末は毎回出す */ } } }, [s.state, doneKey]);
  const t = s.today;
  let tone = "", body: React.ReactNode = null, dot = false;
  if (s.state === "running") { tone = "border-accent-600/30 bg-accent-600/5"; dot = true; body = <>本を取り込んでいます　<span className="tabular-nums">今日 {t?.books ?? 0} / {t?.limit_books ?? "—"} 冊</span></>; }
  else if (s.state === "done_today" && !seen.current) { tone = "border-zinc-200 bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-800/60"; body = `今日の分（${t?.limit_books ?? ""} 冊）を取り終えました。続きは明日の夜です。`; }
  else if (s.state === "backoff") { tone = "border-amber-300 bg-amber-50 dark:border-amber-700 dark:bg-amber-500/10"; body = "取り込みを止めています。国立国会図書館が混んでいるため、今日はここまでにしました。明日の夜にまた試します。"; }
  else if (s.state === "need_contact") { tone = "border-amber-300 bg-amber-50 dark:border-amber-700 dark:bg-amber-500/10"; body = `全文の取得を ${s.contact?.limit?.toLocaleString() ?? "1,000"} 冊で止めています。国立国会図書館へ継続利用の連絡を済ませたら、Noesis の設定で入れてください。`; }
  else if (s.state === "failed" && s.reason_code === "quota") { tone = "border-red-300 bg-red-50 dark:border-red-800 dark:bg-red-500/10"; body = "取り込みが止まっています。原本の置き場がいっぱいです。置き場を確かめてください。"; }
  else if (s.state === "failed") { tone = "border-amber-300 bg-amber-50 dark:border-amber-700 dark:bg-amber-500/10"; body = `取り込みに失敗しました。${s.last?.error ? `（${s.last.error.slice(0, 80)}）` : ""}`; }
  if (!body) return null;
  return (
    <div role="status" data-testid="atlas-band" data-state={s.state} className={`mb-3 flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl border px-3 py-2 text-sm ${tone}`}>
      {dot && <span aria-hidden className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-accent-600 motion-reduce:animate-none" />}
      <span className="min-w-0 flex-1">{body}</span>
      {expert && s.queue && <span className="text-xs tabular-nums text-zinc-500">P1 待ち {s.queue.p1_queued.toLocaleString()} · P2 列 {s.queue.p2.toLocaleString()} · P3 列 {s.queue.p3.toLocaleString()} · 失敗 {s.failed ?? 0}</span>}
    </div>
  );
}

/** 名前でたどる窓（言葉で探す窓は増やさない。本文の検索は「探す」へ渡す）。 */
function NameSearch({ patch }: { patch: Patch }) {
  const [draft, setDraft] = useState(""), [q, setQ] = useState("");
  useEffect(() => { const t = setTimeout(() => setQ(draft.trim()), 250); return () => clearTimeout(t); }, [draft]);
  const { data, isFetching } = useSuggest(q);
  const open = q.length > 0 && q === draft.trim();
  const none = open && !isFetching && data && !data.concepts.length && !data.books.length;
  return (
    <div className="relative mb-3" data-testid="atlas-search">
      <label className="relative block">
        <span className="sr-only">概念・本の名前でたどる</span>
        <IconSearch aria-hidden className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-zinc-400" />
        <input value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="概念・本の名前でたどる（例: 変圧器・變壓器）"
          className="min-h-11 w-full rounded-xl border border-zinc-300 bg-white pl-9 pr-3 text-sm dark:border-zinc-700 dark:bg-zinc-900" />
      </label>
      {open && (
        <div role="listbox" aria-label="候補" className={`${card} absolute inset-x-0 top-12 z-20 max-h-[60vh] space-y-1 overflow-auto p-2`}>
          {none && <p className="px-3 py-2 text-sm text-zinc-500">名前に『{q}』を含む概念・本はありません。</p>}
          {data?.concepts.slice(0, 4).map((c) => (
            <button key={`c${c.id}`} type="button" role="option" aria-selected={false} className={rowButton} onClick={() => { setDraft(""); patch({ concept: String(c.id), doc: null, koma: null, ev: null }); }}>
              <Pill tone="accent">概念</Pill><span className="min-w-0 flex-1 truncate">{c.name}</span><span className="text-xs tabular-nums text-zinc-500">本 {c.books}</span>
            </button>))}
          {data?.books.slice(0, 3).map((b) => (
            <button key={`b${b.pid}`} type="button" role="option" aria-selected={false} className={rowButton} onClick={() => { setDraft(""); patch({ doc: `ndl:${b.pid}`, bid: null, koma: null, ev: null }); }}>
              <Pill tone="zinc">本</Pill><span className="min-w-0 flex-1 truncate">{b.title}</span><StageMark stage={b.stage} />
            </button>))}
          <button type="button" role="option" aria-selected={false} className={`${rowButton} text-accent-700 dark:text-accent-300`} onClick={() => patch({ tab: null, q: draft.trim(), kind: null, cat: null, field: null, sub: null, concept: null })}>
            <span className="min-w-0 flex-1 truncate">『{q}』を本文まで探す</span><span>探す ›</span>
          </button>
        </div>
      )}
    </div>
  );
}

function FieldList({ nodes, field, sub, onField, onSub, recent, onConcept }: {
  nodes: FieldNode[]; field: string; sub: string; onField: (c: string) => void; onSub: (c: string) => void; recent: { id: number; name: string }[]; onConcept?: (id: number) => void;
}) {
  return (
    <nav aria-label="分野" data-testid="atlas-fields" className="space-y-1">
      <h3 className={cardTitle}>分野</h3>
      <ul className="space-y-0.5">
        {nodes.map((n) => (
          <li key={n.code}>
            <button type="button" aria-current={field === n.code} onClick={() => onField(n.code)}
              className={`${rowButton} ${field === n.code && !sub ? "bg-accent-600/10 font-medium text-accent-800 dark:text-accent-200" : ""}`}>
              <span className="min-w-0 flex-1">{n.label}</span><span className="text-xs tabular-nums text-zinc-500">{n.books.toLocaleString()}</span>
            </button>
            {field === n.code && n.children.length > 0 && (
              <ul className="ml-3 space-y-0.5 border-l border-zinc-200 pl-2 dark:border-zinc-700">
                {n.children.map((c) => (
                  <li key={c.code}><button type="button" aria-current={sub === c.code} onClick={() => onSub(c.code)}
                    className={`${rowButton} ${sub === c.code ? "bg-accent-600/10 font-medium text-accent-800 dark:text-accent-200" : ""}`}>
                    <span className="min-w-0 flex-1">{c.label}</span><span className="text-xs tabular-nums text-zinc-500">{c.books.toLocaleString()}</span></button></li>))}
              </ul>
            )}
          </li>
        ))}
      </ul>
      {onConcept && recent.length > 0 && (
        <div className="pt-3"><h3 className={cardTitle}>最近見た概念</h3>
          <ul className="flex flex-wrap gap-1.5">{recent.map((r) => <li key={r.id}><button type="button" className="min-h-11 rounded-xl border border-zinc-300 px-3 text-sm dark:border-zinc-700" onClick={() => onConcept(r.id)}>{r.name}</button></li>)}</ul></div>
      )}
    </nav>
  );
}

function BookRows({ items, onOpen }: { items: BookRow[]; onOpen: (b: BookRow) => void }) {
  return (
    <ul className="divide-y divide-zinc-100 dark:divide-zinc-800" data-testid="atlas-books">
      {items.map((b) => (
        <li key={b.pid}><button type="button" onClick={() => onOpen(b)} className="flex min-h-14 w-full items-center gap-2 px-3 py-2 text-left hover:bg-zinc-50 dark:hover:bg-zinc-800/60">
          <span className="min-w-0 flex-1"><span className="block break-words text-sm">{b.title}{b.volume ? ` ${b.volume}` : ""}</span><span className="block text-xs text-zinc-500">{authorsLine(b)}</span></span>
          <StageMark stage={b.stage} textStatus={b.text_status} /></button></li>
      ))}
    </ul>
  );
}

function FieldContents({ node, field, sub, view, onView, onConcept, onBook }: {
  node: FieldNode | null; field: string; sub: string; view: "concepts" | "books"; onView: (v: "concepts" | "books") => void; onConcept: (id: number, name: string) => void; onBook: (b: BookRow) => void;
}) {
  const concepts = useConcepts(field, sub, view === "concepts");
  const books = useFieldBooks(field, sub, view === "books");
  const q = view === "concepts" ? concepts : books;
  const rows = view === "concepts" ? concepts.data?.pages.flatMap((p) => p.concepts) ?? [] : [];
  const bookRows = view === "books" ? books.data?.pages.flatMap((p) => p.items) ?? [] : [];
  const sel = sub ? node?.children.find((c) => c.code === sub) ?? node : node;
  return (
    <section aria-label="分野の中身" data-testid="atlas-contents" className="space-y-3">
      <div>
        <h2 className="text-base font-semibold">{sel?.label ?? "分野"}</h2>
        {sel && <p className="text-xs tabular-nums text-zinc-500">本 {sel.books.toLocaleString()} 冊 · うち読める {sel.readable.toLocaleString()} 冊 · 概念 {sel.concepts.toLocaleString()}</p>}
        {sel?.desc && <p className="mt-1 text-xs leading-relaxed text-zinc-500">{sel.desc}</p>}
      </div>
      <SegmentedTabs value={view} onChange={onView} ariaLabel="分野の中身" tabs={[["concepts", "概念"], ["books", "本"]] as const} />
      {q.isLoading ? <Skeleton className="h-40" /> : q.isError ? <p className="text-sm text-zinc-500">読み込めませんでした。</p>
        : view === "concepts" ? (
          rows.length === 0 ? (
            <EmptyState actions={<button type="button" className={secondaryButtonClass} onClick={() => onView("books")}>本の一覧を見る</button>}>
              この分野の概念はまだありません。本文を読み込むと出てきます（いま {sel?.readable ?? 0} / {(sel?.books ?? 0).toLocaleString()} 冊）。</EmptyState>
          ) : (
            <ul className="divide-y divide-zinc-100 rounded-2xl border border-zinc-200 bg-white dark:divide-zinc-800 dark:border-zinc-800 dark:bg-zinc-900" data-testid="atlas-concepts">
              {[...rows].sort((a, b) => Number(a.basis === "extracted" && a.review_status !== "confirmed") - Number(b.basis === "extracted" && b.review_status !== "confirmed")).map((c) => (
                <li key={c.id}><button type="button" onClick={() => onConcept(c.id, c.name)} className="flex min-h-12 w-full items-center gap-2 px-3 py-2 text-left hover:bg-zinc-50 dark:hover:bg-zinc-800/60">
                  <span className="min-w-0 flex-1"><span className="block text-sm">{c.name}</span>{c.aliases.length > 0 && <span className="block truncate text-xs text-zinc-500">{c.aliases.slice(0, 3).join("・")}</span>}</span>
                  {c.basis === "extracted" && c.review_status !== "confirmed" && <Pill tone="amber">未確認</Pill>}
                  <span className="text-xs tabular-nums text-zinc-500">本 {c.books}</span></button></li>))}
            </ul>
          )
        ) : bookRows.length === 0 ? <EmptyState>この分野の本はまだありません。</EmptyState>
          : <div className="rounded-2xl border border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900"><BookRows items={bookRows} onOpen={onBook} /></div>}
      {q.hasNextPage && <button type="button" className={secondaryButtonClass} disabled={q.isFetchingNextPage} onClick={() => q.fetchNextPage()}>続きを読み込む</button>}
    </section>
  );
}

export function AtlasHome({ params, patch }: { params: URLSearchParams; patch: Patch }) {
  const expert = useExpert();
  const wide = useWide();
  const status = useAtlasStatus();
  const linked = status.data?.linked !== false && !status.isError;
  const total = status.data?.stages ? Object.values(status.data.stages).reduce((a, b) => a + b, 0) : 0;
  const tax = useTaxonomy(Boolean(status.data?.linked));
  const open = useQuery({ queryKey: ["news", "noesis-open"], queryFn: () => api<{ open_url?: string }>("/news/noesis/status"), staleTime: 300_000, retry: false });
  const nodes = tax.data?.nodes ?? [];
  const field = params.get("field") ?? (wide ? localStorage.getItem(FIELD_KEY) ?? "" : "");
  const sub = params.get("sub") ?? "";
  const conceptId = params.get("concept") ? Number(params.get("concept")) : null;
  const view = params.get("view") === "books" ? "books" : "concepts";
  const doc = params.get("doc") ?? "";
  const koma = params.get("koma") ? Number(params.get("koma")) : null;
  const bid = params.get("bid") ? Number(params.get("bid")) : null;
  const marks = useMemo<Box[]>(() => (params.get("ev") ?? "").split("~").map((s) => s.split(".").map(Number)).filter((a) => a.length === 4 && a.every(Number.isFinite)) as Box[], [params]);
  const [recent, setRecent] = useState<{ id: number; name: string }[]>(() => readJson(RECENT_KEY, []));
  const node = nodes.find((n) => n.code === field) ?? null;
  // 分野を覚える: 1280px は開いた時点で 3 列とも埋まる（前に見た分野。無ければ先頭）
  useEffect(() => { if (wide && !params.get("field") && nodes.length) { const f = nodes.find((n) => n.code === localStorage.getItem(FIELD_KEY)) ?? nodes[0]; patch({ field: f.code }, true); } }, [wide, nodes, params, patch]);
  const pickField = (c: string) => { try { localStorage.setItem(FIELD_KEY, c); } catch { /* 覚えられない端末はそのまま */ } patch({ field: c, sub: null, concept: null }); };
  const openConcept = (id: number, name?: string) => {
    if (name) { const next = [{ id, name }, ...recent.filter((r) => r.id !== id)].slice(0, 6); setRecent(next); try { localStorage.setItem(RECENT_KEY, JSON.stringify(next)); } catch { /* 同上 */ } }
    patch({ concept: String(id), doc: null, koma: null, ev: null });
  };
  const openBook = (pid: string, id?: number | null, k?: number | null, ev?: Box[]) => patch({ doc: `ndl:${pid}`, bid: id ? String(id) : null, koma: k ? String(k) : null, ev: ev?.length ? ev.slice(0, 20).map((b) => b.map(Math.round).join(".")).join("~") : null });

  // 本の詳細
  const m = NDL_REF.exec(doc);
  if (m) {
    return <BookDetail key={m[1]} pid={m[1]} bid={bid} koma={koma} marks={marks} onKoma={(k) => patch({ koma: k ? String(k) : null, ev: k === koma ? params.get("ev") : null }, true)}
      onBack={() => patch({ doc: null, bid: null, koma: null, ev: null })} onConcept={(id) => openConcept(id)} />;
  }

  if (status.isLoading) return <div className="space-y-3"><Skeleton className="h-11" /><Skeleton className="h-64" /></div>;
  if (!linked || isUnavailable(status.error) || status.data?.linked === false) {
    return (
      <EmptyState actions={<><button type="button" className={primaryButtonClass} onClick={() => status.refetch()}>接続を確かめる</button><a className={secondaryButtonClass} href="/settings/news">Noesis の設定</a></>}>
        Noesis につながっていません。体系は Noesis に置いています。
      </EmptyState>
    );
  }
  const s = status.data as AtlasStatus;
  if (total === 0 || (tax.isSuccess && nodes.every((n) => n.books === 0))) {
    const href = open.data?.open_url || "/settings/news";
    return (
      <div className="space-y-3">
        <StatusBand s={s} />
        <EmptyState actions={<a className={primaryButtonClass} href={href} target={open.data?.open_url ? "_blank" : undefined} rel="noreferrer">取り込みを始める</a>}>
          まだ本がありません。国立国会図書館の技術図書を取り込むと、分野ごとにたどれます。
        </EmptyState>
      </div>
    );
  }

  const level: "fields" | "contents" | "card" = conceptId !== null ? "card" : field ? "contents" : "fields";
  const fieldsPane = <FieldList nodes={nodes} field={field} sub={sub} onField={pickField} onSub={(c) => patch({ sub: c, concept: null })} recent={recent} onConcept={wide ? undefined : (id) => openConcept(id)} />;
  const contentsPane = field ? <FieldContents node={node} field={field} sub={sub} view={view} onView={(v) => patch({ view: v === "books" ? "books" : null }, true)}
    onConcept={openConcept} onBook={(b) => openBook(b.pid, b.id)} /> : null;
  const cardPane = conceptId !== null ? <ConceptCardView id={conceptId} onConcept={(id) => openConcept(id)} onBook={openBook} />
    : <p className="rounded-2xl border border-dashed border-zinc-300 p-6 text-sm text-zinc-500 dark:border-zinc-700">概念を選ぶと、定義と根拠・関係・扱う本がここに出ます。</p>;
  const crumbs = !wide && level !== "fields" ? (
    <div className="mb-2 flex flex-wrap items-center gap-1">
      {level === "contents" && <button type="button" className={linkButton} onClick={() => patch({ field: null, sub: null, concept: null })}><IconChevronLeft />分野</button>}
      {level === "card" && <button type="button" className={linkButton} onClick={() => patch({ concept: null })}><IconChevronLeft />{field ? node?.label ?? "分野" : "分野"}</button>}
    </div>
  ) : null;

  return (
    <div data-testid="atlas-home" data-level={level}>
      <StatusBand s={s} />
      <NameSearch patch={patch} />
      {crumbs}
      {wide ? (
        <div className="grid grid-cols-[232px_320px_minmax(0,1fr)] items-start gap-4">
          <div className="sticky top-4 max-h-[calc(100vh-2rem)] overflow-auto">{fieldsPane}</div>
          <div className="sticky top-4 max-h-[calc(100vh-2rem)] overflow-auto">{contentsPane}</div>
          <div>{cardPane}</div>
        </div>
      ) : level === "fields" ? fieldsPane : level === "contents" ? contentsPane : cardPane}
      {tax.isLoading && <Skeleton className="mt-3 h-24" />}
      <div className="mt-6"><ExpertHint items={["処理の列", "OCR の質", "作り直し", "負荷"]} /></div>
      {expert && s.stages && (
        <section aria-label="処理の状況" data-testid="atlas-expert" className={`${card} mt-3 space-y-1 text-sm`}>
          <h3 className={cardTitle}>処理の状況</h3>
          <p className="tabular-nums text-zinc-600 dark:text-zinc-300">{(["P0", "P1", "P2", "P3", "P4", "P5"] as const).map((p) => `${p} ${(s.stages?.[p] ?? 0).toLocaleString()}`).join(" · ")}</p>
          {s.today && <p className="text-xs tabular-nums text-zinc-500">NDL への通信 今日 {s.today.books} / {s.today.limit_books} 冊 · {s.today.mb} MB</p>}
          {s.triage && <p className="text-xs tabular-nums text-zinc-500">選別 {Object.entries(s.triage).map(([k, v]) => `${k} ${v}`).join(" · ")}</p>}
        </section>
      )}
    </div>
  );
}
