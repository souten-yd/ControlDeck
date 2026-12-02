/** 「資料 → 知識 → アイデア」の 3 段の画面（/knowledge/flow）と、その入口。
 *  段の名前・順番・絵はここだけで決め、Patent と Knowledge の入口・3 段の画面の上の帯が同じものを使う。 */
import type { SVGProps } from "react";
import { Link } from "react-router-dom";
import { IconBookOpen, IconChevronRight, IconFile, IconSparkle } from "../../components/icons";

export type FlowStage = "source" | "knowledge" | "idea";
export const FLOW_PATH = "/knowledge/flow";
export const FLOW_STAGES: ReadonlyArray<{ id: FlowStage; label: string; hint: string; Icon: (p: SVGProps<SVGSVGElement>) => JSX.Element }> = [
  { id: "source", label: "資料", hint: "公報・論文・規格を探す", Icon: IconFile },
  { id: "knowledge", label: "知識", hint: "資料から抜き出した課題・原理・効果", Icon: IconBookOpen },
  { id: "idea", label: "アイデア", hint: "知識を根拠に、自分の言葉で書く", Icon: IconSparkle },
];

/** 入口のカード。3 つの段を小さな絵でつないで見せる。
 *  compact: 1 行の細い帯（Knowledge の中。検索や一覧が主役の画面で、案内が場所を取りすぎないように）。 */
export function FlowEntry({ className = "", compact = false }: { className?: string; compact?: boolean }) {
  if (compact) {
    return (
      <Link to={FLOW_PATH} aria-label="資料から知識、アイデアへ進む画面を開く"
        className={`group flex min-h-11 items-center gap-2 rounded-xl border border-zinc-200 px-3 text-xs text-zinc-600 transition-colors hover:border-zinc-400 dark:border-zinc-800 dark:text-zinc-300 dark:hover:border-zinc-600 ${className}`}>
        <span aria-hidden className="flex shrink-0 items-center gap-1 text-sm text-accent-700 dark:text-accent-300">
          {FLOW_STAGES.map(({ id, Icon }) => <Icon key={id} />)}
        </span>
        <span className="min-w-0 flex-1 truncate"><span className="font-medium text-zinc-800 dark:text-zinc-100">資料 → 知識 → アイデア</span><span className="hidden min-[380px]:inline">　知識を根拠にアイデアをまとめる</span></span>
        <IconChevronRight aria-hidden className="shrink-0 text-zinc-400 transition-transform group-hover:translate-x-0.5" />
      </Link>
    );
  }
  return (
    <Link to={FLOW_PATH} aria-label="資料から知識、アイデアへ進む画面を開く"
      className={`group flex min-h-16 items-center gap-3 rounded-2xl border border-accent-600/25 bg-accent-600/5 p-3 transition-colors hover:border-accent-600/50 hover:bg-accent-600/10 ${className}`}>
      <span aria-hidden className="flex shrink-0 items-center text-accent-700 dark:text-accent-300">
        {FLOW_STAGES.map(({ id, Icon }, i) => (
          <span key={id} className="flex items-center">
            {i > 0 && <span className="h-px w-1.5 bg-accent-600/40 min-[380px]:w-4" />}
            <span className="grid h-7 w-7 place-items-center min-[380px]:h-8 min-[380px]:w-8 rounded-full bg-white shadow-sm ring-1 ring-accent-600/20 dark:bg-zinc-900"><Icon /></span>
          </span>
        ))}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-semibold">資料 → 知識 → アイデア</span>
        <span className="block text-xs leading-relaxed text-zinc-500">調べた資料の知識を根拠に、発明のアイデアをまとめます</span>
      </span>
      <IconChevronRight aria-hidden className="hidden shrink-0 text-zinc-400 transition-transform group-hover:translate-x-0.5 min-[380px]:block" />
    </Link>
  );
}
