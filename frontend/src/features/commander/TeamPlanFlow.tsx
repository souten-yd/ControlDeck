/** チームリーダーの計画（plan.items）を「流れ図」で見せる（2026-11-29 利用者「グラフィカルで楽しく。動きがもっとあるとよい」）。
 *
 * 参考にした作法:
 * - GitHub Actions のジョブのグラフ: 依存の深さごとに段を作り、前の段から線でつなぐ。状態は丸い印（済み・走っている・止まった・待ち）。
 * - LangGraph Studio／CrewAI のグラフ: いま動いている所へ入る線だけを流す（どこで仕事が進んでいるかが一目で分かる）。
 * - Linear の進み具合: 走っている仕事には細い進み具合の棒（行き先は分からないので流れる棒）。
 * 依存は足さない（SVG と CSS だけ）。広い枠では上から下へ流れる図（線は各ノードの位置を測って SVG で描く。ResizeObserver で測り直す）。
 * 狭い枠（スマホ）では線が他のノードを横切って読めなくなるので、段を縦の「路線図」に並べる（駅＝段、同じ段の仕事は同時に進む）。
 * 動きを控えめにするとき（lib/motion）は線を流さず、走っている棒は明滅だけにする（team-motion.css）。 */
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { LeaderTier, PlanItem, Team, TeamTask } from "../../api/commander";
import { IconChat, IconCheck, IconHammer, IconSearch, IconSparkle, IconX } from "../../components/icons";
import { taskPhrase } from "./LeaderTimeline";
import "./team-motion.css";

export type FlowState = "planned" | "queued" | "running" | "checking" | "done" | "blocked" | "dropped";

export const TIER_META: Record<LeaderTier, { label: string; Icon: typeof IconSearch; chip: string }> = {
  explore: { label: "調べる", Icon: IconSearch, chip: "bg-violet-500 text-white" },
  implement: { label: "実装", Icon: IconHammer, chip: "bg-blue-500 text-white" },
  review: { label: "評価", Icon: IconChat, chip: "bg-amber-500 text-white" },
  hard: { label: "難所", Icon: IconSparkle, chip: "bg-fuchsia-600 text-white" },
  prove: { label: "証明", Icon: IconSparkle, chip: "bg-emerald-600 text-white" },
};

const STATE_LABEL: Record<FlowState, string> = {
  planned: "未着手", queued: "順番待ち", running: "進行中", checking: "確認中", done: "済み", blocked: "止まった", dropped: "取り下げ",
};

/** 計画の 1 項目の状態（紐づく仕事があればそれを優先）。 */
export function flowState(item: PlanItem, task: TeamTask | undefined): FlowState {
  if (task) {
    if (task.status === "dropped") return "dropped";
    if (task.status === "blocked" || task.blocked_reason === "no_handoff") return "blocked";
    if (task.status === "done") return "done";
    if (task.status === "doing" || task.run?.status === "running") return "running";
    if (task.status === "review") return "checking";
    if (task.status === "todo" || task.status === "rejected") return "queued";
  }
  if (item.status === "done" || item.status === "integrated") return "done";
  if (item.status === "delegated") return "queued";
  return "planned";
}

const NODE_TONE: Record<FlowState, string> = {
  planned: "border-zinc-200 bg-white/80 dark:border-zinc-700 dark:bg-zinc-900/80",
  queued: "border-zinc-300 border-dashed bg-white dark:border-zinc-600 dark:bg-zinc-900",
  running: "border-accent-400 bg-accent-50/70 shadow-md shadow-accent-500/20 dark:border-accent-500 dark:bg-accent-950/40",
  checking: "border-sky-300 bg-sky-50/70 dark:border-sky-700 dark:bg-sky-950/30",
  done: "border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900",   // 済みの仕事は落ち着いた見た目（2026-12-04 利用者「緑がクドイ」）
  blocked: "border-red-400 bg-red-50 dark:border-red-700 dark:bg-red-950/40",
  dropped: "border-zinc-200 bg-zinc-50 opacity-60 dark:border-zinc-800 dark:bg-zinc-900",
};
const STATE_TEXT: Record<FlowState, string> = {
  planned: "text-zinc-400", queued: "text-zinc-500 dark:text-zinc-400", running: "text-accent-700 dark:text-accent-300",
  checking: "text-sky-700 dark:text-sky-300", done: "text-zinc-500 dark:text-zinc-400", blocked: "text-red-700 dark:text-red-300",
  dropped: "text-zinc-400",
};

