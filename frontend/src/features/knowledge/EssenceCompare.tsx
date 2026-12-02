/** 知識（承認済みの知識エッセンス）の結果のカードと、比べる表（K2）。Knowledge の「探す」が使う。
 *  カード: 文献の題名から文献の画面へ行ける・引用は折りたたみ・承認の日時・「比べる台にのせる」（別の文献 2〜3 件まで）。
 *  表: 種類ごとに並べて見せるだけ（AI の判断は足さない。backend/app/knowledge/cross.py と対になる）。
 *  2026-12-02: 「知識の横断」タブをやめ、検索は「探す」の 1 つの窓へまとめた（種類「知識」）。ここには見せる部品だけが残る。 */
import type { CrossCompareResult, CrossItem } from "../../api/knowledge";
import { EmptyState, secondaryButtonClass } from "../../components/ui";

export const MAX_COMPARE = 3;

export function EssenceCard({ item, kinds, selected, onToggle, onOpen }: {
  item: CrossItem; kinds: Record<string, string>; selected: boolean; onToggle: () => void; onOpen: () => void;
}) {
  return (
    <li className="rounded-2xl border border-zinc-200 bg-white p-3 text-sm shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
      <div className="flex flex-wrap items-center gap-2">
        <button onClick={onOpen} className="min-w-0 flex-1 text-left">
          <span className="truncate font-semibold text-accent-700 dark:text-accent-300">{item.doc_title}</span>
        </button>
        <span className="shrink-0 rounded-full bg-zinc-100 px-2 py-0.5 text-[11px] text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">
          {kinds[item.kind] ?? item.kind}
        </span>
        <span className="num shrink-0 text-[11px] text-zinc-400">
          {item.reviewed_at ? `承認 ${new Date(item.reviewed_at * 1000).toLocaleString("ja-JP")}` : ""}
        </span>
      </div>
      <p className="mt-1.5 break-words font-medium leading-relaxed">{item.summary}</p>
      <details className="mt-1.5">
        <summary className="cursor-pointer text-xs text-accent-700 dark:text-accent-300">引用</summary>
        <blockquote className="mt-1 whitespace-pre-wrap break-words border-l-2 border-zinc-300 pl-2 text-xs leading-relaxed text-zinc-600 dark:border-zinc-700 dark:text-zinc-400">
          {item.quote}
        </blockquote>
      </details>
      <div className="mt-2">
        <button className={selected
          ? "min-h-11 w-full rounded-xl border border-accent-600 px-3 text-sm font-medium text-accent-700 dark:text-accent-300"
          : `${secondaryButtonClass} w-full`} onClick={onToggle}>
          {selected ? "✓ 比べる台にのせてある（外す）" : "比べる台にのせる"}
        </button>
      </div>
    </li>
  );
}

/** 種類ごとの表。320px では横スクロール（縦積みにすると文献の対応が読み取れなくなるため）。 */
export function CompareTable({ result, onOpen }: { result: CrossCompareResult; onOpen: (ref: string) => void }) {
  return (
    <div className="space-y-2">
      <p className="text-xs text-zinc-500">
        承認済みの知識を並べて見せるだけです（AI の判断は加えていません）。
      </p>
      {result.rows.length === 0 ? (
        <EmptyState>選んだ文献には、まだ承認済みの知識がありません。文献の画面で知識を承認してください。</EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-2xl border border-zinc-200 dark:border-zinc-800">
          <table className="w-full min-w-[560px] border-collapse text-sm">
            <thead>
              <tr className="border-b border-zinc-200 text-left text-xs text-zinc-500 dark:border-zinc-800">
                <th className="w-24 px-3 py-2 font-semibold">種類</th>
                {result.documents.map((d) => (
                  <th key={d.ref} className="px-3 py-2 font-semibold">
                    <button onClick={() => onOpen(d.ref)} className="min-h-9 text-left text-accent-700 dark:text-accent-300">
                      {d.title}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {result.rows.map((row) => (
                <tr key={row.kind} className="border-b border-zinc-100 align-top last:border-b-0 dark:border-zinc-800/60">
                  <th className="px-3 py-2 text-left text-xs font-semibold text-zinc-500">{row.label}</th>
                  {row.cells.map((cell, i) => (
                    <td key={i} className="px-3 py-2">
                      {cell.length === 0 ? (
                        <span className="text-xs text-zinc-400">—</span>
                      ) : cell.map((item, j) => (
                        <div key={j} className="mb-2 last:mb-0">
                          <p className="break-words font-medium leading-relaxed">{item.summary}</p>
                          <details className="mt-0.5">
                            <summary className="cursor-pointer text-xs text-accent-700 dark:text-accent-300">引用</summary>
                            <blockquote className="mt-1 whitespace-pre-wrap break-words border-l-2 border-zinc-300 pl-2 text-xs leading-relaxed text-zinc-600 dark:border-zinc-700 dark:text-zinc-400">
                              {item.quote}
                            </blockquote>
                          </details>
                        </div>
                      ))}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
