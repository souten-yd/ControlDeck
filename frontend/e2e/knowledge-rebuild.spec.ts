import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { presetExpert } from "./support/expert";
import { establishSession, hasSession } from "./support/session";
import { mockSearch } from "./support/searchMock";
import { stubDocumentSidecars } from "./support/knowledgeDocs";

/** 軽量な原本の再構成: 文書の画面（DocumentSheet）で、元の PDF のページと、軽い部品から組み直したページを見比べる。
 *
 *  目的（利用者 2026-12-02「特許・規格の文書を軽量化し、軽量な原本として再構成できることを目視で確認したい」）:
 *  - 元のページ（WebP）と再構成（位置どおり／読む順）が並び、ページを送ると両方が変わること。
 *  - 表・図・文字が再構成に出ること。PC 幅（1280）は左右、320px は上下で、横にはみ出さないこと。
 *  - 構造をまだ取り出していない文書では、編集権限があれば「取り出して、元と見比べる」の入口だけが出ること。
 *  実データの写真: 環境変数 REBUILD_API_DIR（detail.json・layout.json・page-<n>-<mode>.json）と REBUILD_PHOTO_DIR を
 *  渡したとき、本物の特許・規格の応答で画面を撮る（評価用。渡さなければ飛ばす）。
 *  応答は page.route で差し替える（検証用インスタンスには文書が無い）。 */

const ONE_PX_WEBP = Buffer.from("UklGRiIAAABXRUJQVlA4IBYAAAAwAQCdASoBAAEADsD+JaQAA3AAAAAA", "base64");
const CSS = ".dx-pg{position:relative;container-type:inline-size;border:1px solid #ccc;width:100%}.dx-pg .b{position:absolute;margin:0}";
const PAGE_LAYOUT = `<div class="dx"><div class="dx-pg" data-page="1" style="aspect-ratio:595/842">
<h2 class="b" style="left:10%;top:5%;width:60%;height:3%;font-size:3cqw">2 電圧の水準</h2>
<p class="b" style="left:10%;top:10%;white-space:nowrap;height:2%;font-size:2cqw">表 1 に水準を示す。</p>
<div class="b" data-block="table" data-id="t1" style="left:10%;top:20%;width:60%;height:10%;font-size:2cqw"><table><tr><td>L1</td><td>3.3 V</td></tr><tr><td>L2</td><td>5.0 V</td></tr></table></div>
<figure class="b" data-block="figure" style="left:10%;top:40%;width:60%;height:20%"><img src="/api/v1/knowledge/assets/${"a".repeat(64)}" alt="図 1"></figure></div></div>`;
const PAGE_FLOW = `<div class="dx dx-flow"><h3>2 電圧の水準</h3><p>表 1 に水準を示す。</p><table><tr><td>L1</td><td>3.3 V</td></tr></table></div>`;

function detail(withOriginal: boolean) {
  return {
    ref: "standards:1", title: "RFC 9293 TCP", collection: "規格", collection_kind: "standard", source: "rfc9293.pdf", url: "",
    sensitivity: "public", basis: "source", ai_use: "prohibited", text: "本文", text_truncated: false, chunk_count: 1,
    meta: {}, identifiers: [], references: [], annotations: [], analysis_kinds: {}, related: [],
    assets: withOriginal ? [{ sha256: "b".repeat(64), role: "original", ord: 0, mime: "application/pdf", bytes: 1, url: "/x.pdf", meta: {} }] : [],
  };
}

async function stub(page: Page, opts: { layout: boolean }) {
  const calls: string[] = [];
  await mockSearch(page, [{ ref: "standards:1", title: "RFC 9293 TCP", exact: true, protected: false, excerpt: "TCP" }]);
  await page.route("**/api/v1/knowledge/assets/**", (route) => route.fulfill({ body: ONE_PX_WEBP, contentType: "image/webp" }));
  await page.route("**/api/v1/knowledge/documents/**", async (route) => {
    const url = new URL(route.request().url());
    calls.push(`${route.request().method()} ${url.pathname}${url.search}`);
    if (url.pathname.endsWith("/original.webp")) return route.fulfill({ body: ONE_PX_WEBP, contentType: "image/webp" });
    if (url.pathname.endsWith("/rebuilt")) {
      const mode = url.searchParams.get("mode") ?? "layout";
      return route.fulfill({ json: { page: 1, mode, css: CSS, html: mode === "flow" ? PAGE_FLOW : PAGE_LAYOUT } });
    }
    if (url.pathname.endsWith("/layout")) {
      if (route.request().method() === "POST") { opts.layout = true; return route.fulfill({ status: 201, json: {} }); }
      return route.fulfill({ json: { layout: opts.layout ? { engine: "light", page_count: 3,
        pages: [1, 2, 3].map((n) => ({ n, w: 595, h: 842, method: "text", tables: n === 1 ? 1 : 0, figures: n === 1 ? 1 : 0 })) } : null } });
    }
    if (url.pathname.endsWith("/map") || url.pathname.endsWith("/links") || url.pathname.endsWith("/essences")) {
      return route.fulfill({ json: url.pathname.endsWith("/map") ? { nodes: [], edges: [], hops: 1, truncated: false, limits: { nodes: 61, edges: 60 }, kinds: {}, relations: {} }
        : url.pathname.endsWith("/links") ? { links: [] } : { essences: [], kinds: {} } });
    }
    return route.fulfill({ json: detail(true) });
  });
  await stubDocumentSidecars(page);
  return calls;
}

