/** サーバー側で回る Job の進捗表示。取り込み・知識エッセンスの抽出など画面を閉じても続く処理で使う。
 *  pages/Knowledge.tsx にあった RagJobProgress をそのまま移した（知識エッセンスの抽出でも使うため共通へ）。 */
import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";

/** Job の progress（backend/app/jobs/service.py の set_progress）。取り込み（knowledge.pdf）は段 stage とページ page/pages も持つ。 */
export interface JobProgressInfo { status?: string; completed?: number | null; total?: number | null; stage?: string; page?: number; pages?: number }
/** 取り込みの段（backend/app/knowledge/ingest.py の PROGRESS_STAGES と同じ順）。 */
export const INGEST_STAGES: [string, string][] = [["text", "文字"], ["layout", "配置"], ["tables", "表"], ["graphs", "グラフ"], ["index", "索引"]];

export function JobProgress({ jobId, onFinished }: {
  jobId: string;
  onFinished: (job: { status: string; error: string; result?: Record<string, unknown> }) => void;
}) {
  const { data: job } = useQuery({
    queryKey: ["rag-job", jobId],
    queryFn: () => api<{ status: string; error: string; result?: Record<string, unknown>; progress?: JobProgressInfo }>(`/jobs/${jobId}`),
    refetchInterval: (q) => (q.state.data && !["queued", "running"].includes(q.state.data.status) ? false : 1200),
  });
  const status = job?.status;
  useEffect(() => {
    if (job && status && !["queued", "running"].includes(status)) onFinished(job);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status]);
  if (!job) return null;
  const p = job.progress;
  const stage = INGEST_STAGES.find(([id]) => id === p?.stage);
  const paged = stage && p?.pages ? { page: Math.min(p.page ?? 0, p.pages), pages: p.pages } : null;
  // 段とページが分かる取り込みは、ページの進みを帯にする（段は文字→配置→表・グラフ→索引と進み、ページは段の中で 0 から数え直す）
  const pct = paged ? Math.round((paged.page / paged.pages) * 100) : p?.total ? Math.round(((p.completed ?? 0) / p.total) * 100) : null;
  return (
    <div className="rounded-xl border border-zinc-200 p-3 dark:border-zinc-700">
      <p className="truncate text-xs text-zinc-500">
        {job.status === "queued" ? "開始待ち" : job.progress?.status || "処理中..."}
        {pct !== null && ` · ${pct}%`}
      </p>
      {stage && job.status === "running" && (
        <p className="mt-1 flex flex-wrap items-center gap-1 text-[11px] text-zinc-500" data-testid="job-stage" data-stage={stage[0]}>
          {INGEST_STAGES.map(([id, label]) => (
            <span key={id} aria-current={id === stage[0] ? "step" : undefined}
              className={`rounded-full px-2 py-0.5 ${id === stage[0] ? "bg-accent-600/15 font-semibold text-accent-700 dark:text-accent-300" : "bg-zinc-100 dark:bg-zinc-800"}`}>{label}</span>
          ))}
          {paged && <span className="num ml-1">{paged.page} / {paged.pages} ページ</span>}
        </p>
      )}
      {pct !== null && (
        <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-zinc-200 dark:bg-zinc-700">
          <div className="h-full rounded-full bg-accent-500 transition-all" style={{ width: `${pct}%` }} />
        </div>
      )}
      <p className="mt-1 text-[10px] text-zinc-400">サーバー側で実行中 — ブラウザを閉じても継続します</p>
    </div>
  );
}
