"""Offline editorial cleanup. Never fabricate evidence, titles or a passed source check."""

from collections import Counter
import argparse, re
from google.cloud.firestore_v1.base_query import FieldFilter
from acenews import config as C, editor as E, feed, storage as S
import education as edu

VERSION = 1


def bilingual_layout(row):
    en = edu.english(row)
    hi = (
        (row.get("localizations") or {}).get("hi")
        if row.get("translation_status") == "ready"
        else None
    )
    old = {"en": en}
    if hi:
        edu.validate_translation(en, hi)
        old["hi"] = hi
    result = {
        lang: {**edu.english({}), "title": d["title"], "brief": d["brief"]}
        for lang, d in old.items()
    }
    seen = {lang: [d["brief"]] for lang, d in old.items()}
    body = {lang: [] for lang in old}

    def consider(k, idx=None):
        vals = {lang: (d[k] if idx is None else d[k][idx]) for lang, d in old.items()}
        if not all(
            v.strip() and E.safe(v) and not E.repeats(v, seen[lang])
            for lang, v in vals.items()
        ):
            return
        if re.search(
            r"\b(?:aspirants?|remember the|prelims|exam preparation|students should note)\b",
            vals["en"],
            re.I,
        ):
            return
        if len(E.words(vals["en"])) < 5:
            return
        for lang, v in vals.items():
            seen[lang].append(v)
            if k in ("background", "why_it_matters") or not body[lang]:
                body[lang].append(v)
            elif k == "key_facts":
                if len(result[lang][k]) < 3:
                    result[lang][k].append(v)
            else:
                result[lang][k] = v

    # The article view already renders the brief. The expanded view appends the body
    # below the structured fields. Assign every retained point to exactly one slot.
    for k in ("background", "why_it_matters", "what_happened"):
        consider(k)
    for i in range(len(en["key_facts"])):
        consider("key_facts", i)
    for lang, values in result.items():
        values["content"] = "\n\n".join(body[lang])
    if "hi" in result:
        edu.validate_translation(result["en"], result["hi"])
    return result


def plan(row):
    if (
        not row.get("is_active")
        or row.get("quality_report")
        or row.get("section_cleanup_version") == VERSION
    ):
        return {}
    if row.get("content") != edu.compose_localized_content(edu.english(row)):
        return {}
    evidence = " ".join(
        E.strings([row.get(k) for k in ("title", "brief", "background", "key_facts")])
    )
    score, _ = E.score(evidence, row.get("category", ""))
    eligible = score >= C.HERO
    try:
        languages = bilingual_layout(row)
    except (TypeError, KeyError, ValueError, AttributeError):
        return dict(
            is_active=False,
            status="held",
            publish_state="held",
            legacy_hold=True,
            quality_report=dict(
                passed=False,
                reasons=["legacy_language_mismatch"],
                checks={"legacy_language_mismatch": False},
            ),
        )
    en = languages["en"]
    # Keep these legacy records distinguishable from source-verified generation.
    a = {
        **en,
        "localizations": languages,
        "exam_relevance_score": score,
        "exam_relevant": score >= C.EXAM,
        "hero_eligible": eligible,
        "section_cleanup_version": VERSION,
        "quick_revision": [],
        "key_takeaway": None,
        "reading_time_minutes": max(1, (len(en["content"].split()) + 199) // 200),
    }
    if (
        not eligible
        or not en["content"]
        or not E.safe(en["title"])
        or not E.safe(en["brief"])
    ):
        reason = (
            "legacy_hero_ineligible" if not eligible else "legacy_quote_or_thin_body"
        )
        a.update(
            is_active=False,
            status="held",
            publish_state="held",
            legacy_hold=True,
            quality_report=dict(passed=False, reasons=[reason], checks={reason: False}),
        )
    if "hi" in languages:
        a["translation_content_hash"] = edu.digest({**row, **a})
    a.update(
        quiz=None,
        has_quiz=False,
        quiz_question_count=0,
        quiz_status=None,
        quiz_content_hash=None,
    )
    return a


def keep_quiz(row, changes, questions):
    if changes.get("is_active") is False or not changes.get("exam_relevant"):
        return False
    try:
        if not row.get("quiz_content_hash") or any(
            q.get("content_hash") != row["quiz_content_hash"] for q in questions
        ):
            return False
        edu.validate_quiz(questions, edu.grounding(changes))
        if not all(E.safe(v) for v in E.strings(questions)):
            return False
    except (ValueError, TypeError, KeyError, AttributeError):
        return False
    changes.update(
        quiz=questions,
        has_quiz=True,
        quiz_status="ready",
        quiz_question_count=5,
        quiz_content_hash=row["quiz_content_hash"],
    )
    return True


def run(db, apply=False, path=None):
    counts = Counter()
    pending = []

    def flush():
        if apply and pending:
            S.backup(path, [s for s, _ in pending])
            batch = db.batch()
            for snap, changes in pending:
                batch.update(
                    snap.reference,
                    changes,
                    option=db.write_option(last_update_time=snap.update_time),
                )
                if changes.get("status") == "held":
                    batch.set(
                        db.collection("rejections").document(),
                        dict(
                            article_id=snap.id,
                            reasons=changes["quality_report"]["reasons"],
                            at=S.firestore.SERVER_TIMESTAMP,
                        ),
                    )
            batch.commit()
            counts["updated"] += len(pending)
        pending.clear()

    col = db.collection("current_affairs").where(
        filter=FieldFilter("is_active", "==", True)
    )
    for snap in S.pages(col):
        row = snap.to_dict()
        changes = plan(row)
        if not changes:
            counts["unchanged"] += 1
            continue
        counts["exam_advice_omitted"] += bool(row.get("exam_relevance"))
        counts["repeated_lede"] += E.repeats(
            row.get("what_happened", ""), [row["brief"]]
        )
        if changes.get("status") == "held":
            counts[changes["quality_report"]["reasons"][0]] += 1
        else:
            counts["remaining_" + row["category"]] += 1
            if row.get("quiz_status") == "ready":
                qs = [
                    s.to_dict()
                    for s in snap.reference.collection("mcqs").limit(6).stream()
                ]
                counts[
                    "quiz_revalidated"
                    if keep_quiz(row, changes, qs)
                    else "stale_quiz_hidden"
                ] += 1
        pending.append((snap, changes))
        if len(pending) >= 30:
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
        p.error("supply --backup PATH")
    run(S.database(), a.apply, a.backup)
