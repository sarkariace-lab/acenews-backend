"""The bundles of articles that the app reads instead of one document for every article.

Every test runs on a small database in memory, and on the Firestore emulator where one answers
(FIRESTORE_EMULATOR_HOST, as in test_rules_emulator.py)."""

import gzip
import json
import os
import re
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from acenews import corrections, feed, hide, publication, quiz_backfill, takedown
from relevance import publish as relevance

ROOT = Path(__file__).parent.parent
HOST = os.getenv("FIRESTORE_EMULATOR_HOST")


def only(doc, fields):
    """A document as Firestore sends it when only some fields are asked for."""
    if doc is None or fields is None:
        return doc
    out = {}
    for field in fields:
        value, target, (*parents, last) = doc, out, field.split(".")
        for name in parents:
            value, target = value.get(name) or {}, target.setdefault(name, {})
        if last in value:
            target[last] = value[last]
    return out


class Ref:
    def __init__(self, db, path):
        self.db, self.path, self.id = db, path, path.split("/")[1]

    def get(self, transaction=None, fields=None):
        self.db.reads.append(self.path)
        doc = deepcopy(only(self.db.docs.get(self.path), fields))
        return SimpleNamespace(id=self.id, exists=doc is not None, to_dict=lambda: doc, create_time=None, reference=self)

    def set(self, doc):
        self.db.docs[self.path] = deepcopy(doc)

    def update(self, fields):
        self.db.docs[self.path].update(deepcopy(fields))

    def delete(self):
        self.db.docs.pop(self.path, None)


class Query:
    def __init__(self, db, name):
        self.db, self.name, self.tests, self.fields, self.order, self.n = db, name, [], None, None, None

    def document(self, uid):
        return Ref(self.db, f"{self.name}/{uid}")

    def where(self, filter):
        fits = {"==": lambda v: v == filter.value, ">=": lambda v: v is not None and v >= filter.value}[filter.op_string]
        self.tests.append(lambda doc: fits(doc.get(filter.field_path)))
        return self

    def order_by(self, field, direction):
        assert direction == "DESCENDING"
        self.order = field
        return self

    def limit(self, n):
        self.n = n
        return self

    def select(self, fields):
        self.fields = fields
        return self

    def stream(self):
        found = [p for p, d in self.db.docs.items() if p.startswith(self.name + "/") and all(t(d) for t in self.tests)]
        if self.order:      # which leaves out documents without the field
            found = sorted((p for p in found if self.order in self.db.docs[p]), key=lambda p: self.db.docs[p][self.order], reverse=True)
        return [Ref(self.db, p).get(fields=self.fields) for p in found[: self.n]]


class Memory:
    """The Firestore calls of these jobs, with a list of the documents read."""

    def __init__(self):
        self.docs, self.reads = {}, []

    def collection(self, name):
        return Query(self, name)

    def get_all(self, refs, field_paths=None, transaction=None):
        return [ref.get(fields=field_paths) for ref in refs]

    def transaction(self):
        writes = []
        return SimpleNamespace(
            set=lambda ref, doc: writes.append((ref.set, doc)), delete=lambda ref: writes.append((ref.delete,)),
            commit=lambda: [call(*args) for call, *args in writes])


def transactional(fn):
    def call(tx, *args):
        value = fn(tx, *args)
        tx.commit()
        return value

    return call


BUNDLES = {}


@pytest.fixture(params=["memory", pytest.param("emulator", marks=pytest.mark.skipif(not HOST, reason="needs the Firestore emulator"))])
def db(request, monkeypatch):
    # An emulator saves everything today, so the tests say which bundle an article belongs to.
    BUNDLES.clear()
    monkeypatch.setattr(feed, "slot", lambda snap: BUNDLES[snap.id])
    if request.param == "memory":
        monkeypatch.setattr(feed.firestore, "transactional", transactional)
        return Memory()
    from google.auth.credentials import AnonymousCredentials
    from google.cloud import firestore

    return firestore.Client(project="feed-" + uuid.uuid4().hex[:8], credentials=AnonymousCredentials())


def put(db, uid, bundle="2026-12-25a", **more):
    BUNDLES[uid] = bundle
    doc = dict(title="Story " + uid, content="पूरा लेख " + uid, is_active=True, publish_state="published",
               quality_report=dict(passed=True), quiz=[dict(question_id="q01")], published_at_millis=1_798_000_000_000,
               updated_at=datetime(2026, 12, 25, tzinfo=timezone.utc))
    db.collection("current_affairs").document(uid).set({**doc, **more})


