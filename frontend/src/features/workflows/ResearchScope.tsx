/** 調べる範囲（公開範囲／全範囲）の確認のシートと、自動のロックの知らせ。
 *
 * 2026-11-29 利用者「検索時には調査対象を制限範囲（流出を許容）か、全範囲（流出を防止）の選択ができ、
 * 不用意に会話のロックを防ぐ仕組みを作って」。
 * - 公開範囲（既定）: ロックしていない会話。守るデータ（自分のアイデア・案件・規格）を知識の結果に含めない。外部の AI も使える。
 * - 全範囲: ロックした会話（秘密の印・解除できない）だけ。守るデータも調べ、ローカル LLM だけ・外部の調査なし。
 * ロックは戻せないので、全範囲を選んだときは必ずこのシートで「どの会話をロックするか」を選ばせる。
 * 先に置くのは金庫の会話（いまの会話をロックしない方）。違いは 2 つの小さな図（会話が 2 つになる／同じ会話が変わる）で見せる。
 * 動きは足していない（色の切り替えだけ）。
 */
import { createContext, useContext, type ReactNode } from "react";
import { BottomSheet, secondaryButtonClass } from "../../components/ui";
import { IconBranch, IconChat, IconChevronRight, IconLock } from "../../components/icons";

export type ResearchScope = "public" | "full";

/** 会話の調べる範囲と、ロックのシートを開く口。ロックの操作はこのシートだけから起こす（上の行の鍵・AI 設定・＋・回答の下の案内は、どれもここを開く） */
export const ResearchScopeContext = createContext<{
  locked: boolean; open: () => void;
  /** 「守る資料を除外」の印を出す回答（最新の回答だけ・件数が前より増えたときだけ。発言の object で照らす） */
  hiddenOn?: unknown;
} | null>(null);

/** 金庫の会話 → 元の会話（この端末で作った金庫だけ覚える。サーバーは分岐の元を持たない） */
const LS_VAULT = "cd-vault-source";
export const VAULT_TITLE = "🔒 金庫: ";
export function rememberVaultSource(vaultId: string, sourceId: string): void {
  try {
    const map = JSON.parse(localStorage.getItem(LS_VAULT) || "{}") as Record<string, string>;
    const entries = [...Object.entries(map).filter(([id]) => id !== vaultId), [vaultId, sourceId] as [string, string]].slice(-50);
    localStorage.setItem(LS_VAULT, JSON.stringify(Object.fromEntries(entries)));
  } catch { /* 覚えられなくても、題から元の会話を探す */ }
}
/** 元の会話の id。覚えが無ければ、題（「🔒 金庫: 元の題」）が合うロックしていない会話を探す。見つからなければ null */
export function vaultSource(vaultId: string, title: string, conversations: { id: string; title: string; confidential?: boolean }[] | undefined): string | null {
  if (!conversations) return null;
  let remembered = "";
  try { remembered = (JSON.parse(localStorage.getItem(LS_VAULT) || "{}") as Record<string, string>)[vaultId] ?? ""; } catch { /* 下の題で探す */ }
  if (remembered && conversations.some((c) => c.id === remembered)) return remembered;
  if (!title.startsWith(VAULT_TITLE)) return null;
  const source = title.slice(VAULT_TITLE.length);
  const found = conversations.filter((c) => c.id !== vaultId && !c.confidential && c.title === source);
  return found.length === 1 ? found[0].id : null;
}

/** 図の 1 こま（会話）。locked は琥珀（上の行の鍵・入力欄の鍵と同じ色）、faded は「この形ではなくなる」 */
function Conv({ label, note, locked, faded }: { label: string; note: string; locked?: boolean; faded?: boolean }) {
  return (
    <span className={`flex min-w-0 flex-1 flex-col items-center gap-0.5 rounded-xl border px-1.5 py-1.5 text-center ${
      locked ? "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200"
        : faded ? "border-dashed border-zinc-300 text-zinc-400 dark:border-zinc-600 dark:text-zinc-500"
          : "border-zinc-300 bg-white text-zinc-700 dark:border-zinc-600 dark:bg-zinc-900 dark:text-zinc-200"}`}>
      <span className="flex max-w-full items-center gap-1 text-[12px] font-semibold leading-4">
        {locked ? <IconLock aria-hidden className="shrink-0 text-[13px]" /> : <IconChat aria-hidden className="shrink-0 text-[13px]" />}
        <span className="truncate">{label}</span>
      </span>
      <span className="max-w-full truncate text-[10px] leading-3 opacity-80">{note}</span>
    </span>
  );
}

