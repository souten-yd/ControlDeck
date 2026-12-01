// 目的: 設定の機能と拡張に「箱の Python の Playwright」の行があり、未導入なら「導入」で install-jobs へ送られること。
//       入っていて新しい版があるとき、版の差分（from → to）が出て、「この版へ更新する」を押したときだけ update-jobs へ送られること。
//       「無効化」で disable が飛ぶこと。細かい版・sha256 はエキスパートのときだけ出ること。390px・1280px とも横にはみ出さない。
// 根拠: 2026-12-02 利用者「（Papercraft の capture.py が箱で動かない件）アドオンとして Settings で導入でき、利用できるようにして」。
//       API は page.route で模擬する（PyPI・Playwright の配布元から何も取得しない）。
import { expect, test, type Page } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

const base = { route_gated: false, requires: "", requires_installed: true, available: true, preview: false, requested_enabled: true,
  id: "box-playwright", name: "箱の Python の Playwright（画面の撮影・Papercraft の capture.py）", kind: "box-playwright", category: "cli",
  summary: "箱の中の python3 で playwright を使えるようにする（取得は約 170MB・展開後は約 400MB）" };
const pkg = { name: "playwright", version: "1.61.0", size: 47748926, sha256: "ba33bae6a13b3d9d354c751cb618af357d20fe1d57767cbcce52079bbef17ad3" };
const detail = { installed: true, enabled: true, root: "/data/tools/box-playwright", version: "1.61.0", python_ok: true, size_bytes: 170000000,
  diff: [] as { name: string; from: string; to: string }[], packages: [pkg], catalog: [] };
const missing = { ...base, installed: false, enabled: false, managed: false, health: "not-installed", version: "", error: "", executable: "",
  box_playwright: { ...detail, installed: false, enabled: false, version: "", packages: [] } };
const present = { ...base, installed: true, enabled: true, managed: false, health: "healthy", version: "1.61.0", error: "", executable: "", box_playwright: detail };
const outdated = { ...present, managed: true, box_playwright: { ...detail, diff: [{ name: "playwright", from: "1.61.0", to: "1.62.0" }] } };

async function mockFeatures(page: Page, feature: object) {
  await page.route(/\/api\/v1\/features$/, (route) => route.fulfill({ json: [feature] }));
  await page.route(/\/api\/v1\/features\/auto-update$/, (route) => route.fulfill({ json: { enabled: false, time: "04:00", last: {}, running: false } }));
}

for (const width of [390, 1280]) {
  test(`機能と拡張: 箱の Python の Playwright の導入（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "E2E credentials required");
    await page.setViewportSize({ width, height: 900 });
    await establishSession(page, context);
    await mockFeatures(page, missing);
    const posts: string[] = [];
    await page.route(/\/api\/v1\/features\/box-playwright\/install-jobs$/, (route) => {
      posts.push("install");
      return route.fulfill({ status: 201, json: { job_id: "job-box" } });
    });
    await page.route(/\/api\/v1\/jobs\/job-box$/, (route) => route.fulfill({ json: { id: "job-box", status: "running", progress: { status: "導入中" } } }));
    await page.goto("/settings/features");
    const card = page.locator("#feature-box-playwright");
    await expect(card.getByText("箱の Python の Playwright").first()).toBeVisible();
    await card.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `test-results/settings-box-playwright-${width}.png` });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    await card.getByRole("button", { name: "導入", exact: true }).click();
    await expect.poll(() => posts.length).toBe(1);
  });
}

test("機能と拡張: 版の差分を見せてから更新する。版と sha256 はエキスパートだけ", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  await page.setViewportSize({ width: 390, height: 900 });
  await establishSession(page, context);
  await page.addInitScript(() => localStorage.setItem("control-deck:commander-expert", "0"));
  await mockFeatures(page, outdated);
  const posts: string[] = [];
  await page.route(/\/api\/v1\/features\/box-playwright\/update-jobs$/, (route) => { posts.push("update"); return route.fulfill({ status: 201, json: { job_id: "job-up" } }); });
  await page.route(/\/api\/v1\/jobs\/job-up$/, (route) => route.fulfill({ json: { id: "job-up", status: "running", progress: { status: "更新中" } } }));
  await page.goto("/settings/features");
  const panel = page.locator("#feature-box-playwright").getByTestId("box-playwright-panel");
  await expect(panel.getByTestId("box-playwright-diff")).toContainText("playwright: 1.61.0 → 1.62.0");
  await expect(panel.getByTestId("box-playwright-expert")).toHaveCount(0);       // 切のとき sha256 は出さない
  expect(posts).toEqual([]);                                                    // 見せただけで取得はしない
  await panel.getByRole("button", { name: "この版へ更新する" }).click();
  await expect.poll(() => posts).toEqual(["update"]);
  await page.getByRole("switch", { name: "エキスパート" }).first().click();
  await expect(panel.getByTestId("box-playwright-expert")).toContainText("sha256 ba33bae6");
});

test("機能と拡張: 入っているものは無効化できる", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  await page.setViewportSize({ width: 390, height: 900 });
  await establishSession(page, context);
  await mockFeatures(page, present);
  const posts: string[] = [];
  await page.route(/\/api\/v1\/features\/box-playwright\/disable$/, (route) => { posts.push("disable"); return route.fulfill({ json: { ...present, enabled: false } }); });
  await page.goto("/settings/features");
  const panel = page.locator("#feature-box-playwright").getByTestId("box-playwright-panel");
  await expect(panel.getByTestId("box-playwright-diff")).toHaveCount(0);
  await panel.getByRole("button", { name: "無効化" }).click();
  await expect.poll(() => posts).toEqual(["disable"]);
});
