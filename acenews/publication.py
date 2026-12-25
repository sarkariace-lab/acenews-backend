"""Scheduled and backfill publisher. Source pages never enter public documents."""

import os, hashlib, re, time, requests
from datetime import datetime, timezone
from urllib.parse import urlsplit
import feedparser
from bs4 import BeautifulSoup
from acenews import config as C, editor as E, photos, storage as S, pipeline as P
from acenews.fetch import AGENCY_AUTHOR, Crawler, Restricted, canonical, feed_text, page_text
from education import Unavailable
from .research import Research, independent, keywords, reprint
from . import dates, feed, history as H, sitemaps
from .reporting import Report
from .acebrain import AceBrain

from current_affairs import AGENCY_COPIES, FULL_TEXT_FEEDS, NEWS_SITEMAPS, OPEN_SITEMAPS, RSS_SOURCES

publish_gate = P.publish_gate
FIRESTORE_COLLECTION = "current_affairs"


def registry():
    override = C.setting("sources", {})
    result = {}
    lists = [("feeds", RSS_SOURCES), ("sitemaps", NEWS_SITEMAPS), ("further", OPEN_SITEMAPS)]
    for kind, (name, feed, *sections) in ((kind, row) for kind, rows in lists for row in rows):
        entry = (feed, *sections) if sections else feed
        if name in result:
            result[name][kind].append(entry)
            continue
        base = {"NDTV": "https://www.ndtv.com", "BBC World": "https://www.bbc.com"}.get(
            name, "https://" + urlsplit(feed).hostname
        )
        item = dict(
            name=name,
            base_url=base,
            feeds=[],
            sitemaps=[],
            further=[],
            full_text_feed=name in FULL_TEXT_FEEDS,
            agency_only=name in AGENCY_COPIES,
            fetch_mode="rss_summary" if name.startswith("Google News") else "full_text",
            blocked=False,
        )
        item[kind].append(entry)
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
        urlsplit(url).hostname
        for s in registry().values()
        if active(s, blocks)
        for url in (s["base_url"], *s["feeds"], *(url for url, _ in [*s["sitemaps"], *s["further"]]))
    }
    # A feed on www.newsonair.gov.in links to newsonair.gov.in, and the reverse.
    hosts |= {
        h.removeprefix("www.") if h.startswith("www.") else "www." + h for h in hosts
    }
    return Crawler(
        hosts | {"www.bbc.co.uk", "bbc.com", "bbc.co.uk"},
        lambda u: S.keys(u, "")[0] in blocks,
    )


def read_feed(crawl, s, url, failures, sections=None):
    """Entries of one feed, or None when it stayed closed after the retries. sections
    names the parts of a news sitemap that are wanted."""
    items = []
    for attempt in range(3):
        try:
            response = crawl.get(url)
            items = (
                sitemaps.listed(response.content, sections)
                if sections
                else feedparser.parse(response.content).entries
            )
            if not items:
                print(
                    "FEED",
                    s["name"],
                    "empty status",
                    response.status_code,
                    "robots allowed",
                )
                if attempt < 2:
                    time.sleep(2**attempt)
                    continue
            break
        except (ValueError, requests.RequestException) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else ""
            robots = {
                "robots_denied": "denied",
                "robots_unavailable": "unavailable",
                "blocked": "blocked",
                "source_unavailable": "allowed",
            }.get(reason, "unknown")
            print(
                "FEED",
                s["name"],
                "status",
                getattr(exc, "status", "-"),
                "exception",
                type(exc).__name__,
                "robots",
                robots,
                "attempt",
                attempt + 1,
            )
            if attempt == 2 or reason in {
                "robots_denied",
                "blocked",
                "restricted",
                "host_backoff",
            }:
                record = dict(
                    source=s["name"],
                    reason=reason or type(exc).__name__,
                    status=getattr(exc, "status", None),
                )
                if failures is not None and record not in failures:
                    failures.append(record)
                return None
            time.sleep(2**attempt)
    if not items and failures is not None:
        failures.append(dict(source=s["name"], reason="empty_feed", status=None))
    return items