def change(db, uid, **fields):
    db.collection("current_affairs").document(uid).update(fields)


def index(db):
    """{bundle: (version, count)} in the order that the app sees."""
    doc = db.collection("feed").document("index").get().to_dict() or dict(bundles=[])
    return {b["id"]: (b["version"], b["count"]) for b in doc["bundles"]}


def app(db):
    """{bundle: {id: title}}: what a reader finds, read as the app reads it."""
    shown = {}
    for name, (version, count) in index(db).items():
        doc = db.collection("feed").document(name).get().to_dict()
        rows = json.loads(gzip.decompress(doc["data"]))
        assert (doc["version"], doc["count"], len(rows)) == (version, count, count)
        shown[name] = {r["id"]: r["title"] for r in rows}
    return shown


def test_an_article_belongs_to_the_edition_that_saved_it():
    def at(text):
        return feed.slot(SimpleNamespace(create_time=datetime.fromisoformat(text)))

    assert at("2026-12-24T18:30:00+00:00") == "2026-12-25a"        # midnight in India
    assert at("2026-12-24T18:29:59+00:00") == "2026-12-24b"
    assert at("2026-12-25T00:15:00+00:00") == "2026-12-25a"        # the last ones of the night
    assert at("2026-12-25T08:05:00+00:00") == "2026-12-25b"
    assert sorted(["2026-12-24b", "2026-12-25a", "2026-12-25b"], reverse=True)[0] == "2026-12-25b"


def test_the_app_gets_the_fields_it_shows_and_nothing_else():
    doc = dict(title="T", is_active=True, publish_state="published", quality_report={}, quiz=[1], writer_model="m",
               quality_score=92, brief=None, localizations=dict(en=dict(title="T")))
    snap = SimpleNamespace(id="a", to_dict=lambda: doc)
    assert feed.row(snap) == dict(id="a", title="T", is_active=True, publish_state="published", quality_score=92,
                                  localizations=dict(en=dict(title="T")))
    for state in (dict(is_active=False), dict(publish_state="hidden"), dict(is_active=None)):
        assert feed.row(SimpleNamespace(id="a", to_dict=lambda: {**doc, **state})) is None
    # The articles of November have times, which the app turned into a text and a number itself.
    when = datetime(2026, 11, 7, 20, 0, tzinfo=timezone.utc)
    old = feed.row(SimpleNamespace(id="a", to_dict=lambda: dict(title="T", is_active=True, date=when)))
    assert old["date"] == "8 Nov 2026" and old["published_at_millis"] == int(when.timestamp() * 1000)
    json.dumps(old)


def test_the_first_refresh_makes_the_bundles_from_all_articles(db):
    put(db, "a", "2026-12-24b")
    put(db, "b")
    put(db, "c")
    put(db, "hidden", is_active=False, publish_state="hidden")
    assert feed.refresh(db, ["c"]) == ["2026-12-24b", "2026-12-25a"]
    assert app(db) == {"2026-12-25a": {"b": "Story b", "c": "Story c"}, "2026-12-24b": {"a": "Story a"}}
    assert list(index(db)) == ["2026-12-25a", "2026-12-24b"], "the newest first"
    doc = db.collection("feed").document("index").get().to_dict()
    assert doc["format"] == 1 and doc["updated_at"]


def test_a_change_makes_a_new_version_of_one_bundle_only(db):
    put(db, "a", "2026-12-24b")
    put(db, "b")
    feed.rebuild(db)
    before = index(db)
    change(db, "b", title="Corrected headline")
    assert feed.refresh(db, ["b"]) == ["2026-12-25a"]
    after = index(db)
    assert after["2026-12-24b"] == before["2026-12-24b"] and after["2026-12-25a"] != before["2026-12-25a"]
    assert app(db)["2026-12-25a"] == {"b": "Corrected headline"}
    # A new article joins its edition, and a new edition is a bundle of its own.
    put(db, "c")
    put(db, "d", "2026-12-25b")
    assert feed.refresh(db, ["c", "d"]) == ["2026-12-25a", "2026-12-25b"]
    assert {name: list(rows) for name, rows in app(db).items()} == {
        "2026-12-25b": ["d"], "2026-12-25a": ["b", "c"], "2026-12-24b": ["a"]}


