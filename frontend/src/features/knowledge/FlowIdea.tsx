/** 3 段の画面の 3 段目「アイデア」。知識を根拠（0〜3 件）に、発明の仮説を自分の言葉で書いて案件にする。
 *  AI は書かない・外部へ送らない。いまある API だけで作る:
 *  案件を作る（POST /patents/cases）→ 課題・着想を概要へ（PATCH）→ 根拠の資料を先行文献に A（参考）で登録（POST refs）。
 *  根拠を版つきで固定して保存する Idea Canvas（K4）の API はまだ無いので、根拠は「文献の関連のメモ」として残る。 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { ESSENCE_KINDS } from "../../api/knowledge";
import { patentsApi } from "../../api/patents";
import { IconButton, primaryButtonClass } from "../../components/ui";
import { IconChevronRight, IconX } from "../../components/icons";
import { useAuth, useToasts } from "../../stores";
import { DeadlineChip, card, errorText, input, subheading, textLink } from "../patents/shared";

export const MAX_EVIDENCE = 3;
/** 根拠にできる知識 1 件（承認済みの知識エッセンス）。key は「エッセンスの参照 # 番号」。 */
export interface Evidence {
  key: string; essence_ref: string; item_index: number; doc_ref: string; doc_title: string;
  kind: string; summary: string; quote: string; start?: number; end?: number;
}
export interface IdeaDraft { title: string; problem: string; solution: string }
export const EMPTY_DRAFT: IdeaDraft = { title: "", problem: "", solution: "" };

