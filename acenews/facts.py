"""Fact comparisons operate on typed values. Only original spans go to the writer."""

from __future__ import annotations

import calendar
import itertools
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


# One spelling for one value in both languages: FY26 and वित्त वर्ष 26 are the
# year 2026, the 1990s are 1990 के दशक, a Five-Year Plan is पंचवर्षीय योजना.
_FISCAL = re.compile(
    r"(?<![A-Za-z])FY[ \t]?['-]?(?P<en>\d{4}|\d{2})(?!\d)|(?:वित्त|वित्तीय)[ \t]+वर्ष[ \t]+(?P<hi>\d{2})(?!\d|[.,]\d)",
    re.I,
)
_DECADE = re.compile(r"(?<![\w.,])((?:1[89]|20)?\d0)s\b")


def _fiscal(m):
    digits = m["en"] or m["hi"]
    year = digits if len(digits) == 4 else "20" + digits
    return ("FY " if m["en"] else "वित्त वर्ष ") + year


def clean(text):
    text = unicodedata.normalize("NFKC", text).translate(
        str.maketrans("०१२३४५६७८९’‘“”−", "0123456789''\"\"-")
    )
    if "FY" in text or "fy" in text or "वित्त" in text:
        text = _FISCAL.sub(_fiscal, text)
    if "0s" in text:
        text = _DECADE.sub(r"\1", text)
    if "पंचवर्षीय" in text:
        text = text.replace("पंचवर्षीय", "5 वर्षीय")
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
    # clean() decomposes nukta letters (ड़ → ड + ़), so the table must match that.
    return "|".join(
        map(
            re.escape,
            sorted(
                {unicodedata.normalize("NFKC", i) for i in items},
                key=len,
                reverse=True,
            ),
        )
    )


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
# Only a short month has a point of its own, as in "Dec. 22". "... in March." ends a sentence,
# and so does a new line: the number after it belongs to the next statement of a question.
MONTH = rf"(?:(?:{choices([m for m in (*calendar.month_abbr[1:], 'Sept') if m != 'May'])})\.|{choices(MONTHS)})"
_GAP = r"[^\S\n]+"
DAY = r"(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?"
YEAR = r"(?:1[89]|20|21)\d{2}"
# Indian offices also write 31.03.2026 for 31 March 2026.
NUMERIC = rf"(?:0?[1-9]|[12]\d|3[01])(?P<mark>[./-])(?:0?[1-9]|1[0-2])(?P=mark){YEAR}"
DATE = re.compile(
    rf"(?<![\w.])(?:\d{{4}}-\d\d-\d\d|{NUMERIC}|(?:{DAY}(?:{_GAP}of)?{_GAP}{MONTH}|{MONTH}{_GAP}{DAY})(?:,?{_GAP}{YEAR})?|{MONTH}{_GAP}{YEAR})(?!\w)",
    re.I,
)
# Several days of one month: "November 5, 7 and 18", "December 16-21, 2026", "16-21 दिसंबर".
_AND = r"(?:,?\s+(?:and|or|और|या|व|एवं|तथा)\s+|\s*&\s*)"
_TO = r"(?:\s+(?:to|से)\s+|\s*[-–—]\s*)"
_NEXT_DAYS = re.compile(
    rf"(?:"
    # "December 21 and 22 people died" goes on with a noun, so it is no list.
    rf"(?:\s*,\s*{DAY})*{_AND}{DAY}(?=\s*(?:$|[.,;:)\]\n।]|{YEAR}\b)|\s+(?:at|in|to|by|for|from|with|when|where|while|the|after"
    rf"|before|during|this|last|and|or|as|under|on|of|respectively|को|के|की|का|से|तक|में|पर|और)(?!\w))"
    rf"|{_TO}{DAY}(?!\s*(?:%|{choices('percent per hundred thousand lakh crore million billion trillion'.split())}))"
    rf"|(?:\s*,\s*{DAY})+(?={_AND}(?:{MONTH}|{DAY}\s+{MONTH})(?!\w))"
    rf")(?![\w%]|[.,:/]\d)(?P<year>,?\s+{YEAR}(?!\w))?",
    re.I,
)
_DAYS_BEFORE = re.compile(
    rf"(?<![\w.,/₹$€£-])(?<!Rs )(?<!Rs\. )(?:{DAY}(?:\s*,\s*{DAY})*(?:{_AND}|{_TO})|{DAY}(?:\s*,\s*{DAY})+\s*,\s*)$",
    re.I,
)


