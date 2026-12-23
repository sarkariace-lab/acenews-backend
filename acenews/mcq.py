"""The form of a quiz question. A model writes the content. The fixed phrases, the key and
the order are written here, so that the options can always express the truth, both
languages match and the place of an answer gives nothing away. No network, no model."""

import hashlib
import re
from itertools import permutations

from . import facts as F, hindi

HEAD = dict(
    en="Consider the following statements:",
    hi="निम्नलिखित कथनों पर विचार कीजिए:",
)
ASK = dict(
    en="Which of the statements given above is/are correct?",
    hi="उपर्युक्त कथनों में से कौन-सा/से सही है/हैं?",
)
_CLOSING = dict(
    en=[
        re.compile(
            r"\s*\bwhich (?:one )?(?:of the )?(?:above |given |following |numbered )*(?:statements?|above)\b[^?]*\??\s*\Z",
            re.I,
        )
    ],
    # Any question after the last statement closes it, whatever its words.
    hi=[
        re.compile(r"\s*(?:उपर्युक्त|उपरोक्त|ऊपर|दिए गए|इनमें)[^।\n]*\?\s*\Z"),
        re.compile(r"\s*[^।\n]*\?\s*\Z"),
    ],
)
_NEGATIVE = re.compile(r"\b(?:incorrect|not correct|not true|false|wrong)\b", re.I)


def closing(question, lang="en"):
    """The question under the statements, as a match, or None."""
    return next((m for m in (p.search(question) for p in _CLOSING[lang]) if m), None)


def _marks(body, before):
    marks, at = [], 0
    for n in "1234":
        mark = re.compile(rf"(?:^|{before}){n}[.)]\s").search(body, at)
        if not mark:
            break
        marks.append(mark)
        at = mark.end()
    return marks


def statements(question, lang="en"):
    """The numbered statements between the heading and the closing question."""
    end = closing(question, lang)
    body = (question[: end.start()] if end else question) + " "
    # Their numbers start a line. A model may also write everything in one line.
    marks = _marks(body, r"\n[ \t]*")
    if len(marks) < 2:
        marks = _marks(body, r"\s")
    ends = [m.start() for m in marks[1:]] + [len(body)]
    parts = [body[m.end() : end].strip() for m, end in zip(marks, ends)]
    # "3. Which of the statements ...": the closing question had a number of its own.
    while parts and not parts[-1]:
        parts.pop()
    return parts


def _listed(numbers, word):
    head = ", ".join(map(str, numbers[:-1]))
    return f"{head} {word} {numbers[-1]}" if head else str(numbers[-1])


def _only(*numbers):
    return frozenset(numbers), f"{_listed(numbers, 'and')} only", f"केवल {_listed(numbers, 'और')}"


ALL_THREE = (frozenset((1, 2, 3)), "1, 2 and 3", "1, 2 और 3")
OF_TWO = (
    _only(1),
    _only(2),
    (frozenset((1, 2)), "Both 1 and 2", "1 और 2 दोनों"),
    (frozenset(), "Neither 1 nor 2", "न तो 1 और न ही 2"),
)
OF_THREE = (_only(1, 2), _only(2, 3), _only(1, 3), ALL_THREE)
ONE_OF_THREE = (_only(1), _only(2), _only(3), ALL_THREE)


def chosen(option, count):
    """The statements that an option such as "1 and 2 only" calls correct."""
    if re.search(r"\b(?:neither|none)\b", option, re.I):
        return frozenset()
    numbers = frozenset(int(n) for n in re.findall(r"[1-4]", option))
    if not numbers and re.search(r"\b(?:all|both)\b", option, re.I):
        return frozenset(range(1, count + 1))
    return numbers


