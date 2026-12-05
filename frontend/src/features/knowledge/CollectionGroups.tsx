/** 「入れる」の下の置き場所（コレクション）を、利用者に分かるカテゴリの見出しごとにまとめて並べる（2026-12-05）。
 *  カテゴリ・表示名はサーバー（knowledge/collection_groups.py）が決める。内部の名前はエキスパートのときだけ小さく出す。
 *  会話の置き場（AI アシスタントに添付したファイルがある会話だけ。答えや検索資料は入れない）は多いので、普段は畳んでおく（開ける）。 */
import { useState } from "react";
import { IconChevronRight, IconTrash } from "../../components/icons";

export interface GroupedCollection {
  collection: string;
  documents: number;
  chunks: number;
  strategy: string;
  search_mode: string;
  category?: string;
  category_label?: string;
  label?: string;
  conversation_gone?: boolean;
  updated?: number | null;
}

// 見出しの順番（サーバーの CATEGORIES と同じ。知らないカテゴリは「その他」へ寄せる）
const ORDER: [string, string][] = [
  ["book", "本"], ["patent", "特許"], ["standard", "規格"], ["research", "調査（Web 収集など）"], ["deep_research", "Deep Research"],
  ["own", "自分で作った置き場"], ["conversation", "会話"], ["other", "その他"],
];

export function CollectionGroups({ items, expert, canEdit, modeLabel, onOpen, onDelete }: {
  items: GroupedCollection[]; expert: boolean; canEdit: boolean; modeLabel: Record<string, string>;
  onOpen: (name: string) => void; onDelete: (name: string) => void;
}) {
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const known = new Set(ORDER.map(([k]) => k));
  const groups = ORDER.map(([key, title]) => ({
    key, title,
    rows: items.filter((c) => (known.has(c.category ?? "") ? c.category : "other") === key)
      // 会話は新しい順（置き場の更新が新しいほど上）。ほかは表示名順
      .sort((a, b) => key === "conversation" ? (b.updated ?? 0) - (a.updated ?? 0) : (a.label ?? a.collection).localeCompare(b.label ?? b.collection, "ja")),
  })).filter((g) => g.rows.length > 0);

  return (
    <div className="space-y-4">
      {groups.map((g) => {
        const folded = g.key === "conversation" && !open[g.key];
        return (
          <section key={g.key} aria-label={g.title} data-testid={`collection-group-${g.key}`}>
            {g.key === "conversation" ? (
              <button type="button" aria-expanded={!folded} onClick={() => setOpen((o) => ({ ...o, [g.key]: !o[g.key] }))}
                className="flex min-h-11 w-full items-center gap-1 text-left text-sm font-semibold text-zinc-700 dark:text-zinc-200">
                <IconChevronRight className={`h-4 w-4 shrink-0 transition-transform ${folded ? "" : "rotate-90"}`} />
                {g.title}<span className="num ml-1 font-normal text-zinc-500">{g.rows.length}</span>
                <span className="ml-2 text-xs font-normal text-zinc-500">{folded ? "開く" : "畳む"}</span>
              </button>
            ) : (
              <h3 className="flex min-h-9 items-baseline gap-1 text-sm font-semibold text-zinc-700 dark:text-zinc-200">
                {g.title}<span className="num font-normal text-zinc-500">{g.rows.length}</span>
              </h3>
            )}
            {!folded && (
              <ul className="space-y-2">
                {g.rows.map((c) => (
                  <li key={c.collection} className="rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
                    <div className="flex items-center gap-3">
                      <span className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-accent-600/15 text-accent-600 dark:text-accent-400">{g.key === "conversation" ? "💬" : "📚"}</span>
                      <button onClick={() => onOpen(c.collection)} className="min-w-0 flex-1 text-left">
                        <p className="truncate text-sm font-semibold">{c.label || c.collection}</p>
                        <p className="num mt-0.5 truncate text-xs text-zinc-500">
                          {c.documents} 文書{expert && ` · ${c.chunks} チャンク · ${c.strategy} · 検索 ${modeLabel[c.search_mode] ?? c.search_mode}`}
                        </p>
                        {expert && <p className="num mt-0.5 truncate text-[11px] text-zinc-400" data-testid="collection-internal-name">{c.collection}</p>}
                      </button>
                      {canEdit && (
                        <button onClick={() => onDelete(c.collection)} aria-label={`${c.label || c.collection}を削除`} className="rounded-lg p-2 text-zinc-400 hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-950/40">
                          <IconTrash />
                        </button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>
        );
      })}
    </div>
  );
}
