/** RunPod の「いまの費用」の画面の E2E。API はモック（実際の RunPod へは呼ばない）。
 *
 * 目的: (1) 設定の要約カードの上部と Nexarch の RunPod の見出しに、残高・今日（上限）・いま 1 時間あたりの額が出る
 * (2) 動いている物があれば上限までの目安が出て、止まっていれば「0 ドル/時（止まっている）」で目安は出ない
 * (3) 今月と内訳（Pod・endpoint）は普段は隠れ、エキスパートで開く (4) 320px・1280px で横はみ出しが無い。
 * 根拠: 利用者の要望（2026-12-04「RunPod で現在費用も表示して欲しい」）。
 */
import { expect, test, type Page } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

const base = {
  configured: true,
  settings: { key_set: true, daily_limit_usd: 5, idle_stop_min: 15, cold_start_wait_s: 300, max_pods: 1, delete_stopped_after_h: 24, auto_enabled: true },
  endpoints: [{ id: "epA", node_id: "runpod-epA", name: "cd-qwen3-8b", registered: true, state: "running", models: ["Qwen/Qwen3-8B"], workers: { running: 1 }, in_queue: 0, spend_today: 0.1, created: true }],
  pods: [{ id: "podA", name: "cd-batch", status: "RUNNING", gpu: "RTX 4090", cost_per_hr: 0.69, started_at: "", managed: true, created: true, spend_today: 0.3 }],
  warnings: [], balance_usd: 40, billing_mode: "PREPAID", spend_today: 0.4, remaining_usd: 4.6, blocked: false, block_reason: "", auto_log: [],
};
const running = {
  ...base,
  cost: {
    balance_usd: 40, spend_today: 0.4, daily_limit_usd: 5, spend_month: 12.5, rate_per_hr: 1.89, stopped: false, pod_rate_per_hr: 0.69,
    serverless_rate_per_hr: 1.2, storage_rate_per_hr: 0, partial: false, hours_to_limit: 2.4,
    by_pod: [{ id: "podA", name: "cd-batch", rate: 0.69, known: true }],
    by_endpoint: [{ id: "epA", name: "cd-qwen3-8b", rate: 1.2, workers: 1, unpriced: 0 }], by_volume: [],
  },
};
const stopped = {
  ...base, endpoints: [], pods: [],
  cost: { ...running.cost, rate_per_hr: 0, stopped: true, pod_rate_per_hr: 0, serverless_rate_per_hr: 0, hours_to_limit: null, by_pod: [], by_endpoint: [] },
};

async function mock(page: Page, body: unknown) {
  await page.route(/\/api\/v1\/runpod/, (route) => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1/runpod", "");
    if (path === "/overview") return route.fulfill({ json: body });
    return route.fulfill({ json: { ...base.settings, blocked: false, block_reason: "", spend_today: 0.4 } });
  });
}
async function noOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
}

for (const [label, width, height] of [["320", 320, 900], ["1280", 1280, 900]] as const) {
  test(`RunPod 費用 ${label}px: 普段は残高・今日・1 時間あたり、エキスパートで今月と内訳`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height });
    await establishSession(page, context);
    await page.addInitScript(() => { try { localStorage.setItem("control-deck:commander-expert", "0"); } catch { /* 無視 */ } });
    await mock(page, running);
    await page.goto("/settings/runpod");
    const summary = page.getByTestId("runpod-summary");
    await expect(summary.locator("[data-runpod-balance]")).toContainText("40.00 ドル");
    await expect(summary.locator("[data-runpod-rate]")).toContainText("1.89 ドル/時");
    await expect(summary.locator("[data-runpod-eta]")).toContainText("2.4 時間");
    await expect(summary.locator("[data-runpod-month]")).toHaveCount(0);
    await expect(summary.locator("[data-runpod-breakdown]")).toHaveCount(0);
    await noOverflow(page);
    await summary.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `test-results/runpod-cost-settings-${label}.png` });
    await page.addInitScript(() => { try { localStorage.setItem("control-deck:commander-expert", "1"); } catch { /* 無視 */ } });
    await page.reload();
    await expect(summary.locator("[data-runpod-month]")).toContainText("12.50 ドル");
    await expect(summary.locator("[data-runpod-breakdown]")).toContainText("cd-qwen3-8b");
    await noOverflow(page);
    await summary.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `test-results/runpod-cost-settings-expert-${label}.png` });
  });

  test(`RunPod 費用 ${label}px: 止まっていれば 0 ドル/時で目安なし・Nexarch にも出る`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height });
    await establishSession(page, context);
    await page.addInitScript(() => { try { localStorage.setItem("control-deck:commander-expert", "0"); } catch { /* 無視 */ } });
    await mock(page, stopped);
    await page.goto("/commander");
    const section = page.locator("[data-runpod-section]");
    await expect(section.locator("[data-runpod-rate]")).toContainText("0 ドル/時（止まっている）");
    await expect(section.locator("[data-runpod-eta]")).toHaveCount(0);
    await noOverflow(page);
    await section.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `test-results/runpod-cost-nexarch-${label}.png` });
  });
}
