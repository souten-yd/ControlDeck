/**
 * 目的: 設定 › アカウント › コンパニオン機器の行で、その機器だけの「読み上げの声」と速さを選べ、試聴できる。PC 幅と 320px で崩れない。
 * 評価: 実在の機器（API で組み付け）の行に声・速さの選択と試聴ボタンが出て、選ぶと PUT /companion/devices/{id}/voice に声・速さが飛び、
 *       試聴は既存の POST /speech/tts へ選んだ声・速さで飛ぶ。横にはみ出さない。一覧・保存・合成は模擬（本番の TTS は呼ばない）。
 * 対象: route:ui-api-companion, file:frontend/src/features/settings/CompanionSettings.tsx, file:frontend/e2e/companion-voice.spec.ts
 */
import { expect, test, type Page } from "@playwright/test";

const username = process.env.CONTROL_DECK_E2E_USER;
const password = process.env.CONTROL_DECK_E2E_PASSWORD;

async function login(page: Page) {
  test.skip(!username || !password, "CONTROL_DECK_E2E_USER/PASSWORD are required");
  await page.goto("/login");
  await page.getByLabel("ユーザー名").fill(username!);
  await page.getByLabel("パスワード").fill(password!);
  await page.getByRole("button", { name: "ログイン", exact: true }).click();
  await expect(page).not.toHaveURL(/\/login/);
}

test("picks the reading voice per companion device without overflow", async ({ page }) => {
  await login(page);
  const code = await (await page.request.post("/api/v1/companion/pairing-codes", { headers: { "X-Requested-With": "ControlDeck" } })).json();
  const paired = await (await page.request.post("/api/v1/companion/device/pair", { data: { code: code.code, name: "e2e-watch", firmware: "t" } })).json();
  const saved: { voice?: string; speed?: number }[] = [];
  const state = { voice: "", speech_rate: 0 };
  const tts: { voice?: string; speed?: number }[] = [];
  await page.route("**/api/v1/companion/voices", (route) => route.fulfill({ json: {
    voices: [{ id: "", name: "既定（女性 1）", gender: "" }, { id: "F2", name: "女性 2", gender: "female" }, { id: "M3", name: "男性 3", gender: "male" }],
    speed: { min: 0.7, max: 2, default: 1.05, steps: [0.85, 0.95, 1.05, 1.25, 1.5] } } }));
  await page.route(`**/api/v1/companion/devices/${paired.device_id}/voice`, async (route) => {
    const body = route.request().postDataJSON();
    saved.push(body);
    if (body.voice !== undefined) state.voice = body.voice;
    if (body.speed !== undefined) state.speech_rate = body.speed;
    await route.fulfill({ json: { device: {} } });
  });
  await page.route("**/api/v1/speech/tts", async (route) => {
    tts.push(route.request().postDataJSON());
    await route.fulfill({ status: 409, json: { detail: "模擬: 合成しません" } });
  });
  await page.route("**/api/v1/companion/devices", async (route) => {
    try {
      const res = await route.fetch();
      const body = await res.json();
      for (const d of body.devices) if (d.id === paired.device_id) Object.assign(d, state);
      await route.fulfill({ response: res, json: body });
    } catch { /* 画面の移動で取り消された要求 */ }
  });
  try {
    for (const width of [1280, 320]) {
      await page.setViewportSize({ width, height: 800 });
      await page.goto("/settings/companion");
      const voice = page.locator(`[data-companion-voice="${paired.device_id}"]`);
      await expect(voice).toBeVisible();
      await voice.selectOption("M3");
      await expect.poll(() => saved.at(-1)?.voice).toBe("M3");
      await page.locator(`[data-companion-speed="${paired.device_id}"]`).selectOption("1.25");
      await expect.poll(() => saved.at(-1)?.speed).toBe(1.25);
      await expect(voice).toHaveValue("M3");
      await page.locator(`[data-companion-voice-sample="${paired.device_id}"]`).click();
      await expect.poll(() => tts.at(-1)).toMatchObject({ voice: "M3", speed: 1.25 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
      await voice.selectOption("");
      await expect.poll(() => saved.at(-1)?.voice).toBe("");
    }
  } finally {
    await page.request.delete(`/api/v1/companion/devices/${paired.device_id}`, { headers: { "X-Requested-With": "ControlDeck" } });
  }
});
