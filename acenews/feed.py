"""The stories of the app in a few documents, so that a start of the app costs a handful of reads.

Firestore's free plan has 50,000 reads a day and 10 GiB of downloads a month, for the app, the
publisher and the Premium check together. On 25 December 2026 the app read every live article by
itself: 142 reads and 4.8 MB a start, so 70 starts a day would have used up the downloads.

  feed/index         {format, updated_at, bundles: [{id, version, count}]}, the newest first.
                     The app listens to this document only.
  feed/2026-12-25a   {version, count, data}: the live articles that were first saved in this half
                     of a day in India (a until 13:00, the midnight edition, and b after it), as
                     gzipped JSON with the fields that the app shows. An edition has 50 articles.

The app keeps the bundles it has and reads one again only when its version has changed.

current_affairs stays as it is. Older versions of the app read it, and newer ones do when there is
no index. So whatever changes an article there calls refresh() with its id afterwards. At its end
every edition looks again at all articles of the last day, in case a job died in between, and
feed.yml makes the bundles again after a change by hand.
"""

import argparse
import gzip
import hashlib
import json
import time
from datetime import datetime, timedelta, timezone

from firebase_admin import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from . import storage

ARTICLES, FEED, INDEX, FORMAT = "current_affairs", "feed", "index", 1
INDIA = timezone(timedelta(hours=5, minutes=30))
# Everything that Article.fromFields in the app reads. Keep both in step.
FIELDS = (
    "is_active", "publish_state", "title", "brief", "content", "category", "source", "source_name", "date",
    "published_at_millis", "link", "language", "localizations", "translation_status", "quality_score",
    "quiz_status", "quiz_question_count", "quiz_content_hash",
    "image", "image_url", "image_credit", "image_label", "image_source_url", "image_license", "image_license_url",
    "image_alt", "image_fallback_urls", "image_width", "image_height",
    "evidence_sources", "fact_source_ids", "source_mode", "also_reported_by",
    "exam_score", "exam_level", "target_exams", "static_gk", "relevance_level", "pyq_count", "analysis_status",
)
# row() also looks at this one. The rest of a document is a third of its size.
READ = (*FIELDS, "datetime")
# Articles in one transaction, and bundles in one write. A request to Firestore has room for 10 MiB.
ARTICLES_AT_ONCE, BUNDLES_AT_ONCE = 100, 25
# Articles in one bundle. A document has room for 1 MiB, which is about 250 of them.
MOST = 200


def slot(snap):
    """The bundle of an article for good, by the time it was first saved."""
    t = snap.create_time.astimezone(INDIA)
    return f"{t:%Y-%m-%d}{'a' if t.hour < 13 else 'b'}"


def row(snap):
    """An article as the app gets it, or None when readers may not see it."""
    doc = snap.to_dict() or {}
    if doc.get("is_active") is not True or doc.get("publish_state", "published") != "published":
        return None
    item = {k: doc[k] for k in FIELDS if doc.get(k) is not None}
    # The articles of November have times where newer ones have a number and a text.
    times = [doc[k] for k in ("datetime", "date") if isinstance(doc.get(k), datetime)]
    if times:
        item["published_at_millis"] = int(times[0].timestamp() * 1000)
    if isinstance(doc.get("date"), datetime):
        day = doc["date"].astimezone(INDIA)
        item["date"] = f"{day.day} {day:%b %Y}"
    return dict(item, id=snap.id)


def pack(rows):
    if len(rows) > MOST:  # Never an edition, but perhaps a collection that somebody has imported again.
        print("::warning::FEED has no room for", len(rows) - MOST, "of", len(rows), "articles")
        newest = sorted(rows, key=lambda uid: (rows[uid].get("published_at_millis", 0), uid), reverse=True)
        rows = {uid: rows[uid] for uid in newest[:MOST]}
    text = json.dumps(
        [rows[uid] for uid in sorted(rows)], ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    ).encode()
    version = hashlib.sha256(text).hexdigest()[:16]
    return dict(version=version, count=len(rows), data=gzip.compress(text, mtime=0))


def unpack(doc):
    return {item["id"]: item for item in json.loads(gzip.decompress(doc["data"]))}


def listed(index):
    return {b["id"]: b for b in (index.to_dict() or {}).get("bundles", [])}


def store(tx, db, bundles, entries):
    """Write bundles together with the index that names them. One without articles goes away."""
    col = db.collection(FEED)
    for name, doc in bundles.items():
        if doc["count"]:
            tx.set(col.document(name), doc)
            entries[name] = dict(id=name, version=doc["version"], count=doc["count"])
        else:
            tx.delete(col.document(name))
            entries.pop(name, None)
    order = [entries[name] for name in sorted(entries, reverse=True)]
    tx.set(col.document(INDEX), dict(format=FORMAT, updated_at=firestore.SERVER_TIMESTAMP, bundles=order))


