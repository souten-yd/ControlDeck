/** Nexarch の管制室（案 E の段 1）: 全チームを「要対応・進行中・終わった」で並べ、要対応をその場で片付ける。API はモック（架空のデータ）。
 *
 * 目的: 「チーム」のタブを管制室にし、どのチームが人を待っているかが開いてすぐ分かること。要対応の行で答える・再開する・取り込む
 * （確認つき）ができること。行を押すと詳細が開き（1280px は横に並ぶ・狭い画面は 1 画面で ← で戻る）、「…」から元の画面へ戻せること。
 * 評価: ① 3 群の並びと件数・計器（上限までの残り・金額）② その場の操作が API を呼び、行が群を移る ③ 詳細の開き方と戻り方
 * ④ ナビの印 ⑤ 元の画面へ戻す・新しい画面にする ⑥ 320／390／1280px で横にはみ出さない・押せる大きさ ⑦ エキスパートの切と入。
 * 根拠: 2026-12-04 利用者「Nexarch の機能が増えてきて、意味が分からなくなった。管制室みたいな物を」「戻せるようにして、順番にやって、
 * 比較画像を載せて」。それまではチームを 1 個の select で選ぶだけで、質問で待っているチームは 1 つずつ開かないと分からなかった。
 * 対象: feature:nexarch, file:frontend/src/features/commander/ControlRoom.tsx, file:frontend/src/features/commander/roomFlag.ts
 *
 * 撮影: NEXARCH_SHOTS=<フォルダ> を付けると、作り直す前（before）と後（after）の画面を <フォルダ>/{before,after}/<幅>-<場面>.png に残す。 */
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";
import { presetExpert, presetNexarchRoom } from "./support/expert";
import { IDS, makeWorld, mockRoom } from "./support/nexarchRoomMock";

const SHOTS = process.env.NEXARCH_SHOTS ?? "";
async function shot(page: Page, side: "before" | "after", width: number, name: string) {
  if (!SHOTS) return;
  mkdirSync(join(SHOTS, side), { recursive: true });
  await page.waitForTimeout(400);   // 入場の動きが終わってから
  await page.screenshot({ path: join(SHOTS, side, `${width}-${name}.png`), fullPage: true });
}
const noOverflow = async (page: Page) =>
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
const row = (page: Page, id: string) => page.locator(`[data-room-row="${id}"]`);

