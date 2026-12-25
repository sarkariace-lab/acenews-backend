"""Firestore side of the relevance job (section 10). The news publisher is never touched:

  _relevance_state/{id}  private job state: status done|pending|error, attempts, content_hash,
                         index_version, prompt_version
  exam_analysis/{id}     premium: score, level, reasons, terms, matches with question text
  concepts/{slug}        premium: every PYQ that names a term, upserted for terms the job touches
  current_affairs/{id}   free teaser only: relevance_level, pyq_count (update, never set)
  feed/{bundle}          the same teaser in the bundles that the app reads (acenews/feed.py)

An article is analysed again when its text changes (translation_content_hash) or, within
REANALYSE_DAYS, when the index changes. Three failed attempts mark it error until its text
changes. Everything for one article is written in one transaction, and only if the article
still has the text that was analysed.
"""

import re
import time
from datetime import datetime, timedelta, timezone

from . import config as C
from .loader import norm

STATE = "_relevance_state"
ANALYSIS = "exam_analysis"
CONCEPTS = "concepts"
ARTICLES = "current_affairs"
MAX_ATTEMPTS = 3
REANALYSE_DAYS = 30
CONCEPT_QUESTIONS = 30
TEASER = ("relevance_level", "pyq_count")
# What decide() looks at. An article has 30 KB, the job looks at 200 of them seven times a day, and
# Firestore's free plan has 10 GiB of downloads a month for the app and all jobs together.
DECIDE = ("is_active", "status", "published_at_millis", "translation_content_hash", *TEASER)


def slug(name):
    s = re.sub(r"[^a-z0-9]+", "-", norm(name)).strip("-")[:80]
    return s or "concept"


def question_body(c):
    """What the app shows for a question, in both languages."""
    return {
        "cluster_id": c["cluster_id"], "is_pyq": c["is_pyq"],
        "occurrences": [{k: o.get(k, "") for k in ("exam", "family", "year", "shift")}
                        for o in c["occurrences"]],
        "question_en": c.get("question_en", ""), "question_hi": c.get("question_hi", ""),
        "options_en": [c.get(f"option_{x}_en", "") for x in "abcd"],
        "options_hi": [c.get(f"option_{x}_hi", "") for x in "abcd"],
        "correct_option": c.get("answer_letter", ""),
        "explanation_en": c.get("explanation_en", ""), "explanation_hi": c.get("explanation_hi", ""),
    }


def analysis_doc(result, clusters):
    """exam_analysis/{id} from an analyse() result. clusters: {cluster_id: record}."""
    terms = [{"term_en": t["term_en"], "term_hi": t["term_hi"], "kind": t["kind"],
              "concept_id": slug(t["term_en"]), "times_asked": t["times_asked"],
              "occurrences": t["occurrences"], "cluster_ids": t["cluster_ids"]}
             for t in result["terms"]]
    matches = [{**question_body(clusters[m["cluster_id"]]), "type": m["type"],
                "evidence": m["evidence"], "term": m["term"]} for m in result["matches"]]
    heat = result.get("topic_heat")
    return {
        "score": result["score"], "level": result["level"], "reasons": result["reasons"],
        "category": result["category"],
        "topic_heat": ({k: heat[k] for k in ("subject", "topic", "pyq_10y", "years")}
                       if heat else None),
        "index_version": result["index_version"], "prompt_version": result["prompt_version"],
        "content_hash": result["content_hash"], "terms": terms, "matches": matches,
        "practice_ids": result["practice_ids"],
        "practice": [question_body(clusters[i]) for i in result["practice_ids"][:C.SHOW_PRACTICE]],
    }


def concept_doc(term, clusters):
    """concepts/{slug}: the PYQs that name this term, newest first."""
    pyq = [clusters[i] for i in term["cluster_ids"] if i in clusters and clusters[i]["is_pyq"]]
    pyq.sort(key=lambda c: -max((int(o["year"]) for o in c["occurrences"]
                                 if str(o["year"]).isdigit()), default=0))
    return {"name_en": term["term_en"], "name_hi": term["term_hi"],
            "times_asked": term["times_asked"], "occurrences": term["occurrences"],
            "cluster_ids": term["cluster_ids"],
            "questions": [question_body(c) for c in pyq[:CONCEPT_QUESTIONS]]}


