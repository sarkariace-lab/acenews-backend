from unittest.mock import Mock
import pytest
from acenews.fetch import Crawler, Robots, clean, page_text, wait_seconds


def test_disallow(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    c = Crawler(["example.org"])
    c.raw = Mock(
        return_value=Mock(
            status_code=200, text="User-agent: AceNewsBot\nDisallow: /paid"
        )
    )
    with pytest.raises(ValueError, match="robots_denied"):
        c.get("https://example.org/paid/a")
    assert c.raw.call_count == 1
    assert c.agent == "AceNewsBot/1.0 (+contact: test@example.org)"


def test_restricted():
    for html in (
        '<script>{"isAccessibleForFree":false}</script>',
        "Upgrade and Unlock",
        "Premium Stories",
        "Subscribe to read",
    ):
        with pytest.raises(ValueError):
            page_text(html)
    assert clean("Keep this. Upgrade and Unlock to subscribe.") == "Keep this."
    assert wait_seconds("33") == 33


def test_explicit_story_body_prevents_sidebar_only_evidence():
    html = """<article><p>Stale budget link</p><div class="articleBody">
         A new survey began on Monday.<br>Sampling continues <b>weekly</b>.
         <div class="disclaimer"><p>Promotional paragraph</p></div>
         <span hidden>Hidden link</span></div><p>Last year in markets</p></article>"""
    text = page_text(html)
    assert "A new survey" in text and "weekly" in text
    assert not any(s in text for s in ("Stale", "Promotional", "Hidden", "Last year"))
    with pytest.raises(ValueError, match="restricted"):
        page_text("<p>Subscribe to continue</p>" + html)


STORY = [
    "The Supreme Court on Tuesday upheld the law on tribunal appointments, saying the selection panel keeps the power of the judges intact.",
    "The bench of five judges said the four year term of members does not breach the independence of the tribunals in any way.",
    "It asked the government to fill the vacant posts within three months and to file a report on the steps taken by then.",
]


def test_author_card_is_not_the_story():
    html = (
        '<article class="author-card"><p>Senior reporter who has covered courts, law and policy for twenty years at the paper.</p></article>'
        '<article class="story">' + "".join(f"<p>{p}</p>" for p in STORY) + "</article>"
        '<article class="related-teaser"><p>Another headline from the paper that belongs to a different report altogether.</p></article>'
    )
    text = page_text(html)
    assert all(p in text for p in STORY) and "Senior reporter" not in text and "Another headline" not in text


def declared(body, page, extra=""):
    import json

    data = json.dumps({"@type": "NewsArticle", "articleBody": body})
    return f'<script type="application/ld+json">{data}</script>{extra}<main>{page}</main>'


def test_declared_text_replaces_a_page_without_paragraphs():
    text = page_text(declared(" ".join(STORY), "<div>Loading</div>"))
    assert text == " ".join(STORY)
    # HTML inside the declared text is removed.
    text = page_text(declared("".join(f"<p>{p}</p>" for p in STORY), "<div>Loading</div>"))
    assert "<p>" not in text and STORY[2] in text


def test_declared_text_wins_over_a_page_that_buries_the_story():
    noise = "".join(f"<p>Trending item number {i} with many words that say nothing about the ruling at all.</p>" for i in range(40))
    page = "".join(f"<p>{p}</p>" for p in STORY) + noise
    assert page_text(declared(" ".join(STORY), page)) == "\n".join(STORY)
    # An excerpt that stops in the middle of a sentence never replaces the page.
    cut = " ".join(STORY)[:-30]
    assert "Trending item" in page_text(declared(cut, page))


def test_page_paragraphs_are_kept_when_they_hold_the_declared_text():
    page = "".join(f"<p>{p}</p>" for p in STORY)
    assert page_text(declared(" ".join(STORY), page)) == "\n".join(STORY)


def test_share_prices_and_login_windows_are_not_the_story():
    page = (
        "<p>-446.26</p><p>+\xa0304.00</p>"
        + "".join(f"<p>{p}</p>" for p in STORY)
        + "<p>Published on December 22, 2026</p>"
        + "<p>Oops! Looks like you have exceeded the limit to bookmark the image. Remove some.</p>"
    )
    assert page_text(declared(" ".join(STORY), page)) == "\n".join(STORY)
    # Without a declared story the bare figures still go.
    assert not page_text(f"<main>{page}</main>").startswith("-446")


def test_reader_comments_and_later_stories_are_cut():
    long = " ".join(STORY * 2)
    page = (
        f"<article><p>{long}</p><p>The hearing resumes in January. (Edited by Asha Rao)</p>"
        "<p>Another report about something else follows here on the page.</p>"
        '<div id="comments"><p>All leaders must read this, great news!</p></div></article>'
    )
    text = page_text(page)
    assert text.endswith("(Edited by Asha Rao)") and "All leaders" not in text


def test_subscription_box_after_a_story_is_dropped_but_not_the_story():
    story = "".join(f"<p>{p}</p>" for p in STORY * 2)
    box = (
        '<div class="tp-subscribe-box"><p class="tp-description">You read our articles closely. '
        "Get weekly notes from the editor, the chance to write under your own byline, and more.</p></div>"
    )
    text = page_text(f'<main class="page"><div class="subscriber-story">{story}</div>{box}</main>')
    assert text.endswith(STORY[-1]) and STORY[0] in text and "byline" not in text


def test_source_and_citation_block_after_a_story_is_cut():
    page = f"<main><p>{' '.join(STORY * 2)}</p>" + (
        "<p><strong>Story Source:</strong></p><p>Materials provided by a university. "
        "Note: Content may be edited for style and length.</p>"
        "<p><strong>Cite This Page</strong>:</p></main>"
    )
    text = page_text(page)
    assert text.endswith(STORY[-1]) and "Materials provided" not in text


def test_headlines_after_the_story_are_dropped():
    page = "".join(f"<p>{p}</p>" for p in STORY) + "<p>Water Defies Expectations</p><p>A New Approach to Therapy</p>"
    assert page_text(f"<main>{page}</main>") == "\n".join(STORY)


def test_empty_article_wrapper_does_not_hide_the_story():
    body = "".join(f"<p>{p}</p>" for p in STORY)
    html = f'<main><div><p>Share</p>{body}</div><article class="node"></article></main>'
    assert STORY[0] in page_text(html) and STORY[2] in page_text(html)


def test_unclosed_paragraphs_are_not_read_twice():
    page = "<article><div>" + "".join(f"<p>{p}" for p in STORY) + "</div></article>"
    assert page_text(page) == "\n".join(STORY)


def test_free_page_may_advertise_the_paid_tier_in_its_menu():
    page = "<div>Premium Stories</div>" + "".join(f"<p>{p}</p>" for p in STORY)
    free = '<script>{"isAccessibleForFree": true}</script>'
    assert STORY[0] in page_text(free + page)
    for html in (page, free + page + "<p>Subscribe to continue</p>",
                 '<script>{"isAccessibleForFree": false}</script>' + page):
        with pytest.raises(ValueError, match="restricted"):
            page_text(html)


class Reply:
    def __init__(self, status=200, body=b"", **headers):
        self.status_code, self.body = status, body
        self.headers = {k.replace("_", "-"): v for k, v in headers.items()}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def iter_content(self, _):
        return [self.body]


def test_zero_retry_after_on_an_ordinary_reply_is_not_a_back_off(monkeypatch):
    from acenews import fetch

    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    monkeypatch.setattr(fetch.time, "sleep", lambda s: None)
    c = Crawler(["example.org"])
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **k: Reply(301, Retry_After="0"))
    assert c.raw("https://example.org/a", 0).status_code == 301
    for reply in (Reply(429), Reply(503, Retry_After="120")):
        monkeypatch.setattr(fetch.requests, "get", lambda *a, **k: reply)
        with pytest.raises(ValueError, match="host_backoff"):
            Crawler(["example.org"]).raw("https://example.org/a", 0)


