import { Fragment, useState, useSyncExternalStore, type ReactNode } from "react";
import { useDigest, useDigests, type Digest } from "../../api/news";
import { hasTr, isEnglish, subscribeTr, translateNow, useTranslation, OriginalLine } from "./Translate";

const external = (url: string) => /^https?:\/\//.test(url);

/** [n] を出典の記事へのリンクにする。本文は文字として出す（HTML は解釈しない）。 */
function withCitations(text: string, sources: Digest["sources"]): ReactNode[] {
  return text.split(/(\[\d{1,3}\])/).map((part, i) => {
    const m = /^\[(\d{1,3})\]$/.exec(part);
    const src = m ? sources?.find((s) => s.n === Number(m[1])) : undefined;
    if (!src?.url) return <Fragment key={i}>{part}</Fragment>;
    return <a key={i} href={src.url} title={src.title} {...(external(src.url) ? { target: "_blank", rel: "noopener noreferrer" } : {})} className="nw-cite">{part}</a>;
  });
}

/** 見出しの一覧の 1 行「題（出どころ） [n]」。題が英語で訳があれば日本語で出し、原文は小さく（無ければ原文のまま。訳すのは本文の上のボタンか、各行の訳す）。 */
const TAIL = /^(.*?)((?:\s*（[^（）]*）)?(?:\s*\[\d{1,3}\])*\s*)$/s;
function DigestLine({ text, sources }: { text: string; sources: Digest["sources"] }) {
  const m = TAIL.exec(text);
  const core = (m?.[1] ?? text).trim(), tail = m?.[2] ?? "";
  const cited = /\[(\d{1,3})\]/.exec(tail);
  const id = cited ? sources?.find((x) => x.n === Number(cited[1]))?.id : undefined;
  const { tr } = useTranslation(core, id, "title");
  if (!tr) return <>{withCitations(text, sources)}</>;
  return <>{withCitations(tr.ja + tail, sources)}<OriginalLine text={core} tr={tr} /></>;
}

const TREND = /^(傾向|週の傾向|主な技術・製品|注目点)\s*[:：]\s*(.*)$/;
const isThree = (heading: string) => /3\s*行/.test(heading);
const TECH = "主な技術・製品";

/** まとめから話題の絞り込みへ移るための手がかり。出典の記事の話題（topics）と、見出しがチャンネル名のときのチャンネル。 */
export interface DigestLinks {
  /** 出典の記事の話題の一覧（まとめの語と一致したものだけを押せる印にする） */
  topics: string[];
  onTopic: (topic: string) => void;
  /** 見出し（## 話題名）がチャンネル名なら、そのチャンネルで絞り込む */
  channelOf?: (heading: string) => string | null;
  onChannel?: (id: string) => void;
}

const escapeRe = (w: string) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** 「主な技術・製品」の文の中の、出典の記事の話題と一致する語を押せる印（ボタン）にする。大文字小文字は区別しない。 */
function withTopics(nodes: ReactNode[], text: string, links: DigestLinks | undefined, digest: Digest): ReactNode[] {
  const words = [...new Set(links?.topics ?? [])].filter((w) => w.length >= 2).sort((a, b) => b.length - a.length);
  if (!links || !words.length) return nodes;
  const re = new RegExp(`(${words.map(escapeRe).join("|")})`, "i");
  return text.split(re).flatMap((part, i): ReactNode[] => {
    const hit = words.find((w) => w.toLowerCase() === part.toLowerCase());
    if (hit && i % 2 === 1) return [<button key={`t${i}`} type="button" className="nw-digest-topic-btn" data-testid="digest-topic-link" onClick={() => links.onTopic(hit)}>{part}</button>];
    return withCitations(part, digest.sources).map((n, j) => <Fragment key={`${i}-${j}`}>{n}</Fragment>);
  });
}

