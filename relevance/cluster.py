"""Group rows into questions and repeats. Every exam/year/shift a question appeared in is kept."""

import hashlib

from .loader import norm, paper_slot, year_int


def slot_clashes(rows):
    """Groups of different question_ids that name the same paper and question number.

    Either one question saved under two id spellings (counted twice) or a wrong
    question number. Both need a fix in the data, so they are reported, not merged."""
    slots = {}
    for r in rows:
        slot = paper_slot(r["question_id"])
        if slot:
            slots.setdefault(slot, set()).add(r["question_id"])
    return sorted(sorted(ids) for ids in slots.values() if len(ids) > 1)


def cluster_key(r):
    """Same question even if options are shuffled between shifts."""
    opts = sorted(norm(r[f"option_{x}_en"]) for x in "abcd")
    return hashlib.sha1((norm(r["question_en"]) + "||" + "|".join(opts)).encode()).hexdigest()


def build_clusters(rows):
    """Two passes. Returns (clusters, conflicts); conflicts are lists of question_ids.

    1. Same question_id = one question, even when it is tagged under several
       subjects with small wording changes. Different answer letters = conflict.
    2. Different question_ids with the same text + options = a repeat across
       shifts, years or exams. Different answer text = conflict."""
    by_id, conflicts = {}, []
    for r in rows:
        by_id.setdefault(r["question_id"], []).append(r)
    questions = []
    for qid, members in by_id.items():
        if len({m["answer_letter"] for m in members}) > 1:
            conflicts.append([qid])
            continue
        # A copy marked PYQ wins, so its exam occurrence is never lost.
        pool = [m for m in members if m["is_pyq"]] or members
        rep = max(pool, key=lambda m: (len(m.get("explanation_en", "")), len(m["question_en"])))
        tags = sorted({(m["subject"], m.get("topic", ""), m.get("subtopic", "")) for m in members})
        questions.append({**rep, "tags": tags})

    groups = {}
    for q in questions:
        groups.setdefault(cluster_key(q), []).append(q)
    clusters = []
    for key, members in groups.items():
        if len({norm(m["answer_en"]) for m in members}) > 1:
            conflicts.append(sorted(m["question_id"] for m in members))
            continue
        rep = max(members, key=lambda m: (m["is_pyq"], bool(m.get("explanation_en")),
                                          year_int(m["year"]) or 0))
        occ = sorted({(m["exam_name"], m["exam_family"], m["year"], m.get("shift_label", ""),
                       m["question_id"]) for m in members if m["is_pyq"]})
        clusters.append({**rep, "cluster_id": key[:16],
                         "member_ids": sorted(m["question_id"] for m in members),
                         "tags": sorted({t for m in members for t in m["tags"]}),
                         "occurrences": [{"exam": e, "family": f, "year": y, "shift": s, "question_id": i}
                                         for e, f, y, s, i in occ],
                         "is_pyq": bool(occ)})
    return clusters, conflicts
