# -*- coding: utf-8 -*-
"""The complete lists of more open outlets: events that nobody else has, and open reports
for strong events."""

from datetime import datetime, timedelta
import re
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import current_affairs as news
import education as edu
from acenews import desk, publication as pub, quality
from acenews.fetch import clean, page_text
from test_desk import BILL, NOW, SAME, STATE, Gemini, row

# The other tests do without it, see conftest.
FURTHER = pub.Run.further
COIR = "Coir scheme extended till 2030-31 with outlay of Rs 459 crore"


def far(i, title, source="Economic Times", **extra):
    return row(100 + i, title, source, **extra)


def plan(gen, rows, further, prior=(), fresh=None):
    run = SimpleNamespace(
        prior={str(i): (t, []) for i, t in enumerate(prior)},
        report=SimpleNamespace(data={}),
        fresh=Mock(side_effect=fresh or (lambda rows: rows)),
    )
    queue = desk.plan(gen, run, rows, further=further)
    return queue, run.report.data["desk"], run


class Rated(Gemini):
    """Gives headlines without a number in brackets the value 80."""

    def ask(self, prompt, data, schema, **how):
        for h in data.get("headlines", ()):
            if "[" not in h["headline"]:
                h["headline"] += " [80]"
        return super().ask(prompt, data, schema, **how)


def test_an_event_that_no_rated_headline_has_is_rated_too():
    further = [
        far(1, COIR),
        far(2, "Centre extends coir scheme till 2030-31, outlay Rs 459 crore", "Times Now"),
        far(3, BILL.rsplit(" ", 1)[0], "ThePrint"),
        far(4, "Mumbai fish market reopens after protests by the Koli community", "Times Now"),
    ]
    assert [r["id"] for r in desk.unseen([row(1, BILL)], further)] == ["101"]
    gen = Rated(groups=[[COIR, further[1]["title"]]])
    queue, counts, _ = plan(gen, [row(1, BILL)], further)
    assert [r["title"] for r in queue] == [BILL, COIR] and counts["unseen"] == 1
    # The second report of the event is its replacement.
    assert [s["source"] for s in queue[1]["_siblings"]] == ["Times Now"]


def test_a_second_outlet_speaks_for_a_headline_without_keywords():
    one = far(1, "Philippine Congress approves Vicente Sotto as vice president", "Times Now")
    assert desk.rule_value(one)[0] < desk.UNSEEN_VALUE
    assert desk.unseen([], [one]) == []
    two = far(2, "Vicente Sotto approved as Philippine vice president", "India Today")
    assert [r["source"] for r in desk.unseen([], [one, two])] == ["India Today"]


def test_the_number_of_added_headlines_is_limited(monkeypatch):
    monkeypatch.setattr(desk, "UNSEEN_LIMIT", 2)
    names = ("Coir", "Shipping", "Seeds", "Tribunal")
    rows = [far(i, f"{name} Bill cleared by the Union Cabinet") for i, name in enumerate(names)]
    monkeypatch.setattr(desk, "SAME_EVENT", 0.9)
    assert len(desk.unseen([], rows)) == 2


def test_a_strong_event_behind_a_paywall_gets_an_open_report():
    paid = row(1, "Coir Udyami scheme extended to 2030-31, Rs 459 crore outlay [90]", "The Hindu", _outlet_closed=True)
    other = far(2, "Coir scheme outlay of Rs 459 crore is too small, say exporters", "Mint")
    gen = Gemini(groups=[[paid["title"], COIR]])
    [event], counts, _ = plan(gen, [paid], [far(1, COIR), other])
    assert event["source"] == "Economic Times" and event["link"].endswith("/101")
    assert counts["more_reports"] == 1 and counts["closed_only"] == 0
    # The event keeps the value it was given. A report found later does not raise it.
    assert event["_desk_value"] == 92 and event["_predicted_category"] == "National"
    assert [c["label"] for c in event["_cluster"]] == ["The Hindu"]


def test_an_open_report_stays_first_and_the_new_ones_replace_it():
    rows = [row(1, BILL, "Deccan Herald")]
    further = [far(1, BILL.rsplit(" ", 1)[0], "ThePrint"), far(2, SAME.rsplit(" ", 1)[0], "Deccan Herald")]
    gen = Gemini(groups=[[BILL, further[0]["title"]]])
    [event], _, _ = plan(gen, rows, further)
    # ThePrint ranks above the Deccan Herald, but only this one's headline was judged.
    assert event["source"] == "Deccan Herald"
    assert [s["source"] for s in event["_siblings"]] == ["ThePrint"]


