"""The complete list of a newspaper's reports.

A feed shows the last 10 to 100 of them. At midnight the national feed of The Hindu
reached back less than four hours, so what it had reported in the morning was never seen.
A news sitemap is declared in robots.txt for news readers. It gives the address, headline
and time of every report of about two days."""

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import html
import re
from urllib.parse import urlsplit

import feedparser

from . import config as C

# One day and a margin, so that two nightly editions overlap.
HOURS = C.setting("sitemap_hours", 30)


def _field(block, tag):
    found = re.search(rf"<{tag}>(.*?)</{tag}>", block, re.S)
    text = re.sub(r"<!\[CDATA\[|\]\]>", "", found.group(1)) if found else ""
    return " ".join(html.unescape(text).split())


def _time(text):
    try:
        when = datetime.fromisoformat(re.sub(r"\.\d+", "", text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else None


def listed(content, sections, now=None):
    """The recent reports of the wanted sections, in the form of feed entries."""
    now = now or datetime.now(timezone.utc)
    found = []
    for block in re.findall(r"<url>(.*?)</url>", content.decode("utf-8", "replace"), re.S):
        link, title = _field(block, "loc"), _field(block, "news:title")
        when = _time(_field(block, "news:publication_date"))
        if (
            title
            and when
            and re.match(sections, urlsplit(link).path)
            and timedelta(hours=-1) <= now - when <= timedelta(hours=HOURS)
        ):
            found.append(
                feedparser.FeedParserDict(
                    link=link,
                    title=html.escape(title),
                    published=format_datetime(when),
                    published_parsed=when.astimezone(timezone.utc).timetuple(),
                )
            )
    return found
