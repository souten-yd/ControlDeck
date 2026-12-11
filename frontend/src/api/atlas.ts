/** 技術の体系（Knowledge Atlas）の API。ControlDeck の中継 /api/v1/knowledge/atlas/*（backend/app/knowledge/atlas_relay.py）を呼ぶ。
 *  ブラウザは Noesis の連携の鍵を持たない。Noesis とつながっていないときは 503（AtlasUnavailable として見分ける）。 */
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "./client";

const BASE = "/knowledge/atlas";

export type Stage = "P0" | "P1" | "P2" | "P3" | "P4" | "P5";
export interface FieldNode { id: number; code: string; label: string; parent_id: number | null; desc: string; books: number; readable: number; concepts: number; children: FieldNode[] }
export interface Taxonomy { scheme: string; nodes: FieldNode[] }
export interface ConceptRow { id: number; name: string; aliases: string[]; basis: string; review_status: string; books: number }
export interface ConceptPage { field: string; concepts: ConceptRow[]; next_cursor: string }
export interface BookRow {
  id: number; ident: string; pid: string; title: string; volume: string; authors: string[]; year: number | null; ndc: string; rights: string; stage: Stage;
  text_status: string; error: Record<string, unknown>; koma_count: number; priority: number; triage: { verdict?: string; basis?: string; reason?: string } | null; fields: string[];
  reason?: { mentions: number; defines: number };
}
export interface BookPage { items: BookRow[]; next_cursor: string; total?: number }
export interface ClaimEvidence { kind: string; stance: string; ref: string; quote: string; quote_modern: string; tier?: string }
export interface Claim {
  id: number; kind: string; text: string; value: string; status: "confirmed" | "unverified" | "outdated" | "disputed" | "wrong"; rank: string; as_of: number | null; valid_from: string; valid_to: string;
  superseded_by: string; reason: string; confidence: number; evidence_count: number; independent_book_count: number; book: string; evidences: ClaimEvidence[]; hidden?: boolean; decided_by?: string; note?: string;
}
export interface Definition { quote: string; quote_modern: string; role?: string; pid?: string; koma?: number | null; lines?: number[][]; heading?: string; title?: string; year?: number | null; review_status?: string; text?: string; status?: string; as_of?: number | null; claim_id?: number; book?: string }
export interface Relation { id: number; name: string; status: string; confidence: number; type?: string }
export interface ConceptCard {
  id: number; name: string; type: string; aliases: string[]; parents: Relation[]; children: Relation[]; related: Relation[]; books: number; basis: string;
  fields: { code: string; label: string; books: number }[]; definitions: Definition[]; claims: Claim[]; hidden_claims: number;
  book_list: { pid: string; title: string; year: number | null; stage: Stage; reason: { mentions: number; defines: number; stage_rank: number } }[]; timeline: { decade: number; books: number }[];
  mentions: { pid: string; chunk_ord: number; role: string; quote: string; quote_modern: string; review_status: string }[];
}
export interface Suggest { concepts: { id: number; name: string; aliases: string[]; books: number }[]; books: { pid: string; title: string; year: number | null; stage: Stage }[] }
export interface AtlasStatus {
  linked: boolean; reason?: string; message?: string; state?: "idle" | "running" | "done_today" | "backoff" | "need_contact" | "failed"; enabled?: boolean;
  stages?: Record<Stage, number>; queue?: { p1_queued: number; p2: number; p3: number; p4: number; p5: number }; failed?: number; no_fulltext?: number; catalog_only?: number;
  today?: { books: number; limit_books: number; mb: number; limit_mb: number }; fetched_total?: number; contact?: { registered: boolean; limit: number; fetched: number; notice: boolean };
  triage?: Record<string, number>; reason_code?: string; artifacts?: { used_gb?: number; limit_gb?: number }; last?: { at: string; count: number; note: string; error: string };
  fields?: Record<string, Record<Stage, number>>;
}
export interface TocItem { title: string; koma: number; level: number }
export interface BookDetail {
  pid: string; id?: number; title: string; volume?: string; authors?: string[]; publisher?: string; year?: number | null; ndc?: string; rights?: string; stage?: Stage; text_status?: string;
  error?: { code?: string; reason?: string; at?: string; tries?: number }; koma_count?: number; toc: TocItem[]; triage?: { verdict?: string; reason?: string } | null; ocr?: { conf_mean?: number; geta_ratio?: number };
}
export interface PageLine { type: string; x: number; y: number; w: number; h: number; conf: number; text: string; text_norm: string; order: number }
export interface PageText {
  pid: string; koma: number; format: string; width: number; height: number; chapter: TocItem | null; section: TocItem | null; geta_ratio: number; lines: PageLine[]; attribution: string; ndl_url: string;
}
export interface QueuePosition { position: number | null; of: number; state: string; pinned?: boolean; verdict?: string; changed?: boolean }

/** Noesis につながっていない・届かない（503）。画面は空の枠にする。 */
export const isUnavailable = (e: unknown): boolean => e instanceof ApiError && e.status === 503;
const qs = (o: Record<string, string | number | undefined | null>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
};

