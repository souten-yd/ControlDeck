import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import { useExpert } from "../../components/ExpertSwitch";
import { useToasts } from "../../stores";

/** スキルが使う部品（Papercraft の three.js）の行（設計書 docs/design-skill-system.md 7.3・段 5）。
 *  「更新を確かめる」を押すと新しい版を隔離へ取って差分と検査を見せ、許可したときだけ入れ替える（自動では更新しない）。 */
export interface AssetInfo {
  name: string; label: string; version: string; installed: boolean; integrity: string; tested_version: string;
  outside_tested: boolean; previous: { version: string } | null; candidate: { version: string; verdict: string } | null;
  files: { name: string; size: number; sha256: string }[];
}
interface Finding { severity: string; rule: string; message: string }
interface FileDiff { name: string; size_before: number | null; size_after: number | null; sha256_before: string | null; sha256_after: string | null;
  added_lines: number; removed_lines: number; changed: boolean }
interface UpdateResult { state: "current" | "update"; message?: string; version: string; from_version?: string; verdict?: string;
  findings?: Finding[]; files?: FileDiff[]; outside_tested?: boolean; tested_version?: string; tarball_sha256?: string; integrity?: string }
interface Capture { state: string; message: string; missing: string[] }

const btn = "min-h-9 rounded-lg px-3 py-1.5 text-xs font-medium transition disabled:cursor-not-allowed disabled:opacity-40";
const kb = (n: number | null) => (n == null ? "—" : n >= 1048576 ? `${(n / 1048576).toFixed(2)} MB` : `${Math.round(n / 1024)} KB`);

