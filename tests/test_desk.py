"""The exam desk: events are chosen for their exam value and written from open pages."""

from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import current_affairs as news
import education as edu
from acenews import desk

NOW = datetime(2026, 12, 23, 6)


def row(i, title, source="DD News", **extra):
    return dict(
        id=str(i),
        title=title,
        source=source,
        link=f"https://{source.lower().replace(' ', '')}.example/{i}",
        date="Wed, 23 Dec 2026 05:00:00 +0000",
        datetime=NOW - timedelta(minutes=i),
        rss_summary="",
        **extra,
    )


class Gemini:
    """Rates by the number in brackets at the end of a title and groups as told."""

    def __init__(self, groups=(), fail=(), final=None):
        self.groups, self.fail, self.final = groups, list(fail), final or {}
        self.calls, self.how = [], {}
        self.remaining = 100

    def expired(self):
        return False

    def ask(self, prompt, data, schema, **how):
        self.calls.append((prompt, data))
        self.how[prompt] = how
        if self.fail:
            exc = self.fail.pop(0)
            if exc:
                raise exc
        if prompt == desk.GROUP:
            ids = {h["headline"]: h["id"] for c in data["clusters"] for h in c}
            return dict(
                events=[
                    dict(name="event", ids=[ids[t] for t in g])
                    for g in self.groups
                    if set(g) <= set(ids)
                ]
            )
        return dict(
            ratings=[
                dict(
                    id=h["id"],
                    start=" ".join(h["headline"].split()[:3]),
                    value=(prompt == desk.RANK and self.final.get(h["headline"]))
                    or int(h["headline"].rsplit("[", 1)[1][:-1]),
                    category="Sports" if "final" in h["headline"] else "National",
                )
                for h in data["headlines"]
            ]
        )


def plan(gen, rows, prior=()):
    run = SimpleNamespace(
        prior={str(i): (t, []) for i, t in enumerate(prior)},
        report=SimpleNamespace(data={}),
    )
    return desk.plan(gen, run, rows), run.report.data["desk"]


BILL = "Parliament passes bill to raise Supreme Court strength to 38 judges [92]"
SAME = "Bill for 38 Supreme Court judges cleared by Rajya Sabha [85]"
DARTS = "Littler storms into darts final after thrilling evening [8]"
STATE = "Kerala launches new coastal protection scheme for villages [60]"


def test_exam_value_decides_not_the_outlet():
    rows = [
        row(1, DARTS, "BBC Sport"),
        row(2, STATE, "Deccan Herald"),
        row(3, BILL, "DD News"),
    ]
    queue, counts = plan(Gemini(), rows)
    assert [r["title"] for r in queue] == [BILL, STATE]
    assert counts["headlines"] == 3 and counts["read_by_gemini"] == 3


def test_paywalled_report_raises_the_event_but_an_open_report_is_written():
    rows = [
        row(1, BILL, "The Hindu", _outlet_closed=True),
        row(2, SAME, "The New Indian Express"),
    ]
    [event], _ = plan(Gemini(groups=[[BILL, SAME]]), rows)
    assert event["source"] == "The New Indian Express"
    # The best rating, one more outlet and The Hindu's coverage all count.
    assert event["_desk_value"] == 92 + 2 + 2
    assert [c["label"] for c in event["_cluster"]] == ["The Hindu"]
    # A closed report is credited but never tried as a replacement.
    assert event["_siblings"] == []


def test_open_reports_of_the_event_are_kept_as_replacements():
    rows = [row(1, BILL, "DD News"), row(2, SAME, "Deccan Herald")]
    [event], _ = plan(Gemini(groups=[[BILL, SAME]]), rows)
    assert event["source"] == "DD News"
    assert [s["source"] for s in event["_siblings"]] == ["Deccan Herald"]
    assert event["_siblings"][0]["_desk_value"] == event["_desk_value"]


def test_feed_text_that_is_too_short_does_not_lead():
    rows = [
        row(1, BILL, "DD News", _feed_words=60),
        row(2, SAME, "Deccan Herald"),
    ]
    [event], _ = plan(Gemini(groups=[[BILL, SAME]]), rows)
    assert event["source"] == "Deccan Herald"


