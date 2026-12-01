import { memo, useEffect, useMemo, type CSSProperties } from "react";
import { Link } from "react-router-dom";
import {
  DEFAULT_PREFS, KIND_STYLE, LEGACY_DESIGNS, relativeTime, useDigests, useNewsAction, useNewsChannels, useNewsItems, useNewsPrefs, useNewsSettings,
  type Digest, type DigestsResponse, type NewsItem,
} from "../../api/news";
import { Marquee } from "../../components/Marquee";
import { countRender, homeLegacy } from "../../lib/debugFlags";
import { selectNews, useHomeSummary } from "../../api/homeSummary";
import { Skeleton } from "../../components/ui";
import { Media } from "./NewsCard";
import { ArticleLink } from "./ArticleLink";
import { chNo, newsRootProps } from "./newsTheme";
import "../../styles/news.css";


/** 今日の日付（YYYY-MM-DD・利用者の端末の時刻）。日刊のまとめの day と比べる。 */
const dayString = (offset = 0) => { const d = new Date(); d.setDate(d.getDate() + offset); return d.toLocaleDateString("en-CA"); };
const today = () => dayString(0);

const clean = (line: string) => line.replace(/^[-・*]\s*/, "").replace(/\s*\[\d{1,3}\]/g, "").trim();
const TOP3 = /^#{1,4}\s*今日の\s*3\s*行/;

/** まとめの本文の概要の行。「## 今日の 3 行」があればその箇条書き（最大 4 行）、無ければ（古い形）最初の見出しでない 3 行。 */
export function digestLines(body: string): string[] {
  const rows = body.split("\n").map((l) => l.trim());
  const at = rows.findIndex((l) => TOP3.test(l));
  let picked: string[];
  if (at >= 0) {
    const rest = rows.slice(at + 1);
    const end = rest.findIndex((l) => l.startsWith("#"));
    picked = (end < 0 ? rest : rest.slice(0, end)).filter(Boolean);
  } else {
    picked = rows.filter((l) => l && !l.startsWith("#")).slice(0, 3);
  }
  return picked.map(clean).filter(Boolean).slice(0, 4);
}

export interface DigestSummary { label: string; lines: string[]; day: string }

/** 今日の日刊のまとめ、無ければ昨日の日刊のまとめの概要。どちらも作れていない（本文が空・見出しの一覧だけ）なら null。 */
export function digestSummary(digests: (Digest | null | undefined)[], day = today(), yesterday = dayString(-1)): DigestSummary | null {
  const daily = digests.filter((d): d is Digest => !!d && d.period === "daily" && !!d.body && !d.fallback);
  for (const [want, label] of [[day, "今朝のまとめ"], [yesterday, "昨日のまとめ"]] as const) {
    const found = daily.find((d) => d.day === want);
    const lines = found ? digestLines(found.body) : [];
    if (found && lines.length) return { label, lines, day: want };
  }
  return null;
}

const QUERY = { view: "recommended", kinds: "", q: "", date: "", topic: "", source: "" } as const;

/** ホームのニュースのデータ源: 要約の news 区画（おすすめの上位 4 件と日刊のまとめ）。?home=legacy の端末だけ旧い
 *  /news/items・/news/digests・/news/settings（1 リリース後に消す）。チャンネル・好み（表示の設定）は要約に無いので今までどおり。 */
function useHomeNews(feedMinutes = 0): { items: NewsItem[] | undefined; digests: DigestsResponse | undefined; isLoading: boolean; isError: boolean } {
  const legacy = homeLegacy();
  const summary = useHomeSummary(selectNews);
  const legacyItems = useNewsItems({ ...QUERY }, legacy, feedMinutes);
  const legacyDigests = useDigests(legacy);
  const digests = useMemo(
    () => (summary.data ? { latest: summary.data.digests, digests: [] } as DigestsResponse : undefined), [summary.data]);
  if (legacy) {
    return { items: legacyItems.data?.pages[0]?.items, digests: legacyDigests.data, isLoading: legacyItems.isLoading, isError: legacyItems.isError };
  }
  // data が null は、権限・不具合でこの区画が作れなかったとき（旧い取得の isError と同じく、カードを出さない）
  return { items: summary.data?.items, digests, isLoading: summary.isLoading, isError: summary.isError || summary.data === null };
}

const hostOf = (url: string | null) => { try { return url ? new URL(url).hostname.replace(/^www\./, "") : ""; } catch { return ""; } };

/** テロップだけの部品。自分でニュース・まとめを読み、流す文字が変わったときだけ Marquee へ新しい項目を渡す。
 *  ホームの 3 秒ごとの更新・カードの他の部分（記事の行・画像）の描き直しとは切り離してある（カードは中の部品を描き直さない）。
 *  データの取り直しはニュースの設定の間隔（既定 15 分）・ニュースの操作のときだけ。3 秒ごとには取らない。 */
export const NewsTelop = memo(function NewsTelop() {
  useEffect(() => countRender("NewsTelop"));
  // 取り直しの間隔はカード本体が持つ（同じ query を見る）。ここでは取り直しの時計を持たない
  const { items, digests } = useHomeNews();
  const summary = useMemo(() => digestSummary([digests?.latest.daily, ...(digests?.digests ?? [])]), [digests]);
  // テロップに流す項目の配列（共通の Marquee 部品へつなぐ形）: まとめの各行、無ければ新しい見出しの上位数件
  // 依存は読み直しで毎回新しくなる配列ではなく「文字」（同じ文字なら同じ配列を返し、Marquee の項目を作り直さない）
  const text = summary ? summary.lines.join("\n") : (items ?? []).filter((i) => !i.state.hide).slice(0, 5).map((i) => i.title).join("\n");
  const telopItems = useMemo(() => (text ? text.split("\n") : []).map((t, n) => ({ key: `${n}:${t}`, node: t })), [text]);
  if (telopItems.length === 0) return null;
  return (
    <div className="nw-ticker nwh-telop" data-testid="home-telop" role="group" aria-label="テロップ">
      <span className="nw-ticker-label">NEWS</span>
      {/* 流す項目は配列。複数なら 1 件ずつ流して縦にめくり、1 件ならそれを流し続ける（共通の Marquee）。ニュースの「動きを減らす」は CSS（data-reduce）で流れを止めて省略表示にする */}
      <Marquee className="min-w-0 flex-1 text-[.85rem]" items={telopItems} />
    </div>
  );
});

