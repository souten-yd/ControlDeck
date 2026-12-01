/**
 * 目的: ログインを保つ（persistent）設定の cookie が、ブラウザの復元後も有効で、期限と属性が正
 *       しい。
 * 評価: 復元した文脈でログイン画面にならず auth/me が通る。cookie は HttpOnly・Same
 *       Site=Lax で期限が約 30 日。
 * 対象: feature:auth-access, api:GET /api/v1/auth/me
 */
import { test, expect } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

for (const width of [1280, 320]) {
  test(`persistent login survives restored browser context (${width}px)`, async ({ page, context, browser }) => {
    test.skip(!hasSession(), "requires a test account or issued session");
    await page.setViewportSize({ width, height: 800 });
    await establishSession(page, context);
    await page.goto("/");
    await expect(page).not.toHaveURL(/\/login/);
    expect((await context.request.get("/api/v1/auth/me")).status()).toBe(200);
    const cookie = (await context.cookies()).find((item) => item.name === "cd_session")!;
    expect(cookie.httpOnly).toBe(true);
    expect(cookie.sameSite).toBe("Lax");
    expect(cookie.expires - Date.now() / 1000).toBeGreaterThan(29 * 86400);
    expect(cookie.expires - Date.now() / 1000).toBeLessThanOrEqual(31 * 86400);

    // Restore only persistent browser state, without logging in again.
    const restored = await browser.newContext({
      storageState: await context.storageState(),
      viewport: { width, height: 800 },
    });
    try {
      const reopened = await restored.newPage();
      await reopened.goto(new URL("/", page.url()).href);
      await expect(reopened).not.toHaveURL(/\/login/);
      await reopened.reload();
      await expect(reopened).not.toHaveURL(/\/login/);
      const status = await reopened.evaluate(async () => (await fetch("/api/v1/auth/me")).status);
      expect(status).toBe(200);
      const overflow = await reopened.evaluate(() => document.documentElement.scrollWidth > innerWidth);
      expect(overflow).toBe(false);
    } finally {
      await restored.close();
    }
  });
}
