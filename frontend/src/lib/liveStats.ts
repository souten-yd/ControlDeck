import { create } from "zustand";

/** ライブ接続（WebSocket）の受信件数・再接続の回数・状態。
 *
 * 携帯で「画面が動かない」ときの原因を、実機から診断へ送って見分けるために数える。
 * 値を変えても画面は描き直さない用途（診断）が主なので、`getState()` で読む。
 * jobsStatus だけは上の行の「再接続中」の表示にも使う。 */
export type LiveStatus = "idle" | "connecting" | "live" | "reconnecting";

interface LiveStatsState {
  metricsMessages: number;
  metricsReconnects: number;
  /** 最後に metrics を受け取った時刻（0 = まだ無い）。 */
  metricsLastAt: number;
  jobsMessages: number;
  jobsReconnects: number;
  jobsLastAt: number;
  jobsStatus: LiveStatus;
}

export const useLiveStats = create<LiveStatsState>(() => ({
  metricsMessages: 0,
  metricsReconnects: 0,
  metricsLastAt: 0,
  jobsMessages: 0,
  jobsReconnects: 0,
  jobsLastAt: 0,
  jobsStatus: "idle",
}));

export const liveStats = {
  metricsMessage: () => useLiveStats.setState((s) => ({ metricsMessages: s.metricsMessages + 1, metricsLastAt: Date.now() })),
  metricsReconnect: () => useLiveStats.setState((s) => ({ metricsReconnects: s.metricsReconnects + 1 })),
  jobsMessage: () => useLiveStats.setState((s) => ({ jobsMessages: s.jobsMessages + 1, jobsLastAt: Date.now() })),
  jobsReconnect: () => useLiveStats.setState((s) => ({ jobsReconnects: s.jobsReconnects + 1 })),
  jobsStatus: (jobsStatus: LiveStatus) => useLiveStats.setState({ jobsStatus }),
};
