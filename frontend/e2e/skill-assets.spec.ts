/**
 * 目的: 設定 →「スキル」の Papercraft の部品行（three.js）の「更新を確かめる」→ 差分 → 許可 → 入れ替え、前の版へ戻す、
 *   台本（capture.py）が箱で動かないときの表示を守る（段 5）。
 * - 押したときだけ問い合わせる。差分（版・大きさ・変わった行）と検査の判定が出て、許可を押すまで入れ替わらない。
 *   要確認は「確かめました」を付けるまで許可できない。不合格は許可できない。sha256 はエキスパートだけ。
 * - 確かめ済みの版と違う版には注意が出る。前の版へ戻せる。
 * - capture.py が使えない担い手では「この担い手では capture.py は使えません」が出る。
 * - 320px と 1280px・ライトとダークで横にはみ出さない。
 * 根拠: 設計書 docs/design-skill-system.md 7.3・段 5 ／ 利用者の決定 2026-12-02（three.js は版固定・更新ボタンで更新）／ AGENTS.md の UI の決まり。
 * API は page.route で差し替える（npm へは出ない）。撮影: E2E_SHOT_DIR。
 */
import { expect, test, type Page } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";
import { presetExpert } from "./support/expert";

const asset = (over: Record<string, unknown> = {}) => ({
  name: "three", label: "three.js", version: "0.187.0", installed: true, integrity: "ok", tested_version: "0.187.0", outside_tested: false,
  previous: null, candidate: null, files: [], ...over });
const papercraft = (a = asset()) => ({
  id: "papercraft", name: "Papercraft", summary: "紙細工の見た目で作る手順", source: "git", requires: "", license: "MIT",
  repository: "https://github.com/xikhar/papercraft", available_version: "0.7.0", installed_version: "0.7.0", installed: true, enabled: true,
  update_available: false, custom: false, candidate: null, previous: null, installed_ref: "a".repeat(40), origin_path: "", assets: [a] });
const found = (verdict: string, findings: unknown[] = []) => ({
  state: "update", name: "three", version: "0.188.0", from_version: "0.187.0", verdict, findings, outside_tested: true, tested_version: "0.187.0",
  tarball_sha256: "f".repeat(64), integrity: "sha512-xxxx",
  files: [{ name: "three.module.js", size_before: 658900, size_after: 661000, sha256_before: "1".repeat(64), sha256_after: "2".repeat(64), added_lines: 120, removed_lines: 30, changed: true },
    { name: "three.core.js", size_before: 1474799, size_after: 1474799, sha256_before: "3".repeat(64), sha256_after: "3".repeat(64), added_lines: 0, removed_lines: 0, changed: false }] });

async function mock(page: Page, state: { list: unknown[]; posts: { url: string; body: unknown }[]; update: unknown }) {
  await page.route(/\/api\/v1\/skills$/, (r) => r.fulfill({ json: { items: state.list } }));
  await page.route(/\/api\/v1\/skills\/papercraft\/assets\/three\/update$/, (r) => { state.posts.push({ url: "update", body: null }); return r.fulfill({ json: state.update }); });
  await page.route(/\/api\/v1\/skills\/papercraft\/assets\/three\/approve$/, (r) => {
    state.posts.push({ url: "approve", body: r.request().postDataJSON() });
    state.list = [papercraft(asset({ version: "0.188.0", outside_tested: true, previous: { version: "0.187.0" } }))];
    return r.fulfill({ json: asset({ version: "0.188.0" }) }); });
  await page.route(/\/api\/v1\/skills\/papercraft\/assets\/three\/discard$/, (r) => { state.posts.push({ url: "discard", body: null }); return r.fulfill({ json: asset() }); });
  await page.route(/\/api\/v1\/skills\/papercraft\/assets\/three\/rollback$/, (r) => {
    state.posts.push({ url: "rollback", body: null }); state.list = [papercraft()]; return r.fulfill({ json: asset() }); });
  await page.route(/\/api\/v1\/skills\/papercraft\/capture(\?.*)?$/, (r) => r.fulfill({ json: { state: "unavailable", missing: ["Python の playwright"],
    message: "この担い手（箱）では capture.py は使えません（無いもの: Python の playwright）。画面の確認は箱の画面確認係（ui-verify のブラウザ）で行ってください。" } }));
}

