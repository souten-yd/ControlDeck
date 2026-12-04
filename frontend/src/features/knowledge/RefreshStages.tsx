/** 読み直す段を選んで、古い文書を原本から読み直す（reader/refresh）。作り直しの画面（全体）と本の詳細（1 冊）で共通。
 *  段ごとに「古い文書の数」を出し、既定は古い段を全部。VLM を使う段（表・グラフ）は件数と目安の時間を出し、
 *  選んだときだけ VLM を使う（選ばない読み直しは機械だけ）。1 冊のときは refs でその冊だけ。 */
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { knowledgeApi, READER_STAGES } from "../../api/knowledge";
import { primaryButtonClass } from "../../components/ui";
import { useToasts } from "../../stores";

const minutes = (sec: number) => (sec < 90 ? `約 ${Math.max(1, sec)} 秒` : sec < 5400 ? `約 ${Math.round(sec / 60)} 分` : `約 ${(sec / 3600).toFixed(1)} 時間`);

export function RefreshStages({ refs, quality, exclusive, onStarted, startLabel = "選んだ段を読み直す" }: {
  refs?: string[]; quality?: string; exclusive?: boolean; onStarted: (jobId: string) => void; startLabel?: string;
}) {
  const show = useToasts((s) => s.show);
  const [picked, setPicked] = useState<Record<string, boolean>>({});       // 触った段だけ持つ。触っていない段は「古ければ選ぶ」
  const base = useQuery({ queryKey: ["knowledge-reader-stages", refs?.join(",") ?? "", quality ?? ""], staleTime: 0,
    queryFn: () => knowledgeApi.readerRefreshPlan(quality, { stages: [...READER_STAGES], refs }) });
  const by = base.data?.by_stage;
  const on = (st: string) => picked[st] ?? Boolean((by?.[st]?.stale ?? 0) > 0);
  const chosen = READER_STAGES.filter(on);
  const run = useMutation({
    mutationFn: () => knowledgeApi.readerRefresh(false, quality, exclusive, { stages: chosen, refs }),
    onSuccess: ({ job_id }) => { show("読み直しを始めました"); onStarted(job_id); },
    onError: (e) => show(e instanceof Error ? e.message : String(e), "error"),
  });
  if (base.isError) return <p className="text-sm text-zinc-500">読み直す段を調べられませんでした。</p>;
  if (!by) return <p className="text-sm text-zinc-500">調べています…</p>;
  const staleAny = READER_STAGES.some((st) => by[st].stale > 0);
  const vlmChosen = chosen.filter((st) => by[st].vlm);
  const eta = by.tables.eta_seconds && chosen.includes("tables") ? by.tables.eta_seconds : 0;
  return (
    <div className="space-y-2" data-testid="refresh-stages">
      <ul className="divide-y divide-zinc-200 rounded-xl border border-zinc-200 dark:divide-zinc-800 dark:border-zinc-800">
        {READER_STAGES.map((st) => {
          const i = by[st];
          return (
            <li key={st}>
              <label className="flex min-h-11 items-start gap-3 px-3 py-2 text-sm">
                <input type="checkbox" className="mt-0.5 h-5 w-5 shrink-0 accent-accent-600" checked={on(st)} data-testid={`stage-${st}`}
                  onChange={(e) => setPicked((p) => ({ ...p, [st]: e.target.checked }))} />
                <span className="min-w-0 flex-1">
                  <span className="[overflow-wrap:anywhere]">{i.label}<span className="num ml-1 text-xs text-zinc-400">v{i.version}</span></span>
                  {i.vlm && <span className="ml-2 rounded-full bg-sky-100 px-2 py-0.5 text-[11px] text-sky-800 dark:bg-sky-900/40 dark:text-sky-200">モデルで読む</span>}
                  {i.vlm && i.stale > 0 && (
                    <span className="num block text-xs text-zinc-500">{i.tables > 0 ? `表 ${i.tables} 件（${i.pages} ページ）` : `${i.pages} ページ`}{st === "tables" && i.eta_seconds ? ` · 目安 ${minutes(i.eta_seconds)}` : ""}</span>
                  )}
                </span>
                <span className={`num shrink-0 text-xs ${i.stale > 0 ? "font-semibold text-amber-700 dark:text-amber-300" : "text-zinc-500"}`}>{i.stale > 0 ? `古い ${i.stale} 件` : "最新"}</span>
              </label>
            </li>
          );
        })}
      </ul>
      <p className="text-xs leading-relaxed text-zinc-500">
        {vlmChosen.length > 0 ? `${vlmChosen.map((st) => by[st].label).join("・")}はモデル（この PC の VLM）で読みます${eta ? `（表は目安 ${minutes(eta)}）` : ""}。`
          : "表・グラフを選ばない読み直しは、機械の読み取りだけで進みます（モデルは使いません。表・グラフは機械の方法で読み直します）。"}
      </p>
      <button className={`${primaryButtonClass} w-full`} disabled={run.isPending || chosen.length === 0 || (!staleAny && chosen.length === 0)} data-testid="refresh-go" onClick={() => run.mutate()}>
        {run.isPending ? "始めています…" : chosen.length === 0 ? (staleAny ? "段を選んでください" : "すべて最新です") : startLabel}
      </button>
    </div>
  );
}
