import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { castApi, type AllLinesPerson, type BulkAction, type BulkPlan } from "../../../api/projectCast";
import { More, inputClass, primaryButtonClass, secondaryButtonClass } from "./castParts";

const ACTIONS: { key: BulkAction; label: string; hint: string }[] = [
  { key: "review", label: "要確認の行だけ読み直す", hint: "ASR で不合格だった行だけ、各人の今の声で読み直します。" },
  { key: "rebuild", label: "全台詞を作り直す", hint: "各人の今の声（採用した声か取り込んだ声）で全部の台詞を読み直します。" },
  { key: "asr", label: "今の音を ASR で評価し直す", hint: "作り直さず、今の音を聞き取りだけし直して合否を付けます。" },
];

export function duration(seconds: number): string {
  if (seconds < 90) return `約 ${Math.max(1, Math.round(seconds))} 秒`;
  const minutes = Math.round(seconds / 60);
  return minutes < 90 ? `約 ${minutes} 分` : `約 ${(minutes / 60).toFixed(1)} 時間`;
}

const target = (p: AllLinesPerson) => p.total - p.skipped;
const versionLabel = (p: AllLinesPerson) => (!p.has_voice ? "声なし" : p.imported_voice && p.version === 0 ? "取り込んだ声（版 0）" : `版 ${p.version}`);

