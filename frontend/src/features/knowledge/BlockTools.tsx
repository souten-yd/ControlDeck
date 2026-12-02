/** 図表 1 つ単位の読み直し（崩れた表・グラフを個別に再変換）。普段は閉じたまま（見比べの下の「図表の読み直し」を開いたときだけ。
 *  エキスパートでは開いた状態）。読み直し → 今の読みと並べて表示 → 採る／戻す。「崩れている」の印はその図表でその方法を選ばなくする。
 *  VLM へ渡すかはサーバーが入口の方針で決める。ここは呼ぶだけ。 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getModelJob } from "../../api/models";
import { knowledgeApi, type BlockShape } from "../../api/knowledge";
import { Skeleton, secondaryButtonClass } from "../../components/ui";
import { useToasts } from "../../stores";

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const btn = `${secondaryButtonClass} min-h-11 min-w-11`;

async function waitJob(id: string): Promise<void> {
  for (let i = 0; i < 400; i++) {
    const job = await getModelJob(id);
    if (job.status === "succeeded") return;
    if (["failed", "canceled", "interrupted"].includes(job.status)) throw new Error(job.error || "読み直せませんでした");
    await sleep(1500);
  }
  throw new Error("時間がかかっています（Jobs で続きを見られます）");
}

function Shape({ shape, label }: { shape: BlockShape | null; label: string }) {
  if (!shape) return <div><p className="mb-1 text-xs text-zinc-500">{label}</p><p className="text-xs text-zinc-500">（なし）</p></div>;
  return (
    <div className="min-w-0">
      <p className="mb-1 text-xs text-zinc-500">{label}{shape.method ? `（${shape.method}）` : ""}</p>
      <div className="max-h-64 overflow-auto rounded border border-zinc-200 p-1 text-xs dark:border-zinc-700">
        {shape.rows ? (
          <table className="w-full border-collapse">
            <tbody>{shape.rows.map((r, i) => <tr key={i}>{(r as unknown[]).map((c, j) => <td key={j} className="border border-zinc-200 px-1 dark:border-zinc-700">{String(c ?? "")}</td>)}</tr>)}</tbody>
          </table>
        ) : (shape.curves ?? []).map((c) => <pre key={c.name} className="mb-2 whitespace-pre-wrap font-mono">{c.name}{"\n"}{c.markdown}</pre>)}
      </div>
    </div>
  );
}

export function BlockTool({ docRef, blockId, kind, defaultOpen = false }: { docRef: string; blockId: string; kind: "表" | "グラフ"; defaultOpen?: boolean }) {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const [open, setOpen] = useState(defaultOpen);
  const [candidate, setCandidate] = useState<string | undefined>();
  const key = ["knowledge-block", docRef, blockId, candidate ?? ""];
  const view = useQuery({ queryKey: key, queryFn: () => knowledgeApi.blockPreview(docRef, blockId, candidate), enabled: open });
  const refresh = () => { qc.invalidateQueries({ queryKey: ["knowledge-block", docRef, blockId] }); qc.invalidateQueries({ queryKey: ["knowledge-rebuilt", docRef] }); };
  const reread = useMutation({
    mutationFn: async () => {
      const { job_id } = await knowledgeApi.blockReextract(docRef, blockId, "auto");
      await waitJob(job_id);
      return knowledgeApi.blockVersions(docRef, blockId);
    },
    onSuccess: (v) => { show("読み直しました。今の読みと並べています"); setCandidate(v.versions[v.versions.length - 1]?.id); refresh(); },
    onError: (e) => show(e instanceof Error ? e.message : String(e), "error"),
  });
  const adopt = useMutation({
    mutationFn: () => knowledgeApi.blockAdopt(docRef, blockId, candidate!),
    onSuccess: () => { show("この読みを採りました"); setCandidate(undefined); refresh(); },
    onError: (e) => show(e instanceof Error ? e.message : String(e), "error"),
  });
  const revert = useMutation({
    mutationFn: () => knowledgeApi.blockRevert(docRef, blockId),
    onSuccess: () => { show("一つ前の読みへ戻しました"); setCandidate(undefined); refresh(); },
    onError: (e) => show(e instanceof Error ? e.message : String(e), "error"),
  });
  const flag = useMutation({
    mutationFn: (method: string) => knowledgeApi.blockFlag(docRef, blockId, method),
    onSuccess: () => { show("「崩れている」の印を付けました（この図表ではこの方法を選びません）"); refresh(); },
    onError: (e) => show(e instanceof Error ? e.message : String(e), "error"),
  });
  const data = view.data;
  const currentMethod = data?.shown?.method ?? data?.methods?.chosen ?? "";
  return (
    <li className="rounded-lg border border-zinc-200 p-2 dark:border-zinc-800" data-testid={`block-tool-${blockId}`}>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <button className={btn} aria-expanded={open} onClick={() => setOpen(!open)}>{kind} {blockId}</button>
        <button className={btn} disabled={reread.isPending} onClick={() => { setOpen(true); reread.mutate(); }}>{reread.isPending ? "読み直し中…" : "読み直す"}</button>
        <button className={btn} disabled={!currentMethod || flag.isPending} onClick={() => flag.mutate(currentMethod)}>崩れている</button>
      </div>
      {open && (
        <div className="mt-2 space-y-2">
          {view.isLoading || !data ? <Skeleton className="h-24" /> : (
            <>
              <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                <Shape shape={data.shown} label="今の読み" />
                {candidate ? <Shape shape={data.candidate} label={`読み直し（${candidate}）`} /> : <p className="text-xs text-zinc-500">「読み直す」で別の方法の結果をここに並べます。</p>}
              </div>
              {candidate && (
                <div className="flex flex-wrap gap-2">
                  <button className={btn} disabled={adopt.isPending} onClick={() => adopt.mutate()}>この読みを採る</button>
                  <button className={btn} onClick={() => setCandidate(undefined)}>採らない</button>
                </div>
              )}
              <details>
                <summary className="min-h-11 cursor-pointer py-2 text-xs text-zinc-500">版の履歴（{data.versions.length}）と各方法の点数</summary>
                <ul className="space-y-1 text-xs text-zinc-600 dark:text-zinc-300">
                  {data.versions.map((v) => (
                    <li key={v.id}>
                      <button className="underline" onClick={() => setCandidate(v.id === data.current ? undefined : v.id)}>{v.id}</button>
                      {" "}{v.method} · 点数 {v.score ?? "—"}{v.id === data.current ? "（今）" : ""}
                    </li>
                  ))}
                  {Object.entries(data.methods?.methods ?? {}).map(([m, t]) => <li key={m}>{m}: {t.score ?? "—"}（{t.reason}）</li>)}
                  {data.flagged.length > 0 && <li>印: {data.flagged.join("・")}</li>}
                </ul>
                <button className={`${btn} mt-1`} disabled={revert.isPending || data.versions.length === 0} onClick={() => revert.mutate()}>一つ前へ戻す</button>
              </details>
            </>
          )}
        </div>
      )}
    </li>
  );
}

export function BlockTools({ docRef, page, expert }: { docRef: string; page: number; expert: boolean }) {
  const tables = useQuery({ queryKey: ["knowledge-tables", docRef], queryFn: () => knowledgeApi.tables(docRef) });
  const graphs = useQuery({ queryKey: ["knowledge-graphs", docRef], queryFn: () => knowledgeApi.graphs(docRef) });
  const items = [
    ...(tables.data?.tables ?? []).filter((t) => t.page === page).map((t) => ({ id: t.id, kind: "表" as const })),
    ...(graphs.data?.graphs ?? []).filter((g) => g.page === page).map((g) => ({ id: g.id, kind: "グラフ" as const })),
  ];
  if (items.length === 0) return null;
  return (
    <details className="mt-3" open={expert} data-testid="block-tools">
      <summary className="min-h-11 cursor-pointer py-2 text-xs text-zinc-500">図表の読み直し（このページ {items.length}）</summary>
      <ul className="space-y-2">{items.map((i) => <BlockTool key={i.id} docRef={docRef} blockId={i.id} kind={i.kind} defaultOpen={false} />)}</ul>
    </details>
  );
}
