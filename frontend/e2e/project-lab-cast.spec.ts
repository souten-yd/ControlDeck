// 目的: Project Lab「声と立ち絵」の画面が、一覧（状態の印・確認待ちの件数・作業列）と人物の画面（その段で押すボタン）を出し、320・1280 で横にはみ出さない。
// 根拠: 2026-12-09 利用者の依頼（声と立ち絵の見直しを画面のボタンだけで回す）。API は模擬する（本物の SonicForge・MediaForge は使わない）。
import { expect, test } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";

const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");
const person = (id: string, name: string, extra: Record<string, unknown>) => ({
  person: { id, name, group: "第一班", role: "司令官", profile: "", look: "", personality: "", speech_style: "", caption: "43歳の男性。低い声。",
    ref_text: "灰の傭兵団の代表だ。受け入れろとは言わない。", gender: "男", age: 43, image: "art/a.png", lines: "", voice_audio: "", origin: "existing" },
  status: "idle", has_error: false, request: null, flow: {}, current: {}, result: null, history: [], lines: [], warnings: [], all_rejected: false,
  display_image: "art/a.png", display_voice: "", ...extra,
});
const voiceReview = person("p1", "架空の司令官", {
  status: "review",
  request: { rid: "p1-1", at: "2026-12-09T12:00:00+0900", fix: "voice", gender: "男", age: 43, note: "もう少し低めで", image_prompt: "", locked: true },
  flow: { voice: { stage: "select", job: null, error: null, round: 1, notes: [], chosen: null, recommended: 2, readings: [], variant: 0,
    caption_used: "43歳の男性。低い声。", caption_by: { by: "llm", model: "local-llm" },
    candidates: [1, 2, 3, 4].map((i) => ({ index: i, seed: i, status: "ok", sec: 6, f0: 120, violations: i === 3 ? ["性別の高さ"] : [], cer: 0.05 * i, asset_id: `asset:${i}`, file: `.controldeck/cast/rounds/p1/voice-1/cand-${i}.wav`, star: false })) } },
});
const prevVer = { version: 1, at: "2026-12-08T10:00:00+0900", voice_name: "demo-p1", voice_id: "voice:old", caption: "43歳の男性。", ref_text: "x", seed: 11, round: 1,
  sample: ".controldeck/cast/adopted/p1/v1/voice-sample.wav", lines: [] };
const presetP1 = { ...prevVer, id: "p1", name: "架空の司令官", version: 2, at: "2026-12-09T16:00:00+0900", voice_id: "voice:new", seed: 12, candidate: 2, gender: "男", age: 43, readings: [],
  caption_source: { by: "llm", model: "local-llm" }, engine: {}, sample: ".controldeck/cast/adopted/p1/voice-sample.wav", previous: [prevVer] };
