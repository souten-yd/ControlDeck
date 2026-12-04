/** 資料の詳細の「全文を訳す」（翻訳キューへ入れる）と、訳の読み方（原文・訳・並べて）。
 *  購入した規格など AI に入力できない資料はボタンを出さない（理由だけ。backend の判定シートが決める）。
 *  既定は手元のモデル（Models の選択）。モデルと優先度の指定はエキスパートの中。 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { translateQueueApi, type TranslationChunk } from "../../api/knowledge";
import { useAuth } from "../../stores";
import { useExpert } from "../../components/ExpertSwitch";
import { Progress, StateBadge, useTranslateQueue } from "./TranslateQueue";

const btn = "min-h-9 rounded-lg border border-zinc-300 px-3 text-sm hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:hover:bg-zinc-800";
type Mode = "src" | "ja" | "both";
const MODES: [Mode, string][] = [["src", "原文"], ["ja", "訳"], ["both", "並べて"]];

function Chunk({ c, mode }: { c: TranslationChunk; mode: Mode }) {
  const ja = c.ja ?? (c.english ? null : c.src);
  const jaEl = ja != null ? <p className="whitespace-pre-wrap text-sm leading-relaxed [overflow-wrap:anywhere]">{ja}</p>
    : <p className="text-xs text-zinc-400">（まだ訳していません）</p>;
  const srcEl = <p lang="en" className="whitespace-pre-wrap text-sm leading-relaxed text-zinc-600 [overflow-wrap:anywhere] dark:text-zinc-300">{c.src}</p>;
  return (
    <div className="border-b border-zinc-100 py-2 last:border-0 dark:border-zinc-800" data-testid="tr-chunk" data-i={c.i}>
      {mode === "both" ? <div className="grid gap-2 md:grid-cols-2">{srcEl}{jaEl}</div> : mode === "src" ? srcEl : jaEl}
      {mode !== "src" && c.prev && (
        <details className="mt-1"><summary className="cursor-pointer text-[11px] text-zinc-400">前の訳（{c.prev.model}）</summary>
          <p className="whitespace-pre-wrap text-xs text-zinc-500 [overflow-wrap:anywhere]">{c.prev.ja}</p></details>
      )}
      {mode !== "src" && c.model && <p className="text-[11px] text-zinc-400">訳: {c.model} · {c.at.slice(0, 16).replace("T", " ")}（機械翻訳・未確認）</p>}
    </div>
  );
}

/** 原文・訳・並べての読み方。range（本文の文字位置）を渡すとその範囲だけ（本の章ごとに読むとき）。 */
export function Reader({ docRef, range, className = "mt-3" }: { docRef: string; range?: { start: number; end: number }; className?: string }) {
  const [mode, setMode] = useState<Mode>("both");
  const [pages, setPages] = useState(1);
  const q = useQuery({ queryKey: ["translation-view", docRef, pages, range?.start ?? null, range?.end ?? null], queryFn: () => translateQueueApi.view(docRef, 0, pages * 20, range), placeholderData: (p) => p });
  if (!q.data) return null;
  return (
    <div className={className} data-testid="tr-reader">
      <div role="tablist" aria-label="表示" className="mb-2 inline-flex rounded-lg border border-zinc-300 p-0.5 dark:border-zinc-700">
        {MODES.map(([m, label]) => (
          <button key={m} role="tab" aria-selected={mode === m} type="button" onClick={() => setMode(m)} data-testid={`tr-mode-${m}`}
            className={`min-h-9 rounded-md px-3 text-sm ${mode === m ? "bg-accent-600 text-white" : "text-zinc-600 dark:text-zinc-300"}`}>{label}</button>
        ))}
      </div>
      <div className="max-h-[60vh] overflow-auto rounded-xl bg-zinc-50 px-3 dark:bg-zinc-800/40">{q.data.chunks.map((c) => <Chunk key={c.i} c={c} mode={mode} />)}</div>
      {q.data.chunks.length < q.data.n && <button type="button" className={`${btn} mt-2`} onClick={() => setPages((p) => p + 1)}>続きを読む（{q.data.chunks.length} / {q.data.n} 塊）</button>}
    </div>
  );
}