def test_reports_of_another_event_are_not_taken():
    rows = [row(1, BILL)]
    alike = far(1, "Bill to raise Karnataka High Court strength to 75 judges sought in Parliament", "ThePrint")
    queue, counts, _ = plan(Gemini(), rows, [alike])
    assert counts["more_reports"] == 0 and queue[0]["_siblings"] == []
    # Without an answer only a very similar headline counts.
    twin = far(2, BILL.rsplit(" ", 1)[0], "Mint")
    gen = Gemini(fail=[None, None, edu.Unavailable("down")])
    queue, counts, _ = plan(gen, rows, [alike, twin])
    assert [s["source"] for s in queue[0]["_siblings"]] == ["Mint"]


def test_weak_events_and_known_pages_cost_nothing():
    further = [far(1, STATE.rsplit(" ", 1)[0], "ThePrint")]
    gen = Gemini()
    queue, counts, run = plan(gen, [row(1, STATE)], further)
    assert counts["more_reports"] == 0 and not any(p == desk.GROUP for p, _ in gen.calls)
    # A page that is an article already, or that refused to be read, is no replacement.
    known = far(2, BILL.rsplit(" ", 1)[0], "Mint")
    shut = far(3, SAME.rsplit(" ", 1)[0], "ThePrint", _closed="subscription")
    gen = Gemini(groups=[[BILL, known["title"], shut["title"]]])
    queue, _, run = plan(gen, [row(1, BILL)], [known, shut], fresh=lambda rows: [r for r in rows if r["source"] != "Mint"])
    assert queue[0]["_siblings"] == [] and [c["label"] for c in queue[0]["_cluster"]] == ["ThePrint"]


def test_trouble_with_the_lists_does_not_cost_the_edition(capsys):
    broken = Mock(side_effect=ConnectionError("the line was lost"))
    further = [far(1, COIR), far(2, BILL.rsplit(" ", 1)[0], "ThePrint")]
    gen = Gemini(groups=[[BILL, further[1]["title"]]])
    queue, counts, _ = plan(gen, [row(1, BILL), row(2, STATE)], further, fresh=broken)
    assert [r["title"] for r in queue] == [BILL, STATE] and counts["unseen"] == counts["more_reports"] == 0
    assert broken.call_count == 2 and capsys.readouterr().out.count("complete lists failed ConnectionError") == 2


def test_without_further_lists_nothing_changes():
    run = SimpleNamespace(prior={}, report=SimpleNamespace(data={}))
    assert len(desk.plan(Gemini(), run, [row(1, BILL)])) == 1
    assert run.report.data["desk"]["unseen"] == run.report.data["desk"]["more_reports"] == 0


