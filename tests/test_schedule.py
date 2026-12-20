from unittest.mock import Mock
import current_affairs as news
from acenews import publication as pub
from test_acebrain import run as reviewed_story


def test_scheduled_end_to_end(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    monkeypatch.setattr(news, "GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(news, "MAX_ARTICLES", 1)
    monkeypatch.setattr(news.time, "sleep", lambda t: None)
    db = Mock()
    db.collection.return_value.where.return_value.limit.return_value.stream.return_value = (
        []
    )
    db.collection.return_value.select.return_value.stream.return_value = []
    db.collection.return_value.order_by.return_value.limit.return_value.select.return_value.stream.return_value = (
        []
    )
    db.collection.return_value.where.return_value.select.return_value.stream.return_value = (
        []
    )
    monkeypatch.setattr(news, "initialize_firebase", lambda: db)

    def get(self, url):
        if url.endswith("/test-news"):
            return Mock(
                text="<article>"
                + "".join(
                    f"<p>The Supreme Court has taken up a constitutional question about how Parliament can change electoral rules during a winter session in district {i}.</p>"
                    for i in range(14)
                )
                + "</article>"
            )
        if "feeder" not in url:
            return Mock(content=b"<rss><channel/></rss>")
        return Mock(
            content=b"""<rss version="2.0"><channel><item><title>Supreme Court orders constitutional review of Parliament election rules in India</title><link>https://www.thehindu.com/test-news</link><description>A new constitutional amendment from Parliament will undergo judicial review by the Supreme Court of India during the winter session.</description></item></channel></rss>"""
        )

    monkeypatch.setattr(pub.Crawler, "get", get)

    def generate(*a, **kw):
        _, data, private = reviewed_story()
        return data, private

    monkeypatch.setattr(pub, "generate", generate)

    # Simulate read-back from the very same payload the schedule writes.
    def persist(db, uid, data, private):
        db.collection.return_value.document.return_value.get.return_value.to_dict.return_value = (
            data
        )

    save = Mock(side_effect=persist)
    monkeypatch.setattr(pub.S, "save", save)
    news.main()
    save.assert_called_once()
    assert save.call_args.args[2]["quality_report"]["passed"]
    assert "source_title" not in save.call_args.args[2]
    assert save.call_args.args[2]["content_version"] == "acebrain_study_v2"
    assert save.call_args.args[2]["quiz_question_count"] == 5
