// 目的: 新しいホーム（設定 → 表示「新しいホーム」・ホームの作り直し 段 3）が、見本どおりに 1 画面へ収まり、動きの決まりを守ること。
//   - 320・390・1280×720・1440×900 × ライト・ダーク × エキスパート切・入 × 動き「控えめ」: 横にはみ出さない・PC はスクロールなし・
//     カードの中の切れが無い・主要な testid（home-status・home-notice・home-notice-pos・metrics-dual・capacity・home-telop・home-digest・home-lead・home-rows）が見える。
//   - 既定は切（旧いホーム）。入にすると新しいホーム。エキスパートで足す項目（今月の電気代など）が出る・切では隠れる。
//   - 祝い: 要対応が 0 になった時に粒 12 個。10 秒に 1 回まで・最初の表示・設定を切った時・控えめでは出ない。
//   - 画面が隠れたら動く CSS アニメーションがゼロになる（data-paused）。控えめでは繰り返しの動きが無い。
//   - 開いて 1 分の間に呼ぶ API は要約＋グラフの種だけ（旧い個別の取得を呼ばない）。
// 根拠: docs/design-home-redesign.md 2・3・4・5.3・6・7 章（利用者の決定 2026-12-01）。API は要約とメトリクスを模擬（実体は home-summary-calls.spec.ts）。
//   画面写真: SHOTS_DIR を指定すると、見本 docs/ui-mock-home/shots と同じ組をそこへ撮る（コミットしない）。
import { expect, test, type Page } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";
import { attentionItems, mockNewHome, presetNewHome } from "./support/new-home-mock";

const SHOTS = process.env.SHOTS_DIR;
const open = async (page: Page, w: number, h: number, scheme: "light" | "dark", o: Parameters<typeof presetNewHome>[1] = {}, summary = {}) => {
  await page.setViewportSize({ width: w, height: h });
  await page.emulateMedia({ colorScheme: scheme });
  await presetNewHome(page, { theme: scheme, ...o });
  const mock = await mockNewHome(page, summary);
  await page.goto("/");
  await expect(page.getByTestId("home-status")).toBeVisible();
  await expect(page.getByTestId("home-grid")).toBeVisible();
  await page.waitForTimeout(900);          // カードが入り切る（520ms + 45ms × 6）
  return mock;
};

const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth && !!document.querySelector("[data-new-home], [data-testid=new-home]"));
/** カードの中の切れ: 中身が入れ物をはみ出している子が無い（カードは overflow: hidden なので、はみ出す＝切れる）。 */
const clipped = (page: Page) => page.evaluate(() => {
  const out: string[] = [];
  for (const card of document.querySelectorAll<HTMLElement>(".hm-card")) {
    const box = card.getBoundingClientRect();
    if (card.scrollHeight > card.clientHeight + 1 || card.scrollWidth > card.clientWidth + 1) out.push(`${card.dataset.testid}: scroll ${card.scrollWidth}x${card.scrollHeight} > ${card.clientWidth}x${card.clientHeight}`);
    for (const el of card.querySelectorAll<HTMLElement>("*")) {
      if (el.closest(".hm-burst")) continue;
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0 || getComputedStyle(el).position === "absolute") continue;
      if (r.bottom > box.bottom + 1 || r.right > box.right + 1) out.push(`${card.dataset.testid}: ${el.className.toString().slice(0, 30)} は入れ物の外（${Math.round(r.bottom - box.bottom)}px 下）`);
    }
  }
  return out.slice(0, 6);
});
/** 文字が `…` で省略されていない（切れていない）ことを、数字の入る要素について確かめる。 */
const truncatedNumbers = (page: Page) => page.evaluate(() =>
  [...document.querySelectorAll<HTMLElement>(".hm .num")].filter((el) => el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).overflow !== "visible").map((el) => el.textContent?.slice(0, 20)));

