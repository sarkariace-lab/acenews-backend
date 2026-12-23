"""Single-process, sequential crawler with a bounded in-memory page cache."""

from collections import OrderedDict
from email.utils import parsedate_to_datetime
import hashlib, json, os, re, time
from urllib.parse import unquote, urlsplit, urljoin, urlunsplit
from urllib.robotparser import RobotFileParser
import requests
from bs4 import BeautifulSoup
from . import config as C, recent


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


# A paid release in the frame of a news page is no report. Only sentences that stand below
# such a text count: every page has "press release" or "sponsored" somewhere in its menu.
PAID = re.compile(
    r"(?i)\badvertorial disclaimer\b|\babove press release (?:has been|is|was|comes to you)\b"
    r"|\bpromotional consumer connect initiative\b|\bpaid[- ]for,? sponsored (?:article|content)\b"
    r"|\b(?:this|the above) (?:article|content|story|post) is (?:a |an )?"
    r"(?:sponsored|paid|branded|partnered|promotional|advertorial|non-editorial)\b"
)
# The desk of an outlet that mostly prints the agencies' reports signs its own texts.
AGENCY_AUTHOR = re.compile(r'"author"\s*:\s*\[?\s*\{[^{}]*"name"\s*:\s*"\s*(?:PTI|ANI|IANS|Reuters|AFP|AP)\b')


# Remove page furniture while line boundaries are still available. Access
# checks run against the entire unmodified response in page_text first.
TAIL = re.compile(
    r"(?im)^[ \t]*(?:\(?(?:disclaimer\b|the author\b|this content is sourced from a syndicated feed\b|(?:except for|apart from) the headline\b|this (?:story|report|article|copy)\b[^.\n]{0,90}\b(?:auto-?generated|syndicated|wire feed|not been edited)\b)|important note\s*(?:[:\-]|$)|(?:the )?views and recommendations\b|(?:about the author|related (?:links|stories|articles)|more on this story|read more on|timeline|you may also like|end of list)\s*[:\-]?\s*$)"
)
NOISE = re.compile(
    r"(?i)^(?:(?:by|written by|edited by|reported by|author)\s+[\w .'’\-]{2,75}$|(?:share|save|print|listen|copy link|follow us|open menu|back to top|advertisement|home|next article|previous article|related|skip links|menu|navigation|also read|read also|more news|share on|recommended stories|updated on|published on|last updated|published by|economic times digital|et online|read next|list of \d+ items|list \d+ of \d+)\b|(?:\d+\s*min(?:ute)?s?\s*read)|(?:[€£$]\s*1(?:\.00)?\s*(?:=|$|[₹€£$]))|(?:(?:USD|EUR|GBP)/INR)\b|(?:mon|tue|wed|thu|fri|sat|sun)\w*,?\s+\d{1,2}\s+\w+\s+\d{4}$)"
)
BIO = re.compile(
    r"(?i)SEBI[- ]registered|views and recommendations|companies act.{0,100}section 77|section 77.{0,100}companies act|economic times digital|(?:\bis (?:a|an|the) (?:senior |staff )?(?:writer|columnist|journalist|correspondent|research analyst)\b)|\bCMT,? (?:MSTA|CFTe)\b"
)


# "New Delhi [India], December 22 (ANI): " opens an agency report and "(ANI)" closes it.
AGENCY = re.compile(
    r"(?m)^[^\n:]{2,60}\], [A-Z][a-z]+ \d{1,2} \(ANI(?:/[\w ]+)?\): ?|[ \t]*\(ANI(?:/[\w ]+)?\)[ \t]*$"
)


def strip_furniture(text):
    text = AGENCY.sub("", TAIL.split(text, 1)[0])
    lines = []
    for row in text.splitlines():
        line = row.strip()
        if not line or NOISE.search(line) or BIO.search(line):
            continue
        if re.fullmatch(
            r"(?:[A-Z][a-z]+ ){1,3}[A-Z][a-z]+(?:, (?:CMT|CFTe|MSTA))*", line
        ):
            continue
        # Currency conversion widgets often sit inside a text node.
        line = re.sub(r"(?i)\(?\s*€1\s*=\s*£1\s*=\s*\$1\s*\)?", " ", line)
        lines.append(line)
    return "\n".join(lines)


def clean(text):
    text = strip_furniture(text)
    text = re.sub(r"(?im)^(?:save|share)[ \t]*\r?$", "", text)
    text = READ_HEADER.sub("", text)
    text = re.split(
        r"(?im)^To learn more about NASA[^\n]*visit:\s*\nhttps?://www\.nasa\.gov/",
        text,
        maxsplit=1,
    )[0]
    text = " ".join(
        s.strip()
        for s in re.split(r"(?<=[.!?।])\s+|\n+", text)
        if not C.JUNK.search(s) and not C.WALL.search(s)
    ).strip()
    return recent.spoken(recent.current(text))


class FetchFailure(ValueError):
    def __init__(self, reason, status):
        self.status = status
        super().__init__(reason)


