import requests
import feedparser
import re
import html
import time
import json
import os
import hashlib
import random

from bs4 import BeautifulSoup
from datetime import datetime
from urllib.parse import urlparse

import firebase_admin
from firebase_admin import credentials
from firebase_admin import firestore


# ============================================================
# FIREBASE CONFIGURATION
# ============================================================

# Firebase service-account JSON file.
#
# Keep this file PRIVATE.
#
# Put the JSON file in the same folder as this Python file.
#
FIREBASE_SERVICE_ACCOUNT_FILE = "firebase-service-account.json"


# Firestore collection.
#
# Firestore does NOT need you to manually create this collection.
# This Python code will create it automatically when data is written.
#
FIRESTORE_COLLECTION = "current_affairs"


# SarkariAce public image backend.
# Override with an environment variable if the Render URL changes.

IMAGE_BACKEND_BASE_URL = os.getenv(
    "IMAGE_BACKEND_BASE_URL",
    "https://acenews-image-backend.onrender.com"
).rstrip("/")



# ============================================================
# DEEP EXPLANATION / QUALITY CONFIGURATION
# ============================================================

# Optional but strongly recommended.
# Keep this only in an environment variable / GitHub secret.
GEMINI_API_KEY = os.getenv(
    "GEMINI_API_KEY",
    ""
).strip()

# Keep the same production fallback strategy used by GeminiHelper.java.
#
# Order:
# 1. gemini-3.6-flash
# 2. gemini-3.5-flash
# 3. gemini-3.5-flash-lite
#
# Each name can still be overridden from the environment without changing code.
GEMINI_MODELS = [

    os.getenv(
        "GEMINI_PRIMARY_MODEL",
        "gemini-3.6-flash"
    ).strip(),

    os.getenv(
        "GEMINI_FALLBACK_MODEL_1",
        "gemini-3.5-flash"
    ).strip(),

    os.getenv(
        "GEMINI_FALLBACK_MODEL_2",
        "gemini-3.5-flash-lite"
    ).strip(),
]


def configured_int(name, default, minimum, maximum):
    """Read bounded operational limits without claiming provider quota values."""
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return max(minimum, min(maximum, value))


def configured_float(name, default, minimum, maximum):
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return max(minimum, min(maximum, value))


# These are conservative per-run safeguards. Operators set values from the
# actual Google AI project; they are deliberately not asserted as free-tier RPM
# or daily-quota facts.
GEMINI_MAX_ATTEMPTS_PER_MODEL = configured_int(
    'ACENEWS_GEMINI_MAX_ATTEMPTS_PER_MODEL', 2, 1, 3)
GEMINI_MAX_REQUESTS_PER_RUN = configured_int(
    'ACENEWS_GEMINI_MAX_REQUESTS_PER_RUN', 12, 1, 500)
GEMINI_MAX_INPUT_TOKENS_PER_RUN = configured_int(
    'ACENEWS_GEMINI_MAX_INPUT_TOKENS_PER_RUN', 48000, 1000, 1_000_000)
GEMINI_INITIAL_RETRY_DELAY_SECONDS = configured_float(
    'ACENEWS_GEMINI_INITIAL_RETRY_DELAY_SECONDS', 1.0, 0.1, 30.0)
GEMINI_MAX_RETRY_AFTER_SECONDS = configured_float(
    'ACENEWS_GEMINI_MAX_RETRY_AFTER_SECONDS', 30.0, 0.0, 300.0)
GEMINI_MIN_REQUEST_INTERVAL_SECONDS = configured_float(
    'ACENEWS_GEMINI_MIN_REQUEST_INTERVAL_SECONDS', 0.5, 0.0, 30.0)

GEMINI_RETRYABLE_STATUS_CODES = {
    408,
    429,
    500,
    502,
    503,
    504,
}


# ============================================================
# GEMINI CIRCUIT BREAKER
# ============================================================
#
# When a model repeatedly returns capacity / rate-limit errors,
# do not waste retries on every following article.
#
# Example:
# gemini-3.6-flash repeatedly returns 429
#     -> circuit opens
#     -> next 12 Gemini requests skip 3.6
#     -> backend directly tries the next fallback
#     -> after cooldown, 3.6 is tested again
#
GEMINI_CIRCUIT_FAILURE_THRESHOLD = configured_int(
    'ACENEWS_GEMINI_CIRCUIT_FAILURE_THRESHOLD', 1, 1, 5)
GEMINI_CIRCUIT_SKIP_CALLS = configured_int(
    'ACENEWS_GEMINI_CIRCUIT_SKIP_CALLS', 12, 1, 100)

GEMINI_CIRCUIT_STATE = {}
GEMINI_REQUEST_STATE = {}
GEMINI_GLOBAL_CIRCUIT = {}

DEEP_AI_ENABLED = (
    os.getenv(
        "DEEP_AI_ENABLED",
        "true"
    ).strip().lower()
    in {
        "1",
        "true",
        "yes",
        "on",
    }
)

MIN_SOURCE_MATERIAL_CHARS = 500
MIN_DEEP_CONTENT_CHARS = 650
MAX_DEEP_CONTENT_CHARS = 4800
FINAL_QUALITY_MIN_SCORE = 58


# ============================================================
# CATEGORY-AWARE PRE-QUALITY THRESHOLDS
# ============================================================
#
# We intentionally use different thresholds before the expensive
# article-page + Gemini stage.
#
# Economy / Sports / International stories were previously being
# removed too early because they often contain fewer of the generic
# National/Science keywords used by the old scorer.
#
CATEGORY_PRE_RELEVANCE_MIN = {
    "National": 22,
    "Economy": 16,
    "International": 18,
    "Science": 20,
    "Sports": 12,
}


# ============================================================
# FINAL 50-STORY EDITION TARGET
# ============================================================

CATEGORY_TARGETS = {
    "National": 18,
    "Economy": 9,
    "Science": 9,
    "International": 8,
    "Sports": 6,
}


# Normal balanced-overflow limits.
CATEGORY_MAXIMUMS = {
    "National": 22,
    "Economy": 12,
    "Science": 12,
    "International": 10,
    "Sports": 8,
}


# If a category does not have enough strong stories on a particular day,
# we allow other categories to fill the edition rather than publishing
# weak local news or stopping below 50.
ABSOLUTE_CATEGORY_MAXIMUMS = {
    "National": 30,
    "Economy": 16,
    "Science": 18,
    "International": 16,
    "Sports": 12,
}


# ============================================================
# BALANCED CANDIDATE ENGINE
# ============================================================
#
# Selection happens from the complete deduplicated article set BEFORE
# one high-priority source can consume the entire global candidate pool.
#
CATEGORY_CANDIDATE_TARGETS = {
    "National": 75,
    "Economy": 50,
    "International": 45,
    "Science": 45,
    "Sports": 35,
}

CATEGORY_PROCESSING_LIMITS = {
    "National": 48,
    "Economy": 36,
    "International": 32,
    "Science": 32,
    "Sports": 26,
}

CATEGORY_CANDIDATE_SOURCE_CAPS = {
    "National": 32,
    "Economy": 24,
    "International": 20,
    "Science": 26,
    "Sports": 24,
}

EMERGENCY_FILL_MIN_QUALITY = FINAL_QUALITY_MIN_SCORE

SOURCE_FINAL_CAPS = {
    "The Hindu": 14,
    "Indian Express": 12,
    "Science Daily": 10,
    "Business Standard": 8,
    "Economic Times": 8,
    "NDTV": 7,
    "Times of India": 7,
    "BBC World": 7,
    "Al Jazeera": 7,
    "ESPN": 6,
    "Google News - India": 0,
    "Google News - World": 0,
}

CATEGORY_ORDER = [
    "National",
    "Economy",
    "International",
    "Science",
    "Sports",
]


# ============================================================
# INITIALIZE FIREBASE
# ============================================================

def initialize_firebase():
    from firebase_auth import initialize
    return initialize()


# ============================================================
# CONFIGURATION
# ============================================================

# FINAL NUMBER OF ARTICLES
MAX_ARTICLES = int(os.getenv("ACENEWS_MAX_ARTICLES", "50"))
if not 1 <= MAX_ARTICLES <= 50:
    raise ValueError("ACENEWS_MAX_ARTICLES must be between 1 and 50")


# Maximum size of the balanced candidate pool.
# The selector still uses category quotas, so this does NOT mean
# 280 Gemini calls will always happen.
CANDIDATE_POOL = 280


# News older than this will be ignored
MAX_AGE_DAYS = 3
EXISTING_DB = None
PIPELINE_READS = 0


# Request timeout
REQUEST_TIMEOUT = 15


# Delay between RSS sources
SOURCE_DELAY = 1


# Delay between article-page requests
ARTICLE_DELAY = 0.15


USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/140.0.0.0 Safari/537.36"
)


HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept-Language": "en-IN,en;q=0.9",
    "Accept": (
        "text/html,application/xhtml+xml,"
        "application/xml;q=0.9,*/*;q=0.8"
    )
}


# ============================================================
# SOURCE PRIORITY
#
# Higher number = higher priority
#
# 1. The Hindu
# 2. Indian Express
# 3. Science Daily
# 4. Other serious sources
# ============================================================

SOURCE_PRIORITY = {

    "The Hindu": 100,

    "Indian Express": 95,

    "Science Daily": 90,

    "Google News - India": 80,

    "NDTV": 72,

    "Times of India": 65,

    "Business Standard": 65,

    "Google News - World": 55,

    "BBC World": 50,

    "Al Jazeera": 48,

    "Economic Times": 60,

    "ESPN": 35,
}


# ============================================================
# MULTIPLE NEWS SOURCES
# ============================================================

RSS_SOURCES = [

    # --------------------------------------------------------
    # NATIONAL / INDIA
    # HIGHEST PRIORITY
    # --------------------------------------------------------

    (
        "The Hindu",
        "https://www.thehindu.com/news/national/feeder/default.rss"
    ),

    (
        "Indian Express",
        "https://indianexpress.com/section/india/feed/"
    ),

    (
        "Google News - India",
        "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en"
    ),

    (
        "NDTV",
        "https://feeds.feedburner.com/ndtvnews-india-news"
    ),

    (
        "Times of India",
        "https://timesofindia.indiatimes.com/rssfeeds/-2128936835.cms"
    ),

    (
        "Business Standard",
        "https://www.business-standard.com/rss/latest.rss"
    ),


    # --------------------------------------------------------
    # SCIENCE / TECHNOLOGY
    # HIGH PRIORITY
    # --------------------------------------------------------

    (
        "Science Daily",
        "https://www.sciencedaily.com/rss/top/science.xml"
    ),


    # --------------------------------------------------------
    # INTERNATIONAL
    # SECONDARY
    # --------------------------------------------------------

    (
        "Google News - World",
        "https://news.google.com/rss/headlines/section/topic/WORLD"
        "?hl=en-IN&gl=IN&ceid=IN:en"
    ),

    (
        "BBC World",
        "https://feeds.bbci.co.uk/news/world/rss.xml"
    ),

    (
        "Al Jazeera",
        "https://www.aljazeera.com/xml/rss/all.xml"
    ),


    # --------------------------------------------------------
    # ECONOMY
    # SECONDARY
    # --------------------------------------------------------

    (
        "Economic Times",
        "https://economictimes.indiatimes.com/rssfeedsdefault.cms"
    ),


    # --------------------------------------------------------
    # SPORTS
    # LOWER PRIORITY
    # --------------------------------------------------------

    (
        "ESPN",
        "https://www.espn.com/espn/rss/news"
    ),
]


# ============================================================
# SESSION
# ============================================================

session = requests.Session()

session.headers.update(
    HEADERS
)


# ============================================================
# CLEAN TEXT
# ============================================================

def clean_text(text):

    if not text:
        return ""

    text = html.unescape(
        str(text)
    )

    text = BeautifulSoup(
        text,
        "html.parser"
    ).get_text(
        " ",
        strip=True
    )

    text = re.sub(
        r"\s+",
        " ",
        text
    )

    return text.strip()


# ============================================================
# NORMALIZE TITLE
# ============================================================

def normalize_title(title):

    title = clean_text(
        title
    )

    title = re.sub(
        r"\s*[-|]\s*"
        r"(NDTV|The Hindu|BBC|CNN|Reuters|ESPN|Science Daily|"
        r"Indian Express|Times of India|Hindustan Times)"
        r".*?$",
        "",
        title,
        flags=re.I
    )

    title = re.sub(
        r"[^a-zA-Z0-9\s]",
        " ",
        title
    )

    title = re.sub(
        r"\s+",
        " ",
        title
    )

    return title.strip().lower()


# ============================================================
# DOMAIN
# ============================================================

def get_domain(url):

    try:

        domain = urlparse(
            url
        ).netloc.lower()

        domain = domain.replace(
            "www.",
            ""
        )

        return domain

    except Exception:

        return ""


# ============================================================
# DATE PARSER
# ============================================================

def parse_date(date_string):

    if not date_string:
        return datetime.now()

    try:

        parsed = feedparser._parse_date(
            date_string
        )

        if parsed:

            return datetime(
                parsed.tm_year,
                parsed.tm_mon,
                parsed.tm_mday,
                parsed.tm_hour,
                parsed.tm_min,
                parsed.tm_sec
            )

    except Exception:
        pass

    return datetime.now()


# ============================================================
# FETCH RSS SOURCE
# ============================================================

