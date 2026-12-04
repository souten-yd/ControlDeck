/** 本を入れる（資料 › 本 の ＋）。DRM の無い PDF・EPUB を、アクセスしている端末（PC・iPhone）のファイルから選んで送ると、
 *  本の資料集（books。無ければ作られる）へ章ごとに読み取って入れる（2026-12-04 利用者「本の投入口などはアクセスしている端末からデータを投入したい」）。
 *  読み取りは規格・論文と同じ統一の読み取り器具（backend/app/knowledge/reader/）。本は常に機密・手元の LLM だけ（クラウドへは渡さない）。
 *  サーバー上のパスで入れる欄はエキスパートの表示だけ。取り込みは Job（サーバー側で続く）。終わったら一覧と件数を読み直す。 */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { knowledgeApi } from "../../../api/knowledge";
import { BottomSheet, primaryButtonClass } from "../../../components/ui";
import { FilePicker } from "../../../components/FilePicker";
import { useExpert } from "../../../components/ExpertSwitch";
import { IconFolder } from "../../../components/icons";
import { useToasts } from "../../../stores";
import { JobProgress } from "../JobProgress";
import { UploadQueue } from "../UploadQueue";
import { ExclusiveOption } from "../ExclusiveOption";

const input = "w-full rounded-xl border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900";

export function AddBookSheet({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const expert = useExpert();
  const [path, setPath] = useState("");
  const [title, setTitle] = useState("");
  const [picking, setPicking] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const [exclusive, setExclusive] = useState(false);       // エキスパート: GPU を専有して速く（既定は使わない）
  const refresh = () => { for (const key of ["knowledge-library", "knowledge-search-overview", "knowledge"]) qc.invalidateQueries({ queryKey: [key] }); };
  const add = useMutation({
    mutationFn: () => knowledgeApi.addBook({ path: path.trim() }, title.trim(), undefined, exclusive),
    onSuccess: ({ job_id }) => setJobId(job_id),
    onError: (e) => show(e instanceof Error ? e.message : String(e), "error"),
  });
  const valid = /\.(pdf|epub)$/i.test(path.trim());
  return (
    <BottomSheet title="本を入れる" onClose={onClose}>
      <div className="space-y-3">
        <p className="text-xs leading-relaxed text-zinc-500">DRM の無い PDF・EPUB を、目次の章ごとに読み取って保存します。機密として扱い、手元の LLM だけで使います（クラウドへは渡しません）。</p>
        <ExclusiveOption value={exclusive} onChange={setExclusive} />
        <UploadQueue
          accept=".pdf,.epub"
          hint="PDF・EPUB（DRM なし。複数まとめて選べます）"
          start={(up) => knowledgeApi.addBook({ upload_id: up.upload_id }, "", undefined, exclusive)}
          onFinished={({ ok, failed }) => {
            if (ok > 0) { refresh(); show(failed ? `${ok} 冊を取り込みました（${failed} 件は失敗）` : `${ok} 冊を取り込みました`); }
          }}
        />
        {expert && (
          <form className="space-y-2 rounded-xl border border-zinc-200 p-3 dark:border-zinc-700" onSubmit={(e) => { e.preventDefault(); if (valid) add.mutate(); }}>
            <p className="text-xs text-zinc-500">エキスパート: サーバー上のファイルをパスで入れる</p>
            <div className="flex gap-1.5">
              <input aria-label="サーバーのパス" value={path} onChange={(e) => setPath(e.target.value)} placeholder="/path/to/book.pdf または .epub" className={`${input} min-w-0 flex-1 font-mono text-xs`} />
              <button type="button" aria-label="サーバーのファイルを選ぶ" onClick={() => setPicking(true)} className="shrink-0 rounded-xl border border-zinc-300 px-3 dark:border-zinc-700"><IconFolder /></button>
            </div>
            <input aria-label="題名（任意）" className={input} placeholder="題名（任意。空なら本から読み取ります）" value={title} onChange={(e) => setTitle(e.target.value)} />
            <button type="submit" disabled={!valid || add.isPending || jobId !== null} className={`${primaryButtonClass} w-full`}>
              {jobId !== null ? "取り込み中…（サーバー側で続きます）" : "パスの本を入れる"}
            </button>
            {path.trim() && !valid && <p className="text-xs text-amber-700 dark:text-amber-300">PDF か EPUB を選んでください。</p>}
            {jobId && (
              <JobProgress jobId={jobId} onFinished={(job) => {
                setJobId(null);
                if (job.status === "succeeded") { show("本を取り込みました"); refresh(); onClose(); }
                else show(job.error || "取り込みに失敗しました", "error");
              }} />
            )}
          </form>
        )}
      </div>
      {picking && <FilePicker mode="file" title="本のファイルを選択（サーバー）" onSelect={(p) => { setPath(p); setPicking(false); }} onClose={() => setPicking(false)} />}
    </BottomSheet>
  );
}
