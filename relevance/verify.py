"""Deterministic checks on terms and on the model's match verdicts."""

import json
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


def check_match(verdict, article_en, q):
    """guard() plus one check: the shared term must be a specific name, not a bare state or
    country (that links a folk dance question to any story from the same state)."""
    kind = guard(verdict, article_en, q)
    if kind == "no" or not usable(verdict.get("term") or ""):
        return "no"
    return kind


# ---------------------------------------------------------------- Qwen steps (section 7)
# Prompts carry only article text and question text; ids are short local keys.

# Bare place names are never terms (section 7, step 1).
PLACES = {norm(p) for p in """India,Bharat,Indian,Hindustan,Delhi,New Delhi,Andhra Pradesh,
Arunachal Pradesh,Assam,Bihar,Chhattisgarh,Goa,Gujarat,Haryana,Himachal Pradesh,Jharkhand,Karnataka,
Kerala,Madhya Pradesh,Maharashtra,Manipur,Meghalaya,Mizoram,Nagaland,Odisha,Orissa,Punjab,Rajasthan,
Sikkim,Tamil Nadu,Telangana,Tripura,Uttar Pradesh,Uttarakhand,West Bengal,Andaman and Nicobar Islands,
Chandigarh,Dadra and Nagar Haveli and Daman and Diu,Jammu and Kashmir,Ladakh,Lakshadweep,Puducherry,
China,Pakistan,Nepal,Bhutan,Bangladesh,Sri Lanka,Myanmar,Maldives,Afghanistan,Iran,Iraq,Israel,
Russia,Ukraine,United States,USA,US,America,United Kingdom,UK,Britain,England,France,Germany,Japan,
Australia,Canada,Brazil,South Africa,Saudi Arabia,UAE,Qatar,Egypt,Turkey,Indonesia,Italy,Spain,
Mexico,Argentina,Singapore,Malaysia,Thailand,Vietnam,North Korea,South Korea,Taiwan,Europe,Asia,
Africa,Gaza,Palestine,Syria,Yemen""".split(",")}
SMALL_WORDS = {"of", "and", "the", "for", "in", "on", "to", "a", "an"}

TERMS_SYSTEM = """You tag news for Indian competitive exams. Return JSON only:
{{"category": "<one of: {categories}>",
 "terms":    [{{"term": "...", "aliases": ["..."]}}],
 "concepts": ["..."]}}
terms: at most {max_terms}. Each term must be copied exactly from the article.
  Choose specific names: schemes, laws, constitutional articles, sites,
  institutions, reports, indices, art forms, species, missions, awards.
  Do not give bare country or state names.
concepts: at most {max_concepts} standard textbook concepts that the article depends on
  but may not name (for a repo rate article: "Monetary Policy Committee")."""

VERIFY_SYSTEM = """For each question decide how it connects to the article.
direct  = the question tests a specific thing the article is about
related = same narrow theme, different thing
no      = anything else. When unsure, answer no.
Return JSON only, one item per question, in the given order:
[{"question_id": "...", "type": "direct|related|no",
  "term": "the shared specific term", "evidence": "one sentence copied from the article"}]"""

HINDI_SYSTEM = """For each English term, copy the exact words that name it in the Hindi text.
Copy them character for character from the Hindi text. If the Hindi text does not name it, give "".
Return JSON only: [{"term": "<English term>", "hindi": "..."}]"""


def terms_prompt(title, body, words):
    from . import config as C

    system = TERMS_SYSTEM.format(categories=", ".join(C.CATEGORIES),
                                 max_terms=C.MAX_TERMS, max_concepts=C.MAX_CONCEPTS)
    article = " ".join(body.split()[:words])
    return system, f"ARTICLE:\n{title}\n{article}"


def terms_schema():
    from . import config as C

    text = {"type": "string", "minLength": 1, "maxLength": 80}
    return {"type": "object", "required": ["category", "terms", "concepts"], "properties": {
        "category": {"enum": C.CATEGORIES},
        "terms": {"type": "array", "maxItems": C.MAX_TERMS, "items": {
            "type": "object", "required": ["term", "aliases"], "properties": {
                "term": text, "aliases": {"type": "array", "maxItems": 3, "items": text}}}},
        "concepts": {"type": "array", "maxItems": C.MAX_CONCEPTS, "items": text}}}


def check_terms(value):
    if not isinstance(value, dict) or not isinstance(value["terms"], list) \
            or not isinstance(value["concepts"], list) or not isinstance(value["category"], str):
        raise TypeError("terms shape")
    for t in value["terms"]:
        if isinstance(t, str):
            continue
        if not isinstance(t, dict) or not isinstance(t["term"], str) \
                or not all(isinstance(a, str) for a in t.get("aliases") or []):
            raise TypeError("term shape")
    if not all(isinstance(c, str) for c in value["concepts"]):
        raise TypeError("concept shape")


