/** ナビの Nexarch の印: 人を待っているチーム（質問・止まった・取り込み待ち）の数。無ければ何も出さない。
 *
 * - ホームでは新しく取りに行かない: ホームは要約 1 本だけを読む決まり（`home-summary-calls.spec.ts`）。要約の要対応に
 *   入っている `nexarch:` の行（チームごとに 1 件）を数える。
 * - ほかの画面では、軽い口（`GET /commander/teams/attention`。保存された形を読むだけ・tmux を見ない）を、画面が見えている
 *   間だけ 30 秒ごとに読む。管制室で片付けると `commander-teams` の取り直しに乗ってすぐ消える。 */
import { useQuery } from "@tanstack/react-query";
import { useLocation } from "react-router-dom";
import { api } from "../../api/client";
import { fetchTeamsAttention } from "../../api/commander";
import { HOME_SUMMARY_KEY, type HomeSummary } from "../../api/homeSummary";

const countNexarch = (summary: HomeSummary) => (summary.sections.attention?.items ?? []).filter((i) => i.key.startsWith("nexarch:")).length;

export function NexarchNavBadge() {
  const onHome = useLocation().pathname === "/";
  // ホーム: 要約の持ち物を読むだけ（enabled: false ＝ 自分では取りに行かない。ホームの部品が取った物に乗る）
  const home = useQuery({ queryKey: HOME_SUMMARY_KEY, queryFn: () => api<HomeSummary>("/home/summary"), select: countNexarch, enabled: false });
  const light = useQuery({
    queryKey: ["commander-teams", "attention"], queryFn: fetchTeamsAttention, enabled: !onHome,
    refetchInterval: 30_000, refetchIntervalInBackground: false, staleTime: 10_000, retry: false,
  });
  const count = onHome ? home.data ?? 0 : light.data?.teams ?? 0;
  if (count === 0) return null;
  return (
    <span data-nexarch-nav-badge title={`${count} チームが対応を待っています`} aria-label={`要対応 ${count} チーム`}
      className="num ml-auto shrink-0 rounded-full bg-amber-500 px-1.5 text-[11px] font-bold leading-5 text-white">
      {count}
    </span>
  );
}
