/** 置き場（コレクション）を消す確認（backend/app/knowledge/trash.py の trash_collection と対）。
 *  消すと中身は 30 日間ごみ箱に入り、戻せる。消える件数と種類（本・守る資料・規格）を出す。
 *  本・規格・ニュースのような決まった置き場は置き場そのものを残して中身だけをごみ箱へ入れる（理由を 1 行）。 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { knowledgeApi } from "../../api/knowledge";
import { ConfirmDialog, Skeleton } from "../../components/ui";
import { useToasts } from "../../stores";

export function DeleteCollection({ name, label, onClose }: { name: string; label: string; onClose: () => void }) {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const { data, error, isLoading } = useQuery({ queryKey: ["knowledge-delete-preview", name], queryFn: () => knowledgeApi.collectionDeletePreview(name), retry: false });
  const refresh = () => { for (const k of ["knowledge", "knowledge-library", "knowledge-search-overview", "knowledge-trash"]) qc.invalidateQueries({ queryKey: [k] }); };
  const del = useMutation({
    mutationFn: () => knowledgeApi.deleteCollection(name),
    onSuccess: (out) => {
      refresh();
      onClose();
      if (out.trashed === 0) { show("削除しました", "success"); return; }
      show(`${out.trashed} 件をごみ箱へ入れました。${out.retention_days} 日間は戻せます`, "success", {
        label: "元に戻す",
        onClick: () => { knowledgeApi.restoreCollection(name).then(() => refresh()).catch((e) => show(e instanceof Error ? e.message : String(e), "error")); },
      }, 10_000);
    },
    onError: (e) => show(e instanceof Error ? e.message : String(e), "error"),
  });
  const keeps = !!data?.keeps_collection;
  const parts = data ? [data.books > 0 && `本 ${data.books} 件`, data.standards > 0 && `規格 ${data.standards} 件`, data.protected > 0 && `守る資料 ${data.protected} 件`].filter(Boolean) as string[] : [];
  return (
    <ConfirmDialog title={keeps ? `「${label}」の中身をごみ箱へ入れますか？` : `「${label}」を削除しますか？`}
      confirmLabel={keeps ? "中身をごみ箱へ" : "削除する"} busy={del.isPending} disabled={isLoading || !!error}
      message={`中身は ${data?.retention_days ?? 30} 日間ごみ箱に入り、一覧・検索・AI から見えなくなります。期間内なら戻せます（資料の「ごみ箱」か、消した直後の「元に戻す」）。過ぎると原本も含めて完全に消えます。`}
      onConfirm={() => del.mutate()} onClose={onClose}>
      <div data-testid="delete-collection-confirm" className="mt-3 space-y-1 text-sm">
        {isLoading ? <Skeleton className="h-10" /> : error ? <p className="text-xs text-red-600">{error instanceof Error ? error.message : String(error)}</p> : data && (
          <>
            <p className="num font-medium">消える（ごみ箱へ入る）文書: {data.documents.toLocaleString()} 件<span className="font-normal text-zinc-500">（チャンク {data.chunks.toLocaleString()}）</span></p>
            {parts.length > 0 && <p className="text-xs text-zinc-600 dark:text-zinc-300">うち {parts.join("・")}</p>}
            {keeps && <p className="text-xs text-zinc-500">この置き場はコードが自動で作る決まった置き場なので、置き場そのものは残り、中身だけがごみ箱へ入ります。</p>}
          </>
        )}
      </div>
    </ConfirmDialog>
  );
}
