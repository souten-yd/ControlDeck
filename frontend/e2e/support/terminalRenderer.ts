import type { Page } from "@playwright/test";

/**
 * xterm の DOM レンダラーの行（.xterm-rows）で本文を確かめる spec 用。画面は WebGL が使えれば WebGL に
 * 切り替える（XtermView.tsx）ので、headless Chromium が WebGL を出せる機械では行の DOM が無くなり、本文を読む試験が
 * 全件落ちる。WebGL の文脈を作らせない（addon は例外を握って DOM のまま使う）ことで、機械によらず DOM レンダラーで測る。
 * page.goto の前に呼ぶ。
 */
export async function useDomRenderer(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, kind: string, ...rest: unknown[]) {
      if (kind === "webgl" || kind === "webgl2" || kind === "experimental-webgl") return null;
      return (original as (...args: unknown[]) => unknown).call(this, kind, ...rest);
    } as typeof original;
  });
}
