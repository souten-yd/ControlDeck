import fs from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

/** 調査と根拠（Knowledge › 資料 › 調査）: 調査を入れる → 一覧に出る → 詳細で答え・主張ごとの根拠・根拠の資料 → 根拠の資料から「この資料を根拠にした調査」。
 *
 *  目的（利用者 2026-12-02「AI アシスタントなどでも調査した結果は、その根拠となる資料含めてデータベースに格納し、根拠資料として参照できるように」）:
 *  - 入れ方は本物の API（POST /knowledge/research。AI アシスタントの会話の終わり・MCP の research_save も同じ関数）。差し替えなし。
 *  - 一覧の「調査」に問い・根拠の件数が出る。詳細は答え・主張と根拠（本文のどこに拠るか）・根拠の資料の一覧。
 *  - 根拠の資料（Web ページの文書）を開くと、逆引きで調査へ戻れる。PC 幅と 390px で横にはみ出さない。
 *  写真は環境変数 RESEARCH_PHOTO_DIR があれば撮る。
 *  対象: feature:knowledge, file:frontend/src/features/knowledge/library/ResearchView.tsx */
const PAGE = "ワイヤレス給電の効率は、コイルの位置ずれが 5 mm を超えると 80 パーセントから急に下がる。光学センサで位置を合わせると、ずれを 1 mm 以内に抑えられる。";

for (const width of [1280, 390]) {
  test(`調査: 入れる → 一覧 → 答えと根拠 → 根拠から逆引き（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 390 ? 850 : 900 });
    await establishSession(page, context);
    const res = await page.request.post("/api/v1/knowledge/research", {
      headers: { "X-Requested-With": "ControlDeck" },
      data: { question: `給電の効率は何で下がる？（${width}）`, answer: "位置ずれが 5 mm を超えると効率が下がる [R1]。光学センサで位置を合わせるとずれを抑えられる [R1]。",
        evidence: [{ type: "web", label: "R1", title: "給電の効率の資料", url: `https://example.com/wpt-${width}`, excerpt: PAGE.slice(0, 60), body: PAGE }] },
    });
    expect(res.status()).toBe(201);
    await page.goto("/knowledge?tab=collections&cat=research");
    await expect(page.getByText("調査はまだありません")).toHaveCount(0);
    const row = page.getByRole("button", { name: new RegExp(`給電の効率は何で下がる？（${width}）`) }).first();
    await expect(row).toBeVisible();
    await expect(page.getByText("根拠 1 件").first()).toBeVisible();
    const photo = process.env.RESEARCH_PHOTO_DIR;
    if (photo) { fs.mkdirSync(photo, { recursive: true }); await page.screenshot({ path: path.join(photo, `research-list-${width}.png`) }); }
    await row.click();
    const detail = page.getByTestId("research-detail");
    await expect(detail.getByText("位置ずれが 5 mm を超えると効率が下がる").first()).toBeVisible();
    await expect(page.getByTestId("research-claims")).toContainText("5 mm を超えると");        // 本文のどこに拠るか
    await expect(page.getByTestId("research-evidence")).toContainText("給電の効率の資料");
    if (photo) await page.screenshot({ path: path.join(photo, `research-detail-${width}.png`), fullPage: true });
    await page.getByTestId("research-evidence").getByRole("button", { name: /給電の効率の資料/ }).click();      // 根拠の資料（Web ページの文書）を開く
    await page.getByTestId("doc-tab-info").click();                                                          // 2026-12-04: 逆引きは「概要」の中
    await expect(page.getByTestId("cited-by")).toContainText("給電の効率は何で下がる？");
    if (photo) await page.screenshot({ path: path.join(photo, `research-source-cited-by-${width}.png`), fullPage: true });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });
}

/** 調査の自動保存の設定（deep〔既定〕・all・off の 3 択）。目的: 単純な検索まで調査に溜めず Deep Research だけを自動で残す（利用者 2026-12-05）。
 *  本物の API で切り替え、画面の選択・説明・横はみ出しなし（PC 幅と 320px）を確かめる。終わりに既定へ戻す。
 *  対象: feature:knowledge, file:frontend/src/features/knowledge/library/ResearchView.tsx */
for (const width of [1280, 320]) {
  test(`調査の自動保存: 3 択の切り替えと説明（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 320 ? 700 : 900 });
    await establishSession(page, context);
    await page.goto("/knowledge?tab=collections&cat=research");
    const box = page.getByTestId("research-auto-save");
    await expect(box).toBeVisible();
    const help = page.getByTestId("research-auto-save-help");
    const put = (mode: string) => page.waitForResponse((r) => r.url().includes("/knowledge/research/settings") && r.request().method() === "PUT" && r.ok() && r.request().postData()?.includes(mode) === true);
    try {
      for (const [label, text, mode] of [["全部", "単純な検索も含めて全部", "all"], ["残さない", "自動では残しません", "off"], ["Deep だけ", "単純な検索は残しません", "deep"]] as const) {
        const done = put(mode);
        await box.getByRole("button", { name: label }).click();
        await done;
        await expect(help).toContainText(text);
        await expect(box.getByRole("button", { name: label })).toHaveAttribute("aria-pressed", "true");
      }
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow).toBeLessThanOrEqual(0);
    } finally {
      await page.request.put("/api/v1/knowledge/research/settings", { headers: { "X-Requested-With": "ControlDeck" }, data: { auto_save_mode: "deep" } });
    }
  });
}
