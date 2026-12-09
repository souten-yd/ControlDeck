// 声と立ち絵の E2E 用の模擬 API（SonicForge・MediaForge・実データは使わない。人物はすべて架空）。
import type { Page } from "@playwright/test";

export const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");
export const WAV = Buffer.from("UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA=", "base64");
export type J = Record<string, any>;

export const person = (id: string, name: string, extra: J = {}): J => ({
  person: { id, name, group: "第一班", role: "司令官", profile: "", look: "短い黒髪", personality: "", speech_style: "", caption: "43歳の男性。低い声。",
    ref_text: "灰の傭兵団の代表だ。受け入れろとは言わない。", gender: "男", age: 43, image: "art/a.png", lines: "", voice_audio: "", origin: "existing", ...(extra.person ?? {}) },
  status: "idle", has_error: false, request: null, flow: {}, current: {}, result: null, history: [], lines: [], warnings: [], all_rejected: false,
  display_image: "art/a.png", display_voice: "", lines_stale: false, needs_lines: false, ...Object.fromEntries(Object.entries(extra).filter(([k]) => k !== "person")),
});
const cands = (violations: Record<number, string[]> = {}) => [1, 2, 3, 4].map((i) => ({
  index: i, seed: 100 + i, status: "ok", sec: 6.2, f0: 182, violations: violations[i] ?? [], cer: 0.03 * i, asset_id: `asset:${i}`, file: `.controldeck/cast/rounds/x/cand-${i}.wav`, star: false }));
const locked = (fix = "voice"): J => ({ rid: "r1", at: "2026-12-09T12:00:00+0900", fix, gender: "男", age: 43, note: "低めで", image_prompt: "", locked: true });
export const voiceSelect = (id: string, name: string, extra: J = {}) => person(id, name, {
  status: "review", request: locked(),
  flow: { voice: { stage: "select", job: null, error: null, round: 1, notes: [], chosen: null, recommended: 2, readings: [], variant: 0, caption_used: "43歳の男性。低い声。", caption_by: { by: "llm", model: "local-llm" },
    candidates: cands({ 3: ["性別の高さ"] }) } }, ...extra });
export const voiceTrial = (id: string, name: string) => person(id, name, {
  status: "review", request: locked(),
  flow: { voice: { stage: "trial", job: null, error: null, round: 1, notes: [], chosen: 2, recommended: 2, readings: [], variant: 0, candidates: cands(),
    trial: { voice_name: "demo-x-trial", voice_id: "v", candidate: 2, variant: 0, readings: [], ok_count: 4, rejected_count: 0, excluded: [],
      lines: [1, 2, 3, 4].map((i) => ({ key: `t${i}`, text: `試す台詞の${i}行目です。`, status: "ok", cer: 0.02, added_ratio: 1, reason: null, spoken_sec: 3, file: `.controldeck/cast/t/${i}.wav` })) } } } });
export const imageSelect = (id: string, name: string, chosen: number | null = null) => person(id, name, {
  status: "review", request: locked("both"),
  flow: { image: { stage: chosen ? "picked" : "select", job: null, error: null, round: 1, notes: [], chosen, prompt: "same character", mode: "edit",
    candidates: [1, 2, 3, 4].map((i) => ({ index: i, seed: i, asset_id: `a${i}`, file: `.controldeck/cast/img/${i}.png`, star: false })) },
    voice: { stage: "idle", job: null, error: null, round: 0, notes: [], candidates: [], chosen: null, readings: [], variant: 0 } } });
export const lineRows = [
  { id: "l1", stem: "l1", text: "状況を報告する。", status: "ok", cer: 0.02, added_ratio: 1, spoken_sec: 2, attempts: 1, reason: null, file: ".controldeck/cast/adopted/p4/lines/l1.wav" },
  { id: "l2", stem: "l2", text: "三番ゲート、閉鎖します。", status: "review", cer: 0.8, added_ratio: 1.3, spoken_sec: 4, attempts: 3, reason: "誤り率が高い", file: ".controldeck/cast/adopted/p4/lines/l2.wav", heard: "三番ゲート、平和します", misread: ["閉鎖→平和"] },
  { id: "m1", stem: "m1", text: "〈ここは危ない〉", kind: "monologue", status: "skipped", cer: null, added_ratio: null, spoken_sec: null, attempts: 0, reason: "独白・鳴き声のため外しました", file: "" },
  { id: "l3", stem: "l3", text: "了解、以上。", status: "skipped", cer: null, added_ratio: null, spoken_sec: 1, attempts: 3, reason: "読みが安定せず読み飛ばしました", file: ".controldeck/cast/adopted/p4/lines/l3.wav" },
];
export const linesSummary = (extra: J = {}) => ({ ok: 1, review: 1, skipped: 1, pending: 0, total: 3, version: 2, at: "2026-12-09T17:00:00+0900", complete: true, progress: null, job: null, error: null, ...extra });
const preset = { id: "p4", name: "架空の通信士", version: 2, at: "2026-12-09T16:00:00+0900", voice_name: "demo-p4", voice_id: "v", sample: ".controldeck/cast/adopted/p4/s.wav", lines: [], previous: [], caption: "", ref_text: "", seed: 1, round: 1, candidate: 2, gender: "男", age: 43, readings: [], caption_source: {}, engine: {} };
export const donePerson = (id: string, name: string, extra: J = {}) => person(id, name, {
  status: "done", request: locked(), result: { done: true }, lines_summary: linesSummary(), preset: { ...preset, id, sample: `.controldeck/cast/adopted/${id}/s.wav` },
  current: { voice: { voice_name: `demo-${id}`, voice_id: "v", sample: `.controldeck/cast/adopted/${id}/s.wav`, lines: [], at: preset.at, version: 2 } }, ...extra });