class Restricted(ValueError):
    def __init__(self, reason):
        super().__init__("restricted")
        self.reason = reason


FREE = re.compile(r'isAccessibleForFree["\s:]+["\s]*true', re.I)
# Author boxes and related stories are often marked up as <article> too.
CARD = re.compile(r"author|related|recommend|slider|teaser|widget|promo", re.I)
# Boxes beside or after a story that advertise a subscription or a newsletter.
PITCH = re.compile(r"subscri|newsletter|promo|sign-?up", re.I)


def find_wall(text, free):
    """A page that declares itself free can still advertise the outlet's
    premium stories in its menu. Every other sign of a wall counts."""
    return next(
        (
            m
            for m in C.WALL.finditer(text)
            if not (free and C.PROMOTION.fullmatch(m.group()))
        ),
        None,
    )


def declared_story(soup):
    """The report as the publisher states it in the page's own NewsArticle data."""
    best = ""
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            queue = [json.loads(tag.string or "", strict=False)]
        except ValueError:
            continue
        while queue:
            item = queue.pop()
            if isinstance(item, list):
                queue.extend(item)
            elif isinstance(item, dict):
                queue.append(item.get("@graph") or [])
                body = item.get("articleBody")
                if isinstance(body, str) and len(body) > len(best):
                    best = body
    if re.search(r"<[a-z/]|&\w+;", best, re.I):
        best = BeautifulSoup(best, "html.parser").get_text("\n")
    return best.strip()


def _shingles(text):
    words = re.findall(r"\w+", text.casefold())
    return {tuple(words[i : i + 5]) for i in range(len(words) - 4)}


def choose_story(page, story):
    """Keep the page's paragraphs, with their line breaks, that belong to the story the
    publisher declares. What else the markup held (share prices, a login window, the
    author's biography, other stories) goes. Without them the declared text itself is used."""
    wanted = _shingles(story)
    if len(story.split()) < 60 or not wanted:
        return page
    flat = " ".join(re.findall(r"\w+", story.casefold()))
    own, found = [], set()
    for line in page.split("\n"):
        grams = _shingles(line)
        if grams:
            if len(grams & wanted) >= 0.5 * len(grams):
                own.append(line)
                found |= grams & wanted
        elif (words := " ".join(re.findall(r"\w+", line.casefold()))) and words in flat:
            own.append(line)
    if len(found) < 0.6 * len(wanted):
        return story
    # A declared text that stops mid-sentence is only an excerpt.
    complete = re.search(r"[.!?।\"'”’)\]]\s*$", story)
    return "\n".join(own) if complete or len(found) >= 0.9 * len(_shingles(page)) else page


# The editor's credit closes a story. Reader comments and other stories follow it.
CREDIT = re.compile(r"\(\s*(?:edited by|with inputs? from)\b[^()]{2,90}\)\s*$", re.I)
REFERENCES = re.compile(r"\s*(?:story source|journal references?|cite this page)\s*:", re.I)


def end_of_story(page):
    """Cut what follows the story and lines without a word in them."""
    lines = [line for line in page.split("\n") if re.search(r"[^\W\d_]", line)]
    count = 0
    for i, line in enumerate(lines):
        count += len(line.split())
        if count >= 100 and CREDIT.search(line):
            lines = lines[: i + 1]
            break
        if count >= 100 and REFERENCES.match(line):
            lines = lines[:i]
            break
    # Headlines of other stories, which end without a full stop.
    while len(lines) > 3 and not re.search(r"[.!?।:;\"'”’)\]…]\s*$", lines[-1]):
        lines.pop()
    return "\n".join(lines)


def page_text(html, headings=None):
    soup = BeautifulSoup(html, "html.parser")
    if headings is not None:
        for h1 in soup.select("article h1, main h1, h1")[:3]:
            value = h1.get_text(" ", strip=True)
            if len(value.split()) >= 3:
                headings.append(value)
    visible = soup.get_text(" ", strip=True)
    free = bool(FREE.search(html))
    wall = find_wall(visible, free) or find_wall(html, free)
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
    if PAID.search(visible):
        raise ValueError("unreliable_page")
    story = declared_story(soup)
    for el in soup.select(
        "nav,footer,aside,header,form,script,style,figure,iframe,noscript,button, .byline, .author-bio, .timeline, .sidebar, .related-links, .price-widget, .disclaimer, .related, [data-component=byline-block],"
        "#comments, .comments, .comments-box, .comments-chat, .comment-list, .commentlist, .comment-respond, #disqus_thread"
    ):
        el.decompose()
    # Only small ones: a page can also name the frame of its whole story like this.
    for el in soup.find_all(["div", "section", "p", "a"], class_=PITCH):
        if not el.decomposed and len(el.get_text(" ").split()) < 80:
            el.decompose()
    roots = [
        el
        for el in soup.select("article")
        if not CARD.search(" ".join(el.get("class") or []))
    ]

    def own(p):
        """A page that never closes its <p> nests them. Each keeps only its own words."""
        if not p.find("p"):
            return p.get_text(" ", strip=True)
        words = (s.strip() for s in p.strings if s.find_parent("p") is p)
        return " ".join(s for s in words if s)

    def size(el):
        return sum(len(own(p).split()) for p in el.select("p"))

    root = max(roots, key=size, default=None)
    if root is None or size(root) < 60:
        # An empty or tiny <article> is a wrapper or a card. The story is around it.
        root = max(filter(None, [root, soup.find("main"), soup]), key=size)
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
        page = body.get_text(" ", strip=False).strip()
    else:
        page = "\n".join(filter(None, map(own, root.select("p"))))
    return end_of_story(choose_story(page, story))


