/** Knowledge の「探す」が使う検索の呼び出し口（ここ 1 か所）。画面はこの形（SearchHit・SearchResult・SearchOverview）だけを知る。
 *
 *  いまの中身: POST /knowledge/find（文書の順位と当たった所）に、GET /knowledge/documents（資料の一覧）の項目
 *  （番号・出願人・発行元・版・要約の 1 行）を ref で重ねる。find は種類ごとの件数を返さないので、「すべて」の結果を数える。
 *  知識（承認済みの知識エッセンス）は POST /knowledge/essences/search を同じ言葉で引く（旧「知識の横断」の検索）。
 *
 *  差し替え: 串刺し検索（GET /api/v1/search・ブランチ feat/unified-search）ができたら、search() の中だけを書き換える。
 *  向こうの 1 件（type・ref・title・title_ja・excerpt・excerpt_marks・date・exact・detail・open）は SearchHit へ
 *  ほぼそのまま写せる形にしてある（kind=type、marks=excerpt_marks、counts=facets.types、summary=detail.problem / detail.scope）。 */
import { knowledgeApi, ESSENCE_KINDS, type CrossItem, type CrossSearchResult, type FoundDocument, type KnowledgeScope, type LibraryCategory, type LibraryItem } from "./knowledge";

/** 文書の結果の種類（札と要点の出し分け）。 */
export type SearchKind = "patent" | "standard" | "paper" | "book" | "general" | "news";
/** 種類のタブ。「知識」は承認済みの知識エッセンス（文書ではなく、文書から抜き出した 1 件ずつ）。 */
export type SearchScope = "all" | SearchKind | "essence";
export const SEARCH_SCOPES: ReadonlyArray<readonly [SearchScope, string]> = [
  ["all", "すべて"], ["patent", "特許"], ["standard", "規格"], ["paper", "論文"], ["book", "本"], ["general", "一般"], ["essence", "知識"], ["news", "ニュース"],
];

export interface SearchHit {
  ref: string;
  kind: SearchKind;
  title: string;
  /** 訳した題名（あれば題名の代わりに大きく出し、元の題名を小さく添える） */
  titleJa: string;
  /** 公報番号・規格番号・DOI */
  number: string;
  date: string;
  /** 番号がぴったり一致した */
  exact: boolean;
  /** 番号の一致・参照の関係（knowledge.ts の RELATION_LABEL の鍵） */
  relation: string;
  /** 当たった所の抜粋。marks（[開始, 終わり) の組）があればその範囲を、無ければ検索語を強調する */
  excerpt: string;
  marks?: [number, number][];
  /** 抜粋がどこの文か（題名・要約・本文など）とページ。分からなければ空 */
  excerptField: string;
  page: number | null;
  /** 種類ごとの要点の 1 行と、その見出し（特許: 課題、規格: 適用範囲、ほか: 要約）。
   *  いまの API が返すのは要約の 1 行だけなので、見出しはどの種類も「要約」。串刺し検索に替えたら課題・適用範囲を入れる */
  summary: string;
  summaryLabel: string;
  assignees: string[];
  /** 本の著者 */
  authors: string[];
  publisher: string;
  revision: string;
  status: string;
  /** ニュースの媒体・資料の置き場所 */
  media: string;
  collection: string;
}
export interface SearchResult {
  query: string;
  scope: SearchScope;
  items: SearchHit[];
  /** 種類ごとの当たった件数（タブに出す）。all は文書と知識の合計 */
  counts: Record<SearchScope, number>;
  /** 当たった知識（scope が all のときは先頭の数件、essence のときは最初の 1 回分）。essenceNext: 続きの位置（無ければ null） */
  essences: CrossItem[];
  essenceNext: number | null;
  essenceKinds: Record<string, string>;
}
/** 何も探していないときの入口に出すもの: 分類ごとの件数と、新しく入った資料。 */
export interface SearchOverview {
  counts: Record<LibraryCategory, number>;
  total: number;
  recent: SearchHit[];
}

const FIND_SCOPE: Record<SearchKind | "all", KnowledgeScope> = { all: "all", patent: "patents", standard: "standards", paper: "general", book: "general", general: "general", news: "news" };
const SHARD_KIND: Record<string, "patent" | "standard" | "news"> = { patents: "patent", standards: "standard", news: "news" };
const FIND_LIMIT = 30;   // find の上限
const ENRICH_PER_PAGE = 60;
const ESSENCE_LIMIT = 50;
const ESSENCE_PREVIEW = 3;   // 「すべて」に出す知識の数

function fromLibrary(item: LibraryItem): SearchHit {
  return {
    ref: item.ref, kind: SHARD_KIND[item.ref.split(":")[0]] ?? (item.category === "paper" || item.category === "book" ? item.category : "general"),
    title: item.title, titleJa: item.title_ja, number: item.number, date: item.date,
    exact: Boolean(item.hit?.exact), relation: item.hit?.exact ? "exact" : "match",
    excerpt: item.hit && !item.hit.exact && item.hit.field !== "題名" ? item.hit.text : "", excerptField: item.hit?.field ?? "", page: item.hit?.page ?? null,
    summary: item.summary_line, summaryLabel: "要約", assignees: item.assignees ?? [], authors: item.authors ?? [], publisher: item.publisher ?? "", revision: item.revision ?? "",
    status: item.status ?? "", media: item.source && item.source !== item.title ? item.source : "", collection: item.collection,
  };
}

