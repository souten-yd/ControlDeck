// 目的: 声と立ち絵の「状態 → 見せ方」（カードの印 13 通り・絞り込みと並び・大きなボタンの状態・人物の段と主ボタン・帯）が、
//       画面を持たない関数 castState.ts のまま正しい（画面と試験が同じ表を見る）。ブラウザ・ログインは使わない。
// 根拠: 2026-12-09 声と立ち絵の見直し（設計 §2-2 (d)・§5）。vitest が無いため Playwright の node 実行で単体試験にしている。
import { expect, test } from "@playwright/test";
import { bandParts, bigButton, cardState, counts, duration, filterPeople, hasBothTracks, personStep, sortPeople } from "../src/features/projectlab/cast/castState";
import { donePerson, imageSelect, linesSummary, person, summaryOf, voiceSelect, voiceTrial } from "./support/cast-mock";

const v = (x: unknown) => x as Parameters<typeof cardState>[0];

test("カードの印 13 通り", () => {
  const job = (kind: string, state: string, extra = {}) => person("x", "架空", { status: "working", flow: { voice: { stage: "design", job: { kind, state }, error: null, candidates: [], ...extra } } });
  const row = (view: unknown) => cardState(v(view)).row;
  expect(row(person("a", "a", { has_error: true, status: "working" }))).toBe(1);
  expect(row(voiceSelect("a", "a"))).toBe(2);
  expect(row(voiceTrial("a", "a"))).toBe(3);
  expect(row(imageSelect("a", "a"))).toBe(4);
  expect(row(person("a", "a", { status: "review", flow: { describe: { stage: "ready", job: null, error: null, caption: "", ref_text: "" } } }))).toBe(5);
  expect(row(job("voice_design", "running"))).toBe(6);
  expect(row(job("voice_design", "queued"))).toBe(7);
  expect(row(person("a", "a", { status: "draft" }))).toBe(8);
  expect(row(donePerson("a", "a", { lines_stale: true }))).toBe(9);
  expect(row(donePerson("a", "a", { lines_summary: linesSummary({ complete: false, review: 0 }) }))).toBe(10);
  expect(row(donePerson("a", "a"))).toBe(11);
  expect(row(donePerson("a", "a", { lines_summary: linesSummary({ review: 0 }) }))).toBe(12);
  expect(row(person("a", "a"))).toBe(13);
  const review = cardState(v(voiceSelect("a", "a")));
  expect(review.glow).toBe(true);
  expect(review.next).toBe("候補を選ぶ");
  // 9〜11 は 2〜8 と同時に起こる: 主の印の右に小さく足す
  expect(cardState(v(voiceSelect("a", "a", { lines_stale: true, lines_summary: linesSummary({ review: 2 }) }))).extra).toEqual(["台詞が古い", "要確認 2"]);
  expect(cardState(v(donePerson("a", "a", { lines_stale: true, lines_summary: linesSummary({ review: 2 }) }))).extra).toEqual(["要確認 2"]);
  // 作業中の台詞の進み
  const working = person("a", "a", { status: "working", flow: { lines: { job: { kind: "lines_rebuild", state: "running" }, progress: { done: 40, total: 120 } } } });
  expect(cardState(v(working)).next).toBe("台詞 40/120");
});

test("絞り込みと並び: 対応が要る → 作業中 → 直す途中 → 未着手 → 完了。同じ中は台帳の順", () => {
  const people = [person("idle", "未着手"), donePerson("done", "完了", { lines_summary: linesSummary({ review: 0 }) }), person("draft", "下書き", { status: "draft" }),
    voiceSelect("rev", "確認待ち"), person("work", "作業中", { status: "working" }), donePerson("stale", "古い", { lines_stale: true })];
  expect(sortPeople(v(people)).map((p) => p.person.id)).toEqual(["rev", "stale", "work", "draft", "idle", "done"]);
  expect(counts(v(people))).toEqual({ all: 6, todo: 2, done: 1 });
  expect(filterPeople(v(people), "todo", "").map((p) => p.person.id)).toEqual(["rev", "stale"]);
  expect(filterPeople(v(people), "done", "").map((p) => p.person.id)).toEqual(["done"]);
  expect(filterPeople(v(people), "all", "古").map((p) => p.person.id)).toEqual(["stale"]);
});

test("大きなボタンの状態", () => {
  const base = summaryOf();
  expect(bigButton(undefined, true).kind).toBe("none");
  expect(bigButton(summaryOf({ people: 0 }) as never, true).kind).toBe("none");
  const first = bigButton(summaryOf({}, { first_time: true, todo: { people: 12, rows: 1430, seconds: 7150, stale: 0, missing: 12, incomplete: 0, names: [] } }) as never, true);
  expect(first).toMatchObject({ kind: "action", title: "全員の台詞を作る", detail: "12 人・1,430 行・約 2.0 時間" });
  expect(bigButton(base as never, true)).toMatchObject({ kind: "action", title: "台詞を作り直す", detail: "声を変えた 3 人・412 行・約 34 分" });
  expect((bigButton(summaryOf({}, { todo: { people: 4, rows: 500, seconds: 2500, stale: 3, missing: 1, incomplete: 0, names: [] } }) as never, true) as { detail: string }).detail).toContain("声を変えた 3 人 + 新しい 1 人");
  expect(bigButton(summaryOf({}, { running: { people_total: 3, people_done: 1, current: { id: "p", name: "ゼロ", done: 40, total: 120 } } }) as never, true))
    .toMatchObject({ kind: "running", title: "台詞を作っています　2 / 3 人", detail: "いま: ゼロ 40/120 行" });
  expect(bigButton(summaryOf({}, { todo: { people: 0, rows: 0, seconds: 0, stale: 0, missing: 0, incomplete: 0, names: [] } }) as never, true)).toMatchObject({ kind: "ready", reviewRows: 14 });
  expect(bigButton(summaryOf({ with_voice: 0 }, { todo: { people: 0, rows: 0, seconds: 0, stale: 0, missing: 0, incomplete: 0, names: [] } }) as never, true).kind).toBe("no_voice");
  expect(bigButton(base as never, false).kind).toBe("no_permission");
  expect(bigButton(summaryOf({ addons: { sonic: { ok: false, state: "missing" }, media: { ok: true, state: "ok" } } }) as never, true).kind).toBe("no_sonic");
  expect(duration(25)).toBe("約 25 秒");
  expect(duration(5400)).toBe("約 1.5 時間");
});

