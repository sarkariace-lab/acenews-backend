"""Take older articles out of the app, or bring them back. Nothing is deleted: a hidden article
keeps its text, picture and quiz, and `hidden` notes what it was before. firestore.rules let a
reader see an article only while is_active is true, so a hidden one is out of reach."""

import argparse
from datetime import datetime

from firebase_admin import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from . import feed, storage

STATE = ("status", "publish_state")  # the oldest articles have neither
BATCH = 100


def find(db, action, before, ids=()):
    """Live articles first saved before the given time, or for restore the hidden ones."""
    field, value = ("publish_state", "hidden") if action == "restore" else ("is_active", True)
    query = (
        db.collection("current_affairs")
        .where(filter=FieldFilter(field, "==", value))
        .select(["hidden", *STATE])
    )
    rows = storage.quota_read(lambda: list(query.stream()))
    rows = [s for s in rows if s.create_time < before and (not ids or s.id in ids)]
    return sorted(rows, key=lambda s: s.create_time)


def changes(action, doc):
    if action == "restore":
        was = doc["hidden"]["was"]
        back = {k: was.get(k, firestore.DELETE_FIELD) for k in STATE}
        return dict(back, is_active=True, hidden=firestore.DELETE_FIELD)
    was = {k: doc[k] for k in STATE if k in doc}
    note = dict(at=firestore.SERVER_TIMESTAMP, was=was)
    return dict(is_active=False, status="hidden", publish_state="hidden", hidden=note)


def run(db, action, before, expect=None, ids=()):
    rows = find(db, action, before, ids)
    print("ARTICLES", len(rows), "to restore" if action == "restore" else "live and saved before", before.isoformat())
    if rows:
        print("SAVED from", rows[0].create_time.isoformat(), "to", rows[-1].create_time.isoformat())
    for snap in rows:
        print("ARTICLE", snap.id)
    if action == "check":
        return len(rows)
    # The number comes from a check that somebody has read, so a wrong date cannot empty the app.
    if len(rows) != expect:
        raise ValueError(f"expected {expect} articles, found {len(rows)}: nothing was changed")
    for start in range(0, len(rows), BATCH):
        batch = db.batch()
        for snap in rows[start : start + BATCH]:
            batch.update(
                snap.reference,
                changes(action, snap.to_dict()),
                option=db.write_option(last_update_time=snap.update_time),
            )
        batch.commit()
        feed.refresh(db, [snap.id for snap in rows[start : start + BATCH]])
        print("DONE", action, min(start + BATCH, len(rows)), "of", len(rows))
    return len(rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["check", "hide", "restore"])
    p.add_argument("--before", required=True, help="time with zone, such as 2026-12-22T00:00+05:30")
    p.add_argument("--expect", default="", help="the number of articles that a check has shown")
    p.add_argument("--ids", default="", help="only these articles, separated by commas")
    a = p.parse_args()
    before = datetime.fromisoformat(a.before)
    if before.tzinfo is None:
        p.error("--before needs a time zone")
    run(
        storage.database(),
        a.action,
        before,
        int(a.expect) if a.expect else None,
        [i.strip() for i in a.ids.split(",") if i.strip()],
    )