export const summaryOf = (extra: J = {}, lines: J = {}): J => ({
  project_name: "架空の砦", addons: { sonic: { ok: true, state: "ok" }, media: { ok: true, state: "ok" } },
  people: 130, with_voice: 12, review: 1, errors: 0, working: 0,
  lines: { first_time: false, todo: { people: 3, rows: 412, seconds: 2060, stale: 3, missing: 0, incomplete: 0, names: ["架空の副官", "架空の整備士", "架空の斥候"] },
    review_rows: 14, review_people: 5, running: null, ...lines }, ...extra });

export interface World {
  people: J[]; summary: J; plan: J; calls: { method: string; path: string; body: unknown }[];
  onPost?: (path: string, body: any, world: World) => J | undefined; settings: J; presets: J[];
  /** 台詞の報告の行。「これでよい」で書き換わる */
  lineRows: J[];
}
export function newWorld(): World {
  return {
    people: [voiceSelect("p1", "架空の司令官"), person("p2", "架空の副官", { status: "working", flow: { voice: { stage: "design", job: { kind: "voice_design", state: "running" }, error: null, round: 1, notes: [], candidates: [], chosen: null, readings: [], variant: 0 } } }),
      person("p3", "架空の整備士", { person: { caption: "30歳前後の女性。平らな声。", gender: "", age: null } }),
      donePerson("p4", "架空の通信士"), donePerson("p5", "架空の斥候", { lines_stale: true, needs_lines: true, lines_summary: linesSummary({ version: 1, review: 0 }) })],
    lineRows: structuredClone(lineRows), summary: summaryOf(), calls: [], settings: { llm_model: "", voice_prefix: "demo-irodori-", auto_lines_after_adopt: false }, presets: [],
    plan: { action: "todo", people: [{ id: "p5", name: "架空の斥候", rows: 140, why: "stale" }, { id: "p3", name: "架空の整備士", rows: 120, why: "stale" }], excluded: [{ id: "p6", name: "架空の技師", reason: "採用した声も取り込んだ声もありません" }],
      rows: 260, seconds: 1300, seconds_per_line: 5, first_time: false },
  };
}

/** 声と立ち絵の API を 1 つの regex で受ける。更新系は world.calls に残し、world.onPost が返した人物があればそれを返す。 */
export async function mockCast(page: Page, world: World, project = "demo") {
  await page.route(new RegExp(`/api/v1/project-lab/projects/${project}/cast(/.*)?(\\?.*)?$`), async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.replace(/^.*\/cast/, "") || "/";
    const method = req.method();
    const find = (id: string) => world.people.find((p) => p.person.id === id) ?? world.people[0];
    if (method === "GET") {
      if (path === "/") return route.fulfill({ json: { people: world.people, counts: {}, review_count: 0, presets: world.presets, queue: { pending: [], current: null, waiting: 0 }, gpu: null } });
      if (path === "/summary") return route.fulfill({ json: world.summary });
      if (path === "/file") return route.fulfill({ body: PNG, contentType: "image/png" });
      if (path === "/settings") return route.fulfill({ json: world.settings });
      if (path === "/import-candidates") return route.fulfill({ json: { items: [{ path: "cast.json", people: 3 }] } });
      let m = /^\/people\/([^/]+)\/lines$/.exec(path);
      if (m) return route.fulfill({ json: { report: { version: 2, complete: true, rows: world.lineRows }, summary: linesSummary(), readings: [] } });
      m = /^\/people\/([^/]+)$/.exec(path);
      if (m) return route.fulfill({ json: find(m[1]) });
      if (path === "/presets/sonic-status") return route.fulfill({ json: { ok: true, status: {} } });
      return route.fulfill({ json: {} });
    }
    let body: unknown = null;
    try { body = req.postDataJSON(); } catch { /* 本文なし */ }
    if (path === "/lines/bulk/plan") return route.fulfill({ json: world.plan });
    world.calls.push({ method, path, body });
    if (path === "/settings") { world.settings = { ...world.settings, ...(body as J) }; return route.fulfill({ json: world.settings }); }
    if (path === "/lines/bulk") return route.fulfill({ json: { ...world.plan, queued: [{ id: "p5", kind: "lines_rebuild" }] } });
    const acc = /^\/people\/([^/]+)\/lines\/([^/]+)\/accept(\/undo)?$/.exec(path);
    if (acc) {
      const row = world.lineRows.find((r) => r.stem === acc[2]);
      if (row && !acc[3]) { row.accepted = { by: "human", at: "2026-12-09T18:00:00+0900", prev_status: row.status, prev_reason: row.reason }; row.status = "ok"; row.reason = null; }
      if (row && acc[3]) { row.status = row.accepted.prev_status; row.reason = row.accepted.prev_reason; delete row.accepted; }
      const owner = find(acc[1]);   // 本物は報告の at が変わり、画面が行を取り直す
      owner.lines_summary = { ...owner.lines_summary, at: `2026-12-09T18:00:${String(world.calls.length).padStart(2, "0")}+0900` };
      return route.fulfill({ json: owner });
    }
    if (path === "/lines/bulk/cancel") return route.fulfill({ json: { stopped: 1 } });
    if (path === "/voices/import") return route.fulfill({ json: { prefix: "demo-irodori-", imported: [], missing: [], ambiguous: [], has_preset: [] } });
    if (path === "/import") return route.fulfill({ json: { imported: 3 } });
    const m = /^\/people\/([^/]+)/.exec(path);
    const updated = world.onPost?.(path, body, world);
    return route.fulfill({ json: updated ?? (m ? find(m[1]) : {}) });
  });
}

export const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
