import type { Page } from "@playwright/test";

/** 体系タブ（/api/v1/knowledge/atlas/*）の模擬。値は設計の見本と同じ約束の形（行の座標・〓 は PID 1025358 のコマ 20 の実データから）。 */
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mPcs+3zfwAHcQMSBAoz+AAAAABJRU5ErkJggg==", "base64");
const L = (type: string, x: number, y: number, w: number, h: number, conf: number, text: string, norm: string, order: number) => ({ type, x, y, w, h, conf, text, text_norm: norm, order });
export const LINES = [
  L("本文", 685, 434, 527, 31, 0.812, "と見る ことができ る から", "と見ることができるから", 5),
  L("本文", 679, 568, 533, 32, 0.805, "兩邊から 〓=〓sin0 を減 じ", "両辺から 〓=〓sin0 を減じ", 8),
  L("本文", 730, 499, 444, 32, 0.762, "〓+d〓=〓sin0+〓cos0d", "〓+d〓=〓sin0+〓cos0d", 0),
  L("タイトル本文", 656, 983, 492, 43, 0.895, "b. 鐵心のある場合", "b. 鉄心のある場合", 23),
  L("本文", 1154, 1517, 720, 43, 0.929, "鐵はヒステリシスの現象を起", "鉄はヒステリシスの現象を起", 24),
  L("キャプション", 657, 1302, 373, 32, 0.654, "鐵心を有する線輪の磁化", "鉄心を有する線輪の磁化", 38),
];
const claim = (id: number, status: string, text: string, extra: object = {}) => ({
  id, kind: id === 1 ? "definition" : "property", text, value: "", status, rank: "normal", as_of: 1935, valid_from: "", valid_to: "", superseded_by: "", reason: "", confidence: 0.7, evidence_count: 2, independent_book_count: 1,
  book: "電気機械変圧器及非同期機", evidences: [{ kind: "quote", stance: "support", ref: "1025358:20", quote: "勵磁電流は磁束より位相が進む", quote_modern: "励磁電流は磁束より位相が進む" }], ...extra,
});
const BOOK = { id: 77, pid: "1025358", ident: "ndl:1025358", title: "電気機械変圧器及非同期機", volume: "", authors: ["山田 太郎"], year: 1935, ndc: "542", rights: "保護期間満了", stage: "P3", text_status: "ok", error: {}, koma_count: 114, priority: 1, triage: null, fields: ["elec"] };
const BOOKS = [BOOK, { ...BOOK, id: 78, pid: "1025360", title: "電気磁気学", year: 1932, stage: "P1" }, { ...BOOK, id: 79, pid: "1025361", title: "写真帖 電気の歩み", year: 1930, stage: "P0", text_status: "no_fulltext" }];

