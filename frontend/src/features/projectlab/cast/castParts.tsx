import { useSyncExternalStore, type ReactNode } from "react";
import { Link } from "react-router-dom";
import type { CastByTag, CastJob } from "../../../api/projectCast";
import { JOB_LABEL, type Tone } from "./castState";
import { primaryButtonClass, secondaryButtonClass } from "../../../components/ui";

export { primaryButtonClass, secondaryButtonClass };

export { JOB_LABEL };

const TONE_CLASS: Record<Tone, string> = {
  fail: "bg-red-100 text-red-700 dark:bg-red-500/15 dark:text-red-300",
  review: "bg-orange-100 text-orange-700 shadow-[0_0_8px_rgba(251,146,60,0.85)] dark:bg-orange-500/20 dark:text-orange-300",
  work: "bg-indigo-100 text-indigo-700 dark:bg-indigo-500/15 dark:text-indigo-300",
  queue: "bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-300",
  draft: "bg-sky-100 text-sky-700 dark:bg-sky-500/15 dark:text-sky-300",
  stale: "bg-amber-100 text-amber-800 dark:bg-amber-500/20 dark:text-amber-200",
  warn: "bg-orange-100 text-orange-700 dark:bg-orange-500/20 dark:text-orange-300",
  done: "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300",
  idle: "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300",
};

