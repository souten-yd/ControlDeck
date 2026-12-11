import { expect, test, type Page } from "@playwright/test";
import { presetExpert } from "./support/expert";
import { establishSession, hasSession } from "./support/session";
import { mockAtlas } from "./support/atlasMock";

/** Knowledge › 体系（技術の体系）: 分野 → 概念 → 札 → 本 → 目次 → ページ（画像と原文）。
 *
 *  目的: 体系タブで分野の木（2 段）・概念の一覧・概念の札（定義・古い記述／現行と違う可能性の札・隠した項目 n 件）・本の詳細（出典の行・目次・ページの画像と原文・読みやすく／原文のまま・〓 の箱・数式の切り抜き・深く読む）が
 *    1280px（3 列）と 320px（1 列の掘り下げ）で崩れず、エキスパートの切と入で P の番号・CONF などの出し分けができること。Noesis につながっていないときは空の枠。
 *  評価: /api/v1/knowledge/atlas/* を設計の約束の形で差し替える（e2e/support/atlasMock.ts。中継の本物の動きは backend/tests/test_knowledge_atlas_relay.py）。撮影は test-results/atlas-*.png。
 *  対象: feature:knowledge, api:GET /api/v1/knowledge/atlas/taxonomy, api:GET /api/v1/knowledge/atlas/concepts/{id}, api:POST /api/v1/knowledge/atlas/books/{pid}/priority,
 *    file:frontend/src/features/knowledge/atlas/AtlasHome.tsx, file:frontend/src/features/knowledge/atlas/BookDetail.tsx, file:frontend/src/api/atlas.ts
 *  根拠: 2026-12-11 docs/design-knowledge-atlas.md §1・§2・計画 §12.4（知識の状態の見せ方）。 */
const noOverflow = async (page: Page) =>
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);

for (const width of [1280, 320]) {
  for (const expert of [false, true]) {
    test(`体系: 分野 → 概念の札 → 本 → ページ（${width}px・エキスパート${expert ? "入" : "切"}）`, async ({ page, context }) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      await page.setViewportSize({ width, height: width === 320 ? 720 : 900 });
      await presetExpert(page, expert);
      await establishSession(page, context);
      const calls = await mockAtlas(page);
      const shot = (name: string) => page.screenshot({ path: `test-results/atlas-${name}-${width}-${expert ? "expert" : "plain"}.png`, fullPage: width === 320 });
      await page.goto("/knowledge?tab=atlas");
      await expect(page.getByTestId("atlas-band")).toContainText("本を取り込んでいます");
      if (width === 320) {
        await expect(page.getByTestId("atlas-fields")).toBeVisible();
        await page.getByRole("button", { name: /電気・電子工学/ }).click();
      }
      await expect(page.getByTestId("atlas-contents")).toContainText("電気・電子工学");
      await expect(page.getByTestId("atlas-contents")).toContainText("本 4,812 冊");
      await noOverflow(page); await shot("fields");
      await page.getByRole("button", { name: /^変圧器/ }).first().click();
      const cardEl = page.getByTestId("concept-card");
      await expect(cardEl).toContainText("昔の書き方: 變壓器");
      await expect(cardEl.getByTestId("claim-notice").filter({ hasText: "古い記述（1935 年時点）" })).toBeVisible();
      await expect(cardEl.getByText("現行と違う可能性")).toBeVisible();
      await expect(cardEl.getByTestId("quote").first()).toContainText("原文");
      await cardEl.getByTestId("hidden-toggle").click();
      expect(calls.some((c) => c.url.includes("include_hidden=1"))).toBe(true);
      await noOverflow(page); await shot("concept");
      const books = page.getByTestId("concept-books");
      await expect(books.getByTestId("stage-mark").first()).toContainText("知識あり");
      if (expert) await expect(books.getByTestId("stage-mark").first()).toContainText("P3"); else await expect(books.getByTestId("stage-mark").first()).not.toContainText("P3");
      await books.getByRole("button", { name: /電気機械変圧器及非同期機/ }).click();
      await expect(page.getByTestId("attribution").first()).toContainText("国立国会図書館デジタルコレクション（編集・加工済み）");
      await expect(page.getByTestId("deep-read-text")).toContainText("数式と図はまだ文字にしていません");
      const priority = page.waitForRequest((r) => r.url().includes("/priority") && r.method() === "POST");
      await page.getByRole("button", { name: "この本を深く読む" }).click();
      await priority;
      await expect(page.getByTestId("deep-read-text")).toContainText("深く読む順番待ち · 2 番目");
      await expect(page.getByTestId("book-toc")).toContainText("第二章 變壓器の理論");
      await noOverflow(page); await shot("book");
      await page.getByRole("button", { name: /b\. 鐵心のある場合/ }).click();
      const pages = page.getByTestId("book-pages");
      await expect(pages.getByTestId("page-text")).toContainText("両辺から");        // 読みやすく（既定）
      await expect(pages.getByTestId("page-text").getByRole("img", { name: "判読できない文字" }).first()).toBeVisible();
      await expect(pages.getByTestId("formula-crop")).toBeVisible();
      await expect(pages.getByText("このページには文字にできなかった数式があります")).toBeVisible();
      if (expert) await expect(pages.getByTestId("page-text")).toContainText("0.81");
      await pages.getByRole("button", { name: "原文のまま" }).click();
      await expect(pages.getByTestId("page-text")).toContainText("兩邊から");
      await expect(pages.getByTestId("text-mode-note")).toContainText("旧字体・空白を含みます");
      if (width === 320) { await pages.getByRole("button", { name: "画像", exact: true }).click(); await expect(pages.getByRole("group", { name: "見開きの半分" })).toBeVisible(); }
      else await expect(pages.getByTestId("page-image").locator("svg image")).toHaveCount(1);
      await noOverflow(page); await shot("page");
    });
  }
}

test("体系: Noesis につながっていないときは空の枠（320px）", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.setViewportSize({ width: 320, height: 720 });
  await presetExpert(page, false);
  await establishSession(page, context);
  await mockAtlas(page, { linked: false });
  await page.goto("/knowledge?tab=atlas");
  await expect(page.getByText("Noesis につながっていません。体系は Noesis に置いています。")).toBeVisible();
  await expect(page.getByRole("button", { name: "接続を確かめる" })).toBeVisible();
  await noOverflow(page);
  await page.screenshot({ path: "test-results/atlas-unlinked-320.png" });
});

test("体系: まだ本が無いときは「取り込みを始める」（1280px）", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.setViewportSize({ width: 1280, height: 900 });
  await presetExpert(page, false);
  await establishSession(page, context);
  await mockAtlas(page, { empty: true });
  await page.goto("/knowledge?tab=atlas");
  await expect(page.getByText("まだ本がありません。国立国会図書館の技術図書を取り込むと、分野ごとにたどれます。")).toBeVisible();
  await expect(page.getByRole("link", { name: "取り込みを始める" })).toBeVisible();
});
