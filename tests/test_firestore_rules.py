import re
from pathlib import Path

from education import QUIZ_MIN, QUIZ_SIZE

RULES = (Path(__file__).resolve().parents[1] / "firestore.rules").read_text()


def test_quiz_rule_allows_every_publishable_quiz_size():
    # A ready quiz has QUIZ_MIN..QUIZ_SIZE questions; the app must be able to read all of them.
    low = re.search(r"quiz_question_count\s*>=\s*(\d+)", RULES)
    high = re.search(r"quiz_question_count\s*<=\s*(\d+)", RULES)
    assert low and high, "the mcqs rule must bound quiz_question_count"
    assert (int(low[1]), int(high[1])) == (QUIZ_MIN, QUIZ_SIZE)
    assert not re.search(r"quiz_question_count\s*==", RULES)


def test_premium_request_rules_keep_the_client_to_its_token():
    block = RULES[RULES.index("match /premium_requests/{uid}"):RULES.index("match /premium_status/{uid}")]
    assert "hasOnly(['purchase_token', 'requested_at'])" in block
    assert "request.auth.uid == uid" in block
    assert "allow list, delete: if false" in block
    status = RULES[RULES.index("match /premium_status/{uid}"):RULES.index("match /match_reports/{id}")]
    assert "allow list, write: if false" in status
    # Purchases and their tokens stay admin-only (the catch-all denies _purchases).
    assert "_purchases" not in RULES.replace("// ", "")
