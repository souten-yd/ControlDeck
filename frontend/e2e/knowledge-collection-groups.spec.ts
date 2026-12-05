import fs from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { presetExpert } from "./support/expert";
import { establishSession, hasSession } from "./support/session";

/** Knowledge › 入れる › 置き場所（コレクション）: カテゴリの見出しごとにまとまること・置き場の削除がごみ箱を通ること。
 *
 *  目的: 内部の名前（books・chat-<会話ID>）のまま並ばず、本・特許・規格・調査・自分で作った置き場・会話・その他の見出し（件数つき）にまとまり、
 *    表示名は利用者の言葉（books→本。会話は題名、消えた会話は「消えた会話（日付）」）で出ること。会話のまとまりは普段は畳まれ、開けること。
 *    内部の名前はエキスパートのときだけ出ること。消すときの確認が件数と種類（本・守る資料・規格）を出し、決まった置き場は
 *    「中身をごみ箱へ」（置き場は残る）、自分で作った置き場は「削除する」になること。1280px と 320px で横にはみ出さないこと。
 *  評価: 一覧・確認・削除の API を作り物の応答に差し替えて画面を確かめる（分類と削除の本物は backend/tests/test_knowledge_collection_groups.py・test_knowledge_collection_trash.py）。
 *    GROUPS_PHOTO_DIR を渡すと、各画面の写真をそこへ撮る。
 *  対象: feature:knowledge, api:GET /api/v1/knowledge/collections, api:DELETE /api/v1/knowledge/collections/{name}, file:frontend/src/features/knowledge/CollectionGroups.tsx
 *  根拠: 2026-12-05 利用者「books・chat-… と内部の名前のまま並び何が何だか分からない。カテゴリごとにまとめて」「置き場を全部消したら本が完全に消えた」。 */

const row = (collection: string, kind: string, category: string, label: string, extra: Record<string, unknown> = {}) => ({
  collection, shard: "general", kind, chunks: 12, documents: 3, strategy: "recursive", search_mode: "hybrid", embed_model: "x", description: "",
  category, category_label: "", label, fixed: false, sensitivity: "confidential", updated: 1_796_000_000, ...extra });
const ROWS = [
  row("books", "book", "book", "本", { documents: 1, chunks: 11922, fixed: true }),
  row("patent-sources", "patent", "patent", "特許（公開データ）", { shard: "patents", fixed: true }),
  row("standards", "standard", "standard", "規格", { shard: "standards", documents: 11, fixed: true }),
  row("research", "general", "research", "調査の結果（AI の答え）", { fixed: true }),
  row("notes", "general", "own", "notes"),
  row("chat-04ea9f1192924241", "conversation", "conversation", "放熱設計の相談", { updated: 1_796_200_000 }),
  row("chat-0a9c94bf1f4442e9", "conversation", "conversation", "消えた会話（2026-12-03）", { conversation_gone: true }),
  row("mystery", "weird", "other", "mystery"),
  row("news", "news", "research", "ニュース", { shard: "news", documents: 2684, chunks: 2684, fixed: true }),      // 自動で管理するので一覧に出さない
];

async function stub(page: Page) {
  const deleted: string[] = [];
  await page.route(/\/api\/v1\/knowledge\/collections$/, (route) => route.fulfill({ json: ROWS }));
  await page.route("**/api/v1/knowledge/collections/*/delete-preview", (route) => {
    const name = decodeURIComponent(new URL(route.request().url()).pathname.split("/").at(-2) ?? "");
    const fixed = ["books", "standards"].includes(name);
    return route.fulfill({ json: { collection: name, documents: name === "books" ? 1 : 3, chunks: name === "books" ? 11922 : 30, protected: name === "books" || name === "standards" ? 1 : 0,
      books: name === "books" ? 1 : 0, standards: name === "standards" ? 11 : 0, fixed, keeps_collection: fixed, retention_days: 30 } });
  });
  await page.route(/\/api\/v1\/knowledge\/collections\/[^/]+$/, (route) => {
    if (route.request().method() !== "DELETE") return route.fallback();
    deleted.push(decodeURIComponent(new URL(route.request().url()).pathname.split("/").at(-1) ?? ""));
    return route.fulfill({ json: { ok: true, trashed: 3, collection_removed: true, retention_days: 30 } });
  });
  return deleted;
}
async function noHorizontalOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
}
async function photo(page: Page, name: string) {
  const dir = process.env.GROUPS_PHOTO_DIR;
  if (!dir) return;
  fs.mkdirSync(dir, { recursive: true });
  await page.screenshot({ path: path.join(dir, `${name}.png`), fullPage: true });
}

