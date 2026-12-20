"""Reader-facing study quality. Source material stays in memory."""

import re
from math import ceil
from rapidfuzz.distance import Levenshtein
from . import editor as E, config as C, precision as L

PRIORITY = frozenset(
    C.setting(
        "priority_sources",
        [
            "The Hindu",
            "Indian Express",
            "Business Standard",
            "Economic Times",
            "NASA",
            "Science Daily",
            "BBC World",
            "Al Jazeera",
            "NDTV",
            "Times of India",
        ],
    )
)
MIN_PRIMARY_WORDS = ceil(C.MIN_BODY_WORDS / 0.8)
FACT_FIELDS = frozenset({"key_facts"})
META = re.compile(
    r"(?i)^(?:here (?:is|are)(?: the| your| an?)? )?(?:revised |updated |corrected )?(?:why it matters|what happened|background|exam (?:focus|relevance)|summary|brief|fact ?\d?|paragraph ?\d?|headline|title|answer|question)\s*[:：–-]\s*"
)
JUNK = re.compile(
    r"(?i)\b(?:unknown|placeholder|TBD|lorem ipsum|not provided)\b|\*\*|#{2}|\[\[|\]\]|[\"“”‘]|(?<!\w)'|\.\.\.|…"
)


BOILERPLATE = re.compile(
    r"\b(?:(?:readers?|investors?|traders?) must|it highlights the|aspirants should remember)\b",
    re.I,
)
BOUNDARY = re.compile(r"(?<!\b[A-Z]\.)(?<!\bRs\.)(?<!\bDr\.)(?<=[.!?।])\s+")


def clean_fields(obj):
    if isinstance(obj, list):
        return [clean_fields(v) for v in obj]
    if isinstance(obj, dict):
        return {k: clean_fields(v) for k, v in obj.items()}
    if not isinstance(obj, str):
        return obj
    value = re.sub(r"^\s*(?:#{1,6}|[-•*])\s+", "", obj.strip())
    value = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", value)
    value = META.sub("", value).strip()
    # Never import publisher qualifications or reading-time chrome as study facts.
    value = re.sub(r"(?i)^(?:the )?\d+\s+min(?:ute)?s?\s+read\b[:\s-]*", "", value)
    value = " ".join(
        s
        for s in BOUNDARY.split(value)
        if not re.search(
            r"(?i)\b(?:disclaimer|important note:|SEBI[- ]registered research analyst|views and recommendations|Economic Times Digital)\b|(?:Companies Act.{0,80}Section 77|Section 77.{0,80}Companies Act)",
            s,
        )
    )
    if not BOILERPLATE.search(value):
        return value
    # Revalidate the remaining prose, including length and required details.
    return " ".join(
        s for s in BOUNDARY.split(value) if not BOILERPLATE.search(s)
    ).strip()


def offending(text):
    for pattern in (C.WALL, C.JUNK, C.FILLER, JUNK):
        match = pattern.search(text)
        if match:
            token = match.group()
            return (
                "[url or markup]"
                if "<" in token or "http" in token
                else " ".join(token.split())[:48]
            )
    return ""


def can_use_primary(row, words):
    return (
        row.get("_full_report") is True
        and row["source"] in PRIORITY
        and words >= MIN_PRIMARY_WORDS
    )


def overlap(en, guard, locked):
    """Score eight-word windows across the edition. Never dilute copied sentences."""
    protected = set(locked) | set(L.values(guard.material))
    forms = sorted((s for s in protected if s), key=len, reverse=True)
    mask = (
        re.compile(
            r"(?<!\w)(?:" + "|".join(re.escape(s) for s in forms) + r")(?!\w)", re.I
        )
        if forms
        else None
    )

    def tokens(text):
        return E.norm(mask.sub(" ", text) if mask else text).split()

    passages = [s for s in guard.material.splitlines() if s.strip()]
    windows = {g for text in passages for g in E.runs(tokens(text), 8)}
    sentences = [tuple(tokens(" ".join(s))) for s in guard.sentences]
    total = 0
    hits = {}
    sizes = {}
    hard = {}
    for key, value in en.items():
        fact = key in FACT_FIELDS
        for text in E.strings(value):
            sentences_in = E.sentences(text)
            # Evidence bullets restate attributed names, dates and figures, so
            # their wording naturally tracks the source. They stay bound by the
            # exact-copy and quotation guards but not by the shared-run ratio.
            if not fact:
                grams = list(E.runs(tokens(text), 8))
                total += len(grams)
                sizes[key] = sizes.get(key, 0) + len(grams)
                count = sum(gram in windows for gram in grams)
                if count:
                    hits[key] = hits.get(key, 0) + count
            for sentence in sentences_in:
                original = tuple(word.casefold() for word in sentence)
                words = tuple(tokens(" ".join(sentence)))
                if original in guard.sentences:
                    hard[key] = "copied sentence"
                    break
                if not fact and len(words) >= 8 and any(
                    abs(len(target) - len(words)) <= 2
                    and Levenshtein.distance(target, words, score_cutoff=2) <= 2
                    for target in sentences
                    if len(target) >= 8
                ):
                    hard[key] = "near-verbatim sentence"
                    break
            norm = " " + E.norm(text) + " "
            if any(
                " " + quote + " " in norm and len(tokens(quote)) >= 5
                for quote in guard.quotes
            ):
                hard[key] = "direct quotation"
    ratio = sum(hits.values()) / max(1, total)
    if ratio > C.OVERLAP:
        # Name only the fields that themselves exceed their limit, so one field
        # with a single shared phrase is not sent back for a rewrite.
        for key, count in hits.items():
            limit = C.CONTENT_OVERLAP if key == "content" else C.OVERLAP
            if count / max(1, sizes[key]) > limit:
                hard[key] = "excessive matching prose"
    return hard, ratio


def warnings(en, ratio):
    notes = []
    if not 40 <= len(en["brief"].split()) <= 50:
        notes.append("brief_length")
    if ratio:
        notes.append("source_overlap")
    return notes
