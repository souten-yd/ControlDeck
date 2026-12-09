import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router-dom";
import { castApi, type CastOverview, type CastPersonView, type CastStatus, type PresetSonicState, type VoicePreset } from "../../../api/projectCast";
import { useAuth, useToasts } from "../../../stores";
import { Skeleton } from "../../../components/ui";
import { PersonDetail } from "./CastPerson";
import { AllLinesBox } from "./CastAll";
import { JOB_LABEL, More, StatusChip, STATUS_LABEL, inputClass, primaryButtonClass, secondaryButtonClass } from "./castParts";

type Filter = "all" | CastStatus;
const FILTERS: Filter[] = ["all", "idle", "draft", "working", "review", "done"];

function gb(bytes: number | null | undefined): string {
  return bytes == null ? "不明" : `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

export default function CastPage() {
  const { project = "", person: personId } = useParams<{ project: string; person?: string }>();
  const navigate = useNavigate();
  const show = useToasts((s) => s.show);
  const queryClient = useQueryClient();
  const can = useAuth((s) => s.can);
  const canRun = can("project_lab.run") && can("workflows.run");
  const [filter, setFilter] = useState<Filter>("all");
  const query = useQuery({
    queryKey: ["project-cast", project],
    queryFn: () => castApi.overview(project),
    enabled: !!project,
    refetchInterval: (q) => {
      const data = q.state.data;
      const active = data && (data.queue.current || data.queue.waiting > 0 || data.people.some((p) => p.status === "working" || p.status === "submitted"));
      return active ? 2500 : 15_000;
    },
  });
  const data: CastOverview | undefined = query.data;
  const people = data?.people ?? [];
  const visible = useMemo(() => people.filter((p) => {
    if (filter === "all") return true;
    if (filter === "working") return p.status === "working" || p.status === "submitted";
    return p.status === filter;
  }), [people, filter]);
  const selected: CastPersonView | undefined = people.find((p) => p.person.id === personId);
  const open = (id: string | null) => navigate(id ? `/project-lab/${encodeURIComponent(project)}/cast/${encodeURIComponent(id)}` : `/project-lab/${encodeURIComponent(project)}/cast`);

  return (
    <div className="mx-auto flex h-full min-h-0 w-full max-w-7xl flex-col gap-3 p-3">
      <header className="flex flex-wrap items-center gap-2">
        <button type="button" className="min-h-11 rounded-xl px-2 text-sm text-zinc-500" onClick={() => navigate(`/project-lab?project=${encodeURIComponent(project)}`)}>← {project}</button>
        <h1 className="text-lg font-semibold">声と立ち絵</h1>
        {(data?.review_count ?? 0) > 0 && (
          <button type="button" onClick={() => setFilter("review")}
            className="rounded-full bg-orange-100 px-3 py-1 text-xs font-semibold text-orange-700 shadow-[0_0_8px_rgba(251,146,60,0.85)] dark:bg-orange-500/20 dark:text-orange-300">
            確認待ち {data?.review_count} 件
          </button>
        )}
      </header>

      <QueueBar data={data} />

      <div className="grid min-h-0 flex-1 gap-3 lg:grid-cols-[minmax(0,26rem)_minmax(0,1fr)]">
        <div className={`${selected ? "hidden lg:block" : ""} min-h-0 space-y-3 overflow-y-auto`}>
          <AllLinesBox project={project} canRun={canRun} show={show} onOpen={open}
            onChanged={() => { void queryClient.invalidateQueries({ queryKey: ["project-cast", project] }); }} />
          <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="絞り込み">
            {FILTERS.map((key) => (
              <button key={key} type="button" role="tab" aria-selected={filter === key} onClick={() => setFilter(key)}
                className={`min-h-11 rounded-xl border px-3 text-xs ${filter === key ? "border-accent-600 bg-accent-50 font-semibold dark:bg-accent-500/10" : "border-zinc-300 dark:border-zinc-700"}`}>
                {key === "all" ? "すべて" : STATUS_LABEL[key]}
                {key !== "all" && data?.counts[key] ? ` ${data.counts[key]}` : ""}
              </button>
            ))}
          </div>
          {query.isLoading && <Skeleton className="h-24 rounded-2xl" />}
          {query.error && <p className="text-sm text-red-600">{query.error instanceof Error ? query.error.message : "読み込めません"}</p>}
          {!query.isLoading && people.length === 0 && (
            <p className="rounded-2xl border border-dashed border-zinc-300 p-4 text-sm text-zinc-500 dark:border-zinc-700">
              人物がいません。下の「人物を取り込む」で cast.json を選ぶか、「新しい人物を作る」から始めます。
            </p>
          )}
          <ul className="space-y-2">
            {visible.map((p) => (
              <PersonCard key={p.person.id} project={project} view={p} selected={p.person.id === personId} onOpen={() => open(p.person.id)} />
            ))}
          </ul>
          {(data?.presets.length ?? 0) > 0 && (
            <PresetsBox project={project} presets={data?.presets ?? []} canRun={canRun} show={show}
              onChanged={() => { void queryClient.invalidateQueries({ queryKey: ["project-cast", project] }); }} />
          )}
          {canRun && (
            <>
              <ImportBox project={project} onDone={() => { void queryClient.invalidateQueries({ queryKey: ["project-cast", project] }); }} show={show} />
              <NewPersonBox project={project} show={show} onCreated={(id) => { void queryClient.invalidateQueries({ queryKey: ["project-cast", project] }); open(id); }} />
              <ModelSetting project={project} show={show} />
            </>
          )}
        </div>
        <div className={`${selected ? "" : "hidden lg:block"} min-h-0 overflow-y-auto`}>
          {selected ? (
            <PersonDetail project={project} view={selected} onBack={() => open(null)} />
          ) : (
            <p className="hidden rounded-2xl border border-dashed border-zinc-300 p-6 text-sm text-zinc-500 lg:block dark:border-zinc-700">左の一覧から人物を選ぶと、その段で押すボタンが出ます。</p>
          )}
        </div>
      </div>
    </div>
  );
}

const SONIC_LABEL: Record<PresetSonicState, string> = {
  present: "SonicForge にあります", missing: "SonicForge にありません", name_conflict: "同じ名前の別の声があります",
};

/** 採用した声の正本（.controldeck/cast/presets）。開いたときだけ SonicForge の声の一覧と突き合わせる。 */
function PresetsBox({ project, presets, canRun, show, onChanged }: {
  project: string; presets: VoicePreset[]; canRun: boolean; show: (m: string, kind?: "error") => void; onChanged: () => void;
}) {
  const [opened, setOpened] = useState(false);
  const status = useQuery({ queryKey: ["project-cast-presets-status", project], queryFn: () => castApi.presetStatus(project), enabled: opened && canRun });
  const again = useMutation({
    mutationFn: (id: string) => castApi.reregister(project, id),
    onSuccess: () => { show("登録し直しを作業列へ入れました"); onChanged(); void status.refetch(); },
    onError: (e) => show(e instanceof Error ? e.message : "登録し直せません", "error"),
  });
  return (
    <details className="rounded-2xl border border-zinc-200 p-3 dark:border-zinc-800" onToggle={(e) => setOpened((e.currentTarget as HTMLDetailsElement).open)} data-testid="presets-box">
      <summary className="min-h-8 cursor-pointer select-none text-sm font-semibold">声のプリセット（{presets.length} 人）</summary>
      <p className="mt-1 text-xs text-zinc-500">採用した声の正本です。SonicForge の声が消えても、保管した見本の音から作り直せます。</p>
      {opened && status.data && !status.data.ok && <p className="mt-1 text-xs text-amber-700">SonicForge を確かめられません: {status.data.reason}</p>}
      <ul className="mt-2 space-y-3">
        {presets.map((p) => {
          const state = status.data?.ok ? status.data.status[p.id] : undefined;
          return (
            <li key={p.id} className="space-y-1 border-t border-zinc-100 pt-2 first:border-t-0 first:pt-0 dark:border-zinc-800" data-testid="preset-row">
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="text-sm font-semibold">{p.name}</span>
                <span className="text-xs text-zinc-500">{p.voice_name} · {p.version === 0 ? "取り込んだ声（版 0）" : `版 ${p.version}`} · {p.at?.slice(0, 16).replace("T", " ")}</span>
              </div>
              {p.sample && <audio controls preload="none" src={castApi.fileUrl(project, p.sample)} className="h-9 w-full min-w-0 max-w-full" />}
              <div className="flex flex-wrap items-center gap-2 text-xs">
                {canRun && (state
                  ? <span className={state === "present" ? "text-emerald-700 dark:text-emerald-300" : "text-amber-700 dark:text-amber-300"} data-testid="preset-state">{SONIC_LABEL[state]}</span>
                  : <span className="text-zinc-400">{status.isFetching ? "確かめています…" : ""}</span>)}
                {canRun && state === "missing" && (
                  <button type="button" className={secondaryButtonClass} disabled={again.isPending} onClick={() => again.mutate(p.id)}>SonicForge に登録し直す</button>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </details>
  );
}

function QueueBar({ data }: { data: CastOverview | undefined }) {
  if (!data) return null;
  const cur = data.queue.current;
  const gpu = data.gpu;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-2xl border border-zinc-200 px-3 py-2 text-xs dark:border-zinc-800" role="status">
      <span className="font-semibold">作業列</span>
      <span>{cur ? `いま: ${JOB_LABEL[cur.kind] ?? cur.kind}（${cur.id}）${cur.step ? ` · ${cur.step}` : ""}` : "いま: なし"}</span>
      <span>待ち {data.queue.waiting} 件</span>
      <span className="text-zinc-500">GPU 空き {gpu ? `${gb(gpu.free_bytes)} / ${gb(gpu.vram_total_bytes)}` : "不明"}（作業は 1 本ずつ）</span>
    </div>
  );
}

function PersonCard({ project, view, selected, onOpen }: { project: string; view: CastPersonView; selected: boolean; onOpen: () => void }) {
  const p = view.person;
  const sample = view.current.voice?.sample ?? view.display_voice;
  const line = view.current.voice?.lines?.find((l) => l.file) ?? view.lines.find((l) => l.audio);
  const lineFile = line ? ("file" in line ? line.file : line.audio) : "";
  return (
    <li className={`rounded-2xl border p-2 ${view.status === "review" ? "border-orange-400 shadow-[0_0_0_2px_rgba(251,146,60,0.35)]" : "border-zinc-200 dark:border-zinc-800"} ${selected ? "bg-zinc-50 dark:bg-zinc-800/40" : ""}`}>
      <button type="button" onClick={onOpen} className="flex min-h-11 w-full items-center gap-3 text-left">
        {view.display_image
          ? <img src={castApi.fileUrl(project, view.display_image)} alt="" loading="lazy" className="h-16 w-16 shrink-0 rounded-xl bg-zinc-100 object-cover dark:bg-zinc-800" />
          : <span className="grid h-16 w-16 shrink-0 place-items-center rounded-xl bg-zinc-100 text-xs text-zinc-400 dark:bg-zinc-800">絵なし</span>}
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-semibold">{p.name}</span>
          <span className="block truncate text-xs text-zinc-500">{[p.group, p.role].filter(Boolean).join(" · ") || p.id}</span>
          <StatusChip status={view.status} hasError={view.has_error} />
          {view.lines_summary && view.lines_summary.total > 0 && (
            <span className="ml-1 text-[11px] text-zinc-500" data-testid="lines-badge">
              台詞 {view.lines_summary.ok}/{view.lines_summary.total - view.lines_summary.skipped} 合格
              {view.lines_summary.review > 0 ? ` · 要確認 ${view.lines_summary.review}` : ""}
            </span>
          )}
          {view.lines_summary?.job && view.lines_summary.progress && (
            <span className="ml-1 text-[11px] text-indigo-600">台詞 {view.lines_summary.progress.done}/{view.lines_summary.progress.total}</span>
          )}
        </span>
      </button>
      {(sample || lineFile) && (
        <details className="mt-1">
          <summary className="min-h-8 cursor-pointer text-xs text-zinc-500">今の声を聴く</summary>
          {sample && <audio controls preload="none" src={castApi.fileUrl(project, sample)} className="mt-1 h-9 w-full" />}
          {lineFile && <audio controls preload="none" src={castApi.fileUrl(project, lineFile)} className="mt-1 h-9 w-full" />}
        </details>
      )}
    </li>
  );
}

function ImportBox({ project, onDone, show }: { project: string; onDone: () => void; show: (m: string, kind?: "error") => void }) {
  const [path, setPath] = useState("");
  const candidates = useQuery({ queryKey: ["project-cast-import", project], queryFn: () => castApi.importCandidates(project) });
  const items = candidates.data?.items ?? [];
  const chosen = path || items[0]?.path || "";
  const mutation = useMutation({
    mutationFn: () => castApi.importCast(project, chosen.trim()),
    onSuccess: (r) => { show(`${r.imported} 人を取り込みました`); onDone(); },
    onError: (e) => show(e instanceof Error ? e.message : "取り込めません", "error"),
  });
  return (
    <More summary="人物を取り込む">
      {items.length > 0 ? (
        <label className="block text-xs text-zinc-500">プロジェクトの中で見つかった人物の一覧
          <select className={inputClass} value={chosen} onChange={(e) => setPath(e.target.value)}>
            {items.map((item) => <option key={item.path} value={item.path}>{item.path}（{item.people} 人）</option>)}
          </select>
        </label>
      ) : (
        <p className="text-xs text-zinc-500">{candidates.isLoading ? "プロジェクトの中を探しています…" : "人物の一覧（cast.json の形）が見つかりません。下の欄にパスを入れてください。"}</p>
      )}
      <More summary="パスを直接入れる（形は docs/project-lab-cast.md）">
        <input className={inputClass} value={path} placeholder="art/cast.json" onChange={(e) => setPath(e.target.value)} />
      </More>
      <p className="text-[11px] text-zinc-500">参照の声・立ち絵に実在の人の声や絵を使わないでください。</p>
      <button type="button" className={secondaryButtonClass} disabled={mutation.isPending || !chosen.trim()} onClick={() => mutation.mutate()}>取り込む</button>
    </More>
  );
}

function NewPersonBox({ project, show, onCreated }: { project: string; show: (m: string, kind?: "error") => void; onCreated: (id: string) => void }) {
  const [f, setF] = useState({ id: "", name: "", gender: "", age: "", role: "", personality: "", look: "", speech_style: "", profile: "" });
  const set = (key: keyof typeof f) => (e: { target: { value: string } }) => setF((cur) => ({ ...cur, [key]: e.target.value }));
  const mutation = useMutation({
    mutationFn: () => castApi.newPerson(project, { ...f, age: f.age ? Number(f.age) : null }),
    onSuccess: (p) => { show("人物を追加しました。年齢・性別・メモを決めて受け付けます"); onCreated(p.id); },
    onError: (e) => show(e instanceof Error ? e.message : "追加できません", "error"),
  });
  return (
    <More summary="新しい人物を作る（設定 → 立ち絵 → 声）">
      <div className="grid grid-cols-2 gap-2">
        <label className="text-xs text-zinc-500">ID（英数字）<input className={inputClass} value={f.id} onChange={set("id")} /></label>
        <label className="text-xs text-zinc-500">名前<input className={inputClass} value={f.name} onChange={set("name")} /></label>
        <label className="text-xs text-zinc-500">性別
          <select className={inputClass} value={f.gender} onChange={set("gender")}><option value="">指定なし</option><option>男</option><option>女</option><option>中性</option></select>
        </label>
        <label className="text-xs text-zinc-500">年齢<input className={inputClass} type="number" min={1} max={120} value={f.age} onChange={set("age")} /></label>
      </div>
      <label className="block text-xs text-zinc-500">役<input className={inputClass} value={f.role} onChange={set("role")} /></label>
      <label className="block text-xs text-zinc-500">性格<input className={inputClass} value={f.personality} onChange={set("personality")} /></label>
      <label className="block text-xs text-zinc-500">見た目<input className={inputClass} value={f.look} onChange={set("look")} /></label>
      <label className="block text-xs text-zinc-500">話し方<input className={inputClass} value={f.speech_style} onChange={set("speech_style")} /></label>
      <button type="button" className={primaryButtonClass} disabled={mutation.isPending || !f.id.trim()} onClick={() => mutation.mutate()}>人物を追加</button>
    </More>
  );
}

function ModelSetting({ project, show }: { project: string; show: (m: string, kind?: "error") => void }) {
  const query = useQuery({ queryKey: ["project-cast", project, "settings"], queryFn: () => castApi.settings(project) });
  const [model, setModel] = useState<string | null>(null);
  const mutation = useMutation({
    mutationFn: () => castApi.saveSettings(project, (model ?? "").trim()),
    onSuccess: () => { show("保存しました"); setModel(null); void query.refetch(); },
    onError: (e) => show(e instanceof Error ? e.message : "保存できません", "error"),
  });
  return (
    <More summary="手元の LLM のモデル（説明文・指示文を作る）">
      <label className="block text-xs text-zinc-500">モデル名（空ならゲートウェイが選んだ手元のモデル。止まっていれば呼んだときに載せます）
        <input className={inputClass} value={model ?? query.data?.llm_model ?? ""} onChange={(e) => setModel(e.target.value)} />
      </label>
      <button type="button" className={secondaryButtonClass} disabled={mutation.isPending || model === null} onClick={() => mutation.mutate()}>保存</button>
    </More>
  );
}
