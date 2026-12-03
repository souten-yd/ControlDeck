import { api } from "./client";

/** RunPod（外部の GPU）。API キーの値は返ってこない（key_set だけ）。 */
export interface RunpodSettings {
  key_set: boolean;
  daily_limit_usd: number | null;
  idle_stop_min: number;
  cold_start_wait_s: number;
  blocked?: boolean;
  block_reason?: string;
  spend_today?: number;
}

export type RunpodEndpointState = "idle" | "warming" | "running" | "down" | "disabled";

export interface RunpodEndpoint {
  id: string;
  node_id: string;
  name: string;
  registered: boolean;
  state: RunpodEndpointState;
  models: string[];
  workers: { running?: number; idle?: number; initializing?: number; throttled?: number; unhealthy?: number };
  in_queue: number;
  workers_min?: number | null;
  workers_max?: number | null;
  spend_today: number;
}

export interface RunpodPod {
  id: string;
  name: string;
  status: string;
  gpu: string;
  cost_per_hr: number | null;
  started_at: string;
  managed: boolean;
  spend_today: number;
  auto_stop_at?: number;
}

export interface RunpodOverview {
  configured: boolean;
  settings: RunpodSettings;
  endpoints: RunpodEndpoint[];
  pods: RunpodPod[];
  warnings: string[];
  balance_usd: number | null;
  billing_mode: string;
  spend_today: number;
  remaining_usd?: number | null;
  blocked: boolean;
  block_reason: string;
}

export const runpodKey = ["runpod"];
export const runpodOverviewKey = ["runpod", "overview"];
export const fetchRunpod = () => api<RunpodSettings>("/runpod");
export const fetchRunpodOverview = () => api<RunpodOverview>("/runpod/overview");
export interface RunpodSettingsBody {
  api_key?: string;
  clear_key?: boolean;
  daily_limit_usd?: number | null;
  idle_stop_min?: number;
  cold_start_wait_s?: number;
}
export const saveRunpodSettings = (json: RunpodSettingsBody) => api<RunpodSettings>("/runpod/settings", { method: "PUT", json });
export const verifyRunpod = () => api<{ ok: boolean; balance_usd: number | null; billing_mode: string }>("/runpod/verify", { method: "POST" });
export const syncRunpod = () => api<{ added: string[]; removed: string[]; count: number }>("/runpod/sync", { method: "POST" });
export const runpodPodAction = (id: string, action: "start" | "stop") =>
  api(`/runpod/pods/${encodeURIComponent(id)}/action`, { method: "POST", json: { action } });
export const runpodTouchPod = (id: string) => api(`/runpod/pods/${encodeURIComponent(id)}/touch`, { method: "POST" });
