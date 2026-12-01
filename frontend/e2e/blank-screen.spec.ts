/**
 * 目的: 画面が白くならない。設定の繰り返し読み込み・描画中の例外・機能の停止で、案内かリダイレクトが出る。
 * 評価: 設定を繰り返し読み込んでも描画が空にならず、エラーが無い。描画中に投げる画面は「この画面を表示できません
 *       でした」を出して他の画面へ移れる。機能が止まったらルーターを組み直さず転送する。
 * 対象: feature:shell, feature:settings
 */
import { expect, test } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

test.beforeEach(async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials are required");
  await establishSession(page, context);
});

test("settings loads repeatedly without blanking", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(`pageerror: ${error.message}`));
  page.on("console", (message) => { if (message.type() === "error") errors.push(`console: ${message.text()}`); });

  for (let round = 0; round < 4; round += 1) {
    await page.goto("/settings", { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(1200);
    const length = await page.evaluate(() => document.getElementById("root")?.innerHTML.length ?? 0);
    expect(length, `round ${round} blanked; errors:\n${errors.join("\n")}`).toBeGreaterThan(500);
  }
  expect(errors, errors.join("\n---\n")).toEqual([]);
});

test("a throwing page shows a message instead of a blank screen", async ({ page }) => {
  // 配列を期待している所へ配列でないものを返し、描画中に確実に投げさせる
  await page.route("**/api/v1/auth/sessions", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: '{"oops":true}' }));

  await page.goto("/settings", { waitUntil: "domcontentloaded" });
  await expect(page.getByText("この画面を表示できませんでした")).toBeVisible({ timeout: 10_000 });
  // 画面全体は生きていて、他の画面へ移れること
  const length = await page.evaluate(() => document.getElementById("root")!.innerHTML.length);
  expect(length).toBeGreaterThan(1000);

  await page.goto("/", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(1200);
  await expect(page.getByText("この画面を表示できませんでした")).toHaveCount(0);
});

test("a feature turning off redirects instead of rebuilding the router", async ({ page }) => {
  await page.route("**/api/v1/meta", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    if (Array.isArray(body.enabled_features)) {
      body.enabled_features = body.enabled_features.filter((item: string) => item !== "opencode-v2");
    }
    await route.fulfill({ response, body: JSON.stringify(body) });
  });

  // OpenCode は v2 だけ（/opencode は /opencode-v2 への転送）なので、切るのは opencode-v2。
  // 検証用インスタンスでは OpenCode v2 が未導入で、サーバーが /opencode-v2 の直接の読み込みを 404 にする
  // （main.py の系列ごとの gate）。見たいのは画面側の遷移なので、"/" を読んでから画面の中で移る。
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(1500);
  // 転送が本当に起きたこと（router が replaceState で "/" へ戻した）を記録して確かめる。移れていないだけで通さない。
  await page.evaluate(() => {
    const replaced: string[] = [];
    (window as unknown as { __replaced: string[] }).__replaced = replaced;
    const original = history.replaceState.bind(history);
    history.replaceState = (data, unused, url) => { replaced.push(String(url)); original(data, unused, url); };
    history.pushState({}, "", "/opencode-v2");
    dispatchEvent(new PopStateEvent("popstate"));
  });
  await page.waitForTimeout(1500);
  const replaced = await page.evaluate(() => (window as unknown as { __replaced: string[] }).__replaced);
  expect(replaced.some((url) => new URL(url, "http://x").pathname === "/")).toBe(true);
  expect(new URL(page.url()).pathname).toBe("/");
  const length = await page.evaluate(() => document.getElementById("root")!.innerHTML.length);
  expect(length).toBeGreaterThan(500);
});
