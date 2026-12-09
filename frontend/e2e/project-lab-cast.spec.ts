// 目的: Project Lab「声と立ち絵」の画面（帯からの入口と行き来・一覧の大きなボタン 1 本とカード・確認の 1 枚・人物の段と下の主ボタン・その他・
//       SonicForge が使えないときの案内）が、設計（2026-12-09）どおりに出て、320・1280 で横にはみ出さず、押す物が 44px 以上である。
// 根拠: 2026-12-09 利用者「Project Lab から戻ってこれない」「1 人ずつ直してから、まとめて台詞を作る」。API は模擬する（SonicForge・MediaForge・実データは使わない）。
import { expect, test, type Page } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";
import { PNG, WAV, donePerson, imageSelect, linesSummary, mockCast, newWorld, noOverflow, person, summaryOf, voiceSelect, voiceTrial, type World } from "./support/cast-mock";

const SIZES = [[320, 700], [1280, 900]] as const;

async function setup(page: Page, context: Parameters<typeof establishSession>[1], width: number, height: number, world: World = newWorld()) {
  test.skip(!hasSession(), "E2E credentials required");
  await page.setViewportSize({ width, height });
  await establishSession(page, context);
  await page.addInitScript(() => {
    const w = window as unknown as { __plays: string[]; __pauses: number };
    w.__plays = []; w.__pauses = 0;
    HTMLMediaElement.prototype.play = function play() { w.__plays.push(this.src); return Promise.resolve(); };
    HTMLMediaElement.prototype.pause = function pause() { w.__pauses += 1; };
  });
  await mockCast(page, world);
  return world;
}
const shot = (page: Page, name: string, width: number) => page.screenshot({ path: `test-results/project-lab-cast-${name}-${width}.png` });
const plays = (page: Page) => page.evaluate(() => (window as unknown as { __plays: string[] }).__plays);

async function projectLab(page: Page, projects: { id: string; name: string }[]) {
  await page.route(/\/api\/v1\/project-lab\/settings$/, (r) => r.fulfill({ json: { allow_external_preview: false, project_root: "/CodeDEV" } }));
  await page.route(/\/api\/v1\/project-lab\/runs/, (r) => r.fulfill({ json: [] }));
  const sum = (p: { id: string; name: string }) => ({ ...p, description: "", createdBy: null, modifiedAt: "2026-12-09T06:00:00+00:00", technologies: [], git: null, diagnostics: [], capabilities: {}, artifactCount: 0, profileCount: 0 });
  await page.route(/\/api\/v1\/project-lab\/projects$/, (r) => r.fulfill({ json: projects.map(sum) }));
  for (const p of projects) {
    await page.route(new RegExp(`/api/v1/project-lab/projects/${p.id}$`), (r) => r.fulfill({ json: { ...sum(p), path: `/CodeDEV/${p.id}`, manifest: null, artifacts: [] } }));
  }
}

