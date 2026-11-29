// 目的: 診断の「負荷の記録」が、期間の切り替え・要約・グラフ・出来事の縦線を出し、320px と PC 幅で
// 横にはみ出さず、エキスパートの切/入で詳細（メモリ・ディスク・書き出し）が出し分けられること。
// 根拠: 2026-11-29 利用者「診断機能を拡張し、処理負荷率や読み書き、メモリ利用率などを計測しておき…」。
// API は合成データで差し替える（記録は 1 分ごとに溜まるので、起動直後の検証用インスタンスには無い）。
import { expect, test } from "@playwright/test";

const username = process.env.CONTROL_DECK_E2E_USER;
const password = process.env.CONTROL_DECK_E2E_PASSWORD;
const shots = process.env.CONTROL_DECK_E2E_SHOTS;

function series(hours: number) {
  const now = Math.floor(Date.now() / 1000);
  const bucket = Math.max(60, Math.round((hours * 3600) / 280));
  const since = now - hours * 3600;
  const points = [];
  for (let t = since; t < now; t += bucket) {
    const k = (t - since) / bucket;
    points.push({ ts: t, v: {
      "cpu.percent": [20 + 15 * Math.sin(k / 9), 60], "cpu.core_max": [45 + 20 * Math.sin(k / 7), 100], "cpu.iowait": [2, 9],
      "psi.cpu_some": [3 + 2 * Math.sin(k / 5), 12], "psi.io_some": [Math.max(0, 8 * Math.sin(k / 11)), 40], "psi.mem_some": [1, 5], "psi.mem_full": [0.5, 3],
      "mem.used_gb": [40 + 10 * Math.sin(k / 20), 55], "mem.available_gb": [50, 60], "mem.swap_used_gb": [1, 1.2], "mem.used_pct": [45, 60],
      "mem.swap_in_bps": [0, 0], "mem.swap_out_bps": [1e6, 5e6], "mem.major_faults_ps": [10, 400],
      "disk.nvme0n1.rd_bps": [2e7 * (1 + Math.sin(k / 6)), 8e8], "disk.nvme0n1.wr_bps": [5e6, 9e7], "disk.nvme0n1.busy_pct": [12, 90], "disk.nvme0n1.await_ms": [0.4, 3],
      "gpu.util": [30 + 30 * Math.sin(k / 8), 100], "gpu.vram_pct": [60, 90], "gpu.temp_c": [55, 70], "gpu.power_w": [120, 300], "gpu.clock_mhz": [1800, 2400],
      "app.loop_lag_ms": [5, 40], "app.llm_tps": [24, 30],
    } });
  }
  return { bucket, since, until: now, points, events: [
    { ts: now - hours * 3600 * 0.7, kind: "model_start", label: "control-deck-strata-qwen.service", detail: {} },
    { ts: now - hours * 3600 * 0.4, kind: "job", label: "モデルの取得", detail: {} },
    { ts: now - hours * 3600 * 0.2, kind: "restart", label: "本体の起動", detail: {} },
  ] };
}
const summary = { hours: 24, minutes: 1440, db_mb: 12.5, busy_hours: [{ ts: Math.floor(Date.now() / 1000) - 7200, psi_avg: 8.2, psi_max: 31 }],
  top_services: [{ service: "control-deck-strata-qwen", cpu_avg: 85 }, { service: "control-deck-web", cpu_avg: 12 }],
  groups: [{ group: "llm", cpu_avg: 85, cpu_max: 400, rss_gb_avg: 60, wr_bps_avg: 1e5 }, { group: "controldeck", cpu_avg: 12, cpu_max: 90, rss_gb_avg: 3, wr_bps_avg: 2e5 },
    { group: "browser", cpu_avg: 4, cpu_max: 50, rss_gb_avg: 2, wr_bps_avg: 0 }],
  metrics: { "cpu.percent": { avg: 21, p95: 40, max: 60 }, "psi.cpu_some": { avg: 3, p95: 8, max: 12 }, "psi.io_some": { avg: 2, p95: 20, max: 40 }, "psi.mem_full": { avg: 0.5, p95: 2, max: 3 },
    "mem.used_pct": { avg: 45, p95: 55, max: 60 }, "mem.swap_used_gb": { avg: 1, p95: 1, max: 1.2 }, "gpu.util": { avg: 30, p95: 90, max: 100 }, "gpu.vram_pct": { avg: 60, p95: 80, max: 90 },
    "disk.nvme0n1.busy_pct": { avg: 12, p95: 50, max: 90 }, "disk.mount.data1tb.free_gb": { avg: 800, p95: 800, max: 800 }, "disk.mount.data1tb.used_pct": { avg: 60, p95: 60, max: 60 },
    "self.cpu_pct": { avg: 0.05, p95: 0.1, max: 0.2 }, "self.write_kb": { avg: 1.2, p95: 1.5, max: 2 } } };

