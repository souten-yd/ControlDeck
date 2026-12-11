/** ページの原文の組み（設計 §2.4・§2.5）。Noesis が返す行（読む順・text_norm つき）を、左右のページ → 見出し・段落・図の説明・数式の切り抜きに組む。
 *  - 「読みやすく」は Noesis の text_norm（旧字体を寄せ・字間の空白を除く。検索の寄せと同じ表）。「原文のまま」は text。
 *  - 〓 は文の中なら点線の小さな箱。行のほとんどが式（仮名・漢字が 1 字以下で 〓 を含むか CONF が 0.6 未満）なら文字を出さず画像の切り抜きを出す。
 *  - 行に触れると画像の同じ場所が光る（active）。根拠の行（marks）は黄色。 */
import { Fragment, type ReactNode } from "react";
import type { PageLine, PageText as PageTextData } from "../../../api/atlas";
import { GETA } from "./parts";

export type Box = [number, number, number, number];
const JP = /[぀-ヿ一-鿿]/g;
const isFormula = (l: PageLine) => l.type === "本文" && (l.text.match(JP) ?? []).length <= 1 && (l.text.includes(GETA) || l.conf < 0.6);
const isTitle = (l: PageLine) => l.type.includes("タイトル");
const isCaption = (l: PageLine) => l.type.includes("キャプション");
export const hits = (l: PageLine, marks: Box[]) => marks.some(([x, y, w, h]) => l.x < x + w && x < l.x + l.w && l.y < y + h && y < l.y + l.h);

export function Geta({ text }: { text: string }) {
  const parts = text.split(GETA);
  return <>{parts.map((p, i) => <Fragment key={i}>{p}{i < parts.length - 1 && (
    <span role="img" aria-label="判読できない文字" title="判読できない文字（画像で確かめてください）"
      className="mx-px inline-block h-[0.9em] w-[0.9em] rounded-sm border border-dashed border-zinc-400 bg-zinc-100 align-[-0.08em] text-transparent dark:border-zinc-500 dark:bg-zinc-800">{GETA}</span>)}</Fragment>)}</>;
}

/** 画像の切り抜き（同じ画像を SVG の viewBox で出す。取り直さない）。 */
export function Crop({ src, page, box, widthPx }: { src: string; page: Pick<PageTextData, "width" | "height">; box: Box; widthPx?: number }) {
  return (
    <svg viewBox={box.join(" ")} preserveAspectRatio="xMidYMid meet" role="img" aria-label="ページの画像の切り抜き" style={{ display: "block", width: widthPx ? `min(100%, ${widthPx}px)` : "100%", height: "auto" }}>
      <image href={src} x={0} y={0} width={page.width} height={page.height} />
    </svg>
  );
}