_RIGHT = r"correct|true|right|supported|accurate"
_WRONG = r"incorrect|untrue|false|wrong|unsupported|inaccurate"
_HOW = r"(?:(?:both|also|therefore|thus|factually|explicitly|clearly|all) )*"
_EN = re.compile(
    rf"\bstatements?\s+(?P<list>[1-4](?:\s*(?:,|and|&|or)\s*(?:and\s+)?[1-4])*)\s*(?:is|are)\s+{_HOW}"
    rf"(?P<no>not\s+)?(?:(?P<right>{_RIGHT})|(?P<wrong>{_WRONG}))\b",
    re.I,
)
_EN_ALL = re.compile(
    rf"\b(?:(?P<neither>neither(?: of the)? statements?)|(?:both|all)(?: (?:of )?the)?(?: (?:two|three|given|numbered))* statements)"
    rf"\s+(?:is|are)\s+{_HOW}(?P<no>not\s+)?(?:(?P<right>{_RIGHT})|(?P<wrong>{_WRONG}))\b",
    re.I,
)
_LETTER = "\u0900-\u097f"
_HI_RULING = rf"(?<![{_LETTER}])(?:(?P<right>सही|सत्य|सटीक)|(?P<wrong>गलत|ग़लत|असत्य|त्रुटिपूर्ण))(?![{_LETTER}])(?:\s+(?P<no>नहीं))?"
_HI_GAP = r"(?:(?!कथन)[^।]){0,60}?"
_HI = re.compile(rf"कथन(?:ों)?\s+(?P<list>[1-4](?:\s*(?:,|और|तथा|एवं|व)\s*[1-4])*)(?!\d){_HI_GAP}{_HI_RULING}")
_HI_ALL = re.compile(rf"(?:दोनों|तीनों|सभी|सभी तीन)\s+कथन{_HI_GAP}{_HI_RULING}")


def rulings(explanation, count, lang="en"):
    """What the explanation says of each statement: {1: True, 2: False}."""
    found = {}
    every, each = (_EN_ALL, _EN) if lang == "en" else (_HI_ALL, _HI)
    for m in every.finditer(explanation):
        good = bool(m["right"]) != bool(m["no"])
        if lang == "en" and m["neither"]:
            good = not good
        found.update({n: good for n in range(1, count + 1)})
    for m in each.finditer(explanation):
        found.update({int(n): bool(m["right"]) != bool(m["no"]) for n in re.findall("[1-4]", m["list"])})
    return {n: good for n, good in found.items() if n <= count}


# A statement that opens with one of these leans on the statement before it.
_LEANS = re.compile(
    r"(?:It|Its|They|Their|These|This|Those|That|He|She|His|Her|Such|Both|However|Also|Another|Other)\b"
    r"|(?:The|A|An) (?![A-Z0-9])(?!(?:[a-z][\w-]* ){1,2}(?:of|for|by|between) (?:the )?[A-Z0-9])"
)
_ORDER_WORDS = re.compile(
    r"\b(?:first|second|third|former|latter|last) (?:statement|one)\b|पहला कथन|पहले कथन|दूसरा कथन|दूसरे कथन|तीसरा कथन|तीसरे कथन",
    re.I,
)
_MENTION = dict(
    en=re.compile(r"\b(statements?)\s+([1-4](?:\s*(?:,|and|&|or)\s*(?:and\s+)?[1-4])*)(?!\d|[.,]\d)", re.I),
    hi=re.compile(r"(कथन(?:ों)?)\s+([1-4](?:\s*(?:,|और|तथा|एवं|व)\s*[1-4])*)(?!\d|[.,]\d)"),
)


def _seed(text):
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:4], "big")


def _renumber(text, place, lang):
    """The same explanation after old statement n became statement place[n]."""
    word = "and" if lang == "en" else "और"

    def moved(m):
        numbers = sorted(place[int(n)] for n in re.findall("[1-4]", m[2]))
        plural = "s" if len(numbers) > 1 and m[1].lower() == "statement" else ""
        return f"{m[1]}{plural} {_listed(numbers, word)}"

    return _MENTION[lang].sub(moved, text)


