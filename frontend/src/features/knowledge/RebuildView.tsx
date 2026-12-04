/** 軽い部品から組み直した「軽量な原本」を、元の PDF のページと並べて見比べる（PC 幅は左右、狭い画面は上下）。
 *  zoomable: 拡大（100〜250%。左右を同じ倍率にし、それぞれの枠の中で送る）と、元のページの全画面表示を付ける。
 *  showInfo: 取り出しの方法（文字の取り出しか OCR か・部品の名前）の行。資料の管理ではエキスパートのときだけ出す。 */
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { knowledgeApi } from "../../api/knowledge";
import { Skeleton, secondaryButtonClass } from "../../components/ui";
import { BlockTools } from "./BlockTools";
import { useAuth, useToasts } from "../../stores";

const ZOOMS = [1, 1.5, 2, 2.5];

/** 位置どおりの行（data-lw = 元の bbox の幅の %）を、ブラウザのフォントの実際の幅に関わらず元の幅に収める（はみ出すときだけ横を scaleX で縮める。広げない）。 */
export function fitRebuildLines(root: HTMLElement) {
  root.querySelectorAll<HTMLElement>(".dx-pg .b[data-lw]").forEach((el) => {
    const pg = el.closest<HTMLElement>(".dx-pg");
    const lw = Number(el.dataset.lw);
    if (!pg || !(lw > 0)) return;
    el.style.transform = "";
    const natural = el.offsetWidth;                       // transform の影響を受けない自然な幅
    if (natural <= 0) return;
    const s = Math.min(1, Math.max(0.3, (pg.clientWidth * lw / 100) / natural));   // 元の幅からはみ出すときだけ縮める（広げない。重ならないことを優先）
    el.style.transform = `scaleX(${s.toFixed(4)})`;
  });
}

