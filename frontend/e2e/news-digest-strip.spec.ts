/** ニュースの画面の上の「まとめ」の帯（英語の短い名前の札: Hotline＝今朝・Weekly＝今週）と、英語の見出しの「訳す」。API は page.route でモック（外へ通信しない）。
 *  目的: ①閉じているときは 1 行の細い帯（高さ 46px 以下）に英語の名前の札だけ・古いまとめには日付が小さく・未読の点
 *       ②札を押すとその場（帯の下）に中身が広がり、もう一度押す・閉じるで畳む。開くと未読の点が消える
 *       ③中身の話題・見出しを押すと新着が絞り込まれる（従来どおり） ④英語の見出しは、訳があれば日本語で出し原文は小さく。
 *         無ければ「訳す」→日本語（手元の LLM の道の模擬）。日本語の文には訳すを出さない。
 *  根拠: 2026-12-02 利用者「上に出ている今朝のまとめと今週のまとめは、もっと高さ方向を薄くして気にならないようにして。必要なときだけ開く感じにしたい。
 *       各自英語で題名を短くつけて。Hotline とかそんなの」「英語文の翻訳とか要約とかはできないか」。
 *  撮影: test-results/news-strip-{closed,open,translated}-{390,320,1280}[-dark].png（NEWS_SHOTS_DIR があればそこにも写す）。 */
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { establishSession, hasSession } from "./support/session";
import { mockNews } from "./support/news-mock";

const SHOTS = process.env.NEWS_SHOTS_DIR;
async function shot(page: Page, name: string) {
  await page.screenshot({ path: `test-results/${name}.png` });
  if (SHOTS) { mkdirSync(SHOTS, { recursive: true }); await page.screenshot({ path: `${SHOTS}/${name}.png` }); }
}
const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);

async function setup(page: Page, context: BrowserContext, width: number, height: number, scheme: "light" | "dark") {
  await page.setViewportSize({ width, height });
  await page.emulateMedia({ colorScheme: scheme });
  const mocks = await mockNews(page);
  const topicRequests: string[] = [];
  page.on("request", (r) => { const t = new URL(r.url()).searchParams.get("topic"); if (r.url().includes("/news/items") && t) topicRequests.push(t); });
  await context.route(/^https:\/\/example\.com\//, (r) => r.abort());       // 出典のリンク（別タブ）は外へ出さない
  await establishSession(page, context);
  await page.goto("/news");
  return { ...mocks, topicRequests };
}

for (const [width, height] of [[390, 844], [320, 700], [1280, 900]] as const) {
  for (const scheme of ["light", "dark"] as const) {
    test(`ニュース: まとめの帯は 1 行・英語の名前・押すと開く（${width}px・${scheme}）`, async ({ page, context }) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      await setup(page, context, width, height, scheme);
      const sfx = `${width}${scheme === "dark" ? "-dark" : ""}`;
      const strip = page.getByTestId("digests");
      const daily = page.getByTestId("digest-chip-daily"), weekly = page.getByTestId("digest-chip-weekly");
      await expect(daily).toBeVisible();
      // ① 1 行の細い帯。札は英語の名前。今日でない週のまとめには日付が小さく付く。未読の点がある
      const box = (await strip.boundingBox())!;
      expect(box.height).toBeLessThanOrEqual(46);
      const a = (await daily.boundingBox())!, b = (await weekly.boundingBox())!;
      expect(Math.abs(a.y - b.y)).toBeLessThan(2);
      await expect(daily).toContainText("Hotline");
      await expect(weekly).toContainText("Weekly");
      await expect(weekly.getByTestId("digest-old")).toHaveText("11-23");
      await expect(daily.getByTestId("digest-old")).toHaveCount(0);
      await expect(daily).toHaveAttribute("data-unread", "true");
      await expect(page.getByTestId("digest-daily")).toHaveCount(0);       // 閉じている間は中身を出さない
      await expect(page.getByRole("tablist", { name: "まとめの切り替え" })).toHaveCount(0);
      expect(await noOverflow(page)).toBe(true);
      await shot(page, `news-strip-closed-${sfx}`);

      // ② 押すとその場（帯の下）に広がる。開くと未読の点は消える。もう一度押すと畳む
      await daily.click();
      const panel = page.getByTestId("digest-daily");
      await expect(panel).toBeVisible();
      await expect(panel.getByTestId("digest-three")).toContainText("今日の 3 行");
      await expect(daily).toHaveAttribute("aria-expanded", "true");
      await expect(daily).not.toHaveAttribute("data-unread", "true");
      const p = (await panel.boundingBox())!, s2 = (await strip.boundingBox())!;
      expect(p.y).toBeGreaterThanOrEqual(box.y + 30);
      expect(p.x + p.width).toBeLessThanOrEqual(s2.x + s2.width + 1);
      expect(await noOverflow(page)).toBe(true);
      await shot(page, `news-strip-open-${sfx}`);
      await page.getByTestId("digest-chip-weekly").click();      // 1 つずつ開く
      await expect(page.getByTestId("digest-weekly")).toBeVisible();
      await expect(page.getByTestId("digest-daily")).toHaveCount(0);
      await page.getByTestId("digest-close").click();
      await expect(page.getByTestId("digest-weekly")).toHaveCount(0);
      expect((await strip.boundingBox())!.height).toBeLessThanOrEqual(46);
    });
  }
}

