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

    def __init__(self, groups=(), published=(), fail=()):
        self.groups, self.published, self.fail = groups, published, list(fail)
        self.calls = []
        self.remaining = 100

    def expired(self):
        return False

    def ask(self, prompt, data, schema):
        self.calls.append((prompt, data))
        if self.fail:
            exc = self.fail.pop(0)
            if exc:
                raise exc
        if prompt == desk.RATE:
            return dict(
                ratings=[
                    dict(
                        id=h["id"],
                        value=int(h["headline"].rsplit("[", 1)[1][:-1]),
                        category="Sports" if "final" in h["headline"] else "National",
                    )
                    for h in data["headlines"]
                ]
            )
        ids = {h["headline"]: h["id"] for h in data["headlines"]}
        old = {p["title"]: p["id"] for p in data["published"]}
        return dict(
            groups=[[ids[t] for t in g] for g in self.groups],
            published=[dict(id=ids[a], published_id=old[b]) for a, b in self.published],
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
    assert event["_desk_value"] == 92 + 4 + 3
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
    queue, counts = plan(
        Gemini(groups=[[BILL, SAME]], published=[(SAME, old)]), rows, prior=[old]
    )
    assert [r["title"] for r in queue] == [STATE] and counts["already_published"] == 2
    # A claim without two shared words is a mistake of the model.
    queue, _ = plan(Gemini(published=[(STATE, old)]), rows, prior=[old])
    assert len(queue) == 3


def test_event_held_as_a_repeat_earlier_is_not_tried_from_another_outlet():
    rows = [row(1, BILL, _closed="unique"), row(2, SAME, "Deccan Herald"), row(3, STATE)]
    queue, _ = plan(Gemini(groups=[[BILL, SAME]]), rows)
    assert [r["title"] for r in queue] == [STATE]


def test_groups_without_a_common_word_or_with_unknown_ids_are_ignored():
    rows = [row(1, BILL), row(2, STATE, "Deccan Herald")]

    class Wrong(Gemini):
        def ask(self, prompt, data, schema):
            answer = super().ask(prompt, data, schema)
            if prompt == desk.GROUP:
                answer = dict(groups=[[1, 2], [7, 1], "x", [True]], published=[dict(id=9, published_id=1)])
            return answer

    queue, _ = plan(Wrong(), rows)
    assert len(queue) == 2 and not any(r["_cluster"] for r in queue)


def test_same_headline_in_two_outlets_is_kept_and_repeats_in_one_outlet_are_not():
    rows = [
        row(1, BILL, "The Hindu"),
        row(2, BILL, "The Hindu BusinessLine"),
        row(3, BILL + " today", "The Hindu"),
        dict(row(4, STATE, "DD News"), link="https://x.example/a"),
        dict(row(5, DARTS, "DD News"), link="https://x.example/a"),
    ]
    assert [r["id"] for r in desk.unique(rows)] == ["1", "2", "4"]


def test_failed_batch_is_split_and_then_estimated_by_rules(monkeypatch):
    monkeypatch.setattr(desk, "BATCH", 2)
    rows = [row(1, BILL), row(2, STATE)]
    gen = Gemini(fail=[edu.ValidationError("cut off")])
    queue, counts = plan(gen, rows)
    assert len(queue) == 2 and counts["read_by_gemini"] == 2
    # Without Gemini the keyword rules still order the day.
    gen = Gemini(fail=[edu.Unavailable("down"), edu.Unavailable("down")])
    queue, counts = plan(
        gen,
        [row(1, "Supreme Court strikes down electoral bonds scheme as unconstitutional"),
         row(2, "Actor shares holiday photos from the beach with fans", "Hindustan Times")],
    )
    assert counts["read_by_gemini"] == 0 and [r["id"] for r in queue] == ["1"]


def test_rules_put_reports_of_one_event_together_when_grouping_fails():
    rows = [
        row(1, "ISRO launches Gaganyaan G1 mission from Sriharikota [95]", "DD News"),
        row(2, "Gaganyaan G1 mission launched by ISRO from Sriharikota [90]", "Deccan Herald"),
    ]
    gen = Gemini(fail=[None, edu.Unavailable("down")])
    [event], _ = plan(gen, rows)
    assert event["source"] == "DD News" and len(event["_siblings"]) == 1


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
    assert asked == [news.GEMINI_SCARCE_MODELS, "restored"]


@pytest.mark.parametrize("title", [
    "Stocks to buy tomorrow as Nifty ends higher after three days of losses",
    "Short title",
])
def test_market_noise_and_fragments_do_not_reach_the_desk(title):
    assert not desk.readable(row(1, title))


def test_world_events_with_crime_words_reach_the_desk():
    assert desk.readable(row(1, "Former president arrested on International Criminal Court warrant"))
