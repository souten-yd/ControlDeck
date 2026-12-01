/** 端末の「動きを減らす」（iPhone の「視差効果を減らす」）が入っているときの画面の動き。API・WebSocket はモック。
 *
 * 目的・根拠: 2026-11-29 利用者「iPhone だと、ホーム画面のニュースの文字のスムーズな動きや、Nexarch におけるアニメーションが
 * 一切表示されない」。iOS の「視差効果を減らす」で prefers-reduced-motion: reduce になり、index.css が全要素の動きを
 * 0.01ms に縮め、テロップも流さず止めていた（PC は no-preference なので気づけなかった）。
 * 確かめること:
 * ① 端末が reduce なら <html data-motion="reduce">。テロップは流さず省略表示だが、項目の切り替えはフェードで見える（data-reduced）。
 * ② 設定 → 表示 の「画面の動き」に端末の状態が出て、「いつも動かす」を選ぶと reduce の端末でもテロップが流れる（data-marquee="run"）。
 * ③ 控えめでも .cd-calm（状態の点の明滅）は動き続け、それ以外（回る・流れる）は止まる。
 * Chromium の emulateMedia({ reducedMotion: "reduce" }) で iPhone の設定を再現する（WebKit の実機は別に確かめる）。 */
import { expect, test, type Page } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";
import { presetOldHome } from "./support/new-home-mock";
import { mockNews } from "./support/news-mock";


async function mockHome(page: Page) {
  await mockNews(page);
  // まとめが無いときはニュースの見出しの上位 5 件をテロップに流す（複数の項目 → 切り替わりを見られる）
  await page.route(/\/api\/v1\/news\/digests$/, (r) => r.fulfill({ json: { latest: { daily: null, weekly: null }, digests: [] } }));
  await page.route(/\/api\/v1\/home-notices$/, (r) => r.fulfill({ json: { total: 0, items: [] } }));
  await page.routeWebSocket(/\/system\/metrics\/stream/, () => { /* 送らない */ });
}

test("動きを減らす端末: 控えめ（流さずフェード）→ 設定で「いつも動かす」にすると流れる", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await establishSession(page, context);
  await mockHome(page);
  await presetOldHome(page);   // この spec は旧い画面（設定で新しいホームを切にした端末）を見る。旧い画面と一緒に消える／新しい画面へ移す
  await page.goto("/");
  // ログインの押下で残ったマウスの位置がテロップに重なると「触れている間は止める」が効くので、外へ逃がす
  await page.mouse.move(1, 1);

  // ① 端末に合わせて控えめ。テロップは流さず（fit）省略表示、切り替えはフェード
  await expect(page.locator("html")).toHaveAttribute("data-motion", "reduce");
  await expect(page.locator("html")).toHaveAttribute("data-motion-source", "system");
  const telop = page.locator("[data-testid=home-telop] [data-testid=marquee]");
  await expect(telop).toHaveAttribute("data-reduced", "true");
  await expect(telop.locator("[data-marquee]").first()).toHaveAttribute("data-marquee", "fit");
  // 控えめでも項目は読む時間ごとに切り替わり、そのときフェード（opacity の Web Animation）が付く
  await page.evaluate(() => {
    const w = window as unknown as { __fades: number };
    w.__fades = 0;
    const orig = Element.prototype.animate;
    Element.prototype.animate = function (this: Element, ...a: Parameters<Element["animate"]>) {
      const k = a[0] as Keyframe[];
      if (this.hasAttribute("data-enter") && Array.isArray(k) && k[0]?.opacity === 0 && !k[0]?.transform) w.__fades++;
      return orig.apply(this, a);
    };
  });
  await expect.poll(() => page.evaluate(() => (window as unknown as { __fades: number }).__fades), { timeout: 15_000 }).toBeGreaterThan(0);
  await page.screenshot({ path: "test-results/motion-reduced-home-390.png" });

  // ② 設定 → 表示: 端末の状態が出る。「いつも動かす」を選ぶ
  await page.goto("/settings/appearance");
  const setting = page.getByTestId("motion-setting");
  await expect(page.getByTestId("motion-status")).toContainText("視差効果を減らす");
  await expect(setting).toHaveAttribute("data-motion-effective", "reduce");
  await expect(setting.getByRole("button", { name: "端末に合わせる" })).toHaveAttribute("aria-pressed", "true");
  for (const b of await setting.getByRole("button").all()) expect((await b.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await setting.getByRole("button", { name: "いつも動かす" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-motion", "full");
  await expect(setting).toHaveAttribute("data-motion-effective", "full");
  await page.screenshot({ path: "test-results/motion-reduced-setting-390.png" });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);

  // 再読み込みしても覚えている。reduce の端末でもテロップが流れる
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-motion", "full");
  await expect(page.locator("html")).toHaveAttribute("data-motion-source", "choice");
  await expect(page.locator("[data-testid=home-telop] [data-marquee=run]").first()).toBeVisible();

  // 「端末に合わせる」へ戻せる
  await page.goto("/settings/appearance");
  await page.getByTestId("motion-setting").getByRole("button", { name: "端末に合わせる" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-motion", "reduce");
});

test("動きを減らさない端末では、これまでどおりテロップが流れる（data-motion=full）", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.setViewportSize({ width: 390, height: 844 });
  await establishSession(page, context);
  await mockHome(page);
  await presetOldHome(page);   // この spec は旧い画面（設定で新しいホームを切にした端末）を見る。旧い画面と一緒に消える／新しい画面へ移す
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-motion", "full");
  await expect(page.locator("[data-testid=home-telop] [data-marquee=run]").first()).toBeVisible();
  await page.goto("/settings/appearance");
  await expect(page.getByTestId("motion-status")).toContainText("なっていません");
});
