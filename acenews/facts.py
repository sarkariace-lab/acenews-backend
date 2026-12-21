"""Fact comparisons operate on typed values. Only original spans go to the writer."""

from __future__ import annotations

import calendar
import re
import unicodedata
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import lru_cache


@dataclass(frozen=True)
class Quantity:
    value: Decimal
    unit: str = ""
    currency: str = ""
    kind: str = "amount"


@dataclass(frozen=True)
class Date:
    day: int | None
    month: int | None
    year: int | None


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    raw: str
    value: Quantity | Date


_UNITS = "one two three four five six seven eight nine".split()
_TEENS = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_YEAR_WORDS = re.compile(
    # Only a year with a tail; a bare "two thousand" is a count (2,000).
    r"\btwo thousand(?:\s+and)?\s+(?:(?P<tens>" + "|".join(_TENS) + r")(?:[-\s](?P<unit>"
    + "|".join(_UNITS) + r"))?|(?P<small>" + "|".join(_TEENS + _UNITS) + r"))\b",
    re.I,
)


def _year(m):
    n = 2000
    if m["tens"]:
        n += 10 * (_TENS.index(m["tens"].lower()) + 2)
        if m["unit"]:
            n += _UNITS.index(m["unit"].lower()) + 1
    elif m["small"]:
        word = m["small"].lower()
        n += _UNITS.index(word) + 1 if word in _UNITS else _TEENS.index(word) + 10
    return str(n)


def clean(text):
    text = unicodedata.normalize("NFKC", text).translate(
        str.maketrans("०१२३४५६७८९’‘“”−", "0123456789''\"\"-")
    )
    # A spelled-out year ("two thousand twenty-two") is the same value as 2022.
    return _YEAR_WORDS.sub(_year, text) if "thousand" in text.lower() else text


def name(text):
    return " ".join(re.sub(r"'s\b|[-‐‑–—]", " ", clean(text).casefold()).split())


def named(term, text):
    tokens = name(term).split()
    if not tokens or set(tokens) <= {"of", "the", "and"}:
        return False
    if tokens[:1] == ["us"] and len(tokens) >= 3:
        tokens = tokens[1:]
    return any(
        all(
            re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", name(p))
            for t in tokens
            if t not in ("of", "the", "and")
        )
        for p in text.splitlines()
    )


def choices(items):
    return "|".join(map(re.escape, sorted(items, key=len, reverse=True)))


MONTHS = {
    v.casefold(): i
    for vals in (
        calendar.month_name,
        calendar.month_abbr,
        "_ जनवरी फरवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split(),
    )
    for i, v in enumerate(vals)
    if i
}
MONTHS.update(sept=9, फ़रवरी=2, सितम्बर=9, नवम्बर=11, दिसम्बर=12)
MONTH = rf"(?:{choices(MONTHS)})\.?"
DAY = r"(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?"
YEAR = r"(?:1[89]|20|21)\d{2}"
DATE = re.compile(
    rf"(?<![\w.])(?:\d{{4}}-\d\d-\d\d|(?:{DAY}\s+{MONTH}|{MONTH}\s+{DAY})(?:,?\s+{YEAR})?|{MONTH}\s+{YEAR})(?!\w)",
    re.I,
)


def date_value(raw):
    if re.fullmatch(r"\d{4}-\d\d-\d\d", raw):
        y, m, d = map(int, raw.split("-"))
        return Date(d, m, y)
    m = next(
        MONTHS[t] for t in re.findall(r"[^\d\s.,]+", raw.casefold()) if t in MONTHS
    )
    n = list(map(int, re.findall(r"\d+", raw)))
    return Date(n[0] if n[0] < 100 else None, m, n[-1] if n[-1] >= 100 else None)


