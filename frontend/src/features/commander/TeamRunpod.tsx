/** チームの設定: 資料の区分と、RunPod の API サーバー（OpenAI 互換）を担い手に加える。
 *  守る資料のチーム・区分が決まっていないチームでは選べない（backend の許可リストが最終の判定。画面は理由を見せるだけ）。 */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchRunpodCatalog, runpodCatalogKey } from "../../api/runpod";
import { setTeamMembers, updateTeam, type Team, type TeamMember, type TeamRunpodConfig } from "../../api/commander";
import { GpuSelect } from "../models/RunpodCatalogPanel";
import { BottomSheet, primaryButtonClass, secondaryButtonClass } from "../../components/ui";
import { useToasts } from "../../stores";

export const DATA_CLASSES: [string, string][] = [["", "決めていない（RunPod は使えません）"], ["public", "公開の資料だけ"], ["open", "オープンな資料だけ"], ["dev", "開発用（公開できるコード）だけ"]];
export const runpodAllowed = (team: Team) => !team.local_only && ["public", "open", "dev"].includes(team.data_class ?? "");
const field = "min-h-11 w-full rounded-xl border border-zinc-300 bg-white px-3 text-sm dark:border-zinc-700 dark:bg-zinc-900";

const keepMembers = (members: TeamMember[]) => members.map((m) => (m.kind === "headless"
  ? { kind: "headless" as const, id: m.id, cli: m.cli, account: m.account, role: m.role, label: m.label ?? "", ...(m.runpod ? { model: m.model, runpod: true } : {}) }
  : { session_id: m.session_id, role: m.role }));

export function TeamRunpodSheet({ team, onClose, onSaved }: { team: Team; onClose: () => void; onSaved: () => void }) {
  const show = useToasts((s) => s.show);
  const { data } = useQuery({ queryKey: runpodCatalogKey, queryFn: fetchRunpodCatalog, staleTime: 60_000 });
  const rows = (data?.rows ?? []).filter((r) => r.serve && r.model && r.kind === "chat");
  const current = team.members.find((m) => m.runpod);
  const cfg0: TeamRunpodConfig = { shape: "pod", gpu_id: "", idle_min: 15, hours: 2, limit_usd: null, ...(team.runpod ?? {}) };
  const [model, setModel] = useState(current?.model ?? "");
  const [shape, setShape] = useState<"pod" | "serverless">(cfg0.shape);
  const [gpu, setGpu] = useState(cfg0.gpu_id);
  const [idle, setIdle] = useState(String(cfg0.idle_min));
  const [hours, setHours] = useState(String(cfg0.hours));
  const [limit, setLimit] = useState(cfg0.limit_usd == null ? "" : String(cfg0.limit_usd));
  const [busy, setBusy] = useState(false);
  const row = rows.find((r) => r.model === model);
  const plan = row?.plans[shape];
  const options = plan?.options ?? [];
  const allowed = runpodAllowed(team);
  const save = async (remove: boolean) => {
    setBusy(true);
    try {
      const rest = team.members.filter((m) => !m.runpod);
      if (!remove) {
        await updateTeam(team.id, { runpod: { shape, gpu_id: gpu, idle_min: Number(idle), hours: Number(hours), limit_usd: limit === "" ? null : Number(limit) } });
      }
      const next = remove ? keepMembers(rest) : [...keepMembers(rest), { kind: "headless" as const, id: current?.id, cli: "opencode", account: "default", role: "developer" as const, label: "RunPod", model, runpod: true }];
      await setTeamMembers(team.id, next as TeamMember[]);
      onSaved(); show(remove ? "RunPod の担い手を外しました" : "RunPod の API サーバーを担い手にしました（使うときだけ起こします）"); onClose();
    } catch (e) { show(e instanceof Error ? e.message : "保存できませんでした", "error"); setBusy(false); }
  };
  return (
    <BottomSheet title="RunPod の API サーバー" onClose={onClose}>
      <p className="text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">担い手が動くときだけ GPU を起こし、使われなくなったら止めます。送るのは、このチームの区分の資料だけです。</p>
      {!allowed && <p data-runpod-blocked className="mt-2 rounded-xl bg-amber-50 p-2 text-xs text-amber-800 dark:bg-amber-900/20 dark:text-amber-200">
        {team.local_only ? "閉じたチームでは使えません。" : "このチームは資料の区分が決まっていません。守る資料を扱うチームでは使えません。公開の資料だけのチームなら、設定の「資料の区分」を決めてください。"}</p>}
      <label className="mb-1 mt-3 block text-xs font-medium" htmlFor="rp-model">モデル（目録の中から）</label>
      <select id="rp-model" className={field} value={model} disabled={!allowed} onChange={(e) => { setModel(e.target.value); setGpu(""); }}>
        <option value="">選んでください</option>
        {rows.map((r) => <option key={r.id} value={r.model}>{r.title}（必要 VRAM 約 {r.vram_need_gb} GB）</option>)}
      </select>
      <label className="mb-1 mt-3 block text-xs font-medium" htmlFor="rp-shape">形</label>
      <select id="rp-shape" className={field} value={shape} disabled={!allowed} onChange={(e) => setShape(e.target.value as "pod" | "serverless")}>
        <option value="pod">Pod（続けて使う・長い作業）</option><option value="serverless">Serverless（間欠・短い）</option>
      </select>
      <GpuSelect id="rp-gpu" options={options} value={options.some((o) => o.gpu_id === gpu) ? gpu : ""} onChange={setGpu} />
      <p className="mt-1 text-xs text-zinc-500">GPU を選ばなければ、必要な VRAM を満たす中でいちばん安い GPU を自動で選びます。</p>
      <label className="mb-1 mt-3 block text-xs font-medium" htmlFor="rp-idle">使われなくなってから止めるまで（分）</label>
      <input id="rp-idle" inputMode="numeric" className={field} value={idle} disabled={!allowed} onChange={(e) => setIdle(e.target.value)} />
      <label className="mb-1 mt-3 block text-xs font-medium" htmlFor="rp-hours">使う時間の見込み（時間）</label>
      <input id="rp-hours" inputMode="decimal" className={field} value={hours} disabled={!allowed} onChange={(e) => setHours(e.target.value)} />
      <label className="mb-1 mt-3 block text-xs font-medium" htmlFor="rp-limit">このチームの 1 回あたりの上限（ドル。空なら 1 日の上限だけ）</label>
      <input id="rp-limit" inputMode="decimal" className={field} value={limit} disabled={!allowed} onChange={(e) => setLimit(e.target.value)} />
      <button type="button" data-runpod-team-save disabled={busy || !allowed || !model} onClick={() => void save(false)} className={`mt-4 w-full ${primaryButtonClass}`}>担い手にする</button>
      {current && <button type="button" disabled={busy} onClick={() => void save(true)} className={`mt-2 w-full ${secondaryButtonClass}`}>担い手から外す</button>}
    </BottomSheet>
  );
}
