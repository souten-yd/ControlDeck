/** NDL の本の詳細（設計 §2）。資料の詳細（LibraryDocument）の入口が、docRef が `ndl:<PID>`（または `k:books:ndl:<PID>`）のときここへ渡す。
 *  上から: 分類の札・題名・扱いの印・出典の行（常に出す）→「この本を深く読む」の 1 枚 → 読む（目次・ページ）／概要。
 *  書誌（目次）は Noesis に本 1 冊の口が無い間、一覧から開いたときだけ取れる。取れなくてもページの原文と画像は pid だけで読める。 */
import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { atlasApi, isUnavailable, useBook, useBookActions, type BookDetail as Book, type QueuePosition } from "../../../api/atlas";
import { useExpert } from "../../../components/ExpertSwitch";
import { IconChevronLeft } from "../../../components/icons";
import { primaryButtonClass, secondaryButtonClass, SegmentedTabs, Skeleton } from "../../../components/ui";
import { useAuth, useToasts } from "../../../stores";
import { BookPages } from "./BookPages";
import type { Box } from "./PageText";
import { Attribution, card, cardTitle, linkButton, NDL_URL, Pill, StageMark, STAGE_WORD, levelOf, TEXT_STATUS_NOTE } from "./parts";

export const NDL_REF = /^(?:k:books:)?ndl:(\d{1,12})$/;

/** 深く読む（設計 §1.9）。確認なしで列に入る（取り消せる・破壊的でない）。主ボタンはここの 1 個だけ。 */
function DeepRead({ pid, book }: { pid: string; book: Book | null }) {
  const can = useAuth((s) => s.can);
  const show = useToasts((s) => s.show);
  const acts = useBookActions(pid);
  const [queued, setQueued] = useState<QueuePosition | null>(null);
  const level = levelOf(book?.stage, book?.text_status);
  const verdict = book?.triage?.verdict;
  const edit = can("workflows.edit");
  const fail = (e: unknown) => show(isUnavailable(e) ? "Noesis につながっていません。" : "列に入れられませんでした。", "error");
  const press = () => acts.on.mutate(undefined, { onSuccess: (r) => { setQueued(r); show("深く読む列に入れました"); }, onError: fail });
  const cancel = () => acts.off.mutate(undefined, { onSuccess: () => setQueued(null), onError: fail });
  let text = "", button: React.ReactNode = null;
  if (level === "nofull") {
    text = TEXT_STATUS_NOTE[book?.text_status ?? ""] ?? TEXT_STATUS_NOTE.no_fulltext;
    button = <a className={secondaryButtonClass} href={NDL_URL(pid)} target="_blank" rel="noreferrer">NDL の画面で読む ↗</a>;
  } else if (queued) {
    text = `深く読む順番待ち${queued.position ? ` · ${queued.position} 番目` : ""}（PC が空いた時間に、数式・図とほかの本との照合まで進めます）`;
    button = edit ? <button type="button" className={secondaryButtonClass} disabled={acts.off.isPending} onClick={cancel}>取り消す</button> : null;
  } else if (verdict === "hold" || verdict === "exclude") {
    text = `選別で「${verdict === "hold" ? "保留" : "取り込まない"}」${book?.triage?.reason ? `（${book.triage.reason}）` : ""}。取り込むと概念の抽出まで進めます。`;
    button = edit ? <button type="button" className={primaryButtonClass} disabled={acts.include.isPending}
      onClick={() => acts.include.mutate(undefined, { onSuccess: () => show("取り込む流れに戻しました"), onError: fail })}>取り込む</button> : null;
  } else if (level === "deep") {
    text = "数式・図まで読み直してあります。";
  } else if (level === "bib" || level === "loading") {
    text = level === "loading" ? "いま本文を読み込んでいます。" : "書誌だけ。本文はまだ取っていません。";
    button = edit && level === "bib" ? <button type="button" className={primaryButtonClass} disabled={acts.on.isPending} onClick={press}>この本を先に読み込む</button> : null;
  } else {
    text = "本文と概念まで読み込み済み。数式と図はまだ文字にしていません。";
    button = edit ? <button type="button" className={primaryButtonClass} disabled={acts.on.isPending} onClick={press}>この本を深く読む</button> : null;
  }
  return (
    <section aria-label="読み込みの段" data-testid="deep-read" className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-2xl border border-zinc-200 px-3 py-2 dark:border-zinc-800">
      <div className="flex min-w-0 flex-1 basis-60 flex-wrap items-center gap-x-2 gap-y-1">
        <StageMark stage={book?.stage} textStatus={book?.text_status} />
        <p className="min-w-0 text-sm leading-snug text-zinc-700 dark:text-zinc-300" data-testid="deep-read-text">{text}</p>
      </div>
      {button}
    </section>
  );
}

