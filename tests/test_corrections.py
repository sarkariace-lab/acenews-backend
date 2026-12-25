# -*- coding: utf-8 -*-
"""Corrections of published articles: only the listed wording changes, in every copy of it,
and the result has to pass the checks of a new article."""

from copy import deepcopy
from pathlib import Path
import re
from unittest.mock import Mock

import pytest

from acenews import corrections as K, recent, study
from test_acebrain import run

ROOT = Path(__file__).parent.parent
CHANGE = dict(
    text=[
        ["moving from periodic reports to a warning", "moving from monthly reports to a warning"],
        ["अब खराब नतीजा आते ही", "अब खराब नतीजा मिलते ही"],
        ["The local council does.", "The village council does."],
        ["गाँव की परिषद को।", "ग्राम परिषद को।"],
    ]
)
STATEMENTS = dict(
    en=dict(
        question="Consider the following statements:\n1. The laboratory accepted 79 readings in March.\n"
        "2. Testing alone removes the contaminant from the water.\n3. The village sampling programme covers six stations.\n"
        "Which of the statements given above is/are correct?",
        options=["1 only", "1 and 2 only", "2 and 3 only", "1, 2 and 3"],
        explanation="Statements 1 and 3 are correct. Statement 2 is incorrect because treatment is a separate step.",
    ),
    hi=dict(
        question="निम्नलिखित कथनों पर विचार कीजिए:\n1. प्रयोगशाला ने March में 79 नतीजे स्वीकार किए।\n"
        "2. केवल जाँच से पानी का प्रदूषण हट जाता है।\n3. गाँव की जाँच योजना में छह केंद्र हैं।\n"
        "उपर्युक्त कथनों में से कौन-सा/से सही है/हैं?",
        options=["केवल 1", "1 और 2 केवल", "2 और 3 केवल", "1, 2 और 3"],
        explanation="कथन 1 और 3 सही हैं। कथन 2 गलत है क्योंकि शोधन एक अलग काम है।",
    ),
)
KEY = dict(quiz=dict(q03=dict(key=1, text=[["1 and 2 only", "1 and 3 only"], ["1 और 2 केवल", "1 और 3 केवल"]])))


def story():
    """A finished article whose third question has no right option, as published on 22 December."""
    a = run()[1]
    a["quiz"][2].update(
        localizations=deepcopy(STATEMENTS), question_type="statement", correct_option_index=0,
        source_evidence="The laboratory accepted 79 readings in March.",
    )
    assert study.validate_saved(a)
    return a


def test_every_copy_and_every_hash_follows():
    a = story()
    b = K.corrected(a, dict(CHANGE, **KEY))
    en, hi = b["localizations"]["en"], b["localizations"]["hi"]
    assert "monthly reports" in b["what_happened"] == en["what_happened"]
    assert "मिलते ही" in hi["what_happened"]
    assert b["quick_revision"][0]["answer"] == "The village council does."
    assert b["revision_points"][0].endswith("The village council does.")
    # The quotation in the quiz follows the article.
    assert any("monthly reports" in q["source_evidence"] for q in b["quiz"])
    assert b["translation_content_hash"] != a["translation_content_hash"]
    assert {q["content_hash"] for q in b["quiz"]} == {b["quiz_content_hash"]} == {b["translation_content_hash"]}
    changed = {k for k in b if b[k] != a[k]}
    assert changed == {"what_happened", "revision_points", "quick_revision", "localizations", "quiz",
                       "quiz_content_hash", "translation_content_hash"}
    assert "periodic" in a["what_happened"], "the original is left alone"
    assert K.corrected(b, dict(CHANGE, **KEY)) is None, "a second run changes nothing"


def test_only_the_named_question_changes():
    a = story()
    b = K.corrected(a, KEY)
    assert b["quiz"][2]["correct_option_index"] == 1
    assert b["quiz"][2]["localizations"]["en"]["options"] == ["1 only", "1 and 3 only", "2 and 3 only", "1, 2 and 3"]
    assert b["quiz"][:2] == a["quiz"][:2] and b["quiz"][3:] == a["quiz"][3:]
    assert {k for k in b if b[k] != a[k]} == {"quiz"}