def date_value(raw):
    if re.fullmatch(r"\d{4}-\d\d-\d\d", raw):
        y, m, d = map(int, raw.split("-"))
        return Date(d, m, y)
    if re.fullmatch(NUMERIC, raw):
        d, m, y = map(int, re.split(r"[./-]", raw))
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
        "डेढ़": 1.5,
        "ढाई": 2.5,
    }
)
_TENS_HI = {
    20: "इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस",
    30: "इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस",
    40: "इकतालीस बयालीस तैंतालीस चौवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास",
    50: "इक्यावन बावन तिरेपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ",
    60: "इकसठ बासठ तिरेसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर",
    70: "इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी",
    80: "इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी",
    90: "इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे",
}
CARD.update(
    {
        unicodedata.normalize("NFKC", w): tens + i
        for tens, group in _TENS_HI.items()
        for i, w in enumerate(group.split(), 1)
    }
)
CARD[unicodedata.normalize("NFKC", "डेढ़")] = 1.5
SCALE = {
    s: n
    for n, group in [
        (100, "hundred सौ"),
        (1000, "thousand k हजार हज़ार"),
        (10**5, "lakh lakhs लाख"),
        (10**6, "million mn मिलियन"),
        (10**7, "crore crores cr करोड़ करोड़"),
        (10**9, "billion bn अरब बिलियन"),
        (10**11, "खरब"),
        (10**12, "trillion tn ट्रिलियन"),
    ]
    for s in group.split()
}
CURRENCY = {
    s: c
    for c, group in (
        ("INR", "rs rs. inr ₹ rupee rupees रुपया रुपये रुपए रुपयों रु रु."),
        ("USD", "us$ $ usd dollar dollars डॉलर डॉलरों"),
        ("EUR", "€ euro euros eur यूरो"),
        ("GBP", "£ pound pounds gbp पाउंड पौंड"),
        ("JPY", "¥ jpy yen येन"),
        ("CNY", "cny yuan युआन"),
    )
    for s in group.split()
}
UNITS = {
    s: u
    for u, group in [
        ("km", "km kms kilometre kilometres kilometer kilometers किलोमीटर किमी कि.मी."),
        ("m", "metres meters metre meter मीटर"),
        ("month", "month months महीने महीना महीनों माह"),
        ("day", "days day दिन दिनों दिवसीय दिवस"),
        ("week", "weeks week सप्ताह हफ्ते हफ्ता हफ़्ते सप्ताहों हफ्तों हफ़्तों"),
        ("year", "years year साल वर्ष वर्षों सालों वर्षीय"),
        ("percent", "% percent pc प्रतिशत फीसदी फ़ीसदी फीसद परसेंट"),
        ("bps", "bps आधार-अंक"),
        ("hour", "hours hour घंटे घंटा घंटों घण्टे घण्टा"),
        ("minute", "minute minutes मिनट मिनटों"),
        ("second", "seconds second सेकंड सेकेंड सेकंडों"),
        ("kW", "kw kilowatt kilowatts किलोवाट किलोवॉट"),
        ("MW", "mw megawatts megawatt मेगावाट मेगावॉट"),
        ("GW", "gw gigawatt gigawatts गीगावाट गीगावॉट"),
        ("kWh", "kwh"),
        ("MWh", "mwh"),
        ("GWh", "gwh"),
        ("kmph", "kmph kph km/h किमी/घंटा"),
        ("mph", "mph"),
        ("kg", "kg kgs kilograms kilogram किलोग्राम किग्रा किलो"),
        ("tonne", "tonne tonnes ton tons टन टनों"),
        # Office style. LMT is lakh and MMT million tonnes. MT has two meanings, see same().
        ("MT", "mt एमटी"),
        ("LMT", "lmt एलएमटी"),
        ("MMT", "mmt mtpa mmtpa एमएमटी"),
        ("mile", "mile miles मील मीलों"),
        ("F", "fahrenheit फ़ारेनहाइट फारेनहाइट"),
        ("C", "celsius सेल्सियस"),
    ]
    for s in group.split()
}
CURRENCY.update(
    {
        "us dollars": "USD",
        "us dollar": "USD",
        "अमेरिकी डॉलर": "USD",
        "यूएस डॉलर": "USD",
        "भारतीय रुपये": "INR",
        "जापानी येन": "JPY",
        "चीनी युआन": "CNY",
    }
)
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
        "आधार अंकों": "bps",
        "बेसिस पॉइंट": "bps",
        "बेसिस पॉइंट्स": "bps",
        "बेसिस प्वाइंट": "bps",
        "प्रतिशत अंक": "pp",
        "प्रतिशत अंकों": "pp",
        "प्रतिशत बिंदु": "pp",
        "प्रतिशत बिंदुओं": "pp",
        "प्रतिशत पॉइंट": "pp",
        "डिग्री सेल्सियस": "C",
        "डिग्री फ़ारेनहाइट": "F",
        "डिग्री फारेनहाइट": "F",
        "metric tonne": "tonne",
        "metric tonnes": "tonne",
        "metric ton": "tonne",
        "metric tons": "tonne",
        "मीट्रिक टन": "tonne",
        "km per hour": "kmph",
        "kilometres per hour": "kmph",
        "kilometers per hour": "kmph",
        "kilometres an hour": "kmph",
        "किलोमीटर प्रति घंटा": "kmph",
        "किलोमीटर प्रति घंटे": "kmph",
        "किमी प्रति घंटा": "kmph",
        "किमी प्रति घंटे": "kmph",
        "miles per hour": "mph",
        "miles an hour": "mph",
        "मील प्रति घंटा": "mph",
        "मील प्रति घंटे": "mph",
        "kilowatt hours": "kWh",
        "kilowatt-hours": "kWh",
        "किलोवाट घंटे": "kWh",
        "किलोवाट-घंटे": "kWh",
        "किलोवाट घंटा": "kWh",
        "megawatt hours": "MWh",
        "megawatt-hours": "MWh",
        "मेगावाट घंटे": "MWh",
        "मेगावाट-घंटे": "MWh",
        "मेगावाट घंटा": "MWh",
        "gigawatt hours": "GWh",
        "gigawatt-hours": "GWh",
        "गीगावाट घंटे": "GWh",
        "गीगावाट-घंटे": "GWh",
        "गीगावाट घंटा": "GWh",
    }
)
# clean() decomposes nukta letters, so look every spelling up in that form.
for _table in (MONTHS, CARD, SCALE, CURRENCY, UNITS):
    _table.update(
        {unicodedata.normalize("NFKC", k).casefold(): v for k, v in _table.items()}
    )
