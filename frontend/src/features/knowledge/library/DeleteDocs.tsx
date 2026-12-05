/** 資料を選んで消す（backend/app/knowledge/trash.py と対）。消した資料は 30 日間「ごみ箱」に入り、戻せる。
 *  - DeleteConfirm: 確かめの小窓（件数・30 日間は戻せる）。同じ公報のまとめの行は、どの写しを消すかを選べる（既定は全部）。
 *  - TrashSheet: ごみ箱の一覧と「戻す」（エキスパートのときだけ入口を出す）。
 *  - DocMenu: 詳細の「…」から「この資料を消す」。 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { knowledgeApi, type LibraryCopy, type LibraryItem } from "../../../api/knowledge";
import { IconDots, IconTrash } from "../../../components/icons";
import { BottomSheet, ConfirmDialog, Skeleton, secondaryButtonClass } from "../../../components/ui";
import { useToasts } from "../../../stores";

/** 消した・戻したあとに読み直すもの（一覧・件数・詳細・ごみ箱）。 */
export function useRefreshLibrary() {
  const qc = useQueryClient();
  return () => { for (const key of ["knowledge-library", "knowledge-search-overview", "knowledge-doc", "knowledge-trash"]) qc.invalidateQueries({ queryKey: [key] }); };
}

/** 消す 1 件のまとまり（表の 1 行）。写しがあれば、どれを消すか選べる。 */
export interface DeleteGroup { key: string; label: string; refs: { ref: string; label: string }[] }

export function groupOf(item: LibraryItem): DeleteGroup {
  const label = `${item.number ? `${item.number} ` : ""}${item.title_ja || item.title || "（題名なし）"}`;
  return {
    key: item.ref, label,
    refs: [{ ref: item.ref, label: item.has_original ? "この文書（手元の PDF）" : "この文書" },
      ...(item.copies ?? []).map((c) => ({ ref: c.ref, label: `${c.protected ? "守る資料" : "公開"}${c.has_original ? "・手元の PDF" : "・公報のページ"}` }))],
  };
}

/** 詳細の「この資料を消す」: 同じ公報のほかの写しは、既定では消さない（選べる）。 */
export function detailGroup(ref: string, label: string, copies: LibraryCopy[] | undefined): DeleteGroup {
  const list = copies && copies.length > 1 ? copies : [];
  return { key: ref, label: label || "この資料", refs: list.length
    ? list.map((c) => ({ ref: c.ref, label: `${c.ref === ref ? "この文書" : "ほかの写し"}（${c.protected ? "守る資料" : "公開"}${c.has_original ? "・手元の PDF" : "・公報のページ"}）` }))
    : [{ ref, label: "この文書" }] };
}

export function DeleteConfirm({ groups, extraRefs = [], keep = [], onClose, onDone }: {
  groups: DeleteGroup[]; /** 一覧に出ていない（ほかのページの）選択の ref */ extraRefs?: string[]; /** 最初は外しておく ref */ keep?: string[];
  onClose: () => void; onDone: (refs: string[]) => void;
}) {
  const [off, setOff] = useState<Set<string>>(new Set(keep));
  const show = useToasts((s) => s.show);
  const refresh = useRefreshLibrary();
  const refs = [...groups.flatMap((g) => g.refs.map((r) => r.ref)).filter((r) => !off.has(r)), ...extraRefs];
  const multi = groups.filter((g) => g.refs.length > 1);
  const del = useMutation({
    mutationFn: () => knowledgeApi.deleteDocuments(refs),
    onSuccess: (done) => {
      refresh();
      show(`${done.length} 件をごみ箱へ入れました。30 日間は戻せます`, "success", {
        label: "元に戻す",
        onClick: () => { knowledgeApi.restoreDocuments(done).then(() => refresh()).catch((e) => show(e instanceof Error ? e.message : String(e), "error")); },
      }, 10_000);
      onDone(done);
    },
    onError: (e) => show(e instanceof Error ? e.message : String(e), "error"),
  });
  const names = groups.filter((g) => g.refs.length === 1).slice(0, 3).map((g) => g.label);
  return (
    <ConfirmDialog title={`${refs.length} 件の資料を消しますか`} confirmLabel={`消す（${refs.length} 件）`} busy={del.isPending} disabled={refs.length === 0}
      message="消した資料は 30 日間ごみ箱に入り、一覧・検索・AI から見えなくなります。30 日以内なら戻せます（資料の「ごみ箱」から）。30 日を過ぎると原本も含めて完全に消えます。"
      onConfirm={() => del.mutate()} onClose={onClose}>
      <div data-testid="delete-confirm" className="mt-3 space-y-2 text-sm">
        {names.length > 0 && <p className="text-xs text-zinc-500 [overflow-wrap:anywhere]">{names.join("、")}{refs.length > names.length ? ` ほか ${refs.length - names.length} 件` : ""}</p>}
        {multi.map((g) => (
          <fieldset key={g.key} className="rounded-xl border border-zinc-200 p-2 dark:border-zinc-700">
            <legend className="px-1 text-xs font-medium [overflow-wrap:anywhere]">{g.label}（同じ公報の文書）</legend>
            {g.refs.map((r) => (
              <label key={r.ref} className="flex min-h-11 items-center gap-2 text-xs">
                <input type="checkbox" className="h-4 w-4 accent-accent-600" checked={!off.has(r.ref)}
                  onChange={(e) => setOff((o) => { const n = new Set(o); if (e.target.checked) n.delete(r.ref); else n.add(r.ref); return n; })} />
                <span className="[overflow-wrap:anywhere]">{r.label}</span>
              </label>
            ))}
          </fieldset>
        ))}
      </div>
    </ConfirmDialog>
  );
}