def _new_order(parts, explanations, truth):
    """Models put the false statement last. Any order is as good if every statement can
    stand where it goes and the explanations can follow. Returns the old numbers."""
    count = len(parts)
    same = tuple(range(1, count + 1))
    if any(_ORDER_WORDS.search(text) for text in explanations.values()):
        return same
    orders = [
        order
        for order in permutations(same)
        if not any(
            later > earlier and _LEANS.match(parts[later - 1])
            for i, later in enumerate(order)
            for earlier in order[i + 1 :]
        )
    ]
    order = orders[_seed("\n".join(parts)) % len(orders)]
    place = {old: new for new, old in enumerate(order, 1)}
    for lang, text in explanations.items():
        before = rulings(text, count, lang)
        named = {int(n) for m in _MENTION[lang].finditer(text) for n in re.findall("[1-4]", m[2])}
        if set(before) != set(same) or not named <= set(before):
            return same
        after = rulings(_renumber(text, place, lang), count, lang)
        if after != {place[n]: good for n, good in before.items()}:
            return same
    return order


def arrange(q):
    """Give a question with two or three numbered statements its standard form. The key is
    what its own explanation says: "1 and 3 only" was no option, so a question whose
    explanation called 1 and 3 correct was published with the key "1 only". Returns the
    fault that needs a new question, or ""."""
    loc = q["localizations"]
    parts = {lang: statements(loc[lang]["question"], lang) for lang in HEAD}
    count = len(parts["en"])
    if count not in (2, 3):
        return ""
    ask = closing(loc["en"]["question"])
    if not ask or _NEGATIVE.search(ask.group()):
        return "statement_stem"
    if len(parts["hi"]) != count:
        return "hindi_statements"
    said = rulings(loc["en"]["explanation"], count)
    if len(said) == count:
        truth = frozenset(n for n, good in said.items() if good)
    else:
        truth = chosen(loc["en"]["options"][q["correct_option_index"]], count)
        if any(good != (n in truth) for n, good in said.items()):
            return "explanation_contradicts_key"
    if any(good != (n in truth) for n, good in rulings(loc["hi"]["explanation"], count, "hi").items()):
        return "hindi_explanation_contradicts_key"
    explanations = {lang: loc[lang]["explanation"] for lang in HEAD}
    order = _new_order(parts["en"], explanations, truth)
    place = {old: new for new, old in enumerate(order, 1)}
    truth = frozenset(place[n] for n in truth)
    options = OF_TWO if count == 2 else OF_THREE if len(truth) > 1 else ONE_OF_THREE
    index = next((i for i, option in enumerate(options) if option[0] == truth), None)
    if index is None:
        return "no_true_statement"
    for lang, column in (("en", 1), ("hi", 2)):
        lines = [f"{n}. {parts[lang][old - 1]}" for n, old in enumerate(order, 1)]
        loc[lang]["question"] = "\n".join([HEAD[lang], *lines, ASK[lang]])
        loc[lang]["options"] = [option[column] for option in options]
        if list(order) != sorted(order):
            loc[lang]["explanation"] = _renumber(explanations[lang], place, lang)
    q["correct_option_index"] = index
    return ""


