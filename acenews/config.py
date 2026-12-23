"""Shared policy. ACENEWS_POLICY is a JSON object of validated deployment overrides."""

import json
import os
import re

ENV = json.loads(os.getenv("ACENEWS_POLICY", "{}"))


def setting(key, default):
    value = ENV.get(key, default)
    if not isinstance(value, type(default)):
        raise ValueError(key)
    return value


def patterns(key, items):
    return re.compile("|".join(setting(key, items)), re.I)


SIMILARITY = setting("headline_similarity", 70)
SENTENCE_SIMILARITY = setting("sentence_similarity",0.72)
SENTENCE_EDITS = setting("sentence_edits",3)
SENTENCE_WORDS = setting("sentence_words",7)
OVERLAP = setting("fourgram_fraction", 0.15)
# The body explains the same event at length; allow more shared phrasing there.
CONTENT_OVERLAP = max(OVERLAP, setting("content_overlap", 0.25))
REPEAT = setting("section_overlap", 0.60)
DUPLICATE = setting("duplicate_similarity", 84)
# Two sections of one article count as repeats only when nearly identical.
SECTION_DUPLICATE = setting("section_duplicate", 93)
EXAM = setting("exam_threshold", 40)
# Exams each reader topic serves, in the quiz's exam-tag vocabulary.
TARGET_EXAMS = setting(
    "target_exams",
    {
        "polity": ["UPSC", "STATE_PSC", "SSC_CGL"],
        "schemes": ["UPSC", "STATE_PSC", "BANKING_IBPS"],
        "economy": ["UPSC", "BANKING_IBPS", "SSC_CGL"],
        "international": ["UPSC", "SSC_CGL", "STATE_PSC"],
        "science": ["UPSC", "SSC_CGL", "RAILWAYS"],
        "environment": ["UPSC", "STATE_PSC", "SSC_CGL"],
        "defence": ["UPSC", "SSC_CGL", "STATE_PSC"],
        "awards": ["SSC_CGL", "SSC_CHSL", "BANKING_IBPS", "RAILWAYS"],
        "sports": ["SSC_CGL", "SSC_CHSL", "RAILWAYS"],
    },
)
DEFAULT_EXAMS = ["UPSC", "SSC_CGL", "STATE_PSC"]
SECTION_BONUS = setting("section_bonus", 15)
HERO = setting("hero_threshold", 70)
# Minimum reader score to write and publish a story (0-100). HERO stays the bar
# for the featured card.
READER_MIN = setting("reader_threshold", 55)
ATTEMPTS = min(3, setting("attempts", 3))
# English study edit passes (first edit + repairs). A pass that leaves the same
# problems is the last one. In the run of 22 December four of seven rejected articles
# had only a new, small problem after the second pass.
EDIT_ROUNDS = max(1, min(3, setting("edit_rounds", 3)))
TITLE = min(90, setting("title_length", 90))
CARD = min(70, setting("card_length", 70))
MIN_BODY_WORDS = max(90, setting("min_body_words", 90))
# Minimum spare room between MIN_BODY_WORDS and the 75%-of-source body cap. With 40 a
# report needed 174 words, and all three open ones on the new head of BSNL had 158 to 163.
BODY_MARGIN = max(0, setting("body_margin", 25))
# The fewest words with which a short report can be the second source of another one.
SHORT_REPORT = max(35, setting("short_report", 60))
SUBSCRIPTION_STREAK = max(1, setting("subscription_streak", 3))
SUBSCRIPTION_PROBE = max(2, setting("subscription_probe", 4))
MIN_WORDS = setting("source_words", 15)
MIN_BRIEF = setting("brief_min", 8)
MAX_BRIEF = min(45, setting("brief_max", 45))
MIN_FACTS = max(2, setting("min_facts", 2))
DELAY = max(2, setting("host_delay", 2))
REPORT_LIMIT = setting("reports_per_minute", 5)
DANGLING = setting(
    "dangling",
    "in of the and to for with a an on at by from or into over as between under entire",
).split()
WALL = patterns(
    "walls",
    [
        r'isAccessibleForFree["\s:]+(?:["\s]*)false',
        r"upgrade and unlock|subscribe to (?:continue|read)|premium stories|verify you are human|captcha challenge|sign in to read|log in to continue|free articles remaining|metered paywall",
    ],
)
# A page that is rewritten all day and mixes many events is no report of any of them.
LIVE_TITLE = re.compile(r"\bLIVE\b|\bLive\s*[:|]|\b[Ll]ive (?:[Uu]pdates?|[Bb]log|[Cc]overage)\b|\b[Aa]s it happened\b")
LIVE_PATH = re.compile(r"/live/|\blive-?(?:updates?|blog|coverage)\b|\bas-it-happened\b", re.I)
# Advertisements for a paid tier. On a page that declares itself free they are
# furniture, not a wall (Mint prints "Premium Stories" in every page's menu).
PROMOTION = patterns("promotions", [r"premium stories|upgrade and unlock"])
JUNK = patterns(
    "boilerplate",
    [
        r"\b(?:log[ -]?in|sign[ -]?(?:in|up)|cookies?|newsletters?|premium stories|captcha|(?:translation|content|update|summary|preparation) (?:is )?pending|pending (?:translation|update|review)|not connected|coming soon|publisher rights retained|original report|click here|read more)\b",
        # Only a website's own offers. Pension and mobile subscribers, an issue that was
        # subscribed twice, One Nation One Subscription and a rating upgrade are news.
        r"(?:^|[.!?|•:]\s*)subscri(?:be|ption)\b|\bto subscribe\s*[.!]?$|\b(?:please|must|and|or) subscribe\b"
        r"|\bsubscribe (?:now|today|here|for (?:free|more|just|full|unlimited)|to (?:our|us|continue|read|unlock|get|receive|access|(?:[\w'-]+ ){0,4}(?:channel|premium|prime|e-?paper|digital|edition)))\b"
        r"|\ban? subscriber\b(?=\s*[?.!]|\s+(?:to|of) (?:read|continue|our|us|this (?:site|paper)))|\bsubscribers?[ -]only\b|\b(?:our|paid|premium|digital|for|to) subscribers? only\b|\b(?:our|premium|digital) subscribers?\b"
        r"|\b(?:your|our|digital|premium|buy|get|renew|cancel|manage) (?:[\w-]+ )?subscriptions?\b|\bsubscription (?:plans?|required|offers?|to (?:read|continue|access|unlock))\b"
        r"|\bupgrade (?:now|and unlock|to (?:premium|prime|read|continue|unlock|our)|your (?:plan|account|browser))\b",
        r"\b(?:follow us|join our|download (?:the|our) app|on (?:whatsapp|telegram)|share this (?:story|article)|sponsored (?:post|content)|also read|stock picks?|stocks? to (?:buy|watch)|target price|investment advice)\b",
        r"^\W*advertisements?\W*$",
        r"\b(?:investors?|readers?|traders?|you) (?:should|must|can consider|are advised to)\b|\b(?:buy|sell|hold) (?:these |the )?(?:shares|stocks)\b",
        # Only placeholder phrases. Bare लंबित ("pending") and सदस्यता
        # ("membership", e.g. NATO membership) are ordinary news Hindi.
        r"https?://|www\.|<[^>]*>|सदस्यता (?:लें|लीजिए|खरीदें)|लॉग इन|जल्द आ रहा|अनुवाद लंबित",
    ],
)
FILLER = patterns(
    "filler",
    [
        r"it highlights the|aspirants should remember|common prelims theme|note the article.? act or constitutional body|^note the |important for exams|prelims\. note|this (?:news|article|story) (?:shows|highlights)"
    ],
)
LOW = patterns(
    "low_value",
    [
        r"\b(?:pass(?:ed|ing)? (?:rate|percentage)|college results?|school results?|local (?:crime|event|fair)|theft|murder|robbery|arrests?|arrested|assault|burglary|road accident|kidnapping|rape|stabbed|gossip|bail plea|divorce case|birthday party)\b",
        r"(?:college|school|mbbs|students?).{0,140}\b(?:pass\w*|results?)\b",
        r"\b\d+ (?:of|out of) \d+.{0,35}passed",
    ],
)
THEMES = setting(
    "themes",
    {
        "polity": r"constitution\w*|polity|supreme court|parliament\w*|article \d+|election commission|lok sabha|rajya sabha",
        "economy": r"econom\w*|budget|rbi|reserve bank|monetary policy|repo rate|gdp|inflation|nifty|sensex|stock market|sebi|indices|index",
        "schemes": r"scheme\w*|yojana|ministr\w*|appointment\w*|appointed|cabinet",
        "awards": r"award\w*|nobel|padma|international day|national day|world \w+ day",
        "international": r"summit\w*|treat(?:y|ies)|bilateral|international relations|g20|brics|united nations|un security council|security council|peacekeeping|ceasefire|peace talks|peace agreement|international court of justice|european union|nato|asean|diploma(?:cy|tic)",
        "science": r"science|scientific|scientists?|researchers?|technolog\w*|satellite\w*|space|isro|nasa|lunar|quantum|artificial intelligence|genome|biolog\w*|astronom\w*|telescope\w*|exoplanet\w*|spacecraft|asteroid\w*|neuroscience|semiconductor\w*|superconductor\w*|dark matter|gravitational waves|solar system|fossil\w*|archaeolog\w*",
        "environment": r"environment\w*|climate|emissions|biodiversity|conservation|wetlands?|water quality|global \w+ report",
        "defence": r"defen[cs]e|missile\w*|military|drdo|naval",
        "sports": r"olympic\w*|paralympic\w*|world cup|world championship\w*|asian games|commonwealth games|grand slam",
    },
)
HOOK = patterns(
    "hook",
    [
        r"\b(?:article \d+\w*|act|scheme|yojana|ministry|index|summit|award|appointment|appointed|commission|university|bank|court|parliament|council|agency|institute|academy|rbi|isro|sebi|drdo|nasa|united nations|g20|brics|fund|board|authority|organisation|organization)\b"
    ],
)
BASE = os.getenv(
    "ACENEWS_IMAGE_API_BASE",
    os.getenv(
        "IMAGE_BACKEND_BASE_URL",
        os.getenv(
            "IMAGE_PUBLIC_BASE_URL", "https://acenews-image-backend.onrender.com"
        ),
    ),
).rstrip("/")
ALLOWED = set(setting("allowed_media", ["pexels", "curated", "generated"])) & {
    "pexels",
    "curated",
    "generated",
}
if "generated" not in ALLOWED:
    raise ValueError("generated fallback required")
