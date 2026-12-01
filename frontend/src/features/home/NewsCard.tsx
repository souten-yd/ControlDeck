/** ⑥ ニュース（文字だけ）: テロップ（既存の実装そのまま）・今日のまとめ 1 行・先頭の見出し・続き 2〜3 件。画像は News で。 */
import { useMemo } from "react";
import { Link } from "react-router-dom";
import { selectNews, useHomeSummary } from "../../api/homeSummary";
import { DEFAULT_PREFS, relativeTime, useNewsAction, type NewsItem } from "../../api/news";
import { ArticleLink } from "../news/ArticleLink";
import { digestSummary, NewsTelop } from "../news/NewsHomeCard";
import { newsRootProps } from "../news/newsTheme";
import { HomeCard } from "./parts";

const TONES = ["var(--cd-accent)", "var(--cd-ram)", "var(--cd-ok)", "var(--cd-fan)"];
const toneOf = (key: string) => TONES[[...key].reduce((s, c) => s + c.charCodeAt(0), 0) % TONES.length];

/** 見出し: 記事にすでに訳した題（title_ja）があればそれ、無ければ原題。訳したときは原題を title 属性に残す。 */
function Headline({ item }: { item: NewsItem }) {
  const ja = item.title_ja?.trim();
  if (!ja || ja === item.title) return <>{item.title}</>;
  return <span title={item.title} data-original={item.title}>{ja}</span>;
}

export function NewsCard() {
  const { data, isLoading } = useHomeSummary(selectNews);
  const act = useNewsAction();
  const items = useMemo(() => (data?.items ?? []).filter((i) => !i.state.hide), [data]);
  const digest = useMemo(() => digestSummary([data?.digests.daily]), [data]);
  const [first, ...rest] = items;
  const open = (id: number) => act.mutate({ id, action: "open" });
  return (
    <HomeCard title="ニュース" titleId="h-news" to="/news" moreLabel="開く" index={5} className="hm-news" testId="home-news">
      {data && (
        <div {...newsRootProps({ ...DEFAULT_PREFS.display, design: "text" })} className="nw nwh"><NewsTelop /></div>
      )}
      {digest && (
        <Link to="/news" className="hm-digest" data-testid="home-digest" aria-label={`${digest.label}: ${digest.lines.join(" ")}`}>
          <span className="hm-tag">{digest.label}</span><span className="hm-digest-t">{digest.lines.join(" ・ ")}</span>
        </Link>
      )}
      {first ? (
        <>
          <article className="hm-lead" data-testid="home-lead" style={{ "--c": toneOf(first.source_key || first.source) } as React.CSSProperties}>
            <span className="hm-lead-bar" />
            <div>
              <p className="hm-meta"><span className="hm-ch">{first.source}</span>{relativeTime(first.published_at)}</p>
              <h3><ArticleLink item={first} onOpen={() => open(first.id)}><Headline item={first} /></ArticleLink></h3>
            </div>
          </article>
          <ul className="hm-rows" data-testid="home-rows">
            {rest.slice(0, 3).map((i, n) => (
              <li key={i.id} className={n >= 2 ? "hm-opt-h" : ""}>
                <span className="hm-cdot" style={{ "--c": toneOf(i.source_key || i.source) } as React.CSSProperties} />
                <span className="hm-r-t"><ArticleLink item={i} onOpen={() => open(i.id)}><Headline item={i} /></ArticleLink></span>
                <span className="hm-r-m num">{relativeTime(i.published_at)}</span>
              </li>
            ))}
          </ul>
        </>
      ) : <p className="hm-empty">{isLoading ? "読み込み中" : "まだ記事がありません。ニュースのページで取得できます。"}</p>}
    </HomeCard>
  );
}
