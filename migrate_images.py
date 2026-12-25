"""Dry-run first. Rebuild all image fields without fetching a single publisher asset."""

import argparse, collections
from acenews import feed, storage as S, media as M, editor as E


def replacement(collection, uid, row):
    data = dict(row)
    changes = 0
    if collection == "current_affairs":
        if (
            M.valid(row.get("image"))
            and row.get("image_selection_version") == M.VERSION
            and all(row.get(k) == v for k, v in M.legacy(row["image"]).items())
        ):
            return data, 0
        topic = E.score(str(row.get("title", "")), row.get("category", ""))[1]
        for k in data:
            if k.startswith("image_") or k in (
                "photo_id",
                "thumbnail",
                "thumbnail_url",
                "og_image",
                "publisher_image",
                "media_url",
            ):
                data[k] = None
        data.update(M.legacy(M.generated(topic, uid)))
        changes = 1
    else:
        covers = {}
        for i, card in enumerate(data.get("facts", [])):
            topic = card.get("subject") or card.get("category") or "science"
            if not M.valid(card.get("image")):
                card["image"] = M.generated(topic, uid + "-" + str(i))
                changes += 1
            covers.setdefault(topic, card["image"]["url"])
            for k in (
                "image_url",
                "thumbnail_url",
                "video_url",
                "video_provider",
                "video_credit",
                "video_credit_url",
            ):
                if k in card:
                    card[k] = card["image"]["url"] if k == "image_url" else None
            if "video" in card and not M.valid(card["video"]):
                card["video"] = None
        for sub in data.get("subjects", []):
            url = covers.get(sub.get("name"))
            if sub.get("cover_url") != url:
                changes += 1
            sub.update(cover_url=url, cover_color=None)
    return data, changes


def run(db, apply=False, path=None, limit=None):
    totals = collections.Counter()
    for collection in ("current_affairs", "science_facts"):
        pending = []

        def flush():
            if apply and pending:
                S.backup(path, [snap for snap, _ in pending])
                batch = db.batch()
                for snap, data in pending:
                    # Condition each minimal update on the exported version.
                    batch.update(
                        snap.reference,
                        data,
                        option=db.write_option(last_update_time=snap.update_time),
                    )
                batch.commit()
                totals["updated"] += len(pending)
            pending.clear()

        for i, snap in enumerate(S.pages(db.collection(collection))):
            if limit and i >= limit:
                break
            row = snap.to_dict()
            totals[collection] += 1
            updated, count = replacement(collection, snap.id, snap.to_dict())
            if not count:
                continue
            totals["assets_or_covers"] += count
            totals["documents_to_update"] += 1
            totals[str(row.get("image_type") or "other")] += 1
            pending.append(
                (
                    snap,
                    {k: v for k, v in updated.items() if k not in row or row[k] != v},
                )
            )
            if len(pending) >= 40:
                flush()
        flush()
    if apply:
        feed.rebuild(db)
    print("APPLY" if apply else "DRY RUN", dict(totals))
    return totals


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    p.add_argument("--backup")
    p.add_argument("--limit", type=int)
    args = p.parse_args()
    if args.apply and not args.backup:
        p.error("supply --backup PATH")
    run(S.database(), args.apply, args.backup, args.limit)