def full_text(entry):
    """The complete story from a feed that carries it, else ""."""
    parts = [c.get("value") or "" for c in entry.get("content") or []]
    return max(parts, key=len, default="")


def entries(crawl, s, blocks, failures=None, further=False):
    """The recent reports of an outlet. further asks for those of its complete list, which the
    exam desk does not rate one by one."""
    if not active(s, blocks):
        return
    found = {}
    shut = 0
    # The feeds come first: their entries also have a summary.
    feeds = s["feeds"] if "feeds" in s else [s["feed"]]
    lists = s["further"] if further else [*((url, None) for url in feeds), *s.get("sitemaps", ())]
    for url, sections in lists:
        items = read_feed(crawl, s, url, failures, sections)
        if items is None:
            # An outlet that stays closed must not hold up the night for each feed.
            shut += 1
            if shut == 3:
                break
            continue
        for e in items:
            row = entry_row(crawl, s, blocks, e)
            if row and row["id"] not in found:
                found[row["id"]] = row
    yield from found.values()


def entry_row(crawl, s, blocks, e):
    try:
        url = canonical(e.link)
        if S.blocked(blocks, url, s["name"]):
            return None
        if urlsplit(url).hostname not in crawl.hosts:
            return None
        summary = BeautifulSoup(e.get("summary", ""), "html.parser").get_text(
            " ", strip=True
        )
        date = e.get("published_parsed") or e.get("updated_parsed")
        if (
            date
            and (
                datetime.now(timezone.utc) - datetime(*date[:6], tzinfo=timezone.utc)
            ).days
            > 3
        ):
            return None
        title = BeautifulSoup(e.title, "html.parser").get_text(" ", strip=True)
        if not title or C.WALL.search(title + " " + summary):
            return None
        if C.LIVE_TITLE.search(title) or C.LIVE_PATH.search(urlsplit(url).path):
            return None
        row = dict(
            id=hashlib.sha256(url.encode()).hexdigest()[:40],
            source=s["name"],
            link=url,
            title=title,
            date=e.get("published") or e.get("updated") or "",
            datetime=datetime(*date[:6]) if date else datetime.now(),
            rss_summary=summary,
        )
        story = feed_text(full_text(e)) if s.get("full_text_feed") else ""
        if story:
            row["source_text"] = story
            row["_feed_words"] = len(story.split())
            # Some feeds repeat the whole story as the summary.
            row["rss_summary"] = " ".join(summary.split()[:60])
        return row
    except (ValueError, TypeError, AttributeError):
        return None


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
    page = crawl.get(row["link"]).text
    if s.get("agency_only") and not AGENCY_AUTHOR.search(page):
        raise ValueError("unreliable_page")
    return page_text(page, row.setdefault("_headings", []))


