/** 声と立ち絵の「状態 → 見せ方」を決める関数（画面を持たない。単体試験は e2e/project-lab-cast-state.spec.ts）。
 *  カード・絞り込み・並び・人物の画面の段が、同じ関数を使う（設計 2026-12-09 §2-2 (d)・§5）。 */
import type { BulkAction, CastPersonView, CastSummary } from "../../../api/projectCast";

export const JOB_LABEL: Record<string, string> = {
  voice_design: "声の候補を作成", voice_trial: "台詞で試作", voice_adopt: "声を登録", voice_cleanup: "仮の声を片付け", voice_reregister: "声を登録し直し",
  lines_rebuild: "台詞を作成", lines_asr: "今の音を評価", image_prompt: "立ち絵の指示文を作成", image_generate: "立ち絵を作成", describe: "声の説明文を作成",
};

export function duration(seconds: number): string {
  if (seconds < 90) return `約 ${Math.max(1, Math.round(seconds))} 秒`;
  const minutes = Math.round(seconds / 60);
  return minutes < 90 ? `約 ${minutes} 分` : `約 ${(minutes / 60).toFixed(1)} 時間`;
}

// ---------------------------------------------------------------- カードの状態

export type Tone = "fail" | "review" | "work" | "queue" | "draft" | "stale" | "warn" | "done" | "idle";
export interface CardState {
  /** 表の行番号（設計 2-2 (d)・1〜13） */
  row: number;
  tone: Tone;
  label: string;
  next: string;
  /** 主の印の右に小さく足す（「台詞が古い」「要確認 2」）。主の印が同じ内容なら入らない */
  extra: string[];
  glow: boolean;
  needsAction: boolean;
  /** 並び: 0 対応が要る・1 作業中・順番待ち・2 直す途中・3 未着手・4 完了 */
  rank: number;
}

/** 台詞 N/M（M は外した行を除く） */
export function linesCount(view: CastPersonView): string {
  const s = view.lines_summary;
  if (!s || s.total <= 0) return "";
  return `台詞 ${s.ok}/${s.total - s.skipped}`;
}

function awaiting(view: CastPersonView): "voice_select" | "voice_trial" | "image" | "describe" | null {
  const { voice, image, describe } = view.flow;
  if (voice && !voice.job && !voice.error && voice.stage === "select") return "voice_select";
  if (voice && !voice.job && !voice.error && voice.stage === "trial" && voice.trial) return "voice_trial";
  if (image && !image.job && !image.error && (image.stage === "select" || image.stage === "picked")) return "image";
  if (describe && !describe.job && !describe.error && describe.stage === "ready") return "describe";
  return null;
}

function activeJob(view: CastPersonView): { kind: string; state: string; progress?: string } | null {
  for (const [name, fl] of Object.entries(view.flow)) {
    const job = fl?.job;
    if (!job) continue;
    const pg = name === "lines" ? (fl as unknown as { progress?: { done: number; total: number } | null }).progress : null;
    return { kind: job.kind, state: job.state, progress: pg && pg.total > 0 ? `台詞 ${pg.done}/${pg.total}` : undefined };
  }
  const job = view.lines_summary?.job;
  if (job) {
    const pg = view.lines_summary?.progress;
    return { kind: job.kind, state: job.state, progress: pg && pg.total > 0 ? `台詞 ${pg.done}/${pg.total}` : undefined };
  }
  return null;
}