def test_redirected_robots_file_is_followed_only_to_our_hosts(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")

    def crawler(target):
        c = Crawler(["example.org", "www.example.org"])
        pages = {
            "https://example.org/robots.txt": Mock(status_code=301, headers={"Location": target}),
            "https://www.example.org/robots.txt": Mock(status_code=200, text="User-agent: *\nDisallow: /paid"),
            "https://example.org/a": Mock(status_code=200, is_redirect=False, encoding="utf-8"),
        }
        c.raw = Mock(side_effect=lambda url, delay: pages[url])
        return c

    c = crawler("https://www.example.org/robots.txt")
    assert c.get("https://example.org/a").status_code == 200
    with pytest.raises(ValueError, match="robots_denied"):
        c.get("https://example.org/paid")
    with pytest.raises(ValueError, match="robots_unavailable"):
        crawler("https://elsewhere.example/robots.txt").get("https://example.org/a")


ROBOTS = """
User-agent: *
Disallow: /admin/
Disallow: */news/   # lists
Disallow: /*?page=
Disallow: /*.pdf$
Disallow: /story/
Allow: /story/open/
Crawl-delay: 2

User-agent: NewsReader
User-agent: AceNewsBot
Disallow: /private/

User-agent: Feedfetcher-Google
Allow: /feed/
"""


@pytest.mark.parametrize("path, allowed", [
    ("/feed/en/news/all.xml", False),
    ("/feed/en/newsletter.xml", True),
    ("/en/story/2026/12", True),
    ("/list?page=2", False),
    ("/list?pages=2", True),
    ("/file.pdf", False),
    ("/file.pdf?download=1", True),
    ("/story/a", False),
    ("/story/open/a", True),
    ("/admin/x", False),
])
def test_wildcards_and_the_longest_rule_of_a_robots_file(path, allowed):
    """Python 3.11 on the runner reads */news/ as plain text and allowed what it forbids."""
    rules = Robots()
    rules.parse(ROBOTS.splitlines())
    assert rules.can_fetch("OtherBot/1.0", "https://example.org" + path) is allowed
    assert rules.crawl_delay("OtherBot/1.0") == 2


def test_a_group_for_our_own_agent_replaces_the_general_one():
    rules = Robots()
    rules.parse(ROBOTS.splitlines())
    agent = "AceNewsBot/1.0 (+contact: test@example.org)"
    assert rules.can_fetch(agent, "https://example.org/admin/x")
    assert not rules.can_fetch(agent, "https://example.org/private/x")
    empty = Robots()
    empty.parse([])
    assert empty.can_fetch(agent, "https://example.org/anything")
