"""Correct published articles. Each file in config/corrections names the articles and gives
the exact old and new wording, so a correction can be read, reviewed and undone. The result
passes the checks of a new article before it is written. No model is asked."""

import argparse
import io
import json
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from firebase_admin import firestore

import education as edu
from . import editor, feed, mcq, quality, recent, storage, study
from .precision import verify_question

FOLDER = Path(__file__).parent / "config" / "corrections"
# Every field with the text of an article or a copy of it.
COPIES = (*edu.TEXT_FIELDS, *edu.LIST_FIELDS, "story_title", "quick_revision", "localizations", "static_gk")


def load(folder=FOLDER):
    changes = {}
    for path in sorted(Path(folder).glob("*.json")):
        for uid, change in json.loads(path.read_text(encoding="utf-8")).items():
            changes.setdefault(uid, []).append(change)
    return changes


def _swap(value, old, new):
    if isinstance(value, dict):
        return {k: _swap(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [_swap(v, old, new) for v in value]
    return value.replace(old, new) if isinstance(value, str) else value


def _scopes(a, change):
    """The places each list of replacements may touch."""
    quiz = {q["question_id"]: q for q in a.get("quiz") or []}
    quoted = [(q, "source_evidence") for q in quiz.values()]
    yield [*((a, k) for k in COPIES if k in a), *quoted], change.get("text", [])
    # "Rs 440 crore" is right in the English text and wrong in the Hindi one.
    yield [(holder, "hi") for holder in (a["localizations"], a.get("static_gk")) if holder], change.get("hi", [])
    for name, fix in change.get("quiz", {}).items():
        yield [(quiz[name], "localizations"), (quiz[name], "source_evidence")], fix.get("text", [])
        yield [(quiz[name]["localizations"], "hi")], fix.get("hi", [])


def corrected(article, change):
    """The article as it should read, or None if it already does."""
    a = deepcopy(article)
    absent = []
    for places, pairs in _scopes(a, change):
        for old, new in pairs:
            words = [s for holder, key in places for s in editor.strings(holder[key])]
            if any(old in s for s in words):
                for holder, key in places:
                    holder[key] = _swap(holder[key], old, new)
            elif not any(new in s for s in words):
                absent.append(old[:80])
    edu.require(not absent, f"wording_not_found {absent}")
    for q in a.get("quiz") or []:
        fix = change.get("quiz", {}).get(q["question_id"], {})
        q["correct_option_index"] = fix.get("key", q["correct_option_index"])
    a.update(change.get("set", {}))
    if a == article:
        return None
    digest = edu.digest(a)
    a["translation_content_hash"] = digest
    if a.get("quiz"):
        a["quiz_content_hash"] = digest
        a["quiz"] = [dict(q, content_hash=digest) for q in a["quiz"]]
    check(a)
    return a


def check(article):
    # The checks may shorten quoted evidence. A correction has to be exact by itself.
    a = deepcopy(article)
    study.validate_saved(a)
    edu.require(a == article, "evidence_not_quoted_exactly")
    claims = [*editor.strings(edu.english(a)), *((a.get("static_gk") or {}).get("en") or [])]
    for q in a.get("quiz") or []:
        with redirect_stdout(io.StringIO()):  # its hints are for the writing model
            verify_question(q, a)
        count = len(edu.statement_parts(q["localizations"]["en"]["question"]))
        if count:
            truth = mcq.chosen(q["localizations"]["en"]["options"][q["correct_option_index"]], count)
            claims += mcq.true_statements(q)
            for lang in ("en", "hi"):
                said = mcq.rulings(q["localizations"][lang]["explanation"], count, lang)
                edu.require(
                    all(good == (n in truth) for n, good in said.items()),
                    f"{q['question_id']} explanation_contradicts_key",
                )
    for text in claims:
        edu.require(not recent.outdated(text), f"outdated_fact {text[:80]}")
    for text in editor.strings([a["localizations"], a.get("static_gk"), a.get("quiz")]):
        edu.require(editor.safe(text) and not quality.offending(text), f"unsafe_text {text[:80]}")


def write(tx, db, snap, changes):
    ref = snap.reference
    current = ref.get(transaction=tx)
    doc = current.to_dict() or {}
    if current.update_time != snap.update_time or not doc.get("is_active"):
        return False
    keys = {key for s in doc["evidence_sources"] for key in storage.keys(s["url"], s["label"])}
    if any(db.collection("_blocks").document(k).get(transaction=tx).exists for k in sorted(keys)):
        return False
    for q in changes.get("quiz") or []:
        tx.set(ref.collection("mcqs").document(q["question_id"]), q)
    tx.update(ref, changes)
    return True


def run(db, changes, apply=False):
    failed = 0
    for uid, items in changes.items():
        snap = db.collection("current_affairs").document(uid).get()
        doc = snap.to_dict() or {}
        if not doc.get("is_active"):
            print("CORRECTION skipped, the article is not live", uid)
            continue
        try:
            a = doc
            for change in items:
                a = corrected(a, change) or a
            fields = {k: v for k, v in a.items() if k not in doc or v != doc[k]}
            if not fields:
                print("CORRECTION already live", uid, a["title"])
                continue
            print("CORRECTION", "applies" if apply else "ready", uid, a["title"], sorted(fields))
            if not apply:
                continue
            if "quiz" in fields:
                fields["quiz_updated_at"] = datetime.now(timezone.utc)
            edu.require(firestore.transactional(write)(db.transaction(), db, snap, fields), "article_changed_meanwhile")
            saved = snap.reference.get().to_dict()
            check(saved)
            rows = {q.id: q.to_dict() for q in snap.reference.collection("mcqs").stream()}
            edu.require(rows == {q["question_id"]: q for q in saved.get("quiz") or []}, "questions_differ")
            print("CORRECTION live and checked", uid)
        except (ValueError, KeyError) as exc:
            failed += 1
            print("CORRECTION failed", uid, type(exc).__name__, exc)
    if apply:
        # Also those that a run before has corrected, in case it ended before this line.
        feed.refresh(db, changes)
    return failed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="write to the live articles")
    if run(storage.database(), load(), parser.parse_args().apply):
        raise SystemExit(1)
