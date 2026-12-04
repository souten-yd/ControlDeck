/** Nexarch の AI チームの「見て楽しい」表示（計画の流れ図・進み具合の輪・最近の出来事・質問の札・完了の祝い・動き）。API はモック。
 *
 * 目的・根拠: 2026-11-29 利用者「Nexarch においては AI チームの表示をさらに見やすく使いやすくできないか。他の AI チームや
 * オープンソースプロジェクト、Claude のチームの情報表示を参考に、グラフィカルでアトラクティブで楽しくなるような表示にして。
 * 動きがもっとあるとよい」。あわせて「iPhone だと Nexarch のアニメーションが一切表示されない」（端末の「視差効果を減らす」）。
 * 確かめること:
 * ① 計画（plan.items）が依存の深さごとの段に並び、線でつながる。走っている仕事へ入る線だけが流れ、走っている仕事には進み具合の棒。
 * ② 進み具合の輪（済み／全体）・質問の札（押すと質問の欄へ）・最近の出来事（最新 3 件）が出る。完了したら祝いの札が出る。
 * ③ 動きを減らす端末では、流れる線・回る輪・紙ふぶきは止まり、状態の明滅（.cd-calm）は残る。
 * ④ 320／390／1280px・ライト／ダークで横にはみ出さない。ノードは押せる大きさ（44px 以上の高さ）。 */
import { expect, test, type Page, type Route } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";
import { presetNexarchRoom } from "./support/expert";

// この spec は作り直す前の画面（チームを select で選ぶ・設定は「…」）を守る。新しい画面（管制室）は nexarch-room.spec.ts
test.beforeEach(async ({ page }) => { await presetNexarchRoom(page, false); });

type Json = Record<string, unknown>;
const T0 = 1764000000;

const task = (id: number, title: string, tier: string, status: string, extra: Json = {}): Json => ({
  id, title, goal: "", acceptance: "", files: [], assignee: "", status, report: null, created_at: 1, updated_at: 1, history: [], warnings: [],
  assignee_state: "", leader_managed: true, tier, ...extra,
});

/** チームリーダーが計画を書き、担い手が並んで動いていて、質問が 1 つ待っているチーム。 */
function runningTeam(): Json {
  return {
    id: "t0vis0001", name: "ログイン機能", created_at: 1, notify: true, roles: [],
    leader_effective: { kind: "headless", cli: "claude", account: "default", model: "", effort: "" },
    leader_run: { status: "running", endpoint: "Claude Code", n: 1, model_label: "Claude Opus" },
    requests: [{ at: T0, text: "ログイン機能を作って、試験まで通して" }],
    plan: {
      markdown: "# 計画", updated_at: T0 + 100,
      items: [
        { id: "scan", title: "現状のコードを調べる", tier: "explore", depends_on: [], files: [], checks: [], status: "done", task_id: 1 },
        { id: "ui", title: "ログイン画面を作る", tier: "implement", depends_on: ["scan"], files: [], checks: [], status: "integrated", task_id: 2 },
        { id: "api", title: "認証の API を作る", tier: "implement", depends_on: ["scan"], files: [], checks: [], status: "delegated", task_id: 3 },
        { id: "migrate", title: "古いセッションの移行", tier: "hard", depends_on: ["scan"], files: [], checks: [], status: "delegated", task_id: 4 },
        { id: "eval", title: "全体を評価して試験を通す", tier: "review", depends_on: ["ui", "api", "migrate"], files: [], checks: [], status: "planned", task_id: null },
      ],
    },
    timeline: [
      { at: T0, kind: "request", text: "依頼: ログイン機能を作って、試験まで通して" },
      { at: T0 + 100, kind: "plan", text: "計画を更新（5 件）" },
      { at: T0 + 200, kind: "progress", text: "現状を調べ終えました。画面と API を並列で作ります" },
      { at: T0 + 300, kind: "integrate", text: "仕事 #2「ログイン画面を作る」を統合しました" },
      { at: T0 + 400, kind: "ask", text: "利用者への質問: パスワードの強度の規則はどうしますか" },
    ],
    questions: [{ id: "q1", question: "パスワードの強度の規則はどうしますか", options: ["8 文字以上", "12 文字以上"], asked_at: T0 + 400, answer: null, answered_at: null }],
    members: [
      { kind: "headless", id: "h0000aaaa", key: "h0000aaaa", role: "researcher", cli: "claude", model: "sonnet", label: "調査の係", model_label: "Claude Sonnet" },
      { kind: "headless", id: "h0000bbbb", key: "h0000bbbb", role: "developer", cli: "opencode", model: "glm", label: "実装の係", model_label: "GLM-5.3" },
      { kind: "headless", id: "h0000cccc", key: "h0000cccc", role: "reviewer", cli: "codex", model: "gpt-a", label: "評価の係", model_label: "GPT A" },
    ],
    tasks: [
      task(1, "現状のコードを調べる", "explore", "done", { assignee: "h0000aaaa", model_label: "Claude Sonnet", report: { summary: "認証は未実装でした", changed_files: [], tests: "", remaining: "" } }),
      task(2, "ログイン画面を作る", "implement", "done", { assignee: "h0000bbbb", model_label: "GLM-5.3" }),
      task(3, "認証の API を作る", "implement", "doing", { assignee: "h0000bbbb", model_label: "GLM-5.3",
        run: { run_id: "r1", status: "running", member: "h0000bbbb", cli: "opencode", started_at: 1, last_line: "pytest -q tests/test_auth.py を実行中", progress: [], usage: null, tail: "", exit_code: null } }),
      task(4, "古いセッションの移行", "hard", "todo", { model_label: "Claude Opus" }),
    ],
  };
}