for (const [label, width, height] of [["pc-1280", 1280, 900], ["mobile-320", 320, 700]] as const) {
  for (const scheme of ["light", "dark"] as const) {
    const setup = async (page: Page, context: Parameters<typeof establishSession>[1], expert = false) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height });
      await presetExpert(page, expert);
      await establishSession(page, context);
    };
    const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);

    test(`skill assets: update shows diff, approve swaps, rollback and capture note (${label}, ${scheme})`, async ({ page, context }, testInfo) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      await setup(page, context);
      const state = { list: [papercraft()], posts: [] as { url: string; body: unknown }[], update: found("合格") };
      await mock(page, state);
      await page.goto("/settings/features?tab=skills");
      const row = page.locator("[data-skill-id='papercraft'] [data-skill-asset='three']");
      await expect(row).toContainText("0.187.0");
      await expect(row).toContainText("確かめ済みの版");
      expect(state.posts).toHaveLength(0);                                              // 開いただけでは問い合わせない
      await row.locator("[data-asset-update]").click();
      const diff = row.locator("[data-asset-diff]");
      await expect(diff).toContainText("0.187.0 → 0.188.0");
      await expect(diff.locator("[data-asset-verdict]")).toContainText("合格");
      await expect(diff).toContainText("three.module.js");
      await expect(diff).toContainText("+120 −30");
      await expect(diff).toContainText("確かめています");                                  // 確かめ済みの版との違いの注意
      await expect(diff).not.toContainText("ffffffff");                                 // sha256 はエキスパートだけ
      expect(await noOverflow(page)).toBe(true);
      await page.screenshot({ path: `${process.env.E2E_SHOT_DIR || testInfo.outputDir}/skill-assets-${label}-${scheme}-diff.png`, fullPage: true });
      await diff.locator("[data-asset-approve]").click();
      await expect.poll(() => state.posts.find((p) => p.url === "approve")?.body).toEqual({ version: "0.188.0", acknowledge: false });
      await expect(row).toContainText("0.188.0");
      await expect(row.locator("[data-asset-diff]")).toHaveCount(0);
      await row.locator("[data-asset-rollback]").click();
      await expect.poll(() => state.posts.some((p) => p.url === "rollback")).toBe(true);
      await expect(row).toContainText("0.187.0");
      // capture.py
      await page.locator("[data-skill-capture] [data-capture-check]").click();
      await expect(page.locator("[data-capture-state='unavailable']")).toContainText("この担い手（箱）では capture.py は使えません");
      expect(await noOverflow(page)).toBe(true);
    });

    test(`skill assets: a risky update needs acknowledgement and a failed one cannot be approved (${label}, ${scheme})`, async ({ page, context }) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      await setup(page, context, true);
      const risky = found("要確認", [{ severity: "medium", rule: "new_pattern", message: "前の版に無かった書き方 WebSocket が 1 か所現れました" }]);
      const state = { list: [papercraft()], posts: [] as { url: string; body: unknown }[], update: risky };
      await mock(page, state);
      await page.goto("/settings/features?tab=skills");
      const row = page.locator("[data-skill-id='papercraft'] [data-skill-asset='three']");
      await row.locator("[data-asset-update]").click();
      await expect(row.locator("[data-asset-findings]")).toContainText("WebSocket");
      await expect(row).toContainText("tarball sha256");                                // エキスパートでは sha256 が出る
      const approve = row.locator("[data-asset-approve]");
      await expect(approve).toBeDisabled();
      await row.locator("[data-asset-ack]").check();
      await expect(approve).toBeEnabled();
      await approve.click();
      await expect.poll(() => state.posts.find((p) => p.url === "approve")?.body).toEqual({ version: "0.188.0", acknowledge: true });
      state.update = found("不合格", [{ severity: "critical", rule: "not_text", message: "three.module.js が UTF-8 の文字ではありません" }]);
      state.list = [papercraft()];
      await page.reload();
      await row.locator("[data-asset-update]").click();
      await expect(row.locator("[data-asset-approve]")).toBeDisabled();
      await row.locator("[data-asset-discard]").click();
      await expect(row.locator("[data-asset-diff]")).toHaveCount(0);
      expect(await noOverflow(page)).toBe(true);
    });
  }
}
