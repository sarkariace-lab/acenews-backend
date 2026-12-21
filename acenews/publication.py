"""Scheduled and backfill publisher. Source pages never enter public documents."""

import os, hashlib, time, requests
from datetime import datetime, timezone
from urllib.parse import urlsplit
import feedparser
from bs4 import BeautifulSoup
from acenews import config as C, editor as E, storage as S, pipeline as P
from acenews.fetch import Crawler, Restricted, canonical, page_text
from education import Unavailable
from .research import Research
from . import history as H
from .reporting import Report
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


def entries(crawl, s, blocks, failures=None):
    if not active(s, blocks):
        return
    items = []
    for attempt in range(3):
        try:
            response = crawl.get(s["feed"])
            items = feedparser.parse(response.content).entries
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
                if failures is not None:
                    failures.append(
                        dict(
                            source=s["name"],
                            reason=reason or type(exc).__name__,
                            status=getattr(exc, "status", None),
                        )
                    )
                return
            time.sleep(2**attempt)
    if not items and failures is not None:
        failures.append(dict(source=s["name"], reason="empty_feed", status=None))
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
            "below_reader_threshold",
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
        self.report = Report(self.apply)
        self.history = H.History(db, self.apply)
        self.retry = []
        self.failed_feeds = []
        self.stop_reason = "queue_complete"

    def eligible(self, rows):
        # Lazy preflight keeps inaccessible pages out of the expensive writer queue.
        # Per-page restrictions must never blacklist an entire publisher.
        from .study import reader_score

        history = getattr(self, "history", None)
        # Prefer accessible sources, but only within windows of 10 so the
        # weighted category mix from the balanced queue survives.
        queue = [
            row
            for start in range(0, len(rows), 10)
            for row in sorted(
                rows[start : start + 10],
                key=lambda r: r.get("_access_score", 0.5),
                reverse=True,
            )
        ]
        self.retry = queue
        for row in queue:
            if self.gen.expired() or self.gen.remaining < 6:
                self.stop_reason = (
                    "time_budget" if self.gen.expired() else "call_budget"
                )
                break
            if row["id"] in self.seen:
                self.report.record(row, "duplicate", ["already_seen"])
                continue
            metrics = {}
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
            except (ValueError, requests.RequestException) as exc:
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
                        "below_reader_threshold",
                    }
                    else "network"
                )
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
                if reason == "thin_source":
                    rescued = self.rescue(row)
                    if rescued:
                        yield rescued
                continue
            if history:
                history.streak[row["source"]] = 0
            yield dict(candidate, _prepared_text=text)

    def rescue(self, row):
        """A thin report is replaced by a fuller report of the same event from
        another outlet (a clustered sibling), which must pass the same access
        and reader checks. The thin one is then cited as also reporting it."""
        from .study import reader_score

        siblings = row.get("_siblings") or []
        for sib in siblings:
            if sib.get("id") in self.seen:
                continue
            try:
                text = evidence(self.crawl, sib, self.blocks)
                candidate = dict(
                    sib, category=sib.get("_predicted_category", ""), _metrics={}
                )
                reader_score(candidate, text)
            except (ValueError, requests.RequestException):
                continue
            others = [s for s in siblings if s is not sib]
            candidate["_cluster"] = [
                dict(label=s["source"], url=s["link"], date=s.get("date", ""))
                for s in [row, *others]
            ]
            candidate.pop("_siblings", None)
            print("THIN SOURCE RESCUED", row["source"], "->", sib["source"])
            return dict(candidate, _prepared_text=text)
        return None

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
        self.seen.update(
            S.existing_articles(
                self.db, (row["id"] for row in rows if row["id"] not in self.seen)
            )
        )
        fresh = [row for row in rows if row["id"] not in self.seen]
        self.history.load(fresh)
        return [
            row for row in fresh if not H.skip(self.history.rejected.get(H.key(row)))
        ]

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
        if data.get("explanation_mode") == "acebrain_study":
            from .study import validate_edition

            validate_edition([row])
        S.save(db, row["id"], data, row["_private"])
        saved += 1
    print("TOTAL ARTICLES SAVED", saved)
