"""A run of several hours keeps what it has written, whatever happens later."""

from copy import deepcopy
from datetime import datetime
from unittest.mock import Mock

import pytest

import current_affairs as news
from acenews import desk, history, publication as pub, storage, study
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


def test_bookkeeping_that_cannot_be_written_never_stops_the_run(capsys):
    db = Mock()
    db.collection.return_value.document.return_value.set.side_effect = ConnectionError("the line was lost")
    memory = history.History(db, True)
    memory.failure(dict(ROW), "unsupported_value")
    memory.delta["DD News"]["attempts"] += 1
    memory.flush()
    assert capsys.readouterr().out.count("not written") == 2 and not memory.delta