function Diagram({ kind }: { kind: "vault" | "lock" }) {
  return (
    <span aria-hidden data-scope-diagram={kind} className="flex w-full items-stretch gap-1.5">
      {kind === "vault"
        ? <Conv label="この会話" note="そのまま使える" />
        : <Conv label="この会話" note="いまの形" faded />}
      <span className="flex shrink-0 flex-col items-center justify-center gap-0.5 text-zinc-400 dark:text-zinc-500">
        {kind === "vault" ? <IconBranch className="rotate-90 text-[15px]" /> : <IconChevronRight className="text-[15px]" />}
        <span className="text-[9px] leading-none">{kind === "vault" ? "写す" : "変わる"}</span>
      </span>
      {kind === "vault"
        ? <Conv label="金庫の会話" note="全範囲・ロック" locked />
        : <Conv label="この会話" note="全範囲・戻せない" locked />}
    </span>
  );
}

function Choice({ kind, title, badge, children, disabled, onClick }: {
  kind: "vault" | "lock"; title: string; badge?: string; children: ReactNode; disabled?: boolean; onClick: () => void;
}) {
  return (
    <button type="button" data-scope-choice={kind} disabled={disabled} onClick={onClick}
      className={`flex w-full flex-col gap-2 rounded-2xl border p-3 text-left transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-500/50 disabled:opacity-50 ${
        kind === "vault"
          ? "border-accent-500/50 bg-accent-50/60 hover:bg-accent-50 dark:border-accent-500/40 dark:bg-accent-500/10 dark:hover:bg-accent-500/15"
          : "border-zinc-200 hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800/60"}`}>
      <Diagram kind={kind} />
      <span className="block min-w-0">
        <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
          <span className="text-sm font-semibold leading-5 text-zinc-900 dark:text-zinc-50">{title}</span>
          {badge && <span className="rounded-full bg-accent-600 px-1.5 py-px text-[10px] font-semibold leading-4 text-white">{badge}</span>}
        </span>
        <span className="mt-0.5 block text-xs leading-relaxed text-zinc-600 dark:text-zinc-300">{children}</span>
      </span>
    </button>
  );
}

/** 全範囲を選んだときの確認。
 *  canVault=false（まだ発言が無い・新しい会話）は分岐する元が無いので、ロックして始める 1 択にする。 */
export function ResearchScopeSheet({ canVault, vaultBlocked, busy, isNew, onVault, onLock, onClose }: {
  canVault: boolean;
  /** 金庫を今は作れない理由（回答の途中など）。空なら作れる */
  vaultBlocked?: string;
  busy?: boolean;
  /** まだ作られていない新しい会話（ロックして始めるだけ。失うものが無い） */
  isNew: boolean;
  onVault: () => void;
  onLock: () => void;
  onClose: () => void;
}) {
  return (
    <BottomSheet title="ロックして全範囲で調べる" onClose={onClose}>
      <div data-scope-sheet className="space-y-2.5">
        <p className="text-xs leading-relaxed text-zinc-600 dark:text-zinc-300">
          守るデータも調べます（ローカル LLM だけ）。
        </p>
        {canVault && (
          <Choice kind="vault" title="金庫の会話で調べる" badge="おすすめ" disabled={busy || !!vaultBlocked} onClick={onVault}>
            {vaultBlocked || "この会話はロックせず、写しへ移ります。"}
          </Choice>
        )}
        <Choice kind="lock" title={isNew ? "この会話をロックして始める" : "この会話をロックして全範囲で調べる"} disabled={busy} onClick={onLock}>
          <span className="font-medium text-amber-700 dark:text-amber-300">解除できません。</span>
          {isNew ? "最後までローカル LLM だけ。" : "外部の AI に戻せません。"}
        </Choice>
        <button type="button" data-scope-cancel onClick={onClose} className={`${secondaryButtonClass} w-full`}>
          やめる（公開範囲のまま）
        </button>
      </div>
    </BottomSheet>
  );
}

