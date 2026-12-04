import { expect, test, type Page } from "@playwright/test";
import { presetExpert } from "./support/expert";
import { establishSession, hasSession } from "./support/session";

/** Knowledge › 資料 › 本: 購入した本（PDF・EPUB）の一覧と「本を入れる」入口。
 *
 *  目的: 「本」の分類が出て、題名・著者・出版社・年・章の数が並び、機密・手元の LLM だけで使うことが短く書いてあること。
 *    本が 1 冊も無いとき、空の説明と「本を入れる」が出ること。「本を入れる」は端末で選んだ PDF・EPUB を実際に POST /knowledge/uploads で送り
 *    （進み具合・複数・失敗の日本語の理由）、戻りの upload_id を POST /knowledge/books/pdf-jobs へ渡すこと（2026-12-04 端末から入れる形へ）。
 *    サーバーのパスで入れる欄はエキスパートのときだけ出て、PDF・EPUB 以外は送れないこと。320px と PC 幅で横にはみ出さないこと。
 *  評価: 一覧と取り込みの応答を差し替えて画面を確かめる（本物の取り込みは backend/tests/test_knowledge_books.py）。撮影は test-results/knowledge-books-*.png。
 *  対象: feature:knowledge, api:POST /api/v1/knowledge/books/pdf-jobs, file:frontend/src/features/knowledge/library/Library.tsx
 *  根拠: 2026-12-04 利用者「DRM フリーの買った本の pdf があるが Knowledge のどこに入れたら、規格などとの統一抽出機能を使って図書として保存できるか？」。 */

const base = { collection: "books", sensitivity: "confidential", ai_use: "local_only", created: 1_800_000_000, has_original: true, has_summary: false, summary_line: "", title_ja: "", category: "book" };
const BOOKS = [
  { ...base, ref: "general:1", number: "9781234567897", title: "熱設計の基礎と実践", authors: ["山田 太郎", "鈴木 花子"], publisher: "架空技術出版", date: "2019", year: 2019, chapters: 12 },
  { ...base, ref: "general:2", number: "", title: "Signal Processing Primer", authors: ["Jane Doe"], publisher: "Pub Co", date: "2021", year: 2021, chapters: 8 },
  { ...base, ref: "general:3", number: "", title: "著者の分からない本", authors: [], publisher: "", date: "", year: null, chapters: 0 },
];

async function stub(page: Page, books: typeof BOOKS) {
  const posts: unknown[] = [];
  await page.route(/\/api\/v1\/knowledge\/documents(\?.*)?$/, (route) => {
    const url = new URL(route.request().url());
    const category = url.searchParams.get("category") ?? "patent";
    const items = category === "book" ? books : [];
    return route.fulfill({ json: {
      items, total: items.length, page: 1, per_page: 50, pages: 1, category, sort: "newest", match: "strict", q: "",
      counts: { patent: 0, standard: 0, paper: 0, book: books.length, general: 0, research: 0 },
      facets: { sections: {}, assignees: [], years: [{ name: "2021", count: 1 }, { name: "2019", count: 1 }], publishers: [{ name: "Pub Co", count: 1 }, { name: "架空技術出版", count: 1 }], statuses: [] },
      sections: {}, top: [] } });
  });
  await page.route("**/api/v1/knowledge/books/pdf-jobs", (route) => { posts.push(route.request().postDataJSON()); return route.fulfill({ status: 201, json: { job_id: "j1" } }); });
  await page.route("**/api/v1/jobs/j1**", (route) => route.fulfill({ json: { status: "running", error: "", progress: { status: "章を読んでいます", completed: 1, total: 4 } } }));
  return posts;
}

async function noHorizontalOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
}
const shot = (name: string) => `test-results/knowledge-books-${name}.png`;

