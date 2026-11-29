// 目的: ルートマップの画面（GET /api/v1/route-map の実データ）が、図・絞り込み・検索・詳細を出し、
// 320px では図の代わりに分野ごとの小さな図と「元 → 先」の一覧になり、横にはみ出さないこと。エキスパートの切/入で詳細が出し分けられること。
// 根拠: 2026-11-29 利用者「ルートマップって可視化できないか？」。
import { expect, test } from "@playwright/test";

const username = process.env.CONTROL_DECK_E2E_USER;
const password = process.env.CONTROL_DECK_E2E_PASSWORD;
const shots = process.env.CONTROL_DECK_E2E_SHOTS;

for (const width of [1280, 320]) {
  for (const scheme of ["light", "dark"] as const) {
    test(`route map (${width}px, ${scheme})`, async ({ page }) => {
      test.skip(!username || !password, "CONTROL_DECK_E2E_USER/PASSWORD are required");
      test.setTimeout(120_000);
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/");
      await page.getByLabel("ユーザー名").fill(username!);
      await page.getByLabel("パスワード").fill(password!);
      await page.getByRole("button", { name: "ログイン", exact: true }).click();
      await expect(page.getByLabel("ユーザー名")).toBeHidden();
      await page.evaluate(() => localStorage.setItem("control-deck:commander-expert", "0"));
      await page.goto("/route-map");
      const summary = page.getByTestId("route-summary");
      await expect(summary).toBeVisible({ timeout: 60_000 });
      const total = Number((await summary.locator("p").first().innerText()).trim());
      expect(total).toBeGreaterThan(100);
      const count = page.getByTestId("route-count");
      await expect(count).toContainText(`${total} / ${total} 本`);

      if (width >= 640) {
        await expect(page.getByTestId("route-diagram")).toBeVisible();
        expect(await page.locator("[data-testid=route-diagram] [data-node]").count()).toBeGreaterThan(20);
      } else {
        await expect(page.getByTestId("route-diagram")).toBeHidden();
        await expect(page.getByTestId("route-areas")).toBeVisible();
      }
      // エキスパートが切: 一覧と守りの select は隠し、開くヒントを出す
      await expect(page.getByLabel("守りで絞る", { exact: true }).locator("visible=true")).toHaveCount(0);
      await expect(page.locator("[data-expert-hint]").first()).toBeAttached();
      if (shots) {
        await page.screenshot({ path: `${shots}/route-map-${width}-${scheme}-summary.png` });
        await page.getByTestId(width >= 640 ? "route-diagram" : "route-areas").screenshot({ path: `${shots}/route-map-${width}-${scheme}-diagram.png` });
      }

      // 分野・道・検索で絞る
      await page.getByRole("group", { name: "分野で絞る" }).getByRole("button", { name: "通知", exact: true }).click();
      await expect(count).not.toContainText(`${total} / ${total}`);
      await page.getByRole("button", { name: "絞り込みを解除" }).click();
      await page.getByRole("group", { name: "道で絞る" }).getByRole("button", { name: "外部への通信" }).click();
      await expect(count).not.toContainText(`${total} / ${total}`);
      await page.getByRole("button", { name: "絞り込みを解除" }).click();
      await page.getByLabel("ルートを検索").fill("tmux");
      await expect(count).not.toContainText(`${total} / ${total}`);
      await page.getByLabel("ルートを検索").fill("zzzz該当なしzzzz");
      await expect(count).toContainText("0 /");
      await page.getByRole("button", { name: "絞り込みを解除" }).click();

      // 詳細: 図（広い）か一覧（狭い）のルートを押す
      if (width >= 640) {
        await page.locator("[data-testid=route-diagram] [data-route]").first().click({ force: true });
      } else {
        await page.getByTestId("route-areas").locator("summary").first().click();
        await page.locator("[data-route-row]").first().click();
      }
      const detail = page.getByTestId("route-detail");
      await expect(detail).toBeVisible();
      await expect(detail.getByText("流れるもの")).toBeVisible();
      await expect(detail.getByText("守り", { exact: true })).toBeVisible();
      await expect(detail.locator("dt", { hasText: "owner のファイル" })).toHaveCount(0);   // エキスパートが切
      if (shots) await page.screenshot({ path: `${shots}/route-map-${width}-${scheme}-detail.png` });

      // エキスパート: owner・同じ組・守りの select
      await page.evaluate(() => localStorage.setItem("control-deck:commander-expert", "1"));
      await page.reload();
      await expect(page.getByTestId("route-summary")).toBeVisible({ timeout: 30_000 });
      await page.getByLabel("守りで絞る", { exact: true }).selectOption("none");
      await expect(page.getByTestId("route-count")).not.toContainText(`${total} / ${total}`);
      await page.getByTestId("route-summary").getByRole("button").click();   // 解除（守りなしの再押し）
      await expect(page.getByTestId("route-count")).toContainText(`${total} / ${total}`);
      await expect(page.getByRole("region", { name: "同じ元・先・道のルート" }).first()).toBeVisible();
      if (width >= 640) {
        await page.locator("[data-testid=route-diagram] [data-route]").first().click({ force: true });
      } else {
        await page.getByTestId("route-areas").locator("summary").first().click();
        await page.locator("[data-route-row]").first().click();
      }
      await expect(page.getByTestId("route-detail").locator("dt", { hasText: "owner のファイル" })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
      if (shots) await page.screenshot({ path: `${shots}/route-map-${width}-${scheme}-expert.png` });
    });
  }
}
