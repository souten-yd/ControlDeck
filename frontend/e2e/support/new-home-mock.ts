import type { Page } from "@playwright/test";

/** 新しいホームの E2E 用の模擬: 要約（GET /home/summary）とメトリクスの WebSocket を固定の値で返す。
 *  画面の写真・はみ出し・祝いなど「見た目と動き」を確かめるためのもので、API の実体は home-summary-calls.spec.ts が確かめる。 */
const GB = 1024 ** 3;

export const snapshot = () => ({
  timestamp: new Date().toISOString(),
  cpu: { percent: 23, per_cpu: [20, 26], load: [1, 1, 1], freq_mhz: 4200, temperature_c: 54, cores: 16, fan_rpm: 920, fan_percent: 40 },
  memory: { total: 128 * GB, used: 52 * GB, available: 76 * GB, percent: 41, swap_total: 0, swap_used: 0, swap_percent: 0, mapped_files: 30 * GB },
  gpu: { name: "R9700", utilization_percent: 68, vram_used_bytes: 24.1 * GB, vram_total_bytes: 32 * GB, temperature_c: 62, hotspot_c: 70, power_watts: 250, power_cap_watts: 300, fan_rpm: 1480 },
  io: { disk_read_bps: 0, disk_write_bps: 0, net_rx_bps: 1.2e6, net_tx_bps: 84e3 },
  power: { available: true, source: "psu", is_estimate: false, cpu_watts_estimated: 60, gpu_watts: 250, total_watts_estimated: 330, output_power_w: 312, estimated_input_power_w: 340,
    vrm_temperature_c: 48, case_temperature_c: 36, fan_rpm: 700, fan_percent: 30, session_energy_kwh: 1, session_cost_yen: 30, today_energy_kwh: 1.5, today_cost_yen: 48,
    month_energy_kwh: 36, month_cost_yen: 1120, price_per_kwh_yen: 31, psu_efficiency: 0.92 },
  uptime_seconds: 6 * 86400 + 4 * 3600,
});

export interface SummaryOptions { attention?: unknown[]; idle?: boolean; news?: boolean }

export const attentionItems = [
  { key: "app:1", level: "error", title: "Noesis が失敗しています", message: "ログを確認してください", to: "/logs?app=1&stream=stderr", at: 3 },
  { key: "approval:2", level: "attention", title: "PR #814 のマージ", message: "関門は合格・L2 の変更を含みます", to: "/?approvals=1", at: 2 },
];