export function RebuildView({ docRef, hasOriginal, showInfo = true, zoomable = false, className = "", initialPage = 1, range }: {
  docRef: string; hasOriginal: boolean; showInfo?: boolean; zoomable?: boolean; className?: string;
  /** 章ごとに読むとき: 最初に開くページと、行き来できるページの範囲（章の first〜last） */
  initialPage?: number; range?: [number, number];
}) {
  const [page, setPage] = useState(initialPage);
  const [zoom, setZoom] = useState(1);
  const [full, setFull] = useState(false);
  const [mode, setMode] = useState<"layout" | "flow">("layout");
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const can = useAuth((s) => s.can);
  const { data: lay } = useQuery({ queryKey: ["knowledge-layout", docRef], queryFn: () => knowledgeApi.layout(docRef) });
  const summary = lay?.layout ?? null;
  const rebuilt = useQuery({
    queryKey: ["knowledge-rebuilt", docRef, page, mode],
    queryFn: () => knowledgeApi.rebuiltPage(docRef, page, mode),
    enabled: Boolean(summary),
  });
  // 次のページを先に取っておく（ページ送りで待たせない）
  useEffect(() => {
    if (!summary) return;
    const next = page + 1;
    if (next > Math.min(summary.pages.length, range ? range[1] : Infinity)) return;
    void qc.prefetchQuery({ queryKey: ["knowledge-rebuilt", docRef, next, mode], queryFn: () => knowledgeApi.rebuiltPage(docRef, next, mode), staleTime: 60_000 });
  }, [qc, docRef, page, mode, summary, range]);
  const htmlRef = useRef<HTMLDivElement>(null);
  // 描いたあと・拡大や画面幅の変化・フォントの読み込み後に、行の幅を測り直す
  useLayoutEffect(() => {
    const root = htmlRef.current;
    if (!root || mode !== "layout") return;
    fitRebuildLines(root);
    const ro = new ResizeObserver(() => fitRebuildLines(root));
    ro.observe(root);
    void document.fonts?.ready.then(() => fitRebuildLines(root));
    return () => ro.disconnect();
  }, [rebuilt.data, zoom, mode]);
  const build = useMutation({
    mutationFn: () => knowledgeApi.buildLayout(docRef),
    onSuccess: () => { show("文章・表・図を取り出しました"); qc.invalidateQueries({ queryKey: ["knowledge-layout", docRef] }); },
    onError: (e) => show(e instanceof Error ? e.message : String(e), "error"),
  });
  if (!summary) {
    if (!hasOriginal || !can("workflows.edit")) return null;
    return (
      <section className={className}>
        <h3 className="mb-2 text-xs font-semibold text-zinc-500">軽量な原本</h3>
        <button className={secondaryButtonClass} disabled={build.isPending} onClick={() => build.mutate()}>
          {build.isPending ? "取り出し中…" : "文章・表・図を取り出して、元と見比べる"}
        </button>
      </section>
    );
  }
  const total = summary.pages.length;
  const info = summary.pages.find((p) => p.n === page);
  const lo = range ? Math.max(1, range[0]) : 1;
  const hi = range ? Math.min(total, range[1]) : total;
  const go = (n: number) => setPage(Math.min(hi, Math.max(lo, n)));
  return (
    <section data-testid="rebuild-view" className={className}>
      <h3 className="mb-2 text-xs font-semibold text-zinc-500">
        軽量な原本と元のページの見比べ <span className={showInfo ? "font-normal" : "hidden"}>（{summary.engine === "light" ? "軽い部品" : summary.engine}で取り出し・表 {summary.pages.reduce((a, p) => a + p.tables, 0)}・図 {summary.pages.reduce((a, p) => a + p.figures, 0)}）</span>
      </h3>
      <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
        <button className={secondaryButtonClass} disabled={page <= lo} onClick={() => go(page - 1)} aria-label="前のページ">‹</button>
        <label className="flex items-center gap-1">
          <span className="sr-only">ページ</span>
          <input type="number" min={lo} max={hi} value={page} onChange={(e) => go(Number(e.target.value) || 1)}
            className="num w-16 rounded-lg border border-zinc-300 bg-white px-2 py-1 text-center dark:border-zinc-700 dark:bg-zinc-900" />
          <span className="num text-xs text-zinc-500">/ {range ? `p.${lo}–${hi}` : total}</span>
        </label>
        <button className={secondaryButtonClass} disabled={page >= hi} onClick={() => go(page + 1)} aria-label="次のページ">›</button>
        {zoomable && (
          <span className="flex items-center gap-1" role="group" aria-label="拡大">
            <button className={secondaryButtonClass} disabled={zoom <= ZOOMS[0]} onClick={() => setZoom(ZOOMS[Math.max(0, ZOOMS.indexOf(zoom) - 1)])} aria-label="縮小">−</button>
            <span className="num w-11 text-center text-xs text-zinc-500" data-testid="rebuild-zoom">{Math.round(zoom * 100)}%</span>
            <button className={secondaryButtonClass} disabled={zoom >= ZOOMS[ZOOMS.length - 1]} onClick={() => setZoom(ZOOMS[Math.min(ZOOMS.length - 1, ZOOMS.indexOf(zoom) + 1)])} aria-label="拡大">＋</button>
          </span>
        )}
        <span className="ml-auto flex gap-1">
          {(["layout", "flow"] as const).map((m) => (
            <button key={m} onClick={() => setMode(m)} aria-pressed={mode === m}
              className={`rounded-lg px-2 py-1 text-xs ${mode === m ? "bg-accent-600/15 text-accent-700 dark:text-accent-300" : "text-zinc-500"}`}>
              {m === "layout" ? "位置どおり" : "読む順"}
            </button>
          ))}
        </span>
      </div>
      {info && showInfo && <p className="mb-2 text-xs text-zinc-500">p.{page}: {info.method === "ocr" ? "文字認識（OCR）" : "文字を直接取り出し"} · 表 {info.tables} · 図 {info.figures}</p>}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <figure>
          <figcaption className="mb-1 text-xs text-zinc-500">元の PDF（p.{page}）</figcaption>
          {hasOriginal ? (
            <div className={zoomable ? "max-h-[85vh] overflow-auto rounded border border-zinc-200 dark:border-zinc-700" : ""}>
              <img src={knowledgeApi.originalPageUrl(docRef, page)} alt={`元の PDF の p.${page}`} onClick={zoomable ? () => setFull(true) : undefined}
                style={zoomable ? { width: `${zoom * 100}%`, maxWidth: "none" } : undefined}
                className={zoomable ? "block cursor-zoom-in bg-white" : "w-full rounded border border-zinc-200 bg-white dark:border-zinc-700"} />
            </div>
          ) : <p className="text-xs text-zinc-500">原本を保存していません</p>}
        </figure>
        <div>
          <p className="mb-1 text-xs text-zinc-500">軽い部品から組み直し</p>
          {rebuilt.isLoading || !rebuilt.data ? <Skeleton className="h-40" /> : (
            <div className={zoomable ? "max-h-[85vh] overflow-auto" : "overflow-x-auto"} data-testid="rebuilt-html">
              <style>{rebuilt.data.css}</style>
              {/* サーバーが文字をすべてエスケープして作った HTML（画像は同じサーバーの /assets だけ） */}
              <div ref={htmlRef} style={zoomable && zoom !== 1 ? { width: `${zoom * 100}%` } : undefined} dangerouslySetInnerHTML={{ __html: rebuilt.data.html }} />
            </div>
          )}
        </div>
      </div>
      {can("workflows.edit") && <BlockTools docRef={docRef} page={page} expert={showInfo} vlmOk={Boolean(summary.vlm_ok)} />}
      {full && (
        <div role="dialog" aria-label="元のページの拡大" className="fixed inset-0 z-[80] overflow-auto bg-black/85 p-3" onClick={() => setFull(false)}>
          <img src={knowledgeApi.originalPageUrl(docRef, page)} alt={`元の PDF の p.${page}（拡大）`} className="mx-auto min-w-full max-w-none rounded bg-white md:min-w-0 md:max-w-5xl" />
        </div>
      )}
    </section>
  );
}
