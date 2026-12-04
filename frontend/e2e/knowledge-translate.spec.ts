/** 資料の詳細の「訳す」「要約する」（手元の LLM だけ。扱いは判定シート meta.policy を読むだけ）。API は page.route でモック（外へ通信しない）。
 *  目的: ①英語の本文に 範囲の選択（全体・章・ページ・選んだ範囲）と「訳す」「要約する」が出る ②「訳す」で塊ごとに順に日本語が出て（ストリーム）、
 *       出どころ（モデル・日時）が小さく出る ③「要約する」で日本語の要約と出どころ・作り直し ④判定シートが手元の LLM を許さない資料では、
 *       訳・要約を使えず理由を出す（要求も出ない） ⑤守る資料（local_only・cloud_llm=no）も手元の LLM なら使え、要求はクラウドへ出ない道（同じ API）だけ。
 *  根拠: 2026-12-02 利用者「英語文の翻訳とか要約とかはできないか」。扱いは判定シート（meta.policy の local_llm / cloud_llm）どおり。
 *  撮影: test-results/knowledge-translate-{390,320,1280}[-dark].png（KNOWLEDGE_SHOTS_DIR があればそこにも写す）。 */
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { establishSession, hasSession } from "./support/session";
import { stubDocumentSidecars } from "./support/knowledgeDocs";

const SHOTS = process.env.KNOWLEDGE_SHOTS_DIR;
async function shot(page: Page, name: string) {
  await page.screenshot({ path: `test-results/${name}.png`, fullPage: true });
  if (SHOTS) { mkdirSync(SHOTS, { recursive: true }); await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); }
}
const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth <= 0);

const PARA = "The inverter comprises a switching element and a controller configured to reduce switching loss.";
const TEXT = `Abstract\n${PARA}\n\nClaims\n1. An inverter comprising a switching element. ${PARA}\n\nBackground\n${PARA} ${PARA}`;

function detail(ref: string, policy: Record<string, unknown>, aiUse: string) {
  return {
    ref, title: "US 9,999,999 Inverter with reduced loss", collection: "見本", collection_kind: "patent", source: "x.pdf", url: "", sensitivity: "confidential", basis: "source_fact",
    ai_use: aiUse, text: TEXT, text_truncated: false, chunk_count: 2, meta: { policy, category: "patent", pub_number: "US9999999", title: "Inverter with reduced loss" },
    identifiers: [], references: [], assets: [], annotations: [], analysis_kinds: {}, related: [],
  };
}

async function stub(page: Page, opts: { local_llm: boolean; aiUse: string }) {
  const calls: { path: string; body: unknown }[] = [];
  const ref = "patents:1";
  const policy = { protected: true, sensitivity: "confidential", ai_use: opts.aiUse, local_llm: opts.local_llm, cloud_llm: "no", kind: "patent", shard: "patents" };
  await page.route("**/api/v1/knowledge/documents/**", async (route) => {
    const url = new URL(route.request().url());
    const tail = url.pathname.split("/documents/")[1].split("/").slice(1).join("/");
    if (tail === "copies") return route.fulfill({ json: { copies: [] } });
    if (tail === "ranges") return route.fulfill({ json: { sections: [{ label: "Abstract", start: 0, end: 105, kind: "section" }, { label: "Claims", start: 105, end: 230, kind: "section" }], english: true, allowed: opts.local_llm, chars: TEXT.length } });
    if (tail === "translate") {
      calls.push({ path: tail, body: route.request().postDataJSON() });
      const rows = [{ i: 1, n: 2, src: PARA, ja: "インバータは、スイッチング素子と、スイッチング損失を減らす制御部を備える。", cached: false, model: "local-gguf", at: "2026-12-02T21:00:00+0900" },
        { i: 2, n: 2, src: "1. An inverter comprising a switching element.", ja: "1. スイッチング素子を備えるインバータ。", cached: false, model: "local-gguf", at: "2026-12-02T21:00:03+0900" }, { done: true, chunks: 2 }];
      return route.fulfill({ body: rows.map((r) => JSON.stringify(r)).join("\n") + "\n", contentType: "application/x-ndjson" });
    }
    if (tail === "summarize") {
      calls.push({ path: tail, body: route.request().postDataJSON() });
      return route.fulfill({ json: { text: "インバータの損失を減らす公報（要約）。", sha: "x", model: "local-gguf", at: "2026-12-02T21:01:00+0900", cached: false, start: 0, end: 105 } });
    }
    return route.fulfill({ json: detail(ref, policy, opts.aiUse) });
  });
  await stubDocumentSidecars(page);
  return calls;
}

for (const [width, height] of [[390, 844], [320, 700], [1280, 900]] as const) {
  for (const scheme of ["light", "dark"] as const) {
    test(`資料の詳細: 守る資料も手元の LLM で訳せ・要約できる（${width}px・${scheme}）`, async ({ page, context }) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      await page.setViewportSize({ width, height });
      await page.emulateMedia({ colorScheme: scheme });
      await establishSession(page, context);
      const calls = await stub(page, { local_llm: true, aiUse: "local_only" });
      await page.goto("/knowledge?tab=collections&doc=patents%3A1");
      // 2026-12-04: 訳す・要約するは「AI の道具」の中（押した物だけ開く）
      await page.getByTestId("doc-tab-tools").click();
      await page.getByTestId("doc-tool-translate").click();
      const panel = page.getByTestId("doc-translate");
      await expect(panel).toBeVisible();
      await expect(panel).toContainText("クラウドへは出ません");
      await expect(panel.getByLabel("範囲")).toContainText("章 Claims");
      await panel.getByLabel("範囲").selectOption({ label: "章 Claims" });
      await panel.getByTestId("doc-tr-translate").click();
      const result = panel.getByTestId("doc-tr-result");
      await expect(result).toContainText("スイッチング素子を備えるインバータ。");
      await expect(result).toContainText("インバータは、スイッチング素子と");
      await expect(panel.getByTestId("doc-tr-origin")).toContainText("local-gguf");
      expect(calls[0].body).toMatchObject({ start: 105, end: 230 });
      await panel.getByTestId("doc-tr-summarize").click();
      await expect(panel.getByTestId("doc-sum-result")).toContainText("インバータの損失を減らす公報（要約）。");
      await expect(panel.getByTestId("doc-sum-result")).toContainText("local-gguf");
      expect(await noOverflow(page)).toBe(true);
      await shot(page, `knowledge-translate-${width}${scheme === "dark" ? "-dark" : ""}`);
    });
  }
}

test("資料の詳細: 判定シートが手元の LLM を許さない資料では訳・要約を使えない（390px）", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.setViewportSize({ width: 390, height: 844 });
  await establishSession(page, context);
  const calls = await stub(page, { local_llm: false, aiUse: "prohibited" });
  await page.goto("/knowledge?tab=collections&doc=patents%3A1");
  // 2026-12-04: AI に入力できない資料では、扱いの印に出し、AI を使う道具（訳す・抜き出す・分析）は行ごと出さない
  await expect(page.getByTestId("doc-handling")).toContainText("AI には使わない資料");
  await page.getByTestId("doc-tab-tools").click();
  await expect(page.getByTestId("doc-tools-note")).toContainText("利用条件により AI に入力できません");
  await expect(page.getByTestId("doc-tool-translate")).toHaveCount(0);
  await expect(page.getByTestId("doc-tool-essence")).toHaveCount(0);
  await expect(page.getByTestId("doc-tool-links")).toBeVisible();
  expect(calls).toHaveLength(0);
});
