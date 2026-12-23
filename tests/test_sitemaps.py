# -*- coding: utf-8 -*-
"""News sitemaps give the whole day of a newspaper. Feeds showed only its last hours."""

from datetime import datetime, timedelta, timezone
import re
from unittest.mock import Mock

import pytest

import current_affairs as news
from acenews import desk, publication as pub, quality, research, sitemaps
from acenews.fetch import FetchFailure, clean

NOW = datetime.now(timezone.utc).replace(microsecond=0)
IST = timezone(timedelta(hours=5, minutes=30))
HOST = "https://www.thehindu.com"
SECTIONS = r"/(?:news/national|business/(?!markets/))"


def item(path, title, hours, stamp=None):
    when = stamp or (NOW - timedelta(hours=hours)).astimezone(IST).isoformat()
    return (
        f"<url>\n<loc>{HOST}{path}</loc><image:image><image:loc>https://img.example/a.jpg</image:loc>"
        f"<image:title>A picture</image:title></image:image><news:news><news:publication>"
        f"<news:name>The Hindu</news:name></news:publication><news:publication_date>{when}"
        f"</news:publication_date><news:title>{title}</news:title></news:news></url>"
    )


def sitemap(*items):
    return ("<urlset>" + "".join(items) + "</urlset>").encode()


def test_only_recent_reports_of_the_wanted_sections_are_listed():
    found = sitemaps.listed(
        sitemap(
            item("/news/national/kerala/cabinet/article1.ece", "Cabinet clears wetland\n policy &amp; map", 20),
            item("/news/cities/Delhi/road/article2.ece", "Road closed for repairs in Delhi", 1),
            item("/business/markets/rupee/article3.ece", "Rupee gains against the US dollar", 1),
            item("/business/Economy/rbi/article4.ece", "<![CDATA[RBI’s panel < 5 members & a chair]]>", 2),
            item("/news/national/old/article5.ece", "A report of the day before yesterday", 31),
            item("/news/national/none/article6.ece", "", 2),
            item("/news/national/undated/article7.ece", "A report without a time zone", 0, "2026-12-22T10:00:00"),
            item("/news/national/wrong/article8.ece", "A report with a broken date", 0, "yesterday"),
        ),
        SECTIONS,
    )
    assert [e.link.rsplit("/", 1)[1] for e in found] == ["article1.ece", "article4.ece"]
    assert found[0].title == "Cabinet clears wetland policy &amp; map"
    assert datetime(*found[0].published_parsed[:6], tzinfo=timezone.utc) == NOW - timedelta(hours=20)
    assert found[0].published.endswith("+0530"), "the date is written like in a feed"


@pytest.mark.parametrize("stamp", ["2026-12-23T02:15:25.884Z", "2026-12-23T07:45:25+05:30"])
def test_both_ways_to_write_the_time_are_read(stamp):
    now = datetime(2026, 12, 23, 3, tzinfo=timezone.utc)
    entry, = sitemaps.listed(sitemap(item("/news/national/a/article1.ece", "The headline", 0, stamp)), SECTIONS, now)
    assert entry.published_parsed[:6] == (2026, 12, 23, 2, 15, 25)


FEED = f"""<rss version="2.0"><channel><item><title>Cabinet clears wetland policy</title>
<link>{HOST}/news/national/kerala/cabinet/article1.ece</link><description>The new policy covers 40 lakes.</description>
<pubDate>{(NOW - timedelta(hours=2)).strftime("%a, %d %b %Y %H:%M:%S +0000")}</pubDate></item></channel></rss>""".encode()
MAP = sitemap(
    item("/news/national/kerala/cabinet/article1.ece", "Cabinet clears wetland policy", 2),
    item("/news/national/isro/article9.ece", "ISRO tests the crew module after splashdown &amp; recovery", 14),
)


def outlet(**changes):
    return dict(pub.registry()["The Hindu"], feeds=[HOST + "/feed.rss"], sitemaps=[(HOST + "/all.xml", SECTIONS)], **changes)


def crawl(pages):
    def get(url):
        if isinstance(pages[url], Exception):
            raise pages[url]
        return Mock(content=pages[url], status_code=200)

    return Mock(hosts={"www.thehindu.com"}, get=Mock(side_effect=get))


