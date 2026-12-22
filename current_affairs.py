import requests
import feedparser
import re
import html
import time
import json
import os
import hashlib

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

# ACENEWS_LLM picks who answers editorial requests:
# - unset: Gemini only (the original behaviour).
# - local: only the pinned open model on the runner (acenews/local_llm.py);
#   Gemini is never called and no key is read.
# - chain: Gemini free tier while it lasts, then an optional free
#   OpenAI-compatible API (acenews/free_api.py, off without a key), then the
#   local model. The last tier has no quota, so a spent or overloaded free
#   tier slows the edition down instead of stopping it.
LLM_MODE = os.getenv("ACENEWS_LLM", "").strip().lower()
LOCAL_LLM = LLM_MODE == "local"
CHAIN_LLM = LLM_MODE == "chain"
if LOCAL_LLM:
    GEMINI_API_KEY = ""

# Set when Gemini refuses the key itself (401/403): skip it for the run.
_gemini_refused = False


def ai_ready():
    """Read at call time so tests and entry points see the current key."""
    return LOCAL_LLM or CHAIN_LLM or bool(GEMINI_API_KEY)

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


# Same retry philosophy as GeminiHelper.java.
GEMINI_MAX_ATTEMPTS_PER_MODEL = 3

GEMINI_INITIAL_RETRY_DELAY_SECONDS = 0.9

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
GEMINI_CIRCUIT_FAILURE_THRESHOLD = 2
GEMINI_CIRCUIT_SKIP_CALLS = 12

GEMINI_CIRCUIT_STATE = {}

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
    "National": 20,
    "Economy": 15,
    "International": 16,
    "Science": 18,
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

SPORTS_SOURCES = {"ESPN", "BBC Sport", "Indian Express Sports", "Hindustan Times Sports"}

SOURCE_FINAL_CAPS = {
    "The Hindu": 14,
    "Indian Express": 12,
    "Science Daily": 10,
    "ThePrint": 10,
    "Hindustan Times": 8,
    "Mongabay India": 6,
    "Economic Times": 8,
    "NDTV": 7,
    "Times of India": 7,
    "BBC World": 7,
    "Al Jazeera": 7,
    "ESPN": 6,
    "BBC Sport": 6,
    "Indian Express Sports": 6,
    "Hindustan Times Sports": 5,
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

    print()
    print("=" * 80)
    print("INITIALIZING FIREBASE")
    print("=" * 80)

    if not os.path.exists(
        FIREBASE_SERVICE_ACCOUNT_FILE
    ):
        raise FileNotFoundError(
            "\nFirebase service-account JSON was not found.\n\n"
            f"Expected file:\n"
            f"{os.path.abspath(FIREBASE_SERVICE_ACCOUNT_FILE)}\n\n"
            "Download the Firebase Admin SDK private key from:\n"
            "Firebase Console → Project Settings → Service Accounts\n"
        )

    # Prevent initializing Firebase more than once.
    if not firebase_admin._apps:

        cred = credentials.Certificate(
            FIREBASE_SERVICE_ACCOUNT_FILE
        )

        firebase_admin.initialize_app(
            cred
        )

    db = firestore.client()

    print("Firebase initialized successfully.")
    print("Firestore collection:", FIRESTORE_COLLECTION)

    return db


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


# Request timeout
REQUEST_TIMEOUT = 15


# Delay between RSS sources
SOURCE_DELAY = 1


# Delay between article-page requests
ARTICLE_DELAY = 0.15


USER_AGENT = "AceNewsBot/1.0 (+contact: " + os.getenv("CONTACT_EMAIL", "") + ")"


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
    "NASA": 96,

    "Google News - India": 80,

    "NDTV": 72,

    "Times of India": 65,

    "ThePrint": 88,

    "Hindustan Times": 70,

    "Mongabay India": 85,

    "Google News - World": 55,

    "BBC World": 50,

    "Al Jazeera": 48,

    "Economic Times": 60,

    "ESPN": 35,

    "BBC Sport": 45,

    "Indian Express Sports": 60,

    "Hindustan Times Sports": 55,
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

    # Business Standard answers 403 to crawlers for robots.txt itself, so it
    # can never be read; open national sources replace it.
    (
        "ThePrint",
        "https://theprint.in/category/india/feed/"
    ),

    (
        "Hindustan Times",
        "https://www.hindustantimes.com/feeds/rss/india-news/rssfeed.xml"
    ),

    (
        "Mongabay India",
        "https://india.mongabay.com/feed/"
    ),


    # --------------------------------------------------------
    # SCIENCE / TECHNOLOGY
    # HIGH PRIORITY
    # --------------------------------------------------------

    (
        "NASA",
        "https://www.nasa.gov/news-release/feed/"
    ),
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

    (
        "Indian Express Sports",
        "https://indianexpress.com/section/sports/feed/"
    ),

    (
        "Hindustan Times Sports",
        "https://www.hindustantimes.com/feeds/rss/sports/rssfeed.xml"
    ),

    (
        "BBC Sport",
        "https://feeds.bbci.co.uk/sport/rss.xml"
    ),
]


