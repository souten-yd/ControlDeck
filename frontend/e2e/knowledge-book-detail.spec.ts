import { expect, test, type Page } from "@playwright/test";
import { presetExpert } from "./support/expert";
import { establishSession, hasSession } from "./support/session";

/** Knowledge › 資料 › 本の詳細: 著者・出版社・年の表示と「本の情報を補う」・章ごとに読む・取り込み中の段とページの表示。
 *
 *  目的: 本の詳細に著者・出版社・出版年・ISBN が出て（足りなければ「本の情報を補う」が出て Job の進みが見え）、目次から作った章の一覧が出ること。
 *    章を押すと、その章の範囲の原文と訳（並べて）・軽量な原本の見比べ（章のページの範囲だけ）が開き、「この章の全文を訳す」は章の範囲
 *    （start・end）を翻訳キューへ入れること。目次の無い本は章の欄を出さない。節・文字位置・モデルの選択はエキスパートのときだけ。
 *    取り込み中の表示（JobProgress）は、段（文字・配置・表・グラフ・索引）の今の段と「x / y ページ」を出すこと。
 *    320px と PC 幅で横にはみ出さないこと。
 *  評価: 架空の本の応答（API）を差し替えて画面を確かめる（本物の経路は backend/tests/test_book_detail_progress.py）。撮影は test-results/knowledge-book-detail-*.png。
 *  対象: feature:knowledge, file:frontend/src/features/knowledge/library/BookChapters.tsx, file:frontend/src/features/knowledge/JobProgress.tsx
 *  根拠: 2026-12-04 利用者「Knowledge の本まわりの改善を 3 つまとめて行う」。 */

const ONE_PX_WEBP = Buffer.from("UklGRiIAAABXRUJQVlA4IBYAAAAwAQCdASoBAAEADsD+JaQAA3AAAAAA", "base64");
const CHAPTERS = [
  { i: 1, title: "Part I  Introduction to Power Electronics", level: 1, first: 1, last: 20, start: 0, end: 4000, chars: 4000 },
  { i: 2, title: "1.1 Scope", level: 2, first: 3, last: 20, start: 200, end: 4000, chars: 3800 },
  { i: 3, title: "Part II  Converter Topologies and Their Control Strategies (a very long chapter title that must wrap)", level: 1, first: 21, last: 60, start: 4000, end: 9000, chars: 5000 },
  { i: 4, title: "付録 A 記号の一覧", level: 1, first: 61, last: 61, start: 9000, end: 9500, chars: 500 },
];
const BOOK = (over: Record<string, unknown> = {}) => ({
  ref: "general:7", title: "架空の電力変換の本", collection: "books", collection_kind: "book", source: "made-up.pdf", url: "", sensitivity: "confidential", basis: "source_fact",
  ai_use: "local_only", text: "本文の見本。", text_truncated: false, chunk_count: 3,
  meta: { book: { title: "Made-up Power Conversion", authors: ["Alice Example", "Bob Sample"], publisher: "Example Press Ltd.", year: 2011, isbn: "9780000000002", edition: "Second Edition",
    toc: [], _from: { authors: "llm", publisher: "rule", year: "rule" } }, ...over },
  identifiers: [], references: [], assets: [{ sha256: "b".repeat(64), role: "original", ord: 0, mime: "application/pdf", bytes: 1, url: "/x.pdf", meta: {} }],
  annotations: [], analysis_kinds: {}, related: [],
});
const CHUNKS = [
  { i: 1, src: "Power converters change the form of electrical energy. This is the made-up first chunk.", ja: "電力変換器は電気エネルギーの形を変える。これは架空の最初の塊。", model: "local-x", at: "2026-12-04T10:00:00", english: true },
  { i: 2, src: "A second made-up chunk about inductors and switching losses.", ja: null, model: "", at: "", english: true },
];

