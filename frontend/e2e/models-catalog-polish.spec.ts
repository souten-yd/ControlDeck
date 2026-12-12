/** 目的: Models の目録の磨き（2026-12-12）を確かめる。
 *   (1) おすすめを先頭に目立たせ、並びは おすすめ → 載る → 遅い → 載らない／不明 (2) 量子化は普段 3 つ＋「すべての量子化」・エキスパートは全部で出典と確認日も
 *   (3) 取れない行は理由を出して押せない (4) ランタイムの注記 (5) 不明の印・検索（タグ・作り手・無検閲）・390px で量子化の名前が印と重ならない・GiB 表記
 *   (6) 同じ名前のカードは副題で見分ける。
 *  根拠: 2026-12-12 の点検（models-catalog-audit.md C1〜C6・10 番）。AGENTS.md「普段使うものだけ見せ、詳細はエキスパートで開く」。
 *  データ: fixtures/model-catalog-20261212.json（backend の api_payload。Maya は probe の行を差し込んだもの）。
 */
import { readFileSync } from "node:fs";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

const load = () => JSON.parse(readFileSync(new URL("./fixtures/model-catalog-20261212.json", import.meta.url), "utf8"));
type Variant = { id: string; acquire: string; size_gib: number | null; fit: string; supported: boolean; reason: string };
type Model = { id: string; name: string; kind: string; variants: Variant[] };

async function openSheet(page: Page, context: BrowserContext, catalog: ReturnType<typeof load>, expert: boolean) {
  test.skip(!hasSession(), "E2E 資格情報がありません");
  await establishSession(page, context);
  await page.addInitScript((on) => { try { localStorage.setItem("control-deck:commander-expert", on ? "1" : "0"); } catch { /* 無視 */ } }, expert);
  const installed = { runtime: { installed: true, version: "fixture", warning: "" }, instances: [] };
  const ids = ["llama.cpp", "strata", "radiance", "sly-radiance", "maya-s"];
  await page.route("**/api/v1/models/runtime-environment", (r) => r.fulfill({ json: {
    platform: "linux", gpu: "e2e",
    runtimes: ids.map((id) => ({ id, runtime: id, label: id, installed: true, available: true })),
    policy: { selected_runtime: "llama.cpp", selected_backend: "", coexistence: "exclusive",
      idle_unload_enabled: false, idle_unload_minutes: 30, max_loaded_models: 1, assistant_name: "Assistant" },
  } }));
  await page.route("**/api/v1/models/providers/*/models", (r) => r.fulfill({ json: [] }));
  await page.route("**/api/v1/models/llama/status", (r) => r.fulfill({ json: { installed: true, instances: [] } }));
  for (const rt of ["strata", "radiance", "sly-radiance"]) await page.route(`**/api/v1/models/${rt}/instances`, (r) => r.fulfill({ json: installed }));
  await page.route("**/api/v1/features/maya-s/model", (r) => r.fulfill({ json: { installed: true } }));
  await page.route("**/api/v1/features/maya-s/catalog*", (r) => r.fulfill({ json: { folder: "", memory: { ram_gb: 92, vram_gb: 32 }, quants: [] } }));
  await page.route("**/api/v1/models/instances", (r) => r.fulfill({ json: { instances: [] } }));
  await page.route("**/api/v1/models/catalog", (r) => r.fulfill({ json: catalog }));
  await page.route("**/api/v1/jobs*", (r) => r.fulfill({ json: [] }));
  await page.route("**/api/v1/models/catalog/*/details*", (r) => {
    const url = new URL(r.request().url());
    const runtime = url.pathname.split("/").at(-2) ?? "";
    const model = (catalog.runtimes.find((b: { id: string }) => b.id === runtime).models as Model[]).find((m) => m.id === url.searchParams.get("model"));
    return r.fulfill({ json: { model_id: model?.id, hardware: catalog.hardware, libraries: [],
      variants: (model?.variants ?? []).map((v) => ({ id: v.id, size_gib: v.size_gib, fit: v.fit, supported: v.supported, reason: v.reason, state: "available", local_path: "" })) } });
  });
  await page.route("**/api/v1/models/settings/capabilities", (r) => r.fulfill({ json: { runtimes: Object.fromEntries(
    ["llama", "strata", "radiance", "sly-radiance", "maya"].map((id) => [id, { sections: [], always_on: [], endpoints: {} }])) } }));
  await page.goto("/models");
  await page.getByRole("button", { name: "モデル登録", exact: true }).click();
  const sheet = page.getByRole("dialog", { name: "モデル登録" });
  await expect(sheet).toBeVisible();
  return sheet;
}

const list = (sheet: ReturnType<Page["getByRole"]>, rt: string) => sheet.locator(`[data-runtime-catalog="${rt}"]`);
const noOverflow = async (page: Page) =>
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
const shot = (page: Page, name: string) => page.screenshot({ path: `test-results/${name}.png` });