def test_a_change_that_no_reader_sees_costs_no_reader_a_download(db):
    put(db, "a")
    feed.rebuild(db)
    before = index(db)
    change(db, "a", quality_report=dict(passed=True, warnings=["x"]), writer_model="another")
    assert feed.refresh(db, ["a"]) == [] and feed.rebuild(db) == [] and index(db) == before


def test_a_withdrawn_article_leaves_the_app(db):
    put(db, "a")
    put(db, "b")
    put(db, "c", "2026-12-24b")
    feed.rebuild(db)
    change(db, "a", is_active=False, publish_state="withdrawn", title=None)
    change(db, "c", is_active=False)
    feed.refresh(db, ["a", "c", "never-saved"])
    assert app(db) == {"2026-12-25a": {"b": "Story b"}}
    assert not db.collection("feed").document("2026-12-24b").get().exists, "nothing of it stays readable"
    change(db, "c", is_active=True)
    feed.refresh(db, ["c"])
    assert app(db)["2026-12-24b"] == {"c": "Story c"}


def test_an_article_of_november_brings_its_time_along(db):
    when = datetime(2026, 11, 7, 20, 0, tzinfo=timezone.utc)
    put(db, "a", published_at_millis=None, datetime=when, date="8 Nov 2026")
    for write in (lambda: feed.rebuild(db), lambda: feed.refresh(db, ["a"])):
        write()
        doc = db.collection("feed").document("2026-12-25a").get().to_dict()
        assert feed.unpack(doc)["a"]["published_at_millis"] == int(when.timestamp() * 1000)


def test_a_refresh_reads_only_what_changed():
    db = Memory()
    for n in range(40):
        put(db, f"a{n}", "2026-12-24b" if n < 20 else "2026-12-25a")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(feed, "slot", lambda snap: BUNDLES[snap.id])
        patch.setattr(feed.firestore, "transactional", transactional)
        feed.rebuild(db)
        db.reads.clear()
        change(db, "a30", title="New")
        feed.refresh(db, ["a30"])
    assert db.reads == ["feed/index", "current_affairs/a30", "feed/2026-12-25a"]


def test_a_check_only_tells_what_is_not_in_step(db, capsys):
    put(db, "a")
    put(db, "b", "2026-12-24b")
    feed.rebuild(db)
    before = index(db)
    assert feed.rebuild(db, apply=False) == [] and "not in step: none" in capsys.readouterr().out
    change(db, "a", title="Changed by hand in the console")
    db.collection("current_affairs").document("b").delete()
    assert feed.rebuild(db, apply=False) == ["2026-12-24b", "2026-12-25a"] and index(db) == before
    feed.rebuild(db)
    assert app(db) == {"2026-12-25a": {"a": "Changed by hand in the console"}}


def test_a_lost_bundle_is_made_again_and_not_replaced_by_one_article(db):
    put(db, "a")
    put(db, "b")
    feed.rebuild(db)
    db.collection("feed").document("2026-12-25a").delete()
    change(db, "b", title="New")
    feed.refresh(db, ["b"])
    # The index has the old version, so the first look has to go to all articles.
    assert app(db) == {"2026-12-25a": {"a": "Story a", "b": "New"}}


def test_a_rebuild_does_not_overwrite_a_job_that_was_faster(db, monkeypatch):
    put(db, "a")
    feed.rebuild(db)
    change(db, "a", title="Second")
    read = feed.storage.quota_read

    def slow(query):
        rows = read(query)
        change(db, "a", title="Third")
        feed.refresh(db, ["a"])
        return rows

    monkeypatch.setattr(feed.storage, "quota_read", slow)
    with pytest.raises(RuntimeError, match="feed_changed_meanwhile"):
        feed.rebuild(db)
    assert app(db)["2026-12-25a"] == {"a": "Third"}


def test_many_articles_and_bundles_go_in_parts(db, monkeypatch):
    monkeypatch.setattr(feed, "ARTICLES_AT_ONCE", 2)
    monkeypatch.setattr(feed, "BUNDLES_AT_ONCE", 2)
    for n in range(5):
        put(db, f"a{n}", f"2026-12-2{n}a")
    assert len(feed.rebuild(db)) == 5 and len(app(db)) == 5
    for n in range(5):
        change(db, f"a{n}", title=f"New {n}")
    assert len(feed.refresh(db, [f"a{n}" for n in range(5)])) == 5
    assert [list(rows.values()) for rows in app(db).values()] == [[f"New {n}"] for n in (4, 3, 2, 1, 0)]


