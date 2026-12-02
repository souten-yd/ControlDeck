/** 端末に live=off が残っているとき、画面の上に印が出て、ワンタップで解除できること（320px・390px）。
 *  目的: 「携帯で画面が動かない」の原因が設定の消し忘れ（localStorage の cd.debug.live=off）だった場合に、
 *        利用者が一目で気づいて直せる。残っていなければ印は出ない。
 *  根拠: 2026-12-02 利用者「モバイルではライブに動かず遅い周期でしか更新されない」。 */
import { expect, test } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

for (const width of [320, 390]) {
  test(`live=off banner shows and clears at ${width}px`, async ({ page, context }) => {
    test.skip(!hasSession(), "E2E credentials are required");
    await establishSession(page, context);
    await page.setViewportSize({ width, height: 780 });
    await page.goto("/settings", { waitUntil: "domcontentloaded" });
    await page.evaluate(() => localStorage.removeItem("cd.debug.live"));
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForTimeout(1500);
    await expect(page.locator("[data-live-off-banner]")).toHaveCount(0);

    await page.evaluate(() => localStorage.setItem("cd.debug.live", "off"));
    await page.reload({ waitUntil: "domcontentloaded" });
    const banner = page.locator("[data-live-off-banner]");
    await expect(banner).toBeVisible();
    const box = await banner.boundingBox();
    expect(box && box.x >= 0 && box.x + box.width <= width + 0.5, "横にはみ出さない").toBe(true);

    await page.locator("[data-live-off-clear]").click();
    await page.waitForLoadState("domcontentloaded");
    await expect(page.locator("[data-live-off-banner]")).toHaveCount(0);
    expect(await page.evaluate(() => localStorage.getItem("cd.debug.live"))).toBeNull();
  });
}
