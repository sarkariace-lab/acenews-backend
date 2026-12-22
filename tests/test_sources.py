"""Several feeds per outlet, full-text feeds, and replacement of closed reports."""

from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
import requests

import current_affairs as news
from acenews import fetch, history, publication as pub, quality, study
from acenews.reporting import Report
from test_acebrain import ROW
from test_bottlenecks import eligible_run

STAMP = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")


def feed(*items):
    body = "".join(
        f"<item><title>{title}</title><link>{link}</link><pubDate>{STAMP}</pubDate>"
        f"<description>{summary}</description>"
        + (f"<content:encoded><![CDATA[{story}]]></content:encoded>" if story else "")
        + "</item>"
        for title, link, summary, story in items
    )
    xml = (
        '<?xml version="1.0"?><rss version="2.0" '
        'xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>'
        f"<title>x</title>{body}</channel></rss>"
    )
    return Mock(content=xml.encode(), status_code=200)


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    monkeypatch.setattr(pub.time, "sleep", lambda s: None)


def crawl(answers):
    c = Mock(hosts={"newsonair.gov.in", "www.newsonair.gov.in"})

    def get(url, **_):
        answer = answers[url]
        if isinstance(answer, Exception):
            raise answer
        return answer

    c.get.side_effect = get
    return c


def outlet(*feeds, **extra):
    return dict(name="Akashvani News", feed=feeds[0], feeds=list(feeds), base_url="https://newsonair.gov.in",
                fetch_mode="full_text", blocked=False, **extra)


def test_government_broadcasters_and_open_papers_are_registered():
    reg = pub.registry()
    assert {"PIB", "Akashvani News", "DD News", "The Hindu", "Indian Express", "LiveLaw"} <= set(reg)
    assert len(reg["DD News"]["feeds"]) >= 6 and reg["DD News"]["full_text_feed"]
    assert not reg["The Hindu"]["full_text_feed"] and "ESPN" not in reg
    # Every outlet that is written up may stand as a single source and has a rank.
    for name in ("Akashvani News", "DD News", "The Hindu BusinessLine", "Mint", "LiveLaw", "Deccan Herald"):
        assert name in news.SOURCE_PRIORITY
        assert quality.can_use_primary(dict(source=name, _full_report=True), 400)
    hosts = pub.crawler(set()).hosts
    assert {"newsonair.gov.in", "www.newsonair.gov.in", "ddnews.gov.in"} <= hosts


def test_all_feeds_of_an_outlet_are_read_once_per_story():
    a, b = "https://www.newsonair.gov.in/a", "https://www.newsonair.gov.in/b"
    link = "https://newsonair.gov.in/story-{}"
    c = crawl({
        a: feed(("Cabinet clears a new port policy", link.format(1), "s", ""),
                ("Exports rise in November", link.format(2), "s", "")),
        b: feed(("Exports rise in November", link.format(2), "s", ""),
                ("India wins archery gold", link.format(3), "s", "")),
    })
    rows = list(pub.entries(c, outlet(a, b), set()))
    assert [r["link"][-1] for r in rows] == ["1", "2", "3"]
    assert all("source_text" not in r for r in rows)


def test_full_text_feed_supplies_the_report_without_opening_the_page():
    url = "https://www.newsonair.gov.in/a"
    story = "<p>" + " ".join(f"word{i}" for i in range(200)) + "</p><p>Second paragraph.</p>"
    c = crawl({url: feed(("Cabinet clears a new port policy", "https://newsonair.gov.in/1",
                          " ".join(["long"] * 200), story))})
    [row] = pub.entries(c, outlet(url, full_text_feed=True), set())
    assert row["_feed_words"] == 202 and len(row["rss_summary"].split()) == 60
    text = pub.evidence(c, row, set())
    assert text.startswith("word0 word1") and text.endswith("Second paragraph.")
    assert c.get.call_count == 1


@pytest.mark.parametrize("html", [
    '<div dir="auto">The cabinet cleared the <b>port</b> policy.</div>\n<div>\xa0</div><div>It covers 12 ports.</div>',
    "<div><div>The cabinet cleared the <b>port</b> policy.</div>It covers 12 ports.</div>",
    "The cabinet cleared the port policy.<br><br>It covers 12 ports.<script>x()</script>",
    "<figure><figcaption>Photo</figcaption></figure><p>The cabinet cleared the port policy.</p><p>It covers 12 ports.</p>",
])
def test_feed_paragraphs_may_use_any_markup(html):
    assert fetch.feed_text(html) == "The cabinet cleared the port policy.\nIt covers 12 ports."


def test_one_dead_feed_does_not_lose_the_outlet_and_a_dead_outlet_ends_early():
    urls = [f"https://www.newsonair.gov.in/{i}" for i in range(5)]
    down = requests.ConnectTimeout("slow")
    good = feed(("Exports rise in November", "https://newsonair.gov.in/2", "s", ""))
    failures = []
    c = crawl({urls[0]: down, urls[1]: good})
    assert len(list(pub.entries(c, outlet(*urls[:2]), set(), failures))) == 1
    assert failures == [dict(source="Akashvani News", reason="ConnectTimeout", status=None)]
    c = crawl(dict.fromkeys(urls, down))
    assert not list(pub.entries(c, outlet(*urls), set(), failures))
    assert {call.args[0] for call in c.get.call_args_list} == set(urls[:3]) and len(failures) == 1