/** まとめの本文（「## 話題」と「- 傾向: …」「- 主な技術・製品: …」「- 注目点: …」、最後の「今日の 3 行」）と、出典の一覧。
 *  「3 行」は読む順が先になるよう、画面では一番上に出す。見出しの一覧（LLM なし）の「- 題（出どころ） [n]」もそのまま読める。
 *  links があれば、見出し（チャンネル名）と「主な技術・製品」の語を押して絞り込みへ移れる。 */
export function DigestBody({ digest, links }: { digest: Digest; links?: DigestLinks }) {
  const sections: { heading: string; rows: ReactNode[]; para: ReactNode[] }[] = [];
  let current = { heading: "", rows: [] as ReactNode[], para: [] as ReactNode[] };
  const push = () => { if (current.heading || current.rows.length || current.para.length) sections.push(current); };
  digest.body.split("\n").forEach((raw, i) => {
    const line = raw.trim();
    if (!line) return;
    if (line.startsWith("#")) { push(); current = { heading: line.replace(/^#+\s*/, ""), rows: [], para: [] }; }
    else if (/^[-・*]\s/.test(line)) {
      const text = line.replace(/^[-・*]\s*/, "");
      const m = TREND.exec(text);
      current.rows.push(m
        ? <li key={i} className="nw-digest-kv"><b className="nw-digest-k">{m[1]}</b><span>{m[1] === TECH ? withTopics(withCitations(m[2], digest.sources), m[2], links, digest) : withCitations(m[2], digest.sources)}</span></li>
        : <li key={i}>{isEnglish(text) ? <DigestLine text={text} sources={digest.sources} /> : withCitations(text, digest.sources)}</li>);
    } else current.para.push(<p key={i} style={{ margin: "4px 0" }}>{withCitations(line, digest.sources)}</p>);
  });
  push();
  const ordered = [...sections.filter((s) => isThree(s.heading)), ...sections.filter((s) => !isThree(s.heading))];
  const headingLink = (heading: string): (() => void) | null => {
    if (!links || isThree(heading)) return null;
    const ch = links.channelOf?.(heading);
    if (ch && links.onChannel) return () => links.onChannel!(ch);
    const t = links.topics.find((w) => w.toLowerCase() === heading.toLowerCase());
    return t ? () => links.onTopic(t) : null;
  };
  const english = digest.body.split("\n").map((l) => l.trim().replace(/^[-・*]\s*/, "")).filter((l) => l && !l.startsWith("#") && isEnglish(l))
    .map((l) => { const t = TAIL.exec(l); const core = (t?.[1] ?? l).trim(); const c = /\[(\d{1,3})\]/.exec(t?.[2] ?? ""); return { text: core, item_id: c ? digest.sources?.find((x) => x.n === Number(c[1]))?.id : undefined, field: "title" as const }; });
  return (
    <div data-testid="digest-body">
      {english.length > 0 && <TranslateAll rows={english} />}
      {ordered.map((s, i) => {
        const go = s.heading ? headingLink(s.heading) : null;
        return (
          <section key={i} className={isThree(s.heading) ? "nw-digest-three" : "nw-digest-topic"} data-testid={isThree(s.heading) ? "digest-three" : "digest-topic"}>
            {s.heading && <h4 className="nw-digest-ch">{go
              ? <button type="button" className="nw-digest-topic-btn nw-digest-head-btn" data-testid="digest-heading-link" onClick={go} title="この話題の新着を見る">{s.heading}<span aria-hidden> ›</span></button>
              : s.heading}</h4>}
            {s.para}
            {s.rows.length > 0 && <ul className="nw-digest-list">{s.rows}</ul>}
          </section>
        );
      })}
      {digest.sources && digest.sources.length > 0 && (
        <details className="nw-digest-src">
          <summary>出典（{digest.sources.length} 件）</summary>
          <ol>{digest.sources.map((s) => (
            <li key={s.n} value={s.n}>{s.url ? <a href={s.url} {...(external(s.url) ? { target: "_blank", rel: "noopener noreferrer" } : {})}>{s.title}</a> : s.title}<span className="nw-muted"> · {s.source}</span></li>
          ))}</ol>
        </details>
      )}
    </div>
  );
}

/** まとめの中の英語の見出しを、まとめて日本語にする（訳があれば自動で日本語。無い分だけ手元の LLM で訳して覚える）。 */
function TranslateAll({ rows }: { rows: { text: string; item_id?: number; field: "title" }[] }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const done = useSyncExternalStore(subscribeTr, () => rows.every((r) => hasTr(r.text)));
  if (done) return null;
  return (
    <p className="nw-tr-all">
      <button type="button" className="nw-tr-btn" data-testid="digest-translate" disabled={busy} aria-busy={busy}
        onClick={async () => { setBusy(true); setError(""); try { await translateNow(rows); } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); } }}>
        {busy ? "訳しています…" : `英語の見出しを訳す（${rows.length}）`}
      </button>
      {error && <span role="alert" className="nw-tr-err">{error}</span>}
    </p>
  );
}

function Badges({ digest }: { digest: Digest }) {
  return (
    <>
      {digest.fallback && <span className="nw-badge line" data-testid="digest-fallback" title={digest.error || "記事がありません"}>見出しの一覧（LLM なし）</span>}
      {!digest.fallback && digest.model && digest.body && <span className="nw-muted" style={{ fontSize: ".7rem" }}>{digest.model.replace(/^cloud:/, "")}</span>}
    </>
  );
}

const dayLabel = (d: Digest) => (d.period === "weekly" ? `${d.day} の週` : d.day);
/** まとめの日付が古いか（日刊は今日でない、週刊は始まりから 7 日を過ぎた） */
const isOld = (p: Period, day: string) => {
  const days = Math.floor((new Date(new Date().toLocaleDateString("en-CA")).getTime() - new Date(day).getTime()) / 86_400_000);
  return Number.isFinite(days) && days > (p === "daily" ? 0 : 6);
};

type Period = "daily" | "weekly";
/** 札の英語の名前の予備（正本は backend の digest.PERIODS の name。API が names で返す。古い backend のときだけ使う） */
const FALLBACK_NAMES: Record<Period, string> = { daily: "Hotline", weekly: "Weekly" };

/** 読んだまとめの id（端末ごと）。未読の小さな点だけに使う。 */
const SEEN_KEY = "cd-news-digest-seen";
const readSeen = (): Record<string, number> => { try { return JSON.parse(localStorage.getItem(SEEN_KEY) || "{}"); } catch { return {}; } };

/** /news の上のまとめ。普段は 1 行の細い帯（高さ 40px）に英語の短い名前の札（Hotline・Weekly）だけを並べる。
 *  札を押すと、その場（帯の下）に中身（本文・見出しの一覧）が広がり、もう一度押す・閉じるで畳む。未読は小さな点。
 *  今日でないまとめ（古い日付）は、札に日付を小さく添える。2026-12-02 利用者「もっと高さ方向を薄くして気にならないようにして。必要なときだけ開く」。 */
export function DigestCards({ onTopic, channels = [], onChannel }: { onTopic: (topic: string) => void; channels?: { id: string; name: string }[]; onChannel?: (id: string) => void }) {
  const { data, isError } = useDigests();
  const [open, setOpen] = useState<Period | null>(null);
  const [seen, setSeen] = useState(readSeen);
  if (isError || !data) return null;
  const topics = [...new Set([data.latest.daily, data.latest.weekly].flatMap((d) => (d?.sources ?? []).flatMap((s) => s.topics ?? [])))];
  const links: DigestLinks = {
    topics, onTopic,
    channelOf: (heading) => channels.find((c) => c.name === heading)?.id ?? null,
    onChannel,
  };
  const toggle = (p: Period, d: Digest | null) => () => {
    if (open === p) { setOpen(null); return; }
    setOpen(p);
    if (d) { const next = { ...seen, [p]: d.id }; setSeen(next); try { localStorage.setItem(SEEN_KEY, JSON.stringify(next)); } catch { /* 保存できなくても動く */ } }
  };
  const periods: Period[] = ["daily", "weekly"];
  const shown = open ? data.latest[open] : null;
  return (
    <section className="nw-digests nw-digest-strip" aria-label="まとめ" data-testid="digests" data-open={open ?? "none"}>
      <div className="nw-digest-chips" role="group" aria-label="まとめの札">
        {periods.map((p) => {
          const d = data.latest[p];
          const name = d?.name ?? data.names?.[p] ?? FALLBACK_NAMES[p];
          const label = d?.label ?? (p === "daily" ? "今朝のまとめ" : "今週のまとめ");
          const unread = !!d && !!d.body && seen[p] !== d.id;
          const old = !!d && isOld(p, d.day);
          return (
            <button key={p} type="button" className="nw-digest-chip" data-testid={`digest-chip-${p}`} data-unread={unread ? "true" : undefined} aria-expanded={open === p}
              aria-controls={`digest-panel-${p}`} aria-label={`${label}（${name}）${open === p ? "を閉じる" : "を開く"}${unread ? "・未読" : ""}`} disabled={!d}
              title={d ? `${label} ${dayLabel(d)}${d.fallback ? "・見出しの一覧（LLM なし）" : ""}${d.body ? "" : "・作れませんでした"}` : `${label}: まだ作られていません`} onClick={toggle(p, d)}>
              <span className="nw-digest-name" lang="en">{name}</span>
              {old && d && <span className="nw-digest-old" data-testid="digest-old">{d.day.slice(5)}</span>}
              {d && !d.body && <span className="nw-digest-old" data-testid="digest-failed">×</span>}
              {unread && <span className="nw-digest-dot" aria-hidden />}
              <span className="nw-digest-chev" aria-hidden>{open === p ? "▴" : "▾"}</span>
            </button>
          );
        })}
      </div>
      {open && shown && (
        <div className="nw-digest-panel" id={`digest-panel-${open}`} data-testid={`digest-${open}`} data-open="true" role="region" aria-label={shown.label}>
          <div className="nw-digest-panel-head">
            <span className="nw-kicker">{shown.label}</span>
            <span className="nw-muted nw-bubble-day">{dayLabel(shown)}</span>
            <Badges digest={shown} />
            <button type="button" className="nw-digest-close" data-testid="digest-close" aria-label={`${shown.label}を閉じる`} onClick={() => setOpen(null)}>閉じる</button>
          </div>
          <div data-testid="digest-open">
            {!shown.body && <span className="nw-badge line" data-testid="digest-failed-badge">作れませんでした</span>}
            {!shown.body ? <p role="alert" className="nw-note" style={{ marginTop: 8 }}>{shown.error}</p> : <DigestBody digest={shown} links={links} />}
          </div>
        </div>
      )}
    </section>
  );
}

function ArchivedDigest({ digest }: { digest: Digest }) {
  const [open, setOpen] = useState(false);
  const detail = useDigest(open ? digest.id : null);
  return (
    <li>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="nw-digest-row">
        <span>{digest.label} · {dayLabel(digest)}</span>
        {digest.fallback && <span className="nw-badge line">見出しの一覧</span>}
        {!digest.body && <span className="nw-badge line">作れませんでした</span>}
      </button>
      {open && (detail.data ? (digest.body ? <DigestBody digest={detail.data} /> : <p className="nw-note">{digest.error}</p>) : <div className="nw-skel" />)}
    </li>
  );
}

/** アーカイブのまとめの一覧。 */
export function DigestArchive() {
  const { data } = useDigests();
  if (!data || data.digests.length === 0) return null;
  return (
    <section aria-labelledby="digest-archive" style={{ marginTop: 0, marginBottom: 12 }}>
      <h2 id="digest-archive" className="nw-sec-title" style={{ fontSize: "1.1rem" }}>まとめ</h2>
      <ul className="nw-digest-archive">{data.digests.map((d) => <ArchivedDigest key={d.id} digest={d} />)}</ul>
    </section>
  );
}
