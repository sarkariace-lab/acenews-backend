"""Score, level and the reasons shown to the user. Practice questions never count."""

from datetime import date

from . import config as C
from .loader import year_int


def recency(year, today=None):
    today = today or date.today()
    y = year_int(year)
    if y is None:
        return 0.5
    age = today.year - y
    return 1.0 if age <= 3 else 0.7 if age <= 7 else 0.4


def score(matches, category, topic_pyq_10y=0, today=None):
    """matches: verified clusters with 'type' set by guard(). Returns (total, level).

    High needs total >= 60 AND at least one direct PYQ match, so category and
    topic points alone can never reach High."""
    ev = 0.0
    for m in matches:
        if not m["is_pyq"] or m["type"] not in ("direct", "related"):
            continue
        weight = 1.0 if m["type"] == "direct" else 0.35
        rec = max((recency(o["year"], today) for o in m["occurrences"]), default=0.5)
        repeat = min(1.5, 1 + 0.25 * (len(m["occurrences"]) - 1))
        ev += weight * rec * repeat
    evidence = min(C.EVIDENCE_MAX, ev * C.EVIDENCE_SCALE)
    heat = min(C.HEAT_MAX, topic_pyq_10y * C.HEAT_PER_PYQ)
    total = round(min(100, evidence + heat + C.TYPE_POINTS.get(category, 5)))
    has_direct = any(m["is_pyq"] and m["type"] == "direct" for m in matches)
    level = ("High" if total >= C.HIGH_MIN and has_direct else
             "Medium" if total >= C.MEDIUM_MIN else "Low")
    return total, level


def reasons(matches, category, topic=None):
    """Short lines for the UI, e.g. ['2 direct PYQ matches', 'Topic: ..., 9 PYQ (10 yrs)', 'Category: ...'].

    topic: {'topic': name, 'pyq_10y': count} or None."""
    out = []
    for kind in ("direct", "related"):
        n = sum(1 for m in matches if m["is_pyq"] and m["type"] == kind)
        if n:
            out.append(f"{n} {kind} PYQ match" + ("es" if n > 1 else ""))
    if topic and topic.get("pyq_10y"):
        out.append(f"Topic: {topic['topic']}, {topic['pyq_10y']} PYQ (10 yrs)")
    out.append("Category: " + C.CATEGORY_LABELS.get(category, "Other"))
    return out