CARD = {
    s: i
    for i, s in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
    )
}
CARD.update(
    {
        s: i * 10
        for i, s in enumerate(
            "twenty thirty forty fifty sixty seventy eighty ninety".split(), 2
        )
    }
)
CARD.update(
    {
        s: i
        for i, s in enumerate(
            "शून्य एक दो तीन चार पांच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस".split()
        )
    }
)
CARD.update(
    {
        "पाँच": 5,
        "छः": 6,
        "छह": 6,
        "तीस": 30,
        "चालीस": 40,
        "पचास": 50,
        "साठ": 60,
        "सत्तर": 70,
        "अस्सी": 80,
        "नब्बे": 90,
    }
)
SCALE = {
    s: n
    for n, group in [
        (100, "hundred सौ"),
        (1000, "thousand k हजार हज़ार"),
        (10**5, "lakh lakhs लाख"),
        (10**6, "million mn"),
        (10**7, "crore crores cr करोड़ करोड़"),
        (10**9, "billion bn अरब"),
        (10**12, "trillion tn"),
    ]
    for s in group.split()
}
CURRENCY = {
    s: c
    for c, group in (
        ("INR", "rs rs. inr ₹ rupee rupees रुपया रुपये रुपए"),
        ("USD", "us$ $ usd dollar dollars"),
        ("EUR", "€ euro euros eur"),
        ("GBP", "£ pound pounds gbp"),
    )
    for s in group.split()
}
UNITS = {
    s: u
    for u, group in [
        ("km", "km kms kilometre kilometres kilometer kilometers किलोमीटर किमी"),
        ("m", "metres meters metre meter मीटर"),
        ("month", "month months महीने महीना महीनों माह"),
        ("day", "days day दिन दिनों"),
        ("week", "weeks week सप्ताह हफ्ते हफ्ता हफ़्ते सप्ताहों"),
        ("year", "years year साल वर्ष वर्षों सालों"),
        ("percent", "% percent pc प्रतिशत फीसदी फ़ीसदी"),
        ("bps", "bps आधार-अंक"),
        ("hour", "hours hour घंटे घंटा"),
        ("minute", "minute minutes मिनट"),
        ("second", "seconds second सेकंड"),
        ("MW", "mw megawatts megawatt मेगावाट"),
        ("GW", "gw gigawatt gigawatts गीगावाट"),
        ("kg", "kg kilograms kilogram किलोग्राम"),
        ("tonne", "tonne tonnes"),
        ("mile", "mile miles"),
        ("F", "fahrenheit फ़ारेनहाइट"),
        ("C", "celsius सेल्सियस"),
    ]
    for s in group.split()
}
CURRENCY.update({"us dollars": "USD", "us dollar": "USD"})
UNITS.update(
    {
        "per cent": "percent",
        "basis points": "bps",
        "basis point": "bps",
        "percentage points": "pp",
        "percentage point": "pp",
        "degrees fahrenheit": "F",
        "degrees celsius": "C",
        "degree fahrenheit": "F",
        "degree celsius": "C",
        "°f": "F",
        "°c": "C",
        "आधार अंक": "bps",
    }
)
NUM = r"(?:\d+(?:,\d{2,3})*(?:\.\d+)?|\.\d+)"
WORD = rf"(?:{choices(CARD)})"
SC = rf"(?:{choices(SCALE)})"
CUR = rf"(?:{choices(CURRENCY)})"
UNIT = rf"(?:{choices(UNITS)})"
# Keep spans inside one field. In particular never consume the next field's unit.
TOKEN = re.compile(
    rf"(?<!\w)(?<!\d[.,])(?P<sign>[-+]|minus[ \t]+|negative[ \t]+|माइनस[ \t]+)?(?P<cur>{CUR}[ \t]*)?(?P<num>{NUM}|{WORD})(?=$|[^a-z\d\u0900-\u097f]|{SC}\b|{UNIT}\b)",
    re.I,
)
MORE = re.compile(rf"[ \t-]*(?P<part>{SC}|{WORD}|{NUM})(?![\w\u0900-\u097f])", re.I)
SUFFIX = re.compile(
    rf"(?:[ \t-]*(?P<unit>{UNIT})(?![a-z\u0900-\u097f]))?(?:[ \t]*(?P<cur>{CUR})(?![a-z\u0900-\u097f]))?",
    re.I,
)
RANGE = re.compile(r"\s*(?:to|[-–—]|से)\s*", re.I)


