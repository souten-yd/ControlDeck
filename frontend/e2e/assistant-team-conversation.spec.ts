// 目的: 会話から AI チームへ（CT1）。会話の入力欄の上に、その会話から頼んだチームのカードを出す。
//       - 下書き: 依頼書を読む・直す・「この内容で任せる」（直した文を送る）・「やめる」。押すまで走らない。
//       - 走っている: 進み具合・チームからの質問にカードで答える・「進み具合を説明して」で会話へ送る。
//       - 終わった: まとめ・「直してほしいこと」で入力欄へ下書き・チームの画面で取り込む。
//       ＋メニューに「AI チームに任せる」が出る。320px でもはみ出さない。
// 根拠: 2026-11-29 利用者「AI アシスタントで色々話して、そのまま OpenCode で開発するか AI チームに依頼するかを選べる。
//       AI チームを選んだら、AI アシスタントで進捗や結果の説明・質疑・修正依頼ができると良い」。
import { expect, test, type Page } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

const NAME = "ws-20261129-1";
const REPO = `/data/sandboxes/${NAME}/work/repo`;

const msg = (id: string, role: "user" | "assistant", content: string, meta: Record<string, unknown> = {}) => ({
  id, role, content, thinking: "", status: "completed", job_id: null, model: "", error: "", meta,
  created_at: "2026-11-29T00:00:00Z",
});

const base = { members: [], tasks: [], timeline: [], questions: [], created_at: 1 };
const DRAFT = { ...base, id: "t0000000a", name: "ログインを作る", origin: { conversation_id: "tc1" },
  draft: { text: "## 目的\nログインを作る\n\n## 受け入れ条件\npytest が通る", at: 1 } };
const RUNNING = { ...base, id: "t0000000b", name: "検索を速くする", created_at: 2, origin: { conversation_id: "tc1" },
  leader_run: { status: "running" },
  tasks: [{ id: 1, title: "a", status: "done" }, { id: 2, title: "b", status: "doing" }],
  timeline: [{ at: 1, kind: "integrate", text: "仕事 #1 を統合しました" }],
  questions: [{ id: "q1", question: "索引はどれにしますか", options: ["FTS5", "trigram"], asked_at: 1, answer: null, answered_at: null }] };
const DONE = { ...base, id: "t0000000c", name: "画面を直す", created_at: 0, origin: { conversation_id: "tc1" },
  leader_run: { status: "done" }, result: { summary: "画面のはみ出しを直しました。試験 12 件合格。", landed: false } };
const OTHER = { ...DONE, id: "t0000000d", name: "別の会話", origin: { conversation_id: "zz" } };