# ============================================================
# SESSION
# ============================================================

class RetiredSession:
    """Only acenews.publication.Run can collect source evidence."""
    def get(self, *args, **kwargs):
        raise requests.RequestException("retired_source_path")

session = RetiredSession()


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
        r"Indian Express|Times of India|Hindustan Times|ThePrint|Mongabay India)"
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

def has_term(text,term):
    """Whole news terms with an optional regular plural and flexible hyphens."""
    pattern=r"[\s‐‑–-]+".join(map(re.escape,term.split()))
    return bool(re.search(r"(?<!\w)"+pattern+r"(?:es|s)?(?!\w)",text,re.I))


EXAM_TERMS = [
    "monsoon","rabi","kharif","msp","acreage","crop","wildlife","poaching",
    "tiger reserve","border","bsf","fugitive","extradition","fugitive economic offender",
    "census","wpi","cpi","disinvestment","wholesale price index","antiviral",
    "offer for sale","feo","entertainment sector","air ambulance"
]
# Headlines naming these never fail the cheap relevance prefilter. Acronyms are
# case-sensitive so "who"/"un" in ordinary words do not match.
EXAM_INSTITUTIONS = re.compile(
    r"\b(?:ICMR|CSIR|ISRO|DRDO|RBI|SEBI|UN|WHO|IMF|UNESCO|UNEP|UNICEF|WTO|NITI)\b"
    r"|(?i:\b(?:niti aayog|supreme court|high court|parliament|lok sabha|rajya sabha"
    r"|ministry|union cabinet|world bank|environment\w*|climate|species|biodiversity"
    r"|reserve bank|election commission|scheme|yojana|mgnrega|mission)\b)"
)
MARKET_NOISE = [
    "stocks to buy","top picks","technical analyst","Nifty stuck","Sensex today",
    "market wrap","price target","buy rating","Bitcoin trades at",
    # Trading-desk headlines: no exam value, and each wasted 6-8 model calls.
    "will nifty","nifty bulls","nifty bears","santa claus rally","sensex","d-street",
    "dalal street","penny stock","multibagger","stocks to watch","ex-record date",
    # Single-stock price moves (seen in previews: "NSE shares drop after 9-day rally").
    "shares drop","shares fall","shares slump","shares tank","shares surge","shares jump",
    "shares rally","shares rise","shares gain","shares climb","shares plunge","shares hit",
    "stock rallies","stock rally","stock surges","stock jumps","stock falls","stock slumps",
    "stock price","share price","lock-in period","lock-in expiry","52-week high","52-week low",
    "upper circuit","lower circuit","m-cap","market cap","rally after",
    "ex-date","record date","stock split","bonus issue","dividend stock",
    "share price target","ipo gmp","grey market premium","do you own any",
]

