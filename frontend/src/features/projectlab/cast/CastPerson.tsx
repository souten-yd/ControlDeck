import { useState, Fragment } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { castApi, type CastFix, type CastPersonView, type ImageFlow, type VoiceFlow } from "../../../api/projectCast";
import { useToasts } from "../../../stores";
import { LinesSection } from "./CastLines";
import {
  ByBadge, ErrorLine, IrodoriNotes, JobLine, More, Section, StatusChip, inputClass, primaryButtonClass, secondaryButtonClass,
} from "./castParts";

const FIX_LABEL: Record<CastFix, string> = {
  match: "一致（直さない）", image: "画像", voice: "声", both: "両方", either: "どちらか",
};

function Audio({ project, path }: { project: string; path: string }) {
  return <audio controls preload="none" src={castApi.fileUrl(project, path)} className="h-9 w-full min-w-0 max-w-full" />;
}

function Img({ project, path, className = "" }: { project: string; path: string; className?: string }) {
  return <img src={castApi.fileUrl(project, path)} alt="" loading="lazy" className={`rounded-xl bg-zinc-100 object-cover dark:bg-zinc-800 ${className}`} />;
}

/** 注文を足して作り直す小さな入力（声・立ち絵で共通）。 */
function RedoBox({ label, busy, onRedo, extra }: { label: string; busy: boolean; onRedo: (note: string) => void; extra?: React.ReactNode }) {
  const [note, setNote] = useState("");
  return (
    <div className="space-y-2">
      <textarea className={inputClass} rows={2} maxLength={400} value={note} onChange={(e) => setNote(e.target.value)}
        placeholder="足したい注文（例: もう少し低めで落ち着いた感じ）" aria-label="足したい注文" />
      {extra}
      <button type="button" className={secondaryButtonClass} disabled={busy} onClick={() => { onRedo(note); setNote(""); }}>{label}</button>
    </div>
  );
}

