/** 調査（答えと根拠）の表示。Knowledge の「調査」の詳細・根拠の資料の「この資料を根拠にした調査」・自動保存の設定。
 *  根拠は 1 件ずつ資料（知識の文書）として開ける。答えの文ごとに、どの根拠のどこに拠るかを出す。 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { knowledgeApi, type ResearchAutoSaveMode, type ResearchClaim, type ResearchEvidence } from "../../../api/knowledge";
import { SegmentedTabs, Skeleton } from "../../../components/ui";
import { CitationProvider, CitedText, flashListItem } from "../CitationMarks";
import type { CiteKind, CiteSource } from "../citations";

const card = "rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-800 dark:bg-zinc-900";
const heading = "mb-2 text-xs font-semibold text-zinc-500";
const VERDICT_LABEL: Record<string, string> = {
  supported: "支持", partially_supported: "一部支持", contradicted: "矛盾", derived: "導出", inferred: "推論", not_found: "根拠なし", unverifiable: "確認できない", not_checked: "未検証",
};
const VERDICT_TONE: Record<string, string> = {
  supported: "bg-emerald-100 text-emerald-800 dark:bg-emerald-500/20 dark:text-emerald-200",
  partially_supported: "bg-lime-100 text-lime-800 dark:bg-lime-500/20 dark:text-lime-200",
  contradicted: "bg-amber-100 text-amber-900 dark:bg-amber-500/25 dark:text-amber-200",
  derived: "bg-sky-100 text-sky-800 dark:bg-sky-500/20 dark:text-sky-200",
  inferred: "bg-violet-100 text-violet-800 dark:bg-violet-500/20 dark:text-violet-200",
  not_found: "bg-zinc-200 text-zinc-700 dark:bg-zinc-700 dark:text-zinc-200",
  unverifiable: "bg-zinc-200 text-zinc-700 dark:bg-zinc-700 dark:text-zinc-200",
  not_checked: "bg-zinc-100 text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400",
};
const AXIS_LABEL: Record<string, string> = { support: "支持度", source_reliability: "出典の信頼性", technical_accuracy: "技術的正確性", applicability: "適用可能性" };
const KIND_OF: Record<ResearchEvidence["type"], CiteKind> = { web: "web", doc: "doc", noesis: "news", patent: "patent", standard: "standard" };
/** 根拠の資料 → 出典の印の小窓の出典。本文の印（R1）か根拠の id（e1）で引ける。 */
function toCite(e: ResearchEvidence, quote?: string, at?: number): CiteSource {
  return { id: e.label || e.id, title: e.title || e.number || e.url, kind: KIND_OF[e.type] ?? "web", url: e.url || undefined, excerpt: quote || e.excerpt || undefined,
    docRef: e.doc_ref && e.available !== false ? e.doc_ref : undefined, noesisRef: e.noesis_ref || undefined, protectedDoc: e.protected, at };
}
const TYPE_LABEL: Record<string, string> = { web: "Web", doc: "資料", noesis: "Noesis", patent: "特許", standard: "規格" };

