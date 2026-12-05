/** Models のタブ（5 つ）は、スマホでも文字を切らずに出す（横へ送る）。2026-12-05 利用者「文字が潰れている」（LLM / V…・RunP…）。 */
import { expect, test } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

for (const width of [320, 390]) {
  test(`Models のタブ ${width}px: 文字が切れずに読め、押せる大きさ`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: 800 });
    await establishSession(page, context);
    await page.goto("/models");
    const group = page.getByRole("group", { name: "モデルの種類" });
    await expect(group).toBeVisible();
    for (const label of ["LLM / VLM", "Embed / Reranker", "TTS / ASR"]) {
      const tab = group.getByRole("button", { name: label, exact: true });
      await expect(tab).toBeVisible();
      const cut = await tab.evaluate((el) => el.scrollWidth > el.clientWidth + 1);
      expect(cut, `${label} が切れている`).toBe(false);
      expect((await tab.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    }
    // 帯の中で横へ送れる（ページ全体は横にはみ出さない）
    const pageOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    expect(pageOverflow).toBe(false);
  });
}