def test_a_bundle_never_outgrows_its_document(db, monkeypatch, capsys):
    monkeypatch.setattr(feed, "MOST", 3)
    for n in range(5):
        put(db, f"a{n}", published_at_millis=n)
    put(db, "b", "2026-12-24b")
    feed.rebuild(db)
    assert app(db) == {"2026-12-25a": {f"a{n}": f"Story a{n}" for n in (2, 3, 4)}, "2026-12-24b": {"b": "Story b"}}
    assert "::warning::FEED has no room for 2 of 5 articles" in capsys.readouterr().out
    change(db, "a0", title="Changed")
    assert feed.refresh(db, ["a0"]) == [] == feed.rebuild(db)


def test_the_edition_looks_again_at_the_last_day(db, monkeypatch):
    now = datetime.now(timezone.utc)
    put(db, "new", updated_at=now)
    put(db, "old", "2026-12-24a", updated_at=now.replace(year=2025))
    assert feed.recent(db, 24) == ["new"]


def test_a_job_with_many_articles_makes_a_new_version_every_quarter_of_an_hour(monkeypatch, capsys):
    clock, calls, broken = [1000.0], [], []

    def refresh(db, ids):
        if broken:
            raise ConnectionError("the line was lost")
        calls.append(set(ids))

    monkeypatch.setattr(feed.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(feed, "refresh", refresh)
    later = feed.Later("db")
    for minute, uid in ((3, "a"), (14, "b"), (16, "c"), (20, "d")):
        clock[0] = 1000 + 60 * minute
        later.add(uid)
    assert calls == [{"a", "b", "c"}]
    broken.append(True)
    later.flush()
    assert "FEED NOT REFRESHED ConnectionError" in capsys.readouterr().out
    broken.clear()
    later.flush()
    later.flush()
    assert calls == [{"a", "b", "c"}, {"d"}], "a failed one is tried again, a finished one is not"


# The free plan has 10 GiB of downloads a month for the app and all jobs. A whole article has 30 KB.


def test_the_relevance_job_downloads_only_the_articles_it_analyses(db):
    done = dict(status="done", content_hash="h", index_version="v", prompt_version=relevance.C.PROMPT_VERSION)
    for n, (uid, state, more) in enumerate([
        ("old", done, {}), ("no-teaser", done, {}), ("new", None, {}), ("changed", dict(done, content_hash="before"), {}),
        ("hidden", None, dict(is_active=False)), ("held", None, dict(status="held")),
    ]):
        teaser = {} if uid == "no-teaser" else dict(relevance_level="Low", pyq_count=0)
        put(db, uid, **{**dict(status="published", translation_content_hash="h", published_at_millis=1_798_000_000_000 + n), **teaser, **more})
        if state:
            db.collection("_relevance_state").document(uid).set(state)
    found = {snap.id: (action, "content" in snap.to_dict()) for snap, _, action in relevance.work(db, "v", 10)}
    assert found == {"changed": ("analyse", True), "new": ("analyse", True), "no-teaser": ("teaser", False)}
    assert list(found) == ["changed", "new", "no-teaser"], "the newest first"
    assert [snap.id for snap, *_ in relevance.work(db, "v", 1)] == ["changed", "no-teaser"]


def test_the_cleanup_keeps_the_analysis_of_a_hidden_article(db):
    put(db, "live")
    put(db, "hidden", is_active=False, hidden=dict(was=dict(status="published")))
    put(db, "withdrawn", is_active=False)
    for uid in ("live", "hidden", "withdrawn", "deleted"):
        for name in ("_relevance_state", "exam_analysis"):
            db.collection(name).document(uid).set(dict(level="Low"))
    assert relevance.cleanup(db) == 2
    left = [uid for uid in ("live", "hidden", "withdrawn", "deleted") if db.collection("exam_analysis").document(uid).get().exists]
    assert left == ["live", "hidden"]


def test_the_photo_repair_looks_only_at_photos(db):
    import repair_images as job

    for n, (uid, more) in enumerate([("oldest", {}), ("no-link", dict(link=None)), ("hidden", dict(is_active=False)), ("held", dict(quality_report=dict(passed=False))), ("b", {}), ("a", {})]):
        put(db, uid, **{**dict(link="https://example.org/" + uid, image=dict(source="pexels"), published_at_millis=n), **more})
    found = job.live(db, 5)
    assert [uid for uid, _ in found] == ["a", "b"]
    assert all(set(a) == {"is_active", "image", "link", "published_at_millis", "quality_report"} for _, a in found)
    assert len(job.live(db, 400)) == 3


@pytest.fixture
def refreshed(monkeypatch):
    """The articles that a job brings into the app."""
    calls = []
    monkeypatch.setattr(feed, "refresh", lambda db, ids: calls.append(sorted(ids)))
    return calls


def test_the_edition_brings_its_articles_into_the_app(refreshed, monkeypatch):
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    monkeypatch.setattr(publication, "commit_article", lambda db, row, edition: None if row["id"] != "bad" else 1 / 0)
    publication.commit_selected("db", [dict(id="b"), dict(id="bad"), dict(id="a")], edition=True)
    assert refreshed == [["a", "b"]]
    run = publication.Run.__new__(publication.Run)
    run.db, run.apply, run.saved, run.feed = "db", True, set(), feed.Later("db", every=0)
    run.save(dict(id="c"))
    run.save(dict(id="bad"))
    assert refreshed[1:] == [["c"]] and run.saved == {"c"}


def test_the_relevance_job_brings_its_teasers_into_the_app(refreshed, monkeypatch):
    def job(actions, error=None):
        rows = [(Mock(id=uid, to_dict=lambda: {}), None, action) for uid, action in actions]
        monkeypatch.setattr(relevance, "work", lambda *a: rows)
        monkeypatch.setattr(relevance, "save", lambda db, uid, *a: uid != "changed")
        monkeypatch.setattr(relevance, "save_teaser", lambda db, uid: uid != "gone")
        monkeypatch.setattr(relevance, "save_failure", lambda *a: None)
        monkeypatch.setattr(relevance, "cleanup", lambda db: 0)
        answers = iter([dict(level="High", score=1, pyq_count=2, terms=[])] * 3 + [error] * 9)

        def analyse(*a):
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return answer

        return relevance.run_job("db", SimpleNamespace(clusters=[], version="v"), None, analyse, 9, 99, log=lambda text: None)

    counts = job([("a", "analyse"), ("changed", "analyse"), ("b", "teaser"), ("gone", "teaser")])
    assert refreshed == [["a", "b"]] and (counts["done"], counts["teaser"], counts["changed"]) == (1, 1, 1)
    with pytest.raises(RuntimeError):
        job([(uid, "analyse") for uid in "abcdef"], KeyError("x"))
    assert refreshed[1] == ["a", "b", "c"], "what was saved before the crash is not lost"


def test_corrections_quizzes_and_withdrawals_reach_the_app(refreshed, monkeypatch, tmp_path):
    done = dict(is_active=True, title="T", quiz=[], quiz_status="pending", content_version=quiz_backfill.study.VERSION, status="published")
    snap = Mock(id="q", update_time=1, to_dict=lambda: done)
    snap.reference.get.return_value = snap
    snap.reference.collection.return_value.stream.return_value = []
    db = Mock()
    db.collection.return_value.document.return_value.get.return_value = snap
    db.collection.return_value.where.return_value.limit.return_value.stream.return_value = [snap]
    for module in (corrections, quiz_backfill):
        monkeypatch.setattr(module.firestore, "transactional", lambda fn: lambda *a: True)
    monkeypatch.setattr(corrections, "check", lambda a: None)
    monkeypatch.setattr(corrections, "corrected", lambda a, c: dict(a, title="Right"))
    assert corrections.run(db, {"x": [{}]}) == 0 and refreshed == []      # only looked at
    assert corrections.run(db, {"x": [{}]}, apply=True) == 0 and refreshed == [["x"]]
    # The second run finds nothing to correct and still repairs what the first one may have left.
    monkeypatch.setattr(corrections, "corrected", lambda a, c: None)
    assert corrections.run(db, {"x": [{}]}, apply=True) == 0 and refreshed == [["x"], ["x"]]
    refreshed.pop()
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    monkeypatch.setattr(quiz_backfill.study, "validate_edition", lambda rows: None)
    monkeypatch.setattr(quiz_backfill, "ready_update", lambda *a: {})
    monkeypatch.setattr(quiz_backfill.budget, "article", lambda deadline: Mock(__enter__=Mock(), __exit__=Mock(return_value=False)))
    assert quiz_backfill.backfill(db, Mock(remaining=9, deadline=float("inf"))) == 1 and refreshed[1:] == [["q"]]


def test_a_takedown_takes_the_copy_with_it(refreshed, monkeypatch):
    """Also when a later part of the takedown fails."""
    row = dict(link="https://example.org/a", source="Example", facts=[])
    snap = Mock(id="a", exists=True, update_time=1, to_dict=lambda: row)
    monkeypatch.setattr(takedown.S, "add_block", lambda *a: takedown.S.keys(row["link"], row["source"])[0])
    monkeypatch.setattr(takedown.S, "backup", lambda *a: None)
    db = Mock()
    db.collection.return_value.document.return_value.get.return_value = snap
    db.get_all.return_value = [snap]
    monkeypatch.setattr(takedown.S, "pages", lambda *a: [snap])
    takedown.take(db, url=row["link"])
    assert refreshed == [["a"]]
    monkeypatch.setattr(takedown.S, "pages", Mock(side_effect=ConnectionError("the line was lost")))
    with pytest.raises(ConnectionError):
        takedown.take(db, id="a")
    assert refreshed == [["a"], ["a"]]


def test_the_photo_repair_brings_its_photos_into_the_app(refreshed, monkeypatch, tmp_path):
    import repair_images as job

    monkeypatch.chdir(tmp_path)
    stories = [(uid, dict(title=uid)) for uid in ("a", "b", "c")]
    monkeypatch.setattr(job, "live", lambda db, limit: stories)
    monkeypatch.setattr(job, "sort_out", lambda rows: ({}, ["a", "b", "c"]))
    monkeypatch.setattr(job, "record", lambda db, owners: 0)
    monkeypatch.setattr(job, "exchange", lambda db, uid, before, after: "conflict" if uid == "b" else "updated")
    monkeypatch.setattr(job.photos.Photos, "load", lambda db: Mock(resolve=lambda *a, **k: dict(image=dict(source="wikimedia"))))
    db = Mock(project="x")
    db.collection.return_value.document.return_value.get.return_value.to_dict.return_value = dict(title="T", is_active=True)
    job.repair(db, pause=0)
    assert refreshed == [["a", "c"]]


def test_every_tool_that_writes_articles_knows_the_bundles():
    """A new tool that changes current_affairs and forgets the app is found here."""
    writes = re.compile(r"\b(?:tx|batch|ref|reference|snap\.reference|document\([^)]*\))\.(?:set|update|create|delete)\(|\bbatch\.update\(")
    # education.py refuses published articles, main.py only notes reports of readers, and
    # storage.save() belongs to publication.py, which does it for the edition.
    exempt = {"education.py", "main.py", "acenews/storage.py", "acenews/feed.py"}
    found = set()
    for path in [*ROOT.glob("*.py"), *ROOT.glob("acenews/*.py"), *ROOT.glob("relevance/*.py")]:
        text, name = path.read_text(), str(path.relative_to(ROOT))
        if "current_affairs\"" in text.replace("'", '"') and writes.search(text) and name not in exempt:
            found.add(name)
            assert re.search(r"\bfeed\.(refresh|follow|rebuild|Later)\(", text), name
    assert {"acenews/hide.py", "acenews/takedown.py", "acenews/corrections.py", "repair_images.py", "refresh_images.py",
            "relevance/publish.py"} <= found


def test_the_workflows():
    text = (ROOT / ".github/workflows/current_affairs.yml").read_text()
    step = text[text.index("- name: Bring the bundles of the app in step"):]
    assert step.index("always()") < step.index("acenews.feed recent") < step.index("Delete Firebase credentials")
    assert text.index("python -u repair_images.py") < text.index("acenews.feed recent"), "with the new photos"
    by_hand = (ROOT / ".github/workflows/feed.yml").read_text()
    assert "default: check" in by_hand and "github.ref == 'refs/heads/main'" in by_hand
    assert "schedule" not in by_hand and "push:" not in by_hand
    assert "${{" not in by_hand.split("run: python -u")[1]
