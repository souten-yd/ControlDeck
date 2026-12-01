import type { Page } from "@playwright/test";

/** ホームの要約（`GET /api/v1/home/summary`）を、ホームの作り直し 段 2 より前の個別の API の返事から組み立てて返す橋。
 *
 *  段 2 より前のホームの E2E は `page.route` で個別の API（/home-notices・/models/llama/capacity・/models/cloud-summary・
 *  /news/items・/news/digests など）を模擬していた。ホームのデータ源は要約へ移ったので、その模擬をそのまま使えるよう、
 *  要約の要求のたびにページの中から個別の API を呼び（模擬があれば模擬、無ければ検証用インスタンスの実体）、要約の形へ詰める。
 *  各 spec の模擬と判定は変えない。要約そのものの実体（区画・ETag・権限）は backend の試験と home-summary-calls.spec.ts が確かめる。
 *  ニュースの件数は本物の要約（4 件）ではなく、模擬の返事の先頭 10 件（カードが出せる上限）までをそのまま渡す。 */
export async function bridgeHomeSummary(page: Page): Promise<void> {
  await page.route(/\/api\/v1\/home\/summary$/, async (route) => {
    // ページが遷移している最中の要求（もう無い文書からの要求）は、中から呼べないので捨てる
    const sections = await page.evaluate(async () => {
      const get = async (path: string) => {
        try {
          const res = await fetch(`/api/v1${path}`, { credentials: "same-origin", headers: { "X-Requested-With": "ControlDeck" } });
          return res.ok ? await res.json() : null;
        } catch { return null; }
      };
      const [notices, apps, capacity, cloudState, jobs, news, digests, overview] = await Promise.all([
        get("/home-notices"), get("/apps"), get("/models/llama/capacity"), get("/models/cloud"),
        get("/jobs?kind=addon.agent_tool.&limit=20"), get("/news/items?view=recommended&limit=24"), get("/news/digests"),
        get("/system/overview"),
      ]);
      const out: Record<string, unknown> = {};
      if (notices) out.attention = notices;
      if (Array.isArray(apps)) {
        const items = apps.map((a: any) => ({ id: a.id, name: a.name, application_type: a.application_type, status: a.runtime?.status,
          web_port: a.web_port, url: a.url, started_at: a.runtime?.started_at ?? null, listening_ports: [], icon_path: null, updated_at: 0 }));
        out.apps = { total: items.length, running: items.filter((i: any) => i.status === "RUNNING").length,
          failed: items.filter((i: any) => i.status === "FAILED").length, items };
      }
      if (capacity) out.runtimes = capacity;
      const openrouter = cloudState?.providers?.find((p: any) => p.id === "openrouter");
      if (openrouter?.configured && openrouter.enabled) {
        const [summary, account] = await Promise.all([get("/models/cloud-summary"), get("/models/cloud/openrouter/account")]);
        if (summary) out.cloud = { ...summary, account: account?.supported ? account : null };
      }
      if (Array.isArray(jobs)) out.jobs = { items: jobs, running: jobs.filter((j: any) => ["queued", "running"].includes(j.status)).length };
      if (news && digests) out.news = { digests: digests.latest, items: news.items.filter((i: any) => !i.state?.hide).slice(0, 10) };
      if (overview?.host?.uptime_seconds != null) out.host = { boot_time: Math.floor(Date.now() / 1000 - overview.host.uptime_seconds) };
      return out;
    }).catch(() => null);
    if (!sections) return route.abort().catch(() => undefined);
    const busy = Boolean((sections.jobs as any)?.running) || ((sections.runtimes as any)?.endpoints ?? []).some((e: any) => Number(e.busy) > 0);
    await route.fulfill({ json: { busy, sections } }).catch(() => undefined);
  });
}
