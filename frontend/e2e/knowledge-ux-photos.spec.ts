import fs from "node:fs";
import { expect, test, type Page } from "@playwright/test";
import { presetExpert } from "./support/expert";
import { establishSession, hasSession } from "./support/session";
import { mockSearch, type MockHit } from "./support/searchMock";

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

/** 目的: 探すの結果が 30 件で止まらず「続きを読み込む」で最後まで出ること。1 件ごとに出どころ（手元・Noesis）と守る資料の印が出ること。
 *    Noesis に問わなかった理由（守る資料が当たった）が 1 行で出ること。Noesis だけの結果は小さなシートで開くこと。
 *  評価: 串刺し検索の応答を約束の形で差し替える（45 件・20 件ずつ。本物の深掘りは backend の test_later_pages_dig_deeper_than_the_first_30）。
 *  根拠: 2026-12-04 利用者「Noesis のニュースも検索できるようになっているか」「いま 30 件しか検索されないけど仕様か」。 */
for (const width of [1280, 320]) {
  test(`探す: 出どころの印・続きの読み込み・Noesis の結果（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 1280 ? 900 : 720 });
    await presetExpert(page, false);
    await establishSession(page, context);
    const hits: MockHit[] = [
      { ref: "noesis:d7", type: "news", title: "Fictional lab opens a test site", title_ja: "架空の研究所が試験場を開く", origin: { local: false, noesis: true }, noesis_ref: "d7", date: "2099-01-05", excerpt: "架空市で試験場が動き始めた。", detail: { media: "架空通信" } },
      { ref: "patents:900", title: "手元と Noesis の両方にある公報", origin: { local: true, noesis: true }, noesis_ref: "k:patents_public/3", excerpt: "試験の方法の説明。", matched_fields: ["body"], detail: { number: "JP2099900900A" } },
      ...Array.from({ length: 43 }, (_, i) => ({ ref: `patents:${i + 1}`, title: `架空の試験装置 ${i + 1}`, excerpt: `試験の条件 ${i + 1}`, matched_fields: ["body"], detail: { number: `JP20990${String(i + 1).padStart(5, "0")}A` } })),
    ];
    await page.route("**/api/v1/knowledge/essences/search", (route) => route.fulfill({ json: { items: [], next_cursor: null, limit: 50, kinds: {} } }));
    await page.route("**/api/v1/news/noesis/items/7", (route) => route.fulfill({ json: { ok: true, item: { id: 7, title: "Fictional lab opens a test site", title_ja: "架空の研究所が試験場を開く", url: "https://example.com/lab", source: "架空通信", summary_ja: "架空市で新しい試験場が動き始めた（見本）。", summary: "", gist: "", body: "" } } }));
    const calls = await mockSearch(page, hits, { noesis: "used" });
    await page.goto("/knowledge?q=" + encodeURIComponent("試験"));
    const results = page.getByTestId("search-results");
    await expect(results.locator("li")).toHaveCount(20);
    await expect(page.getByTestId("search-sources")).toContainText("手元の資料と Noesis");
    await expect(results.locator("li").nth(0).getByTestId("search-origin")).toHaveAttribute("data-origin", "noesis");
    await expect(results.locator("li").nth(1).getByTestId("search-origin")).toHaveText("手元Noesis");
    await expect(results.locator("li").nth(2).getByTestId("search-origin")).toHaveText("手元");
    await expect(page.getByTestId("search-total")).toContainText("45 件以上");
    await noOverflow(page);
    await shot(page, `${width}-10-探す-出どころと続き`, true);
    // 続き: 20 → 40 → 45 件。30 件で止まらない。最後は「ここまでです」
    await page.getByTestId("search-more").click();
    await expect(results.locator("li")).toHaveCount(40);
    await page.getByTestId("search-more").click();
    await expect(results.locator("li")).toHaveCount(45);
    await expect(page.getByTestId("search-more")).toHaveCount(0);
    await expect(page.getByTestId("search-end")).toContainText("45 件");
    expect(calls.map((c) => c.page)).toEqual([1, 2, 3]);
    // Noesis だけの結果は、その場の小さなシート（題・要点・元のページ）
    await results.locator("li").nth(0).getByRole("button").click();
    const preview = page.getByTestId("noesis-preview");
    await expect(preview).toContainText("架空市で新しい試験場が動き始めた（見本）。");
    await expect(preview.getByRole("link", { name: "元のページを開く" })).toHaveAttribute("href", "https://example.com/lab");
    await shot(page, `${width}-10-探す-Noesisの結果`);
    await page.keyboard.press("Escape");

    // 守る資料が当たったとき: Noesis へ問わなかったことを 1 行で言い、守る資料の印を出す
    await page.unroute(/\/api\/v1\/search\?/);
    await mockSearch(page, [{ ref: "patents:5", title: "未公開の出願（見本）", protected: true, excerpt: "試験の条件", matched_fields: ["body"] }], { noesis: "guarded" });
    await page.goto("/knowledge?q=" + encodeURIComponent("条件"));
    await expect(page.getByTestId("search-sources")).toContainText("Noesis には問い合わせていません");
    await expect(page.getByTestId("search-results").getByTestId("search-origin")).toContainText("守る資料");
    await noOverflow(page);
    await shot(page, `${width}-10-探す-守る資料`, true);
  });
}