NUM = r"(?:\d+(?:,\d{2,3})*(?:\.\d+)?|\.\d+)"
WORD = rf"(?:{choices(CARD)})"
SC = rf"(?:{choices(SCALE)})"
CUR = rf"(?:{choices(CURRENCY)})"
UNIT = rf"(?:{choices(UNITS)})"
# Keep spans inside one field. In particular never consume the next field's unit.
TOKEN = re.compile(
    rf"(?<![\w\u0900-\u0963])(?<!\d[.,])(?P<sign>[-+]|minus[ \t]+|negative[ \t]+|माइनस[ \t]+)?(?P<cur>{CUR}[ \t]*)?(?P<num>{NUM}|{WORD})(?=$|[^a-z\d\u0900-\u097f]|{SC}\b|{UNIT}\b)",
    re.I,
)
MORE = re.compile(rf"[ \t-]*(?P<part>{SC}|{WORD}|{NUM})(?![\w\u0900-\u097f])", re.I)
SUFFIX = re.compile(
    rf"(?:[ \t-]*(?P<unit>{UNIT})(?![a-z\u0900-\u097f]))?(?:[ \t]*(?P<cur>{CUR})(?![a-z\u0900-\u097f]))?",
    re.I,
)
RANGE = re.compile(r"\s*(?:to|[-–—]|से)\s*", re.I)


_TONNES = {"LMT": 10**5, "MMT": 10**6}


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
    if unit in _TONNES:
        value, unit = value * _TONNES[unit], "tonne"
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


def _days(text, start, stop, month, first, year):
    """The bare day numbers between two positions as dates of this month."""
    for m in re.compile(r"\d+(?:st|nd|rd|th)?", re.I).finditer(text, start, stop):
        number = int(re.match(r"\d+", m.group()).group())
        # The month belongs to the name, or a saved "7" would be read as a count.
        name = f"{month} {number}" if first else f"{number} {month}"
        value = Date(number, date_value(name).month, year)
        yield Span(m.start(), m.end(), name + (f" {year}" if year else ""), value)


def _dates(text):
    """Every date in the text as a Span. The days of a list each get its month and year."""
    found = []
    past = 0
    for match in DATE.finditer(text):
        raw = match.group()
        value = date_value(raw)
        group = [Span(match.start(), match.end(), raw, value)]
        name = re.search(MONTH, raw, re.I)
        if value.day and name:
            first = not raw[0].isdigit()
            if first and not value.year:
                more = _NEXT_DAYS.match(text, match.end())
                if more:
                    year = int(more["year"].strip(" ,\t\n")) if more["year"] else None
                    stop = more.start("year") if year else more.end()
                    group[0] = replace(group[0], value=replace(value, year=year))
                    group += _days(text, match.end(), stop, name.group(), True, year)
                    group[-1] = replace(group[-1], end=more.end())
            elif not first:
                more = _DAYS_BEFORE.search(text, past, match.start())
                if more:
                    group = [
                        *_days(text, more.start(), more.end(), name.group(), False, value.year),
                        *group,
                    ]
        found += group
        past = group[-1].end
    return found