export function FullTranslate({ docRef }: { docRef: string }) {
  const qc = useQueryClient();
  const expert = useExpert();
  const can = useAuth((s) => s.can)("workflows.edit");
  const info = useQuery({ queryKey: ["translate-info", docRef], queryFn: () => translateQueueApi.info(docRef) });
  const queue = useTranslateQueue(Boolean(info.data?.items.length));
  const models = useQuery({ queryKey: ["translate-models"], queryFn: translateQueueApi.models, enabled: expert });
  const [model, setModel] = useState("");
  const [priority, setPriority] = useState(0);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const add = useMutation({
    mutationFn: () => translateQueueApi.add(docRef, { model: model || undefined, priority }),
    onSuccess: () => { setError(""); void qc.invalidateQueries({ queryKey: ["translate-info", docRef] }); void qc.invalidateQueries({ queryKey: ["translate-queue"] }); },
    onError: (e) => setError(e instanceof Error ? e.message : String(e)),
  });
  const d = info.data;
  if (!d || !d.english || !d.allowed) return null;   // 英語でない・AI に入力できない資料は出さない（理由は「訳す・要約する」の欄が出す）
  const live = (queue.data?.items ?? []).find((i) => i.ref === docRef && ["queued", "running", "yielded", "paused", "failed"].includes(i.state))
    ?? d.items.find((i) => ["queued", "running", "yielded", "paused", "failed"].includes(i.state));
  const translated = d.translated ?? 0;
  return (
    <section className="rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-800 dark:bg-zinc-900" data-testid="full-translate" aria-label="全文を訳す">
      <h3 className="mb-2 text-xs font-semibold text-zinc-500">全文を訳す <span className="font-normal">（サーバーで順に訳します。原文は残ります）</span></h3>
      {live ? (
        <div data-testid="full-translate-live">
          <div className="mb-1 flex items-center gap-2"><StateBadge item={live} /><span className="text-xs text-zinc-500">{live.state === "yielded" ? live.wait_reason : "翻訳のキューで進んでいます（Knowledge の「翻訳」で操作できます）"}</span></div>
          <Progress item={live} />
          {live.state === "failed" && live.error && <p role="alert" className="mt-1 text-xs text-red-600 dark:text-red-400">{live.error}</p>}
        </div>
      ) : (
        <>
          <p className="text-sm text-zinc-500">{d.chunks ? `訳済み ${translated} / ${d.chunks} 塊` : ""}</p>
          {can && (
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <button type="button" className={btn} disabled={add.isPending || (d.chunks != null && translated >= d.chunks)} data-testid="full-translate-go" onClick={() => add.mutate()}>
                {d.chunks != null && translated >= d.chunks ? "全文を訳し終えています" : translated > 0 ? "続きを訳す" : "全文を訳す"}
              </button>
              {expert && (
                <>
                  <select aria-label="モデル" value={model} onChange={(e) => setModel(e.target.value)} className="min-h-9 min-w-0 max-w-full rounded-lg border border-zinc-300 bg-transparent px-2 text-sm dark:border-zinc-700">
                    <option value="">モデル: Models の選択</option>
                    {(models.data?.models ?? []).map((m) => <option key={m.alias} value={m.alias}>{m.alias}</option>)}
                  </select>
                  <select aria-label="優先度" value={priority} onChange={(e) => setPriority(Number(e.target.value))} className="min-h-9 rounded-lg border border-zinc-300 bg-transparent px-2 text-sm dark:border-zinc-700">
                    <option value={0}>優先度: ふつう</option><option value={5}>優先度: 高い</option><option value={-5}>優先度: 低い</option>
                  </select>
                </>
              )}
            </div>
          )}
        </>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-red-600 dark:text-red-400">{error}</p>}
      {translated > 0 && (
        <div className="mt-2">
          <button type="button" className={btn} aria-expanded={open} data-testid="full-translate-read" onClick={() => setOpen((v) => !v)}>{open ? "閉じる" : "訳を読む"}</button>
          {open && <Reader docRef={docRef} />}
        </div>
      )}
    </section>
  );
}
