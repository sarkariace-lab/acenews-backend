"""Fill a missing quiz without replacing text, visibility, images or reader data."""

import os
import time
from datetime import datetime, timezone
from firebase_admin import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
import education as edu
from . import budget, editor, feed, quality, storage, study
from .precision import verify_question


def ready_update(article, questions):
    digest = edu.digest(article)
    quiz = edu.validate_quiz(questions, edu.grounding(article))
    for q in quiz:
        verify_question(q, article)
        edu.require(
            all(editor.safe(t) and not quality.offending(t) for t in editor.strings(q)),
            "unsafe_quiz_text",
        )
    report = article["quality_report"]
    update = dict(
        quiz=[
            dict(
                q,
                content_hash=digest,
                schema_version=edu.VERSION,
                question_id=f"q{i:02}",
            )
            for i, q in enumerate(quiz, 1)
        ],
        has_quiz=True,
        quiz_status="ready",
        quiz_content_hash=digest,
        quiz_error=None,
        quiz_question_count=len(quiz),
        quiz_schema_version=edu.VERSION,
        quiz_generation_version=edu.VERSION,
        quiz_updated_at=datetime.now(timezone.utc),
        quality_report=dict(
            report, checks=dict(report["checks"], quiz=True, quiz_pending=False)
        ),
    )
    study.validate_edition([dict(article, **update, _quality_pass=True)])
    return update


def write_quiz(tx, db, snap, update):
    ref = snap.reference
    current = ref.get(transaction=tx)
    doc = current.to_dict() or {}
    if (
        current.update_time != snap.update_time
        or not doc.get("is_active")
        or doc.get("quiz_status") != "pending"
        or edu.digest(doc) != update["quiz_content_hash"]
    ):
        return False
    keys = {
        key
        for s in doc["evidence_sources"]
        for key in storage.keys(s["url"], s["label"])
    }
    if any(
        db.collection("_blocks").document(key).get(transaction=tx).exists
        for key in sorted(keys)
    ):
        return False
    for q in update["quiz"]:
        tx.set(ref.collection("mcqs").document(q["question_id"]), q)
    tx.update(ref, update)
    return True


def backfill(db, gen, limit=10):
    if os.getenv("ACENEWS_PUBLISH") != "1":
        return 0
    done = []
    query = db.collection("current_affairs").where(
        filter=FieldFilter("quiz_status", "==", "pending")
    )
    for snap in list(query.limit(limit).stream()):
        if gen.remaining < 2 or gen.deadline - time.monotonic() < 15:
            break
        doc = snap.to_dict()
        if (
            not doc.get("is_active")
            or doc.get("content_version") != study.VERSION
            or doc.get("status") != "published"
        ):
            continue
        try:
            with budget.article(gen.deadline):
                study.validate_edition([dict(doc, _quality_pass=True)])
                questions = gen.quiz(doc)
                if not questions:
                    continue
                update = ready_update(doc, questions)
                if firestore.transactional(write_quiz)(
                    db.transaction(), db, snap, update
                ):
                    done.append(snap.id)
        except (edu.Unavailable, ValueError, KeyError, TypeError) as exc:
            print("QUIZ BACKFILL deferred", snap.id, type(exc).__name__)
    print("QUIZ BACKFILL ready", len(done))
    if done:
        feed.follow(db, done)
    return len(done)


if __name__ == "__main__":
    from current_affairs import GEMINI_API_KEY, request_gemini_with_fallback
    from .acebrain import AceBrain

    if not GEMINI_API_KEY or os.getenv("ACENEWS_PUBLISH") != "1":
        raise SystemExit(
            "Quiz backfill requires explicit publish mode and reviewer configuration."
        )
    backfill(
        storage.database(),
        AceBrain(request_gemini_with_fallback),
        int(os.getenv("ACENEWS_MAX_ARTICLES", "1")),
    )