def fetch_rss_source(
    source_name,
    rss_url
):

    print()
    print("=" * 80)
    print("SOURCE:", source_name)
    print("=" * 80)

    try:

        response = session.get(
            rss_url,
            timeout=REQUEST_TIMEOUT
        )

        print(
            "Status:",
            response.status_code
        )

        if response.status_code != 200:

            print(
                "Source failed - continuing..."
            )

            return []

        feed = feedparser.parse(
            response.content
        )

        if not feed.entries:

            print(
                "No RSS articles found."
            )

            return []

        articles = []

        for entry in feed.entries:

            title = clean_text(
                entry.get(
                    "title",
                    ""
                )
            )

            link = entry.get(
                "link",
                ""
            )

            if not title or not link:
                continue

            published = (
                entry.get(
                    "published",
                    ""
                )
                or entry.get(
                    "updated",
                    ""
                )
                or entry.get(
                    "created",
                    ""
                )
            )

            summary = clean_text(
                entry.get(
                    "summary",
                    ""
                )
            )

            published_date = parse_date(
                published
            )

            # ------------------------------------------------
            # AGE FILTER
            # ------------------------------------------------

            now = datetime.now()

            age_seconds = (
                now - published_date
            ).total_seconds()

            age_days = age_seconds / 86400

            if age_days < -1:
                age_days = 0

            if age_days > MAX_AGE_DAYS:
                continue

            articles.append(
                {
                    "title": title,
                    "link": link,
                    "date": published,
                    "datetime": published_date,
                    "source": source_name,
                    "rss_summary": summary,
                }
            )

        print(
            "Useful RSS articles:",
            len(articles)
        )

        return articles

    except Exception as e:

        print(
            "RSS error:",
            e
        )

        return []


# ============================================================
# FETCH ARTICLE PAGE
# ============================================================

def fetch_article_page(url):

    try:

        response = session.get(
            url,
            timeout=REQUEST_TIMEOUT
        )

        if response.status_code != 200:
            return None

        return BeautifulSoup(
            response.text,
            "html.parser"
        )

    except Exception:

        return None


# ============================================================
# META DESCRIPTION
# ============================================================

def get_meta_description(soup):

    if soup is None:
        return ""

    meta = soup.find(
        "meta",
        attrs={
            "name": "description"
        }
    )

    if meta:

        description = clean_text(
            meta.get(
                "content",
                ""
            )
        )

        if len(description) >= 40:
            return description

    meta = soup.find(
        "meta",
        attrs={
            "property": "og:description"
        }
    )

    if meta:

        description = clean_text(
            meta.get(
                "content",
                ""
            )
        )

        if len(description) >= 40:
            return description

    meta = soup.find(
        "meta",
        attrs={
            "name": "twitter:description"
        }
    )

    if meta:

        description = clean_text(
            meta.get(
                "content",
                ""
            )
        )

        if len(description) >= 40:
            return description

    return ""


# ============================================================
# JSON-LD DESCRIPTION
# ============================================================

def get_json_ld_description(soup):

    if soup is None:
        return ""

    scripts = soup.find_all(
        "script",
        attrs={
            "type": "application/ld+json"
        }
    )

    for script in scripts:

        try:

            raw_text = (
                script.string
                or script.get_text()
            )

            if not raw_text:
                continue

            data = json.loads(
                raw_text
            )

            possible_data = []

            if isinstance(data, dict):

                possible_data.append(
                    data
                )

                if isinstance(
                    data.get("@graph"),
                    list
                ):

                    possible_data.extend(
                        data["@graph"]
                    )

            elif isinstance(data, list):

                possible_data.extend(
                    data
                )

            for item in possible_data:

                if not isinstance(
                    item,
                    dict
                ):
                    continue

                description = (
                    item.get(
                        "description"
                    )
                    or item.get(
                        "articleBody"
                    )
                    or ""
                )

                description = clean_text(
                    description
                )

                if len(description) >= 40:
                    return description

        except Exception:
            continue

    return ""


# ============================================================
# EXTRACT ARTICLE BODY
# ============================================================

def get_article_body(soup):

    if soup is None:
        return ""

    selectors = [

        "article",

        "[itemprop='articleBody']",

        ".article-body",

        ".articleBody",

        ".story-body",

        ".story__content",

        ".story-content",

        ".article-content",

        ".article__content",

        ".entry-content",

        ".post-content",

        ".content-area",

        ".story-detail",

        ".article-detail",
    ]

    ignored_phrases = [

        "subscribe",

        "follow us",

        "download our app",

        "read more",

        "advertisement",

        "cookie",

        "terms and conditions",

        "privacy policy",

        "sign up",

        "newsletter",

        "related stories",

        "also read",
    ]

    for selector in selectors:

        containers = soup.select(
            selector
        )

        for container in containers:

            paragraphs = container.find_all(
                "p"
            )

            text_parts = []

            for paragraph in paragraphs:

                text = clean_text(
                    paragraph.get_text(
                        " ",
                        strip=True
                    )
                )

                if len(text) < 50:
                    continue

                lower_text = text.lower()

                if any(
                    phrase in lower_text
                    for phrase in ignored_phrases
                ):
                    continue

                text_parts.append(
                    text
                )

                if len(text_parts) >= 8:
                    break

            if text_parts:

                return " ".join(
                    text_parts
                )

    # Generic paragraph fallback

    paragraphs = soup.find_all(
        "p"
    )

    text_parts = []

    for paragraph in paragraphs:

        text = clean_text(
            paragraph.get_text(
                " ",
                strip=True
            )
        )

        if len(text) < 60:
            continue

        lower = text.lower()

        if any(
            phrase in lower
            for phrase in ignored_phrases
        ):
            continue

        text_parts.append(
            text
        )

        if len(text_parts) >= 10:
            break

    return " ".join(
        text_parts
    )


# ============================================================
# MAKE SHORT BRIEF
# ============================================================

def make_short_brief(text):

    text = clean_text(
        text
    )

    if not text:
        return ""

    prefixes = [

        "read more:",

        "advertisement:",

        "latest news:",

        "breaking news:",
    ]

    lower_text = text.lower()

    for prefix in prefixes:

        if lower_text.startswith(
            prefix
        ):

            text = text[
                len(prefix):
            ].strip()

            break

    if len(text) > 900:

        text = text[:900]

        if " " in text:

            text = text.rsplit(
                " ",
                1
            )[0]

    sentences = re.split(
        r"(?<=[.!?])\s+",
        text
    )

    cleaned_sentences = []

    ignored_phrases = [

        "subscribe",

        "follow us",

        "download our app",

        "advertisement",

        "cookie",

        "privacy policy",

        "terms and conditions",

        "newsletter",
    ]

    for sentence in sentences:

        sentence = clean_text(
            sentence
        )

        if len(sentence) < 25:
            continue

        lower_sentence = sentence.lower()

        if any(
            phrase in lower_sentence
            for phrase in ignored_phrases
        ):
            continue

        cleaned_sentences.append(
            sentence
        )

    if len(cleaned_sentences) >= 3:

        brief = " ".join(
            cleaned_sentences[:3]
        )

    elif len(cleaned_sentences) == 2:

        brief = " ".join(
            cleaned_sentences
        )

    elif len(cleaned_sentences) == 1:

        brief = cleaned_sentences[0]

    else:

        brief = text

    if len(brief) > 650:

        brief = brief[:650]

        if " " in brief:

            brief = brief.rsplit(
                " ",
                1
            )[0]

    return brief.strip()


# ============================================================
# FALLBACK BRIEF
# ============================================================

def generate_fallback_brief(
    title,
    category="National"
):

    title = clean_text(
        title
    )

    if category == "Science":

        return (
            f"This science and technology update concerns "
            f"{title}. The development may be relevant to "
            f"competitive-exam questions on scientific research, "
            f"technology, space, environment or innovation."
        )

    if category == "Economy":

        return (
            f"This economic current-affairs update concerns "
            f"{title}. The development may be relevant to "
            f"questions on the economy, banking, finance, markets, "
            f"trade or government economic policy."
        )

    if category == "International":

        return (
            f"This international current-affairs update concerns "
            f"{title}. The development may be relevant to "
            f"questions on international relations, countries, "
            f"global organisations and world affairs."
        )

    if category == "Sports":

        return (
            f"This sports current-affairs update concerns "
            f"{title}. The story highlights a recent development "
            f"involving players, teams, competitions or sporting events."
        )

    return (
        f"This national current-affairs update concerns "
        f"{title}. The development may be relevant to "
        f"competitive-exam questions on Indian polity, governance, "
        f"society, institutions and important national developments."
    )


# ============================================================
# SCIENCE KEYWORDS
# ============================================================

SCIENCE_KEYWORDS = [

    "science",
    "scientist",
    "scientists",
    "research",
    "researcher",
    "researchers",
    "isro",
    "nasa",
    "space",
    "satellite",
    "rocket",
    "launch",
    "astronomy",
    "astronomer",
    "astronomers",
    "galaxy",
    "galaxies",
    "universe",
    "planet",
    "mars",
    "moon",
    "solar",
    "telescope",
    "quantum",
    "physics",
    "chemistry",
    "biology",
    "biotechnology",
    "genome",
    "dna",
    "gene",
    "genetic",
    "artificial intelligence",
    "ai",
    "machine learning",
    "robot",
    "robotics",
    "fusion",
    "climate",
    "carbon",
    "biodiversity",
    "species",
    "ecology",
    "environment",
    "vaccine",
    "virus",
    "bacteria",
    "microbiome",
    "cancer",
    "neuroscience",
    "brain",
    "medical research",
    "antivenom",
    "dark matter",
    "dark energy",
    "black hole",
]


# ============================================================
# SPORTS KEYWORDS
# ============================================================

SPORTS_KEYWORDS = [

    "cricket",
    "football",
    "soccer",
    "tennis",
    "hockey",
    "badminton",
    "olympic",
    "olympics",
    "asia cup",
    "world cup",
    "ipl",
    "fifa",
    "icc",
    "athlete",
    "athletes",
    "championship",
    "tournament",
    "medal",
    "match",
    "player",
    "bowler",
    "batsman",
    "batter",
    "nfl",
    "nba",
    "mlb",
    "nhl",
    "golf",
    "premier league",
    "champions league",
    "nwsl",
    "yankees",
    "49ers",
    "rams",
    "cowboys",
    "liverpool",
    "manchester united",
    "manchester city",
    "barcelona",
    "real madrid",
]


# ============================================================
# ECONOMY KEYWORDS
# ============================================================

ECONOMY_KEYWORDS = [

    "economy",
    "economic",
    "rbi",
    "reserve bank",
    "inflation",
    "gdp",
    "bank",
    "banking",
    "finance",
    "financial",
    "stock market",
    "nse",
    "bse",
    "ipo",
    "market",
    "gst",
    "tax",
    "rupee",
    "currency",
    "trade",
    "export",
    "exports",
    "import",
    "imports",
    "investment",
    "interest rate",
    "fiscal",
    "budget",
    "loan",
    "deposit",
    "business",
    "commerce",
    "sebi",
    "monetary policy",
    "repo rate",
]


# ============================================================
# INTERNATIONAL KEYWORDS
# ============================================================

INTERNATIONAL_KEYWORDS = [

    "united states",
    "usa",
    "america",
    "china",
    "russia",
    "ukraine",
    "israel",
    "iran",
    "pakistan",
    "bangladesh",
    "nepal",
    "japan",
    "europe",
    "european union",
    "united nations",
    "brics",
    "nato",
    "foreign",
    "international",
    "diplomatic",
    "diplomacy",
    "summit",
    "g20",
    "g7",
]


# ============================================================
# NATIONAL KEYWORDS
# ============================================================

NATIONAL_KEYWORDS = [

    "india",
    "indian",
    "government",
    "prime minister",
    "chief minister",
    "minister",
    "ministry",
    "parliament",
    "lok sabha",
    "rajya sabha",
    "supreme court",
    "high court",
    "election",
    "elections",
    "assembly",
    "state government",
    "central government",
    "cabinet",
    "police",
    "army",
    "air force",
    "navy",
    "railway",
    "railways",
    "upsc",
    "ssc",
    "education",
    "health ministry",
    "defence ministry",
    "home ministry",
    "law ministry",
    "judiciary",
    "constitution",
    "scheme",
    "yojana",
    "policy",
    "bill",
    "act",
    "ordinance",
    "reservation",
    "court",
]


# ============================================================
# WORD COUNT MATCHING
# ============================================================

def keyword_matches(
    text,
    keywords
):

    text = text.lower()

    matches = []

    for keyword in keywords:

        keyword = keyword.lower()

        if len(keyword) <= 3:

            pattern = (
                r"\b"
                + re.escape(keyword)
                + r"\b"
            )

            if re.search(
                pattern,
                text
            ):

                matches.append(
                    keyword
                )

        else:

            if keyword in text:

                matches.append(
                    keyword
                )

    return matches


# ============================================================
# SOURCE TYPE
# ============================================================

def source_type(
    source
):

    source_lower = source.lower()

    if source == "The Hindu":
        return "national_primary"

    if source == "Indian Express":
        return "national_primary"

    if "science daily" in source_lower:
        return "science_primary"

    if "espn" in source_lower:
        return "sports_primary"

    if "economic times" in source_lower:
        return "economy_primary"

    if (
        "google news - india" in source_lower
        or source == "NDTV"
        or source == "Times of India"
        or source == "Business Standard"
    ):
        return "india_secondary"

    if "world" in source_lower:
        return "international_secondary"

    return "secondary"


# ============================================================
# CATEGORY DETECTION — WEIGHTED / CONTEXTUAL
# ============================================================

