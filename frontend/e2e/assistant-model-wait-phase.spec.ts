// 目的: 会話の始まりの段（モデルを起動中・順番待ち（何を待っているか）・読み込み中（プリフィル））が、段ごとに
//       別の文言で出て、320px でも横にあふれないこと。
// 根拠: 2026-11-29 利用者「モデルをロードしていなくて会話を始めると『プリフィル中』と表示されるが、実際はモデルの
//       ロード中だったり、状態がおかしい」。一律で「プリフィル中」と出していた。
import { expect, test } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

const phases = [
  { phase: "loading", detail: "モデルを起動中", expect: "モデルを起動中" },
  { phase: "queued", detail: "順番待ち（maya-glm-m の起動の終わりを待っています）", expect: "maya-glm-m の起動の終わりを待っています" },
  { phase: "prefill", detail: "読み込み中（プリフィル）", expect: "読み込み中（プリフィル）" },
];

for (const width of [320, 1280]) {
  for (const item of phases) {
    test(`start of a chat shows ${item.phase} as its own stage (${width}px)`, async ({ page, context }) => {
      test.skip(!hasSession(), "E2E credentials required");
      await page.setViewportSize({ width, height: 800 });
      await establishSession(page, context);
      const id = `w${width}${item.phase}`;
      await page.route(new RegExp(`/api/v1/chat/conversations/${id}/messages$`), (route) => route.fulfill({ json: {
        conversation: { id, title: "段" },
        messages: [{ id: "u", role: "user", content: "こんにちは", thinking: "", status: "completed", job_id: null, model: "", error: "", meta: {}, created_at: "2026-11-29T00:00:00Z" },
          { id: "a", role: "assistant", content: "", thinking: "", status: "generating", job_id: "j", model: "", error: "", meta: {}, created_at: "2026-11-29T00:00:01Z" }],
      } }));
      await page.route(new RegExp(`/api/v1/chat/conversations/${id}/queue$`), (route) => route.fulfill({ json: { items: [], generating_message_id: "a", held: false } }));
      await page.routeWebSocket(/\/chat\/messages\/a\/stream/, (ws) => {
        ws.send(JSON.stringify({ type: "stats", phase: item.phase, detail: item.detail, tok_per_sec: 0, gen_tokens: 0 }));
      });
      await page.evaluate((cid) => localStorage.setItem("cd-chat-conversation", cid), id);
      await page.goto("/assistant");
      const badge = page.locator(`[data-gen-phase="${item.phase}"]`);
      await expect(badge).toContainText(item.expect);
      if (item.phase !== "prefill") await expect(badge).not.toContainText("プリフィル");
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
      await page.screenshot({ path: `test-results/model-wait-${item.phase}-${width}.png` });
    });
  }
}
