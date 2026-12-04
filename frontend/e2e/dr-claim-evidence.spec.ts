/**
 * 目的: DeepResearch の主張ごとの根拠（段 4）。主張の印を押すと、根拠の抜粋と出典の番号・位置が出る。
 * 評価: PC と 320px で、印が押せ（24px 以上）、抜粋の窓が出て、横にはみ出さない。
 * 対象: feature:assistant
 */
import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";

const username = process.env.CONTROL_DECK_E2E_USER;
const password = process.env.CONTROL_DECK_E2E_PASSWORD;
const SHOT = process.env.DR_SHOT_DIR;

const research = {
  rounds: 2, search_calls: 5, sources_discovered: 3, sources_selected: 2, repositories_inspected: 0,
  verification: { citation_stage: { claims: [
    { id: "c1", text: "MXene 薄膜は厚さ 2.25 um で 45 dB の遮蔽効果を示した。", verdict: "supported", action: "reattached", cited: [2],
      evidence: { n: 2, quote: "The MXene film showed shielding effectiveness of 45 dB", at: 120, ok: true } },
    { id: "c2", text: "グラフェン膜は 30 dB の遮蔽効果を示した。", verdict: "partially_supported", action: "aligned", cited: [1],
      evidence: { n: 1, quote: "Graphene film shielding was measured at 30 dB", at: 8, ok: true } },
    { id: "c3", text: "銅箔は高い導電率を持つ。", verdict: "not_found", action: "weakened", cited: [1], evidence: null },
  ] } },
};

async function open(page: Page) {
  await page.goto("/assistant");
  await page.getByLabel("ユーザー名").fill(username!);
  await page.getByLabel("パスワード").fill(password!);
  await page.getByRole("button", { name: "ログイン", exact: true }).click();
  await expect(page.getByLabel("ユーザー名")).toBeHidden();
  await page.route(/\/api\/v1\/chat\/conversations(\?archived=true)?$/, (r) => r.fulfill({ json: r.request().url().endsWith("archived=true") ? [] : [{ id: "d1", title: "引用の確認", updated_at: new Date().toISOString().replace("Z", "") }] }));
  await page.route(/\/api\/v1\/chat\/conversations\/[^/]+\/messages$/, (r) => r.fulfill({ json: { conversation: { id: "d1", title: "引用の確認", updated_at: new Date().toISOString() }, messages: [
    { id: "u", role: "user", content: "MXene の遮蔽効果は", thinking: "", status: "completed", job_id: null, model: "", error: "", meta: {}, created_at: "2026-12-05T00:00:00Z" },
    { id: "a", role: "assistant", content: "MXene 薄膜は厚さ 2.25 um で 45 dB の遮蔽効果を示した。[2]\n\nグラフェン膜は 30 dB の遮蔽効果を示した。[1]", thinking: "", status: "completed", job_id: null, model: "", error: "",
      meta: { mode: "deep", research, sources: [{ title: "Graphene shielding", url: "https://example.org/g", snippet: "x" }, { title: "MXene film", url: "https://example.org/m", snippet: "y" }] }, created_at: "2026-12-05T00:00:01Z" }] } }));
  await page.goto("/assistant");
  const shell = page.locator("[data-assistant-shell]");
  const wide = (page.viewportSize()?.width ?? 0) >= 1024;
  let history = page.locator("[data-assistant-history-sidebar]");
  if (!wide) {
    history = page.getByRole("dialog", { name: "会話の履歴" });
    await shell.getByRole("button", { name: "会話の履歴" }).click();
  }
  await history.getByRole("button", { name: "引用の確認", exact: true }).click();
  await expect(shell.getByText("MXene 薄膜は厚さ").first()).toBeVisible();
}

for (const width of [1280, 320]) {
  test(`claim evidence mark opens the quote (${width}px)`, async ({ page }) => {
    test.skip(!username || !password, "CONTROL_DECK_E2E_USER/PASSWORD are required");
    await page.setViewportSize({ width, height: 800 });
    await open(page);
    const box = page.getByTestId("claim-evidence");
    await box.locator("summary").click();
    const marks = page.getByTestId("claim-mark");
    await expect(marks).toHaveCount(3);
    expect((await marks.first().boundingBox())!.width).toBeGreaterThanOrEqual(24);
    if (SHOT) { fs.mkdirSync(SHOT, { recursive: true }); await box.screenshot({ path: `${SHOT}/list-${width}.png` }); }
    await marks.first().click();
    await expect(page.getByTestId("claim-quote")).toContainText("45 dB");
    if (SHOT) await page.screenshot({ path: `${SHOT}/sheet-${width}.png` });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  });
}