def adjacent(text, a, b):
    bridge = text[a.end : b.start]
    return RANGE.fullmatch(bridge) or (
        bridge.strip().casefold() in ("and", "और")
        and re.search(r"\bbetween\s*$", text[: a.start], re.I)
    )


def number(text, m):
    word = m["num"].casefold()
    end = m.end()
    total = Decimal(0)
    acc = Decimal(CARD[word]) if word in CARD else Decimal(word.replace(",", ""))
    last = word
    while True:
        # "Two hundred and ninety" is a single amount. Never combine a
        # second independent number after a comma or across a range.
        join = (
            re.match(r"[ 	]+and[ 	]+", text[end:], re.I) if last == "hundred" else None
        )
        nxt = MORE.match(text, end + (join.end() if join else 0))
        if join and nxt and nxt["part"].casefold() not in CARD:
            break
        if not nxt:
            break
        part = nxt["part"].casefold()
        if part in SCALE:
            if last in SCALE and SCALE[last] < SCALE[part] and not acc:
                total *= SCALE[part]
                last = part
                end = nxt.end()
                continue
            if part in ("k", "cr", "mn", "bn", "tn") and last in CARD:
                break
            if SCALE[part] == 100:
                acc *= 100
            else:
                total += acc * SCALE[part]
                acc = Decimal(0)
        elif last in SCALE and part in CARD:
            acc += CARD[part]
        elif last in CARD and CARD[last] >= 20 and part in CARD and CARD[part] < 10:
            acc += CARD[part]
        else:
            break
        last = part
        end = nxt.end()
    suffix = SUFFIX.match(text, end)
    cur = CURRENCY.get((m["cur"] or suffix["cur"] or "").strip().casefold(), "")
    unit = UNITS.get((suffix["unit"] or "").casefold(), "")
    value = (total + acc) * (-1 if m["sign"] and m["sign"] != "+" else 1)
    raw = text[m.start() : suffix.end()]
    if re.fullmatch(YEAR, raw):
        return Span(m.start(), suffix.end(), raw, Date(None, None, int(value)))
    if (
        word in CARD
        and last == word
        and not unit
        and not cur
        and value <= 10
        and raw.strip() != text.strip()
        and not re.match(
            r"\s+(?:(?:public|river|sampling|monitoring|निगरानी)\s+)*(?:केंद्र|केन्द्र|केंद्रों|स्टेशन|methods|stations|survivors|companies|people|countries|satellites|awards|projects|students|workers|vehicles|sites|missions|states|districts|households|people|centres|clinics|farms|families)\b",
            text[end:],
            re.I,
        )
    ):
        if re.match(
            r"\s+(?:facts?|points?|paragraphs?|questions?|sections?|examples?|reasons?)\b",
            text[end:],
            re.I,
        ):
            return None
        # Unmeasured small determiners ("one of", "a second", "दो अन्य").
        return None
    if (
        word.isdigit()
        and not cur
        and not unit
        and re.match(
            r"\s+(?:facts?|paragraphs?|questions?|sections?)\b", text[end:], re.I
        )
    ):
        return None
    return Span(
        m.start(),
        suffix.end(),
        raw,
        Quantity(
            value, unit, cur, "rate" if unit in {"percent", "bps", "pp"} else "amount"
        ),
    )