/** 状態の印（カードと人物の見出しで同じ）。 */
export function Pill({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[11px] font-semibold ${TONE_CLASS[tone]}`}>{children}</span>;
}

// ---- 共有の再生器: 画面に 1 つだけ。別の ▶ を押すと前の音は止まる。
type PlayerListener = () => void;
let player: HTMLAudioElement | null = null;
let playingSrc = "";
const listeners = new Set<PlayerListener>();
const emit = () => listeners.forEach((l) => l());

export function playAudio(src: string): void {
  if (typeof Audio === "undefined") return;
  if (!player) {
    player = new Audio();
    player.addEventListener("ended", () => { playingSrc = ""; emit(); });
    player.addEventListener("pause", () => { if (player?.ended || playingSrc === "") emit(); });
  }
  if (playingSrc === src) { player.pause(); playingSrc = ""; emit(); return; }
  player.pause();
  player.src = src;
  playingSrc = src;
  emit();
  void player.play().catch(() => { playingSrc = ""; emit(); });
}

export function stopAudio(): void {
  player?.pause();
  playingSrc = "";
  emit();
}

function usePlaying(src: string): boolean {
  return useSyncExternalStore((cb) => { listeners.add(cb); return () => { listeners.delete(cb); }; }, () => playingSrc === src, () => false);
}

/** ▶ の丸いボタン（44px）。押すと共有の再生器で鳴らし、もう一度押すと止める。 */
export function PlayButton({ src, label = "聞く", className = "" }: { src: string; label?: string; className?: string }) {
  const on = usePlaying(src);
  return (
    <button type="button" aria-label={on ? `${label}を止める` : label} aria-pressed={on} data-testid="play"
      onClick={(e) => { e.stopPropagation(); playAudio(src); }}
      className={`grid h-11 w-11 shrink-0 place-items-center rounded-full border border-zinc-300 text-sm dark:border-zinc-700 ${on ? "bg-accent-600 text-white" : "bg-white text-zinc-700 dark:bg-zinc-900 dark:text-zinc-200"} ${className}`}>
      <span aria-hidden>{on ? "■" : "▶"}</span>
    </button>
  );
}

/** 段の表示（聞く → 直す → 選ぶ…）。今の段が塗り、済んだ段は ✓。 */
export function Stepper({ steps }: { steps: { key: string; label: string; state: "done" | "now" | "todo" }[] }) {
  return (
    <ol className="flex flex-wrap items-center gap-x-1 gap-y-1 text-[11px]" aria-label="段" data-testid="stepper">
      {steps.map((s, i) => (
        <li key={s.key} aria-current={s.state === "now" ? "step" : undefined} data-state={s.state}
          className={`rounded-full px-2 py-1 ${s.state === "now" ? "bg-accent-600 font-semibold text-white" : s.state === "done" ? "text-emerald-700 dark:text-emerald-300" : "text-zinc-400"}`}>
          {s.state === "done" ? "✓ " : ""}{i + 1} {s.label}
        </li>
      ))}
    </ol>
  );
}

/** 画面の下に貼り付く主ボタン 1 つ（高さ 52px・幅いっぱい）。 */
export function ActionBar({ children }: { children: ReactNode }) {
  return (
    <div className="sticky bottom-0 z-10 -mx-3 mt-3 border-t border-zinc-200 bg-white/95 px-3 pt-2 backdrop-blur dark:border-zinc-800 dark:bg-zinc-950/95" style={{ paddingBottom: "max(0.5rem, env(safe-area-inset-bottom))" }} data-testid="action-bar">
      <div className="mx-auto w-full max-w-sm sm:mx-0">{children}</div>
    </div>
  );
}

export const bigPrimaryClass =
  "flex min-h-[52px] w-full items-center justify-center rounded-2xl bg-accent-600 px-4 text-base font-semibold text-white hover:bg-accent-700 disabled:cursor-not-allowed disabled:opacity-50";
export const textButtonClass = "min-h-11 rounded-xl px-3 text-sm text-zinc-600 hover:bg-zinc-100 disabled:opacity-50 dark:text-zinc-300 dark:hover:bg-zinc-800";

/** パンくず。最後は押せない。 */
export function Breadcrumb({ items }: { items: { label: string; to?: string }[] }) {
  // 4 つ以上（人物を開いたとき）は、狭い画面では先頭 2 つを「…」に畳む
  const fold = items.length > 3;
  return (
    <nav aria-label="パンくず" className="flex min-w-0 flex-wrap items-center text-xs text-zinc-500">
      {fold && (
        <span className="flex min-w-0 items-center sm:hidden">
          <Link to={items[1].to ?? "/project-lab"} aria-label={`${items[1].label} へ戻る`} className="inline-flex min-h-11 items-center rounded-lg px-1.5">…</Link>
        </span>
      )}
      {items.map((it, i) => (
        <span key={`${it.label}-${i}`} className={`min-w-0 items-center ${fold && i < 2 ? "hidden sm:flex" : "flex"}`}>
          {(i > 0 || fold) && <span aria-hidden className={`px-0.5 text-zinc-300 ${fold && i === 0 ? "hidden" : ""}`}>›</span>}
          {it.to
            ? <Link to={it.to} className="inline-flex min-h-11 max-w-[10rem] items-center truncate rounded-lg px-1.5 hover:text-zinc-800 dark:hover:text-zinc-100">{it.label}</Link>
            : <span aria-current="page" className="inline-flex min-h-11 max-w-[10rem] items-center truncate px-1.5 font-semibold text-zinc-800 dark:text-zinc-100">{it.label}</span>}
        </span>
      ))}
    </nav>
  );
}

/** SonicForge・MediaForge が使えないときの案内（声・立ち絵の作業のボタンの代わりに出す）。 */
export function AddonNotice({ addon, state }: { addon: "sonic" | "media"; state: string }) {
  const name = addon === "sonic" ? "SonicForge" : "MediaForge";
  const what = addon === "sonic" ? "声を作る" : "立ち絵を作る";
  const why = state === "disabled" ? "（無効になっています）" : state === "unavailable" ? "（止まっています）" : "";
  return (
    <p role="alert" data-testid={`addon-notice-${addon}`} className="rounded-xl bg-amber-50 p-3 text-sm text-amber-800 dark:bg-amber-500/10 dark:text-amber-200">
      {what}には {name} が要ります（設定の機能から入れる）{why}
    </p>
  );
}

/** LLM が作った文の出どころ（規則に戻ったときは理由が分かるようにする）。 */
export function ByBadge({ by }: { by?: CastByTag }) {
  if (!by) return null;
  const text = by.by === "llm" ? `手元の LLM（${by.model ?? "?"}）` : by.by === "vlm" ? `手元の VLM（${by.model ?? "?"}）`
    : by.by === "user" ? "あなたが直した文" : "規則で作った文";
  return (
    <span className="ml-1 rounded bg-zinc-100 px-1.5 py-0.5 text-[10px] text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400" title={by.fallback ?? ""}>
      {text}{by.fallback ? "（LLM が使えなかったため）" : ""}
    </span>
  );
}

export function JobLine({ job }: { job: CastJob | null | undefined }) {
  if (!job) return null;
  return (
    <p className="rounded-xl bg-indigo-50 px-3 py-2 text-sm text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300" role="status">
      {job.state === "running" ? "作業中: " : "順番待ち: "}{JOB_LABEL[job.kind] ?? job.kind}
    </p>
  );
}

export function ErrorLine({ error, onRetry, busy }: { error: string | null | undefined; onRetry?: () => void; busy?: boolean }) {
  if (!error) return null;
  return (
    <div className="rounded-xl bg-red-50 p-3 text-sm text-red-700 dark:bg-red-950/30 dark:text-red-300" role="alert">
      <p>{error}</p>
      {onRetry && <button type="button" onClick={onRetry} disabled={busy} className={`${secondaryButtonClass} mt-2`}>もう一度</button>}
    </div>
  );
}

export function Section({ title, hint, children, right }: { title: string; hint?: string; children: ReactNode; right?: ReactNode }) {
  return (
    <section className="rounded-2xl border border-zinc-200 p-3 dark:border-zinc-800">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold">{title}</h3>
          {hint && <p className="text-xs text-zinc-500">{hint}</p>}
        </div>
        {right}
      </div>
      <div className="space-y-3">{children}</div>
    </section>
  );
}

/** 普段は畳む詳細（エキスパート向け）。 */
export function More({ summary, children }: { summary: string; children: ReactNode }) {
  return (
    <details className="rounded-xl border border-zinc-200 px-3 py-2 text-sm dark:border-zinc-800">
      <summary className="cursor-pointer select-none text-xs font-medium text-zinc-500">{summary}</summary>
      <div className="mt-2 space-y-2">{children}</div>
    </details>
  );
}

export const inputClass =
  "w-full min-w-0 rounded-xl border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900";

/** Irodori（日本語専用の声のモデル）を使うときの注意。docs/project-lab-cast.md と同じ内容。 */
export function IrodoriNotes() {
  return (
    <More summary="Irodori（声のモデル）を使うときの注意">
      <ul className="list-disc space-y-1 pl-5 text-xs leading-relaxed text-zinc-600 dark:text-zinc-300">
        <li>日本語専用です。声の説明文・読む文・台詞は日本語の自然文で書いてください（英語の説明文は使えません）。</li>
        <li>読む文（見本の文）は 15〜40 字の台詞にします。短すぎ・長すぎると候補が 4〜10 秒に入りません。</li>
        <li>説明文の先頭の一文に歳と性別をはっきり書きます（例: 43歳の男性。）。声が性別・年齢を外すことがあります。</li>
        <li>同じ文・同じ声・同じ seed は毎回同じ音になります。作り直しは seed を変え、読み直しは句読点だけを変えます。</li>
        <li>〈〉で囲んだ独白・鳴き声・記号の多い行は止まらずに喋りやすいので、試す台詞から外します（外した行は表示します）。</li>
        <li>数字・固有名詞は誤りやすいので、読みの辞書を足して読み直せます。</li>
        <li>判定の F0 は「説明文の性別を外した声を落とす」ための検査で、声の高さの良し悪しではありません。誤り率・付け足しの比（1.12 超は混入・暴走）・長さも判定に使います。</li>
        <li>上流の透かし（SilentCipher）は入っていません。上流はなりすましなどの悪用を禁止しています。実在の人の声を参照に使わないでください。</li>
      </ul>
    </More>
  );
}

export function fileKind(path: string): "image" | "audio" {
  return /\.(png|jpe?g|webp)$/i.test(path) ? "image" : "audio";
}