export function cardState(view: CastPersonView): CardState {
  const ls = view.lines_summary;
  const reviewRows = ls?.review ?? 0;
  const stale = Boolean(view.lines_stale);
  const incomplete = Boolean(ls && ls.total > 0 && !ls.complete && !ls.job);
  const lines = linesCount(view);
  const extraAll = [stale && "台詞が古い", incomplete && "台詞が途中", reviewRows > 0 && `要確認 ${reviewRows}`].filter(Boolean) as string[];
  const mk = (row: number, tone: Tone, label: string, next: string, o: Partial<CardState> = {}): CardState => ({
    row, tone, label, next, extra: [], glow: false, needsAction: false, rank: 2, ...o,
  });
  const withExtra = (state: CardState, drop: string[] = []): CardState => ({ ...state, extra: extraAll.filter((x) => !drop.includes(x)) });

  if (view.has_error) return withExtra(mk(1, "fail", "失敗", "開いてもう一度", { needsAction: true, rank: 0 }));
  if (view.status === "review") {
    const a = awaiting(view);
    const next = a === "voice_trial" ? "試した声を聞く" : a === "image" ? "立ち絵を選ぶ" : a === "describe" ? "説明文を確かめる" : "候補を選ぶ";
    const row = a === "voice_trial" ? 3 : a === "image" ? 4 : a === "describe" ? 5 : 2;
    return withExtra(mk(row, "review", "確認待ち", next, { glow: true, needsAction: true, rank: 0 }));
  }
  const job = activeJob(view);
  if (job) {
    const text = job.progress ?? JOB_LABEL[job.kind] ?? job.kind;
    return job.state === "running"
      ? withExtra(mk(6, "work", "作業中", text, { rank: 1 }))
      : withExtra(mk(7, "queue", "順番待ち", JOB_LABEL[job.kind] ?? job.kind, { rank: 1 }));
  }
  if (view.status === "draft") return withExtra(mk(8, "draft", "直す途中", "続きを書く"));
  if (stale) return withExtra(mk(9, "stale", "台詞が古い", "まとめて作り直せます", { needsAction: true, rank: 0 }), ["台詞が古い"]);
  if (incomplete) return withExtra(mk(10, "stale", "台詞が途中", lines || "台詞が途中で止まりました", { needsAction: true, rank: 0 }), ["台詞が途中"]);
  if (reviewRows > 0) return withExtra(mk(11, "warn", `要確認 ${reviewRows}`, lines, { needsAction: true, rank: 0 }), [`要確認 ${reviewRows}`]);
  if (view.status === "done") return mk(12, "done", "完了", lines, { rank: 4 });
  if (view.status === "working" || view.status === "submitted") return withExtra(mk(6, "work", "作業中", "", { rank: 1 }));
  return mk(13, "idle", "未着手", "", { rank: 3 });
}

export type CastFilter = "all" | "todo" | "done";

export function matchesFilter(view: CastPersonView, filter: CastFilter, state: CardState = cardState(view)): boolean {
  if (filter === "all") return true;
  if (filter === "todo") return state.needsAction;
  return view.status === "done" && !state.needsAction && !view.has_error;
}

/** 対応が要る → 作業中・順番待ち → 直す途中 → 未着手 → 完了。同じ中は台帳の順（安定な並べ替え）。 */
export function sortPeople(people: CastPersonView[]): CastPersonView[] {
  return people.map((view, index) => ({ view, index, rank: cardState(view).rank }))
    .sort((a, b) => a.rank - b.rank || a.index - b.index).map((x) => x.view);
}

export function filterPeople(people: CastPersonView[], filter: CastFilter, query: string): CastPersonView[] {
  const q = query.trim().toLowerCase();
  return sortPeople(people).filter((p) => matchesFilter(p, filter) && (!q || [p.person.name, p.person.role, p.person.group, p.person.id].some((t) => (t ?? "").toLowerCase().includes(q))));
}

export const SEARCH_THRESHOLD = 20;

export function counts(people: CastPersonView[]) {
  let todo = 0; let done = 0;
  for (const p of people) {
    const s = cardState(p);
    if (s.needsAction) todo += 1;
    if (matchesFilter(p, "done", s)) done += 1;
  }
  return { all: people.length, todo, done };
}

// ---------------------------------------------------------------- 大きなボタン

export type BigButton =
  | { kind: "none" }
  | { kind: "running"; title: string; detail: string; fraction: number }
  | { kind: "action"; title: string; detail: string; action: BulkAction }
  | { kind: "ready"; reviewRows: number }
  | { kind: "no_voice" }
  | { kind: "no_permission" }
  | { kind: "no_sonic"; state: string };

export function bigButton(summary: CastSummary | undefined, canRun: boolean): BigButton {
  if (!summary || summary.people === 0) return { kind: "none" };
  const run = summary.lines.running;
  if (run) {
    const cur = run.current;
    const fraction = cur.total > 0 ? cur.done / cur.total : 0;
    return { kind: "running", title: `台詞を作っています　${Math.min(run.people_done + 1, run.people_total)} / ${run.people_total} 人`,
      detail: `いま: ${cur.name} ${cur.done}/${cur.total} 行`, fraction };
  }
  const t = summary.lines.todo;
  if (t.people > 0) {
    if (!canRun) return { kind: "no_permission" };
    if (!summary.addons.sonic.ok) return { kind: "no_sonic", state: summary.addons.sonic.state };
    const first = summary.lines.first_time;
    const parts: string[] = [];
    if (t.stale > 0) parts.push(`声を変えた ${t.stale} 人`);
    if (t.missing > 0) parts.push(first || parts.length === 0 ? `${t.missing} 人` : `新しい ${t.missing} 人`);
    if (t.incomplete > 0) parts.push(`途中で止まった ${t.incomplete} 人`);
    const who = first ? `${t.people} 人` : parts.join(" + ");
    return { kind: "action", action: "todo", title: first ? "全員の台詞を作る" : "台詞を作り直す",
      detail: `${who}・${t.rows.toLocaleString("ja-JP")} 行・${duration(t.seconds)}` };
  }
  if (summary.with_voice === 0) return { kind: "no_voice" };
  return { kind: "ready", reviewRows: summary.lines.review_rows };
}

