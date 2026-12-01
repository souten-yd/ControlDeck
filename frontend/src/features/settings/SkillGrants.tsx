import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import { useToasts } from "../../stores";

/** 許可の範囲（どの担い手に渡すか・台本も渡すか）。導入したあとでも変えられる（次の実行から効く）。 */
export const GRANT_SCOPES: [string, string][] = [["opencode", "OpenCode"], ["cli_box", "箱の CLI（Claude・Codex）"],
  ["assistant", "AI アシスタント"], ["mcp", "MCP（箱の外の CLI）"], ["workflow", "Workflow"], ["external", "外部クライアント"]];

export interface Grants { scope?: string[]; scripts?: boolean }

export function grantsSummary(grants?: Grants): string {
  if (!grants || !grants.scope) return "OpenCode・箱の CLI・AI アシスタント／台本あり";
  const names = grants.scope.map((id) => GRANT_SCOPES.find(([k]) => k === id)?.[1] ?? id);
  return `${names.length ? names.join("・") : "どこにも渡さない"}／${grants.scripts ? "台本あり" : "指示文と資料だけ"}`;
}

export function SkillGrants({ id, grants, failed }: { id: string; grants?: Grants; failed: boolean }) {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const [scope, setScope] = useState<string[]>(grants?.scope ?? ["opencode", "cli_box", "assistant"]);
  const [scripts, setScripts] = useState<boolean>(grants?.scripts ?? true);
  const save = useMutation({
    mutationFn: () => api(`/skills/${id}/grants`, { method: "POST", json: { scope, scripts } }),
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
      <button data-grants-save onClick={() => save.mutate()} disabled={save.isPending}
        className="mt-1 min-h-9 rounded-lg bg-accent-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-accent-700 disabled:opacity-40">
        保存
      </button>
    </section>
  );
}
