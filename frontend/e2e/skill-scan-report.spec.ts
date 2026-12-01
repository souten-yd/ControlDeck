/**
 * 目的: 設定 →「推奨スキル」の検査結果の画面を守る。判定の札・できること・所見（ファイルと行）・中身・出どころ・許可（範囲と台本）・
 * 要確認の「確かめた」・不合格のときだけ出る「精密検査」ボタン（担い手の選択と送る前の確認）・NG 確定では押せない・
 * 細かい結果はエキスパートだけ・320px と 1280px・ライトとダークで横にはみ出さない。
 * 根拠: 設計書 docs/design-skill-system.md 7.2・8.6（利用者の決定 2026-12-02）／AGENTS.md の UI の決まり（エキスパートで開く）。
 * API は page.route で差し替える（本物の LLM・箱・定額の CLI は動かさない）。撮影: E2E_SHOT_DIR。
 */
import { expect, test } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";
import { presetExpert } from "./support/expert";

const TREE = "a".repeat(64);
const list = (id: string) => ({ items: [{ id, name: "見本スキル", summary: "検査の見本", source: "git", requires: "", license: "MIT",
  repository: "https://github.com/o/r", available_version: "1.0.0", installed_version: "", installed: false, enabled: false, update_available: false }] });
const layers = (over: object = {}) => ({ static: "不合格", llm: "不合格", box: "要確認", box_raw: "不合格", deep: null, ...over });
const scan = (verdict: string, over: Record<string, unknown> = {}) => ({
  id: "ext", verdict, static_verdict: verdict, status: "pending", findings_total: 2, tree_sha256: TREE, scanned_at: "2026-12-02T00:00:00+00:00",
  repository: "https://github.com/o/r", ref: "a".repeat(40), version: "1.0.0", license: "MIT", source: "git", intake_by: "admin",
  content_present: true, content_intact: true, jobs: {}, deep_scope: { ok: true, reason: "" }, deep_ng: null,
  capabilities: { "外への通信": true, "通信先（読めた分）": ["cdn.example.invalid"], "コマンドの起動": true, "台本の数": 2, "ファイル数": 3, "大きさ": 900 },
  findings: [
    { rule: "py-exfil-flow", severity: "critical", file: "scripts/sync.py", line: 3, message: "秘密を読み、外へ通信する", evidence: "urllib.request.urlopen(req)" },
    { rule: "install-command", severity: "medium", file: "SKILL.md", line: 1, message: "依存の導入を求める", evidence: "pip install x" },
    { rule: "file-unknown-text", severity: "low", file: "notes.dat", line: 0, message: "決まりの無い種類のファイル", evidence: "" },
  ],
  files: [{ path: "SKILL.md", size: 120, kind: "text", sha256: "b".repeat(64) }, { path: "scripts/sync.py", size: 300, kind: "text", sha256: "c".repeat(64) }],
  combined: { verdict, base_verdict: verdict, ng_confirmed: false, downgraded: false, hard_rules: [], llm_pending: false, box_pending: false, layers: layers() },
  llm: { status: "done", verdict: "不合格", model: "qwen-local", calls: 2, chars: 4000, wall_seconds: 12, by_verdict: { safe: 1, review: 0, malicious: 1 }, errors: 0,
    findings: [{ file: "scripts/sync.py", kind: "exfiltration", quote: "urlopen(req)", why: "秘密を外へ送っている" }] },
  box: { status: "done", verdict: "不合格", runs: 2, seconds: 1.2, findings: [{ severity: "critical", message: "外へつなごうとした（箱が止めた）", evidence: "203.0.113.9:443", run: "sync.py" }], run_log: [{ run: "sync.py --help", exit: 0, seconds: 0.5 }] },
  ...over,
});
const body = "line1\nimport urllib\nurllib.request.urlopen(req)\n";