/** ホームの小さなニュースのカード: 今朝のまとめ・おすすめの 1 位（画像つき）・残りの見出し。見た目はニュースのページの表示のデザインに合わせる。 */
function NewsHomeCardBase() {
  const feedMinutes = useNewsSettings(homeLegacy()).data?.settings.feed_refresh_minutes ?? 0;      // 設定「ホームのフィードの更新の間隔」（旧い取得だけ。要約は 15 秒の取り直しに含まれる）
  const { items: fetched, digests, isLoading, isError } = useHomeNews(feedMinutes);
  const prefs = useNewsPrefs().data ?? DEFAULT_PREFS;
  const channels = useNewsChannels().data?.channels ?? [];
  const act = useNewsAction();
  const shown = Math.min(10, Math.max(1, prefs.display.home_items ?? 5));       // 設定 → ニュース → 表示「ホームに出す記事の数」
  const all = (fetched ?? []).filter((i) => !i.state.hide);
  const items = all.slice(0, shown);
  const design = LEGACY_DESIGNS[prefs.display.design] ?? prefs.display.design;
  const summary = useMemo(() => digestSummary([digests?.latest.daily, ...(digests?.digests ?? [])]), [digests]);
  if (isError) return null;

  const channelOf = (item: NewsItem) => {
    const index = channels.findIndex((c) => c.id === item.channel);
    return index < 0 ? null : { ...channels[index], number: index + 1 };
  };
  const style = (item: NewsItem) => { const c = channelOf(item); return c ? ({ "--ch": c.color } as CSSProperties) : undefined; };
  const title = (item: NewsItem) => <ArticleLink item={item} onOpen={() => act.mutate({ id: item.id, action: "open" })}>{item.title}</ArticleLink>;
  const meta = (item: NewsItem) => {
    const c = channelOf(item);
    const kind = KIND_STYLE[item.kind] ?? KIND_STYLE.news;
    return (
      <p className="card-meta" style={{ margin: 0 }}>
        {c ? <span className="nwd-tag">{chNo(c.number)} {c.name}</span> : <span>{kind.icon} {kind.label}</span>}
        <span className="src">{item.source}</span>
        <span style={{ whiteSpace: "nowrap" }}>{relativeTime(item.published_at)}</span>
      </p>
    );
  };

  const [first, ...rest] = items;
  return (
    <section aria-labelledby="home-news" data-news-home-card {...newsRootProps(prefs.display)} className="nw nwh">
      <div className="nwh-head">
        <h2 id="home-news" className="nw-head nwh-title">ニュース</h2>
        <Link to="/news" className="nwh-open">ニュースを開く</Link>
      </div>
      <NewsTelop />
      {summary && (
        <Link to="/news" className="nwh-digest" data-testid="home-digest" aria-label={`${summary.label}: ${summary.lines.join(" ")}`}>
          <span className="nw-badge">{summary.label}</span>
          <span className="nwh-digest-text">{summary.lines.join(" ・ ")}</span>
        </Link>
      )}
      {isLoading ? <Skeleton className="h-24" /> : items.length === 0 ? (
        <p className="text-xs nw-muted" style={{ margin: 0 }}>まだ記事がありません。ニュースのページで取得できます。</p>
      ) : design === "text" ? (
        <ol className="nwx-list" data-testid="home-rows">
          {items.map((item, n) => (
            <li key={item.id} className="nwx-row" style={style(item)}>
              <span className="nwx-rank">{n + 1}.</span>
              <div className="nwx-body">
                <p className="nwx-title">{title(item)} <span className="nwx-host">{hostOf(item.url) && `(${hostOf(item.url)})`}</span></p>
                <p className="nwx-meta">
                  {channelOf(item) && <span className="nwx-ch">{channelOf(item)!.name}</span>}
                  <span>{item.source}</span><span>{relativeTime(item.published_at)}</span>
                </p>
              </div>
            </li>
          ))}
        </ol>
      ) : (
        <div className="nwh-body">
          <article className="nwh-lead" data-testid="home-lead" style={style(first)}>
            <Media item={first} color={channelOf(first)?.color} className="nwd-lead-media" />
            <div className="nwd-lead-copy">
              {meta(first)}
              <h3 className="nwh-lead-title">{title(first)}</h3>
            </div>
          </article>
          {rest.length > 0 && (
            <ul className="nwh-rows" data-testid="home-rows">
              {rest.map((item) => (
                <li key={item.id} style={style(item)}>
                  <span className="nwh-dot" aria-hidden />
                  <span className="nwh-row-title">{title(item)}</span>
                  <span className="nwh-time">{relativeTime(item.published_at)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

/** props を持たないので memo で包み、Home の 3 秒ごとのメトリクス更新（親の描き直し）に巻き込まれて描き直されないようにする（流れる文字の滑らかさ）。 */
export const NewsHomeCard = memo(NewsHomeCardBase);
