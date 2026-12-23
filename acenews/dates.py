"""The calendar dates behind a report's words such as today, Tuesday or in May.

A news report seldom prints the whole date, but a note that students read weeks later
needs it. The writer gets these dates, and the check of every value accepts them. A
word that could mean two dates in one report is left out."""

import calendar
from datetime import date, datetime, timedelta
import re

# "Today" is the day where the newsroom works: hours ahead of UTC, India for all others.
INDIA = 5.5
CLOCK = {"NASA": -5, "Science Daily": -5, "UN News": -5, "BBC World": 0, "BBC Sport": 0, "Al Jazeera": 3}
DAYS = list(calendar.day_name)
MONTHS = list(calendar.month_name)

_NEAR = {"yesterday": -1, "today": 0, "tomorrow": 1}
_WORD = re.compile(r"(?<!\bof )\b(?:yesterday|today|tomorrow)\b", re.I)
_DAY = re.compile(
    r"(?<!\bGood )(?<!\bBlack )(?<!\bCyber )(?<!\bPalm )(?<!\bAsh )(?<!\bEaster )(?<!\bSuper )"
    r"(?<!\bto )(?<!\bevery )(?<!\beach )"
    r"\b(?:(?P<which>last|next|coming)\s+)?(?P<day>" + "|".join(DAYS) + r")\b"
    r"(?!\s+(?:Times|Express|Guardian|Telegraph|Standard|League|last week|next week|to [A-Z]\w+)\b)"
)
# "Tuesday, Dec. 8" and "December 8 (Tuesday)" say themselves which day they mean.
_DATED_AFTER = re.compile(r"\s*[,(]?\s*(?:the\s+)?(?:\d|(?:" + "|".join(m[:3] for m in MONTHS[1:]) + r"))")
_DATED_BEFORE = re.compile(r"\d\s*\(\s*$")
_MONTH = re.compile(
    r"\b(?P<lead>in|since|last|this|next|by|until|till|from|during|of|late|early|mid|In|Since|Last|By|From|During)"
    r"[\s-]+(?P<month>" + "|".join(MONTHS[1:]) + r")\b(?!\s*,?\s*\d|\s+Day\b)"
    r"(?:\s+(?P<year>this|last|next)\s+year\b)?"
)
# "This financial support" and "this fiscal deficit" name no year.
_PERIOD = re.compile(
    r"\b(?P<which>this|current|last|previous|next)\s+(?P<span>month|year|financial(?=\s+year\b)"
    r"|fiscal(?!\s+(?:burden|consolidation|deficit|discipline|gap|health|management|measure|package|policy"
    r"|position|prudence|slippage|space|stimulus|support|target)))\b",
    re.I,
)
_NAMED = re.compile(r"\b(?:(?:1[89]|20|21)\d\d|FY ?\d\d|" + "|".join(MONTHS[1:]) + r")\b")
_AHEAD = re.compile(
    r"\b(?:will|shall|would|may|can|could|scheduled|slated|set to|due|(?:un)?likely|expect(?:s|ed)?|plans? to"
    r"|to be|is to|are to)\b",
    re.I,
)
# "The Speaker adjourned the House until 11:00 AM on Wednesday" means the Wednesday to come.
_PUT_OFF = re.compile(
    r"\b(?:adjourn|postpone|defer|extend|suspend|remand|put(?:ting)? off)\w*\b.*\b(?:until|till|to)\b(?:\s+\S+){0,5}\s*$", re.I
)
_PAST = re.compile(
    r"\b(?:\w{2,}ed|was|were|had|did|rose|fell|grew|met|held|won|lost|began|came|took|became|saw|went|made|gave"
    r"|said|told|hit|stood|led|left|sent|cut|ran|sold|bought|built|brought|found|struck|spoke|wrote|slid|sank)\b"
)
_SAID = re.compile(
    r"\b(?:said|says|told|stated|added|(?<!be )(?:announced|informed))\b(?:\s+\w+){0,3}\s*$", re.I
)
_YEAR = re.compile(r"\b(?:1[89]|20|21)\d\d\b")


