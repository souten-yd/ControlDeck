import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { castApi, type CastPersonView, type LineRow } from "../../../api/projectCast";
import { ErrorLine, More, Section, inputClass, secondaryButtonClass } from "./castParts";

function Row({ project, row, busy, onReread }: { project: string; row: LineRow; busy: boolean; onReread?: () => void }) {
  return (
    <li className="space-y-1" data-testid="line-row">
      <p className="text-xs text-zinc-700 dark:text-zinc-200">{row.text}</p>
      {row.status === "review" && (
        <p className="text-xs text-amber-700 dark:text-amber-300">
          {row.reason ?? "要確認"}{row.cer != null ? `（誤り率 ${row.cer}）` : ""} · {row.attempts > 0 ? `試した回数 ${row.attempts}` : "今の音の評価"}
        </p>
      )}
      {row.heard && row.status !== "skipped" && (
        <p className="text-xs text-zinc-500" data-testid="line-heard">
          聞こえた文: {row.heard}{row.misread?.length ? `（誤読 ${row.misread.join("、")}）` : ""}
        </p>
      )}
      {row.status === "skipped" && <p className="text-xs text-zinc-500">{row.reason}</p>}
      {row.file && <audio controls preload="none" src={castApi.fileUrl(project, row.file)} className="h-9 w-full min-w-0 max-w-full" />}
      {onReread && <button type="button" className={secondaryButtonClass} disabled={busy} onClick={onReread}>この行を読み直す</button>}
    </li>
  );
}

/** 採用した声で全台詞を読み直した結果（ASR の関門の判定）。要確認の行を上に出し、1 行ずつ読み直せる。 */
export function LinesSection({ project, view, busy, run }: {
  project: string; view: CastPersonView; busy: boolean; run: (fn: () => Promise<unknown>) => void;
}) {
  const id = view.person.id;
  const summary = view.lines_summary;
  const [readings, setReadings] = useState("");
  const names = readings.split(/[,、\s]+/).filter(Boolean);
  const key = [summary?.at, summary?.job?.state, summary?.progress?.done].join("|");
  const report = useQuery({
    queryKey: ["project-cast-lines", project, id, key],
    queryFn: () => castApi.lines(project, id),
    enabled: !!summary && summary.total > 0,
  });
  if (!view.preset) return null;
  const rows = report.data?.report?.rows ?? [];
  const review = rows.filter((r) => r.status === "review");
  const skipped = rows.filter((r) => r.status === "skipped");
  const job = summary?.job;
  const progress = summary?.progress;
  return (
    <Section title="全台詞" hint={summary && summary.total > 0 ? `合格 ${summary.ok} · 要確認 ${summary.review} · 外した ${summary.skipped}（全 ${summary.total} 行）` : "採用した声で全台詞を読み直して、ASR で自動評価します"}
      right={job
        ? <button type="button" className={secondaryButtonClass} disabled={busy} onClick={() => run(() => castApi.linesCancel(project, id))}>取り消す</button>
        : <button type="button" className={secondaryButtonClass} disabled={busy} onClick={() => run(() => castApi.linesRebuild(project, id))}>全台詞を作り直す</button>}>
      {job && (
        <p className="rounded-xl bg-indigo-50 px-3 py-2 text-sm text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300" role="status">
          {job.state === "running" ? "作業中" : "順番待ち"}: 全台詞を作り直し{progress && progress.total > 0 ? `（台詞 ${progress.done}/${progress.total}）` : ""}
        </p>
      )}
      <ErrorLine error={summary?.error} busy={busy} onRetry={() => run(() => castApi.retry(project, id, "lines"))} />
      {summary && summary.total > 0 && !summary.complete && !job && <p className="text-xs text-amber-700">途中で止まっています（読んだ分は残っています）。</p>}
      {review.length > 0 && (
        <>
          <label className="block text-xs text-zinc-500">読みの辞書（足して読み直すとき。複数は , で区切る）
            <input className={inputClass} value={readings} onChange={(e) => setReadings(e.target.value)} placeholder="例: names-ja" />
          </label>
          <ul className="space-y-3" aria-label="要確認の台詞">
            {review.map((r) => (
              <Row key={r.id} project={project} row={r} busy={busy || !!job}
                onReread={() => run(() => castApi.linesRebuild(project, id, { only: [r.id], readings: names }))} />
            ))}
          </ul>
        </>
      )}
      {rows.length > 0 && (
        <More summary={`全部の台詞（${rows.length}）`}>
          <ul className="space-y-3">
            {rows.filter((r) => r.status !== "review").slice(0, 200).map((r) => <Row key={r.id} project={project} row={r} busy />)}
          </ul>
          {skipped.length > 0 && <p className="text-xs text-zinc-500">外した行 {skipped.length}（独白・鳴き声は読ませません）</p>}
        </More>
      )}
    </Section>
  );
}