test("ニュース: まとめの英語の見出しは訳があれば日本語で出し、無ければ「訳す」で訳せる（390px）", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  const { translateCalls } = await setup(page, context, 390, 844, "light");
  await page.getByTestId("digest-chip-weekly").click();
  const body = page.getByTestId("digest-weekly").getByTestId("digest-body");
  // 訳（覚え・Noesis）があるものは自動で日本語。原文は小さく添える。引き当ては LLM を呼ばない（lookup_only）
  await expect(body).toContainText("訳済み: Cached English head");
  await expect(body.getByTestId("tr-orig")).toContainText("Cached English headline about llama.cpp");
  expect(translateCalls.length).toBeGreaterThan(0);
  expect(translateCalls.every((c) => c.lookup)).toBe(true);
  // 訳が無い英語の見出しは原文のまま。まとめて「訳す」
  await expect(body).toContainText("Phison Wants to Put RAM");
  await page.getByTestId("digest-translate").click();
  await expect(body).toContainText("訳: Phison Wants to Put RAM");
  await expect(body.getByTestId("digest-translate")).toHaveCount(0);
  expect(translateCalls.some((c) => !c.lookup)).toBe(true);
  // 日本語の文は訳さない（要求にも載らない）
  expect(translateCalls.flatMap((c) => c.texts).some((t) => /[ぁ-ん]/.test(t))).toBe(false);
  expect(await noOverflow(page)).toBe(true);
  await shot(page, "news-strip-translated-390");
});

test("ニュース: 話題・見出しを押すと新着が絞り込まれる（まとめの帯から・390px）", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  const { topicRequests } = await setup(page, context, 390, 844, "light");
  await page.getByTestId("digest-chip-daily").click();
  const daily = page.getByTestId("digest-daily");
  const links = daily.getByTestId("digest-topic-link");
  await expect(links.first()).toBeVisible();
  expect(await links.allTextContents()).toEqual(expect.arrayContaining(["Qwen", "GGUF", "llama.cpp"]));
  await links.filter({ hasText: "Qwen" }).first().click();
  await expect(page.getByRole("heading", { name: "話題「Qwen」" })).toBeVisible();
  expect(topicRequests).toContain("Qwen");
  await expect(page.getByTestId("digests")).toHaveCount(0);       // 絞り込みの画面ではまとめは出ない
  await page.getByRole("tab", { name: "今日" }).click();
  await page.getByTestId("digest-chip-daily").click();
  await page.getByTestId("digest-daily").getByTestId("digest-heading-link").click();
  await expect(page.getByRole("button", { name: /CH 01/ }).first()).toHaveAttribute("aria-pressed", "true");
});

test("ニュース: 動きを減らす設定でも札は開閉できる（390px）", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await setup(page, context, 390, 844, "light");
  await page.getByTestId("digest-chip-daily").click();
  await expect(page.getByTestId("digest-daily")).toBeVisible();
  await page.getByTestId("digest-chip-daily").click();
  await expect(page.getByTestId("digest-daily")).toHaveCount(0);
});