def test_the_sitemap_adds_what_the_feed_no_longer_shows():
    rows = list(pub.entries(crawl({HOST + "/feed.rss": FEED, HOST + "/all.xml": MAP}), outlet(), set()))
    assert [r["title"] for r in rows] == [
        "Cabinet clears wetland policy",
        "ISRO tests the crew module after splashdown & recovery",
    ]
    assert "40 lakes" in rows[0]["rss_summary"], "the entry with a summary is kept"
    assert rows[1]["datetime"] == (NOW - timedelta(hours=14)).replace(tzinfo=None)
    assert rows[1]["rss_summary"] == "" and rows[1]["source"] == "The Hindu"


def test_a_closed_sitemap_costs_only_itself(monkeypatch):
    monkeypatch.setattr(pub.time, "sleep", lambda *_: None)
    failures = []
    pages = {HOST + "/feed.rss": FEED, HOST + "/all.xml": FetchFailure("source_unavailable", 403)}
    rows = list(pub.entries(crawl(pages), outlet(), set(), failures))
    assert len(rows) == 1 and failures[0]["status"] == 403


def test_every_listed_outlet_is_known_and_reachable(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    registry, hosts = pub.registry(), pub.crawler(set()).hosts
    for name, url, sections in news.NEWS_SITEMAPS:
        assert (url, sections) in registry[name]["sitemaps"]
        assert re.compile(sections) and url.split("/")[2] in hosts
        assert name in news.SOURCE_PRIORITY and name in quality.PRIORITY
    assert registry["The Tribune"]["feeds"] == []
    assert registry["The Tribune"]["base_url"] == "https://www.tribuneindia.com"
    # The longer lists have to fit into what the desk reads.
    assert desk.READ_LIMIT >= 2000


@pytest.mark.parametrize("outlet, path, wanted", [
    ("The Hindu", "/news/national/karnataka/plan/article1.ece", True),
    ("The Hindu", "/sci-tech/science/isro/article1.ece", True),
    ("The Hindu", "/news/cities/chennai/rain/article1.ece", False),
    ("The Hindu", "/business/markets/rupee/article1.ece", False),
    ("Hindustan Times", "/world-news/un-chief-101.html", True),
    ("Hindustan Times", "/world-news/us-news/a-shooting-101.html", False),
    ("Deccan Herald", "/india/parliament-logjam-ends-42", True),
    ("Deccan Herald", "/india/karnataka/bengaluru/traffic-42", False),
    ("The Tribune", "/news/india/envoy-named/", True),
    ("The Tribune", "/news/business/a-press-release/", False),
])
def test_city_news_and_press_releases_stay_out(outlet, path, wanted):
    assert any(name == outlet and re.match(s, path) for name, _, s in news.NEWS_SITEMAPS) is wanted


def test_the_agency_frame_is_not_part_of_the_report():
    text = clean(
        "New Delhi [India], December 22 (ANI): India and Nepal reviewed their defence ties on Tuesday.\n"
        "Both sides discussed joint exercises. (ANI)\n"
        "(This content is sourced from a syndicated feed and is published as received. The Tribune assumes "
        "no responsibility or liability for its accuracy, completeness, or content.)"
    )
    assert text == "India and Nepal reviewed their defence ties on Tuesday. Both sides discussed joint exercises."


def test_closed_papers_do_not_use_up_the_search_for_a_second_source(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    title = "ISRO tests crew module splashdown system"
    report = "ISRO tests of the crew module splashdown system were watched by the Navy. " * 6
    crawl = Mock()
    crawl.get.side_effect = lambda url: Mock(url=url, text=f"<article><p>{report}</p></article>")
    finder = research.Research(set(), crawl)
    now = datetime.now()
    row = lambda name, host, **more: dict(
        source=name, link=f"https://{host}/story", title=title, date="today", datetime=now, rss_summary="", **more
    )
    finder.index(
        [row(f"Closed {n}", f"closed{n}.example", _outlet_closed=True) for n in range(3)]
        + [row("The Tribune", "www.tribuneindia.com")]
    )
    found = list(finder.related(
        dict(label="Akashvani News", url="https://newsonair.gov.in/1"), research.keywords(title, []), "Another text", frozenset()
    ))
    assert [r["label"] for r in found] == ["The Tribune"] and crawl.get.call_count == 1