@lru_cache(maxsize=384)
def spans(raw):
    text = clean(raw)
    out = []
    start = 0
    for match in [*_dates(text), None]:
        stop = match.start if match else len(text)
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
            out.append(match)
            start = match.end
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
    if "MT" in (source.unit, draft.unit):
        # Ministries write 915 MT of cargo for million tonnes and 540 MT for metric tonnes.
        a, b = ({v.value, v.value * 10**6} if v.unit == "MT" else {v.value} for v in (source, draft))
        return {source.unit, draft.unit} <= {"MT", "tonne"} and bool(a & b)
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


# A number that only names something: HTT-40, Agni-5, चंद्रयान-3, Article 124.
_NAME_NUMBER = re.compile(
    r"(?:[^\W\d_][\u0900-\u0963]*[-‐‑–]"
    r"|\b(?:articles?|sections?|schedule|rule|clause|chapter|resolution|highway|phase|stage|level|category|tier)\s+)$",
    re.I,
)


def in_name(text, s):
    """True for the 40 of HTT-40 and the 124 of Article 124, which count nothing."""
    return (
        isinstance(s.value, Quantity)
        and not s.value.unit
        and not s.value.currency
        and bool(_NAME_NUMBER.search(clean(text)[max(0, s.start - 16) : s.start]))
    )


# Words after which a number's noun has ended: "39 countries | in the last six years".
_NOT_COUNTED = frozenset(
    "a about across after against ago all along also an and are around as at be been before being below between"
    " but by can could did do does during each for from had has have he her his i if in including into is it its"
    " may might more must not of on only onto or over per she should since so than that the their them then there"
    " these they this those to under until up upon was were what when where which while who whom whose will with"
    " within without would yet".split()
)
_WORD_NEXT = re.compile(r"[ \t-]*([A-Za-z][\w']*)")
# T+2, 2026-27, Group 2, Flight 16: the number is part of a name.
_NAMED_SO = re.compile(r"(?:\+|\d[-–/]|\b(?:Batch|Booster|Class|Day|Flight|Group|Model|Part|Round|Ship|Type|Unit|Version|Volume)\s)$")


def counted(text, s):
    """What a bare number counts, as stems: {trade, agreement} for 39 trade agreements.
    Empty for an amount, a date, a name such as HTT-40 or a number that stands alone."""
    v = s.value
    if not isinstance(v, Quantity) or v.unit or v.currency or v.value < 2 or v.value % 1 or in_name(text, s):
        return set()
    text, at, things = clean(text), s.end, set()
    if s.raw.endswith(".0") or _NAMED_SO.search(text[: s.start]):
        return set()
    while len(things) < 5 and (m := _WORD_NEXT.match(text, at)) and m[1].lower() not in _NOT_COUNTED:
        word = re.sub(r"'s?$", "", m[1].lower())
        things.add(re.sub(r"(?<!s)s$", "", re.sub(r"ies$", "y", word)))
        at = m.end()
    return things


def _age(a, b):
    """True for 30 and 30 years. "Mandhana, 30," and "women aged 50 and 59" are
    "30 वर्षीय" and "50 और 59 वर्ष की" in Hindi, which cannot leave out the word."""
    return (
        isinstance(a, Quantity)
        and isinstance(b, Quantity)
        and a.value == b.value
        and 0 < a.value <= 120
        and {a.unit, b.unit} == {"", "year"}
        and not (a.currency or b.currency)
    )


def differences(en, hi):
    """The values Hindi lost and the values it added, both as printed.

    A name may be said again or replaced by "it", so HTT-40 needs to be there
    once and not equally often. Every other value must occur equally often."""
    found = spans(hi)
    named = [s.value for s in spans(en) if in_name(en, s)]
    # number() treats a bare small number *word* as a determiner but always parses
    # a digit, so "3 reasons" and "तीन कारण" yield different spans. Accept a bare
    # count when the other side states the same value as a digit or a word.
    remaining = list(found)
    lost = []
    for item in sorted(spans(en), key=lambda s: len(s.raw), reverse=True):
        match = next((s for s in remaining if same(item.value, s.value, False)), None) or next(
            (s for s in remaining if _age(item.value, s.value)), None
        )
        if match is not None:
            remaining.remove(match)
        elif not (
            (_small(item.value) and _mentions(int(item.value.value), hi))
            or (
                item.value in named
                and any(same(item.value, s.value, False) for s in found)
            )
        ):
            lost.append(item.raw)
    added = [
        s.raw
        for s in remaining
        if not (_small(s.value) and _mentions(int(s.value.value), en))
        and not any(same(v, s.value, False) for v in named)
    ]
    return lost, added


def parallel(en, hi):
    return not any(differences(en, hi))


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


def _finer(draft, source):
    """True if a date says more than its source: 2026 does not support December 23, 2026.
    Only the year may be added to a day and month."""
    return isinstance(draft, Date) and bool(
        (draft.day and not source.day) or (draft.month and not source.month)
    )