CATEGORY_WEIGHTED_TERMS = {

    "Economy": {
        "rbi": 9,
        "reserve bank": 9,
        "monetary policy": 9,
        "repo rate": 9,
        "inflation": 8,
        "gdp": 8,
        "budget": 8,
        "fiscal": 7,
        "gst": 7,
        "sebi": 7,
        "banking": 6,
        "bank": 5,
        "tariff": 7,
        "tax": 6,
        "trade": 5,
        "export": 5,
        "imports": 5,
        "rupee": 6,
        "currency": 5,
        "stock market": 7,
        "financial": 4,
        "economy": 6,
        "economic": 5,
        "investment": 4,
        "unemployment": 6,
    },

    "International": {
        "united nations": 9,
        "un security council": 9,
        "brics": 8,
        "g20": 8,
        "g7": 8,
        "nato": 8,
        "bilateral": 7,
        "diplomatic": 7,
        "diplomacy": 7,
        "foreign minister": 7,
        "foreign affairs": 7,
        "summit": 6,
        "treaty": 7,
        "agreement": 4,
        "global south": 7,
        "philippines": 6,
        "japan": 6,
        "china": 6,
        "russia": 6,
        "ukraine": 6,
        "israel": 6,
        "iran": 6,
        "pakistan": 6,
        "bangladesh": 6,
        "nepal": 6,
        "united states": 6,
        "usa": 6,
        "european union": 7,
        "world bank": 7,
        "imf": 7,
        "who": 5,
    },

    "Sports": {
        "olympics": 9,
        "olympic": 9,
        "asian games": 9,
        "commonwealth games": 9,
        "world cup": 8,
        "cricket": 8,
        "football": 8,
        "hockey": 8,
        "badminton": 8,
        "tennis": 8,
        "chess": 8,
        "athletics": 8,
        "medal": 7,
        "championship": 7,
        "tournament": 6,
        "icc": 7,
        "fifa": 7,
        "ipl": 7,
        "player": 3,
        "match": 3,
    },

    "Science": {
        "isro": 10,
        "nasa": 10,
        "scientist": 7,
        "scientists": 7,
        "researchers": 7,
        "researcher": 7,
        "quantum": 9,
        "genome": 8,
        "genetic": 7,
        "dna": 7,
        "telescope": 8,
        "black hole": 9,
        "astronomer": 8,
        "astronomers": 8,
        "planet": 7,
        "mars": 7,
        "moon": 6,
        "satellite": 8,
        "rocket": 8,
        "orbit": 7,
        "artificial intelligence": 7,
        "machine learning": 7,
        "biotechnology": 7,
        "vaccine": 6,
        "climate": 5,
        "biodiversity": 6,
        "species": 5,
        "physics": 7,
        "chemistry": 7,
        "neuroscience": 7,
        "cancer research": 7,
    },

    "National": {
        "supreme court": 9,
        "high court": 8,
        "parliament": 9,
        "lok sabha": 9,
        "rajya sabha": 9,
        "election commission": 9,
        "constitution": 9,
        "cabinet": 8,
        "ministry": 6,
        "minister": 4,
        "government": 5,
        "policy": 5,
        "bill": 7,
        "act": 7,
        "scheme": 7,
        "yojana": 7,
        "indian railways": 7,
        "railways": 5,
        "army": 6,
        "air force": 6,
        "navy": 6,
        "education ministry": 8,
        "home ministry": 8,
        "defence ministry": 8,
        "law ministry": 8,
        "judiciary": 7,
        "national green tribunal": 8,
        "ngt": 7,
    },
}


def weighted_term_score(
    text,
    weighted_terms
):

    text = clean_text(
        text
    ).lower()

    score = 0

    for term, weight in weighted_terms.items():

        term = term.lower()

        if len(term) <= 3:

            if re.search(
                r"\b"
                + re.escape(term)
                + r"\b",
                text
            ):

                score += weight

        elif term in text:

            score += weight

    return score


def categorize_article(
    title,
    brief,
    source
):

    title_text = clean_text(
        title
    )

    brief_text = clean_text(
        brief
    )

    combined = (
        title_text
        + " "
        + brief_text
    ).lower()

    source_lower = clean_text(
        source
    ).lower()

    scores = {
        category: weighted_term_score(
            combined,
            terms
        )
        for category, terms
        in CATEGORY_WEIGHTED_TERMS.items()
    }

    if "espn" in source_lower:
        scores["Sports"] += 20

    if "science daily" in source_lower:
        scores["Science"] += 14

    if (
        source == "The Hindu"
        or source == "Indian Express"
        or source == "NDTV"
        or source == "Times of India"
    ):
        scores["National"] += 2

    if "economic times" in source_lower:
        scores["Economy"] += 12

    if "business standard" in source_lower:
        scores["Economy"] += 9

    if (
        "bbc world" in source_lower
        or "al jazeera" in source_lower
        or "google news - world" in source_lower
    ):
        scores["International"] += 9

    # "space" and "launch" are ambiguous. They become Science only when
    # genuine science/space context is present.
    if (
        " space " in (" " + combined + " ")
        or "launch" in combined
    ):

        science_context = [
            "isro",
            "nasa",
            "rocket",
            "satellite",
            "mission",
            "orbit",
            "telescope",
            "planet",
            "moon",
            "mars",
            "spacecraft",
        ]

        if any(
            term in combined
            for term in science_context
        ):
            scores["Science"] += 5

    international_context = [
        "bilateral",
        "diplomatic",
        "foreign affairs",
        "foreign minister",
        "summit",
        "brics",
        "g20",
        "global south",
        "ties",
        "relations",
        "partnership",
    ]

    if any(
        term in combined
        for term in international_context
    ):
        scores["International"] += 5

    if any(
        term in combined
        for term in [
            "rbi",
            "reserve bank",
            "inflation",
            "gdp",
            "monetary policy",
            "repo rate",
            "gst",
            "budget",
            "fiscal",
        ]
    ):
        scores["Economy"] += 8

    tie_order = {
        "Economy": 5,
        "International": 4,
        "Sports": 3,
        "Science": 2,
        "National": 1,
    }

    best_category = max(
        scores,
        key=lambda category: (
            scores[category],
            tie_order[category]
        )
    )

    if scores[best_category] <= 0:
        return "National"

    return best_category


# ============================================================
# RELEVANCE FILTER
# ============================================================

def is_relevant_article(
    title,
    brief,
    source
):

    text = (
        clean_text(title)
        + " "
        + clean_text(brief)
    ).lower()

    irrelevant_keywords = [

        "horoscope",
        "astrology",
        "recipe",
        "food recipe",
        "fashion",
        "celebrity look",
        "what to wear",
        "movie review",
        "film review",
        "box office",
        "web series",
        "tv show",
        "entertainment",
        "viral video",
        "viral photo",
        "social media trend",
        "celebrity gossip",
        "relationship advice",
        "travel guide",
        "best restaurants",
        "restaurant",
        "shopping guide",
        "product review",
        "iphone review",
        "phone review",
        "lifestyle",
        "astrology prediction",
        "daily horoscope",
        "love horoscope",
    ]

    for keyword in irrelevant_keywords:

        if keyword in text:

            return False

    if len(title.split()) < 5:
        return False

    if len(title) < 20:
        return False

    promotional_keywords = [

        "buy now",
        "discount",
        "coupon",
        "sale",
        "offer",
        "sponsored",
        "advertisement",
        "promo code",
    ]

    for keyword in promotional_keywords:

        if keyword in text:

            return False

    return True



# ============================================================
# EXAM RELEVANCE + BAD STORY REJECTION
# ============================================================

HIGH_VALUE_CURRENT_AFFAIRS_TERMS = [
    "supreme court",
    "high court",
    "parliament",
    "constitution",
    "election commission",
    "cabinet",
    "ministry",
    "government",
    "policy",
    "scheme",
    "bill",
    "act",
    "report",
    "index",
    "ranking",
    "mission",
    "agreement",
    "treaty",
    "summit",
    "brics",
    "g20",
    "united nations",
    "rbi",
    "inflation",
    "gdp",
    "budget",
    "gst",
    "sebi",
    "tariff",
    "trade",
    "isro",
    "nasa",
    "satellite",
    "quantum",
    "climate",
    "biodiversity",
    "world cup",
    "olympics",
    "asian games",
    "medal",
    "award",
    "appointment",
]

LOW_VALUE_PATTERNS = [
    "horoscope",
    "celebrity",
    "movie review",
    "box office",
    "recipe",
    "shopping",
    "restaurant",
    "viral",
    "dog heads home",
    "dog retires",
    "installation ceremony",
    "architect community",
    "commuters struggle",
    "named a new snake after",
    "cat urine",
    "guns n' roses",
    "fashion",
    "lifestyle",
]

CLICKBAIT_PATTERNS = [
    "you won't believe",
    "truly astonished",
    "shocking",
    "mind-blowing",
    "changes everything",
    "just found",
    "just named",
]

AGGREGATOR_CONTAMINATION_TERMS = [
    "google news",
    "read full coverage",
    "more stories",
    "top stories",
]


def category_source_bonus(
    source,
    category
):

    source = clean_text(
        source
    )

    if (
        category == "Sports"
        and source == "ESPN"
    ):
        return 24

    if (
        category == "Economy"
        and source == "Economic Times"
    ):
        return 18

    if (
        category == "Economy"
        and source == "Business Standard"
    ):
        return 15

    if (
        category == "International"
        and source in {
            "BBC World",
            "Al Jazeera",
        }
    ):
        return 16

    if (
        category == "Science"
        and source == "Science Daily"
    ):
        return 12

    if (
        category == "National"
        and source in {
            "The Hindu",
            "Indian Express",
        }
    ):
        return 5

    return 0


MAJOR_SPORTS_TERMS = [
    "olympic",
    "olympics",
    "asian games",
    "commonwealth games",
    "world cup",
    "world championship",
    "asian championship",
    "national games",
    "icc",
    "fifa",
    "grand slam",
    "paralympic",
    "paralympics",
    "medal",
    "world record",
    "asian record",
]


LOW_EXAM_VALUE_LOCAL_PATTERNS = [
    "district-level",
    "district level",
    "inter-school",
    "inter school",
    "school wins",
    "school bags",
    "school fest",
    "college fest",
    "installation ceremony",
    "felicitation ceremony",
    "commuters struggle",
    "local club",
    "ward-level",
    "ward level",
    "block-level",
    "block level",
    "traffic diversion",
    "road closed",
    "boating to boost tourism",
]


def exam_relevance_score(
    title,
    summary,
    source,
    category=None
):

    text = (
        clean_text(title)
        + " "
        + clean_text(summary)
    ).lower()

    if not category:

        category = categorize_article(
            title,
            summary,
            source
        )

    score = 0

    # --------------------------------------------------------
    # SOURCE BASE
    # --------------------------------------------------------

    score += min(
        18,
        max(
            0,
            int(
                SOURCE_PRIORITY.get(
                    source,
                    30
                ) / 6
            )
        )
    )

    score += category_source_bonus(
        source,
        category
    )

    # --------------------------------------------------------
    # HIGH-VALUE CURRENT-AFFAIRS SIGNALS
    # --------------------------------------------------------

    high_value_hits = sum(
        1
        for term in HIGH_VALUE_CURRENT_AFFAIRS_TERMS
        if term in text
    )

    score += min(
        36,
        high_value_hits * 6
    )

    if re.search(
        r"\b\d+(?:\.\d+)?%?\b",
        text
    ):
        score += 5

    if any(
        symbol in text
        for symbol in [
            "₹",
            "$",
            "crore",
            "million",
            "billion",
        ]
    ):
        score += 4

    if any(
        term in text
        for term in [
            "launches",
            "launched",
            "approved",
            "announces",
            "announced",
            "signs",
            "signed",
            "adopts",
            "adopted",
            "releases",
            "released",
            "appointed",
            "elected",
            "wins",
            "won",
            "discovers",
            "discovered",
            "develops",
            "developed",
        ]
    ):
        score += 4

    # --------------------------------------------------------
    # CATEGORY VALUE
    # --------------------------------------------------------

    if category in {
        "Economy",
        "International",
        "National",
    }:
        score += 6

    elif category == "Science":
        score += 4

    elif category == "Sports":

        score += 3

        major_sports_hits = sum(
            1
            for term in MAJOR_SPORTS_TERMS
            if term in text
        )

        score += min(
            28,
            major_sports_hits * 8
        )

    # --------------------------------------------------------
    # LOW-VALUE / NOISE PENALTIES
    # --------------------------------------------------------

    if source.startswith(
        "Google News"
    ):
        score -= 35

    for pattern in LOW_VALUE_PATTERNS:

        if pattern in text:
            score -= 30

    for pattern in CLICKBAIT_PATTERNS:

        if pattern in text:
            score -= 7

    for pattern in LOW_EXAM_VALUE_LOCAL_PATTERNS:

        if pattern in text:
            score -= 22

    # A local sports event should not enter merely because the word
    # "championship" appears. Major-event signals can overcome this.
    if (
        category == "Sports"
        and any(
            pattern in text
            for pattern in [
                "district-level",
                "district level",
                "inter-school",
                "inter school",
                "school",
            ]
        )
        and not any(
            term in text
            for term in MAJOR_SPORTS_TERMS
        )
    ):
        score -= 18

    return max(
        0,
        min(
            100,
            score
        )
    )


