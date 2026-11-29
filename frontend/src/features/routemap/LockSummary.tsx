/** 鍵の図の上の要約: 「鍵は 1 つ（会話の 🔒）→ 効かせる関所 5 つ → 断る先」を 1 段で示す。
 * 関所の一覧は backend/app/route_map.py の LOCK_GATES（GET /api/v1/route-map の lock.gates）。画面に手で写さない。
 * 根拠: 2026-11-29 利用者「鍵っていっぱいあるけど管理しきれるのか」。実際は鍵は会話の 1 つで、効かせる所は 5 つだけ。 */
import { useMemo } from "react";
import { IconLock } from "../../components/icons";
import { useExpert } from "../../components/ExpertSwitch";
import { shortLabel, type RouteMapData } from "./model";

const box = "rounded-2xl border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900";
const arrow = <span aria-hidden className="flex items-center justify-center text-lg text-zinc-400 max-lg:rotate-90">→</span>;

export function LockSummary({ data }: { data: RouteMapData }) {
  const expert = useExpert();
  const gates = data.lock?.gates ?? [];
  const refused = useMemo(() => {
    const names = new Map(data.nodes.map((n) => [n.id, n.label]));
    const ids = new Set(data.routes.filter((r) => data.lock?.routes.some((l) => l.id === r.id && l.role === "stop")).map((r) => r.dst));
    return [...ids].map((id) => shortLabel(names.get(id) ?? id, 28));
  }, [data]);
  if (!gates.length) return null;
  return (
    <section data-testid="lock-summary" aria-label="鍵のしくみ" className="grid gap-2 lg:grid-cols-[13rem_auto_minmax(0,1fr)_auto_14rem]">
      <div className={`${box} space-y-1`}>
        <p className="flex items-center gap-2 text-sm font-semibold"><IconLock aria-hidden className="h-4 w-4" />鍵は 1 つ</p>
        <p className="text-xs leading-relaxed text-zinc-600 dark:text-zinc-300">会話の 🔒（鍵）をかけるだけ。守る資料は、鍵をかけた会話からしか使えません。</p>
      </div>
      {arrow}
      <div className={box}>
        <p data-testid="lock-gate-count" className="mb-1 text-sm font-semibold">効かせる関所 {gates.length} つ</p>
        <ol className="grid gap-x-4 gap-y-1 sm:grid-cols-2">
          {gates.map((g, i) => (
            <li key={g.id} data-lock-gate={g.id} className="flex gap-2 text-xs leading-relaxed">
              <span aria-hidden className="mt-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-zinc-800 text-[10px] font-bold text-white dark:bg-zinc-100 dark:text-zinc-900">{i + 1}</span>
              <span className="min-w-0">
                <span className="font-semibold">{g.label}</span>
                <span className="block text-zinc-600 dark:text-zinc-300">{g.what}</span>
                {expert && <code className="block break-all text-[10px] text-zinc-400">{g.owner.join("・")}</code>}
              </span>
            </li>
          ))}
        </ol>
      </div>
      {arrow}
      <div className={`${box} space-y-1`}>
        <p className="text-sm font-semibold">断る先</p>
        <p className="text-xs leading-relaxed text-zinc-600 dark:text-zinc-300">{refused.length ? refused.join("・") : "外のクラウドの LLM・外への通信"}。鍵をかけた会話は、ローカルの LLM だけへ進みます。</p>
      </div>
    </section>
  );
}
