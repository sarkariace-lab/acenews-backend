"""Firestore operations. All source evidence is kept outside client-readable records."""

import json, os, time
from datetime import datetime
from pathlib import Path
from firebase_admin import firestore, credentials, initialize_app, get_app
from google.api_core.exceptions import ResourceExhausted
from . import media as M, photos
from .fetch import canonical


def database():
    try:
        get_app()
    except ValueError:
        raw = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON")
        initialize_app(
            credentials.Certificate(
                json.loads(raw)
                if raw
                else os.getenv(
                    "GOOGLE_APPLICATION_CREDENTIALS", "firebase-service-account.json"
                )
            )
        )
    db = firestore.client()
    if db.project != os.getenv("ACENEWS_PROJECT", "acenews-a8c01"):
        raise ValueError("unexpected_project")
    return db


def encode(value):
    if isinstance(value, datetime):
        return {
            "timestamp": (
                value.rfc3339() if hasattr(value, "rfc3339") else value.isoformat()
            )
        }
    raise TypeError("Unsupported export value")


def backup(path, snaps):
    """Export complete documents before each mutation. Never download media."""
    file = Path(path)
    if file.is_symlink():
        raise ValueError("unsafe backup path")
    with os.fdopen(
        os.open(file, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600),
        "a",
    ) as out:
        os.fchmod(out.fileno(), 0o600)
        for snap in snaps:
            if snap.exists:
                out.write(
                    json.dumps(
                        dict(
                            path=snap.reference.path,
                            version=snap.update_time,
                            data=snap.to_dict(),
                        ),
                        default=encode,
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        out.flush()
        os.fsync(out.fileno())


def pages(col, size=100):
    q = col.order_by("__name__").limit(size)
    while True:
        batch = list(q.stream())
        if not batch:
            return
        yield from batch
        if len(batch) < size:
            return
        q = col.order_by("__name__").start_after(batch[-1]).limit(size)


def source_group(source):
    name = " ".join(source.casefold().split())
    for group in ("the hindu", "indian express", "sciencedaily", "google news"):
        if name == group or name.startswith(group + " "):
            return group.replace("sciencedaily", "science daily")
    return name


def keys(url, source):
    return (
        "url-"
        + M.digest(
            canonical(url).split("?")[0].rstrip("/").replace("http://", "https://", 1)
        ),
        "source-" + M.digest(source_group(source)),
    )


def quota_read(read):
    """Retry only idempotent reads. Never treat quota exhaustion as an empty result."""
    for delay in (15, 60, None):
        try:
            return read()
        except ResourceExhausted:
            if delay is None:
                raise
            print("Firestore quota limited, pausing for", delay, "seconds")
            time.sleep(delay)


def blocklist(db):
    return quota_read(
        lambda: {s.id for s in db.collection("_blocks").select([]).stream()}
    )


def blocked(blocks, url, source):
    return bool(set(keys(url, source)) & blocks)


def reserve(db, tx, m, story):
    """Gives a photo to one story for good. False when another story has it (photos.py)."""
    if not photos.is_photo(m):
        return True
    ledger = db.collection(photos.LEDGER)
    key, mine = photos.key_of(m), M.digest(story)
    ref, index = ledger.document(key), ledger.document(photos.INDEX)
    owner = (ref.get(transaction=tx).to_dict() or {}).get("story")
    keys = photos.text((index.get(transaction=tx).to_dict() or {}).get("keys"))
    known = photos.holds(keys, key)
    # Without an owner, the photo is from the time before this record, and some story has it.
    if owner != mine and (owner or known):
        return False
    tx.set(ref, {"story": mine, "at": time.time()})
    if not known:
        tx.set(index, {"keys": keys + key[: photos.SHORT]})
    return True


def save(db, uid, data, private, version=None, questions=()):
    """Commit visibility, replacement questions, rejection and private facts together."""
    ref = db.collection("current_affairs").document(uid)
    src = db.collection("_article_sources").document(uid)
    blocks = set(keys(private["link"], private["source"]))
    if data.get("status") == "published" and data.get("content_version", "").startswith(
        "acebrain"
    ):
        from .study import VERSION, validate_saved

        if data.get("content_version") != VERSION or not validate_saved(data):
            raise ValueError("incomplete_study_edition")
        from .quality import MIN_PRIMARY_WORDS

        if (
            private.get("primary_words", 0) < MIN_PRIMARY_WORDS
            or len(data["content"].split()) > private["primary_words"] * 0.75
        ):
            raise ValueError("thin_source")
        if (
            data.get("source_mode") == "single_source"
            and private.get("full_report") is not True
        ):
            raise ValueError("single_source_requires_full_report")
        retrieved = {
            item["url"] for item in private.get("research", []) if item.get("sha256")
        }
        if (
            data["link"] != private["link"]
            or data["source"] != private["source"]
            or any(
                item["url"] not in retrieved for item in data["evidence_sources"][1:]
            )
        ):
            raise ValueError("unretrieved_source")
        for source in data["evidence_sources"]:
            blocks.update(keys(source["url"], source["label"]))

    @firestore.transactional
    def write(tx):
        if ref.get(transaction=tx).update_time != version:
            raise RuntimeError("stale_write")
        if any(
            db.collection("_blocks").document(k).get(transaction=tx).exists
            for k in sorted(blocks)
        ):
            raise RuntimeError("blocked")
        item = dict(data, updated_at=firestore.SERVER_TIMESTAMP)
        if item.get("status") == "published":
            if not item.get("quality_report", {}).get("passed") or not M.valid(
                item.get("image")
            ):
                raise ValueError("gate_required")
            # Another run was faster. repair_images.py finds a new photo after the edition.
            if not reserve(db, tx, item["image"], uid):
                item.update(M.legacy(M.generated(item["topic"], uid)))
        else:
            tx.set(
                db.collection("rejections").document(),
                dict(
                    article_id=uid,
                    reasons=item["quality_report"]["reasons"],
                    at=firestore.SERVER_TIMESTAMP,
                ),
            )
        new = {q["question_id"]: q for q in item.get("quiz") or []}
        for old in questions:
            if old.id not in new:
                tx.delete(old.reference)
        for qid, q in new.items():
            tx.set(ref.collection("mcqs").document(qid), q)
        if item.get("status") == "published" and item.get(
            "content_version", ""
        ).startswith("acebrain"):
            tx.delete(db.collection("_pending_review").document(uid))
        tx.set(src, private)
        tx.set(ref, item)

    write(db.transaction())


def existing_articles(db, ids):
    """Check exact IDs in this feed, including older or held records."""
    from google.cloud.firestore_v1.base_query import FieldFilter

    col = db.collection("current_affairs")
    refs = [col.document(uid) for uid in dict.fromkeys(ids)]
    found = set()
    for i in range(0, len(refs), 30):
        group = FieldFilter("__name__", "in", refs[i : i + 30])
        query = col.where(filter=group).select([])
        found.update(quota_read(lambda: {doc.id for doc in query.stream()}))
    return found


def prior_articles(db):
    """Bound fuzzy matching to recent publications. Exact IDs are checked separately."""
    latest = (
        db.collection("current_affairs")
        .order_by("updated_at", direction=firestore.Query.DESCENDING)
        .limit(200)
        .select(["status"])
    )
    sources = db.collection("_article_sources")
    refs = [
        sources.document(doc.id)
        for doc in quota_read(lambda: list(latest.stream()))
        if doc.to_dict().get("status") == "published"
    ]
    if not refs:
        return {}
    return {
        doc.id: (d["title"], d["facts"])
        for doc in quota_read(
            lambda: list(db.get_all(refs, field_paths=["title", "facts"]))
        )
        if (d := doc.to_dict() or {}).get("title") and d.get("facts")
    }


def add_block(db, url, source, reason):
    k = keys(url or "https://unused.invalid", source or "")[0 if url else 1]
    data = {"reason": reason, "at": firestore.SERVER_TIMESTAMP}
    batch = db.batch()
    batch.set(db.collection("_blocks").document(k), data)
    batch.set(db.collection("_takedowns").document(), {**data, "key": k})
    batch.commit()
    return k


def save_pending(db, uid, row, pending):
    """Keep near misses out of the public feed. A later successful write clears the draft."""
    if os.getenv("ACENEWS_PUBLISH") != "1":
        return False
    target = db.collection("_pending_review").document(uid)
    ref = db.collection("current_affairs").document(uid)

    @firestore.transactional
    def write(tx):
        if ref.get(transaction=tx).exists:
            return False
        for key in sorted(
            {key for s in pending["sources"] for key in keys(s["url"], s["label"])}
        ):
            if db.collection("_blocks").document(key).get(transaction=tx).exists:
                return False
        tx.set(
            target,
            dict(
                article_id=uid,
                status="pending_review",
                is_active=False,
                source=row["source"],
                link=row["link"],
                source_title=row["title"],
                issues=pending["issues"],
                draft=pending["draft"],
                sources=pending["sources"],
                source_sha256=pending.get("source_sha256"),
                source_plan=pending.get("source_plan"),
                quiz_reason=pending.get("quiz_reason"),
                updated_at=firestore.SERVER_TIMESTAMP,
            ),
        )
        return True

    return write(db.transaction())