def _refresh(tx, db, ids):
    """The bundles written, or None when they have to be made from all articles."""
    col = db.collection(FEED)
    index = col.document(INDEX).get(transaction=tx)
    if not index.exists:
        return None
    entries, changed, bundles = listed(index), {}, {}
    refs = [db.collection(ARTICLES).document(uid) for uid in ids]
    for snap in db.get_all(refs, field_paths=READ, transaction=tx):
        if snap.exists:
            changed.setdefault(slot(snap), {})[snap.id] = row(snap)
    for name, rows in changed.items():
        doc = col.document(name).get(transaction=tx).to_dict()
        if name in entries and not doc:
            return None
        rows = {**(unpack(doc) if doc else {}), **rows}
        doc = pack({uid: item for uid, item in rows.items() if item})
        if doc["version"] != entries.get(name, pack({}))["version"]:
            bundles[name] = doc
    if bundles:
        store(tx, db, bundles, entries)
    return sorted(bundles)


def refresh(db, ids):
    """Bring the bundles in step with these articles, whatever has happened to them. Costs one
    read for each, one for each of their bundles and one for the index."""
    ids, written = sorted(set(ids)), set()
    if not ids:
        return []
    for start in range(0, len(ids), ARTICLES_AT_ONCE):
        done = firestore.transactional(_refresh)(db.transaction(), db, ids[start : start + ARTICLES_AT_ONCE])
        if done is None:
            return rebuild(db)
        written.update(done)
    print("FEED", len(ids), "articles, new versions of", " ".join(sorted(written)) or "no bundle")
    return sorted(written)


def _replace(tx, db, bundles, seen):
    index = db.collection(FEED).document(INDEX).get(transaction=tx)
    entries = listed(index)
    if any(entries.get(name) != seen.get(name) for name in bundles):
        raise RuntimeError("feed_changed_meanwhile")  # Start again: another job was faster.
    store(tx, db, bundles, entries)


def rebuild(db, apply=True):
    """Make the bundles from all live articles, which reads each of them once: the first time,
    and after a change by hand. Without apply it only tells which bundles are not in step."""
    seen = listed(db.collection(FEED).document(INDEX).get())
    live = db.collection(ARTICLES).where(filter=FieldFilter("is_active", "==", True)).select(READ)
    groups = {name: {} for name in seen}
    for snap in storage.quota_read(lambda: list(live.stream())):
        if item := row(snap):
            groups.setdefault(slot(snap), {})[snap.id] = item
    bundles = {name: pack(rows) for name, rows in groups.items()}
    names = [n for n in sorted(bundles, reverse=True) if bundles[n]["version"] != seen.get(n, {}).get("version")]
    print("FEED", sum(map(len, groups.values())), "live articles,", len(groups), "bundles, not in step:", " ".join(names) or "none")
    for start in range(0, len(names) if apply else 0, BUNDLES_AT_ONCE):
        some = {name: bundles[name] for name in names[start : start + BUNDLES_AT_ONCE]}
        firestore.transactional(_replace)(db.transaction(), db, some, seen)
        print("FEED written", " ".join(some))
    return sorted(names)


def follow(db, ids):
    """refresh() after a job that has done its own work: a failure is a warning, not the end. The
    next edition looks at these articles again."""
    try:
        refresh(db, ids)
        return True
    except Exception as exc:
        print("::warning::FEED NOT REFRESHED", type(exc).__name__)
        return False


class Later:
    """For a job that changes one article after another. Every open app fetches every new version of
    a bundle, so there is a new one only every quarter of an hour, and at the end with flush()."""

    def __init__(self, db, every=900):
        self.db, self.every, self.ids, self.last = db, every, set(), time.monotonic()

    def add(self, *ids):
        self.ids.update(ids)
        if time.monotonic() - self.last >= self.every:
            self.flush()

    def flush(self):
        self.last = time.monotonic()
        if self.ids and follow(self.db, self.ids):
            self.ids.clear()


def recent(db, hours):
    """The articles that were saved in the last hours."""
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    saved = db.collection(ARTICLES).where(filter=FieldFilter("updated_at", ">=", since)).select([])
    return [snap.id for snap in storage.quota_read(lambda: list(saved.stream()))]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["check", "rebuild", "recent"])
    p.add_argument("--hours", type=int, default=24, help="for recent: articles saved in the last hours")
    a = p.parse_args()
    if a.action == "recent":
        refresh(storage.database(), recent(storage.database(), a.hours))
    else:
        rebuild(storage.database(), apply=a.action == "rebuild")