def match_values(text, source):
    """Match every draft span, requiring a single source sentence for a range."""
    values = spans(source)
    draft = spans(text)
    candidates = [
        [c for c in values if same(c.value, d.value) and not _finer(d.value, c.value)] for d in draft
    ]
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


# Words that open a sentence or a Title Case headline but no name.
_OPENERS = frozenset(
    (
        "a an the this that these those there here it its his her their our he she they we you i "
        "after before with without within by on for in into at from to of over under since during amid among "
        "between through against as if but and or nor so yet not no yes only also then than when while where "
        "how why what who whom whose which whether because although though despite unlike like via per until "
        "all any both each every either neither some many most more several few other others another such "
        "first second third last next former late local senior junior opposition shares share stocks stock "
        "however meanwhile moreover further furthermore besides indeed overall earlier later today yesterday "
        "tomorrow recently currently according based following including once again still even just about "
        "around across along behind beyond near off out up down top will would can could should may might must "
        "is are was were be been being has have had do does did says said"
    ).split()
)
_JOIN = ("of", "the", "and")


def proper_name(phrase, ordinary):
    """The name inside a run of capitalised words, or "". ordinary holds the
    words this report also writes in lower case: "Shares of Welspun Corp" is
    Welspun Corp, and "Both Houses" or "Cabinet Approves Scheme" is no name."""
    tokens = phrase.split()
    while tokens:
        first = re.sub(r"'s$", "", tokens[0].casefold())
        if (
            first in _OPENERS
            # State-owned, Two-rate: an adjective in front of the name.
            or re.fullmatch(r"[A-Z]\w*-[a-z]+", tokens[0])
            or first in CARD
            or (len(tokens) > 1 and tokens[1] in _JOIN and first in ordinary)
        ):
            tokens = tokens[1:]
            while tokens and tokens[0] in _JOIN:
                tokens = tokens[1:]
        else:
            break
    real = [t for t in tokens if t not in _JOIN]
    if len(real) < 2 or all(t.casefold() in ordinary for t in real):
        return ""
    return " ".join(tokens)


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
    body = " ".join(clean(source).split())
    ordinary = set(re.findall(r"(?<![\w'-])[a-z][a-z'-]+", body))
    for m in re.finditer(pattern, primary):
        candidate = proper_name(m.group(), ordinary)
        # A phrase only the headline has is a Title Case phrase, not a name.
        if not candidate or (body and m.start() < len(title) and candidate not in body):
            continue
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


def weighty(raw):
    """False for a bare count such as two in "the two countries". Leaving it out is no fault."""
    return not all(_small(s.value) for s in spans(raw))


