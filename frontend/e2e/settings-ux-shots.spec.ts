import { mkdirSync } from "node:fs";
import { test } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";
import { presetExpert } from "./support/expert";

/** 設定の全カテゴリの写しを撮る（作り直しの前後を見比べるための道具）。
 *
 *  目的: Settings の左の一覧に出る全カテゴリと、AI の設定が置いてあるほかの画面（Models）を、
 *        1280・390・320px、エキスパート切／入で撮る。合否は見ない（開けて撮れることだけ）。
 *  評価: 写しが SETTINGS_SHOT_DIR に残ること。指定が無いときは何もしない（ふだんの関門では走らない）。
 *  対象: route:/settings, file:frontend/src/pages/Settings.tsx
 *  根拠: 2026-12-04 利用者「Settings の中身や AI 項目の名前や設定も改めて刷新して」。前後の写しで確かめる。
 *  検証用インスタンス（架空のデータ）でだけ使う。本番では撮らない。 */
const dir = process.env.SETTINGS_SHOT_DIR ?? "";

for (const width of [1280, 390, 320]) {
  test(`設定の全カテゴリの写し（${width}px）`, async ({ page, context }) => {
    test.skip(!dir, "SETTINGS_SHOT_DIR の指定がありません");
    test.skip(!hasSession(), "ログイン情報がありません");
    test.setTimeout(300_000);
    mkdirSync(dir, { recursive: true });
    await page.setViewportSize({ width, height: width >= 1000 ? 900 : 800 });
    await presetExpert(page, false);
    await establishSession(page, context);
    await page.goto("/settings");
    const nav = page.getByRole("navigation", { name: "設定のカテゴリ" });
    await nav.getByRole("link").first().waitFor();
    const hrefs = await nav.getByRole("link").evaluateAll((links) => links.map((a) => a.getAttribute("href") ?? ""));
    const paths = [...new Set(hrefs.filter((h) => h.startsWith("/settings")))];
    for (const expert of [false, true]) {
      await page.evaluate((v) => localStorage.setItem("control-deck:commander-expert", v ? "1" : "0"), expert);
      // エキスパート入は 1280px だけ（枚数を抑える）
      if (expert && width !== 1280) continue;
      // 面（カテゴリの中の切り替え）も 1 つずつ撮る
      const all = [...paths];
      for (let i = 0; i < all.length; i += 1) {
        const path = all[i];
        await page.goto(path);
        for (const href of await page.locator("[data-settings-faces] a").evaluateAll((links) => links.map((a) => a.getAttribute("href") ?? ""))) {
          if (href.startsWith("/settings") && !all.includes(href)) all.push(href);
        }
        await page.waitForLoadState("networkidle", { timeout: 4000 }).catch(() => undefined);
        await page.waitForTimeout(400);
        const name = path.replace(/^\/settings\/?/, "").replace(/[^a-z0-9-]+/gi, "_") || "index";
        await page.screenshot({ path: `${dir}/${width}-${expert ? "expert" : "normal"}-${name}.png`, fullPage: true });
      }
    }
    if (width !== 320) {
      for (const [name, path] of [["models", "/models"], ["models-frontier", "/models?tab=frontier"]] as const) {
        await page.goto(path);
        await page.waitForLoadState("networkidle", { timeout: 4000 }).catch(() => undefined);
        await page.waitForTimeout(400);
        await page.screenshot({ path: `${dir}/${width}-other-${name}.png`, fullPage: true });
      }
    }
  });
}
