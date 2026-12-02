"""W3a: 同一 origin の発見と SQLite 永続キュー（通信はしない）。

下書き（feat/web-collector-w3a-discovery-queue）の発見・キューを、今の main に合わせて取り込み直した。
URL の整形は egress の安全検査の代わりではない（接続の直前に egress が必ず検査する）。通信・robots・間隔・上限は crawl_http、
Job との結び付けは crawl_run。DB の場所は呼び出し側（crawl_run）が管理領域に決め、利用者の入力から作らない。

電源断・再起動の扱い: 状態はすべてこの DB にある（キューの行・使った要求数・容量・経過時間）。走っていた行（running）は
再開のとき recover で待ちへ戻す。journal は既定のまま（synchronous=FULL）で、書いた行は電源が落ちても残る。
"""
from __future__ import annotations

import sqlite3
import time
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path
from typing import Iterable
from urllib.parse import urljoin, urlsplit, urlunsplit

MAX_DEPTH = 3
MAX_PAGES = 200
MAX_XML_CHARS = 1_000_000
MAX_URL_CHARS = 2048
DEFAULT_PORTS = frozenset({80, 443})
KINDS = {"page", "map"}
TERMINAL = {"success", "empty", "blocked", "timeout", "security_rejected",
            "http_error", "too_large", "robots_denied", "captcha", "unsupported",
            "login_required", "cancelled"}
# crawl_jobs.state: active（動かす）/ paused（止めた・サイトに止められた）/ finished（終わった・上限）/ cancelled
STATES = {"active", "paused", "finished", "cancelled"}


def _url(value: str, ports: frozenset[int] = DEFAULT_PORTS) -> tuple[str, tuple[str, str, int]]:
    if (not isinstance(value, str) or not value or len(value) > MAX_URL_CHARS
            or "\\" in value or any(ord(c) <= 32 or ord(c) == 127 for c in value)):
        raise ValueError("invalid URL")
    p = urlsplit(value)
    if p.scheme not in ("http", "https") or not p.hostname or p.username is not None or p.password is not None:
        raise ValueError("invalid URL")
    host = p.hostname.encode("idna").decode("ascii").lower()
    default = 443 if p.scheme == "https" else 80
    port = p.port if p.port is not None else default
    if port != default and port not in ports:   # 既定でないポートは、出口の許可（Policy.ports）にあるものだけ
        raise ValueError("non-default port")
    netloc = f"[{host}]" if ":" in host else host
    if port != default:
        netloc += f":{port}"
    normalized = urlunsplit((p.scheme, netloc, p.path or "/", p.query, ""))
    return normalized, (p.scheme, host, port)


def scoped_url(root: str, parent: str, link: str, ports: frozenset[int] = DEFAULT_PORTS) -> str | None:
    """同一 origin のみ。外部 URL・認証情報・非 HTTP・許されないポートは候補にも入れない。
    クエリは保持し、フラグメントだけ除く。DNS は通信直前に egress が検査する。
    """
    try:
        _, scope = _url(root, ports)
        parent, parent_scope = _url(parent, ports)
        if parent_scope != scope or not isinstance(link, str) or not link or link.startswith("#"):
            return None
        if "\\" in link or any(ord(c) <= 32 or ord(c) == 127 for c in link):
            return None
        target, origin = _url(urljoin(parent, link), ports)
        return target if origin == scope else None
    except (ValueError, UnicodeError):
        return None


