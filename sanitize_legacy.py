"""Offline hygiene only. This does not certify legacy copy or claim a rewrite."""

import argparse, collections, hashlib
from acenews import storage as S, config as C, editor as E, feed


def patch(row, counts):
    edits = {}
    if "source_text" in row:
        value = row["source_text"]
        if isinstance(value, str) and value:
            edits["source_sha256"] = hashlib.sha256(value.encode()).hexdigest()
        edits["source_text"] = None
        if value:
            counts["source_text"] += 1
    for key in ("translation_status", "quiz_status"):
        if row.get(key) not in (None, "ready"):
            edits[key] = None
            counts[key] += 1
    for key in ("translation_error", "quiz_error"):
        if row.get(key):
            edits[key] = None
    if row.get("quiz_status") != "ready":
        edits.update(quiz=None, has_quiz=False, quiz_question_count=0)
    if "facts" in row and "date" in row and not row.get("link"):
        cards = row["facts"]
        for card in cards:
            if card.get("quality_report"):
                continue
            why = card.get("why_it_matters")
            if why and (not E.safe(why) or not E.grounded(why, [card.get("fact", "")])):
                counts["unverified_takeaway"] += 1
                card.update(why_it_matters=None, key_takeaway=None)
        edits["facts"] = cards
    return edits


def run(db, apply=False, backup=None):
    counts = collections.Counter()
    for col in ("current_affairs", "science_facts"):
        pending = []

        def flush():
            if pending and apply:
                S.backup(backup, [s for s, _ in pending])
                batch = db.batch()
                for s, edits in pending:
                    batch.update(
                        s.reference,
                        edits,
                        option=db.write_option(last_update_time=s.update_time),
                    )
                batch.commit()
                counts["updated"] += len(pending)
            pending.clear()

        for snap in S.pages(db.collection(col)):
            row = snap.to_dict()
            if row.get("quality_report"):
                continue
            edits = patch(snap.to_dict(), counts)
            if col == "science_facts":
                edits = {k: v for k, v in edits.items() if k == "facts"}
            edits = {k: v for k, v in edits.items() if row.get(k) != v}
            if edits:
                counts[col] += 1
                pending.append((snap, edits))
            if len(pending) >= 40:
                flush()
        flush()
    if apply:
        feed.rebuild(db)
    print("APPLY" if apply else "DRY RUN", dict(counts))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true")
    p.add_argument("--backup")
    a = p.parse_args()
    if a.apply and not a.backup:
        p.error("provide --backup PATH")
    run(S.database(), a.apply, a.backup)