def local_day(when, source=""):
    """The newsroom's day at a feed's UTC time."""
    if not isinstance(when, datetime):
        return None
    return (when + timedelta(hours=CLOCK.get(source, INDIA))).date()


def full(day):
    return f"{day:%B} {day.day}, {day.year}"


def _ahead(text, start, end):
    """Does the word point forward? The words just before it decide, or the words after
    it when it opens the sentence."""
    if _PUT_OFF.search(text[:start]):
        return True
    before = re.split(r"[,;:()]", text[:start])[-1].split()[-10:]
    if len(before) >= 2:
        near = " ".join(before)
        return bool(_AHEAD.search(near)) and not _SAID.search(near)
    # "Earlier in October, the minister said the council would" looks back.
    after = re.split(r"\b(?:said|says|told|announced)\b", " ".join(text[end:].split()[:10]))[0]
    return bool(_AHEAD.search(after))


def _month(year, month, by):
    n = year * 12 + month - 1 + by
    return f"{MONTHS[n % 12 + 1]} {n // 12}"


def _read(sentence, earlier, day):
    """(word, date) pairs of one sentence."""
    for m in _WORD.finditer(sentence):
        word = m.group().lower()
        yield word, full(day + timedelta(_NEAR[word]))
    for m in _DAY.finditer(sentence):
        if _DATED_AFTER.match(sentence, m.end()) or _DATED_BEFORE.search(sentence[: m.start()]):
            continue
        target = DAYS.index(m["day"])
        if m["which"] in ("next", "coming") or not m["which"] and _ahead(sentence, m.start(), m.end()):
            gap = (target - day.weekday()) % 7 or 7 * (m["which"] is not None)
        else:
            gap = -((day.weekday() - target) % 7 or 7 * (m["which"] == "last"))
        yield m["day"], full(day + timedelta(gap))
    for m in _MONTH.finditer(sentence):
        month, year, past = MONTHS.index(m["month"]), day.year, False
        if m["year"]:
            year += {"last": -1, "this": 0, "next": 1}[m["year"]]
        elif m["lead"] == "this":
            pass
        elif m["lead"] in ("next", "by", "By") or _ahead(sentence, m.start(), m.end()):
            year += month < day.month
        elif _PAST.search(sentence):
            year -= month > day.month
            past = True
        else:
            # "In April the region enters its lean season" may be last year or next.
            continue
        # "In 2021 he was held, and freed in May" is not about this year. A year to come says
        # nothing about the past: "He will retire in 2034. The strength was raised in May."
        others = {int(y) for y in _YEAR.findall(earlier + " " + sentence)} - {year}
        others = {y for y in others if not past or y < year}
        if m["year"] or not others:
            yield m["month"], f"{m['month']} {year}"
    for m in _PERIOD.finditer(sentence):
        # "In 2025-26 filings grew 37.5% over the previous year" counts back from 2025-26.
        if m["which"].lower() == "previous" and _NAMED.search(earlier + " " + sentence):
            continue
        by = {"last": -1, "previous": -1, "next": 1}.get(m["which"].lower(), 0)
        span = m["span"].lower()
        word = " ".join(m.group().lower().split())
        if span == "month":
            yield word, _month(day.year, day.month, by)
        elif span == "year":
            yield word, str(day.year + by)
        else:
            start = day.year - (day.month < 4) + by
            yield word + " year" * (span == "financial"), f"{start}-{(start + 1) % 100:02d}"


def calendar_dates(text, day):
    """{word: date} for a report published on this day."""
    if not isinstance(day, date):
        return {}
    found, earlier = {}, ""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        for word, value in _read(sentence, earlier, day):
            found.setdefault(word, set()).add(value)
        earlier = sentence
    return {word: values.pop() for word, values in found.items() if len(values) == 1}


def dated(ref, when):
    """The reference with the dates its words stand for."""
    dates = calendar_dates(ref["text"], local_day(when, ref.get("label")))
    return dict(ref, dates=dates) if dates else ref


def evidence(ref):
    """The text of a reference together with those dates."""
    return "\n".join([ref["text"], *(ref.get("dates") or {}).values()])
