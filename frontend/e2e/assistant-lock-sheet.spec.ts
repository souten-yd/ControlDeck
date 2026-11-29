/**
 * 目的: AI アシスタントの「会話に鍵をかける」シート（鍵の入口の 1 つの関所）と、鍵まわりの小さな印を守る。
 * 鍵のボタンを押してもその場では鍵をかけず、シートが開く（図が 2 つ・やめるは何も変えない）／
 * 「金庫で続ける」は fork に confidential:true を送り、元の会話の confidential API を呼ばずに写しへ移る／金庫の上に帯が出て「元の会話へ」で戻れる／
 * 「この会話に鍵をかける」は confidential API を呼ぶ（帯は出るが戻る先は無い）／新しい会話は写す元が無いので 1 択／
 * 鍵のない会話で外した守る資料の件数（meta の protected_hidden）の印が、最新の回答にだけ・件数が前より増えたときだけ 1 行で出て、同じシートを開く／
 * 自動で鍵がかかった回（meta の auto_confidential）の 1 行の札／鍵をかけた会話では回答ごとの「外部への調査は止めています」を出さない（帯が言う）／
 * ＋のメニューに別の切り替えは無い／「全範囲」「公開範囲」の語を画面に出さない／320px と 1280px・ライトとダークで横にはみ出さない。
 * 根拠: 2026-11-29 利用者「不用意に会話のロックを防ぐ仕組みを作って」「ワーニング表示がしつこいので簡潔に」
 * 「保護機能（鍵マーク）が元からあるので、それを使えばよい。別に作る必要はない」。
 * API は page.route で差し替える（LLM を動かさない）。撮影: E2E_SHOT_DIR（無ければ playwright の出力先）。
 */
import { expect, test } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

const msg = (id: string, role: string, content: string, meta: object = {}) => ({
  id, role, content, thinking: "", status: "completed", job_id: null, model: "", error: "", meta, created_at: "2026-11-29T00:00:00Z" });
const TALK = [msg("u0", "user", "軸受の種類を教えて"), msg("a0", "assistant", "玉軸受・ころ軸受などがあります。", { protected_hidden: 1 }),
  msg("u1", "user", "軸受の予圧の決め方を、うちの規格も踏まえて整理して"),
  msg("a1", "assistant", "公開されている資料の範囲では、予圧は剛性と寿命の釣り合いで決めます。", { protected_hidden: 3 })];
// 件数が前の回答より増えていない会話（印を出さない）
const QUIET = [...TALK, msg("u2", "user", "寿命の式は？"), msg("a2", "assistant", "基本定格寿命は L10 で表します。", { protected_hidden: 3 })];

