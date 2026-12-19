"""Scheduled and backfill publisher. Source pages never enter public documents."""

import os, hashlib, time, requests
from datetime import datetime, timezone
from urllib.parse import urlsplit
import feedparser
from bs4 import BeautifulSoup
from acenews import config as C, editor as E, storage as S, pipeline as P
from acenews.fetch import Crawler, canonical, page_text
from education import Unavailable
from .research import Research
from .acebrain import AceBrain

from current_affairs import RSS_SOURCES

publish_gate = P.publish_gate
FIRESTORE_COLLECTION = "current_affairs"


def registry():
    override = C.setting("sources", {})
    result = {}
    for name, feed in RSS_SOURCES:
        base = {"NDTV": "https://www.ndtv.com", "BBC World": "https://www.bbc.com"}.get(
            name, "https://" + urlsplit(feed).hostname
        )
        item = dict(
            name=name,
            base_url=base,
            feed=feed,
            fetch_mode="rss_summary" if name.startswith("Google News") else "full_text",
            blocked=False,
        )
        item.update(override.get(name, {}))
        if item["fetch_mode"] not in {"rss_summary", "full_text", "disabled"}:
            raise ValueError("invalid fetch_mode")
        result[name] = item
    return result


def active(s, blocks):
    return (
        s
        and not s["blocked"]
        and s["fetch_mode"] != "disabled"
        and not S.blocked(blocks, s["base_url"], s["name"])
    )


def crawler(blocks):
    hosts = {
        urlsplit(s[k]).hostname
        for s in registry().values()
        if active(s, blocks)
        for k in ("base_url", "feed")
    }
    return Crawler(
        hosts | {"www.bbc.co.uk", "bbc.com", "bbc.co.uk"},
        lambda u: S.keys(u, "")[0] in blocks,
    )


def entries(crawl, s, blocks):
    if not active(s, blocks):
        return
    try:
        items = feedparser.parse(crawl.get(s["feed"]).content).entries
    except (ValueError, requests.RequestException):
        print("Feed unavailable", s["name"])
        return
    for e in items:
        try:
            url = canonical(e.link)
            if S.blocked(blocks, url, s["name"]):
                continue
            if urlsplit(url).hostname not in crawl.hosts:
                continue
            summary = BeautifulSoup(e.get("summary", ""), "html.parser").get_text(
                " ", strip=True
            )
            date = e.get("published_parsed") or e.get("updated_parsed")
            if (
                date
                and (
                    datetime.now(timezone.utc)
                    - datetime(*date[:6], tzinfo=timezone.utc)
                ).days
                > 3
            ):
                continue
            title = BeautifulSoup(e.title, "html.parser").get_text(" ", strip=True)
            if not title or C.WALL.search(title + " " + summary):
                continue
            yield dict(
                id=hashlib.sha256(url.encode()).hexdigest()[:40],
                source=s["name"],
                link=url,
                title=title,
                date=e.get("published") or e.get("updated") or "",
                datetime=datetime(*date[:6]) if date else datetime.now(),
                rss_summary=summary,
            )
        except (ValueError, TypeError, AttributeError):
            continue


def evidence(crawl, row, blocks):
    s = registry().get(row["source"])
    if not active(s, blocks) or S.blocked(blocks, row["link"], row["source"]):
        raise ValueError("blocked")
    if s["fetch_mode"] == "rss_summary":
        if row.get("rss_summary"):
            return row["rss_summary"]
        return next(
            (
                e["rss_summary"]
                for e in entries(crawl, s, blocks)
                if e["link"] == row["link"]
            ),
            "",
        )
    if row.get("source_text"):
        return (
            page_text(row["source_text"])
            if "<p" in row["source_text"]
            else row["source_text"]
        )
    return page_text(crawl.get(row["link"]).text, row.setdefault("_headings", []))


def generate(crawl, row, gen, prior, blocks, stored=None, preview=False):
    private = dict(
        link=row["link"],
        source=row["source"],
        source_title=row["title"],
        published_at=row.get("date"),
    )
    try:
        raw = evidence(crawl, row, blocks)
        opts = (
            {"resolve": lambda a: P.M.legacy(P.M.generated(a["topic"], a["id"]))}
            if preview
            else {}
        )
        if isinstance(gen, AceBrain):
            if getattr(gen, "research", None) is None:
                gen.research = Research(blocks, crawl)
            opts["research"] = gen.research
        data, private = P.process(row, raw, gen, prior, stored=stored, **opts)
        if data["status"] == "published":
            private["title"] = data["title"]
        return data, private
    except Unavailable:
        raise
    except requests.RequestException:
        return P.held("network"), private
    except ValueError as e:
        allowed = {
            "blocked",
            "restricted",
            "robots_denied",
            "robots_unavailable",
            "invalid_facts",
            "incomplete_generation",
            "thin_source",
            "source_unavailable",
            "host_backoff",
            "oversize",
            "redirect_limit",
        }
        return P.held(str(e) if str(e) in allowed else "invalid_evidence"), private


class Run:
    """Shared budget, blocklist and duplicate index for one scheduled queue."""

    def __init__(self, db, gen):
        self.db = db
        self.gen = gen
        self.blocks = S.blocklist(db)
        self.crawl = crawler(self.blocks)
        if isinstance(gen, AceBrain):
            gen.research = Research(self.blocks, self.crawl)
        self.prior = S.prior_articles(db)
        self.seen = set(self.prior)
        self.apply = os.getenv("ACENEWS_PUBLISH") == "1"

    def feeds(self, name):
        source = registry()[name]
        rows = list(entries(self.crawl, source, self.blocks))
        if isinstance(self.gen, AceBrain) and source["fetch_mode"] == "full_text":
            self.gen.research.index(rows)
        self.seen.update(
            S.existing_articles(
                self.db, (row["id"] for row in rows if row["id"] not in self.seen)
            )
        )
        return [row for row in rows if row["id"] not in self.seen]

    def process(self, row):
        uid = row["id"]
        if uid in self.seen or self.gen.remaining < 5:
            return {
                "_quality_pass": False,
                "_reject_reasons": ["already_seen_or_budget"],
            }
        self.seen.add(uid)
        data, private = generate(
            self.crawl,
            {
                **row,
                "category": row.get("_predicted_category", ""),
                "_active_required": True,
            },
            self.gen,
            self.prior.values(),
            self.blocks,
            preview=not self.apply,
        )
        if data["status"] == "held":
            # Never create a public-collection record for a failed candidate.
            # This also lets the next scheduled run retry transient failures.
            return {
                "_quality_pass": False,
                "_reject_reasons": data["quality_report"]["reasons"],
            }
        self.prior[uid] = (data["title"], private["facts"])
        if data["category"] == "World":
            data["category"] = "International"
        return {
            **data,
            "_quality_pass": True,
            "_private": private,
            "datetime": row["datetime"],
        }


def commit_selected(db, articles):
    if os.getenv("ACENEWS_PUBLISH") != "1":
        return
    saved = 0
    for row in articles:
        if not row.get("_quality_pass") or not row.get("quality_report", {}).get(
            "passed"
        ):
            raise ValueError("missing_quality_report")
        data = {
            k: v for k, v in row.items() if not k.startswith("_") and k != "datetime"
        }
        if set(data) & {
            "rss_summary",
            "source_title",
            "source_text",
            "raw_text",
            "facts",
            "source_material",
            "publisher_image",
            "og_image",
            "thumbnail",
        }:
            raise ValueError("public_source_material")
        S.save(db, row["id"], data, row["_private"])
        saved += 1
    print("TOTAL ARTICLES SAVED", saved)
