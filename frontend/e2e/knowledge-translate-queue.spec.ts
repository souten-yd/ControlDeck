/** 全文の翻訳キュー（資料の詳細の「全文を訳す」・Knowledge の「翻訳」タブ・読むときの原文／訳／並べて）。API は page.route でモック（LLM を呼ばない）。
 *  目的: ①詳細に「全文を訳す」が出て押すとキューへ入る（要求が出る） ②購入した規格など AI に入力できない資料ではボタンを出さない
 *       ③キューの一覧に 待ち・実行中・一時待避（理由）・一時停止・完了・失敗 が出て、一時停止・再開・停止・再翻訳・並べ替えの要求が出る
 *       ④エキスパートの切と入で出る物が違う（切: 操作だけ／入: モデル・優先度・待避の設定） ⑤訳を読むとき 原文・訳・並べて を切り替えられる
 *       ⑥320px と 1280px で横にはみ出さない。
 *  根拠: 2026-12-04 利用者「図書や規格の英語文は原文を残しておくが、訳文の生成もしてほしい。サーバー側のキュー・中断・再開・停止・再翻訳・一時待避」。
 *  撮影: test-results/knowledge-translate-queue-*.png（KNOWLEDGE_SHOTS_DIR があればそこにも写す）。 */
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { establishSession, hasSession } from "./support/session";

const SHOTS = process.env.KNOWLEDGE_SHOTS_DIR;
async function shot(page: Page, name: string) {
  await page.screenshot({ path: `test-results/${name}.png`, fullPage: true });
  if (SHOTS) { mkdirSync(SHOTS, { recursive: true }); await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); }
}
const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth <= 0);

const PARA = "The inverter comprises a switching element and a controller configured to reduce switching loss.";
const TEXT = `${PARA}\n\n${PARA} Second paragraph of the book.`;
const item = (id: string, title: string, state: string, label: string, done: number, extra: Record<string, unknown> = {}) => ({
  id, ref: `general:${id.length}`, title, start: 0, end: 90000, state, state_label: label, priority: 0, seq: 1, model: "", last_model: "local-gguf", error: "", wait_reason: "", note: "",
  chunks_total: 60, chunks_done: done, chunks_todo: 60 - done, eta_seconds: (60 - done) * 25, created_at: "2026-12-04T10:00:00+0900", updated_at: "2026-12-04T11:00:00+0900", ...extra,
});
const ITEMS = [
  item("a1", "Power Electronics Handbook（本）", "running", "実行中", 21),
  item("b22", "Switching Loss in Wide-Bandgap Devices", "yielded", "一時待避", 30, { wait_reason: "対話（チャット・アシスタント・調査など）が LLM を使っているため待避中です" }),
  item("c333", "Gate Driver Design", "queued", "待ち", 0),
  item("d4444", "Thermal Management Notes", "paused", "一時停止", 12),
  item("e55555", "Inverter Control Primer", "done", "完了", 60, { eta_seconds: null }),
  item("f666666", "EMC Basics", "failed", "失敗", 3, { error: "手元のモデルが使えません。Models でローカルのモデルを選んでから再開してください" }),
];
const STATUS = { others_active: 1, quiet_seconds: 0, settings: { yield_enabled: true, idle_seconds: 60, default_model: "" } };

