"""Public reference lookup. Search terms only, fixed endpoints, no model-supplied URLs."""

from datetime import date
from calendar import month_name, month_abbr, day_name, day_abbr
import re
from urllib.parse import urlencode, urlsplit
import requests
from bs4 import BeautifulSoup
from . import config as C, dates, editor as E, storage as S
from .fetch import Crawler, canonical, clean, page_text

HOSTS = {"search.worldbank.org", "api.crossref.org"}
STOP = set(
    "about after against amid before could during first from have into latest more news over says their these this through under which will with world year years what when where that report reports said also people only many been other should would most they them such including following".split()
)


# Dates often dominate the extracted notes. They cannot establish topic relevance.
STOP.update(
    s.casefold()
    for group in (month_name, month_abbr, day_name, day_abbr)
    for s in group
)
STOP.update(
    "amid ahead yesterday today tomorrow last next before after during this morning evening weekend hours past time month months date reported says said added announced announces across nationwide deploys deployed latest seeks calls meeting ministers ministry new".split()
)


def keywords(title, notes):
    tokens = E.words(title + " " + " ".join(notes))
    usable = [
        w
        for w in tokens
        if w.isascii()
        and w.isalpha()
        and w.lower() not in STOP
        and (len(w) > 3 or w.isupper() and len(w) > 1)
    ]
    # Prefer repeated names and technical terms. Never send the scraped body.
    counts = [w.casefold() for w in usable]
    unique = list(dict.fromkeys(counts))
    return sorted(unique, key=lambda w: (-counts.count(w), unique.index(w)))[:5]


def results(crawl, terms, science):
    # Four required terms frequently select only much older documents.
    # Rank a wider recent set locally, using the full list of keywords.
    query = " ".join(terms[: 3 if science else 2])
    today = date.today()
    start = date(today.year - 4, 1, 1)
    if science:
        url = "https://api.crossref.org/works?" + urlencode(
            {
                "query.bibliographic": query,
                "rows": 15,
                "filter": f"from-pub-date:{start},until-pub-date:{today},has-abstract:true",
                "select": "DOI,title,abstract,published",
            }
        )
        for item in crawl.get(url).json()["message"]["items"]:
            doi = item.get("DOI", "")
            if not re.fullmatch(r"10\.\d{4,9}/[\w./():-]+", doi):
                continue
            year = item.get("published", {}).get("date-parts", [[None]])[0][0]
            yield (
                "Research paper",
                "https://doi.org/" + doi,
                (item.get("title") or [""])[0],
                item.get("abstract", ""),
                str(year or ""),
            )
    else:
        url = "https://search.worldbank.org/api/v2/wds?" + urlencode(
            {
                "format": "json",
                "qterm": query,
                "rows": 15,
                "srt": "docdt",
                "strdate": start.isoformat(),
                "enddate": today.isoformat(),
                "order": "desc",
            }
        )
        for item in crawl.get(url).json()["documents"].values():
            link = item.get("url", "").replace(
                "http://documents.worldbank.org/", "https://documents.worldbank.org/"
            )
            if not link.startswith("https://documents.worldbank.org/curated/"):
                continue
            yield (
                "World Bank",
                link,
                item.get("display_title", ""),
                (item.get("abstracts") or {}).get("cdata!", ""),
                item.get("docdt", "")[:10],
            )


def site(url):
    """Group subdomains and known publisher aliases in our source registry."""
    host = urlsplit(canonical(url)).hostname.rstrip(".")
    labels = host.split(".")
    suffix = ".".join(labels[-2:])
    domain = (
        ".".join(labels[-3:])
        if suffix in {"co.in", "org.in", "gov.in", "co.uk"}
        else suffix
    )
    return {"bbc.co.uk": "bbc.com"}.get(domain, domain)


def independent(left, right):
    return S.source_group(left["label"]) != S.source_group(right["label"]) and site(
        left["url"]
    ) != site(right["url"])


def reprint(first, second):
    """Overlapping five-word sequences catch reposts even when a story is abridged."""

    def sequences(text):
        tokens = E.norm(text).split()
        return {tuple(tokens[i : i + 5]) for i in range(len(tokens) - 4)}

    a, b = sequences(first), sequences(second)
    return bool(a and b and len(a & b) >= 0.45 * min(len(a), len(b)))


_RESEARCH = re.compile(r"\b(?:journal|researchers?|scientists?|stud(?:y|ies))\b", re.I)