def test_every_open_list_is_known_and_reachable(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    registry, hosts = pub.registry(), pub.crawler(set()).hosts
    outlets = {name for name, *_ in news.OPEN_SITEMAPS}
    for name, url, sections in news.OPEN_SITEMAPS:
        assert (url, sections) in registry[name]["further"]
        assert re.compile(sections) and url.split("/")[2] in hosts and name in news.SOURCE_PRIORITY
    assert len(outlets) >= 19 and outlets - quality.PRIORITY == {"Asianet Newsable"}
    # They are not among the lists that are rated headline by headline.
    assert registry["India Today"]["feeds"] == registry["India Today"]["sitemaps"] == []
    assert registry["Economic Times"]["feeds"] and len(registry["Economic Times"]["further"]) == 2


@pytest.mark.parametrize("outlet, path, wanted", [
    ("Economic Times", "/news/india/coir-scheme/articleshow/1.cms", True),
    ("Economic Times", "/news/international/us/a-lottery/articleshow/1.cms", False),
    ("Economic Times", "/astrology/horoscope/today/articleshow/1.cms", False),
    ("Economic Times", "/news/sports/a-match/articleshow/1.cms", False),
    ("Economic Times", "/markets/stocks/news/sebi-rules/articleshow/1.cms", True),
    ("Mint", "/news/india/a-policy-1.html", True),
    ("Mint", "/money/personal-finance/a-tip-1.html", False),
    ("Devdiscourse", "/article/headlines/1-a-report", True),
    ("Devdiscourse", "/article/entertainment/1-a-film", False),
    ("The Statesman", "/cities/kolkata/a-road-1.html", False),
    ("India Today", "/horoscopes/story/today-1", False),
])
def test_city_pages_films_and_tips_stay_out(outlet, path, wanted):
    assert any(name == outlet and re.match(s, path) for name, _, s in news.OPEN_SITEMAPS) is wanted


def test_further_reads_only_the_complete_lists(monkeypatch, capsys):
    lists = {
        "Mint": dict(name="Mint", further=[("https://mint.example/map.xml", "/news")], feeds=["https://mint.example/feed"]),
        "ThePrint": dict(name="ThePrint", further=[("https://print.example/map.xml", "/india")], feeds=[]),
        "NASA": dict(name="NASA", further=[], feeds=["https://nasa.example/feed"]),
        "LiveLaw": dict(name="LiveLaw", further=[("https://law.example/map.xml", "/top")], feeds=[]),
    }
    monkeypatch.setattr(pub, "registry", lambda: lists)
    read = []

    def entries(crawl, source, blocks, failures, further=False):
        read.append((source["name"], further))
        if source["name"] == "ThePrint":
            raise RuntimeError("broken")
        return [dict(id=source["name"] + str(i)) for i in range(2)]

    monkeypatch.setattr(pub, "entries", entries)
    run = SimpleNamespace(crawl=None, blocks=set(), failed_feeds=[], seen={"Mint1"})
    assert [r["id"] for r in FURTHER(run)] == ["Mint0", "LiveLaw0", "LiveLaw1"]
    # An outlet that fails costs only itself, and nothing is looked up in Firestore.
    assert read == [("Mint", True), ("ThePrint", True), ("LiveLaw", True)]
    assert "SOURCE SKIPPED ThePrint" in capsys.readouterr().out


STORY = "".join(f"<p>{'The board cleared the plan for ports in the second quarter of the year. ' * 4}</p>" for _ in range(4))


@pytest.mark.parametrize("line", [
    "(ADVERTORIAL DISCLAIMER: The above press release has been provided by PNN. ANI will not be responsible.)",
    "(Disclaimer: The above press release comes to you under an arrangement with PRNewswire.)",
    "Note to the Reader: This article is part of a promotional consumer connect initiative and is created by the brand.",
    "ValueAd Initiative content is a paid-for, sponsored article.",
    "This article is sponsored content and does not involve our journalists.",
])
def test_paid_releases_are_no_reports(line):
    with pytest.raises(ValueError, match="unreliable_page"):
        page_text(f"<html><body><article>{STORY}<p>{line}</p></article></body></html>")


def test_a_menu_with_press_releases_does_not_close_the_page():
    menu = "<nav><a>Submit press release</a><a>Sponsored</a><a>ThePrint ValueAd Initiative</a></nav>"
    said = "<p>The scheme was announced in a press release by the ministry on Tuesday evening.</p>"
    text = page_text(f"<html><body>{menu}<article>{STORY}{said}</article></body></html>")
    assert "press release by the ministry" in text and "Submit" not in text


@pytest.mark.parametrize("line", [
    "(Except for the headline, this article has not been edited by FPJ's editorial team and is auto-generated from an agency feed.)",
    "(This report has been published as part of the auto-generated syndicate wire feed. Apart from the headline, no editing has been done.)",
    "This story has not been edited by our staff and is published from a syndicated feed.",
])
def test_the_note_under_an_agency_report_is_cut_off(line):
    text = clean(page_text(f"<html><body><article>{STORY}<p>{line}</p></article></body></html>"))
    assert text.endswith("of the year.") and "feed" not in text


def test_only_agency_reports_are_taken_from_an_outlet_that_rewrites_releases(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    assert pub.registry()["Devdiscourse"]["agency_only"] and not pub.registry()["ThePrint"]["agency_only"]

    def page(author):
        return (f'<html><script type="application/ld+json">{{"@type": "NewsArticle", "author": {{\n "@type": "Person",\n'
                f' "name": "{author}"\n }}}}</script><body><article>{STORY}</article></body></html>')

    report = dict(id="1", source="Devdiscourse", link="https://www.devdiscourse.com/article/headlines/1")
    for author in ("Reuters", "PTI", "ANI"):
        crawl = Mock(get=Mock(return_value=Mock(text=page(author))))
        assert "cleared the plan" in pub.evidence(crawl, dict(report), set())
    crawl = Mock(get=Mock(return_value=Mock(text=page("Devdiscourse News Desk"))))
    with pytest.raises(ValueError, match="unreliable_page"):
        pub.evidence(crawl, dict(report), set())
