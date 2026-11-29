/** エキスパートの切り替え（この端末に覚える・既定は切）。Nexarch・Models・Settings で同じ 1 つの値を使う。
 *
 * UI の決まり（2026-11-27 利用者）: 不要な表示は隠し、必要ならエキスパートで開く。切のときに出すのは
 * 毎回使う操作と、要対応・危険の印だけ。細かい設定・内部の状態・履歴・数値はエキスパートの中へ。
 * 2026-11-29: Models と Settings からも切り替えられるよう、Nexarch の部品からここへ移した（保存先のキーは同じ）。 */
import { useSyncExternalStore, type ReactNode } from "react";

const EXPERT_KEY = "control-deck:commander-expert";
const expertListeners = new Set<() => void>();
let expertMemory = false;
function readExpert(): boolean {
  try { return localStorage.getItem(EXPERT_KEY) === "1"; } catch { return expertMemory; }
}
function subscribeExpert(listener: () => void) {
  expertListeners.add(listener);
  return () => { expertListeners.delete(listener); };
}
export function setExpert(value: boolean) {
  expertMemory = value;
  try { localStorage.setItem(EXPERT_KEY, value ? "1" : "0"); } catch { /* 保存できない端末はこの画面の間だけ */ }
  expertListeners.forEach((l) => l());
}
export function useExpert(): boolean {
  return useSyncExternalStore(subscribeExpert, readExpert, () => false);
}

export function ExpertSwitch({ className = "" }: { className?: string }) {
  const on = useExpert();
  return (
    <button
      type="button" role="switch" aria-checked={on} aria-label="エキスパート" data-commander-expert={on ? "on" : "off"}
      title="細かい設定と詳しい表示を開きます（この端末に覚えます）" onClick={() => setExpert(!on)}
      className={`flex min-h-11 shrink-0 items-center gap-1.5 text-xs font-medium text-zinc-600 dark:text-zinc-300 ${className}`}
    >
      <span className={`relative h-5 w-9 rounded-full transition ${on ? "bg-accent-600" : "bg-zinc-300 dark:bg-zinc-700"}`}>
        <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all ${on ? "left-[18px]" : "left-0.5"}`} />
      </span>
      エキスパート
    </button>
  );
}

/** エキスパートが切のとき、隠している項目の名前を 1 行で知らせ、その場で開けるようにする。
 *  入のときは何も出さない（隠したものが「無くなった」と見えないようにするための行）。 */
export function ExpertHint({ items, className = "" }: { items: ReactNode[]; className?: string }) {
  const on = useExpert();
  if (on || items.length === 0) return null;
  return (
    <div data-expert-hint className={`flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-dashed border-zinc-300 px-3 py-1.5 dark:border-zinc-700 ${className}`}>
      <p className="min-w-0 flex-1 basis-48 text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">
        詳しい設定は隠しています: {items.map((item, i) => <span key={i}>{i > 0 && "・"}{item}</span>)}
      </p>
      <button type="button" onClick={() => setExpert(true)}
        className="min-h-11 shrink-0 rounded-lg px-2 text-xs font-medium text-accent-700 hover:bg-accent-50 dark:text-accent-300 dark:hover:bg-accent-600/10">
        エキスパートで開く
      </button>
    </div>
  );
}
