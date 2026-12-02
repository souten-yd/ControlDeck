import { useState } from "react";
import { clearLiveOff, liveOff } from "../lib/debugFlags";

/** 端末に `live=off`（切り分け用の目印）が残っていると、ホームの定期の更新とメトリクスの描き直しが
 *  止まったままになる。「画面が動かない」の正体が設定の消し忘れだったことがあるので、残っている間は
 *  画面の上に必ず印を出し、ワンタップで解除できるようにする（設定 → 表示 にも状態がある）。 */
export function LiveOffBanner() {
  const [on, setOn] = useState(liveOff);
  if (!on) return null;
  return (
    <div role="alert" data-live-off-banner
      className="flex shrink-0 items-center gap-2 bg-amber-100 px-3 py-2 text-xs text-amber-900 dark:bg-amber-900/40 dark:text-amber-100">
      <span className="min-w-0 flex-1">ライブ更新が止まっています（デバッグの設定が端末に残っています）</span>
      <button type="button" data-live-off-clear
        className="shrink-0 rounded-md border border-amber-700/40 px-2.5 py-1 font-medium"
        onClick={() => { clearLiveOff(); setOn(false); window.location.reload(); }}>
        解除
      </button>
    </div>
  );
}
