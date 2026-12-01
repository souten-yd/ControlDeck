/**
 * 目的: 設定 →「スキル」の「渡す範囲」（許可した担い手・台本も渡すか）を、導入したあとでも編集できることを守る。
 * - 一覧の行に「渡す先」の要約が出る。「渡す範囲」を開くと担い手のチェックと「台本も渡す」が出て、保存で POST /skills/{id}/grants へ送る。
 * - 不合格の検査結果のスキルは「台本も渡す」を選べない。未導入には出さない。
 * - 320px と 1280px・ライトとダークで横にはみ出さない。
 * 根拠: 設計書 docs/design-skill-system.md 6.3・7.2・12 章 2（要確認の既定は指示文と資料だけ）・段 4。API は page.route で差し替える。撮影: E2E_SHOT_DIR。
 */
import { expect, test } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";
import { presetExpert } from "./support/expert";

const base = { source: "git", requires: "", license: "MIT", repository: "https://github.com/o/r", available_version: "aaaaaaaaaaaa", installed_version: "aaaaaaaaaaaa",
  update_available: false, custom: true, candidate: null, previous: null, installed_ref: "", origin_path: "", summary: "Demo skill" };
const skills = [
  { ...base, id: "demo", name: "demo", installed: true, enabled: true, scan: { verdict: "要確認" }, grants: { scope: ["opencode", "cli_box"], scripts: false } },
  { ...base, id: "failed", name: "failed", installed: true, enabled: true, scan: { verdict: "不合格" }, grants: { scope: ["opencode"], scripts: false } },
  { ...base, id: "fresh", name: "fresh", installed: false, enabled: false, installed_version: "" },
];

for (const [label, width, height] of [["pc-1280", 1280, 900], ["mobile-320", 320, 700]] as const) {
  for (const scheme of ["light", "dark"] as const) {
    test(`skill grants: edit scope and scripts (${label}, ${scheme})`, async ({ page, context }, testInfo) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height });
      await presetExpert(page, false);
      await establishSession(page, context);
      const posts: unknown[] = [];
      await page.route(/\/api\/v1\/skills$/, (r) => r.fulfill({ json: { items: skills } }));
      await page.route(/\/api\/v1\/skills\/demo\/grants$/, (r) => { posts.push(r.request().postDataJSON()); return r.fulfill({ json: skills[0] }); });
      await page.goto("/settings/features?tab=skills");
      const row = page.locator('[data-skill-id="demo"]');
      await expect(row.locator("[data-skill-grants-summary]")).toContainText("OpenCode・箱の CLI（Claude・Codex）／指示文と資料だけ");
      await expect(page.locator('[data-skill-id="fresh"] [data-skill-grants-open]')).toHaveCount(0);
      await row.locator("[data-skill-grants-open]").click();
      const panel = row.locator("[data-skill-grants-panel]");
      await expect(panel.getByLabel("OpenCode", { exact: true })).toBeChecked();
      await panel.getByLabel("箱の CLI（Claude・Codex）").uncheck();
      await panel.getByLabel("AI アシスタント").check();
      await panel.getByLabel("MCP（箱の外の CLI）").check();
      await panel.getByLabel("Workflow").check();
      await panel.locator("[data-grants-scripts]").check();
      await expect(panel.locator("[data-grants-opencode-scripts]")).not.toBeChecked();      // OpenCode は外へ直接出られるため、台本は既定で渡さない
      await panel.locator("[data-grants-save]").click();
      await expect.poll(() => posts.length).toBe(1);
      expect(posts[0]).toEqual({ scope: ["opencode", "assistant", "mcp", "workflow"], scripts: true, opencode_scripts: false });
      await panel.locator("[data-grants-opencode-scripts]").check();
      await panel.locator("[data-grants-save]").click();
      await expect.poll(() => posts.length).toBe(2);
      expect(posts[1]).toMatchObject({ scripts: true, opencode_scripts: true });
      await page.locator('[data-skill-id="failed"] [data-skill-grants-open]').click();
      await expect(page.locator('[data-skill-id="failed"] [data-grants-scripts]')).toBeDisabled();
      await page.waitForTimeout(300);
      await page.screenshot({ path: `${process.env.E2E_SHOT_DIR || testInfo.outputDir}/skill-grants-${label}-${scheme}.png`, fullPage: true });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
    });
  }
}