def missing(required, article):
    absent = []
    for raw in required:
        targets = spans(raw)
        if targets and not weighty(raw) and all(_mentions(int(s.value.value), article) for s in targets):
            continue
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
    "united kingdom": ("ब्रिटेन", "यूनाइटेड किंगडम"),
    "united nations": ("संयुक्त राष्ट्र",),
    "european union": ("यूरोपीय संघ",),
    "supreme court": ("सर्वोच्च न्यायालय", "उच्चतम न्यायालय"),
    "reserve bank of india": ("भारतीय रिजर्व बैंक",),
    "middle east": ("मध्य पूर्व", "पश्चिम एशिया"),
    "red fort": ("लाल किला", "लाल किले"),
    "gaza strip": ("गाजा पट्टी",),
    "both houses": ("दोनों सदन",),
    # Acronyms that Hindi newspapers write out.
    "ai": ("कृत्रिम बुद्धिमत्ता",),
    "bc": ("ईसा पूर्व",),
    "bce": ("ईसा पूर्व",),
    "cbi": ("केंद्रीय अन्वेषण ब्यूरो", "केंद्रीय जांच ब्यूरो"),
    "ceo": ("मुख्य कार्यकारी",),
    "cm": ("मुख्यमंत्री",),
    "eci": ("निर्वाचन आयोग", "चुनाव आयोग"),
    "eu": ("यूरोपीय संघ",),
    "fao": ("खाद्य एवं कृषि संगठन", "खाद्य और कृषि संगठन"),
    "fdi": ("प्रत्यक्ष विदेशी निवेश",),
    "fir": ("प्राथमिकी",),
    "gdp": ("सकल घरेलू उत्पाद",),
    "gst": ("वस्तु एवं सेवा कर", "वस्तु और सेवा कर"),
    "imf": ("मुद्रा कोष",),
    "isro": ("अंतरिक्ष अनुसंधान संगठन",),
    "ist": ("भारतीय समय",),
    "mla": ("विधायक",),
    "mp": ("सांसद", "मध्य प्रदेश"),
    "odi": ("वनडे", "एकदिवसीय"),
    "pm": ("प्रधानमंत्री",),
    "rbi": ("रिजर्व बैंक", "रिज़र्व बैंक"),
    "sebi": ("प्रतिभूति और विनिमय बोर्ड", "प्रतिभूति एवं विनिमय बोर्ड"),
    "uk": ("ब्रिटेन", "ब्रिटिश", "यूनाइटेड किंगडम"),
    "un": ("संयुक्त राष्ट्र",),
    "us": ("अमेरिका", "अमेरिकी", "संयुक्त राज्य"),
    "wef": ("विश्व आर्थिक मंच",),
    "who": ("विश्व स्वास्थ्य संगठन",),
    "wto": ("विश्व व्यापार संगठन",),
}
# Ordinary words inside a name: Hindi translates them and only spells the rest
# (West Bengal → पश्चिम बंगाल, Justice Surya Kant → न्यायमूर्ति सूर्यकांत).
_WORDS = {
    "north": "उत्तर", "south": "दक्षिण", "east": "पूर्व", "west": "पश्चिम",
    "northern": "उत्तर नॉर्दर्न", "southern": "दक्षिण सदर्न", "eastern": "पूर्व ईस्टर्न",
    "western": "पश्चिम वेस्टर्न", "central": "मध्य केंद्रीय सेंट्रल", "new": "नई नया नए न्यू",
    "great": "महान ग्रेट", "justice": "न्यायमूर्ति न्यायाधीश जस्टिस", "judge": "न्यायाधीश जज",
    "president": "राष्ट्रपति अध्यक्ष प्रेसिडेंट", "vice": "उप वाइस", "deputy": "उप डिप्टी",
    "prime": "प्रधान", "minister": "मंत्री", "chief": "मुख्य प्रमुख चीफ", "secretary": "सचिव",
    "general": "महा जनरल", "foreign": "विदेश", "home": "गृह", "finance": "वित्त",
    "defence": "रक्षा", "external": "विदेश", "affairs": "मामलों कार्य मंत्री", "union": "केंद्रीय संघ यूनियन",
    "governor": "राज्यपाल गवर्नर", "director": "निदेशक", "chairman": "अध्यक्ष चेयरमैन",
    "chairperson": "अध्यक्ष", "speaker": "अध्यक्ष स्पीकर", "commissioner": "आयुक्त कमिश्नर",
    "ambassador": "राजदूत", "lieutenant": "लेफ्टिनेंट उप", "major": "मेजर", "colonel": "कर्नल",
    "captain": "कप्तान कैप्टन", "admiral": "एडमिरल", "marshal": "मार्शल", "king": "राजा किंग",
    "queen": "रानी क्वीन", "prince": "राजकुमार युवराज प्रिंस", "princess": "राजकुमारी",
    "pope": "पोप", "saint": "संत सेंट", "professor": "प्रोफेसर", "doctor": "डॉक्टर डॉ", "dr": "डॉ",
    "mr": "श्री", "mrs": "श्रीमती", "ms": "सुश्री", "sir": "सर", "former": "पूर्व",
    "attorney": "अटॉर्नी महान्यायवादी", "solicitor": "सॉलिसिटर", "advocate": "एडवोकेट महाधिवक्ता",
    "leader": "नेता", "opposition": "विपक्ष", "congress": "कांग्रेस", "state": "राज्य स्टेट",
    "states": "राज्य", "district": "जिला जिले", "city": "शहर सिटी", "houses": "सदन",
    "house": "सदन हाउस", "public": "सार्वजनिक लोक पब्लिक", "services": "सेवा सर्विसेज",
    "service": "सेवा सर्विस", "women": "महिला वीमेन", "women's": "महिला वीमेन",
    "empowerment": "सशक्तिकरण", "youth": "युवा यूथ", "green": "हरित ग्रीन", "red": "लाल रेड",
    "white": "श्वेत व्हाइट", "black": "काला ब्लैक", "blue": "नीली ब्लू", "world": "विश्व वर्ल्ड",
    "global": "वैश्विक ग्लोबल", "indian": "भारतीय इंडियन हिंद", "american": "अमेरिकी",
    "olympic": "ओलंपिक", "olympics": "ओलंपिक", "paralympics": "पैरालंपिक", "asian": "एशियाई एशियन",
    "india": "भारत इंडिया", "china": "चीन", "russia": "रूस", "japan": "जापान", "egypt": "मिस्र",
    "greece": "यूनान ग्रीस", "turkey": "तुर्की तुर्किये", "turkiye": "तुर्की तुर्किये", "israel": "इजराइल इजरायल",
    "israeli": "इजराइली इजरायली", "russian": "रूसी", "chinese": "चीनी", "japanese": "जापानी",
    "america": "अमेरिका", "us": "अमेरिक यूएस", "uk": "ब्रिटेन ब्रिटिश यूके", "britain": "ब्रिटेन",
    "british": "ब्रिटिश", "france": "फ्रांस", "french": "फ्रांसीसी", "germany": "जर्मनी", "german": "जर्मन",
    "ukraine": "यूक्रेन", "jordan": "जॉर्डन", "saudi": "सऊदी", "arabia": "अरब", "korea": "कोरिया",
    "africa": "अफ्रीका", "europe": "यूरोप", "european": "यूरोपीय", "bengal": "बंगाल", "delhi": "दिल्ली",
    "dam": "बांध डैम", "river": "नदी", "temple": "मंदिर", "bridge": "पुल सेतु ब्रिज",
    "fort": "किला किले फोर्ट", "nuclear": "परमाणु", "space": "अंतरिक्ष स्पेस", "power": "विद्युत बिजली ऊर्जा पावर",
    "strip": "पट्टी", "railway": "रेलवे", "railways": "रेलवे", "high": "उच्च हाई", "sea": "सागर",
    "kashmir": "कश्मीर", "ganges": "गंगा", "ganga": "गंगा", "himalayas": "हिमालय", "arctic": "आर्कटिक",
    "ocean": "महासागर सागर", "pacific": "प्रशांत पैसिफिक", "atlantic": "अटलांटिक", "arabian": "अरब",
    "mediterranean": "भूमध्य", "bay": "खाड़ी", "gulf": "खाड़ी", "strait": "जलडमरूमध्य जलसंधि",
    "island": "द्वीप आइलैंड", "islands": "द्वीप आइलैंड", "lake": "झील", "valley": "घाटी वैली",
    "desert": "मरुस्थल रेगिस्तान", "peninsula": "प्रायद्वीप", "canal": "नहर", "forest": "वन जंगल",
    "national": "राष्ट्रीय नेशनल", "park": "उद्यान पार्क", "reserve": "अभयारण्य रिजर्व", "tiger": "बाघ टाइगर",
    # Offices, laws, schemes and companies.
    "ltd": "लिमिटेड", "limited": "लिमिटेड", "corp": "कॉर्प निगम", "corporation": "निगम कॉर्पोरेशन",
    "company": "कंपनी", "authority": "प्राधिकरण अथॉरिटी", "commission": "आयोग", "committee": "समिति",
    "council": "परिषद काउंसिल", "board": "बोर्ड मंडल", "agency": "एजेंसी", "organisation": "संगठन",
    "organization": "संगठन", "institute": "संस्थान", "university": "विश्वविद्यालय यूनिवर्सिटी",
    "department": "विभाग", "ministry": "मंत्रालय", "government": "सरकार", "parliament": "संसद सांसद",
    "members": "सदस्य सांसद", "assembly": "सभा", "supreme": "सर्वोच्च उच्चतम सुप्रीम", "court": "न्यायालय अदालत कोर्ट",
    "election": "निर्वाचन चुनाव", "electoral": "निर्वाचन चुनाव", "air": "वायु एयर", "force": "सेना बल फोर्स",
    "army": "सेना आर्मी", "navy": "नौसेना", "naval": "नौसेना नौसैनिक", "police": "पुलिस", "border": "सीमा",
    "security": "सुरक्षा", "act": "अधिनियम कानून एक्ट", "bill": "विधेयक बिल", "bills": "विधेयक", "code": "संहिता कोड",
    "ordinance": "अध्यादेश", "order": "आदेश ऑर्डर", "amendment": "संशोधन", "constitution": "संविधान",
    "constitutional": "संवैधानिक संविधान", "provision": "प्रावधान", "provisions": "प्रावधान", "special": "विशेष स्पेशल",
    "treaty": "संधि", "agreement": "समझौत", "convention": "सम्मेलन अभिसमय कन्वेंशन", "conference": "सम्मेलन",
    "summit": "शिखर", "scheme": "योजना", "plan": "योजना", "programme": "कार्यक्रम", "program": "कार्यक्रम",
    "project": "परियोजना प्रोजेक्ट", "policy": "नीति", "fund": "कोष निधि फंड", "index": "सूचकांक इंडेक्स",
    "survey": "सर्वेक्षण सर्वे", "census": "जनगणना", "award": "पुरस्कार", "awards": "पुरस्कार", "prize": "पुरस्कार",
    "games": "खेल गेम्स", "sports": "खेल स्पोर्ट्स", "cup": "कप", "day": "दिवस", "overseas": "प्रवासी विदेशी ओवरसीज",
    "citizen": "नागरिक सिटीजन", "citizens": "नागरिक सिटीजन", "citizenship": "नागरिकता", "foreigners": "विदेशी विदेशियों",
    "immigration": "आव्रजन आप्रवास इमिग्रेशन", "goods": "वस्तु माल गुड्स", "tax": "कर टैक्स", "trade": "व्यापार ट्रेड",
    "economic": "आर्थिक इकोनॉमिक", "development": "विकास डेवलपमेंट", "governance": "शासन गवर्नेंस", "education": "शिक्षा",
    "health": "स्वास्थ्य हेल्थ", "research": "अनुसंधान शोध रिसर्च", "science": "विज्ञान साइंस", "energy": "ऊर्जा एनर्जी",
    "atomic": "परमाणु", "water": "जल", "food": "खाद्य", "labour": "श्रम", "social": "सामाजिक", "human": "मानव",
    "rights": "अधिकार", "rural": "ग्रामीण", "urban": "शहरी", "employment": "रोजगार", "insurance": "बीमा",
    "party": "पार्टी दल", "republic": "गणराज्य गणतंत्र", "democratic": "लोकतांत्रिक डेमोक्रेटिक", "united": "संयुक्त यूनाइटेड",
    "nations": "राष्ट्र", "international": "अंतर्राष्ट्रीय अंतरराष्ट्रीय अन्तर्राष्ट्रीय इंटरनेशनल", "monetary": "मुद्रा",
}
_WORDS = {k: tuple(v.split()) for k, v in _WORDS.items()}
_HI = dict(
    zip("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह", "kkggnccjjnttddnttddnppbbmyrlvsssh")
)