function Toc({ book, pid, onOpen }: { book: Book; pid: string; onOpen: (k: number) => void }) {
  const expert = useExpert();
  const [sections, setSections] = useState(false);
  const rows = useMemo(() => book.toc.filter((t) => expert && sections ? true : t.level <= 2), [book.toc, expert, sections]);
  if (!book.toc.length) return null;       // 目次が無い本（見出しが取れなかった）は札ごと出さない
  return (
    <section aria-label="目次" data-testid="book-toc" className={card}>
      <div className="flex items-center justify-between gap-2"><h3 className={cardTitle}>目次</h3>
        {expert && <label className="flex min-h-11 items-center gap-2 text-xs text-zinc-600 dark:text-zinc-300"><input type="checkbox" checked={sections} onChange={(e) => setSections(e.target.checked)} />節も表示する</label>}</div>
      <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
        {rows.map((t, i) => (
          <li key={`${t.koma}-${i}`}>
            <button type="button" onClick={() => onOpen(t.koma)} style={{ paddingLeft: t.level > 1 ? 12 + (t.level - 1) * 12 : 12 }}
              className="flex min-h-11 w-full items-center gap-2 rounded-lg pr-2 text-left text-sm hover:bg-zinc-50 dark:hover:bg-zinc-800/60">
              <span className="min-w-0 flex-1 break-words">{t.title}</span>
              <span className="shrink-0 text-xs tabular-nums text-zinc-500">コマ {t.koma}</span>
              <span aria-hidden className="shrink-0 text-xs text-accent-700 dark:text-accent-300">読む ›</span>
            </button>
          </li>
        ))}
      </ul>
      <span className="sr-only">{pid}</span>
    </section>
  );
}

