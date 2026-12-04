/** 新しい Nexarch（管制室）の入・切。この端末に覚える。既定は入。
 *
 * 2026-12-04 利用者「戻せるようにして、順番にやって」。作り直し（案 E）は段ごとに出すので、合わなければ
 * Nexarch の「…」→「元の画面に戻す」で、作り直す前の画面（チームを select で選ぶ・設定は「…」）へ戻せる。
 * 元の画面のコード（TeamView の teamId なしの形）は残してあり、切ではそれをそのまま使う。 */
import { useSyncExternalStore } from "react";

const ROOM_KEY = "control-deck:nexarch-room";
const listeners = new Set<() => void>();
let memory = true;
function read(): boolean {
  try { return localStorage.getItem(ROOM_KEY) !== "0"; } catch { return memory; }
}
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
export function setNexarchRoom(value: boolean) {
  memory = value;
  try { localStorage.setItem(ROOM_KEY, value ? "1" : "0"); } catch { /* 保存できない端末はこの画面の間だけ */ }
  listeners.forEach((l) => l());
}
export function useNexarchRoom(): boolean {
  return useSyncExternalStore(subscribe, read, () => true);
}
