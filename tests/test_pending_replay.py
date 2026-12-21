"""Nightly publisher regressions using synthetic, private-data-free inputs."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

import education as edu
from acenews import editor, precision as literals, quality, study
from replay_pending import replay
from test_acebrain import EDIT, REVIEW, ROW, SOURCE, REF, PLAN, run
from test_education import fixture


@pytest.mark.parametrize(
    "original, equivalent, wrong",
    [
        ("11", "eleven", "twelve"),
        ("eleven", "11", "12"),
        ("25,000-26,100", "25,000 to 26,100", "25,000 to 26,101"),
        ("$47K", "$47,000", "47,000"),
        ("₹92 cr", "Rs 92 crore", "Rs 92 lakh"),
        ("Rs 92 crore", "₹92 cr", "₹92 billion"),
        ("Dec 12", "12 December", "December 13"),
        ("5 per cent", "5%", "5"),
        (
            "minus 300 degrees Fahrenheit",
            "-300 degrees Fahrenheit",
            "300 degrees Fahrenheit",
        ),
    ],
)
def test_only_equivalent_forms_are_restored(original, equivalent, wrong):
    refs = [dict(text="The reported figure was " + original + ".")]
    plan = dict(PLAN, context_source=0)
    for token, expected in [(equivalent, original), (wrong, wrong)]:
        result = literals.restore(token, plan, refs)
        assert result == expected
        assert bool(literals.nonverbatim(result, refs[0]["text"])) == (token == wrong)


def test_duration_is_distinct_from_banner_and_count():
    raw = "3 min read\nAsha Rao\nCommunications Specialist\nThe team tests three methods over nine months."
    text = editor.clean(raw)
    assert text.startswith("The team")
    assert "3" not in literals.inventory(text)
    edit = literals.restore(
        "Testing 3 methods over 3 months.",
        dict(PLAN, context_source=0),
        [dict(text=text)],
    )
    assert edit == "Testing three methods over 3 months."
    assert literals.unsupported(edit, text) == ["3 months"]
    assert literals.expected_values("3 months", text) == ["nine months"]
    assert not literals.unsupported("It takes nine months.", text)
    assert literals.unsupported("It takes nine weeks.", text)


def test_title_only_checks_figures_and_calendar_and_names_in_body_stay_protected():
    source = "Asha Rao led an orbital test on 12 December."
    assert not literals.unsupported(
        "NASA Reports Cryogenic Test Results", source, headline=True
    )
    assert literals.unsupported("Test on 13 December", source, headline=True)
    assert not literals.unsupported("Test in October", source, headline=True)
    assert literals.changed_names("Asha Roy led it.", source, ["Asha Rao"]) == ["Roy"]
    assert not literals.unsupported("NASA", source)
    assert literals.expected_values("Roy", source, ["Asha Rao"]) == []


def test_one_edition_wide_check_with_the_correct_unit(capsys):
    plan = dict(PLAN, context_source=0, numbers=["11"], dates=["December"])
    en = dict(
        content="First paragraph.\n\nSecond paragraph.",
        key_facts=["There were 11 trials."],
        brief="In December.",
    )
    assert not list(literals.plan_problems(en, [0], plan))
    en["key_facts"] = ["Trials lasted 11 months."]
    issues = list(literals.plan_problems(en, [0], plan))
    assert [(k, code) for k, code, _ in issues] == [("content", "missing_literals")]
    assert "expected='11' found=<missing>" in capsys.readouterr().out


def test_mismatch_diagnostics_and_repeated_repair_stop(capsys):
    g, a, p = run(
        edit=dict(EDIT, background=EDIT["background"] + " The cycle lasted 3 months."),
        source=SOURCE + " Field research continued for nine months.",
    )
    assert a["status"] == "held"
    assert g.stats["repeat_stop"] == g.stats["section_repairs"] == 1
    assert not g.quiz.called
    pending = p["pending"]
    assert pending["source_plan"]["numbers"] == ["six", "84", "79"]
    assert pending["source_sha256"] == p["sha256"]
    assert "expected='nine months' found='3 months'" in capsys.readouterr().out


def test_only_duplicate_field_is_repaired():
    edit = deepcopy(EDIT)
    edit["revision"][2] = edit["revision"][0]
    g, a, _ = run(edit=[edit, {"revision": EDIT["revision"]}])
    assert a["status"] == "published"
    assert g.ask.call_args_list[2].args[1]["return_only"] == ["revision"]
    assert a["quick_revision"] == EDIT["revision"]


def test_filler_sentence_cleanup_cannot_drop_a_required_field():
    assert (
        quality.clean_fields(
            "A grant of Rs. 92 crore was paid. Readers must act. It highlights the test. Fees fell."
        )
        == "A grant of Rs. 92 crore was paid. Fees fell."
    )
    g, a, p = run(edit=dict(EDIT, why_it_matters="Investors must buy these stocks."))
    assert a["status"] == "held" and not g.quiz.called
    assert "why_it_matters=missing_section" in p["pending"]["issues"]


@pytest.mark.parametrize("length", [35, 37, 173, 249, 250])
def test_cleaned_word_floor_before_any_generation(length):
    raw = "3 min read\n" + " ".join(SOURCE.split()[:length])
    g, a, _ = run(source=raw)
    if length < quality.MIN_PRIMARY_WORDS:
        assert a["quality_report"]["reasons"] == ["thin_source"]
        assert not g.infer.called and not g.ask.called
    else:
        assert a["status"] == "published" and g.infer.called


def test_quiz_requires_article_approval_and_logs_rejection_once(capsys, monkeypatch):
    monkeypatch.setenv("ACENEWS_REQUIRE_QUIZ", "1")
    g, _, _ = run(review=dict(REVIEW, approved=False))
    assert not g.quiz.called
    g, a, p = run(quiz=False)
    # One normal pass plus one fallback pass on the verified facts.
    assert a["status"] == "held" and g.quiz.call_count == 2
    assert g.quiz.call_args.kwargs == {"focus": True}
    assert p["pending"]["quiz_reason"] == "insufficient_source"
    assert "QUIZ REJECTED" in capsys.readouterr().out
    monkeypatch.setattr(editor, "duplicate", lambda *a: True)
    g, a, _ = run()
    assert a["status"] == "held" and not g.quiz.called


def test_bad_quiz_items_stop_on_repeat_without_regenerating_the_set():
    a, _, qs = fixture()
    a["explanation_mode"] = "acebrain_study"
    for q in qs[:3]:
        q["source_evidence"] = "This has no basis in the article."
    g = edu.Generator(None)
    g.ask = Mock(side_effect=[dict(status="ready", questions=qs)] + [deepcopy(qs[0])] * 3)
    # Only two items pass, below the three-question minimum.
    with pytest.raises(edu.ValidationError, match="quiz_local_validation"):
        g.quiz(a)
    assert g.ask.call_count == 4 and g.stats["quiz_item_repairs"] == 3


def test_one_bad_quiz_item_is_dropped_and_the_rest_kept():
    a, _, qs = fixture()
    a["explanation_mode"] = "acebrain_study"
    for q in qs:
        hi = q["localizations"]["hi"]
        hi["explanation"] = "लेख में " + hi["options"][0] + " का उल्लेख है।"
    qs[0]["source_evidence"] = "This has no basis in the article."
    g = edu.Generator(None)
    g.ask = Mock(side_effect=[dict(status="ready", questions=qs), deepcopy(qs[0]),
                              dict(valid=[True] * 4, reasons=["ok"] * 4)])
    kept = g.quiz(a)
    assert len(kept) == 4 and [q["question_id"] for q in kept] == ["q01", "q02", "q03", "q04"]


def test_plan_aware_offline_replay_and_hash_guard(monkeypatch):
    monkeypatch.setenv("ACENEWS_REQUIRE_QUIZ", "1")
    _, _, p = run(quiz=False)
    record = dict(
        firestore=dict(
            p["pending"],
            status="pending_review",
            is_active=False,
            article_id=ROW["id"],
            link=ROW["link"],
            source=ROW["source"],
        ),
        retrieved=dict(text=SOURCE),
        secondary={REF["url"]: REF["text"]},
        report=ROW,
    )
    item = replay(record)
    assert item["source_plan_available"] and item["primary_hash_verified_against_run"]
    assert not item["english_issues"]
    record["firestore"]["source_plan"]["required"] = ["84"]
    assert "content=missing_literals" in replay(record)["english_issues"]
    del record["firestore"]["source_plan"]
    assert not replay(record)["source_plan_available"]
    record["retrieved"]["text"] += "..."
    with pytest.raises(ValueError, match="hash mismatch"):
        replay(record)


def test_quiz_numeric_answer_must_match_the_unit_and_entire_value():
    article, _, questions = fixture()
    q = questions[0]
    en, hi = (q["localizations"][key] for key in ("en", "hi"))
    en["question"] = "How many months did testing last?"
    hi["question"] = "परीक्षण कितने महीने चला?"
    en["options"][0] = hi["options"][0] = "11"
    en["explanation"] = "Testing lasted 11 months."
    hi["explanation"] = "परीक्षण 11 months तक चला।"
    q["source_evidence"] = article["content"] = en["explanation"]
    literals.verify_question(q, article)
    en["question"] = "How many weeks did testing last?"
    with pytest.raises(edu.ValidationError, match="quantity"):
        literals.verify_question(q, article)
    en["question"] = "How many months did testing last?"
    for wrong in ("111", "-11", "11.5", "10-11"):
        q["source_evidence"] = f"The other period lasted {wrong} months."
        article["content"] = en["explanation"] + " " + q["source_evidence"]
        with pytest.raises(edu.ValidationError, match="quantity"):
            literals.verify_question(q, article)


def test_quiz_audit_drops_rejected_items_and_fails_below_three():
    a, _, qs = fixture()
    a["explanation_mode"] = "acebrain_study"
    for q in qs:
        hi = q["localizations"]["hi"]
        hi["explanation"] = "लेख में " + hi["options"][0] + " का उल्लेख है।"
    one = dict(valid=[True, False, True, True, True], reasons=["ok", "option_order", "ok", "ok", "ok"])
    g = edu.Generator(None)
    g.ask = Mock(side_effect=[dict(status="ready", questions=deepcopy(qs)), one])
    kept = g.quiz(a)
    assert len(kept) == 4 and "audit" in g.ask.call_args_list[1].args[0]
    three = dict(valid=[True, False, False, False, True],
                 reasons=["ok", "option_order", "changed_detail", "hindi_mismatch", "ok"])
    g.ask = Mock(side_effect=[dict(status="ready", questions=deepcopy(qs)), three])
    with pytest.raises(edu.ValidationError, match="option_order"):
        g.quiz(a)
    assert g.ask.call_count == 2