/** 窓へ戻った時の取り直し（TanStack Query は visibilitychange を見る。要約が 2 秒より古ければ取り直す）。 */
const refocus = async (page: Page) => { await page.waitForTimeout(2200); await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange"))); };
const SIZES = [[320, 700], [390, 844], [1280, 720], [1440, 900]] as const;
for (const [w, h] of SIZES) for (const scheme of ["light", "dark"] as const) for (const expert of [false, true]) {
  test(`新しいホーム ${w}x${h} ${scheme} エキスパート${expert ? "入" : "切"}（動き: 控えめ）`, async ({ page, context }) => {
    test.skip(!hasSession(), "E2E credentials required");
    await establishSession(page, context);
    await open(page, w, h, scheme, { expert, motion: "calm" });
    expect(await noOverflow(page)).toBe(true);
    for (const id of ["home-status", "home-gpu", "home-system", "home-attention", "home-activity", "home-news", "home-launch"]) await expect(page.getByTestId(id)).toBeVisible();
    await expect(page.getByTestId("home-notice")).toBeVisible();
    await expect(page.getByTestId("home-notice-pos")).toHaveText("2");
    await expect(page.getByTestId("metrics-dual")).toBeVisible();
    await expect(page.getByTestId("capacity")).toContainText("52 / 128 GB");
    await expect(page.getByTestId("home-telop")).toBeVisible();
    await expect(page.getByTestId("home-digest")).toBeVisible();
    await expect(page.getByTestId("home-lead")).toBeVisible();
    await expect(page.getByTestId("home-rows")).toBeVisible();
    await expect(page.getByTestId("home-month-cost")).toHaveCount(expert ? 1 : 0);   // 今月の電気代はエキスパートだけ
    await expect(page.getByText("実行中のアプリ")).toHaveCount(0);                    // 実行中アプリの一覧はホームに出さない
    if (w >= 1280) {
      const s = await page.getByTestId("home-grid").evaluate((el) => { const m = el.closest("[data-shell-main]")!; return [m.scrollHeight, m.clientHeight]; });
      expect(s[0], `スクロールなし（${s}）`).toBeLessThanOrEqual(s[1]);
      expect(await page.getByTestId("home-grid").evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(" ").length)).toBe(12);
    }
    expect(await clipped(page)).toEqual([]);
    expect(await truncatedNumbers(page)).toEqual([]);
    if (w === 390) {
      // 最初の 1 画面: 状態 → 要対応 → GPU → システムの順
      const tops = await Promise.all(["home-status", "home-attention", "home-gpu", "home-system"].map((id) => page.getByTestId(id).evaluate((el) => el.getBoundingClientRect().top)));
      expect([...tops].sort((a, b) => a - b)).toEqual(tops);
      expect(await page.getByTestId("home-gpu").evaluate((el) => el.getBoundingClientRect().bottom)).toBeLessThan(h);
    }
    if (SHOTS && motionShot(w, scheme, expert)) await page.screenshot({ path: `${SHOTS}/${motionShot(w, scheme, expert)}.png` });
  });
}
function motionShot(w: number, scheme: string, expert: boolean): string | null {
  if (w === 1440) return expert ? (scheme === "dark" ? "pc-1440-dark-expert" : null) : `pc-1440-${scheme}`;
  if (expert) return null;
  return w === 1280 ? (scheme === "light" ? "pc-1280x720-light" : "pc-1280x720-dark") : w === 390 ? `iphone-390-${scheme}` : `iphone-320-${scheme}`;
}

