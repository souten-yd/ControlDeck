/** コンパニオン機器（M5Stack StopWatch など）の組み付けと取り消し（アカウントの中）。
 *
 * 6 桁の番号を出す → 機器の設定ページに入れる → 機器専用の鍵が機器へ渡る（鍵は画面には出ない）。機器の鍵は
 * アシスタントとの会話・音声だけに使える。判断と強制はサーバー（backend/app/companion/）。設計は docs/design-companion-stopwatch.md。 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import { useToasts } from "../../stores";

interface Device {
  id: string; name: string; state: "active" | "expired" | "revoked"; created_at: string; expires_at: string;
  last_seen_at: string; last_ip: string; firmware: string;
}
interface Code { code: string; expires_in: number }

const stateLabel = { active: "使えます", expired: "期限切れ", revoked: "取り消し済み" } as const;
const when = (iso: string) => (iso ? new Date(iso).toLocaleString("ja-JP", { dateStyle: "short", timeStyle: "short" }) : "まだ");

export function CompanionSettings() {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const devices = useQuery({ queryKey: ["companion-devices"], queryFn: () => api<{ devices: Device[] }>("/companion/devices"), refetchInterval: 15000 });
  const [code, setCode] = useState<{ value: string; until: number } | null>(null);
  const [left, setLeft] = useState(0);
  useEffect(() => {
    if (!code) return;
    const tick = () => {
      const remain = Math.max(0, Math.round((code.until - Date.now()) / 1000));
      setLeft(remain);
      if (remain === 0) setCode(null);
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [code]);
  const issue = useMutation({
    mutationFn: () => api<Code>("/companion/pairing-codes", { method: "POST" }),
    onSuccess: (r) => setCode({ value: r.code, until: Date.now() + r.expires_in * 1000 }),
    onError: (e) => show(e instanceof Error ? e.message : "番号を出せませんでした", "error"),
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api(`/companion/devices/${id}`, { method: "DELETE" }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["companion-devices"] }); show("機器を取り消しました"); },
    onError: (e) => show(e instanceof Error ? e.message : "取り消せませんでした", "error"),
  });
  const list = devices.data?.devices ?? [];
  return (
    <section className="mb-4 rounded-2xl border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900 md:p-5" data-companion-settings>
      <h2 className="text-sm font-semibold">コンパニオン機器</h2>
      <p className="mt-1 text-xs leading-relaxed text-zinc-500">
        M5Stack StopWatch などの小さな機器から、AI アシスタントへ声で話しかけられます。機器の設定ページ（機器の画面に出ます）に、
        下の 6 桁の番号を入れてください。機器の鍵はアシスタントの会話と音声にだけ使え、いつでも取り消せます。
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <button type="button" onClick={() => issue.mutate()} disabled={issue.isPending}
          className="min-h-11 rounded-xl bg-accent-600 px-4 text-sm font-medium text-white disabled:opacity-40">組み付けの番号を出す</button>
        {code && (
          <div role="status" data-companion-code className="flex items-baseline gap-2">
            <span className="font-mono text-3xl font-semibold tracking-[0.3em] tabular-nums">{code.value}</span>
            <span className="text-xs text-zinc-500 tabular-nums">あと {Math.floor(left / 60)}:{String(left % 60).padStart(2, "0")}（1 回だけ使えます）</span>
          </div>
        )}
      </div>
      {list.length > 0 && (
        <ul className="mt-4 divide-y divide-zinc-200 dark:divide-zinc-800">
          {list.map((d) => (
            <li key={d.id} className="flex items-center justify-between gap-3 py-2" data-companion-device={d.id}>
              <div className="min-w-0 text-sm">
                <div className="truncate font-medium">{d.name} <span className="text-xs font-normal text-zinc-500">{stateLabel[d.state]}</span></div>
                <div className="text-xs text-zinc-500 tabular-nums">最後の通信 {when(d.last_seen_at)}・鍵の期限 {when(d.expires_at)}{d.firmware ? `・ファーム ${d.firmware}` : ""}</div>
              </div>
              {d.state === "active" && (
                <button type="button" onClick={() => { if (window.confirm(`「${d.name}」を取り消しますか？機器はもう話せなくなります。`)) revoke.mutate(d.id); }}
                  className="min-h-11 shrink-0 rounded-xl border border-red-300 px-3 text-xs text-red-700 dark:border-red-900 dark:text-red-300">取り消す</button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