// ---------------------------------------------------------------- Project Lab の帯

export interface BandPart { text: string; tone: "review" | "stale" | "warn" | "fail" | "work" | "plain" }

/** 人物が 0 人（または要約が無い）ときは null = 帯を出さない。 */
export function bandParts(summary: CastSummary | undefined): { count: string; parts: BandPart[] } | null {
  if (!summary || summary.people === 0) return null;
  const parts: BandPart[] = [];
  if (summary.errors > 0) parts.push({ text: `失敗 ${summary.errors}`, tone: "fail" });
  if (summary.review > 0) parts.push({ text: `確認待ち ${summary.review}`, tone: "review" });
  const stale = summary.lines.todo.stale + summary.lines.todo.incomplete;
  if (stale > 0) parts.push({ text: `台詞が古い ${stale}`, tone: "stale" });
  if (summary.lines.review_rows > 0) parts.push({ text: `要確認の台詞 ${summary.lines.review_rows} 行`, tone: "warn" });
  const run = summary.lines.running;
  if (run) parts.push({ text: `作業中: 台詞 ${run.current.done}/${run.current.total}（${run.current.name}）`, tone: "work" });
  if (!summary.addons.sonic.ok) parts.push({ text: "SonicForge なし", tone: "warn" });
  return { count: `${summary.people} 人`, parts };
}

// ---------------------------------------------------------------- 人物の段と主ボタン

export type StepState = "done" | "now" | "todo";
export interface PersonStep {
  track: "voice" | "image" | "new";
  steps: { key: string; label: string; state: StepState }[];
  /** 今の段（steps の key） */
  now: string;
  busy: { label: string; queued: boolean } | null;
  error: string | null;
  primary: { label: string; action: string; disabled?: boolean } | null;
  secondary: { label: string; action: string }[];
  /** この段を進めるのに要る担い手 */
  needs: "sonic" | "media" | "both" | null;
}

const VOICE_STEPS = ["聞く", "直す", "選ぶ", "試す", "採用"];
const IMAGE_STEPS = ["見る", "直す", "選ぶ", "採用"];
const NEW_STEPS = ["設定", "立ち絵", "説明文", "声を選ぶ", "試す", "採用"];

function stepsOf(labels: string[], at: number): PersonStep["steps"] {
  return labels.map((label, i) => ({ key: String(i), label, state: i < at ? "done" : i === at ? "now" : "todo" }));
}

const FAILED_VOICE_AT: Record<string, number> = { voice_design: 2, voice_trial: 3, voice_adopt: 4 };

export interface StepOptions {
  track?: "voice" | "image";
  /** この画面で「採用する」を押した直後（⑤を見せる） */
  justAdopted?: boolean;
  /** 候補の行を選んだ番号（無ければ選ぶ前） */
  picked?: number | null;
  /** 次の人（無ければ「一覧へ」） */
  hasNext?: boolean;
}

function blank(track: PersonStep["track"], labels: string[], at: number): PersonStep {
  return { track, steps: stepsOf(labels, at), now: String(at), busy: null, error: null, primary: null, secondary: [], needs: null };
}

export function defaultTrack(view: CastPersonView): "voice" | "image" {
  const a = awaiting(view);
  if (a === "image") return "image";
  if (a) return "voice";
  const fix = view.request?.fix;
  return fix === "image" ? "image" : "voice";
}

export function hasBothTracks(view: CastPersonView): boolean {
  const fix = view.request?.fix;
  return view.person.origin !== "new" && Boolean(view.request?.locked) && (fix === "both" || fix === "either");
}

export function personStep(view: CastPersonView, opts: StepOptions = {}): PersonStep {
  if (view.person.origin === "new" && view.status !== "done") return newPersonStep(view, opts);
  const track = opts.track ?? defaultTrack(view);
  return track === "image" ? imageStep(view) : voiceStep(view, opts);
}