@lru_cache(maxsize=384)
def spans(raw):
    text = clean(raw)
    dates = list(DATE.finditer(text))
    out = []
    start = 0
    for match in [*dates, None]:
        stop = match.start() if match else len(text)
        while start < stop:
            m = TOKEN.search(text, start, stop)
            if not m:
                break
            item = number(text, m)
            start = m.end()
            if item:
                out.append(item)
                start = item.end
        if match:
            out.append(
                Span(
                    match.start(), match.end(), match.group(), date_value(match.group())
                )
            )
            start = match.end()
    for i, (a, b) in enumerate(zip(out, out[1:])):
        if (
            isinstance(a.value, Quantity)
            and isinstance(b.value, Quantity)
            and adjacent(text, a, b)
        ):
            if (a.value.unit and b.value.currency) or (
                a.value.currency and b.value.unit
            ):
                continue
            for j, left, right in [(i, a, b), (i + 1, b, a)]:
                v = left.value
                other = right.value
                scale = re.search(rf"({SC})(?!\w)", right.raw, re.I)
                if (
                    scale
                    and not re.search(rf"({SC})(?!\w)", left.raw, re.I)
                    and j == i
                    and abs(v.value) < 1000
                ):
                    v = replace(v, value=v.value * SCALE[scale[1].casefold()])
                out[j] = replace(
                    left,
                    value=replace(
                        v,
                        unit=v.unit or other.unit,
                        currency=v.currency or other.currency,
                        kind=v.kind if v.unit else other.kind,
                    ),
                )
    return tuple(out)


def same(source, draft, allow_omitted=True):
    if isinstance(source, Date) and isinstance(draft, Date):
        shared = [
            a == b
            for a, b in zip(
                (source.year, source.month, source.day),
                (draft.year, draft.month, draft.day),
            )
            if a is not None and b is not None
        ]
        return bool(shared) and all(shared)
    if not isinstance(source, Quantity) or not isinstance(draft, Quantity):
        return False
    return (source.value, source.unit, source.kind) == (
        draft.value,
        draft.unit,
        draft.kind,
    ) and (source.currency == draft.currency or (allow_omitted and not draft.currency))


_DEVANAGARI_DIGITS = str.maketrans("0123456789", "०१२३४५६७८९")


def _small(v):
    """A bare count up to 20: no unit, no currency, a whole number."""
    return (
        isinstance(v, Quantity)
        and not v.unit
        and not v.currency
        and v.value == v.value.to_integral_value()
        and 0 <= v.value <= 20
    )


def _mentions(n, text):
    """True if text states n as an ASCII digit, a Devanagari digit or a number word
    in English or Hindi (3, ३, three, तीन)."""
    forms = {str(n), str(n).translate(_DEVANAGARI_DIGITS)}
    forms.update(w for w, v in CARD.items() if v == n)
    pattern = "|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True))
    edge = r"[\w\u0900-\u097f]"
    return re.search(rf"(?<!{edge})(?:{pattern})(?!{edge})", text, re.I) is not None


def parallel(en, hi):
    # number() treats a bare small number *word* as a determiner but always parses
    # a digit, so "3 reasons" and "तीन कारण" yield different spans. Accept a bare
    # count when the other side states the same value as a digit or a word.
    remaining = [s.value for s in spans(hi)]
    for item in sorted(spans(en), key=lambda s: len(s.raw), reverse=True):
        match = next((v for v in remaining if same(item.value, v, False)), None)
        if match is None:
            if _small(item.value) and _mentions(int(item.value.value), hi):
                continue
            return False
        remaining.remove(match)
    return all(_small(v) and _mentions(int(v.value), en) for v in remaining)


def canon(text):
    """Stable boundaries for evidence substring matches, including monetary units."""
    text = clean(text)
    tokens = []
    start = 0
    previous = None
    for s in spans(text):
        if previous and adjacent(text, previous, s):
            if tokens[:-1] and tokens[-2] == "between":
                tokens.pop(-2)
            tokens.append("range_to")
        else:
            tokens.extend(
                re.findall(r"[\w\u0900-\u0963]+", text[start : s.start].casefold())
            )
        previous = s
        v = s.value
        if isinstance(v, Date):
            tokens.append(f"date_{v.year}_{v.month}_{v.day}")
        else:
            tokens.append(f"{v.currency}:{v.value.normalize():f}:{v.unit}")
        start = s.end
    tokens.extend(re.findall(r"[\w\u0900-\u0963]+", text[start:].casefold()))
    return " ".join(tokens)