def test_event_reported_only_behind_paywalls_is_tried_in_a_small_number():
    rows = [
        row(i, f"Supreme Court ruling number {i} on federal powers [{90 - i}]", "The Hindu", _outlet_closed=True)
        for i in range(1, 16)
    ] + [row(20, "Known paid page about the federal budget rules [95]", "The Hindu", _closed="subscription")]
    queue, counts = plan(Gemini(), rows)
    assert len(queue) == desk.CLOSED_LIMIT and counts["closed_only"] == 16
    assert queue[0]["id"] == "1" and all(r["id"] != "20" for r in queue)


def test_events_that_are_published_are_not_written_again():
    old = "Supreme Court strength raised to 38 judges by Parliament"
    rows = [row(1, BILL), row(2, SAME, "Deccan Herald"), row(3, STATE)]
    gen = Gemini(groups=[[BILL, SAME, old]])
    queue, counts = plan(gen, rows, prior=[old])
    assert [r["title"] for r in queue] == [STATE] and counts["already_published"] == 2
    [clusters] = [data["clusters"] for prompt, data in gen.calls if prompt == desk.GROUP]
    assert [h["headline"] for c in clusters for h in c if h.get("published")] == [old]
    # A next stage of the same matter stays when Gemini keeps it apart.
    queue, _ = plan(Gemini(groups=[[BILL, SAME]]), rows, prior=[old])
    assert [r["title"] for r in queue] == [BILL, STATE]


def test_event_held_as_a_repeat_earlier_is_not_tried_from_another_outlet():
    rows = [row(1, BILL, _closed="unique"), row(2, SAME, "Deccan Herald"), row(3, STATE)]
    queue, _ = plan(Gemini(groups=[[BILL, SAME]]), rows)
    assert [r["title"] for r in queue] == [STATE]


def test_summaries_bring_differently_worded_reports_together():
    a = row(1, "Top court now at full strength of 38 judges [90]")
    b = row(2, "CJI administers oath to Justice Mishra and Justice Nataraj [80]", "Deccan Herald")
    a["rss_summary"] = "Justices Ashwani Mishra and Nataraj took oath on Monday, sworn in by the Chief Justice."
    b["rss_summary"] = "Ashwani Mishra and Nataraj took the oath on Monday before the Chief Justice of India."
    queue, _ = plan(Gemini(groups=[[a["title"], b["title"]]]), [a, b, row(3, STATE)])
    assert [r["title"] for r in queue] == [a["title"], STATE] and len(queue[0]["_cluster"]) == 1


def test_article_is_written_from_the_event_not_from_its_preview():
    side = row(1, "Trainer aircraft Ankur to join the Air Force tomorrow [70]", "The Hindu BusinessLine")
    main = row(2, "Air Force inducts trainer aircraft Ankur at Tambaram [90]", "Deccan Herald")
    [event], _ = plan(Gemini(groups=[[side["title"], main["title"]]]), [side, main])
    assert event["source"] == "Deccan Herald" and event["_siblings"][0]["source"] == "The Hindu BusinessLine"


def test_last_reading_of_the_list_joins_what_no_cluster_held():
    a = row(1, "Trainer aircraft Ankur joins the Air Force at Tambaram [90]")
    b = row(2, "HAL hands over its first HTT-40 [85]", "Deccan Herald")
    a["rss_summary"] = "The HTT-40 was inducted by the Air Chief."

    class Late(Gemini):
        """Finds the pair only in the full list, and calls two other events one."""

        def ask(self, prompt, data, schema, **how):
            if prompt != desk.GROUP:
                return super().ask(prompt, data, schema, **how)
            self.calls.append((prompt, data))
            ids = {h["headline"]: h["id"] for c in data["clusters"] for h in c}
            pairs = [(a["title"], b["title"]), (BILL, STATE)]
            return dict(events=[dict(name="x", ids=[ids[t] for t in p]) for p in pairs if set(p) <= set(ids)])

    queue, counts = plan(Late(), [a, b, row(3, BILL), row(4, STATE)])
    # The second outlet counts for the joined event, which now leads.
    assert [r["title"] for r in queue] == [a["title"], BILL, STATE] and counts["joined_late"] == 1
    assert [c["label"] for c in queue[0]["_cluster"]] == ["Deccan Herald"]
    # Without an answer the list stays as it is.
    queue, counts = plan(Gemini(fail=[None, None, edu.Unavailable("down")]), [a, b])
    assert len(queue) == 2 and counts["joined_late"] == 0


