/** Nexarch のスウォーム（担い手の自動の増減・分割・fanout・受け渡し）の画面の E2E。API はモック。
 *
 * 目的（docs/PLAN-nexarch-team.md「スウォーム」）: エキスパートのチームの操作でスウォームを入にする → 雛形から起きた担い手・
 * ノードごとの空き枠・分割の親子・fanout の候補と採用・受け渡しの印が出る。普段（エキスパート切）は 1 行だけ。
 * 320px と 1280px で横はみ出しが無いこと。実際の CLI は起こさない。
 */
import { expect, test, type Page } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";
import { presetNexarchRoom } from "./support/expert";

// この spec は作り直す前の画面（チームを select で選ぶ・設定は「…」）を守る。新しい画面（管制室）は nexarch-room.spec.ts
test.beforeEach(async ({ page }) => { await presetNexarchRoom(page, false); });

const task = (id: number, title: string, extra: Record<string, unknown> = {}) => ({
  id, title, goal: "", acceptance: "", files: [], assignee: "h0000001", status: "doing", report: null, created_at: 1, updated_at: 1,
  history: [], warnings: [], assignee_state: "working", leader_managed: true, tier: "implement", ...extra,
});

function swarmTeam(on: boolean) {
  return {
    id: "t0a1b2c3d", name: "開発班", created_at: 1, notify: true, swarm: on, swarm_max: 6, swarm_day_tokens: 3_000_000, swarm_task_tokens: 600_000,
    swarm_view: on ? { nodes: [{ node_id: "local", trust: "local", kind: "linux", slots_total: 2, slots_busy: 1, free: 1, healthy: true }],
      day_tokens: 12345, spawned: 2, reaped: 1, active: 2, last: { at: 1, text: "担い手を増やしました（implement）" } } : null,
    members: [
      { id: "h0000001", kind: "headless", cli: "claude", account: "default", role: "developer", label: "implement", auto: true, swarm: true },
      { id: "h0000002", kind: "headless", cli: "codex", account: "default", role: "developer", label: "implement", auto: true, swarm: true },
    ],
    tasks: on ? [
      task(1, "親の仕事", { split: { children: [2, 3], count: 1 } }),
      task(2, "子 A", { parent_id: 1 }),
      task(3, "子 B", { parent_id: 1, depends_on: [2], status: "todo" }),
      task(4, "難しい仕事", { fanout: 2, fanout_index: 1, fanout_selected: true,
        fanout_state: { n: 2, ids: [4, 5], requested: 2, decided: { winner: 4, reason: "採用 #4（試験が合格）", dropped: [5] } } }),
      task(5, "難しい仕事（案 2）", { fanout_of: 4, fanout_index: 2, status: "dropped", fanout_redirect: 4 }),
      task(6, "調べた結果を実装へ", { handoff_from: 7 }),
    ] : [],
    roles: [], leader_effective: { kind: "headless", cli: "claude", account: "default", model: "", effort: "" }, parallel: { running: 2, max: 6, waiting: 1, local_max: 1 },
  };
}

async function mock(page: Page, state: { team: ReturnType<typeof swarmTeam>; puts: Record<string, unknown>[] }) {
  await page.route(/\/api\/v1\/commander\//, (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api/v1/commander/", "");
    if (path === "clis") return route.fulfill({ json: { clis: [] } });
    if (path === "consoles") return route.fulfill({ json: { consoles: [] } });
    if (path === "teams" && request.method() === "GET") return route.fulfill({ json: { teams: [state.team] } });
    if (/^teams\/\w+$/.test(path) && request.method() === "PUT") {
      const fields = request.postDataJSON() as Record<string, unknown>;
      state.puts.push(fields);
      if (typeof fields.swarm === "boolean") state.team = swarmTeam(fields.swarm);
      return route.fulfill({ json: state.team });
    }
    return route.fulfill({ json: {} });
  });
}

async function noOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
}

for (const [label, width, height] of [["320", 320, 900], ["1280", 1280, 900]] as const) {
  test(`スウォーム ${label}px: 入にすると雛形から起きた担い手・親子・fanout・受け渡しが出る`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.addInitScript(() => { try { localStorage.setItem("control-deck:commander-expert", "1"); } catch { /* 無視 */ } });
    await page.setViewportSize({ width, height });
    await establishSession(page, context);
    const state = { team: swarmTeam(false), puts: [] as Record<string, unknown>[] };
    await mock(page, state);
    await page.goto("/commander?view=team");
    await expect(page.locator("[data-team-name]")).toHaveText("開発班");
    await expect(page.locator("[data-team-swarm]")).toHaveCount(0);          // 切なら何も出ない

    await page.getByRole("button", { name: "チームの操作" }).click();
    await page.getByRole("menuitem", { name: /スウォーム.*オフ/ }).click();
    await expect.poll(() => state.puts).toContainEqual({ swarm: true });

    const panel = page.locator("[data-team-swarm]");
    await expect(panel).toBeVisible();
    await expect(panel.locator("[data-swarm-member]")).toHaveCount(2);        // 雛形から起きた担い手
    await expect(panel.locator('[data-swarm-node="local"]')).toContainText("空き 1／2");
    await expect(panel.locator("[data-swarm-child]")).toHaveCount(2);         // 分割の親子
    await expect(panel.locator('[data-swarm-candidate="4"]')).toContainText("採用");   // fanout の候補と採用
    await expect(panel.locator('[data-swarm-candidate="5"]')).toContainText("捨てた");
    await expect(page.locator('[data-team-task="2"] [data-swarm-chip="child"]')).toContainText("#1 の子");
    await expect(page.locator('[data-team-task="6"] [data-swarm-chip="handoff"]')).toContainText("#7 から");
    await noOverflow(page);
    await page.screenshot({ path: `test-results/commander-swarm-${label}-expert.png`, fullPage: true });
  });

  test(`スウォーム ${label}px エキスパート切: 普段は 1 行だけ`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height });
    await establishSession(page, context);
    const state = { team: swarmTeam(true), puts: [] as Record<string, unknown>[] };
    await mock(page, state);
    await page.goto("/commander?view=team");
    await expect(page.locator("[data-team-swarm-summary]")).toContainText("スウォーム 入");
    await expect(page.locator("[data-team-swarm]")).toHaveCount(0);
    await noOverflow(page);
    await page.screenshot({ path: `test-results/commander-swarm-${label}-simple.png`, fullPage: true });
  });
}