test("Project Lab の帯: 人物が 0 人なら出さない・要対応の印を並べる", () => {
  expect(bandParts(summaryOf({ people: 0 }) as never)).toBeNull();
  const band = bandParts(summaryOf({ errors: 1 }) as never);
  expect(band?.count).toBe("130 人");
  expect(band?.parts.map((p) => p.text)).toEqual(["失敗 1", "確認待ち 1", "台詞が古い 3", "要確認の台詞 14 行"]);
  const off = bandParts(summaryOf({ addons: { sonic: { ok: false, state: "missing" }, media: { ok: true, state: "ok" } } }) as never);
  expect(off?.parts.map((p) => p.text)).toContain("SonicForge なし");
});

test("人物の段と主ボタンは常に 1 つ（声）", () => {
  const label = (view: unknown, o = {}) => { const s = personStep(v(view), o); return [s.now, s.primary?.label, s.busy?.label ?? null]; };
  expect(label(person("a", "a"))).toEqual(["0", "声を直す", null]);
  expect(label(donePerson("a", "a"))).toEqual(["0", "もう一度直す", null]);
  expect(label(person("a", "a", { status: "draft", request: { locked: false, fix: "voice" } }))).toEqual(["1", "候補を 4 本作る", null]);
  expect(label(person("a", "a", { status: "working", request: { locked: true, fix: "voice" }, flow: { voice: { stage: "design", job: { kind: "voice_design", state: "running" }, error: null, candidates: [] } } }), { hasNext: true }))
    .toEqual(["2", "次の人へ ›", "候補を作っています"]);
  expect(label(voiceSelect("a", "a"), { picked: null })).toEqual(["2", "候補を選んでください", null]);
  expect(personStep(v(voiceSelect("a", "a")), { picked: null }).primary?.disabled).toBe(true);
  expect(label(voiceSelect("a", "a"), { picked: 2 })).toEqual(["2", "候補 2 で試す", null]);
  expect(label(voiceTrial("a", "a"))).toEqual(["3", "採用する", null]);
  expect(label(donePerson("a", "a", { flow: { voice: { stage: "adopted", job: null, error: null, candidates: [] } } }), { justAdopted: true, hasNext: true })).toEqual(["4", "次の人へ ›", null]);
  expect(personStep(v(donePerson("a", "a", { flow: { voice: { stage: "adopted", job: null, error: null, candidates: [] } } })), { justAdopted: true }).secondary.map((s) => s.label)).toContain("この人の台詞だけ今すぐ作る");
  const failed = personStep(v(person("a", "a", { has_error: true, status: "working", request: { locked: true, fix: "voice" }, flow: { voice: { stage: "trial", job: null, error: "声が作れません", failed_kind: "voice_trial", candidates: [] } } })));
  expect([failed.now, failed.primary?.label, failed.error]).toEqual(["3", "もう一度", "声が作れません"]);
  expect(personStep(v(voiceSelect("a", "a", { all_rejected: true }))).primary?.label).toBe("作り直す");
  // 段の表示: 済んだ段は done・今は now
  expect(personStep(v(voiceTrial("a", "a"))).steps.map((s) => s.state)).toEqual(["done", "done", "done", "now", "todo"]);
});

test("人物の段と主ボタン（立ち絵・両方・新しい人物）", () => {
  const img = personStep(v(imageSelect("a", "a")), { track: "image" });
  expect([img.steps.length, img.primary?.label, img.primary?.disabled]).toEqual([4, "案を選んでください", true]);
  expect(personStep(v(imageSelect("a", "a", 3)), { track: "image" }).primary?.label).toBe("案 3 を採用する");
  expect(hasBothTracks(v(imageSelect("a", "a")))).toBe(true);
  expect(personStep(v(imageSelect("a", "a"))).track).toBe("image");   // 確認待ちの側（立ち絵）を表にする既定は defaultTrack
  const fresh = person("n", "新", { person: { origin: "new" } });
  const s = personStep(v(fresh));
  expect([s.track, s.steps.length, s.primary?.label]).toEqual(["new", 6, "立ち絵を作る"]);
  const ready = personStep(v(person("n", "新", { person: { origin: "new" }, status: "review", request: { locked: true, fix: "both" }, flow: { image: { stage: "adopted", job: null, error: null, candidates: [] }, describe: { stage: "ready", job: null, error: null, caption: "x", ref_text: "y" } } })));
  expect([ready.now, ready.primary?.label]).toEqual(["2", "この説明文で声を作る"]);
});
