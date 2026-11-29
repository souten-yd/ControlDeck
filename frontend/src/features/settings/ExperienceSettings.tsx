/** 設定 → 操作性。端末ごとの便利機能のオンオフ（stores/uxPrefs）。
 *
 * 2026-11-20 利用者「フリックでメニューを開閉したい。オンオフは設定で、ユーザーエクスペリエンスのような項目を。
 * そういう便利機能が他にも思い浮かべば追加して」。 */
import { useUxPrefs, type UxPrefs } from "../../stores/uxPrefs";
import { SettingRows, SettingsCard, SwitchRow } from "./primitives";

const ITEMS: { key: keyof UxPrefs; label: string; detail: string }[] = [
  { key: "swipeNav", label: "フリックでメニューを開閉",
    detail: "携帯の画面で、左から右へフリックするとメニューが開き、右から左へフリックすると閉じます。横にスクロールできる所・入力欄・ターミナルでは働きません" },
  { key: "keepAwake", label: "読み上げ・音声入力の間は画面を消さない",
    detail: "AI アシスタントの読み上げ・音声入力・会話モードの間、画面が自動で消えないようにします（iPhone は画面が消えると読み上げが止まるため）" },
  { key: "tapTitleToTop", label: "題名を押すと先頭へ戻る",
    detail: "画面上部の題名を押すと、いま見ている一覧や本文の先頭までスクロールします" },
];

export function ExperienceSettings() {
  const prefs = useUxPrefs();
  return (
    <div data-experience-settings>
      <SettingsCard title="操作性" description="この端末だけに効きます（携帯と PC で別々に選べます）。">
        <SettingRows>
          {ITEMS.map((item) => (
            <SwitchRow key={item.key} label={item.label} hint={item.detail} ariaLabel={item.label}
              checked={prefs[item.key]} onChange={(value) => prefs.set({ [item.key]: value })} />
          ))}
        </SettingRows>
      </SettingsCard>
    </div>
  );
}