class Research:
    def __init__(self, blocks, news_crawl=None):
        self.news_crawl = news_crawl
        self.news = []
        self.blocks = blocks
        self.crawl = Crawler(
            HOSTS, lambda u: S.blocked(blocks, u, urlsplit(u).hostname)
        )
        self.cache = {}

    def index(self, rows):
        # Index every permitted full-text feed before deduplication and selection.
        for row in rows:
            headline = set(keywords(row["title"], []))
            summary = set(E.norm(row.get("rss_summary", "")).split())
            self.news.append((row, headline, summary))

    def related(self, primary, terms, raw, prefer=frozenset()):
        if not self.news_crawl or len(terms) < 2:
            return
        ranked = []
        anchors = set(terms[:2])
        for row, title, summary in self.news:
            ref = dict(label=row["source"], url=row["link"], date=row["date"])
            matched = set(terms) & (title | summary)
            when = row.get("datetime")
            # A clustered sibling already matched this event on headline and
            # entities, so it skips the keyword gate but not access or date rules.
            sibling = ref["url"] in prefer
            if (
                # A page that will not open would only use up one of the three tries.
                row.get("_closed")
                or row.get("_outlet_closed")
                or not ref["date"]
                or not when
                or not 0 <= (date.today() - when.date()).days <= 3
                or not independent(primary, ref)
                or S.blocked(self.blocks, ref["url"], ref["label"])
                or not sibling
                and (
                    not title & set(terms)
                    or len(matched) < 2
                    or not anchors & matched
                    or (len(matched) == 2 and not anchors <= matched)
                )
            ):
                continue
            ref["date"] = when.date().isoformat()
            ranked.append(
                (
                    len(matched) + len(title & set(terms)) + (100 if sibling else 0),
                    ref,
                    row.get("source_text"),
                    when,
                )
            )
        for _, ref, stored, when in sorted(ranked, key=lambda item: -item[0])[:3]:
            try:
                if stored:
                    text = stored
                else:
                    resp = self.news_crawl.get(ref["url"])
                    # Avoid mistaking cross-site redirects for independent reporting.
                    if site(resp.url) != site(ref["url"]):
                        continue
                    text = page_text(resp.text)
            except (ValueError, requests.RequestException):
                continue
            if len(text) > 3600:
                end = max(text.rfind(mark, 0, 3600) for mark in (". ", "? ", "! "))
                text = text[: end + 1]
            matches = set(terms) & set(E.norm(text).split())
            if (
                len(text.split()) < 35
                or len(matches) < 2
                or not matches & anchors
                or reprint(raw, text)
            ):
                continue
            yield dates.dated(dict(ref, text=text), when)
            return

    def for_story(self, row, raw, notes, topic):
        """Retrieve on-topic leads. Only the subsequent citation audit can accept them."""
        primary = dict(label=row["source"], url=row["link"])
        title = row["title"]
        prefer = frozenset(s["url"] for s in row.get("_cluster") or ())
        chosen = list(self.related(primary, keywords(title, notes), raw, prefer))
        science = topic in {"science", "environment", "sports", "defence"}
        # A paper found by its words alone adds filler: an article on the UN climate fund
        # learnt that vulnerability indices are "unfit for purpose".
        papers = _RESEARCH.search(title + " " + raw[:1200])
        for kind in (topic, "economy" if science else "science"):
            if not papers and kind in {"science", "environment", "sports", "defence"}:
                continue
            for ref in self.lookup(title, notes, kind):
                if (
                    independent(primary, ref)
                    and not reprint(raw, ref["text"])
                    and all(not reprint(old["text"], ref["text"]) for old in chosen)
                ):
                    chosen.append(ref)
                    if len(chosen) == 2:
                        return chosen
            if chosen:
                break
        return chosen

    def lookup(self, title, notes, topic):
        terms = keywords(title, notes)
        if len(terms) < 2:
            return []
        science = topic in {"science", "environment", "sports", "defence"}
        key = (science, tuple(terms), E.norm(title))
        if key in self.cache:
            return self.cache[key]
        matches = {}
        if S.blocked(
            self.blocks,
            "https://api.crossref.org" if science else "https://search.worldbank.org",
            "Crossref" if science else "World Bank",
        ):
            return []
        try:
            for publisher, url, name, abstract, published in results(
                self.crawl, terms, science
            ):
                try:
                    stamp = date.fromisoformat(
                        published if len(published) > 4 else published + "-01-01"
                    )
                except ValueError:
                    continue
                today = date.today()
                if stamp > today or stamp.year < today.year - 4:
                    continue
                if S.blocked(self.blocks, canonical(url), publisher):
                    continue
                passage = clean(
                    BeautifulSoup(abstract, "html.parser").get_text(" ", strip=True)
                )
                overlap = set(terms) & set(E.norm(name + " " + passage).split())
                if (
                    len(overlap) < 2
                    or not set(terms[:2]).issubset(overlap)
                    or len(passage.split()) < 35
                ):
                    continue
                if C.WALL.search(passage) or C.JUNK.search(name):
                    continue
                if len(re.findall("[A-Za-z]", passage)) < 0.5 * len(passage):
                    continue
                # Do not feed a partial sentence to the writer.
                if len(passage) > 1600:
                    end = max(
                        passage.rfind(mark, 0, 1600) for mark in (". ", "? ", "! ")
                    )
                    passage = passage[: end + 1]
                if len(passage.split()) < 35:
                    continue
                retained = set(terms) & set(E.norm(passage).split())
                # Require a real subject match in the retained excerpt and the headline.
                if (
                    len(retained) < 2
                    or not (retained & set(terms[:2]))
                    or not (retained & set(E.norm(title).split()))
                ):
                    continue
                key_text = E.norm(passage[:300])
                score = (len(retained), stamp)
                match = dict(label=publisher, url=url, date=published, text=passage)
                if key_text not in matches or score > matches[key_text][0]:
                    matches[key_text] = (score, match)
        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
        ):
            print("Context search unavailable. Only retrieved evidence may be used.")
        ranked = sorted(matches.values(), key=lambda item: item[0], reverse=True)
        selected = {}
        for _, item in ranked:
            selected.setdefault(item["url"], item)
            if len(selected) == 2:
                break
        self.cache[key] = list(selected.values())
        return self.cache[key]
