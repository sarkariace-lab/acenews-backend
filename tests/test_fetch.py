from unittest.mock import Mock
import pytest
from acenews.fetch import Crawler, clean, page_text, wait_seconds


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
