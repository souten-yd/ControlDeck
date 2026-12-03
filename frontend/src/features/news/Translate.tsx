/** 英語の文の「訳す」（News の見出し・まとめ・記事の板）。道は 1 本: POST /news/translate（覚え → Noesis の訳 → 手元の LLM。backend/app/news/translate.py）。
 *  画面が開いたとき、英語の文は lookup_only（LLM を呼ばず、覚え・Noesis にある訳だけ）で 1 回にまとめて引き、訳があれば日本語で出して原文を小さく添える。
 *  訳が無いときだけ「訳す」を出し、押したときに手元の LLM で訳して覚える。 */
import { useEffect, useState, useSyncExternalStore } from "react";
import { api } from "../../api/client";

export interface Tr { ja: string; origin: string }
interface Row { text: string; item_id?: number; field?: "title" | "summary" }

const JA = /[぀-ヿ一-鿿]/;
const LATIN = /[A-Za-z]/g;
export const norm = (text: string) => text.replace(/\s+/g, " ").trim();
/** 日本語の文字が無く、英字が 3 つ以上ある文 */
export const isEnglish = (text: string) => !JA.test(text) && (text.match(LATIN)?.length ?? 0) >= 3;

const cache = new Map<string, Tr>();
const asked = new Set<string>();
const listeners = new Set<() => void>();
let version = 0;
const bump = () => { version += 1; listeners.forEach((l) => l()); };
const subscribe = (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; };
export const subscribeTr = subscribe;
export const hasTr = (text: string) => cache.has(norm(text));

async function call(rows: Row[], lookupOnly: boolean): Promise<void> {
  const r = await api<{ results: { text: string; ja: string; origin: string }[] }>("/news/translate", {
    method: "POST", json: { texts: rows.map((x) => ({ text: x.text, item_id: x.item_id, field: x.field ?? "summary" })), lookup_only: lookupOnly },
  });
  r.results.forEach((x, i) => { if (x.ja) cache.set(norm(rows[i].text), { ja: x.ja, origin: x.origin }); });
  bump();
}

let queue: Row[] = [];
let timer: ReturnType<typeof setTimeout> | null = null;
/** 英語の文の「あれば引く」。50ms の間にたまった分を 1 回の要求にまとめる（カードが並んでも要求は 1 回）。 */
export function lookupSoon(row: Row) {
  const k = norm(row.text);
  if (!isEnglish(k) || cache.has(k) || asked.has(k)) return;
  asked.add(k);
  queue.push({ ...row, text: k });
  timer ??= setTimeout(() => {
    const rows = queue.splice(0, 30);
    timer = null;
    if (queue.length) { const rest = queue; queue = []; rest.forEach((r) => { asked.delete(r.text); lookupSoon(r); }); }
    void call(rows, true).catch(() => { rows.forEach((r) => asked.delete(r.text)); });
  }, 50);
}

/** 押したとき: 訳が無いものを手元の LLM で訳す（30 件ずつ） */
export async function translateNow(rows: Row[]): Promise<void> {
  const todo = rows.map((r) => ({ ...r, text: norm(r.text) })).filter((r) => isEnglish(r.text) && !cache.has(r.text));
  for (let i = 0; i < todo.length; i += 30) await call(todo.slice(i, i + 30), false);
}

export function useTranslation(text: string, itemId?: number, field: "title" | "summary" = "summary") {
  useSyncExternalStore(subscribe, () => version);
  const k = norm(text);
  const en = isEnglish(k);
  useEffect(() => { if (en) lookupSoon({ text: k, item_id: itemId, field }); }, [en, k, itemId, field]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async () => {
    setBusy(true); setError("");
    try { await translateNow([{ text: k, item_id: itemId, field }]); if (!cache.has(k)) setError("訳せませんでした"); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };
  return { en, tr: en ? cache.get(k) : undefined, busy, error, run };
}

/** 「訳す」ボタン（英語で、まだ訳が無いときだけ）。訳せたら消え、日本語が出る。 */
export function TranslateButton({ state, className = "nw-tr-btn" }: { state: ReturnType<typeof useTranslation>; className?: string }) {
  if (!state.en || state.tr) return state.error ? <span role="alert" className="nw-tr-err">{state.error}</span> : null;
  return (
    <>
      <button type="button" className={className} data-testid="tr-btn" disabled={state.busy} aria-busy={state.busy} onClick={(e) => { e.preventDefault(); e.stopPropagation(); void state.run(); }}>
        {state.busy ? "訳しています…" : "訳す"}
      </button>
      {state.error && <span role="alert" className="nw-tr-err">{state.error}</span>}
    </>
  );
}

/** 訳したあとの原文（小さく）。出どころ（Noesis・モデル名）はタップ（長押し）の title に。 */
export function OriginalLine({ text, tr }: { text: string; tr?: Tr }) {
  if (!tr) return null;
  return <small className="nw-tr-orig" lang="en" data-testid="tr-orig" title={`訳の出どころ: ${tr.origin}`}>{text}</small>;
}