for (const [width, height] of SIZES) {
  test(`入口と行き来: 帯・パンくず・戻ってもう一度入れる（${width}px）`, async ({ page, context }) => {
    const world = await setup(page, context, width, height);
    world.summary = summaryOf({ people: 130, review: 1 }, { todo: { people: 2, rows: 100, seconds: 500, stale: 2, missing: 0, incomplete: 0, names: [] } });
    await projectLab(page, [{ id: "demo", name: "架空の砦" }]);
    await page.goto("/project-lab");
    const band = page.getByTestId("cast-band");
    await expect(band).toBeVisible();
    await expect(band).toContainText("声と立ち絵");
    await expect(band).toContainText("130 人");
    await expect(band).toContainText("確認待ち 1");
    await expect(band).toContainText("台詞が古い 2");
    expect((await band.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await shot(page, "band", width);
    expect(await noOverflow(page)).toBe(0);
    await band.click();
    await expect(page).toHaveURL(/\/project-lab\/demo\/cast$/);
    await expect(page.getByRole("heading", { name: "声と立ち絵" })).toBeVisible();
    // パンくず「（プロジェクト名）」→ Project Lab へ戻り、同じプロジェクトが選ばれ、帯が見える。もう一度入れる（再発防止）
    await page.getByRole("navigation", { name: "パンくず" }).getByRole("link", { name: "架空の砦" }).click();
    await expect(page).toHaveURL(/\/project-lab/);
    await expect(page.getByTestId("cast-band")).toBeVisible();
    await page.getByTestId("cast-band").click();
    await expect(page).toHaveURL(/\/project-lab\/demo\/cast$/);
    // 人物を開いたパンくずの「声と立ち絵」で一覧へ戻り、絞り込みが保たれる
    await page.getByRole("tab", { name: /対応が要る/ }).click();
    await expect(page).toHaveURL(/f=todo/);
    await page.getByRole("button", { name: "架空の司令官 を開く" }).click();
    await expect(page.getByTestId("person-detail")).toBeVisible();
    await page.getByRole("navigation", { name: "パンくず" }).getByRole("link", { name: "声と立ち絵" }).last().click();
    await expect(page.getByRole("tab", { name: /対応が要る/ })).toHaveAttribute("aria-selected", "true");
  });

  test(`入口: 人物が 0 人のプロジェクトでは帯が無く、情報の中から始められる（${width}px）`, async ({ page, context }) => {
    const world = await setup(page, context, width, height);
    world.summary = summaryOf({ people: 0, with_voice: 0, review: 0 });
    await projectLab(page, [{ id: "demo", name: "架空の砦" }]);
    await page.goto("/project-lab");
    await expect(page.getByRole("button", { name: "プロジェクト情報" })).toBeVisible();
    await expect(page.getByTestId("cast-band")).toHaveCount(0);
    await page.getByRole("button", { name: "プロジェクト情報" }).click();
    await page.getByRole("button", { name: "声と立ち絵を始める" }).click();
    await expect(page).toHaveURL(/\/project-lab\/demo\/cast$/);
  });

  test(`一覧: 大きなボタンの状態・確認の 1 枚・絞り込み・カード・消したもの（${width}px）`, async ({ page, context }) => {
    const world = await setup(page, context, width, height);
    await page.goto("/project-lab/demo/cast");
    const big = page.getByTestId("lines-button");
    // 2 回目以降
    await expect(big).toContainText("台詞を作り直す");
    await expect(big).toContainText("声を変えた 3 人・412 行・約 34 分");
    expect((await big.boundingBox())!.height).toBeGreaterThanOrEqual(56);
    // 消したもの（全員の台詞の表・作業列の帯・受け付ける・声のプリセットの畳み・今の声を聴く）が無い
    for (const t of ["全員の台詞", "作業列", "受け付ける", "今の声を聴く", "声のプリセット"]) await expect(page.getByText(t, { exact: true })).toHaveCount(0);
    await shot(page, "list", width);
    expect(await noOverflow(page)).toBe(0);
    // 確認の 1 枚: 人数・行数・時間・名前（理由ごと）。やめる = bulk を呼ばない
    await big.click();
    const sheet = page.getByTestId("bulk-sheet");
    await expect(sheet.getByTestId("bulk-numbers")).toHaveText("2 人 ・ 260 行 ・ 約 22 分");
    await expect(sheet).toContainText("声を変えた人（2）");
    await expect(sheet).toContainText("架空の斥候");
    await expect(sheet).toContainText("対象にならない 1 人");
    await shot(page, "bulk-sheet", width);
    await sheet.getByRole("button", { name: "やめる" }).click();
    expect(world.calls.filter((c) => c.path === "/lines/bulk")).toHaveLength(0);
    await big.click();
    await page.getByTestId("bulk-start").click();
    await expect.poll(() => world.calls.filter((c) => c.path === "/lines/bulk").length).toBe(1);
    expect(world.calls.find((c) => c.path === "/lines/bulk")?.body).toEqual({ action: "todo", ids: null });
    // 初回の文言
    world.summary = summaryOf({}, { first_time: true, todo: { people: 12, rows: 1430, seconds: 7150, stale: 0, missing: 12, incomplete: 0, names: [] } });
    await page.reload();
    await expect(page.getByTestId("lines-button")).toContainText("全員の台詞を作る");
    await expect(page.getByTestId("lines-button")).toContainText("12 人・1,430 行・約 2.0 時間");
    // 進みの箱 + 止める
    world.summary = summaryOf({}, { running: { people_total: 3, people_done: 1, current: { id: "p5", name: "架空の斥候", done: 40, total: 120 } } });
    await page.reload();
    const run = page.getByTestId("lines-running");
    await expect(run).toContainText("台詞を作っています　2 / 3 人");
    await expect(run).toContainText("いま: 架空の斥候 40/120 行");
    await shot(page, "running", width);
    await run.getByRole("button", { name: "止める" }).click();
    await expect.poll(() => world.calls.some((c) => c.path === "/lines/bulk/cancel")).toBe(true);
    await expect(run).toContainText("止めています（いまの 20 行の後）");
    // そろっています + 要確認を見る（絞り込みではなくその他の確認の 1 枚へ）
    world.summary = summaryOf({}, { todo: { people: 0, rows: 0, seconds: 0, stale: 0, missing: 0, incomplete: 0, names: [] } });
    await page.reload();
    await expect(page.getByTestId("lines-ready")).toContainText("台詞は今の声でそろっています");
    await expect(page.getByTestId("see-review")).toContainText("要確認 14 行を見る");
    // 声なし
    world.summary = summaryOf({ with_voice: 0 }, { todo: { people: 0, rows: 0, seconds: 0, stale: 0, missing: 0, incomplete: 0, names: [] } });
    await page.reload();
    await expect(page.getByText("声を採用すると、ここからまとめて台詞を作れます")).toBeVisible();
  });

  test(`一覧: カードの印・絞り込み・▶・名前で探す（${width}px）`, async ({ page, context }) => {
    const world = await setup(page, context, width, height);
    world.people = [...world.people, person("p6", "架空の技師", { has_error: true, status: "working", flow: { voice: { stage: "trial", job: null, error: "声が作れません", failed_kind: "voice_trial", candidates: [] } } }),
      person("p7", "架空の斥候長", { status: "draft", request: { locked: false, fix: "voice" } })];
    await page.goto("/project-lab/demo/cast");
    const card = (name: string) => page.getByTestId("person-card").filter({ hasText: name });
    await expect(card("架空の司令官")).toContainText("確認待ち");
    await expect(card("架空の司令官")).toContainText("候補を選ぶ");
    await expect(card("架空の斥候").first()).toContainText("台詞が古い");
    await expect(card("架空の通信士")).toContainText("要確認 1");
    await expect(card("架空の副官")).toContainText("作業中");
    await expect(card("架空の技師")).toContainText("失敗");
    await expect(card("架空の斥候長")).toContainText("直す途中");
    // 並び: 対応が要る人（確認待ち・失敗・台詞が古い・要確認）が先、作業中・直す途中・未着手が後
    await expect(page.getByTestId("person-card").first()).toContainText("確認待ち");
    await expect(page.getByTestId("person-card").last()).not.toContainText("失敗");
    // 絞り込み 3 つ・数が合う
    await expect(page.getByRole("tab")).toHaveCount(3);
    await page.getByRole("tab", { name: /対応が要る/ }).click();
    await expect(page.getByTestId("person-card")).toHaveCount(4);   // 失敗・確認待ち・台詞が古い・要確認の台詞
    await page.getByRole("tab", { name: /完了/ }).click();
    await expect(page.getByText("該当する人物はいません。")).toBeVisible();
    await page.getByRole("tab", { name: /全員/ }).click();
    // ▶ で鳴り、人物は開かない。別の ▶ で前が止まる（共有の再生器）
    const plays0 = card("架空の通信士").getByTestId("play");
    await plays0.click();
    await expect(page).toHaveURL(/\/cast$/);
    expect((await plays(page)).length).toBe(1);
    await expect(plays0).toHaveAttribute("aria-pressed", "true");
    await card("架空の斥候").first().getByTestId("play").click();
    await expect(plays0).toHaveAttribute("aria-pressed", "false");
    expect((await plays(page)).length).toBe(2);
    expect(await page.evaluate(() => (window as unknown as { __pauses: number }).__pauses)).toBeGreaterThanOrEqual(1);
    // 名前で探す: 20 人では出ない・21 人で出る
    await expect(page.getByLabel("名前で探す")).toHaveCount(0);
    world.people = [...world.people, ...Array.from({ length: 21 - world.people.length + 0 }, (_, i) => person(`f${i}`, `架空の兵${i}`))];
    expect(world.people.length).toBe(21);
    await page.reload();
    await page.getByLabel("名前で探す").fill("兵3");
    await expect(page.getByTestId("person-card")).toHaveCount(1);
    await shot(page, "cards", width);
    expect(await noOverflow(page)).toBe(0);
  });

  test(`一覧: 人物 0 人は取り込みと新しい人物が中央に出る（${width}px）`, async ({ page, context }) => {
    const world = await setup(page, context, width, height);
    world.people = []; world.summary = summaryOf({ people: 0 });
    await page.goto("/project-lab/demo/cast");
    await expect(page.getByTestId("no-people")).toContainText("まだ人物がいません");
    await expect(page.getByText("人物を取り込む", { exact: true })).toBeVisible();
    await expect(page.getByText("新しい人物を作る", { exact: false })).toBeVisible();
    await expect(page.getByTestId("lines-button")).toHaveCount(0);
  });

  test(`人物: 声の段ごとの主ボタン・下書きの保存・選ぶ・試す・採用・次の人へ（${width}px）`, async ({ page, context }) => {
    const world = await setup(page, context, width, height);
    // ①聞く → ②直す: 「声を直す」で下書き、「候補を 4 本作る」で request → submit の順
    world.onPost = (path, body, w) => {
      if (path === "/people/p3/request") { w.people[2] = person("p3", "架空の整備士", { status: "draft", request: { ...(body as object), locked: false, rid: null, at: "x" }, person: { caption: "30歳前後の女性。平らな声。", gender: "", age: null } }); return w.people[2]; }
      return undefined;
    };
    await page.goto("/project-lab/demo/cast/p3");
    const primary = page.getByTestId("primary-action");
    await expect(page.getByTestId("stepper").locator("[aria-current=step]")).toContainText("聞く");
    await expect(primary).toHaveText("声を直す");
    await expect(page.getByTestId("warnings")).toHaveCount(0);   // 黄色の注意は ②直す の中だけ
    await shot(page, "person-hear", width);
    await primary.click();
    await expect(primary).toHaveText("候補を 4 本作る");
    await expect(page.getByTestId("stepper").locator("[aria-current=step]")).toContainText("直す");
    await expect(page.getByLabel("年齢")).toHaveValue("30");   // 初期値は今の設定
    await page.getByLabel("どう直したいか").fill("もう少し低めで");
    await shot(page, "person-fix", width);
    await primary.click();
    await expect.poll(() => world.calls.some((c) => c.path === "/people/p3/submit")).toBe(true);
    const seq = world.calls.filter((c) => c.path.startsWith("/people/p3/")).map((c) => `${c.method} ${c.path}`);
    expect(seq.at(-1)).toBe("POST /people/p3/submit");   // request → submit の順
    expect(seq.slice(0, -1).every((x) => x === "PUT /people/p3/request")).toBe(true);
    const puts = world.calls.filter((c) => c.path === "/people/p3/request");
    expect(puts.at(-1)?.body).toMatchObject({ fix: "voice", note: "もう少し低めで", age: 30 });   // 欄を離れたとき・押したときに下書きが保存される
    // 既定では誤り率・F0・seed・記録が見えない（エキスパートで見える）
    await page.goto("/project-lab/demo/cast/p1");
    await expect(primary).toHaveText("候補を選んでください");
    await expect(primary).toBeDisabled();
    await expect(page.getByText(/誤り率|F0|seed/)).toHaveCount(0);
    await expect(page.getByTestId("all-rejected")).toHaveCount(0);
    await page.getByRole("radio", { name: /候補 2/ }).click();
    await expect(primary).toHaveText("候補 2 で試す");
    await expect(page.getByText("性別が合わない")).toBeVisible();   // 判定で落ちた候補は日本語の理由
    await shot(page, "person-select", width);
    const bar = await page.getByTestId("action-bar").boundingBox();
    expect(bar!.y + bar!.height).toBeLessThanOrEqual(height + 1);   // 画面の下で隠れない
    expect((await primary.boundingBox())!.height).toBeGreaterThanOrEqual(52);
    await primary.click();
    await expect.poll(() => world.calls.find((c) => c.path === "/people/p1/voice/pick")?.body).toEqual({ index: 2 });
    // どれも違う → 作り直す: 注文の欄が開き、主ボタンが変わり、voice/redo に注文が入る
    await page.getByRole("button", { name: "どれも違う → 作り直す" }).click();
    await expect(primary).toHaveText("この注文で 4 本作り直す");
    await page.getByLabel(/足したい注文/).fill("もっと落ち着いて");
    await primary.click();
    await expect.poll(() => world.calls.find((c) => c.path === "/people/p1/voice/redo")?.body).toEqual({ note: "もっと落ち着いて" });
    // ④試す → 採用する → ⑤ 次の人へ
    world.people = [voiceTrial("p9", "架空の伝令"), ...world.people.filter((p) => p.person.id !== "p9")];
    world.onPost = (path, _b, w) => {
      if (path === "/people/p9/voice/adopt") { w.people[0] = donePerson("p9", "架空の伝令", { flow: { voice: { stage: "adopted", job: null, error: null, candidates: [] } } }); return w.people[0]; }
      return undefined;
    };
    await page.goto("/project-lab/demo/cast/p9");
    await expect(primary).toHaveText("採用する");
    await expect(page.getByTestId("stepper").locator("[aria-current=step]")).toContainText("試す");
    await page.getByTestId("person-detail").getByTestId("play").first().click();
    await primary.click();
    await expect(page.getByTestId("adopted-note")).toContainText("台詞は一覧の「台詞を作り直す」でまとめて作れます");
    await expect(primary).toHaveText("次の人へ ›");
    await page.getByRole("button", { name: "この人の台詞だけ今すぐ作る" }).click();
    await expect.poll(() => world.calls.some((c) => c.path === "/people/p9/lines/rebuild")).toBe(true);
    await shot(page, "person-adopted", width);
    await primary.click();
    await expect(page).not.toHaveURL(/\/cast\/p9/);
    expect(await noOverflow(page)).toBe(0);
  });

  test(`人物: 失敗は 1 回だけ・立ち絵は 1 段で採用・台詞の節（${width}px）`, async ({ page, context }) => {
    const world = await setup(page, context, width, height);
    world.people = [
      person("e1", "架空の兵長", { has_error: true, status: "working", request: { locked: true, fix: "voice", rid: "r", at: "x", gender: "男", age: 40, note: "", image_prompt: "" },
        flow: { voice: { stage: "trial", job: null, error: "声を作れません（invalid_voice_cast）", failed_kind: "voice_trial", candidates: [] } } }),
      imageSelect("i1", "架空の斥候長"), donePerson("p4", "架空の通信士"), donePerson("p5", "架空の斥候", { lines_stale: true, lines_summary: linesSummary({ version: 1, review: 0 }) })];
    await page.goto("/project-lab/demo/cast/e1");
    await expect(page.getByTestId("step-error")).toHaveCount(1);
    await expect(page.getByText("invalid_voice_cast")).toHaveCount(1);
    await expect(page.getByTestId("primary-action")).toHaveText("もう一度");
    await page.getByTestId("primary-action").click();
    await expect.poll(() => world.calls.find((c) => c.path === "/people/e1/retry")?.body).toEqual({ target: "voice" });
    // 立ち絵: 案をタップ → 「案 3 を採用する」。両方のとき切り替えの橙の点が確認待ちの側に付く
    await page.goto("/project-lab/demo/cast/i1");
    await expect(page.getByRole("tab", { name: "立ち絵" })).toBeVisible();
    await expect(page.getByRole("tab", { name: "立ち絵" }).locator("span[aria-hidden]")).toHaveCount(1);
    await expect(page.getByRole("tab", { name: "声" }).locator("span[aria-hidden]")).toHaveCount(0);
    await expect(page.getByTestId("primary-action")).toBeDisabled();
    world.onPost = (path, _b, w) => { if (path === "/people/i1/image/pick") { w.people[1] = imageSelect("i1", "架空の斥候長", 3); return w.people[1]; } return undefined; };
    await page.getByRole("button", { name: "案 3" }).click();
    await expect.poll(() => world.calls.some((c) => c.path === "/people/i1/image/pick")).toBe(true);
    await expect(page.getByTestId("primary-action")).toHaveText("案 3 を採用する");
    await shot(page, "person-image", width);
    await page.getByTestId("primary-action").click();
    await expect.poll(() => world.calls.some((c) => c.path === "/people/i1/image/adopt")).toBe(true);
    // 台詞の節: 要確認があると開いている・「読み直す」で {only:[id], readings}
    await page.goto("/project-lab/demo/cast/p4");
    await expect(page.getByTestId("lines-fold")).toHaveAttribute("open", "");
    await expect(page.getByTestId("line-heard")).toContainText("平和します");
    await page.getByRole("button", { name: "読み直す" }).first().click();
    await expect.poll(() => world.calls.find((c) => c.path === "/people/p4/lines/rebuild")?.body).toEqual({ only: ["l2"], readings: [] });
    await shot(page, "person-lines", width);
    // 「これでよい」: 要確認の行と音のある読み飛ばしの行に出る。押すと合格になり「人が OK」と「取り消す」が出る
    await expect(page.getByTestId("line-accept")).toHaveCount(2);
    const accept = page.getByTestId("line-row").filter({ hasText: "三番ゲート" }).getByTestId("line-accept");
    expect((await accept.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await accept.click();
    await expect.poll(() => world.calls.some((c) => c.path === "/people/p4/lines/l2/accept")).toBe(true);
    await expect(page.getByTestId("line-accepted")).toContainText("人が OK");
    await expect(page.getByTestId("line-accept")).toHaveCount(1);
    expect(await noOverflow(page)).toBe(0);
    await page.getByTestId("line-accepted").scrollIntoViewIfNeeded();
    await shot(page, "person-lines-accepted", width);
    await page.getByRole("button", { name: "取り消す" }).click();
    await expect.poll(() => world.calls.some((c) => c.path === "/people/p4/lines/l2/accept/undo")).toBe(true);
    await expect(page.getByTestId("line-accepted")).toHaveCount(0);
    await expect(page.getByTestId("line-accept")).toHaveCount(2);
    // 台詞が古いと黄色の 1 行
    await page.goto("/project-lab/demo/cast/p5");
    await page.getByTestId("lines-fold").locator("summary").first().click();
    await expect(page.getByTestId("lines-stale")).toContainText("台詞は前の声のままです。");
    expect(await noOverflow(page)).toBe(0);
  });

  test(`その他: 各項目が開き、今と同じ API が飛ぶ・確認の 1 枚（${width}px）`, async ({ page, context }) => {
    const world = await setup(page, context, width, height);
    world.presets = [{ id: "p4", name: "架空の通信士", voice_name: "demo-p4", version: 2, at: "2026-12-09T16:00:00+0900", sample: "" }];
    await page.goto("/project-lab/demo/cast");
    const other = page.getByRole("button", { name: "その他" });
    await other.click();
    const dialog = page.getByRole("dialog");
    await shot(page, "other", width);
    for (const t of ["人物を取り込む", "新しい人物を作る", "今の声を SonicForge から取り込む", "声のプリセット（1 人）", "要確認の行だけ読み直す（14 行）", "全員の台詞を作り直す", "今の音を評価し直す（ASR）", "手元の LLM のモデル", "Irodori（声のモデル）の注意", "作業の列"]) {
      await expect(dialog.getByText(t, { exact: false }).first()).toBeVisible();
    }
    // 採用したら台詞も作る（既定は切）
    const sw = dialog.getByRole("switch", { name: "採用したら台詞も作る" });
    await expect(sw).toHaveAttribute("aria-checked", "false");
    await sw.click();
    await expect.poll(() => world.calls.find((c) => c.path === "/settings")?.body).toEqual({ auto_lines_after_adopt: true });
    // 取り込み
    await dialog.getByText("人物を取り込む").click();
    await page.getByRole("dialog").getByRole("button", { name: "取り込む", exact: true }).click();
    await expect.poll(() => world.calls.find((c) => c.path === "/import")?.body).toEqual({ path: "cast.json" });
    await page.getByRole("dialog").getByText("今の声を SonicForge から取り込む").click();
    await page.getByRole("button", { name: /声がまだ無い .* 人を取り込む/ }).click();
    await expect.poll(() => world.calls.find((c) => c.path === "/voices/import")?.body).toEqual({ ids: null, prefix: "demo-irodori-" });
    // 全員の台詞を作り直す: 赤字の注意つきの確認 → 全 ID を渡す
    world.plan = { ...world.plan, action: "rebuild" };
    await page.getByRole("button", { name: "‹ その他" }).click();
    await page.getByRole("dialog").getByText("全員の台詞を作り直す").click();
    await expect(page.getByTestId("bulk-sheet")).toContainText("今の声で合っている台詞も、全部作り直します。");
    await page.getByTestId("bulk-start").click();
    await expect.poll(() => (world.calls.find((c) => c.path === "/lines/bulk")?.body as { action: string; ids: string[] })?.action).toBe("rebuild");
    expect((world.calls.find((c) => c.path === "/lines/bulk")?.body as { ids: string[] }).ids).toHaveLength(world.people.length);
    // 要確認の行だけ読み直す
    world.plan = { ...world.plan, action: "review" };
    await other.click();
    await page.getByRole("dialog").getByText("要確認の行だけ読み直す").click();
    await expect(page.getByTestId("bulk-sheet")).toBeVisible();
    await expect(page.getByTestId("bulk-sheet")).not.toContainText("今の声で合っている台詞も");
  });

  test(`SonicForge が無いとき: 声の段のボタンを出さず案内を出す。MediaForge が無いと立ち絵も同様（${width}px）`, async ({ page, context }) => {
    const world = await setup(page, context, width, height);
    world.summary = summaryOf({ addons: { sonic: { ok: false, state: "missing" }, media: { ok: true, state: "ok" } } });
    await projectLab(page, [{ id: "demo", name: "架空の砦" }]);
    await page.goto("/project-lab");
    await expect(page.getByTestId("cast-band")).toContainText("SonicForge なし");   // 帯は出し、印で分かる
    await page.goto("/project-lab/demo/cast");
    await expect(page.getByTestId("addon-notice-sonic")).toContainText("声を作るには SonicForge が要ります（設定の機能から入れる）");
    await expect(page.getByTestId("lines-button")).toHaveCount(0);   // まとめて台詞を作るボタンも出さない
    await page.goto("/project-lab/demo/cast/p1");
    await expect(page.getByTestId("action-bar").getByTestId("addon-notice-sonic")).toBeVisible();
    await expect(page.getByTestId("primary-action")).toHaveCount(0);
    await shot(page, "no-sonic", width);
    // 立ち絵の担い手だけが無い
    world.summary = summaryOf({ addons: { sonic: { ok: true, state: "ok" }, media: { ok: false, state: "disabled" } } });
    world.people = [imageSelect("i1", "架空の斥候長")];
    await page.goto("/project-lab/demo/cast/i1");
    await page.getByRole("tab", { name: "立ち絵" }).click();
    await expect(page.getByTestId("addon-notice-media")).toContainText("立ち絵を作るには MediaForge が要ります");
    await expect(page.getByTestId("primary-action")).toHaveCount(0);
    await page.getByRole("tab", { name: "声" }).click();
    await expect(page.getByTestId("addon-notice-media")).toHaveCount(0);   // 声の段は SonicForge だけで進められる
  });

  test(`見た目: エキスパートの切と入・ダークとライト・押す物は 44px 以上（${width}px）`, async ({ page, context }) => {
    const world = await setup(page, context, width, height);
    await page.goto("/project-lab/demo/cast/p1");
    await page.getByRole("radio", { name: /候補 2/ }).click();
    for (const el of [page.getByTestId("primary-action"), page.getByTestId("person-detail").getByTestId("play").first(), page.getByRole("radio", { name: /候補 2/ })]) {
      expect((await el.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    }
    await page.evaluate(() => localStorage.setItem("control-deck:commander-expert", "1"));
    await page.reload();
    await expect(page.getByText(/誤り率 0\.\d\d/).first()).toBeVisible();   // エキスパートで数値が見える
    await expect(page.getByText("記録")).toBeVisible();
    await shot(page, "person-expert", width);
    expect(await noOverflow(page)).toBe(0);
    await page.evaluate(() => localStorage.setItem("control-deck:commander-expert", "0"));
    for (const scheme of ["dark", "light"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await page.goto("/project-lab/demo/cast");
      await expect(world.people.length).toBeGreaterThan(0);
      await expect(page.getByTestId("person-card").first()).toBeVisible();   // 読み込み中を撮らない（dev-check の画面レビューで 1 度落ちた）
      await shot(page, `list-${scheme}`, width);
      expect(await noOverflow(page)).toBe(0);
    }
  });
}
void PNG; void WAV;