export function summaryBody(opt: SummaryOptions = {}) {
  const attention = opt.attention ?? attentionItems;
  const ep = { id: "a", label: "a", port: 8091, running_alias: "qwen-4-32b", available: true, slots: 4, busy: opt.idle ? 0 : 2, ctx_total: 262144, ctx_used: 38912, ctx_free: 0, usable: 4, deferred: 0, accepting: true,
    tokens_per_second: opt.idle ? 0 : 74.2, tokens_per_second_single: 40, phase: opt.idle ? "idle" : "generate", prefill_tokens_per_second: 1020, prefilling: 0, prompt_tokens: 0, prompt_tokens_done: 0, runtime: "strata", timed_by_controldeck: false };
  const now = Date.now();
  const iso = (m: number) => new Date(now - m * 60_000).toISOString();
  return {
    busy: !opt.idle,
    sections: {
      runtimes: { endpoints: [ep], failed: [], power: { enabled: true, today_yen: 12.3 }, last_local: null },
      apps: { total: 6, running: 5, failed: 1, items: ["Noesis", "MediaForge", "SonicForge", "Web 収集", "RDH", "SearXNG"].map((name, i) => ({
        id: i + 1, name, application_type: "service", status: i === 0 ? "FAILED" : "RUNNING", web_port: null, url: null, started_at: iso(300 + i), listening_ports: [], icon_path: null, updated_at: 0 })) },
      attention: { items: attention, total: attention.length },
      jobs: { running: 2, items: [
        { id: "j1", kind: "addon.agent_tool.mediaforge.image", title: "mediaforge: image", status: "running", error: "", created_at: now / 1000 - 90, progress: { completed: 5, total: 8 } },
        { id: "j2", kind: "addon.agent_tool.sonicforge.music", title: "sonicforge: music", status: "queued", error: "", created_at: now / 1000 - 30 },
        { id: "j3", kind: "addon.agent_tool.rdh.fetch", title: "rdh: fetch", status: "succeeded", error: "", created_at: now / 1000 - 400, finished_at: now / 1000 - 180 },
      ] },
      cloud: { running: [{ provider: "openrouter", model: "deepseek/flash", caller: "research", caller_label: "調べものの要約", elapsed_s: 5, phase: "generate", tokens: 1204, tokens_per_second: 50, ttft_s: 1 }],
        today: { calls: 1, errors: 0, prompt_tokens: 1, completion_tokens: 1, cost_usd: 0.1 }, month: { calls: 1, errors: 0, prompt_tokens: 1, completion_tokens: 1, cost_usd: 1 }, last: null, account: null },
      news: opt.news === false ? null : {
        digests: { daily: { period: "daily", day: new Date().toLocaleDateString("en-CA"), body: "## 今日の 3 行\n- 推論エンジンの更新が相次ぐ\n- 省電力の話題が 3 件\n", fallback: false }, weekly: null },
        items: [
          ["ローカル LLM の量子化、新しい手法で長文の精度が改善", "開発者ブログ", 12], ["Open-source inference engine ships a major update with new scheduler", "Release", 34],
          ["省電力 GPU の新しいドライバが公開", "Driver", 60], ["特許の公開公報、検索 API の仕様が変更", "Patent", 120],
        ].map(([title, source, m], i) => ({ id: i + 1, kind: "news", source, source_key: String(source), title, url: `https://example.invalid/${i}`, summary: "", image_url: null, published_at: iso(m as number), topics: [], state: {},
          ...(i === 1 ? { title_ja: "オープンソースの推論エンジンが大型更新" } : {}) })) },
      addons: { revision: 1, items: [{ id: "mediaforge", name: "MediaForge", state: "healthy", pending: 0 }, { id: "sonicforge", name: "SonicForge", state: "degraded", pending: 0 }] },
      host: { boot_time: Math.floor(now / 1000 - 6 * 86400) },
    },
  };
}

/** 要約とメトリクスを模擬する。返す関数で要約の中身を差し替えられる。 */
export async function mockNewHome(page: Page, opt: SummaryOptions = {}) {
  let current = opt;
  await page.route(/\/api\/v1\/home\/summary$/, (route) => route.fulfill({ json: summaryBody(current) }));
  await page.routeWebSocket(/\/system\/metrics\/stream/, (ws) => {
    const send = () => { try { ws.send(JSON.stringify(snapshot())); } catch { /* 閉じた後 */ } };
    send();
    const t = setInterval(send, 700);
    ws.onClose(() => clearInterval(t));
  });
  return { set: (next: SummaryOptions) => { current = next; } };
}

/** 新しいホームを入にして（端末の設定）、エキスパート・画面の動きを決めてから開く前の準備をする。 */
export async function presetNewHome(page: Page, o: { expert?: boolean; motion?: "calm" | "full" | "system"; celebrate?: boolean; theme?: "light" | "dark" } = {}) {
  await page.addInitScript((v) => {
    try {
      localStorage.setItem("cd-ux-prefs-v1", JSON.stringify({ newHome: true, homeDefaultMigrated: true, homeCelebrate: v.celebrate !== false }));
      localStorage.setItem("control-deck:commander-expert", v.expert ? "1" : "0");
      if (v.motion && v.motion !== "system") localStorage.setItem("cd-motion", v.motion);
      if (v.theme) localStorage.setItem("cd-theme", v.theme);
    } catch { /* 保存できない環境では既定のまま */ }
  }, o);
}

/** 旧い画面（設定で新しいホームを切にした端末）を開く前の準備。旧い画面は次の版で消えるので、この関数もそのとき消す。 */
export async function presetOldHome(page: Page) {
  await page.addInitScript(() => {
    try { localStorage.setItem("cd-ux-prefs-v1", JSON.stringify({ newHome: false, homeDefaultMigrated: true })); } catch { /* 既定のまま */ }
  });
}
