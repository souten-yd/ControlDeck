/** RunPod の「いまの費用」: 残高・今日（上限）・今月・いま 1 時間あたりの額・上限までの目安。
 *  設定の要約カードと Nexarch の RunPod の見出しで共通に使う。普段は残高・今日・1 時間あたりだけ。内訳（Pod・endpoint・ボリューム）と今月はエキスパートで開く。
 *  出どころは backend の /runpod/overview の cost（Pod の単価・worker×GPU 単価・ボリュームの日割り。目安）。 */
import { useExpert } from "../../components/ExpertSwitch";
import type { RunpodCost } from "../../api/runpod";

const usd = (n: number | null | undefined) => (n == null ? "-" : `${n.toFixed(2)} ドル`);
const rateText = (n: number) => `${n < 0.1 && n > 0 ? n.toFixed(3) : n.toFixed(2)} ドル/時`;

export function RunpodCostBlock({ cost, compact = false }: { cost: RunpodCost | null | undefined; compact?: boolean }) {
  const expert = useExpert();
  if (!cost) return null;
  const hours = cost.hours_to_limit;
  const eta = hours == null ? null : hours >= 1 ? `約 ${hours.toFixed(1)} 時間` : `約 ${Math.max(1, Math.round(hours * 60))} 分`;
  return (
    <div data-runpod-cost className="min-w-0">
      <dl className={`grid min-w-0 gap-x-4 gap-y-1 text-xs tabular-nums ${compact ? "grid-cols-2" : "grid-cols-2 sm:grid-cols-3"}`}>
        <div><dt className="text-zinc-500 dark:text-zinc-400">残高</dt><dd data-runpod-balance className="font-semibold">{usd(cost.balance_usd)}</dd></div>
        <div><dt className="text-zinc-500 dark:text-zinc-400">今日{cost.daily_limit_usd ? "（上限）" : ""}</dt>
          <dd className="font-semibold">{usd(cost.spend_today)}{cost.daily_limit_usd ? ` / ${usd(cost.daily_limit_usd)}` : ""}</dd></div>
        <div className="col-span-2 sm:col-span-1"><dt className="text-zinc-500 dark:text-zinc-400">いま 1 時間あたり</dt>
          <dd data-runpod-rate className={`font-semibold ${cost.stopped ? "" : "text-amber-700 dark:text-amber-300"}`}>
            {cost.stopped && cost.rate_per_hr <= 0 ? "0 ドル/時（止まっている）" : `${rateText(cost.rate_per_hr)}${cost.stopped ? "（ボリュームの日割り）" : ""}`}{cost.partial ? "＋α" : ""}
          </dd></div>
        {expert && <div><dt className="text-zinc-500 dark:text-zinc-400">今月</dt><dd data-runpod-month className="font-semibold">{usd(cost.spend_month)}</dd></div>}
      </dl>
      {eta && <p data-runpod-eta className="mt-1 text-[11px] text-amber-700 dark:text-amber-300">このペースなら今日の上限まで{eta}</p>}
      {cost.partial && <p className="mt-1 text-[11px] text-zinc-500 dark:text-zinc-400">単価が分からない分があるので、実際はこれより高いかもしれません。</p>}
      {expert && (
        <ul data-runpod-breakdown className="mt-2 space-y-0.5 border-t border-zinc-200 pt-2 text-[11px] text-zinc-600 dark:border-zinc-800 dark:text-zinc-400">
          {cost.by_pod.map((p) => <li key={p.id} className="min-w-0 truncate">Pod {p.name}・{p.known ? rateText(p.rate) : "単価不明"}</li>)}
          {cost.by_endpoint.map((e) => <li key={e.id} className="min-w-0 truncate">endpoint {e.name}・worker {e.workers}・{rateText(e.rate)}{e.unpriced ? "（単価不明あり）" : ""}</li>)}
          {cost.by_volume.map((v) => <li key={v.id} className="min-w-0 truncate">ボリューム {v.id}・{rateText(v.rate)}（前日の日割り）</li>)}
          {cost.by_pod.length + cost.by_endpoint.length + cost.by_volume.length === 0 && <li>内訳はありません</li>}
          <li className="text-zinc-500">合計の内訳: Pod {rateText(cost.pod_rate_per_hr)}・Serverless {rateText(cost.serverless_rate_per_hr)}・ストレージ {cost.storage_rate_per_hr == null ? "取得できません" : rateText(cost.storage_rate_per_hr)}</li>
        </ul>
      )}
    </div>
  );
}
