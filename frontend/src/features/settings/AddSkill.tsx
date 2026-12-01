import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import { ExpertHint, useExpert } from "../../components/ExpertSwitch";
import { Skeleton } from "../../components/ui";
import { useToasts } from "../../stores";

/** スキルの出どころを足す（設計書 docs/design-skill-system.md 7.1・段 3）。GitHub の URL・ライブラリ・手元のフォルダ。
 *  ここでは一覧へ足すだけ（導入はしない）。足したら、検査結果の画面（取り込み → 3 つの検査 → 許可）へ進む。
 *  branch・tag は足すときに commit へ直して固定する。細かいこと（ライブラリの足し引き・読み直し）はエキスパート。 */

interface Found { path: string; name: string; addable: boolean }
interface GithubPreview { repository: string; commit: string; ref_name: string; skills: Found[]; note: string }
interface Listing extends GithubPreview { fetched_at?: number; cached?: boolean; error?: string }
interface FolderPreview { path: string; name: string; id: string; fingerprint: string }
type Tab = "url" | "library" | "folder";

const btn = "min-h-9 rounded-lg px-3 py-1.5 text-xs font-medium transition disabled:cursor-not-allowed disabled:opacity-40";
const primary = `${btn} bg-accent-600 text-white hover:bg-accent-700`;
const quiet = `${btn} bg-zinc-100 text-zinc-700 hover:bg-zinc-200 dark:bg-zinc-800 dark:text-zinc-200 dark:hover:bg-zinc-700`;
const input = "min-h-9 w-full min-w-0 rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-xs dark:border-zinc-700 dark:bg-zinc-900";

export function AddSkill({ onAdded, onClose }: { onAdded: (id: string) => void; onClose: () => void }) {
  const [tab, setTab] = useState<Tab>("url");
  const tabs: [Tab, string][] = [["url", "GitHub の URL"], ["library", "ライブラリ"], ["folder", "手元のフォルダ"]];
  return (
    <div data-skill-add className="mb-3 min-w-0 rounded-xl border border-zinc-200 p-3 dark:border-zinc-800">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div role="tablist" aria-label="スキルの出どころ" className="flex flex-wrap gap-1">
          {tabs.map(([id, label]) => (
            <button key={id} role="tab" aria-selected={tab === id} data-add-tab={id} onClick={() => setTab(id)}
              className={`${btn} ${tab === id ? "bg-accent-600 text-white" : "bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-200"}`}>
              {label}
            </button>
          ))}
        </div>
        <button className={quiet} onClick={onClose}>閉じる</button>
      </div>
      <p className="mt-2 text-[11px] text-zinc-500">
        足したものは、隔離の置き場へ取り込み → 静的・ローカル LLM・箱の 3 つの検査 → 結果を読んで許可、の順でだけ導入できます。
      </p>
      {tab === "url" && <UrlTab onAdded={onAdded} />}
      {tab === "library" && <LibraryTab onAdded={onAdded} />}
      {tab === "folder" && <FolderTab onAdded={onAdded} />}
    </div>
  );
}

function useAdd(onAdded: (id: string) => void) {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  return useMutation({
    mutationFn: (body: Record<string, string>) => api<{ id: string; name: string }>("/skills/custom", { method: "POST", json: body }),
    onSuccess: (result) => {
      void qc.invalidateQueries({ queryKey: ["skills"] });
      show(`${result.name} を一覧に足しました。検査を始めます`);
      onAdded(result.id);
    },
    onError: (e: Error) => show(e.message, "error"),
  });
}

