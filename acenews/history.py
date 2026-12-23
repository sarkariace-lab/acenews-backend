"""Private publisher health and exact URL rejection memory."""

from collections import Counter, defaultdict
import hashlib
import os

from firebase_admin import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

VERSION = os.getenv("GITHUB_SHA") or "typed-1"
# "thin_source" is not among them: a better page reader may find the story after all.
PERMANENT = {"subscription", "robots_denied"}
TRANSIENT = {
    "robots_unavailable",
    "network",
    "source_unavailable",
    "host_backoff",
    "generation_unavailable",
    "blocked",
    "restricted",
    "article_timeout",
    "article_call_limit",
    "generation_budget",
    "quiz",
    "no_second_source",
    "unrelated_context",
}


def key(row):
    return hashlib.sha256(row["link"].encode()).hexdigest()


def skip(record):
    """True for a page that is not worth another try by this version of the code. A report whose
    article failed our checks gets one more: the next edition writes it anew."""
    return record and (
        record["reason"] in PERMANENT
        or (record.get("code_version") == VERSION and record.get("tries") != 1)
    )


def refuses(stats):
    """True for an outlet whose pages practically never open to this crawler."""
    attempts = stats.get("attempts", 0)
    return attempts >= 20 and stats.get("preflight_failures", 0) >= 0.97 * attempts


class History:
    def __init__(self, db, apply):
        self.db = db
        self.apply = apply
        self.stats = {}
        self.rejected = {}
        self.delta = defaultdict(Counter)
        self.streak = Counter()
        self.deferred = Counter()

    def load(self, rows):
        if not rows:
            return
        for collection, keys, fields, target in [
            (
                "_source_stats",
                {r["source"] for r in rows} - self.stats.keys(),
                ["attempts", "passes", "preflight_failures"],
                self.stats,
            ),
            (
                "_rejected_urls",
                {key(r) for r in rows},
                ["reason", "code_version", "tries"],
                self.rejected,
            ),
        ]:
            col = self.db.collection(collection)
            refs = [col.document(k) for k in keys]
            for i in range(0, len(refs), 30):
                query = col.where(
                    filter=FieldFilter("__name__", "in", refs[i : i + 30])
                ).select(fields)
                for snap in query.stream():
                    target[snap.id] = snap.to_dict()
        for row in rows:
            row["_outlet_closed"] = refuses(self.stats.get(row["source"], {}))

    def failure(self, row, reason, preflight=False):
        name = row["source"]
        if preflight:
            self.delta[name]["preflight_failures"] += 1
            self.streak[name] = self.streak[name] + 1 if reason == "subscription" else 0
        if reason in TRANSIENT:
            return
        uid = key(row)
        record = dict(hash=uid, reason=reason, code_version=VERSION)
        if not preflight and reason != "unique":
            before = self.rejected.get(uid) or {}
            same = before.get("code_version") == VERSION
            record["tries"] = before.get("tries", 0) + 1 if same else 1
        self.rejected[uid] = record
        self.write("_rejected_urls", uid, record)

    def write(self, collection, name, data, **how):
        """Bookkeeping for later runs. It must never stop the one that is publishing."""
        if not self.apply:
            return
        try:
            self.db.collection(collection).document(name).set(data, **how)
        except Exception as exc:
            print("::warning::", collection, "not written:", type(exc).__name__)

    def flush(self):
        for source, stats in self.delta.items():
            counts = {
                k: firestore.Increment(stats[k])
                for k in ("attempts", "passes", "preflight_failures")
            }
            self.write("_source_stats", source, counts, merge=True)
        self.delta.clear()
