/** 文書の詳細（Knowledge の「資料」の中で、一覧と入れ替えて全幅で見る）。
 *
 *  上から: 番号と題名 → 要約 → 特許なら「課題・解決手段・効果」「独立請求項」「書誌」、規格なら「適用範囲」「書誌」
 *  → 元の PDF のページと軽量な原本の見比べ → 図と表の一覧 → 本文 → 関係する文書。
 *  データがまだ無い項目のカードは出さない（要約だけは「まだありません」と知らせる）。
 *  取り出しの出どころ・座標・置き場所などはエキスパートの中。AI の分析・知識マップは既存の文書シートを開いて使う。 */
import { useEffect, useState } from "react";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { knowledgeApi, AI_USE_LABEL, RELATION_LABEL, type DocumentDetail, type DocumentFigure, type DocumentTable } from "../../../api/knowledge";
import { useExpert } from "../../../components/ExpertSwitch";
import { IconChevronLeft } from "../../../components/icons";
import { Skeleton } from "../../../components/ui";
import { DocTranslate } from "../DocTranslate";
import { FullTranslate } from "../FullTranslate";
import { useAuth } from "../../../stores";
import { DocMenu, detailGroup } from "./DeleteDocs";
import { DocumentSheet } from "../DocumentSheet";
import { RebuildView } from "../RebuildView";
import { CitedBy, ResearchSection } from "./ResearchView";
import { CategoryBadge, SectionBadge, StatusBadge, SECTION_NAME } from "./parts";
import { BookChapters } from "./BookChapters";
import { JobProgress } from "../JobProgress";
import { RefreshStages } from "../RefreshStages";

type Meta = Record<string, unknown>;
const str = (v: unknown): string => (typeof v === "string" ? v.trim() : "");
const list = (v: unknown): string[] => (typeof v === "string" ? [v] : Array.isArray(v) ? v : [])
  .map((x) => (typeof x === "string" ? x : x && typeof x === "object" && typeof (x as Meta).code === "string" ? (x as Meta).code as string : ""))
  .map((x) => x.trim()).filter(Boolean);
const obj = (v: unknown): Meta => (v && typeof v === "object" && !Array.isArray(v) ? v as Meta : {});
const FROM_LABEL: Record<string, string> = { page: "公報ページから", llm: "ローカル LLM が本文から" };
const card = "rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-800 dark:bg-zinc-900";
const heading = "mb-2 text-xs font-semibold text-zinc-500";
const link = "inline-flex min-h-11 items-center rounded-xl px-3 text-sm text-accent-700 hover:bg-accent-600/10 dark:text-accent-300";

interface Claim { n: number; independent: boolean; text: string }

