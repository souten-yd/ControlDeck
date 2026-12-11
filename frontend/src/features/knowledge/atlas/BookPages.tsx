/** 本の「ページ」（設計 §2.4）: コマの画像と原文を並べる（1280px）／切り替える（320px）。道具の帯・原文と読みやすくの切り替え・行と画像の結び・根拠の印・出典の行。
 *  画像は中継の口（/knowledge/atlas/books/{pid}/page/{koma}）からだけ取る。取りに行っている間（202）は原文を先に出す。 */
import { useEffect, useState } from "react";
import { isUnavailable, usePageText, atlasApi } from "../../../api/atlas";
import { useExpert } from "../../../components/ExpertSwitch";
import { Skeleton } from "../../../components/ui";
import { Attribution, card, linkButton, NDL_URL } from "./parts";
import { Crop, hits, PageTextView, type Box } from "./PageText";

type ImgState = { state: "loading" | "busy" | "ok" | "error"; src: string | null };

/** 画像を取る。202（Noesis が NDL から 1 枚取っている）は待って引き直す。 */
function usePageImage(pid: string, koma: number, nonce: number): ImgState {
  const [st, setSt] = useState<ImgState>({ state: "loading", src: null });
  useEffect(() => {
    let dead = false, timer: number | undefined, url: string | null = null;
    setSt({ state: "loading", src: null });
    const run = async (n: number) => {
      try {
        const res = await fetch(atlasApi.pageImageUrl(pid, koma), { credentials: "same-origin" });
        if (dead) return;
        if (res.status === 200) { url = URL.createObjectURL(await res.blob()); if (!dead) setSt({ state: "ok", src: url }); return; }
        if (res.status === 202 && n < 20) { setSt({ state: "busy", src: null }); timer = window.setTimeout(() => run(n + 1), Math.max(1, Number(res.headers.get("Retry-After")) || 2) * 1000); return; }
        setSt({ state: "error", src: null });
      } catch { if (!dead) setSt({ state: "error", src: null }); }
    };
    run(0);
    return () => { dead = true; if (timer) window.clearTimeout(timer); if (url) URL.revokeObjectURL(url); };
  }, [pid, koma, nonce]);
  return st;
}

type View = "both" | "image" | "text";

