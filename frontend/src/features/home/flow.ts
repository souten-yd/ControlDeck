/** 値の届く間隔を測り、「次の値が届くまでの時間をかけて等速で移る」ための共通の仕組み（数字・輪の弧・線グラフが使う）。
 *  2026-12-02 利用者「画面動いてるけど、1 秒ごとにカクカクって感じ」。
 *  原因: 値は約 2 秒ごとに届くのに、動きは 600ms（ease-out）で終わって止まる。「動く→止まる」を繰り返してカクついて見えた。
 *  直し: 直近の間隔の平均を 600〜3000ms に丸めて、動きの長さをそれに合わせる（linear）。 */
import { useMetrics } from "../../stores";

export const FLOW_MIN = 600;
export const FLOW_MAX = 3000;
export const FLOW_DEFAULT = 2000;
const KEEP = 4;

export interface Arrivals { last: number; gaps: number[] }
export const newArrivals = (): Arrivals => ({ last: 0, gaps: [] });

/** 値が届いた時刻を記録し、直近の間隔の平均（600〜3000ms）を返す。最初の 1 回は既定の 2 秒。 */
export function noteArrival(a: Arrivals, now = performance.now()): number {
  if (a.last) {
    a.gaps.push(now - a.last);
    if (a.gaps.length > KEEP) a.gaps.shift();
  }
  a.last = now;
  return flowMs(a);
}

export function flowMs(a: Arrivals): number {
  if (!a.gaps.length) return FLOW_DEFAULT;
  const mean = a.gaps.reduce((s, x) => s + x, 0) / a.gaps.length;
  return Math.max(FLOW_MIN, Math.min(FLOW_MAX, mean));
}

/** メトリクスの WebSocket（約 2 秒）の届く間隔。メトリクスから来る数字・輪・グラフはこれを共有する。 */
const metricsArrivals = newArrivals();
let metricsFlow = FLOW_DEFAULT;
let lastLatest: unknown = null;
if (typeof window !== "undefined") {
  useMetrics.subscribe((s) => {
    if (s.latest === lastLatest) return;
    lastLatest = s.latest;
    if (s.latest) metricsFlow = noteArrival(metricsArrivals);
  });
}
export const metricsFlowMs = () => metricsFlow;