export function PersonDetail({ project, view, onBack }: { project: string; view: CastPersonView; onBack: () => void }) {
  const show = useToasts((s) => s.show);
  const queryClient = useQueryClient();
  const person = view.person;
  const id = person.id;
  const act = useMutation({
    mutationFn: (fn: () => Promise<CastPersonView | unknown>) => fn(),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["project-cast", project] });
    },
    onError: (error) => show(error instanceof Error ? error.message : "操作できません", "error"),
  });
  const run = (fn: () => Promise<unknown>) => act.mutate(fn);
  const busy = act.isPending;
  const voice = view.flow.voice;
  const image = view.flow.image;
  const describe = view.flow.describe;
  const locked = view.request?.locked === true;
  const editable = !locked || view.status === "done";

  return (
    <div className="space-y-3 pb-6">
      <div className="flex items-start gap-3">
        <button type="button" onClick={onBack} className="min-h-11 rounded-xl px-2 text-sm text-zinc-500 lg:hidden" aria-label="一覧へ戻る">← 一覧</button>
        {view.display_image && <Img project={project} path={view.display_image} className="h-24 w-24 shrink-0" />}
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-lg font-semibold">{person.name}</h2>
          <p className="truncate text-xs text-zinc-500">{[person.group, person.role].filter(Boolean).join(" · ") || person.id}</p>
          <div className="mt-1"><StatusChip status={view.status} hasError={view.has_error} /></div>
          {view.result?.summary && <p className="mt-1 text-xs text-emerald-700 dark:text-emerald-300">{view.result.summary}</p>}
        </div>
      </div>

      <ProfileSection person={person} />

      {(view.current.voice || view.display_voice) && (
        <Section title="今の声" hint={view.current.voice ? `採用した声: ${view.current.voice.voice_name}` : "取り込んだ見本"}>
          {(view.current.voice?.sample ?? view.display_voice) && <Audio project={project} path={view.current.voice?.sample ?? view.display_voice} />}
          {view.preset && <p className="text-xs text-zinc-500">{view.preset.version === 0 ? "取り込んだ声（版 0）" : `版 ${view.preset.version}`}（{view.preset.at?.slice(0, 16).replace("T", " ")}）</p>}
          {(view.current.voice?.lines ?? view.lines.map((l) => ({ text: l.text, file: l.audio }))).filter((l) => l.file).slice(0, 4).map((l) => (
            <div key={l.file} className="space-y-1"><p className="text-xs text-zinc-600 dark:text-zinc-300">{l.text}</p><Audio project={project} path={l.file} /></div>
          ))}
          {view.preset && view.preset.previous.length > 0 && (
            <More summary={`前の版（${view.preset.previous.length}）`}>
              {[...view.preset.previous].reverse().map((old) => (
                <div key={old.version} className="space-y-1" data-testid="preset-previous">
                  <p className="text-xs font-medium">{old.version === 0 ? "取り込んだ声（版 0）" : `版 ${old.version}`} · {old.at?.slice(0, 16).replace("T", " ")} · seed {old.seed ?? "?"}</p>
                  {old.sample && <Audio project={project} path={old.sample} />}
                </div>
              ))}
            </More>
          )}
        </Section>
      )}

      <LinesSection project={project} view={view} busy={busy} run={run} />

      {view.warnings.length > 0 && (
        <ul className="space-y-1 rounded-xl bg-amber-50 p-3 text-xs text-amber-800 dark:bg-amber-500/10 dark:text-amber-200">
          {view.warnings.map((w) => <li key={w.text}>{w.text}</li>)}
        </ul>
      )}

      {editable && <RequestForm project={project} view={view} busy={busy} run={run} />}
      {locked && view.status !== "done" && view.request && (
        <Section title="受け付けた変更" hint={`固定済み（${FIX_LABEL[view.request.fix]}）`}
          right={<button type="button" className="min-h-11 rounded-xl px-2 text-xs text-zinc-500 hover:text-red-600" disabled={busy}
            onClick={() => run(() => castApi.cancel(project, id))}>取り消す</button>}>
          <p className="text-sm">
            {[view.request.gender && `性別: ${view.request.gender}`, view.request.age && `年齢: ${view.request.age}`].filter(Boolean).join(" / ")}
          </p>
          {view.request.note && <p className="whitespace-pre-wrap text-sm text-zinc-600 dark:text-zinc-300">{view.request.note}</p>}
        </Section>
      )}

      {locked && describe && describe.stage !== "idle" && (
        <DescribeSection project={project} id={id} describe={describe} busy={busy} run={run} />
      )}
      {locked && image && image.stage !== "idle" && <ImageSection project={project} id={id} view={view} image={image} busy={busy} run={run} />}
      {locked && voice && voice.stage !== "idle" && <VoiceSection project={project} id={id} view={view} voice={voice} busy={busy} run={run} />}

      <IrodoriNotes />
      <More summary="記録">
        <ul className="space-y-1 text-xs text-zinc-500">
          {view.history.slice().reverse().map((h, i) => (
            <li key={`${h.at}-${i}`}>{h.at.slice(0, 16).replace("T", " ")} {h.kind}{h.target ? `（${String(h.target)}）` : ""}{h.message ? ` ${String(h.message)}` : ""}</li>
          ))}
        </ul>
      </More>
    </div>
  );
}

