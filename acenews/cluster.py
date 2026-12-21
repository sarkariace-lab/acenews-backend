"""Group stories about the same event from different outlets before any model call.

The queue is already ranked, so the first story of a cluster is written and the
others become corroborating reports: research prefers them as the dated second
source, and the published article lists them under also_reported_by.
"""

import re

from rapidfuzz.fuzz import token_set_ratio

from . import config as C, editor as E
from .research import keywords

SIMILARITY = C.setting("cluster_similarity", 72)
MAX_SIBLINGS = 3
_ENTITY = re.compile(r"\b(?:[A-Z][\w'’-]+|[A-Z]{2,}|\d[\d,.]*)\b")
_STOP = {"The", "A", "An", "In", "On", "At", "For", "Of", "To", "And", "As", "After"}


def _signature(row):
    title = row["title"]
    entities = {m.casefold() for m in _ENTITY.findall(title) if m not in _STOP}
    return E.norm(title), set(keywords(title, [])), entities


def same_event(a, b):
    """Two headlines describe one event when wording, topic words and named
    entities agree. Same-outlet pairs are follow-ups, not corroboration."""
    if a["row"]["source"] == b["row"]["source"]:
        return False
    norm_a, keys_a, ents_a = a["sig"]
    norm_b, keys_b, ents_b = b["sig"]
    shared_keys = keys_a & keys_b
    shared_ents = ents_a & ents_b
    if len(shared_keys) < 2 or not shared_ents:
        return False
    return token_set_ratio(norm_a, norm_b) >= SIMILARITY or (
        len(shared_ents) >= 2 and len(shared_keys) >= 3
    )


def cluster(rows):
    """Return (primaries, merged). Each primary carries _cluster: sibling rows."""
    groups = []
    for row in rows:
        item = dict(row=row, sig=_signature(row), siblings=[])
        home = next((g for g in groups if same_event(g, item)), None)
        if home and len(home["siblings"]) < MAX_SIBLINGS and all(
            s["source"] != row["source"] for s in home["siblings"]
        ):
            home["siblings"].append(row)
        else:
            groups.append(item)
    primaries, merged = [], []
    for g in groups:
        row = g["row"]
        if g["siblings"]:
            # _siblings (full rows) let a thin primary fall back to a fuller
            # report of the same event; _cluster is the public citation list.
            row = dict(row, _cluster=[_ref(s) for s in g["siblings"]], _siblings=list(g["siblings"]))
            merged.extend(g["siblings"])
        primaries.append(row)
    return primaries, merged


def _ref(row):
    return dict(
        label=row["source"],
        url=row["link"],
        date=row.get("date", ""),
    )
