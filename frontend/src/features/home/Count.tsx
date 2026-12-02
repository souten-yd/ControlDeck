/** 数える数字: 前の値から、次の値が届くまでの時間（直近の間隔の平均・600〜3000ms）をかけて等速で数える（rAF で文字を差し替えるだけ。等幅数字なので幅は動かない）。
 *  全部の数字を 1 本の rAF でまとめる。数えずにその場へ置き換える条件: 控えめ・画面が隠れている・見えていないカード・最初の 1 回。 */
import { useLayoutEffect, useRef } from "react";
import { prefersReducedMotion } from "../../lib/motion";
import { metricsFlowMs, newArrivals, noteArrival, type Arrivals } from "./flow";

interface Tween { from: number; to: number; dec: number; sep: boolean; t0: number; ms: number }
const tweens = new Map<HTMLElement, Tween>();
let raf = 0;
const fmt = (v: number, dec: number, sep: boolean) => { const s = v.toFixed(dec); return sep ? s.replace(/\B(?=(\d{3})+(?!\d))/g, ",") : s; };

function step(now: number) {
  raf = 0;
  for (const [el, t] of tweens) {
    const p = Math.min(1, (now - t.t0) / t.ms);
    const v = t.from + (t.to - t.from) * p;                 // 等速（届くまでの時間をかけて移る）
    (el as Counted)._cur = v;
    el.textContent = fmt(v, t.dec, t.sep);
    if (p >= 1) tweens.delete(el);
  }
  if (tweens.size && !document.hidden) raf = requestAnimationFrame(step);
}

type Counted = HTMLElement & { _v?: number; _cur?: number; _arr?: Arrivals };

function countTo(el: Counted, to: number | null, dec: number, sep: boolean, own: boolean) {
  if (to == null || !Number.isFinite(to)) { tweens.delete(el); el._v = undefined; el.textContent = "—"; return; }
  const prev = el._v;
  el._v = to;
  if (prev === to) return;
  let ms = metricsFlowMs();
  if (own) { el._arr ??= newArrivals(); ms = noteArrival(el._arr); }
  const from = tweens.has(el) && el._cur !== undefined ? el._cur : prev;   // 途中で次が届いたら、いま見えている値から続ける（跳ばない）
  const still = prev === undefined || prefersReducedMotion() || document.hidden || el.closest('[data-inview="0"]') !== null;
  if (still) { tweens.delete(el); el._cur = to; el.textContent = fmt(to, dec, sep); return; }
  tweens.set(el, { from: from!, to, dec, sep, t0: performance.now(), ms });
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

export function Count({ value, dec = 0, sep = false, testId, own = false }: { value: number | null | undefined; dec?: number; sep?: boolean; testId?: string; own?: boolean }) {
  const ref = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    if (ref.current) countTo(ref.current, value ?? null, dec, sep, own);
  }, [value, dec, sep, own]);
  useLayoutEffect(() => () => { if (ref.current) tweens.delete(ref.current); }, []);
  return <span ref={ref} data-testid={testId} />;
}