function RequestForm({ project, view, busy, run }: { project: string; view: CastPersonView; busy: boolean; run: (fn: () => Promise<unknown>) => void }) {
  const person = view.person;
  const req = view.request;
  const [fix, setFix] = useState<CastFix | "">(req?.fix ?? (person.origin === "new" ? "both" : ""));
  // 初期値は今の設定（台帳の性別・年齢、無ければ声の説明文の先頭「30歳前後の女性。」から）。直す所だけ変えればよい。
  const fromCaption = captionProfile(person.caption ?? "");
  const [gender, setGender] = useState(req?.gender || person.gender || fromCaption.gender || "");
  const [age, setAge] = useState(String(req?.age || person.age || fromCaption.age || ""));
  const [note, setNote] = useState(req?.note ?? "");
  const [prompt, setPrompt] = useState(req?.image_prompt ?? "");
  const isNew = person.origin === "new";
  const save = () => castApi.saveRequest(project, person.id, {
    fix: isNew ? "both" : (fix || "match"), gender, age: age ? Number(age) : null, note, image_prompt: fix === "voice" ? "" : prompt,
  });
  const chosen = isNew ? "both" : fix;
  const wantsImage = chosen === "image" || chosen === "both" || chosen === "either";
  const notePlaceholder = chosen === "voice" ? "例: もう少し低めで色っぽく大人な感じ"
    : chosen === "image" ? "例: 髪を短く・傷を薄く・もう少し若く" : "例: 声は低めに、絵はもう少し若く";
  return (
    <Section title={view.status === "done" ? "もう一度直す" : "直したいこと"} hint="初期値は今の設定です。違う所だけ直し、メモを書いて「受け付ける」。受け付けると内容は固定されます。">
      {!isNew && (
        <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="直す方">
          {(Object.keys(FIX_LABEL) as CastFix[]).map((key) => (
            <button key={key} type="button" role="radio" aria-checked={fix === key} onClick={() => setFix(key)}
              className={`min-h-11 rounded-xl border px-3 text-sm ${fix === key ? "border-accent-600 bg-accent-50 font-semibold dark:bg-accent-500/10" : "border-zinc-300 dark:border-zinc-700"}`}>
              {FIX_LABEL[key]}
            </button>
          ))}
        </div>
      )}
      {!chosen && <p className="text-xs text-zinc-500">まず直す方を選んでください。選ぶと、それに合わせた欄が出ます。</p>}
      {chosen === "match" && <p className="text-xs text-zinc-500">今の立ち絵と声で合っている、として記録します。</p>}
      {chosen && chosen !== "match" && (<>
      <div className="grid grid-cols-2 gap-2">
        <label className="text-xs text-zinc-500">性別
          <select className={inputClass} value={gender} onChange={(e) => setGender(e.target.value)}>
            <option value="">指定なし</option><option value="男">男</option><option value="女">女</option><option value="中性">中性</option>
          </select>
        </label>
        <label className="text-xs text-zinc-500">年齢
          <input className={inputClass} type="number" min={1} max={120} inputMode="numeric" value={age} onChange={(e) => setAge(e.target.value)} />
        </label>
      </div>
      <label className="block text-xs text-zinc-500">メモ（口語でよい。手元の LLM が説明文・指示文へ直します）
        <textarea className={inputClass} rows={2} maxLength={600} value={note} onChange={(e) => setNote(e.target.value)}
          placeholder={notePlaceholder} />
      </label>
      {wantsImage && (
        <More summary="立ち絵の指示文を自分で書く（空なら手元の LLM が作ります）">
          <textarea className={inputClass} rows={3} maxLength={4000} value={prompt} onChange={(e) => setPrompt(e.target.value)} />
        </More>
      )}
      </>)}
      {chosen && <div className="flex flex-wrap gap-2">
        <button type="button" className={primaryButtonClass} disabled={busy}
          onClick={() => run(async () => { await save(); return castApi.submit(project, person.id); })}>受け付ける</button>
        <button type="button" className={secondaryButtonClass} disabled={busy} onClick={() => run(save)}>下書きを保存</button>
      </div>}
    </Section>
  );
}

