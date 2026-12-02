/** 軽い部品から組み直した「軽量な原本」を、元の PDF のページと並べて見比べる（PC 幅は左右、狭い画面は上下）。 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { knowledgeApi } from "../../api/knowledge";
import { Skeleton, secondaryButtonClass } from "../../components/ui";
import { useAuth, useToasts } from "../../stores";

export function RebuildView({ docRef, hasOriginal }: { docRef: string; hasOriginal: boolean }) {
  const [page, setPage] = useState(1);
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
  const build = useMutation({
    mutationFn: () => knowledgeApi.buildLayout(docRef),
    onSuccess: () => { show("文章・表・図を取り出しました"); qc.invalidateQueries({ queryKey: ["knowledge-layout", docRef] }); },
    onError: (e) => show(e instanceof Error ? e.message : String(e), "error"),
  });
  if (!summary) {
    if (!hasOriginal || !can("workflows.edit")) return null;
    return (
      <section>
        <h3 className="mb-2 text-xs font-semibold text-zinc-500">軽量な原本</h3>
        <button className={secondaryButtonClass} disabled={build.isPending} onClick={() => build.mutate()}>
          {build.isPending ? "取り出し中…" : "文章・表・図を取り出して、元と見比べる"}
        </button>
      </section>
    );
  }
  const total = summary.pages.length;
  const info = summary.pages.find((p) => p.n === page);
  const go = (n: number) => setPage(Math.min(total, Math.max(1, n)));
  return (
    <section data-testid="rebuild-view">
      <h3 className="mb-2 text-xs font-semibold text-zinc-500">
        軽量な原本と元のページの見比べ <span className="font-normal">（{summary.engine === "light" ? "軽い部品" : summary.engine}で取り出し・表 {summary.pages.reduce((a, p) => a + p.tables, 0)}・図 {summary.pages.reduce((a, p) => a + p.figures, 0)}）</span>
      </h3>
      <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
        <button className={secondaryButtonClass} disabled={page <= 1} onClick={() => go(page - 1)} aria-label="前のページ">‹</button>
        <label className="flex items-center gap-1">
          <span className="sr-only">ページ</span>
          <input type="number" min={1} max={total} value={page} onChange={(e) => go(Number(e.target.value) || 1)}
            className="num w-16 rounded-lg border border-zinc-300 bg-white px-2 py-1 text-center dark:border-zinc-700 dark:bg-zinc-900" />
          <span className="num text-xs text-zinc-500">/ {total}</span>
        </label>
        <button className={secondaryButtonClass} disabled={page >= total} onClick={() => go(page + 1)} aria-label="次のページ">›</button>
        <span className="ml-auto flex gap-1">
          {(["layout", "flow"] as const).map((m) => (
            <button key={m} onClick={() => setMode(m)} aria-pressed={mode === m}
              className={`rounded-lg px-2 py-1 text-xs ${mode === m ? "bg-accent-600/15 text-accent-700 dark:text-accent-300" : "text-zinc-500"}`}>
              {m === "layout" ? "位置どおり" : "読む順"}
            </button>
          ))}
        </span>
      </div>
      {info && <p className="mb-2 text-xs text-zinc-500">p.{page}: {info.method === "ocr" ? "文字認識（OCR）" : "文字を直接取り出し"} · 表 {info.tables} · 図 {info.figures}</p>}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <figure>
          <figcaption className="mb-1 text-xs text-zinc-500">元の PDF（p.{page}）</figcaption>
          {hasOriginal ? (
            <img src={knowledgeApi.originalPageUrl(docRef, page)} alt={`元の PDF の p.${page}`} className="w-full rounded border border-zinc-200 bg-white dark:border-zinc-700" />
          ) : <p className="text-xs text-zinc-500">原本を保存していません</p>}
        </figure>
        <div>
          <p className="mb-1 text-xs text-zinc-500">軽い部品から組み直し</p>
          {rebuilt.isLoading || !rebuilt.data ? <Skeleton className="h-40" /> : (
            <div className="overflow-x-auto" data-testid="rebuilt-html">
              <style>{rebuilt.data.css}</style>
              {/* サーバーが文字をすべてエスケープして作った HTML（画像は同じサーバーの /assets だけ） */}
              <div dangerouslySetInnerHTML={{ __html: rebuilt.data.html }} />
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
