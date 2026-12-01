/**
 * 目的: Models の共通の VRAM マージンが、エキスパートの画面から保存され、再読み込みしても残る。
 * 評価: runtime-policy に 3.25 GiB が保存され、画面の欄にも 3.25 が残る。エラーが
 *       無い（各幅）。
 * 対象: feature:models, api:PUT /api/v1/models/runtime-policy
 */
import { expect, test } from "@playwright/test";
import { establishSession } from "./support/session";
import { presetExpert } from "./support/expert";


for (const width of [320, 1280]) {
  test(`common VRAM margin persists at ${width}px`, async ({ page, context }) => {
    await page.setViewportSize({ width, height: 900 });
    // VRAM マージンは数値の調整なので、エキスパートのときだけ出る（2026-11-29 の整理）
    await presetExpert(page, true);
    await establishSession(page, context);
    const errors: string[] = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto("/models");
    await page.getByRole("button", { name: "LLM 共通設定", exact: true }).click();
    const sheet = page.getByRole("dialog", { name: "LLM 共通設定", exact: true });
    const margin = sheet.getByLabel("VRAM マージン（GiB）", { exact: true });
    await expect(margin).toBeVisible();
    await margin.fill("3.25");
    await expect(sheet.getByText("RAM の余裕とは別です。", { exact: false })).toBeVisible();
    await margin.scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: `/tmp/vram-margin-${width}.png` });
    const saved = page.waitForResponse(response => response.url().endsWith("/models/runtime-policy") && response.request().method() === "PUT");
    await sheet.getByRole("button", { name: "保存", exact: true }).click();
    const response = await saved;
    expect(response.ok()).toBe(true);
    expect((await response.json()).policy.vram_margin_gib).toBe(3.25);
    await page.reload();
    await page.getByRole("button", { name: "LLM 共通設定", exact: true }).click();
    await expect(page.getByLabel("VRAM マージン（GiB）", { exact: true })).toHaveValue("3.25");
    expect(errors).toEqual([]);
  });
}