def plain(text):
    """Devanagari without the marks writers use freely: nukta, chandrabindu."""
    text = unicodedata.normalize("NFKC", text)
    return text.replace("\u093c", "").replace("\u0901", "\u0902")


def consonants(text, nasal="न", hard=False):
    """Sound skeleton shared by an English word and its Devanagari spelling:
    flight/फ्लाइट -> plt, oxygen/ऑक्सीजन -> ksjn, new zealand/न्यूज़ीलैंड.
    nasal is the reading of anusvara; hard gives the other English readings
    (Gehlot, Kharge, Michael, Xi)."""
    text = re.sub("ao$", "av", name(text))
    # English spelling to sound, before the Devanagari map.
    text = re.sub(r"tion", "shn", text)
    text = re.sub(r"gh(?=t|$)", "", text)
    if hard:
        text = re.sub(r"\bx", "s", text.replace("ch", "k"))
    text = text.replace("ph", "f").replace("ck", "k").replace("sh", "s").replace("ch", "C")
    text = re.sub(r"c(?=[eiy])", "s", text)
    if not hard:
        text = re.sub(r"g(?=[eiy])", "j", text)
    text = (
        text.replace("c", "k").replace("C", "c").replace("q", "k")
        .replace("x", "ks").replace("z", "j")
    )
    # Anusvara and chandrabindu stand for a nasal consonant (डेमोंस्ट्रेशन).
    text = text.replace("\u0902", nasal).replace("\u0901", nasal).replace("ृ", "र")
    text = "".join(_HI.get(c, c) for c in text)
    text = text.replace("f", "p")
    # Vowels, h and the semi-vowels v/w/y vary freely between the two scripts.
    text = re.sub("[^bcdgjklmnprst]", "", text)
    # A nasal before a lip sound is written either way: ट्रंप, ट्रम्प.
    text = re.sub("m(?=[bp])", "n", text)
    return re.sub(r"(.)\1+", r"\1", text)