BLOCKS = ["p", "div", "li", "blockquote", "tr", "h1", "h2", "h3", "h4", "h5", "h6"]


def feed_text(html):
    """The story as a feed carries it. All of it is the story, and paragraphs may be
    marked with div or br as well as p."""
    soup = BeautifulSoup(html, "html.parser")
    for el in soup.select("script,style,figure,iframe,form,button,noscript"):
        el.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for el in soup.find_all(BLOCKS):
        el.insert_before("\n")
        el.append("\n")
    lines = (" ".join(line.split()) for line in soup.get_text().split("\n"))
    return "\n".join(line for line in lines if line)


def wait_seconds(value):
    try:
        return max(0, int(value))
    except (ValueError, TypeError):
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            return 60


class Robots(RobotFileParser):
    """robots.txt as RFC 9309 defines it: * and $ are wildcards and the longest rule wins.
    Python before 3.14 reads both as plain letters and takes the first rule that fits."""

    def parse(self, lines):
        lines = list(lines)
        super().parse(lines)
        self.agents_rules = {}
        names, heading = [], False
        for line in lines:
            key, _, value = line.split("#", 1)[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if key == "user-agent":
                names = [*names, value.lower()] if heading else [value.lower()]
                heading = True
                self.agents_rules.setdefault(names[-1], [])
            elif key:
                heading = False
                if key in ("allow", "disallow") and value:
                    for name in names:
                        self.agents_rules[name].append((unquote(value), key == "allow"))

    def can_fetch(self, agent, url):
        token = agent.split("/")[0].lower()
        own = [name for name in self.agents_rules if name and name != "*" and name in token]
        rules = [rule for name in own or ["*"] for rule in self.agents_rules.get(name, [])]
        p = urlsplit(url)
        path = unquote((p.path or "/") + ("?" + p.query if p.query else ""))

        def fits(rule):
            pattern = ".*".join(map(re.escape, rule.rstrip("$").split("*")))
            return (re.fullmatch if rule.endswith("$") else re.match)(pattern, path, re.S)

        # Of two rules of the same length the one that allows wins.
        return max(((len(rule), allow) for rule, allow in rules if fits(rule)), default=(0, True))[1]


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
            wait = (
                wait_seconds(r.headers.get("Retry-After"))
                if r.status_code == 429 or "Retry-After" in r.headers
                else 0
            )
            # "Retry-After: 0" on an ordinary redirect asks for no wait at all.
            if r.status_code == 429 or wait > 0:
                self.next[host] = max(self.next[host], time.monotonic() + wait)
                raise ValueError("host_backoff")
            chunks = bytearray()
            for chunk in r.iter_content(65536):
                chunks.extend(chunk)
                if len(chunks) > 2500000:
                    raise ValueError("oversize")
            r._content = bytes(chunks)
            r._content_consumed = True
            return r

    def robots_rules(self, origin):
        url = origin + "/robots.txt"
        # RFC 9309: follow redirects of robots.txt, here only to our own hosts.
        for _ in range(5):
            resp = self.raw(url, C.DELAY)
            if resp.status_code not in (301, 302, 303, 307, 308):
                break
            url = canonical(urljoin(url, resp.headers["Location"]))
            if urlsplit(url).hostname not in self.hosts:
                break
        if resp.status_code not in (200, 404, 410):
            raise FetchFailure("robots_unavailable", resp.status_code)
        rules = Robots()
        rules.parse(resp.text.splitlines() if resp.status_code == 200 else [])
        return rules

    def get(self, url, **kwargs):
        for _ in range(4):
            url = canonical(url)
            p = urlsplit(url)
            if p.hostname not in self.hosts or self.blocked(url):
                raise ValueError("blocked")
            origin = p.scheme + "://" + p.netloc
            if origin not in self.robots:
                self.robots[origin] = self.robots_rules(origin)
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
                raise FetchFailure("source_unavailable", resp.status_code)
            if not resp.encoding or resp.encoding.lower() == "iso-8859-1":
                resp.encoding = "utf-8"
            self.cache[key] = resp
            while len(self.cache) > 8:
                self.cache.popitem(last=False)
            return resp
        raise ValueError("redirect_limit")