async function openAssistant(page: Page) {
  const calls: { url: string; body: unknown }[] = [];
  const sent: string[] = [];
  await page.route(/\/api\/v1\/meta$/, async (route) => {
    const response = await route.fetch();
    const meta = await response.json();
    meta.enabled_features = [...(meta.enabled_features ?? []), "opencode-v2"];
    return route.fulfill({ response, json: meta });
  });
  await page.route(/\/api\/v1\/opencode\/workspaces$/, (route) => route.fulfill({ json: { workspaces: [{
    name: NAME, source: "controldeck", source_label: "ControlDeck 本体", origin: "", branch: `sandbox/${NAME}`,
    dirty: false, unpushed: 0, created_at: 1, last_used: Date.now() / 1000 - 60, repo_path: REPO }] } }));
  await page.route(/\/api\/v1\/opencode\/projects$/, (route) => route.fulfill({ json: { root: "/CodeDEV", projects: [] } }));
  await page.route(/\/api\/v1\/chat\/opencode\/permission-mode$/, (route) => route.fulfill({ json: { mode: "auto" } }));
  await page.route(/\/api\/v1\/chat\/conversations\/tc1\/messages$/, (route) => {
    if (route.request().method() === "POST") {
      sent.push(String((route.request().postDataJSON() as { content?: string }).content ?? ""));
      return route.fulfill({ status: 503, json: { detail: "E2E では送らない" } });
    }
    return route.fulfill({ json: {
      conversation: { id: "tc1", title: "チームに頼む" },
      messages: [msg("u1", "user", "ログインを作りたい"), msg("a1", "assistant", "依頼書の下書きを作りました。", { mode: "code", project_path: REPO, agent: "build" })],
    } });
  });
  await page.route(/\/api\/v1\/chat\/conversations\/tc1\/send$/, (route) => {
    sent.push(String((route.request().postDataJSON() as { content?: string }).content ?? ""));
    return route.fulfill({ status: 503, json: { detail: "E2E では送らない" } });
  });
  await page.route(/\/api\/v1\/chat\/conversations\/tc1\/queue$/, (route) =>
    route.fulfill({ json: { items: [], generating_message_id: null, held: false } }));
  const board = { teams: [DRAFT, RUNNING, DONE, OTHER] as Record<string, unknown>[] };
  await page.route(/\/api\/v1\/commander\/teams$/, (route) => route.fulfill({ json: board }));
  await page.route(/\/api\/v1\/commander\/teams\/t\w+\/(draft\/start|draft|questions\/q1\/answer)$/, (route) => {
    calls.push({ url: route.request().url().replace(/^.*\/teams\//, ""), body: route.request().postDataJSON() });
    return route.fulfill({ json: { ok: true } });
  });
  await page.evaluate(() => localStorage.setItem("cd-chat-conversation", "tc1"));
  await page.goto("/assistant");
  await expect(page.locator("[data-assistant-shell]")).toBeVisible();
  return { calls, sent, board };
}

for (const width of [320, 1280]) {
  test(`会話のチームのカード: 下書き・走っている・終わった（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "E2E 資格情報がありません");
    await page.setViewportSize({ width, height: 900 });
    await establishSession(page, context);
    const { calls } = await openAssistant(page);
    const teams = page.locator("[data-conversation-teams]");
    await expect(teams).toBeVisible();
    await expect(page.locator("[data-conversation-team]")).toHaveCount(3);              // 別の会話のチームは出さない
    await expect(page.locator('[data-conversation-team="t0000000d"]')).toHaveCount(0);

    // たたんだ 1 行に札（下書き・質問・終わった）。会話を隠さない
    await expect(page.locator('[data-conversation-team="t0000000a"]')).toContainText("確認待ち");
    await expect(page.locator('[data-conversation-team="t0000000b"]')).toContainText("質問 1");
    await expect(page.locator('[data-conversation-team="t0000000c"]')).toContainText("終わった");
    await expect(page.locator("[data-conversation-team-body]")).toHaveCount(0);
    await expect(page.getByText("依頼書の下書きを作りました。")).toBeVisible();
    await page.screenshot({ path: `test-results/assistant-team-rows-${width}.png`, fullPage: false });

    // 下書き: 開く → 読む → 直す → 直した文で任せる
    const draft = page.locator('[data-conversation-team="t0000000a"]');
    await draft.locator("[data-conversation-team-toggle]").click();
    await expect(draft.locator("[data-team-draft-text]")).toContainText("pytest が通る");
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    await page.screenshot({ path: `test-results/assistant-team-cards-${width}.png`, fullPage: false });
    await draft.getByRole("button", { name: "直す" }).click();
    await draft.getByLabel("依頼書").fill("## 目的\nログインを作る（メールで）");
    await draft.getByRole("button", { name: "この内容で任せる" }).click();
    await expect.poll(() => calls.find((c) => c.url.endsWith("draft/start"))?.body).toEqual({ text: "## 目的\nログインを作る（メールで）" });

    // 走っている: 質問に選択肢で答える
    const running = page.locator('[data-conversation-team="t0000000b"]');
    await running.locator("[data-conversation-team-toggle]").click();
    await expect(running).toContainText("仕事 1/2 済み");
    await expect(running).toContainText("索引はどれにしますか");
    await running.getByRole("button", { name: "FTS5" }).click();
    await expect.poll(() => calls.find((c) => c.url.endsWith("questions/q1/answer"))?.body).toEqual({ answer: "FTS5" });

    // 終わった: まとめ・直してほしいことは入力欄へ・チームの画面へのリンク
    const done = page.locator('[data-conversation-team="t0000000c"]');
    await done.locator("[data-conversation-team-toggle]").click();
    await expect(done).toContainText("画面のはみ出しを直しました");
    await expect(done.getByRole("link", { name: "チームの画面で取り込む" })).toHaveAttribute("href", /view=team&team=t0000000c/);
    await done.getByRole("button", { name: "直してほしいこと" }).click();
    await expect(page.locator("textarea").last()).toHaveValue(/チーム「画面を直す」（t0000000c）に、続けて直してほしいこと: /);
  });
}

// 目的: ＋の中の Nexarch のトグル（アイコンのボタン）が AI チームの入口。入れると入力欄に Nexarch の印が出て、
//       送る発言に code_team が付く（サーバーは「自分で書き換えず、依頼書の下書きを作る」指示を付ける）。印を押すと切れる。
// 根拠: 2026-11-29 利用者「AI アシスタントのプラスボタン内にネクサークボタンをトグルアイコンボタンとして追加し、AI チームの入口に」。
test("＋の Nexarch のトグルで AI チームに任せる（390px）", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E 資格情報がありません");
  await page.setViewportSize({ width: 390, height: 844 });
  await establishSession(page, context);
  const { sent } = await openAssistant(page);
  const bodies: Record<string, unknown>[] = [];
  page.on("request", (req) => {
    if (/\/chat\/conversations\/tc1\/(send|queue)$/.test(req.url()) && req.method() === "POST") {
      bodies.push(req.postDataJSON() as Record<string, unknown>);
    }
  });
  await page.getByRole("button", { name: "添付・機能・権限" }).click();
  const toggle = page.locator('[data-plus-toggle="nexarch"]');
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  await page.screenshot({ path: "test-results/assistant-plus-nexarch-390.png" });
  await toggle.click();
  const pill = page.locator('[data-composer-pill="nexarch"]');
  await expect(pill).toBeVisible();
  await page.locator("textarea").last().fill("検索を速くしたい");
  await page.locator("textarea").last().press("Enter");
  await expect.poll(() => bodies.at(-1)?.code_team).toBe(true);
  expect(bodies.at(-1)?.mode).toBe("code");
  expect(sent.length + bodies.length).toBeGreaterThan(0);
  // 印を押すと切れる・＋でも切れていると分かる
  await pill.getByRole("button").click();
  await expect(pill).toHaveCount(0);
  await page.getByRole("button", { name: "添付・機能・権限" }).click();
  await expect(page.locator('[data-plus-toggle="nexarch"]')).toHaveAttribute("aria-checked", "false");
});

// 目的: 会話を開いている間にチームから新しい質問が来たら、知らせを出してその札を開く（CT2）。開いた最初の状態では鳴らさない。
// 根拠: 2026-11-29 利用者「AI チームを選んだら、AI アシスタントで進捗や結果の説明・質疑ができると良い」。
test("会話を開いている間の新しい質問で知らせて札を開く（390px）", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E 資格情報がありません");
  test.setTimeout(75_000);
  await page.setViewportSize({ width: 390, height: 844 });
  await establishSession(page, context);
  const quiet = { ...RUNNING, questions: [] };
  const { board } = await openAssistant(page);
  board.teams = [quiet];
  await page.reload();
  const card = page.locator('[data-conversation-team="t0000000b"]');
  await expect(card).toContainText("進行中 1/2");
  await expect(card.locator("[data-conversation-team-body]")).toHaveCount(0);
  board.teams = [{ ...RUNNING }];                                   // 次の読み直しで質問が来る
  // 読み直しは 15 秒おき（ConversationTeams の refetchInterval。#781 で 10 秒から延びた）。その 1 周より長く待つ。
  await expect(page.getByText("AI チーム「検索を速くする」から質問があります")).toBeVisible({ timeout: 25_000 });
  await expect(card.locator("[data-conversation-team-body]")).toBeVisible();
  await expect(card).toContainText("索引はどれにしますか");
});