export function BookPages({ pid, koma, total, onKoma, marks = [] }: { pid: string; koma: number; total: number; onKoma: (k: number) => void; marks?: Box[] }) {
  const expert = useExpert();
  const { data: page, isLoading, isError, error, refetch } = usePageText(pid, koma);
  const [nonce, setNonce] = useState(0);
  const img = usePageImage(pid, koma, nonce);
  const [wide, setWide] = useState(() => typeof window !== "undefined" && window.matchMedia("(min-width: 1024px)").matches);
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1024px)");
    const on = () => setWide(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  const [pick, setPick] = useState<View | null>(null);
  const [modern, setModern] = useState(true);
  const [side, setSide] = useState<"L" | "R">("L");
  const [active, setActive] = useState<number | null>(null);
  const [typed, setTyped] = useState(String(koma));
  useEffect(() => { setTyped(String(koma)); setActive(null); }, [koma]);
  // 〓 の率が高いページ（20% 超）は既定を「画像」にする
  const heavy = (page?.geta_ratio ?? 0) > 0.2;
  const view: View = pick && (wide || pick !== "both") ? pick : heavy ? "image" : wide ? "both" : "text";
  const go = (k: number) => onKoma(total > 0 ? Math.min(Math.max(1, k), total) : Math.max(1, k));
  const views: [View, string][] = wide ? [["both", "並べる"], ["image", "画像"], ["text", "原文"]] : [["text", "原文"], ["image", "画像"]];

  const toolbar = (
    <div className="flex flex-wrap items-center gap-2" data-testid="page-toolbar">
      <button type="button" aria-label="前のコマ" disabled={koma <= 1} onClick={() => go(koma - 1)} className={`${linkButton} disabled:opacity-40`}>‹</button>
      <form className="flex items-center gap-1 text-sm" onSubmit={(e) => { e.preventDefault(); const n = parseInt(typed, 10); if (n > 0) go(n); }}>
        <label className="sr-only" htmlFor="koma-input">コマの番号</label>
        <input id="koma-input" inputMode="numeric" value={typed} onChange={(e) => setTyped(e.target.value.replace(/\D/g, ""))} onBlur={() => setTyped(String(koma))}
          className="min-h-11 w-16 rounded-xl border border-zinc-300 bg-white px-2 text-center tabular-nums dark:border-zinc-700 dark:bg-zinc-900" />
        <span className="tabular-nums text-zinc-500">/ {total || "—"}</span>
      </form>
      <button type="button" aria-label="次のコマ" disabled={total > 0 && koma >= total} onClick={() => go(koma + 1)} className={`${linkButton} disabled:opacity-40`}>›</button>
      <div role="group" aria-label="表示" className="ml-auto flex rounded-xl border border-zinc-300 p-0.5 dark:border-zinc-700">
        {views.map(([v, label]) => (
          <button key={v} type="button" aria-pressed={view === v} onClick={() => setPick(v)}
            className={`min-h-10 rounded-lg px-3 text-sm ${view === v ? "bg-accent-600 text-white" : "text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800"}`}>{label}</button>
        ))}
      </div>
    </div>
  );

  const chapter = [page?.chapter?.title, page?.section?.title].filter(Boolean).join(" › ");
  const narrowImage = view === "image" && !wide;
  const imageBox = page ? (narrowImage ? (side === "L" ? [0, 0, page.width / 2, page.height] : [page.width / 2, 0, page.width / 2, page.height]) : [0, 0, page.width, page.height]) : null;

  const imagePane = (
    <div data-testid="page-image" className="space-y-2">
      {narrowImage && (
        <div role="group" aria-label="見開きの半分" className="flex rounded-xl border border-zinc-300 p-0.5 dark:border-zinc-700">
          {(["L", "R"] as const).map((s) => <button key={s} type="button" aria-pressed={side === s} onClick={() => setSide(s)} className={`min-h-10 flex-1 rounded-lg px-3 text-sm ${side === s ? "bg-accent-600 text-white" : "text-zinc-600 dark:text-zinc-300"}`}>{s === "L" ? "左のページ" : "右のページ"}</button>)}
        </div>
      )}
      {img.state === "ok" && img.src && page && imageBox ? (
        <div className="overflow-hidden rounded-xl bg-[#e9dfc6]">
          <svg viewBox={imageBox.join(" ")} role="img" aria-label={`コマ ${koma} の画像`} className="block h-auto w-full">
            <image href={img.src} x={0} y={0} width={page.width} height={page.height} />
            {page.lines.map((l, i) => (hits(l, marks) || active === i) && (
              <rect key={i} data-testid={hits(l, marks) ? "evidence-box" : undefined} x={l.x - 8} y={l.y - 6} width={l.w + 16} height={l.h + 12} rx={6}
                fill={hits(l, marks) ? "rgba(245,158,11,.35)" : "rgba(37,99,235,.25)"} stroke={active === i ? "#2563eb" : "none"} strokeWidth={5} />
            ))}
            {page.lines.map((l, i) => <rect key={`t${i}`} x={l.x - 8} y={l.y - 6} width={l.w + 16} height={l.h + 12} fill="transparent" style={{ cursor: "pointer" }}
              onPointerEnter={() => setActive(i)} onPointerLeave={() => setActive(null)}
              onClick={() => { setActive(i); document.querySelector(`[data-line="${i}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }} />)}
          </svg>
        </div>
      ) : img.state === "error" ? (
        <div className="grid place-items-center rounded-xl border border-dashed border-zinc-300 px-4 py-10 text-center text-sm text-zinc-500 dark:border-zinc-700" style={{ aspectRatio: page ? `${page.width} / ${page.height}` : "3 / 2" }}>
          <div className="space-y-2"><p>画像を取れませんでした。</p>
            <div className="flex flex-wrap justify-center gap-1"><button type="button" className={linkButton} onClick={() => setNonce((n) => n + 1)}>もう一度</button>
              <a className={linkButton} href={NDL_URL(pid, koma)} target="_blank" rel="noreferrer">NDL でこのコマを見る ↗</a></div></div>
        </div>
      ) : (
        <div className="grid place-items-center rounded-xl bg-zinc-100 px-4 py-10 text-center text-xs text-zinc-500 dark:bg-zinc-800" style={{ aspectRatio: page ? `${page.width} / ${page.height}` : "3 / 2" }}>
          <p><span aria-hidden className="mr-1.5 inline-block h-2 w-2 animate-pulse rounded-full bg-accent-600 align-middle" />画像を取りに行っています…<br />（NDL に負担をかけないよう、1 枚ずつ取ります）</p>
        </div>
      )}
    </div>
  );

  const textPane = (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label="文字の見せ方" className="flex rounded-xl border border-zinc-300 p-0.5 dark:border-zinc-700">
          {([[true, "読みやすく"], [false, "原文のまま"]] as const).map(([m, label]) => (
            <button key={label} type="button" aria-pressed={modern === m} onClick={() => setModern(m)} className={`min-h-10 rounded-lg px-3 text-sm ${modern === m ? "bg-accent-600 text-white" : "text-zinc-600 dark:text-zinc-300"}`}>{label}</button>
          ))}
        </div>
      </div>
      <p className="text-xs text-zinc-500" data-testid="text-mode-note">{modern ? "旧字体を今の字に寄せ、字の間の空白を除いています。" : "読み取った文字のままです（旧字体・空白を含みます）。"}</p>
      {isLoading ? <Skeleton className="h-40" /> : isError ? (
        <div className="space-y-2 text-sm text-zinc-500">
          <p>{isUnavailable(error) ? "Noesis につながっていません。" : "このコマの原文を取れませんでした（本文がまだ無いか、原本が置き場にありません）。"}</p>
          <button type="button" className={linkButton} onClick={() => refetch()}>もう一度</button>
        </div>
      ) : page ? <PageTextView page={page} modern={modern} expert={expert} imageSrc={img.src} marks={marks} active={active} onActive={setActive} /> : null}
    </div>
  );

  return (
    <section aria-label="ページ" className={`${card} space-y-3`} data-testid="book-pages" data-view={view}>
      {toolbar}
      {chapter && <p className="text-xs text-zinc-500" data-testid="page-chapter">{chapter}</p>}
      {view === "both" ? (
        <div className="grid grid-cols-2 items-start gap-4"><div className="sticky top-4">{imagePane}</div>{textPane}</div>
      ) : view === "image" ? imagePane : textPane}
      <Attribution pid={pid} koma={koma} />
    </section>
  );
}
export { Crop };