export function PageTextView({ page, modern, expert, imageSrc, marks, active, onActive }: {
  page: PageTextData; modern: boolean; expert: boolean; imageSrc: string | null; marks: Box[]; active: number | null; onActive: (i: number | null) => void;
}) {
  const lines = page.lines.map((l, i) => ({ ...l, i }));
  const spread = page.width > page.height;
  const sides: { label: string; rows: typeof lines }[] = spread
    ? [{ label: "左のページ", rows: lines.filter((l) => l.x + l.w / 2 < page.width / 2) }, { label: "右のページ", rows: lines.filter((l) => l.x + l.w / 2 >= page.width / 2) }]
    : [{ label: "", rows: lines }];
  const anyFormula = lines.some(isFormula);
  const txt = (l: PageLine) => (modern ? l.text_norm || l.text : l.text);
  const span = (l: PageLine & { i: number }) => (
    <span key={l.i} data-line={l.i} data-testid={hits(l, marks) ? "evidence-line" : undefined}
      onPointerEnter={() => onActive(l.i)} onPointerLeave={() => onActive(null)} onClick={() => onActive(l.i)}
      className={`rounded-sm ${hits(l, marks) ? "bg-amber-200/70 dark:bg-amber-400/25" : ""} ${active === l.i ? "outline outline-2 outline-accent-600" : ""} ${expert && l.conf < 0.7 ? "underline decoration-dotted decoration-zinc-400 underline-offset-4" : ""}`}>
      <Geta text={txt(l)} />{expert && <sup className="ml-0.5 text-[10px] tabular-nums text-zinc-400">{l.conf.toFixed(2)}</sup>}{" "}
    </span>
  );
  return (
    <div data-testid="page-text" className="space-y-2 text-sm leading-7">
      {anyFormula && <p className="rounded-xl bg-zinc-100 px-3 py-2 text-xs leading-relaxed text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">このページには文字にできなかった数式があります。数式は画像の切り抜きで出しています。</p>}
      {sides.map((side) => {
        const out: ReactNode[] = [];
        let para: ReactNode[] = [], fx: (PageLine & { i: number })[] = [], capDone = false;
        const caps = side.rows.filter((l) => isCaption(l) && l.conf >= 0.5);
        const flushP = () => { if (para.length) { out.push(<p key={`p${out.length}`}>{para}</p>); para = []; } };
        const flushF = () => {
          if (!fx.length) return;
          const x0 = Math.min(...fx.map((l) => l.x)) - 30, y0 = Math.min(...fx.map((l) => l.y)) - 14;
          const x1 = Math.max(...fx.map((l) => l.x + l.w)) + 30, y1 = Math.max(...fx.map((l) => l.y + l.h)) + 14;
          const group = fx;
          out.push(
            <figure key={`f${out.length}`} data-testid="formula-crop" className="rounded-xl border border-zinc-200 bg-zinc-50 p-2 dark:border-zinc-700 dark:bg-zinc-800/60"
              onPointerEnter={() => onActive(group[0].i)} onPointerLeave={() => onActive(null)}>
              {imageSrc ? <div className="rounded-lg bg-[#e9dfc6] p-1.5"><Crop src={imageSrc} page={page} box={[x0, y0, x1 - x0, y1 - y0]} widthPx={Math.round((x1 - x0) * 0.6)} /></div>
                : <p className="px-2 py-3 text-xs text-zinc-500">画像を取りに行っています…</p>}
              <figcaption className="mt-1 text-xs text-zinc-500">数式 · 文字にできていないため、画像の切り抜きを出しています
                {expert && <span className="ml-2 tabular-nums">行 {group.length} · CONF {Math.min(...group.map((l) => l.conf)).toFixed(2)}〜</span>}</figcaption>
              {expert && <p className="mt-1 break-all font-mono text-[11px] text-zinc-500">{group.map((l) => l.text).join(" ⏎ ")}</p>}
            </figure>);
          fx = [];
        };
        for (const l of side.rows) {
          if (isCaption(l)) {
            if (!capDone && caps.length) {
              flushP(); flushF(); capDone = true;
              out.push(<p key={`c${out.length}`} className="text-xs text-zinc-600 dark:text-zinc-300">図の説明: {caps.map((c, k) => <Fragment key={c.i}>{k > 0 && " ／ "}{span(c)}</Fragment>)}</p>);
            }
            continue;
          }
          if (isFormula(l)) { flushP(); fx.push(l); continue; }
          flushF();
          if (isTitle(l)) { flushP(); out.push(<h4 key={`h${out.length}`} className="font-semibold">{span(l)}</h4>); } else para.push(span(l));
        }
        flushP(); flushF();
        return (
          <div key={side.label || "one"} className="space-y-2">
            {side.label && <p className="text-xs font-semibold text-zinc-500">{side.label}</p>}
            {out.length ? out : <p className="text-xs text-zinc-500">このページには文字がありません。</p>}
          </div>
        );
      })}
      {expert && <p className="mt-2 text-[11px] tabular-nums text-zinc-500">{page.format || "layouttext"} · 行 {page.lines.length} · 〓 の率 {(page.geta_ratio * 100).toFixed(1)}% · CONF 平均 {page.lines.length ? (page.lines.reduce((a, l) => a + l.conf, 0) / page.lines.length).toFixed(2) : "—"}</p>}
    </div>
  );
}