/** 依存の深さ（循環・計画にない依存は無視）。 */
function depths(items: PlanItem[]): Map<string, number> {
  const byId = new Map(items.map((i) => [i.id, i]));
  const memo = new Map<string, number>();
  const visit = (id: string, seen: Set<string>): number => {
    const known = memo.get(id);
    if (known != null) return known;
    if (seen.has(id)) return 0;
    seen.add(id);
    const item = byId.get(id);
    const deps = (item?.depends_on ?? []).filter((d) => byId.has(d));
    const d = deps.length === 0 ? 0 : Math.max(...deps.map((x) => visit(x, seen) + 1));
    memo.set(id, d);
    return d;
  };
  items.forEach((i) => visit(i.id, new Set()));
  return memo;
}

/** 状態の小さな印（色だけに頼らない: 形も変える）。 */
function StateMark({ state, pop }: { state: FlowState; pop: boolean }) {
  if (state === "done") {
    return <span data-plan-mark="done" className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-emerald-500/15 text-emerald-700 dark:bg-emerald-400/15 dark:text-emerald-300 ${pop ? "nx-pop cd-calm" : ""}`}><IconCheck className="h-3 w-3" /></span>;
  }
  if (state === "blocked") return <span data-plan-mark="blocked" className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-red-600 text-white"><IconX className="h-3 w-3" /></span>;
  if (state === "running" || state === "checking") {
    // 回る弧（控えめでは止まった弧のまま）
    return (
      <span data-plan-mark={state} className="relative h-5 w-5 shrink-0">
        <svg viewBox="0 0 20 20" className="nx-spin h-5 w-5" style={{ animationDuration: "1.1s" }} aria-hidden>
          <circle cx="10" cy="10" r="7.5" fill="none" stroke="currentColor" strokeOpacity="0.2" strokeWidth="2.5" className={STATE_TEXT[state]} />
          <path d="M10 2.5a7.5 7.5 0 0 1 7.5 7.5" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" className={STATE_TEXT[state]} />
        </svg>
      </span>
    );
  }
  return <span data-plan-mark={state} className={`h-5 w-5 shrink-0 rounded-full border-2 ${state === "queued" ? "border-dashed border-zinc-400" : "border-zinc-300 dark:border-zinc-600"}`} />;
}

interface Edge { from: string; to: string; d: string; state: "flow" | "done" | "idle" }

/** これより狭い枠では路線図（縦の一覧）にする。 */
const NARROW_PX = 520;
type GroupState = "done" | "running" | "blocked" | "waiting";
/** 段（同じ深さの仕事のまとまり）の状態。止まった＞進行中＞済み＞待ち。 */
function groupState(states: FlowState[]): GroupState {
  const live = states.filter((s) => s !== "dropped");
  if (live.some((s) => s === "blocked")) return "blocked";
  if (live.some((s) => s === "running" || s === "checking")) return "running";
  if (live.length > 0 && live.every((s) => s === "done")) return "done";
  return "waiting";
}
const STATION_TONE: Record<GroupState, string> = {
  done: "bg-emerald-500/15 text-emerald-700 dark:bg-emerald-400/15 dark:text-emerald-300",
  running: "bg-accent-600 text-white shadow-md shadow-accent-500/30",
  blocked: "bg-red-600 text-white",
  waiting: "border-2 border-zinc-300 bg-white text-zinc-500 dark:border-zinc-600 dark:bg-zinc-900 dark:text-zinc-400",
};
const RAIL_TONE: Record<GroupState, string> = {
  done: "bg-zinc-300 dark:bg-zinc-700",
  running: "bg-accent-200 dark:bg-accent-900",
  blocked: "bg-red-300 dark:bg-red-800",
  waiting: "bg-zinc-200 dark:bg-zinc-700",
};

export function TeamPlanFlow({ team, consoleName }: { team: Team; consoleName: (sid: string) => string }) {
  const items = useMemo(() => (team.plan?.items ?? []).filter((i) => !i.removed), [team.plan]);
  const taskOf = (i: PlanItem) => (i.task_id != null ? team.tasks.find((t) => t.id === i.task_id) : undefined);
  const states = new Map(items.map((i) => [i.id, flowState(i, taskOf(i))]));
  const depth = useMemo(() => depths(items), [items]);
  const rows: PlanItem[][] = [];
  items.forEach((i) => { const d = depth.get(i.id) ?? 0; (rows[d] ??= []).push(i); });

  const [open, setOpen] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const nodes = useRef(new Map<string, HTMLElement>());
  const [edges, setEdges] = useState<Edge[]>([]);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [narrow, setNarrow] = useState(() => typeof window !== "undefined" && window.innerWidth < 640);

  // 済みになった瞬間だけ印を弾ませる（最初に開いたときは弾ませない）
  const prev = useRef<Map<string, FlowState> | null>(null);
  const popped = new Set<string>();
  if (prev.current) states.forEach((s, id) => { if (s === "done" && prev.current!.get(id) && prev.current!.get(id) !== "done") popped.add(id); });
  useEffect(() => { prev.current = new Map(states); });

  const stateKey = items.map((i) => `${i.id}:${states.get(i.id)}:${i.depends_on.join(",")}`).join("|");
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => {
      const base = el.getBoundingClientRect();
      const isNarrow = base.width < NARROW_PX;
      setNarrow(isNarrow);
      if (isNarrow) { setEdges([]); return; }
      const next: Edge[] = [];
      for (const item of items) {
        const to = nodes.current.get(item.id);
        if (!to) continue;
        const b = to.getBoundingClientRect();
        for (const dep of item.depends_on) {
          const from = nodes.current.get(dep);
          if (!from) continue;
          const a = from.getBoundingClientRect();
          const x1 = a.left + a.width / 2 - base.left, y1 = a.bottom - base.top;
          const x2 = b.left + b.width / 2 - base.left, y2 = b.top - base.top;
          const dy = Math.max(12, (y2 - y1) / 2);
          const st = states.get(item.id);
          next.push({
            from: dep, to: item.id,
            d: `M${x1.toFixed(1)} ${y1.toFixed(1)} C${x1.toFixed(1)} ${(y1 + dy).toFixed(1)} ${x2.toFixed(1)} ${(y2 - dy).toFixed(1)} ${x2.toFixed(1)} ${y2.toFixed(1)}`,
            state: st === "running" || st === "checking" ? "flow" : states.get(dep) === "done" ? "done" : "idle",
          });
        }
      }
      setEdges(next);
      setSize({ w: base.width, h: base.height });
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [stateKey, narrow]);  // eslint-disable-line react-hooks/exhaustive-deps

  if (items.length === 0) return null;
  const done = items.filter((i) => states.get(i.id) === "done").length;

  const node = (item: PlanItem, wide: boolean) => {
    const st = states.get(item.id) ?? "planned";
    const task = taskOf(item);
    const meta = TIER_META[item.tier] ?? TIER_META.implement;
    const isOpen = open === item.id;
    return (
      <button
        key={item.id}
        type="button"
        ref={(el) => { if (el) nodes.current.set(item.id, el); else nodes.current.delete(item.id); }}
        data-plan-node={item.id}
        data-plan-state={st}
        aria-expanded={isOpen}
        aria-label={`${meta.label}: ${item.title}（${STATE_LABEL[st]}）`}
        onClick={() => setOpen(isOpen ? null : item.id)}
        className={`relative flex min-h-[3.25rem] min-w-0 flex-col gap-1 rounded-2xl border p-2 text-left transition-[transform,box-shadow] duration-200 hover:-translate-y-0.5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-500 ${wide ? "w-full" : "w-52"} ${NODE_TONE[st]} ${isOpen ? "ring-2 ring-accent-400" : ""}`}
      >
        <span className="flex min-w-0 items-start gap-1.5">
          <span aria-hidden className={`mt-px flex h-5 w-5 shrink-0 items-center justify-center rounded-md ${meta.chip}`}><meta.Icon className="h-3 w-3" /></span>
          <span className="line-clamp-2 min-w-0 flex-1 break-words text-[12px] font-semibold leading-snug">{item.title}</span>
          <StateMark state={st} pop={popped.has(item.id)} />
        </span>
        <span className="flex min-w-0 items-center gap-1 text-[10px] leading-tight">
          <span className={`shrink-0 font-semibold ${STATE_TEXT[st]}`}>{task ? taskPhrase(task) || STATE_LABEL[st] : STATE_LABEL[st]}</span>
          {task?.model_label && <span data-plan-node-model className="min-w-0 truncate text-zinc-500 dark:text-zinc-400">· {task.model_label}</span>}
        </span>
        {st === "running" && <span aria-hidden data-plan-running-bar className="nx-shimmer cd-calm block h-1 w-full rounded-full bg-accent-100 dark:bg-accent-900/50" />}
      </button>
    );
  };

  const details = (item: PlanItem) => {
    const task = taskOf(item);
    const st = states.get(item.id) ?? "planned";
    return (
      <div key={`${item.id}-details`} data-plan-node-details={item.id} className="nx-enter cd-calm min-w-0 rounded-2xl border border-zinc-200 bg-white p-3 text-xs dark:border-zinc-700 dark:bg-zinc-900">
        <p className="flex min-w-0 items-center gap-1.5 text-sm font-semibold">
          <span className={`shrink-0 rounded-md px-1.5 py-0.5 text-[10px] ${TIER_META[item.tier]?.chip ?? ""}`}>{TIER_META[item.tier]?.label}</span>
          <span className="min-w-0 break-words">{item.title}</span>
        </p>
        <p className={`mt-1 font-semibold ${STATE_TEXT[st]}`}>
          {task ? taskPhrase(task) || STATE_LABEL[st] : STATE_LABEL[st]}
          {task?.model_label ? `・${task.model_label}` : ""}
          {task?.assignee ? `・${consoleName(task.assignee)}` : ""}
        </p>
        {item.depends_on.length > 0 && (
          <p className="mt-1 break-words text-zinc-500">前の仕事: {item.depends_on.map((d) => items.find((i) => i.id === d)?.title ?? d).join("・")}</p>
        )}
        {task?.run?.status === "running" && task.run.last_line && (
          <p data-plan-node-last className="mt-2 break-all rounded-lg bg-zinc-50 px-2 py-1 font-mono text-[11px] text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">{task.run.last_line}</p>
        )}
        {task?.report?.summary && <p className="mt-2 break-words text-zinc-600 dark:text-zinc-300"><span className="font-semibold">報告</span>　{task.report.summary}</p>}
      </div>
    );
  };
  const opened = items.find((i) => i.id === open);

  return (
    <div data-plan-flow data-plan-layout={narrow ? "list" : "graph"} className="mt-4 min-w-0">
      <p className="mb-2 flex items-center gap-2 text-xs font-semibold text-zinc-500 dark:text-zinc-400">
        計画の流れ<span className="num font-normal">{done}/{items.length} 済み</span>
      </p>
      <div ref={box} className="relative min-w-0">
        {narrow ? (
          // 路線図: 段ごとに駅（番号の丸）を置き、次の段へ縦の線でつなぐ。同じ段の仕事は同時に進む。開いた中身はそのノードの下に出す
          <ol className="grid gap-3">
            {rows.map((row, r) => {
              const g = groupState(row.map((i) => states.get(i.id) ?? "planned"));
              return (
                <li key={r} data-plan-row={r} data-plan-group={g} className="relative min-w-0 pl-8">
                  {r < rows.length - 1 && (
                    <span aria-hidden data-plan-rail={g} className={`absolute -bottom-3 left-[11px] top-7 w-0.5 rounded-full ${RAIL_TONE[g]} ${g === "running" ? "nx-sweep-y" : ""}`} />
                  )}
                  <span aria-hidden className={`absolute left-0 top-1 flex h-6 w-6 items-center justify-center rounded-full text-[11px] font-bold ${STATION_TONE[g]}`}>
                    {g === "done" ? <IconCheck className="h-3.5 w-3.5" /> : r + 1}
                  </span>
                  {row.length > 1 && <p className="mb-1 text-[11px] font-semibold leading-6 text-zinc-500 dark:text-zinc-400">{row.length} 件を同時に</p>}
                  <div className="grid min-w-0 gap-2">
                    {row.map((item) => [node(item, true), open === item.id ? details(item) : null])}
                  </div>
                </li>
              );
            })}
          </ol>
        ) : (
          <>
            <svg aria-hidden className="pointer-events-none absolute inset-0 overflow-visible" width={size.w} height={size.h}>
              {edges.map((e) => (
                <path key={`${e.from}-${e.to}`} data-plan-edge={`${e.from}>${e.to}`} data-plan-edge-state={e.state} d={e.d} fill="none"
                  strokeWidth={e.state === "flow" ? 2.25 : 1.75} strokeLinecap="round"
                  className={e.state === "flow" ? "nx-edge-flow stroke-accent-500" : e.state === "done" ? "stroke-zinc-300 dark:stroke-zinc-600" : "stroke-zinc-300 dark:stroke-zinc-700"}
                  strokeDasharray={e.state === "idle" ? "3 4" : undefined} />
              ))}
            </svg>
            <div className="relative grid gap-10">
              {rows.map((row, r) => (
                <div key={r} data-plan-row={r} className="flex min-w-0 flex-wrap justify-center gap-x-4 gap-y-3">
                  {row.map((item) => node(item, false))}
                </div>
              ))}
            </div>
          </>
        )}
      </div>
      {!narrow && opened && <div className="mt-3">{details(opened)}</div>}
    </div>
  );
}