def teaser(result):
    return {"relevance_level": result["level"], "pyq_count": result["pyq_count"]}


def published_at(article):
    ms = article.get("published_at_millis")
    return datetime.fromtimestamp(ms / 1000, timezone.utc) if isinstance(ms, (int, float)) else None


def decide(article, state, index_version, now=None):
    """'analyse', 'teaser' (rewrite missing teaser fields only) or None."""
    now = now or datetime.now(timezone.utc)
    if not state:
        return "analyse"
    same_text = state.get("content_hash") == (article.get("translation_content_hash") or "")
    status = state.get("status")
    if not same_text:
        return "analyse"
    if status == "pending" and state.get("attempts", 0) < MAX_ATTEMPTS:
        return "analyse"
    if status != "done":
        return None
    recent = (published_at(article) or now) >= now - timedelta(days=REANALYSE_DAYS)
    if (state.get("index_version") != index_version
            or state.get("prompt_version") != C.PROMPT_VERSION) and recent:
        return "analyse"
    if any(k not in article for k in TEASER):
        return "teaser"
    return None


def failed_state(state, content_hash, error):
    """State after a failed attempt: pending again, error after MAX_ATTEMPTS."""
    attempts = (state or {}).get("attempts", 0) if (state or {}).get("content_hash") == content_hash else 0
    attempts += 1
    return {"status": "error" if attempts >= MAX_ATTEMPTS else "pending", "attempts": attempts,
            "content_hash": content_hash, "error": error[:120]}


# ---------------------------------------------------------------- Firestore

def work(db, index_version, limit, window=200):
    """Recent active articles that need work, newest first: [(snapshot, state, action)]. Only the
    ones to analyse are complete."""
    from google.cloud.firestore_v1 import Query

    snaps = list(db.collection(ARTICLES).order_by("published_at_millis", direction=Query.DESCENDING)
                 .limit(window).select(DECIDE).stream())
    snaps = [s for s in snaps if (s.to_dict() or {}).get("is_active") is True
             and s.to_dict().get("status") == "published"]
    refs = [db.collection(STATE).document(s.id) for s in snaps]
    states = {d.id: d.to_dict() for d in db.get_all(refs) if d.exists} if refs else {}
    out = []
    for s in snaps:
        action = decide(s.to_dict(), states.get(s.id), index_version)
        if action:
            out.append((s, states.get(s.id), action))
    analyse = [w for w in out if w[2] == "analyse"][:limit]
    full = {s.id: s for s in db.get_all([w[0].reference for w in analyse]) if s.exists} if analyse else {}
    return [(full[s.id], *rest) for s, *rest in analyse if s.id in full] + [w for w in out if w[2] == "teaser"]


def save(db, article_id, content_hash, result, clusters):
    """One transaction: analysis, concepts, state and teaser, only if the article still has
    the analysed text. Returns False when it changed or went away (it will be picked up again)."""
    from firebase_admin import firestore

    ref = db.collection(ARTICLES).document(article_id)
    doc = analysis_doc(result, clusters)
    concepts = {slug(t["term_en"]): concept_doc(t, clusters) for t in result["terms"]}

    @firestore.transactional
    def write(tx):
        snap = ref.get(transaction=tx)
        data = snap.to_dict() if snap.exists else None
        if not data or data.get("is_active") is not True \
                or (data.get("translation_content_hash") or "") != content_hash:
            return False
        stamp = firestore.SERVER_TIMESTAMP
        tx.set(db.collection(ANALYSIS).document(article_id), {**doc, "generated_at": stamp})
        for cid, c in concepts.items():
            tx.set(db.collection(CONCEPTS).document(cid), {**c, "updated_at": stamp})
        tx.set(db.collection(STATE).document(article_id), {
            "status": "done", "attempts": 0, "content_hash": content_hash,
            "index_version": result["index_version"], "prompt_version": result["prompt_version"],
            "level": result["level"], "updated_at": stamp})
        tx.update(ref, teaser(result))
        return True

    return write(db.transaction())