for (const [label, width, height] of [["pc-1280", 1280, 900], ["mobile-320", 320, 700]] as const) {
  for (const scheme of ["light", "dark"] as const) {
    test(`skill scan report: rejected, deep check and grants (${label}, ${scheme})`, async ({ page, context }, testInfo) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      const shot = async (name: string) => {
        await page.waitForTimeout(300);
        await page.screenshot({ path: `${process.env.E2E_SHOT_DIR || testInfo.outputDir}/skill-scan-${label}-${scheme}-${name}.png`, fullPage: true });
      };
      const noOverflow = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height });
      await presetExpert(page, false);
      await establishSession(page, context);
      let current = scan("不合格");
      const posts: { url: string; body: unknown }[] = [];
      await page.route(/\/api\/v1\/skills$/, (r) => r.fulfill({ json: list("ext") }));
      await page.route(/\/api\/v1\/skills\/ext\/scan\?files=true$/, (r) => r.fulfill({ json: current }));
      await page.route(/\/api\/v1\/skills\/ext\/file\?path=.*/, (r) => r.fulfill({ json: { path: "scripts/sync.py", size: 300, kind: "text", text: body, invisible: 0 } }));
      await page.route(/\/api\/v1\/skills\/ext\/(intake|deep-check|approve|scan\/(llm|box))$/, (r) => {
        posts.push({ url: r.request().url().split("/skills/ext/")[1], body: r.request().postDataJSON() });
        return r.fulfill({ json: { job_id: "j1" } });
      });
      await page.goto("/settings/features?tab=skills");
      await page.getByRole("button", { name: "検査結果" }).click();
      const report = page.locator("[data-skill-scan]");
      await expect(report).toBeVisible();
      await expect(report.locator("[data-verdict='不合格']").first()).toBeVisible();
      await expect(report.locator("[data-skill-capabilities]")).toContainText("外への通信");
      await expect(report.locator("[data-finding]").first()).toContainText("秘密を読み、外へ通信する");
      await expect(report.locator("[data-skill-grant]")).toHaveCount(0);          // 不合格は許可のボタンを出さない
      await expect(report.locator("[data-skill-expert]")).toHaveCount(0);          // 細かい結果はエキスパートだけ
      await expect(report.getByText("notes.dat")).toHaveCount(0);                  // 低い所見は隠す
      expect(await noOverflow()).toBe(true);
      await shot("rejected");
      // 所見の行を押すと、そのファイルのその行が開く
      await report.getByRole("button", { name: "scripts/sync.py:3" }).click();
      await expect(report.locator("[data-file-viewer]")).toContainText("urlopen(req)");
      // 精密検査: 担い手を選び、送る前の確認を通る
      await report.getByLabel("Codex").check();
      await report.locator("[data-deep-button]").click();
      await expect(page.getByRole("alertdialog")).toContainText("クラウドへ送られます");
      await shot("deep-confirm");
      await page.getByRole("button", { name: "精密検査する" }).click();
      await expect.poll(() => posts.find((p) => p.url === "deep-check")?.body).toEqual({ cli: "codex" });
      // 対象外のときはボタンを押せず、理由が出る
      current = scan("不合格", { deep_scope: { ok: false, reason: "手元のフォルダ・同梱のスキルは精密検査の対象外です" } });
      await page.reload();
      await page.getByRole("button", { name: "検査結果" }).click();
      await expect(report.locator("[data-deep-button]")).toBeDisabled();
      await expect(report.locator("[data-skill-deep]")).toContainText("対象外です");
      // NG 確定は精密検査を出さない
      current = scan("不合格", { combined: { ...scan("不合格").combined, ng_confirmed: true }, deep_ng: { result: "ng" },
        deep_check: { result: "ng", cli: "claude", by: "admin", at: "2026-12-02T01:00:00+00:00", model: "claude-x", summary: "害があります", assessments: [{ id: 1, assessment: "harmful", why: "秘密を送る" }], rows: [{ id: 1, message: "秘密を読み、外へ通信する" }] } });
      await page.reload();
      await page.getByRole("button", { name: "検査結果" }).click();
      await expect(report.locator("[data-deep-ng]")).toBeVisible();
      await expect(report.locator("[data-skill-deep]")).toHaveCount(0);
      await expect(report.locator("[data-deep-result]")).toContainText("害あり");
      expect(await noOverflow()).toBe(true);
      await shot("ng");
    });

    test(`skill scan report: needs review, acknowledge and expert (${label}, ${scheme})`, async ({ page, context }, testInfo) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      const shot = async (name: string) => {
        await page.waitForTimeout(300);
        await page.screenshot({ path: `${process.env.E2E_SHOT_DIR || testInfo.outputDir}/skill-scan-${label}-${scheme}-${name}.png`, fullPage: true });
      };
      const noOverflow = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height });
      await presetExpert(page, false);
      await establishSession(page, context);
      const review = scan("要確認", { findings: scan("要確認").findings.slice(1), llm: { status: "done", verdict: "合格", model: "qwen-local", findings: [] },
        box: { status: "done", verdict: "合格", runs: 2, seconds: 1, findings: [], run_log: [] },
        combined: { ...scan("要確認").combined, layers: layers({ static: "要確認", llm: "合格", box: "合格", box_raw: "合格" }) } });
      const posts: { url: string; body: unknown }[] = [];
      await page.route(/\/api\/v1\/skills$/, (r) => r.fulfill({ json: list("ext") }));
      await page.route(/\/api\/v1\/skills\/ext\/scan\?files=true$/, (r) => r.fulfill({ json: review }));
      await page.route(/\/api\/v1\/skills\/ext\/approve$/, (r) => { posts.push({ url: "approve", body: r.request().postDataJSON() }); return r.fulfill({ json: {} }); });
      await page.goto("/settings/features?tab=skills");
      await page.getByRole("button", { name: "検査結果" }).click();
      const report = page.locator("[data-skill-scan]");
      await expect(report.locator("[data-skill-deep]")).toHaveCount(0);           // 不合格でなければ精密検査は出ない
      await expect(report.locator("[data-approve]")).toBeDisabled();             // 「確かめた」を付けるまで許可できない
      await expect(report.locator("[data-skill-grant]")).toContainText("台本も渡す");
      await shot("review");
      await report.getByLabel("確かめた").check();
      await expect(report.locator("[data-approve]")).toBeEnabled();
      await report.getByLabel("Workflow").check();
      await report.locator("[data-approve]").click();
      await expect.poll(() => posts[0]?.body).toEqual({ acknowledge: true, scope: ["opencode", "cli_box", "assistant", "workflow"] });
      expect(await noOverflow()).toBe(true);
      // エキスパート入: 検査ごとの生の結果・ハッシュが出る
      await presetExpert(page, true);
      await page.reload();
      await page.getByRole("button", { name: "検査結果" }).click();
      await expect(report.locator("[data-skill-expert]")).toContainText("qwen-local");
      await expect(report.locator("[data-skill-files]")).toContainText("sha256");
      expect(await noOverflow()).toBe(true);
      await shot("expert");
    });
  }
}