for (const [label, width, height] of [["320", 320, 900], ["390", 390, 900], ["1280", 1280, 1000]] as const) {
  test(`管制室 ${label}px: 要対応・進行中・終わったの 3 群と、その場で答える・再開・取り込む`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height });
    await establishSession(page, context);
    const world = makeWorld();
    await mockRoom(page, world, { money: true });
    await page.goto("/commander?view=team");

    const room = page.locator("[data-nexarch-room]");
    await expect(page.getByRole("button", { name: "管制室", exact: true })).toHaveAttribute("aria-pressed", "true");
    await expect(room).toHaveAttribute("data-room-layout", width >= 1280 ? "split" : "list");
    // ① 3 群: 要対応 3（質問・停止・取り込み待ち）・進行中 1・終わった 5（畳んである）
    await expect(room.locator('[data-room-group="attention"] [data-room-row]')).toHaveCount(3);
    await expect(room.locator('[data-room-group="running"] [data-room-row]')).toHaveCount(1);
    await expect(room.locator("[data-room-done-toggle]")).toContainText("5");
    await expect(room.locator('[data-room-group="done"] [data-room-row]')).toHaveCount(0);
    await expect(row(page, IDS.order).locator("[data-room-phase]")).toContainText("実装");
    await expect(row(page, IDS.order).locator("[data-room-phase]")).toContainText("2/5");
    await expect(row(page, IDS.order)).toContainText("2 人が作業中");
    await expect(row(page, IDS.order)).toContainText("$1.20");
    await expect(row(page, IDS.order)).not.toContainText("トークン");   // 細かい数はエキスパートだけ
    // 計器: 主は上限までの残り（Claude は 5 時間 62% 使用 → 残り 38%）。金額が分かる RunPod は金額も
    const gauges = room.locator("[data-room-gauges]");
    await expect(gauges.locator('[data-room-limit="claude"]')).toContainText("38%");
    await expect(gauges.locator('[data-room-limit="codex"]')).toHaveAttribute("data-room-limit-low", "1");   // 週の残り 15%
    await expect(gauges.locator("[data-room-money-runpod]")).toContainText("$0.42");
    await noOverflow(page);
    for (const b of await room.locator("[data-room-open]").all()) expect((await b.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await shot(page, "after", width, "01-room");

    // ② その場で答える: 選択肢を押すと API が呼ばれ、行が進行中へ移る
    await row(page, IDS.csv).getByRole("button", { name: "UTF-8（BOM つき）" }).click();
    await expect(page.getByText("答えました")).toBeVisible();
    expect(world.calls).toContain(`POST teams/${IDS.csv}/questions/q1/answer`);
    await expect(room.locator(`[data-room-group="running"] [data-room-row="${IDS.csv}"]`)).toBeVisible();
    // 再開
    await row(page, IDS.pdf).locator("[data-room-resume]").click();
    await expect(page.getByText("再開しました")).toBeVisible();
    expect(world.calls).toContain(`POST teams/${IDS.pdf}/leader/resume`);
    await expect(room.locator('[data-room-group="attention"] [data-room-row]')).toHaveCount(1);
    // 取り込むは確認つき（元のブランチへ入る）
    await row(page, IDS.login).locator("[data-room-land]").click();
    const dialog = page.getByRole("alertdialog").or(page.getByRole("dialog")).filter({ hasText: "取り込みますか" });
    await expect(dialog).toBeVisible();
    await shot(page, "after", width, "02-land-confirm");
    expect(world.calls).not.toContain(`POST teams/${IDS.login}/leader/land`);
    await dialog.getByRole("button", { name: "取り込む" }).click();
    await expect(page.getByText("元のブランチへ取り込みました")).toBeVisible();
    expect(world.calls).toContain(`POST teams/${IDS.login}/leader/land`);
    await expect(room.locator('[data-room-group="attention"]')).toHaveCount(0);
    await expect(room.locator("[data-room-done-toggle]")).toContainText("6");
    await room.locator("[data-room-done-toggle]").click();
    await expect(room.locator('[data-room-group="done"] [data-room-row]')).toHaveCount(6);
    await expect(row(page, "t0bb00004")).toContainText("止めた");
    await noOverflow(page);
    await shot(page, "after", width, "03-cleared-done-open");
  });

  test(`管制室 ${label}px: 行を押すと詳細が開き、戻れる。頼むと新しいチームが開く`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height });
    await establishSession(page, context);
    const world = makeWorld();
    await mockRoom(page, world);
    await page.goto("/commander?view=team");
    const room = page.locator("[data-nexarch-room]");
    await expect(room.locator("[data-room-list]")).toBeVisible();
    await expect(room.locator("[data-room-money-runpod]")).toHaveCount(0);   // RunPod を使っていなければ出さない（金額はチームの合計だけ）

    if (width >= 1280) {
      // 広い画面: 一番上（要対応）の詳細が横に開いている。一覧は残る
      await expect(room.locator(`[data-room-detail="${IDS.csv}"] [data-team-mission]`)).toBeVisible();
      await row(page, IDS.order).locator("[data-room-open]").click();
      await expect(room.locator(`[data-room-detail="${IDS.order}"] [data-team-name]`)).toHaveText("発注の速度改善");
      await expect(row(page, IDS.order)).toHaveAttribute("data-room-selected", "1");
      await expect(room.locator("[data-room-list]")).toBeVisible();
      await expect(room.locator("[data-team-back]")).toHaveCount(0);
    } else {
      // 狭い画面: 1 画面で開き、← で一覧へ戻る
      await row(page, IDS.order).locator("[data-room-open]").click();
      await expect(room).toHaveAttribute("data-room-layout", "detail");
      await expect(room.locator("[data-team-name]")).toHaveText("発注の速度改善");
      await expect(room.locator("[data-room-list]")).toHaveCount(0);
      await noOverflow(page);
      await room.locator("[data-team-back]").click();
      await expect(room.locator("[data-room-list]")).toBeVisible();
      await row(page, IDS.csv).locator("[data-room-open]").click();
    }
    await expect(page).toHaveURL(new RegExp(`team=${IDS.csv}|team=${IDS.order}`));
    // 詳細の中に、チームを選ぶ select と「新しいチームを作る頼む欄」は無い（管制室が持つ）
    await expect(room.locator("[data-room-detail]").getByLabel("チームを選ぶ")).toHaveCount(0);
    await expect(room.locator('[data-room-detail] [data-team-ask="new"]')).toHaveCount(0);
    await noOverflow(page);
    await shot(page, "after", width, "04-detail");

    // 頼む: 管制室の頼む欄は新しいチームを作り、その詳細を開く
    if (width < 1280) await room.locator("[data-team-back]").click();
    await room.getByLabel("チームリーダーに頼む").fill("入荷の検品の画面を作って");
    await room.locator("[data-room-ask-submit]").click();
    await expect(page.getByText("チームリーダーに頼みました")).toBeVisible();
    expect(world.calls).toContain("POST teams/auto");
    await expect(page).toHaveURL(/team=t0cc00001/);
    await expect(room.locator('[data-room-detail="t0cc00001"] [data-team-name]')).toHaveText("入荷の検品の画面");
    // 作業場所を選んで頼むは、エキスパートでなくても出る
    if (width < 1280) await room.locator("[data-team-back]").click();
    await room.locator("[data-room-workdir]").click();
    await expect(page.locator("[data-auto-workdir]")).toBeVisible();
  });
}