for (const width of [320, 390, 1280]) {
  test(`普段: おすすめが先頭・量子化は 3 つ＋すべて・出典は出ない（${width}px）`, async ({ page, context }) => {
    await page.setViewportSize({ width, height: 900 });
    const sheet = await openSheet(page, context, load(), false);
    await sheet.getByRole("button", { name: "Strata", exact: true }).click();
    const cards = list(sheet, "strata").locator("[data-catalog-model]");
    await expect(cards.first()).toBeVisible();
    // おすすめは先頭の 1 枚だけ・目立つ帯が付く
    await expect(list(sheet, "strata").locator("[data-catalog-pick]")).toHaveCount(1);
    await expect(cards.first()).toHaveAttribute("data-catalog-pick", "true");
    await expect(cards.first()).toContainText("この PC のおすすめ");
    // 並び: おすすめ → 載る → 遅い → 載らない／不明（カードの印の順位が戻らない）
    const rank: Record<string, number> = { 載る: 0, ぎりぎり: 1, 遅い: 2, 載らない: 3, 不明: 4 };
    const pills = await cards.evaluateAll((els) => els.map((el) => (el.querySelector(":scope > button")?.textContent ?? "").match(/(載る|ぎりぎり|遅い|載らない|不明)$/)?.[1] ?? ""));
    const ranks = pills.map((p) => rank[p] ?? 5);
    for (let i = 1; i < ranks.length; i++) expect(ranks[i], `並びが戻っている: ${pills.join(",")}`).toBeGreaterThanOrEqual(ranks[i - 1]);
    // 量子化: 4 つ以上あるカードは 3 つだけ見せ、「すべての量子化」で開く
    const many = cards.filter({ has: page.locator('text=/\\d+ 種類/') }).filter({ hasText: /Unsloth/ }).first();
    await many.locator("> button").click();
    await expect(many.getByRole("radio")).toHaveCount(3);
    const all = many.getByTestId("catalog-show-all");
    await expect(all).toHaveText(/^すべての量子化（\d+）$/);
    const total = Number((await all.textContent())!.match(/\d+/)![0]);
    expect(total).toBeGreaterThan(3);
    // 普段は repo・id・メモリ・出典・確認日を出さない
    await expect(many.locator("[data-catalog-expert]")).toHaveCount(0);
    await expect(many).not.toContainText("メモリ ");
    await shot(page, `models-catalog-normal-${width}`);
    await all.click();
    await expect(many.getByRole("radio")).toHaveCount(total);
    await noOverflow(page);
    await shot(page, `models-catalog-normal-all-${width}`);
  });

  test(`エキスパート: 全部の量子化と repo・出典・確認日・メモリ（${width}px）`, async ({ page, context }) => {
    await page.setViewportSize({ width, height: 900 });
    const sheet = await openSheet(page, context, load(), true);
    await sheet.getByRole("button", { name: "Strata", exact: true }).click();
    const first = list(sheet, "strata").locator("[data-catalog-model]").first();
    await first.locator("> button").click();
    await expect(first.getByRole("radio").first()).toContainText("メモリ ");      // メモリの列はエキスパートだけ
    await sheet.getByRole("button", { name: "Radiance", exact: true }).click();
    await sheet.getByRole("switch", { name: "Sly-Radiance で登録" }).click();      // 元の Radiance の目録
    const many = list(sheet, "radiance").locator("[data-catalog-model]").filter({ has: page.locator("> button .font-semibold", { hasText: /^Qwen3\.8-27B$/ }) });
    await many.locator("> button").click();
    expect(await many.getByRole("radio").count()).toBeGreaterThan(3);
    await expect(many.getByTestId("catalog-show-all")).toHaveCount(0);
    await expect(many.locator("[data-catalog-expert]")).toBeVisible();
    await expect(many.locator("[data-catalog-source]")).toHaveAttribute("href", /^https:\/\/huggingface\.co\//);
    await expect(many.locator("[data-catalog-checked]")).toContainText(/確認日 \d{4}-\d{2}-\d{2}/);
    await noOverflow(page);
    await shot(page, `models-catalog-expert-${width}`);
  });
}

test("Maya: 取れない行は理由を出し・押せない／Qwen4 の行が出る（390px）", async ({ page, context }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const sheet = await openSheet(page, context, load(), true);
  await sheet.getByRole("button", { name: "Maya", exact: true }).click();
  const q4 = list(sheet, "maya").locator("[data-catalog-model]").filter({ hasText: "Qwen4-35B-A3B" });
  await expect(q4).toHaveCount(1);
  const multi = list(sheet, "maya").locator("[data-catalog-model]").filter({ hasText: "Qwen3.8-Flash-Next" });
  await expect(multi.locator("> button")).toContainText("取得できません");      // 取れる行が無いカードは閉じたままでも分かる
  await multi.locator("> button").click();
  const row = multi.getByRole("radio").filter({ hasText: "UD-IQ2_XS" });
  await row.click();
  await expect(row).toContainText("複数の repo");
  await expect(multi.getByTestId("catalog-primary")).toBeDisabled();
  await expect(multi.getByTestId("catalog-primary")).toHaveText("取得できません");
  await shot(page, "models-catalog-maya-unsupported-390");
});

test("Sly-Radiance の注記・不明の印・検索（タグ・作り手・無検閲）（390px）", async ({ page, context }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const sheet = await openSheet(page, context, load(), false);
  await sheet.getByRole("button", { name: "Radiance", exact: true }).click();      // 既定は Sly-Radiance の目録
  const sly = list(sheet, "sly-radiance");
  await expect(sly.locator("[data-catalog-notice]")).toContainText("上流の開発は終了");
  await expect(sly.locator("[data-catalog-notice]")).toHaveAttribute("role", "note");
  // 大きさ・載るかが分からないカードに「不明」
  await expect(sly.locator("[data-catalog-model] > button").filter({ hasText: /不明$/ }).first()).toBeVisible();
  await shot(page, "models-catalog-sly-notice-390");
  // 検索: タグ（先読み）・作り手（slybase）・無検閲
  const search = sly.getByRole("searchbox");
  const count = async () => sly.locator("[data-catalog-model]").count();
  const base = await count();
  await search.fill("先読み");
  expect(await count()).toBeGreaterThan(0);
  expect(await count()).toBeLessThan(base + 1);
  await search.fill("slybase");
  expect(await count()).toBeGreaterThan(0);
  await search.fill("無検閲");
  expect(await count()).toBeGreaterThan(0);
  await search.fill("該当なしの語zzz");
  expect(await count()).toBe(0);
});

for (const width of [390, 320]) {
  test(`Radiance: 長い量子化名が「載る/遅い」の印と重ならない・単位は GiB（${width}px）`, async ({ page, context }) => {
    await page.setViewportSize({ width, height: 900 });
    const sheet = await openSheet(page, context, load(), true);
    await sheet.getByRole("button", { name: "Radiance", exact: true }).click();
    await sheet.getByRole("switch", { name: "Sly-Radiance で登録" }).click();
    const q4 = list(sheet, "radiance").locator("[data-catalog-model]").filter({ hasText: "Qwen4-35B-A3B" }).first();
    await q4.locator("> button").click();
    const rows = q4.getByRole("radio");
    const n = await rows.count();
    for (let i = 0; i < n; i++) {
      const box = await rows.nth(i).evaluate((el) => {
        const row = el.getBoundingClientRect();
        const pill = [...el.querySelectorAll("span")].find((s) => /^(載る|遅い|ぎりぎり|載らない|不明)$/.test(s.textContent ?? ""));
        const name = el.querySelector("span.min-w-0 span.min-w-0") ?? el.querySelector("span.break-words");
        const a = pill?.getBoundingClientRect(); const b = name?.getBoundingClientRect();
        return { overlap: a && b ? !(a.left >= b.right - 0.5 || b.left >= a.right - 0.5 || a.top >= b.bottom || b.top >= a.bottom) : false,
          inside: a ? a.right <= row.right + 0.5 : true };
      });
      expect(box.overlap, `印と名前が重なっている（行 ${i}・${width}px）`).toBe(false);
      expect(box.inside).toBe(true);
    }
    await noOverflow(page);
    await shot(page, `models-catalog-radiance-long-name-${width}`);
    // 載らない行を選ぶと、PC のメモリは GiB で出る
    const noFit = q4.locator("[data-catalog-variant]").filter({ hasText: /載らない$/ }).first();
    if (await noFit.count()) {
      await noFit.click();
      await expect(q4).toContainText(/RAM \d+ GiB＋VRAM \d+ GiB/);
    }
  });
}

test("同じ名前のカードは作り手・形式・エンジンの副題で見分ける（390px）", async ({ page, context }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const catalog = load();
  const strata = catalog.runtimes.find((b: { id: string }) => b.id === "strata");
  for (const model of strata.models as Array<{ name: string }>) if (/^Qwen3\.8-Flash-Next/.test(model.name)) model.name = "Qwen3.8-Flash-Next";
  const sheet = await openSheet(page, context, catalog, false);
  await sheet.getByRole("button", { name: "Strata", exact: true }).click();
  const cards = list(sheet, "strata").locator("[data-catalog-model]").filter({ has: page.locator("> button .font-semibold", { hasText: /^Qwen3\.8-Flash-Next$/ }) });
  const n = await cards.count();
  expect(n).toBeGreaterThan(2);
  const subs = await cards.locator("[data-catalog-subtitle]").allTextContents();
  expect(subs.length).toBe(n);
  expect(new Set(subs).size, `副題が重なっている: ${subs.join(" | ")}`).toBe(n);
  await shot(page, "models-catalog-same-name-390");
});