async function stub(page: Page, opts: { missing?: boolean; noToc?: boolean } = {}) {
  const posts: { url: string; body: unknown }[] = [];
  let queued = false;
  await page.route("**/api/v1/knowledge/assets/**", (route) => route.fulfill({ body: ONE_PX_WEBP, contentType: "image/webp" }));
  await page.route("**/api/v1/knowledge/translate-queue", (route) => {
    if (route.request().method() === "POST") {
      posts.push({ url: route.request().url(), body: route.request().postDataJSON() });
      queued = true;
      return route.fulfill({ status: 201, json: {} });
    }
    return route.fulfill({ json: { items: queued ? [{ id: "q1", ref: "general:7", title: "架空", start: 4000, end: 9000, state: "running", state_label: "実行中", priority: 0, seq: 1, model: "", last_model: "",
      error: "", wait_reason: "", note: "", chunks_total: 10, chunks_done: 3, chunks_todo: 7, eta_seconds: 120, created_at: "", updated_at: "" }] : [],
    status: { others_active: 0, quiet_seconds: null, settings: { yield_enabled: true, idle_seconds: 60, default_model: "" } } } });
  });
  await page.route("**/api/v1/knowledge/books/front", (route) => { posts.push({ url: route.request().url(), body: route.request().postDataJSON() }); return route.fulfill({ status: 201, json: { job_id: "front1" } }); });
  await page.route("**/api/v1/jobs/front1**", (route) => route.fulfill({ json: { status: "running", error: "", progress: { status: "本の著者・出版社・年を補っています（1/1）", completed: 0, total: 1 } } }));
  await page.route("**/api/v1/jobs/ingest1**", (route) => route.fulfill({ json: { status: "running", error: "", progress: { status: "表・図を取り出しています（塊 2/4・p.51-100）", completed: 2, total: 5, stage: "tables", stage_index: 3, stage_count: 5, page: 62, pages: 200 } } }));
  await page.route("**/api/v1/knowledge/documents/**", (route) => {
    const url = new URL(route.request().url());
    const tail = url.pathname.split("/documents/")[1].split("/").slice(1).join("/");
    if (tail === "chapters") return route.fulfill({ json: { chapters: opts.noToc ? [] : CHAPTERS, page_count: 61, format: "pdf" } });
    if (tail === "cited-by") return route.fulfill({ json: { research: [] } });
    if (tail === "copies") return route.fulfill({ json: { copies: [] } });
    if (tail === "ranges") return route.fulfill({ json: { sections: [], english: true, allowed: true, chars: 9500 } });
    if (tail === "translate-info") return route.fulfill({ json: { allowed: true, reason: null, english: true, chars: 9500, chunks: 20, translated: 4, items: [] } });
    if (tail === "translation") return route.fulfill({ json: { start: Number(url.searchParams.get("start") ?? 0), end: Number(url.searchParams.get("end") ?? 9500), n: 10, translated: 3, offset: 0, chunks: CHUNKS } });
    if (tail.endsWith("original.webp")) return route.fulfill({ body: ONE_PX_WEBP, contentType: "image/webp" });
    if (tail.endsWith("rebuilt")) return route.fulfill({ json: { page: 1, mode: "layout", css: "", html: "<p>軽量な原本の見本</p>" } });
    if (tail === "layout") return route.fulfill({ json: { layout: { engine: "light", page_count: 61, pages: Array.from({ length: 61 }, (_, k) => ({ n: k + 1, w: 595, h: 842, method: "text", tables: 0, figures: 0 })) } } });
    if (tail === "figures") return route.fulfill({ json: { figures: [] } });
    if (tail === "tables") return route.fulfill({ json: { tables: [] } });
    const doc = BOOK();
    if (opts.missing) doc.meta = { book: { title: "Made-up Power Conversion", authors: [], publisher: "", year: null, isbn: "", toc: [] } };
    return route.fulfill({ json: doc });
  });
  return posts;
}

async function noHorizontalOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
}
const shot = (name: string) => `test-results/knowledge-book-detail-${name}.png`;

