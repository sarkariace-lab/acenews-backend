"""Deterministic checks on terms and on the model's match verdicts."""

import re

from .loader import norm

MIN_TERM_CHARS = 3


def term_pattern(t):
    """Whole-word, case- and space-insensitive match of a term."""
    return re.compile(r"(?<!\w)" + re.escape(norm(t)) + r"(?!\w)")


def in_text(term, text):
    """True if the term appears in the text as whole words."""
    return bool(norm(term)) and bool(term_pattern(term).search(norm(text)))


def search_texts(clusters):
    """Normalised question + correct answer per cluster. Compute once per run."""
    return [norm(c["question_en"] + " " + c["answer_en"]) for c in clusters]


def pyq_hits(term, aliases, clusters, texts=None):
    """PYQ clusters whose question or correct answer names the term or an alias."""
    pats = [term_pattern(t) for t in [term, *aliases] if len(norm(t)) >= MIN_TERM_CHARS]
    if not pats:
        return []
    texts = search_texts(clusters) if texts is None else texts
    return [c for c, text in zip(clusters, texts, strict=True)
            if c["is_pyq"] and any(p.search(text) for p in pats)]


def times_asked(hits):
    """Number of exam appearances behind a term: practice never counts."""
    return sum(len(c["occurrences"]) for c in hits if c["is_pyq"])


def guard(verdict, article_en, q):
    """Check the model's claim. Returns 'direct', 'related' or 'no'.

    The evidence must be a sentence copied from the article. 'direct' also
    needs the shared term in both the article and the question; otherwise the
    match is at most 'related' (this covers background concepts)."""
    kind = verdict.get("type")
    if kind not in ("direct", "related"):
        return "no"
    term, quote, art = verdict.get("term") or "", norm(verdict.get("evidence")), norm(article_en)
    if not quote or quote not in art:
        return "no"
    qtext = " ".join([q["question_en"], q["answer_en"], q.get("explanation_en", "")])
    if kind == "direct" and not (in_text(term, art) and in_text(term, qtext)):
        return "related"
    return kind