def discover_xml(root: str, parent: str, xml: str, ports: frozenset[int] = DEFAULT_PORTS) -> list[tuple[str, str]]:
    """Sitemap index / urlset / RSS / Atom の公開リンク候補。DTD/ENTITY は拒否。
    取得した文字列だけを解析し、外部参照や XML の展開を行わない。
    """
    if len(xml) > MAX_XML_CHARS:
        raise ValueError("XML too large")
    upper = xml.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper or "\x00" in xml:
        raise ValueError("unsafe XML")
    try:
        tree = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError("invalid XML") from exc

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    kind = local(tree.tag)
    raw: list[tuple[str, str]] = []
    if kind in ("sitemapindex", "urlset"):
        child = "sitemap" if kind == "sitemapindex" else "url"
        for entry in tree:
            if local(entry.tag) == child:
                raw.extend(((loc.text or "").strip(), "map" if child == "sitemap" else "page")
                           for loc in entry if local(loc.tag) == "loc")
    elif kind == "rss":
        for channel in tree:
            if local(channel.tag) == "channel":
                for item in channel:
                    if local(item.tag) == "item":
                        raw.extend(((n.text or "").strip(), "page") for n in item if local(n.tag) == "link")
    elif kind == "feed":
        for item in tree:
            if local(item.tag) == "entry":
                raw.extend((n.attrib.get("href", ""), "page") for n in item
                           if local(n.tag) == "link" and n.attrib.get("rel", "alternate") == "alternate")
    else:
        raise ValueError("unsupported discovery XML")
    out: dict[tuple[str, str], None] = {}
    for href, target_kind in raw:
        url = scoped_url(root, parent, href, ports)
        if url:
            out[(url, target_kind)] = None
        if len(out) >= MAX_PAGES:
            break
    return list(out)


def discover_links(root: str, parent: str, links: Iterable[dict], ports: frozenset[int] = DEFAULT_PORTS) -> list[tuple[str, str]]:
    out: dict[tuple[str, str], None] = {}
    for entry in links:
        url = scoped_url(root, parent, entry.get("url", ""), ports) if isinstance(entry, dict) else None
        if url:
            out[(url, "page")] = None
        if len(out) >= MAX_PAGES:
            break
    return list(out)