async function stub(page: Page, opts: { allowed: boolean }) {
  const calls: { method: string; path: string; body: unknown }[] = [];
  await page.route("**/api/v1/knowledge/translate-queue**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.replace("/api/v1/knowledge", "");
    if (req.method() !== "GET") calls.push({ method: req.method(), path, body: req.postDataJSON() });
    if (path === "/translate-queue" && req.method() === "GET") return route.fulfill({ json: { items: ITEMS, status: STATUS } });
    if (path === "/translate-queue/models") return route.fulfill({ json: { models: [{ alias: "local-gguf", runtime: "llama.cpp" }, { alias: "big-moe", runtime: "strata" }] } });
    return route.fulfill({ status: 201, json: ITEMS[2] });
  });
  await page.route("**/api/v1/knowledge/documents/**", async (route) => {
    const url = new URL(route.request().url());
    const tail = url.pathname.split("/documents/")[1].split("/").slice(1).join("/");
    if (tail === "copies") return route.fulfill({ json: { copies: [] } });
    if (tail === "layout") return route.fulfill({ json: { layout: null } });
    if (tail === "figures") return route.fulfill({ json: { figures: [] } });
    if (tail === "tables") return route.fulfill({ json: { tables: [] } });
    if (tail === "cited-by") return route.fulfill({ json: { research: [] } });
    if (tail === "graphs") return route.fulfill({ json: { graphs: [] } });
    if (tail === "essences") return route.fulfill({ json: { essences: [], kinds: {} } });
    if (tail === "links") return route.fulfill({ json: { links: [] } });
    if (tail.startsWith("map")) return route.fulfill({ json: { nodes: [], edges: [], root: "general:1" } });
    if (tail === "ranges") return route.fulfill({ json: { sections: [], english: true, allowed: opts.allowed, chars: TEXT.length } });
    if (tail === "translate-info") return route.fulfill({ json: opts.allowed
      ? { allowed: true, reason: null, english: true, chars: TEXT.length, chunks: 60, translated: 21, items: [] }
      : { allowed: false, reason: "この資料（購入した規格など）は利用条件により AI に入力できないため、翻訳のキューには入れられません。", english: true, chars: TEXT.length, items: [] } });
    if (tail.startsWith("translation")) return route.fulfill({ json: { start: 0, end: 200, n: 2, translated: 1, offset: 0, chunks: [
      { i: 1, src: PARA, ja: "インバータは、スイッチング素子と、スイッチング損失を減らす制御部を備える。", model: "local-gguf", at: "2026-12-04T11:00:00+0900", english: true, prev: { ja: "前の訳です。", model: "old-model", at: "2026-12-03T10:00:00+0900" } },
      { i: 2, src: "Second paragraph of the book.", ja: null, model: "", at: "", english: true }] } });
    return route.fulfill({ json: {
      ref: "general:1", title: "Power Electronics Handbook", collection: "books", collection_kind: "general", source: "x.pdf", url: "", sensitivity: "confidential", basis: "source_fact",
      ai_use: opts.allowed ? "local_only" : "prohibited", text: TEXT, text_truncated: false, chunk_count: 2,
      meta: { policy: { protected: true, sensitivity: "confidential", ai_use: opts.allowed ? "local_only" : "prohibited", local_llm: opts.allowed, cloud_llm: "no", kind: "book", shard: "general" }, title: "Power Electronics Handbook" },
      identifiers: [], references: [], assets: [], annotations: [], analysis_kinds: {}, related: [] } });
  });
  return calls;
}

async function setExpert(page: Page, on: boolean) {
  await page.addInitScript((v) => { try { localStorage.setItem("control-deck:commander-expert", v ? "1" : "0"); } catch { /* */ } }, on);
}

