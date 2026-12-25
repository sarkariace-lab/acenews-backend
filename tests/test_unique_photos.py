"""No photo comes twice: the record of used photos, the edition and the repair after it."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import image_client
import repair_images as job
from acenews import media as M, photos, publication as pub, storage as S
from test_education import DB, Collection, Ref, Snapshot, Tx, transactional
from test_published_photo import response

FILES = "https://commons.wikimedia.org/wiki/File:"


def photo(name, **more):
    """Image fields for a story, as the image service returns them."""
    result = response()
    page, url = FILES + name + ".jpg", f"https://upload.wikimedia.org/wikipedia/commons/1/12/{name}.jpg"
    result["image"].update(url=url, image_url=url, credit_url=page, image_source_url=page, asset_id=name, image_subject=name, **more)
    fields = image_client.image_update(result)
    assert M.valid(fields["image"])
    return fields


def key(name):
    return photos.photo_key("wikimedia", name, FILES + name + ".jpg")


class World(DB):
    """The database of test_education with the queries and updates that this job needs."""

    def collection(self, path):
        return Query(self, path)

    def transaction(self):
        return Transaction(self)


class Query(Collection):
    def where(self, filter):
        self.live = True
        return self

    def order_by(self, field, direction=None):
        self.latest = True
        return self

    def select(self, fields):
        return self

    def stream(self):
        n, self.n = self.n, 10_000
        docs = super().stream()
        if getattr(self, "live", False):
            docs, n = [d for d in docs if d.data.get("is_active")], 10_000
        if getattr(self, "latest", False):
            docs.sort(key=lambda d: -d.data["updated_at"])
        return docs[:n]


class Transaction(Tx):
    def update(self, ref, data):
        self.ops.append(("update", ref, data, None))

    def commit(self):
        updates = [op for op in self.ops if op[0] == "update"]
        self.ops = [op for op in self.ops if op[0] != "update"]
        for _, ref, data, _ in updates:
            old = self.db.data[ref.path]
            self.db.data[ref.path] = {k: v for k, v in {**old, **deepcopy(data)}.items() if v is not DELETE}
        super().commit()


DELETE = object()


@pytest.fixture
def world(monkeypatch, tmp_path):
    from firebase_admin import firestore

    for module in (S.firestore, firestore):
        monkeypatch.setattr(module, "transactional", transactional)
        monkeypatch.setattr(module, "DELETE_FIELD", DELETE)
    monkeypatch.chdir(tmp_path)
    db = World()
    db.project = "acenews-a8c01"
    return db


def put(db, uid, fields, minute, **more):
    db.data["current_affairs/" + uid] = dict(
        title=f"Story {uid}", brief="Summary", content="Text", category="National", topic="polity", link="https://example.org/" + uid, is_active=True,
        quality_report={"passed": True}, published_at_millis=minute, updated_at=minute, **fields, **more)


def service(monkeypatch, names):
    """The image service: gives these photos one after the other, and notes what it was told."""
    asked = []
    names = iter(names)

    def resolve(article, *, refresh=False, used="", recent=()):
        asked.append(SimpleNamespace(id=article["id"], used=used, recent=list(recent)))
        name = next(names)
        return photo(name) if name else M.legacy(M.generated("polity", article["id"]))

    monkeypatch.setattr(image_client, "resolve_article_image", resolve)
    return asked


def test_a_key_is_found_only_where_one_begins():
    keys = "00000001" + "23456789"
    assert photos.holds(keys, "23456789ffff") and photos.holds(keys, "00000001")
    assert not photos.holds(keys, "00000123") and not photos.holds("", "00000001")
    assert photos.holds("a1111111" + "11111111", "1111111100000000")


def test_the_service_is_told_what_is_used(monkeypatch):
    monkeypatch.setenv("ACENEWS_IMAGE_API_TOKEN", "fixture")
    call = Mock(return_value=Mock(status_code=200, json=response))
    monkeypatch.setattr(image_client.requests, "post", call)
    image_client.resolve_article_image(dict(id="a", title="Story"))
    assert not {"used", "recent"} & set(call.call_args.kwargs["json"])
    image_client.resolve_article_image(dict(id="a", title="Story"), used="0123abcd", recent=["India Gate"] * 300)
    sent = call.call_args.kwargs["json"]
    assert sent["used"] == "0123abcd" and len(sent["recent"]) == 100


def test_every_story_of_a_run_hears_about_the_ones_before(monkeypatch):
    asked = service(monkeypatch, ["Gate", "Fort", None])
    book = photos.Photos("0" * 8, ["Old"])
    for uid in ("a", "b", "c"):
        book.resolve(dict(id=uid, topic="polity"))
    assert asked[0].used == "0" * 8 and asked[0].recent == ["Old"]
    assert asked[1].used == "0" * 8 + key("Gate")[:8] and asked[1].recent == ["Old", "Gate"]
    assert asked[2].used.endswith(key("Fort")[:8]) and len(book.keys) == 24       # a card is no photo


def test_a_used_photo_from_an_older_service_becomes_a_card(monkeypatch):
    service(monkeypatch, ["Gate", "Gate"])
    book = photos.Photos()
    assert book.resolve(dict(id="a", topic="polity"))["image"]["source"] == "wikimedia"
    fields = book.resolve(dict(id="b", topic="polity"))
    assert fields["image"]["source"] == "generated" and fields == M.legacy(fields["image"])


def test_the_record_begins_with_all_used_photos_and_the_latest_subjects(world):
    world.data["_media_usage/index"] = {"keys": key("Fort")[:8]}
    put(world, "new", photo("Gate"), 9)
    put(world, "old", photo("Lake"), 1)
    put(world, "card", M.legacy(M.generated("polity", "card")), 5)
    book = photos.Photos.load(world)
    assert [photos.holds(book.keys, key(n)) for n in ("Fort", "Gate", "Lake", "Hill")] == [True, True, True, False]
    assert list(book.recent) == ["Lake", "Gate"]        # the newest last


def test_a_record_that_cannot_be_read_never_stops_an_edition(capsys):
    broken = Mock()
    broken.collection.side_effect = ConnectionError("the line was lost")
    assert photos.Photos.load(broken).keys == ""
    assert "PHOTO RECORD NOT READ ConnectionError" in capsys.readouterr().out
    assert photos.Photos.load(Mock()).keys == ""


def reserve(db, name, story):
    tx = db.transaction()
    allowed = S.reserve(db, tx, photo(name)["image"], story)
    tx.commit()
    return allowed


def test_the_record_gives_a_photo_to_one_story(world):
    assert reserve(world, "Gate", "a") and reserve(world, "Gate", "a") and not reserve(world, "Gate", "b")
    assert reserve(world, "Fort", "b")
    assert world.data["_media_usage/index"]["keys"] == key("Gate")[:8] + key("Fort")[:8]
    # A photo of the time before the record has no owner, but some story shows it.
    world.data["_media_usage/index"]["keys"] += key("Lake")[:8]
    assert not reserve(world, "Lake", "c") and "_media_usage/" + key("Lake") not in world.data
    card = M.generated("polity", "x")
    assert S.reserve(world, world.transaction(), card, "a") and S.reserve(world, world.transaction(), card, "b")


def test_an_edition_asks_with_its_record(monkeypatch):
    seen = {}
    monkeypatch.setattr(pub.S, "blocklist", lambda db: set())
    monkeypatch.setattr(pub.S, "prior_articles", lambda db: {})
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    monkeypatch.setattr(pub, "evidence", lambda *a: "report")
    monkeypatch.setattr(pub.P, "process", lambda *a, **k: (seen.update(k), (pub.P.held("gate"), {}))[1])
    for publish in ("1", "0"):
        seen.clear()
        monkeypatch.setenv("ACENEWS_PUBLISH", publish)
        run = pub.Run(Mock(), Mock(remaining=10))
        run.history = Mock()
        run.process(dict(id="x", source="DD News", link="https://ddnews.gov.in/x", title="Story"))
        # A preview shows cards and uses up no photo.
        assert (seen["resolve"] == run.photos.resolve) == (publish == "1")


def test_the_repair_gives_every_story_its_own_photo(world, monkeypatch, capsys):
    put(world, "1-old", photo("Gate"), 1)
    put(world, "2-card", M.legacy(M.generated("polity", "2-card")), 2)
    put(world, "3-gate", photo("Gate"), 3)
    put(world, "4-fort", photo("Fort"), 4)
    put(world, "5-card", M.legacy(M.generated("polity", "5-card")), 5)
    put(world, "6-hidden", photo("Gate"), 6)
    world.data["current_affairs/6-hidden"]["is_active"] = False
    before = deepcopy(world.data)
    asked = service(monkeypatch, ["Lake", "Hill", "Dam"])
    report = job.repair(world, 100, pause=0)
    assert [a.id for a in asked] == ["1-old", "2-card", "5-card"]           # the newer story keeps Gate
    assert all(photos.holds(asked[0].used, key(n)) for n in ("Gate", "Fort"))
    shown = {uid: world.data["current_affairs/" + uid]["image_subject"] for uid in ("1-old", "2-card", "3-gate", "4-fort", "5-card")}
    assert shown == {"1-old": "Lake", "2-card": "Hill", "3-gate": "Gate", "4-fort": "Fort", "5-card": "Dam"}
    assert {k: report[k] for k in ("stories", "own_photo", "need_photo", "updated", "still_missing", "conflict")} == {
        "stories": 5, "own_photo": 2, "need_photo": 3, "updated": 3, "still_missing": 0, "conflict": 0}
    assert len(world.data["_media_usage/index"]["keys"]) == 5 * 8
    for path, story in before.items():
        text = {k: v for k, v in story.items() if not k.startswith("image") and k != "photo_id"}
        assert {k: world.data[path][k] for k in text} == text
        assert M.legacy(world.data[path]["image"]).items() <= world.data[path].items()
    assert world.data["current_affairs/6-hidden"] == before["current_affairs/6-hidden"]
    assert "IMAGE COVERAGE" in capsys.readouterr().out
    # A second run finds nothing to do, and later stories cannot get one of these photos.
    after = deepcopy(world.data)
    assert job.repair(world, 100, pause=0)["need_photo"] == 0 and world.data == after and len(asked) == 3
    assert not reserve(world, "Gate", "another") and not reserve(world, "Dam", "another")


def test_a_slow_photo_is_exchanged_once_there_is_a_fast_one(world, monkeypatch):
    def pixabay(name):
        """As the service returns it: served by our own server."""
        page, url = f"https://pixabay.com/photos/{name}/", f"{M.C.BASE}/api/v1/pixabay/{name}/{'a' * 32}.jpg"
        result = response()
        result["image"].update(source="pixabay", asset_id=name, url=url, image_url=url, credit_url=page, image_source_url=page, image_subject="port",
                               image_type="representative_photo", image_license="Pixabay Content License",
                               image_license_url="https://pixabay.com/service/license-summary/")
        return image_client.image_update(result)

    assert M.valid(pixabay("11")["image"])
    put(world, "a", pixabay("11"), 1)
    put(world, "b", photo("Gate"), 2)
    answers = [pixabay("12"), M.legacy(M.generated("polity", "a")), photo("Lake")]
    monkeypatch.setattr(image_client, "resolve_article_image", lambda article, **k: answers.pop(0))
    # Another slow one is no gain, and a card would be a loss.
    for _ in range(2):
        report = job.repair(world, 100, pause=0)
        assert (report["slow_photo"], report["still_slow"], report["updated"]) == (1, 1, 0)
        assert world.data["current_affairs/a"]["photo_id"] == "11"
    assert job.repair(world, 100, pause=0)["updated"] == 1
    assert world.data["current_affairs/a"]["image_subject"] == "Lake"
    report = job.repair(world, 100, pause=0)
    assert report["slow_photo"] == report["updated"] == 0 and not answers


def pexels(uid, query):
    page, url = f"https://www.pexels.com/photo/fuel-pump-{uid}/", f"https://images.pexels.com/photos/{uid}/a.jpeg{query}"
    result = response()
    result["image"].update(source="pexels", asset_id=uid, url=url, image_url=url, credit_url=page, image_source_url=page, image_subject="fuel pump",
                           image_type="representative_photo", image_license="Pexels License", image_license_url="https://www.pexels.com/license/")
    fields = image_client.image_update(result)
    assert M.valid(fields["image"])
    return fields


def test_addresses_of_pexels_get_a_format_that_every_phone_can_open(world, monkeypatch):
    # The app 1.9 and 1.10 asked for AVIF, and on a real phone the photos stayed empty.
    old, new = "?auto=compress&cs=tinysrgb&h=650&w=940", "?auto=compress&cs=tinysrgb&h=650&w=940&fm=webp"
    put(world, "a", pexels("11", old), 1)
    put(world, "b", pexels("12", new), 2)
    put(world, "c", photo("Gate"), 3)
    asked, before = service(monkeypatch, []), deepcopy(world.data)
    assert job.repair(world, 100, apply=False)["old_link"] == 1 and world.data == before
    saved, bundles = [], []
    monkeypatch.setattr(job, "save_plan", lambda path, plan: saved.extend(plan["rows"]))
    monkeypatch.setattr(job.feed, "follow", lambda db, ids: bundles.append(set(ids)) or True)
    report = job.repair(world, 100, pause=0)
    assert (report["old_link"], report["new_link"], report["updated"], report["conflict"], report["taken"]) == (1, 1, 0, 0, 0)
    story = world.data["current_affairs/a"]
    assert {k: v for k, v in story.items() if k in pexels("11", new)} == pexels("11", new)
    assert {k: v for k, v in story.items() if not k.startswith("image") and k != "photo_id"} == {
        k: v for k, v in before["current_affairs/a"].items() if not k.startswith("image") and k != "photo_id"}
    assert all(world.data["current_affairs/" + uid] == before["current_affairs/" + uid] for uid in "bc")
    # The former address is kept for a way back, the readers get the new one, and nothing is left to do.
    assert [(row["id"], row["before"]["image_url"][-5:]) for row in saved] == [("a", "w=940")] and bundles == [{"a"}]
    assert job.repair(world, 100, pause=0)["old_link"] == 0 and not asked


def test_only_addresses_of_pexels_photos_are_changed():
    start = "https://images.pexels.com/photos/1/a.jpeg"
    assert M.as_webp(start) == start + "?fm=webp" and M.as_webp(start + "?w=9") == start + "?w=9&fm=webp"
    for same in (start + "?fm=jpg&w=9", start + "?w=9&fm=webp", "https://videos.pexels.com/1.mp4", "https://images.unsplash.com/photo-1?w=9",
                 "https://www.pexels.com/photo/a-1/", "", None, 5):
        assert M.as_webp(same) == same


def test_a_check_writes_nothing(world, monkeypatch):
    put(world, "a", M.legacy(M.generated("polity", "a")), 1)
    asked, before = service(monkeypatch, []), deepcopy(world.data)
    report = job.repair(world, 100, apply=False)
    assert report["need_photo"] == 1 and world.data == before and not asked


def test_a_story_without_a_photo_waits_for_the_next_run(world, monkeypatch):
    put(world, "a", M.legacy(M.generated("polity", "a")), 1)
    put(world, "b", M.legacy(M.generated("polity", "b")), 2)
    service(monkeypatch, [None, "Lake"])
    report = job.repair(world, 100, pause=0)
    assert (report["still_missing"], report["updated"]) == (1, 1)
    assert world.data["current_affairs/a"]["image"]["source"] == "generated"


def test_a_story_that_changed_meanwhile_is_left_alone(world, monkeypatch):
    put(world, "a", M.legacy(M.generated("polity", "a")), 1)

    def resolve(article, **kwargs):
        world.data["current_affairs/a"]["title"] = "Corrected headline"
        return photo("Lake")

    monkeypatch.setattr(image_client, "resolve_article_image", resolve)
    assert job.repair(world, 100, pause=0)["conflict"] == 1
    assert world.data["current_affairs/a"]["image"]["source"] == "generated"
    assert "_media_usage/" + key("Lake") not in world.data


def test_a_photo_that_another_run_took_is_exchanged_for_the_next(world, monkeypatch):
    put(world, "a", M.legacy(M.generated("polity", "a")), 1)
    names = iter(["Gate", "Lake"])

    def resolve(article, **kwargs):
        name = next(names)
        if name == "Gate":
            assert reserve(world, "Gate", "somebody else")
        return photo(name)

    monkeypatch.setattr(image_client, "resolve_article_image", resolve)
    assert job.repair(world, 100, pause=0)["updated"] == 1
    assert world.data["current_affairs/a"]["image_subject"] == "Lake"


@pytest.mark.parametrize("args, writes", [(["--check", "--limit", "400"], False), (["--limit", "150"], True)])
def test_the_script_logs_in_like_the_other_jobs(world, monkeypatch, args, writes):
    # photos.yml hands the login over in the environment, the edition in a file. storage.database takes both.
    put(world, "a", M.legacy(M.generated("polity", "a")), 1)
    service(monkeypatch, ["Lake"])
    monkeypatch.setattr(job.S, "database", lambda: world)
    monkeypatch.setattr(job.time, "sleep", lambda _: None)
    monkeypatch.setattr("sys.argv", ["repair_images.py", *args])
    job.main()
    assert (world.data["current_affairs/a"]["image"]["source"] == "wikimedia") == writes


def test_only_image_fields_can_change(world):
    put(world, "a", photo("Gate"), 1)
    with pytest.raises(ValueError):
        job.exchange(world, "a", world.data["current_affairs/a"], dict(photo("Lake"), title="Another headline"))

KEYS = [
    (("wikimedia", "42", "https://commons.wikimedia.org/wiki/File:India_Gate_1_(New_Delhi).jpg"), "c4ddb05a70914d25"),
    (("openverse", "uuid-1", "https://www.flickr.com/photos/abc@N00/123/"), "0f3278070d764ec2"),
    (("pexels", "photo-10", "https://www.pexels.com/photo/solar-panels-10/"), "9c251c423dcc7d8d"),
    (("unsplash", "pZ56pVKd_6c", "https://unsplash.com/photos/coins-pZ56pVKd_6c?utm_source=acenews"), "0f92d100a336a044"),
    (("pixabay", "99", "https://pixabay.com/photos/solar-99/"), "c4f1c77af7b623a5"),
]


def test_the_keys_are_the_same_in_both_repositories():
    # The same list is in tests/test_unique_photos.py of the acenews-image-backend repository. A key that differs
    # there would let every used photo come back.
    for photo, key in KEYS:
        assert photos.photo_key(*photo) == key