/** 自動でロックされた回の知らせ（応答の meta の auto_confidential）。なぜロックされたかだけを 1 行で残す。
 *  「ローカル LLM だけ」は上の帯が常に言っているので、ここでは繰り返さない（2026-11-29 利用者「しつこいので簡潔に」）。 */
export function AutoLockNotice({ reason }: { reason: string }) {
  return (
    <p data-auto-lock role="status" title={`${reason ? `${reason}。` : ""}解除できません`}
      className="inline-flex max-w-full items-center gap-1 rounded-full border border-amber-300/80 bg-amber-50 px-2 py-0.5 text-[11px] font-semibold leading-5 text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
      <IconLock aria-hidden className="shrink-0 text-[12px]" />
      <span className="truncate">守る資料を読んだので自動でロックしました</span>
    </p>
  );
}

/** ロックした会話の上の細い帯。金庫の会話なら元の会話へ戻れる（金庫は分岐なので、元の会話は公開範囲のまま残っている）。 */
export function LockedStrip({ vault, onBack }: { vault: boolean; onBack?: () => void }) {
  return (
    <div data-locked-strip={vault ? "vault" : "locked"}
      className="flex min-h-9 min-w-0 shrink-0 items-center gap-1.5 border-b border-amber-200/70 bg-amber-50/70 px-4 text-[11px] leading-4 text-amber-900 dark:border-amber-500/20 dark:bg-amber-500/[0.07] dark:text-amber-100">
      <IconLock aria-hidden className="shrink-0 text-[13px] text-amber-600 dark:text-amber-300" />
      <p className="min-w-0 flex-1 py-1">
        <span className="font-semibold">{vault ? "金庫の会話" : "ロックした会話"}</span>
        {/* 320px は「元の会話へ」と 1 行に並ぶ長さへ縮める（読み上げは同じ文） */}
        <span className="opacity-80">（全範囲・ローカル<span className="max-[359px]:sr-only"> LLM </span>だけ）</span>
      </p>
      {onBack && (
        <button type="button" data-vault-back onClick={onBack}
          className="-mr-2 flex min-h-11 shrink-0 items-center rounded-lg px-2 text-[12px] font-semibold text-amber-800 hover:bg-amber-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-500/50 dark:text-amber-200 dark:hover:bg-amber-500/15">
          元の会話へ
        </button>
      )}
    </div>
  );
}

/** 公開範囲で、守るデータを外した印（応答の meta の protected_hidden＝件数だけ。中身は届いていない）。
 *  灰色の 1 行。出す回答は呼ぶ側が 1 つに決める（hiddenOn）。ロックした会話・0 件では出さない。「全範囲で」はロックのシートを開くだけ。 */
export function HiddenProtectedNotice({ count, msg }: { count: number; msg: unknown }) {
  const scope = useContext(ResearchScopeContext);
  if (!scope || scope.locked || scope.hiddenOn !== msg || !(count > 0)) return null;
  return (
    <p data-protected-hidden role="note" className="flex min-w-0 items-center gap-1 px-1 text-[11px] leading-4 text-zinc-500 dark:text-zinc-400">
      <IconLock aria-hidden className="shrink-0 text-[12px]" />
      <span className="min-w-0 truncate" title="規格・アイデアの資料は、公開範囲なので使っていません">守る資料 {count} 件を除外</span>
      <button type="button" onClick={scope.open} aria-label="全範囲で調べる（ロックの仕方を選ぶ）"
        className="-my-3.5 flex min-h-11 shrink-0 items-center rounded-lg px-1.5 font-medium text-accent-700 underline-offset-2 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-500/50 dark:text-accent-300">
        全範囲で
      </button>
    </p>
  );
}

/** 外部への調査を止めて答えた回の印。ロックした会話（金庫を含む）では上の帯が常に言っているので、回答のたびには出さない
 *  （2026-11-29 利用者「ワーニング表示がしつこい」）。帯の無い所（ロックしていないのに止めた回）だけに残す。 */
export function OfflineAnswerNotice() {
  const scope = useContext(ResearchScopeContext);
  if (scope?.locked) return null;
  return (
    <p data-secret-notice role="status" className="text-[11px] text-zinc-500 dark:text-zinc-400">
      🔒 外部への調査は止めています（秘密の会話）
    </p>
  );
}
