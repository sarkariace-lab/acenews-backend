from sanitize_legacy import patch
from collections import Counter
from migrate_images import replacement


def test_cleanup_only_unsafe_fields():
    item = {
        "title": "A safe title",
        "quiz_status": "pending",
        "translation_status": "ready",
        "source_text": "Test only",
        "is_active": True,
    }
    edits = patch(item, Counter())
    assert edits["quiz_status"] is None and edits["source_text"] is None
    assert not set(edits) & {"is_active", "title", "translation_status"}
    updated, _ = replacement(
        "current_affairs",
        "id",
        {**item, "image_original_url": "https://publisher.example/s.jpg"},
    )
    assert "publisher.example" not in str(updated)
    assert replacement("current_affairs", "id", updated)[1] == 0


def test_legacy_card_cleanup():
    item = {
        "date": "2026-01-01",
        "facts": [{"fact": "Synthetic", "why_it_matters": "Common Prelims theme."}],
    }
    updates = patch(item, Counter())
    assert updates["facts"][0]["why_it_matters"] is None
    assert updates["facts"][0]["fact"] == "Synthetic"


def test_audit_cannot_activate_legacy_or_change_text():
    import audit_legacy as audit

    old = dict(is_active=True, title="Test headline for", brief="Sign in to subscribe.")
    edits = audit.plan("current_affairs", old, Counter())
    assert edits["status"] == "held" and "title" not in edits
    assert not audit.plan("current_affairs", {**old, **edits}, Counter())


def test_audit_preserves_story_ids_and_credits():
    import audit_legacy as audit

    good = dict(
        id="a",
        title="New research on organisms",
        fact="Studies found new organisms.",
        image={"url": "card"},
        subject="Science",
    )
    old = dict(
        is_active=True,
        facts=[good, dict(good, id="b", fact="Premium Stories")],
        subjects=[dict(name="Science")],
    )
    edits = audit.plan("science_facts", old, Counter())
    assert edits["facts"] == [good] and edits["subjects"][0]["cover_url"] == "card"