def generate(crawl, row, gen, prior, blocks, stored=None, preview=False, resolve=None):
    private = dict(
        link=row["link"],
        source=row["source"],
        source_title=row["title"],
        published_at=row.get("date"),
    )
    try:
        raw = row.pop("_prepared_text", None)
        if raw is None:
            raw = evidence(crawl, row, blocks)
        row["_full_report"] = (
            registry().get(row["source"], {}).get("fetch_mode") == "full_text"
        )
        row.setdefault("_metrics", {})["words"] = len(E.clean(raw).split())
        opts = (
            {"resolve": lambda a: P.M.legacy(P.M.generated(a["topic"], a["id"]))}
            if preview
            else {"resolve": resolve} if resolve else {}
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
            "below_reader_threshold",
            "incomplete_generation",
            "thin_source",
            "unreliable_page",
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
        self.photos = photos.Photos.load(db)
        self.seen = set(self.prior)
        self.apply = os.getenv("ACENEWS_PUBLISH") == "1"
        self.report = Report(self.apply)
        self.history = H.History(db, self.apply)
        self.retry = []
        self.failed_feeds = []
        self.stop_reason = "queue_complete"
        self.position = 0
        self.saved = set()
        self.feed = feed.Later(db)

    def save(self, row):
        """Save an accepted article at once. A run takes hours, and what it has written
        must not be lost with the machine. One that fails is tried again at the end."""
        if not self.apply:
            return
        try:
            commit_article(self.db, row, True)
        except Exception as exc:
            print("::warning::ARTICLE NOT SAVED YET", row["id"], failure(exc))
            return
        self.saved.add(row["id"])
        self.feed.add(row["id"])
        print("ARTICLE SAVED", row["id"], "|", len(self.saved))

    def eligible(self, rows):
        # Lazy preflight keeps inaccessible pages out of the expensive writer queue.
        # Per-page restrictions must never blacklist an entire publisher.
        from .study import reader_score

        history = getattr(self, "history", None)
        # The exam desk already put the most useful events first.
        self.retry = queue = list(rows)
        self.position = 0
        while self.position < len(queue):
            row = queue[self.position]
            self.position += 1
            if self.gen.expired() or self.gen.remaining < 6:
                self.stop_reason = (
                    "time_budget" if self.gen.expired() else "call_budget"
                )
                break
            if row["id"] in self.seen:
                self.report.record(row, "duplicate", ["already_seen"])
                continue
            metrics = {}
            text = ""
            if history:
                # Paywalls are per article: a paid story is skipped on its own
                # (preflight "restricted") and the next one is always tried.
                if H.skip(history.rejected.get(H.key(row))):
                    self.report.record(
                        row, "cached", [history.rejected[H.key(row)]["reason"]]
                    )
                    continue
                history.delta[row["source"]]["attempts"] += 1
            try:
                text = evidence(self.crawl, row, self.blocks)
                candidate = dict(
                    row, category=row.get("_predicted_category", ""), _metrics=metrics
                )
                reader_score(candidate, text)
            except Exception as exc:
                # One odd page must never end a run of several hours.
                reason = (
                    str(exc)
                    if isinstance(exc, ValueError)
                    and str(exc)
                    in {
                        "restricted",
                        "robots_denied",
                        "robots_unavailable",
                        "blocked",
                        "source_unavailable",
                        "host_backoff",
                        "oversize",
                        "redirect_limit",
                        "thin_source",
                        "unreliable_page",
                        "below_reader_threshold",
                    }
                    else (
                        "network"
                        if isinstance(exc, (ValueError, requests.RequestException))
                        else "page_error"
                    )
                )
                if reason == "page_error":
                    print("PAGE ERROR", row["source"], type(exc).__name__)
                if isinstance(exc, Restricted):
                    metrics["access"] = exc.reason
                if history:
                    history.failure(
                        row,
                        (
                            "subscription"
                            if metrics.get("access") == "subscription"
                            else reason
                        ),
                        True,
                    )
                self.report.record(row, "preflight", [reason], **metrics)
                if reason not in {"blocked", "below_reader_threshold"}:
                    rescued = self.rescue(row, reason, text)
                    if rescued:
                        yield rescued
                continue
            if history:
                history.streak[row["source"]] = 0
            yield dict(candidate, _prepared_text=text)

    def rescue(self, row, reason="thin_source", first=""):
        """A thin or closed report is replaced by an open one of the same event from
        another outlet (a clustered sibling), which must pass the same access and
        reader checks. The first one is then cited as also reporting it."""
        from .study import reader_score

        siblings = row.get("_siblings") or []
        short = [(row, first)] if reason == "thin_source" and first else []
        for sib in siblings:
            if sib.get("id") in self.seen:
                continue
            text = ""
            try:
                text = evidence(self.crawl, sib, self.blocks)
                candidate = dict(
                    sib, category=sib.get("_predicted_category", ""), _metrics={}
                )
                reader_score(candidate, text)
            except Exception as exc:
                if text and str(exc) == "thin_source":
                    short.append((sib, text))
                continue
            others = [s for s in siblings if s is not sib]
            candidate["_cluster"] = [
                dict(label=s["source"], url=s["link"], date=s.get("date", ""))
                for s in [row, *others]
            ]
            candidate["_siblings"] = others
            print(
                "THIN SOURCE RESCUED" if reason == "thin_source" else "CLOSED SOURCE RESCUED",
                row["source"],
                "->",
                sib["source"],
            )
            return dict(candidate, _prepared_text=text)
        return self.together(row, short)

    def together(self, row, short):
        """An important event that two outlets each give only a few sentences: the longer
        report leads, the other one is its second source, and both are cited."""
        from .study import reader_score

        short = sorted(short, key=lambda item: -len(item[1].split()))
        for i, (lead, text) in enumerate(short):
            for other, more in short[i + 1 :]:
                about = set(keywords(lead["title"], [])) & set(E.norm(more).split())
                if (
                    len(more.split()) < C.SHORT_REPORT
                    or len(about) < 2
                    or reprint(text, more)
                    or not independent(
                        *(dict(label=r["source"], url=r["link"]) for r in (lead, other))
                    )
                ):
                    continue
                when = other["datetime"]
                candidate = dict(
                    lead,
                    category=lead.get("_predicted_category", ""),
                    _metrics={},
                    _joined=dates.dated(
                        dict(
                            label=other["source"],
                            url=other["link"],
                            date=when.date().isoformat(),
                            text=more,
                        ),
                        when,
                    ),
                )
                try:
                    reader_score(candidate, text)
                except ValueError:
                    continue
                rest = [r for r in [row, *(row.get("_siblings") or [])] if r["id"] != lead["id"]]
                candidate["_cluster"] = [
                    dict(label=r["source"], url=r["link"], date=r.get("date", "")) for r in rest
                ]
                candidate["_siblings"] = [r for r in rest if r["id"] not in (row["id"], other["id"])]
                print("SHORT REPORTS JOINED", lead["source"], "+", other["source"])
                return dict(candidate, _prepared_text=text)
        return None

    def second_report(self, row, reason):
        """An important event gets one more try from another outlet's report when
        the first draft was rejected. It waits a few places down the queue."""
        siblings = [s for s in row.get("_siblings") or [] if s.get("id") not in self.seen]
        if (
            not siblings
            or row.get("_second")
            or row.get("_desk_value", 0) < C.HERO
            or reason in {"unique", "below_reader_threshold", "blocked"}
        ):
            return
        first, *rest = siblings
        self.retry.insert(
            self.position + 4,
            dict(
                first,
                _second=True,
                _siblings=rest,
                _cluster=[
                    dict(label=s["source"], url=s["link"], date=s.get("date", ""))
                    for s in [row, *rest]
                ],
            ),
        )
        print("SECOND REPORT QUEUED", row["source"], "->", first["source"], "after", reason)

    def unavailable(self, row):
        self.report.record(
            row,
            "unavailable",
            attempt=2 if row.get("_retried") else 1,
            **row["_metrics"],
        )
        if not row.get("_retried"):
            self.seen.discard(row["id"])
            self.retry.append(dict(row, _retried=True))

    def feeds(self, name):
        source = registry()[name]
        rows = list(entries(self.crawl, source, self.blocks, self.failed_feeds))
        if isinstance(self.gen, AceBrain) and source["fetch_mode"] == "full_text":
            self.gen.research.index(rows)
        return self.fresh(rows)

    def further(self):
        """The reports of the day from the complete lists of more open outlets."""
        rows, outlets = [], 0
        for name, source in registry().items():
            if not source["further"]:
                continue
            try:
                found = list(entries(self.crawl, source, self.blocks, self.failed_feeds, further=True))
            except Exception as error:
                # One outlet that cannot be read must not cost the edition.
                print("::warning::SOURCE SKIPPED", name, type(error).__name__)
                continue
            rows += [row for row in found if row["id"] not in self.seen]
            outlets += bool(found)
        print("FURTHER REPORTS", len(rows), "from", outlets, "outlets")
        return rows

    def fresh(self, rows):
        """Those that are no article yet. Marks the pages that refused to be read before."""
        self.seen.update(
            S.existing_articles(
                self.db, (row["id"] for row in rows if row["id"] not in self.seen)
            )
        )
        fresh = [row for row in rows if row["id"] not in self.seen]
        self.history.load(fresh)
        for row in fresh:
            # A page that refused to be read still says that the event matters.
            record = self.history.rejected.get(H.key(row))
            if H.skip(record):
                row["_closed"] = record["reason"]
            elif record and record.get("tries"):
                row["_tried"] = True
        return fresh

    def process(self, row):
        uid = row["id"]
        if uid in self.seen or self.gen.remaining < 6:
            return {
                "_quality_pass": False,
                "_reject_reasons": ["already_seen_or_budget"],
            }
        self.seen.add(uid)
        metrics = row.setdefault("_metrics", {})
        before = dict(self.gen.stats) if isinstance(self.gen, AceBrain) else {}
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
            resolve=self.photos.resolve if hasattr(self, "photos") else None,
        )
        if isinstance(self.gen, AceBrain):
            for key in ("qwen_calls", "model_calls", "qwen_drafts"):
                metrics[key] = self.gen.stats[key] - before.get(key, 0)
        if data["status"] == "held":
            if hasattr(self, "history"):
                self.history.failure(row, data["quality_report"]["reasons"][0])
            pending = private.get("pending")
            issues = pending["issues"] if pending else data["quality_report"]["reasons"]
            if pending and self.apply and S.save_pending(self.db, uid, row, pending):
                self.report.data["pending_review"] += 1
            self.report.record(
                row, "pending_review" if pending else "held", issues, **metrics
            )
            self.second_report(row, data["quality_report"]["reasons"][0])
            return {
                "_quality_pass": False,
                "_reject_reasons": data["quality_report"]["reasons"],
            }
        self.report.record(
            row,
            "validated",
            warnings=data["quality_report"].get("warnings", []),
            **metrics,
        )
        if hasattr(self, "history"):
            self.history.delta[row["source"]]["passes"] += 1
        cited = {ref["url"] for ref in data.get("evidence_sources", [])}
        data["also_reported_by"] = [
            dict(label=s["label"], url=s["url"], date=s.get("date", ""))
            for s in row.get("_cluster") or []
            if s["url"] not in cited and not S.blocked(self.blocks, s["url"], s["label"])
        ]
        self.prior[uid] = (data["title"], private["facts"])
        if data["category"] == "World":
            data["category"] = "International"
        return {
            **data,
            "_quality_pass": True,
            "_private": private,
            "datetime": row["datetime"],
        }


