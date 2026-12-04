import type { Page } from "@playwright/test";

/** エキスパート（細かい設定を開く切り替え）を、ページを開く前に決めておく。
 *  Models・Settings・Nexarch で同じ値（この端末に保存）。既定は切。 */
export async function presetExpert(page: Page, on: boolean): Promise<void> {
  await page.addInitScript((value) => {
    try { localStorage.setItem("control-deck:commander-expert", value ? "1" : "0"); } catch { /* 保存できない環境では既定のまま */ }
  }, on);
}

/** 新しい Nexarch（管制室）の入・切を、ページを開く前に決めておく（この端末に保存。既定は入）。
 *  切にすると、作り直す前の画面（チームを select で選ぶ・設定は「…」）になる。作り直す前の画面を守る spec は切で通す。 */
export async function presetNexarchRoom(page: Page, on: boolean): Promise<void> {
  await page.addInitScript((value) => {
    try { localStorage.setItem("control-deck:nexarch-room", value ? "1" : "0"); } catch { /* 保存できない環境では既定のまま */ }
  }, on);
}