def pre_reject_article(
    article
):

    title = clean_text(
        article.get(
            "title",
            ""
        )
    )

    summary = clean_text(
        article.get(
            "rss_summary",
            ""
        )
    )

    source = clean_text(
        article.get(
            "source",
            ""
        )
    )

    if source.startswith(
        "Google News"
    ):
        return (
            True,
            "aggregator_source"
        )

    if len(title) < 20:
        return (
            True,
            "title_too_short"
        )

    if len(title) > 190:
        return (
            True,
            "title_too_long_or_aggregated"
        )

    if not is_relevant_article(
        title,
        summary,
        source
    ):
        return (
            True,
            "basic_relevance_filter"
        )

    text = (
        title
        + " "
        + summary
    ).lower()

    for pattern in LOW_VALUE_PATTERNS:

        if pattern in text:

            return (
                True,
                "low_value_story"
            )

    category = categorize_article(
        title,
        summary,
        source
    )

    score = exam_relevance_score(
        title,
        summary,
        source,
        category
    )

    minimum = CATEGORY_PRE_RELEVANCE_MIN.get(
        category,
        20
    )

    # Trusted category-specialist sources get a small pre-filter allowance.
    # The final deep-content quality gate still decides whether they publish.
    if (
        category == "Sports"
        and source == "ESPN"
    ):
        minimum = min(
            minimum,
            10
        )

    elif (
        category == "Economy"
        and source in {
            "Economic Times",
            "Business Standard",
        }
    ):
        minimum = min(
            minimum,
            13
        )

    elif (
        category == "International"
        and source in {
            "BBC World",
            "Al Jazeera",
        }
    ):
        minimum = min(
            minimum,
            15
        )

    if score < minimum:

        return (
            True,
            "low_exam_relevance"
        )

    # Hard reject clearly local/low-value stories even if another keyword
    # happened to inflate the numeric score.
    if any(
        pattern in text
        for pattern in LOW_EXAM_VALUE_LOCAL_PATTERNS
    ):

        strong_exception = any(
            term in text
            for term in (
                HIGH_VALUE_CURRENT_AFFAIRS_TERMS
                + MAJOR_SPORTS_TERMS
            )
        )

        if not strong_exception:

            return (
                True,
                "local_low_exam_value"
            )

    return (
        False,
        ""
    )


# ============================================================
# REMOVE DUPLICATES
# ============================================================

def remove_duplicates(
    articles
):

    unique = []

    seen_titles = set()

    seen_links = set()

    for article in articles:

        title_key = normalize_title(
            article["title"]
        )

        link = article[
            "link"
        ].strip()

        if not title_key:
            continue

        if title_key in seen_titles:
            continue

        if link in seen_links:
            continue

        seen_titles.add(
            title_key
        )

        seen_links.add(
            link
        )

        unique.append(
            article
        )

    # --------------------------------------------------------
    # FUZZY TITLE DUPLICATE CHECK
    # --------------------------------------------------------

    final_unique = []

    existing_word_sets = []

    for article in unique:

        title = normalize_title(
            article["title"]
        )

        words = set(
            title.split()
        )

        if len(words) < 4:

            final_unique.append(
                article
            )

            existing_word_sets.append(
                words
            )

            continue

        duplicate = False

        for existing_words in existing_word_sets:

            if not existing_words:
                continue

            common_words = (
                words
                & existing_words
            )

            similarity = (
                len(common_words)
                / max(
                    len(words),
                    len(existing_words)
                )
            )

            if similarity >= 0.82:

                duplicate = True

                break

        if duplicate:
            continue

        final_unique.append(
            article
        )

        existing_word_sets.append(
            words
        )

    return final_unique


# ============================================================
# ARTICLE PRIORITY SCORE
# ============================================================

def article_priority_score(
    article
):

    title = clean_text(
        article["title"]
    ).lower()

    summary = clean_text(
        article.get(
            "rss_summary",
            ""
        )
    ).lower()

    source = article["source"]

    article_date = article.get(
        "datetime",
        datetime.now()
    )

    score = 0

    # --------------------------------------------------------
    # SOURCE SCORE
    # --------------------------------------------------------

    score += SOURCE_PRIORITY.get(
        source,
        30
    )

    # --------------------------------------------------------
    # CATEGORY SIGNAL
    # --------------------------------------------------------

    science_matches = keyword_matches(
        title,
        SCIENCE_KEYWORDS
    )

    sports_matches = keyword_matches(
        title,
        SPORTS_KEYWORDS
    )

    economy_matches = keyword_matches(
        title,
        ECONOMY_KEYWORDS
    )

    international_matches = keyword_matches(
        title,
        INTERNATIONAL_KEYWORDS
    )

    national_matches = keyword_matches(
        title,
        NATIONAL_KEYWORDS
    )

    if science_matches:

        score += min(
            30,
            len(science_matches) * 8
        )

    if national_matches:

        score += min(
            25,
            len(national_matches) * 5
        )

    if sports_matches:

        score += min(
            10,
            len(sports_matches) * 2
        )

    if economy_matches:

        score += min(
            12,
            len(economy_matches) * 3
        )

    if international_matches:

        score += min(
            12,
            len(international_matches) * 3
        )

    # --------------------------------------------------------
    # RSS SUMMARY QUALITY
    # --------------------------------------------------------

    if len(summary) >= 100:

        score += 5

    elif len(summary) >= 50:

        score += 2

    # --------------------------------------------------------
    # RECENCY BONUS
    # --------------------------------------------------------

    try:

        age_hours = (
            datetime.now()
            - article_date
        ).total_seconds() / 3600

        if age_hours <= 6:

            score += 20

        elif age_hours <= 12:

            score += 15

        elif age_hours <= 24:

            score += 10

        elif age_hours <= 48:

            score += 5

    except Exception:
        pass

    return score


# ============================================================
# GET ARTICLE BRIEF
# ============================================================

def get_article_brief(
    url,
    title,
    rss_summary="",
    source=""
):

    initial_category = categorize_article(
        title,
        rss_summary,
        source
    )

    try:

        # ----------------------------------------------------
        # 1. RSS SUMMARY
        # ----------------------------------------------------

        rss_summary = clean_text(
            rss_summary
        )

        if (
            len(rss_summary) >= 80
            and title.lower()
            not in rss_summary.lower()
        ):

            brief = make_short_brief(
                rss_summary
            )

            if len(brief) >= 60:

                return brief

        # ----------------------------------------------------
        # 2. ARTICLE PAGE
        # ----------------------------------------------------

        response = session.get(
            url,
            timeout=REQUEST_TIMEOUT,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": (
                    "text/html,application/xhtml+xml,"
                    "application/xml;q=0.9,*/*;q=0.8"
                ),
                "Accept-Language": "en-IN,en;q=0.9"
            }
        )

        if response.status_code != 200:

            print(
                "Brief request failed:",
                response.status_code,
                title[:100]
            )

            return generate_fallback_brief(
                title,
                initial_category
            )

        soup = BeautifulSoup(
            response.text,
            "html.parser"
        )

        # ----------------------------------------------------
        # 3. META DESCRIPTION
        # ----------------------------------------------------

        description = get_meta_description(
            soup
        )

        if len(description) >= 40:

            brief = make_short_brief(
                description
            )

            if len(brief) >= 60:

                return brief

        # ----------------------------------------------------
        # 4. JSON-LD
        # ----------------------------------------------------

        json_description = (
            get_json_ld_description(
                soup
            )
        )

        if len(json_description) >= 40:

            brief = make_short_brief(
                json_description
            )

            if len(brief) >= 60:

                return brief

        # ----------------------------------------------------
        # 5. ARTICLE BODY
        # ----------------------------------------------------

        article_body = get_article_body(
            soup
        )

        if len(article_body) >= 100:

            brief = make_short_brief(
                article_body
            )

            if len(brief) >= 60:

                return brief

        # ----------------------------------------------------
        # 6. FALLBACK
        # ----------------------------------------------------

        return generate_fallback_brief(
            title,
            initial_category
        )

    except Exception as e:

        print(
            "Brief extraction error:",
            title[:100],
            "|",
            e
        )

        return generate_fallback_brief(
            title,
            initial_category
        )



# ============================================================
# SOURCE MATERIAL FOR DEEP EXPLANATION
# ============================================================

def get_magazine_content(
    url,
    brief
):
    """
    Extracts a compact but information-rich source block.
    This block is used as grounding material for the deep explanation.
    """

    try:

        response = session.get(
            url,
            timeout=REQUEST_TIMEOUT,
            headers=HEADERS
        )

        if response.status_code != 200:
            return clean_text(brief)

        soup = BeautifulSoup(
            response.text,
            "html.parser"
        )

        article_body = clean_text(
            get_article_body(
                soup
            )
        )

        if len(article_body) < 160:
            return clean_text(brief)

        sentences = re.split(
            r"(?<=[.!?])\s+",
            article_body
        )

        selected = []

        for sentence in sentences:

            sentence = clean_text(
                sentence
            )

            if len(sentence) < 35:
                continue

            lower = sentence.lower()

            if any(
                noise in lower
                for noise in [
                    "subscribe",
                    "newsletter",
                    "advertisement",
                    "follow us",
                    "also read",
                    "read more",
                    "click here",
                    "download the app",
                ]
            ):
                continue

            selected.append(
                sentence
            )

            if len(selected) >= 14:
                break

        material = " ".join(
            selected
        ).strip()

        if len(material) > 7000:

            material = material[:7000]

            if " " in material:
                material = material.rsplit(
                    " ",
                    1
                )[0]

        if len(material) < len(brief):
            return clean_text(brief)

        return material

    except Exception as error:

        print(
            "Source material error:",
            error
        )

        return clean_text(brief)


# ============================================================
# SARKARIACE CURRENT-AFFAIRS IMAGE
# ============================================================

def get_magazine_image(article):
    from image_client import resolve_article_image
    return resolve_article_image({**article, "article_id": create_document_id(article)})



# ============================================================
# DEEP CURRENT AFFAIRS EXPLANATION
# ============================================================

def parse_json_response(
    text
):
    """
    Parse Gemini structured JSON without passing it through clean_text().
    clean_text() uses BeautifulSoup and HTML/whitespace normalization, which
    is useful for article text but is the wrong tool for machine JSON.
    """

    if text is None:
        return None

    raw = str(
        text
    ).strip()

    # Remove optional Markdown fences without modifying the JSON body.
    raw = re.sub(
        r"^\s*```(?:json)?\s*",
        "",
        raw,
        flags=re.IGNORECASE
    )

    raw = re.sub(
        r"\s*```\s*$",
        "",
        raw
    ).strip()

    # Normal case: Gemini returns a complete JSON object.
    try:

        parsed = json.loads(
            raw
        )

        if isinstance(
            parsed,
            dict
        ):
            return parsed

    except json.JSONDecodeError:
        pass

    # Recovery: find the outermost JSON object if the model added text.
    start_index = raw.find(
        "{"
    )

    end_index = raw.rfind(
        "}"
    )

    if (
        start_index >= 0
        and end_index > start_index
    ):

        candidate = raw[
            start_index:end_index + 1
        ]

        try:

            parsed = json.loads(
                candidate
            )

            if isinstance(
                parsed,
                dict
            ):
                return parsed

        except json.JSONDecodeError:
            pass

    return None


# ============================================================
# GEMINI MODEL FALLBACK / RETRY
# ============================================================

def reset_gemini_runtime_state():
    """Initialise run-local quota state; used once per process and by unit tests."""
    GEMINI_CIRCUIT_STATE.clear()
    GEMINI_REQUEST_STATE.clear()
    GEMINI_REQUEST_STATE.update({
        'requests': 0,
        'estimated_input_tokens': 0,
        'request_budget_skips': 0,
        'input_budget_skips': 0,
        'global_circuit_skips': 0,
        'http_429': 0,
        'http_503': 0,
        'retry_after_seconds': 0.0,
    })
    GEMINI_GLOBAL_CIRCUIT.clear()
    GEMINI_GLOBAL_CIRCUIT.update({'open': False, 'reason': ''})


reset_gemini_runtime_state()


def gemini_event(event, **details):
    """GitHub Actions-friendly structured event with no request bodies or secrets."""
    payload = {'event': event, **details}
    print('GEMINI_EVENT:', json.dumps(payload, sort_keys=True))