const presetP2 = { ...presetP1, id: "p2", name: "架空の副官", voice_name: "demo-p2", version: 1, previous: [] };
const idleZero = person("p3", "架空の整備士", { person: { ...person("p3", "架空の整備士", {}).person, gender: "", age: null, caption: "30歳前後の女性。平らな声。", look: "短い黒髪・義体の右腕", speech_style: "報告調" } });
const linesRows = [
  { id: "l1", stem: "l1", text: "状況を報告する。", status: "ok", cer: 0.02, added_ratio: 1, spoken_sec: 2, attempts: 1, reason: null, file: ".controldeck/cast/adopted/p4/lines/l1.wav" },
  { id: "l2", stem: "l2", text: "三番ゲート、閉鎖します。", status: "review", cer: 0.8, added_ratio: 1.3, spoken_sec: 4, attempts: 3, reason: "誤り率が高い", file: ".controldeck/cast/adopted/p4/lines/l2.wav" },
  { id: "l3", stem: "l3", text: "了解。", status: "ok", cer: 0, added_ratio: 1, spoken_sec: 1, attempts: 1, reason: null, file: ".controldeck/cast/adopted/p4/lines/l3.wav" },
  { id: "m1", stem: "m1", text: "〈ここは危ない〉", kind: "monologue", status: "skipped", cer: null, added_ratio: null, spoken_sec: null, attempts: 0, reason: "独白・鳴き声の印が付いているため外しました", file: "" },
];
const linesSummary = { ok: 2, review: 1, skipped: 1, pending: 0, total: 4, at: "2026-12-09T17:00:00+0900", complete: true, progress: { done: 3, total: 3 }, job: null, error: null };
const adoptedP4 = person("p4", "架空の通信士", {
  lines_summary: linesSummary,
  status: "done", current: { voice: { voice_name: "demo-p4", voice_id: "voice:new", sample: presetP1.sample, lines: [], at: presetP1.at, version: 2 } },
  preset: { ...presetP1, id: "p4", voice_name: "demo-p4" },
});
const overview = {
  people: [voiceReview, person("p2", "架空の副官", { status: "working", flow: {} }), idleZero, adoptedP4],
  counts: { review: 1, working: 1, idle: 1, done: 1 }, review_count: 1, presets: [presetP1, presetP2],
  queue: { pending: [], current: { project: "demo", id: "p2", kind: "image_generate", started_at: "x", step: "立ち絵の案 2/4 を作っています" }, waiting: 0 },
  gpu: { vram_used_bytes: 1e9, vram_total_bytes: 32e9, utilization_percent: 3, free_bytes: 31e9 },
};

const allLines = {
  people: [
    { id: "p4", name: "架空の通信士", ok: 40, review: 5, skipped: 2, pending: 0, total: 47, has_voice: true, version: 2, imported_voice: false, evaluated_at: "2026-12-09T17:00:00+0900", has_report: true, job: null, progress: null, error: null },
    { id: "p5", name: "架空の斥候", ok: 18, review: 0, skipped: 1, pending: 3, total: 22, has_voice: true, version: 0, imported_voice: true, evaluated_at: "2026-12-09T17:00:00+0900", has_report: true, job: { kind: "lines_rebuild", state: "running" }, progress: { done: 8, total: 20 }, error: null },
    { id: "p6", name: "架空の技師", ok: 0, review: 0, skipped: 0, pending: 12, total: 12, has_voice: false, version: null, imported_voice: false, evaluated_at: null, has_report: false, job: null, progress: null, error: null },
  ],
  total: { ok: 58, review: 5, skipped: 3, pending: 15, total: 81, people: 3, with_voice: 2, with_review: 1, working: 1 },
  voice_prefix: "demo-irodori-",
};
const bulkPlan = { action: "review", people: [{ id: "p4", name: "架空の通信士", rows: 5 }], excluded: [{ id: "p6", name: "架空の技師", reason: "採用した声も取り込んだ声もありません" }],
  rows: 5, seconds: 25, seconds_per_line: 5 };

