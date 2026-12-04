import fs from "node:fs";
import { expect, test, type Page } from "@playwright/test";
import { presetExpert } from "./support/expert";
import { establishSession, hasSession } from "./support/session";

/** Knowledge の作り直し（2026-12-04・docs/design-knowledge-ux.md）: 主な流れを通し、写真を撮る。
 *
 *  目的: 利用者のしたいこと（探す → 結果 → 資料を開く → 読む・概要・AI の道具／資料の一覧から読む／入れる）が、
 *    入口の 3 つ（探す・資料・入れる）から迷わず辿れること。資料の詳細が、シートでもページでも同じ形（扱いの印・読む・概要・AI の道具）で、
 *    AI の道具は押した物だけが開くこと（空の説明が並ばない）。探すの結果に出どころの印が付くこと。1280・390・320px で横にはみ出さないこと。
 *  評価: 検証用インスタンスの架空の見本（backend/app/devdata）を、本物の API（GET /api/v1/search・/knowledge/documents）で通す。
 *    KUX_PHOTO_DIR を渡すと、各画面の写真をそこへ撮る（前後の比較用）。
 *  対象: feature:knowledge, api:GET /api/v1/search, file:frontend/src/pages/Knowledge.tsx,
 *    file:frontend/src/features/knowledge/library/LibraryDocument.tsx, file:frontend/src/features/knowledge/DocTools.tsx,
 *    file:frontend/src/features/knowledge/search/SearchHome.tsx
 *  根拠: 2026-12-04 利用者「資料をクリックしたときに表示されるウィンドウがよく分からない。Knowledge の機能全般を大改修して、
 *    不要な表示はエキスパートに格納。必要な機能に迷いなくアクセスできるように」。 */
const DIR = process.env.KUX_PHOTO_DIR ?? "";
async function shot(page: Page, name: string, fullPage = false) {
  if (!DIR) return;
  fs.mkdirSync(DIR, { recursive: true });
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${DIR}/${name}.png`, fullPage });
}
const noOverflow = async (page: Page) =>
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);

for (const width of [1280, 390, 320]) {
  test(`Knowledge の主な流れ: 探す → 資料を開く → 読む・概要・AI の道具 → 資料 → 入れる（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    test.setTimeout(150_000);
    await page.setViewportSize({ width, height: width === 1280 ? 900 : 844 });
    await presetExpert(page, false);
    await establishSession(page, context);

    // 入口は 3 つ。探すの入口に、どこを探すかの 1 行が出る
    await page.goto("/knowledge");
    const entrance = page.getByRole("group", { name: "Knowledge の入口" });
    for (const name of ["探す", "資料", "入れる"]) await expect(entrance.getByRole("button", { name, exact: true })).toBeVisible();
    await expect(page.getByTestId("search-scope-note")).toContainText("Noesis");
    await noOverflow(page);
    await shot(page, `${width}-01-探す-入口`, true);

    // 探す → 結果。1 件ごとに出どころの印
    await page.goto("/knowledge?q=" + encodeURIComponent("試験"));
    const results = page.getByTestId("search-results");
    await results.waitFor({ timeout: 20_000 });
    await expect(results.getByTestId("search-origin").first()).toContainText(/手元|Noesis/);
    await noOverflow(page);
    await shot(page, `${width}-02-探す-結果`, true);

    // 結果を押す → シート。扱いの印・区画 3 つ。道具は開くまで中身が無い
    await results.locator("li button").first().click();
    const sheet = page.getByRole("dialog", { name: "資料" });
    const doc = sheet.getByTestId("library-document");
    await expect(doc.getByTestId("doc-handling")).toBeVisible();
    await expect(doc.getByRole("tab", { name: "読む" })).toHaveAttribute("aria-selected", "true");
    await shot(page, `${width}-03-資料のシート-読む`);
    await doc.getByRole("tab", { name: "概要" }).click();
    await expect(doc.getByTestId("doc-facts")).toBeVisible();
    await shot(page, `${width}-03-資料のシート-概要`);
    await doc.getByRole("tab", { name: "AI の道具" }).click();
    const tools = doc.getByTestId("doc-tools");
    await expect(tools.getByTestId("doc-tool-links")).toBeVisible();
    await expect(tools.locator("[data-testid^=doc-tool-panel-]")).toHaveCount(0);      // 押すまで何も開かない（空の説明を並べない）
    await shot(page, `${width}-03-資料のシート-道具`);
    await tools.getByTestId("doc-tool-links").click();
    await expect(tools.getByTestId("doc-tool-panel-links")).toBeVisible();
    await shot(page, `${width}-03-資料のシート-道具-つながり`);
    await noOverflow(page);
    await page.keyboard.press("Escape");

    // 資料 → 一覧 → ページの詳細（シートと同じ形）
    await page.goto("/knowledge?tab=collections");
    await page.getByTestId("library-list").waitFor();
    await noOverflow(page);
    await shot(page, `${width}-04-資料-一覧`, true);
    await page.getByTestId("library-list").locator("button").first().click();
    const detail = page.getByTestId("library-document");
    await expect(detail.getByTestId("doc-handling")).toBeVisible();
    await expect(detail.getByTestId("doc-read")).toBeVisible();
    await noOverflow(page);
    await shot(page, `${width}-05-資料-詳細-読む`, true);
    await detail.getByRole("tab", { name: "概要" }).click();
    await shot(page, `${width}-05-資料-詳細-概要`, true);
    await detail.getByRole("tab", { name: "AI の道具" }).click();
    await shot(page, `${width}-05-資料-詳細-道具`, true);
    await page.goto("/knowledge?tab=collections&cat=standard");
    await page.getByTestId("library").waitFor();
    await shot(page, `${width}-06-資料-規格`, true);
    await page.goto("/knowledge?tab=collections&cat=book");
    await page.getByTestId("library").waitFor();
    await shot(page, `${width}-07-資料-本`, true);

    // 入れる（旧「取り込みと設定」の URL もここへ移る）
    await page.goto("/knowledge?tab=collections&view=manage");
    const add = page.getByTestId("knowledge-add");
    await expect(add).toBeVisible();
    await expect(page).toHaveURL(/tab=add/);
    for (const id of ["add-file", "add-book", "add-standard", "add-patent"]) await expect(add.getByTestId(id)).toBeVisible();
    await expect(page.getByRole("button", { name: "作り直し" })).toHaveCount(0);      // 作り直しはエキスパートの中
    await noOverflow(page);
    await shot(page, `${width}-08-入れる`, true);
    await add.getByTestId("add-book").click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await shot(page, `${width}-08-入れる-本`);
  });
}

test("Knowledge: エキスパートを入れると、作り直しと探すの内訳が出る（1280px）", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.setViewportSize({ width: 1280, height: 900 });
  await presetExpert(page, true);
  await establishSession(page, context);
  await page.goto("/knowledge?tab=add");
  await expect(page.getByRole("button", { name: "作り直し" })).toBeVisible();
  await shot(page, "1280-09-入れる-エキスパート", true);
  await page.goto("/knowledge?q=" + encodeURIComponent("試験"));
  await page.getByTestId("search-results").waitFor({ timeout: 20_000 });
  await expect(page.getByTestId("search-notes")).toContainText("ms");
  await shot(page, "1280-09-探す-エキスパート", true);
});