for (const width of [1280, 320]) {
  test(`本の詳細: 書誌と章の一覧が出て、章を開くと範囲の原文・訳・見比べが出る（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 320 ? 720 : 900 });
    await establishSession(page, context);
    await presetExpert(page, false);
    const posts = await stub(page);
    await page.goto("/knowledge?tab=collections&doc=general%3A7");
    const doc = page.getByTestId("library-document");
    await expect(doc.getByText("Alice Example").first()).toBeVisible();
    await expect(doc.getByText("Example Press Ltd.").first()).toBeVisible();
    await expect(doc.getByText("2011").first()).toBeVisible();
    await expect(doc.getByText("9780000000002").first()).toBeVisible();
    await expect(doc.getByTestId("book-front")).toHaveCount(0);                    // 足りていれば「本の情報を補う」は出さない
    const chapters = doc.getByTestId("book-chapters");
    await expect(chapters.getByTestId("book-chapter")).toHaveCount(3);               // 既定は章（階層の浅い物）だけ。節は出さない
    await expect(chapters.getByText("1.1 Scope")).toHaveCount(0);
    await noHorizontalOverflow(page);
    await page.screenshot({ path: shot(`chapters-${width}`), fullPage: true });
    await chapters.getByTestId("book-chapter").nth(1).click();
    const body = chapters.getByTestId("book-chapter-body");
    await expect(body.getByTestId("tr-chunk")).toHaveCount(2);
    await expect(body.getByText("電力変換器は電気エネルギーの形を変える").first()).toBeVisible();
    await expect(body.getByText("訳済み 3 / 10 塊")).toBeVisible();
    await expect(body.getByText("p.21–60").first()).toBeVisible();
    await expect(body.getByText(/本文の位置/)).toHaveCount(0);                     // 文字位置はエキスパートだけ
    await expect(body.getByLabel("モデル")).toHaveCount(0);
    await noHorizontalOverflow(page);
    await page.screenshot({ path: shot(`chapter-open-${width}`), fullPage: true });
    // 見比べは章のページの範囲だけ（p.21–60）
    await body.getByText("軽量な原本と元のページの見比べ").click();
    await expect(body.getByRole("spinbutton")).toHaveValue("21");
    await expect(body.getByRole("button", { name: "前のページ" })).toBeDisabled();
    await noHorizontalOverflow(page);
    await page.screenshot({ path: shot(`chapter-compare-${width}`), fullPage: true });
    // この章の全文を訳す: 章の範囲をキューへ入れる
    await body.getByTestId("chapter-translate").click();
    await expect(body.getByTestId("chapter-translate-live")).toBeVisible();
    expect(posts.find((p) => p.url.endsWith("/translate-queue"))?.body).toMatchObject({ ref: "general:7", start: 4000, end: 9000 });
    await noHorizontalOverflow(page);
    await page.screenshot({ path: shot(`chapter-translate-${width}`), fullPage: true });
  });

  test(`本の詳細: エキスパートでは節・文字位置・モデルの選択が出る（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 320 ? 720 : 900 });
    await establishSession(page, context);
    await presetExpert(page, true);
    await stub(page);
    await page.goto("/knowledge?tab=collections&doc=general%3A7");
    const chapters = page.getByTestId("book-chapters");
    await chapters.getByLabel("節も表示する").check();
    await expect(chapters.getByText("1.1 Scope")).toBeVisible();
    await chapters.getByTestId("book-chapter").nth(2).click();
    await expect(chapters.getByText(/本文の位置 4,000–9,000/)).toBeVisible();
    await expect(chapters.getByLabel("モデル")).toBeVisible();
    await noHorizontalOverflow(page);
    await page.screenshot({ path: shot(`expert-${width}`), fullPage: true });
  });

  test(`本の詳細: 目次の無い本は章の欄を出さず、足りない書誌は「本の情報を補う」で補える（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 320 ? 720 : 900 });
    await establishSession(page, context);
    await presetExpert(page, false);
    const posts = await stub(page, { missing: true, noToc: true });
    await page.goto("/knowledge?tab=collections&doc=general%3A7");
    const doc = page.getByTestId("library-document");
    await expect(doc.getByTestId("book-chapters")).toHaveCount(0);
    await doc.getByTestId("book-front").click();
    await expect(doc.getByText("本の著者・出版社・年を補っています")).toBeVisible();
    expect(posts.find((p) => p.url.endsWith("/books/front"))?.body).toMatchObject({ refs: ["general:7"], force: false });
    await noHorizontalOverflow(page);
    await page.screenshot({ path: shot(`front-${width}`), fullPage: true });
  });

  test(`取り込み中の表示: 今の段とページの進み具合が出る（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 320 ? 720 : 900 });
    await establishSession(page, context);
    await presetExpert(page, true);
    await stub(page);
    await page.route("**/api/v1/knowledge/books/pdf-jobs", (route) => route.fulfill({ status: 201, json: { job_id: "ingest1" } }));
    await page.goto("/knowledge?tab=collections&cat=book");
    await page.route(/\/api\/v1\/knowledge\/documents(\?.*)?$/, (route) => route.fulfill({ json: {
      items: [], total: 0, page: 1, per_page: 50, pages: 1, category: "book", sort: "newest", match: "strict", q: "",
      counts: { patent: 0, standard: 0, paper: 0, book: 0, general: 0, research: 0 }, facets: { sections: {}, assignees: [], years: [], publishers: [], statuses: [] }, sections: {}, top: [] } }));
    await page.reload();
    await page.getByTestId("library").getByRole("button", { name: "本を入れる" }).first().click();
    const sheet = page.getByRole("dialog");
    await sheet.getByLabel("サーバーのパス").fill("/tmp/made-up.pdf");
    await sheet.getByRole("button", { name: "パスの本を入れる" }).click();
    const stage = sheet.getByTestId("job-stage");
    await expect(stage).toHaveAttribute("data-stage", "tables");
    await expect(stage).toContainText("62 / 200 ページ");
    for (const label of ["文字", "配置", "表", "グラフ", "索引"]) await expect(stage.getByText(label, { exact: true })).toBeVisible();
    await expect(stage.locator('[aria-current="step"]')).toHaveText("表");
    await expect(sheet.getByText(/· 31%/)).toBeVisible();
    await noHorizontalOverflow(page);
    await page.screenshot({ path: shot(`ingest-progress-${width}`), fullPage: true });
  });
}