def estimate_gemini_input_tokens(payload):
    """A conservative local estimate used only for a configurable run budget."""
    encoded = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    return max(1, (len(encoded) + 3) // 4)


def gemini_runtime_summary():
    return {
        **dict(GEMINI_REQUEST_STATE),
        'global_circuit_open': bool(GEMINI_GLOBAL_CIRCUIT.get('open')),
        'global_circuit_reason': GEMINI_GLOBAL_CIRCUIT.get('reason', ''),
        'max_requests_per_run': GEMINI_MAX_REQUESTS_PER_RUN,
        'max_input_tokens_per_run': GEMINI_MAX_INPUT_TOKENS_PER_RUN,
    }


def reserve_gemini_request(payload):
    """Reserve one actual provider call or return a safe reason to skip it."""
    estimate = estimate_gemini_input_tokens(payload)
    if GEMINI_REQUEST_STATE['requests'] >= GEMINI_MAX_REQUESTS_PER_RUN:
        GEMINI_REQUEST_STATE['request_budget_skips'] += 1
        return False, 'gemini_request_budget_exhausted'
    if GEMINI_REQUEST_STATE['estimated_input_tokens'] + estimate > GEMINI_MAX_INPUT_TOKENS_PER_RUN:
        GEMINI_REQUEST_STATE['input_budget_skips'] += 1
        return False, 'gemini_input_budget_exhausted'
    GEMINI_REQUEST_STATE['requests'] += 1
    GEMINI_REQUEST_STATE['estimated_input_tokens'] += estimate
    return True, ''


def parse_retry_after(response):
    headers = getattr(response, 'headers', {}) or {}
    value = headers.get('Retry-After') if hasattr(headers, 'get') else None
    try:
        delay = float(value)
    except (TypeError, ValueError):
        return None
    return delay if delay >= 0 else None


def open_gemini_global_circuit(reason, retry_after=None):
    GEMINI_GLOBAL_CIRCUIT.update({'open': True, 'reason': reason})
    if retry_after is not None:
        GEMINI_REQUEST_STATE['retry_after_seconds'] = max(
            GEMINI_REQUEST_STATE['retry_after_seconds'], retry_after)
    gemini_event('global_circuit_opened', reason=reason, retry_after_seconds=retry_after)


def throttle_gemini_model(model):
    state = get_gemini_circuit_state(model)
    previous = state.get('last_request_at')
    if previous is not None:
        wait = GEMINI_MIN_REQUEST_INTERVAL_SECONDS - (time.monotonic() - previous)
        if wait > 0:
            time.sleep(wait)
    state['last_request_at'] = time.monotonic()

def get_enabled_gemini_models():
    """
    Returns the configured model chain with blanks/duplicates removed
    while preserving the requested priority order.
    """

    models = []

    for model in GEMINI_MODELS:

        model = clean_text(
            model
        )

        if not model:
            continue

        if model in models:
            continue

        models.append(
            model
        )

    return models


def get_gemini_retry_delay(attempt_index, retry_after=None):
    """
    Exponential backoff:
    attempt 0 -> 0.9s
    attempt 1 -> 1.8s
    attempt 2 -> 3.6s
    """

    if retry_after is not None:
        return retry_after
    return GEMINI_INITIAL_RETRY_DELAY_SECONDS * (2 ** attempt_index) * random.uniform(.8, 1.2)


def get_gemini_circuit_state(
    model
):

    if model not in GEMINI_CIRCUIT_STATE:

        GEMINI_CIRCUIT_STATE[
            model
        ] = {
            "consecutive_failures": 0,
            "skip_calls_remaining": 0,
            "permanently_unavailable": False,
        }

    return GEMINI_CIRCUIT_STATE[
        model
    ]


def should_skip_gemini_model(
    model
):

    state = get_gemini_circuit_state(
        model
    )

    if state.get(
        "permanently_unavailable",
        False
    ):

        return True

    remaining = int(
        state.get(
            "skip_calls_remaining",
            0
        )
    )

    if remaining <= 0:
        return False

    state[
        "skip_calls_remaining"
    ] = remaining - 1

    print(
        "Gemini circuit open:",
        model,
        "| skip requests remaining:",
        remaining - 1
    )

    return True


def mark_gemini_success(
    model
):

    state = get_gemini_circuit_state(
        model
    )

    state[
        "consecutive_failures"
    ] = 0

    state[
        "skip_calls_remaining"
    ] = 0


def mark_gemini_model_unavailable(
    model
):

    state = get_gemini_circuit_state(
        model
    )

    state[
        "permanently_unavailable"
    ] = True

    state[
        "skip_calls_remaining"
    ] = 0


def mark_gemini_capacity_failure(
    model
):

    state = get_gemini_circuit_state(
        model
    )

    failures = int(
        state.get(
            "consecutive_failures",
            0
        )
    ) + 1

    state[
        "consecutive_failures"
    ] = failures

    if (
        failures
        >= GEMINI_CIRCUIT_FAILURE_THRESHOLD
    ):

        state[
            "skip_calls_remaining"
        ] = GEMINI_CIRCUIT_SKIP_CALLS

        state[
            "consecutive_failures"
        ] = 0

        print(
            "Gemini circuit opened:",
            model,
            "| temporarily skipping next",
            GEMINI_CIRCUIT_SKIP_CALLS,
            "requests"
        )


def request_gemini_with_fallback(
    payload
):
    """Use bounded, quota-aware fallback without multiplying a 429 across models."""
    if not GEMINI_API_KEY:
        gemini_event('unavailable', reason='missing_api_key')
        return None, 'missing_api_key'
    if GEMINI_GLOBAL_CIRCUIT.get('open'):
        GEMINI_REQUEST_STATE['global_circuit_skips'] += 1
        return None, 'gemini_global_circuit_' + GEMINI_GLOBAL_CIRCUIT['reason']

    models = get_enabled_gemini_models()
    if not models:
        gemini_event('unavailable', reason='no_configured_models')
        return None, 'no_configured_models'

    last_error = 'gemini_models_unavailable'
    for model in models:
        if should_skip_gemini_model(model):
            continue
        endpoint = 'https://generativelanguage.googleapis.com/v1beta/models/' + model + ':generateContent'
        for attempt in range(GEMINI_MAX_ATTEMPTS_PER_MODEL):
            reserved, reason = reserve_gemini_request(payload)
            if not reserved:
                gemini_event('request_skipped', reason=reason, model=model)
                return None, reason
            try:
                throttle_gemini_model(model)
                response = requests.post(
                    endpoint,
                    headers={'Content-Type': 'application/json', 'x-goog-api-key': GEMINI_API_KEY},
                    json=payload, timeout=40,
                )
                status_code = response.status_code
                if 200 <= status_code < 300:
                    try:
                        data = response.json()
                    except ValueError:
                        last_error = 'provider_invalid_json'
                        gemini_event('invalid_json', model=model)
                        break
                    mark_gemini_success(model)
                    gemini_event('success', model=model, attempt=attempt + 1)
                    return data, model

                last_error = 'provider_http_' + str(status_code)
                if status_code == 429:
                    retry_after = parse_retry_after(response)
                    GEMINI_REQUEST_STATE['http_429'] += 1
                    # Rate limits are commonly project scoped. Stop this run instead
                    # of consuming the same quota through every configured model.
                    open_gemini_global_circuit(last_error, retry_after)
                    return None, last_error
                if status_code == 404:
                    mark_gemini_model_unavailable(model)
                    gemini_event('model_unavailable', model=model)
                    break
                if status_code in GEMINI_RETRYABLE_STATUS_CODES:
                    if status_code == 503:
                        GEMINI_REQUEST_STATE['http_503'] += 1
                    retry_after = parse_retry_after(response)
                    if retry_after is not None and retry_after > GEMINI_MAX_RETRY_AFTER_SECONDS:
                        open_gemini_global_circuit('retry_after_exceeds_run_limit', retry_after)
                        return None, last_error
                    if attempt < GEMINI_MAX_ATTEMPTS_PER_MODEL - 1:
                        delay = get_gemini_retry_delay(attempt, retry_after)
                        gemini_event('retrying', model=model, status_code=status_code,
                                     attempt=attempt + 1, delay_seconds=round(delay, 3))
                        time.sleep(delay)
                        continue
                    mark_gemini_capacity_failure(model)
                    gemini_event('model_retries_exhausted', model=model, status_code=status_code)
                    break

                gemini_event('non_retryable_error', model=model, status_code=status_code)
                return None, last_error
            except requests.RequestException:
                last_error = 'provider_network_error'
                if attempt < GEMINI_MAX_ATTEMPTS_PER_MODEL - 1:
                    delay = get_gemini_retry_delay(attempt)
                    gemini_event('retrying_network', model=model, attempt=attempt + 1,
                                 delay_seconds=round(delay, 3))
                    time.sleep(delay)
                    continue
                mark_gemini_capacity_failure(model)
                gemini_event('model_retries_exhausted', model=model, reason=last_error)
                break
            except Exception as error:
                gemini_event('unexpected_client_error', model=model,
                             error_type=type(error).__name__)
                return None, 'provider_client_error'

    gemini_event('all_models_unavailable', reason=last_error)
    open_gemini_global_circuit(last_error)
    return None, last_error


DEEP_EXPLANATION_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {

        "source_sufficient": {
            "type": "BOOLEAN"
        },

        "brief": {
            "type": "STRING"
        },

        "what_happened": {
            "type": "STRING"
        },

        "background": {
            "type": "STRING"
        },

        "key_facts": {
            "type": "ARRAY",
            "items": {
                "type": "STRING"
            },
            "minItems": 3,
            "maxItems": 6
        },

        "why_it_matters": {
            "type": "STRING"
        },

        "exam_relevance": {
            "type": "STRING"
        },

        "revision_points": {
            "type": "ARRAY",
            "items": {
                "type": "STRING"
            },
            "minItems": 4,
            "maxItems": 6
        },
    },

    "required": [
        "source_sufficient",
        "brief",
        "what_happened",
        "background",
        "key_facts",
        "why_it_matters",
        "exam_relevance",
        "revision_points",
    ],
}


def call_gemini_grounded_explanation(
    title,
    source,
    category,
    source_material
):

    if (
        not DEEP_AI_ENABLED
        or not GEMINI_API_KEY
    ):
        return None

    prompt = f"""
You are preparing neutral, exam-focused current-affairs notes for Indian
government-exam aspirants.

STRICT GROUNDING RULES:
1. Use ONLY the SOURCE MATERIAL below.
2. Do not add outside facts, dates, background, definitions, motives,
   predictions, opinions or statistics.
3. If the source material is insufficient to explain the story properly,
   return "source_sufficient": false.
4. Paraphrase. Do not copy long sentences from the publisher.
5. Keep political/electoral claims neutral and attributed. If a politician,
   party, government, campaign or organisation makes a claim, clearly write
   that it is their statement/claim rather than treating it as established
   fact.
6. Do not tell the reader what political view to adopt.
7. Preserve names, numbers, institutions, dates and factual qualifiers exactly
   when they are supported by the source.

TITLE:
{title}

SOURCE:
{source}

CATEGORY:
{category}

SOURCE MATERIAL:
{source_material}

Return ONLY valid JSON with exactly these keys:

{{
  "source_sufficient": true,
  "brief": "2-3 concise sentences explaining the main development",
  "what_happened": "clear explanation of the event/development",
  "background": "only the context explicitly present in the source material",
  "key_facts": [
    "3 to 6 concrete facts supported by the source"
  ],
  "why_it_matters": "why the development matters, using only consequences or significance supported by the source",
  "exam_relevance": "what an aspirant should remember: institution, programme, country, report, scientific development, event, number or concept present in the source",
  "revision_points": [
    "4 to 6 short revision bullets"
  ]
}}
""".strip()

    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": prompt
                    }
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.10,
            "maxOutputTokens": 3200,
            "responseMimeType": "application/json",
            "responseSchema": DEEP_EXPLANATION_RESPONSE_SCHEMA,
        },
    }

    data, model_used = request_gemini_with_fallback(
        payload
    )

    if not data:
        return None

    candidates = data.get(
        "candidates",
        []
    )

    if not candidates:

        print(
            "Gemini returned no candidates:",
            model_used
        )

        return None

    parts = (
        candidates[0]
        .get(
            "content",
            {}
        )
        .get(
            "parts",
            []
        )
    )

    if not parts:

        print(
            "Gemini returned no content parts:",
            model_used
        )

        return None

    raw_text = parts[0].get(
        "text",
        ""
    )

    parsed = parse_json_response(
        raw_text
    )

    if not parsed:

        finish_reason = clean_text(
            candidates[0].get(
                "finishReason",
                ""
            )
        )

        print(
            "Gemini returned unparsable explanation JSON:",
            model_used,
            "| finishReason:",
            finish_reason or "unknown",
            "| raw preview:",
            repr(
                raw_text[:220]
            )
        )

        return None

    parsed[
        "_gemini_model_used"
    ] = model_used

    return parsed



def split_clean_sentences(
    text
):

    sentences = re.split(
        r"(?<=[.!?])\s+",
        clean_text(
            text
        )
    )

    return [
        sentence.strip()
        for sentence in sentences
        if len(
            sentence.strip()
        ) >= 30
    ]


def source_grounded_fallback(
    title,
    category,
    brief,
    source_material
):

    sentences = split_clean_sentences(
        source_material
    )

    if len(sentences) < 5:

        return {
            "source_sufficient": False,
            "brief": clean_text(brief),
            "what_happened": "",
            "background": "",
            "key_facts": [],
            "why_it_matters": "",
            "exam_relevance": "",
            "revision_points": [],
            "explanation_mode": "insufficient_source",
        }

    what_happened = " ".join(
        sentences[:2]
    )

    background = " ".join(
        sentences[2:4]
    )

    fact_candidates = []

    for sentence in sentences:

        if (
            re.search(
                r"\b\d+(?:\.\d+)?%?\b",
                sentence
            )
            or any(
                token in sentence
                for token in [
                    "₹",
                    "$",
                ]
            )
            or len(
                sentence.split()
            ) >= 12
        ):

            if sentence not in fact_candidates:
                fact_candidates.append(
                    sentence
                )

        if len(fact_candidates) >= 5:
            break

    if len(fact_candidates) < 3:

        fact_candidates = sentences[
            :min(
                5,
                len(sentences)
            )
        ]

    why_it_matters = (
        sentences[4]
        if len(sentences) > 4
        else sentences[-1]
    )

    exam_relevance = (
        "For revision, remember the main institution, people, place, "
        "programme/event, supported numbers and the central "
        + category
        + " development described above."
    )

    revision_points = []

    for sentence in (
        fact_candidates
        + sentences[:3]
    ):

        point = sentence.strip()

        if point not in revision_points:

            revision_points.append(
                point
            )

        if len(revision_points) >= 5:
            break

    return {
        "source_sufficient": True,
        "brief": clean_text(
            brief
        ),
        "what_happened": what_happened,
        "background": background,
        "key_facts": fact_candidates[:5],
        "why_it_matters": why_it_matters,
        "exam_relevance": exam_relevance,
        "revision_points": revision_points,
        "explanation_mode": "source_grounded_fallback",
    }


def normalize_deep_payload(
    payload,
    brief
):

    if not isinstance(
        payload,
        dict
    ):
        return None

    key_facts = payload.get(
        "key_facts",
        []
    )

    revision_points = payload.get(
        "revision_points",
        []
    )

    if not isinstance(
        key_facts,
        list
    ):
        key_facts = []

    if not isinstance(
        revision_points,
        list
    ):
        revision_points = []

    return {
        "source_sufficient": bool(
            payload.get(
                "source_sufficient",
                False
            )
        ),
        "brief": clean_text(
            payload.get(
                "brief",
                ""
            )
            or brief
        ),
        "what_happened": clean_text(
            payload.get(
                "what_happened",
                ""
            )
        ),
        "background": clean_text(
            payload.get(
                "background",
                ""
            )
        ),
        "key_facts": [
            clean_text(
                item
            )
            for item in key_facts
            if clean_text(
                item
            )
        ][:6],
        "why_it_matters": clean_text(
            payload.get(
                "why_it_matters",
                ""
            )
        ),
        "exam_relevance": clean_text(
            payload.get(
                "exam_relevance",
                ""
            )
        ),
        "revision_points": [
            clean_text(
                item
            )
            for item in revision_points
            if clean_text(
                item
            )
        ][:6],
        "explanation_mode": clean_text(
            payload.get(
                "explanation_mode",
                "gemini_grounded"
            )
        ),
    }