class CrawlQueue:
    """DB は呼び出し側の管理領域に置く。1 job につき最大 200 候補・深さ 3（job ごとにもっと小さくできる）。
    claim はトランザクションで 1 件だけ確保。recover は停止済みの単一 worker 専用（crawl_run が 1 crawl 1 worker を守る）。
    """

    def __init__(self, path: Path, ports: Iterable[int] = DEFAULT_PORTS):
        self.path = path
        self.ports = frozenset(ports)
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS crawl_jobs (
                    id TEXT PRIMARY KEY, root TEXT NOT NULL, state TEXT NOT NULL,
                    owner INTEGER, created_at REAL NOT NULL DEFAULT 0, updated_at REAL NOT NULL DEFAULT 0,
                    max_pages INTEGER NOT NULL DEFAULT 200, max_depth INTEGER NOT NULL DEFAULT 3,
                    interval REAL NOT NULL DEFAULT 2, use_sitemap INTEGER NOT NULL DEFAULT 1, seeded INTEGER NOT NULL DEFAULT 0,
                    requests INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0, elapsed REAL NOT NULL DEFAULT 0,
                    blocked_until REAL NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '', job_id TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS crawl_queue (
                    id INTEGER PRIMARY KEY, job_id TEXT NOT NULL, url TEXT NOT NULL,
                    kind TEXT NOT NULL, depth INTEGER NOT NULL, status TEXT NOT NULL,
                    http_status INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(job_id, url, kind),
                    FOREIGN KEY(job_id) REFERENCES crawl_jobs(id)
                );
                CREATE INDEX IF NOT EXISTS crawl_pending ON crawl_queue(job_id, status, depth, id);
                CREATE TABLE IF NOT EXISTS crawl_pages (
                    job_id TEXT NOT NULL, url TEXT NOT NULL, title TEXT NOT NULL, markdown TEXT NOT NULL,
                    sha256 TEXT NOT NULL, http_status INTEGER NOT NULL, fetched_at REAL NOT NULL,
                    PRIMARY KEY(job_id, url),
                    FOREIGN KEY(job_id) REFERENCES crawl_jobs(id)
                );
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _job(db: sqlite3.Connection, job_id: str):
        job = db.execute("SELECT * FROM crawl_jobs WHERE id=?", (job_id,)).fetchone()
        if job is None:
            raise ValueError("unknown crawl job")
        return job

    def create(self, job_id: str, root: str, *, kind: str = "page", owner: int | None = None,
               max_pages: int = MAX_PAGES, max_depth: int = MAX_DEPTH, interval: float = 2.0,
               use_sitemap: bool = True) -> None:
        root, _ = _url(root, self.ports)
        if not job_id or len(job_id) > 128 or kind not in KINDS:
            raise ValueError("invalid crawl job")
        max_pages, max_depth = max(1, min(int(max_pages), MAX_PAGES)), max(0, min(int(max_depth), MAX_DEPTH))
        interval = max(1.0, min(float(interval), 30.0))
        now = time.time()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO crawl_jobs(id,root,state,owner,created_at,updated_at,max_pages,max_depth,interval,use_sitemap)"
                       " VALUES (?,?,'active',?,?,?,?,?,?,?)",
                       (job_id, root, owner, now, now, max_pages, max_depth, interval, int(use_sitemap)))
            db.execute("INSERT INTO crawl_queue(job_id,url,kind,depth,status) VALUES (?,?,?,0,'queued')",
                       (job_id, root, kind))

    def seed(self, job_id: str, urls: Iterable[tuple[str, str]]) -> int:
        """起点の候補（sitemap など。同一 origin のものだけ）を深さ 0 で足す。1 回だけ（seeded を立てる）。"""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            job = self._job(db, job_id)
            if job["seeded"]:
                return 0
            db.execute("UPDATE crawl_jobs SET seeded=1 WHERE id=?", (job_id,))
            room = job["max_pages"] - db.execute("SELECT count(*) FROM crawl_queue WHERE job_id=?", (job_id,)).fetchone()[0]
            count = 0
            for link, kind in urls:
                url = scoped_url(job["root"], job["root"], link, self.ports)
                if count >= room or not url or kind not in KINDS:
                    continue
                count += db.execute("INSERT OR IGNORE INTO crawl_queue(job_id,url,kind,depth,status) VALUES (?,?,?,0,'queued')",
                                    (job_id, url, kind)).rowcount
            return count

    def enqueue(self, job_id: str, parent_id: int, candidates: Iterable[tuple[str, str]]) -> int:
        """発見した候補を待ちへ足す。ページの子は深さ +1、sitemap の子は同じ深さ（地図は「たどる段」に数えない）。"""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            job = self._job(db, job_id)
            parent = db.execute("SELECT * FROM crawl_queue WHERE job_id=? AND id=?", (job_id, parent_id)).fetchone()
            if parent is None or parent["status"] not in ("running", "success"):
                raise ValueError("invalid discovery parent")
            step = 0 if parent["kind"] == "map" else 1
            if job["state"] == "cancelled" or parent["depth"] + step > job["max_depth"]:
                return 0
            room = job["max_pages"] - db.execute("SELECT count(*) FROM crawl_queue WHERE job_id=?", (job_id,)).fetchone()[0]
            count = 0
            for link, kind in candidates:
                if count >= room:
                    break
                url = scoped_url(job["root"], parent["url"], link, self.ports)
                if not url or kind not in KINDS:
                    continue
                cur = db.execute("INSERT OR IGNORE INTO crawl_queue(job_id,url,kind,depth,status) VALUES (?,?,?,?,'queued')",
                                 (job_id, url, kind, parent["depth"] + step))
                count += cur.rowcount
            return count

    def claim(self, job_id: str) -> dict | None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if self._job(db, job_id)["state"] != "active":
                return None
            # 取得してよい件数（max_pages）は「待ちに入った行」の数で守っている（enqueue）。ここは 1 件ずつ確保するだけ
            row = db.execute("SELECT * FROM crawl_queue WHERE job_id=? AND status='queued' ORDER BY depth,id LIMIT 1",
                             (job_id,)).fetchone()
            if row is None:
                return None
            db.execute("UPDATE crawl_queue SET status='running' WHERE id=?", (row["id"],))
            return {**dict(row), "status": "running"}

    def finish(self, job_id: str, item_id: int, status: str, *, http_status: int = 0) -> None:
        if status not in TERMINAL:
            raise ValueError("invalid terminal status")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            job = self._job(db, job_id)
            if job["state"] == "cancelled":
                status = "cancelled"
            result = db.execute("UPDATE crawl_queue SET status=?, http_status=? WHERE job_id=? AND id=? AND status='running'",
                                (status, int(http_status), job_id, item_id))
            if result.rowcount != 1:
                raise ValueError("item not running")
            db.execute("UPDATE crawl_jobs SET updated_at=? WHERE id=?", (time.time(), job_id))

    def requeue(self, job_id: str, item_id: int) -> None:
        """上限などで取らなかった行を待ちへ戻す（取得していないので終端にしない）。"""
        with closing(self._connect()) as db, db:
            db.execute("UPDATE crawl_queue SET status='queued' WHERE job_id=? AND id=? AND status='running'", (job_id, item_id))

    def save_page(self, job_id: str, url: str, *, title: str, markdown: str, sha256: str, http_status: int) -> None:
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO crawl_pages VALUES (?,?,?,?,?,?,?)",
                       (job_id, url, title[:500], markdown, sha256, int(http_status), time.time()))

    def state(self, job_id: str, action: str, *, note: str = "", blocked_until: float = 0.0) -> None:
        target = {"pause": "paused", "resume": "active", "cancel": "cancelled", "finish": "finished"}.get(action)
        if target is None:
            raise ValueError("invalid action")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            job = self._job(db, job_id)
            if job["state"] == "cancelled":
                raise ValueError("job cancelled")
            if action == "resume" and job["blocked_until"] > time.time():
                raise ValueError("blocked until later")
            db.execute("UPDATE crawl_jobs SET state=?, note=?, blocked_until=?, updated_at=? WHERE id=?",
                       (target, note[:300], blocked_until if target == "paused" else 0.0, time.time(), job_id))
            if target == "cancelled":
                db.execute("UPDATE crawl_queue SET status='cancelled' WHERE job_id=? AND status='queued'", (job_id,))

    def recover(self, job_id: str) -> int:
        """前 worker が完全に停止したことを実行側が確認してから呼ぶ。"""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            job = self._job(db, job_id)
            status = "cancelled" if job["state"] == "cancelled" else "queued"
            return db.execute("UPDATE crawl_queue SET status=? WHERE job_id=? AND status='running'",
                              (status, job_id)).rowcount

    def set_usage(self, job_id: str, *, requests: int, bytes_: int, elapsed: float) -> None:
        with closing(self._connect()) as db, db:
            db.execute("UPDATE crawl_jobs SET requests=?, bytes=?, elapsed=?, updated_at=? WHERE id=?",
                       (int(requests), int(bytes_), float(elapsed), time.time(), job_id))

    def set_runner(self, job_id: str, runner_job_id: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("UPDATE crawl_jobs SET job_id=? WHERE id=?", (runner_job_id, job_id))

    def get(self, job_id: str) -> dict:
        with closing(self._connect()) as db:
            return dict(self._job(db, job_id))

    def list_jobs(self, owner: int | None, limit: int = 30) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM crawl_jobs WHERE owner IS ? ORDER BY created_at DESC LIMIT ?",
                              (owner, max(1, min(limit, 100)))).fetchall()
        return [dict(r) for r in rows]

    def counts(self, job_id: str) -> dict[str, int]:
        with closing(self._connect()) as db:
            self._job(db, job_id)
            return dict(db.execute("SELECT status,count(*) FROM crawl_queue WHERE job_id=? GROUP BY status",
                                   (job_id,)).fetchall())

    def pages(self, job_id: str, *, text: bool = False, limit: int = MAX_PAGES) -> list[dict]:
        cols = "url,title,sha256,http_status,fetched_at,length(markdown) AS chars" + (",markdown" if text else "")
        with closing(self._connect()) as db:
            self._job(db, job_id)
            rows = db.execute(f"SELECT {cols} FROM crawl_pages WHERE job_id=? ORDER BY fetched_at LIMIT ?",
                              (job_id, max(1, min(limit, MAX_PAGES)))).fetchall()
        return [dict(r) for r in rows]
