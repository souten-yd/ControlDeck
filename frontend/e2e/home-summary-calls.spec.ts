// 目的: ホームのデータ源が要約 1 本になり、開いて 1 分の間に呼ばれる API が「要約＋グラフの種＋（WebSocket）」だけになること。
//   - 開いた時: 旧い個別の取得（capacity・cloud-summary・jobs・home-notices・alert-events・apps・overview・news の items/digests/settings・
//     cloud・account）を 1 本も呼ばない。
//   - 開いたあとの 1 分（時計を進めて数える）: 呼ばれるのは /home/summary だけ（待機 15 秒 → 4 回前後）。承認の 30 秒ごとの取り直しは止まる。
//   - ?home=legacy の端末（localStorage に覚える）: 旧い個別の取得へ戻り、/home/summary は呼ばない。
//   - 通知の行を閉じたあとは要約を 1 回だけ取り直す。
// 根拠: docs/design-home-redesign.md 5.3・5.4（1 分あたり約 42 回 → 4 回）。段 2（2026-12-01）。API は実体（検証用インスタンス）を使い、
//   数えるだけ。ホームの見た目・testid は他の home-*.spec.ts が確かめる。
import { expect, test, type Page } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

const LEGACY = [
  /\/models\/llama\/capacity/, /\/models\/cloud-summary/, /\/models\/cloud$/, /\/models\/cloud\/openrouter\/account/,
  /\/jobs\?/, /\/home-notices$/, /\/alert-events/, /\/apps$/, /\/system\/overview/,
  /\/news\/items/, /\/news\/digests/, /\/news\/settings/,
];

function record(page: Page): string[] {
  const calls: string[] = [];
  page.on("request", (req) => {
    const url = new URL(req.url());
    if (url.pathname.startsWith("/api/v1/")) calls.push(`${req.method()} ${url.pathname.slice(7)}${url.search}`);
  });
  return calls;
}

/** 時計を 5 秒ずつ進め、間に実際の通信が終わるのを待つ（1 分相当）。 */
async function minute(page: Page) {
  for (let i = 0; i < 12; i++) {
    await page.clock.runFor(5_000);
    await page.waitForTimeout(120);
  }
}

test("ホーム: 開いて 1 分の間に呼ばれるのは要約だけ（旧い個別の取得を呼ばない）", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1280, height: 900 });
  await establishSession(page, context);
  await page.clock.install();
  const calls = record(page);
  await page.goto("/");
  await expect(page.getByRole("region", { name: "システムサマリー" })).toBeVisible();
  await expect.poll(() => calls.filter((c) => c === "GET /home/summary").length).toBeGreaterThan(0);
  await page.waitForTimeout(800);
  const opened = [...calls];
  calls.length = 0;
  await minute(page);

  const summary = calls.filter((c) => c === "GET /home/summary");
  expect(summary.length, `1 分の要約の取得: ${calls.join(" | ")}`).toBeGreaterThanOrEqual(3);
  expect(summary.length).toBeLessThanOrEqual(5);                // 待機 15 秒ごと（忙しい時でも 12）
  // 殻の端末の計測の送信（POST diagnostics/client）はホームのデータ源ではないので数えない。承認の 30 秒ごとの取り直しは、
  // 要約が届いた時点で止まる（開く前に予約済みの 1 回だけ残りうる）。
  const others = calls.filter((c) => c !== "GET /home/summary" && c !== "POST /diagnostics/client" && c !== "GET /system/approvals");
  expect(others, `要約以外の呼び出し（1 分）: ${others.join(" | ")}`).toEqual([]);
  expect(calls.filter((c) => c === "GET /system/approvals").length).toBeLessThanOrEqual(1);
  for (const re of LEGACY) {
    expect(opened.concat(calls).filter((c) => re.test(c)), `旧い取得 ${re}`).toEqual([]);
  }
  // 開いた時のグラフの種は 1 本だけ
  expect(opened.filter((c) => c.includes("/system/metrics/history")).length).toBeLessThanOrEqual(1);
});

test("ホーム: ?home=legacy の端末は旧い個別の取得へ戻り、要約を呼ばない（その端末に覚える）", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1280, height: 900 });
  await establishSession(page, context);
  await page.clock.install();
  const calls = record(page);
  await page.goto("/?home=legacy");
  await expect(page.getByRole("region", { name: "システムサマリー" })).toBeVisible();
  await expect.poll(() => calls.some((c) => /home-notices/.test(c))).toBe(true);
  await expect.poll(() => calls.some((c) => /apps$/.test(c))).toBe(true);
  await minute(page);
  expect(calls.filter((c) => c.includes("home/summary"))).toEqual([]);
  expect(calls.filter((c) => /home-notices/.test(c)).length).toBeGreaterThanOrEqual(3);
  // 目印は端末に残り、URL から消えても旧い取得のまま。?home=summary で戻る
  expect(await page.evaluate(() => localStorage.getItem("cd.debug.home"))).toBe("legacy");
  await page.goto("/?home=summary");
  await expect.poll(() => page.evaluate(() => localStorage.getItem("cd.debug.home"))).toBeNull();
});

test("ホーム: 通知の行を閉じたあと、要約を 1 回だけ取り直す", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  await page.setViewportSize({ width: 390, height: 844 });
  await establishSession(page, context);
  const item = { key: "info:1", level: "info", title: "お知らせ", message: "", to: "/settings", at: 1 };
  let dismissed = false;
  let summaryCalls = 0;
  await page.route(/\/api\/v1\/home\/summary$/, async (route) => {
    summaryCalls++;
    const res = await route.fetch();
    const body = await res.json();
    body.sections.attention = { items: dismissed ? [] : [item], total: dismissed ? 0 : 1 };
    await route.fulfill({ json: body });
  });
  await page.route(/\/api\/v1\/home-notices\/dismiss$/, (route) => { dismissed = true; return route.fulfill({ json: { ok: true } }); });
  await page.goto("/");
  const notice = page.getByTestId("home-notice");
  await expect(notice).toBeVisible();
  await page.waitForTimeout(500);
  const before = summaryCalls;
  await notice.getByRole("button", { name: /閉じる/ }).click();
  await expect(notice).toHaveCount(0);
  expect(summaryCalls - before).toBe(1);
});
