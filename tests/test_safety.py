from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from acenews import storage as S, editor as E, media as M, pipeline as P, fetch
from test_pipeline import synthetic, ROW, F, RAW
from test_education import DB, Snapshot, transactional
from image_client import image_update
import backfill_compliance as job


def test_atomic_write_and_block_race(monkeypatch):
    db = DB()
    a, p = synthetic()
    monkeypatch.setattr(S.firestore, "transactional", transactional)
    monkeypatch.setattr(
        Snapshot, "exists", property(lambda s: s.data is not None), raising=False
    )
    S.save(db, "one", a, p)
    assert len(db.commits) == 1 and "source_title" not in db.data["current_affairs/one"]
    with pytest.raises(RuntimeError, match="stale"):
        S.save(db, "one", a, p)
    db.data["_blocks/" + S.keys(p["link"], p["source"])[0]] = {"blocked": True}
    with pytest.raises(RuntimeError, match="blocked"):
        S.save(db, "two", a, p)
    assert "current_affairs/two" not in db.data


def test_fallback_and_bad_quiz():
    a, p = synthetic()
    gen = Mock()
    f = {
        **F,
        "who": ["Ocean Institute"],
        "what": ["82 successful candidates", "reef research programme"],
    }
    row = {**ROW, "title": "Parliament debates a marine science proposal"}
    d = {k: a.get(k) for k in P.BODY["properties"]}
    d.update(
        title=row["title"],
        story_title=row["title"],
        brief="Ocean Institute recorded 82 passes in its June examinations.",
        content="Research focused on restoring damaged reef habitats along the coast.",
    )
    gen.ask.side_effect = [f, d.copy(), d.copy(), d.copy()]
    gen.translate.return_value = dict(
        a["localizations"]["hi"],
        content="अनुसंधान का लक्ष्य प्रवाल भित्तियों के आवास को बहाल करना था।",
    )
    gen.quiz.side_effect = ValueError("malformed quiz")
    out, _ = P.process(
        row, RAW, gen, resolve=lambda a: M.legacy(M.generated("science", "one"))
    )
    assert (
        gen.ask.call_count == 4 and "Rephrase completely" in gen.ask.call_args.args[0]
    )
    assert out["status"] == "published", out
    assert out["title"] != row["title"] and out["quiz"] is None and out["exam_relevant"]


def test_backfill_dry_resume(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    db = Mock()
    gen = Mock(enabled=False)
    monkeypatch.setattr(S, "prior_articles", lambda d: {})
    monkeypatch.setattr(S, "blocklist", lambda d: set())
    monkeypatch.setattr(
        S,
        "pages",
        lambda c: [Mock(id=k, to_dict=lambda: {"is_active": True}) for k in ["a", "b"]],
    )
    save = Mock()
    monkeypatch.setattr(S, "save", save)
    assert job.run(db, gen, 1)["processed"] == 1
    assert job.run(db, gen, resume=True)["processed"] == 1
    assert not save.called
    with pytest.raises(ValueError):
        job.run(db, gen, apply=True)


def test_a_photo_belongs_to_one_story_for_good(monkeypatch):
    # The user's wish of 2026-12-25: a photo that was used is never used again in the app.
    db = DB()
    m = {"source": "pexels", "asset_id": "photo-42"}
    now = [100.0]
    monkeypatch.setattr(S.time, "time", lambda: now[0])

    def add(uid):
        tx = db.transaction()
        allowed = S.reserve(db, tx, m, uid)
        tx.commit()
        return allowed

    assert add("a") and add("a") and not add("b")
    now[0] += 400 * 86400
    assert add("a") and not add("b")


def test_redirect_and_robots_cache(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    c = fetch.Crawler(["example.org"])
    response = Mock(is_redirect=False, status_code=200, encoding="utf-8")
    c.raw = Mock(
        side_effect=[
            Mock(status_code=404),
            response,
            Mock(is_redirect=True, headers={"Location": "https://other.example/"}),
        ]
    )
    for _ in range(2):
        assert c.get("https://example.org/one") is response
    assert c.raw.call_count == 2 and all("example.org" not in key for key in c.cache)
    with pytest.raises(ValueError, match="blocked"):
        c.get("https://example.org/two")


def test_credit_and_fallback_url_spoof():
    m = M.generated("general", "one")
    result = dict(
        schema_version=M.VERSION,
        status="success",
        image={**m, "image_fallback_urls": ["https://publisher.example/bad"]},
    )
    assert "publisher.example" not in str(image_update(result))
    result["image"]["author_url"] = "https://publisher.example/bad"
    assert not image_update(result)