def test_closed_report_is_replaced_by_the_open_one_of_the_event(monkeypatch, capsys):
    r = eligible_run()
    paid = dict(ROW, id="paid", source="The Hindu", link="https://www.thehindu.com/x")
    free = dict(ROW, id="free", source="DD News", link="https://ddnews.gov.in/x")
    paid.update(_siblings=[free], _cluster=[dict(label="DD News", url=free["link"], date="")])

    def evidence(crawl, row, blocks):
        if row["source"] == "The Hindu":
            raise fetch.Restricted("subscription")
        return "open report"

    monkeypatch.setattr(pub, "evidence", evidence)
    monkeypatch.setattr(study, "reader_score", lambda row, text: (90, "polity"))
    [out] = list(r.eligible([paid]))
    assert out["source"] == "DD News" and out["_prepared_text"] == "open report"
    assert [c["label"] for c in out["_cluster"]] == ["The Hindu"]
    assert "CLOSED SOURCE RESCUED The Hindu -> DD News" in capsys.readouterr().out


def test_important_event_gets_one_more_try_from_another_outlet(monkeypatch):
    r = eligible_run()
    r.seen = set()
    other = dict(ROW, id="other", source="Deccan Herald", link="https://www.deccanherald.com/x", _desk_value=90)
    first = dict(ROW, id="first", source="DD News", _desk_value=90, _siblings=[other])
    rest = [dict(ROW, id=str(i), link=f"https://example.org/{i}", _desk_value=60) for i in range(8)]
    monkeypatch.setattr(pub, "evidence", lambda *a: "report")
    monkeypatch.setattr(study, "reader_score", lambda row, text: (90, "polity"))
    order = []
    for row in r.eligible([first, *rest]):
        order.append(row["id"])
        r.seen.add(row["id"])
        # Every draft is rejected here.
        r.second_report(row, "headline")
    assert order == ["first", "0", "1", "2", "3", "other", "4", "5", "6", "7"]


@pytest.mark.parametrize("change, reason", [
    (dict(_desk_value=60), "headline"),
    (dict(_second=True), "headline"),
    (dict(_siblings=[]), "headline"),
    (dict(), "unique"),
])
def test_no_second_try_for_weak_repeated_or_single_reports(change, reason):
    r = eligible_run()
    r.retry, r.position = [], 0
    row = dict(ROW, _desk_value=90, _siblings=[dict(ROW, id="other")])
    r.second_report({**row, **change}, reason)
    assert r.retry == []


def test_feeds_keep_refused_pages_as_a_sign_of_importance():
    r = eligible_run()
    r.seen, r.failed_feeds, r.db = set(), [], Mock()
    r.history = Mock(rejected={})
    rows = [dict(ROW, id="a", link="https://x.example/a"), dict(ROW, id="b", link="https://x.example/b")]
    r.history.rejected[history.key(rows[0])] = dict(reason="subscription", code_version="old")
    original = pub.entries, pub.S.existing_articles
    try:
        pub.entries = lambda *a: iter(rows)
        pub.S.existing_articles = lambda db, ids: set(ids) & {"none"}
        got = r.feeds("The Hindu")
    finally:
        pub.entries, pub.S.existing_articles = original
    assert [(x["id"], x.get("_closed")) for x in got] == [("a", "subscription"), ("b", None)]


def test_run_stops_when_every_model_is_out_of_daily_requests(monkeypatch, tmp_path, capsys):
    from acenews import desk, storage

    monkeypatch.setenv("ACENEWS_PUBLISH", "0")
    monkeypatch.delenv("ACENEWS_REPORT", raising=False)
    monkeypatch.setattr(news, "GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(news, "initialize_firebase", lambda: Mock())
    monkeypatch.setattr(news.time, "sleep", lambda _: None)
    monkeypatch.setattr(storage, "blocklist", lambda _: set())
    monkeypatch.setattr(storage, "prior_articles", lambda _: {})
    monkeypatch.setattr(pub.Run, "feeds", lambda *args: [])
    rows = [dict(ROW, id=str(i), link=f"https://example.org/{i}") for i in range(5)]
    monkeypatch.setattr(desk, "plan", lambda *args: rows)
    monkeypatch.setattr(pub, "evidence", lambda *a: "report")
    monkeypatch.setattr(study, "reader_score", lambda row, text: (90, "polity"))
    monkeypatch.setattr(news, "gemini_available", lambda: False)
    tried = []

    def process(row, run):
        tried.append(row["id"])
        row.setdefault("_metrics", {})
        return dict(_quality_pass=False, _reject_reasons=["generation_unavailable"])

    monkeypatch.setattr(news, "process_article", process)
    with pytest.raises(RuntimeError, match="Generation service unavailable"):
        news.main()
    assert tried == ["0"] and "gemini_quota" in capsys.readouterr().out
