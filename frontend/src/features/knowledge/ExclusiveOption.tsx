/** エキスパートだけの選択「GPU を専有して速く」（表の読み取りの一括モード）。既定は使わない。
 *  常駐のモデルを一時的に降ろし、表専用の画像モデル（登録があるとき）を同時数を上げて載せ、終わったら元のモデルを戻す。
 *  backend/app/knowledge/reader/exclusive.py と対。専有の間は他の AI の要求が待たされる（最長 4 時間で必ず戻す）。 */
import { useExpert } from "../../components/ExpertSwitch";

export function ExclusiveOption({ value, onChange }: { value: boolean; onChange: (v: boolean) => void }) {
  const expert = useExpert();
  if (!expert) return null;
  return (
    <label className="flex items-start gap-3 text-sm" data-testid="exclusive-option">
      <input type="checkbox" className="mt-0.5 h-5 w-5 shrink-0 accent-accent-600" checked={value} onChange={(e) => onChange(e.target.checked)} />
      <span>GPU を専有して速く読む
        <span className="block text-xs text-zinc-500">常駐のモデルを一時的に降ろし、表専用の画像モデルを同時数を上げて載せます（登録が無ければ何もしません）。専有の間、チャットなど他の AI の要求は待たされます。終わる・中断する・最長時間（既定 4 時間）に達すると元のモデルへ戻します。</span>
      </span>
    </label>
  );
}