def test_groups_across_clusters_or_with_unknown_ids_are_ignored():
    rows = [row(1, BILL), row(2, SAME, "Deccan Herald"), row(3, STATE),
            row(4, "Coastal protection scheme for Kerala villages gets funds [70]", "The Hindu")]

    class Wrong(Gemini):
        def ask(self, prompt, data, schema, **how):
            if prompt == desk.GROUP and len(data["clusters"]) == 2:
                a, b = [[h["id"] for h in c] for c in data["clusters"]]
                wrong = [[a[0], b[0]], [99, a[0]], "x", [True, None], b]
                return dict(events=[dict(name="", ids=ids) for ids in wrong])
            return super().ask(prompt, data, schema, **how)

    queue, counts = plan(Wrong(), rows)
    assert counts["events"] == 3 and sum(bool(r["_cluster"]) for r in queue) == 1


def test_same_headline_in_two_outlets_is_kept_and_repeats_in_one_outlet_are_not():
    rows = [
        row(1, BILL, "The Hindu"),
        row(2, BILL, "The Hindu BusinessLine"),
        row(3, BILL + " today", "The Hindu"),
        dict(row(4, STATE, "DD News"), link="https://x.example/a"),
        dict(row(5, DARTS, "DD News"), link="https://x.example/a"),
    ]
    assert [r["id"] for r in desk.unique(rows)] == ["1", "2", "4"]


def test_ratings_follow_the_copied_words_when_ids_shift():
    class Shifted(Gemini):
        def ask(self, prompt, data, schema, **how):
            answer = super().ask(prompt, data, schema, **how)
            if prompt == desk.RATE:
                for item in answer["ratings"]:
                    item["id"] += 1
            return answer

    rows = [row(1, DARTS), row(2, BILL), row(3, STATE)]
    queue, counts = plan(Shifted(), rows)
    assert [r["title"] for r in queue] == [BILL, STATE] and counts["read_by_gemini"] == 3


def test_missing_ratings_are_asked_again_and_then_estimated_by_rules(monkeypatch):
    class Lazy(Gemini):
        """Leaves out everything but the first headline of a list."""

        def ask(self, prompt, data, schema, **how):
            answer = super().ask(prompt, data, schema, **how)
            if prompt == desk.RATE:
                del answer["ratings"][1:]
            return answer

    rows = [row(1, BILL), row(2, STATE), row(3, DARTS)]
    monkeypatch.setattr(desk, "BATCH", 3)
    queue, counts = plan(Lazy(), rows)
    assert counts["read_by_gemini"] == 3 and len(queue) == 2
    # Without Gemini the keyword rules still order the day.
    gen = Gemini(fail=[edu.Unavailable("down")] * 9)
    queue, counts = plan(
        gen,
        [row(1, "Supreme Court strikes down electoral bonds scheme as unconstitutional"),
         row(2, "Actor shares holiday photos from the beach with fans", "Hindustan Times")],
    )
    assert counts["read_by_gemini"] == 0 and [r["id"] for r in queue] == ["1"]


def test_the_hindu_is_credited_even_when_many_outlets_report_the_event():
    titles = [f"Parliament passes insurance amendment Bill, version {i} [9{i}]" for i in range(7)]
    outlets = ("DD News", "Mint", "Deccan Herald", "ThePrint", "LiveLaw", "Economic Times", "The Hindu")
    rows = [row(i, t, o) for i, (t, o) in enumerate(zip(titles, outlets))]
    rows[-1]["_outlet_closed"] = True
    [event], _ = plan(Gemini(groups=[titles]), rows)
    assert event["source"] != "The Hindu" and len(event["_cluster"]) == 5
    assert event["_cluster"][0]["label"] in desk.FLAGSHIP
    assert "The Hindu" in [c["label"] for c in event["_cluster"]]
    assert all(s["source"] != "The Hindu" for s in event["_siblings"])


