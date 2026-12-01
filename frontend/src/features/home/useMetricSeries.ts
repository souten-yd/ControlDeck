/** CPU・RAM のグラフの元: 履歴の種（/system/metrics/history・Dashboard と同じ問い合わせ）＋メトリクスの WebSocket の点。
 *  新しい取得は増やさない（種は開いた時に 1 本・途切れた時だけ読み直す）。点が多いときは平均して最大 60 点にする。 */
import { useEffect, useMemo, useRef, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { METRICS_GAP_MS, useAuth, useMetrics } from "../../stores";
import { readHistoryMinutes } from "../../lib/homeHistory";

interface Sample { timestamp: string; cpu_percent: number | null; memory_percent: number | null }
interface HistoryResponse { resolution: "raw" | "minute" | "hour"; samples: Sample[] }

export const SPARK_POINTS = 60;

export function shrink(values: (number | null)[], max = SPARK_POINTS): number[] {
  const v = values.filter((x): x is number => x != null && Number.isFinite(x));
  if (v.length <= max) return v;
  const size = v.length / max;
  const out: number[] = [];
  for (let i = 0; i < max; i++) {
    const a = Math.floor(i * size), b = Math.max(a + 1, Math.floor((i + 1) * size));
    const part = v.slice(a, b);
    out.push(part.reduce((s, x) => s + x, 0) / part.length);
  }
  return out;
}

export function useMetricSeries(): { cpu: number[]; ram: number[]; lastTs: string } {
  const can = useAuth((s) => s.can);
  const history = useMetrics((s) => s.history);
  const gapEpoch = useMetrics((s) => s.gapEpoch);
  const [minutes] = useState(readHistoryMinutes);
  const { data: seeded, isFetching, refetch } = useQuery({
    queryKey: ["metrics-history", minutes, gapEpoch],
    placeholderData: keepPreviousData,
    queryFn: () => api<HistoryResponse>(`/system/metrics/history?minutes=${minutes}`),
    enabled: can("system.view"),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  const firstLive = history[0]?.timestamp ?? "";
  const lastSeed = seeded?.resolution === "raw" ? seeded.samples[seeded.samples.length - 1]?.timestamp ?? "" : "";
  const refetchedAt = useRef(0);
  useEffect(() => {
    if (!lastSeed || !firstLive || isFetching) return;
    if (Date.parse(firstLive) - Date.parse(lastSeed) <= METRICS_GAP_MS) return;
    if (Date.now() - refetchedAt.current < 30_000) return;
    refetchedAt.current = Date.now();
    void refetch();
  }, [lastSeed, firstLive, isFetching, refetch]);
  const lastTs = history[history.length - 1]?.timestamp ?? "";
  return useMemo(() => {
    const seed = (seeded?.samples ?? []).filter((s) => !firstLive || s.timestamp < firstLive);
    return {
      cpu: shrink([...seed.map((s) => s.cpu_percent), ...history.map((h) => h.cpu.percent)]),
      ram: shrink([...seed.map((s) => s.memory_percent), ...history.map((h) => h.memory.percent)]),
      lastTs,
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seeded, history, lastTs]);
}
