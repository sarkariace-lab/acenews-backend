"""Public reference lookup. Search terms only, fixed endpoints, no model-supplied URLs."""

from datetime import date
import re
from urllib.parse import urlencode, urlsplit
import requests
from bs4 import BeautifulSoup
from . import config as C, editor as E, storage as S
from .fetch import Crawler, canonical, clean

HOSTS = {"search.worldbank.org", "api.crossref.org"}
STOP = set(
    "about after against amid before could during first from have into latest more news over says their these this through under which will with world year years what when where that".split()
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
    query = " ".join(terms[:4])
    if science:
        url = "https://api.crossref.org/works?" + urlencode(
            {
                "query.bibliographic": query,
                "rows": 5,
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
                "rows": 5,
                "sort": "docdt",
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


class Research:
    def __init__(self, blocks):
        self.blocks = blocks
        self.crawl = Crawler(
            HOSTS, lambda u: S.blocked(blocks, u, urlsplit(u).hostname)
        )
        self.cache = {}

    def lookup(self, title, notes, topic):
        terms = keywords(title, notes)
        if len(terms) < 2:
            return []
        science = topic in {"science", "environment", "sports", "defence"}
        key = (science, tuple(terms))
        if key in self.cache:
            return self.cache[key]
        matches = []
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
                if (
                    not published[:4].isdigit()
                    or int(published[:4]) > date.today().year
                ):
                    continue
                if S.blocked(self.blocks, canonical(url), publisher):
                    continue
                passage = clean(
                    BeautifulSoup(abstract, "html.parser").get_text(" ", strip=True)
                )
                overlap = set(terms) & set(E.norm(name + " " + passage).split())
                if (
                    len(overlap) < 2
                    or not (set(terms[:2]) & overlap)
                    or len(passage.split()) < 35
                ):
                    continue
                if C.WALL.search(passage) or C.JUNK.search(name):
                    continue
                matches.append(
                    dict(label=publisher, url=url, date=published, text=passage[:1600])
                )
                if len(matches) >= 2:
                    break
        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
        ):
            print("Context search unavailable. Only retrieved evidence may be used.")
        self.cache[key] = matches
        return matches