# Local crime and accident reports. Kept only when a national or exam angle
# (agency, court, law, policy, EXAM_TERMS) appears in the headline.
CRIME_BLOTTER = [
    "arrested","murder","murdered","gang-raped","raped","rape","stabbed","shot dead",
    "shot at","body found","bodies recovered","body parts","booked for","extortion",
    "kidnapped","robbery","theft","dowry","hit-and-run","bus-tanker","truck collision",
    "head-on collision","burnt to death","road accident","plunges into","gorge",
    "suicide","lynched","cops recover","police recover",
]
CRIME_EXCEPTIONS = [
    "nia","cbi","enforcement directorate","ed","supreme court","high court","terror",
    "cyber fraud","extradition","fugitive","poaching","wildlife","bill","act","law",
    "policy","ministry","scheme","nato","un","border","bsf","army","navy","air force",
]

# Party-versus-party statements carry no testable fact.
POLITICAL_PARTIES = [
    "bjp","congress","aap","tmc","dmk","aiadmk","bsp","rjd","jd(u)","jdu","shiv sena",
    "cpi(m)","ncp","brs","ysrcp","tdp","inld","sp","jmm","bjd",
]
POLITICAL_RHETORIC = [
    "slams","slammed","hits out","lashes out","attacks","accuses","alleges","targets",
    "mocks","jibe","taunts","questions","labels","traitor","betrayed","should answer",
    "look within","petty politics","vote chori","blames","counters","rebuts","dares",
    "challenges","calls out","fires back","war of words","explain how",
]
POLITICAL_EXCEPTIONS = [
    "bill","act","amendment","ordinance","constitution","election commission","verdict",
    "supreme court","high court","parliament passes","lok sabha passes","rajya sabha passes",
    "president","governor","delimitation","census",
]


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

            if has_term(text, keyword):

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

    if source_lower in {"science daily", "nasa"}:
        return "science_primary"

    if "espn" in source_lower:
        return "sports_primary"

    if "economic times" in source_lower:
        return "economy_primary"

    if (
        "google news - india" in source_lower
        or source == "NDTV"
        or source == "Times of India"
        or source == "Hindustan Times"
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

        elif has_term(text, term):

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

    if "espn" in source_lower or source_lower.endswith("sport") or source_lower.endswith("sports"):
        scores["Sports"] += 20

    if source_lower in {"science daily", "nasa", "mongabay india"}:
        scores["Science"] += 14

    if (
        source == "The Hindu"
        or source == "Indian Express"
        or source == "NDTV"
        or source == "Times of India"
        or source == "ThePrint"
        or source == "Hindustan Times"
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
        "entertainment gossip",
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

        if has_term(text, keyword):

            return False

    if len(title.split()) < 5 and not any(has_term(title,t) for t in EXAM_TERMS):
        return False

    if len(title) < 20:
        return False

    promotional_keywords = [

        "buy now",
        "coupon code",
        "special offer",
        "limited time offer",
        "sponsored",
        "advertisement",
        "promo code",
    ]

    for keyword in promotional_keywords:

        if has_term(text, keyword):

            return False

    return True



# ============================================================
# EXAM RELEVANCE + BAD STORY REJECTION
# ============================================================

HIGH_VALUE_CURRENT_AFFAIRS_TERMS = EXAM_TERMS + [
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
        and source in SPORTS_SOURCES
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
        and source in {"Science Daily", "NASA"}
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

    # A publisher's static rank must not make an unrelated headline relevant.
    score += 5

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
        if has_term(text, term)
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
        has_term(text, symbol)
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
        has_term(text, term)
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
            if has_term(text, term)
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

        if has_term(text, pattern):
            score -= 30

    for pattern in CLICKBAIT_PATTERNS:

        if has_term(text, pattern):
            score -= 7

    for pattern in LOW_EXAM_VALUE_LOCAL_PATTERNS:

        if has_term(text, pattern):
            score -= 22

    # A local sports event should not enter merely because the word
    # "championship" appears. Major-event signals can overcome this.
    if (
        category == "Sports"
        and any(
            has_term(text, pattern)
            for pattern in [
                "district-level",
                "district level",
                "inter-school",
                "inter school",
                "school",
            ]
        )
        and not any(
            has_term(text, term)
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

    if any(has_term(title,t) for t in MARKET_NOISE) and not any(
        has_term(title,t) for t in ("rbi","sebi","gdp","policy")):
        return True,"market_noise"
    if any(has_term(title,t) for t in CRIME_BLOTTER) and not any(
        has_term(title,t) for t in CRIME_EXCEPTIONS + EXAM_TERMS):
        return True,"crime_blotter"
    if (
        any(has_term(title,t) for t in POLITICAL_PARTIES)
        and any(has_term(title,t) for t in POLITICAL_RHETORIC)
        and not any(has_term(title,t) for t in POLITICAL_EXCEPTIONS)
    ):
        return True,"political_rhetoric"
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

        if has_term(text, pattern):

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
        and source in SPORTS_SOURCES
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

    if any(has_term(title,t) for t in EXAM_TERMS):
        minimum=min(minimum,14)
    if EXAM_INSTITUTIONS.search(title):
        # Exam institutions and themes always reach the reader check.
        minimum=0
    if score < minimum:

        return (
            True,
            "low_exam_relevance"
        )

    # Hard reject clearly local/low-value stories even if another keyword
    # happened to inflate the numeric score.
    if any(
        has_term(text, pattern)
        for pattern in LOW_EXAM_VALUE_LOCAL_PATTERNS
    ):

        strong_exception = any(
            has_term(text, term)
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

    score += 100 * article.get("_access_score",0.5)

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

# Reuse a healthy reviewer for this process after failover. Each new job tries
# the configured primary first, and failed requests still use the circuit breaker.
_last_reviewer = None


def get_enabled_gemini_models():
    """
    Returns the configured model chain with blanks/duplicates removed
    with the most recent successful reviewer first.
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

    if _last_reviewer in models:
        models.remove(_last_reviewer)
        models.insert(0, _last_reviewer)
    return models


def get_gemini_retry_delay(
    attempt_index
):
    """
    Exponential backoff:
    attempt 0 -> 0.9s
    attempt 1 -> 1.8s
    attempt 2 -> 3.6s
    """

    return (
        GEMINI_INITIAL_RETRY_DELAY_SECONDS
        * (
            2 ** attempt_index
        )
    )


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
    global _last_reviewer
    _last_reviewer = model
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
    """One editorial request, answered by the tier(s) ACENEWS_LLM selects.

    Returns (response, model) or (None, None). In chain mode the request costs
    one article call, whichever tier answers it.
    """

    if LOCAL_LLM:
        from acenews import local_llm
        return local_llm.request(payload)

    if not CHAIN_LLM:
        return _request_gemini(payload)

    from acenews import budget, free_api, local_llm

    budget.reserve()

    if GEMINI_API_KEY and not _gemini_refused and not gemini_spent():
        data, model = _request_gemini(payload, reserve=False)
        if data is not None:
            return data, model

    if free_api.available():
        data, model = free_api.request(payload)
        if data is not None:
            return data, model

    return local_llm.request(payload, reserve=False)


def gemini_spent():
    """Every configured Gemini model is out for the run (daily quota or 404)."""
    return all(
        get_gemini_circuit_state(model).get("permanently_unavailable", False)
        for model in get_enabled_gemini_models()
    )


def _request_gemini(
    payload,
    reserve=True
):
    """
    Mirrors the fallback strategy used in GeminiHelper.java:

    - 404: model unavailable -> immediately move to next model.
    - 408/429/500/502/503/504: retry the same model.
    - network timeout/connection failure: retry the same model.
    - 400/401/403 and other hard client errors: stop immediately.
    - after retry exhaustion: move to the next model.
    """

    global _gemini_refused

    if not GEMINI_API_KEY:

        print(
            "Gemini API key is missing."
        )

        return None, None

    from acenews import budget
    models = get_enabled_gemini_models()

    if not models:

        print(
            "No Gemini models are configured."
        )

        return None, None

    last_error = ""

    # One logical request costs one per-article call, however many 503 retries
    # or fallback models it takes. The article deadline (budget.timeout/wait)
    # still bounds the retries, so an outage cannot crowd out static GK or quiz.
    if reserve:
        budget.reserve()

    for model in models:

        if should_skip_gemini_model(
            model
        ):
            continue

        endpoint = (
            "https://generativelanguage.googleapis.com/"
            "v1beta/models/"
            + model
            + ":generateContent"
        )

        for attempt in range(
            GEMINI_MAX_ATTEMPTS_PER_MODEL
        ):

            try:

                budget.timeout()
                response = requests.post(
                    endpoint,
                    headers={
                        "Content-Type":
                            "application/json",

                        "x-goog-api-key":
                            GEMINI_API_KEY,
                    },
                    json=payload,
                    timeout=budget.timeout(100)
                )

                status_code = (
                    response.status_code
                )

                # ------------------------------------------------
                # SUCCESS
                # ------------------------------------------------

                if (
                    status_code >= 200
                    and status_code < 300
                ):

                    try:

                        data = response.json()

                    except ValueError:

                        print(
                            "Gemini returned invalid JSON:",
                            model
                        )

                        last_error = (
                            "HTTP " + str(status_code)
                        )

                        break

                    mark_gemini_success(
                        model
                    )

                    print(
                        "Gemini success:",
                        model
                    )

                    return data, model

                # ------------------------------------------------
                # MODEL UNAVAILABLE
                # Same behaviour as GeminiHelper.java: do not
                # waste retries; move immediately to fallback.
                # ------------------------------------------------

                if status_code == 404:

                    last_error = (
                        "HTTP " + str(status_code)
                    )

                    mark_gemini_model_unavailable(
                        model
                    )

                    print(
                        "Gemini model unavailable:",
                        model,
                        "-> disabled for this run; trying fallback"
                    )

                    break

                # ------------------------------------------------
                # TEMPORARY / CAPACITY ERROR
                # Retry current model with exponential backoff.
                # ------------------------------------------------

                if (
                    status_code == 429
                    and "PerDay" in str(getattr(response, "text", ""))
                ):

                    # The free tier's daily allowance is spent: retrying
                    # cannot help before tomorrow.
                    last_error = "HTTP 429 daily quota"

                    mark_gemini_model_unavailable(
                        model
                    )

                    print(
                        "Gemini daily quota reached:",
                        model,
                        "-> disabled for this run"
                    )

                    break

                if (
                    status_code
                    in GEMINI_RETRYABLE_STATUS_CODES
                ):

                    last_error = (
                        "HTTP " + str(status_code)
                    )

                    if (
                        attempt
                        <
                        GEMINI_MAX_ATTEMPTS_PER_MODEL - 1
                    ):

                        delay = (
                            get_gemini_retry_delay(
                                attempt
                            )
                        )

                        print(
                            "Gemini temporary error:",
                            status_code,
                            "| model:",
                            model,
                            "| attempt:",
                            attempt + 1,
                            "/",
                            GEMINI_MAX_ATTEMPTS_PER_MODEL,
                            "| retrying in",
                            round(
                                delay,
                                1
                            ),
                            "seconds"
                        )

                        budget.wait(
                            delay
                        )

                        continue

                    mark_gemini_capacity_failure(
                        model
                    )

                    print(
                        "Gemini retries exhausted:",
                        model,
                        "-> trying fallback"
                    )

                    break

                # ------------------------------------------------
                # HARD CLIENT / AUTH ERROR
                # Trying a different model normally will not fix
                # an invalid key or malformed request.
                # ------------------------------------------------

                last_error = (
                    "HTTP " + str(status_code)
                )

                if status_code in (401, 403):
                    _gemini_refused = True

                print(
                    "Gemini non-retryable error:",
                    status_code,
                    "| model:",
                    model,
                    "|",
                    last_error
                )

                return None, None

            except budget.Exhausted:
                raise
            except requests.RequestException as error:
                last_error = type(error).__name__

                if (
                    attempt
                    <
                    GEMINI_MAX_ATTEMPTS_PER_MODEL - 1
                ):

                    delay = (
                        get_gemini_retry_delay(
                            attempt
                        )
                    )

                    print(
                        "Gemini network error:",
                        model,
                        "| attempt:",
                        attempt + 1,
                        "/",
                        GEMINI_MAX_ATTEMPTS_PER_MODEL,
                        "| retrying in",
                        round(
                            delay,
                            1
                        ),
                        "seconds"
                    )

                    budget.wait(
                        delay
                    )

                    continue

                mark_gemini_capacity_failure(
                    model
                )

                print(
                    "Gemini network retries exhausted:",
                    model,
                    "-> trying fallback"
                )

                break

            except Exception as error:

                # Unexpected code/parsing failure. Do not hide it behind
                # repeated requests.
                print(
                    "Gemini unexpected error:",
                    model,
                    "|",
                    type(error).__name__
                )

                return None, None

    print(
        "All Gemini models failed."
    )

    if last_error:

        print(
            "Last Gemini error:",
            last_error[:300]
        )

    return None, None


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
        or not ai_ready()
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

def process_article(article, run=None):
    """Compatibility entry point for processing NEW articles without copying source prose."""
    from acenews.publication import Run
    from acenews.pipeline import held
    from education import Unavailable
    from acenews.acebrain import AceBrain
    if run is None:
        if not ai_ready() or not DEEP_AI_ENABLED:
            return {**held("generation_unavailable"), "_quality_pass":False,
                    "_reject_reasons":["generation_unavailable"]}
        run = Run(initialize_firebase(),AceBrain(request_gemini_with_fallback))
    candidate = dict(article)
    candidate.setdefault("id", create_document_id(candidate))
    candidate.setdefault("datetime", parse_date(candidate.get("date")))
    try:
        return run.process(candidate)
    except Unavailable:
        # A provider outage is not a reason to publish an extract or overwrite a record.
        return {**held("generation_unavailable"), "_quality_pass":False,
                "_reject_reasons":["generation_unavailable"]}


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

    from acenews import config as policy, editor

    def reader_candidate(item):
        # Spend CPU time on likely reader-visible stories first. Only the
        # post-extraction gate can actually approve a story.
        score, _ = editor.score(
            item.get("title", "") + " " + item.get("rss_summary", ""),
            item["_predicted_category"],
        )
        return score >= policy.HERO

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

            article["_pre_rejected"]=reason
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
                reader_candidate(item),
                item.get("_access_score",0.5),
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

    # Weighted rotation: each round takes stories in proportion to the
    # category target (National 18 -> 3 per round, Sports 6 -> 1), so the
    # category furthest from its target is not starved by equal turns.
    smallest = min(CATEGORY_TARGETS.values())
    weights = {
        category: max(1, round(CATEGORY_TARGETS.get(category, smallest) / smallest))
        for category in CATEGORY_ORDER
    }

    while True:

        added = False

        for category in CATEGORY_ORDER:

            items = grouped[category]

            for _ in range(weights[category]):
                index = indexes[category]
                if index >= len(items):
                    break
                queue.append(items[index])
                indexes[category] += 1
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

def save_articles_to_firestore(db, articles):
    """Compatibility entry point. Never upload unreviewed source rows."""
    from acenews.publication import commit_selected
    commit_selected(db, articles)


def main():

    print()
    print("#" * 80)
    print("MULTI-SOURCE CURRENT AFFAIRS SCRAPER")
    print("#" * 80)

    print()

    print(
        "FINAL TARGET:",
        MAX_ARTICLES
    )

    if os.getenv("ACENEWS_PUBLISH") != "1":
        print(
            "::warning::PREVIEW MODE: ACENEWS_PUBLISH is not 1. "
            "Nothing (articles or pending reviews) will be written to Firestore. "
            "Run the workflow with mode=publish to save."
        )

    print(
        "DEEP EXPLANATION:",
        (
            "AceBrain Qwen -> editorial check -> IndicTrans2 -> bilingual audit and quiz"
            if (
                DEEP_AI_ENABLED
                and ai_ready()
            )
            else "generation unavailable"
        )
    )

    if LOCAL_LLM:

        from acenews import local_llm
        print("EDITOR MODEL:", local_llm.label(), "(Gemini disabled)")

    elif CHAIN_LLM:

        from acenews import free_api, local_llm
        print(
            "EDITOR CHAIN:",
            "gemini " + ("key present" if GEMINI_API_KEY else "no key -> skipped"),
            "->",
            "free api " + (
                ",".join(free_api.models()) if free_api.configured()
                else "not configured -> skipped"
            ),
            "->",
            local_llm.label(),
        )
        if free_api.configured():
            print("FREE API CHECK:", free_api.probe())

    elif (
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

    if (
        DEEP_AI_ENABLED
        and not ai_ready()
    ):

        print(
            "WARNING: GEMINI_API_KEY is not set. "
            "Publication will be skipped."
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

    print("Source ranking uses access and historical pass rates")
    # ========================================================
    # INITIALIZE FIREBASE
    # ========================================================

    # A failed quiz can be backfilled after the bilingual edition passes review.
    from acenews.publication import Run, commit_selected
    from acenews.storage import quota_read
    from acenews.acebrain import AceBrain
    db = initialize_firebase()
    generation = AceBrain(request_gemini_with_fallback, enabled=ai_ready())
    if not ai_ready() or not DEEP_AI_ENABLED:
        raise RuntimeError("AceBrain editorial review not configured")
    run = Run(db, generation)

    all_articles = []

    # ========================================================
    # FETCH ALL RSS SOURCES
    # ========================================================

    for source_name, rss_url in RSS_SOURCES:

        articles = run.feeds(source_name)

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

    run.report.data["raw"]=len(all_articles)
    run.report.data["budget_seconds"]=int(os.getenv("ACENEWS_RUN_SECONDS","8400"))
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

    # One event, one article: same-event stories from other outlets become
    # corroborating sources instead of separate writer jobs.
    from acenews.cluster import cluster
    processing_queue, clustered = cluster(processing_queue)
    print(
        "SAME-EVENT CLUSTERS:",
        sum(1 for row in processing_queue if row.get("_cluster")),
        "| merged stories:",
        len(clustered),
    )

    # ========================================================
    # DEEP PROCESS + QUALITY GATE + CATEGORY BALANCE
    # ========================================================

    for candidate in candidates:
        if candidate.get("_pre_rejected"):
            run.history.failure(candidate,candidate["_pre_rejected"])
    processed_articles = []

    overflow_articles = []

    category_counts = {
        category: 0
        for category
        in CATEGORY_ORDER
    }

    source_counts = {}

    run.report.data.update(deduplicated=len(all_articles), candidates=len(candidates),queue=len(processing_queue))
    for index, article in enumerate(run.eligible(processing_queue),start=1):
        try:
            print("WRITER QUEUE",index,"of at most",len(processing_queue))
            if generation.expired() or generation.remaining < 6:
                run.stop_reason="time_budget" if generation.expired() else "call_budget"
                break
            processed = process_article(article, run)
            if not processed.get("_quality_pass",False):
                if "generation_unavailable" in processed.get("_reject_reasons",[]):
                    run.unavailable(article)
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

            if run.apply and any(r.get("quiz_status")=="pending" for r in processed_articles) and generation.deadline-time.monotonic() < min(120,run.report.data["budget_seconds"]*.1):
                run.stop_reason="quiz_reserve"
                break
            time.sleep(
                ARTICLE_DELAY
            )

            # Overflow stories already passed quality and are merged after the
            # loop, so they count toward the target. Stop writing new ones.
            if len(processed_articles) + len(overflow_articles) >= MAX_ARTICLES:
                run.stop_reason = "article_limit"
                print("TARGET REACHED:", len(processed_articles) + len(overflow_articles), "quality-passed of", MAX_ARTICLES)
                break

        except Exception as error:
            run.report.record(article,"internal_error",[type(error).__name__],**article["_metrics"])
            print("Article processing error:",type(error).__name__)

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





    print("ACEBRAIN SUMMARY", " ".join(f"{k}={n}" for k,n in sorted(generation.stats.items())))
    reason = "article_limit" if len(processed_articles)>=MAX_ARTICLES else run.stop_reason
    run.report.finish(len(processed_articles),generation,reason)
    run.history.flush()
    internal_errors=any(item["stage"]=="internal_error" for item in run.report.data["items"])
    from acenews.reporting import save_run
    def record_run(saved):
        save_run(db, run, generation, saved=saved, target=MAX_ARTICLES,
                 category_counts=category_counts, source_counts=source_counts)
    if not processed_articles:
        print("::warning::No articles published. See run report and private pending reviews.")
        print("TOTAL ARTICLES SAVED 0")
        record_run(0)
        scheduled_failure = run.apply and os.getenv("ACENEWS_FAIL_ON_ZERO") == "1"
        if scheduled_failure:
            print("::error::Scheduled edition accepted zero articles. Inspect acenews-report.")
        if scheduled_failure and generation.remaining >= 2 and generation.deadline - time.monotonic() > 15:
            from acenews.quiz_backfill import backfill
            backfill(db, generation)
        if scheduled_failure:
            raise RuntimeError("Zero articles accepted")
        if not RSS_SOURCES:
            raise RuntimeError("Zero articles possible because no sources are configured")
        if internal_errors:
            raise RuntimeError("Internal publisher errors. See the rejection report.")
        if run.report.data["counts"].get("unavailable") and not generation.expired() and not generation.stats["qwen_drafts"]:
            raise RuntimeError("Generation service unavailable. See the rejection report.")
        return
    if internal_errors:
        print("::warning::Some candidates encountered internal errors. See rejection report.")
    from acenews.study import counts, validate_edition, validate_saved
    validate_edition(processed_articles)
    if os.getenv("ACENEWS_PUBLISH", "0") != "1":
        for row in processed_articles:
            print("STUDY VERIFIED preview", counts(row))
        run.report.data["outcome"]="preview_verified"
        run.report.flush()
        print("DRY RUN: Firestore upload skipped.")
        return


    # ========================================================
    # SAVE TO FIRESTORE
    # ========================================================

    commit_selected(db, processed_articles)
    for row in processed_articles:
        snap = quota_read(db.collection(FIRESTORE_COLLECTION).document(row["id"]).get)
        actual = snap.to_dict() or {}
        if any(actual.get(k) != row.get(k) for k in (
            "content_version", "title", "brief", "content", "localizations", "is_active",
            "status", "fact_source_ids", "evidence_sources", "quiz"
        )):
            raise RuntimeError("Firestore read-back mismatch")
        validate_saved(actual)
        print("STUDY VERIFIED", counts(actual))
        print("FIRESTORE VERIFIED", row["id"], "active", row["is_active"])
    record_run(len(processed_articles))
    if generation.remaining>=2 and generation.deadline-time.monotonic()>15:
        from acenews.quiz_backfill import backfill
        backfill(db,generation)
    run.report.data["outcome"]="published_verified"
    run.report.flush()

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

    # Only counts, IDs and bounded diagnostics belong in CI logs.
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

    import argparse
    parser = argparse.ArgumentParser(description="AceNews publisher and bounded education repair")
    parser.add_argument("--backfill", action="store_true")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--after", default="", help="Resume after this document ID")
    parser.add_argument("--apply", action="store_true", help="Apply a previously reviewed backfill plan")
    args = parser.parse_args()
    if args.backfill:
        from backfill_compliance import run
        from acenews.acebrain import AceBrain
        run(initialize_firebase(), AceBrain(request_gemini_with_fallback, ai_ready()),
            args.limit, args.apply, args.after, "backfill-export.jsonl" if args.apply else None)
    else:
        main()
