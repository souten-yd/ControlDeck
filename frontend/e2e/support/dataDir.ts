import { mkdirSync, readdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";

/**
 * 試験の対象のインスタンスの data_dir。
 *
 * ログを置く試験は、サーバーが読む data_dir の下へ直接書く。`./deck.sh e2e` の検証用インスタンスは
 * 使い捨ての data_dir（/tmp/control-deck-e2e.*）を持つので、既定の ~/.local/share/control-deck
 * （本番の data）へ書くと、検証用インスタンスには届かず、本番の同じ番号のアプリのログを汚す。
 *
 * 1. CONTROL_DECK_E2E_DATA_DIR があればそれ。
 * 2. 無ければ、試験の URL のポートで待っているサーバーの CONTROL_DECK_CONFIG（/proc/<pid>/environ）を探し、
 *    その設定の data_dir を使う（deck.sh の検証用インスタンスはこの形）。
 * 3. どちらも無いときだけ従来の既定（手元の本番を直接試験する場合）。
 */
export function e2eDataDirectory(): string {
  return e2eInstanceConfig().dataDir;
}

/** 検証用インスタンスの設定（data_dir・codedev_dir）。探せなければ従来の既定。 */
export function e2eInstanceConfig(): { dataDir: string; codedevDir: string } {
  const fromEnv = process.env.CONTROL_DECK_E2E_DATA_DIR;
  if (fromEnv) return { dataDir: fromEnv, codedevDir: join(dirname(fromEnv), "CodeDEV") };
  const port = new URL(process.env.CONTROL_DECK_E2E_URL ?? "http://127.0.0.1:8765").port;
  try {
    for (const pid of readdirSync("/proc").filter((name) => /^\d+$/.test(name))) {
      let config: string | undefined;
      try {
        const environ = readFileSync(`/proc/${pid}/environ`, "utf8").split("\0");
        config = environ.find((entry) => entry.startsWith("CONTROL_DECK_CONFIG="))?.slice("CONTROL_DECK_CONFIG=".length);
        if (!config || !environ.includes("CONTROL_DECK_ISOLATED=1")) continue;
        const text = readFileSync(config, "utf8");
        if (new RegExp(`^\\s*port:\\s*${port}\\s*$`, "m").test(text)) {
          const dataDir = text.match(/^data_dir:\s*(.+)$/m)?.[1]?.trim();
          const codedevDir = text.match(/^codedev_dir:\s*(.+)$/m)?.[1]?.trim();
          if (dataDir) return { dataDir, codedevDir: codedevDir || join(dirname(dataDir), "CodeDEV") };
        }
      } catch {
        // 他人のプロセス・消えたプロセスは読めない。次へ
      }
    }
  } catch {
    // /proc の無い環境
  }
  const dataDir = join(homedir(), ".local", "share", "control-deck");
  return { dataDir, codedevDir: join(dirname(dataDir), "CodeDEV") };
}

/**
 * Project Lab に 1 件以上のプロジェクトがある状態にして、その一覧を返す。
 * 使い捨ての検証用インスタンスの CodeDEV は空なので、無ければ CodeDEV 直下にフォルダを 1 つ置く
 * （Project Lab は CodeDEV 直下のフォルダを自動検出する）。既にあれば何も作らない。
 */
export async function ensureProjectLabProject(request: import("@playwright/test").APIRequestContext): Promise<Array<{ id: string; name: string }>> {
  const list = async () => await (await request.get("/api/v1/project-lab/projects")).json() as Array<{ id: string; name: string }>;
  let projects = await list();
  if (projects.length === 0) {
    mkdirSync(join(e2eInstanceConfig().codedevDir, "e2e-project"), { recursive: true });
    projects = await list();
  }
  return projects;
}