export function TrashSheet({ onClose }: { onClose: () => void }) {
  const { data, isLoading } = useQuery({ queryKey: ["knowledge-trash"], queryFn: knowledgeApi.trash });
  const show = useToasts((s) => s.show);
  const refresh = useRefreshLibrary();
  const restore = useMutation({
    mutationFn: (refs: string[]) => knowledgeApi.restoreDocuments(refs),
    onSuccess: ({ restored, conflicts }) => {
      refresh();
      show(conflicts.length ? `${restored.length} 件を戻しました（${conflicts.length} 件は同じ識別子の文書があり戻せません）` : `${restored.length} 件を戻しました`, conflicts.length ? "info" : "success");
    },
    onError: (e) => show(e instanceof Error ? e.message : String(e), "error"),
  });
  const restoreColl = useMutation({
    mutationFn: (name: string) => knowledgeApi.restoreCollection(name),
    onSuccess: ({ restored }) => { refresh(); show(`${restored.length} 件を置き場ごと戻しました`, "success"); },
    onError: (e) => show(e instanceof Error ? e.message : String(e), "error"),
  });
  return (
    <BottomSheet title="ごみ箱" onClose={onClose} wide>
      <div data-testid="trash-sheet" className="space-y-3">
        <p className="text-xs leading-relaxed text-zinc-500">消してから 30 日たつと、原本も含めて完全に消えます。それまでは戻せます。</p>
        {isLoading ? <Skeleton className="h-16" /> : !data?.items.length ? <p className="py-6 text-center text-sm text-zinc-500">ごみ箱は空です。</p> : (
          <>
            {data.collections?.length > 0 && (
              <div data-testid="trash-collections" className="space-y-1 rounded-xl border border-zinc-200 p-2 dark:border-zinc-700">
                <p className="text-xs font-medium text-zinc-600 dark:text-zinc-300">置き場ごとに戻す</p>
                {data.collections.map((c) => (
                  <div key={c.collection} className="flex items-center gap-3">
                    <span className="min-w-0 flex-1 text-xs text-zinc-500 [overflow-wrap:anywhere]">{c.collection} · {c.count} 件 · あと {c.days_left} 日</span>
                    <button type="button" className={secondaryButtonClass} disabled={restoreColl.isPending} onClick={() => restoreColl.mutate(c.collection)}>{c.collection}を戻す</button>
                  </div>
                ))}
              </div>
            )}
            <div className="flex justify-end"><button type="button" className={secondaryButtonClass} disabled={restore.isPending} onClick={() => restore.mutate(data.items.map((i) => i.ref))}>すべて戻す（{data.items.length} 件）</button></div>
            <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
              {data.items.map((i) => (
                <li key={i.ref} className="flex items-center gap-3 py-2">
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm font-medium [overflow-wrap:anywhere]">{i.number ? `${i.number} ` : ""}{i.title || "（題名なし）"}</span>
                    <span className="block text-xs text-zinc-500">{i.from} · {i.ref} · あと {i.days_left} 日で完全に消える</span>
                  </span>
                  <button type="button" className={secondaryButtonClass} disabled={restore.isPending} onClick={() => restore.mutate([i.ref])}>戻す</button>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </BottomSheet>
  );
}

/** 詳細の「…」。メニューは 1 項目だけ（この資料を消す）。権限の無い人には出さない（呼ぶ側で判定）。 */
export function DocMenu({ docRef: ref, group, onDeleted }: { docRef: string; group: DeleteGroup; onDeleted: () => void }) {
  const [open, setOpen] = useState(false);
  const [confirm, setConfirm] = useState(false);
  return (
    <span className="relative">
      <button type="button" aria-label="その他の操作" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((o) => !o)}
        className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-xl text-zinc-500 hover:bg-zinc-100 dark:hover:bg-zinc-800"><IconDots aria-hidden /></button>
      {open && (
        <>
          <button type="button" aria-label="メニューを閉じる" className="fixed inset-0 z-30 cursor-default" onClick={() => setOpen(false)} />
          <div role="menu" className="absolute left-0 z-40 mt-1 min-w-48 rounded-xl border border-zinc-200 bg-white p-1 shadow-lg dark:border-zinc-700 dark:bg-zinc-900">
            <button type="button" role="menuitem" onClick={() => { setOpen(false); setConfirm(true); }}
              className="flex min-h-11 w-full items-center gap-2 rounded-lg px-3 text-left text-sm text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-500/10"><IconTrash aria-hidden />この資料を消す</button>
          </div>
        </>
      )}
      {confirm && <DeleteConfirm groups={[group]} keep={group.refs.map((r) => r.ref).filter((r) => r !== ref)} onClose={() => setConfirm(false)} onDone={() => { setConfirm(false); onDeleted(); }} />}
    </span>
  );
}
