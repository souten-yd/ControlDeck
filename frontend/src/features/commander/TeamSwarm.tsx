import type { Team, TeamTask } from "../../api/commander";

/** スウォーム（担い手の自動の増減・分割・fanout・受け渡し）の表示。普段は 1 行だけ・詳細はエキスパート。 */

const CHIP = "rounded-full px-2 py-0.5 text-[10px] font-semibold";

export function SwarmPanel({ team, expert }: { team: Team; expert: boolean }) {
  if (!team.swarm) return null;
  const view = team.swarm_view;
  const tasks = team.tasks.filter((t) => t.status !== "dropped" || t.fanout_redirect);
  const parents = tasks.filter((t) => t.split?.children?.length);
  const groups = team.tasks.filter((t) => t.fanout_state);
  const swarmMembers = team.members.filter((m) => m.swarm);
  const running = team.tasks.filter((t) => t.status === "doing").length;
  if (!expert) {
    return (
      <p data-team-swarm-summary className="mb-3 min-w-0 break-words text-xs text-zinc-600 dark:text-zinc-300">
        <span className="font-semibold">スウォーム</span> 入・同時に {running} 件（最大 {team.swarm_max ?? 6}）
      </p>
    );
  }
  const title = (id: number) => team.tasks.find((t) => t.id === id)?.title ?? "";
  return (
    <section data-team-swarm aria-label="スウォーム" className="mb-4 min-w-0 rounded-2xl border border-zinc-200 bg-white p-3 text-xs dark:border-zinc-800 dark:bg-zinc-900">
      <h3 className="mb-1 font-semibold text-zinc-700 dark:text-zinc-200">スウォーム（入）</h3>
      <p className="break-words text-zinc-600 dark:text-zinc-300">
        担い手 {swarmMembers.length}／最大 {team.swarm_max ?? 6}・同時に {running} 件
        {view ? `・今日 ${view.day_tokens.toLocaleString()}／${(team.swarm_day_tokens ?? 0).toLocaleString()} トークン` : ""}
        {view ? `・増やした ${view.spawned}・畳んだ ${view.reaped}` : ""}
      </p>
      {view?.last && <p data-team-swarm-last className="mt-0.5 break-words text-[11px] text-zinc-500">直近: {view.last.text}</p>}
      {Boolean(view?.nodes.length) && (
        <ul data-team-swarm-nodes className="mt-1.5 flex min-w-0 flex-wrap gap-1.5">
          {view!.nodes.map((n) => (
            <li key={n.node_id} data-swarm-node={n.node_id} className={`${CHIP} bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-200`}>
              {n.node_id === "local" ? "推論 PC" : n.provider === "runpod" ? `RunPod ${n.node_id.replace(/^runpod-/, "")}` : n.node_id}　空き {n.free}／{n.slots_total}{n.healthy ? "" : "（停止）"}
            </li>
          ))}
        </ul>
      )}
      {swarmMembers.length > 0 && (
        <ul data-team-swarm-members className="mt-1.5 flex min-w-0 flex-wrap gap-1.5">
          {swarmMembers.map((m) => (
            <li key={m.id ?? m.key} data-swarm-member className={`${CHIP} bg-accent-50 text-accent-700 dark:bg-accent-900/30 dark:text-accent-300`}>
              雛形から起動・{m.label || m.cli}
            </li>
          ))}
        </ul>
      )}
      {parents.length > 0 && (
        <ul data-team-swarm-tree className="mt-2 grid gap-1">
          {parents.map((p) => (
            <li key={p.id} className="min-w-0 break-words">
              <span className="num text-zinc-400">#{p.id}</span> {p.title}
              <ul className="ml-3 border-l border-zinc-200 pl-2 dark:border-zinc-700">
                {(p.split?.children ?? []).map((c) => (
                  <li key={c} data-swarm-child={c} className="break-words text-zinc-600 dark:text-zinc-300">
                    <span className="num text-zinc-400">#{c}</span> {title(c)}
                    {team.tasks.find((t) => t.id === c)?.depends_on?.length ? `（#${team.tasks.find((t) => t.id === c)!.depends_on!.join("・#")} の後）` : ""}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      )}
      {groups.map((g) => (
        <div key={g.id} data-swarm-fanout={g.id} className="mt-2 min-w-0">
          <p className="break-words font-semibold">#{g.id} fanout（{g.fanout_state!.n} 人）</p>
          <ul className="flex flex-wrap gap-1.5">
            {g.fanout_state!.ids.map((id, i) => {
              const winner = g.fanout_state!.decided?.winner === id;
              const lost = g.fanout_state!.decided && !winner;
              return (
                <li key={id} data-swarm-candidate={id} className={`${CHIP} ${winner ? "bg-emerald-50 text-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300" : lost ? "bg-zinc-100 text-zinc-500 line-through dark:bg-zinc-800" : "bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-200"}`}>
                  案 {i + 1}（#{id}）{winner ? "・採用" : lost ? "・捨てた" : ""}
                </li>
              );
            })}
          </ul>
          {g.fanout_state!.decided && <p className="mt-0.5 break-words text-[11px] text-zinc-500">{g.fanout_state!.decided.reason}</p>}
        </div>
      ))}
    </section>
  );
}

/** 仕事のカードの小さな印（エキスパートだけ）。 */
export function SwarmChips({ task }: { task: TeamTask }) {
  return (
    <>
      {task.parent_id && <span data-swarm-chip="child" className={`${CHIP} bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300`}>#{task.parent_id} の子</span>}
      {task.split?.children?.length ? <span data-swarm-chip="parent" className={`${CHIP} bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300`}>{task.split.integrated ? "統合" : `子 ${task.split.children.length}`}</span> : null}
      {task.fanout_of && <span data-swarm-chip="candidate" className={`${CHIP} bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300`}>案 {task.fanout_index}</span>}
      {task.fanout_selected && <span data-swarm-chip="selected" className={`${CHIP} bg-emerald-50 text-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300`}>採用</span>}
      {task.handoff_from && <span data-swarm-chip="handoff" className={`${CHIP} bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300`}>#{task.handoff_from} から</span>}
    </>
  );
}