export const atlasApi = {
  status: () => api<AtlasStatus>(`${BASE}/status`),
  taxonomy: () => api<Taxonomy>(`${BASE}/taxonomy`),
  concepts: (code: string, sub: string, cursor: string) => api<ConceptPage>(`${BASE}/fields/${encodeURIComponent(code)}/concepts${qs({ limit: 50, sub, cursor })}`),
  concept: (id: number, hidden: boolean) => api<ConceptCard>(`${BASE}/concepts/${id}${qs({ include_hidden: hidden ? 1 : undefined })}`),
  conceptBooks: (id: number, decade: number | null, cursor: string) => api<BookPage>(`${BASE}/concepts/${id}/books${qs({ decade, cursor, limit: 50 })}`),
  books: (field: string, sub: string, cursor: string) => api<BookPage>(`${BASE}/books${qs({ field, sub, cursor, limit: 50 })}`),
  book: (pid: string, id?: number | null) => api<BookDetail>(`${BASE}/books/${pid}${qs({ id })}`),
  bookConcepts: (pid: string) => api<{ pid: string; concepts: { id: number; name: string; mentions: number; review_status: string }[] }>(`${BASE}/books/${pid}/concepts`),
  pageText: (pid: string, koma: number) => api<PageText>(`${BASE}/books/${pid}/page/${koma}/text`),
  suggest: (q: string) => api<Suggest>(`${BASE}/suggest${qs({ q, limit: 8 })}`),
  /** ページの画像の URL（<img src>。認証は Cookie。無ければ Noesis が 1 枚取る） */
  pageImageUrl: (pid: string, koma: number, w = 1200) => `/api/v1${BASE}/books/${pid}/page/${koma}${qs({ w })}`,
  priorityOn: (pid: string) => api<QueuePosition>(`${BASE}/books/${pid}/priority`, { method: "POST", json: { target: "P5" } }),
  priorityOff: (pid: string) => api<QueuePosition>(`${BASE}/books/${pid}/priority`, { method: "DELETE" }),
  include: (pid: string) => api<QueuePosition>(`${BASE}/books/${pid}/include`, { method: "POST" }),
};

const noRetry = { retry: (n: number, e: unknown) => !isUnavailable(e) && !(e instanceof ApiError && e.status < 500) && n < 1 };
export const useAtlasStatus = () => useQuery({ queryKey: ["atlas", "status"], queryFn: atlasApi.status, refetchInterval: 60_000, ...noRetry });
export const useTaxonomy = (enabled: boolean) => useQuery({ queryKey: ["atlas", "taxonomy"], queryFn: atlasApi.taxonomy, enabled, staleTime: 60_000, ...noRetry });
export const useConcepts = (code: string, sub: string, enabled: boolean) => useInfiniteQuery({
  queryKey: ["atlas", "concepts", code, sub], enabled: enabled && Boolean(code), initialPageParam: "", queryFn: ({ pageParam }) => atlasApi.concepts(code, sub, pageParam),
  getNextPageParam: (last) => last.next_cursor || undefined, ...noRetry,
});
export const useFieldBooks = (code: string, sub: string, enabled: boolean) => useInfiniteQuery({
  queryKey: ["atlas", "books", code, sub], enabled: enabled && Boolean(code), initialPageParam: "", queryFn: ({ pageParam }) => atlasApi.books(code, sub, pageParam),
  getNextPageParam: (last) => last.next_cursor || undefined, ...noRetry,
});
export const useConcept = (id: number | null, hidden: boolean) => useQuery({ queryKey: ["atlas", "concept", id, hidden], queryFn: () => atlasApi.concept(id as number, hidden), enabled: id !== null, placeholderData: (prev) => (prev && prev.id === id ? prev : undefined), ...noRetry });
export const useConceptBooks = (id: number | null, decade: number | null, enabled: boolean) => useInfiniteQuery({
  queryKey: ["atlas", "concept-books", id, decade], enabled: enabled && id !== null, initialPageParam: "", queryFn: ({ pageParam }) => atlasApi.conceptBooks(id as number, decade, pageParam),
  getNextPageParam: (last) => last.next_cursor || undefined, ...noRetry,
});
export const useBook = (pid: string, id?: number | null) => useQuery({ queryKey: ["atlas", "book", pid, id ?? null], queryFn: () => atlasApi.book(pid, id), ...noRetry });
export const usePageText = (pid: string, koma: number) => useQuery({ queryKey: ["atlas", "page-text", pid, koma], queryFn: () => atlasApi.pageText(pid, koma), staleTime: 300_000, ...noRetry });
export const useSuggest = (q: string) => useQuery({ queryKey: ["atlas", "suggest", q], queryFn: () => atlasApi.suggest(q), enabled: q.trim().length > 0, staleTime: 30_000, ...noRetry });

/** 「この本を深く読む」の入れる・取り消す・「取り込む」。成功したら本と状態の問いを引き直す。 */
export function useBookActions(pid: string) {
  const qc = useQueryClient();
  const done = () => { qc.invalidateQueries({ queryKey: ["atlas", "book"] }); qc.invalidateQueries({ queryKey: ["atlas", "status"] }); };
  return {
    on: useMutation({ mutationFn: () => atlasApi.priorityOn(pid), onSuccess: done }),
    off: useMutation({ mutationFn: () => atlasApi.priorityOff(pid), onSuccess: done }),
    include: useMutation({ mutationFn: () => atlasApi.include(pid), onSuccess: done }),
  };
}
