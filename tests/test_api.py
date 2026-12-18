from unittest.mock import Mock
from acenews import storage as S, takedown
import main
from test_pipeline import synthetic


def test_takedown_and_visibility(monkeypatch, tmp_path):
    db = Mock()
    db.batch.return_value = Mock()
    monkeypatch.setattr(S, "pages", lambda *args: [])
    row, _ = synthetic()
    row["source"] = "The Hindu"
    assert main.public(row, set())
    assert not main.public(dict(row, image_url="https://publisher.example/x"), set())
    assert not main.public(dict(row, status="held"), set())
    key = takedown.take(db, url=row["link"], backup=tmp_path / "out")
    assert S.blocked({key}, row["link"] + "?tracking=1", row["source"])
    assert not main.public(row, {key})
    assert db.batch.return_value.commit.called


def test_report(monkeypatch):
    db = Mock()
    monkeypatch.setattr(S, "database", lambda: db)
    monkeypatch.setattr(S, "blocklist", lambda _: set())
    c = main.app.test_client()
    assert c.get("/v1/config").json["features"] == {"ask_ace": False}
    assert c.get("/v1/sources").json[0]["base_url"]
    for i in range(6):
        r = c.post("/v1/report", json=dict(article_id="valid", reason="copyright"))
        assert r.status_code == (201 if i < 5 else 429)
    assert db.collection.return_value.document.return_value.create.call_count == 5


def test_publisher_block_also_hides_story_sections():
    key = S.keys("https://example.org/x", "The Hindu")[1]
    assert S.blocked({key}, "https://example.org/y", "The Hindu Science")
    assert not S.blocked({key}, "https://example.org/z", "Independent")
