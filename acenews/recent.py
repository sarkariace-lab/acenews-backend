"""What changed lately. Language models and the standing texts of news agencies still tell
it the old way, and an exam article must not. Checked on 23 December 2026 against
newsonair.gov.in, ddnews.gov.in, scconline.com, livelaw.in, prsindia.org and visionias.in.
Add a line, and a pattern below, when a law or an official series is replaced."""

import re

CHANGES = """
Changes that older material misses. The left side is what holds today:
- Bharatiya Nyaya Sanhita, Bharatiya Nagarik Suraksha Sanhita and Bharatiya Sakshya Adhiniyam, 2023: replaced the Indian Penal Code, the Code of Criminal Procedure and the Indian Evidence Act on 1 July 2024.
- Immigration and Foreigners Act, 2025: replaced the Foreigners Act, 1946, the Passport (Entry into India) Act, 1920 and the Registration of Foreigners Act, 1939 on 1 September 2025.
- Four labour codes: replaced 29 laws such as the Factories Act, 1948, the Minimum Wages Act, 1948 and the Industrial Disputes Act, 1947 on 21 November 2025.
- SHANTI Act, 2025: replaced the Atomic Energy Act, 1962 and the Civil Liability for Nuclear Damage Act, 2010.
- Income-tax Act, 2025: replaced the Income-tax Act, 1961 on 1 April 2026.
- Indian Ports Act, 2025 and Merchant Shipping Act, 2025: replaced the Acts of 1908 and 1958 in 2026.
- VB-G RAM G Act, 2025 with 125 days of work a year: replaced MGNREGA, 2005 with 100 days on 1 July 2026.
- Telecommunications Act, 2023, Post Office Act, 2023 and Bharatiya Vayuyan Adhiniyam, 2024: replaced the Telegraph Act, 1885, the Indian Post Office Act, 1898 and the Aircraft Act, 1934.
- GST rates 5 and 18 per cent, and 40 per cent for luxury and sin goods, since 22 September 2025: before 5, 12, 18 and 28.
- Supreme Court with 38 judges including the Chief Justice since May 2026: before 34.
- Base year 2022-23 for GDP, IIP, WPI and the Index of Core Industries, and 2024 for CPI, since 2026: before 2011-12 and 2012.
- Index of Core Industries with nine industries, iron ore included, since July 2026: eight industries and a weight of 40.27 per cent in the IIP describe the old series.
- ASEAN with 11 members since Timor-Leste joined in October 2025, the euro area with 21 since Bulgaria joined in January 2026, OPEC without the UAE since May 2026."""

_OLD = re.compile(
    r"(?<!Immigration and )\bForeigners Act\b(?!,? 2025)|\bPassport \(Entry into India\) Act"
    r"|\bIndian Penal Code\b|\bCode of Criminal Procedure\b|\bIndian Evidence Act\b"
    r"|\bIncome[- ]Tax Act,?(?: of)? 1961\b"
    r"|\b(?:Factories|Minimum Wages|Payment of (?:Wages|Bonus|Gratuity)|Equal Remuneration|Industrial Disputes"
    r"|Trade Unions|Contract Labour(?: \([^)]*\))?|Employees['’]? (?:State Insurance|Provident Funds?[\w ]*)|Maternity Benefit) Act\b"
    r"|\bAtomic Energy Act\b|\bCivil Liability for Nuclear Damage Act\b"
    r"|\bIndian Ports Act,?(?: of)? 1908\b|\bMerchant Shipping Act,?(?: of)? 1958\b"
    r"|\bMGNREGA\b|\bNREGA\b|\bNational Rural Employment Guarantee\b"
    r"|\b(?:Indian )?Telegraph Act\b|\bIndian Post Office Act\b|\bAircraft Act\b"
    r"|\bbase year\b[^.]{0,80}\b(?:2004|2011|2012)\b|\b(?:2004-05|2011-(?:20)?12|2012) (?:as )?(?:the |its )?base\b"
    r"|\b(?:eight|8) core (?:industr|sector|infrastructure)|\b40\.27\b"
    r"|\b(?:four|4) (?:main |tax )*(?:slabs|rates)\b[^.]{0,60}\bGST\b|\bGST\b[^.]{0,60}\b(?:four|4) (?:main |tax )*(?:slabs|rates)\b"
    r"|\bASEAN\b[^.]{0,40}\b(?:ten|10) member",
    re.I,
)
_TOLD = re.compile(
    r"\b(?:replac|repeal|supersed|subsum|former|earlier|previous|old|until|till|before|erstwhile|then)\w*\b", re.I
)
# Values that grow or change from year to year are no static knowledge.
_MOVING = re.compile(
    r"\b(?:currently|at present|as of (?:now|today|\w+ ?\d{4}|\d{4})|the (?:current|present|incumbent|latest))\b"
    r"|\b\d+ (?:Ramsar|tiger reserves|national parks|wildlife sanctuaries|world heritage)\b",
    re.I,
)


