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


def test_the_reasons_that_close_the_instant_unlock_are_reasons_of_the_job():
    # After a made-up purchase the rules wait for the answer (refused() in firestore.rules).
    from premium import checks as P

    source = "".join((Path(__file__).resolve().parents[1] / "premium" / f).read_text() for f in ("checks.py", "job.py"))
    listed = re.search(r"data\.reason in \[([^\]]+)\]", RULES[RULES.index("function refused(token)"):])[1]
    reasons = re.findall(r"'(\w+)'", listed)
    assert set(reasons) == {"invalid_token", "bad_token", "bad_request", "wrong_product"}
    assert all(f'"{r}"' in source for r in reasons)
    # A real purchase that ended or belongs to somebody else is not one of them.
    assert not {"expired", "not_active", "used_by_another_account"} & set(reasons)
    assert "'token_key'" in RULES and len(P.token_key("x")) == 64


def test_free_checks_belong_to_their_reader():
    block = RULES[RULES.index("match /free_checks/{uid}"):RULES.index("// Premium purchase check without the Blaze plan")]
    assert "request.auth.uid == uid" in block and "allow list, delete: if false" in block
    assert "hasOnly(['at', 'articles'])" in block


def test_the_bundles_are_public_one_by_one_and_read_only():
    block = RULES[RULES.index("match /feed/{bundle}"):RULES.index("match /science_facts/{day}")]
    assert "allow get: if true;" in block and "allow list, write: if false;" in block
    # Older versions of the app go on reading the articles themselves.
    assert "allow read: if resource.data.is_active == true;" in RULES
