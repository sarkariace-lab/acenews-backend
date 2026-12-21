from unittest.mock import Mock
from acenews import media as M
import image_client as client


def response():
    url = "https://upload.wikimedia.org/wikipedia/commons/1/12/Example.jpg"
    page = "https://commons.wikimedia.org/wiki/File:Example.jpg"
    return dict(
        schema_version=M.VERSION,
        status="success",
        image=dict(
            source="wikimedia",
            asset_id="42",
            fetched_at="2026-01-01",
            url=url,
            image_url=url,
            image_width=1200,
            image_height=800,
            image_credit="Author / Wikimedia Commons",
            credit_text="Author / Wikimedia Commons",
            image_photographer="Author",
            credit_url=page,
            image_source_url=page,
            image_license="CC BY 4.0",
            image_license_url="https://creativecommons.org/licenses/by/4.0/",
            image_type="subject_file_photo",
            image_alt="Parliament House",
            image_selection_version="editorial-v6",
            image_is_event_photo=False,
            image_fallback_urls=[],
            image_label="File photograph · Parliament",
            unknown="drop",
        ),
    )


def test_resolves_once_before_publish(monkeypatch):
    monkeypatch.setenv("ACENEWS_IMAGE_API_TOKEN", "fixture")
    call = Mock(return_value=Mock(status_code=200, json=response))
    monkeypatch.setattr(client.requests, "post", call)
    story = dict(
        article_id="abc",
        title="Parliament opens",
        brief="New session",
        content="private",
        link="https://example.org/",
    )
    update = client.resolve_article_image(story)
    payload = call.call_args.kwargs["json"]
    assert call.call_count == 1
    assert (payload["title"], payload["brief"]) == (story["title"], story["brief"])
    assert "content" not in payload and "link" not in payload
    assert update["image_provider"] == "wikimedia" and "unknown" not in update["image"]
    assert update == M.legacy(update["image"]) and M.valid(update["image"])
    assert not M.valid(dict(update["image"], image_credit="someone else"))


def test_rejects_spoofs_and_mismatched_licenses():
    for changes in (
        dict(
            image_url="https://upload.wikimedia.org/wikipedia/en/1/X.jpg",
            url="https://upload.wikimedia.org/wikipedia/en/1/X.jpg",
        ),
        dict(image_license_url="https://creativecommons.org/licenses/by-nc/4.0/"),
        dict(image_type="person_file_photo"),
        dict(image_is_event_photo=True),
        dict(image_credit="forged"),
        dict(image_fallback_urls=["https://other.example/1.jpg"]),
        dict(image_type="publisher_photo"),
    ):
        result = response()
        result["image"].update(changes)
        assert not client.image_update(result)


def test_photo_and_credits_commit_with_the_article(monkeypatch):
    from acenews import storage
    from test_education import DB, Snapshot, transactional
    from test_pipeline import synthetic

    db = DB()
    monkeypatch.setattr(storage.firestore, "transactional", transactional)
    monkeypatch.setattr(
        Snapshot, "exists", property(lambda s: s.data is not None), raising=False
    )
    monkeypatch.setenv("ACENEWS_IMAGE_API_TOKEN", "fixture")
    result = response()
    result["image"].update(image_title="Parliament House", image_subject_kind="building")
    call = Mock(return_value=Mock(status_code=200, json=lambda: result))
    monkeypatch.setattr(client.requests, "post", call)

    article, private = synthetic()
    update = client.resolve_article_image(article)
    article.update(update)
    storage.save(db, article["id"], article, private)

    assert len(db.commits) == 1 and call.call_count == 1
    saved = db.data["current_affairs/" + article["id"]]
    assert saved["title"] == article["title"] and saved["status"] == "published"
    assert set(update) == set(client.IMAGE_FIELDS)
    assert saved["image"]["image_selection_version"] == "editorial-v6"
    assert saved["image"]["image_title"] == "Parliament House"
    for key in ("image_url", "image_credit", "image_source_url", "image_license",
                "image_license_url", "image_photographer"):
        assert saved[key] == saved["image"][key] == result["image"][key]
    assert "fixture" not in str(saved["image"])


def test_cold_start_retries_same_story_then_uses_final_photo(monkeypatch):
    monkeypatch.setenv("ACENEWS_IMAGE_API_TOKEN", "fixture")
    monkeypatch.setattr(client.time, "sleep", lambda _: None)
    call = Mock(side_effect=[client.requests.Timeout(), Mock(status_code=200, json=response)])
    monkeypatch.setattr(client.requests, "post", call)
    update = client.resolve_article_image(dict(id="abc", title="Parliament opens"))
    assert update["image_provider"] == "wikimedia"
    assert call.call_count == 2 and call.call_args_list[0] == call.call_args_list[1]
