import type { APIRequestContext } from "@playwright/test";
import { readFile } from "node:fs/promises";

/**
 * Add-on v2 の試験用の偽サービス（tools/fake-addon）の置き場。
 *
 * 9130 は本番の MediaForge（mediaforge-core）が使うので、./deck.sh e2e は偽サービスを
 * 別の空きポートで起こし、CONTROL_DECK_E2E_FAKE_ADDON_URL で渡す。未指定のときだけ従来の 9130。
 */
export const fakeAddonUrl = (process.env.CONTROL_DECK_E2E_FAKE_ADDON_URL ?? "http://127.0.0.1:9130").replace(/\/$/, "");

const manifestPath = new URL("../../../tools/fake-addon/control-deck-addon.json", import.meta.url);

/** manifest の base_url を、いま使っている偽サービスの宛先へ差し替えて返す。 */
export async function fakeAddonManifestText(): Promise<string> {
  const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
  manifest.runtime.base_url = fakeAddonUrl;
  return JSON.stringify(manifest);
}

export async function fakeAddonManifest<T = Record<string, unknown>>(): Promise<T> {
  return JSON.parse(await fakeAddonManifestText()) as T;
}

/** 応答するだけでは足りない（9130 の別のサービスにも /health は通る）。偽サービスの形で確かめる。 */
export async function fakeAddonRunning(request: APIRequestContext): Promise<boolean> {
  const response = await request.get(`${fakeAddonUrl}/health`).catch(() => null);
  if (!response?.ok()) return false;
  const body = await response.json().catch(() => null);
  return body?.contract_version === "2.0" && typeof body?.contributions === "object";
}
