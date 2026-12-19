"""Compatibility wrapper for the old education-repair CLI."""

from backfill_compliance import run as reprocess
from acenews.acebrain import AceBrain


def run(db, request, enabled, limit=5, after="", apply=False):
    return reprocess(
        db,
        AceBrain(request, enabled),
        limit,
        apply,
        after,
        "backfill-export.jsonl" if apply else None,
    )
