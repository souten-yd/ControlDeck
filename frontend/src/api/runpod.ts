import { api } from "./client";

/** RunPod（外部の GPU）。API キーの値は返ってこない（key_set だけ）。 */
export interface RunpodSettings {
  key_set: boolean;
  daily_limit_usd: number | null;
  idle_stop_min: number;
  cold_start_wait_s: number;
  max_pods?: number;
  delete_stopped_after_h?: number;
  auto_enabled?: boolean;
  engines_enabled?: boolean;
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
  created?: boolean;
}

export interface RunpodPod {
  id: string;
  name: string;
  status: string;
  gpu: string;
  cost_per_hr: number | null;
  started_at: string;
  managed: boolean;
  created?: boolean;
  spend_today: number;
  auto_stop_at?: number;
}

export interface RunpodCost {
  balance_usd: number | null;
  spend_today: number;
  daily_limit_usd: number | null;
  spend_month: number | null;
  rate_per_hr: number;
  stopped: boolean;
  pod_rate_per_hr: number;
  serverless_rate_per_hr: number;
  storage_rate_per_hr: number | null;
  partial: boolean;
  hours_to_limit: number | null;
  by_pod: { id: string; name: string; rate: number; known: boolean }[];
  by_endpoint: { id: string; name: string; rate: number; workers: number; unpriced: number }[];
  by_volume: { id: string; rate: number }[];
}

export interface RunpodOverview {
  cost?: RunpodCost | null;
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
  auto_log?: RunpodAutoLog[];
}

export interface RunpodAutoLog { at: string; what: string; why: string; usd: number | null }
export interface RunpodGpu { id: string; name: string; vram_gb: number | null; price_secure: number | null; price_community: number | null; price_serverless: number | null; available: boolean }
export interface RunpodEstimate { est_usd: number; remaining_usd: number; rate_per_hr: number; name: string; dry_run?: boolean; id?: string }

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
  max_pods?: number;
  delete_stopped_after_h?: number;
  auto_enabled?: boolean;
  engines_enabled?: boolean;
}
export const saveRunpodSettings = (json: RunpodSettingsBody) => api<RunpodSettings>("/runpod/settings", { method: "PUT", json });
export const verifyRunpod = () => api<{ ok: boolean; balance_usd: number | null; billing_mode: string }>("/runpod/verify", { method: "POST" });
export const syncRunpod = () => api<{ added: string[]; removed: string[]; count: number }>("/runpod/sync", { method: "POST" });
export const runpodPodAction = (id: string, action: "start" | "stop") =>
  api(`/runpod/pods/${encodeURIComponent(id)}/action`, { method: "POST", json: { action } });
export const runpodTouchPod = (id: string) => api(`/runpod/pods/${encodeURIComponent(id)}/touch`, { method: "POST" });
export const runpodGpusKey = ["runpod", "gpus"];
export const fetchRunpodGpus = () => api<{ gpus: RunpodGpu[] }>("/runpod/gpus");
export interface RunpodPodBody { name: string; image: string; gpu_type_id?: string; cpu_id?: string; gpu_count?: number; disk_gb?: number; expected_hours?: number; cloud?: string; ports?: string[]; dry_run?: boolean }
export const createRunpodPod = (json: RunpodPodBody) => api<RunpodEstimate>("/runpod/pods", { method: "POST", json });
export const deleteRunpodPod = (id: string, force = false) => api(`/runpod/pods/${encodeURIComponent(id)}?force_foreign=${force}`, { method: "DELETE" });
export interface RunpodEndpointBody { name: string; model: string; gpu_id: string; workers_max?: number; idle_timeout_s?: number; expected_hours?: number; dry_run?: boolean }
export const createRunpodEndpoint = (json: RunpodEndpointBody) => api<RunpodEstimate>("/runpod/endpoints", { method: "POST", json });
export const deleteRunpodEndpoint = (id: string, force = false) => api(`/runpod/endpoints/${encodeURIComponent(id)}?force_foreign=${force}`, { method: "DELETE" });
export const runpodEmergencyStop = () => api<{ stopped: string[]; scaled_down: string[]; errors: string[] }>("/runpod/emergency-stop", { method: "POST" });