/** 終わって結果が出たチーム。 */
function doneTeam(): Json {
  const t = runningTeam();
  const items = (t.plan as { items: Json[] }).items.map((i) => ({ ...i, status: i.task_id ? "integrated" : "done", task_id: i.task_id ?? 5 }));
  return {
    ...t,
    leader_run: { status: "done", endpoint: "Claude Code", n: 1, model_label: "Claude Opus" },
    plan: { ...(t.plan as Json), items },
    questions: [{ id: "q1", question: "パスワードの強度の規則はどうしますか", options: [], asked_at: T0 + 400, answer: "12 文字以上", answered_at: T0 + 500 }],
    tasks: [1, 2, 3, 4, 5].map((id) => task(id, `仕事 ${id}`, id === 1 ? "explore" : id === 5 ? "review" : "implement", "done", { model_label: "GLM-5.3" })),
    timeline: [...(t.timeline as Json[]), { at: T0 + 900, kind: "finish", text: "完了: 画面と API を作り、試験を通しました" }],
    result: {
      summary: "画面と API を作り、統合して確認しました", outcome: "done", finished_at: T0 + 900, remaining: [],
      checks: { status: "passed", ran_at: T0 + 800, commands: ["pytest -q"] },
      changes: { files: ["src/login.py"], count: 1, added: 120, removed: 4 },
      usage: { input_tokens: 1, output_tokens: 1, cost_usd: 0 }, can_land: true, landed: false, team_branch: "nexarch/t0vis0001", base_branch: "main",
    },
  };
}

async function mockTeam(page: Page, team: Json) {
  await page.route(/\/api\/v1\/commander\//, (route: Route) => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1/commander/", "");
    if (path === "consoles") return route.fulfill({ json: { consoles: [] } });
    if (path === "teams" && route.request().method() === "GET") return route.fulfill({ json: { teams: [team] } });
    if (path === "clis") return route.fulfill({ json: { clis: [] } });
    if (path.startsWith("accounts/")) return route.fulfill({ json: { accounts: [] } });
    if (path === "model-choices") return route.fulfill({ json: { note: "", choices: [] } });
    if (path === "settings") return route.fulfill({ json: { resume_message: "", default_resume_message: "", default_leader: null, default_roles: [], team_root: "/tmp" } });
    return route.fulfill({ status: 404, json: { detail: `unmocked: ${path}` } });
  });
}

const noOverflow = async (page: Page) =>
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);