def test_english_left_in_the_hindi_leaves_the_english_text_alone():
    a = story()
    third = dict(KEY["quiz"]["q03"], hi=[["March में", "मार्च में"]])
    b = K.corrected(a, dict(hi=[["परिषद", "council"]], quiz=dict(q03=third)))
    assert "council" in str(b["localizations"]["hi"]) and "परिषद" not in str(b["localizations"]["hi"])
    assert b["localizations"]["en"] == a["localizations"]["en"]
    third = [q for q in b["quiz"] if q["question_id"] == "q03"][0]["localizations"]
    assert "मार्च में 79" in third["hi"]["question"] and "March" not in str(third["hi"])
    assert "in March." in third["en"]["question"]
    with pytest.raises(ValueError, match="wording_not_found"):
        K.corrected(a, dict(KEY, hi=[["The local council does.", "नगर पालिका"]]))


@pytest.mark.parametrize("change, fault", [
    (dict(text=[["These words are nowhere", "New words"]]), "wording_not_found"),
    (dict(text=[["moving from periodic reports", "moving from 12 reports"]]), "numbers and dates must match"),
    (dict(quiz=dict(q03=dict(key=3))), "explanation_contradicts_key"),
    (dict(KEY, text=[["A sampling station is a fixed location used to collect water for analysis.", "The Foreigners Act governs who may collect water for analysis at a station."]]), "outdated_fact"),
])
def test_a_faulty_correction_is_refused(change, fault):
    with pytest.raises(ValueError, match=fault):
        K.corrected(story(), change)


@pytest.fixture(autouse=True)
def app(monkeypatch):
    """The bundles of the app have their own tests (test_feed.py)."""
    monkeypatch.setattr(K.feed, "refresh", lambda db, ids: None)


def database(article):
    db, snap = Mock(), Mock()
    snap.to_dict.return_value = article
    snap.update_time = 5
    snap.reference.get.return_value = snap
    blocked = Mock(exists=False)
    db.collection.side_effect = lambda name: Mock(
        document=Mock(return_value=Mock(get=Mock(return_value=blocked if name == "_blocks" else snap)))
    )
    return db, snap, blocked


def test_without_apply_nothing_is_written(capsys):
    db, snap, _ = database(story())
    assert K.run(db, {"a": [KEY]}) == 0
    assert "CORRECTION ready a" in capsys.readouterr().out
    assert not db.transaction.called and not snap.reference.collection.called


def test_a_withdrawn_article_stays_as_it_is(capsys):
    db, _, _ = database(dict(story(), is_active=False))
    assert K.run(db, {"a": [KEY]}, apply=True) == 0
    assert "not live" in capsys.readouterr().out and not db.transaction.called


def test_a_fault_fails_the_run_and_writes_nothing(capsys):
    db, _, _ = database(story())
    assert K.run(db, {"a": [dict(text=[["These words are nowhere", "New words"]])]}, apply=True) == 1
    assert "CORRECTION failed a" in capsys.readouterr().out and not db.transaction.called


def test_the_write_is_one_transaction_and_refuses_a_newer_article():
    a = story()
    b = K.corrected(a, KEY)
    db, snap, blocked = database(a)
    tx, seen = Mock(), Mock(update_time=4, reference=snap.reference)
    assert not K.write(tx, db, seen, dict(quiz=b["quiz"]))
    seen.update_time = 5
    blocked.exists = True
    assert not K.write(tx, db, seen, dict(quiz=b["quiz"]))
    assert not tx.mock_calls
    blocked.exists = False
    assert K.write(tx, db, seen, dict(quiz=b["quiz"]))
    assert tx.set.call_count == len(b["quiz"]) and tx.update.call_args.args[1] == dict(quiz=b["quiz"])


def test_the_files_can_be_applied_and_undone():
    changes = K.load()
    assert changes
    for uid, items in changes.items():
        assert re.fullmatch(r"[0-9a-f]{40}", uid)
        for change in items:
            assert set(change) <= {"why", "checked", "set", "text", "hi", "quiz"} and change["why"] and change["checked"]
            scopes = [change, *change.get("quiz", {}).values()]
            for pairs in [scope.get(key, []) for scope in scopes for key in ("text", "hi")]:
                olds, news = [p[0] for p in pairs], [p[1] for p in pairs]
                assert len(set(olds)) == len(olds) and all(len(p) == 2 for p in pairs)
                # No old wording inside a new one: a second run would change it again.
                assert not [(old, new) for old in olds for new in news if old in new]
                assert not [new for new in news if recent.outdated(new)]


def test_the_workflow_only_applies_what_is_on_main():
    text = (ROOT / ".github/workflows/corrections.yml").read_text()
    assert "github.ref == 'refs/heads/main'" in text and "default: false" in text
    assert "schedule" not in text and "push:" not in text
