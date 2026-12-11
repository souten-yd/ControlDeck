/** 概念の札（設計 §1.6）: 見出し → 定義（根拠つき）→ 知識の項目（状態の札）→ 関係 → 時代 → この概念を扱う本。
 *  知識の状態（計画 §12.4）: outdated・disputed は警告の札つきで見せる。wrong は既定で隠し、「隠した項目 n 件」で理由つきで開く。
 *  定義の文は AI がまとめたもの。「 」の中は本の文字のまま（原文）で、現代語の引用を並べる。 */
import { useState } from "react";
import { useConcept, useConceptBooks, type BookRow, type Claim, type ConceptCard, type Relation } from "../../../api/atlas";
import { useExpert } from "../../../components/ExpertSwitch";
import { Skeleton } from "../../../components/ui";
import type { Box } from "./PageText";
import { BasisPill, card, cardTitle, claimNotice, DECIDER_LABEL, linkButton, Pill, REASON_LABEL, StageMark } from "./parts";

type OpenBook = (pid: string, id?: number | null, koma?: number | null, ev?: Box[]) => void;

/** 根拠の引用: 現代語（読みやすい文）と原文（「 」・本の文字のまま）。 */
function Quote({ quote, modern }: { quote: string; modern: string }) {
  if (!quote && !modern) return null;
  return (
    <blockquote className="space-y-1 border-l-2 border-zinc-300 pl-3 text-sm dark:border-zinc-600" data-testid="quote">
      {modern && <p><span className="mr-1 text-xs text-zinc-500">現代語</span>「{modern}」</p>}
      {quote && <p className="text-zinc-600 dark:text-zinc-300"><span className="mr-1 text-xs text-zinc-500">原文</span>「{quote}」</p>}
    </blockquote>
  );
}

const refPage = (ref: string): { pid: string; koma: number } | null => { const m = /(\d{5,})\D+(\d{1,5})/.exec(ref || ""); return m ? { pid: m[1], koma: Number(m[2]) } : null; };

function ClaimView({ c, onBook }: { c: Claim; onBook: OpenBook }) {
  const expert = useExpert();
  const notice = claimNotice(c);
  const ev = c.evidences.find((e) => e.kind === "quote");
  const where = ev ? refPage(ev.ref) : null;
  const opposed = c.evidences.filter((e) => e.stance === "contradict");
  return (
    <li data-testid="claim" data-status={c.status} className={`space-y-1.5 rounded-xl border p-3 ${c.hidden ? "border-dashed border-zinc-300 opacity-80 dark:border-zinc-600" : "border-zinc-200 dark:border-zinc-700"}`}>
      <div className="flex flex-wrap items-center gap-1.5">
        {c.hidden && <Pill tone="zinc">隠した項目</Pill>}
        {notice && c.status !== "confirmed" && <Pill tone={notice.tone} testid="claim-notice">{notice.label}</Pill>}
        {c.status === "confirmed" && <Pill tone="emerald">確かめ済み</Pill>}
        {c.status === "outdated" && c.superseded_by && <span className="text-xs text-zinc-500">新しい項目: {c.superseded_by}</span>}
      </div>
      <p className="text-sm leading-relaxed">{c.text}</p>
      {ev && <Quote quote={ev.quote} modern={ev.quote_modern} />}
      {opposed.length > 0 && <p className="text-xs text-amber-800 dark:text-amber-200">異なる記述: {opposed.map((e) => e.quote_modern || e.quote).filter(Boolean).slice(0, 2).join(" ／ ") || "ほかの本と食い違います"}</p>}
      <div className="flex flex-wrap items-center gap-x-3 text-xs text-zinc-500">
        <span>『{c.book}』{c.as_of ? ` ${c.as_of}` : ""}</span>
        {where && <button type="button" className={linkButton} onClick={() => onBook(where.pid, null, where.koma)}>ページを開く ›</button>}
        {c.hidden && <span data-testid="hidden-reason">理由: {REASON_LABEL[c.reason] ?? c.reason}{c.decided_by ? `（${DECIDER_LABEL[c.decided_by] ?? c.decided_by}）` : ""}{c.note ? ` · ${c.note}` : ""}</span>}
        {expert && <span className="tabular-nums">確かさ {c.confidence.toFixed(2)} · 根拠 {c.evidence_count} · 独立の本 {c.independent_book_count}</span>}
      </div>
    </li>
  );
}

