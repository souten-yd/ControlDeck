/**
 * 目的: アプリのログの ERROR を条件とするアラートのルールを、画面から作成・保存できる。
 * 評価: 監視条件に app_log_error・対象アプリが入り、しきい値・継続時間は出ない。保存したルールが 
 *       API に残る（モバイル・デスクトップ幅）。ログから事象が作られる部分は backend の test_
 *       alerts が持つ。
 * 対象: feature:alerts, api:POST /api/v1/alert-rules
 */
import { expect, test, type Page } from "@playwright/test";

const username = process.env.CONTROL_DECK_E2E_USER;
const password = process.env.CONTROL_DECK_E2E_PASSWORD;
const headers = { "X-Requested-With": "ControlDeck" };

async function login(page: Page) {
  test.skip(!username || !password, "CONTROL_DECK_E2E_USER/PASSWORD are required");
  await page.goto("/login");
  await page.getByLabel("ユーザー名").fill(username!);
  await page.getByLabel("パスワード").fill(password!);
  await page.getByRole("button", { name: "ログイン", exact: true }).click();
  await expect(page).not.toHaveURL(/\/login/);
}

test("creates a durable application log ERROR alert at mobile and desktop widths", async ({ page }) => {
  const browserErrors: string[] = [];
  page.on("pageerror", (error) => browserErrors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") browserErrors.push(message.text());
  });
  await login(page);

  const appResponse = await page.request.post("/api/v1/apps", {
    headers,
    data: {
      name: "E2E log alert target",
      application_type: "url_shortcut",
      url: "https://example.test",
    },
  });
  expect(appResponse.status()).toBe(201);
  const app = await appResponse.json() as { id: number };
  let ruleId: number | null = null;

  try {
    for (const [index, viewport] of [{ width: 320, height: 700 }, { width: 1280, height: 800 }].entries()) {
      await page.setViewportSize(viewport);
      await page.goto("/settings/notifications");
      const section = page.locator("section").filter({ has: page.getByRole("heading", { name: "アラートルール" }) });
      if (index === 0) {
        await section.getByRole("button", { name: "追加" }).click();
      } else {
        await section.locator("li").filter({ hasText: "E2E new log ERROR" }).getByRole("button", { name: "編集" }).click();
      }
      const dialog = page.getByRole("dialog", { name: index === 0 ? "アラートルールを追加" : "ルールを編集" });
      if (index === 0) {
        await dialog.getByLabel("ルール名").fill("E2E new log ERROR");
        await dialog.getByLabel("監視条件").selectOption("app_log_error");
        await dialog.getByLabel("対象アプリ").selectOption(String(app.id));
      }
      await expect(dialog.getByLabel("監視条件")).toHaveValue("app_log_error");
      await expect(dialog.getByLabel("対象アプリ")).toHaveValue(String(app.id));
      await expect(dialog.getByLabel("しきい値")).toHaveCount(0);
      await expect(dialog.getByLabel("継続時間")).toHaveCount(0);
      expect(await dialog.evaluate((element) => element.scrollWidth - element.clientWidth)).toBeLessThanOrEqual(1);
      if (index === 0) {
        await dialog.getByRole("button", { name: "保存" }).click();
        await expect(dialog).toHaveCount(0);
        const rules = await (await page.request.get("/api/v1/alert-rules")).json() as Array<{ id: number; name: string }>;
        ruleId = rules.find((rule) => rule.name === "E2E new log ERROR")?.id ?? null;
        expect(ruleId).not.toBeNull();
      } else {
        await dialog.getByRole("button", { name: "閉じる" }).click();
      }
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      expect(overflow).toBeLessThanOrEqual(1);
    }

    // 保存したルールが API に残り、監視条件・対象アプリが正しく入っていること。
    // ログの ERROR 行からイベントが作られるところ（alert_loop）は、検証用インスタンス（CONTROL_DECK_ISOLATED=1）では
    // 通知・機械全体の常駐として起動しない（app/main.py の machine_wide）ので E2E では見えない。
    // その部分は backend/tests/test_alerts.py の test_log_error_rule_tracks_only_new_lines_and_survives_restart が持つ。
    const rules = await (await page.request.get("/api/v1/alert-rules")).json() as Array<{ id: number; metric: string; app_id: number | null; name: string }>;
    const saved = rules.find((rule) => rule.id === ruleId);
    expect(saved?.metric).toBe("app_log_error");
    expect(saved?.app_id).toBe(app.id);
    expect(browserErrors).toEqual([]);
  } finally {
    if (ruleId !== null) await page.request.delete(`/api/v1/alert-rules/${ruleId}`, { headers });
    await page.request.delete(`/api/v1/apps/${app.id}`, { headers });
  }
});