export function SkillAssets({ skillId, asset }: { skillId: string; asset: AssetInfo }) {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const expert = useExpert();
  const base = `/skills/${skillId}/assets/${asset.name}`;
  const [result, setResult] = useState<UpdateResult | null>(null);
  const [ack, setAck] = useState(false);
  const refresh = () => qc.invalidateQueries({ queryKey: ["skills"] });

  const update = useMutation({
    mutationFn: () => api<UpdateResult>(`${base}/update`, { method: "POST" }),
    onSuccess: (r) => { setResult(r); setAck(false); void refresh(); if (r.state === "current") show(r.message ?? "最新です"); },
    onError: (e: Error) => show(e.message, "error"),
  });
  const approve = useMutation({
    mutationFn: (version: string) => api<AssetInfo>(`${base}/approve`, { method: "POST", json: { version, acknowledge: ack } }),
    onSuccess: (r) => { setResult(null); void refresh(); show(`${r.label} ${r.version} に入れ替えました`); },
    onError: (e: Error) => show(e.message, "error"),
  });
  const discard = useMutation({
    mutationFn: () => api<AssetInfo>(`${base}/discard`, { method: "POST" }),
    onSuccess: () => { setResult(null); void refresh(); },
    onError: (e: Error) => show(e.message, "error"),
  });
  const rollback = useMutation({
    mutationFn: () => api<AssetInfo>(`${base}/rollback`, { method: "POST" }),
    onSuccess: (r) => { void refresh(); show(`${r.label} を ${r.version} へ戻しました`); },
    onError: (e: Error) => show(e.message, "error"),
  });
  const busy = update.isPending || approve.isPending || discard.isPending || rollback.isPending;
  const pending = result?.state === "update" ? result : null;
  const needAck = pending?.verdict === "要確認";
  const blocked = pending?.verdict === "不合格";

  return (
    <div data-skill-asset={asset.name} className="mt-2 rounded-lg bg-zinc-50 p-2.5 text-xs dark:bg-zinc-800/50">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-[10rem] flex-1">
          <span className="font-medium">部品: {asset.label}</span>{" "}
          <span data-asset-version className="text-zinc-500">{asset.installed ? asset.version : "未配置"}</span>
          {asset.installed && asset.version === asset.tested_version && <span className="ml-1 text-emerald-700 dark:text-emerald-400">（確かめ済みの版）</span>}
          {asset.outside_tested && <span className="ml-1 text-amber-700 dark:text-amber-400">（確かめ済みの {asset.tested_version} とは別の版）</span>}
          {asset.integrity === "mismatch" && <p className="mt-1 text-red-600">置いたあとに中身が変わっています。渡しません。</p>}
          <p className="mt-0.5 text-[10px] text-zinc-400">版を固定して置き、箱へは読み取り専用で渡します。自動では更新しません。</p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          <button data-asset-update onClick={() => update.mutate()} disabled={busy}
            className={`${btn} bg-zinc-100 text-zinc-700 hover:bg-zinc-200 dark:bg-zinc-800 dark:text-zinc-200`}>
            {update.isPending ? "取り込んでいます…" : "更新を確かめる"}
          </button>
          {asset.previous && (
            <button data-asset-rollback onClick={() => rollback.mutate()} disabled={busy}
              className={`${btn} bg-zinc-100 text-zinc-700 hover:bg-zinc-200 dark:bg-zinc-800 dark:text-zinc-200`}>
              前の版へ戻す（{asset.previous.version}）
            </button>
          )}
        </div>
      </div>

      {pending && (
        <div data-asset-diff className="mt-2 space-y-2 border-t border-zinc-200 pt-2 dark:border-zinc-700">
          <p>
            <span className="font-medium">{pending.from_version || "未配置"} → {pending.version}</span>{" "}
            <span data-asset-verdict className={blocked ? "text-red-600" : needAck ? "text-amber-700 dark:text-amber-400" : "text-emerald-700 dark:text-emerald-400"}>
              検査: {pending.verdict}
            </span>
          </p>
          {pending.outside_tested && (
            <p className="text-amber-700 dark:text-amber-400">
              Papercraft は three.js {pending.tested_version} で確かめています。新しい版は見た目や動作が変わることがあります（入れても前の版へ戻せます）。
            </p>
          )}
          <div className="overflow-x-auto">
            <table className="w-full min-w-[22rem] text-left text-[11px]">
              <thead className="text-zinc-400"><tr><th className="pr-2">ファイル</th><th className="pr-2">大きさ</th><th className="pr-2">行</th>{expert && <th>sha256（前 → 後）</th>}</tr></thead>
              <tbody>
                {pending.files?.map((f) => (
                  <tr key={f.name} className={f.changed ? "" : "text-zinc-400"}>
                    <td className="pr-2 font-mono">{f.name}</td>
                    <td className="pr-2">{kb(f.size_before)} → {kb(f.size_after)}</td>
                    <td className="pr-2">{f.changed ? `+${f.added_lines} −${f.removed_lines}` : "変更なし"}</td>
                    {expert && <td className="break-all font-mono text-[10px]">{(f.sha256_before ?? "—").slice(0, 12)} → {(f.sha256_after ?? "").slice(0, 12)}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {pending.findings && pending.findings.length > 0 && (
            <ul data-asset-findings className="list-disc space-y-0.5 pl-4">
              {pending.findings.filter((f) => expert || f.severity !== "low").map((f, i) => (
                <li key={i} className={f.severity === "critical" ? "text-red-600" : f.severity === "low" ? "text-zinc-500" : "text-amber-700 dark:text-amber-400"}>{f.message}</li>
              ))}
            </ul>
          )}
          {expert && <p className="break-all font-mono text-[10px] text-zinc-400">tarball sha256 {pending.tarball_sha256} · {pending.integrity}</p>}
          {needAck && (
            <label className="flex items-start gap-2">
              <input data-asset-ack type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} className="mt-0.5" />
              <span>所見を読んで確かめました</span>
            </label>
          )}
          <div className="flex flex-wrap gap-1.5">
            <button data-asset-approve onClick={() => approve.mutate(pending.version)} disabled={busy || blocked || (needAck && !ack)}
              className={`${btn} bg-accent-600 text-white hover:bg-accent-700`}>
              許可して入れ替える
            </button>
            <button data-asset-discard onClick={() => discard.mutate()} disabled={busy}
              className={`${btn} bg-zinc-100 text-zinc-700 hover:bg-zinc-200 dark:bg-zinc-800 dark:text-zinc-200`}>
              見送る
            </button>
          </div>
        </div>
      )}
      {result?.state === "current" && <p className="mt-2 text-zinc-500">{result.message}</p>}
    </div>
  );
}

/** 台本（capture.py）が箱の中で動くか。動かないときは「この担い手では使えない」と出す（調べるだけ）。 */
export function CaptureNote({ skillId }: { skillId: string }) {
  const [info, setInfo] = useState<Capture | null>(null);
  const check = useMutation({
    mutationFn: () => api<Capture>(`/skills/${skillId}/capture?refresh=true`),
    onSuccess: setInfo,
  });
  return (
    <div data-skill-capture className="mt-2 text-xs">
      <button data-capture-check onClick={() => check.mutate()} disabled={check.isPending}
        className={`${btn} bg-zinc-100 text-zinc-700 hover:bg-zinc-200 dark:bg-zinc-800 dark:text-zinc-200`}>
        {check.isPending ? "箱で調べています…" : "台本（capture.py）が箱で動くか調べる"}
      </button>
      {info && (
        <p data-capture-state={info.state} role="status"
          className={`mt-1 ${info.state === "ready" ? "text-emerald-700 dark:text-emerald-400" : "text-amber-700 dark:text-amber-400"}`}>
          {info.message}
        </p>
      )}
    </div>
  );
}