function VoiceSection({ project, id, view, voice, busy, run }: {
  project: string; id: string; view: CastPersonView; voice: VoiceFlow; busy: boolean; run: (fn: () => Promise<unknown>) => void;
}) {
  const [readings, setReadings] = useState((voice.readings ?? []).join(" "));
  const [caption, setCaption] = useState<string | null>(null);
  const trial = voice.trial;
  const names = readings.split(/\s+/).filter(Boolean);
  const title = voice.stage === "adopted" ? "声（採用済み）" : "声";
  return (
    <Section title={title} hint={voice.stage === "select" ? "候補を聴いて 1 本選びます" : voice.stage === "trial" ? "選んだ声で台詞を試しています" : undefined}>
      <JobLine job={voice.job} />
      <ErrorLine error={voice.error} busy={busy} onRetry={() => run(() => castApi.retry(project, id, "voice"))} />

      {voice.stage === "select" && (
        <>
          {view.all_rejected && (
            <div className="rounded-xl bg-amber-50 p-3 text-xs text-amber-800 dark:bg-amber-500/10 dark:text-amber-200">
              候補が全部、判定で落ちました。声の説明文の先頭に歳と性別をはっきり書いて、作り直してください（Irodori は性別・年齢を外すことがあります）。
            </div>
          )}
          <ul className="space-y-2">
            {voice.candidates.map((c) => (
              <li key={c.index} className={`rounded-xl border p-2 ${voice.recommended === c.index ? "border-accent-500" : "border-zinc-200 dark:border-zinc-800"}`}>
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <strong>候補 {c.index}</strong>
                  {voice.recommended === c.index && <span className="rounded bg-accent-100 px-1.5 text-accent-700 dark:bg-accent-500/20 dark:text-accent-200">数値のおすすめ</span>}
                  {c.star && <span aria-label="推し">★</span>}
                  <span className="text-zinc-500">{c.sec != null ? `${c.sec.toFixed(1)} 秒` : ""}{c.cer != null ? ` · 誤り率 ${c.cer.toFixed(2)}` : " · 未検査"}{c.f0 != null ? ` · F0 ${Math.round(c.f0)}Hz` : ""}</span>
                  {c.violations.map((v) => <span key={v} className="rounded bg-red-100 px-1.5 text-red-700 dark:bg-red-500/15 dark:text-red-300">{v}</span>)}
                </div>
                {c.file ? <div className="mt-1"><Audio project={project} path={c.file} /></div> : <p className="mt-1 text-xs text-red-600">作れませんでした</p>}
                {c.file && (
                  <div className="mt-1 flex flex-wrap gap-2">
                    <button type="button" disabled={busy} className={voice.recommended === c.index ? primaryButtonClass : secondaryButtonClass}
                      onClick={() => run(() => castApi.voice.pick(project, id, c.index))}>この声で試す</button>
                    <button type="button" disabled={busy} className="min-h-11 rounded-xl px-3 text-sm text-zinc-500" aria-pressed={c.star}
                      onClick={() => run(() => castApi.voice.star(project, id, c.index))}>{c.star ? "★ 推し" : "☆ 推し"}</button>
                  </div>
                )}
              </li>
            ))}
          </ul>
          <RedoBox label="作り直す（注文を足して 4 本）" busy={busy} onRedo={(note) => run(() => castApi.voice.redo(project, id, note))} />
        </>
      )}

      {voice.stage === "trial" && trial && (
        <>
          <p className="text-xs text-zinc-500">候補 {trial.candidate} の仮の声（{trial.voice_name}）。判定は誤り率・付け足しの比・長さ・F0 の性別検査です。</p>
          <ul className="space-y-2">
            {trial.lines.map((l) => (
              <li key={l.key} className="rounded-xl border border-zinc-200 p-2 dark:border-zinc-800">
                <p className="text-sm">{l.text}</p>
                <p className={`text-xs ${l.status === "ok" ? "text-emerald-700 dark:text-emerald-300" : l.status === "unchecked" ? "text-zinc-500" : "text-red-600"}`}>
                  {l.status === "ok" ? "合格" : l.status === "unchecked" ? "未検査" : "不合格"}
                  {l.cer != null ? ` · 誤り率 ${l.cer.toFixed(2)}` : ""}{l.added_ratio != null ? ` · 付け足し ${l.added_ratio.toFixed(2)}` : ""}{l.spoken_sec != null ? ` · ${l.spoken_sec.toFixed(1)} 秒` : ""}{l.reason ? ` · ${l.reason}` : ""}
                </p>
                {l.file && <Audio project={project} path={l.file} />}
              </li>
            ))}
          </ul>
          {trial.excluded.length > 0 && (
            <ul className="rounded-xl bg-zinc-50 p-2 text-xs text-zinc-500 dark:bg-zinc-800/50">
              {trial.excluded.map((e) => <li key={e.text}>外した行: {e.text} … {e.reason}</li>)}
            </ul>
          )}
          {(trial.rejected_count ?? 0) > 0 && (
            <div className="flex flex-wrap items-center gap-2 rounded-xl bg-amber-50 p-2 text-xs text-amber-800 dark:bg-amber-500/10 dark:text-amber-200">
              不合格の行があります。
              <button type="button" className={secondaryButtonClass} disabled={busy} onClick={() => run(() => castApi.voice.retrial(project, id, "punctuation"))}>句読点を変えて読み直す</button>
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            <button type="button" className={primaryButtonClass} disabled={busy} onClick={() => run(() => castApi.voice.adopt(project, id))}>採用</button>
            <button type="button" className={secondaryButtonClass} disabled={busy} onClick={() => run(() => castApi.voice.other(project, id))}>別の候補</button>
          </div>
          <RedoBox label="作り直す（注文を足して 4 本）" busy={busy} onRedo={(note) => run(() => castApi.voice.redo(project, id, note))} />
          <More summary="読みを直す・句読点を変えて読み直す">
            <label className="block text-xs text-zinc-500">読みの辞書の名前（空白区切り。SonicForge の readings に登録した辞書）
              <input className={inputClass} value={readings} onChange={(e) => setReadings(e.target.value)} />
            </label>
            <div className="flex flex-wrap gap-2">
              <button type="button" className={secondaryButtonClass} disabled={busy} onClick={() => run(() => castApi.voice.retrial(project, id, "readings", names))}>この辞書で読み直す</button>
              <button type="button" className={secondaryButtonClass} disabled={busy} onClick={() => run(() => castApi.voice.retrial(project, id, "punctuation"))}>句読点を変えて読み直す</button>
            </div>
          </More>
        </>
      )}
      {voice.stage === "trial" && !trial && !voice.job && !voice.error && <p className="text-sm text-zinc-500">試作の準備中です。</p>}

      {voice.stage === "adopted" && view.current.voice && (
        <p className="text-sm text-emerald-700 dark:text-emerald-300">{view.current.voice.voice_name} として登録しました。</p>
      )}

      {voice.caption_used && (
        <More summary="声の説明文（直せます）">
          <p className="text-xs text-zinc-500">作った方法:<ByBadge by={voice.caption_by} /></p>
          <textarea className={inputClass} rows={3} maxLength={1000} value={caption ?? voice.caption_used} onChange={(e) => setCaption(e.target.value)} />
          <button type="button" className={secondaryButtonClass} disabled={busy || caption === null || voice.stage === "design"}
            onClick={() => run(async () => { await castApi.voice.caption(project, id, caption ?? ""); setCaption(null); })}>
            この文で次の作り直しをする
          </button>
          <p className="text-[11px] text-zinc-500">保存したあと「作り直す」を押すと、この文をそのまま使います。</p>
        </More>
      )}
    </Section>
  );
}

function ImageSection({ project, id, view, image, busy, run }: {
  project: string; id: string; view: CastPersonView; image: ImageFlow; busy: boolean; run: (fn: () => Promise<unknown>) => void;
}) {
  const [prompt, setPrompt] = useState<string | null>(null);
  const current = view.current.image?.file ?? view.person.image;
  const chosen = image.candidates.find((c) => c.index === image.chosen);
  return (
    <Section title={image.stage === "adopted" ? "立ち絵（採用済み）" : "立ち絵"}
      hint={image.mode === "edit" ? "今の立ち絵を参照して 4 案を作ります" : "設定から新しく 4 案を作ります"}>
      <JobLine job={image.job} />
      <ErrorLine error={image.error} busy={busy} onRetry={() => run(() => castApi.retry(project, id, "image"))} />
      {(image.stage === "select" || image.stage === "picked") && (
        <>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {current && (
              <figure className="space-y-1"><Img project={project} path={current} className="aspect-[3/4] w-full" /><figcaption className="text-center text-xs text-zinc-500">今の絵</figcaption></figure>
            )}
            {image.candidates.map((c) => (
              <figure key={c.index} className={`space-y-1 rounded-xl p-1 ${image.chosen === c.index ? "ring-2 ring-accent-500" : ""}`}>
                <Img project={project} path={c.file} className="aspect-[3/4] w-full" />
                <figcaption className="flex items-center justify-between gap-1 text-xs">
                  <span>案 {c.index}{c.star ? " ★" : ""}</span>
                  <span className="flex gap-1">
                    <button type="button" disabled={busy} aria-pressed={c.star} className="min-h-11 px-1.5 text-zinc-500"
                      onClick={() => run(() => castApi.image.star(project, id, c.index))}>{c.star ? "★" : "☆"}</button>
                    <button type="button" disabled={busy} className="min-h-11 rounded-lg px-2 font-semibold text-accent-700 dark:text-accent-300"
                      onClick={() => run(() => castApi.image.pick(project, id, c.index))}>選ぶ</button>
                  </span>
                </figcaption>
              </figure>
            ))}
          </div>
          {image.stage === "picked" && chosen && (
            <div className="flex flex-wrap gap-2">
              <button type="button" className={primaryButtonClass} disabled={busy} onClick={() => run(() => castApi.image.adopt(project, id))}>案 {chosen.index} を採用</button>
              <button type="button" className={secondaryButtonClass} disabled={busy} onClick={() => run(() => castApi.image.other(project, id))}>別の案にする</button>
            </div>
          )}
          <RedoBox label="作り直す（注文を足して 4 案）" busy={busy} onRedo={(note) => run(() => castApi.image.redo(project, id, note, prompt ?? undefined))} />
        </>
      )}
      {image.stage === "adopted" && current && <Img project={project} path={current} className="aspect-[3/4] w-40" />}
      {image.prompt && (
        <More summary="立ち絵の指示文（英文・直せます）">
          <p className="text-xs text-zinc-500">作った方法:<ByBadge by={image.prompt_by} /></p>
          <textarea className={inputClass} rows={4} maxLength={4000} value={prompt ?? image.prompt} onChange={(e) => setPrompt(e.target.value)} />
          <button type="button" className={secondaryButtonClass} disabled={busy || prompt === null}
            onClick={() => run(async () => { await castApi.image.prompt(project, id, prompt ?? ""); setPrompt(null); })}>この指示文で保存</button>
          <p className="text-[11px] text-zinc-500">保存したあと「作り直す」を押すと、この指示文で 4 案を作り直します。</p>
        </More>
      )}
    </Section>
  );
}

function DescribeSection({ project, id, describe, busy, run }: {
  project: string; id: string; describe: NonNullable<CastPersonView["flow"]["describe"]>; busy: boolean; run: (fn: () => Promise<unknown>) => void;
}) {
  const [caption, setCaption] = useState<string | null>(null);
  const [refText, setRefText] = useState<string | null>(null);
  const cap = caption ?? describe.caption;
  const ref = refText ?? describe.ref_text;
  const dirty = caption !== null || refText !== null;
  return (
    <Section title="声の説明文" hint="選んだ立ち絵と設定から、手元の VLM が作ります（クラウドへは送りません）">
      <JobLine job={describe.job} />
      <ErrorLine error={describe.error} busy={busy} onRetry={() => run(() => castApi.retry(project, id, "describe"))} />
      {describe.stage === "ready" && (
        <>
          <p className="text-xs text-zinc-500">作った方法:<ByBadge by={describe.by} /></p>
          <label className="block text-xs text-zinc-500">声の説明文（日本語の自然文。先頭に歳と性別）
            <textarea className={inputClass} rows={3} maxLength={1000} value={cap} onChange={(e) => setCaption(e.target.value)} />
          </label>
          <label className="block text-xs text-zinc-500">読む文（15〜40 字。いま {ref.length} 字）
            <input className={inputClass} maxLength={400} value={ref} onChange={(e) => setRefText(e.target.value)} />
          </label>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={primaryButtonClass} disabled={busy}
              onClick={() => run(async () => { if (dirty) await castApi.describe.save(project, id, cap, ref); setCaption(null); setRefText(null); return castApi.describe.confirm(project, id); })}>
              この説明文で声を作る
            </button>
            <button type="button" className={secondaryButtonClass} disabled={busy} onClick={() => run(() => castApi.describe.redo(project, id))}>作り直す</button>
          </div>
        </>
      )}
      {describe.stage === "done" && <p className="text-sm text-zinc-600 dark:text-zinc-300">{describe.caption}</p>}
    </Section>
  );
}

/** 人物 1 人を開く（一覧とは別に詳しい状態を取りに行く）。 */
export function usePerson(project: string, id: string | undefined) {
  return useQuery({
    queryKey: ["project-cast", project, "person", id],
    queryFn: () => castApi.person(project, id as string),
    enabled: !!id,
    refetchInterval: (query) => {
      const s = query.state.data?.status;
      return s === "working" || s === "submitted" ? 2000 : 10_000;
    },
  });
}


/** 声の説明文の先頭（例「43歳の男性。」「30歳前後の女性。」）から性別と年齢を読む。読めなければ空。 */
function captionProfile(caption: string): { gender?: string; age?: number } {
  const head = caption.split("。")[0] ?? "";
  const age = /(\d{1,3})\s*歳/.exec(head);
  const gender = /女性|女の子|少女/.test(head) ? "女" : /男性|男の子|少年/.test(head) ? "男" : undefined;
  const n = age ? Number(age[1]) : NaN;
  return { gender, age: n >= 1 && n <= 120 ? n : undefined };
}


/** キャラの設定（台帳の項目）。直す判断の材料として、立ち絵・声の横に並べる。長い所は畳む。 */
function ProfileSection({ person }: { person: CastPersonView["person"] }) {
  const rows: [string, string][] = ([
    ["年齢・性別", [person.age ? `${person.age}歳` : "", person.gender ?? ""].filter(Boolean).join("・")],
    ["見た目", person.look], ["性格", person.personality], ["話し方", person.speech_style], ["設定", person.profile],
    ["声の説明文", person.caption], ["見本の文", person.ref_text],
  ] as [string, string | undefined][]).filter((r): r is [string, string] => Boolean(r[1]?.trim()));
  if (rows.length === 0) return null;
  const [head, rest] = [rows.slice(0, 3), rows.slice(3)];
  const dl = (items: [string, string][]) => (
    <dl className="grid grid-cols-[5.5rem_1fr] gap-x-2 gap-y-1 text-xs">
      {items.map(([k, v]) => (<Fragment key={k}><dt className="text-zinc-500">{k}</dt><dd className="whitespace-pre-wrap text-zinc-700 dark:text-zinc-200">{v}</dd></Fragment>))}
    </dl>
  );
  return (
    <Section title="キャラの設定" hint="直すときの正解の目安">
      {dl(head)}
      {rest.length > 0 && <More summary="設定をすべて見る">{dl(rest)}</More>}
    </Section>
  );
}