function Relations({ title, rows, onConcept, expert }: { title: string; rows: Relation[]; onConcept: (id: number) => void; expert: boolean }) {
  const shown = rows.filter((r) => expert || r.status === "confirmed");
  if (!shown.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5"><span className="w-10 shrink-0 text-xs text-zinc-500">{title}</span>
      {shown.map((r) => <button key={`${title}${r.id}`} type="button" onClick={() => onConcept(r.id)} title={r.status !== "confirmed" ? "未確認の関係" : undefined}
        className={`min-h-11 rounded-xl border px-3 text-sm hover:border-accent-600 ${r.status === "confirmed" ? "border-zinc-300 dark:border-zinc-700" : "border-dashed border-zinc-400 text-zinc-600 dark:text-zinc-300"}`}>{r.name}</button>)}
    </div>
  );
}

function EraBars({ rows, value, onPick }: { rows: { decade: number; books: number }[]; value: number | null; onPick: (d: number | null) => void }) {
  const max = Math.max(1, ...rows.map((r) => r.books));
  return (
    <ul className="flex items-end gap-1.5 overflow-x-auto pb-1" aria-label="年代ごとの本の数" data-testid="era-bars">
      {rows.map((r) => (
        <li key={r.decade} className="shrink-0">
          <button type="button" aria-pressed={value === r.decade} onClick={() => onPick(value === r.decade ? null : r.decade)} className="flex min-h-11 w-11 flex-col items-center justify-end gap-0.5">
            <span className="text-xs tabular-nums">{r.books}</span>
            <span aria-hidden className={`w-6 rounded-t ${value === r.decade ? "bg-accent-700" : "bg-accent-600/60"}`} style={{ height: Math.max(4, Math.round((r.books / max) * 48)) }} />
            <span className="text-[10px] tabular-nums text-zinc-500">{r.decade}</span>
          </button>
        </li>))}
    </ul>
  );
}

function BooksOf({ card: c, onBook }: { card: ConceptCard; onBook: OpenBook }) {
  const [decade, setDecade] = useState<number | null>(null);
  const [all, setAll] = useState(false);
  const q = useConceptBooks(c.id, decade, true);
  const rows: BookRow[] = q.data?.pages.flatMap((p) => p.items) ?? [];
  const total = q.data?.pages[0]?.total ?? c.books;
  const shown = all ? rows : rows.slice(0, 5);
  return (
    <>
      {c.timeline.length > 0 && <section aria-label="時代" className={card}><h3 className={cardTitle}>時代</h3><EraBars rows={c.timeline} value={decade} onPick={setDecade} /></section>}
      <section aria-label="この概念を扱う本" data-testid="concept-books" className={card}>
        <h3 className={cardTitle}>この概念を扱う本{decade !== null && `（${decade} 年代）`}</h3>
        {q.isLoading ? <Skeleton className="h-24" /> : rows.length === 0 ? <p className="text-sm text-zinc-500">この概念を扱う本はまだありません。</p> : (
          <ol className="divide-y divide-zinc-100 dark:divide-zinc-800">
            {shown.map((b, i) => (
              <li key={b.pid}><button type="button" onClick={() => onBook(b.pid, b.id)} className="flex min-h-14 w-full items-center gap-2 px-1 py-2 text-left hover:bg-zinc-50 dark:hover:bg-zinc-800/60">
                <span className="w-5 shrink-0 text-xs tabular-nums text-zinc-500">{i + 1}</span>
                <span className="min-w-0 flex-1"><span className="block break-words text-sm">{b.title}</span><span className="block text-xs text-zinc-500">{[b.year, b.reason ? `記述 ${b.reason.mentions} か所` : ""].filter(Boolean).join(" · ")}</span></span>
                <StageMark stage={b.stage} textStatus={b.text_status} /></button></li>))}
          </ol>
        )}
        {!all && (rows.length > 5 || q.hasNextPage) && <button type="button" className={linkButton} onClick={() => setAll(true)}>{total} 冊すべてを見る</button>}
        {all && q.hasNextPage && <button type="button" className={linkButton} disabled={q.isFetchingNextPage} onClick={() => q.fetchNextPage()}>続きを読み込む</button>}
      </section>
    </>
  );
}

