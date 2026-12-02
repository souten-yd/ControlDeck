import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import { useToasts } from "../../stores";

/** 許可の範囲（どの担い手に渡すか・台本も渡すか）。導入したあとでも変えられる（次の実行から効く）。 */
export const GRANT_SCOPES: [string, string][] = [["opencode", "OpenCode"], ["cli_box", "箱の CLI（Claude・Codex）"],
  ["assistant", "AI アシスタント"], ["mcp", "MCP（箱の外の CLI）"], ["workflow", "Workflow"], ["external", "外部クライアント"]];

export interface Grants { scope?: string[]; scripts?: boolean; opencode_scripts?: boolean; egress?: string[] }

export function grantsSummary(grants?: Grants): string {
  if (!grants || !grants.scope) return "OpenCode・箱の CLI・AI アシスタント／台本あり";
  const names = grants.scope.map((id) => GRANT_SCOPES.find(([k]) => k === id)?.[1] ?? id);
  const out = grants.egress?.length ? `／外へ出てよい宛先 ${grants.egress.join("・")}` : "";
  const scriptLabel = !grants.scripts ? "指示文と資料だけ" : grants.scope.includes("opencode") && !grants.opencode_scripts ? "台本あり（OpenCode は台本なし）" : "台本あり";
  return `${names.length ? names.join("・") : "どこにも渡さない"}／${scriptLabel}${out}`;
}

export function SkillGrants({ id, grants, failed, candidates = [] }: { id: string; grants?: Grants; failed: boolean; candidates?: string[] }) {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const [scope, setScope] = useState<string[]>(grants?.scope ?? ["opencode", "cli_box", "assistant"]);
  const [scripts, setScripts] = useState<boolean>(grants?.scripts ?? true);
  const [opencodeScripts, setOpencodeScripts] = useState<boolean>(grants?.opencode_scripts ?? false);
  const [egress, setEgress] = useState<string[]>(grants?.egress ?? []);
  const [egressTouched, setEgressTouched] = useState(false);
  const [manual, setManual] = useState("");
  const toggleHost = (host: string) => { setEgressTouched(true); setEgress((cur) => (cur.includes(host) ? cur.filter((h) => h !== host) : [...cur, host])); };
  const addManual = () => { const host = manual.trim().toLowerCase(); if (host && !egress.includes(host)) { setEgressTouched(true); setEgress([...egress, host]); } setManual(""); };
  const hosts = [...new Set([...candidates, ...egress])];
  const save = useMutation({
    mutationFn: () => api(`/skills/${id}/grants`, { method: "POST", json: { scope, scripts, opencode_scripts: opencodeScripts, ...(egressTouched ? { egress } : {}) } }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["skills"] }); show("渡す範囲を保存しました（次の実行から効きます）"); },
    onError: (error: Error) => show(error.message, "error"),
  });
  const toggle = (key: string) => setScope((cur) => (cur.includes(key) ? cur.filter((k) => k !== key) : [...cur, key]));
  return (
    <section data-skill-grants-panel className="mt-2 rounded-lg border border-zinc-200 p-2 text-xs dark:border-zinc-800">
      <h3 className="font-semibold">渡す範囲</h3>
      <fieldset className="mt-1">
        <legend className="text-zinc-500">どの担い手に使わせるか</legend>
        <div className="mt-1 flex flex-wrap gap-x-4">
          {GRANT_SCOPES.map(([key, label]) => (
            <label key={key} className="flex min-h-9 items-center gap-1.5">
              <input type="checkbox" checked={scope.includes(key)} onChange={() => toggle(key)} />{label}
            </label>
          ))}
        </div>
      </fieldset>
      <label className="flex min-h-9 items-center gap-2">
        <input type="checkbox" data-grants-scripts checked={scripts} disabled={failed} onChange={(e) => setScripts(e.target.checked)} />
        台本も渡す（切にすると scripts/ と実行できるファイルを除いて渡します）
      </label>
      {scope.includes("opencode") && (
        <label className="ml-6 flex min-h-9 items-center gap-2">
          <input type="checkbox" data-grants-opencode-scripts checked={opencodeScripts && scripts} disabled={failed || !scripts} onChange={(e) => setOpencodeScripts(e.target.checked)} />
          OpenCode にも台本を渡す（OpenCode の箱は外へ直接出られるため、既定では台本を除きます）
        </label>
      )}
      <fieldset data-grants-egress className="mt-1">
        <legend className="text-zinc-500">外への通信（既定は何も許可しない。許可した宛先は、このスキルを渡した実行の箱にだけ足されます）</legend>
        {hosts.length === 0 && <p className="mt-1 text-zinc-500">検査で見つかった宛先はありません</p>}
        <div className="mt-1 flex flex-wrap gap-x-4">
          {hosts.map((host) => (
            <label key={host} className="flex min-h-9 items-center gap-1.5 break-all">
              <input type="checkbox" checked={egress.includes(host)} onChange={() => toggleHost(host)} />{host}
            </label>
          ))}
        </div>
        <div className="mt-1 flex gap-1.5">
          <input data-grants-egress-input value={manual} onChange={(e) => setManual(e.target.value)} placeholder="宛先の名前（例 cdn.example.com）"
            aria-label="許可する宛先を足す" className="min-h-9 min-w-0 flex-1 rounded-lg border border-zinc-300 bg-transparent px-2 dark:border-zinc-700" />
          <button type="button" data-grants-egress-add onClick={addManual} className="min-h-9 rounded-lg bg-zinc-100 px-3 text-xs dark:bg-zinc-800">足す</button>
        </div>
      </fieldset>
      <button data-grants-save onClick={() => save.mutate()} disabled={save.isPending}
        className="mt-1 min-h-9 rounded-lg bg-accent-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-accent-700 disabled:opacity-40">
        保存
      </button>
    </section>
  );
}