for (const width of [1280, 320]) {
  test(`置き場所はカテゴリの見出しごとにまとまり、会話は畳まれている（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 320 ? 720 : 900 });
    await establishSession(page, context);
    await presetExpert(page, false);
    await stub(page);
    await page.goto("/knowledge?tab=add");
    const section = page.getByTestId("knowledge-collections");
    for (const [key, title, count] of [["book", "本", 1], ["patent", "特許", 1], ["standard", "規格", 1], ["research", "調査（Web 収集など）", 1], ["own", "自分で作った置き場", 1], ["conversation", "会話", 2], ["other", "その他", 1]] as const) {
      const g = page.getByTestId(`collection-group-${key}`);
      await expect(g).toContainText(title);
      await expect(g).toContainText(String(count));
    }
    await expect(section).not.toContainText("chat-04ea9f1192924241");        // 内部の名前は普段は出さない
    await expect(section).not.toContainText("patent-sources");
    await expect(section.getByText("ニュース", { exact: true })).toHaveCount(0);      // ニュースは自動で管理する置き場なので出さない（2026-12-05 利用者）
    await expect(section.getByText("放熱設計の相談")).toHaveCount(0);          // 会話は畳まれている
    await expect(section.getByText("本", { exact: true }).first()).toBeVisible();
    await photo(page, `after-${width}-closed`);
    await section.getByRole("button", { name: /会話/ }).click();
    await expect(section.getByText("放熱設計の相談")).toBeVisible();
    await expect(section.getByText("消えた会話（2026-12-03）")).toBeVisible();
    await photo(page, `after-${width}-conversations-open`);
    await noHorizontalOverflow(page);
  });
}

test("エキスパートでは内部の名前が小さく出る", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await establishSession(page, context);
  await presetExpert(page, true);
  await stub(page);
  await page.goto("/knowledge?tab=add");
  await expect(page.getByTestId("collection-internal-name").filter({ hasText: "patent-sources" })).toBeVisible();
});

test("消す確認が件数と種類を出し、決まった置き場は中身だけ・自分の置き場は削除になる", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.setViewportSize({ width: 1280, height: 900 });
  await establishSession(page, context);
  await presetExpert(page, false);
  const deleted = await stub(page);
  await page.goto("/knowledge?tab=add");
  await page.getByRole("button", { name: "本を削除" }).click();
  const dlg = page.getByTestId("delete-collection-confirm");
  // 1 文書・11,922 チャンクの本: 文書の数を出し、チャンクは添えるだけ（チャンクを文書として数えない）
  await expect(dlg).toContainText("消える（ごみ箱へ入る）文書: 1 件");
  await expect(dlg).toContainText("チャンク 11,922");
  await expect(dlg).toContainText("守る資料 1 件");
  await expect(dlg).toContainText("本 1 件");
  await expect(dlg).not.toContainText("文書: 11,922 件");
  await expect(dlg).toContainText("置き場そのものは残り");
  await photo(page, "after-1280-delete-fixed");
  await page.getByRole("button", { name: "中身をごみ箱へ" }).click();
  await expect.poll(() => deleted).toEqual(["books"]);
  await page.getByRole("button", { name: "notesを削除" }).click();
  await expect(page.getByRole("button", { name: "削除する" })).toBeVisible();
  await expect(page.getByTestId("delete-collection-confirm")).not.toContainText("置き場そのものは残り");
});
