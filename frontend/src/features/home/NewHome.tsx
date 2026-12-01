/** 新しいホーム（ホームの作り直し 段 3・docs/design-home-redesign.md・見本 docs/ui-mock-home/）。
 *  データは useHomeSummary（要約 1 本）とメトリクスの WebSocket・グラフの種だけ。新しい取得は増やさない。
 *  設定 → 表示「新しいホーム」の裏（既定は切）。旧い Dashboard.tsx は段 4 で消す。 */
import { useEffect, useRef } from "react";
import { selectAttention, selectRuntimes, useHomeApprovalsSync, useHomeSummary } from "../../api/homeSummary";
import { ExpertSwitch } from "../../components/ExpertSwitch";
import { PageHeader } from "../../components/PageHeader";
import { countRender } from "../../lib/debugFlags";
import { useMetrics } from "../../stores";
import { ActivityCard } from "./ActivityCard";
import { AttentionCard } from "./AttentionCard";
import { GpuCard } from "./GpuCard";
import { LaunchCard } from "./LaunchCard";
import { NewsCard } from "./NewsCard";
import { StatusBand } from "./StatusBand";
import { SystemCard } from "./SystemCard";
import { usePauseWhenHidden } from "./useHomeLive";
import "./home.css";

const selectState = (s: Parameters<typeof selectAttention>[0]) => {
  if (!s.sections.attention && !s.sections.runtimes) return "loading";
  if ((selectAttention(s)?.total ?? 0) > 0) return "attention";
  return (selectRuntimes(s)?.endpoints ?? []).some((e) => e.busy > 0) ? "ok" : "idle";
};

function LiveState() {
  const status = useMetrics((s) => s.status);
  return <span className="inline-flex items-center gap-1.5 text-[11px] text-zinc-500" data-testid="live-state"><i className={`cd-calm h-1.5 w-1.5 rounded-full ${status === "live" ? "bg-emerald-500 animate-pulse" : "bg-amber-500"}`} />{status === "live" ? "ライブ" : "接続中"}</span>;
}

export default function NewHomePage() {
  useEffect(() => countRender("NewHomePage"));
  useHomeApprovalsSync();           // 殻の承認の 30 秒ごとの取り直しを、ホームを開いている間は要約の値で代える
  const root = useRef<HTMLDivElement>(null);
  usePauseWhenHidden(root);         // 画面が隠れたら CSS の動きを全部止める（数字の rAF は Count が止める・取得は要約が止める）
  const state = useHomeSummary(selectState).data ?? "loading";
  return (
    <div className="hm" ref={root} data-testid="new-home">
      <PageHeader title="Home" className="mb-0" actions={<><LiveState /><ExpertSwitch /></>} />
      <div className="hm-home" data-state={state === "loading" ? "idle" : state} data-testid="home-grid">
        <StatusBand state={state as "attention" | "ok" | "idle" | "loading"} />
        <GpuCard />
        <SystemCard />
        <AttentionCard />
        <ActivityCard />
        <NewsCard />
        <LaunchCard />
      </div>
    </div>
  );
}
