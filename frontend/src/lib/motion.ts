/** 画面の動きの強さを 1 か所で決める（端末ごと）。
 *
 * 2026-11-29 利用者「iPhone だと、ホームのニュースの文字のスムーズな動きや、Nexarch のアニメーションが一切表示されない」。
 * 原因: iPhone の「設定 → アクセシビリティ → 動作 → 視差効果を減らす」が入っていると、Safari／ホーム画面のアプリは
 * `prefers-reduced-motion: reduce` を返す。これまでは CSS で全要素の animation／transition を 0.01ms に縮め（index.css）、
 * テロップも流さず省略表示にしていたので、iPhone では動きが「一切」出なかった（PC は既定で no-preference）。
 * WebKit の手引き（https://webkit.org/blog/7551/responsive-design-for-motion/）は「前庭を刺激すると分かっている動き
 * （拡大・回転・多方向の動き・周辺視野の動き）だけを外す」よう勧めている。全部を止めるのは行き過ぎ。
 *
 * 決め方（effective）:
 * - 設定 "system"（既定）: 端末の設定に従う。reduce なら「控えめ」（大きく動く・回る・流れる動きを止め、
 *   フェード・状態の点の明滅など意味のある小さな動きは残す）。
 * - 設定 "full": 端末の設定にかかわらず動かす（利用者が動きを望むとき。設定 → 表示 で選ぶ）。
 * - 設定 "calm": 端末の設定にかかわらず控えめ。
 * 結果は <html data-motion="reduce|full"> と data-motion-source（system|choice）に出す。CSS（index.css の @custom-variant
 * motion-safe／motion-reduce と :root[data-motion="reduce"] の規則）と JS（prefersReducedMotion・useReducedMotion）はこれだけを見る。 */
import { useSyncExternalStore } from "react";

export type MotionChoice = "system" | "full" | "calm";
const KEY = "cd-motion";

const read = (): MotionChoice => {
  try {
    const v = localStorage.getItem(KEY);
    return v === "full" || v === "calm" ? v : "system";
  } catch { return "system"; }
};

const query = (): MediaQueryList | null =>
  typeof window !== "undefined" && typeof window.matchMedia === "function" ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;

/** 端末（OS）が「動きを減らす」を求めているか。 */
export function systemPrefersReducedMotion(): boolean {
  return query()?.matches ?? false;
}

let choice: MotionChoice = read();
const listeners = new Set<() => void>();

/** いまの実際の強さ（控えめなら true）。 */
export function prefersReducedMotion(): boolean {
  return choice === "calm" || (choice === "system" && systemPrefersReducedMotion());
}

function apply() {
  if (typeof document === "undefined") return;
  const el = document.documentElement;
  el.dataset.motion = prefersReducedMotion() ? "reduce" : "full";
  el.dataset.motionSource = choice === "system" ? "system" : "choice";
  listeners.forEach((l) => l());
}

export function motionChoice(): MotionChoice { return choice; }

export function setMotionChoice(next: MotionChoice): void {
  choice = next;
  try { if (next === "system") localStorage.removeItem(KEY); else localStorage.setItem(KEY, next); } catch { /* 保存できなくても今の画面には効く */ }
  apply();
}

// 起動時に一度当て、端末の設定の切り替えにも追従する（iOS は切り替えを即時に知らせないことがある: WebKit bug 222381。
// 画面へ戻ったとき（visibilitychange）にも測り直す）。
apply();
query()?.addEventListener?.("change", apply);
if (typeof document !== "undefined") document.addEventListener("visibilitychange", () => { if (!document.hidden) apply(); });

const subscribe = (cb: () => void) => { listeners.add(cb); return () => { listeners.delete(cb); }; };

/** React 用: 控えめにするか（設定・端末の切り替えで描き直す）。 */
export function useReducedMotion(): boolean {
  return useSyncExternalStore(subscribe, prefersReducedMotion, () => false);
}

/** React 用: 設定（system/full/calm）と端末の状態。設定画面で使う。 */
export function useMotionSetting(): { choice: MotionChoice; system: boolean; reduced: boolean } {
  const snap = useSyncExternalStore(subscribe, () => `${choice}|${systemPrefersReducedMotion() ? 1 : 0}`, () => "system|0");
  const [c, s] = snap.split("|");
  return { choice: c as MotionChoice, system: s === "1", reduced: c === "calm" || (c === "system" && s === "1") };
}
