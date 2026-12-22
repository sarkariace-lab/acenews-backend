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
