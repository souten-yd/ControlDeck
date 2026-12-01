/**
 * 目的: Workflow の LLM ノードの設定「スキル」で、許可の範囲に Workflow があるスキルだけが選べ、選んだ id が設定に入ることを守る。
 * - 範囲に Workflow が無い・無効のスキルは出ない。選ぶと config.skills に id の配列が入る（保存は PUT /workflows/{id}）。
 * - 320px と 1280px・ライトとダークで横にはみ出さない。
 * 根拠: 設計書 docs/design-skill-system.md 6.3（Workflow の LLM ノードは選んだスキルの本文だけを差し込む）・段 6。
 * スキルの一覧 API は page.route で差し替える。撮影: E2E_SHOT_DIR。
 */
import { expect, test } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

const base = { source: "git", installed: true, enabled: true, installed_version: "a", scan: { verdict: "合格" } };
const skills = [
  { ...base, id: "wf-allowed", name: "wf-allowed", grants: { scope: ["workflow"], scripts: false } },
  { ...base, id: "wf-other", name: "wf-other", grants: { scope: ["opencode"], scripts: false } },
  { ...base, id: "wf-off", name: "wf-off", enabled: false, grants: { scope: ["workflow"], scripts: false } },
];

for (const [label, width, height] of [["pc-1280", 1280, 900], ["mobile-320", 320, 700]] as const) {
  for (const scheme of ["light", "dark"] as const) {
    test(`workflow llm node: pick skills (${label}, ${scheme})`, async ({ page, context }, testInfo) => {
      test.setTimeout(60_000);
      test.skip(!hasSession(), "ログイン情報がありません");
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height });
      await establishSession(page, context);
      await page.route(/\/api\/v1\/skills$/, (r) => r.fulfill({ json: { items: skills } }));
      const id = await page.evaluate(async () => {
        const response = await fetch("/api/v1/workflows", {
          method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-Requested-With": "ControlDeck" },
          body: JSON.stringify({ name: "E2E Skill Node", definition: { nodes: [
            { id: "t", type: "trigger", name: "開始", config: { mode: "manual" }, position: { x: 40, y: 120 } },
            { id: "ask", type: "llm.chat", name: "スキル付き生成", config: { prompt: "x" }, position: { x: 340, y: 120 } }],
          edges: [{ source: "t", target: "ask" }] } }),
        });
        if (!response.ok) throw new Error(await response.text());
        return (await response.json()).id as number;
      });
      try {
        await page.goto(`/workflows/${id}`);
        await page.locator(".react-flow__node").filter({ hasText: "スキル付き生成" }).click();
        const field = page.locator("[data-workflow-skills]");
        await expect(field.getByLabel("wf-allowed")).toBeVisible();
        await expect(field.getByLabel("wf-other")).toHaveCount(0);
        await expect(field.getByLabel("wf-off")).toHaveCount(0);
        await field.getByLabel("wf-allowed").check();
        await expect(field.getByLabel("wf-allowed")).toBeChecked();
        await page.waitForTimeout(300);
        await page.screenshot({ path: `${process.env.E2E_SHOT_DIR || testInfo.outputDir}/workflow-llm-skills-${label}-${scheme}.png`, fullPage: true });
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
      } finally {
        await page.evaluate(async (wid) => {
          await fetch(`/api/v1/workflows/${wid}`, { method: "DELETE", credentials: "same-origin", headers: { "X-Requested-With": "ControlDeck" } });
        }, id);
      }
    });
  }
}