for (const [width, height] of [[320, 700], [1280, 900]] as const) {
  test(`声と立ち絵: 一覧と人物の画面（${width}px）`, async ({ page, context }) => {
    test.skip(!hasSession(), "E2E credentials required");
    await page.setViewportSize({ width, height });
    await establishSession(page, context);
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/file/, (route) => route.fulfill({ body: PNG, contentType: "image/png" }));
    let reregistered = 0;
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/presets\/sonic-status$/, (route) =>
      route.fulfill({ json: { ok: true, status: { p1: "present", p2: "missing" } } }));
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/people\/p2\/voice\/reregister$/, (route) => { reregistered += 1; return route.fulfill({ json: overview.people[1] }); });
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/settings$/, (route) => route.fulfill({ json: { llm_model: "" } }));
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/people\/p1$/, (route) => route.fulfill({ json: voiceReview }));
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/import-candidates$/, (route) => route.fulfill({ json: { items: [{ path: "cast.json", people: 3 }] } }));
    let rereads: unknown[] = [];
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/people\/p4\/lines$/, (route) =>
      route.fulfill({ json: { report: { version: 2, complete: true, rows: linesRows }, summary: linesSummary, readings: [] } }));
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/people\/p4\/lines\/rebuild$/, (route) => { rereads.push(route.request().postDataJSON()); return route.fulfill({ json: adoptedP4 }); });
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/people\/p4$/, (route) => route.fulfill({ json: adoptedP4 }));
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/people\/p3$/, (route) => route.fulfill({ json: idleZero }));
    const bulkPosts: unknown[] = [];
    const importPosts: unknown[] = [];
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/lines\/overview$/, (route) => route.fulfill({ json: allLines }));
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/lines\/bulk\/plan$/, (route) => route.fulfill({ json: bulkPlan }));
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/lines\/bulk$/, (route) => { bulkPosts.push(route.request().postDataJSON()); return route.fulfill({ json: { ...bulkPlan, queued: [{ id: "p4", kind: "lines_rebuild" }] } }); });
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast\/voices\/import$/, (route) => { importPosts.push(route.request().postDataJSON()); return route.fulfill({ json: { prefix: "demo-irodori-", imported: [{ id: "p6", voice_name: "demo-irodori-p6", rows: 12 }], missing: [], ambiguous: [], has_preset: [] } }); });
    await page.route(/\/api\/v1\/project-lab\/projects\/demo\/cast$/, (route) => route.fulfill({ json: overview }));
    await page.goto("/project-lab/demo/cast");
    await expect(page.getByRole("heading", { name: "声と立ち絵" })).toBeVisible();
    await expect(page.getByText("確認待ち 1 件")).toBeVisible();
    await expect(page.getByText("立ち絵の案 2/4 を作っています")).toBeVisible();
    // 声のプリセット: 畳んだ節。開いたときだけ SonicForge の有無を確かめ、無い人にだけ登録し直しを出す。
    await expect(page.getByText("声のプリセット（2 人）")).toBeVisible();
    await expect(page.getByTestId("preset-state")).toHaveCount(0);
    await expect(page.getByTestId("lines-badge")).toHaveText(/台詞 2\/3 合格 · 要確認 1/);   // 一覧のカードの印
    await page.getByText("声のプリセット（2 人）").click();
    await expect(page.getByTestId("preset-state")).toHaveCount(2);
    await expect(page.getByRole("button", { name: "SonicForge に登録し直す" })).toHaveCount(1);
    await page.screenshot({ path: `test-results/project-lab-cast-presets-${width}.png`, fullPage: true });
    await page.getByText("声のプリセット（2 人）").click();   // 畳む（開いたままだと下の写真で一覧が隠れる）
    await page.screenshot({ path: `test-results/project-lab-cast-list-${width}.png` });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);

    await page.goto("/project-lab/demo/cast/p1");
    await expect(page.getByRole("button", { name: "この声で試す" }).first()).toBeVisible();
    await expect(page.getByText("候補が全部、判定で落ちました")).toHaveCount(0);
    await expect(page.getByRole("button", { name: /作り直す/ })).toBeVisible();
    await page.screenshot({ path: `test-results/project-lab-cast-person-${width}.png`, fullPage: true });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);

    // 人物の画面: 今の声に版と、畳んだ「前の版」（聴ける）。
    await page.goto("/project-lab/demo/cast/p4");
    await expect(page.getByText(/^版 2（/)).toBeVisible();
    await page.getByText("前の版（1）").click();
    await expect(page.getByTestId("preset-previous")).toHaveCount(1);
    // 全台詞: 合格・要確認・外した。要確認の行を上に出し、辞書を足して 1 行だけ読み直せる。
    await expect(page.getByText("合格 2 · 要確認 1 · 外した 1（全 4 行）")).toBeVisible();
    await expect(page.getByLabel("要確認の台詞").getByTestId("line-row")).toHaveCount(1);
    await page.getByPlaceholder("例: names-ja").fill("names-ja");
    await page.getByRole("button", { name: "この行を読み直す" }).click();
    await expect.poll(() => rereads.length).toBe(1);
    expect(rereads[0]).toEqual({ only: ["l2"], readings: ["names-ja"] });
    await page.getByText("全部の台詞（4）").click();
    await page.screenshot({ path: `test-results/project-lab-cast-previous-${width}.png`, fullPage: true });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);

    // 直す欄の初期値は今の設定（台帳に無ければ声の説明文の先頭から読む）。
    await page.goto("/project-lab/demo/cast/p3");
    await expect(page.getByRole("heading", { name: "キャラの設定" })).toBeVisible();
    await expect(page.locator("input[inputmode=numeric]")).toHaveCount(0);   // 直す方を選ぶまで欄は出さない
    await page.getByRole("radio", { name: "声" }).click();
    await expect(page.getByText("立ち絵の指示文を自分で書く")).toHaveCount(0);  // 声だけなら立ち絵の欄は出さない
    await expect(page.getByRole("combobox").filter({ has: page.locator("option[value='女']") }).first()).toHaveValue("女");
    await expect(page.locator("input[inputmode=numeric]")).toHaveValue("30");
    await page.screenshot({ path: `test-results/project-lab-cast-request-${width}.png`, fullPage: true });

    // 取り込みは、プロジェクトの中で見つかった一覧から選ぶ。
    await page.goto("/project-lab/demo/cast");
    await page.getByText("人物を取り込む").click();
    await expect(page.getByRole("combobox").filter({ has: page.locator("option[value='cast.json']") })).toHaveValue("cast.json");
    await page.screenshot({ path: `test-results/project-lab-cast-import-${width}.png`, fullPage: true });

    // 全員の台詞: 畳んだ節。人ごとの数・合計・絞り込み・見積もり（人数・行数・時間）を確かめてから作業列へ。
    await expect(page.getByTestId("all-lines-row")).toHaveCount(0);
    await page.getByText("全員の台詞", { exact: true }).click();
    await expect(page.getByTestId("all-lines-row")).toHaveCount(3);
    await expect(page.getByTestId("all-lines-total")).toHaveText(/3 人 · 合格 58\/78 · 要確認 5（1 人）· 外した 3 · 未評価 15/);
    await expect(page.getByTestId("all-lines-row").first()).toContainText("要確認 5");
    await expect(page.getByTestId("all-lines-row").nth(1)).toContainText("取り込んだ声（版 0）");
    await page.screenshot({ path: `test-results/project-lab-cast-all-lines-${width}.png`, fullPage: true });
    await page.getByLabel("要確認がある人だけ").check();
    await expect(page.getByTestId("all-lines-row")).toHaveCount(1);
    await page.getByLabel("要確認がある人だけ").uncheck();
    await page.getByRole("button", { name: "要確認の行だけ読み直す" }).click();
    await expect(page.getByTestId("bulk-plan")).toContainText("1 人 · 5 行 · 見込み 約 25 秒");
    await expect(page.getByText("対象にならない 1 人")).toBeVisible();
    await page.screenshot({ path: `test-results/project-lab-cast-all-lines-plan-${width}.png`, fullPage: true });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
    await page.getByRole("button", { name: "作業列へ入れる" }).click();
    await expect.poll(() => bulkPosts.length).toBe(1);
    expect(bulkPosts[0]).toEqual({ action: "review", ids: null });
    await page.getByRole("button", { name: "今の声を取り込む" }).first().click();   // 声の無い人 1 人だけ
    await expect.poll(() => importPosts.length).toBe(1);
    expect(importPosts[0]).toEqual({ ids: ["p6"], prefix: "demo-irodori-" });

    // 無い声は「登録し直す」で作業列へ入る（最後に押す。トーストが写真に写らないように）。
    await page.getByText("声のプリセット（2 人）").click();
    await page.getByRole("button", { name: "SonicForge に登録し直す" }).click();
    await expect.poll(() => reregistered).toBe(1);
  });
}