def outdated(text):
    """True if the text gives a replaced law, series or number as if it still held."""
    return any(
        _OLD.search(s) and not _TOLD.search(s) for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
    )


def moving(text):
    return bool(_MOVING.search(text))


_CORE = re.compile(r"\bcore (?:sector|industr|infrastructure)", re.I)
_EIGHT = re.compile(
    r"\b(?:eight|8) (?=(?:(?:key|major|core|crucial|infrastructure|industrial) ){1,4}(?:industries|sectors)\b)", re.I
)


def current(text):
    """The monthly report on the core sector still ends with a sentence about the eight
    industries of the old series. Its weight is dropped and the count left out."""
    if not _CORE.search(text):
        return text
    text = " ".join(
        s for s in re.split(r"(?<=[.!?])[ \t]+(?=[A-Z])", text) if not ("40.27" in s and _CORE.search(s))
    )
    return _EIGHT.sub("", text)


_ONES = (
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen"
).split()
_WORDS = {w: i for i, w in enumerate(_ONES, 1)}
_WORDS.update({w: i * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)})
_SCALES = {"crore": 10**7, "lakh": 10**5, "thousand": 10**3, "hundred": 100}
_COUNT = rf"(?:{'|'.join(_WORDS)}|\d{{1,3}})"
_SPOKEN = re.compile(
    rf"(?<![\w.,-]){_COUNT}(?: (?:{'|'.join(_SCALES)}) {_COUNT})+(?: (?:lakh|thousand|hundred))?(?![\w,-]|\.\d)(?P<crore> crore\b)?",
    re.I,
)


def _grouped(n):
    """1234567 as 12,34,567."""
    head, tail = divmod(n, 1000)
    if not head:
        return str(n)
    parts = [f"{tail:03d}"]
    while head >= 100:
        head, two = divmod(head, 100)
        parts.append(f"{two:02d}")
    return ",".join([str(head), *reversed(parts)])


def spoken(text):
    """Akashvani writes numbers as they are read out: "one lakh 57 thousand crore rupees".
    In print, and for our own number checks, this is 1.57 lakh crore."""

    def written(m):
        total = last = 0
        limit = 10**9
        for token in m.group().lower().removesuffix(" crore" if m["crore"] else "").split():
            scale = _SCALES.get(token)
            if scale:
                if scale >= limit:
                    return m.group()
                total, last, limit = total + last * scale, 0, scale
            else:
                last = _WORDS.get(token) or int(token)
                if last >= limit:
                    return m.group()
        total += last
        crore = m["crore"] or ""
        if total >= 10**7 and not crore and total % 10**5 == 0:
            return f"{total / 10**7:g} crore"
        if total >= 10**5 and total % 1000 == 0:
            return f"{total / 10**5:g} lakh{crore}"
        return _grouped(total) + crore

    return _SPOKEN.sub(written, text)
