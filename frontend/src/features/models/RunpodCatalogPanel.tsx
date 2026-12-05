/** RunPod の「使えるもの目録」（Models の RunPod タブ）。用途ごとに、動かせる公開の重み × 必要な VRAM × 適した GPU（実カタログの単価）× Pod か Serverless か。
 *  普段は 1 行の説明と行ごとのカードだけ。選び方の細則・出典・ライセンス・版はエキスパートで開く。
 *  「この構成で用意する」は見積り（今日の残り・1 日の上限）を見せて確認してから。守り（区分・上限）は backend が掛ける。 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useToasts } from "../../stores";
import { BottomSheet, Skeleton, primaryButtonClass, secondaryButtonClass } from "../../components/ui";
import { useExpert } from "../../components/ExpertSwitch";
import {
  estimateRunpodCatalog, fetchRunpodCatalog, fetchRunpodEvals, prepareRunpodCatalog, runpodCatalogKey, runpodEvalsKey, runpodKey, runpodOverviewKey, saveRunpodSettings,
  startRunpodEval, type CatalogEstimate, type CatalogGpuOption, type CatalogPlan, type CatalogRow, type EvalRecord, type RunpodCatalog,
} from "../../api/runpod";
import { nodesKey } from "../../api/inferenceNodes";

const usd = (n: number | null | undefined) => (n == null ? "未確認" : `${n.toFixed(2)} ドル`);
const SHAPE_LABEL = { pod: "Pod", serverless: "Serverless" } as const;
type Shape = keyof typeof SHAPE_LABEL;

function PlanLine({ shape, plan, recommended }: { shape: Shape; plan?: CatalogPlan; recommended: boolean }) {
  return (
    <div data-catalog-plan={shape} className="min-w-0 rounded-xl bg-zinc-50 p-2 text-xs dark:bg-zinc-800/60">
      <p className="font-semibold">{SHAPE_LABEL[shape]}{recommended && <span className="ml-1 rounded-full bg-accent-50 px-1.5 py-0.5 text-[10px] text-accent-700 dark:bg-accent-900/30 dark:text-accent-300">おすすめ</span>}</p>
      {plan?.ok
        ? <p className="mt-0.5 break-words">{plan.gpu} ×{plan.count}・{usd(plan.rate_per_hr)}/時間・{plan.hours} 時間で目安 {usd(plan.est_usd)}</p>
        : <p className="mt-0.5 break-words text-zinc-500">{plan?.reason ?? "価格・在庫が未確認"}</p>}
    </div>
  );
}

const AVAIL: Record<string, string> = { HIGH: "在庫 多", MEDIUM: "在庫 中", LOW: "在庫 少", NONE: "在庫 なし" };
export function GpuSelect({ options, value, onChange, id }: { options: CatalogGpuOption[]; value: string; onChange: (v: string) => void; id: string }) {
  if (!options.length) return null;
  return (
    <>
      <label htmlFor={id} className="mt-3 block text-xs font-medium">GPU（必要な VRAM を満たす候補。既定は最安）</label>
      <select id={id} data-catalog-gpu value={value} onChange={(e) => onChange(e.target.value)}
        className="min-h-11 w-full rounded-xl border border-zinc-300 bg-white px-3 text-sm dark:border-zinc-700 dark:bg-zinc-900">
        {options.map((o, i) => <option key={o.gpu_id} value={o.gpu_id}>{o.name} ×{o.count}・{o.rate_per_hr.toFixed(2)} ドル/時間・{AVAIL[o.availability] ?? "在庫 未確認"}{i === 0 ? "（最安）" : ""}</option>)}
      </select>
    </>
  );
}

function PrepareSheet({ row, shape, onClose }: { row: CatalogRow; shape: Shape; onClose: () => void }) {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const [hours, setHours] = useState(String(row.plans[shape]?.hours ?? (shape === "pod" ? 2 : 0.5)));
  const [est, setEst] = useState<CatalogEstimate | null>(null);
  const options = row.plans[shape]?.options ?? [];
  const [gpu, setGpu] = useState(options[0]?.gpu_id ?? "");
  const body = { entry_id: row.id, shape, hours: Number(hours) || undefined, gpu_id: gpu || undefined };
  const check = useMutation({ mutationFn: () => estimateRunpodCatalog(body), onSuccess: setEst, onError: (e) => { setEst(null); show(e instanceof Error ? e.message : "見積れませんでした", "error"); } });
  const prepare = useMutation({
    mutationFn: () => prepareRunpodCatalog({ ...body, data_class: "public", confirm: true }),
    onSuccess: () => { show("用意しました。使い終わったら ControlDeck が止めます"); qc.invalidateQueries({ queryKey: runpodOverviewKey }); qc.invalidateQueries({ queryKey: nodesKey }); qc.invalidateQueries({ queryKey: runpodCatalogKey }); onClose(); },
    onError: (e) => show(e instanceof Error ? e.message : "用意できませんでした", "error"),
  });
  return (
    <BottomSheet title="この構成で用意する" onClose={onClose}>
      <p className="text-sm font-medium break-words">{row.title}・{SHAPE_LABEL[shape]}</p>
      <p className="mt-1 text-xs text-zinc-500 break-all">{row.model}</p>
      <GpuSelect id="cat-gpu" options={options} value={gpu} onChange={(v) => { setGpu(v); setEst(null); }} />
      <label htmlFor="cat-hours" className="mt-3 block text-xs font-medium">使う時間の見込み（時間）</label>
      <input id="cat-hours" inputMode="decimal" value={hours} onChange={(e) => { setHours(e.target.value); setEst(null); }}
        className="min-h-11 w-full rounded-xl border border-zinc-300 bg-white px-3 text-sm dark:border-zinc-700 dark:bg-zinc-900" />
      <button type="button" className={`mt-3 w-full ${secondaryButtonClass}`} disabled={check.isPending} onClick={() => check.mutate()}>見積りを確かめる</button>
      {est && (
        <div data-catalog-estimate className="mt-3 rounded-xl border border-zinc-200 p-3 text-xs dark:border-zinc-800">
          {est.ok ? (<>
            <p className="text-sm font-semibold">見込み {usd(est.est_usd)}</p>
            <p className="mt-1 break-words">{est.gpu} ×{est.count}・{usd(est.rate_per_hr)}/時間・{est.hours} 時間（Pod は起動の 15 分を含む）</p>
            <p className="mt-1">今日の残り {usd(est.remaining_usd)}（1 日の上限 {usd(est.limit_usd)}・使用済み {usd(est.spent_usd)}）</p>
            <p className="mt-1 text-zinc-500">送るのは公開の資料だけです。守る資料・区分が分からない仕事は RunPod へ送りません。</p>
          </>) : <p className="text-amber-700 dark:text-amber-300">{est.reason}</p>}
        </div>
      )}
      <button type="button" data-catalog-prepare className={`mt-3 w-full ${primaryButtonClass}`} disabled={!est?.ok || prepare.isPending} onClick={() => prepare.mutate()}>
        {prepare.isPending ? "用意しています（数分かかることがあります）" : "確認して用意する"}
      </button>
    </BottomSheet>
  );
}

const fmt = (n: number | null | undefined, d = 1) => (n == null ? "未計測" : n.toFixed(d));

function EvalResult({ rec }: { rec: EvalRecord }) {
  return (
    <div data-eval-result={rec.ok ? "ok" : "ng"} className="rounded-xl border border-zinc-200 p-3 text-xs dark:border-zinc-800">
      <p className="font-semibold">{rec.ok ? "動きました" : "うまくいきませんでした"}・{rec.title}</p>
      {rec.error && <p className="mt-1 break-words text-amber-700 dark:text-amber-300">{rec.error}</p>}
      <p className="mt-1 break-words">{rec.gpu ? `${rec.gpu} ×${rec.count}・` : ""}起動まで {fmt(rec.startup_s)} 秒・推論 {fmt(rec.infer_s, 2)} 秒
        {rec.kind === "embedding" ? `・${rec.dims ?? "?"} 次元` : `・${fmt(rec.tok_s)} トークン/秒`}</p>
      <p className="mt-1">かかった費用の目安 {rec.cost_usd.toFixed(3)} ドル（上限 {rec.max_usd} ドル）・Pod は{rec.deleted ? "削除しました" : "削除できていません（期限切れの掃除が消します）"}</p>
    </div>
  );
}

function EvalSheet({ row, onClose }: { row: CatalogRow; onClose: () => void }) {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const options = row.plans.pod?.options ?? [];
  const [gpu, setGpu] = useState(options[0]?.gpu_id ?? "");
  const picked = options.find((o) => o.gpu_id === gpu) ?? options[0];
  const { data } = useQuery({ queryKey: runpodEvalsKey, queryFn: fetchRunpodEvals, refetchInterval: (q) => (q.state.data?.running ? 3000 : false) });
  const start = useMutation({
    mutationFn: () => startRunpodEval({ entry_id: row.id, gpu_id: gpu || undefined, confirm: true }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: runpodEvalsKey }); },
    onError: (e) => show(e instanceof Error ? e.message : "始められませんでした", "error"),
  });
  const running = data?.running?.entry_id === row.id;
  const last = data?.history.find((h) => h.entry_id === row.id);
  return (
    <BottomSheet title="試しに動かす" onClose={onClose}>
      <p className="text-sm font-medium break-words">{row.title}</p>
      <p className="mt-1 break-words text-xs text-zinc-500">最小の構成で Pod を起こし、1 回だけ推論して、速さ・起動までの秒・費用を記録して、Pod を止めて消します。送るのは決まった短い文だけ（公開の区分）です。</p>
      <GpuSelect id="eval-gpu" options={options} value={gpu} onChange={setGpu} />
      <p data-eval-cost className="mt-2 text-xs">1 回の上限 0.5 ドル（見込み {picked ? `${(picked.rate_per_hr * 0.5).toFixed(2)} ドル＝単価 × 30 分` : "未確認"}）。上限を超える GPU は作りません。失敗しても必ず消します。</p>
      <button type="button" data-eval-start className={`mt-3 w-full ${primaryButtonClass}`} disabled={running || start.isPending || !!data?.running} onClick={() => start.mutate()}>
        {running ? "実行中です（数分かかります）" : "確認して試す"}
      </button>
      {last && !running && <div className="mt-3"><EvalResult rec={last} /></div>}
    </BottomSheet>
  );
}

function EvalHistory({ items }: { items: EvalRecord[] }) {
  if (!items.length) return null;
  return (
    <section data-eval-history className="mb-3 rounded-2xl border border-zinc-200 p-3 dark:border-zinc-800">
      <h4 className="text-xs font-semibold">試しに動かした履歴</h4>
      <ul className="mt-2 grid gap-2">
        {items.slice(0, 5).map((h) => <li key={`${h.at}-${h.pod_id}`}><p className="mb-1 text-[11px] text-zinc-500">{new Date(h.at * 1000).toLocaleString("ja-JP")}</p><EvalResult rec={h} /></li>)}
      </ul>
    </section>
  );
}

function RowCard({ row, uses, expert, onPrepare, onEval }: { row: CatalogRow; uses: Record<string, string>; expert: boolean; onPrepare: (shape: Shape) => void; onEval: () => void }) {
  return (
    <li data-catalog-row={row.id} className="min-w-0 rounded-2xl border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
        <h4 className="min-w-0 break-words text-sm font-semibold">{row.title}</h4>
        <span className="text-[11px] text-zinc-500">{row.use.map((u) => uses[u] ?? u).join("・")}</span>
      </div>
      <p className="mt-0.5 break-all text-[11px] text-zinc-500">{row.model || "重みは未公開"}</p>
      <p className="mt-1 text-xs">
        重み {row.weights_gb != null ? `約 ${row.weights_gb} GB` : "未確認"}・必要な VRAM の目安 {row.vram_need_gb != null ? `約 ${row.vram_need_gb} GB` : "未確認"}
      </p>
      {row.engine && row.engine !== "vllm" && (
        <p data-catalog-engine className="mt-1 text-xs text-zinc-600 dark:text-zinc-300">
          エンジン: {row.engine === "strata" ? "Strata" : "Maya"}（GPU 1 枚＋RAM {row.ram_gb ?? "?"} GB＋ディスク {row.disk_gb ?? "?"} GB）
          ・重みを置くボリューム {row.volume_gb ?? "?"} GB は月 {row.volume_usd_month ?? "?"} ドル（Pod を消しても残り、消すまで課金が続きます）
        </p>
      )}
      {row.serve ? (<>
        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          <PlanLine shape="pod" plan={row.plans.pod} recommended={row.recommended_shape === "pod"} />
          <PlanLine shape="serverless" plan={row.plans.serverless} recommended={row.recommended_shape === "serverless"} />
        </div>
        {(["pod", "serverless"] as const).map((s) => row.shapes && !row.shapes[s].ok && row.shapes[s].reason && (
          <p key={s} data-catalog-shape-reason={s} className="mt-1 break-words text-[11px] text-zinc-500">{SHAPE_LABEL[s]}は使えません: {row.shapes[s].reason}</p>
        ))}
        <div className="mt-2 flex flex-wrap gap-2">
          {(["pod", "serverless"] as const).map((s) => (
            <button key={s} type="button" data-catalog-go={s} disabled={!row.plans[s]?.ok} onClick={() => onPrepare(s)}
              className={`min-h-11 rounded-xl px-3 text-xs font-medium disabled:opacity-40 ${row.recommended_shape === s ? "bg-accent-600 text-white" : "bg-zinc-100 dark:bg-zinc-800"}`}>
              {SHAPE_LABEL[s]}で用意する
            </button>
          ))}
          {row.eval_ok && <button type="button" data-catalog-eval disabled={!row.plans.pod?.ok} onClick={onEval} className="min-h-11 rounded-xl border border-zinc-300 px-3 text-xs font-medium disabled:opacity-40 dark:border-zinc-700">試しに動かす</button>}
        </div>
      </>) : <p data-catalog-unavailable className="mt-2 break-words rounded-xl bg-zinc-50 p-2 text-xs text-zinc-600 dark:bg-zinc-800/60 dark:text-zinc-300">用意できません: {row.serve_note}</p>}
      {expert && (
        <dl data-catalog-detail className="mt-2 grid gap-0.5 text-[11px] text-zinc-500">
          <div>ライセンス: {row.license || "未確認"}・量子化: {row.quant || "-"}・総 {row.params_b ?? "?"}B／有効 {row.active_b ?? "-"}B</div>
          {row.notes && <div className="break-words">{row.notes}</div>}
          <div className="break-all">出典: <a className="underline" href={row.source} target="_blank" rel="noreferrer">{row.source}</a></div>
        </dl>
      )}
    </li>
  );
}

export function RunpodCatalogPanel() {
  const expert = useExpert();
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const { data, isLoading, error } = useQuery({ queryKey: runpodCatalogKey, queryFn: fetchRunpodCatalog, staleTime: 60_000 });
  const [use, setUse] = useState("all");
  const [sheet, setSheet] = useState<{ row: CatalogRow; shape: Shape } | null>(null);
  const [evalRow, setEvalRow] = useState<CatalogRow | null>(null);
  const evals = useQuery({ queryKey: runpodEvalsKey, queryFn: fetchRunpodEvals, refetchInterval: (q) => (q.state.data?.running ? 3000 : false) });
  const limit5 = useMutation({
    mutationFn: () => saveRunpodSettings({ daily_limit_usd: 5 }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: runpodCatalogKey }); qc.invalidateQueries({ queryKey: runpodKey }); show("1 日の上限を 5 ドルにしました"); },
    onError: (e) => show(e instanceof Error ? e.message : "変えられませんでした", "error"),
  });
  if (isLoading) return <Skeleton className="h-40 w-full" />;
  if (error || !data) return <p className="text-sm text-red-600">目録を読めませんでした</p>;
  const cat: RunpodCatalog = data;
  const rows = cat.rows.filter((r) => use === "all" || r.use.includes(use));
  return (
    <div data-runpod-catalog className="min-w-0">
      <section className="mb-3 rounded-2xl border border-zinc-200 p-3 text-sm dark:border-zinc-800">
        <p data-catalog-oneline className="break-words">{cat.guide.one_line}</p>
        <p className="mt-1 text-xs text-zinc-600 dark:text-zinc-300">
          今日 {usd(cat.spend_today)}{cat.daily_limit_usd ? ` / 1 日の上限 ${usd(cat.daily_limit_usd)}（残り ${usd(cat.remaining_usd)}）` : "・1 日の上限が未設定です"}
        </p>
        {!cat.daily_limit_usd && cat.key_set && (
          <button type="button" className={`mt-2 ${secondaryButtonClass}`} disabled={limit5.isPending} onClick={() => limit5.mutate()}>1 日の上限を 5 ドルにする</button>
        )}
        {cat.live_note && <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">{cat.live_note}</p>}
        {expert && (
          <div data-catalog-guide className="mt-3 border-t border-zinc-200 pt-2 text-xs dark:border-zinc-800">
            <h4 className="font-semibold">選び方の決まり</h4>
            <ul className="mt-1 grid gap-1.5">
              {cat.guide.rules.map((r) => <li key={r.when} className="break-words"><b>{r.choose === "none" ? "RunPod へ送らない" : SHAPE_LABEL[r.choose]}</b>: {r.when}<br /><span className="text-zinc-500">{r.why}</span></li>)}
            </ul>
            <ul className="mt-2 grid list-disc gap-1 pl-4 text-zinc-600 dark:text-zinc-300">
              {cat.guide.details.map((d) => <li key={d} className="break-words">{d}</li>)}
            </ul>
            <p className="mt-2 break-all text-[11px] text-zinc-500">目録の版 {cat.version}・出典: {Object.values(cat.guide.sources).join(" ・ ")}</p>
          </div>
        )}
      </section>
      <div className="mb-3 flex flex-wrap gap-2" role="group" aria-label="用途で絞る">
        {[["all", "すべて"], ...Object.entries(cat.uses)].map(([id, label]) => (
          <button key={id} type="button" aria-pressed={use === id} onClick={() => setUse(id)}
            className={`min-h-11 rounded-full px-3 text-xs font-medium ${use === id ? "bg-accent-600 text-white" : "bg-zinc-100 dark:bg-zinc-800"}`}>{label}</button>
        ))}
      </div>
      {evals.data?.running && <p data-eval-running className="mb-3 rounded-xl bg-accent-50 p-2 text-xs dark:bg-accent-900/20">試しに動かしています: {evals.data.running.title}（数分かかります。終わると Pod は自動で消えます）</p>}
      <EvalHistory items={evals.data?.history ?? []} />
      <ul className="grid gap-3 lg:grid-cols-2">
        {rows.map((r) => <RowCard key={r.id} row={r} uses={cat.uses} expert={expert} onPrepare={(shape) => setSheet({ row: r, shape })} onEval={() => setEvalRow(r)} />)}
      </ul>
      {evalRow && <EvalSheet row={evalRow} onClose={() => setEvalRow(null)} />}
      {sheet && <PrepareSheet row={sheet.row} shape={sheet.shape} onClose={() => setSheet(null)} />}
    </div>
  );
}
