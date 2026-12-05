import { api } from "./client";

export type NodeStatus = "asleep" | "waking" | "up" | "busy" | "down" | "cooldown" | "unknown" | "disabled" | "warming" | "blocked";
export type NodeTrust = "local" | "home_lan" | "external";

/** 推論ノード（登録した別の機械）。鍵の値は返ってこない（has_key だけ）。 */
export interface InferenceNode {
  id: string;
  name: string;
  base_url: string;
  kind: "linux" | "mac";
  trust: NodeTrust;
  /** 実際に扱う区分。手元の条件（鍵・暗号化した通信・利用者の明示）を満たさなければ external。 */
  effective_trust: NodeTrust;
  trust_reason: string;
  trust_confirmed_at?: string;
  trust_confirmed_by?: string;
  has_key: boolean;
  /** 証明書のピン留め（sha256）。自己署名の代理用。空なら CA の検証。 */
  tls_fingerprint?: string;
  tls_pinned?: boolean;
  tunnel?: string;
  secure_transport?: boolean;
  models: string[];
  slots: number;
  slots_total: number;
  slots_busy: number;
  on_demand: boolean;
  enabled: boolean;
  status: NodeStatus;
  /** RunPod など外部の GPU を自動登録したノード（trust は external 固定）。 */
  provider?: string;
  block_reason?: string;
  busy_reason?: string;
  last_error?: string;
  last_checked?: number;
  latency_ms: number | null;
  p95_ms?: number | null;
  loaded?: string[] | null;
  switching?: boolean;
  /** ノードの GPU（node-agent と ControlDeck の /node が同じ語で返す。計測が無い機械は各値が null・ノード自体が古いと null）。 */
  gpu?: NodeGpu | null;
  /** ノードの自己紹介（機械の名前・OS・版・役割）。口の無い古い代理は null。 */
  info?: { id?: string; name?: string; kind?: string; os?: string; version?: string; agent_version?: string; roles?: string[] } | null;
  /** モデルごとの詳細（種類・読み込み済みか・コンテキスト長・埋め込みの次元）。 */
  model_info?: NodeModelInfo[] | null;
  /** 電源の情報。wake=wol で Wake-on-LAN（broadcast 空 = ノードの /24）。auto_wake は寝ていたら振り分けから自動で起こす。この機械は can_suspend=false 固定。 */
  power: NodePower;
  /** 直近の Wake-on-LAN の結果（無ければ空のオブジェクト）。 */
  wake_last?: { ok?: boolean; error?: string; waited_s?: number; at?: string };
}

export interface NodeGpu {
  vendor?: string | null; name?: string | null; busy_percent?: number | null;
  vram_used_mb?: number | null; vram_total_mb?: number | null; vram_free_mb?: number | null; temperature_c?: number | null;
}

export interface NodeModelInfo {
  id: string; kind: "chat" | "embedding" | "rerank" | "asr" | "tts" | "vlm" | string; loaded: boolean;
  context_length?: number | null; embedding_dim?: number | null; runtime?: string;
}

export interface NodePower {
  wake: "none" | "wol"; mac_address: string; broadcast: string; wake_port: number; wake_timeout_s: number; auto_wake: boolean;
  can_suspend: boolean; idle_suspend_min: number;
}

export interface InferenceNodesState {
  local: InferenceNode;
  nodes: InferenceNode[];
  settings: { chat_main_node: string };
  decisions: { at: string; model: string; chosen?: string; skipped?: string; confidential?: boolean }[];
}

export interface NodeCreateBody {
  name: string;
  base_url: string;
  api_key: string;
  kind: "linux" | "mac";
  trust: "home_lan" | "external";
  trust_ack: boolean;
  on_demand: boolean;
  slots: number;
  tls_fingerprint?: string;
  power?: Partial<NodePower>;
}

export const nodesKey = ["inference-nodes"];
export const fetchNodes = () => api<InferenceNodesState>("/inference-nodes");
export const createNode = (json: NodeCreateBody) => api<InferenceNode>("/inference-nodes", { method: "POST", json });
export const patchNode = (id: string, json: Record<string, unknown>) =>
  api<InferenceNode>(`/inference-nodes/${encodeURIComponent(id)}`, { method: "PATCH", json });
export const deleteNode = (id: string) => api(`/inference-nodes/${encodeURIComponent(id)}`, { method: "DELETE" });
export const probeNode = (id: string) => api(`/inference-nodes/${encodeURIComponent(id)}/probe`, { method: "POST" });
export const setChatMain = (chat_main_node: string) =>
  api<{ chat_main_node: string }>("/inference-nodes/settings", { method: "PUT", json: { chat_main_node } });
export const wakeNode = (id: string) => api<InferenceNode>(`/inference-nodes/${encodeURIComponent(id)}/wake`, { method: "POST" });
