/**
 * 目的: 設定 › アカウント › コンパニオン機器の行で、その機器だけの「使う LLM」を選べる。PC 幅と 320px で崩れない。
 * 評価: 実在の機器（API で組み付け）の行に選択が出て、クラウドを選ぶと PUT /companion/devices/{id}/model にそのモデルの id が飛び、
 *       手元／クラウドの別が選択肢に出る。横にはみ出さない。一覧と保存の応答は模擬（実 OpenRouter は呼ばない）。
 * 対象: route:ui-api-companion, file:frontend/src/features/settings/CompanionSettings.tsx, file:frontend/e2e/companion-model.spec.ts
 */
import { expect, test, type Page } from "@playwright/test";

const username = process.env.CONTROL_DECK_E2E_USER;
const password = process.env.CONTROL_DECK_E2E_PASSWORD;
const CLOUD = "cloud:openrouter/vendor/fast-model";

async function login(page: Page) {
  test.skip(!username || !password, "CONTROL_DECK_E2E_USER/PASSWORD are required");
  await page.goto("/login");
  await page.getByLabel("ユーザー名").fill(username!);
  await page.getByLabel("パスワード").fill(password!);
  await page.getByRole("button", { name: "ログイン", exact: true }).click();
  await expect(page).not.toHaveURL(/\/login/);
}

test("picks the LLM per companion device without overflow", async ({ page }) => {
  await login(page);
  const code = await (await page.request.post("/api/v1/companion/pairing-codes", { headers: { "X-Requested-With": "ControlDeck" } })).json();
  const paired = await (await page.request.post("/api/v1/companion/device/pair", { data: { code: code.code, name: "e2e-watch", firmware: "t" } })).json();
  const saved: string[] = [];
  let chosen = "";
  await page.route("**/api/v1/companion/models", (route) => route.fulfill({ json: { models: [
    { id: "", name: "自動（手元）", where: "local", hint: "" },
    { id: "qwen-x", name: "Qwen X", where: "local", hint: "" },
    { id: CLOUD, name: "vendor/fast-model", where: "cloud", hint: "" },
  ] } }));
  await page.route(`**/api/v1/companion/devices/${paired.device_id}/model`, async (route) => {
    chosen = route.request().postDataJSON().model;
    saved.push(chosen);
    await route.fulfill({ json: { device: {} } });
  });
  await page.route("**/api/v1/companion/devices", async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    for (const d of body.devices) if (d.id === paired.device_id) d.model = chosen;
    await route.fulfill({ response: res, json: body });
  });
  try {
    for (const width of [1280, 320]) {
      await page.setViewportSize({ width, height: 800 });
      await page.goto("/settings/companion");
      const select = page.locator(`[data-companion-model="${paired.device_id}"]`);
      await expect(select).toBeVisible();
      await expect(select.locator("option", { hasText: "クラウド・外へ出ます" })).toHaveCount(1);
      await select.selectOption(CLOUD);
      await expect.poll(() => saved.at(-1)).toBe(CLOUD);
      await expect(select).toHaveValue(CLOUD);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
      await select.selectOption("");
      await expect.poll(() => saved.at(-1)).toBe("");
    }
  } finally {
    await page.request.delete(`/api/v1/companion/devices/${paired.device_id}`, { headers: { "X-Requested-With": "ControlDeck" } });
  }
});