export function ConceptCardView({ id, onConcept, onBook }: { id: number; onConcept: (id: number) => void; onBook: OpenBook }) {
  const expert = useExpert();
  const [hidden, setHidden] = useState(false);
  const { data: c, isLoading, isError } = useConcept(id, hidden);
  if (isLoading && !c) return <div className="space-y-3"><Skeleton className="h-24" /><Skeleton className="h-40" /></div>;
  if (isError || !c) return <p className="text-sm text-zinc-500">この概念を開けませんでした。</p>;
  const defs = c.claims.filter((x) => x.kind === "definition");
  const rest = c.claims.filter((x) => x.kind !== "definition");
  const hasRel = [...c.parents, ...c.children, ...c.related].some((r) => r.status === "confirmed");
  const unconfirmed = [...c.parents, ...c.children, ...c.related].filter((r) => r.status !== "confirmed").length;
  return (
    <article className="space-y-3" data-testid="concept-card" aria-label={c.name}>
      <header className={`${card} space-y-1.5`}>
        <div className="flex flex-wrap items-center gap-1.5"><BasisPill basis={c.basis} review={c.mentions.some((m) => m.review_status === "confirmed") ? "confirmed" : "pending"} />
          {c.fields.slice(0, 2).map((f) => <span key={f.code} className="text-xs text-zinc-500">{f.label || f.code}</span>)}</div>
        <h2 className="text-lg font-semibold">{c.name}</h2>
        {c.aliases.length > 0 && <p className="text-xs text-zinc-500">昔の書き方: {c.aliases.slice(0, 5).join("・")}</p>}
        {expert && <p className="text-xs tabular-nums text-zinc-500">id {c.id} · 結び {c.mentions.length} · 本 {c.books}</p>}
      </header>

      {(defs.length > 0 || c.definitions.length > 0) && (
        <section aria-label="定義" data-testid="concept-definitions" className={`${card} space-y-2`}>
          <h3 className={cardTitle}>定義</h3>
          {defs.length > 0 ? <ul className="space-y-2">{defs.map((d) => <ClaimView key={d.id} c={d} onBook={onBook} />)}</ul> : (
            <ul className="space-y-3">{c.definitions.slice(0, 3).map((d, i) => (
              <li key={i} className="space-y-1.5"><Quote quote={d.quote} modern={d.quote_modern} />
                <div className="flex flex-wrap items-center gap-x-3 text-xs text-zinc-500"><span>{d.title ? `『${d.title}』` : ""}{d.year ?? ""}{d.koma ? ` · コマ ${d.koma}` : ""}{d.heading ? ` · ${d.heading}` : ""}</span>
                  {d.pid && d.koma && <button type="button" className={linkButton} onClick={() => onBook(d.pid as string, null, d.koma, (d.lines ?? []) as Box[])}>ページを開く ›</button>}</div></li>))}</ul>
          )}
          <p className="text-xs leading-relaxed text-zinc-500">上の文は AI がまとめたものです。「 」の中は本の文字のまま（読み取りの誤りを含むことがあります）。</p>
        </section>
      )}

      {(rest.length > 0 || c.hidden_claims > 0) && (
        <section aria-label="知識の項目" data-testid="concept-claims" className={`${card} space-y-2`}>
          <h3 className={cardTitle}>知識の項目</h3>
          {rest.length > 0 && <ul className="space-y-2">{rest.map((x) => <ClaimView key={x.id} c={x} onBook={onBook} />)}</ul>}
          {c.hidden_claims > 0 && <button type="button" aria-pressed={hidden} onClick={() => setHidden((v) => !v)} className={linkButton} data-testid="hidden-toggle">{hidden ? "隠した項目を閉じる" : `隠した項目 ${c.hidden_claims} 件`}</button>}
        </section>
      )}

      <section aria-label="関係" className={`${card} space-y-1`}>
        <h3 className={cardTitle}>関係</h3>
        {hasRel || (expert && unconfirmed > 0) ? <>
          <Relations title="上位" rows={c.parents} onConcept={onConcept} expert={expert} />
          <Relations title="下位" rows={c.children} onConcept={onConcept} expert={expert} />
          <Relations title="関連" rows={c.related} onConcept={onConcept} expert={expert} />
          <p className="pt-1 text-xs text-zinc-500">2 冊以上の本に根拠がある関係だけを出しています。{expert && "点線は未確認の関係です。"}</p></>
          : <p className="text-sm text-zinc-500">確かめた関係はまだありません。</p>}
      </section>
      <BooksOf card={c} onBook={onBook} />
    </article>
  );
}