export async function mockAtlas(page: Page, opts: { linked?: boolean; empty?: boolean } = {}) {
  const calls: { method: string; url: string }[] = [];
  const json = (route: { fulfill: (r: object) => Promise<void> }, body: unknown, status = 200) => route.fulfill({ status, json: body });
  await page.route("**/api/v1/news/noesis/status", (r) => json(r, { state: "ok", open_url: "http://127.0.0.1:1/" }));
  await page.route("**/api/v1/knowledge/atlas/**", async (route) => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname.replace("/api/v1/knowledge/atlas", "");
    calls.push({ method: req.method(), url: path + url.search });
    if (opts.linked === false) return path === "/status" ? json(route, { linked: false, reason: "not_linked", message: "つながっていません" }) : json(route, { detail: "Noesis につながっていません" }, 503);
    if (path === "/status") return json(route, { linked: true, state: "running", enabled: true, stages: opts.empty ? { P0: 0, P1: 0, P2: 0, P3: 0, P4: 0, P5: 0 } : { P0: 4800, P1: 1180, P2: 460, P3: 200, P4: 0, P5: 0 }, queue: { p1_queued: 3572, p2: 14, p3: 61, p4: 0, p5: 0 }, failed: 2,
      today: { books: 120, limit_books: 300, mb: 40, limit_mb: 500 }, triage: { include: 10, hold: 3, exclude: 1, undecided: 0 } });
    if (path === "/taxonomy") return json(route, { scheme: "field", nodes: [
      { id: 1, code: "elec", label: "電気・電子工学", parent_id: null, desc: "電気回路・電気機器・電磁気など", books: 4812, readable: 1240, concepts: 318, children: [
        { id: 11, code: "elec.machine", label: "電気機器", parent_id: 1, desc: "", books: 900, readable: 300, concepts: 80, children: [] }] },
      { id: 2, code: "mech", label: "機械工学", parent_id: null, desc: "", books: 3000, readable: 500, concepts: 90, children: [] }] });
    if (/\/fields\/.+\/concepts/.test(path)) return json(route, { field: "elec", next_cursor: "", concepts: [
      { id: 5, name: "変圧器", aliases: ["變壓器"], basis: "ndlsh", review_status: "confirmed", books: 48 }, { id: 6, name: "励磁電流", aliases: ["勵磁電流"], basis: "extracted", review_status: "pending", books: 12 }] });
    if (path === "/concepts/5") return json(route, { id: 5, name: "変圧器", type: "concept", aliases: ["變壓器"], parents: [{ id: 9, name: "電気機器", status: "confirmed", confidence: 0.9 }], children: [], related: [{ id: 6, name: "励磁電流", status: "extracted", confidence: 0.4 }],
      books: 48, basis: "ndlsh", fields: [{ code: "elec", label: "電気・電子工学", books: 40 }], definitions: [], mentions: [],
      claims: [claim(1, "unverified", "変圧器は、交流の電圧を電磁誘導で変える機器である。"), claim(2, "outdated", "鉄心の損失はヒステリシス損と渦流損である。", { as_of: 1935 }), claim(3, "disputed", "効率は常に 99% を超える。", { as_of: 1932 })],
      hidden_claims: 1, book_list: [], timeline: [{ decade: 1920, books: 5 }, { decade: 1930, books: 21 }, { decade: 1940, books: 9 }] });
    if (path === "/concepts/5" || (path.startsWith("/concepts/5") && url.searchParams.get("include_hidden"))) return json(route, {});
    if (path === "/concepts/5/books") return json(route, { concept: 5, items: BOOKS.map((b, i) => ({ ...b, reason: { mentions: 12 - i, defines: 1 } })), next_cursor: "", total: 48 });
    if (path === "/books") return json(route, { items: BOOKS, next_cursor: "" });
    if (path === "/books/1025358") return json(route, { ...BOOK, toc: [{ title: "第一章 緒論", koma: 9, level: 1 }, { title: "第二章 變壓器の理論", koma: 18, level: 1 }, { title: "b. 鐵心のある場合", koma: 20, level: 2 }], ocr: { conf_mean: 0.86, geta_ratio: 0.03 } });
    if (path === "/books/1025358/concepts") return json(route, { pid: "1025358", concepts: [{ id: 5, name: "変圧器", mentions: 12, review_status: "confirmed" }] });
    if (/\/books\/\d+\/page\/\d+\/text/.test(path)) return json(route, { pid: "1025358", koma: 20, format: "layouttext/1", width: 3600, height: 2600, chapter: { title: "第二章 變壓器の理論", koma: 18, level: 1 }, section: { title: "b. 鐵心のある場合", koma: 20, level: 2 }, geta_ratio: 0.04, lines: LINES, attribution: "", ndl_url: "https://dl.ndl.go.jp/pid/1025358/1/20" });
    if (/\/books\/\d+\/page\/\d+$/.test(path)) return route.fulfill({ status: 200, contentType: "image/jpeg", body: PNG });
    if (path === "/suggest") return json(route, { concepts: [{ id: 5, name: "変圧器", aliases: [], books: 48 }], books: [{ pid: "1025358", title: "電気機械変圧器及非同期機", year: 1935, stage: "P3" }] });
    if (/\/priority$/.test(path)) return json(route, { pid: "1025358", pinned: req.method() === "POST", position: 2, of: 9, state: "queued" });
    return json(route, { detail: "なし" }, 404);
  });
  return calls;
}
