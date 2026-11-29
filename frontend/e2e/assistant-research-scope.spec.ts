/**
 * 目的: AI アシスタントの「調べる範囲」（公開範囲／全範囲）の切り替えを守る。
 * ＋のメニューに 2 択が出る（既定は公開範囲）／全範囲を押すとロックせずに確認のシートが開く／やめるは何も変えない／
 * 「金庫の会話」は fork に confidential:true を送り、元の会話の confidential API を呼ばずに分岐先へ移る／
 * 「この会話をロック」は confidential API を呼ぶ／金庫の会話の上に帯が出て「元の会話へ」で戻れる／
 * 公開範囲で外した守るデータの件数（meta の protected_hidden）の印が、最新の回答にだけ・件数が前より増えたときだけ 1 行で出て、
 * 同じシートを開く（ロックした会話では出ない。2026-11-29 利用者「ワーニング表示がしつこいので簡潔に」）／ロックした会話は全範囲のままで公開範囲へ戻せない／
 * 新しい会話は分岐の元が無いのでロックして始める 1 択／自動のロック（meta の auto_confidential）の知らせが会話の中に出る／
 * ロックした会話では回答ごとの「外部への調査は止めています」を出さない（帯が言う）／320px と 1280px・ライトとダークで横にはみ出さない。
 * 根拠: 2026-11-29 利用者「検索時には調査対象を制限範囲（流出を許容）か、全範囲（流出を防止）の選択ができ、
 * 不用意に会話のロックを防ぐ仕組みを作って」。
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
    test(`research scope: toggle, sheet, vault, auto lock (${label}, ${scheme})`, async ({ page, context }, testInfo) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      const shot = async (name: string) => {
        const dir = process.env.E2E_SHOT_DIR || testInfo.outputDir;
        await page.screenshot({ path: `${dir}/research-scope-${label}-${scheme}-${name}.png` });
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
      const plus = shell.locator("[data-assistant-plus]");
      const menu = page.getByRole("menu", { name: "添付・機能・権限" });
      const scope = menu.locator("[data-plus-scope]");
      const sheet = page.getByRole("dialog", { name: "ロックして全範囲で調べる" });
      const pill = shell.locator('[data-composer-pill="secret"]');
      const open = async (id: string) => {
        await page.evaluate((v) => localStorage.setItem("cd-chat-conversation", v), id);
        await page.goto("/assistant");
        await expect(shell.locator("[data-assistant-message]").first()).toBeVisible();
      };

      // (1) 既定は公開範囲。＋のメニューに 2 択が出て、鍵の印は無い
      await open("cvs");
      await expect(pill).toHaveCount(0);
      await expect(shell.locator("[data-locked-strip]")).toHaveCount(0);
      // 公開範囲で外した資料の案内（件数だけ）。「全範囲で調べる」は同じシートを開く
      const hidden = shell.locator("[data-protected-hidden]");
      await expect(hidden).toHaveCount(1);   // 古い回答（1 件）の分は出さない。最新の回答にだけ
      await expect(hidden).toContainText("守る資料 3 件を除外");
      expect((await hidden.boundingBox())!.height).toBeLessThanOrEqual(24);   // 1 行
      expect(await noOverflow()).toBe(true);
      await shot("0-hidden-notice");
      await hidden.getByRole("button", { name: /全範囲で/ }).click();
      await expect(sheet).toBeVisible();
      await sheet.locator("[data-scope-cancel]").click();
      expect(calls).toEqual([]);
      await plus.click();
      await expect(scope).toHaveAttribute("data-plus-scope", "public");
      await expect(scope.locator('[data-scope-option="public"]')).toHaveAttribute("aria-checked", "true");
      const box = (await menu.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width + 0.5);
      await shot("1-menu-public");

      // (2) 全範囲 → ロックせずに確認のシート。図が 2 つ・やめるは何も変えない
      await scope.locator('[data-scope-option="full"]').click();
      await expect(sheet).toBeVisible();
      await expect(sheet.locator("[data-scope-diagram]")).toHaveCount(2);
      await expect(sheet.locator('[data-scope-choice="lock"]')).toContainText("解除できません");
      expect(await noOverflow()).toBe(true);
      const sb = (await sheet.boundingBox())!;
      expect(sb.x + sb.width).toBeLessThanOrEqual(width + 0.5);
      await shot("2-sheet");
      await sheet.locator("[data-scope-cancel]").click();
      await expect(sheet).toBeHidden();
      expect(calls).toEqual([]);
      await expect(pill).toHaveCount(0);

      // (3) 金庫の会話: 分岐先だけロック。元の会話の confidential API は呼ばない。分岐先へ移る
      await plus.click();
      await scope.locator('[data-scope-option="full"]').click();
      await sheet.locator('[data-scope-choice="vault"]').click();
      await expect(shell.locator("[data-assistant-title]")).toContainText("金庫: 軸受の予圧");
      expect(calls).toEqual(["fork"]);
      expect(forkBody).toMatchObject({ message_id: "a1", include: true, confidential: true });
      expect(await page.evaluate(() => localStorage.getItem("cd-chat-conversation"))).toBe("cvv");
      await expect(pill).toBeVisible();
      await expect(sheet).toBeHidden();
      // 金庫の会話の帯。ロックした会話では、外した資料の案内は出ない
      const strip = shell.locator('[data-locked-strip="vault"]');
      await expect(strip).toContainText("金庫の会話（全範囲・ローカル LLM だけ）");
      await expect(hidden).toHaveCount(0);
      const stb = (await strip.boundingBox())!;
      expect(stb.x + stb.width).toBeLessThanOrEqual(width + 0.5);
      await shot("3-vault");
      // ロックした会話は全範囲のまま。公開範囲へは戻せない・シートも開かない
      await plus.click();
      await expect(scope).toHaveAttribute("data-plus-scope", "full");
      await expect(scope.locator('[data-scope-option="public"]')).toBeDisabled();
      await shot("4-menu-full");
      await scope.locator('[data-scope-option="full"]').click();
      await expect(sheet).toHaveCount(0);

      // 帯の「元の会話へ」で、ロックしていない元の会話へ戻る
      await page.keyboard.press("Escape");
      await strip.locator("[data-vault-back]").click();
      await expect(shell.locator("[data-locked-strip]")).toHaveCount(0);
      expect(await page.evaluate(() => localStorage.getItem("cd-chat-conversation"))).toBe("cvs");
      await expect(pill).toHaveCount(0);

      // (4) この会話をロック: confidential API を呼び、同じ会話が全範囲になる（金庫ではないので「ロックした会話」の帯・戻る先なし）
      calls.length = 0;
      await plus.click();
      await scope.locator('[data-scope-option="full"]').click();
      await sheet.locator('[data-scope-choice="lock"]').click();
      await expect(pill).toBeVisible();
      expect(calls).toEqual(["confidential"]);
      await expect(shell.locator('[data-locked-strip="locked"]')).toContainText("ロックした会話");
      await expect(shell.locator("[data-vault-back]")).toHaveCount(0);
      expect(await page.evaluate(() => localStorage.getItem("cd-chat-conversation"))).toBe("cvs");   // 同じ会話のまま

      // (5) 新しい会話: 分岐の元が無いので、ロックして始める 1 択
      await page.evaluate(() => localStorage.removeItem("cd-chat-conversation"));
      await page.goto("/assistant");
      await plus.click();
      await scope.locator('[data-scope-option="full"]').click();
      await expect(sheet.locator('[data-scope-choice="vault"]')).toHaveCount(0);
      await expect(sheet.locator('[data-scope-choice="lock"]')).toContainText("ロックして始める");
      await shot("5-sheet-new");
      await sheet.locator('[data-scope-choice="lock"]').click();
      await expect(pill).toBeVisible();

      // (6) 自動のロックの知らせ: なぜ・この後どうなるかが会話の中に出る
      await open("cva");
      const notice = shell.locator("[data-auto-lock]");
      await expect(notice).toContainText("自動でロック");
      expect(await notice.evaluate((e) => (e.lastElementChild as HTMLElement).scrollWidth <= (e.lastElementChild as HTMLElement).clientWidth)).toBe(true);   // 切れていない
      expect((await notice.boundingBox())!.height).toBeLessThanOrEqual(28);   // 1 行（ローカル LLM だけ、は上の帯が言う）
      await expect(shell.locator('[data-locked-strip="locked"]')).toContainText("ローカル");
      const nb = (await notice.boundingBox())!;
      expect(nb.x + nb.width).toBeLessThanOrEqual(width + 0.5);
      expect(await noOverflow()).toBe(true);
      await expect(shell.locator("[data-secret-notice]")).toHaveCount(0);   // 帯がある会話では、回答ごとの「外部への調査は止めています」を繰り返さない
      await shot("6-auto-lock");

      // (7) 件数が前の回答より増えていなければ、印は出さない
      await open("cvq");
      await expect(shell.locator("[data-assistant-message]")).toHaveCount(3);
      await expect(hidden).toHaveCount(0);
    });
  }
}
