"""The Firestore rules against the Firestore emulator: who may read the articles and the exam questions.

Runs only where an emulator answers, for example:

  java -jar cloud-firestore-emulator-v1.22.0.jar --port 8787
  FIRESTORE_EMULATOR_HOST=localhost:8787 python -m pytest tests/test_rules_emulator.py

Made-up accounts, tokens and articles only.
"""

import base64
import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

HOST = os.getenv("FIRESTORE_EMULATOR_HOST")
pytestmark = pytest.mark.skipif(not HOST, reason="needs the Firestore emulator")
RULES = (Path(__file__).resolve().parents[1] / "firestore.rules").read_text()
PROJECT = "rules-" + uuid.uuid4().hex[:8]
ROOT = f"projects/{PROJECT}/databases/(default)/documents"
INDIA = timezone(timedelta(hours=5, minutes=30))
TOKEN = "made-up-purchase-token-0001"
HOUR = timedelta(hours=1)


def now():
    return datetime.now(timezone.utc)


def ms(when):
    return int(when.timestamp() * 1000)


def encode(value):
    if isinstance(value, bool):
        return {"booleanValue": value}
    if isinstance(value, int):
        return {"integerValue": str(value)}
    if isinstance(value, datetime):
        return {"timestampValue": value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")}
    if isinstance(value, list):
        return {"arrayValue": {"values": [encode(v) for v in value]}}
    return {"stringValue": value}


def bearer(uid, **claims):
    """The emulator takes unsigned ID tokens."""
    if uid is None:
        return {}
    if uid == "owner":
        return {"Authorization": "Bearer owner"}
    at = int(time.time())
    body = {"sub": uid, "user_id": uid, "aud": PROJECT, "iss": "https://securetoken.google.com/" + PROJECT,
            "iat": at, "exp": at + 3600, "auth_time": at, "firebase": {"sign_in_provider": "google.com"}, **claims}
    parts = [base64.urlsafe_b64encode(json.dumps(p).encode()).decode().rstrip("=") for p in ({"alg": "none"}, body)]
    return {"Authorization": "Bearer " + ".".join(parts) + "."}


def read(uid, path, **claims):
    return requests.get(f"http://{HOST}/v1/{ROOT}/{path}", headers=bearer(uid, **claims), timeout=20).status_code


def write(uid, path, stamp=None, **fields):
    """Replaces a document. stamp names a field that gets the time of the server."""
    entry = {"update": {"name": f"{ROOT}/{path}", "fields": {k: encode(v) for k, v in fields.items()}}}
    if stamp:
        entry["updateTransforms"] = [{"fieldPath": stamp, "setToServerValue": "REQUEST_TIME"}]
    return requests.post(f"http://{HOST}/v1/{ROOT}:commit", headers=bearer(uid), json={"writes": [entry]},
                         timeout=20).status_code


def admin(path, **fields):
    assert write("owner", path, **fields) == 200


@pytest.fixture(scope="module", autouse=True)
def rules():
    r = requests.put(f"http://{HOST}/emulator/v1/projects/{PROJECT}:securityRules",
                     json={"rules": {"files": [{"name": "firestore.rules", "content": RULES}]}}, timeout=30)
    assert r.status_code == 200, r.text
    for article in ("story-1", "story-2", "story-3"):
        admin("exam_analysis/" + article, score=70)
    admin("concepts/monetary-policy", times_asked=4)


@pytest.fixture
def reader():
    """A new signed-in reader for every test."""
    return "reader-" + uuid.uuid4().hex[:8]


def test_questions_stay_closed_without_premium_or_a_free_check(reader):
    for uid in (None, reader):
        assert read(uid, "exam_analysis/story-1") == 403
        assert read(uid, "concepts/monetary-policy") == 403


def test_the_claim_opens_them_until_it_ends(reader):
    for path in ("exam_analysis/story-1", "concepts/monetary-policy"):
        assert read(reader, path, premium_until=ms(now() + HOUR)) == 200
        assert read(reader, path, premium_until=ms(now() - HOUR)) == 403


def test_the_answer_of_the_check_job_opens_them_before_a_new_token_arrives(reader):
    admin("premium_status/" + reader, state="active", premium_until=ms(now() + HOUR), checked_at=now())
    assert read(reader, "exam_analysis/story-1") == 200 and read(reader, "concepts/monetary-policy") == 200
    assert read("someone-else", "exam_analysis/story-1") == 403
    # A renewal that is not checked yet: the claim in the token is still the old one.
    assert read(reader, "exam_analysis/story-1", premium_until=ms(now() - HOUR)) == 200
    admin("premium_status/" + reader, state="active", premium_until=ms(now() - HOUR), checked_at=now())
    assert read(reader, "exam_analysis/story-1") == 403


def test_a_purchase_opens_them_at_once(reader):
    assert write(reader, "premium_requests/" + reader, stamp="requested_at", purchase_token=TOKEN) == 200
    assert read(reader, "exam_analysis/story-1") == 200 and read(reader, "concepts/monetary-policy") == 200
    assert read("someone-else", "exam_analysis/story-1") == 403


def test_a_purchase_that_nobody_checks_opens_them_for_15_minutes(reader):
    admin("premium_requests/" + reader, purchase_token=TOKEN, requested_at=now() - timedelta(minutes=14))
    assert read(reader, "exam_analysis/story-1") == 200
    admin("premium_requests/" + reader, purchase_token=TOKEN, requested_at=now() - timedelta(minutes=16))
    assert read(reader, "exam_analysis/story-1") == 403


@pytest.mark.parametrize("reason, key, age, status", [
    # The same purchase again: the answer is known.
    ("expired", hashlib.sha256(TOKEN.encode()).hexdigest(), timedelta(days=9), 403),
    ("used_by_another_account", hashlib.sha256(TOKEN.encode()).hexdigest(), HOUR, 403),
    # A new purchase after an old one ended opens at once.
    ("expired", "0" * 64, HOUR, 200),
    ("not_active", None, HOUR, 200),
    # After a made-up purchase the next one has to wait for its answer, for a day.
    ("invalid_token", "0" * 64, HOUR, 403),
    ("bad_token", None, HOUR, 403),
    ("invalid_token", "0" * 64, timedelta(hours=25), 200),
])
def test_a_refused_purchase_opens_nothing(reader, reason, key, age, status):
    admin("premium_status/" + reader, state="rejected", reason=reason, checked_at=now() - age,
          **({"token_key": key} if key else {}))
    admin("premium_requests/" + reader, purchase_token=TOKEN, requested_at=now())
    assert read(reader, "exam_analysis/story-1") == status


def check(uid, *articles):
    return write(uid, "free_checks/" + uid, stamp="at", articles=list(articles))


def test_two_free_stories_a_day(reader):
    assert check(reader, "story-1") == 200
    assert read(reader, "exam_analysis/story-1") == 200
    assert read(reader, "concepts/monetary-policy") == 200
    assert read(reader, "exam_analysis/story-2") == 403
    assert check(reader, "story-1", "story-2") == 200
    assert read(reader, "exam_analysis/story-1") == 200 and read(reader, "exam_analysis/story-2") == 200
    # The third one is for Premium, whichever way it is asked for.
    for articles in (("story-1", "story-2", "story-3"), ("story-1", "story-3"), ("story-3",), ("story-2", "story-3")):
        assert check(reader, *articles) == 403, articles
    assert read(reader, "exam_analysis/story-3") == 403
    assert read(reader, "free_checks/" + reader) == 200


def test_the_first_check_cannot_be_exchanged(reader):
    assert check(reader, "story-1") == 200
    for articles in (("story-2",), ("story-1",), ("story-2", "story-3"), ("story-2", "story-1"), ("story-1", "story-1"), ()):
        assert check(reader, *articles) == 403, articles


def test_a_new_day_in_india_brings_two_new_checks(reader):
    midnight = now().astimezone(INDIA).replace(hour=0, minute=0, second=0, microsecond=0)
    admin("free_checks/" + reader, at=midnight, articles=["story-1", "story-2"])
    assert read(reader, "exam_analysis/story-1") == 200 and check(reader, "story-3") == 403
    admin("free_checks/" + reader, at=midnight - timedelta(seconds=1), articles=["story-1", "story-2"])
    assert read(reader, "exam_analysis/story-1") == 403 and read(reader, "concepts/monetary-policy") == 403
    assert check(reader, "story-1", "story-3") == 403      # not two at once
    assert check(reader, "story-3") == 200
    assert read(reader, "exam_analysis/story-3") == 200 and read(reader, "exam_analysis/story-1") == 403


def test_a_check_is_spent_only_on_a_story_with_questions(reader):
    assert check(reader, "no-analysis") == 403 and check(reader, "") == 403 and check(reader, "x" * 65) == 403
    assert check(reader, "story-1", "story-2") == 403      # not two at once
    assert check(reader, "story-1") == 200
    assert check(reader, "story-1", "no-analysis") == 403


def test_nobody_can_cheat_with_the_checks_document(reader):
    path = "free_checks/" + reader
    assert write(reader, path, at=now() + timedelta(days=1), articles=["story-1"]) == 403
    assert write(reader, path, stamp="at", articles=["story-1"], extra="x") == 403
    assert write(reader, path, stamp="at", articles="story-1") == 403
    assert write("someone-else", path, stamp="at", articles=["story-1"]) == 403
    assert write(None, path, stamp="at", articles=["story-1"]) == 403
    assert check(reader, "story-1") == 200
    assert read("someone-else", path) == 403 and read(None, path) == 403
    gone = requests.delete(f"http://{HOST}/v1/{ROOT}/{path}", headers=bearer(reader), timeout=20)
    assert gone.status_code == 403
    listed = requests.get(f"http://{HOST}/v1/{ROOT}/free_checks", headers=bearer(reader), timeout=20)
    assert listed.status_code == 403


def test_only_paying_readers_may_list_and_nobody_may_write(reader):
    def listing(**claims):
        return requests.get(f"http://{HOST}/v1/{ROOT}/exam_analysis", headers=bearer(reader, **claims), timeout=20).status_code

    assert check(reader, "story-1") == 200
    assert listing() == 403 and listing(premium_until=ms(now() + HOUR)) == 200
    for path in ("exam_analysis/story-1", "concepts/monetary-policy", "premium_status/" + reader):
        assert write(reader, path, state="active", premium_until=ms(now() + HOUR)) == 403


def test_hand_over_rules_are_unchanged(reader):
    path = "premium_requests/" + reader
    assert write(reader, path, purchase_token=TOKEN, requested_at=now() + HOUR) == 403
    assert write(reader, path, stamp="requested_at", purchase_token="short") == 403
    assert write("someone-else", path, stamp="requested_at", purchase_token=TOKEN) == 403
    assert write(reader, path, stamp="requested_at", purchase_token=TOKEN) == 200
    assert write(reader, path, stamp="requested_at", purchase_token=TOKEN) == 403      # one in 20 seconds


def query(uid, collection, live=None):
    """Status and ids of a query of the app, for all documents or for the live ones."""
    asked = {"from": [{"collectionId": collection}]}
    if live is not None:
        asked["where"] = {"fieldFilter": {"field": {"fieldPath": "is_active"}, "op": "EQUAL", "value": {"booleanValue": live}}}
    r = requests.post(f"http://{HOST}/v1/{ROOT}:runQuery", headers=bearer(uid), json={"structuredQuery": asked}, timeout=20)
    rows = r.json() if r.status_code == 200 else []
    return r.status_code, [row["document"]["name"].split("/")[-1] for row in rows if "document" in row]


def test_everybody_reads_the_bundles_and_nobody_writes_or_lists_them(reader):
    admin("feed/index", format=1)
    admin("feed/2026-12-25a", version="v1", count=50)
    for uid in (None, reader):
        assert read(uid, "feed/index") == 200 and read(uid, "feed/2026-12-25a") == 200
        assert read(uid, "feed/not-there") == 404
        assert query(uid, "feed")[0] == 403
        for path in ("feed/index", "feed/2026-12-25a", "feed/new"):
            assert write(uid, path, version="v2") == 403
            gone = requests.delete(f"http://{HOST}/v1/{ROOT}/{path}", headers=bearer(uid), timeout=20)
            assert gone.status_code == 403


def test_older_versions_of_the_app_still_read_every_live_article(reader):
    admin("current_affairs/live", title="Live", is_active=True)
    admin("current_affairs/hidden", title="Hidden", is_active=False)
    for uid in (None, reader):
        assert query(uid, "current_affairs", live=True) == (200, ["live"])
        assert query(uid, "current_affairs")[0] == 403 and query(uid, "current_affairs", live=False)[0] == 403
        assert read(uid, "current_affairs/live") == 200 and read(uid, "current_affairs/hidden") == 403
        assert write(uid, "current_affairs/live", title="Changed", is_active=True) == 403