def compose_deep_content(
    deep
):

    sections = []

    what_happened = clean_text(
        deep.get(
            "what_happened",
            ""
        )
    )

    background = clean_text(
        deep.get(
            "background",
            ""
        )
    )

    key_facts = deep.get(
        "key_facts",
        []
    )

    why_it_matters = clean_text(
        deep.get(
            "why_it_matters",
            ""
        )
    )

    exam_relevance = clean_text(
        deep.get(
            "exam_relevance",
            ""
        )
    )

    revision_points = deep.get(
        "revision_points",
        []
    )

    if what_happened:
        sections.append(
            "WHAT HAPPENED\n"
            + what_happened
        )

    if background:
        sections.append(
            "BACKGROUND / CONTEXT\n"
            + background
        )

    if key_facts:

        sections.append(
            "KEY FACTS\n"
            + "\n".join(
                "• " + fact
                for fact in key_facts
            )
        )

    if why_it_matters:
        sections.append(
            "WHY IT MATTERS\n"
            + why_it_matters
        )

    if exam_relevance:
        sections.append(
            "EXAM RELEVANCE\n"
            + exam_relevance
        )

    if revision_points:

        sections.append(
            "QUICK REVISION\n"
            + "\n".join(
                "• " + point
                for point in revision_points
            )
        )

    content = "\n\n".join(
        sections
    ).strip()

    if len(content) > MAX_DEEP_CONTENT_CHARS:

        content = content[
            :MAX_DEEP_CONTENT_CHARS
        ]

        if " " in content:

            content = content.rsplit(
                " ",
                1
            )[0]

        content += "…"

    return content


def generate_deep_explanation(
    title,
    source,
    category,
    brief,
    source_material
):

    if len(
        clean_text(
            source_material
        )
    ) < MIN_SOURCE_MATERIAL_CHARS:

        return {
            "source_sufficient": False,
            "brief": clean_text(brief),
            "what_happened": "",
            "background": "",
            "key_facts": [],
            "why_it_matters": "",
            "exam_relevance": "",
            "revision_points": [],
            "explanation_mode": "insufficient_source",
        }

    ai_payload = call_gemini_grounded_explanation(
        title,
        source,
        category,
        source_material
    )

    if ai_payload:

        model_used = clean_text(
            ai_payload.pop(
                "_gemini_model_used",
                ""
            )
        )

        ai_payload[
            "explanation_mode"
        ] = (
            "gemini_grounded:"
            + model_used
            if model_used
            else "gemini_grounded"
        )

        normalized = normalize_deep_payload(
            ai_payload,
            brief
        )

        if normalized:
            return normalized

    return source_grounded_fallback(
        title,
        category,
        brief,
        source_material
    )


# ============================================================
# FINAL ARTICLE QUALITY GATE
# ============================================================

def quality_gate(
    article
):

    reasons = []

    content = clean_text(
        article.get(
            "content",
            ""
        )
    )

    brief = clean_text(
        article.get(
            "brief",
            ""
        )
    )

    source = clean_text(
        article.get(
            "source",
            ""
        )
    )

    if not article.get(
        "source_sufficient",
        False
    ):
        reasons.append(
            "insufficient_source_material"
        )

    if len(content) < MIN_DEEP_CONTENT_CHARS:
        reasons.append(
            "deep_explanation_too_short"
        )

    if len(brief) < 70:
        reasons.append(
            "brief_too_short"
        )

    if len(
        article.get(
            "key_facts",
            []
        )
    ) < 3:
        reasons.append(
            "not_enough_key_facts"
        )

    if len(
        article.get(
            "revision_points",
            []
        )
    ) < 4:
        reasons.append(
            "not_enough_revision_points"
        )

    lower_content = content.lower()

    if source.startswith(
        "Google News"
    ):
        reasons.append(
            "aggregator_source"
        )

    if sum(
        lower_content.count(
            term
        )
        for term in AGGREGATOR_CONTAMINATION_TERMS
    ) >= 2:
        reasons.append(
            "aggregated_or_noisy_content"
        )

    relevance = int(
        article.get(
            "exam_relevance_score",
            0
        )
    )

    score = relevance

    if len(content) >= 1000:
        score += 12
    elif len(content) >= 750:
        score += 7

    score += min(
        12,
        len(
            article.get(
                "key_facts",
                []
            )
        ) * 2
    )

    score += min(
        10,
        len(
            article.get(
                "revision_points",
                []
            )
        )
    )

    if clean_text(
        article.get(
            "explanation_mode",
            ""
        )
    ).startswith(
        "gemini_grounded"
    ):
        score += 4

    score = max(
        0,
        min(
            100,
            score
        )
    )

    if score < FINAL_QUALITY_MIN_SCORE:
        reasons.append(
            "quality_score_below_threshold"
        )

    return (
        len(reasons) == 0,
        score,
        reasons
    )



# ============================================================
# READING TIME
# ============================================================

def get_reading_time_minutes(
    content
):

    words = len(
        clean_text(content).split()
    )

    return max(
        1,
        (words + 199) // 200
    )



# ============================================================
# PROCESS ARTICLE
# ============================================================

def process_article(
    article
):

    title = article[
        "title"
    ]

    link = article[
        "link"
    ]

    source = article[
        "source"
    ]

    rss_summary = article.get(
        "rss_summary",
        ""
    )

    print(
        "Deep-processing:",
        title[:120]
    )

    preliminary_category = categorize_article(
        title,
        rss_summary,
        source
    )

    relevance_score = exam_relevance_score(
        title,
        rss_summary,
        source,
        preliminary_category
    )

    brief = get_article_brief(
        link,
        title,
        rss_summary,
        source
    )

    category = categorize_article(
        title,
        brief,
        source
    )

    relevance_score = max(
        relevance_score,
        exam_relevance_score(
            title,
            brief,
            source,
            category
        )
    )

    source_material = get_magazine_content(
        link,
        brief
    )

    # Retain original extraction as evidence; unchanged source avoids repeat Gemini/image work.
    global PIPELINE_READS
    material_hash = hashlib.sha256((title + '\n' + source_material).encode()).hexdigest()
    if EXISTING_DB is not None:
        previous = EXISTING_DB.collection(FIRESTORE_COLLECTION).document(create_document_id(article)).get().to_dict() or {}
        PIPELINE_READS += 1
        if previous.get('source_material_hash') == material_hash and previous.get('content'):
            return {**previous, '_quality_pass': True, '_reject_reasons': []}

    deep = generate_deep_explanation(
        title,
        source,
        category,
        brief,
        source_material
    )

    deep = normalize_deep_payload(
        deep,
        brief
    )

    if not deep:

        deep = {
            "source_sufficient": False,
            "brief": brief,
            "what_happened": "",
            "background": "",
            "key_facts": [],
            "why_it_matters": "",
            "exam_relevance": "",
            "revision_points": [],
            "explanation_mode": "failed",
        }

    final_brief = clean_text(
        deep.get(
            "brief",
            ""
        )
        or brief
    )

    content = compose_deep_content(
        deep
    )

    processed = {

        "title": title,
        "source_text": source_material,
        "source_material_hash": material_hash,

        "source": source,

        "date": article[
            "date"
        ],

        "datetime": parse_date(
            article[
                "date"
            ]
        ),

        "category": category,

        "brief": final_brief,

        "content": content,

        "link": link,

        "what_happened": deep.get(
            "what_happened",
            ""
        ),

        "background": deep.get(
            "background",
            ""
        ),

        "key_facts": deep.get(
            "key_facts",
            []
        ),

        "why_it_matters": deep.get(
            "why_it_matters",
            ""
        ),

        "exam_relevance": deep.get(
            "exam_relevance",
            ""
        ),

        "revision_points": deep.get(
            "revision_points",
            []
        ),

        "source_sufficient": bool(
            deep.get(
                "source_sufficient",
                False
            )
        ),

        "explanation_mode": deep.get(
            "explanation_mode",
            "unknown"
        ),

        "exam_relevance_score":
            relevance_score,

        "image_url": "",

        "image_credit": "",

        "image_source_url": "",

        "reading_time_minutes":
            get_reading_time_minutes(
                content
            ),
    }

    passed, quality_score, reasons = (
        quality_gate(
            processed
        )
    )

    processed[
        "quality_score"
    ] = quality_score

    processed[
        "_quality_pass"
    ] = passed

    processed[
        "_reject_reasons"
    ] = reasons

    if passed:

        image_data = get_magazine_image(processed)

        processed.update(image_data)

    return processed


# ============================================================
# BALANCED SOURCE / CATEGORY SELECTION
# ============================================================

def candidate_selection_score(
    article
):

    category = article.get(
        "_predicted_category"
    )

    if not category:

        category = categorize_article(
            article.get(
                "title",
                ""
            ),
            article.get(
                "rss_summary",
                ""
            ),
            article.get(
                "source",
                ""
            )
        )

    relevance = exam_relevance_score(
        article.get(
            "title",
            ""
        ),
        article.get(
            "rss_summary",
            ""
        ),
        article.get(
            "source",
            ""
        ),
        category
    )

    priority = article_priority_score(
        article
    )

    try:

        age_hours = (
            datetime.now()
            - article.get(
                "datetime",
                datetime.now()
            )
        ).total_seconds() / 3600

    except Exception:

        age_hours = 999

    recency_bonus = max(
        0,
        36 - age_hours
    )

    return (
        relevance * 2.2
        + priority * 0.45
        + recency_bonus * 0.30
    )


def select_category_candidates(
    category,
    articles,
    target,
    global_selected_links
):

    if not articles:
        return []

    # Highest-value items first.
    articles.sort(
        key=lambda item: (
            item.get(
                "_candidate_score",
                0
            ),
            item.get(
                "datetime",
                datetime.min
            )
        ),
        reverse=True
    )

    selected = []

    source_counts = {}

    source_cap = CATEGORY_CANDIDATE_SOURCE_CAPS.get(
        category,
        20
    )

    # --------------------------------------------------------
    # PASS 1: source-diverse selection
    # --------------------------------------------------------

    for article in articles:

        if len(selected) >= target:
            break

        link = article.get(
            "link",
            ""
        )

        if (
            not link
            or link in global_selected_links
        ):
            continue

        source = article.get(
            "source",
            ""
        )

        if source_counts.get(
            source,
            0
        ) >= source_cap:
            continue

        selected.append(
            article
        )

        global_selected_links.add(
            link
        )

        source_counts[
            source
        ] = (
            source_counts.get(
                source,
                0
            )
            + 1
        )

    # --------------------------------------------------------
    # PASS 2: if the category is still short, allow more from
    # a strong specialist source instead of losing the category.
    # --------------------------------------------------------

    if len(selected) < target:

        for article in articles:

            if len(selected) >= target:
                break

            link = article.get(
                "link",
                ""
            )

            if (
                not link
                or link in global_selected_links
            ):
                continue

            selected.append(
                article
            )

            global_selected_links.add(
                link
            )

    return selected


def select_candidates(
    articles
):
    """
    Category-first candidate engine.

    The old code sorted everything globally, so The Hindu / Indian Express /
    Science Daily consumed almost the whole 180-story pool before Economic
    Times, Business Standard and ESPN had a fair chance.

    This version:
    1. pre-classifies every deduplicated article,
    2. builds independent category pools,
    3. reserves a substantial pool for each category,
    4. keeps source diversity inside each category,
    5. then fills remaining global capacity with the best unused stories.
    """

    grouped = {
        category: []
        for category in CATEGORY_ORDER
    }

    all_scored = []

    for article in articles:

        source = clean_text(
            article.get(
                "source",
                ""
            )
        )

        # Aggregator entries are intentionally not allowed to consume
        # category candidate slots.
        if source.startswith(
            "Google News"
        ):
            continue

        category = categorize_article(
            article.get(
                "title",
                ""
            ),
            article.get(
                "rss_summary",
                ""
            ),
            source
        )

        article_copy = article.copy()

        article_copy[
            "_predicted_category"
        ] = category

        article_copy[
            "_priority_score"
        ] = article_priority_score(
            article_copy
        )

        article_copy[
            "_exam_relevance_score"
        ] = exam_relevance_score(
            article_copy.get(
                "title",
                ""
            ),
            article_copy.get(
                "rss_summary",
                ""
            ),
            source,
            category
        )

        article_copy[
            "_candidate_score"
        ] = candidate_selection_score(
            article_copy
        )

        grouped[
            category
        ].append(
            article_copy
        )

        all_scored.append(
            article_copy
        )

    selected = []

    selected_links = set()

    print()
    print("=" * 80)
    print("RAW CATEGORY CANDIDATE SUPPLY")
    print("=" * 80)

    for category in CATEGORY_ORDER:

        print(
            f"{category}: "
            f"{len(grouped[category])}"
        )

    # --------------------------------------------------------
    # CATEGORY RESERVATION
    # --------------------------------------------------------

    for category in CATEGORY_ORDER:

        target = CATEGORY_CANDIDATE_TARGETS.get(
            category,
            30
        )

        category_selected = select_category_candidates(
            category,
            grouped[
                category
            ],
            target,
            selected_links
        )

        selected.extend(
            category_selected
        )

    # --------------------------------------------------------
    # GLOBAL QUALITY FILL
    # --------------------------------------------------------

    if len(selected) < CANDIDATE_POOL:

        all_scored.sort(
            key=lambda item: (
                item.get(
                    "_candidate_score",
                    0
                ),
                item.get(
                    "datetime",
                    datetime.min
                )
            ),
            reverse=True
        )

        for article in all_scored:

            if len(selected) >= CANDIDATE_POOL:
                break

            link = article.get(
                "link",
                ""
            )

            if (
                not link
                or link in selected_links
            ):
                continue

            selected.append(
                article
            )

            selected_links.add(
                link
            )

    # Keep deterministic best-first ordering before the balanced queue
    # performs category round-robin.
    selected.sort(
        key=lambda item: (
            item.get(
                "_candidate_score",
                0
            ),
            item.get(
                "datetime",
                datetime.min
            )
        ),
        reverse=True
    )

    return selected


