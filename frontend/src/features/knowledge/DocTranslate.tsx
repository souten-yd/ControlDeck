/** 資料の本文・要約・請求項の「訳す」「要約する」（手元の LLM だけ。範囲は全体・章・ページ・選んだ範囲）。
 *  扱いは判定シート（meta.policy の local_llm・ai_use）を backend が読んで決める（画面は ranges の allowed を見るだけ。守る資料も手元なら可）。
 *  長い範囲は塊ごとに順に訳し、できた塊から出す。結果は文書の meta に覚える（次から即）。出どころ（モデル・日時）を小さく。 */
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { knowledgeApi, type DocSummary, type DocumentDetail, type TranslateRow } from "../../api/knowledge";
import { useAuth } from "../../stores";

const MAX = 60_000;
const btn = "min-h-9 rounded-lg border border-zinc-300 px-3 text-sm hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:hover:bg-zinc-800";
const stamp = (m?: string, at?: string) => [m, at ? at.slice(0, 16).replace("T", " ") : ""].filter(Boolean).join(" · ");

export function DocTranslate({ doc }: { doc: Pick<DocumentDetail, "ref" | "text" | "text_chars" | "meta"> }) {
  const can = useAuth((s) => s.can);
  const qc = useQueryClient();
  const ranges = useQuery({ queryKey: ["knowledge-ranges", doc.ref], queryFn: () => knowledgeApi.ranges(doc.ref), enabled: Boolean(doc.text) });
  const [pick, setPick] = useState("all");
  const [custom, setCustom] = useState<{ start: number; end: number } | null>(null);
  const [rows, setRows] = useState<TranslateRow[]>([]);
  const [summary, setSummary] = useState<DocSummary | null>(null);
  const [busy, setBusy] = useState<"" | "tr" | "sum">("");
  const [error, setError] = useState("");
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);
  if (!doc.text || !ranges.data || typeof ranges.data.allowed !== "boolean" || !can("workflows.edit")) return null;
  const info = { ...ranges.data, sections: Array.isArray(ranges.data.sections) ? ranges.data.sections : [] };
  const range = (): { start: number; end: number } => {
    if (pick === "custom" && custom) return custom;
    const sec = info.sections[Number(pick)];
    if (pick !== "all" && sec) return { start: sec.start, end: Math.min(sec.end, sec.start + MAX) };
    return { start: 0, end: Math.min(doc.text_chars ?? doc.text.length, MAX) };
  };
  const useSelection = () => {
    const sel = window.getSelection()?.toString().trim() ?? "";
    const at = sel ? doc.text.indexOf(sel) : -1;
    if (at < 0) { setError("本文の中で文字を選んでから押してください"); return; }
    setError(""); setCustom({ start: at, end: at + Math.min(sel.length, MAX) }); setPick("custom");
  };
  const done = (e: unknown) => setError(e instanceof Error ? e.message : String(e));
  const translate = async () => {
    const r = range();
    setBusy("tr"); setError(""); setRows([]);
    abort.current = new AbortController();
    try {
      await knowledgeApi.translate(doc.ref, r.start, r.end, (row) => {
        if (row.error) setError(row.error);
        else if (row.ja !== undefined) setRows((cur) => [...cur, row]);
      }, abort.current.signal);
      void qc.invalidateQueries({ queryKey: ["knowledge-doc", doc.ref] });
    } catch (e) { if ((e as Error).name !== "AbortError") done(e); } finally { setBusy(""); }
  };
  const summarize = async (force = false) => {
    const r = range();
    setBusy("sum"); setError("");
    try { setSummary(await knowledgeApi.summarize(doc.ref, r.start, r.end, force)); void qc.invalidateQueries({ queryKey: ["knowledge-doc", doc.ref] }); }
    catch (e) { done(e); } finally { setBusy(""); }
  };
  const label = (n: number) => `${n.toLocaleString()} 文字`;
  const cur = range();
  return (
    <section className="rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-800 dark:bg-zinc-900" data-testid="doc-translate" aria-label="訳す・要約する">
      <h3 className="mb-2 text-xs font-semibold text-zinc-500">訳す・要約する <span className="font-normal">（この PC のモデルだけ。クラウドへは出ません）</span></h3>
      {!info.allowed ? (
        <p className="text-sm text-zinc-500" data-testid="doc-translate-denied">この資料は利用条件により AI に入力できないため、訳・要約は使えません。</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <label className="text-xs text-zinc-500" htmlFor="tr-range">範囲</label>
            <select id="tr-range" className="min-h-9 min-w-0 max-w-full rounded-lg border border-zinc-300 bg-transparent px-2 text-sm dark:border-zinc-700" value={pick} onChange={(e) => setPick(e.target.value)}>
              <option value="all">全体{(doc.text_chars ?? doc.text.length) > MAX ? `（先頭 ${MAX.toLocaleString()} 文字）` : ""}</option>
              {info.sections.map((s, i) => <option key={`${s.kind}-${i}`} value={String(i)}>{s.kind === "page" ? "ページ " : "章 "}{s.label}</option>)}
              {custom && <option value="custom">選んだ範囲</option>}
            </select>
            <button type="button" className={btn} onClick={useSelection} title="本文の中で文字を選んでから押すと、その範囲だけを対象にします">選んだ範囲</button>
            <span className="num text-xs text-zinc-500">{label(cur.end - cur.start)}</span>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            {info.english && <button type="button" className={btn} data-testid="doc-tr-translate" disabled={busy !== ""} onClick={() => void translate()}>{busy === "tr" ? "訳しています…" : "訳す"}</button>}
            <button type="button" className={btn} data-testid="doc-tr-summarize" disabled={busy !== ""} onClick={() => void summarize()}>{busy === "sum" ? "要約しています…" : "要約する"}</button>
          </div>
          {error && <p role="alert" className="mt-2 text-sm text-red-600 dark:text-red-400">{error}</p>}
          {rows.length > 0 && (
            <div className="mt-3 space-y-3" data-testid="doc-tr-result" aria-live="polite">
              {rows.map((r) => (
                <div key={r.i} className="text-sm leading-relaxed">
                  <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{r.ja}</p>
                  <details className="mt-0.5"><summary className="cursor-pointer text-[11px] text-zinc-400">原文{r.cached ? "（覚えていた訳）" : ""}</summary><p lang="en" className="whitespace-pre-wrap text-xs text-zinc-500 [overflow-wrap:anywhere]">{r.src}</p></details>
                </div>
              ))}
              {busy === "tr" && <p className="text-xs text-zinc-500">{rows.length} / {rows[0]?.n} の塊まで訳しました…</p>}
              {rows.some((r) => r.model) && <p className="text-[11px] text-zinc-400" data-testid="doc-tr-origin">訳: {stamp(rows.find((r) => r.model)?.model, rows.find((r) => r.at)?.at)}（機械翻訳・未確認）</p>}
            </div>
          )}
          {summary && (
            <div className="mt-3" data-testid="doc-sum-result">
              <p className="whitespace-pre-wrap text-sm leading-relaxed [overflow-wrap:anywhere]">{summary.text}</p>
              <p className="mt-1 text-[11px] text-zinc-400">要約: {stamp(summary.model, summary.at)}{summary.cached ? "（覚えていた要約）" : ""}（AI の要約・未確認） <button type="button" className="underline" onClick={() => void summarize(true)}>作り直す</button></p>
            </div>
          )}
        </>
      )}
    </section>
  );
}
