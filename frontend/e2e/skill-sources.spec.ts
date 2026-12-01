/**
 * 目的: 設定 →「スキル」の「追加」（GitHub の URL・ライブラリ・手元のフォルダ）と「更新を確かめる」・更新の差分の画面を守る。
 * - URL を調べる → 中のスキルの一覧（commit に固定した表示）→ 取り込む（commit・パスを送る）→ 検査結果の画面が自動で開く。
 * - ライブラリは既定 2 つ・名前で絞れる・足し引きと読み直しはエキスパートだけ。手元のフォルダは確かめてから取り込む。
 * - 「更新を確かめる」は押したときだけ問い合わせる。更新ありの行に「更新を検査」が出て、検査結果の画面の先頭に差分
 *   （足した・消した・変わった行）と「差分の中」の所見が出る。前の版へ戻すはエキスパートだけ。
 * - 320px と 1280px・ライトとダークで横にはみ出さない。
 * 根拠: 設計書 docs/design-skill-system.md 7.1・7.3・段 3 ／ AGENTS.md の UI の決まり（エキスパートで開く）。
 * API は page.route で差し替える（GitHub へは出ない）。撮影: E2E_SHOT_DIR。
 */
import { expect, test, type Page } from "@playwright/test";
import { establishSession, hasSession } from "./support/session";
import { presetExpert } from "./support/expert";

const COMMIT = "a".repeat(40);
const NEW = "b".repeat(40);
const TREE = "c".repeat(64);
const item = (over: Record<string, unknown> = {}) => ({
  id: "demo", name: "demo", summary: "Demo skill for tests", source: "git", requires: "", license: "MIT", repository: "https://github.com/o/r",
  available_version: COMMIT.slice(0, 12), installed_version: "", installed: false, enabled: false, update_available: false, custom: true,
  candidate: null, previous: null, installed_ref: "", origin_path: "", ...over });
const papercraft = item({ id: "papercraft", name: "Papercraft", custom: false, repository: "https://github.com/xikhar/papercraft", available_version: "0.7.0",
  summary: "紙細工の見た目で作る手順" });
const scan = (over: Record<string, unknown> = {}) => ({
  id: "demo", verdict: "合格", static_verdict: "合格", status: "pending", findings_total: 1, tree_sha256: TREE, scanned_at: "2026-12-02T00:00:00+00:00",
  repository: "https://github.com/o/r", ref: NEW, version: NEW.slice(0, 12), license: "MIT", source: "git", intake_by: "admin",
  content_present: true, content_intact: true, jobs: {}, deep_scope: { ok: true, reason: "" }, deep_ng: null, capabilities: {},
  findings: [{ rule: "install-command", severity: "medium", file: "demo/new.md", line: 1, message: "依存の導入を求める", evidence: "pip install x" }],
  files: [{ path: "demo/SKILL.md", size: 100, kind: "text", sha256: "d".repeat(64) }, { path: "demo/new.md", size: 20, kind: "text", sha256: "e".repeat(64) }],
  combined: { verdict: "合格", base_verdict: "合格", ng_confirmed: false, downgraded: false, hard_rules: [], llm_pending: false, box_pending: false,
    layers: { static: "合格", llm: "合格", box: null, box_raw: null, deep: null } },
  llm: { status: "done", verdict: "合格", model: "qwen-local", findings: [] },
  update_from: { version: COMMIT.slice(0, 12), ref: COMMIT }, diff_available: true, custom: true, ...over });
const diff = {
  from: { version: COMMIT.slice(0, 12), ref: COMMIT }, to: { version: NEW.slice(0, 12), ref: NEW },
  added: [{ path: "demo/new.md", kind: "text", size: 20, head: ["pip install x"] }], removed: [{ path: "demo/old.md", kind: "text", size: 10 }],
  changed: [{ path: "demo/SKILL.md", kind: "text", size_before: 90, size_after: 100, added_lines: 1, removed_lines: 1, hunks: ["@@ -1 +1 @@", "-Use it.", "+Use it twice."] }],
  unchanged: 3, changed_paths: ["demo/SKILL.md", "demo/new.md"] };
