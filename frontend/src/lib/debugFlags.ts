/** 実機（iOS Safari の PWA など）でテロップのカクつきの原因を切り分けるための、URL の目印。既定の動きは変えない。
 *  ?marquee=css  テロップを WAAPI ではなく CSS の @keyframes（transform だけ）で動かす
 *  ?marquee=debug  テロップの下に、項目ごとの dist・total・始まり/終わり・作り直しの回数・onfinish の回数を小さく出す（実機の画面の写しで原因を見る）
 *  ?live=off     ホームの定期の取り直し（アプリ・通知ほか）とメトリクスの描き直しを止める
 *  目印は端末（localStorage）に覚える。?marquee=default / ?live=on か、設定 → 表示 のボタンで解除。 */
const KEYS = { marquee: "cd.debug.marquee", live: "cd.debug.live" } as const;
type Flag = keyof typeof KEYS;
/** marquee は "css" と "debug" の 2 値（同時には持てない・後に付けた方）。 */
const ACTIVE: Record<Flag, string[]> = { marquee: ["css", "debug"], live: ["off"] };

const read = (k: string) => { try { return localStorage.getItem(k); } catch { return null; } };
const write = (k: string, v: string | null) => { try { if (v) localStorage.setItem(k, v); else localStorage.removeItem(k); } catch { /* 保存できなくても動く */ } };

/** 起動時に URL の目印を読み、覚える（有効な値なら保存・解除の値なら消す）。 */
export function applyUrlFlags(search = typeof location === "undefined" ? "" : location.search): void {
  const q = new URLSearchParams(search);
  for (const f of Object.keys(KEYS) as Flag[]) {
    const v = q.get(f);
    if (v == null) continue;
    write(KEYS[f], ACTIVE[f].includes(v) ? v : null);
  }
}
applyUrlFlags();

export const marqueeCss = (): boolean => read(KEYS.marquee) === "css";
export const marqueeDebug = (): boolean => read(KEYS.marquee) === "debug";
export const liveOff = (): boolean => read(KEYS.live) === "off";
/** refetchInterval に使う。live=off なら止める（false）。 */
export const liveInterval = <T,>(ms: T): T | false => (liveOff() ? false : ms);
/** live=off だけを解除する（上の行の印から。テロップ側の目印は触らない）。 */
export function clearLiveOff(): void { write(KEYS.live, null); }
export function clearDebugFlags(): void { for (const f of Object.keys(KEYS) as Flag[]) write(KEYS[f], null); }

/** 描き直しの回数を数える（E2E・実機の計測用）。window.__renders[名前] に足すだけで、見た目・動きは変えない。
 *  部品の本体の中で useEffect(() => countRender("名前")) と使う（依存なし＝描き直しのたびに 1 回）。 */
export function countRender(name: string): void {
  const w = window as unknown as { __renders?: Record<string, number> };
  const r = (w.__renders ??= {});
  r[name] = (r[name] ?? 0) + 1;
}