/** 知識の種類ごとの色（8 種）。同じ種類は資料をまたいで同じ色なので、並べたときに「課題どうし」「原理どうし」が目で拾える。 */
const KIND_TONE: Record<string, string> = {
  problem: "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200",
  cause: "bg-orange-100 text-orange-800 dark:bg-orange-900/40 dark:text-orange-200",
  principle: "bg-accent-100 text-accent-800 dark:bg-accent-900/50 dark:text-accent-200",
  mechanism: "bg-violet-100 text-violet-800 dark:bg-violet-900/40 dark:text-violet-200",
  implementation: "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200",
  effect: "bg-teal-100 text-teal-800 dark:bg-teal-900/40 dark:text-teal-200",
  constraint: "bg-zinc-200 text-zinc-700 dark:bg-zinc-700 dark:text-zinc-200",
  application: "bg-pink-100 text-pink-800 dark:bg-pink-900/40 dark:text-pink-200",
};
export function KindChip({ kind, kinds = ESSENCE_KINDS }: { kind: string; kinds?: Record<string, string> }) {
  return <span className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium ${KIND_TONE[kind] ?? KIND_TONE.constraint}`}>{kinds[kind] ?? kind}</span>;
}

export function IdeaPanel({ evidence, draft, onDraft, onRemove, onCite, onPick }: {
  evidence: Evidence[]; draft: IdeaDraft; onDraft: (d: IdeaDraft) => void;
  onRemove: (key: string) => void; onCite: (e: Evidence) => void; onPick: () => void;
}) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const show = useToasts((s) => s.show);
  const editable = useAuth((s) => s.can)("workflows.edit");
  const { data: cases } = useQuery({ queryKey: ["patents"], queryFn: patentsApi.list });
  const create = useMutation({
    mutationFn: async () => {
      const made = await patentsApi.create(draft.title.trim());
      // 案件はできているので、続きが失敗しても案件へ進める（書いた内容は案件のページで足せる）
      try {
        if (draft.problem.trim() || draft.solution.trim()) {
          await patentsApi.patch(made.id, { data: { problem: draft.problem.trim(), solution: draft.solution.trim() } });
        }
        const docs = new Map<string, Evidence[]>();
        for (const e of evidence) docs.set(e.doc_ref, [...(docs.get(e.doc_ref) ?? []), e]);
        for (const [doc_ref, list] of docs) {
          await patentsApi.addRef(made.id, {
            doc_ref, ref: list[0].doc_title, category: "A",
            relevance: list.map((e) => `${ESSENCE_KINDS[e.kind] ?? e.kind}: ${e.summary}`).join(" / ").slice(0, 2000),
          });
        }
        return { id: made.id, partial: false };
      } catch {
        return { id: made.id, partial: true };
      }
    },
    onSuccess: ({ id, partial }) => {
      qc.invalidateQueries({ queryKey: ["patents"] });
      show(partial ? "案件は作りましたが、課題か根拠の一部を入れられませんでした。案件のページで足してください" : "案件を作りました", partial ? "error" : undefined);
      navigate(`/patents/${id}`);
    },
    onError: (e) => show(errorText(e), "error"),
  });
  const recent = [...(cases ?? [])].sort((a, b) => b.updated - a.updated).slice(0, 4);
  const set = (patch: Partial<IdeaDraft>) => onDraft({ ...draft, ...patch });

  return (
    <section aria-labelledby="flow-idea-title" className={`${card} space-y-4`}>
      <header>
        <h2 id="flow-idea-title" className="text-base font-semibold">アイデア</h2>
        <p className="mt-0.5 text-xs leading-relaxed text-zinc-500">知識を根拠に、発明の仮説を自分の言葉で書きます。AI は書きません。内容は外部へ送りません。</p>
      </header>

      <div>
        <h3 className={subheading}>根拠にする知識 <span className="num font-normal">{evidence.length}/{MAX_EVIDENCE}</span></h3>
        {evidence.length === 0 ? (
          <p className="mt-1.5 rounded-xl border border-dashed border-zinc-300 px-3 py-3 text-xs leading-relaxed text-zinc-500 dark:border-zinc-700">
            まだ選んでいません。知識の「根拠にする」で {MAX_EVIDENCE} 件まで選べます（選ばなくても書けます）。
            <button type="button" className={`${textLink} ml-1 lg:hidden`} onClick={onPick}>知識を選ぶ</button>
          </p>
        ) : (
          <ul className="mt-1.5 space-y-2">
            {evidence.map((e) => (
              <li key={e.key} className="nx-enter flex items-start gap-1 rounded-xl bg-zinc-50 py-1.5 pl-3 pr-1 dark:bg-zinc-800/50">
                <button type="button" onClick={() => onCite(e)} aria-label={`「${e.summary}」の引用元を見る`} className="min-h-11 min-w-0 flex-1 text-left">
                  <span className="flex items-center gap-1.5"><KindChip kind={e.kind} /><span className="min-w-0 truncate text-[11px] text-zinc-500">{e.doc_title}</span></span>
                  <span className="mt-1 block break-words text-sm leading-snug">{e.summary}</span>
                </button>
                <IconButton variant="ghost" label={`「${e.summary}」を根拠から外す`} onClick={() => onRemove(e.key)}><IconX /></IconButton>
              </li>
            ))}
          </ul>
        )}
      </div>

      {editable ? (
        <form className="space-y-3" onSubmit={(ev) => { ev.preventDefault(); if (draft.title.trim()) create.mutate(); }}>
          <label className="block text-xs font-medium text-zinc-500">発明の名称
            <input className={`${input} mt-1 text-zinc-900 dark:text-zinc-100`} value={draft.title} maxLength={300} placeholder="例: 温度で切り替えるゲート駆動"
              onChange={(ev) => set({ title: ev.target.value })} />
          </label>
          <label className="block text-xs font-medium text-zinc-500">課題（何に困っているか）
            <textarea className={`${input} mt-1 min-h-16 text-zinc-900 dark:text-zinc-100`} value={draft.problem} onChange={(ev) => set({ problem: ev.target.value })} />
          </label>
          <label className="block text-xs font-medium text-zinc-500">解決の着想（どう解くか）
            <textarea className={`${input} mt-1 min-h-16 text-zinc-900 dark:text-zinc-100`} value={draft.solution} onChange={(ev) => set({ solution: ev.target.value })} />
          </label>
          <button className={`${primaryButtonClass} w-full`} disabled={!draft.title.trim() || create.isPending}>
            {create.isPending ? "作っています…" : "案件にして続ける"}
          </button>
          <p className="text-xs leading-relaxed text-zinc-500">課題と着想は案件の「概要」に、根拠の資料は「文献」に参考（A）として入ります。</p>
        </form>
      ) : (
        <p className="text-xs text-zinc-500">案件を作る権限がありません。知識を見ることと、引用元を確かめることはできます。</p>
      )}

      {recent.length > 0 && (
        <div className="border-t border-zinc-100 pt-3 dark:border-zinc-800">
          <h3 className={subheading}>これまでの案件</h3>
          <ul className="mt-1">
            {recent.map((c) => (
              <li key={c.id}>
                <Link to={`/patents/${c.id}`} className="flex min-h-11 items-center gap-2 text-sm hover:text-accent-700 dark:hover:text-accent-300">
                  <span className="min-w-0 flex-1">
                    <span className="block truncate">{c.title}</span>
                    <span className="block truncate text-xs text-zinc-500">{c.stage_label}</span>
                  </span>
                  {c.next_deadline && <DeadlineChip days={c.next_deadline.days_left} />}
                  <IconChevronRight aria-hidden className="shrink-0 text-zinc-400" />
                </Link>
              </li>
            ))}
          </ul>
          <Link to="/patents" className={textLink}>すべての案件</Link>
        </div>
      )}
    </section>
  );
}
