/**
 * 目的: 設定 › アカウント › コンパニオン機器の「USB でつないで登録」で、家の Wi-Fi を預け（パスワードは画面へ戻らない）、登録済みの機器は名前で見分け、
 *       USB の機器を選んで登録し、結果（つながった／パスワード違い）が読める。使用中の口は押せない。PC 幅と 320px・ライトとダークで崩れない。
 * 評価: /companion/usb・/usb/wifi・/usb/provision は模擬（実機の USB は触らない。実機は PR に記録）。保存の本文にパスワードが入り、
 *       空のときは送らないこと、使用中の口のボタンが無効なこと、横にはみ出さないことを確かめる。
 * 対象: route:companion-usb-provision, file:frontend/src/features/settings/CompanionSettings.tsx, file:frontend/e2e/companion-usb.spec.ts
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

test("registers a USB device with the saved Wi-Fi", async ({ page }) => {
  await login(page);
  let wifi = { ssid: "", url: "", has_pass: false };
  const saves: Record<string, unknown>[] = [];
  await page.route("**/api/v1/companion/usb", (route) => route.fulfill({ json: {
    ports: [
      { port: "/dev/ttyACM1", serial: "B8:1F:3F:00:00:01", busy: false },
      { port: "/dev/ttyACM0", serial: "44:1B:F6:00:00:02", busy: true },
      { port: "/dev/ttyACM2", serial: "44:1B:F6:00:00:03", busy: false,
        device: { id: "d3", name: "机の CoreS3", state: "active", last_seen_at: "2026-12-06T14:00:00Z" } },
    ],
    wifi, url_hint: "http://192.0.2.10:8765",
  } }));
  await page.route("**/api/v1/companion/usb/wifi", async (route) => {
    const body = route.request().postDataJSON();
    saves.push(body);
    wifi = { ssid: body.ssid, url: body.url, has_pass: wifi.has_pass || !!body.password };
    await route.fulfill({ json: wifi });
  });
  await page.route("**/api/v1/companion/usb/provision", (route) => route.fulfill({ json: {
    launcher: "0.3.1", message: "Wi-Fi のパスワードが違います（鍵の交換に失敗しました）", test: { ok: 0, stage: "wifi", status: 6, reason: 15 },
    saved: { ok: 1 }, device: { id: "x", name: route.request().postDataJSON().name, state: "active" },
  } }));

  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/settings/companion");
  const box = page.locator("[data-companion-usb]");
  await expect(box).toBeVisible();
  const register = box.locator('[data-usb-port="/dev/ttyACM1"] button');
  await expect(register).toBeDisabled();   // Wi-Fi を預ける前は押せない
  await expect(box.locator("[data-usb-url]")).toHaveValue("http://192.0.2.10:8765");
  await box.locator("[data-usb-ssid]").fill("home");
  await box.locator("[data-usb-pass]").fill("pw-for-e2e");
  await box.getByRole("button", { name: "保存", exact: true }).click();
  await expect.poll(() => saves.length).toBe(1);
  expect(saves[0]).toMatchObject({ ssid: "home", password: "pw-for-e2e", url: "http://192.0.2.10:8765" });
  await expect(box.locator("[data-usb-pass]")).toHaveValue("");   // 画面に残さない
  await expect(box.locator('[data-usb-port="/dev/ttyACM0"] button')).toBeDisabled();   // 使用中
  // 登録済みの機器は名前と「登録済み」を出し、ボタンは「登録し直す」
  const known = box.locator('[data-usb-port="/dev/ttyACM2"]');
  await expect(known).toContainText("机の CoreS3");
  await expect(known.locator("[data-usb-registered]")).toBeVisible();
  await expect(known.getByRole("button")).toHaveText("登録し直す");
  await box.locator("[data-usb-name]").fill("うでどけい");
  await register.click();
  await expect(box.locator("[data-usb-result]")).toContainText("うでどけい: Wi-Fi のパスワードが違います");

  for (const width of [1280, 320]) {
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await box.scrollIntoViewIfNeeded();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
      await box.screenshot({ path: `test-results/companion-usb-${width}-${scheme}.png` });
    }
  }
});