for (const [label, width, height] of [["pc-1280", 1280, 800], ["mobile-320", 320, 700]] as const) {
  for (const scheme of ["light", "dark"] as const) {
    test(`lock sheet: vault, lock, hidden mark, auto lock (${label}, ${scheme})`, async ({ page, context }, testInfo) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      const shot = async (name: string) => {
        const dir = process.env.E2E_SHOT_DIR || testInfo.outputDir;
        await page.screenshot({ path: `${dir}/lock-sheet-${label}-${scheme}-${name}.png` });
      };
      const noOverflow = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height });
      await establishSession(page, context);

      const calls: string[] = [];
      let forkBody: Record<string, unknown> | null = null;
      let locked = false;
      await page.route(/\/api\/v1\/chat\/conversations\/cvs\/messages$/, (route) => route.fulfill({ json: {
        conversation: { id: "cvs", title: "軸受の予圧", confidential: locked }, messages: TALK } }));
      await page.route(/\/api\/v1\/chat\/conversations\/cvq\/messages$/, (route) => route.fulfill({ json: {
        conversation: { id: "cvq", title: "軸受の寿命", confidential: false }, messages: QUIET } }));
      await page.route(/\/api\/v1\/chat\/conversations\/cvv\/messages$/, (route) => route.fulfill({ json: {
        conversation: { id: "cvv", title: "🔒 金庫: 軸受の予圧", confidential: true }, messages: TALK } }));
      await page.route(/\/api\/v1\/chat\/conversations\/cva\/messages$/, (route) => route.fulfill({ json: {
        conversation: { id: "cva", title: "規格の確認", confidential: true },
        messages: [msg("u1", "user", "社内規格の締付トルクの表を見せて"),
          msg("a1", "assistant", "社内規格では、M8 の締付トルクは次のとおりです。", { confidential: true, auto_confidential: "この会話は規格・アイデアを読んだので、ローカル LLM だけになりました" })] } }));
      await page.route(/\/api\/v1\/chat\/conversations\/cvs\/fork$/, (route) => {
        forkBody = route.request().postDataJSON();
        calls.push("fork");
        return route.fulfill({ status: 201, json: { id: "cvv", title: "🔒 金庫: 軸受の予圧", attachments: [], documents_copied: false, opencode_context_reset: false } });
      });
      await page.route(/\/api\/v1\/chat\/conversations\/cvs\/confidential$/, (route) => {
        calls.push("confidential");
        locked = true;
        return route.fulfill({ json: { id: "cvs", title: "軸受の予圧", confidential: true } });
      });
      await page.route(/\/api\/v1\/chat\/conversations(\?.*)?$/, (route) => route.request().method() === "GET" ? route.fulfill({ json: [
        { id: "cvs", title: "軸受の予圧", updated_at: "2026-11-29T00:00:00Z", archived: false, confidential: locked },
        { id: "cvv", title: "🔒 金庫: 軸受の予圧", updated_at: "2026-11-29T00:00:00Z", archived: false, confidential: true },
        { id: "cva", title: "規格の確認", updated_at: "2026-11-29T00:00:00Z", archived: false, confidential: true },
      ] }) : route.fallback());
      await page.route(/\/api\/v1\/memory\/conversations\/cv[svaq]\/flags$/, (route) => route.fulfill({ json: { no_use: false, no_save: false } }));

      const shell = page.locator("[data-assistant-shell]");
      const openLock = shell.getByRole("button", { name: "この会話を秘密にする（通信のロック）" });
      const sheet = page.getByRole("dialog", { name: "この会話に鍵をかける" });
      const pill = shell.locator('[data-composer-pill="secret"]');
      const hidden = shell.locator("[data-protected-hidden]");
      const noOldWords = async () => expect(await page.locator("body").innerText()).not.toMatch(/全範囲|公開範囲/);
      const open = async (id: string) => {
        await page.evaluate((v) => localStorage.setItem("cd-chat-conversation", v), id);
        await page.goto("/assistant");
        await expect(shell.locator("[data-assistant-message]").first()).toBeVisible();
      };

      // (1) 鍵のない会話: 帯も鍵の印も無い。外した資料の印は最新の回答にだけ 1 行。リンクは鍵のシートを開く
      await open("cvs");
      await expect(pill).toHaveCount(0);
      await expect(shell.locator("[data-locked-strip]")).toHaveCount(0);
      await expect(hidden).toHaveCount(1);   // 古い回答（1 件）の分は出さない
      await expect(hidden).toContainText("守る資料 3 件を除外");
      expect((await hidden.boundingBox())!.height).toBeLessThanOrEqual(24);   // 1 行
      expect(await noOverflow()).toBe(true);
      await noOldWords();
      await shot("1-hidden-mark");
      await hidden.getByRole("button", { name: "鍵をかけて調べる" }).click();
      await expect(sheet).toBeVisible();
      await sheet.locator("[data-lock-cancel]").click();
      expect(calls).toEqual([]);
      // ＋のメニューに別の切り替えは無い（入口は鍵だけ）
      await shell.locator("[data-assistant-plus]").click();
      const menu = page.getByRole("menu", { name: "添付・機能・権限" });
      await expect(menu).toBeVisible();
      await expect(menu.getByText(/調べる範囲|全範囲|公開範囲/)).toHaveCount(0);
      await page.keyboard.press("Escape");

      // (2) 鍵のボタン → その場では鍵をかけず、シート。図が 2 つ・やめるは何も変えない
      await openLock.click();
      await expect(sheet).toBeVisible();
      await expect(sheet.locator("[data-lock-diagram]")).toHaveCount(2);
      await expect(sheet.locator('[data-lock-choice="lock"]')).toContainText("解除できません");
      expect(await noOverflow()).toBe(true);
      const sb = (await sheet.boundingBox())!;
      expect(sb.x + sb.width).toBeLessThanOrEqual(width + 0.5);
      await noOldWords();
      await shot("2-sheet");
      await sheet.locator("[data-lock-cancel]").click();
      await expect(sheet).toBeHidden();
      expect(calls).toEqual([]);
      await expect(pill).toHaveCount(0);

      // (3) 金庫で続ける: 写しにだけ鍵。元の会話の confidential API は呼ばない。写しへ移る
      await openLock.click();
      await sheet.locator('[data-lock-choice="vault"]').click();
      await expect(shell.locator("[data-assistant-title]")).toContainText("金庫: 軸受の予圧");
      expect(calls).toEqual(["fork"]);
      expect(forkBody).toMatchObject({ message_id: "a1", include: true, confidential: true });
      expect(await page.evaluate(() => localStorage.getItem("cd-chat-conversation"))).toBe("cvv");
      await expect(pill).toBeVisible();
      await expect(sheet).toBeHidden();
      // 金庫の帯。鍵をかけた会話では、外した資料の印は出ない
      const strip = shell.locator('[data-locked-strip="vault"]');
      await expect(strip).toContainText("金庫（鍵つき・ローカル LLM だけ）");
      await expect(hidden).toHaveCount(0);
      const stb = (await strip.boundingBox())!;
      expect(stb.x + stb.width).toBeLessThanOrEqual(width + 0.5);
      expect(stb.height).toBeLessThanOrEqual(46);   // 1 行
      await noOldWords();
      await shot("3-vault");
      // 帯の「元の会話へ」で、鍵のない元の会話へ戻る
      await strip.locator("[data-vault-back]").click();
      await expect(shell.locator("[data-locked-strip]")).toHaveCount(0);
      expect(await page.evaluate(() => localStorage.getItem("cd-chat-conversation"))).toBe("cvs");
      await expect(pill).toHaveCount(0);

      // (4) この会話に鍵をかける: confidential API を呼ぶ。同じ会話のまま・帯は出るが戻る先は無い
      calls.length = 0;
      await openLock.click();
      await sheet.locator('[data-lock-choice="lock"]').click();
      await expect(pill).toBeVisible();
      expect(calls).toEqual(["confidential"]);
      await expect(shell.locator('[data-locked-strip="locked"]')).toContainText("鍵つき（ローカル LLM だけ）");
      await expect(shell.locator("[data-vault-back]")).toHaveCount(0);
      expect(await page.evaluate(() => localStorage.getItem("cd-chat-conversation"))).toBe("cvs");

      // (5) 新しい会話: 写す元が無いので 1 択
      await page.evaluate(() => localStorage.removeItem("cd-chat-conversation"));
      await page.goto("/assistant");
      await openLock.click();
      await expect(sheet.locator('[data-lock-choice="vault"]')).toHaveCount(0);
      await expect(sheet.locator('[data-lock-choice="lock"]')).toContainText("解除できません");
      await shot("4-sheet-new");
      await sheet.locator('[data-lock-choice="lock"]').click();
      await expect(pill).toBeVisible();

      // (6) 自動で鍵がかかった回: 1 行の札（ローカル LLM だけ、は上の帯が言う）。回答ごとの「外部への調査は止めています」は出さない
      await open("cva");
      const notice = shell.locator("[data-auto-lock]");
      await expect(notice).toContainText("自動で鍵をかけました");
      expect(await notice.evaluate((e) => (e.lastElementChild as HTMLElement).scrollWidth <= (e.lastElementChild as HTMLElement).clientWidth)).toBe(true);   // 切れていない
      expect((await notice.boundingBox())!.height).toBeLessThanOrEqual(28);
      await expect(shell.locator('[data-locked-strip="locked"]')).toContainText("ローカル LLM だけ");
      await expect(shell.locator("[data-secret-notice]")).toHaveCount(0);
      expect(await noOverflow()).toBe(true);
      await noOldWords();
      await shot("5-auto-lock");

      // (7) 件数が前の回答より増えていなければ、印は出さない
      await open("cvq");
      await expect(shell.locator("[data-assistant-message]")).toHaveCount(3);
      await expect(hidden).toHaveCount(0);
    });
  }
}