# ============================================================
# BALANCED PROCESSING QUEUE
# ============================================================

def build_balanced_processing_queue(
    candidates
):

    grouped = {
        category: []
        for category
        in CATEGORY_ORDER
    }

    rejected_early = 0

    for article in candidates:

        rejected, reason = pre_reject_article(
            article
        )

        if rejected:

            rejected_early += 1

            print(
                "PRE-REJECTED:",
                reason,
                "|",
                clean_text(
                    article.get(
                        "title",
                        ""
                    )
                )[:95]
            )

            continue

        predicted_category = categorize_article(
            article.get(
                "title",
                ""
            ),
            article.get(
                "rss_summary",
                ""
            ),
            article.get(
                "source",
                ""
            )
        )

        score = exam_relevance_score(
            article.get(
                "title",
                ""
            ),
            article.get(
                "rss_summary",
                ""
            ),
            article.get(
                "source",
                ""
            ),
            predicted_category
        )

        article_copy = article.copy()

        article_copy[
            "_predicted_category"
        ] = predicted_category

        article_copy[
            "_exam_relevance_score"
        ] = score

        grouped[
            predicted_category
        ].append(
            article_copy
        )

    for category in CATEGORY_ORDER:

        grouped[
            category
        ].sort(
            key=lambda item: (
                item.get(
                    "_exam_relevance_score",
                    0
                ),
                item.get(
                    "_priority_score",
                    0
                ),
                item.get(
                    "datetime",
                    datetime.min
                )
            ),
            reverse=True
        )

        keep = CATEGORY_PROCESSING_LIMITS.get(
            category,
            max(
                18,
                CATEGORY_TARGETS[
                    category
                ] * 3
            )
        )

        grouped[
            category
        ] = grouped[
            category
        ][
            :keep
        ]

    queue = []

    indexes = {
        category: 0
        for category
        in CATEGORY_ORDER
    }

    while True:

        added = False

        for category in CATEGORY_ORDER:

            index = indexes[
                category
            ]

            items = grouped[
                category
            ]

            if index >= len(
                items
            ):
                continue

            queue.append(
                items[
                    index
                ]
            )

            indexes[
                category
            ] += 1

            added = True

        if not added:
            break

    print()
    print(
        "EARLY BAD STORIES REJECTED:",
        rejected_early
    )

    print(
        "BALANCED PROCESSING QUEUE:",
        len(queue)
    )

    for category in CATEGORY_ORDER:

        print(
            f"  {category}: "
            f"{len(grouped[category])} candidates"
        )

    return queue


def can_accept_primary(
    article,
    category_counts,
    source_counts
):

    category = article.get(
        "category",
        "National"
    )

    source = article.get(
        "source",
        ""
    )

    target = CATEGORY_TARGETS.get(
        category,
        0
    )

    source_cap = SOURCE_FINAL_CAPS.get(
        source,
        8
    )

    if category_counts.get(
        category,
        0
    ) >= target:
        return False

    if source_counts.get(
        source,
        0
    ) >= source_cap:
        return False

    return True


def can_accept_overflow(
    article,
    category_counts,
    source_counts
):

    category = article.get(
        "category",
        "National"
    )

    source = article.get(
        "source",
        ""
    )

    max_category = CATEGORY_MAXIMUMS.get(
        category,
        10
    )

    source_cap = SOURCE_FINAL_CAPS.get(
        source,
        8
    ) + 2

    if category_counts.get(
        category,
        0
    ) >= max_category:
        return False

    if source_counts.get(
        source,
        0
    ) >= source_cap:
        return False

    return True


def can_accept_emergency(
    article,
    category_counts,
    source_counts
):

    if article.get(
        "quality_score",
        0
    ) < EMERGENCY_FILL_MIN_QUALITY:

        return False

    category = article.get(
        "category",
        "National"
    )

    source = article.get(
        "source",
        ""
    )

    if category_counts.get(
        category,
        0
    ) >= ABSOLUTE_CATEGORY_MAXIMUMS.get(
        category,
        20
    ):
        return False

    # Emergency fill still protects source diversity, but it is less strict
    # than the primary and balanced-overflow phases.
    emergency_source_cap = (
        SOURCE_FINAL_CAPS.get(
            source,
            8
        )
        + 6
    )

    if source_counts.get(
        source,
        0
    ) >= emergency_source_cap:
        return False

    return True


def add_accepted_article(
    article,
    accepted,
    category_counts,
    source_counts
):

    accepted.append(
        article
    )

    category = article.get(
        "category",
        "National"
    )

    source = article.get(
        "source",
        ""
    )

    category_counts[
        category
    ] = category_counts.get(
        category,
        0
    ) + 1

    source_counts[
        source
    ] = source_counts.get(
        source,
        0
    ) + 1



# ============================================================
# PRINT SOURCE SUMMARY
# ============================================================

def print_source_summary(
    articles
):

    counts = {}

    for article in articles:

        source = article[
            "source"
        ]

        counts[source] = (
            counts.get(
                source,
                0
            )
            + 1
        )

    print()
    print("=" * 80)
    print("SOURCE DISTRIBUTION")
    print("=" * 80)

    for source, count in sorted(
        counts.items(),
        key=lambda x: x[1],
        reverse=True
    ):

        print(
            f"{source}: {count}"
        )


# ============================================================
# PRINT CATEGORY SUMMARY
# ============================================================

def print_category_summary(
    articles
):

    counts = {}

    for article in articles:

        category = article[
            "category"
        ]

        counts[category] = (
            counts.get(
                category,
                0
            )
            + 1
        )

    print()
    print("=" * 80)
    print("CATEGORY DISTRIBUTION")
    print("=" * 80)

    category_order = [

        "National",

        "Science",

        "Economy",

        "International",

        "Sports",
    ]

    for category in category_order:

        print(
            f"{category}: "
            f"{counts.get(category, 0)}"
        )


# ============================================================
# FIRESTORE DOCUMENT ID
# ============================================================

def create_document_id(
    article
):

    # Use the article URL as the stable ID.
    #
    # This means the same article will update the same
    # Firestore document instead of creating duplicates
    # every time the scraper runs.

    link = article.get(
        "link",
        ""
    ).strip()

    if link:

        return hashlib.sha256(
            link.encode(
                "utf-8"
            )
        ).hexdigest()[:40]

    # Fallback if somehow link is missing.

    raw = (
        article.get(
            "title",
            ""
        )
        + "_"
        + article.get(
            "source",
            ""
        )
    )

    return hashlib.sha256(
        raw.encode(
            "utf-8"
        )
    ).hexdigest()[:40]


# ============================================================
# FIRESTORE STORAGE
# ============================================================

def save_articles_to_firestore(
    db,
    articles,
    dry_run=False,
):

    print()
    print("=" * 80)
    print("SAVING ARTICLES TO FIRESTORE")
    print("=" * 80)

    if not articles:

        print(
            "No articles to save."
        )

        return

    collection_ref = db.collection(
        FIRESTORE_COLLECTION
    )

    from education import Generator, publish
    import logging
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    from translation import TranslationService, TranslationCache
    from pipeline_state import canonical_url, write_summary, record_success
    from publication import validate_payload
    started = time.perf_counter()
    cache = TranslationCache(db, writable=not dry_run)
    generator = Generator(request_gemini_with_fallback, enabled=bool(GEMINI_API_KEY),
                          translator=TranslationService(cache=cache))
    total_saved = 0
    ready_count = 0

    for article in articles:

        document_id = create_document_id(
            article
        )

        document_ref = collection_ref.document(
            document_id
        )

        # ----------------------------------------------------
        # Firestore data
        # ----------------------------------------------------

        firestore_data = {
            "source_text": article.get("source_text", ""),
            "source_material_hash": article.get("source_material_hash", ""),
            "datetime": article.get("datetime"),
            "canonical_url": canonical_url(article.get("link", "")),
            "title": article.get(
                "title",
                ""
            ),

            "source": article.get(
                "source",
                ""
            ),

            "date": article.get(
                "date",
                ""
            ),

            "category": article.get(
                "category",
                "National"
            ),

            "brief": article.get(
                "brief",
                ""
            ),

            "content": article.get(
                "content",
                article.get(
                    "brief",
                    ""
                )
            ),

            "image_url": article.get(
                "image_url",
                ""
            ),

            "image_credit": article.get(
                "image_credit",
                ""
            ),

            "image_source_url": article.get(
                "image_source_url",
                ""
            ),

            "image_type": article.get(
                "image_type", ""
            ),

            "image_label": article.get(
                "image_label", ""
            ),

            "image_provider": article.get(
                "image_provider", ""
            ),

            "image_license": article.get(
                "image_license", ""
            ),

            "image_license_url": article.get(
                "image_license_url", ""
            ),

            "reading_time_minutes": article.get(
                "reading_time_minutes",
                1
            ),

            "what_happened": article.get(
                "what_happened",
                ""
            ),

            "background": article.get(
                "background",
                ""
            ),

            "key_facts": article.get(
                "key_facts",
                []
            ),

            "why_it_matters": article.get(
                "why_it_matters",
                ""
            ),

            "exam_relevance": article.get(
                "exam_relevance",
                ""
            ),

            "revision_points": article.get(
                "revision_points",
                []
            ),

            "quality_score": article.get(
                "quality_score",
                0
            ),

            "exam_relevance_score": article.get(
                "exam_relevance_score",
                0
            ),

            "explanation_mode": article.get(
                "explanation_mode",
                ""
            ),

            "source_sufficient": article.get(
                "source_sufficient",
                False
            ),

            "content_version": "deep_current_affairs_v2",

            "link": article.get(
                "link",
                ""
            ),

            "source_type": source_type(
                article.get(
                    "source",
                    ""
                )
            ),

            "updated_at": firestore.SERVER_TIMESTAMP,

            "is_active": True,
        }
        # Persist the complete provenance and policy version. A definitive
        # no_match removes legacy stock; a provider outage preserves old data.
        from image_client import IMAGE_FIELDS
        for key in (*IMAGE_FIELDS, "image_status", "image_reason"):
            if key in article:
                firestore_data[key] = article[key]
        if not firestore_data.get("image_url") and article.get("image_status") != "no_match":
            for key in list(firestore_data):
                if key.startswith("image_") or key == "photo_id":
                    firestore_data.pop(key, None)

        if dry_run:
            old = document_ref.get().to_dict() or {}
            metadata, questions = generator.enrich(
                firestore_data, old, article_id=document_id,
            )
            validate_payload({**firestore_data, **metadata}, questions)
            status = (metadata['quiz_status'] if metadata['translation_status'] == 'ready'
                      else 'translation_failed_skipped')
            generator.stats['dry_run_articles'] += 1
        else:
            # Publish only validated bilingual news while preserving the
            # established pipeline entrypoint used by other integrations.
            generator.require_bilingual = True
            status = publish(db, document_ref, firestore_data, generator)
        if status not in ('concurrent_skipped', 'last_good_preserved', 'translation_failed_skipped'):
            total_saved += 1
        if status == "ready":
            ready_count += 1
        print("Publication progress:", total_saved, "/", len(articles), "quiz:", status)

    translation_diagnostics = generator.translation_failure_summary()
    print("EDUCATION SUMMARY:", json.dumps({
        'stats': dict(generator.stats),
        'translation_failures': translation_diagnostics,
    }, sort_keys=True))
    summary = {'mode': 'dry-run' if dry_run else 'publish', 'articles': total_saved,
               'articles_attempted': len(articles),
               'articles_skipped': len(articles) - total_saved,
               'publication_result': ('complete' if total_saved == len(articles)
                                      and not generator.stats['translation_failures']
                                      and not generator.stats['last_good_preserved']
                                      else 'partial' if total_saved else 'failed'),
               'quiz_ready': ready_count, 'stats': dict(generator.stats),
               'translation_failures': translation_diagnostics,
               'gemini': gemini_runtime_summary(),
               'translation': dict(generator.translator.stats), 'cache': dict(cache.stats),
               'scrape_document_reads': PIPELINE_READS, 'seconds': time.perf_counter()-started}
    write_summary(summary)
    if not dry_run and summary['publication_result'] == 'complete':
        record_success(db, summary)
    # Only complete publication updates the freshness marker. Partial runs are
    # nonfatal if at least one verified article exists, but are clearly labeled
    # partial in the summary. A run with ZERO valid articles remains a failure.
    if total_saved == 0:
        raise RuntimeError('no_validated_bilingual_articles; previous publications preserved')
    if summary['publication_result'] == 'partial':
        print('PARTIAL_BILINGUAL_PUBLICATION:', json.dumps({
            'mode': summary['mode'],
            'validated_articles': total_saved,
            'attempted': len(articles),
            'translation_failures': generator.stats['translation_failures'],
            'last_good_preserved': generator.stats['last_good_preserved'],
            'retryable_failures': generator.stats['translation_failure_records'],
        }, sort_keys=True))

    print()
    print(
        "TOTAL ARTICLES SAVED:",
        total_saved
    )

    print(
        "FIRESTORE COLLECTION:",
        FIRESTORE_COLLECTION
    )

    print("Bilingual batch result:", summary['publication_result'])
    if dry_run:
        print("Dry-run: no new articles written to Firestore.")
    else:
        print("Firestore write completed for validated bilingual articles only.")


# ============================================================
# MAIN
# ============================================================

