import type { Page } from "@playwright/test";

/** 文書の詳細の模擬（`**​/knowledge/documents/**` を丸ごと差し替える spec）の付け足し。
 *  丸ごと差し替えは、あとから足された文書の下の API（全文の翻訳 translate-info・#924／この資料を根拠にした調査 cited-by・#891）にも
 *  文書の詳細を返してしまい、画面が `items`・`research` の `.length` を読んで「この画面を表示できませんでした」になる。
 *  空の応答（翻訳は AI に入力できない扱い・調査は 0 件）を返して、その欄を出さない。
 *  丸ごと差し替えの「後」に呼ぶ（後から足した route が先に効く）。 */
export async function stubDocumentSidecars(page: Page, info: Record<string, unknown> = {}) {
  await page.route("**/api/v1/knowledge/documents/*/translate-info", (route) =>
    route.fulfill({ json: { allowed: false, reason: null, english: false, chars: 0, items: [], ...info } }));
  await page.route("**/api/v1/knowledge/documents/*/cited-by", (route) => route.fulfill({ json: { research: [] } }));
}