# The student sees no "provided text". Two explanations in five spoke of one.
_TEXT = r"(?:the |this )?(?:(?:provided|given|supplied|above) )*(?:text|article(?! \d)|passage|source)(?: provided)?"
_SAYS = (
    r"(?:(?:explicitly|clearly|specifically|also) )*(?:states|says|mentions|notes|confirms|specifies|indicates"
    r"|explains|highlights|reports|shows|suggests) that "
)
_AS_PER = r"(?:as per|according to|based on|as (?:stated|mentioned|given|described) in)"
_START = r"(?:(?<=^)|(?<=[.!?] ))"
_SPOKEN_OF = (
    (re.compile(rf"\b((?:Both|All)(?: \w+)? statements are) [^.]*\b{_TEXT}\b[^.]*\.", re.I), r"\1 correct."),
    (re.compile(rf"\b(because|as|since) {_TEXT} {_SAYS}", re.I), r"\1 "),
    (re.compile(rf"{_START}{_TEXT} {_SAYS}(\w)", re.I), lambda m: m[1].upper()),
    (re.compile(rf"{_START}{_AS_PER} {_TEXT}, ?(\w)", re.I), lambda m: m[1].upper()),
    (re.compile(rf",? {_AS_PER} {_TEXT}(?=[.,;])", re.I), ""),
    # Without "that" only before a clause: "because the text suggests current caps are not the barrier".
    (
        re.compile(
            rf"\b(because|as|since) {_TEXT} (?:says|states|suggests|indicates|notes)"
            r" (?=[^.;]*\b(?:is|are|was|were|has|have|had|will|can|cannot|does|did)\b)", re.I,
        ),
        r"\1 ",
    ),
    (
        re.compile(rf"{_START}{_TEXT} (?:(?:explicitly|clearly|specifically) )?identifies (?!both\b)(\w)([^.]*?) as ([^.]*\.)", re.I),
        lambda m: f"{m[1].upper()}{m[2]} is {m[3]}",
    ),
)
_HI_TEXT = r"(?:(?:दिए गए|प्रदान किए गए|उपरोक्त|इस) )?(?:पाठ|लेख)"
_HI_SPOKEN_OF = (
    (
        re.compile(
            rf"{_HI_TEXT} (?:में )?(?:(?:स्पष्ट रूप से|साफ तौर पर) )?(?:कहा गया है|बताया गया है|उल्लेख है|उल्लेख किया गया है"
            r"|उल्लेखित है|उल्लेख करता है|कहता है|बताता है|पुष्टि करता है|पुष्टि की गई है|लिखा है) कि "
        ),
        "",
    ),
    (re.compile(rf"{_HI_TEXT} के (?:अनुसार|आधार पर),? "), ""),
    (re.compile(rf"{_HI_TEXT} में (?:बताए|दिए|कहे)(?: गए)? अनुसार,? "), ""),
    (
        re.compile(rf"{_HI_TEXT} (?:(?:स्पष्ट रूप से|साफ तौर पर) )?([^।]+?) को ([^।]+) के रूप में (?:पहचानता|बताता) है।"),
        r"\1 \2 है।",
    ),
)


def plain(explanation, lang="en"):
    """The fact itself, without "the text states that"."""
    for pattern, new in _SPOKEN_OF if lang == "en" else _HI_SPOKEN_OF:
        explanation = pattern.sub(new, explanation)
    return " ".join(explanation.split())


def hindi_wording(text, en=""):
    """Literal translations that no Hindi newspaper uses: "common trap" became a net to catch
    animals in, a High Commissioner a high-ranking commissioner, and millets pearl millet."""
    text = re.sub(r"(?:सामान्य|आम) जाल(?![\u0900-\u097f])", "आम गलती", text)
    if re.search(r"\bmillets?\b", en, re.I) and not re.search(r"\bbajra\b|\bpearl millets?\b", en, re.I):
        text = re.sub(r"बाजर[ाेों]+(?![\u0900-\u097f])", "श्री अन्न", text)
    return text.replace("उच्च आयुक्त", "उच्चायुक्त")


def each_hindi(q, change):
    hi = q["localizations"]["hi"]
    hi["question"], hi["explanation"] = change(hi["question"]), change(hi["explanation"])
    hi["options"] = [change(option) for option in hi["options"]]