def main():
    global EXISTING_DB, MAX_AGE_DAYS

    print()
    print("#" * 80)
    print("MULTI-SOURCE CURRENT AFFAIRS SCRAPER")
    print("#" * 80)

    print()

    print(
        "FINAL TARGET:",
        MAX_ARTICLES
    )

    print(
        "DEEP EXPLANATION:",
        (
            "Gemini grounded"
            if (
                DEEP_AI_ENABLED
                and GEMINI_API_KEY
            )
            else "source-grounded fallback"
        )
    )

    if (
        DEEP_AI_ENABLED
        and GEMINI_API_KEY
    ):

        print(
            "GEMINI MODEL FALLBACK:",
            " -> ".join(
                get_enabled_gemini_models()
            )
        )

        print(
            "GEMINI CIRCUIT BREAKER:",
            "after",
            GEMINI_CIRCUIT_FAILURE_THRESHOLD,
            "failed model requests -> skip",
            GEMINI_CIRCUIT_SKIP_CALLS,
            "requests"
        )

        print(
            "GEMINI RUN BUDGET:",
            GEMINI_MAX_REQUESTS_PER_RUN,
            "requests /",
            GEMINI_MAX_INPUT_TOKENS_PER_RUN,
            "estimated input tokens"
        )

    if (
        DEEP_AI_ENABLED
        and not GEMINI_API_KEY
    ):

        print(
            "WARNING: GEMINI_API_KEY is not set. "
            "The scraper will use the zero-hallucination "
            "source-grounded fallback."
        )

    print(
        "CANDIDATE POOL:",
        CANDIDATE_POOL
    )

    print(
        "MAX NEWS AGE:",
        MAX_AGE_DAYS,
        "days"
    )

    print()

    print(
        "SOURCE PRIORITY:"
    )

    print(
        "1. The Hindu"
    )

    print(
        "2. Indian Express"
    )

    print(
        "3. Science Daily"
    )

    print(
        "4. Other serious sources"
    )

    # ========================================================
    # INITIALIZE FIREBASE
    # ========================================================

    db = initialize_firebase()
    EXISTING_DB = db
    from pipeline_state import freshness
    state = freshness(db)
    MAX_AGE_DAYS = state['catch_up_days']
    print('PUBLICATION FRESHNESS:', json.dumps(state))
    # Verify model availability before any scrape/enrichment/publication side effects.
    from translation import shared_engine
    shared_engine()

    all_articles = []

    # ========================================================
    # FETCH ALL RSS SOURCES
    # ========================================================

    for source_name, rss_url in RSS_SOURCES:

        articles = fetch_rss_source(
            source_name,
            rss_url
        )

        all_articles.extend(
            articles
        )

        time.sleep(
            SOURCE_DELAY
        )

    # ========================================================
    # RAW COUNT
    # ========================================================

    print()
    print("=" * 80)

    print(
        "TOTAL RAW ARTICLES:",
        len(all_articles)
    )

    print("=" * 80)

    # ========================================================
    # REMOVE DUPLICATES
    # ========================================================

    all_articles = remove_duplicates(
        all_articles
    )

    print()

    print(
        "AFTER DUPLICATE REMOVAL:",
        len(all_articles)
    )

    # ========================================================
    # SORT BY PRIORITY
    # ========================================================

    all_articles.sort(
        key=lambda x: (
            article_priority_score(x),
            x["datetime"]
        ),
        reverse=True
    )

    # ========================================================
    # SELECT LARGE CANDIDATE POOL
    # ========================================================

    candidates = select_candidates(
        all_articles
    )

    print()

    print(
        "CANDIDATES SELECTED:",
        len(candidates)
    )

    print_source_summary(
        candidates
    )

    # ========================================================
    # BUILD BALANCED PROCESSING QUEUE
    # ========================================================

    processing_queue = build_balanced_processing_queue(
        candidates
    )

    # ========================================================
    # DEEP PROCESS + QUALITY GATE + CATEGORY BALANCE
    # ========================================================

    processed_articles = []

    overflow_articles = []

    category_counts = {
        category: 0
        for category
        in CATEGORY_ORDER
    }

    source_counts = {}

    for index, article in enumerate(
        processing_queue,
        start=1
    ):

        try:

            print()
            print(
                f"[{index}/{len(processing_queue)}]"
            )

            processed = process_article(
                article
            )

            if not processed.get(
                "_quality_pass",
                False
            ):

                print(
                    "QUALITY REJECTED:",
                    ", ".join(
                        processed.get(
                            "_reject_reasons",
                            []
                        )
                    ),
                    "|",
                    processed.get(
                        "title",
                        ""
                    )[:95]
                )

                continue

            if can_accept_primary(
                processed,
                category_counts,
                source_counts
            ):

                add_accepted_article(
                    processed,
                    processed_articles,
                    category_counts,
                    source_counts
                )

                print(
                    "ACCEPTED:",
                    processed[
                        "category"
                    ],
                    "| quality",
                    processed.get(
                        "quality_score",
                        0
                    ),
                    "|",
                    processed[
                        "title"
                    ][:90]
                )

            else:

                overflow_articles.append(
                    processed
                )

                print(
                    "HELD FOR OVERFLOW:",
                    processed[
                        "category"
                    ],
                    "|",
                    processed[
                        "title"
                    ][:90]
                )

            time.sleep(
                ARTICLE_DELAY
            )

            if len(
                processed_articles
            ) >= MAX_ARTICLES:

                break

        except Exception as error:

            print(
                "Article processing error:",
                error
            )

    if len(
        processed_articles
    ) < MAX_ARTICLES:

        overflow_articles.sort(
            key=lambda item: (
                item.get(
                    "quality_score",
                    0
                ),
                item.get(
                    "exam_relevance_score",
                    0
                ),
                item.get(
                    "datetime",
                    datetime.min
                )
            ),
            reverse=True
        )

        for article in overflow_articles:

            if len(
                processed_articles
            ) >= MAX_ARTICLES:
                break

            if not can_accept_overflow(
                article,
                category_counts,
                source_counts
            ):
                continue

            add_accepted_article(
                article,
                processed_articles,
                category_counts,
                source_counts
            )

            print(
                "OVERFLOW ACCEPTED:",
                article[
                    "category"
                ],
                "| quality",
                article.get(
                    "quality_score",
                    0
                ),
                "|",
                article[
                    "title"
                ][:90]
            )

    # ========================================================
    # EMERGENCY QUALITY-FIRST FILL
    # ========================================================
    #
    # If Economy or Sports simply do not have enough strong stories today,
    # do not publish weak local filler and do not stop below 50.
    #
    # Use already-quality-approved overflow stories from other categories.
    # ========================================================

    if len(
        processed_articles
    ) < MAX_ARTICLES:

        used_links = {
            article.get(
                "link",
                ""
            )
            for article in processed_articles
        }

        emergency_candidates = [
            article
            for article in overflow_articles
            if article.get(
                "link",
                ""
            )
            not in used_links
        ]

        emergency_candidates.sort(
            key=lambda item: (
                item.get(
                    "quality_score",
                    0
                ),
                item.get(
                    "exam_relevance_score",
                    0
                ),
                item.get(
                    "datetime",
                    datetime.min
                )
            ),
            reverse=True
        )

        for article in emergency_candidates:

            if len(
                processed_articles
            ) >= MAX_ARTICLES:
                break

            if not can_accept_emergency(
                article,
                category_counts,
                source_counts
            ):
                continue

            add_accepted_article(
                article,
                processed_articles,
                category_counts,
                source_counts
            )

            used_links.add(
                article.get(
                    "link",
                    ""
                )
            )

            print(
                "EMERGENCY QUALITY FILL:",
                article.get(
                    "category",
                    "National"
                ),
                "| quality",
                article.get(
                    "quality_score",
                    0
                ),
                "|",
                article.get(
                    "title",
                    ""
                )[:90]
            )

    # ========================================================
    # LAST QUALITY-PASS FILL
    # ========================================================
    #
    # Only articles which already passed the full deep-content quality gate
    # are eligible here. This final stage exists solely to guarantee a complete
    # 50-story edition when the day's category supply is unusually uneven.
    # ========================================================

    if len(
        processed_articles
    ) < MAX_ARTICLES:

        used_links = {
            article.get(
                "link",
                ""
            )
            for article in processed_articles
        }

        final_fill = [
            article
            for article in overflow_articles
            if (
                article.get(
                    "link",
                    ""
                )
                not in used_links
                and article.get(
                    "quality_score",
                    0
                )
                >= FINAL_QUALITY_MIN_SCORE
            )
        ]

        final_fill.sort(
            key=lambda item: (
                item.get(
                    "quality_score",
                    0
                ),
                item.get(
                    "exam_relevance_score",
                    0
                ),
                item.get(
                    "datetime",
                    datetime.min
                )
            ),
            reverse=True
        )

        for article in final_fill:

            if len(
                processed_articles
            ) >= MAX_ARTICLES:
                break

            source = article.get(
                "source",
                ""
            )

            # Still avoid a single publisher taking over the edition.
            if source_counts.get(
                source,
                0
            ) >= (
                SOURCE_FINAL_CAPS.get(
                    source,
                    8
                )
                + 10
            ):
                continue

            add_accepted_article(
                article,
                processed_articles,
                category_counts,
                source_counts
            )

            used_links.add(
                article.get(
                    "link",
                    ""
                )
            )

            print(
                "FINAL QUALITY FILL:",
                article.get(
                    "category",
                    "National"
                ),
                "| quality",
                article.get(
                    "quality_score",
                    0
                ),
                "|",
                article.get(
                    "title",
                    ""
                )[:90]
            )

    print()
    print(
        "FINAL QUALITY-PASSED ARTICLE COUNT:",
        len(
            processed_articles
        )
    )

    print()
    print("=" * 80)
    print("FINAL BALANCED COUNTS")
    print("=" * 80)

    for category in CATEGORY_ORDER:

        print(
            f"{category}: "
            f"{category_counts.get(category, 0)}"
            f" / target "
            f"{CATEGORY_TARGETS[category]}"
        )

    # ========================================================
    # FINAL SORT
    # ========================================================

    def final_sort_key(
        article
    ):

        source_score = SOURCE_PRIORITY.get(
            article["source"],
            30
        )

        category_score = {

            "National": 30,

            "Science": 28,

            "Economy": 20,

            "International": 15,

            "Sports": 5,

        }.get(
            article["category"],
            0
        )

        try:

            age_hours = (
                datetime.now()
                - article["datetime"]
            ).total_seconds() / 3600

        except Exception:

            age_hours = 999

        recency_score = max(
            0,
            48 - age_hours
        )

        return (
            source_score
            + category_score
            + recency_score
        )

    processed_articles.sort(
        key=final_sort_key,
        reverse=True
    )

    # ========================================================
    # FINAL LIMIT
    # ========================================================

    processed_articles = (
        processed_articles[:MAX_ARTICLES]
    )

    # ========================================================
    # SUMMARIES
    # ========================================================

    print_source_summary(
        processed_articles
    )

    print_category_summary(
        processed_articles
    )





    dry_run = os.getenv("ACENEWS_PUBLISH", "0") != "1"
    if not processed_articles:
        raise RuntimeError('no_eligible_articles; freshness not advanced')


    # ========================================================
    # SAVE TO FIRESTORE
    # ========================================================

    save_articles_to_firestore(db, processed_articles, dry_run=dry_run)

    # ========================================================
    # DISPLAY
    # ========================================================

    print()

    print("=" * 100)

    print(
        "FINAL CURRENT AFFAIRS"
    )

    print("=" * 100)

    print(
        "Total articles:",
        len(processed_articles)
    )

    print()

    for index, article in enumerate(
        processed_articles,
        start=1
    ):

        print(
            index
        )

        print(
            "Category:",
            article["category"]
        )

        print(
            "Title:",
            article["title"]
        )

        print(
            "Source:",
            article["source"]
        )

        print(
            "Date:",
            article["date"]
        )

        print(
            "Brief Knowledge:"
        )

        print(
            article["brief"]
        )

        print(
            "Quality Score:",
            article.get(
                "quality_score",
                0
            )
        )

        print(
            "Explanation Mode:",
            article.get(
                "explanation_mode",
                ""
            )
        )

        print(
            "Deep Explanation:"
        )

        print(
            article.get(
                "content",
                ""
            )
        )

        print(
            "Link:",
            article["link"]
        )

        print(
            "-" * 150
        )

    print()

    print("=" * 100)

    print(
        "SCRAPING + FIRESTORE UPLOAD COMPLETED"
    )

    print("=" * 100)

    print()

    print(
        "Final article count:",
        len(processed_articles)
    )

    print(
        "Firestore collection:",
        FIRESTORE_COLLECTION
    )


# ============================================================
# RUN
# ============================================================

if __name__ == "__main__":

    from security import install_redaction
    install_redaction()
    import argparse
    parser = argparse.ArgumentParser(description="AceNews publisher and bounded education repair")
    parser.add_argument("--backfill", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Run full enrichment with zero Firestore writes")
    parser.add_argument("--article-id", action="append", default=[])
    parser.add_argument("--missing-only", action="store_true")
    parser.add_argument("--retry-failed", action="store_true")
    parser.add_argument("--revalidate", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--after", default="", help="Resume after this document ID")
    parser.add_argument("--apply", action="store_true", help="Apply a previously reviewed backfill plan")
    args = parser.parse_args()
    if args.dry_run: os.environ['ACENEWS_PUBLISH'] = '0'
    if args.backfill:
        from backfill import run
        run(initialize_firebase(), request_gemini_with_fallback, bool(GEMINI_API_KEY), args.limit, args.after, args.apply and not args.dry_run,
            article_ids=args.article_id, missing_only=args.missing_only, retry_failed=args.retry_failed,
            revalidate=args.revalidate, resume=args.resume)
    else:
        main()