def failure(exc):
    """A short reason for the public log. Never the text of a report."""
    reason = str(exc)
    return reason if re.fullmatch("[a-z_]{3,45}", reason) else type(exc).__name__


def already_saved(db, row):
    """An earlier try did save this article, only its answer was lost."""
    try:
        doc = db.collection(FIRESTORE_COLLECTION).document(row["id"]).get().to_dict() or {}
    except Exception:
        return False
    return all(doc.get(k) == row.get(k) for k in ("title", "content", "content_version"))


def commit_selected(db, articles, edition=False, before=0):
    """Save every article and return the saved ones. An article that fails its last
    check, or was published meanwhile, does not cost the others. An edition takes
    only fully reviewed study articles. before counts those the run saved already."""
    if os.getenv("ACENEWS_PUBLISH") != "1":
        return []
    saved, failed = [], []
    for row in articles:
        try:
            commit_article(db, row, edition)
            saved.append(row)
        except Exception as exc:
            if str(exc) == "stale_write" and already_saved(db, row):
                saved.append(row)
                continue
            failed.append(exc)
            print("::warning::ARTICLE NOT SAVED", row.get("id"), failure(exc))
    print("TOTAL ARTICLES SAVED", before + len(saved))
    if failed and not saved and not before:
        raise failed[0]
    if saved:
        feed.follow(db, [row["id"] for row in saved])
    return saved


def commit_article(db, row, edition=False):
    if not row.get("_quality_pass") or not row.get("quality_report", {}).get("passed"):
        raise ValueError("missing_quality_report")
    data = {k: v for k, v in row.items() if not k.startswith("_") and k != "datetime"}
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
    if edition or data.get("explanation_mode") == "acebrain_study":
        from .study import validate_edition

        validate_edition([row])
    S.save(db, row["id"], data, row["_private"])
