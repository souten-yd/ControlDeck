/** ホームの部品（設計書 3.3）。カードは 1 種類だけ。見えていないカードは繰り返しの動きを止める（IntersectionObserver）。 */
import { useEffect, useRef, type CSSProperties, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { HomeIcon } from "./icons";

/** カードが画面の外に出たら data-inview="0" を付ける（CSS が繰り返しの動きを止める）。描き直しは起こさない。 */
function useInView(ref: React.RefObject<HTMLElement | null>) {
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver((entries) => {
      for (const e of entries) el.dataset.inview = e.isIntersecting ? "1" : "0";
    });
    io.observe(el);
    return () => io.disconnect();
  }, [ref]);
}

export function HomeCard({ title, titleId, to, moreLabel, index = 0, className = "", testId, extra, children, ...rest }: {
  title: string; titleId: string; to?: string; moreLabel?: string; index?: number; className?: string; testId?: string;
  /** 題の横（件数の札など） */
  extra?: ReactNode; children: ReactNode;
  [dataAttr: `data-${string}`]: string | undefined;
}) {
  const ref = useRef<HTMLElement>(null);
  useInView(ref);
  return (
    <section ref={ref} className={`hm-card ${className}`} style={{ "--i": index } as CSSProperties} aria-labelledby={titleId} data-testid={testId} {...rest}>
      <header className="hm-card-h">
        <h2 id={titleId}>{title}</h2>
        {extra}
        {to && <Link to={to} className="hm-more">{moreLabel ?? "開く"}<HomeIcon name="chev" /></Link>}
      </header>
      {children}
    </section>
  );
}

export type DotTone = "idle" | "busy" | "ok" | "wait" | "err";
export const StatusDot = ({ tone }: { tone: DotTone }) => <span className={`hm-dot ${tone === "idle" ? "" : tone}`} aria-hidden />;

/** 生成中の 4 本の棒（scaleY） */
export const Eq = ({ small = false }: { small?: boolean }) => <span className={`hm-eq ${small ? "sm" : ""}`} aria-hidden><i /><i /><i /><i /></span>;
/** 順番待ちの 3 つの点（opacity） */
export const Dots = () => <span className="hm-dots cd-calm" aria-hidden><i /><i /><i /></span>;

/** 細い棒（0〜1）。伸びは scaleX */
export function Meter({ label, ratio, text, testId }: { label: string; ratio: number; text: string; testId?: string }) {
  const p = Math.max(0, Math.min(1, ratio));
  return (
    <div className="hm-meter" aria-label={label} data-testid={testId}>
      <span className="k">{label}</span>
      <div className="hm-bar"><i className={p >= 0.9 ? "warn" : ""} style={{ "--p": p.toFixed(3) } as CSSProperties} /></div>
      <span className="num v">{text}</span>
    </div>
  );
}
