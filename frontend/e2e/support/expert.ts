import type { Page } from "@playwright/test";

/** エキスパート（細かい設定を開く切り替え）を、ページを開く前に決めておく。
 *  Models・Settings・Nexarch で同じ値（この端末に保存）。既定は切。 */
export async function presetExpert(page: Page, on: boolean): Promise<void> {
  await page.addInitScript((value) => {
    try { localStorage.setItem("control-deck:commander-expert", value ? "1" : "0"); } catch { /* 保存できない環境では既定のまま */ }
  }, on);
}
