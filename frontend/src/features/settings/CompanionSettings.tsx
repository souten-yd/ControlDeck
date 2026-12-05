/** コンパニオン機器（M5Stack StopWatch など）の組み付けと取り消し（アカウントの中）。
 *
 * 6 桁の番号を出す → 機器の設定ページに入れる → 機器専用の鍵が機器へ渡る（鍵は画面には出ない）。機器の鍵は
 * アシスタントとの会話・音声だけに使える。判断と強制はサーバー（backend/app/companion/）。設計は docs/design-companion-stopwatch.md。 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import { synthesizeSpeech } from "../../api/speech";
import { useToasts } from "../../stores";

const fieldCls = "min-h-11 max-w-full rounded-xl border border-zinc-300 bg-white px-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100";

interface Device {
  id: string; name: string; state: "active" | "expired" | "revoked"; created_at: string; expires_at: string;
  last_seen_at: string; last_ip: string; firmware: string; model: string; voice: string; speech_rate: number; update_requested: boolean;
}
interface ModelChoice { id: string; name: string; where: "local" | "cloud"; hint: string }
interface VoiceChoice { id: string; name: string; gender: string }
interface VoiceList { voices: VoiceChoice[]; speed: { min: number; max: number; default: number; steps: number[] } }
interface DiagSummary {
  fw?: string; uptime_s?: number; reset?: string; battery_pct?: number; battery_mv?: number; charging?: boolean;
  rssi?: number; wifi_fail?: number; heap_free?: number; psram_free?: number; ota?: string; received_at?: string;
  last_error?: { t: number; m: string } | null;
}
interface DiagResponse { summary: DiagSummary | null; count: number; screenshot: { size: number; at: string } | null; shot_requested: boolean }
interface Firmware { version: string; size: number; sha256: string; published_at: string }
interface Code { code: string; expires_in: number }

const stateLabel = { active: "使えます", expired: "期限切れ", revoked: "取り消し済み" } as const;
const when = (iso: string) => (iso ? new Date(iso).toLocaleString("ja-JP", { dateStyle: "short", timeStyle: "short" }) : "まだ");

function DeviceDetail({ id }: { id: string }) {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const diag = useQuery({
    queryKey: ["companion-diag", id], queryFn: () => api<DiagResponse>(`/companion/devices/${id}/diag?limit=1`),
    refetchInterval: (q) => (q.state.data?.shot_requested ? 4000 : 20000),
  });
  const shot = useMutation({
    mutationFn: () => api(`/companion/devices/${id}/screenshot`, { method: "POST" }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["companion-diag", id] }); show("画面を撮る頼みを出しました。機器が次に起きたときに届きます"); },
    onError: (e) => show(e instanceof Error ? e.message : "頼めませんでした", "error"),
  });
  const d = diag.data;
  const x = d?.summary;
  if (diag.isError) return <p className="mt-2 text-xs text-zinc-500">診断を読めません（管理者のみ）</p>;
  if (!d || !x) return <p className="mt-2 text-xs text-zinc-500">診断はまだ届いていません（機器が次に状態を更新したとき届きます）</p>;
  const age = x.received_at ? Math.round((Date.now() - Date.parse(x.received_at)) / 60000) : null;
  return (
    <div className="mt-2 space-y-2 rounded-xl bg-zinc-50 p-3 text-xs dark:bg-zinc-950/40" data-companion-detail={id}>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 tabular-nums sm:grid-cols-3">
        <div><dt className="text-zinc-500">電池</dt><dd>{x.battery_pct ?? "?"}%（{x.battery_mv ?? "?"}mV）{x.charging ? "・充電中" : ""}</dd></div>
        <div><dt className="text-zinc-500">Wi-Fi</dt><dd>{x.rssi ? `${x.rssi}dBm` : "切断中"}・失敗 {x.wifi_fail ?? 0}</dd></div>
        <div><dt className="text-zinc-500">空きメモリ</dt><dd>{Math.round((x.heap_free ?? 0) / 1024)}KB・PSRAM {Math.round((x.psram_free ?? 0) / 1048576)}MB</dd></div>
        <div><dt className="text-zinc-500">稼働</dt><dd>{Math.round((x.uptime_s ?? 0) / 60)} 分・前回の再起動 {x.reset ?? "?"}</dd></div>
        <div><dt className="text-zinc-500">ファーム・OTA</dt><dd>{x.fw}・{x.ota}</dd></div>
        <div><dt className="text-zinc-500">診断の受信</dt><dd>{age === null ? "?" : `${age} 分前`}（{d.count} 件）</dd></div>
      </dl>
      {x.last_error && <p className="text-amber-700 dark:text-amber-300">最後のエラー: {x.last_error.m}</p>}
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" onClick={() => shot.mutate()} disabled={shot.isPending || d.shot_requested}
          className="min-h-11 rounded-xl border border-zinc-300 px-3 dark:border-zinc-700">{d.shot_requested ? "撮影待ち…" : "画面を撮る"}</button>
        {d.screenshot && <span className="text-zinc-500">写し: {new Date(d.screenshot.at).toLocaleString("ja-JP", { dateStyle: "short", timeStyle: "short" })}</span>}
      </div>
      {d.screenshot && (
        <img alt="機器の画面の写し" className="h-[233px] w-[233px] rounded-full border border-zinc-300 bg-black dark:border-zinc-700"
          src={`/api/v1/companion/devices/${id}/screenshot?t=${encodeURIComponent(d.screenshot.at)}`} />
      )}
    </div>
  );
}

interface WatchApp { id: string; name: string; repo: string; importable: boolean; device: boolean; latest: Firmware | null }

function WatchApps() {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const apps = useQuery({ queryKey: ["companion-apps"], queryFn: () => api<{ apps: WatchApp[] }>("/companion/apps") });
  const run = useMutation({
    mutationFn: (id: string) => api(`/companion/apps/${id}/import`, { method: "POST" }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["companion-apps"] }); show("GitHub の最新 Release を取り込みました（sha256 を照合済み）"); },
    onError: (e) => show(e instanceof Error ? e.message : "取り込めませんでした", "error"),
  });
  return (
    <div className="mt-4 border-t border-zinc-200 pt-3 dark:border-zinc-800" data-watch-apps>
      <h3 className="text-sm font-semibold">時計のアプリ</h3>
      <p className="mt-1 text-xs leading-relaxed text-zinc-500">ランチャーが入れるアプリの目録です。取り込みは押したときだけ GitHub の最新 Release を取りに行きます。</p>
      <ul className="mt-2 space-y-2">
        {(apps.data?.apps ?? []).map((a) => (
          <li key={a.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-zinc-200 p-3 text-sm dark:border-zinc-800" data-watch-app={a.id}>
            <div className="min-w-0 flex-1 basis-40">
              <div className="truncate font-medium">{a.name} <span className="font-normal text-zinc-500">({a.id})</span></div>
              <div className="text-xs text-zinc-500 tabular-nums">
                {a.latest ? `版 ${a.latest.version}・${(a.latest.size / 1024).toFixed(0)} KiB` : "未登録"}{a.device ? "" : "・記録のみ（配らない）"}
              </div>
            </div>
            {a.importable && (
              <button type="button" onClick={() => run.mutate(a.id)} disabled={run.isPending}
                className="min-h-11 rounded-xl border border-zinc-300 px-3 dark:border-zinc-700">{run.isPending && run.variables === a.id ? "取り込み中…" : "最新を取り込む"}</button>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function CompanionSettings() {
  const qc = useQueryClient();
  const show = useToasts((s) => s.show);
  const devices = useQuery({ queryKey: ["companion-devices"], queryFn: () => api<{ devices: Device[] }>("/companion/devices"), refetchInterval: 15000 });
  const firmware = useQuery({ queryKey: ["companion-firmware"], queryFn: () => api<{ latest: Firmware | null }>("/companion/firmware") });
  const latest = firmware.data?.latest ?? null;
  const [code, setCode] = useState<{ value: string; until: number } | null>(null);
  const [left, setLeft] = useState(0);
  const [open, setOpen] = useState<string | null>(null);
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
  const update = useMutation({
    mutationFn: (id: string) => api(`/companion/devices/${id}/update`, { method: "POST" }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["companion-devices"] }); show("更新を頼みました。機器が次に起きたときに入ります"); },
    onError: (e) => show(e instanceof Error ? e.message : "更新を頼めませんでした", "error"),
  });
  const models = useQuery({ queryKey: ["companion-models"], queryFn: () => api<{ models: ModelChoice[] }>("/companion/models"), staleTime: 60000 });
  const setModel = useMutation({
    mutationFn: (v: { id: string; model: string }) => api(`/companion/devices/${v.id}/model`, { method: "PUT", json: { model: v.model } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["companion-devices"] }); show("この機器で使う LLM を変えました（ControlDeck の設定は変わりません）"); },
    onError: (e) => show(e instanceof Error ? e.message : "LLM を変えられませんでした", "error"),
  });
  const choices = models.data?.models ?? [];
  const voices = useQuery({ queryKey: ["companion-voices"], queryFn: () => api<VoiceList>("/companion/voices"), staleTime: 60000 });
  const setVoice = useMutation({
    mutationFn: (v: { id: string; voice?: string; speed?: number }) =>
      api(`/companion/devices/${v.id}/voice`, { method: "PUT", json: { voice: v.voice, speed: v.speed } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["companion-devices"] }); show("この機器の読み上げの声を変えました（ControlDeck の設定は変わりません）"); },
    onError: (e) => show(e instanceof Error ? e.message : "声を変えられませんでした", "error"),
  });
  const sample = useMutation({
    // 試聴は既存の TTS（POST /speech/tts・Models の TTS と同じ合成）。選んだ声・速さ（空は既定）で鳴らす
    mutationFn: async (d: Device) => {
      const blob = await synthesizeSpeech({ text: "この声で話します。", lang: "ja", voice: d.voice || undefined, speed: d.speech_rate || undefined });
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      audio.onended = () => URL.revokeObjectURL(url);
      await audio.play();
    },
    onError: (e) => show(e instanceof Error ? e.message : "試聴できませんでした", "error"),
  });
  const newer = (a: string, b: string) => {
    const x = a.split(".").map(Number), y = b.split(".").map(Number);
    for (let i = 0; i < 3; i++) if ((x[i] ?? 0) !== (y[i] ?? 0)) return (x[i] ?? 0) > (y[i] ?? 0);
    return false;
  };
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
            <li key={d.id} className="flex flex-wrap items-center justify-between gap-3 py-2" data-companion-device={d.id}>
              <div className="min-w-0 text-sm">
                <div className="truncate font-medium">{d.name} <span className="text-xs font-normal text-zinc-500">{stateLabel[d.state]}</span></div>
                <div className="text-xs text-zinc-500 tabular-nums">最後の通信 {when(d.last_seen_at)}・鍵の期限 {when(d.expires_at)}</div>
                <div className="text-xs text-zinc-500 tabular-nums" data-companion-firmware>
                  ファーム {d.firmware || "不明"}{latest ? `・新しい版 ${latest.version}` : "・配る版は未登録"}
                  {d.update_requested ? "（更新待ち）" : ""}
                </div>
                {d.state === "active" && (
                  <label className="mt-1 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                    使う LLM（この機器だけ）
                    <select value={choices.some((c) => c.id === d.model) ? d.model : ""} data-companion-model={d.id}
                      onChange={(e) => setModel.mutate({ id: d.id, model: e.target.value })} disabled={setModel.isPending}
                      className="min-h-11 max-w-full rounded-xl border border-zinc-300 bg-white px-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100">
                      {choices.map((c) => <option key={c.id} value={c.id}>{c.name}（{c.where === "cloud" ? "クラウド・外へ出ます" : "手元"}）</option>)}
                    </select>
                  </label>
                )}
                {d.state === "active" && voices.data && (
                  <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-zinc-500" data-companion-voice-row={d.id}>
                    <span>読み上げの声（この機器だけ）</span>
                    <select value={voices.data.voices.some((v) => v.id === d.voice) ? d.voice : ""} data-companion-voice={d.id} aria-label="読み上げの声"
                      onChange={(e) => setVoice.mutate({ id: d.id, voice: e.target.value })} disabled={setVoice.isPending}
                      className={fieldCls}>
                      {voices.data.voices.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
                    </select>
                    <select value={String(d.speech_rate || 0)} data-companion-speed={d.id} aria-label="読み上げの速さ"
                      onChange={(e) => setVoice.mutate({ id: d.id, speed: Number(e.target.value) })} disabled={setVoice.isPending}
                      className={fieldCls}>
                      <option value="0">速さ: 既定（{voices.data.speed.default}）</option>
                      {[...new Set([...voices.data.speed.steps, ...(d.speech_rate ? [d.speech_rate] : [])])].sort((a, b) => a - b)
                        .map((n) => <option key={n} value={String(n)}>速さ {n}</option>)}
                    </select>
                    <button type="button" data-companion-voice-sample={d.id} onClick={() => sample.mutate(d)} disabled={sample.isPending}
                      className="min-h-11 rounded-xl border border-zinc-300 px-3 text-xs dark:border-zinc-700">試聴</button>
                  </div>
                )}
              </div>
              {d.state === "active" && (
                <button type="button" onClick={() => setOpen(open === d.id ? null : d.id)}
                  className="min-h-11 shrink-0 rounded-xl border border-zinc-300 px-3 text-xs dark:border-zinc-700">{open === d.id ? "閉じる" : "詳細"}</button>
              )}
              {d.state === "active" && latest && newer(latest.version, d.firmware || "0.0.0") && !d.update_requested && (
                <button type="button" onClick={() => update.mutate(d.id)} disabled={update.isPending}
                  className="min-h-11 shrink-0 rounded-xl border border-accent-600 px-3 text-xs text-accent-700 dark:text-accent-300">更新する</button>
              )}
              {d.state === "active" && (
                <button type="button" onClick={() => { if (window.confirm(`「${d.name}」を取り消しますか？機器はもう話せなくなります。`)) revoke.mutate(d.id); }}
                  className="min-h-11 shrink-0 rounded-xl border border-red-300 px-3 text-xs text-red-700 dark:border-red-900 dark:text-red-300">取り消す</button>
              )}
              {open === d.id && <div className="basis-full"><DeviceDetail id={d.id} /></div>}
            </li>
          ))}
        </ul>
      )}
      <WatchApps />
    </section>
  );
}