def translated_name(term, text):
    if named(term, text):
        return True
    key = name(term).removeprefix("the ")
    if key != "us":
        key = key.removeprefix("us ")
    hindi = plain(text)
    if any(plain(alias) in hindi for alias in _GLOSSARY.get(key, ())):
        return True
    heard = set()
    for w in re.findall(r"[A-Za-z\u0900-\u097f]+", unicodedata.normalize("NFKC", text)):
        # ड़ is written r or d in English (Chopra, Gowda).
        for spelling in {w, w.replace("ड\u093c", "र")}:
            heard.update((consonants(spelling), consonants(spelling, "म")))
    every, wanted = [], []
    for w in key.split():
        if w in ("of", "and", "the", "for"):
            continue
        forms = {consonants(w), consonants(w, hard=True)}
        if w.endswith("s") and len(w) > 4:
            forms.add(consonants(w[:-1]))
        every.append(forms - {""})
        if not any(plain(stem) in hindi for stem in _WORDS.get(w, ())):
            wanted.append(every[-1])
    if not wanted:
        return bool(every)
    if all(forms & heard for forms in wanted):
        return True

    # Hindi often writes a two-word place as one word (New Zealand -> न्यूज़ीलैंड).
    def one_word(parts):
        return (
            len(parts) >= 2
            and all(parts)
            and any(
                len(joined) >= 4 and re.sub(r"(.)\1+", r"\1", joined) in heard
                for joined in map("".join, itertools.product(*parts))
            )
        )

    return one_word(wanted) or one_word(every)