async function open(page: Page) {
  await page.goto("/knowledge");
  await page.getByPlaceholder(/言葉・公報番号・規格番号で探す/).fill("TCP");
  await page.getByRole("button", { name: "探す", exact: true }).last().click();
  await page.getByRole("button", { name: "RFC 9293 TCP" }).first().click();
  const sheet = page.getByRole("dialog");
  await expect(sheet.getByRole("heading", { name: "RFC 9293 TCP" })).toBeVisible();
  // 2026-12-04: 軽量な原本は「読む」の読み方「原本」の中
  await sheet.getByTestId("doc-read-original").click();
  return sheet;
}

async function noHorizontalOverflow(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

for (const width of [1280, 320]) {
  test(`文書: 元のページと再構成を見比べる（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "ログイン情報がありません");
    await page.setViewportSize({ width, height: width === 320 ? 700 : 900 });
    await presetExpert(page, true);   // 2026-12-04: ページの取り出し方（文字を直接取り出し…）はエキスパートの中（シートもページと同じ扱い）
    await establishSession(page, context);
    const calls = await stub(page, { layout: true });
    const sheet = await open(page);
    const view = sheet.getByTestId("rebuild-view");
    await expect(view).toBeVisible();
    await expect(view.getByText("元の PDF（p.1）")).toBeVisible();
    await expect(view.getByAltText("元の PDF の p.1")).toBeVisible();
    const html = view.getByTestId("rebuilt-html");
    await expect(html.getByText("2 電圧の水準")).toBeVisible();
    await expect(html.getByText("3.3 V")).toBeVisible();                     // 表の値
    await expect(html.locator("figure img")).toHaveCount(1);                 // 図
    await expect(view.getByText("p.1: 文字を直接取り出し · 表 1 · 図 1")).toBeVisible();
    // ページを送ると元のページの画像と再構成の問い合わせが変わる
    await view.getByRole("button", { name: "次のページ" }).click();
    await expect(view.getByText(/p\.2:/)).toBeVisible();
    await expect(view.getByAltText("元の PDF の p.2")).toBeVisible();
    expect(calls.some((c) => c.includes("/pages/2/rebuilt?mode=layout"))).toBeTruthy();
    // 読む順へ切り替える
    await view.getByRole("button", { name: "読む順" }).click();
    await expect(html.locator(".dx-flow")).toBeVisible();
    expect(calls.some((c) => c.includes("/pages/2/rebuilt?mode=flow"))).toBeTruthy();
    await noHorizontalOverflow(page);
    // 狭い画面では上下に積み、PC 幅では左右に並ぶ
    const orig = await view.getByAltText("元の PDF の p.2").boundingBox();
    const rebuilt = await html.boundingBox();
    if (width >= 768) expect(Math.abs((orig?.y ?? 0) - (rebuilt?.y ?? 0))).toBeLessThan(40);
    else expect((rebuilt?.y ?? 0)).toBeGreaterThan((orig?.y ?? 0));
  });
}

test("文書: 構造が未取得なら、編集権限で『取り出して見比べる』の入口が出て、押すと見比べが現れる", async ({ page, context }) => {
  test.skip(!hasSession(), "ログイン情報がありません");
  await establishSession(page, context);
  const state = { layout: false };
  await stub(page, state);
  const sheet = await open(page);
  await expect(sheet.getByTestId("rebuild-view")).toHaveCount(0);
  await sheet.getByRole("button", { name: "文章・表・図を取り出して、元と見比べる" }).click();
  await expect(sheet.getByTestId("rebuild-view")).toBeVisible();
});

test("評価用: 本物の特許・規格の応答で見比べの画面を撮る", async ({ page, context }) => {
  const apiDir = process.env.REBUILD_API_DIR;
  const photoDir = process.env.REBUILD_PHOTO_DIR;
  test.skip(!hasSession() || !apiDir || !photoDir, "評価用の環境変数が無い");
  test.setTimeout(240_000);
  await establishSession(page, context);
  const docs = JSON.parse(fs.readFileSync(path.join(apiDir!, "index.json"), "utf-8")) as { key: string; title: string; ref: string; pages: number[] }[];
  for (const d of docs) {
    const dir = path.join(apiDir!, d.key);
    const read = (f: string) => JSON.parse(fs.readFileSync(path.join(dir, f), "utf-8"));
    await mockSearch(page, [{ ref: d.ref, title: d.title, exact: true, protected: false, excerpt: d.title }]);
    await page.route("**/api/v1/knowledge/assets/**", async (route) => {
      const sha = new URL(route.request().url()).pathname.split("/").pop()!;
      const f = path.join(dir, "assets", `${sha}.webp`);
      return fs.existsSync(f) ? route.fulfill({ body: fs.readFileSync(f), contentType: "image/webp" }) : route.fulfill({ status: 404 });
    });
    await page.route("**/api/v1/knowledge/documents/**", async (route) => {
      const url = new URL(route.request().url());
      const m = url.pathname.match(/\/pages\/(\d+)\/(rebuilt|original\.webp)$/);
      if (m && m[2] === "original.webp") return route.fulfill({ body: fs.readFileSync(path.join(dir, `orig-${m[1]}.webp`)), contentType: "image/webp" });
      if (m) return route.fulfill({ json: read(`page-${m[1]}-${url.searchParams.get("mode") ?? "layout"}.json`) });
      if (url.pathname.endsWith("/layout")) return route.fulfill({ json: read("layout.json") });
      if (/\/(map|links|essences)$/.test(url.pathname)) {
        return route.fulfill({ json: url.pathname.endsWith("/map") ? { nodes: [], edges: [], hops: 1, truncated: false, limits: { nodes: 61, edges: 60 }, kinds: {}, relations: {} }
          : url.pathname.endsWith("/links") ? { links: [] } : { essences: [], kinds: {} } });
      }
      return route.fulfill({ json: read("detail.json") });
    });
    await stubDocumentSidecars(page);
    for (const width of [1280, 320]) {
      await page.setViewportSize({ width, height: width === 320 ? 2600 : 1200 });
      await page.goto("/knowledge");
      await page.getByPlaceholder(/言葉・公報番号・規格番号で探す/).fill("x");
      await page.getByRole("button", { name: "探す", exact: true }).last().click();
      await page.getByRole("button", { name: d.title }).first().click();
      const view = page.getByRole("dialog").getByTestId("rebuild-view");
      await expect(view).toBeVisible();
      for (const n of d.pages) {
        await view.getByRole("spinbutton").fill(String(n));
        await expect(view.getByText(new RegExp(`^p\\.${n}:`))).toBeVisible();
        await expect(view.getByTestId("rebuilt-html")).toBeVisible();
        await page.waitForTimeout(500);
        // はみ出しの検査: 各行の描かれた幅が元の bbox の幅に収まり、ページの右端を越えず、同じ高さの別の行と横に重ならない
        const bad = await view.getByTestId("rebuilt-html").evaluate((root) => {
          const pg = root.querySelector(".dx-pg") as HTMLElement | null;
          if (!pg) return { lines: 0, wide: 0, out: 0, overlap: 0 };
          const pr = pg.getBoundingClientRect();
          const rs = [...pg.querySelectorAll<HTMLElement>(".b[data-lw]")].map((e) => ({ r: e.getBoundingClientRect(), lw: Number(e.dataset.lw) }));
          const wide = rs.filter((x) => x.lw > 0.5 && x.r.width > pr.width * x.lw / 100 + Math.max(1.5, pr.width * x.lw / 100 * 0.03)).length;
          const out = rs.filter((x) => x.r.right > pr.right + 1.5 || x.r.left < pr.left - 1.5).length;
          let overlap = 0;
          for (let i = 0; i < rs.length; i++) for (let j = i + 1; j < rs.length; j++) {
            const a = rs[i].r, b = rs[j].r;
            const vo = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
            const ho = Math.min(a.right, b.right) - Math.max(a.left, b.left);
            if (vo > Math.min(a.height, b.height) * 0.5 && ho > 2) overlap++;
          }
          return { lines: rs.length, wide, out, overlap };
        });
        console.log(`${d.key} p${n} ${width}px`, JSON.stringify(bad));
        expect(bad.lines).toBeGreaterThan(0);
        expect(bad.wide).toBe(0);
        expect(bad.out).toBe(0);
        expect(bad.overlap).toBe(0);
        await view.screenshot({ path: path.join(photoDir!, `${d.key}-p${n}-${width}.png`) });
      }
    }
    await page.unroute(/\/api\/v1\/search\?/); await page.unroute("**/api/v1/knowledge/assets/**"); await page.unroute("**/api/v1/knowledge/documents/**");
  }
});
