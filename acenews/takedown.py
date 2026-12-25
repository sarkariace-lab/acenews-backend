"""Block first, then hide legacy reads. No media bytes or source pages live on disk."""

import argparse, time
from . import feed, storage as S


def take(db, *, url=None, source=None, id=None, reason="requested", backup=None):
    col = db.collection("current_affairs")
    if id:
        row = (
            col.document(id).get().to_dict()
            or db.collection("_article_sources").document(id).get().to_dict()
            or {}
        )
        if not row.get("link"):
            row = db.collection("_article_sources").document(id).get().to_dict() or {}
        if not row.get("link"):
            raise ValueError("unknown_article")
        url = row["link"]
    key = S.add_block(db, url, source, reason)
    backup = backup or f"takedown-{time.time_ns()}.jsonl"
    count = 0

    def match(link, name):
        return bool(link and name and key in S.keys(link, name))

    def update(items):
        if not items:
            return
        S.backup(backup, [s for s, _ in items])
        batch = db.batch()
        for snap, changes in items:
            batch.update(
                snap.reference,
                changes,
                option=db.write_option(last_update_time=snap.update_time),
            )
        batch.commit()

    def withdraw(items):
        """An article leaves the app when its copy in the bundles is gone, too."""
        update(items)
        feed.refresh(db, [snap.id for snap, _ in items])

    pending = []
    if id:
        snap = col.document(id).get()
        if snap.exists:
            purge = {
                k: None
                for k in snap.to_dict()
                if k.startswith("image") or k in {"source_text", "raw_text", "photo_id"}
            }
            withdraw(
                [
                    (
                        snap,
                        {
                            **purge,
                            "is_active": False,
                            "status": "withdrawn",
                            "publish_state": "withdrawn",
                        },
                    )
                ]
            )
            count += 1
    # Read a small index to catch equivalent URLs, then export only matched full documents.
    candidates = col.select(["link", "source"])
    for snap in S.pages(candidates, 500):
        row = snap.to_dict()
        if snap.id == id or not match(row.get("link"), row.get("source")):
            continue
        pending.append(snap.reference)
    matches = pending
    pending = []

    def full_documents():
        for start in range(0, len(matches), 100):
            yield from db.get_all(matches[start : start + 100])

    for snap in full_documents():
        row = snap.to_dict() or {}
        if not match(row.get("link"), row.get("source")):
            continue
        changes = {
            "is_active": False,
            "status": "withdrawn",
            "publish_state": "withdrawn",
        }
        for field in row:
            if field.startswith("image") or field in {
                "source_text",
                "raw_text",
                "photo_id",
            }:
                changes[field] = None
        pending.append((snap, changes))
        count += 1
        if len(pending) >= 100:
            withdraw(pending)
            pending = []
    withdraw(pending)
    pending = []
    for snap in S.pages(db.collection("science_facts")):
        row = snap.to_dict()
        cards = [
            c
            for c in row["facts"]
            if not match(c.get("source_url"), c.get("source_name"))
        ]
        if len(cards) == len(row["facts"]):
            continue
        subjects = []
        for sub in row.get("subjects", []):
            members = [c for c in cards if c.get("subject") == sub["name"]]
            if members:
                subjects.append(
                    {
                        **sub,
                        "count": len(members),
                        "cover_url": members[0]["image"]["url"],
                    }
                )
        changes = dict(facts=cards, subjects=subjects, count=len(cards))
        if not cards:
            changes.update(is_active=False, status="withdrawn")
        pending.append((snap, changes))
    update(pending)
    print("Withdrawn articles", count, "story editions updated", len(pending))
    return key


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    for arg in ("url", "id", "source"):
        g.add_argument("--" + arg)
    p.add_argument("--reason", default="requested")
    p.add_argument("--backup")
    take(S.database(), **vars(p.parse_args()))