const found = { repository: "https://github.com/o/r", commit: COMMIT, ref_name: "main", note: "",
  skills: [{ path: "skills/demo", name: "demo", addable: true }, { path: "skills/other-tool", name: "other-tool", addable: true }] };

async function mock(page: Page, state: { list: unknown[]; posts: { url: string; body: unknown }[] }) {
  await page.route(/\/api\/v1\/skills$/, (r) => r.fulfill({ json: { items: state.list } }));
  await page.route(/\/api\/v1\/skills\/sources\/github$/, (r) => { state.posts.push({ url: "github", body: r.request().postDataJSON() }); return r.fulfill({ json: found }); });
  await page.route(/\/api\/v1\/skills\/sources\/folder$/, (r) => { state.posts.push({ url: "folder", body: r.request().postDataJSON() });
    return r.fulfill({ json: { path: "/home/u/work/mine", name: "mine", id: "mine", fingerprint: "local-0123456789ab" } }); });
  await page.route(/\/api\/v1\/skills\/libraries$/, (r) => r.fulfill({ json: { items: ["anthropics/skills", "obra/superpowers"], defaults: [] } }));
  await page.route(/\/api\/v1\/skills\/libraries\/[^/]+\/[^/?]+(\?.*)?$/, (r) => r.fulfill({ json: { ...found, fetched_at: 1764650000, cached: true } }));
  await page.route(/\/api\/v1\/skills\/custom$/, (r) => { state.posts.push({ url: "custom", body: r.request().postDataJSON() });
    state.list = [...state.list, item()];          // 足した後は一覧に出る（画面は一覧を読み直して検査結果を開く）
    return r.fulfill({ json: item() }); });
  await page.route(/\/api\/v1\/skills\/check-updates$/, (r) => { state.posts.push({ url: "check-updates", body: null });
    return r.fulfill({ json: { items: [{ id: "demo", state: "update", message: "新しい版があります" }] } }); });
  await page.route(/\/api\/v1\/skills\/demo\/(intake|scan\/llm|scan\/box|rollback)$/, (r) => { state.posts.push({ url: r.request().url().split("/skills/demo/")[1], body: null }); return r.fulfill({ json: item() }); });
  await page.route(/\/api\/v1\/skills\/demo\/scan\?files=true$/, (r) => r.fulfill({ json: scan() }));
  await page.route(/\/api\/v1\/skills\/demo\/diff$/, (r) => r.fulfill({ json: diff }));
  await page.route(/\/api\/v1\/skills\/demo\/file\?path=.*/, (r) => r.fulfill({ json: { path: "demo/new.md", size: 20, kind: "text", text: "pip install x\n", invisible: 0 } }));
}

