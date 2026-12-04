/** RunPod の「使えるもの目録」（Models の RunPod タブ）。用途ごとに、動かせる公開の重み × 必要な VRAM × 適した GPU（実カタログの単価）× Pod か Serverless か。
 *  普段は 1 行の説明と行ごとのカードだけ。選び方の細則・出典・ライセンス・版はエキスパートで開く。
 *  「この構成で用意する」は見積り（今日の残り・1 日の上限）を見せて確認してから。守り（区分・上限）は backend が掛ける。 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useToasts } from "../../stores";
import { BottomSheet, Skeleton, primaryButtonClass, secondaryButtonClass } from "../../components/ui";
import { useExpert } from "../../components/ExpertSwitch";
import {
  estimateRunpodCatalog, fetchRunpodCatalog, prepareRunpodCatalog, runpodCatalogKey, runpodKey, runpodOverviewKey, saveRunpodSettings,
  type CatalogEstimate, type CatalogPlan, type CatalogRow, type RunpodCatalog,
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

function PrepareSheet({ row, shape, onClose }: { row: CatalogRow; shape: Shape; onClose: () => void }) {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const [hours, setHours] = useState(String(row.plans[shape]?.hours ?? (shape === "pod" ? 2 : 0.5)));
  const [est, setEst] = useState<CatalogEstimate | null>(null);
  const body = { entry_id: row.id, shape, hours: Number(hours) || undefined };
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

function RowCard({ row, uses, expert, onPrepare }: { row: CatalogRow; uses: Record<string, string>; expert: boolean; onPrepare: (shape: Shape) => void }) {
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
      {row.serve ? (<>
        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          <PlanLine shape="pod" plan={row.plans.pod} recommended={row.recommended_shape === "pod"} />
          <PlanLine shape="serverless" plan={row.plans.serverless} recommended={row.recommended_shape === "serverless"} />
        </div>
        <div className="mt-2 flex flex-wrap gap-2">
          {(["pod", "serverless"] as const).map((s) => (
            <button key={s} type="button" data-catalog-go={s} disabled={!row.plans[s]?.ok} onClick={() => onPrepare(s)}
              className={`min-h-11 rounded-xl px-3 text-xs font-medium disabled:opacity-40 ${row.recommended_shape === s ? "bg-accent-600 text-white" : "bg-zinc-100 dark:bg-zinc-800"}`}>
              {SHAPE_LABEL[s]}で用意する
            </button>
          ))}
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
      <ul className="grid gap-3 lg:grid-cols-2">
        {rows.map((r) => <RowCard key={r.id} row={r} uses={cat.uses} expert={expert} onPrepare={(shape) => setSheet({ row: r, shape })} />)}
      </ul>
      {sheet && <PrepareSheet row={sheet.row} shape={sheet.shape} onClose={() => setSheet(null)} />}
    </div>
  );
}