export function BookDetail({ pid, bid, koma, marks, onKoma, onBack, onConcept }: {
  pid: string; bid?: number | null; koma: number | null; marks?: Box[]; onKoma: (k: number | null) => void; onBack: () => void; onConcept: (id: number) => void;
}) {
  const expert = useExpert();
  const { data: book, isLoading, error } = useBook(pid, bid);
  const [tab, setTab] = useState<"read" | "info">("read");
  const [sub, setSub] = useState<"toc" | "page">(koma ? "page" : "toc");
  useEffect(() => { if (koma) { setSub("page"); setTab("read"); } }, [koma]);
  const concepts = useQuery({ queryKey: ["atlas", "book-concepts", pid], queryFn: () => atlasApi.bookConcepts(pid), enabled: tab === "info", retry: false });
  const detail: Book | null = book ?? null;
  const readable = !detail || levelOf(detail.stage, detail.text_status) !== "nofull" && (detail.stage ?? "P0") !== "P0";
  const total = detail?.koma_count ?? 0;
  const title = detail?.title || `NDL ${pid}`;
  const hasToc = Boolean(detail?.toc?.length);
  return (
    <div className="space-y-3" data-testid="book-detail">
      <button type="button" onClick={onBack} className="-ml-2 inline-flex min-h-11 items-center gap-1 rounded-xl px-2 text-sm text-accent-700 hover:bg-accent-600/10 dark:text-accent-300"><IconChevronLeft />戻る</button>
      <header className="space-y-2">
        <div className="flex flex-wrap items-center gap-2"><Pill tone="accent">本</Pill><span className="text-xs tabular-nums text-zinc-500">NDL {pid}</span></div>
        {isLoading ? <Skeleton className="h-8" /> : <h2 className="text-lg font-semibold leading-snug" data-testid="book-title">{title}{detail?.volume ? ` ${detail.volume}` : ""}</h2>}
        {detail && <p className="text-sm text-zinc-600 dark:text-zinc-300">{[detail.authors?.join("・"), detail.publisher, detail.year].filter(Boolean).join(" · ")}</p>}
        <Pill tone="emerald" testid="doc-handling">公開の資料 · AI に使える</Pill>
        <Attribution pid={pid} />
      </header>
      {Boolean(error) && !isUnavailable(error) && <p className="text-xs text-zinc-500">この本の書誌と目次は、一覧から開くと出ます（ページの原文と画像は読めます）。</p>}
      {isUnavailable(error) && <p className="rounded-xl border border-dashed border-zinc-300 px-3 py-2 text-sm text-zinc-500 dark:border-zinc-700">Noesis につながっていません。体系は Noesis に置いています。</p>}
      <DeepRead pid={pid} book={detail} />
      <SegmentedTabs className="max-w-md" value={tab === "info" ? "info" : hasToc ? sub : "page"} ariaLabel="本の区画"
        onChange={(v) => { if (v === "info") setTab("info"); else { setTab("read"); setSub(v); } }}
        tabs={(hasToc ? [["toc", "目次"], ["page", "ページ"], ["info", "概要"]] : [["page", "ページ"], ["info", "概要"]]) as ReadonlyArray<readonly ["toc" | "page" | "info", string]>} />
      {tab === "read" ? (
        !readable ? (
          <p className={`${card} text-sm`} data-testid="no-text">{TEXT_STATUS_NOTE[detail?.text_status ?? ""] ?? "本文はまだ取っていません。"}{" "}
            <a className="text-accent-700 underline dark:text-accent-300" href={NDL_URL(pid)} target="_blank" rel="noreferrer">NDL の画面で読む ↗</a></p>
        ) : (
          <div className="space-y-3">
            {sub === "toc" && detail && hasToc ? <Toc book={detail} pid={pid} onOpen={(k) => { onKoma(k); setSub("page"); }} />
              : <BookPages pid={pid} koma={koma ?? 1} total={total} marks={marks} onKoma={(k) => onKoma(k)} />}
          </div>
        )
      ) : (
        <section aria-label="概要" className={`${card} space-y-3`} data-testid="book-info">
          <div><h3 className={cardTitle}>この本の概念</h3>
            {concepts.isLoading ? <Skeleton className="h-8" /> : concepts.data?.concepts.length ? (
              <ul className="flex flex-wrap gap-1.5">{concepts.data.concepts.slice(0, 40).map((c) => (
                <li key={c.id}><button type="button" onClick={() => onConcept(c.id)} className="min-h-11 rounded-xl border border-zinc-300 px-3 text-sm hover:border-accent-600 dark:border-zinc-700">{c.name}<span className="ml-1 text-xs tabular-nums text-zinc-500">{c.mentions}</span></button></li>))}</ul>
            ) : <p className="text-sm text-zinc-500">この本の概念はまだありません。本文を読み込むと出てきます。</p>}</div>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
            {detail?.year ? <><dt className="text-zinc-500">発行</dt><dd>{detail.year}</dd></> : null}
            {total ? <><dt className="text-zinc-500">コマの数</dt><dd className="tabular-nums">{total}</dd></> : null}
            {detail?.rights ? <><dt className="text-zinc-500">権利</dt><dd>{detail.rights}</dd></> : null}
            {expert && detail?.ndc ? <><dt className="text-zinc-500">NDC</dt><dd className="tabular-nums">{detail.ndc}</dd></> : null}
            {expert && <><dt className="text-zinc-500">参照</dt><dd className="tabular-nums">books · ndl:{pid}</dd></>}
            {expert && detail?.stage ? <><dt className="text-zinc-500">段</dt><dd>{detail.stage}（{STAGE_WORD[levelOf(detail.stage, detail.text_status)].word}）</dd></> : null}
            {expert && detail?.ocr?.conf_mean != null ? <><dt className="text-zinc-500">OCR</dt><dd className="tabular-nums">CONF 平均 {detail.ocr.conf_mean.toFixed(2)}{detail.ocr.geta_ratio != null ? ` · 〓 の率 ${(detail.ocr.geta_ratio * 100).toFixed(1)}%` : ""}</dd></> : null}
          </dl>
          <a className={linkButton} href={NDL_URL(pid)} target="_blank" rel="noreferrer">NDL で原本を見る ↗</a>
        </section>
      )}
    </div>
  );
}