function voiceStep(view: CastPersonView, opts: StepOptions): PersonStep {
  const voice = view.flow.voice;
  const next = opts.hasNext ? "次の人へ ›" : "一覧へ";
  const done = view.status === "done";
  const jobKind = voice?.job?.kind;
  const q = voice?.job?.state === "queued";
  const failedAt = voice?.error ? FAILED_VOICE_AT[voice.failed_kind ?? ""] ?? (voice.stage === "trial" ? 3 : voice.stage === "adopted" ? 4 : 2) : null;
  let at = 0;
  if (view.status === "draft") at = 1;
  else if (failedAt !== null) at = failedAt;
  else if (jobKind === "voice_adopt" || (opts.justAdopted && voice?.stage === "adopted")) at = 4;
  else if (!done && voice && voice.stage !== "idle") {
    if (voice.stage === "design" || jobKind === "voice_design" || voice.stage === "select") at = 2;
    else if (voice.stage === "trial" || jobKind === "voice_trial") at = 3;
    else if (voice.stage === "adopted") at = 4;
  }
  const out = blank("voice", VOICE_STEPS, at);
  out.needs = "sonic";
  if (failedAt !== null) {
    out.error = voice?.error ?? null;
    out.primary = { label: "もう一度", action: "retry" };
    out.secondary = [{ label: "取り消す", action: "cancel" }];
    return out;
  }
  if (at === 0) {
    out.primary = { label: done ? "もう一度直す" : "声を直す", action: "fix_voice" };
    out.secondary = done ? [] : [{ label: "立ち絵を直す", action: "fix_image" }, { label: "両方直す", action: "fix_both" }, { label: "このままでよい", action: "match" }];
    if (done) out.secondary = [{ label: "立ち絵を直す", action: "fix_image" }, { label: "両方直す", action: "fix_both" }];
  } else if (at === 1) {
    out.primary = { label: "候補を 4 本作る", action: "submit" };
    out.secondary = [{ label: "やめる", action: "discard" }];
  } else if (at === 2) {
    if (voice?.stage === "design" || jobKind === "voice_design" || (!voice?.candidates.length && view.request?.locked && voice?.stage !== "select")) {
      out.busy = { label: q ? "順番待ち" : "候補を作っています", queued: q };
      out.primary = { label: next, action: "next" };
      out.secondary = [{ label: "取り消す", action: "cancel" }];
    } else if (view.all_rejected) {
      out.primary = { label: "作り直す", action: "redo_open" };
      out.secondary = [];
    } else {
      const picked = opts.picked ?? voice?.chosen ?? null;
      out.primary = picked ? { label: `候補 ${picked} で試す`, action: "pick" } : { label: "候補を選んでください", action: "pick", disabled: true };
      out.secondary = [{ label: "どれも違う → 作り直す", action: "redo_open" }];
    }
  } else if (at === 3) {
    if (!voice?.trial || jobKind === "voice_trial") {
      out.busy = { label: q ? "順番待ち" : "台詞で試しています", queued: q };
      out.primary = { label: next, action: "next" };
    } else {
      out.primary = { label: "採用する", action: "adopt" };
      out.secondary = [{ label: "別の候補にする", action: "other" }, { label: "作り直す", action: "redo_open" }];
      if ((voice.trial.rejected_count ?? 0) > 0) out.secondary.push({ label: "句読点を変えて読み直す", action: "retrial" });
    }
  } else {
    if (jobKind === "voice_adopt") out.busy = { label: q ? "順番待ち" : "登録しています", queued: q };
    out.primary = { label: next, action: "next" };
    out.secondary = [{ label: "この人の台詞だけ今すぐ作る", action: "lines_one" }];
  }
  return out;
}

