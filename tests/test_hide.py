"""Old articles leave the app and can come back exactly as they were."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

from firebase_admin import firestore
import pytest

from acenews import hide as H, storage
import main as api
from relevance import publish as P

ROOT = Path(__file__).parent.parent
LINE = datetime.fromisoformat("2026-12-22T00:00+05:30")
OLD = {
    "a": dict(title="November story", is_active=True),
    "b": dict(title="Story of 21 December", is_active=True, status="published", publish_state="published"),
    "c": dict(title="Held story", is_active=False, status="held", publish_state="held"),
}
NEW = {"d": dict(title="Night edition", is_active=True, status="published", publish_state="published")}


class DB:
    """The few Firestore calls of the tool: a filtered query, a batch and its preconditions."""

    def __init__(self):
        self.docs = deepcopy({**OLD, **NEW})
        self.version = dict.fromkeys(self.docs, 1)
        self.commits = 0

    def collection(self, name):
        assert name == "current_affairs"
        return self

    def where(self, filter):
        self.wanted = (filter.field_path, filter.value)
        return self

    def select(self, fields):
        self.fields = fields
        return self

    def stream(self):
        field, value = self.wanted
        for uid, doc in self.docs.items():
            if doc.get(field) == value:
                seen = {k: v for k, v in doc.items() if k in self.fields}
                saved = LINE + timedelta(hours=30 if uid in NEW else -30)
                yield Mock(id=uid, reference=uid, update_time=self.version[uid], to_dict=lambda d=seen: d,
                           create_time=saved.astimezone(timezone.utc))

    def write_option(self, last_update_time):
        return last_update_time

    def batch(self):
        writes = []

        def commit():
            assert all(self.version[uid] == seen for uid, _, seen in writes), "changed meanwhile"
            for uid, fields, _ in writes:
                doc = {**self.docs[uid], **fields}
                self.docs[uid] = {k: v for k, v in doc.items() if v is not firestore.DELETE_FIELD}
                self.version[uid] += 1
            self.commits += 1

        return Mock(update=lambda ref, fields, option: writes.append((ref, fields, option)), commit=commit)


@pytest.fixture(autouse=True)
def app(monkeypatch):
    """The articles that the bundles of the app have been brought in step with."""
    calls = []
    monkeypatch.setattr(H.feed, "refresh", lambda db, ids: calls.append(ids))
    return calls


def test_only_live_articles_from_before_the_line_are_hidden(capsys, app):
    db = DB()
    assert H.run(db, "check", LINE) == 2 and db.commits == 0 and not app
    assert "ARTICLES 2 live and saved before 2026-12-22T00:00:00+05:30" in capsys.readouterr().out
    H.run(db, "hide", LINE, expect=2)
    assert [uid for uid, doc in db.docs.items() if doc["is_active"]] == ["d"]
    assert db.docs["c"] == OLD["c"] and db.docs["d"] == NEW["d"]
    assert db.docs["b"]["title"] == "Story of 21 December", "nothing is deleted"
    assert db.docs["b"]["publish_state"] == "hidden", "the app drops every other state than published"
    assert app == [["a", "b"]], "they leave the bundles of the app, too"
    assert H.run(db, "check", LINE) == 0


def test_a_restored_article_is_exactly_what_it_was():
    db = DB()
    H.run(db, "hide", LINE, expect=2)
    H.run(db, "restore", LINE, expect=1, ids=["b"])
    assert db.docs["b"] == OLD["b"] and not db.docs["a"]["is_active"]
    H.run(db, "restore", LINE, expect=1)
    assert db.docs == {**OLD, **NEW}


@pytest.mark.parametrize("expect", [None, 1, 3])
def test_another_number_than_the_checked_one_changes_nothing(expect):
    db = DB()
    with pytest.raises(ValueError, match="nothing was changed"):
        H.run(db, "hide", LINE, expect)
    assert db.docs == {**OLD, **NEW} and db.commits == 0


def test_large_numbers_go_in_batches(monkeypatch):
    monkeypatch.setattr(H, "BATCH", 1)
    db = DB()
    H.run(db, "hide", LINE, expect=2)
    assert db.commits == 2 and not db.docs["a"]["is_active"] and not db.docs["b"]["is_active"]


def test_the_http_api_does_not_serve_it_either():
    row = dict(quality_report=dict(passed=True), status="published")
    row.update(H.changes("hide", row))
    assert api.public(row, set()) is None


def test_premium_analysis_waits_with_the_hidden_article():
    docs = dict(live=dict(is_active=True), hidden=dict(is_active=False, hidden=dict(was={})), gone=dict(is_active=False))
    states = [Mock(id=uid) for uid in (*docs, "deleted")]
    db = Mock()
    db.collection.return_value.limit.return_value.stream.return_value = states
    db.get_all.return_value = [Mock(id=uid, exists=True, to_dict=lambda d=doc: d) for uid, doc in docs.items()]
    assert P.cleanup(db) == 2
    assert [s.id for s in states if s.reference.delete.called] == ["gone", "deleted"]


def test_the_workflow_is_started_by_hand_and_only_counts_by_default():
    text = (ROOT / ".github/workflows/hide.yml").read_text()
    assert "github.ref == 'refs/heads/main'" in text and "default: check" in text
    assert "schedule" not in text and "push:" not in text
    script = text.split("run: python -u")[1]
    assert "${{" not in script, "inputs reach the command as variables, not as code"