/** meta の約束の形を読む。まだ無い項目は、今ある書誌（meta.biblio・meta.standard・識別子）で補う（一覧の API と同じ補い方）。 */
function read(doc: DocumentDetail) {
  const m = doc.meta ?? {};
  const biblio = obj(m.biblio), std = obj(m.standard), from = obj(m._from);
  const shard = doc.ref.split(":")[0];
  const patentId = doc.identifiers.find((i) => i.scheme === "patent");
  const bk = obj(m.book);
  const category = ["patent", "standard", "paper", "book", "general", "research"].includes(str(m.category)) ? str(m.category)
    : doc.collection_kind === "book" || Object.keys(bk).length > 0 ? "book"
    : shard === "standards" ? "standard" : shard === "patents" && (patentId || m.biblio || m.pub_number) ? "patent" : "general";
  const number = category === "patent" ? str(m.pub_number) || patentId?.raw || patentId?.value || ""
    : category === "standard" ? str(m.doc_number) || str(std.designation) || doc.identifiers.find((i) => i.scheme === "standard")?.raw || ""
    : category === "book" ? str(bk.isbn) : "";
  let title = (category === "book" ? str(bk.title) : "") || str(m.title) || str(biblio.title) || str(std.title) || doc.title;
  if (number && title.startsWith(number)) title = title.slice(number.length).replace(/^[\s　:：-]+/, "") || title;
  const codes = [...list(m.cpc), ...list(m.ipc), ...list(biblio.ipc)];
  const section = (str(m.section) || codes[0] || "").slice(0, 1).toUpperCase();
  const claims: Claim[] = (Array.isArray(m.claims) ? m.claims : []).map((c) => obj(c))
    .map((c) => ({ n: Number(c.n ?? c.no) || 0, independent: Boolean(c.independent), text: str(c.text) }))
    .map((c) => ({ ...c, text: c.text.replace(new RegExp(`^${c.n}\\s*[.．)]\\s*`), "") })).filter((c) => c.text);   // 札に番号を出すので、文頭の「1. 」は外す
  const independentNumbers = new Set((Array.isArray(m.independent_claims) ? m.independent_claims : []).map(Number));
  const source = typeof m.source === "string" ? { name: m.source, url: "" } : { name: str(obj(m.source).name) || str(obj(m.source).id), url: str(obj(m.source).url) };
  return {
    category, number, title, titleJa: str(m.title_ja), section: SECTION_NAME[section] ? section : "",
    summary: str(m.summary), summaryModel: str(m.summary_model), summaryAt: m.summary_at,
    problem: str(m.problem), solution: str(m.solution), effects: str(m.effects),
    claims, independent: claims.filter((c) => c.independent || independentNumbers.has(c.n)),
    assignees: list(m.assignees).length ? list(m.assignees) : list(biblio.applicants),
    inventors: list(m.inventors).length ? list(m.inventors) : list(biblio.inventors),
    cpc: list(m.cpc), ipc: list(m.ipc).length ? list(m.ipc) : list(biblio.ipc),
    pubDate: str(m.pub_date) || str(biblio.publication_date), appDate: str(m.app_date) || str(biblio.filing_date),
    priorityDate: str(m.priority_date) || str(biblio.priority_date), appNumber: str(m.app_number), country: str(m.country) || str(biblio.country),
    legalStatus: str(m.legal_status), citations: list(m.citations).length, citedBy: list(m.cited_by).length, family: list(m.family).length,
    authors: list(bk.authors), bookYear: typeof bk.year === "number" ? String(bk.year) : "", bookEdition: str(bk.edition), doi: str(bk.doi),
    bookFrom: obj(bk._from),
    publisher: str(m.publisher) || str(bk.publisher), revision: str(m.revision) || str(std.edition), issueDate: str(m.issue_date),
    status: str(m.status) || str(std.status), distribution: str(m.distribution), scope: str(m.scope), source,
    from: (key: string) => FROM_LABEL[str(from[key]) || str(m[`${key}_from`])] ?? "",
  };
}

