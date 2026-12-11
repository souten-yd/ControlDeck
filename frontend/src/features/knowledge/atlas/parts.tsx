/** 体系の小さな部品（設計 docs/design-knowledge-atlas.md §1.8・§2.1）: 段のしるし・出典の行・「読みやすく」の寄せ・状態の札。
 *  色は既存の名前だけ（accent・emerald・amber・zinc）。赤は破壊的な操作と重大なエラーだけ（ここでは使わない）。色だけで伝えず、必ず言葉を添える。 */
import type { ReactNode } from "react";
import { useExpert } from "../../../components/ExpertSwitch";
import type { BookRow, Claim, Stage } from "../../../api/atlas";

export const card = "rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-800 dark:bg-zinc-900";
export const cardTitle = "mb-2 text-xs font-semibold text-zinc-500";
export const rowButton = "flex min-h-11 w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-sm hover:bg-zinc-100 focus-visible:bg-zinc-100 dark:hover:bg-zinc-800 dark:focus-visible:bg-zinc-800";
export const linkButton = "inline-flex min-h-11 items-center rounded-xl px-3 text-sm text-accent-700 hover:bg-accent-600/10 dark:text-accent-300";

export const NDL_URL = (pid: string, koma?: number) => `https://dl.ndl.go.jp/pid/${pid}${koma ? `/1/${koma}` : ""}`;

type Level = "bib" | "read" | "know" | "deep" | "loading" | "nofull";
export const STAGE_WORD: Record<Level, { mark: string; word: string; hint: string }> = {
  bib: { mark: "▫▫▫", word: "書誌だけ", hint: "題名・著者・分類だけ。本文はこれから" },
  read: { mark: "▪▫▫", word: "読める", hint: "本文とページの画像を読める・言葉で探せる" },
  know: { mark: "▪▪▫", word: "知識あり", hint: "章の要約と概念つき" },
  deep: { mark: "▪▪▪", word: "深く読んだ", hint: "数式・図まで読み直し、ほかの本と照合済み" },
  loading: { mark: "▪▫▫", word: "読み込み中", hint: "いま読み込んでいる" },
  nofull: { mark: "┄┄┄", word: "本文なし", hint: "NDL が全文を出していない（書誌だけ使える）" },
};
const INNER: Record<Level, string> = { bib: "P0", read: "P1・P2", know: "P3", deep: "P4・P5", loading: "jobs が running", nofull: "no_fulltext" };

/** 本の段と本文の状態から、利用者の言葉の段を決める。 */
export function levelOf(stage: Stage | undefined, textStatus?: string): Level {
  if (textStatus === "no_fulltext" || textStatus === "rights_biblio_only") return "nofull";
  if (textStatus === "fetching") return "loading";
  switch (stage) {
    case "P1": case "P2": return "read";
    case "P3": return "know";
    case "P4": case "P5": return "deep";
    default: return "bib";
  }
}

/** 段のしるし。P の番号はエキスパートのときだけ添える。 */
export function StageMark({ stage, textStatus, className = "" }: { stage?: Stage; textStatus?: string; className?: string }) {
  const expert = useExpert();
  const level = levelOf(stage, textStatus);
  const s = STAGE_WORD[level];
  return (
    <span data-testid="stage-mark" data-stage={level} title={s.hint} className={`inline-flex shrink-0 items-center gap-1 whitespace-nowrap text-xs text-zinc-600 dark:text-zinc-300 ${className}`}>
      <span aria-hidden className="font-mono tracking-tighter text-accent-600 dark:text-accent-400">{s.mark}</span>
      <span>{s.word}</span>
      {expert && <span className="text-[10px] text-zinc-400">{stage ?? "P0"}</span>}
    </span>
  );
}
export const stageInner = (level: Level) => INNER[level];