def is_acronym(alias, term):
    """'RBI' for 'Reserve Bank of India', 'PMAY' for 'Pradhan Mantri Awas Yojana'."""
    letters = re.sub(r"[^A-Za-z]", "", alias)
    words = re.findall(r"[A-Za-z]+", term)
    if len(letters) < 2 or letters != letters.upper() or len(words) < 2:
        return False
    full = "".join(w[0] for w in words).upper()
    short = "".join(w[0] for w in words if w.lower() not in SMALL_WORDS).upper()
    return letters in (full, short)


def usable(term):
    t = norm(term)
    return len(t) >= MIN_TERM_CHARS and t not in PLACES


# Titles and common nouns that are capitalised in headlines but name nothing specific.
GENERIC_WORDS = set("""prime minister ministers ministry ministries president presidents vice chief
government governments official officials international national border borders state states union
central federal foreign interior home affairs department country countries leader leaders
opposition party parties police army military security council the of and""".split())


def generic(term):
    """'Prime Minister', 'Ministers' or 'International Border': every word is generic."""
    return all(w in GENERIC_WORDS for w in norm(term).replace("-", " ").split())


def looks_like_name(term):
    """Article terms are names (schemes, laws, places, bodies): a capital letter or a digit.
    Plain words such as 'government' or 'relegation' are not terms."""
    return any(ch.isupper() or ch.isdigit() for ch in term)


def clean_terms(raw, article):
    """Code checks on step 1: terms must be in the article, places and repeats go,
    an alias stays only if the article uses it or it is the term's acronym."""
    from . import config as C

    category = raw["category"] if raw["category"] in C.TYPE_POINTS else "other"
    terms, seen = [], set()
    for t in raw["terms"][:C.MAX_TERMS]:
        t = {"term": t, "aliases": []} if isinstance(t, str) else t
        term = " ".join(t["term"].split())
        if not usable(term) or norm(term) in seen or not in_text(term, article) \
                or not looks_like_name(term) or generic(term):
            continue
        aliases = []
        for a in t.get("aliases") or []:
            a = " ".join(a.split())
            if usable(a) and norm(a) not in seen | {norm(term)} and norm(a) not in map(norm, aliases) \
                    and (in_text(a, article) or is_acronym(a, term)):
                aliases.append(a)
        seen.add(norm(term))
        terms.append({"term": term, "aliases": aliases})
    concepts = []
    for c in raw["concepts"][:C.MAX_CONCEPTS]:
        c = " ".join(c.split())
        # A lone plain word ('singer', 'gharana') is too vague to stand for a concept.
        if usable(c) and norm(c) not in seen and not generic(c) and (looks_like_name(c) or len(c.split()) > 1):
            seen.add(norm(c))
            concepts.append(c)
    return category, terms, concepts


def verify_prompt(title, body, questions, words, question_words):
    """questions: [(key, question_en, answer_en)]."""
    article = " ".join(body.split()[:words])
    lines = [json.dumps({"question_id": k, "question": " ".join(q.split()[:question_words]),
                         "correct_answer": a}, ensure_ascii=False) for k, q, a in questions]
    return VERIFY_SYSTEM, f"ARTICLE:\n{title}\n{article}\n\nQUESTIONS:\n" + "\n".join(lines)


def verify_schema(keys):
    text = {"type": "string", "maxLength": 400}
    return {"type": "array", "minItems": len(keys), "maxItems": len(keys), "items": {
        "type": "object", "required": ["question_id", "type", "term", "evidence"], "properties": {
            "question_id": {"enum": list(keys)}, "type": {"enum": ["direct", "related", "no"]},
            "term": text, "evidence": text}}}


def check_verdicts(value):
    if not isinstance(value, list):
        raise TypeError("verdicts shape")
    for v in value:
        if not isinstance(v, dict) or not isinstance(v["question_id"], str) \
                or not isinstance(v.get("type"), str):
            raise TypeError("verdict shape")


def verdicts_by_key(value, keys):
    """First verdict per known key; a question the model skipped counts as 'no'."""
    out = {}
    for v in value:
        k = str(v["question_id"]).strip()
        if k in keys and k not in out:
            out[k] = {"type": v.get("type"), "term": str(v.get("term") or ""),
                      "evidence": str(v.get("evidence") or "")}
    return {k: out.get(k, {"type": "no", "term": "", "evidence": ""}) for k in keys}


def hindi_prompt(hindi, terms, words):
    text = " ".join(hindi.split()[:words])
    return HINDI_SYSTEM, "TERMS: " + json.dumps(terms, ensure_ascii=False) + f"\n\nHINDI TEXT:\n{text}"


def hindi_schema(terms):
    return {"type": "array", "maxItems": len(terms), "items": {
        "type": "object", "required": ["term", "hindi"], "properties": {
            "term": {"enum": list(terms)}, "hindi": {"type": "string", "maxLength": 80}}}}


def check_hindi(value):
    if not isinstance(value, list) or not all(
            isinstance(v, dict) and isinstance(v["term"], str) and isinstance(v["hindi"], str)
            for v in value):
        raise TypeError("hindi shape")


def hindi_in_text(word, hindi):
    """Accepted only if the Hindi words occur in the Hindi article as written."""
    w = " ".join((word or "").split())
    return len(w) >= MIN_TERM_CHARS and w in " ".join(hindi.split())
