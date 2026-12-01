import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

/**
 * 設定を変えた使い捨ての検証用インスタンスを、spec の中で別に起こす。
 *
 * `./deck.sh e2e` の共通のインスタンスは既定の設定（TOTP は任意など）で動く。設定ファイルだけで決まる方針
 * （例: security.totp_requirement）を確かめる spec は、その方針のサーバーが要る。共通のインスタンスを書き換えると
 * 他の spec に響くので、同じ作り方（CONTROL_DECK_ISOLATED=1・使い捨ての data・別ポート）でもう 1 つ起こして、終わりに落とす。
 * 本番の設定・data には触れない（CONTROL_DECK_CONFIG は自前の一時ファイル、CONTROL_DECK_DB_URL は外す）。
 */
export interface IsolatedServer {
  url: string;
  username: string;
  password: string;
  stop: () => Promise<void>;
}

const repoRoot = fileURLToPath(new URL("../../../", import.meta.url));

function freePort(): Promise<number> {
  return new Promise((resolvePort, reject) => {
    const server = createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address() as { port: number };
      server.close(() => resolvePort(port));
    });
  });
}

export async function startIsolatedServer(extraConfig = ""): Promise<IsolatedServer> {
  const python = process.env.CONTROL_DECK_E2E_PYTHON ?? join(repoRoot, ".venv", "bin", "python");
  const work = mkdtempSync(join(tmpdir(), "control-deck-e2e-extra."));
  const port = await freePort();
  writeFileSync(join(work, "config.yaml"), [
    "server:", "  host: 127.0.0.1", `  port: ${port}`,
    `data_dir: ${work}/data`, `codedev_dir: ${work}/CodeDEV`, `git_apps_dir: ${work}/apps`,
    extraConfig,
  ].join("\n"));
  const env: NodeJS.ProcessEnv = { ...process.env, CONTROL_DECK_CONFIG: join(work, "config.yaml"), CONTROL_DECK_ISOLATED: "1" };
  delete env.CONTROL_DECK_DB_URL;
  const username = "e2e-policy-admin";
  const password = `Pw-${Math.random().toString(36).slice(2)}-${Date.now()}`;
  const backend = join(repoRoot, "backend");
  const child: ChildProcess = spawn(python, ["-m", "app.server"], { cwd: backend, env, stdio: "ignore" });
  const url = `http://127.0.0.1:${port}`;
  const cleanup = async () => {
    child.kill("SIGTERM");
    await new Promise((done) => { child.once("exit", done); setTimeout(() => { child.kill("SIGKILL"); done(null); }, 5_000); });
    rmSync(work, { recursive: true, force: true });
  };
  try {
    const deadline = Date.now() + 60_000;
    for (;;) {
      if (child.exitCode !== null) throw new Error("検証用の追加インスタンスが起動しませんでした");
      if (await fetch(`${url}/api/v1/health`).then((r) => r.ok).catch(() => false)) break;
      if (Date.now() > deadline) throw new Error("検証用の追加インスタンスの起動が間に合いませんでした");
      await new Promise((r) => setTimeout(r, 500));
    }
    const created = spawnSync(python, ["-m", "app.cli", "create-admin", username, "--password-stdin"], { cwd: backend, env, input: `${password}\n` });
    if (created.status !== 0) throw new Error("検証用の管理者を作れませんでした");
  } catch (error) {
    await cleanup();
    throw error;
  }
  return { url, username, password, stop: cleanup };
}
