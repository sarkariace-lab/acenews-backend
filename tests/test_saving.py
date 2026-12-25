"""A run of several hours keeps what it has written, whatever happens later."""

from copy import deepcopy
from datetime import datetime
from unittest.mock import Mock

import pytest

import current_affairs as news
from acenews import desk, feed, history, publication as pub, storage, study
from test_acebrain import ROW, run
from test_bottlenecks import eligible_run


class Database:
    """Keeps the saved articles and answers the read-back with them."""

    def __init__(self):
        self.saved = {}

    def collection(self, name):
        def document(uid):
            found = Mock()
            found.to_dict.return_value = self.saved.get(uid)
            return Mock(get=lambda *a, **k: found)

        # Queries, for example for articles without a quiz, find nothing.
        empty = Mock()
        empty.where.return_value.limit.return_value.stream.return_value = []
        empty.document = document
        return empty


@pytest.fixture
def nightly(monkeypatch):
    """main() with two finished stories. Returns (database, stories, write)."""
    _, article, private = run()
    stories = []
    for uid in ("one", "two"):
        story = deepcopy(article)
        stories.append(dict(story, id=uid, _private=private, _quality_pass=True, datetime=datetime(2026, 12, 22)))
    db = Database()
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    monkeypatch.delenv("ACENEWS_REPORT", raising=False)
    monkeypatch.setattr(news, "GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(news, "initialize_firebase", lambda: db)
    monkeypatch.setattr(news.time, "sleep", lambda _: None)
    monkeypatch.setattr(storage, "blocklist", lambda _: set())
    monkeypatch.setattr(storage, "prior_articles", lambda _: {})
    monkeypatch.setattr(pub.Run, "feeds", lambda *args: [])
    rows = [dict(ROW, id=s["id"], link=f"https://example.org/{s['id']}") for s in stories]
    monkeypatch.setattr(desk, "plan", lambda *args: rows)
    monkeypatch.setattr(pub, "evidence", lambda *a: "report")
    monkeypatch.setattr(study, "reader_score", lambda row, text: (90, "polity"))
    monkeypatch.setattr(news, "process_article", lambda row, _: next(s for s in stories if s["id"] == row["id"]))
    write = Mock(side_effect=lambda _, uid, data, private: db.saved.update({uid: data}))
    monkeypatch.setattr(storage, "save", write)
    return db, stories, write


def test_accepted_article_is_saved_before_the_next_one_is_written(nightly, monkeypatch):
    db, stories, _ = nightly

    def process(row, _):
        if row["id"] == "two":
            raise KeyboardInterrupt  # The machine stops.
        return stories[0]

    monkeypatch.setattr(news, "process_article", process)
    with pytest.raises(KeyboardInterrupt):
        news.main()
    assert list(db.saved) == ["one"]


def test_every_article_is_saved_once_and_verified(nightly, capsys):
    db, _, write = nightly
    news.main()
    out = capsys.readouterr().out
    assert sorted(db.saved) == ["one", "two"] and write.call_count == 2
    assert "TOTAL ARTICLES SAVED 2" in out and out.count("FIRESTORE VERIFIED") == 2


def test_the_app_gets_every_article_at_the_end_of_the_run(nightly, monkeypatch):
    calls = []
    monkeypatch.setattr(feed, "refresh", lambda db, ids: calls.extend(ids))
    news.main()
    assert sorted(calls) == ["one", "two"]


def test_article_that_could_not_be_saved_is_tried_again_at_the_end(nightly, monkeypatch, capsys):
    db, _, _ = nightly
    calls = []

    def save(_, uid, data, private):
        calls.append(uid)
        if calls == ["one"]:
            raise ConnectionError("the line was lost")
        db.saved[uid] = data

    monkeypatch.setattr(storage, "save", save)
    news.main()
    out = capsys.readouterr().out
    assert calls == ["one", "two", "one"] and sorted(db.saved) == ["one", "two"]
    assert "ARTICLE NOT SAVED YET one ConnectionError" in out and "TOTAL ARTICLES SAVED 2" in out


def test_article_that_never_saves_does_not_fail_the_saved_ones(nightly, monkeypatch, capsys):
    db, _, _ = nightly

    def save(_, uid, data, private):
        if uid == "one":
            raise ConnectionError("the line was lost")
        db.saved[uid] = data

    monkeypatch.setattr(storage, "save", save)
    news.main()
    out = capsys.readouterr().out
    assert list(db.saved) == ["two"] and "TOTAL ARTICLES SAVED 1" in out
    assert out.count("FIRESTORE VERIFIED") == 1


def test_save_whose_answer_was_lost_counts_as_saved(nightly, monkeypatch, capsys):
    db, _, _ = nightly

    def save(_, uid, data, private):
        if uid in db.saved:
            raise RuntimeError("stale_write")
        db.saved[uid] = data
        if uid == "one":
            raise ConnectionError("answer lost")

    monkeypatch.setattr(storage, "save", save)
    news.main()
    assert "TOTAL ARTICLES SAVED 2" in capsys.readouterr().out


def test_outlet_that_cannot_be_read_is_skipped(nightly, monkeypatch, capsys):
    def feeds(self, name):
        if name == "DD News":
            raise AttributeError("odd feed")
        return []

    monkeypatch.setattr(pub.Run, "feeds", feeds)
    news.main()
    out = capsys.readouterr().out
    assert "SOURCE SKIPPED DD News AttributeError" in out and "TOTAL ARTICLES SAVED 2" in out


def test_odd_page_does_not_end_the_queue(monkeypatch, capsys):
    r = eligible_run()
    pages = iter([AttributeError("no such tag"), "readable report"])

    def evidence(*_):
        page = next(pages)
        if isinstance(page, Exception):
            raise page
        return page

    monkeypatch.setattr(pub, "evidence", evidence)
    monkeypatch.setattr(study, "reader_score", lambda row, text: (80, "polity"))
    queue = [dict(ROW, id=str(i), link=ROW["link"] + str(i)) for i in range(2)]
    assert [row["id"] for row in r.eligible(queue)] == ["1"]
    out = capsys.readouterr().out
    assert "PAGE ERROR" in out and "AttributeError" in out and "no such tag" not in out


def test_a_story_that_failed_our_checks_gets_one_more_try():
    memory = history.History(Mock(), False)
    record = lambda: memory.rejected[history.key(ROW)]
    memory.failure(dict(ROW), "source_overlap")
    assert record()["tries"] == 1 and not history.skip(record())
    memory.failure(dict(ROW), "language")
    assert record()["tries"] == 2 and history.skip(record())
    # New code starts to count again.
    memory.rejected[history.key(ROW)] = dict(record(), code_version="older")
    assert not history.skip(record())
    memory.failure(dict(ROW), "language")
    assert record()["tries"] == 1
    # What the page itself lacks does not change until the next edition.
    for reason, preflight in (("thin_source", True), ("below_reader_threshold", True), ("unique", False)):
        memory.rejected.clear()
        memory.failure(dict(ROW), reason, preflight)
        assert history.skip(record()), reason


def test_a_report_that_failed_is_asked_after_the_others():
    from acenews import desk

    rows = [
        dict(ROW, id=str(i), link=f"https://x.example/{i}", source=s, datetime=datetime(2026, 12, 23), _desk_value=90,
             _predicted_category="National", **extra)
        for i, (s, extra) in enumerate([("The Hindu", dict(_tried=True)), ("Deccan Herald", {})])
    ]
    event = desk.event(rows)
    assert event["source"] == "Deccan Herald" and event["_siblings"][0]["source"] == "The Hindu"
    assert event["_event"] == event["_siblings"][0]["_event"] == "1"


def test_big_stories_without_an_article_are_listed_with_the_reason(capsys, tmp_path, monkeypatch):
    from acenews.reporting import Report

    monkeypatch.setenv("ACENEWS_REPORT", str(tmp_path / "report.json"))
    report = Report(True)

    def row(uid, value, event=None):
        return dict(ROW, id=uid, title=f"Story {uid}", _desk_value=value, _event=event or uid)

    queue = [row("a", 95), row("b", 88), row("c", 84), row("d", 79)]
    report.record(row("a", 95), "preflight", ["restricted"])
    report.record(row("a2", 95, "a"), "validated")
    report.record(row("b", 88), "pending_review", ["language"])
    report.record(row("b2", 88, "b"), "preflight", ["thin_source"])
    report.missed(queue)
    out = capsys.readouterr().out
    assert "BIG STORIES 3 in the queue, 1 covered" in out
    assert f"BIG STORY MISSED 88 | Story b | {ROW['source']}: language / {ROW['source']}: thin_source" in out
    assert "BIG STORY MISSED 84 | Story c | not reached" in out and "Story d" not in out.split("BIG STORIES")[1]
    assert [m["value"] for m in report.data["missed"]] == [88, 84]


def test_bookkeeping_that_cannot_be_written_never_stops_the_run(capsys):
    db = Mock()
    db.collection.return_value.document.return_value.set.side_effect = ConnectionError("the line was lost")
    memory = history.History(db, True)
    memory.failure(dict(ROW), "unsupported_value")
    memory.delta["DD News"]["attempts"] += 1
    memory.flush()
    assert capsys.readouterr().out.count("not written") == 2 and not memory.delta