for (const [width, height] of [[320, 700], [1280, 900]] as const) {
  test(`資料の詳細: 全文を訳すでキューに入り、訳を原文・訳・並べてで読める（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height });
    await establishSession(page, context);
    const calls = await stub(page, { allowed: true });
    await page.goto("/knowledge?tab=collections&doc=general%3A1");
    // 2026-12-04: 訳す・要約するは「AI の道具」の中（押した物だけ開く）
    await page.getByTestId("doc-tab-tools").click();
    await page.getByTestId("doc-tool-translate").click();
    const panel = page.getByTestId("full-translate");
    await expect(panel).toBeVisible();
    await expect(panel).toContainText("21 / 60");
    await expect(panel.getByTestId("full-translate-go")).toHaveText("続きを訳す");
    await panel.getByTestId("full-translate-go").click();
    await expect.poll(() => calls.some((c) => c.method === "POST" && c.path === "/translate-queue")).toBe(true);
    await panel.getByTestId("full-translate-read").click();
    const reader = page.getByTestId("tr-reader");
    await expect(reader.getByTestId("tr-chunk").first()).toContainText("インバータは、スイッチング素子と");   // 並べて（既定）
    await expect(reader.getByTestId("tr-chunk").first()).toContainText("The inverter comprises");
    await reader.getByTestId("tr-mode-ja").click();
    await expect(reader.getByTestId("tr-chunk").first()).not.toContainText("The inverter comprises");
    await expect(reader.getByTestId("tr-chunk").first()).toContainText("前の訳（old-model）");
    await reader.getByTestId("tr-mode-src").click();
    await expect(reader.getByTestId("tr-chunk").first()).not.toContainText("インバータは");
    await reader.getByTestId("tr-mode-both").click();
    expect(await noOverflow(page)).toBe(true);
    await shot(page, `knowledge-translate-queue-doc-${width}`);
  });

  test(`資料の詳細: AI に入力できない資料（購入した規格など）には全文を訳すを出さない（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height });
    await establishSession(page, context);
    await stub(page, { allowed: false });
    await page.goto("/knowledge?tab=collections&doc=general%3A1");
    // 2026-12-04: AI に入力できない資料では、訳す道具を行ごと出さない（理由は道具の上の 1 行と扱いの印）
    await page.getByTestId("doc-tab-tools").click();
    await expect(page.getByTestId("doc-tools")).toBeVisible();
    if (await page.getByTestId("doc-tool-translate").count()) {
      await page.getByTestId("doc-tool-translate").click();
      await expect(page.getByTestId("doc-translate-denied")).toBeVisible();
    }
    await expect(page.getByTestId("full-translate")).toHaveCount(0);
    expect(await noOverflow(page)).toBe(true);
    await shot(page, `knowledge-translate-queue-denied-${width}`);
  });

  for (const expert of [false, true]) {
    test(`翻訳のキュー: 状態・操作・${expert ? "エキスパート入" : "エキスパート切"}（${width}px）`, async ({ page, context }) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      await page.setViewportSize({ width, height });
      await setExpert(page, expert);
      await establishSession(page, context);
      const calls = await stub(page, { allowed: true });
      await page.goto("/knowledge?tab=translate");
      const rows = page.getByTestId("tq-item");
      await expect(rows).toHaveCount(6);
      await expect(page.getByTestId("tq-reason")).toContainText("対話");
      await expect(rows.nth(0)).toContainText("21 / 60");
      for (const s of ["running", "yielded", "queued", "paused", "done", "failed"]) await expect(page.locator(`[data-testid=tq-state][data-state=${s}]`)).toHaveCount(1);
      // 操作の要求
      await rows.nth(0).getByRole("button", { name: "一時停止", exact: true }).click();
      await rows.nth(3).getByRole("button", { name: "再開" }).click();
      await rows.nth(2).getByRole("button", { name: "先頭へ" }).click();
      await rows.nth(1).getByRole("button", { name: "停止", exact: true }).click();
      await expect.poll(() => calls.map((c) => c.path)).toEqual(expect.arrayContaining(["/translate-queue/a1/pause", "/translate-queue/d4444/resume", "/translate-queue/c333/move", "/translate-queue/b22/stop"]));
      await rows.nth(4).getByRole("button", { name: "再翻訳" }).click();
      await expect(page.getByTestId("tq-redo")).toBeVisible();
      if (expert) {
        await expect(page.getByTestId("tq-settings")).toBeVisible();
        await expect(rows.nth(0).getByTestId("tq-expert")).toBeVisible();
        await page.getByLabel("塊の番号（空欄は全部）").fill("3, 4");
        await page.getByTestId("tq-redo").getByLabel("モデル").selectOption("big-moe");
        await page.getByTestId("tq-redo-go").click();
        await expect.poll(() => calls.find((c) => c.path.endsWith("/retranslate"))?.body).toEqual({ chunks: [3, 4], model: "big-moe" });
      } else {
        await expect(page.getByTestId("tq-settings")).toHaveCount(0);
        await expect(page.getByTestId("tq-expert")).toHaveCount(0);
        await page.getByTestId("tq-redo-go").click();
        await expect.poll(() => calls.find((c) => c.path.endsWith("/retranslate"))?.body).toEqual({ chunks: null, model: null });
      }
      expect(await noOverflow(page)).toBe(true);
      await shot(page, `knowledge-translate-queue-list-${width}${expert ? "-expert" : ""}`);
    });
  }
}
