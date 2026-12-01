/** 細い線のグラフ。新しい点は「横へ 1 コマ流れて」入る（線の形は変形させず、グループを translateX。500ms）。
 *  控えめ・画面が隠れている・見えていないカードでは流さない。 */
import { useLayoutEffect, useMemo, useRef } from "react";
import { prefersReducedMotion } from "../../lib/motion";

export function Spark({ values, tone, flowKey, label }: { values: number[]; tone: "cpu" | "ram"; flowKey: string; label: string }) {
  const g = useRef<SVGGElement>(null);
  const seen = useRef<string | null>(null);
  const { line, area, step } = useMemo(() => {
    const n = Math.max(2, values.length);
    const stepX = 100 / (n - 1);
    const pts = values.map((v, i) => [i * stepX, 28 - (Math.max(0, Math.min(100, v)) / 100) * 25] as const);
    const d = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(2)} ${y.toFixed(2)}`).join("");
    return { line: d, area: d ? `${d}L100 30L0 30Z` : "", step: stepX };
  }, [values]);
  useLayoutEffect(() => {
    const el = g.current;
    const first = seen.current === null;
    const changed = seen.current !== flowKey;
    seen.current = flowKey;
    if (!el || first || !changed || prefersReducedMotion() || document.hidden || !el.animate) return;
    if (el.closest('[data-inview="0"]')) return;
    el.animate([{ transform: `translateX(${step}px)` }, { transform: "translateX(0)" }], { duration: 500, easing: "cubic-bezier(.2,.8,.2,1)" });
  }, [flowKey, step]);
  return (
    <svg className={`hm-spark ${tone}`} viewBox="0 0 100 30" preserveAspectRatio="none" role="img" aria-label={label}>
      <g ref={g}><path className="area" d={area} /><path className="line" d={line} /></g>
    </svg>
  );
}