REUSE = min(2, setting("reuse", 2))
DAYS = max(7, setting("reuse_days", 7))
PEOPLE = patterns(
    "people",
    [
        r"\b(?:m[ae]n|wom[ae]n|persons?|people|students?|crowds?|portraits?|faces?|child(?:ren)?|boys?|girls?|teams?|groups?|humans?|soldiers?|players?|athletes?|workers?|lad(?:y|ies)|couple|family|bab(?:y|ies)|model|tourists?|audience|politicians?|hands?|silhouettes?)\b"
    ],
)
FOREIGN = patterns(
    "foreign",
    [
        r"\b(?:budapest|hungary|hungarian|london|washington|capitol|big ben|white house|paris|france|berlin|new york|manhattan|usa|america\w*|england|british|eiffel|westminster|rome|italy|moscow|beijing|dubai|tokyo|sydney|canada|istanbul|vienna|ottawa|europe\w*|brussels|china|russia|pakistan)\b"
    ],
)
QUERIES = setting(
    "queries",
    {
        "polity": ["indian flag", "law books"],
        "economy": ["rupee coins", "market chart"],
        "science": ["laboratory microscope", "molecule structure"],
        "environment": ["forest canopy", "wetland lake"],
        "defence": ["radar antenna", "aircraft sky"],
        "international": ["world globe", "world map"],
        "sports": ["empty stadium", "running track"],
        "awards": ["gold trophy", "medal ribbon"],
        "schemes": ["solar panels", "agriculture fields"],
        "regional": ["india landscape", "rice fields"],
        "general": ["newspaper texture", "paper texture"],
        "history": ["ancient manuscript", "heritage fort"],
        "geography": ["river valley", "mountain landscape"],
        "space": ["galaxy nebula", "telescope sky"],
        "technology": ["circuit board", "computer chip"],
        "biology": ["microscope cells", "dna helix"],
    },
)
COLORS = setting(
    "colors",
    [
        "123a50",
        "235447",
        "433665",
        "883e30",
        "295381",
        "60482c",
        "21585e",
        "7e3657",
        "433985",
        "275047",
        "243457",
        "5e4038",
        "245673",
        "282457",
        "254163",
        "3b5e43",
    ],
)
ALIASES = {
    "national": "regional",
    "india": "regional",
    "state": "regional",
    "state/regional": "regional",
    "world": "international",
}

SCIENCE_SOURCES = setting(
    "science_sources",
    {
        "Wikipedia": "https://en.wikipedia.org",
        "PIB": "https://pib.gov.in",
        "The Hindu Science": "https://www.thehindu.com",
        "Down To Earth": "https://www.downtoearth.org.in",
        "NASA": "https://www.nasa.gov",
        "ScienceDaily": "https://www.sciencedaily.com",
        "Phys.org": "https://phys.org",
        "The Hindu National": "https://www.thehindu.com",
        "The Hindu Economy": "https://www.thehindu.com",
        "The Hindu Environment": "https://www.thehindu.com",
        "The Hindu History & Culture": "https://www.thehindu.com",
        "Indian Express Explained": "https://indianexpress.com",
        "Mongabay India": "https://india.mongabay.com",
        "LiveMint Economy": "https://www.livemint.com",
        "ScienceDaily Earth & Climate": "https://www.sciencedaily.com",
        "ScienceDaily Space": "https://www.sciencedaily.com",
    },
)