export function LibraryDocument({ docRef, onBack, onOpen }: { docRef: string; onBack: () => void; onOpen: (ref: string) => void }) {
  const expert = useExpert();
  const canDelete = useAuth((s) => s.can)("workflows.edit");
  const [sheet, setSheet] = useState(false);
  const qc = useQueryClient();
  const [frontJob, setFrontJob] = useState<string | null>(null);
  const [frontError, setFrontError] = useState("");
  const canRefresh = useAuth((s) => s.can)("settings.manage");
  const [rereadOpen, setRereadOpen] = useState(false);       // この本を読み直す（段を選ぶ欄）
  const [rereadJob, setRereadJob] = useState<string | null>(null);
  const { data: doc, isLoading, isError } = useQuery({ queryKey: ["knowledge-doc", docRef], queryFn: () => knowledgeApi.document(docRef) });
  const info = doc ? read(doc) : null;
  // 同じ公報の、ほかの文書（公開のページと手元の PDF）。一覧では 1 件にまとめているので、ここで出どころを並べる
  const { data: copies } = useQuery({ queryKey: ["knowledge-doc-copies", docRef], queryFn: () => knowledgeApi.copies(docRef), staleTime: 60_000 });
  useEffect(() => { window.scrollTo({ top: 0 }); document.querySelector("main")?.scrollTo?.({ top: 0 }); }, [docRef]);
  const back = (
    <button type="button" onClick={onBack} className="-ml-2 inline-flex min-h-11 items-center gap-1 rounded-xl px-2 text-sm text-accent-700 hover:bg-accent-600/10 dark:text-accent-300">
      <IconChevronLeft />一覧へ
    </button>
  );
  if (isError) return <div>{back}<p className="mt-4 text-sm text-zinc-500">文書を開けませんでした（消されたか、参照が違います）。</p></div>;
  if (isLoading || !doc || !info) return <div className="space-y-3">{back}<Skeleton className="h-24" /><Skeleton className="h-40" /></div>;
  const original = doc.assets.find((a) => a.role === "original");
  const pso: [string, string, string][] = ([["課題", info.problem, "problem"], ["解決手段", info.solution, "solution"], ["効果", info.effects, "effects"]] as [string, string, string][]).filter(([, text]) => text);
  return (
    <article data-testid="library-document" className="space-y-4">
      {back}
      <header className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <CategoryBadge category={info.category} />
          {info.category === "patent" && info.section && <SectionBadge section={info.section} withName />}
          {info.category !== "book" && info.publisher && <span className="rounded-md bg-sky-100 px-1.5 py-0.5 text-[11px] font-bold text-sky-800 dark:bg-sky-500/20 dark:text-sky-200">{info.publisher}</span>}
          {info.number && <span className="num font-mono text-sm text-zinc-700 dark:text-zinc-200">{info.number}</span>}
          {info.category === "standard" && <StatusBadge status={info.status} />}
        </div>
        <h2 className="text-xl font-semibold leading-snug tracking-tight [overflow-wrap:anywhere]">{info.titleJa || info.title}</h2>
        {info.titleJa && info.title && info.titleJa !== info.title && <p className="text-sm text-zinc-500 [overflow-wrap:anywhere]">{info.title}</p>}
        <p className="text-xs text-zinc-500">
          {[info.category === "book" ? info.authors.slice(0, 3).join("、") : info.assignees.slice(0, 3).join("、"),
            info.category === "book" && info.publisher, info.category === "book" && info.bookYear && `${info.bookYear} 年`, info.pubDate && `公開 ${info.pubDate}`, info.revision && `版 ${info.revision}`, info.issueDate && `発行 ${info.issueDate}`].filter(Boolean).join(" · ")}
        </p>
        <div className="-ml-3 flex flex-wrap items-center">
          {original && <a className={link} href={original.url} target="_blank" rel="noreferrer">原本の PDF</a>}
          {(doc.url || info.source.url) && <a className={link} href={doc.url || info.source.url} target="_blank" rel="noreferrer">元のページ</a>}
          <button type="button" className={link} onClick={() => setSheet(true)}>分析・知識マップ</button>
          {info.category === "book" && canDelete && !frontJob && (info.authors.length === 0 || !info.publisher || !info.bookYear) && (
            <button type="button" className={link} data-testid="book-front" onClick={() => { setFrontError(""); knowledgeApi.bookFront([docRef]).then((r) => setFrontJob(r.job_id)).catch((e) => setFrontError(e instanceof Error ? e.message : String(e))); }}>本の情報を補う</button>
          )}
          {info.category === "book" && canRefresh && original && !rereadJob && (
            <button type="button" className={link} data-testid="book-reread" aria-expanded={rereadOpen} onClick={() => setRereadOpen((v) => !v)}>この本を読み直す</button>
          )}
          {canDelete && <DocMenu docRef={docRef} group={detailGroup(docRef, `${info.number} ${info.titleJa || info.title}`.trim(), copies?.copies)} onDeleted={onBack} />}
        </div>
      </header>

      {rereadOpen && !rereadJob && (
        <section className={card} data-testid="book-reread-panel">
          <h3 className={heading}>この本を読み直す</h3>
          <RefreshStages refs={[docRef]} onStarted={(id) => { setRereadJob(id); setRereadOpen(false); }} startLabel="この本の古い段を読み直す" />
        </section>
      )}
      {rereadJob && (
        <JobProgress jobId={rereadJob} onFinished={(job) => {
          setRereadJob(null);
          void qc.invalidateQueries({ queryKey: ["knowledge-doc"] }); void qc.invalidateQueries({ queryKey: ["knowledge-chapters", docRef] });
          void qc.invalidateQueries({ queryKey: ["knowledge-figures"] }); void qc.invalidateQueries({ queryKey: ["knowledge-tables"] });
          void qc.invalidateQueries({ queryKey: ["knowledge-layout"] }); void qc.invalidateQueries({ queryKey: ["knowledge-rebuilt"] });
          if (job.status !== "succeeded") setFrontError(job.error || "読み直しに失敗しました");
          const moved = (job.result?.moved ?? {}) as Record<string, string>;
          if (moved[docRef]) onOpen(moved[docRef]);                 // 読み直しで文書の参照が変わったときは新しい方を開く
        }} />
      )}
      {frontJob && (
        <JobProgress jobId={frontJob} onFinished={(job) => {
          setFrontJob(null);
          if (job.status === "succeeded") { void qc.invalidateQueries({ queryKey: ["knowledge-doc", docRef] }); void qc.invalidateQueries({ queryKey: ["knowledge-library"] }); }
          else setFrontError(job.error || "本の情報を補えませんでした");
        }} />
      )}
      {frontError && <p role="alert" className="text-sm text-red-600 dark:text-red-400">{frontError}</p>}

      {copies?.copies && copies.copies.length > 1 && (
        <section className={card} data-testid="doc-copies">
          <h3 className={heading}>同じ公報の文書（出どころ）</h3>
          <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
            {copies.copies.map((c) => (
              <li key={c.ref}>
                <button type="button" disabled={c.ref === doc.ref} onClick={() => onOpen(c.ref)} aria-current={c.ref === doc.ref ? "true" : undefined}
                  className="flex min-h-11 w-full flex-wrap items-center gap-x-2 gap-y-0.5 py-1.5 text-left text-sm enabled:hover:bg-zinc-50 dark:enabled:hover:bg-zinc-800/50">
                  <span className="num font-mono text-xs text-zinc-700 dark:text-zinc-200">{c.number || "番号なし"}</span>
                  <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${c.protected ? "bg-amber-100 text-amber-800 dark:bg-amber-500/20 dark:text-amber-200" : "bg-emerald-100 text-emerald-800 dark:bg-emerald-500/20 dark:text-emerald-200"}`}>{c.protected ? "守る資料" : "公開"}</span>
                  <span className="text-xs text-zinc-500">{c.has_original ? "手元の PDF" : "公報のページ"}{expert ? ` · ${c.collection} · ${c.ref}` : ""}</span>
                  <span className="ml-auto text-xs text-zinc-400">{c.ref === doc.ref ? "表示中" : "開く ›"}</span>
                </button>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-[11px] leading-relaxed text-zinc-500">文書は別のままです。守る資料の扱い（ローカルの AI だけ・外へ出さない）は変わりません。</p>
        </section>
      )}

      {info.category === "research" && <ResearchSection docRef={doc.ref} onOpen={onOpen} />}
      <CitedBy docRef={doc.ref} onOpen={onOpen} />

      {info.category !== "research" && (
      <section className={card} data-testid="doc-summary">
        <h3 className={heading}>要約</h3>
        {info.summary ? <p className="text-sm leading-relaxed [overflow-wrap:anywhere]">{info.summary}</p>
          : <p className="text-sm text-zinc-400">要約はまだありません。</p>}
        {expert && Boolean(info.summary) && Boolean(info.summaryModel || info.summaryAt) && (
          <p className="num mt-2 text-[11px] text-zinc-400">{[info.summaryModel, formatWhen(info.summaryAt)].filter(Boolean).join(" · ")}</p>
        )}
      </section>
      )}

      {pso.length > 0 && (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-3" data-testid="doc-pso">
          {pso.map(([label, text, key]) => (
            <section key={key} className={card}>
              <h3 className={heading}>{label}</h3>
              <p className="text-sm leading-relaxed [overflow-wrap:anywhere]">{text}</p>
              {expert && info.from(key) && <p className="mt-2 text-[11px] text-zinc-400">{info.from(key)}</p>}
            </section>
          ))}
        </div>
      )}
      {info.scope && (
        <section className={card} data-testid="doc-scope">
          <h3 className={heading}>適用範囲</h3>
          <p className="text-sm leading-relaxed [overflow-wrap:anywhere]">{info.scope}</p>
          {expert && info.from("scope") && <p className="mt-2 text-[11px] text-zinc-400">{info.from("scope")}</p>}
        </section>
      )}
      {info.claims.length > 0 && <Claims claims={info.claims} independent={info.independent} />}
      <Facts doc={doc} info={info} expert={expert} />

      {info.category === "book" && <BookChapters docRef={doc.ref} hasOriginal={Boolean(original)} expert={expert} />}
      <RebuildView key={doc.ref} docRef={doc.ref} hasOriginal={Boolean(original)} showInfo={expert} zoomable className={card} />
      <FiguresAndTables docRef={doc.ref} expert={expert} isBook={info.category === "book"} />

      <DocTranslate doc={doc} />
      <FullTranslate docRef={doc.ref} />
      {doc.text ? <BodyText doc={doc} /> : (
        <p className="text-sm text-zinc-500">本文は保存していません（利用条件により番号と題名だけ。本文は手元の正規の 1 部で読んでください）。</p>
      )}
      {doc.related.length > 0 && (
        <section className={card}>
          <h3 className={heading}>関係する文書</h3>
          <ul>
            {doc.related.map((r) => (
              <li key={r.ref}>
                <button type="button" onClick={() => onOpen(r.ref)} className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2 text-left text-sm hover:bg-zinc-100 dark:hover:bg-zinc-800">
                  <span className="min-w-0 flex-1 truncate">{r.title}</span>
                  <span className="shrink-0 text-xs text-zinc-500">{RELATION_LABEL[r.relation] ?? r.relation}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {sheet && <DocumentSheet docRef={doc.ref} onClose={() => setSheet(false)} detailLink={false} />}
    </article>
  );
}

/** 本文。詳細は冒頭（20,000 字）しか持たないので、続きは範囲で取る（60,000 字ずつ）。章ごとに読むなら本の「章ごとに読む」が早い。 */
function BodyText({ doc }: { doc: DocumentDetail }) {
  const [more, setMore] = useState<string[]>([]);
  const [next, setNext] = useState<number | null>(doc.text_truncated ? doc.text.length : null);
  const [busy, setBusy] = useState(false);
  const total = doc.text_chars ?? doc.text.length;
  const load = async () => {
    if (next == null) return;
    setBusy(true);
    try { const r = await knowledgeApi.textRange(doc.ref, next); setMore((m) => [...m, r.text]); setNext(r.next); } finally { setBusy(false); }
  };
  return (
    <details className={card} data-testid="doc-body">
      <summary className="flex min-h-11 cursor-pointer items-center text-sm font-medium">本文を読む<span className="num ml-2 text-xs font-normal text-zinc-500">{total.toLocaleString()} 文字</span></summary>
      <pre className="mt-2 max-h-[70vh] overflow-auto whitespace-pre-wrap rounded-xl bg-zinc-50 p-3 text-xs leading-relaxed dark:bg-zinc-800/50">{doc.text + more.join("")}</pre>
      {next != null && <button type="button" data-testid="body-more" disabled={busy} onClick={() => void load()}
        className="mt-2 min-h-11 w-full rounded-lg border border-zinc-300 text-sm hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:hover:bg-zinc-800">続きを読む（{(doc.text.length + more.join("").length).toLocaleString()} / {total.toLocaleString()} 文字）</button>}
    </details>
  );
}

function formatWhen(value: unknown): string {
  if (typeof value === "number") return new Date(value * 1000).toLocaleString("ja-JP");
  return typeof value === "string" ? value : "";
}

function Claims({ claims, independent }: { claims: Claim[]; independent: Claim[] }) {
  const [all, setAll] = useState(false);
  const shown = all || independent.length === 0 ? claims : independent;
  return (
    <section className={card} data-testid="doc-claims">
      <h3 className={heading}>{all || independent.length === 0 ? "請求項" : "独立請求項"}<span className="num ml-2 font-normal">全 {claims.length} 項{independent.length > 0 && ` · 独立 ${independent.length} 項`}</span></h3>
      <ol className="space-y-3">
        {shown.map((c) => <ClaimText key={c.n} claim={c} />)}
      </ol>
      {independent.length > 0 && independent.length < claims.length && (
        <button type="button" className="mt-2 min-h-11 text-xs text-accent-700 dark:text-accent-300" onClick={() => setAll(!all)}>{all ? "独立請求項だけにする" : "従属項も含めて全部を見る"}</button>
      )}
    </section>
  );
}

function ClaimText({ claim }: { claim: Claim }) {
  const [open, setOpen] = useState(false);
  const long = claim.text.length > 320;
  return (
    <li className="text-sm leading-relaxed">
      <span className={`num mr-2 rounded px-1.5 py-0.5 text-[11px] font-semibold ${claim.independent ? "bg-accent-600/15 text-accent-700 dark:text-accent-300" : "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300"}`}>請求項 {claim.n}</span>
      <span className="whitespace-pre-wrap [overflow-wrap:anywhere]">{open || !long ? claim.text : `${claim.text.slice(0, 320)}…`}</span>
      {long && <button type="button" className="ml-1 text-xs text-accent-700 dark:text-accent-300" onClick={() => setOpen(!open)}>{open ? "たたむ" : "続きを読む"}</button>}
    </li>
  );
}

function Facts({ doc, info, expert }: { doc: DocumentDetail; info: ReturnType<typeof read>; expert: boolean }) {
  const chips = (items: string[]) => items.length > 0 && (
    <span className="flex flex-wrap gap-1.5">{items.map((x) => <span key={x} className="rounded-lg bg-zinc-100 px-2 py-0.5 text-xs dark:bg-zinc-800">{x}</span>)}</span>
  );
  const rows: [string, React.ReactNode][] = ([
    ["著者", info.category === "book" ? chips(info.authors) : ""], ["出版年", info.bookYear], ["ISBN", info.category === "book" ? info.number : ""],
    ["発行元", info.publisher], ["番号", info.category === "standard" ? info.number : ""], ["版", info.revision], ["発行日", info.issueDate],
    ["状態", info.category === "standard" && info.status && info.status !== "unknown" ? <StatusBadge status={info.status} /> : ""],
    ["配布区分", info.distribution && `${info.distribution}${info.distribution === "A" ? "（公開）" : ""}`],
    ["出願人", chips(info.assignees)], ["発明者", chips(info.inventors)],
    ["公開日", info.category === "patent" ? info.pubDate : ""], ["出願日", info.appDate], ["優先日", info.priorityDate], ["出願番号", info.appNumber],
    ["CPC", chips(info.cpc)], [info.cpc.length ? "IPC" : "分類", chips(info.ipc)], ["法的状態", info.legalStatus],
    ["AI の利用", info.category === "standard" ? AI_USE_LABEL[doc.ai_use] ?? "" : ""],
  ] as [string, React.ReactNode][]).filter(([, v]) => Boolean(v));
  const detail: [string, React.ReactNode][] = expert ? ([
    ["書誌の出どころ（本）", info.category === "book" ? Object.entries(info.bookFrom).filter(([k]) => k !== "all").map(([k, v]) => `${k}: ${String(v)}`).join(" · ") : ""],
    ["DOI", info.doi], ["版（本）", info.bookEdition],
    ["引用・被引用", info.citations || info.citedBy ? `引用 ${info.citations} · 被引用 ${info.citedBy}` : ""], ["ファミリー", info.family ? `${info.family} 件` : ""],
    ["取得元", info.source.name], ["書誌の出どころ", info.from("assignees") || info.from("cpc")],
    ["番号（識別子）", doc.identifiers.map((i) => i.raw || i.value).join("、")],
    ["置き場所", doc.collection], ["扱い", `${doc.sensitivity === "public" ? "公開" : "機密（クラウドの AI へ出さない）"} · ${AI_USE_LABEL[doc.ai_use] ?? doc.ai_use}`],
    ["参照", <span className="font-mono">{doc.ref}</span>],
  ] as [string, React.ReactNode][]).filter(([, v]) => Boolean(v)) : [];
  if (rows.length + detail.length === 0) return null;
  return (
    <section className={card} data-testid="doc-facts">
      <h3 className={heading}>書誌</h3>
      <dl className="grid grid-cols-[5.5rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm md:grid-cols-[7rem_minmax(0,1fr)]">
        {[...rows, ...detail].map(([label, value]) => (
          <div key={label} className="contents"><dt className="pt-0.5 text-xs text-zinc-500">{label}</dt><dd className="min-w-0 [overflow-wrap:anywhere]">{value}</dd></div>
        ))}
      </dl>
    </section>
  );
}

const PAGE_SIZE = 60;      // 図・表を 1 回に取る件数（1,400 ページの本は図が 2,700 件・表が 200 件。全部を描くと重い）

function FiguresAndTables({ docRef, expert, isBook }: { docRef: string; expert: boolean; isBook: boolean }) {
  const [chapter, setChapter] = useState<number | null>(null);        // 章で絞る（本だけ）
  const chapters = useQuery({ queryKey: ["knowledge-chapters", docRef], queryFn: () => knowledgeApi.chapters(docRef), enabled: isBook, staleTime: 60_000 });
  const top = chapters.data?.chapters.length ? Math.min(...chapters.data.chapters.map((c) => c.level)) : 1;
  const topChapters = (chapters.data?.chapters ?? []).filter((c) => c.level === top && c.first != null);
  const sel = topChapters.find((c) => c.i === chapter);
  const range = sel ? { page_from: sel.first ?? undefined, page_to: sel.last ?? undefined } : {};
  const figures = useInfiniteQuery({
    queryKey: ["knowledge-figures", docRef, sel?.i ?? 0], initialPageParam: 0,
    queryFn: ({ pageParam }) => knowledgeApi.figures(docRef, { ...range, offset: pageParam, limit: PAGE_SIZE }),
    getNextPageParam: (last, all) => { const n = all.reduce((a, p) => a + (p.figures?.length ?? 0), 0); return n < (last.total ?? 0) ? n : undefined; },
  });
  const tables = useInfiniteQuery({
    queryKey: ["knowledge-tables", docRef, sel?.i ?? 0], initialPageParam: 0,
    queryFn: ({ pageParam }) => knowledgeApi.tables(docRef, { ...range, offset: pageParam, limit: 20 }),
    getNextPageParam: (last, all) => { const n = all.reduce((a, p) => a + (p.tables?.length ?? 0), 0); return n < (last.total ?? 0) ? n : undefined; },
  });
  const [zoom, setZoom] = useState<DocumentFigure | null>(null);
  const figs = (figures.data?.pages ?? []).flatMap((p) => p.figures ?? []).filter((f) => f.url);
  const tabs = (tables.data?.pages ?? []).flatMap((p) => p.tables ?? []);
  const figTotal = figures.data?.pages[0]?.total ?? figs.length;
  const tabTotal = tables.data?.pages[0]?.total ?? tabs.length;
  useEffect(() => {
    if (!zoom) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setZoom(null); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [zoom]);
  if (figs.length === 0 && tabs.length === 0 && !sel) return null;
  return (
    <section className={card} data-testid="doc-figures-tables">
      {topChapters.length > 0 && (
        <label className="mb-3 flex flex-wrap items-center gap-2 text-xs text-zinc-500">章で絞る
          <select aria-label="図・表を章で絞る" value={chapter ?? ""} onChange={(e) => setChapter(e.target.value ? Number(e.target.value) : null)}
            className="min-h-11 min-w-0 max-w-full flex-1 rounded-lg border border-zinc-300 bg-transparent px-2 text-sm dark:border-zinc-700">
            <option value="">全部</option>
            {topChapters.map((c) => <option key={c.i} value={c.i}>{c.title.slice(0, 60)}</option>)}
          </select>
        </label>
      )}
      {figs.length > 0 && (
        <>
          <h3 className={heading}>図<span className="num ml-2 font-normal" data-testid="fig-count">{figs.length} / {figTotal} 点</span></h3>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-6">
            {figs.map((f) => (
              <button key={f.id} type="button" onClick={() => setZoom(f)} aria-label={`図を拡大（p.${f.page}${f.caption ? ` ${f.caption}` : ""}）`}
                className="overflow-hidden rounded-xl border border-zinc-200 bg-white text-left dark:border-zinc-700">
                <img src={f.url ?? ""} alt="" loading="lazy" decoding="async" className="aspect-[4/3] w-full bg-white object-contain" />
                <span className="block truncate px-2 py-1 text-[11px] text-zinc-500 dark:bg-zinc-900">p.{f.page}{f.caption ? ` · ${f.caption}` : ""}</span>
                {expert && <span className="num block truncate px-2 pb-1 text-[10px] text-zinc-400 dark:bg-zinc-900">{f.kind} · [{f.bbox.map((n) => Math.round(n)).join(", ")}]</span>}
              </button>
            ))}
          </div>
          {figures.hasNextPage && <button type="button" data-testid="fig-more" disabled={figures.isFetchingNextPage} onClick={() => void figures.fetchNextPage()}
            className="mt-2 min-h-11 w-full rounded-lg border border-zinc-300 text-sm hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:hover:bg-zinc-800">さらに図を見る（残り {figTotal - figs.length} 点）</button>}
        </>
      )}
      {tabs.length > 0 && (
        <>
          <h3 className={`${heading} ${figs.length > 0 ? "mt-4" : ""}`}>表<span className="num ml-2 font-normal" data-testid="tab-count">{tabs.length} / {tabTotal} 点</span></h3>
          <div className="space-y-2">{tabs.map((t, i) => <TableBlock key={t.id} docRef={docRef} table={t} index={i + 1} expert={expert} />)}</div>
          {tables.hasNextPage && <button type="button" data-testid="tab-more" disabled={tables.isFetchingNextPage} onClick={() => void tables.fetchNextPage()}
            className="mt-2 min-h-11 w-full rounded-lg border border-zinc-300 text-sm hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:hover:bg-zinc-800">さらに表を見る（残り {tabTotal - tabs.length} 点）</button>}
        </>
      )}
      {figs.length === 0 && tabs.length === 0 && <p className="text-sm text-zinc-500">この章に図・表はありません。</p>}
      {zoom && (
        <div role="dialog" aria-label="図の拡大" className="fixed inset-0 z-[80] grid place-items-center bg-black/80 p-3" onClick={() => setZoom(null)}>
          <img src={zoom.url ?? ""} alt={zoom.caption || `p.${zoom.page} の図`} className="max-h-full max-w-full rounded-lg bg-white object-contain" />
        </div>
      )}
    </section>
  );
}

function TableBlock({ docRef, table, index, expert }: { docRef: string; table: DocumentTable; index: number; expert: boolean }) {
  const cols = Math.max(0, ...table.rows.map((r) => r.length));
  return (
    <details className="rounded-xl bg-zinc-50 px-3 dark:bg-zinc-800/50">
      <summary className="flex min-h-11 cursor-pointer items-center gap-2 text-sm">
        <span className="font-medium">表 {index}</span>
        <span className="num text-xs text-zinc-500">p.{table.page} · {table.rows.length} 行 × {cols} 列</span>
        {expert && <span className="num ml-auto hidden truncate text-[10px] text-zinc-400 sm:block">{table.id} · [{table.bbox.map((n) => Math.round(n)).join(", ")}]</span>}
      </summary>
      <div className="overflow-x-auto pb-3">
        <table className="w-full border-collapse text-xs">
          <tbody>
            {table.rows.map((row, r) => (
              <tr key={r} className={r === 0 ? "font-semibold" : ""}>
                {row.map((cell, c) => <td key={c} className="border border-zinc-200 px-2 py-1 align-top dark:border-zinc-700">{String(cell ?? "")}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
        <a className="mt-2 inline-block text-xs text-accent-700 dark:text-accent-300" href={knowledgeApi.tableCsvUrl(docRef, table.id)} download={`table-${index}.csv`}>CSV で保存</a>
      </div>
    </details>
  );
}