for (const [label, width, height] of [["320", 320, 900], ["390", 390, 900], ["1280", 1280, 1000]] as const) {
  test(`Nexarch のチーム ${label}px: 計画の流れ図・進み具合の輪・質問の札・最近の出来事（ライト・ダーク）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height });
    await establishSession(page, context);
    await mockTeam(page, runningTeam());
    await page.goto("/commander?view=team");
    await expect(page.locator("html")).toHaveAttribute("data-motion", "full");

    const mission = page.locator("[data-team-mission]");
    // ① 流れ図: 依存の深さで 3 段（調べる → 実装 3 件 → 評価）。広い枠は線でつなぐ図、狭い枠（スマホ）は縦の路線図
    const flow = mission.locator("[data-plan-flow]");
    await expect(flow).toHaveAttribute("data-plan-layout", width >= 640 ? "graph" : "list");
    await expect(flow.locator("[data-plan-row]")).toHaveCount(3);
    await expect(flow.locator('[data-plan-row="1"] [data-plan-node]')).toHaveCount(3);
    await expect(flow.locator('[data-plan-node="scan"]')).toHaveAttribute("data-plan-state", "done");
    await expect(flow.locator('[data-plan-node="api"]')).toHaveAttribute("data-plan-state", "running");
    await expect(flow.locator('[data-plan-node="migrate"]')).toHaveAttribute("data-plan-state", "queued");
    await expect(flow.locator('[data-plan-node="eval"]')).toHaveAttribute("data-plan-state", "planned");
    await expect(flow.locator('[data-plan-node="api"] [data-plan-node-model]')).toContainText("GLM-5.3");
    if (width >= 640) {
      // 線は 6 本。走っている仕事へ入る線だけが流れる
      await expect(flow.locator("[data-plan-edge]")).toHaveCount(6);
      await expect(flow.locator('[data-plan-edge-state="flow"]')).toHaveCount(1);
      await expect(flow.locator('[data-plan-edge="scan>api"]')).toHaveAttribute("data-plan-edge-state", "flow");
      expect(await flow.locator('[data-plan-edge="scan>api"]').evaluate((el) => getComputedStyle(el).animationName)).toBe("nx-dash");
    } else {
      // 路線図: 駅（段）の状態。走っている段から次の段へ向かう線に光が走る
      await expect(flow.locator('[data-plan-row="0"]')).toHaveAttribute("data-plan-group", "done");
      await expect(flow.locator('[data-plan-row="1"]')).toHaveAttribute("data-plan-group", "running");
      await expect(flow.locator('[data-plan-row="2"]')).toHaveAttribute("data-plan-group", "waiting");
      expect(await flow.locator('[data-plan-rail="running"]').evaluate((el) => getComputedStyle(el, "::after").animationName)).toBe("nx-sweep-y");
    }
    // 走っている仕事には進み具合の棒
    await expect(flow.locator("[data-plan-running-bar]")).toHaveCount(1);
    expect(await flow.locator("[data-plan-running-bar]").evaluate((el) => getComputedStyle(el, "::after").animationName)).toBe("nx-shimmer");
    for (const n of await flow.locator("[data-plan-node]").all()) expect((await n.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    // ノードを押すと中身（担い手・最後の行）が開く
    await flow.locator('[data-plan-node="api"]').click();
    await expect(flow.locator('[data-plan-node-details="api"] [data-plan-node-last]')).toContainText("pytest -q");
    await flow.locator('[data-plan-node="api"]').click();
    await expect(flow.locator("[data-plan-node-details]")).toHaveCount(0);

    // ② 進み具合の輪（済み 2／5 = 40%）・質問の札・最近の出来事
    await expect(mission.locator("[data-mission-progress]")).toHaveAttribute("data-mission-progress", "40");
    await expect(mission.locator("[data-mission-question]")).toContainText("チームリーダーが質問しています");
    await expect(mission.locator("[data-mission-feed-row]")).toHaveCount(3);   // 表示する種類（依頼・計画の更新は除く）の最新 3 件
    await expect(mission.locator("[data-mission-feed-row]").first()).toHaveAttribute("data-mission-feed-row", "ask");
    // 作業中の担い手: 光の輪と進み具合の棒
    await expect(mission.locator('[data-mission-member="h0000bbbb"] [data-mission-member-busy]')).toBeVisible();
    // 質問の欄は光る枠で目立たせる
    expect(await page.locator("[data-team-question]").evaluate((el) => getComputedStyle(el, "::before").animationName)).toBe("nx-breathe");
    await mission.locator("[data-mission-question]").click();
    await expect(page.locator("[data-team-attention]")).toBeInViewport();
    await noOverflow(page);
    await mission.screenshot({ path: `test-results/nexarch-visual-${label}-running-light.png` });
    await page.screenshot({ path: `test-results/nexarch-visual-${label}-running-page-light.png` });
    await page.emulateMedia({ colorScheme: "dark" });
    await page.evaluate(() => document.documentElement.classList.add("dark"));
    await noOverflow(page);
    await mission.screenshot({ path: `test-results/nexarch-visual-${label}-running-dark.png` });
  });

  test(`Nexarch のチーム ${label}px: 完了したら祝いの札（紙ふぶきは一度だけ）と 100% の輪`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height });
    await establishSession(page, context);
    await mockTeam(page, doneTeam());
    await page.goto("/commander?view=team");
    const mission = page.locator("[data-team-mission]");
    await expect(mission.locator("[data-mission-celebrate]")).toContainText("チームの仕事が完了しました");
    await expect(mission.locator("[data-confetti]")).toHaveCount(12);
    await expect(mission.locator("[data-mission-progress]")).toHaveAttribute("data-mission-progress", "100");
    await expect(mission.locator('[data-plan-edge-state="flow"]')).toHaveCount(0);
    await expect(mission.locator("[data-mission-question]")).toHaveCount(0);
    await page.waitForTimeout(1400);   // 弾け終わってから撮る
    await noOverflow(page);
    await mission.screenshot({ path: `test-results/nexarch-visual-${label}-done-light.png` });
    // 同じ結果を開き直しても、紙ふぶきはもう出ない（祝いの札は残る）
    await page.reload();
    await expect(mission.locator("[data-mission-celebrate]")).toBeVisible();
    await expect(mission.locator("[data-confetti]")).toHaveCount(0);
    await page.emulateMedia({ colorScheme: "dark" });
    await page.evaluate(() => document.documentElement.classList.add("dark"));
    await page.waitForTimeout(700);   // ふわっと出る動きが終わってから撮る
    await mission.screenshot({ path: `test-results/nexarch-visual-${label}-done-dark.png` });
  });
}

test("Nexarch のチーム: 動きを減らす端末では流れる・回る動きを止め、状態の明滅は残す", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.setViewportSize({ width: 390, height: 900 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await establishSession(page, context);
  await mockTeam(page, runningTeam());
  await page.goto("/commander?view=team");
  await expect(page.locator("html")).toHaveAttribute("data-motion", "reduce");
  const mission = page.locator("[data-team-mission]");
  const anim = (sel: string, pseudo?: string) => mission.locator(sel).first().evaluate((el, p) => {
    const s = getComputedStyle(el, p ?? null);
    return { name: s.animationName, duration: s.animationDuration, count: s.animationIterationCount };
  }, pseudo);
  // 止まる: 路線図の線を走る光・回る破線の輪
  expect((await anim('[data-plan-rail="running"]', "::after")).name).toBe("none");
  expect((await anim('[data-mission-member="h0000bbbb"] [data-avatar-ring] > span')).name).toBe("none");
  // 残る: 走っている棒・作業中の光の輪・質問の「？」は明滅（2.4 秒・繰り返し）に置き換わる
  expect(await anim("[data-plan-running-bar]", "::after")).toEqual({ name: "nx-breathe", duration: "2.4s", count: "infinite" });
  expect(await anim('[data-mission-member="h0000bbbb"] [data-avatar-ring]', "::before")).toEqual({ name: "nx-breathe", duration: "2.4s", count: "infinite" });
  expect((await anim("[data-mission-question] .nx-bob")).name).toBe("nx-breathe");
  // 段の「いま」の輪は広がらず明滅だけ
  expect((await anim("[data-mission-ping]")).name).toBe("nx-breathe");
  await noOverflow(page);
  await page.waitForTimeout(700);
  await mission.screenshot({ path: "test-results/nexarch-visual-390-reduced.png" });

  // 設定で「いつも動かす」にすると、同じ端末でも線が流れる
  await page.evaluate(() => localStorage.setItem("cd-motion", "full"));
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-motion", "full");
  expect((await anim('[data-plan-rail="running"]', "::after")).name).toBe("nx-sweep-y");
});

test("Nexarch のチーム 1280px: 動きを減らす端末では計画の線を流さない", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.setViewportSize({ width: 1280, height: 1000 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await establishSession(page, context);
  await mockTeam(page, runningTeam());
  await page.goto("/commander?view=team");
  const edge = page.locator('[data-plan-edge-state="flow"]');
  expect(await edge.evaluate((el) => getComputedStyle(el).animationName)).toBe("none");
});
