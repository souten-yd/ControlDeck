import { useEffect, useState } from "react";
import { Toggle } from "../models/formControls";
import { useReplica, useReplicaAvailable, useReplicaSync, useSaveReplica, type ReplicaPatch } from "../../api/news";
import { useAuth, useToasts } from "../../stores";
import { Card, Fold, field, ghost, primary } from "./settingsUi";

function size(bytes: number | null | undefined): string {
  if (bytes == null) return "—";
  if (bytes >= 2 ** 30) return `${(bytes / 2 ** 30).toFixed(1)} GB`;
  return `${Math.max(0, bytes / 2 ** 20).toFixed(1)} MB`;
}
function when(value: string): string {
  return value ? new Date(value).toLocaleString("ja-JP", { hour12: false }) : "まだありません";
}

/** 設定 → ニュース → Noesis とつなぐ の下。PC の写し（既定は切）。普段は入切と写す分野だけ。数・状態の詳細はエキスパート。 */
export function NoesisReplicaCard() {
  const status = useReplica();
  const save = useSaveReplica();
  const syncNow = useReplicaSync();
  const toast = useToasts((s) => s.show);
  const canEdit = useAuth((s) => s.can)("settings.manage");
  const on = status.data?.config.enabled ?? false;
  const avail = useReplicaAvailable(on);
  const [picked, setPicked] = useState<string[]>([]);
  const [limits, setLimits] = useState({ max_gb: 5, evict_days: 30, sync_minutes: 10 });
  useEffect(() => {
    if (status.data) { setPicked(status.data.config.shards); setLimits({ max_gb: status.data.config.max_gb, evict_days: status.data.config.evict_days, sync_minutes: status.data.config.sync_minutes }); }
  }, [status.data]);
  if (!status.data) return null;
  const st = status.data;
  const dis = !canEdit || save.isPending;
  const fail = (e: unknown) => toast(e instanceof Error ? e.message : "できませんでした", "error");
  const apply = (patch: ReplicaPatch, ok = "保存しました") => save.mutate(patch, { onSuccess: () => toast(ok, "success"), onError: fail });
  const turn = (next: boolean) => {
    if (!next && st.has_data && !window.confirm("切ると、この PC に置いた Noesis の写しをすべて消します（Noesis の正本は消えません）。よろしいですか？")) return;
    apply({ enabled: next, confirm_delete: !next }, next ? "写しを入にしました。写す分野を選んでください" : "写しを切にして消しました");
  };
  const rows = avail.data?.shards ?? [];
  const vaultIds = new Set(rows.filter((r) => r.vault).map((r) => r.id));
  const dirty = JSON.stringify([...picked].sort()) !== JSON.stringify([...st.config.shards].sort());
  const toggle = (id: string, checked: boolean) => {
    if (checked && vaultIds.has(id) && !window.confirm(`「${id}」は守る資料です。この PC に暗号化して置き、ローカル LLM だけで使います。写しますか？`)) return;
    setPicked(checked ? [...picked, id] : picked.filter((p) => p !== id));
  };
  const commitPick = () => apply({ shards: picked, confirm_vault: picked.filter((p) => vaultIds.has(p) || p.endsWith("_vault")) });
  const stateOf = (id: string) => st.shards.find((s) => s.id === id);
  return (
    <Card id="noesis-replica" title="PC の写し" hint="データの正本は Noesis（QNAP）です。この PC のメモリ・SSD は LLM に使うため、写しは既定で切です。入にすると、選んだ分野だけを Noesis の変更の記録で追いかけて、この PC にも置きます（Noesis が止まっていても、写した分野は読めます）。">
      <div data-testid="replica-toggle"><Toggle value={on} onChange={turn} disabled={dis} label="この PC に写しを持つ" /></div>
      {!on && <p className="text-xs text-zinc-500" data-testid="replica-off">切（何も写していません。検索・読み出しは Noesis へ問い合わせます）</p>}
      {on && (
        <div className="space-y-2" data-testid="replica-shards">
          <span className="block text-xs text-zinc-500">写す分野</span>
          {avail.isError && <p className="text-xs text-amber-600" role="alert">Noesis の分野の一覧を取れません（{avail.error instanceof Error ? avail.error.message : "届きません"}）。写した分野は読めます。</p>}
          {(rows.length ? rows : st.shards.map((s) => ({ id: s.id, label: s.label, vault: s.vault, docs: s.docs, size_bytes: null as number | null, state: "" }))).map((r) => (
            <label key={r.id} className="flex items-start gap-2 rounded-xl border border-zinc-200 p-2 text-sm dark:border-zinc-700">
              <input type="checkbox" className="mt-1 h-4 w-4 accent-accent-600" checked={picked.includes(r.id)} disabled={dis || (r.vault && avail.data != null && !avail.data.vault_permitted)}
                onChange={(e) => toggle(r.id, e.target.checked)} />
              <span className="min-w-0 flex-1">
                <span className="font-medium">{r.label}</span>{r.vault && <span className="ml-1 rounded bg-amber-100 px-1 text-[11px] text-amber-800 dark:bg-amber-500/20 dark:text-amber-300">守る資料</span>}
                <span className="block text-xs text-zinc-500">{r.docs ?? "—"} 件 · {size(r.size_bytes)}{stateOf(r.id) && ` · 写し ${size(stateOf(r.id)!.bytes)}`}</span>
                {r.vault && avail.data && !avail.data.vault_permitted && <span className="block text-[11px] text-amber-600">Noesis の連携の鍵に vault が無いため選べません（Noesis でつなぎ直すとき許可）</span>}
              </span>
            </label>
          ))}
          {picked.some((p) => vaultIds.has(p)) && <p className="text-[11px] text-zinc-500">守る資料は暗号化して置き、ローカル LLM だけで使います。</p>}
          <div className="flex flex-wrap gap-2">
            <button type="button" className={primary} disabled={dis || !dirty} onClick={commitPick}>分野を保存</button>
            <button type="button" className={ghost} disabled={dis || !st.config.shards.length || syncNow.isPending}
              onClick={() => syncNow.mutate({}, { onSuccess: (r) => toast(r.result.ok ? "追いつきました" : "同期できませんでした", r.result.ok ? "success" : "error"), onError: fail })}>今すぐ同期</button>
          </div>
          {st.evicted.length > 0 && <p className="text-xs text-zinc-500" data-testid="replica-evicted">自動で外した分野: {st.evicted.slice(-3).map((e) => `${e.shard}（${e.reason}）`).join("、")}</p>}
          {st.hub.reachable === false && st.offline_readable.length > 0 && <p className="text-xs text-amber-600" role="status">Noesis に届きません。写した分野（{st.offline_readable.join("・")}）だけ読めます。</p>}
        </div>
      )}
      {on && (
        <Fold id="noesis-replica-detail" title="詳しい設定・状態（エキスパート）">
          <div className="grid gap-2 sm:grid-cols-3">
            <label className="text-xs text-zinc-500">大きさの上限（GB）
              <input type="number" min={0.1} step={0.5} className={field} value={limits.max_gb} disabled={dis} onChange={(e) => setLimits({ ...limits, max_gb: Number(e.target.value) })} /></label>
            <label className="text-xs text-zinc-500">使わない日数で外す（0 で外さない）
              <input type="number" min={0} className={field} value={limits.evict_days} disabled={dis} onChange={(e) => setLimits({ ...limits, evict_days: Number(e.target.value) })} /></label>
            <label className="text-xs text-zinc-500">同期の間隔（分）
              <input type="number" min={1} className={field} value={limits.sync_minutes} disabled={dis} onChange={(e) => setLimits({ ...limits, sync_minutes: Number(e.target.value) })} /></label>
          </div>
          <button type="button" className={ghost} disabled={dis} onClick={() => apply(limits)}>上限を保存</button>
          <p className="text-xs text-zinc-500" data-testid="replica-total">合計 {size(st.total_bytes)} / 上限 {size(st.max_bytes)}</p>
          <ul className="space-y-1 text-xs" data-testid="replica-status">
            {st.shards.map((s) => (
              <li key={s.id} className="rounded-lg border border-zinc-200 p-2 dark:border-zinc-700">
                <b>{s.label}</b> {s.vault && "（暗号化）"} {s.docs} 件 · {size(s.bytes)} · 遅れ {s.lag} 件
                <span className="block text-zinc-500">最後の同期 {when(s.last_ok_at)}{s.error && <span className="text-red-600"> · {s.error}</span>}</span>
                <button type="button" className={`${ghost} mt-1`} disabled={dis} onClick={() => syncNow.mutate({ reset: true, shard: s.id }, { onError: fail })}>取り直す</button>
              </li>
            ))}
          </ul>
        </Fold>
      )}
    </Card>
  );
}
