import type { ReactNode } from "react";
import type { CastByTag, CastStatus, CastJob } from "../../../api/projectCast";
import { primaryButtonClass, secondaryButtonClass } from "../../../components/ui";

export { primaryButtonClass, secondaryButtonClass };

export const STATUS_LABEL: Record<CastStatus, string> = {
  idle: "未着手", draft: "下書き", submitted: "受付", working: "作業中", review: "確認待ち", done: "完了",
};

const STATUS_CLASS: Record<CastStatus, string> = {
  idle: "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300",
  draft: "bg-sky-100 text-sky-700 dark:bg-sky-500/15 dark:text-sky-300",
  submitted: "bg-indigo-100 text-indigo-700 dark:bg-indigo-500/15 dark:text-indigo-300",
  working: "bg-indigo-100 text-indigo-700 dark:bg-indigo-500/15 dark:text-indigo-300",
  review: "bg-orange-100 text-orange-700 shadow-[0_0_8px_rgba(251,146,60,0.85)] dark:bg-orange-500/20 dark:text-orange-300",
  done: "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300",
};

export function StatusChip({ status, hasError }: { status: CastStatus; hasError?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1">
      <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${STATUS_CLASS[status]}`}>{STATUS_LABEL[status]}</span>
      {hasError && <span className="rounded-full bg-red-100 px-2 py-0.5 text-[11px] font-semibold text-red-700 dark:bg-red-500/15 dark:text-red-300">失敗</span>}
    </span>
  );
}

export const JOB_LABEL: Record<string, string> = {
  voice_design: "声の候補を作成", voice_trial: "台詞で試作", voice_adopt: "声を登録", voice_cleanup: "仮の声を片付け", voice_reregister: "声を登録し直し", lines_rebuild: "全台詞を作り直し", lines_asr: "今の音を ASR で評価",
  image_prompt: "立ち絵の指示文を作成", image_generate: "立ち絵を作成", describe: "声の説明文を作成",
};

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