/** 全員の台詞の一覧（畳んだ節）。人ごとの合格・要確認・外した・未評価と、まとめての操作。 */
export function AllLinesBox({ project, canRun, show, onOpen, onChanged }: {
  project: string; canRun: boolean; show: (m: string, kind?: "error") => void; onOpen: (id: string) => void; onChanged: () => void;
}) {
  const queryClient = useQueryClient();
  const [opened, setOpened] = useState(false);
  const [onlyReview, setOnlyReview] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [plan, setPlan] = useState<BulkPlan | null>(null);
  const [prefix, setPrefix] = useState<string | null>(null);
  const query = useQuery({
    queryKey: ["project-cast-all-lines", project], queryFn: () => castApi.allLines(project), enabled: opened,
    refetchInterval: (q) => ((q.state.data?.total.working ?? 0) > 0 ? 3000 : false),
  });
  const data = query.data;
  const refresh = () => { void queryClient.invalidateQueries({ queryKey: ["project-cast-all-lines", project] }); onChanged(); };
  const ids = picked.length ? picked : null;
  const askPlan = useMutation({
    mutationFn: (action: BulkAction) => castApi.bulkPlan(project, action, ids),
    onSuccess: setPlan, onError: (e) => show(e instanceof Error ? e.message : "見積もれません", "error"),
  });
  const start = useMutation({
    mutationFn: (action: BulkAction) => castApi.bulkStart(project, action, ids),
    onSuccess: (r) => { show(`${r.people.length} 人分を作業列へ入れました`); setPlan(null); refresh(); },
    onError: (e) => show(e instanceof Error ? e.message : "作業列へ入れられません", "error"),
  });
  const cancel = useMutation({
    mutationFn: () => castApi.bulkCancel(project),
    onSuccess: (r) => { show(`${r.stopped} 人の作業を止めました（動いている分はいまの 20 行の後）`); refresh(); },
    onError: (e) => show(e instanceof Error ? e.message : "取り消せません", "error"),
  });
  const importer = useMutation({
    mutationFn: (one: string | null) => castApi.importVoices(project, one ? [one] : ids, (prefix ?? data?.voice_prefix ?? "").trim()),
    onSuccess: (r) => {
      show(`取り込んだ声 ${r.imported.length} 人 · 見つからない ${r.missing.length} 人${r.ambiguous.length ? ` · 同名が複数 ${r.ambiguous.length} 人` : ""}`);
      refresh();
    },
    onError: (e) => show(e instanceof Error ? e.message : "取り込めません", "error"),
  });
  const people = (data?.people ?? []).filter((p) => !onlyReview || p.review > 0);
  const t = data?.total;
  const toggle = (id: string) => setPicked((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]));
  const scope = picked.length ? `選んだ ${picked.length} 人` : "全員";
  const rebuildScope = picked.length ? `選んだ ${picked.length} 人` : `声を作り直した人（台詞が前の声のまま ${t?.stale ?? 0} 人）`;
  return (
    <details className="rounded-2xl border border-zinc-200 p-3 dark:border-zinc-800" data-testid="all-lines"
      onToggle={(e) => setOpened((e.currentTarget as HTMLDetailsElement).open)}>
      <summary className="min-h-8 cursor-pointer select-none text-sm font-semibold">全員の台詞</summary>
      {opened && query.isLoading && <p className="mt-2 text-xs text-zinc-500">読み込んでいます…</p>}
      {opened && query.error && <p className="mt-2 text-xs text-red-600">{query.error instanceof Error ? query.error.message : "読み込めません"}</p>}
      {t && data && (
        <div className="mt-2 space-y-3">
          <p className="text-xs text-zinc-600 dark:text-zinc-300" data-testid="all-lines-total">
            {t.people} 人 · 合格 {t.ok}/{t.total - t.skipped} · 要確認 {t.review}（{t.with_review} 人）· 外した {t.skipped} · 未評価 {t.pending}
            {t.working > 0 ? ` · 作業中 ${t.working} 人` : ""}
          </p>
          <label className="flex min-h-11 items-center gap-2 text-xs">
            <input type="checkbox" checked={onlyReview} onChange={(e) => setOnlyReview(e.target.checked)} />要確認がある人だけ
          </label>
          <ul className="space-y-1" aria-label="人ごとの台詞">
            {people.map((p) => (
              <li key={p.id} className="space-y-0.5 border-t border-zinc-100 py-1 first:border-t-0 dark:border-zinc-800" data-testid="all-lines-row">
                <div className="flex items-center gap-2">
                  {canRun && <input type="checkbox" aria-label={`${p.name} を選ぶ`} className="h-5 w-5 shrink-0" checked={picked.includes(p.id)} onChange={() => toggle(p.id)} />}
                  <button type="button" className="min-h-9 min-w-0 flex-1 truncate text-left text-sm font-medium" onClick={() => onOpen(p.id)}>{p.name}</button>
                  <span className="shrink-0 text-[11px] text-zinc-500">{versionLabel(p)}</span>
                </div>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 pl-7">
                  <span className="text-[11px]">合格 {p.ok}/{target(p)}</span>
                  {p.review > 0 && <span className="rounded-full bg-orange-100 px-2 text-[11px] font-semibold text-orange-700 dark:bg-orange-500/20 dark:text-orange-300">要確認 {p.review}</span>}
                  {p.stale && <span className="rounded-full bg-amber-100 px-2 text-[11px] font-semibold text-amber-800 dark:bg-amber-500/20 dark:text-amber-200">台詞が前の声のまま</span>}
                  {p.pending > 0 && <span className="text-[11px] text-zinc-500">未評価 {p.pending}</span>}
                  {p.skipped > 0 && <span className="text-[11px] text-zinc-400">外した {p.skipped}</span>}
                  {p.job && <span className="text-[11px] text-indigo-600">{p.job.state === "running" ? "作業中" : "順番待ち"}{p.progress ? ` ${p.progress.done}/${p.progress.total}` : ""}</span>}
                  {p.error && <span className="text-[11px] text-red-600">失敗</span>}
                  {canRun && !p.has_voice && (
                    <button type="button" className={secondaryButtonClass} disabled={importer.isPending} onClick={() => importer.mutate(p.id)}>今の声を取り込む</button>
                  )}
                </div>
              </li>
            ))}
          </ul>
          {canRun && (
            <div className="space-y-2">
              <p className="text-xs text-zinc-500">まとめての操作。対象は、読み直し・評価が {scope}、全台詞の作り直しが {rebuildScope}。押すと見積もりを出し、確かめてから作業列へ入れます。GPU は 1 本ずつです。</p>
              <div className="flex flex-wrap gap-2">
                {ACTIONS.map((a) => (
                  <button key={a.key} type="button" className={secondaryButtonClass} disabled={askPlan.isPending} title={a.hint}
                    onClick={() => askPlan.mutate(a.key)}>{a.label}</button>
                ))}
                {t.working > 0 && <button type="button" className={secondaryButtonClass} disabled={cancel.isPending} onClick={() => cancel.mutate()}>作業を取り消す</button>}
                {picked.length > 0 ? <button type="button" className={secondaryButtonClass} onClick={() => setPicked([])}>選びを外す</button>
                  : <button type="button" className={secondaryButtonClass} onClick={() => setPicked((data?.people ?? []).map((p) => p.id))}>全員を選ぶ</button>}
              </div>
              {plan && (
                <div className="space-y-2 rounded-xl bg-indigo-50 p-3 text-sm dark:bg-indigo-500/10" role="status" data-testid="bulk-plan">
                  <p className="font-semibold">{ACTIONS.find((a) => a.key === plan.action)?.label}</p>
                  <p>{plan.people.length} 人 · {plan.rows} 行 · 見込み {duration(plan.seconds)}（1 行 {plan.seconds_per_line} 秒の概算）</p>
                  {plan.excluded.length > 0 && (
                    <More summary={`対象にならない ${plan.excluded.length} 人`}>
                      <ul className="space-y-0.5 text-xs text-zinc-600 dark:text-zinc-300">
                        {plan.excluded.map((x) => <li key={x.id}>{x.name}: {x.reason}</li>)}
                      </ul>
                    </More>
                  )}
                  <div className="flex gap-2">
                    <button type="button" className={primaryButtonClass} disabled={start.isPending || plan.people.length === 0} onClick={() => start.mutate(plan.action)}>作業列へ入れる</button>
                    <button type="button" className={secondaryButtonClass} onClick={() => setPlan(null)}>やめる</button>
                  </div>
                </div>
              )}
              <More summary="今の声を SonicForge から取り込む（版 0・声は作り直しません）">
                <label className="block text-xs text-zinc-500">声の名前の決まり（接頭辞 + 人物 id。例: 作品名-irodori-）
                  <input className={inputClass} value={prefix ?? data.voice_prefix} placeholder="例: ChaosHead-irodori-" onChange={(e) => setPrefix(e.target.value)} />
                </label>
                <button type="button" className={secondaryButtonClass} disabled={importer.isPending || !(prefix ?? data.voice_prefix).trim()} onClick={() => importer.mutate(null)}>
                  {scope}の今の声を取り込む
                </button>
                <p className="text-[11px] text-zinc-500">採用した声が無い人だけが対象です。台詞の asr（過去の評価）があれば、そのまま合否に使います（GPU は使いません）。</p>
              </More>
            </div>
          )}
        </div>
      )}
    </details>
  );
}