def contains(needle, text):
    a, b = canon(needle), canon(text)
    if not a:
        return False
    if f" {a} " in f" {b} ":
        return True
    # A quoted day and month may omit the year given by the evidence.
    # Never supply *more* date precision than the cited passage supports.
    if "date_" not in a:
        return False

    def supported(requested, evidence):
        if requested == evidence:
            return True
        if not (requested.startswith("date_") and evidence.startswith("date_")):
            return False
        return all(
            x == "None" or x == y
            for x, y in zip(requested.split("_"), evidence.split("_"))
        )

    tokens, source = a.split(), b.split()
    return any(
        all(supported(t, source[i + j]) for j, t in enumerate(tokens))
        for i in range(len(source) - len(tokens) + 1)
    )


def sentence(text, s):
    text = clean(text)
    start = 0
    for m in re.finditer(r"(?<!\bRs\.)(?<!\bDec\.)(?<=[.!?।])\s+|\n+", text):
        if m.start() >= s.end:
            return text[start : m.start()]
        if m.end() <= s.start:
            start = m.end()
    return text[start:]


def match_values(text, source):
    """Match every draft span, requiring a single source sentence for a range."""
    values = spans(source)
    draft = spans(text)
    candidates = [[c for c in values if same(c.value, d.value)] for d in draft]
    for i, (a, b) in enumerate(zip(draft, draft[1:])):
        if (
            adjacent(clean(text), a, b)
            and isinstance(a.value, Quantity)
            and isinstance(b.value, Quantity)
            and a.value.unit == b.value.unit
            and a.value.currency == b.value.currency
        ):
            pairs = [
                (x, y)
                for x in candidates[i]
                for y in candidates[i + 1]
                if x.start < y.start
                and sentence(source, x) == sentence(source, y)
                and not re.search(
                    r"\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b",
                    clean(source)[x.end : y.start],
                    re.I,
                )
            ]
            if not pairs:
                candidates[i] = candidates[i + 1] = []
    return list(zip(draft, candidates))


def unsupported(text, source):
    return [s.raw for s, options in match_values(text, source) if not options]


def freeze(title, source):
    lead = re.split(r"(?<=[.!?])\s+", source, maxsplit=3)
    primary = clean(title + "\n" + source)
    front = title + "\n" + " ".join(lead[:3])
    values = list(spans(primary))
    order = sorted(
        values,
        key=lambda s: (
            0
            if isinstance(s.value, Quantity) and s.start < len(front)
            else (
                1
                if isinstance(s.value, Date) and s.value.day
                else 2 if s.start < len(front) else 4
            )
        ),
    )
    picked = {}
    for v in order:
        if v.start >= len(front) and not (
            isinstance(v.value, Date) and v.value.day and v.value.year
        ):
            continue
        # Retain range context so parsing a saved endpoint cannot lose its unit.
        i = values.index(v)
        if i and adjacent(primary, values[i - 1], v):
            continue
        raw = v.raw
        if i + 1 < len(values) and adjacent(primary, v, values[i + 1]):
            raw = clean(primary)[v.start : values[i + 1].end]
            if " and " in raw:
                raw = "between " + raw
        key = tuple(s.value for s in spans(raw))
        if key:
            picked.setdefault(key, raw)
        if len(picked) == 8:
            break
    required = list(picked.values())
    names = []
    pattern = r"\b[A-Z][\w'’\-]*(?:[ \t]+(?:(?:of|the|and)[ \t]+)?[A-Z][\w'’\-]*)+\b"
    skip = (
        set(
            "american americans democratic ecuadorian trinidadian indian important type infrastructure santa".split()
        )
        | set(MONTHS)
        | {d.casefold() for d in calendar.day_name}
    )
    for m in re.finditer(pattern, primary):
        candidate = m.group()
        candidate = re.sub(
            r"^(?:A|An|The|After|Before|With|By|On|For|In|How|Why|When) ", "", candidate
        )
        words = candidate.split()
        if len(words) < 2 or len(words) > 5 or any(w.casefold() in skip for w in words):
            continue
        if m.start() >= len(front) and name(primary).count(name(m.group())) < 2:
            continue
        if len(names) + len(required) >= 8:
            break
        if candidate not in names:
            names.append(candidate)
    return dict(
        required=required,
        names=names,
        dates=[s for s in required if isinstance(spans(s)[0].value, Date)],
        numbers=[s for s in required if not isinstance(spans(s)[0].value, Date)],
    )