function fromFound(doc: FoundDocument, row: LibraryItem | undefined): SearchHit {
  const base: SearchHit = row ? fromLibrary(row) : {
    ref: doc.ref, kind: SHARD_KIND[doc.ref.split(":")[0]] ?? "general", title: doc.title, titleJa: "", number: "", date: "",
    exact: false, relation: "match", excerpt: "", excerptField: "", page: null, summary: "", summaryLabel: "要約", assignees: [], authors: [], publisher: "", revision: "",
    status: "", media: "", collection: doc.collection,
  };
  const passage = doc.passages[0];
  const page = Number(passage?.locator?.page);
  return {
    ...base, title: base.title || doc.title, relation: doc.relation, exact: doc.relation === "exact",
    excerpt: passage?.text ?? base.excerpt, excerptField: passage ? "本文" : base.excerptField,
    page: Number.isFinite(page) && page > 0 ? page : passage ? null : base.page,
  };
}

/* 同じ言葉の「すべて」の結果（件数の元）・項目の重ね・知識は、種類のタブを切り替える間は使い回す。 */
const NO_ESSENCES: CrossSearchResult = { items: [], next_cursor: null, limit: ESSENCE_LIMIT, kinds: ESSENCE_KINDS };
let shared: { query: string; all: Promise<FoundDocument[]>; rows: Promise<Map<string, LibraryItem>>; essences: Promise<CrossSearchResult> } | null = null;
function sharedFor(query: string) {
  if (shared?.query === query) return shared;
  const all = knowledgeApi.find(query, "all", FIND_LIMIT).then((r) => r.results);
  // 項目の重ねと知識の件数は添えもの。読めなくても文書の結果は出す
  const rows = knowledgeApi.library({ category: "all", q: query, match: "strict", per_page: ENRICH_PER_PAGE })
    .then((page) => {
      const map = new Map<string, LibraryItem>();
      for (const item of page.items) {
        map.set(item.ref, item);
        // 一覧が 1 件にまとめた同じ公報の写しにも、同じ書誌を重ねる
        for (const copy of item.copies ?? []) if (!map.has(copy.ref)) map.set(copy.ref, { ...item, ref: copy.ref, copies: undefined });
      }
      return map;
    }, () => new Map<string, LibraryItem>());
  const essences = knowledgeApi.searchEssences(query, "", 0, ESSENCE_LIMIT).catch(() => NO_ESSENCES);
  const entry = { query, all, rows, essences };
  shared = entry;
  all.catch(() => { if (shared === entry) shared = null; });   // 失敗は覚えない（「もう一度」で問い直す）
  return entry;
}

export const searchApi = {
  /** 言葉・番号で探す。scope は種類のタブ。essenceKind は知識の種類（課題・原理など。scope が essence のときだけ効く）。 */
  async search(query: string, scope: SearchScope = "all", essenceKind = ""): Promise<SearchResult> {
    const q = query.trim();
    const entry = sharedFor(q);
    const [all, rows, essences] = await Promise.all([entry.all, entry.rows, entry.essences]);
    const hits = all.map((doc) => fromFound(doc, rows.get(doc.ref)));
    const counts: Record<SearchScope, number> = { all: 0, patent: 0, standard: 0, paper: 0, book: 0, general: 0, essence: essences.items.length, news: 0 };
    for (const hit of hits) counts[hit.kind] += 1;
    let items = hits;
    let shown = essences;
    if (scope === "essence") {
      items = [];
      if (essenceKind) shown = await knowledgeApi.searchEssences(q, essenceKind, 0, ESSENCE_LIMIT);
    } else if (scope !== "all") {
      // その種類だけで探し直す（「すべて」の上位に入らなかった分も出る）。論文・本・一般は同じ分野の DB なので、重ねた分類で分ける
      const scoped = (await knowledgeApi.find(q, FIND_SCOPE[scope], FIND_LIMIT)).results;
      if (scope === "book") {   // 本は「すべて」の上位の重ねに載らないことがあるので、本の分類だけで項目（著者・出版社）を引き直す
        const books = await knowledgeApi.library({ category: "book", q, match: "strict", per_page: ENRICH_PER_PAGE }).catch(() => null);
        for (const item of books?.items ?? []) rows.set(item.ref, item);
      }
      items = scoped.map((doc) => fromFound(doc, rows.get(doc.ref))).filter((hit) => hit.kind === scope);
      counts[scope] = Math.max(counts[scope], items.length);
    }
    counts.all = hits.length + counts.essence;
    return {
      query: q, scope, items, counts, essenceKinds: shown.kinds ?? ESSENCE_KINDS, essenceNext: shown.next_cursor,
      essences: scope === "essence" ? shown.items : scope === "all" ? shown.items.slice(0, ESSENCE_PREVIEW) : [],
    };
  },
  /** 知識の続き（「もっと見る」）。 */
  async moreEssences(query: string, essenceKind: string, cursor: number): Promise<{ items: CrossItem[]; next: number | null }> {
    const r = await knowledgeApi.searchEssences(query.trim(), essenceKind, cursor, ESSENCE_LIMIT);
    return { items: r.items, next: r.next_cursor };
  },
  /** 知識を比べる（別の文献 2〜3 件の、承認済みの知識を種類ごとに並べる）。 */
  compare: (refs: string[]) => knowledgeApi.compareEssences(refs),
  /** 入口: 分類ごとの件数と、新しく入った資料の数件。 */
  async overview(recent = 5): Promise<SearchOverview> {
    const page = await knowledgeApi.library({ category: "all", sort: "newest", per_page: recent });
    return { counts: page.counts, total: Object.values(page.counts).reduce((a, b) => a + b, 0), recent: page.items.map(fromLibrary) };
  },
};
