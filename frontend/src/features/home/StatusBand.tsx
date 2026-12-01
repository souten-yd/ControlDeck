/** ① いまの状態: 「すべて順調／要対応 n 件」の一言と、LLM・ジョブ・アプリ・電力・今日の電気代・稼働時間。
 *  要対応が 0 になった時・ジョブが成功で終わった時に、丸が弾んで小さな祝い（最初の表示・失敗では出さない）。 */
import { useEffect, useRef } from "react";
import { selectApps, selectAttention, selectCloud, selectHost, selectJobs, selectRuntimes, useHomeSummary } from "../../api/homeSummary";
import { useMetrics } from "../../stores";
import { useUxPrefs } from "../../stores/uxPrefs";
import { formatUptime } from "../../lib/format";
import { Count } from "./Count";
import { celebrate } from "./celebrate";
import { HomeIcon } from "./icons";
import { StatusDot, type DotTone } from "./parts";

export function StatusBand({ state }: { state: "attention" | "ok" | "idle" | "loading" }) {
  const attention = useHomeSummary(selectAttention).data;
  const runtimes = useHomeSummary(selectRuntimes).data;
  const jobs = useHomeSummary(selectJobs).data;
  const cloud = useHomeSummary(selectCloud).data;
  const apps = useHomeSummary(selectApps).data;
  const host = useHomeSummary(selectHost).data;
  const power = useMetrics((s) => s.latest?.power);
  const uptimeLive = useMetrics((s) => s.latest?.uptime_seconds);
  const cheer = useUxPrefs((s) => s.homeCelebrate);
  const orb = useRef<HTMLDivElement>(null);
  const burst = useRef<HTMLSpanElement>(null);

  const n = attention?.total ?? 0;
  const endpoints = runtimes?.endpoints ?? [];
  const busy = endpoints.some((e) => e.busy > 0);
  const llm: { tone: DotTone; text: string } = busy ? { tone: "busy", text: "生成中" } : endpoints.length ? { tone: "ok", text: "待機中" } : { tone: "idle", text: "未ロード" };
  const jobCount = (jobs?.running ?? 0) + (cloud?.running?.length ?? 0);
  const watts = power ? (power.available && power.output_power_w != null ? power.output_power_w : power.total_watts_estimated) : null;
  const uptime = uptimeLive ?? (host?.boot_time ? Date.now() / 1000 - host.boot_time : null);

  // 要対応が > 0 から 0 になった時（最初の表示では出さない）
  const prevN = useRef<number | undefined>(undefined);
  useEffect(() => {
    if (attention === undefined) return;
    const was = prevN.current;
    prevN.current = n;
    if (was !== undefined && was > 0 && n === 0) celebrate(orb.current, burst.current, cheer);
  }, [n, attention, cheer]);
  // ジョブが成功で終わった時（失敗・中断では出さない）
  const running = useRef<Set<string> | undefined>(undefined);
  useEffect(() => {
    if (!jobs) return;
    const now = new Set(jobs.items.filter((j) => j.status === "running" || j.status === "queued").map((j) => j.id));
    const before = running.current;
    running.current = now;
    if (!before) return;
    const done = jobs.items.some((j) => before.has(j.id) && j.status === "succeeded");
    if (done) celebrate(orb.current, burst.current, cheer);
  }, [jobs, cheer]);

  const head = state === "loading" ? "読み込み中" : n > 0 ? `要対応 ${n} 件` : "すべて順調";
  const sub = state === "loading" ? "" : n > 0 ? "ほかは順調に動いています" : busy ? "ローカル LLM が生成しています" : endpoints.length ? "モデルは待機中です" : "動いているモデルはありません";
  return (
    <section className="hm-card hm-hero" style={{ "--i": 0 } as React.CSSProperties} aria-label="いまの状態" data-testid="home-status">
      <div className="hm-orb" ref={orb} aria-hidden>
        <span className="hm-orb-ring" />
        <HomeIcon name="check" className="hm-orb-ok" />
        <span className="hm-orb-n num">{n > 0 ? n : ""}</span>
        <span className="hm-burst" ref={burst} data-testid="home-burst" />
      </div>
      <div className="hm-hero-text">
        <p className="hm-hero-h" data-testid="home-status-head" role="status">{head}</p>
        <p className="hm-hero-s">{sub}</p>
      </div>
      <ul className="hm-facts" aria-label="要約">
        <li><StatusDot tone={llm.tone} /><b>{llm.text}</b><span className="k">ローカル LLM</span></li>
        <li><b className="num"><Count value={jobCount} /></b><span className="k">ジョブ</span></li>
        <li><b className="num"><Count value={apps?.running} /></b><span className="k">アプリ</span></li>
        <li className="hm-f-opt"><b className="num"><Count value={watts == null ? null : Math.round(watts)} /> W</b><span className="k">消費電力</span></li>
        <li className="hm-f-opt"><b className="num">約 <Count value={power?.today_cost_yen == null ? null : Math.round(power.today_cost_yen)} /> 円</b><span className="k">今日の電気代</span></li>
        <li className="hm-f-opt2"><b className="num">{uptime == null ? "—" : formatUptime(uptime)}</b><span className="k">稼働</span></li>
      </ul>
    </section>
  );
}