for (const width of [1280, 320]) {
  for (const scheme of ["light", "dark"] as const) {
    test(`diagnostics load history (${width}px, ${scheme})`, async ({ page }) => {
      test.skip(!username || !password, "CONTROL_DECK_E2E_USER/PASSWORD are required");
      test.setTimeout(120_000);
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await page.route("**/api/v1/diagnostics/load/summary*", (route) => route.fulfill({ json: summary }));
      await page.route(/\/api\/v1\/diagnostics\/load\?/, (route) => {
        const hours = Number(new URL(route.request().url()).searchParams.get("hours") ?? 24);
        return route.fulfill({ json: series(hours) });
      });
      await page.goto("/");
      await page.getByLabel("ユーザー名").fill(username!);
      await page.getByLabel("パスワード").fill(password!);
      await page.getByRole("button", { name: "ログイン", exact: true }).click();
      await expect(page.getByLabel("ユーザー名")).toBeHidden();
      await page.evaluate(() => localStorage.setItem("control-deck:commander-expert", "0"));
      await page.goto("/diagnostics");
      const panel = page.getByTestId("load-history");
      await expect(panel.getByRole("heading", { name: "負荷の記録" })).toBeVisible({ timeout: 60_000 });
      await expect(panel.getByRole("img", { name: "CPU 使用率の推移" })).toBeVisible();
      await expect(panel.getByRole("img", { name: "詰まり（PSI avg10）の推移" })).toBeVisible();
      // エキスパートが切: メモリ・ディスクのグラフと書き出しは隠す
      await expect(panel.getByRole("img", { name: /^ディスク/ })).toHaveCount(0);
      await expect(panel.getByText("で書き出す")).toHaveCount(0);
      expect(await panel.locator("svg title").count()).toBeGreaterThan(0);   // 出来事の縦線
      for (const label of ["1時間", "7日", "30日"]) {
        await panel.getByRole("button", { name: label, exact: true }).click();
        await expect(panel.getByRole("img", { name: "CPU 使用率の推移" })).toBeVisible();
      }
      if (shots) await panel.screenshot({ path: `${shots}/diagnostics-load-${width}-${scheme}-summary.png` });
      await page.evaluate(() => localStorage.setItem("control-deck:commander-expert", "1"));
      await page.reload();
      await expect(panel.getByRole("img", { name: "ディスク nvme0n1 の速さの推移" })).toBeVisible({ timeout: 30_000 });
      await expect(panel.getByRole("img", { name: "GPUの推移" })).toBeVisible();
      await expect(panel.getByRole("link", { name: /CSV（1 分）/ })).toHaveAttribute("href", /load\/export\?hours=24&format=csv&step=minute/);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
      const overflow = await page.evaluate((w) => Array.from(document.querySelectorAll("main section"))
        .map((el) => el.getBoundingClientRect()).filter((r) => r.right > w + 0.5).length, width);
      expect(overflow).toBe(0);
      if (shots) await panel.screenshot({ path: `${shots}/diagnostics-load-${width}-${scheme}-expert.png` });
    });
  }
}