function imageStep(view: CastPersonView): PersonStep {
  const image = view.flow.image;
  const done = view.status === "done";
  const q = image?.job?.state === "queued";
  const failed = Boolean(image?.error);
  let at = 0;
  if (view.status === "draft") at = 1;
  else if (!done && image && image.stage !== "idle") at = image.stage === "adopted" ? 3 : 2;
  const out = blank("image", IMAGE_STEPS, at);
  out.needs = "media";
  if (failed) {
    out.steps = stepsOf(IMAGE_STEPS, 2);
    out.now = "2";
    out.error = image?.error ?? null;
    out.primary = { label: "もう一度", action: "retry" };
    out.secondary = [{ label: "取り消す", action: "cancel" }];
    return out;
  }
  if (at === 0) {
    out.primary = { label: done ? "もう一度直す" : "立ち絵を直す", action: "fix_image" };
    out.secondary = done ? [{ label: "声を直す", action: "fix_voice" }, { label: "両方直す", action: "fix_both" }]
      : [{ label: "声を直す", action: "fix_voice" }, { label: "両方直す", action: "fix_both" }, { label: "このままでよい", action: "match" }];
  } else if (at === 1) {
    out.primary = { label: "4 案を作る", action: "submit" };
    out.secondary = [{ label: "やめる", action: "discard" }];
  } else if (at === 2) {
    if (image?.job || !image?.candidates.length) {
      out.busy = { label: q ? "順番待ち" : "4 案を作っています", queued: q };
      out.primary = { label: "次の人へ ›", action: "next" };
      out.secondary = [{ label: "取り消す", action: "cancel" }];
    } else {
      const chosen = image.chosen;
      out.primary = chosen ? { label: `案 ${chosen} を採用する`, action: "image_adopt" } : { label: "案を選んでください", action: "image_adopt", disabled: true };
      out.secondary = [{ label: "どれも違う → 作り直す", action: "redo_open" }];
    }
  } else {
    out.primary = { label: "次の人へ ›", action: "next" };
  }
  return out;
}

function newPersonStep(view: CastPersonView, opts: StepOptions): PersonStep {
  const { image, describe, voice } = view.flow;
  const next = opts.hasNext ? "次の人へ ›" : "一覧へ";
  let at = 0;
  const failed = [image, describe, voice].find((f) => f?.error);
  if (view.status !== "draft" && view.request?.locked) {
    if (voice && voice.stage !== "idle") at = voice.stage === "adopted" ? 5 : voice.stage === "trial" ? 4 : 3;
    else if (describe && describe.stage !== "idle") at = 2;
    else at = 1;
  }
  const out = blank("new", NEW_STEPS, at);
  out.needs = "both";
  if (failed) {
    out.error = failed.error;
    out.primary = { label: "もう一度", action: "retry" };
    out.secondary = [{ label: "取り消す", action: "cancel" }];
    return out;
  }
  const busyOf = (fl: { job: { state: string } | null } | undefined, label: string) => {
    if (fl?.job) out.busy = { label: fl.job.state === "queued" ? "順番待ち" : label, queued: fl.job.state === "queued" };
  };
  if (at === 0) {
    out.primary = { label: "立ち絵を作る", action: "submit" };
  } else if (at === 1) {
    busyOf(image, "立ち絵を作っています");
    if (image?.job || !image?.candidates.length) { out.primary = { label: "次の人へ ›", action: "next" }; out.secondary = [{ label: "取り消す", action: "cancel" }]; }
    else {
      out.primary = image.chosen ? { label: `案 ${image.chosen} を採用する`, action: "image_adopt" } : { label: "案を選んでください", action: "image_adopt", disabled: true };
      out.secondary = [{ label: "どれも違う → 作り直す", action: "redo_open" }];
    }
  } else if (at === 2) {
    busyOf(describe, "説明文を作っています");
    out.primary = describe?.stage === "ready" ? { label: "この説明文で声を作る", action: "describe_confirm" } : { label: "次の人へ ›", action: "next" };
    if (describe?.stage === "ready") out.secondary = [{ label: "作り直す", action: "describe_redo" }];
  } else if (at === 3) {
    busyOf(voice, "候補を作っています");
    if (voice?.job || !voice?.candidates.length) out.primary = { label: "次の人へ ›", action: "next" };
    else {
      const picked = opts.picked ?? voice.chosen ?? null;
      out.primary = picked ? { label: `候補 ${picked} で試す`, action: "pick" } : { label: "候補を選んでください", action: "pick", disabled: true };
      out.secondary = [{ label: "どれも違う → 作り直す", action: "redo_open" }];
    }
  } else if (at === 4) {
    busyOf(voice, "台詞で試しています");
    if (!voice?.trial || voice.job) out.primary = { label: "次の人へ ›", action: "next" };
    else { out.primary = { label: "採用する", action: "adopt" }; out.secondary = [{ label: "別の候補にする", action: "other" }]; }
  } else {
    out.primary = { label: next, action: "next" };
    out.secondary = [{ label: "この人の台詞だけ今すぐ作る", action: "lines_one" }];
  }
  return out;
}