export function Attribution({ pid, koma, className = "" }: { pid: string; koma?: number; className?: string }) {
  return (
    <p data-testid="attribution" className={`text-xs leading-relaxed text-zinc-500 dark:text-zinc-400 ${className}`}>
      {koma ? "出典: 国立国会図書館デジタルコレクション（編集・加工済み）· " : "出典: 国立国会図書館デジタルコレクション（編集・加工済み）。著作権の保護期間が満了した資料（パブリックドメイン・自由に利用できます）。 "}
      <a className="text-accent-700 underline underline-offset-2 dark:text-accent-300" href={NDL_URL(pid, koma)} target="_blank" rel="noreferrer">{koma ? "NDL でこのコマを見る ↗" : "NDL で原本を見る ↗"}</a>
    </p>
  );
}

export function Pill({ tone, children, testid }: { tone: "emerald" | "zinc" | "amber" | "accent"; children: ReactNode; testid?: string }) {
  const cls = {
    emerald: "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-500/10 dark:text-emerald-200",
    zinc: "border-zinc-300 bg-zinc-100 text-zinc-700 dark:border-zinc-600 dark:bg-zinc-800 dark:text-zinc-200",
    amber: "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-700 dark:bg-amber-500/10 dark:text-amber-200",
    accent: "border-accent-600/30 bg-accent-600/10 text-accent-800 dark:text-accent-200",
  }[tone];
  return <span data-testid={testid} className={`inline-flex min-h-6 items-center whitespace-nowrap rounded-lg border px-2 text-xs font-medium ${cls}`}>{children}</span>;
}

/** 概念の出どころの印（設計 §1.6 の 1）。 */
export function BasisPill({ basis, review }: { basis: string; review?: string }) {
  if (basis === "ndlsh") return <Pill tone="emerald">件名の典拠にある概念</Pill>;
  if (basis === "heading") return <Pill tone="zinc">本の見出しから</Pill>;
  if (review === "confirmed") return <Pill tone="emerald">確かめ済み</Pill>;
  return <Pill tone="amber">AI が抜き出した · 未確認</Pill>;
}

/** 知識の項目の状態の札（計画 §12.4）。outdated・disputed は警告つきで見せる。 */
export function claimNotice(c: Pick<Claim, "status" | "as_of" | "superseded_by" | "valid_to">): { tone: "amber" | "zinc" | "emerald"; label: string } | null {
  if (c.status === "outdated") return { tone: "amber", label: c.as_of ? `古い記述（${c.as_of} 年時点）` : c.valid_to ? `古い記述（${c.valid_to.slice(0, 4)} 年まで）` : "古い記述" };
  if (c.status === "disputed") return { tone: "amber", label: "現行と違う可能性" };
  if (c.status === "unverified") return { tone: "zinc", label: "未確認" };
  if (c.status === "confirmed") return { tone: "emerald", label: "確かめ済み" };
  return null;
}
export const REASON_LABEL: Record<string, string> = {
  legacy_unit: "古い単位の記述", superseded_standard: "改定された規格の記述", ocr_suspect: "読み取りの誤りの疑い", contradicted: "ほかの本と食い違う",
  wiki_mismatch: "百科事典の記述と合わない", rule: "規則による判定", human: "人の判断",
};
export const DECIDER_LABEL: Record<string, string> = { rule: "規則", verify: "検証", human: "人" };

export const TEXT_STATUS_NOTE: Record<string, string> = {
  no_fulltext: "この本の本文は、国立国会図書館が文字のデータを出していません。書誌だけ使えます。",
  rights_biblio_only: "この本は権利の都合で、書誌だけを持っています（本文は保存しません）。",
};

export const authorsLine = (b: Pick<BookRow, "authors" | "year">) => [b.authors?.slice(0, 2).join("・"), b.year ? `${b.year}` : ""].filter(Boolean).join(" · ");

/** 「読みやすく」: 画面で寄せ直さず、Noesis が返す text_norm を使う（検索の寄せと表を 2 つ持たない）。 */
export const GETA = "〓";
