from unittest.mock import Mock
import current_affairs as news
from acenews import publication as pub
from test_pipeline import synthetic


def test_scheduled_end_to_end(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    monkeypatch.setattr(news, "GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(news, "MAX_ARTICLES", 1)
    monkeypatch.setattr(news.time, "sleep", lambda t: None)
    db = Mock()
    db.collection.return_value.select.return_value.stream.return_value = []
    db.collection.return_value.order_by.return_value.limit.return_value.select.return_value.stream.return_value = []
    db.collection.return_value.where.return_value.select.return_value.stream.return_value = []
    monkeypatch.setattr(news, "initialize_firebase", lambda: db)

    def get(self, url):
        if "feeder" not in url:
            return Mock(content=b"<rss><channel/></rss>")
        return Mock(
            content=b"""<rss version="2.0"><channel><item><title>Supreme Court orders constitutional review of Parliament election rules in India</title><link>https://www.thehindu.com/test-news</link><description>A new constitutional amendment from Parliament will undergo judicial review by the Supreme Court of India during the winter session.</description></item></channel></rss>"""
        )

    monkeypatch.setattr(pub.Crawler, "get", get)

    def generate(*a, **kw):
        data, private = synthetic()
        return data, private

    monkeypatch.setattr(pub, "generate", generate)
    save = Mock()
    monkeypatch.setattr(pub.S, "save", save)
    news.main()
    save.assert_called_once()
    assert save.call_args.args[2]["quality_report"]["passed"]
    assert "source_title" not in save.call_args.args[2]