def save_teaser(db, article_id):
    """Rewrite teaser fields from the stored analysis (the article doc was replaced)."""
    snap = db.collection(ANALYSIS).document(article_id).get()
    if not snap.exists:
        db.collection(STATE).document(article_id).delete()
        return False
    a = snap.to_dict()
    db.collection(ARTICLES).document(article_id).update(
        {"relevance_level": a["level"], "pyq_count": len(a.get("matches") or [])})
    return True


def save_failure(db, article_id, state, content_hash, error):
    from firebase_admin import firestore

    db.collection(STATE).document(article_id).set(
        {**failed_state(state, content_hash, error), "updated_at": firestore.SERVER_TIMESTAMP})


def cleanup(db, limit=300):
    """Remove premium analysis of articles that were taken down or deleted. One that is only
    hidden (acenews/hide.py) keeps its analysis, because it can come back."""
    states = list(db.collection(STATE).limit(limit).stream())
    refs = [db.collection(ARTICLES).document(s.id) for s in states]
    docs = {d.id: d.to_dict() or {} for d in db.get_all(refs, field_paths=["is_active", "hidden"]) if d.exists}
    live = {i for i, doc in docs.items() if doc.get("is_active") is True or doc.get("hidden")}
    removed = 0
    for s in states:
        if s.id not in live:
            db.collection(ANALYSIS).document(s.id).delete()
            s.reference.delete()
            removed += 1
    return removed


def run_job(db, idx, models, analyse, limit, budget_seconds, log=print):
    """Analyse pending articles until the limit or the time budget. Never raises for one article."""
    from acenews import feed

    clusters = {c["cluster_id"]: c for c in idx.clusters}
    started = time.perf_counter()
    counts = {"done": 0, "failed": 0, "changed": 0, "teaser": 0}
    streak = 0
    app = feed.Later(db)     # the teaser fields reach the app in its bundles
    todo = work(db, idx.version, limit)
    log(f"PENDING {sum(a == 'analyse' for _, _, a in todo)} | TEASER REPAIR "
        f"{sum(a == 'teaser' for _, _, a in todo)} | INDEX {idx.version}")
    for snap, state, action in todo:
        if action == "teaser":
            if save_teaser(db, snap.id):
                counts["teaser"] += 1
                app.add(snap.id)
            continue
        if time.perf_counter() - started > budget_seconds:
            log("TIME BUDGET reached")
            break
        from .run import article_text

        article = article_text({**snap.to_dict(), "id": snap.id})
        t0 = time.perf_counter()
        try:
            result = analyse(article, idx, models)
            ok = save(db, snap.id, article["content_hash"], result, clusters)
            counts["done" if ok else "changed"] += 1
            if ok:
                app.add(snap.id)
            log(f"RELEVANCE {snap.id[:12]} {result['level']} score={result['score']} "
                f"matches={result['pyq_count']} terms={len(result['terms'])} "
                f"{'saved' if ok else 'article changed, skipped'} {time.perf_counter() - t0:.0f}s")
        except Exception as e:   # one bad article must not stop the others
            reason = type(e).__name__ + (f": {e}" if type(e).__name__ == "QwenError" else "")
            save_failure(db, snap.id, state, article["content_hash"], reason)
            counts["failed"] += 1
            streak = streak + 1 if type(e).__name__ != "QwenError" else 0
            log(f"RELEVANCE {snap.id[:12]} FAILED {reason} {time.perf_counter() - t0:.0f}s")
            if streak >= 2:      # the same kind of crash twice: the runtime is broken, not the article
                app.flush()
                raise RuntimeError("relevance job stopped after repeated crashes") from e
        else:
            streak = 0
    app.flush()
    counts["removed"] = cleanup(db)
    return counts
