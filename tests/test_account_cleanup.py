"""The job that deletes accounts 30 days after the request, with stand-ins for Auth and Firestore.

The privacy policy says that all records with the account ID go with the account."""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from textwrap import dedent
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

JOB = dedent((Path(__file__).parents[1] / ".github/workflows/account-cleanup.yml").read_text().split("run: |\n", 1)[1])
CUTOFF = datetime(2026, 12, 1, tzinfo=timezone.utc)


class Missing(Exception):
    pass


class Table(dict):
    """A Firestore collection as a dictionary: {document id: fields}."""

    def __init__(self, name, log, **rows):
        super().__init__(rows)
        self.name, self.log = name, log

    def document(self, key):
        def delete():
            self.log.append((self.name, key))
            self.pop(key, None)

        return SimpleNamespace(delete=delete)

    def where(self, filter):
        field, op, value = filter
        assert op == "=="
        found = [SimpleNamespace(id=k, reference=self.document(k)) for k, v in self.items() if v.get(field) == value]
        return SimpleNamespace(stream=lambda: iter(found), limit=lambda n: SimpleNamespace(stream=lambda: iter(found[:n])))


@pytest.fixture
def world():
    log = []
    tables = {
        "premium_requests": Table("premium_requests", log, dummy={}, other={}),
        "premium_status": Table("premium_status", log, dummy={"state": "active"}, other={"state": "active"}),
        "free_checks": Table("free_checks", log, dummy={"articles": ["a"]}, other={"articles": ["b"]}),
        "_purchases": Table("_purchases", log, a={"uid": "dummy"}, b={"uid": "dummy"}, c={"uid": "other"}),
        "match_reports": Table("match_reports", log, x={"uid": "dummy"}, y={"uid": "other"}),
    }
    auth = Mock(UserNotFoundError=Missing)
    auth.get_user.return_value = SimpleNamespace(
        uid="dummy", provider_data=[SimpleNamespace(provider_id="google.com")], user_metadata=SimpleNamespace(creation_timestamp=0)
    )
    auth.delete_user.side_effect = lambda uid: log.append(("auth", uid))
    names = dict(
        timedelta=timedelta, cutoff=CUTOFF, auth=auth, LastUpdateOption=lambda t: t, FieldFilter=lambda *a: a,
        db=SimpleNamespace(collection=lambda name: tables[name]),
    )
    exec(JOB[JOB.index("RECORDS = ") : JOB.index("# Check the service")], names)
    doc = Mock(id="dummy", update_time=CUTOFF, create_time=CUTOFF)
    doc.to_dict.return_value = dict(requestedAt=CUTOFF, reason="skip", feedback="")
    doc.reference.get.return_value = doc
    doc.reference.delete.side_effect = lambda option: log.append(("account_deletions", "dummy"))
    return SimpleNamespace(run=lambda: names["remove_if_due"](doc), doc=doc, auth=auth, tables=tables, log=log)


def untouched(world):
    return not world.log and [len(t) for t in world.tables.values()] == [2, 2, 2, 3, 2]


def test_every_record_of_the_account_goes_and_nobody_elses(world):
    world.run()
    assert {name: set(t) for name, t in world.tables.items()} == {
        "premium_requests": {"other"}, "premium_status": {"other"}, "free_checks": {"other"}, "_purchases": {"c"},
        "match_reports": {"y"},
    }
    world.auth.delete_user.assert_called_once_with("dummy")
    world.doc.reference.delete.assert_called_once_with(option=CUTOFF)
    # The account goes first and the request last. In between, the premium check finds no request to answer.
    assert world.log[0] == ("auth", "dummy") and world.log[1] == ("premium_requests", "dummy")
    assert world.log[-2:] == [("premium_status", "dummy"), ("account_deletions", "dummy")]


def test_the_next_run_finishes_what_an_error_left(world):
    whole = world.tables["match_reports"].where
    world.tables["match_reports"].where = Mock(side_effect=OSError)
    with pytest.raises(OSError):
        world.run()
    world.doc.reference.delete.assert_not_called()
    assert "dummy" in world.tables["premium_status"]
    # The account is gone by now, and its records still are not.
    world.tables["match_reports"].where = whole
    world.auth.get_user.side_effect = Missing
    world.run()
    assert set(world.tables["match_reports"]) == {"y"} and set(world.tables["premium_status"]) == {"other"}
    world.doc.reference.delete.assert_called_once()


@pytest.mark.parametrize("shift", [timedelta(milliseconds=1), -timedelta(days=30)])
def test_a_request_that_is_not_due_or_backdated_deletes_nothing(world, shift):
    world.doc.to_dict.return_value["requestedAt"] += shift
    with pytest.raises(ValueError):
        world.run()
    assert untouched(world)


def test_a_request_that_was_cancelled_meanwhile_deletes_nothing(world):
    world.doc.reference.get.return_value = Mock(exists=False)
    world.run()
    assert untouched(world)


def test_another_identity_deletes_nothing(world):
    world.auth.get_user.return_value.uid = "different"
    with pytest.raises(ValueError):
        world.run()
    assert untouched(world)


def test_the_records_stay_while_the_account_could_not_be_deleted(world):
    world.auth.delete_user.side_effect = OSError
    with pytest.raises(OSError):
        world.run()
    assert untouched(world)


def test_the_whole_job(world, monkeypatch):
    """The app accepts deletion requests only while the mark of the last good run is fresh."""
    mark, queue = Mock(), Mock()
    mark.get.return_value.read_time = CUTOFF + timedelta(days=30)
    queue.where.return_value.limit.return_value.stream.return_value = [world.doc]
    tables = {**world.tables, "account_deletions": queue}
    database = SimpleNamespace(collection=tables.get, document=lambda path: mark)
    monkeypatch.setitem(sys.modules, "firebase_admin", Mock(auth=world.auth, firestore=Mock(client=lambda: database)))
    monkeypatch.setitem(sys.modules, "google.cloud.firestore_v1", Mock(LastUpdateOption=lambda t: t))
    monkeypatch.setitem(sys.modules, "google.cloud.firestore_v1.base_query", Mock(FieldFilter=lambda *a: a))
    monkeypatch.setenv("SERVICE", '{"project_id": "acenews-a8c01"}')
    exec(JOB, {})
    assert "dummy" not in world.tables["premium_status"] and set(world.tables["_purchases"]) == {"c"}
    mark.set.assert_called_once()
    # If the records cannot be read, the run fails before it deletes anything or renews the mark.
    world.log.clear()
    world.tables["_purchases"].where = Mock(side_effect=OSError)
    monkeypatch.setenv("SERVICE", '{"project_id": "acenews-a8c01"}')
    with pytest.raises(OSError):
        exec(JOB, {})
    assert not world.log and mark.set.call_count == 1
