"""Fill generated slots with approved Pexels assets. No headlines or links leave Firestore."""

import os, time, argparse
from collections import Counter, defaultdict
from email.utils import parsedate_to_datetime
from datetime import datetime
import requests
from google.cloud.firestore_v1.base_query import FieldFilter
from acenews import config as C, feed, media as M, storage as S, editor as E


def candidates(cat):
    if "pexels" not in C.ALLOWED:
        return
    for page in (1, 2):
        for q in C.QUERIES[cat]:
            r = requests.get(
                "https://api.pexels.com/v1/search",
                params={
                    "query": q,
                    "page": page,
                    "per_page": 80,
                    "orientation": "landscape",
                },
                headers={"Authorization": os.environ["PEXELS_API_KEY"]},
                timeout=(4, 15),
                allow_redirects=False,
            )
            if r.status_code != 200:
                raise RuntimeError(f"Pexels HTTP {r.status_code}")
            for p in r.json()["photos"]:
                try:
                    m = M.candidate(p, q)
                    if not m:
                        continue
                    # A compact CDN size for the Android feed, with the original attribution intact.
                    url = p["src"]["large"]
                    m.update(url=url, thumb_url=url, query=q)
                    if M.valid(m):
                        yield m
                except (ValueError, TypeError, KeyError, AttributeError):
                    continue


def ledger_key(m):
    return M.digest(m["source"] + m["asset_id"])


class Pool:
    def __init__(self, existing):
        self.existing = existing
        self.streams = {}
        self.assets = defaultdict(list)
        self.new = defaultdict(dict)

    def choose(self, cat, story):
        cat = M.category(cat)
        if cat not in self.streams:
            self.streams[cat] = candidates(cat)
        for m in self.streams[cat]:
            key = ledger_key(m)
            if key in self.existing or key in self.new:
                continue
            self.assets[cat].append(m)
            break
        else:
            m = next(
                (a for a in self.assets[cat] if len(self.new[ledger_key(a)]) < C.REUSE),
                None,
            )
        if m:
            self.new[ledger_key(m)][M.digest(story)] = time.time()
        return m


def timestamp(snap):
    d = snap.to_dict()
    value = d.get("datetime") or d.get("date")
    if isinstance(value, datetime):
        return value.timestamp()
    try:
        return parsedate_to_datetime(value).timestamp()
    except (ValueError, TypeError, AttributeError):
        return 0


def active(db, name):
    return list(
        db.collection(name).where(filter=FieldFilter("is_active", "==", True)).stream()
    )


def run(db, apply=False, path=None):
    if not os.getenv("PEXELS_API_KEY"):
        raise ValueError("PEXELS_API_KEY required")
    if apply and not path:
        raise ValueError("--backup PATH required")
    usage = db.collection("_media_usage")
    pool = Pool({s.id for s in usage.select([]).stream()})
    counts = Counter()
    changes = []
    for snap in sorted(active(db, "science_facts"), key=lambda s: s.id, reverse=True):
        row = snap.to_dict()
        changed = False
        for card in row["facts"]:
            if card.get("image", {}).get("source") != "generated":
                continue
            cat = card.get("subject", "science")
            m = pool.choose(cat, card["id"])
            if not m:
                counts["fallback_" + cat] += 1
                continue
            card["image"] = {**card["image"], **m}
            counts["story_photos"] += 1
            changed = True
        if changed:
            for ring in row.get("subjects", []):
                first = next(
                    (c for c in row["facts"] if c.get("subject") == ring["name"]), None
                )
                if first:
                    ring.update(cover_url=first["image"]["url"], cover_color=None)
            changes.append(
                (snap, {k: row[k] for k in ("facts", "subjects") if k in row})
            )
    for snap in sorted(active(db, "current_affairs"), key=timestamp, reverse=True):
        row = snap.to_dict()
        if row.get("image", {}).get("source") != "generated":
            continue
        cat = E.score(
            row["title"] + " " + row.get("brief", ""), row.get("category", "")
        )[1]
        m = pool.choose(cat, snap.id)
        if not m:
            counts["fallback_" + cat] += 1
            continue
        changes.append((snap, M.legacy(m)))
        counts["article_photos"] += 1
    print(
        "APPLY" if apply else "DRY RUN",
        dict(counts),
        "unique photos",
        len(pool.new),
        "max uses",
        max(map(len, pool.new.values()), default=0),
        flush=True,
    )
    if not apply:
        return
    S.backup(path, [s for s, _ in changes])
    # Create-only reservations prevent concurrent jobs claiming a third use.
    entries = list(pool.new.items())
    for start in range(0, len(entries), 200):
        batch = db.batch()
        for k, uses in entries[start : start + 200]:
            if len(uses) > C.REUSE:
                raise ValueError("asset limit")
            batch.create(usage.document(k), uses)
        batch.commit()
    for start in range(0, len(changes), 30):
        batch = db.batch()
        for snap, fields in changes[start : start + 30]:
            batch.update(
                snap.reference,
                fields,
                option=db.write_option(last_update_time=snap.update_time),
            )
        batch.commit()
    feed.refresh(db, [snap.id for snap, _ in changes])
    print("Updated documents", len(changes))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    p.add_argument("--backup")
    a = p.parse_args()
    run(S.database(), a.apply, a.backup)
