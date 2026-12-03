import fs from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";
import { annotate, citationMatches, highlightParts, numberMatches, parseCitationIds, textFragmentUrl } from "../src/features/knowledge/citations";

/** 出典の印（[R12]）・数値の根拠の印（?）。
 *  目的（利用者 2026-12-03「数値などに引用マークをつけてタップすると移動できるように」「エビデンスの確認と紐付けデータの保存は重要」）:
 *  - 解析（画面なしの単体）: [R1]・[R1, R3]・全角［R1］・数値＋単位・根拠なしの印・Text Fragment（守る資料には付けない）。
 *  - 画面（調査の詳細。チャットの回答も同じ部品）: 印を押す → 小窓（種類・抜き書きの数値を強調）→ 「出典へ移動」で Text Fragment つきの新しいタブ・
 *    「一覧の項目へ」で一覧の項目を強調。根拠のない数値の「?」を押すと根拠なしの説明。320px と 1280px で横にはみ出さない。
 *  対象: feature:knowledge, file:frontend/src/features/knowledge/CitationMarks.tsx, file:frontend/src/features/knowledge/citations.ts */

const all = () => true;

test("解析: 出典の印は半角・全角・複数番号を読む", () => {
  expect(parseCitationIds("R1, R3")).toEqual(["R1", "R3"]);
  expect(parseCitationIds("R1, 3")).toEqual(["R1", "R3"]);
  expect(citationMatches("損失は 3.2 dB［R12］です。[R1, R3]").map((m) => m.ids)).toEqual([["R12"], ["R1", "R3"]]);
  expect(citationMatches("配列 a[0] と [1]").length).toBe(0);
});

test("解析: 数値は数＋単位だけ（年・番号は数えない）", () => {
  const found = (t: string) => numberMatches(t).map((n) => n.text);
  expect(found("効率は 80% で、損失 3.2 dB、幅 5 µm、価格 1,200 円、2.4 GHz。")).toEqual(["80%", "3.2 dB", "5 µm", "1,200 円", "2.4 GHz"]);
  expect(found("2026 年に 3 つの案。第 2 章。R1 と A4")).toEqual([]);
});

test("解析: 印のある文の数値は印が根拠、無い文は根拠なしの印、結び付きがあればその根拠", () => {
  const known = (id: string) => ["R1", "R3"].includes(id);
  const a = annotate("損失は 3.2 dB です[R1]。幅は 5 µm です。", { numbers: true, known });
  expect(a.filter((s) => s.t === "cite").length).toBe(1);
  expect(a.filter((s) => s.t === "nocite").map((s) => (s as { num: string }).num)).toEqual(["5 µm"]);
  const cite = a.find((s) => s.t === "cite") as { near: string[] };
  expect(cite.near).toEqual(["3.2 dB"]);
  const b = annotate("幅は 5 µm です。", { numbers: true, known, fallbackIds: ["R3"] });
  expect(b.find((s) => s.t === "cite")).toMatchObject({ ids: ["R3"], near: ["5 µm"] });
  // 句点の後ろに付いた印も、前の文の根拠
  expect(annotate("損失は 3.2 dB です。[R1]", { numbers: true, known }).some((s) => s.t === "nocite")).toBe(false);
  // 引けない番号の印は文字のまま
  expect(annotate("x [R99]", { numbers: true, known }).every((s) => s.t === "text")).toBe(true);
  expect(annotate("幅は 5 µm", { numbers: false, known }).every((s) => s.t === "text")).toBe(true);
  void all;
});

test("解析: 抜き書きの該当の数値を強調・Text Fragment は公開の Web にだけ", () => {
  expect(highlightParts("効率は 80 % から 5 mm で下がる", ["5 mm"]).filter((p) => p.hit).map((p) => p.s)).toEqual(["5 mm"]);
  const web = { id: "R1", title: "t", kind: "web" as const, url: "https://example.com/a", excerpt: "位置ずれが 5 mm を超えると効率が下がる" };
  expect(textFragmentUrl(web, ["5 mm"])).toContain("#:~:text=");
  expect(textFragmentUrl({ ...web, protectedDoc: true }, ["5 mm"])).toBe("https://example.com/a");
  expect(textFragmentUrl({ ...web, kind: "patent" }, ["5 mm"])).toBe("https://example.com/a");
  expect(textFragmentUrl({ ...web, url: undefined }, [])).toBeNull();
});

const PAGE = "ワイヤレス給電の効率は、コイルの位置ずれが 5 mm を超えると 80 パーセントから急に下がる。光学センサで位置を合わせると、ずれを 1 mm 以内に抑えられる。";
for (const width of [1280, 320]) {
  test(`出典の印: 押す → 小窓 → 出典へ移動・一覧の項目へ・根拠なしの ?（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 320 ? 700 : 900 });
    await establishSession(page, context);
    const res = await page.request.post("/api/v1/knowledge/research", {
      headers: { "X-Requested-With": "ControlDeck" },
      data: { question: `印の確認（${width}）`, answer: "位置ずれが 5 mm を超えると効率が下がる [R1]。センサの損失は 3 dB です。",
        evidence: [{ type: "web", label: "R1", title: "給電の効率の資料", url: `https://example.com/cite-${width}`, excerpt: PAGE.slice(0, 60), body: PAGE }] },
    });
    expect(res.status()).toBe(201);
    await page.goto("/knowledge?tab=collections&cat=research");
    await page.getByRole("button", { name: new RegExp(`印の確認（${width}）`) }).first().click();
    const answer = page.getByTestId("research-answer");
    const mark = answer.getByTestId("cite-mark").first();
    await expect(mark).toHaveAttribute("aria-label", "出典 R1");
    const box = await mark.boundingBox();
    expect(box!.width).toBeGreaterThanOrEqual(24);
    expect(box!.height).toBeGreaterThanOrEqual(24);
    const shot = process.env.CITE_SHOT_DIR;
    if (shot) fs.mkdirSync(shot, { recursive: true });
    if (shot) await page.screenshot({ path: path.join(shot, `cite-answer-${width}.png`) });
    await mark.click();
    const card = page.getByTestId("cite-card");
    await expect(card.getByTestId("cite-kind")).toHaveText("Web");
    await expect(card).toContainText("給電の効率の資料");
    await expect(card.getByTestId("cite-excerpt").locator("mark").first()).toContainText("5 mm");
    if (shot) await page.screenshot({ path: path.join(shot, `cite-sheet-${width}.png`) });
    // 知識の資料になっている根拠は、資料の画面の該当箇所（抜き書きに印）へ（Web の Text Fragment は解析の試験と、資料の無い出典で）
    await card.getByTestId("cite-go").click();
    await expect(page.getByTestId("cite-sheet")).toHaveCount(0);
    await expect(page.getByTestId("doc-focus-body").locator("mark")).toContainText("ワイヤレス給電の効率は");
    if (shot) await page.screenshot({ path: path.join(shot, `cite-doc-${width}.png`) });
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("doc-focus-body")).toHaveCount(0);
    await mark.click();
    await page.getByTestId("cite-list").click();
    await expect(page.locator('[data-cite-id="R1"]')).toHaveClass(/cite-flash/);
    await answer.getByTestId("nocite-mark").first().click();
    await expect(page.getByTestId("cite-none")).toContainText("3 dB");
    if (shot) await page.screenshot({ path: path.join(shot, `cite-none-${width}.png`) });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  });
}
