/** 診断の「試験」欄: テスト管理ハーネス（tools/testharness）の台帳を読むだけ（GET /diagnostics/test-ledger）。
 *  既定は最新の実行と、要対応（この変更で新しく落ちた・期限切れの隔離・3 日動かない失敗）。揺れの上位・期限の近い隔離・main の待ちはエキスパート。
 *  失敗を押すと、ログ（末尾）・trace・画面写真のパス。ファイルの中身は台帳に載った置き場の中のログだけ（backend が守る）。 */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { useExpert } from "../../components/ExpertSwitch";

interface Artifact { id: number; kind: string; path: string; case_id: string | null }
interface Failure {
  id: number; suite: string; status: string; classification: string; message: string; case_ids: string[]; case_count: number;
  owner: string | null; quarantine_until: number | null; quarantine_reason: string | null; last_seen: number; flaky_count: number; artifacts: Artifact[];
}
interface RunRow { run_id: string; suite: string; branch: string; commit: string; started: number; outcome: string; total: number; passed: number; failed: number; flaky: number }
interface Ledger {
  available: boolean; reason?: string; latest_run?: RunRow | null; runs?: RunRow[]; open_failures?: number;
  new_failures?: Failure[]; flaky_top?: Failure[]; quarantine_expired?: Failure[]; quarantine_expiring?: Failure[]; stalled?: Failure[];
  pending_base?: { suite: string; reason: string }[];
}

const when = (ts: number) => new Date(ts * 1000).toLocaleString("ja-JP", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
const CLASS: Record<string, string> = { new_here: "この変更で新しく落ちた", pre_existing: "前から（main でも落ちる）", flaky: "揺れ", unknown: "判定できない" };

function FailureRow({ item }: { item: Failure }) {
  const [open, setOpen] = useState(false);
  const [artifact, setArtifact] = useState<number | null>(null);
  const detail = useQuery({
    queryKey: ["test-ledger-artifact", artifact],
    queryFn: () => api<{ text: string | null; path: string; kind: string }>(`/diagnostics/test-ledger/artifacts/${artifact}`),
    enabled: artifact !== null,
  });
  return (
    <li className="rounded-xl border border-zinc-200 p-2 dark:border-zinc-700" data-testid="test-failure">
      <button type="button" className="w-full text-left" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="font-medium">#{item.id} {item.message || "(誤りの文なし)"}</span>
        <span className="block text-zinc-500">{CLASS[item.classification] ?? item.classification} ・ {item.suite} ・ {item.case_count} 件 ・ {item.status}{item.owner ? ` ・ 担当 ${item.owner}` : ""}</span>
      </button>
      {open && (
        <div className="mt-2 space-y-1 break-all">
          {item.case_ids.map((c) => <p key={c}>{c}</p>)}
          {item.quarantine_until && <p>隔離の期限 {when(item.quarantine_until)}（{item.quarantine_reason}）</p>}
          {item.artifacts.length === 0 && <p className="text-zinc-500">ログ・trace・画面写真はありません</p>}
          {item.artifacts.map((a) => (
            <p key={a.id}>
              {a.kind === "tail" || a.kind === "log"
                ? <button type="button" className="underline" onClick={() => setArtifact(artifact === a.id ? null : a.id)}>{a.kind}（本文を見る）</button>
                : <span>{a.kind}</span>}
              {" "}<code className="text-[11px] text-zinc-500">{a.path}</code>
            </p>
          ))}
          {artifact !== null && detail.data?.text != null && <pre className="max-h-64 overflow-auto rounded bg-zinc-100 p-2 text-[11px] dark:bg-zinc-800" data-testid="test-artifact-text">{detail.data.text}</pre>}
          {artifact !== null && detail.error && <p className="text-red-600">本文を読めません</p>}
        </div>
      )}
    </li>
  );
}

interface CatalogCounts { available: boolean; files?: number; tests?: number; unfilled?: number; informal?: number; no_targets?: number; orphans?: number }

/** 試験の目録の数（エキスパートだけ）。目的の未記入・対象の消えた試験は統廃合の手がかりで、要対応には出さない。 */
function CatalogLine() {
  const { data } = useQuery({ queryKey: ["diagnostics-test-catalog"], queryFn: () => api<CatalogCounts>("/diagnostics/test-catalog"), staleTime: 600_000 });
  if (!data?.available) return null;
  return (
    <p className="mt-3 text-[11px] text-zinc-500" data-testid="test-catalog-counts">
      試験の目録: {data.files} ファイル・{data.tests} 件 ・ 目的の未記入 {data.unfilled} ・ 対象が消えた試験 {data.orphans}（./deck.sh tests catalog / dupes / orphans / coverage）
    </p>
  );
}

function Group({ title, rows, testId }: { title: string; rows: Failure[] | undefined; testId: string }) {
  if (!rows?.length) return null;
  return (
    <div data-testid={testId}>
      <h3 className="mb-1 text-xs font-semibold">{title}（{rows.length}）</h3>
      <ul className="space-y-1 text-xs">{rows.map((r) => <FailureRow key={r.id} item={r} />)}</ul>
    </div>
  );
}

export function TestLedger() {
  const expert = useExpert();
  const { data } = useQuery({ queryKey: ["diagnostics-test-ledger"], queryFn: () => api<Ledger>("/diagnostics/test-ledger"), staleTime: 15_000 });
  const run = data?.latest_run;
  const clean = data?.available && !data.new_failures?.some((f) => f.classification === "new_here") && !data.quarantine_expired?.length && !data.stalled?.length;
  return (
    <section id="tests" data-testid="test-ledger" className="min-w-0 overflow-hidden rounded-2xl border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
      <h2 className="mb-2 text-sm font-semibold">試験（台帳）</h2>
      {!data ? <p className="text-xs text-zinc-500">読み込み中</p> : !data.available ? <p className="text-xs text-zinc-500" data-testid="test-ledger-empty">{data.reason}</p> : (
        <div className="space-y-3">
          <p className="text-xs" data-testid="test-ledger-latest">
            {run ? <>最新の実行 {when(run.started)} ・ {run.suite} ・ {run.branch} ・ 全 {run.total} 件: 失敗 {run.failed}・揺れ {run.flaky} ・ {run.outcome}</> : "実行の記録がありません"}
            {clean && <span className="ml-2 rounded-full bg-emerald-50 px-2 py-0.5 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-400">要対応なし</span>}
          </p>
          <Group title="この変更で新しく落ちた・判定できない失敗" rows={data.new_failures} testId="test-new" />
          <Group title="期限切れの隔離" rows={data.quarantine_expired} testId="test-expired" />
          <Group title="3 日動かない失敗" rows={data.stalled} testId="test-stalled" />
          {expert && (
            <>
              <Group title="揺れの上位" rows={data.flaky_top} testId="test-flaky" />
              <Group title="期限の近い隔離" rows={data.quarantine_expiring} testId="test-expiring" />
              {data.pending_base?.map((p) => <p key={p.suite} className="text-xs text-zinc-500" data-testid="test-pending">待ち: {p.suite} は main を流すと新旧を判定できます（./deck.sh tests run --base --suite {p.suite}）</p>)}
              <p className="text-[11px] text-zinc-500">直していない失敗 {data.open_failures ?? 0} 件。台帳の操作は ./deck.sh tests failures / triage / quarantine / fixed</p>
            </>
          )}
        </div>
      )}
      {expert && <CatalogLine />}
    </section>
  );
}
