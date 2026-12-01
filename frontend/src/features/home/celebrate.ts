/** 小さな祝い: ① の丸が弾み、12 個の粒が飛ぶ（transform と opacity だけ・約 1 秒・音なし）。
 *  10 秒に 1 回まで。控えめ・画面が隠れている・祝いを切った設定では出さない。呼ぶ側が「最初の表示では出さない」「失敗では出さない」を守る。 */
import { prefersReducedMotion } from "../../lib/motion";

let last = 0;
export const CELEBRATE_MIN_GAP_MS = 10_000;
const COLORS = ["var(--cd-ok)", "var(--cd-accent)", "var(--cd-warn)", "var(--cd-ram)"];

export function celebrate(orb: HTMLElement | null, burst: HTMLElement | null, enabled: boolean, now = Date.now()): boolean {
  if (!enabled || !orb || !burst || prefersReducedMotion() || document.hidden || now - last < CELEBRATE_MIN_GAP_MS) return false;
  last = now;
  orb.classList.remove("cheer"); void orb.offsetWidth; orb.classList.add("cheer");
  burst.textContent = "";
  for (let i = 0; i < 12; i++) {
    const p = document.createElement("i");
    const a = (i / 12) * Math.PI * 2 + Math.random() * 0.4, r = 30 + Math.random() * 26;
    p.style.setProperty("--dx", `${Math.cos(a) * r}px`); p.style.setProperty("--dy", `${Math.sin(a) * r}px`);
    p.style.setProperty("--c2", COLORS[i % COLORS.length]); p.style.animationDelay = `${Math.round(Math.random() * 90)}ms`;
    burst.appendChild(p);
  }
  burst.dataset.count = "12";
  window.setTimeout(() => { burst.textContent = ""; burst.dataset.count = "0"; orb.classList.remove("cheer"); }, 1100);
  return true;
}

/** 試験用: 間隔の記録を戻す */
export function resetCelebrateGap(): void { last = 0; }
