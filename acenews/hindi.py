"""English that stays in a Hindi text: amounts, dates, units and names. No network.

The value check compares numbers and is content with "Rs 24.77 lakh crore" or "December 22,
2026" in a Hindi sentence. A reader is not."""

import json
import re
from pathlib import Path

# Official Hindi names of ministries and institutions that quizzes often name.
NAMES = json.loads((Path(__file__).parent / "config/hindi_names.json").read_text(encoding="utf-8"))

MONTHS = dict(
    January="जनवरी", February="फरवरी", March="मार्च", April="अप्रैल", May="मई", June="जून", July="जुलाई",
    August="अगस्त", September="सितंबर", October="अक्टूबर", November="नवंबर", December="दिसंबर",
)
SCALES = {
    "lakh crore": "लाख करोड़", "thousand crore": "हजार करोड़", "lakh": "लाख", "crore": "करोड़",
    "thousand": "हजार", "million": "मिलियन", "billion": "बिलियन", "trillion": "ट्रिलियन",
}
UNITS = {
    r"per\s?cent": "प्रतिशत", "tonnes?": "टन", "years?": "वर्ष", "months?": "महीने", "days?": "दिन",
    "hours?": "घंटे", "minutes?": "मिनट", "rupees?": "रुपये", "dollars?": "डॉलर", "hectares?": "हेक्टेयर",
    "acres?": "एकड़", "(?:km|kilomet(?:re|er)s?)": "किलोमीटर",
}
MONEY = {"rs": "रुपये", "inr": "रुपये", "₹": "रुपये", "us$": "डॉलर", "usd": "डॉलर", "$": "डॉलर", "€": "यूरो", "£": "पाउंड"}

_LETTER = r"A-Za-z\u0900-\u097f"
_NUMBER = r"\d[\d,]*(?:\.\d+)?"
_SCALE = "|".join(s.replace(" ", r"\s") for s in SCALES)
_SCALE_HI = "|".join(sorted(set(SCALES.values()), key=len, reverse=True)) + "|अरब|खरब"
_AMOUNT = re.compile(
    rf"(?<![{_LETTER}])(?P<money>Rs\.?|INR|USD|US\$|[₹$€£])\s?(?P<number>{_NUMBER})"
    rf"(?:\s?(?:(?P<scale>{_SCALE})s?(?![{_LETTER}])|(?P<hindi>{_SCALE_HI})(?![{_LETTER}])))?"
    r"(?:\s?(?:rupees?|dollars?|रुपये|रुपए|रुपयों|डॉलर))?",
    re.I,
)
_COUNT = re.compile(rf"(?P<number>{_NUMBER})\s?(?P<scale>{_SCALE})s?(?![{_LETTER}])", re.I)
_YEAR = re.compile(rf"(?<![\d,.])(?P<year>(?:19|20)\d\d)\syear(?![{_LETTER}])", re.I)
_UNIT = re.compile(
    rf"(?P<before>\d|{_SCALE_HI})\s?(?P<unit>{'|'.join(UNITS)})(?![{_LETTER}])", re.I
)
_MONTH = "|".join(MONTHS)
_DAYS = r"\d{1,2}(?:\s?(?:-|–|to|से|and|और|,)\s?\d{1,2})*"
_MONTH_FIRST = re.compile(
    rf"(?<![{_LETTER}])(?<![A-Za-z]\s)(?P<month>{_MONTH})\s(?P<days>{_DAYS})(?![\d,]*\d)(?:,?\s(?P<year>\d{{4}}))?(?!\d)"
)
_ANY_MONTH = re.compile(rf"(?<![{_LETTER}])(?<![A-Za-z]\s)(?P<month>{_MONTH})(?![{_LETTER}])(?P<comma>,(?=\s\d{{4}}))?")

_LATIN = r"[A-Za-z][A-Za-z.&'’-]*"
_RUN = re.compile(rf"(?<![A-Za-z]){_LATIN}(?:[ ,]+{_LATIN})+")
_WORD = r"[A-Za-z][A-Za-z0-9.&'’-]*"
_NAME = re.compile(rf"(?<![A-Za-z0-9]){_WORD}(?:,?\s{_WORD})+(?:,?\s\d+(?:[.-]\d+)*(?![\d,]))?")
_LEFT = re.compile(
    rf"(?<![A-Za-z])(?:{_MONTH})(?![A-Za-z])|(?<=\d)\s(?:{_SCALE}|{'|'.join(UNITS)})(?![A-Za-z])", re.I
)


_OFFICIAL = {k.casefold(): v for k, v in NAMES.items()}
# Not as a part of a longer name such as Supreme Court Bar Association.
_KNOWN = re.compile(
    r"(?<![A-Za-z(])(?<![A-Z][a-z]\s)(?<![a-z]{2}\s)(?:the\s)?("
    + "|".join(re.escape(n) for n in sorted(NAMES, key=len, reverse=True))
    + r")(?![A-Za-z)]|\s(?:[A-Z][a-z]|of\s|and\s|for\s|on\s))",
    re.I,
)


def clean(text):
    """A Hindi text without English amounts, dates and official names."""
    return _KNOWN.sub(lambda m: _OFFICIAL[m[1].casefold()], values(text))


def values(text):
    """Amounts, units and dates in Hindi words. Every figure stays as it is."""

    def amount(m):
        money = m["money"].lower().rstrip(".")
        if not m["scale"] and money in ("₹", "$", "us$", "€", "£"):
            return m.group()  # a sign before a figure is how newspapers print it
        scale = SCALES[" ".join(m["scale"].lower().split())] if m["scale"] else m["hindi"]
        return " ".join(filter(None, (m["number"], scale, MONEY[money])))

    def unit(m):
        hindi = next(v for k, v in UNITS.items() if re.fullmatch(k, m["unit"], re.I))
        return f"{m['before']} {hindi}"

    def days(m):
        between = re.sub(r"\s?(?:to)\s?", " से ", re.sub(r"\s?and\s?", " और ", m["days"]))
        return " ".join(filter(None, (between, MONTHS[m["month"]], m["year"])))

    text = _AMOUNT.sub(amount, text)
    text = _COUNT.sub(lambda m: f"{m['number']} {SCALES[' '.join(m['scale'].lower().split())]}", text)
    text = _YEAR.sub(lambda m: "वर्ष " + m["year"], text)
    text = _UNIT.sub(unit, text)
    text = _MONTH_FIRST.sub(days, text)
    return _ANY_MONTH.sub(lambda m: MONTHS[m["month"]], text)


def english_words(text):
    """English left in a Hindi text ("Ministry of Defence", "crore rupees"), or "".
    Single names and acronyms such as RBI, MSME may stay."""
    for run in _RUN.findall(text):
        if not all(word.isupper() for word in re.findall(r"[A-Za-z]+", run)):
            return run
    left = _LEFT.search(text)
    return left.group().strip() if left else ""


def names(text, translate):
    """English names of two or more words, in the Hindi of translate. A name in brackets
    after its Hindi form helps the reader and stays."""

    def hindi(m):
        run = m.group()
        before = text[: m.start()]
        if not english_words(run) or before.rfind("(") > before.rfind(")"):
            return run
        try:
            new = str(translate(run)).strip().strip("।.").strip()
        except ValueError:  # the translator's own errors are of this kind
            return run
        same = re.findall(r"\d+", new) == re.findall(r"\d+", run)
        return new if same and re.search(r"[\u0900-\u097f]", new) and not english_words(new) else run

    return _NAME.sub(hindi, text)
