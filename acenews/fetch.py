"""Single-process, sequential crawler with a bounded in-memory page cache."""

from collections import OrderedDict
from email.utils import parsedate_to_datetime
import hashlib, os, re, time
from urllib.parse import urlsplit, urljoin, urlunsplit
from urllib.robotparser import RobotFileParser
import requests
from bs4 import BeautifulSoup
from . import config as C


def canonical(url):
    p = urlsplit(url)
    if (
        p.scheme not in ("http", "https")
        or not p.hostname
        or p.username
        or p.password
        or p.port not in (None, 80, 443)
        or "\\" in url
    ):
        raise ValueError("invalid_source_url")
    return urlunsplit((p.scheme, p.netloc.lower(), p.path or "/", p.query, ""))


# Restrict metadata removal to isolated navigation, reading time and byline lines.
READ_HEADER = re.compile(
    r"^\s*\d+\s+min(?:ute)?s?\s+read[ \t]*\r?\n"
    r"(?:[A-Z][\w.'’-]+(?: [A-Z][\w.'’-]+){1,3}[ \t]*\r?\n)?"
    r"(?:(?:Communications Specialist|Public Affairs Officer)[ \t]*\r?\n)?"
)


def clean(text):
    text = re.sub(r"(?im)^(?:save|share)[ \t]*\r?$", "", text)
    text = READ_HEADER.sub("", text)
    text = re.split(
        r"(?im)^To learn more about NASA[^\n]*visit:\s*\nhttps?://www\.nasa\.gov/",
        text,
        maxsplit=1,
    )[0]
    return " ".join(
        s.strip()
        for s in re.split(r"(?<=[.!?।])\s+|\n+", text)
        if not C.JUNK.search(s) and not C.WALL.search(s)
    ).strip()


class Restricted(ValueError):
    def __init__(self, reason):
        super().__init__("restricted")
        self.reason = reason


def page_text(html, headings=None):
    soup = BeautifulSoup(html, "html.parser")
    if headings is not None:
        for h1 in soup.select("article h1, main h1, h1")[:3]:
            value = h1.get_text(" ", strip=True)
            if len(value.split()) >= 3:
                headings.append(value)
    visible = soup.get_text(" ", strip=True)
    wall = C.WALL.search(visible) or C.WALL.search(html)
    if soup.select_one(".g-recaptcha,#captcha") or (
        wall and re.search("captcha|human", wall.group(), re.I)
    ):
        raise Restricted("challenge")
    if soup.select_one("input[type=password]") or (
        wall and re.search("sign in|log in", wall.group(), re.I)
    ):
        raise Restricted("login")
    if wall:
        raise Restricted("subscription")
    for el in soup.select(
        "nav,footer,aside,header,form,script,style,figure,iframe,noscript,button"
    ):
        el.decompose()
    root = soup.find("article") or soup.find("main") or soup
    # Some feeds use bare text and <br> for the story but <p> for promotions.
    # Keep the access checks above on the entire page before scoping to the body.
    body = root.select_one('[itemprop="articleBody"], .articleBody, .article-body')
    if body is not None:
        for extra in body.select(
            "aside, .disclaimer, .disclaimerWrapper, .related, .advertisement, [hidden]"
        ):
            extra.decompose()
        for br in body.find_all("br"):
            br.replace_with("\n")
        return body.get_text(" ", strip=False).strip()
    return "\n".join(p.get_text(" ", strip=True) for p in root.select("p"))


def wait_seconds(value):
    try:
        return max(0, int(value))
    except (ValueError, TypeError):
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            return 60


class Crawler:
    def __init__(self, hosts, blocked=lambda u: False):
        contact = os.getenv("CONTACT_EMAIL", "").strip()
        if not re.fullmatch(r"[^@\s()]+@[^@\s()]+\.[^@\s()]+", contact):
            raise ValueError("CONTACT_EMAIL required")
        self.agent = f"AceNewsBot/1.0 (+contact: {contact})"
        self.hosts = set(hosts)
        self.blocked = blocked
        self.robots = {}
        self.next = {}
        self.cache = OrderedDict()

    def raw(self, url, delay):
        host = urlsplit(url).hostname
        pause = self.next.get(host, 0) - time.monotonic()
        if pause > 30:
            raise ValueError("host_backoff")
        if pause > 0:
            time.sleep(pause)
        self.next[host] = time.monotonic() + max(C.DELAY, delay)
        with requests.get(
            url,
            headers={"User-Agent": self.agent},
            timeout=(5, 15),
            allow_redirects=False,
            stream=True,
        ) as r:
            if r.status_code == 429 or "Retry-After" in r.headers:
                self.next[host] = max(
                    self.next[host],
                    time.monotonic() + wait_seconds(r.headers.get("Retry-After")),
                )
                raise ValueError("host_backoff")
            chunks = bytearray()
            for chunk in r.iter_content(65536):
                chunks.extend(chunk)
                if len(chunks) > 2500000:
                    raise ValueError("oversize")
            r._content = bytes(chunks)
            r._content_consumed = True
            return r

    def get(self, url, **kwargs):
        for _ in range(4):
            url = canonical(url)
            p = urlsplit(url)
            if p.hostname not in self.hosts or self.blocked(url):
                raise ValueError("blocked")
            origin = p.scheme + "://" + p.netloc
            if origin not in self.robots:
                resp = self.raw(origin + "/robots.txt", C.DELAY)
                if resp.status_code not in (200, 404, 410):
                    raise ValueError("robots_unavailable")
                rules = RobotFileParser()
                rules.parse(resp.text.splitlines() if resp.status_code == 200 else [])
                self.robots[origin] = rules
            rules = self.robots[origin]
            if not rules.can_fetch(self.agent, url):
                raise ValueError("robots_denied")
            key = hashlib.sha256(url.encode()).hexdigest()
            if key in self.cache:
                return self.cache[key]
            delay = rules.crawl_delay(self.agent) or C.DELAY
            rate = rules.request_rate(self.agent)
            if rate:
                delay = max(delay, rate.seconds / max(rate.requests, 1))
            resp = self.raw(url, delay)
            if resp.is_redirect:
                url = urljoin(url, resp.headers["Location"])
                continue
            if resp.status_code != 200:
                raise ValueError("source_unavailable")
            if not resp.encoding or resp.encoding.lower() == "iso-8859-1":
                resp.encoding = "utf-8"
            self.cache[key] = resp
            while len(self.cache) > 8:
                self.cache.popitem(last=False)
            return resp
        raise ValueError("redirect_limit")
