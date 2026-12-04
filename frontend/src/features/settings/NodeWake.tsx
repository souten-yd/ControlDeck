/** 推論の機械の Wake-on-LAN（2026-12-04）。「起こす」ボタンと、MAC などの細かい項目（エキスパート）。
 *  設定画面の配置替えで動かしやすいよう、InferenceNodesSettings から切り離した部品にしてある。 */
import { useEffect, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useToasts } from "../../stores";
import { type InferenceNode, type NodePower, patchNode, wakeNode } from "../../api/inferenceNodes";
import { SettingRow, SettingRows, SwitchRow, settingsHintClass, settingsInputClass } from "./primitives";

const btn = "min-h-10 whitespace-nowrap rounded-xl px-3.5 text-xs font-medium disabled:opacity-40";

/** 寝ている（応答なし・起こせる）ときだけ出る「起こす」ボタン。押すと裏で起こして待つ（状態は「起こしています」になる）。 */
export function WakeButton({ node, onChanged }: { node: InferenceNode; onChanged: () => void }) {
  const show = useToasts((s) => s.show);
  const wake = useMutation({
    mutationFn: () => wakeNode(node.id),
    onSuccess: () => { onChanged(); show(`${node.name} を起こしています`); },
    onError: (e) => show(e instanceof Error ? e.message : "起こせませんでした", "error"),
  });
  if (node.power.wake !== "wol" || !["asleep", "down", "cooldown"].includes(node.status)) return null;
  return <button type="button" className={`${btn} bg-sky-600 text-white`} disabled={wake.isPending} onClick={() => wake.mutate()}>起こす</button>;
}

/** 直近の起こしが失敗したときの理由（状態の下に出す）。 */
export function WakeFailure({ node }: { node: InferenceNode }) {
  const last = node.wake_last;
  if (!last || last.ok !== false || !last.error || node.status === "up" || node.status === "waking") return null;
  return <p className="mt-1 text-xs text-red-600">起こせませんでした: {last.error}</p>;
}

/** MAC・送り先・ポート・待つ上限・自動の起こし（エキスパート）。value は部分でよい（空は既定）。 */
export function WakeFields({ value, onChange, idPrefix }: { value: Partial<NodePower>; onChange: (v: Partial<NodePower>) => void; idPrefix: string }) {
  const on = value.wake === "wol";
  const set = (patch: Partial<NodePower>) => onChange({ ...value, ...patch });
  return (
    <SettingRows>
      <SwitchRow label="寝ているとき Wake-on-LAN で起こせる" checked={on} onChange={(v) => set({ wake: v ? "wol" : "none" })} ariaLabel="Wake-on-LAN"
        hint="機械の BIOS と OS で Wake-on-LAN を有効にしてあることが前提です。家の LAN の中だけへ送ります" />
      {on && (
        <>
          <SettingRow label="MAC アドレス" htmlFor={`${idPrefix}-mac`} hint="例 aa:bb:cc:dd:ee:ff（有線 LAN のもの）">
            <input id={`${idPrefix}-mac`} className={settingsInputClass} value={value.mac_address ?? ""} onChange={(e) => set({ mac_address: e.target.value })} placeholder="aa:bb:cc:dd:ee:ff" />
          </SettingRow>
          <SettingRow label="送り先（broadcast）" htmlFor={`${idPrefix}-bc`} hint="空ならノードの宛先の /24（例 192.168.1.255）。家の LAN の範囲だけ">
            <input id={`${idPrefix}-bc`} className={settingsInputClass} value={value.broadcast ?? ""} onChange={(e) => set({ broadcast: e.target.value })} placeholder="192.168.1.255" />
          </SettingRow>
          <SettingRow label="ポート" htmlFor={`${idPrefix}-port`}>
            <input id={`${idPrefix}-port`} type="number" min={1} max={65535} className={settingsInputClass} value={value.wake_port ?? 9} onChange={(e) => set({ wake_port: Number(e.target.value) })} />
          </SettingRow>
          <SettingRow label="起きるまで待つ上限（秒）" htmlFor={`${idPrefix}-timeout`}>
            <input id={`${idPrefix}-timeout`} type="number" min={10} max={900} className={settingsInputClass} value={value.wake_timeout_s ?? 120} onChange={(e) => set({ wake_timeout_s: Number(e.target.value) })} />
          </SettingRow>
          <SwitchRow label="寝ていたら自動で起こす" checked={!!value.auto_wake} onChange={(v) => set({ auto_wake: v })} ariaLabel="寝ていたら自動で起こす"
            hint="そのモデルが寝ている機械にしか無いとき、起こして待ってから振ります（他の機械・この機械が使えるときは起こしません）" />
        </>
      )}
    </SettingRows>
  );
}

/** 登録済みのノードの Wake-on-LAN の設定（エキスパート）。保存は power だけを PATCH する。 */
export function WakeSettings({ node, onChanged }: { node: InferenceNode; onChanged: () => void }) {
  const show = useToasts((s) => s.show);
  const [value, setValue] = useState<Partial<NodePower>>(node.power);
  useEffect(() => setValue(node.power), [node.power]);
  const save = useMutation({
    mutationFn: () => patchNode(node.id, { power: value }),
    onSuccess: () => { onChanged(); show("電源の設定を保存しました"); },
    onError: (e) => show(e instanceof Error ? e.message : "保存できませんでした", "error"),
  });
  const dirty = JSON.stringify(value) !== JSON.stringify(node.power);
  return (
    <div className="space-y-2" data-testid={`wake-settings-${node.id}`}>
      <WakeFields value={value} onChange={setValue} idPrefix={`wake-${node.id}`} />
      {dirty && <button type="button" className={`${btn} bg-accent-600 text-white`} disabled={save.isPending} onClick={() => save.mutate()}>電源の設定を保存</button>}
      {node.power.wake === "wol" && <p className={settingsHintClass}>寝ている機械に届かないときは、機械側の設定（BIOS の Wake on LAN・OS のネットワークカード）を確かめてください。</p>}
    </div>
  );
}