test("新しいホーム: 要対応が無い時の写真（1440 ライト・iPhone 390 ダーク）", async ({ page, context }) => {
  test.skip(!hasSession() || !SHOTS, "E2E credentials / SHOTS_DIR required");
  await establishSession(page, context);
  await open(page, 1440, 900, "light", { motion: "calm" }, { attention: [] });
  await expect(page.getByTestId("home-attention-empty")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/pc-1440-light-ok.png` });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.evaluate(() => { localStorage.setItem("cd-theme", "dark"); });
  await page.reload();
  await expect(page.getByTestId("home-status")).toBeVisible();
  await page.waitForTimeout(900);
  await expect(page.getByTestId("home-attention")).toBeHidden();      // 要対応が無ければ iPhone では場所を取らない
  await page.screenshot({ path: `${SHOTS}/iphone-390-dark-ok.png` });
});

test("新しいホーム: 動きを出す設定（いつも動かす）でも 1280×720 でスクロールなし・切れなし", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  await establishSession(page, context);
  await open(page, 1280, 720, "light", { motion: "full" });
  expect(await clipped(page)).toEqual([]);
  const s = await page.getByTestId("home-grid").evaluate((el) => { const m = el.closest("[data-shell-main]")!; return [m.scrollHeight, m.clientHeight]; });
  expect(s[0]).toBeLessThanOrEqual(s[1]);
  await open(page, 1440, 900, "dark", { motion: "full" });
  const t = await page.getByTestId("home-grid").evaluate((el) => { const m = el.closest("[data-shell-main]")!; return [m.scrollHeight, m.clientHeight]; });
  expect(t[0]).toBeLessThanOrEqual(t[1]);
});

test("新しいホーム: 既定は切（旧いホーム）。設定で入にすると新しいホーム・祝いの切り替えがある", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  await page.setViewportSize({ width: 1280, height: 900 });
  await establishSession(page, context);
  await mockNewHome(page);
  await page.goto("/");
  await expect(page.getByRole("region", { name: "システムサマリー" })).toBeVisible();
  await expect(page.getByTestId("new-home")).toHaveCount(0);
  await page.goto("/settings/appearance");
  const sw = page.getByTestId("new-home-switch");
  await expect(sw).not.toBeChecked();
  await expect(page.getByTestId("home-celebrate-switch")).toBeChecked();      // 祝いは既定で入
  await sw.check();
  await page.goto("/");
  await expect(page.getByTestId("new-home")).toBeVisible();
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("cd-ux-prefs-v1")!).newHome)).toBe(true);
});

test("新しいホーム: 要対応が 0 になると祝い（粒 12 個）。10 秒に 1 回まで・最初の表示では出ない", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  await establishSession(page, context);
  const mock = await open(page, 1280, 720, "light", { motion: "full" });
  // 粒が出た時刻を全部記録する（10 秒に 1 回までの決まりを、間隔で確かめる）
  await page.evaluate(() => { const w = window as unknown as { __b: number[] }; w.__b = [];
    new MutationObserver(() => { if (document.querySelectorAll(".hm-burst i").length === 12) w.__b.push(Date.now()); }).observe(document.querySelector(".hm-burst")!, { childList: true }); });
  expect(await page.getByTestId("home-burst").locator("i").count()).toBe(0);              // 最初の表示では出ない
  await expect(page.getByTestId("home-status-head")).toHaveText("要対応 2 件");
  mock.set({ attention: [] });
  await refocus(page);                    // 窓へ戻った時の取り直し
  await expect(page.getByTestId("home-status-head")).toHaveText("すべて順調", { timeout: 10_000 });
  await expect(page.getByTestId("home-burst")).toHaveAttribute("data-count", "12");
  expect(await page.getByTestId("home-burst").locator("i").count()).toBe(12);
  await expect(page.getByTestId("home-attention-empty")).toBeVisible();
  // 10 秒以内にもう一度 > 0 → 0 でも出ない
  await page.waitForTimeout(1300);
  mock.set({ attention: attentionItems });
  await refocus(page);
  await expect(page.getByTestId("home-status-head")).toHaveText("要対応 2 件", { timeout: 10_000 });
  mock.set({ attention: [] });
  await refocus(page);
  await expect(page.getByTestId("home-status-head")).toHaveText("すべて順調", { timeout: 10_000 });
  await page.waitForTimeout(300);
  const times = await page.evaluate(() => (window as unknown as { __b: number[] }).__b);
  expect(times.length).toBeGreaterThanOrEqual(1);
  for (let i = 1; i < times.length; i++) expect(times[i] - times[i - 1], `粒の間隔 ${times}`).toBeGreaterThanOrEqual(10_000);
});

for (const [name, opt] of [["設定で祝いを切る", { celebrate: false, motion: "full" }], ["動きが控えめ", { celebrate: true, motion: "calm" }]] as const) {
  test(`新しいホーム: ${name}と祝いは出ない`, async ({ page, context }) => {
    test.skip(!hasSession(), "E2E credentials required");
    await establishSession(page, context);
    const mock = await open(page, 1280, 720, "light", opt);
    mock.set({ attention: [] });
    await refocus(page);
    await expect(page.getByTestId("home-status-head")).toHaveText("すべて順調", { timeout: 10_000 });
    await page.waitForTimeout(400);
    expect(await page.getByTestId("home-burst").locator("i").count()).toBe(0);
  });
}

/** 繰り返し（無限）の動きで、いま動いているもの（1 回で終わる流れ・遷移は数えない）。 */
const running = (page: Page) => page.evaluate(() => document.getAnimations().filter((a) => a.playState === "running"
  && a.effect?.getTiming().iterations === Infinity
  && (a.effect as KeyframeEffect | null)?.target instanceof Element && ((a.effect as KeyframeEffect).target as Element).closest(".hm")).length);
const setHidden = (page: Page, hidden: boolean) => page.evaluate((h) => {
  Object.defineProperty(document, "hidden", { configurable: true, get: () => h });
  document.dispatchEvent(new Event("visibilitychange"));
}, hidden);

test("新しいホーム: 画面が隠れたら動きが止まり、戻ると再開する／控えめでは繰り返しの動きが無い", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  await establishSession(page, context);
  await open(page, 1280, 720, "light", { motion: "full" });
  const before = await running(page);
  expect(before, "繰り返しの動き（脈・棒・光・ファン）が動いている").toBeGreaterThan(5);
  await setHidden(page, true);
  await expect(page.getByTestId("new-home")).toHaveAttribute("data-paused", "1");
  const left = await page.evaluate(() => document.getAnimations().filter((a) => a.playState === "running" && a.effect?.getTiming().iterations === Infinity
    && (a.effect as KeyframeEffect | null)?.target instanceof Element && ((a.effect as KeyframeEffect).target as Element).closest(".hm"))
    .map((a) => `${a.constructor.name}:${((a.effect as KeyframeEffect).target as Element).className.toString().slice(0, 40)}`));
  expect(left, "隠れている間に動いているもの").toEqual([]);
  await setHidden(page, false);
  await expect(page.getByTestId("new-home")).toHaveAttribute("data-paused", "0");
  expect(await running(page)).toBeGreaterThan(5);
  // 隠れている間は数字を数える rAF も使わない
  await setHidden(page, true);
  const frames = await page.evaluate(() => new Promise<number>((resolve) => { let n = 0; const orig = window.requestAnimationFrame; window.requestAnimationFrame = ((cb: FrameRequestCallback) => { n++; return orig(cb); }) as typeof orig; setTimeout(() => resolve(n), 2500); }));
  expect(frames, "隠れている間の rAF").toBeLessThanOrEqual(2);
  await setHidden(page, false);

});

test("新しいホーム: 見えていないカード（iPhone の画面の外）は繰り返しの動きを止める", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  await establishSession(page, context);
  await open(page, 390, 844, "light", { motion: "full" });
  await expect(page.getByTestId("home-news")).toHaveAttribute("data-inview", "0");
  await expect(page.getByTestId("home-gpu")).toHaveAttribute("data-inview", "1");
  expect(await page.getByTestId("home-news").evaluate((el) => el.getAnimations({ subtree: true }).filter((a) => a.playState === "running" && a.effect?.getTiming().iterations === Infinity).length)).toBe(0);
  await page.getByTestId("home-news").scrollIntoViewIfNeeded();
  await expect(page.getByTestId("home-news")).toHaveAttribute("data-inview", "1");
});

test("新しいホーム: 要対応が溢れたら「ほか n 件」・エキスパートで閉じるボタン", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  await establishSession(page, context);
  const many = Array.from({ length: 6 }, (_, i) => ({ key: `alert:${i}`, level: "warning", title: `警報 ${i}`, message: "しきい値を超えました", to: "/settings", at: i }));
  await open(page, 1280, 720, "light", { motion: "calm", expert: true }, { attention: many });
  await expect(page.getByTestId("home-notice-pos")).toHaveText("6");
  await expect(page.getByTestId("home-attention-more")).toContainText("ほか");
  expect(await clipped(page)).toEqual([]);
  await expect(page.getByRole("button", { name: /を閉じる/ }).first()).toBeVisible();
});

test("新しいホーム: 開いて 1 分の間に呼ぶ API は要約＋グラフの種だけ（旧い個別の取得を呼ばない）", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1280, height: 900 });
  await establishSession(page, context);
  await presetNewHome(page, { motion: "calm" });
  await page.clock.install();
  const calls: string[] = [];
  page.on("request", (req) => { const u = new URL(req.url()); if (u.pathname.startsWith("/api/v1/")) calls.push(`${req.method()} ${u.pathname.slice(7)}${u.search}`); });
  await page.goto("/");
  await expect(page.getByTestId("home-status")).toBeVisible();
  await expect.poll(() => calls.filter((c) => c === "GET /home/summary").length).toBeGreaterThan(0);
  await page.waitForTimeout(800);
  const opened = [...calls];
  calls.length = 0;
  for (let i = 0; i < 12; i++) { await page.clock.runFor(5_000); await page.waitForTimeout(120); }
  const summary = calls.filter((c) => c === "GET /home/summary");
  expect(summary.length, calls.join(" | ")).toBeGreaterThanOrEqual(3);
  expect(summary.length).toBeLessThanOrEqual(5);
  const others = calls.filter((c) => c !== "GET /home/summary" && c !== "POST /diagnostics/client" && c !== "GET /system/approvals");
  expect(others, others.join(" | ")).toEqual([]);
  const legacy = [/\/models\/llama\/capacity/, /\/models\/cloud-summary/, /\/jobs\?/, /\/home-notices$/, /\/alert-events/, /\/apps$/, /\/system\/overview/, /\/news\/items/, /\/news\/digests/, /\/news\/settings/, /\/news\/prefs/, /\/news\/channels/];
  for (const re of legacy) expect(opened.concat(calls).filter((c) => re.test(c)), `旧い取得 ${re}`).toEqual([]);
  expect(opened.filter((c) => c.includes("/system/metrics/history")).length).toBeLessThanOrEqual(1);
});

test("新しいホーム: 動きが控えめなら繰り返しの動きが無い（テロップ・小さな明滅を除く）", async ({ page, context }) => {
  test.skip(!hasSession(), "E2E credentials required");
  await establishSession(page, context);
  await open(page, 1280, 720, "light", { motion: "calm" });
  await expect(page.getByTestId("home-status")).toBeVisible();
  await page.waitForTimeout(900);
  expect(await page.evaluate(() => document.documentElement.dataset.motion)).toBe("reduce");
  const infinite = await page.evaluate(() => document.getAnimations().filter((a) => {
    const t = a.effect?.getTiming(); const el = (a.effect as KeyframeEffect | null)?.target as Element | null;
    return t?.iterations === Infinity && el?.closest(".hm") && !el.closest(".nw") && !el.closest(".cd-calm") && !el.classList.contains("cd-calm");
  }).map((a) => ((a.effect as KeyframeEffect).target as Element).className.toString()));
  expect(infinite, "控えめでは繰り返しの動きが無い（テロップ・小さな明滅を除く）").toEqual([]);
});