def tidy(q):
    """The explanations as a student should read them, the same in both languages."""
    en, hi = q["localizations"]["en"], q["localizations"]["hi"]
    en["explanation"], hi["explanation"] = plain(en["explanation"]), plain(hi["explanation"], "hi")
    said = " ".join([en["question"], en["explanation"], *en["options"]])
    each_hindi(q, lambda text: hindi.clean(hindi_wording(text, said)))
    if re.fullmatch(r"Both statements are correct\.?", en["explanation"]):
        hi["explanation"] = "दोनों कथन सही हैं।"


def spread(questions, stated):
    """Models write the right option first: 46 of 49 direct questions had the answer A. The
    new place follows from the questions, so a replay gives the same quiz."""
    direct = [q for q in questions if not stated(q)]
    seed = hashlib.sha256("\n".join(q["localizations"]["en"]["question"] for q in direct).encode()).digest()
    places = sorted(range(4), key=lambda i: seed[i])
    for n, q in enumerate(direct):
        old, new = q["correct_option_index"], places[n % 4]
        for lang in HEAD:
            options = list(q["localizations"][lang]["options"])
            if any(re.search(r"\b(?:of the above|of these)\b", option, re.I) for option in options):
                break
            options.insert(new, options.pop(old))
            q["localizations"][lang]["options"] = options
        else:
            q["correct_option_index"] = new
    return questions


def blind(q, stated):
    """A question as the examiner sees it: no key, and no explanation that gives it away."""
    return dict(
        type="statements" if stated(q) else "direct",
        exam_tags=q["exam_tags"],
        **{
            lang: {k: q["localizations"][lang][k] for k in ("question", "options")}
            for lang in ("en", "hi")
        },
    )


def true_statements(q):
    """What the key of a statement question tells the student is right."""
    en = q["localizations"]["en"]
    parts = statements(en["question"])
    truth = chosen(en["options"][q["correct_option_index"]], len(parts))
    return [part for n, part in enumerate(parts, 1) if n in truth]


# Words that say nothing about the event of a day.
_NO_EVENT = frozenset(
    "about above after also announced been before correct date does during following from given have into its month"
    " official officially over recent recently said says statement statements that their them then there these they"
    " this those under were what when where which while whose will with year".split()
)


def _event(text):
    """The beginnings of the ordinary words, without names: {appro, opera, guide, centr}."""
    out = set()
    for word in re.findall(r"(?<![\w'-])[a-z]{4,}", text):
        if word not in _NO_EVENT:
            end = next((e for e in ("ing", "ed", "es", "s") if word.endswith(e) and len(word) - len(e) >= 4), "")
            out.add(word.removesuffix(end)[:5])
    return out


def day_of_another_event(q, stated, source):
    """What the key calls right although the article tells something else of that day.
    "The Secretary approved the guidelines on December 20" was made from a review on
    December 20 and an approval without a date. Every name and value is in the article,
    so only the words beside the day show it."""
    en = q["localizations"]["en"]
    told = true_statements(q) if stated(q) else [f"{en['question']} {en['options'][q['correct_option_index']]}"]
    # The sentence that a direct question quotes is checked with its answer.
    quoted = [] if stated(q) else F.spans(q["source_evidence"])
    days = [(s, F.sentence(source, s)) for s in F.spans(source) if isinstance(s.value, F.Date) and s.value.day]
    for text in told:
        for v in F.spans(text):
            if not isinstance(v.value, F.Date) or not v.value.day or any(F.same(s.value, v.value) for s in quoted):
                continue
            there = [sentence for s, sentence in days if F.same(s.value, v.value)]
            words = _event(text)
            if words and there and not any(words & _event(s) for s in there):
                return text
    return ""


def expected(q, stated):
    """The marks of an examiner who agrees with the key."""
    en, index = q["localizations"]["en"], q["correct_option_index"]
    if not stated(q):
        return ["true" if i == index else "false" for i in range(4)]
    count = len(statements(en["question"]))
    truth = chosen(en["options"][index], count)
    return ["true" if n in truth else "false" for n in range(1, count + 1)]