test("管制室 390px エキスパート入・ダーク: 細かい数（トークン）が出る", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.setViewportSize({ width: 390, height: 900 });
  await establishSession(page, context);
  await presetExpert(page, true);
  await mockRoom(page, makeWorld(), { money: true });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/commander?view=team");
  await page.evaluate(() => document.documentElement.classList.add("dark"));
  await expect(row(page, IDS.order)).toContainText("450,000 トークン");
  await noOverflow(page);
  await shot(page, "after", 390, "05-expert-dark");
});

test("管制室: ナビに要対応の印が出る。「…」から元の画面へ戻せて、また新しい画面にできる", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.setViewportSize({ width: 1280, height: 900 });
  await establishSession(page, context);
  await mockRoom(page, makeWorld());
  await page.goto("/commander");
  // コンソールのタブは今のまま。ナビの Nexarch に、人を待っているチームの数
  await expect(page.getByRole("button", { name: "コンソール", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("[data-nexarch-nav-badge]")).toHaveText("3");
  await page.getByRole("button", { name: "管制室", exact: true }).click();
  await expect(page.locator("[data-nexarch-room]")).toBeVisible();

  await page.getByRole("button", { name: "その他の操作" }).click();
  await page.getByRole("menuitem", { name: "元の画面に戻す" }).click();
  await expect(page.locator("[data-nexarch-room]")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "チーム", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByLabel("チームを選ぶ")).toBeVisible();          // 作り直す前の画面（select）
  expect(await page.evaluate(() => localStorage.getItem("control-deck:nexarch-room"))).toBe("0");
  await page.reload();
  await expect(page.getByLabel("チームを選ぶ")).toBeVisible();          // 覚えている

  await page.getByRole("button", { name: "その他の操作" }).click();
  await page.getByRole("menuitem", { name: "新しい画面（管制室）にする" }).click();
  await expect(page.locator("[data-nexarch-room]")).toBeVisible();
});

// 比較画像の「前」: 作り直す前の画面（切）を、同じ架空のデータで撮る。撮影のときだけ流す
for (const [width, height] of [[390, 900], [1280, 1000]] as const) {
  test(`管制室の比較画像（前）${width}px`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    test.skip(!SHOTS, "撮影のときだけ（NEXARCH_SHOTS）");
    await page.setViewportSize({ width, height });
    await establishSession(page, context);
    await presetNexarchRoom(page, false);
    await mockRoom(page, makeWorld(), { money: true });
    await page.goto("/commander?view=team");
    await expect(page.getByLabel("チームを選ぶ")).toBeVisible();
    await shot(page, "before", width, "01-room");           // 入口: select だけ。どのチームが待っているかは見えない
    await page.getByLabel("チームを選ぶ").selectOption(IDS.login);
    await expect(page.locator("[data-team-land]")).toBeVisible();
    await shot(page, "before", width, "02-land-confirm");   // 取り込むは確認なし
    await page.getByLabel("チームを選ぶ").selectOption(IDS.order);
    await expect(page.locator("[data-team-mission]")).toBeVisible();
    await shot(page, "before", width, "04-detail");
  });
}

test("管制室: 要らなくなった要対応のチームを、カードから確認つきで片付けられる（質問の行には出さない）", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await page.setViewportSize({ width: 390, height: 900 });
  await establishSession(page, context);
  const world = makeWorld();
  await mockRoom(page, world);
  await page.goto("/commander?view=team");
  const room = page.locator("[data-nexarch-room]");
  await expect(room.locator('[data-room-group="attention"] [data-room-row]')).toHaveCount(3);
  await expect(row(page, IDS.csv).locator("[data-room-tidy]")).toHaveCount(0);       // 質問は答える側（片付けは出さない）
  const tidy = row(page, IDS.pdf).locator("[data-room-tidy]");
  await expect(tidy).toBeVisible();
  expect((await tidy.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await tidy.click();
  await expect(page.getByRole("alertdialog").or(page.getByRole("dialog")).filter({ hasText: "取り消せません" })).toBeVisible();
  await page.getByRole("button", { name: "片付ける", exact: true }).click();
  await expect.poll(() => world.calls).toContain(`DELETE teams/${IDS.pdf}`);
  await expect(room.locator('[data-room-group="attention"] [data-room-row]')).toHaveCount(2);
  await noOverflow(page);
});
