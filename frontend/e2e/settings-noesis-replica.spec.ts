import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { establishSession, hasSession } from "./support/session";

/** 設定 → ニュース →「PC の写し」: 既定は切（何も写さない）・入にすると分野を選べる・守る資料は印と確認・状態はエキスパートの中。API は page.route で模擬する（Noesis へは通信しない）。
 *  根拠: 2026-11-30 利用者「推論 PC は… 二重管理のため、PC にもデータを保管する選択肢を ON/OFF で… よく使うデータベースを選択して保管できるように」。320px で崩れない。 */
const OUT = join(homedir(), "ControlDeck-評価", "Noesis-N3");
const hubSettings = {
  source: "local", sync_minutes: 5, kinds: ["items", "entities", "events"], channels: [], categories: [],
  features: { imagegen: false, reader: true, rag: true, expand_patent: false, expand_web: false, expand_rag: true }, jobs: { enabled: false, kinds: ["summarize_hq", "extract_retry", "image"], max_per_run: 5, interval_minutes: 15 },
};
const settings = {
  settings: {
    feed_refresh_minutes: 15, digest_daily: { enabled: true, time: "06:30" }, digest_weekly: { enabled: true, weekday: 0, time: "07:00" }, quiet: { enabled: false, start: "01:00", end: "05:00" },
    llm: { digest_model: "auto", gist_enabled: false, gist_model: "auto", digest_focus: "", prep_enabled: false, prep_model: "auto", prep_max_per_run: 100 }, rag: { enabled: true, fulltext: false, on_prune: "keep" },
    imagegen: { enabled: false, tier: "small", threads: 8, max_per_run: 30 }, hub: hubSettings,
  },
  weekdays: ["月", "火", "水", "木", "金", "土", "日"], interval_minutes: 60, imagegen_available: false, imagegen_tiers: [],
};
const hubEmpty = {
  linked: false, verified: false, url: "", name: "", my_fingerprint: "", hub_fingerprint: "", paired_at: "", verified_at: "", cursor: 0, latest: 0, source: "local", effective_source: "local",
  openrouter_key: true, imagegen_ready: false, sync: { last_at: "", last_ok_at: "", last_error: "", failures: 0, reachable: null, counts: {}, total: {} },
  jobs: { last_at: "", last_error: "", done: 0, failed: 0, rejected: 0, recent: [] }, secret: { sent_at: "", error: "" },
};
const off = { config: { enabled: false, shards: [], max_gb: 5, evict_days: 30, sync_minutes: 10 }, shards: [], total_bytes: 0, max_bytes: 5 * 2 ** 30, evicted: [], hub: { reachable: null, last_error: "", last_at: "" }, offline_readable: [], has_data: false };
const on = {
  ...off, config: { ...off.config, enabled: true, shards: ["general"] }, has_data: true, total_bytes: 48 * 2 ** 20,
  shards: [{ id: "general", label: "一般", vault: false, docs: 293, bytes: 48 * 2 ** 20, cursor: 293, latest: 295, lag: 2, last_sync_at: "2026-11-30T01:00:00Z", last_ok_at: "2026-11-30T01:00:00Z", last_used_at: "", error: "", over_limit: false, readable: true }],
  evicted: [{ shard: "papers", at: "2026-11-29T00:00:00Z", reason: "30 日使っていないため" }],
};
const available = {
  vault_permitted: false,
  shards: [
    { id: "general", label: "一般", vault: false, state: "resident", docs: 293, latest_seq: 295, size_bytes: 52 * 2 ** 20 },
    { id: "papers", label: "論文", vault: false, state: "index_only", docs: 12000, latest_seq: 12010, size_bytes: 3.2 * 2 ** 30 },
    { id: "ideas_vault", label: "アイデア", vault: true, state: "resident", docs: 14, latest_seq: 14, size_bytes: 400000 },
  ],
};

for (const width of [1280, 320]) {
  test(`PC の写し: 既定は切 → 入 → 分野の選択（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    mkdirSync(OUT, { recursive: true });
    await page.setViewportSize({ width, height: width === 320 ? 700 : 900 });
    await establishSession(page, context);
    let state: Record<string, unknown> = off;
    let put = "";
    await page.route(/\/api\/v1\/news\/settings$/, (route) => route.request().method() === "GET" ? route.fulfill({ json: settings }) : route.continue());
    await page.route(/\/api\/v1\/news\/hub$/, (route) => route.fulfill({ json: hubEmpty }));
    await page.route(/\/api\/v1\/news\/hub\/replica$/, (route) => {
      if (route.request().method() === "PUT") { put = route.request().postData() ?? ""; state = on; }
      return route.fulfill({ json: state });
    });
    await page.route(/\/api\/v1\/news\/hub\/replica\/available$/, (route) => route.fulfill({ json: available }));
    await page.goto("/settings/news?tab=hub");
    const card = page.getByRole("region", { name: "PC の写し" });
    await expect(card.getByTestId("replica-off")).toContainText("何も写していません");      // 既定は切
    await expect(card.getByTestId("replica-shards")).toHaveCount(0);
    await card.scrollIntoViewIfNeeded();
    await card.screenshot({ path: join(OUT, `写し-切-${width}.png`) });
    await card.getByRole("checkbox", { name: "この PC に写しを持つ" }).click();
    await expect(card.getByTestId("replica-shards")).toBeVisible();
    expect(put).toContain('"enabled":true');
    await expect(card.getByText("守る資料")).toBeVisible();
    await expect(card.getByText("vault が無いため選べません")).toBeVisible();
    await expect(card.getByRole("checkbox", { name: /アイデア/ })).toBeDisabled();
    await expect(card.getByTestId("replica-evicted")).toContainText("papers");
    await card.getByText("詳しい設定・状態（エキスパート）").click();
    await expect(card.getByTestId("replica-status")).toContainText("遅れ 2 件");
    await card.screenshot({ path: join(OUT, `写し-入-${width}.png`) });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
    expect(overflow).toBe(false);
  });
}