export function ResearchSection({ docRef, onOpen }: { docRef: string; onOpen: (ref: string) => void }) {
  const { data, isLoading, isError } = useQuery({ queryKey: ["knowledge-research", docRef], queryFn: () => knowledgeApi.research(docRef) });
  const [focus, setFocus] = useState("");
  if (isError) return <p className="text-sm text-zinc-500">調査を読めませんでした。</p>;
  if (isLoading || !data) return <Skeleton className="h-40" />;
  const byId = new Map(data.evidence.map((e) => [e.id, e]));
  const open = (e: ResearchEvidence) => {
    if (e.doc_ref && e.available !== false) onOpen(e.doc_ref);
    else if (e.url) window.open(e.url, "_blank", "noreferrer");
  };
  return (
    <CitationProvider sources={data.evidence.map((e, i) => ({ ...toCite(e), n: i + 1 }))} onJumpList={(id) => flashListItem(document.querySelector<HTMLElement>("[data-cite-list]"), id)}>
    <div className="space-y-4" data-testid="research-detail">
      <section className={card}>
        <h3 className={heading}>答え</h3>
        <p className="whitespace-pre-wrap text-sm leading-relaxed [overflow-wrap:anywhere]" data-testid="research-answer"><CitedText text={data.answer} /></p>
        {data.points.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">{data.points.map((p) => <li key={p}>{p}</li>)}</ul>}
        <p className="num mt-3 text-[11px] text-zinc-400">
          {[data.created_by === "mcp" ? "外部の道具が保存" : data.created_by === "assistant" ? "AI アシスタント" : data.created_by, data.created.slice(0, 16).replace("T", " "),
            data.bound ? "守る資料に結び付いています（手元だけ）" : ""].filter(Boolean).join(" · ")}
        </p>
      </section>
      {data.claims.length > 0 && (
        <section className={card} data-testid="research-claims">
          <h3 className={heading}>主張と根拠<span className="num ml-2 font-normal">{data.claims.length} 件</span>{(() => { const n = data.claims.filter((c) => c.verdict?.label === "not_checked").length; return n > 0 ? <span className="num ml-2 font-normal text-amber-700 dark:text-amber-300" data-testid="research-not-checked">うち未検証 {n} 件</span> : null; })()}</h3>
          <ol className="space-y-3">
            {data.claims.map((c, i) => (
              <li key={i} className={`rounded-xl p-2 text-sm ${c.evidence.some((l) => l.id === focus) ? "bg-violet-50 dark:bg-violet-500/10" : ""}`}>
                <p className="leading-relaxed [overflow-wrap:anywhere]">
                  <span data-testid="claim-verdict" title={c.verdict?.note || undefined}
                    className={`mr-2 rounded-full px-2 py-0.5 text-[11px] font-medium ${c.verdict?.label ? VERDICT_TONE[c.verdict.label] : "bg-zinc-100 text-zinc-500 dark:bg-zinc-800"}`}>
                    {c.verdict?.label ? VERDICT_LABEL[c.verdict.label] : "未判定"}
                  </span>
                  <ClaimText claim={c} byId={byId} />
                </p>
                {c.verdict?.label && Object.keys(c.verdict.scores).length > 0 && (
                  <p className="num mt-0.5 text-[11px] text-zinc-500">{Object.entries(c.verdict.scores).map(([k, v]) => `${AXIS_LABEL[k] ?? k} ${Math.round((v ?? 0) * 100)}%`).join(" · ")}</p>
                )}
                <ul className="mt-1 space-y-1">
                  {c.evidence.map((l) => {
                    const e = byId.get(l.id);
                    return (
                      <li key={l.id} className="text-xs text-zinc-600 dark:text-zinc-400">
                        <button type="button" className="min-h-9 text-left text-accent-700 hover:underline dark:text-accent-300" onClick={() => e && open(e)} onMouseEnter={() => setFocus(l.id)}>
                          {e?.title || e?.url || l.id} ›
                        </button>
                        {l.quote && <blockquote className="mt-0.5 border-l-2 border-zinc-300 pl-2 [overflow-wrap:anywhere] dark:border-zinc-700">{l.quote}</blockquote>}
                      </li>
                    );
                  })}
                </ul>
              </li>
            ))}
          </ol>
        </section>
      )}
      <section className={card} data-testid="research-evidence" data-cite-list="research">
        <h3 className={heading}>根拠の資料<span className="num ml-2 font-normal">{data.evidence.length} 件</span></h3>
        <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
          {data.evidence.map((e) => (
            <li key={e.id} data-cite-id={(e.label || e.id).toUpperCase()} className="rounded-md">
              <button type="button" onClick={() => open(e)} className="flex min-h-11 w-full flex-wrap items-center gap-x-2 gap-y-0.5 py-1.5 text-left text-sm hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
                <span className="shrink-0 rounded-full bg-zinc-100 px-2 py-0.5 text-[11px] font-medium dark:bg-zinc-800">{TYPE_LABEL[e.type] ?? e.type}</span>
                {e.label && <span className="num font-mono text-xs text-zinc-500">{e.label}</span>}
                <span className="min-w-0 flex-1 truncate">{e.title || e.url || e.number}</span>
                <span className="num text-[11px] text-zinc-400">{e.fetched_at ? e.fetched_at.slice(0, 10) : ""}</span>
                {e.protected && <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] text-amber-800 dark:bg-amber-500/20 dark:text-amber-200">守る資料</span>}
              </button>
              {e.excerpt && <p className="pb-2 pl-1 text-xs text-zinc-500 [overflow-wrap:anywhere]">{e.excerpt}</p>}
            </li>
          ))}
        </ul>
      </section>
    </div>
    </CitationProvider>
  );
}

/** 主張の文。数値には、その主張の根拠（原文の抜き書きと位置つき）の印を付ける。根拠が確かめられない判定（根拠なし・確認できない）なら「?」。 */
function ClaimText({ claim, byId }: { claim: ResearchClaim; byId: Map<string, ResearchEvidence> }) {
  const label = claim.verdict?.label;
  const weak = label === "not_found" || label === "unverifiable";
  const unchecked = label === "not_checked";   // 結び付きはあるが、まだ確かめていない: 「未検証」の印（根拠なしの ? とは別）
  const sources = weak ? [] : claim.evidence.flatMap((l) => { const e = byId.get(l.id); return e ? [toCite(e, l.quote, l.at >= 0 ? l.at : undefined)] : []; });
  return (
    <CitationProvider sources={sources} numeric={false}>
      <CitedText text={claim.text} fallbackIds={sources.map((s) => s.id)} unchecked={unchecked} />
    </CitationProvider>
  );
}

/** この資料を根拠にした調査（逆引き）。無ければ何も出さない。 */
export function CitedBy({ docRef, onOpen }: { docRef: string; onOpen: (ref: string) => void }) {
  const { data } = useQuery({ queryKey: ["knowledge-cited-by", docRef], queryFn: () => knowledgeApi.citedBy(docRef), staleTime: 60_000 });
  if (!data || data.research.length === 0) return null;
  return (
    <section className={card} data-testid="cited-by">
      <h3 className={heading}>この資料を根拠にした調査<span className="num ml-2 font-normal">{data.research.length} 件</span></h3>
      <ul>
        {data.research.map((r) => (
          <li key={r.ref}>
            <button type="button" onClick={() => onOpen(r.ref)} className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2 text-left text-sm hover:bg-zinc-100 dark:hover:bg-zinc-800">
              <span className="min-w-0 flex-1 truncate">{r.question}</span>
              <span className="num shrink-0 text-xs text-zinc-500">主張 {r.claims}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

const AUTO_SAVE_TABS = [["deep", "Deep だけ"], ["all", "全部"], ["off", "残さない"]] as const;
const AUTO_SAVE_HELP: Record<ResearchAutoSaveMode, string> = {
  deep: "Deep Research の結果だけ自動で残します（単純な検索は残しません）。",
  all: "AI アシスタントの調べた答えを、単純な検索も含めて全部、根拠の資料ごと自動で残します。",
  off: "自動では残しません（手で保存したものだけ残ります）。",
};

/** 調べた答えを調査として自動で残す範囲（既定は Deep だけ。守る資料の会話は手元だけ。利用者が手で保存したものはどの設定でも残る）。 */
export function AutoSaveToggle({ canEdit }: { canEdit: boolean }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["knowledge-research-settings"], queryFn: knowledgeApi.researchSettings });
  const set = useMutation({ mutationFn: knowledgeApi.setResearchSettings, onSuccess: (v) => qc.setQueryData(["knowledge-research-settings"], v) });
  if (!data) return null;
  return (
    <div data-testid="research-auto-save" className={`space-y-1 ${!canEdit || set.isPending ? "pointer-events-none opacity-60" : ""}`}>
      <p className="text-xs font-medium text-zinc-600 dark:text-zinc-300">調査の自動保存</p>
      <SegmentedTabs ariaLabel="調査の自動保存" value={data.auto_save_mode} tabs={AUTO_SAVE_TABS} onChange={(m) => set.mutate(m)} />
      <p data-testid="research-auto-save-help" className="text-xs text-zinc-500">{AUTO_SAVE_HELP[data.auto_save_mode]}</p>
    </div>
  );
}