def missing(required, article):
    absent = []
    for raw in required:
        targets = spans(raw)
        matches = [
            [s for s in spans(article) if same(item.value, s.value)] for item in targets
        ]
        if any(not group for group in matches) or (
            len(matches) == 2
            and not any(
                a.start < b.start and sentence(article, a) == sentence(article, b)
                for a in matches[0]
                for b in matches[1]
            )
        ):
            absent.append(raw)
    return absent


def comparable(v, other):
    if isinstance(v, Date):
        return isinstance(other, Date)
    return (
        isinstance(other, Quantity)
        and other.unit == v.unit
        and (other.currency == v.currency or other.value == v.value)
    )


def finding(kind, key, expected, found, hard):
    # Do not log sentences. Context contains only the typed source value.
    from . import budget

    if budget.current.get():
        budget.current.get().findings += 1
    expected = expected or "<none>"
    detail = f"expected={expected!r} found={found!r}"
    print(
        f'LITERAL kind={kind} section={key} {detail} source_context="{expected[:80]}" decision={"hard" if hard else "soft"}'
    )
    return detail


# Recognize transliterations without treating any Devanagari sentence as a name.
_GLOSSARY = {
    "coast guard": ("तटरक्षक", "तट रक्षक", "कोस्ट गार्ड"),
    "southern command": ("दक्षिणी कमान", "सदर्न कमांड"),
    "world bank": ("विश्व बैंक",),
    "new delhi": ("नई दिल्ली",),
    "united states": ("संयुक्त राज्य", "अमेरिका"),
    "supreme court": ("सर्वोच्च न्यायालय", "उच्चतम न्यायालय"),
    "reserve bank of india": ("भारतीय रिजर्व बैंक", "भारतीय रिज़र्व बैंक"),
}
_HI = dict(
    zip("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह", "kkggnccjjnttddnttddnppbbmyrlvsssh")
)


def consonants(text):
    """Sound skeleton shared by an English word and its Devanagari spelling:
    flight/फ्लाइट -> plt, oxygen/ऑक्सीजन -> ksjn, new zealand/न्यूज़ीलैंड."""
    text = re.sub("ao$", "av", name(text))
    # English spelling to sound, before the Devanagari map.
    text = re.sub(r"tion", "shn", text)
    text = re.sub(r"gh(?=t|$)", "", text)
    text = text.replace("ph", "f").replace("ck", "k").replace("sh", "s").replace("ch", "C")
    text = re.sub(r"c(?=[eiy])", "s", text)
    text = re.sub(r"g(?=[eiy])", "j", text)
    text = (
        text.replace("c", "k").replace("C", "c").replace("q", "k")
        .replace("x", "ks").replace("z", "j")
    )
    # Anusvara and chandrabindu stand for a nasal consonant (डेमोंस्ट्रेशन).
    text = text.replace("\u0902", "न").replace("\u0901", "न")
    text = "".join(_HI.get(c, c) for c in text)
    text = text.replace("f", "p")
    # Vowels, h and the semi-vowels v/w/y vary freely between the two scripts.
    return re.sub(r"(.)\1+", r"\1", re.sub("[^bcdgjklmnprst]", "", text))


def translated_name(term, text):
    if named(term, text):
        return True
    key = name(term).removeprefix("the ").removeprefix("us ")
    if any(alias in text for alias in _GLOSSARY.get(key, ())):
        return True
    words = {consonants(w) for w in re.findall(r"[A-Za-z\u0900-\u097f]+", text)}
    wanted = [consonants(w) for w in key.split() if w not in ("of", "and", "the")]
    if bool(wanted) and all(w and w in words for w in wanted):
        return True
    # Hindi often writes a two-word place as one word (New Zealand -> न्यूज़ीलैंड).
    joined = "".join(wanted)
    return len(wanted) >= 2 and len(joined) >= 4 and joined in words
