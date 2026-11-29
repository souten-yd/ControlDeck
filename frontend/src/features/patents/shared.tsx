/** Patent 画面で共通に使う小物（入力の見た目・期限の印・段階の帯・エラー文）。 */
import type { ReactNode } from "react";
import { ApiError } from "../../api/client";
import type { Deadline } from "../../api/patents";
// 動きは Nexarch で決めた形を使い回す（明滅・ふわっと出す・線の流れ。動きを減らす設定では明滅とフェードだけ残る）
import "../commander/team-motion.css";

/** 幅を決めない入力欄（並べて使う select など）。`input` に w-28 などを足しても w-full が勝つので、幅を変えるときはこちら。 */
export const inputBase = "rounded-xl border border-zinc-300 bg-white px-3 py-2 text-base sm:text-sm dark:border-zinc-700 dark:bg-zinc-900";
export const input = `w-full ${inputBase}`;
export const card = "rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-800 dark:bg-zinc-900";
/** 文字だけの控えめな操作（「期限を開く」など）。高さは 44px。 */
export const textLink = "inline-flex min-h-11 items-center text-xs font-medium text-accent-700 hover:underline dark:text-accent-300";
/** 区画の中の小見出し。 */
export const subheading = "text-xs font-semibold text-zinc-500";

/** 外へ送る前の自動の検査で止められたときの詳細（理由・重なった部分・言い換えの案）。止められたのでなければ null。 */
export interface BlockedQuery { message: string; overlap: string; suggestion: string | null }
export function blockedOf(e: unknown): BlockedQuery | null {
  const d = e instanceof ApiError ? (e.detail as Partial<BlockedQuery> & { blocked?: boolean } | undefined) : undefined;
  return d && typeof d === "object" && d.blocked ? { message: String(d.message ?? ""), overlap: String(d.overlap ?? ""), suggestion: d.suggestion ?? null } : null;
}

export function errorText(e: unknown) {
  return e instanceof Error ? e.message : String(e);
}

/** 期限の近さ。over: 過ぎた / soon: 14 日以内 / near: 90 日以内 / far: それより先。
 *  色・並び・タイムラインの位置は、ここだけで決める（画面ごとに閾値を持たない）。 */
export type Urgency = "over" | "soon" | "near" | "far";
export const SOON_DAYS = 14;
export const NEAR_DAYS = 90;
export function urgencyOf(days: number): Urgency {
  return days < 0 ? "over" : days <= SOON_DAYS ? "soon" : days <= NEAR_DAYS ? "near" : "far";
}
/** 手を打つ必要があるか（過ぎた・14 日以内）。 */
export const needsAction = (days: number) => days <= SOON_DAYS;
export function daysText(days: number) {
  return days < 0 ? `${-days} 日超過` : `あと ${days} 日`;
}
/** 点・線の色（赤は使わない: 赤は破壊的操作と重大エラーだけ。期限は琥珀色で知らせる）。 */
export const URGENCY_DOT: Record<Urgency, string> = {
  over: "bg-amber-600", soon: "bg-amber-400", near: "bg-accent-500", far: "bg-zinc-400 dark:bg-zinc-500",
};
const URGENCY_CHIP: Record<Urgency, string> = {
  over: "bg-amber-600 text-white",
  soon: "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200",
  near: "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300",
  far: "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300",
};

/** 期限の印。過ぎた・14 日以内は琥珀色で、点が静かに明滅する（動きを減らす設定でも残す: 見落としを防ぐ意味のある動き）。 */
export function DeadlineChip({ days }: { days: number }) {
  const u = urgencyOf(days);
  return (
    <span className={`num inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-xs ${URGENCY_CHIP[u]}`}>
      {needsAction(days) && <span aria-hidden className={`cd-calm nx-breathe h-1.5 w-1.5 rounded-full ${u === "over" ? "bg-white" : "bg-amber-500"}`} />}
      {daysText(days)}
    </span>
  );
}

/** 近い順（過ぎたものが先頭）。 */
export function sortDeadlines<T extends Pick<Deadline, "days_left">>(list: T[]): T[] {
  return [...list].sort((a, b) => a.days_left - b.days_left);
}

/** 段階の帯。済んだ段は薄い色、いまの段は濃い色でやや長い。一覧のカードと案件のページで同じものを使う。
 *  labels を渡すと読み上げと title に段階名が入る。渡さないときは飾り（隣の文字が段階を伝える）。 */
export function StageTrack({ index, total, labels, className = "" }: { index: number; total: number; labels?: string[]; className?: string }) {
  return (
    <ol aria-label={labels ? "段階" : undefined} aria-hidden={labels ? undefined : true} className={`flex items-center gap-1 ${className}`}>
      {Array.from({ length: total }, (_, i) => (
        <li key={i} aria-current={labels && i === index ? "step" : undefined} title={labels ? `${i + 1}. ${labels[i]}` : undefined}
          className={`h-1.5 min-w-0 rounded-full ${i === index ? "flex-[2] bg-accent-600 dark:bg-accent-500" : "flex-1"} ${
            i < index ? "bg-accent-600/40 dark:bg-accent-500/40" : i > index ? "bg-zinc-200 dark:bg-zinc-800" : ""}`}>
          {labels && <span className="sr-only">{i + 1}. {labels[i]}{i === index ? "（いま）" : i < index ? "（済み）" : ""}</span>}
        </li>
      ))}
    </ol>
  );
}

export const STATUS_LABEL: Record<string, string> = {
  queued: "順番待ち", running: "作成中", succeeded: "完了", failed: "失敗", canceled: "取り消し", interrupted: "中断",
};

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="block text-xs font-medium text-zinc-500">{label}<div className="mt-1 text-sm font-normal text-zinc-900 dark:text-zinc-100">{children}</div></label>;
}
