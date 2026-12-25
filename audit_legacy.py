"""Hide deterministic legacy failures without applying undocumented rewrites."""

from collections import Counter
import argparse, re
from acenews import config as C, editor as E, feed, storage as S


def issues(item, story=False):
    reasons = set()
    title = item.get("title") or ""
    fields = (
        ["title", "fact", "why_it_matters", "key_takeaway", "exam_tags"]
        if story
        else [
            "title",
            "brief",
            "content",
            "localizations",
            "key_facts",
            "exam_relevance",
            "revision_points",
        ]
    )
    for text in E.strings([item.get(k) for k in fields]):
        if C.JUNK.search(text) or C.WALL.search(text):
            reasons.add("boilerplate")
        if C.FILLER.search(text):
            reasons.add("generic_filler")
    if (
        not E.words(title)
        or E.words(title)[-1].casefold() in C.DANGLING
        or re.search(r"\d+-year$|\.{3}|…", title)
    ):
        reasons.add("unfinished")
    if len(title) > (C.CARD if story else C.TITLE):
        reasons.add("headline_length")
    if not story:
        if not E.brief_ok(item.get("brief")):
            reasons.add("brief")
        if C.LOW.search(title + " " + (item.get("brief") or "")):
            reasons.add("local_promotion")
    return sorted(reasons)


def plan(col, doc, counts):
    if doc.get("quality_report") or not doc.get("is_active"):
        return {}
    if col == "current_affairs":
        bad = issues(doc)
        if not bad:
            counts["remaining_articles"] += 1
            return {}
        counts.update(bad)
        counts["article_holds"] += 1
        return dict(
            is_active=False,
            status="held",
            publish_state="held",
            legacy_hold=True,
            quality_report=dict(
                passed=False, reasons=bad, checks={k: False for k in bad}
            ),
        )
    cards = doc["facts"]
    kept = [
        a
        for a in cards
        if a.get("quality_report", {}).get("passed") or not issues(a, True)
    ]
    counts["remaining_cards"] += len(kept)
    if len(kept) == len(cards):
        return {}
    counts["story_holds"] += len(cards) - len(kept)
    if not kept:
        counts["edition_holds"] += 1
        return dict(is_active=False, status="held")
    rings = []
    for ring in doc.get("subjects", []):
        group = [a for a in kept if a.get("subject") == ring["name"]]
        if group:
            rings.append(
                {**ring, "count": len(group), "cover_url": group[0]["image"]["url"]}
            )
    return dict(facts=kept, count=len(kept), subjects=rings)


def run(db, apply=False, path=None):
    counts = Counter()
    for col in ("current_affairs", "science_facts"):
        queue = []

        def flush():
            if apply and queue:
                S.backup(path, [s for s, _ in queue])
                batch = db.batch()
                for s, update in queue:
                    batch.update(
                        s.reference,
                        update,
                        option=db.write_option(last_update_time=s.update_time),
                    )
                    batch.set(
                        db.collection("rejections").document(),
                        dict(
                            path=s.reference.path,
                            reasons=update.get("quality_report", {}).get(
                                "reasons", ["legacy_card_quality"]
                            ),
                            at=S.firestore.SERVER_TIMESTAMP,
                        ),
                    )
                batch.commit()
                counts["updated"] += len(queue)
            queue.clear()

        for snap in S.pages(db.collection(col)):
            update = plan(col, snap.to_dict(), counts)
            if update:
                queue.append((snap, update))
            if len(queue) >= 40:
                flush()
        flush()
    if apply:
        feed.rebuild(db)
    print("APPLY" if apply else "DRY RUN", dict(counts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup")
    args = parser.parse_args()
    if args.apply and not args.backup:
        parser.error("provide --backup PATH")
    run(S.database(), args.apply, args.backup)