function FoundList({ repository, commit, skills, filter, onPick, busy }: {
  repository: string; commit: string; skills: Found[]; filter: string; onPick: (path: string) => void; busy: boolean;
}) {
  const shown = skills.filter((s) => !filter || s.path.toLowerCase().includes(filter.toLowerCase()));
  return (
    <div data-add-found>
      <p className="mb-1 break-all text-[11px] text-zinc-500">
        {repository.replace("https://github.com/", "")} · commit {commit.slice(0, 12)} に固定 · {skills.length} 件{filter ? `（${shown.length} 件を表示）` : ""}
      </p>
      <ul className="max-h-64 space-y-1 overflow-y-auto">
        {shown.map((s) => (
          <li key={s.path || "(root)"} className="flex flex-wrap items-center gap-2 rounded-lg border border-zinc-200 px-2 py-1 dark:border-zinc-800">
            <div className="min-w-0 flex-1">
              <p className="text-xs font-medium">{s.name || "（リポジトリの直下）"}</p>
              <p className="break-all text-[10px] text-zinc-400">{s.path || "直下の SKILL.md はフォルダに入れた形でないと取り込めません"}</p>
            </div>
            <button data-add-pick className={primary} disabled={busy || !s.addable} onClick={() => onPick(s.path)}>取り込む</button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function UrlTab({ onAdded }: { onAdded: (id: string) => void }) {
  const show = useToasts((s) => s.show);
  const [url, setUrl] = useState("");
  const add = useAdd(onAdded);
  const preview = useMutation({
    mutationFn: () => api<GithubPreview>("/skills/sources/github", { method: "POST", json: { url } }),
    onError: (e: Error) => show(e.message, "error"),
  });
  const found = preview.data;
  return (
    <div className="mt-2 space-y-2">
      <label className="block text-xs text-zinc-500">
        リポジトリかその中のフォルダの URL
        <input aria-label="GitHub の URL" className={`${input} mt-1`} value={url} placeholder="https://github.com/owner/repo/tree/main/skills/name"
          onChange={(e) => setUrl(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && url.trim()) preview.mutate(); }} />
      </label>
      <button className={primary} disabled={!url.trim() || preview.isPending} onClick={() => preview.mutate()}>
        {preview.isPending ? "調べています…" : "中のスキルを探す"}
      </button>
      {found && found.skills.length === 0 && <p className="text-xs text-amber-700 dark:text-amber-400">{found.note}</p>}
      {found && found.skills.length > 0 && (
        <FoundList repository={found.repository} commit={found.commit} skills={found.skills} filter="" busy={add.isPending}
          onPick={(path) => add.mutate({ source: "github", repository: found.repository, ref: found.commit, path })} />
      )}
    </div>
  );
}

function LibraryTab({ onAdded }: { onAdded: (id: string) => void }) {
  const qc = useQueryClient();
  const expert = useExpert();
  const show = useToasts((s) => s.show);
  const [picked, setPicked] = useState("");
  const [filter, setFilter] = useState("");
  const [extra, setExtra] = useState("");
  const add = useAdd(onAdded);
  const libs = useQuery({ queryKey: ["skill-libraries"], queryFn: () => api<{ items: string[] }>("/skills/libraries") });
  const items = libs.data?.items ?? [];
  const current = picked && items.includes(picked) ? picked : items[0] ?? "";
  const listing = useQuery({
    queryKey: ["skill-library", current], enabled: !!current, retry: false,
    queryFn: () => api<Listing>(`/skills/libraries/${current}`),
  });
  const refresh = () => api<Listing>(`/skills/libraries/${current}?refresh=true`).then((d) => { qc.setQueryData(["skill-library", current], d); });
  const manage = useMutation({
    mutationFn: (v: { add?: string; remove?: string }) => v.add
      ? api("/skills/libraries", { method: "POST", json: { repository: v.add } })
      : api(`/skills/libraries?repository=${encodeURIComponent(v.remove ?? "")}`, { method: "DELETE" }),
    onSuccess: () => { setExtra(""); void qc.invalidateQueries({ queryKey: ["skill-libraries"] }); },
    onError: (e: Error) => show(e.message, "error"),
  });
  const data = listing.data;
  return (
    <div className="mt-2 space-y-2">
      {libs.isLoading && <Skeleton className="h-8 w-full" />}
      <div role="radiogroup" aria-label="ライブラリ" className="flex flex-wrap gap-1">
        {items.map((slug) => (
          <button key={slug} role="radio" aria-checked={slug === current} data-library={slug} onClick={() => setPicked(slug)}
            className={`${btn} ${slug === current ? "bg-accent-600 text-white" : "bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-200"}`}>
            {slug}
          </button>
        ))}
      </div>
      <input aria-label="名前で絞る" className={input} placeholder="名前で絞る" value={filter} onChange={(e) => setFilter(e.target.value)} />
      {listing.isLoading && <Skeleton className="h-24 w-full" />}
      {listing.isError && <p role="alert" className="text-xs text-red-600">{(listing.error as Error).message}</p>}
      {data?.error && <p className="text-xs text-amber-700 dark:text-amber-400">読み直せませんでした（前の一覧を出しています）: {data.error}</p>}
      {data && <FoundList repository={data.repository} commit={data.commit} skills={data.skills} filter={filter} busy={add.isPending}
        onPick={(path) => add.mutate({ source: "github", repository: data.repository, ref: data.commit, path })} />}
      {expert ? (
        <div data-library-expert className="space-y-2 rounded-lg border border-dashed border-zinc-300 p-2 dark:border-zinc-700">
          <p className="text-[11px] text-zinc-500">
            一覧は GitHub の API で木だけを読み、1 日覚えます{data?.fetched_at ? `（読んだ時刻 ${new Date(data.fetched_at * 1000).toLocaleString()}${data.cached ? "・覚えていたもの" : ""}）` : ""}。
            skills.sh・ClawHub は検査が無く悪意の報告が多いため、既定には入れていません。
          </p>
          <div className="flex flex-wrap gap-2">
            <button className={quiet} disabled={!current} onClick={() => void refresh()}>読み直す</button>
            {current && <button className={quiet} disabled={manage.isPending} onClick={() => manage.mutate({ remove: current })}>このライブラリを外す</button>}
          </div>
          <div className="flex gap-2">
            <input aria-label="足すライブラリ" className={input} placeholder="owner/repo" value={extra} onChange={(e) => setExtra(e.target.value)} />
            <button className={quiet} disabled={!extra.trim() || manage.isPending} onClick={() => manage.mutate({ add: extra })}>足す</button>
          </div>
        </div>
      ) : <ExpertHint items={["ライブラリの足し引き", "一覧の読み直し"]} />}
    </div>
  );
}

function FolderTab({ onAdded }: { onAdded: (id: string) => void }) {
  const show = useToasts((s) => s.show);
  const [path, setPath] = useState("");
  const add = useAdd(onAdded);
  const preview = useMutation({
    mutationFn: () => api<FolderPreview>("/skills/sources/folder", { method: "POST", json: { path } }),
    onError: (e: Error) => show(e.message, "error"),
  });
  const found = preview.data;
  return (
    <div className="mt-2 space-y-2">
      <label className="block text-xs text-zinc-500">
        SKILL.md が直下にあるフォルダ（Files の許可ルートの中）
        <input aria-label="フォルダのパス" className={`${input} mt-1`} value={path} placeholder="/home/you/my-skill"
          onChange={(e) => { setPath(e.target.value); preview.reset(); }} />
      </label>
      <p className="text-[11px] text-zinc-500">守る資料として扱います。中身は外へ送らず（精密検査の対象外）、検査のローカル LLM も手元のモデルだけを使います。</p>
      <button className={primary} disabled={!path.trim() || preview.isPending} onClick={() => preview.mutate()}>フォルダを確かめる</button>
      {found && (
        <div data-add-folder className="flex flex-wrap items-center gap-2 rounded-lg border border-zinc-200 px-2 py-1 dark:border-zinc-800">
          <div className="min-w-0 flex-1">
            <p className="text-xs font-medium">{found.name}</p>
            <p className="break-all text-[10px] text-zinc-400">{found.path} · id {found.id} · {found.fingerprint}</p>
          </div>
          <button data-add-pick className={primary} disabled={add.isPending} onClick={() => add.mutate({ source: "folder", folder: found.path })}>取り込む</button>
        </div>
      )}
    </div>
  );
}
