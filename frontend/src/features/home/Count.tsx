/** 数える数字: 前の値から 600ms・ease-out で数える（rAF で文字を差し替えるだけ。等幅数字なので幅は動かない）。
 *  全部の数字を 1 本の rAF でまとめる。数えずにその場へ置き換える条件: 控えめ・画面が隠れている・見えていないカード・最初の 1 回。 */
import { useLayoutEffect, useRef } from "react";
import { prefersReducedMotion } from "../../lib/motion";

interface Tween { from: number; to: number; dec: number; sep: boolean; t0: number }
const tweens = new Map<HTMLElement, Tween>();
let raf = 0;
const fmt = (v: number, dec: number, sep: boolean) => { const s = v.toFixed(dec); return sep ? s.replace(/\B(?=(\d{3})+(?!\d))/g, ",") : s; };
const DURATION = 600;

function step(now: number) {
  raf = 0;
  for (const [el, t] of tweens) {
    const p = Math.min(1, (now - t.t0) / DURATION);
    el.textContent = fmt(t.from + (t.to - t.from) * (1 - Math.pow(1 - p, 3)), t.dec, t.sep);
    if (p >= 1) tweens.delete(el);
  }
  if (tweens.size && !document.hidden) raf = requestAnimationFrame(step);
}

type Counted = HTMLElement & { _v?: number };

function countTo(el: Counted, to: number | null, dec: number, sep: boolean) {
  if (to == null || !Number.isFinite(to)) { tweens.delete(el); el._v = undefined; el.textContent = "—"; return; }
  const from = el._v;
  el._v = to;
  if (from === to) return;
  const still = from === undefined || prefersReducedMotion() || document.hidden || el.closest('[data-inview="0"]') !== null;
  if (still) { tweens.delete(el); el.textContent = fmt(to, dec, sep); return; }
  tweens.set(el, { from, to, dec, sep, t0: performance.now() });
  if (!raf) raf = requestAnimationFrame(step);
}

/** 画面が隠れたら rAF を取り消し、最後の値へ置く（戻ってきたら次の値から数える）。 */
if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) return;
    cancelAnimationFrame(raf); raf = 0;
    for (const [el, t] of tweens) el.textContent = fmt(t.to, t.dec, t.sep);
    tweens.clear();
  });
}

export function Count({ value, dec = 0, sep = false, testId }: { value: number | null | undefined; dec?: number; sep?: boolean; testId?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    if (ref.current) countTo(ref.current, value ?? null, dec, sep);
  }, [value, dec, sep]);
  useLayoutEffect(() => () => { if (ref.current) tweens.delete(ref.current); }, []);
  return <span ref={ref} data-testid={testId} />;
}