for (const [label, width, height] of [["pc-1280", 1280, 900], ["mobile-320", 320, 700]] as const) {
  for (const scheme of ["light", "dark"] as const) {
    const setup = async (page: Page, context: Parameters<typeof establishSession>[1], expert = false) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height });
      await presetExpert(page, expert);
      await establishSession(page, context);
    };
    const shotter = (page: Page, testInfo: { outputDir: string }) => async (name: string) => {
      await page.waitForTimeout(300);
      await page.screenshot({ path: `${process.env.E2E_SHOT_DIR || testInfo.outputDir}/skill-sources-${label}-${scheme}-${name}.png`, fullPage: true });
    };
    const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);

    test(`skill sources: add from URL, library and folder (${label}, ${scheme})`, async ({ page, context }, testInfo) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      const shot = shotter(page, testInfo);
      await setup(page, context);
      const state = { list: [papercraft], posts: [] as { url: string; body: unknown }[] };
      await mock(page, state);
      await page.goto("/settings/features?tab=skills");
      await expect(page.locator("[data-skill-id='papercraft']")).toContainText("Papercraft");
      await expect(page.locator("[data-skill-id='papercraft'] [data-skill-inspect]")).toBeVisible();       // 推奨の目録: 導入は押して始める
      await page.locator("[data-skill-add-open]").click();
      const panel = page.locator("[data-skill-add]");
      await expect(panel).toBeVisible();
      // URL
      await panel.getByLabel("GitHub の URL").fill("https://github.com/o/r/tree/main/skills");
      await panel.getByRole("button", { name: "中のスキルを探す" }).click();
      await expect(panel.locator("[data-add-found]")).toContainText(`commit ${COMMIT.slice(0, 12)} に固定`);
      expect(await noOverflow(page)).toBe(true);
      await shot("url");
      // ライブラリ（細かい操作はエキスパートの中）
      await panel.locator("[data-add-tab='library']").click();
      await expect(panel.locator("[data-library]")).toHaveCount(2);
      await expect(panel.locator("[data-library-expert]")).toHaveCount(0);
      await expect(panel.locator("[data-expert-hint]")).toBeVisible();
      await panel.getByLabel("名前で絞る").fill("other");
      await expect(panel.locator("[data-add-pick]")).toHaveCount(1);
      expect(await noOverflow(page)).toBe(true);
      await shot("library");
      // フォルダ
      await panel.locator("[data-add-tab='folder']").click();
      await panel.getByLabel("フォルダのパス").fill("/home/u/work/mine");
      await panel.getByRole("button", { name: "フォルダを確かめる" }).click();
      await expect(panel.locator("[data-add-folder]")).toContainText("local-0123456789ab");
      await shot("folder");
      // 取り込む → commit とパスを送り、検査結果の画面が自動で開いて取り込みが始まる
      await panel.locator("[data-add-tab='url']").click();
      await panel.getByLabel("GitHub の URL").fill("https://github.com/o/r");
      await panel.getByRole("button", { name: "中のスキルを探す" }).click();
      await panel.locator("[data-add-pick]").first().click();
      await expect.poll(() => state.posts.find((p) => p.url === "custom")?.body).toEqual(
        { source: "github", repository: "https://github.com/o/r", ref: COMMIT, path: "skills/demo" });
      await expect(page.locator("[data-skill-scan]")).toBeVisible();
      expect(await noOverflow(page)).toBe(true);
    });

    test(`skill sources: check updates, diff and rollback is expert-only (${label}, ${scheme})`, async ({ page, context }, testInfo) => {
      test.skip(!hasSession(), "ログイン情報がありません");
      const shot = shotter(page, testInfo);
      await setup(page, context);
      const updated = item({ installed: true, enabled: true, installed_version: COMMIT.slice(0, 12), installed_ref: COMMIT, update_available: true,
        candidate: { ref: NEW, version: NEW.slice(0, 12) }, previous: { version: "0123456789ab", ref: "9".repeat(40) }, scan: { verdict: "合格" } });
      const state = { list: [updated], posts: [] as { url: string; body: unknown }[] };
      await mock(page, state);
      await page.goto("/settings/features?tab=skills");
      const row = page.locator("[data-skill-id='demo']");
      await expect(row).toContainText("更新あり");
      await expect(row).toContainText(`新しい版 ${NEW.slice(0, 12)}`);
      await expect(row.locator("[data-skill-rollback]")).toHaveCount(0);            // 前の版へ戻すはエキスパートだけ
      await page.locator("[data-skill-check-updates]").click();
      await expect.poll(() => state.posts.some((p) => p.url === "check-updates")).toBe(true);
      await row.locator("[data-skill-update-inspect]").click();
      const diffCard = page.locator("[data-skill-diff]");
      await expect(diffCard).toContainText("更新の差分");
      await expect(diffCard.locator("[data-diff-summary]")).toContainText("足した 1 · 消した 1 · 変わった 1 · 変わらない 3");
      await expect(diffCard).toContainText("+Use it twice.");
      await expect(page.locator("[data-in-diff]").first()).toBeVisible();           // 差分の中の所見が上に出る
      await expect(page.locator("[data-skill-grant]")).toContainText("台本も渡す");   // 許可をやり直す
      expect(await noOverflow(page)).toBe(true);
      await shot("diff");
      // エキスパート入: 前の版へ戻す・commit
      await presetExpert(page, true);
      await page.reload();
      await expect(row.locator("[data-skill-rollback]")).toContainText("前の版へ戻す");
      await row.locator("[data-skill-rollback]").click();
      await expect.poll(() => state.posts.some((p) => p.url === "rollback")).toBe(true);
      await expect(row).toContainText(`commit ${COMMIT.slice(0, 12)}`);
      expect(await noOverflow(page)).toBe(true);
      await shot("expert");
    });
  }
}