/** 使えるもの目録（用途ごとのモデル × VRAM × GPU の価格・在庫 × Pod か Serverless か）。 */
export interface CatalogPlan {
  ok: boolean; reason?: string; gpu_id?: string; gpu?: string; count?: number; vram_gb?: number; rate_per_hr?: number;
  cloud?: string; est_usd?: number; hours?: number; need_gb?: number | null;
  /** 必要 VRAM を満たす GPU の候補（安い順・在庫つき）。先頭が既定。 */
  options?: CatalogGpuOption[];
}
export interface CatalogGpuOption { gpu_id: string; name: string; count: number; vram_gb: number; rate_per_hr: number; availability: string; cloud: string }
export interface CatalogRow {
  id: string; use: string[]; model: string; title: string; family: string; params_b: number | null; active_b: number | null; quant: string;
  kind: "chat" | "embedding"; eval_ok: boolean; weights_gb: number | null; vram_need_gb: number | null; license: string; source: string; serve: boolean; serve_note: string; notes: string;
  engine?: "vllm" | "strata" | "maya"; ram_gb?: number | null; disk_gb?: number | null; volume_gb?: number | null; volume_usd_month?: number | null;
  shapes?: { pod: { ok: boolean; reason: string }; serverless: { ok: boolean; reason: string } };
  recommended_shape: "pod" | "serverless" | "";
  /** 試しに動かした最新の成功の実測（無ければ null） */
  measured: { tok_s: number | null; startup_s: number | null; infer_s: number | null; dims?: number | null; gpu: string; at: number } | null;
  plans: { pod?: CatalogPlan; serverless?: CatalogPlan };
}
export interface CatalogGuide {
  one_line: string; rules: { when: string; choose: "pod" | "serverless" | "none"; why: string }[]; details: string[]; sources: Record<string, string>;
}
export interface RunpodCatalog {
  version: string; uses: Record<string, string>; rows: CatalogRow[]; guide: CatalogGuide; live: boolean; live_note: string; key_set: boolean;
  daily_limit_usd: number | null; spend_today: number; remaining_usd: number | null; max_pods: number; idle_stop_min: number;
}
export interface CatalogEstimate {
  ok: boolean; reason: string; entry_id: string; model: string; shape: "pod" | "serverless"; hours: number; gpu: string; gpu_id: string; count: number;
  rate_per_hr: number | null; est_usd: number | null; remaining_usd: number; limit_usd: number; spent_usd: number; need_gb: number;
}
export const runpodCatalogKey = ["runpod", "catalog"];
export const fetchRunpodCatalog = () => api<RunpodCatalog>("/runpod/catalog");
export interface CatalogBody { entry_id: string; shape: "pod" | "serverless"; hours?: number; gpu_id?: string }
export const estimateRunpodCatalog = (json: CatalogBody) => api<CatalogEstimate>("/runpod/catalog/estimate", { method: "POST", json });
export const prepareRunpodCatalog = (json: CatalogBody & { data_class: string; confirm: boolean }) =>
  api<{ shape: string; id: string; gpu?: string; est_usd?: number }>("/runpod/catalog/prepare", { method: "POST", json });

/** 「試しに動かす」: 最小の構成で Pod を起こす→1 回推論→速さ・秒・費用を記録→消す。 */
export interface EvalRecord {
  at: number; entry_id: string; model: string; title: string; kind: string; ok: boolean; error: string; gpu: string; count: number;
  rate_per_hr: number | null; startup_s: number | null; infer_s: number | null; tokens: number | null; tok_s: number | null; dims?: number;
  cost_usd: number; total_s?: number; deleted: boolean | null; pod_id: string; max_usd: number;
}
export interface EvalState { running: { entry_id: string; title: string; model: string; started_at: number; gpu_id: string; max_usd: number } | null; history: EvalRecord[] }
export const runpodEvalsKey = ["runpod", "evals"];
export const fetchRunpodEvals = () => api<EvalState>("/runpod/catalog/evals");
export const startRunpodEval = (json: { entry_id: string; gpu_id?: string; confirm: boolean }) => api("/runpod/catalog/eval", { method: "POST", json });