for (const width of [1280, 320]) {
  test(`本: 一覧に題名・著者・出版社・年・章が並び、機密の注記が出る（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 320 ? 720 : 900 });
    await establishSession(page, context);
    await presetExpert(page, false);
    await stub(page, BOOKS);
    await page.goto("/knowledge?tab=collections&cat=book");
    const library = page.getByTestId("library");
    await expect(library.getByRole("button", { name: /^本 3$/ })).toHaveAttribute("aria-pressed", "true");
    await expect(library.getByTestId("book-policy")).toContainText("手元の LLM だけ");
    const list = library.getByTestId("library-list");
    await expect(list.getByRole("button")).toHaveCount(3);
    const first = list.getByRole("button").first();
    await expect(first).toContainText("熱設計の基礎と実践");
    await expect(first).toContainText("山田 太郎、鈴木 花子");
    await expect(first).toContainText("架空技術出版");
    await expect(first).toContainText("2019");
    await expect(first).toContainText("12 章");
    await expect(list.getByText("著者の分からない本")).toBeVisible();                 // 項目が無くても崩れない
    await noHorizontalOverflow(page);
    await page.screenshot({ path: shot(`list-${width}`), fullPage: true });
  });

  test(`本: 空のときは説明と「本を入れる」が出て、端末のファイルを送れる（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 320 ? 720 : 900 });
    await establishSession(page, context);
    await presetExpert(page, false);
    const posts = await stub(page, []);
    await page.goto("/knowledge?tab=collections&cat=book");
    const library = page.getByTestId("library");
    await expect(library.getByText("本はまだありません")).toBeVisible();
    await expect(library.getByText("クラウドへは渡しません").first()).toBeVisible();
    await noHorizontalOverflow(page);
    await page.screenshot({ path: shot(`empty-${width}`), fullPage: true });
    await library.getByRole("button", { name: "本を入れる" }).first().click();
    const sheet = page.getByRole("dialog");
    await expect(sheet.getByRole("button", { name: "ファイルを選ぶ" })).toBeVisible();
    await expect(sheet.getByLabel("サーバーのパス")).toHaveCount(0);               // 既定ではサーバーのパス欄を出さない
    await noHorizontalOverflow(page);
    await page.screenshot({ path: shot(`add-${width}`), fullPage: true });
    // 実際に端末のファイルを送る（受け口は本物。取り込みの Job だけ差し替え）。複数・中身の違うものは理由つきで失敗
    const pdf = Buffer.from("%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n");
    await sheet.getByLabel("端末のファイル").setInputFiles([
      { name: "熱設計の本.pdf", mimeType: "application/pdf", buffer: pdf },
      { name: "にせもの.pdf", mimeType: "application/pdf", buffer: Buffer.from("これは PDF ではありません") },
      { name: "メモ.docx", mimeType: "application/octet-stream", buffer: Buffer.from("x") },
    ]);
    await expect(sheet.getByText("章を読んでいます")).toBeVisible();
    await expect(sheet.getByText("PDF ではないようです")).toBeVisible();          // サーバーの中身の確認の理由
    await expect(sheet.getByText("この種類は使えません")).toBeVisible();           // 送る前の拡張子の確認
    expect(posts).toHaveLength(1);
    expect(posts[0]).toMatchObject({ upload_id: expect.stringMatching(/^[0-9a-f]{32}$/) });
    expect(posts[0]).not.toHaveProperty("path");
    await noHorizontalOverflow(page);
    await page.screenshot({ path: shot(`uploaded-${width}`), fullPage: true });
  });

  test(`本: エキスパートではサーバーのパスでも入れられる（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 320 ? 720 : 900 });
    await establishSession(page, context);
    await presetExpert(page, true);
    const posts = await stub(page, []);
    await page.goto("/knowledge?tab=collections&cat=book");
    await page.getByTestId("library").getByRole("button", { name: "本を入れる" }).first().click();
    const sheet = page.getByRole("dialog");
    const submit = sheet.getByRole("button", { name: "パスの本を入れる" });
    await sheet.getByLabel("サーバーのパス").fill("/tmp/book.txt");
    await expect(submit).toBeDisabled();
    await expect(sheet.getByText("PDF か EPUB を選んでください。")).toBeVisible();
    await sheet.getByLabel("サーバーのパス").fill("/tmp/book.epub");
    await sheet.getByLabel("題名（任意）").fill("見本の本");
    await noHorizontalOverflow(page);
    await page.screenshot({ path: shot(`add-expert-${width}`), fullPage: true });
    await submit.click();
    await expect(sheet.getByText("章を読んでいます")).toBeVisible();
    expect(posts).toEqual([{ path: "/tmp/book.epub", title: "見本の本" }]);
  });
}