def test_every_category_reaches_the_comparison(monkeypatch):
    monkeypatch.setattr(desk, "FINAL_LIMIT", 4)
    rows = [row(i, f"{name} Bill passed by Parliament today [9{i}]")
            for i, name in enumerate(("Insurance", "Shipping", "Seeds", "Tribunal", "Lokpal"), 1)]
    rows.append(row(9, "India beat Japan in hockey final [80]"))
    queue, counts = plan(Gemini(), rows)
    assert counts["compared"] == 4 and any("hockey" in r["title"] for r in queue)


def test_comparison_corrects_a_generous_first_look():
    rows = [row(1, "Minister reviews progress of the port scheme with officials [90]"), row(2, BILL)]
    gen = Gemini(final={rows[0]["title"]: 20, BILL: 95})
    queue, counts = plan(gen, rows)
    assert [r["title"] for r in queue] == [BILL] and counts["compared"] == 2


def test_rules_put_reports_of_one_event_together_when_grouping_fails():
    rows = [
        row(1, "ISRO launches Gaganyaan G1 mission from Sriharikota [95]", "DD News"),
        row(2, "Gaganyaan G1 mission launched by ISRO from Sriharikota [90]", "Deccan Herald"),
    ]
    gen = Gemini(fail=[None, edu.Unavailable("down"), None])
    [event], _ = plan(gen, rows)
    assert event["source"] == "DD News" and len(event["_siblings"]) == 1


def test_unreadable_grouping_is_asked_again_from_the_usual_models():
    pair = [row(1, BILL), row(2, SAME, "Deccan Herald")]
    gen = Gemini(groups=[[BILL, SAME]], fail=[None, edu.ValidationError("malformed_model_response")])
    asked = []

    @contextmanager
    def prefer(*names):
        asked.append(names)
        yield

    run = SimpleNamespace(prior={}, report=SimpleNamespace(data={}))
    [event] = desk.plan(gen, run, pair, prefer)
    assert len(event["_cluster"]) == 1
    assert asked == [news.GEMINI_FIRST_LOOK, news.GEMINI_FIRST_LOOK, (), news.GEMINI_SCARCE_MODELS]
    # Thinking counts as output, so these answers need room for both.
    assert gen.how[desk.GROUP] == dict(output=60000, thinking="medium")
    assert gen.how[desk.RANK] == dict(output=60000, thinking="high") and gen.how[desk.RATE] == {}


def test_strong_events_come_first_and_categories_take_turns():
    def item(i, value, category):
        return dict(row(i, f"Story {i}"), _desk_value=value, _predicted_category=category)

    rows = [item(i, 72, "Sports") for i in range(4)]
    rows += [item(i, 90, "National") for i in range(10, 18)]
    rows += [item(i, 85, "Science") for i in range(20, 24)]
    rows += [item(30, 99, "Sports")]
    order = [(r["_desk_value"], r["_predicted_category"]) for r in desk.arrange(rows)]
    assert order[:6] == [(90, "National")] * 3 + [(85, "Science")] * 2 + [(99, "Sports")]
    assert order[-4:] == [(72, "Sports")] * 4 and len(order) == len(rows)


def test_desk_uses_the_larger_models_for_its_few_calls():
    asked = []

    @contextmanager
    def prefer(*names):
        asked.append(names)
        yield
        asked.append("restored")

    run = SimpleNamespace(prior={}, report=SimpleNamespace(data={}))
    desk.plan(Gemini(), run, [row(1, BILL)], prefer)
    assert asked == [news.GEMINI_FIRST_LOOK, "restored", news.GEMINI_SCARCE_MODELS, "restored"]


@pytest.mark.parametrize("title", [
    "Stocks to buy tomorrow as Nifty ends higher after three days of losses",
    "Short title",
])
def test_market_noise_and_fragments_do_not_reach_the_desk(title):
    assert not desk.readable(row(1, title))


def test_world_events_with_crime_words_reach_the_desk():
    assert desk.readable(row(1, "Former president arrested on International Criminal Court warrant"))
