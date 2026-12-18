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
