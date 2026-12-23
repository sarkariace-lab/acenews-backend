"""Source fidelity regressions. No network, model, publishing or personal data."""

from copy import deepcopy
from unittest.mock import Mock

import pytest
import education as edu
from acenews import acebrain, datadesk, precision as L, study, research
from test_acebrain import run, EDIT, HI, PLAN, REF, SOURCE as REPORT

SOURCE = "RBI governor Asha Rao spoke in New Delhi on 17 October 2026. Grants totalled ₹1,23,450.00 crore, up 1.50%. The session began at 09:30 IST."


@pytest.mark.parametrize(
    "bad",
    [
        "October 17, 2026",
        "17 Oct 2026",
        "2026",
        "1.5%",
        "1.50",
        "1.50 percent",
        "₹123450.00 crore",
        "1,23,450.00",
        "9:30 IST",
        "09:31 IST",
        "IMF",
    ],
)
def test_verbatim_source_menu_preserves_source_spelling(bad):
    assert L.nonverbatim(bad, SOURCE)


def test_exact_values_only_in_their_own_reference():
    assert not L.unsupported("RBI reported a rise of 1.50% on 17 October 2026.", SOURCE)
    assert L.values(SOURCE) == [
        "17 October 2026",
        "₹1,23,450.00 crore",
        "1.50%",
        "09:30 IST",
    ]
    assert L.unsupported("₹4 crore", "₹4 lakh")
    assert L.unsupported("10-12%", "10% on Monday, 12% on Tuesday")
    assert not L.unsupported("1.2 million", "US$1.2 million")
    assert L.changed_names("The governor was Asha Roy.", SOURCE) == ["Roy"]
    assert L.changed_names("Asha rao spoke.", SOURCE, ["Asha Rao"]) == []
    plan = dict(
        PLAN,
        names=["Asha Rao", "New Delhi", "RBI"],
        dates=["17 October 2026"],
        numbers=["1.50%", "₹1,23,450.00 crore"],
    )
    refs = [{"text": SOURCE}, REF]
    assert L.verify_plan(plan, refs) == plan
    for changes in [
        dict(names=["Asha Roy"]),
        dict(dates=["17 Oct 2026"]),
        dict(numbers=["1.5%"]),
        dict(context_detail="2025"),
        dict(context_source=True),
        dict(context_detail="RBI"),
    ]:
        with pytest.raises(edu.ValidationError):
            L.verify_plan(dict(plan, **changes), refs)


def test_translation_cannot_drop_repeat_or_change_exact_literals():
    en = "Asha Rao spoke on 17 October 2026 about a 1.50% rise."
    hi = "Asha Rao ने 17 October 2026 को 1.50% बढ़ोतरी की जानकारी दी।"
    L.parallel(en, hi, ["Asha Rao"])
    for target in [
        hi.replace("Asha Rao", "अमित कुमार"),
        hi.replace("17 October", "October 18"),
        hi.replace("1.50%", "1.6%"),
        hi + " Asha Rao",
    ]:
        with pytest.raises(edu.ValidationError):
            L.parallel(en, target, ["Asha Rao"])
    for target in [
        hi.replace("Asha Rao", "आशा राव"),
        hi.replace("17 October", "October 17"),
        hi.replace("1.50%", "1.5%"),
    ]:
        L.parallel(en, target, ["Asha Rao"])


def test_real_failure_pattern_neither_month_nor_ministry_selects_the_source_or_category():
    title = "France deploys police nationwide ahead of cost-of-living protests"
    notes = [
        "Ministry wants to avoid October 17 events",
        "President discusses October 17 preparations",
    ]
    assert research.keywords(title, notes)[:2] == ["france", "police"]
    assert study.reader_topic("schemes", "International") == "international"
    assert study.reader_topic("awards", "Science") == "science"
    assert study.reader_topic("economy", "International") == "economy"
    assert study.reader_topic("schemes", "National") == "schemes"
    g, held, _ = run(plan=dict(PLAN, context_source=-1))
    assert held["status"] == "held" and not g.translator.translate.called
    assert not g.stats["qwen_drafts"]


def test_invalid_source_plan_is_retried_or_held_before_qwen_draft():
    g, a, _ = run(plan=dict(PLAN, names=["Asha Rao"]))
    assert (
        a["status"] == "held"
        and g.stats["source_plan_retry"] == 1
        and not g.stats["qwen_drafts"]
    )
    assert not g.quiz.called


def test_unconnected_secondary_fact_and_missing_quantity_are_repaired():
    data = deepcopy(EDIT)
    data["background"] = data["background"].replace("sampling", "fixed")
    data["evidence"][0]["fact"] = "The laboratory accepted readings in the district."
    repaired = list(EDIT["paragraphs"])
    repaired[0] += " The laboratory checked 79 samples in March."
    # Keep the reference assignment fixed and force a repair of the body and context.
    translated = dict(
        HI,
        content=HI["content"].replace(
            "पहचान करती है।", "पहचान करती है। जाँच March में 79 नमूनों पर हुई।"
        ),
    )
    translated["key_facts"] = [
        HI["key_facts"][0].replace("मार्च में ", "").replace("79 ", ""),
        *HI["key_facts"][1:],
    ]
    gen, article, _ = run(
        edit=[data, dict(background=EDIT["background"], paragraphs=repaired)],
        hi=translated,
    )
    assert gen.stats["unused_context"] and gen.stats["missing_literals"]
    assert article["status"] == "published" and article["content"].count("March") == 1


def test_hindi_retains_original_date_in_the_same_fact():
    bad = deepcopy(HI)
    bad["key_facts"][0] = bad["key_facts"][0].replace("मार्च", "March")
    g, article, _ = run(hi=[bad, {"key_facts": HI["key_facts"]}])
    assert g.stats["hindi_retry"] == 0 and article["status"] == "published"
    assert g.ask.call_args_list[2].args[0] == study.HINDI


def test_source_ids_preserve_values_without_asking_a_model_to_retype_them():
    refs = [dict(text="Save\nShare\n" + SOURCE), REF]
    fields, primary, extra = L.menus(refs)
    assert "Asha Rao" in primary.values()
    assert "New Delhi" in primary.values()
    keys = [
        k
        for k, v in primary.items()
        if v
        in ("Asha Rao", "New Delhi", "17 October 2026", "₹1,23,450.00 crore", "1.50%")
    ]
    key = next(k for k, (_, v) in extra.items() if v == "sampling")
    result = dict(
        primary_ids=keys, context_id=key, connection="Research measured the baseline."
    )
    plan = L.resolve_ids(result, fields, primary, extra)
    L.verify_plan(plan, refs)
    assert set(L.anchors(plan)) == {
        "Asha Rao",
        "New Delhi",
        "17 October 2026",
        "₹1,23,450.00 crore",
        "1.50%",
    }
    assert L.omissions(plan, SOURCE.replace("1.50%", "1.5%")) == ["1.50%"]
    schema = L.select_schema(primary, extra)
    assert set(schema["properties"]["primary_ids"]["items"]["enum"]) == set(primary)
    for change in (
        {"context_id": "R3_400"},
        {"primary_ids": ["P999"]},
        {"primary_ids": ["Asha Roy"]},
    ):
        with pytest.raises(edu.ValidationError):
            L.resolve_ids(dict(result, **change), fields, primary, extra)


def test_auto_editor_receives_every_omission_and_keeps_exact_forms():
    gen, a, _ = run()
    data = gen.ask.call_args_list[1].args[1]
    assert data["omitted_by_draft"] == ["six", "84", "79"]
    assert gen.stats["draft_omissions"] == 3
    assert a["quality_report"]["checks"]["exact_details"]
    assert all(
        "79" in a["localizations"][lang]["key_facts"][0] for lang in ("en", "hi")
    )


def test_previous_rejections_recovered_together_without_retyping_any_figures():
    data = deepcopy(EDIT)
    data.update(
        title="New Village Water Checks Cover Six Stations",
        brief="Too short.",
        paragraphs=["Not enough."],
        revision=[],
    )
    data["evidence"][1]["fact"] = "The village project now covers six stations."
    replacement = dict(
        brief=EDIT["brief"],
        paragraphs=EDIT["paragraphs"],
        revision=EDIT["revision"],
        evidence=deepcopy(EDIT["evidence"]),
    )
    replacement["evidence"][1]["fact"] = replacement["evidence"][1]["fact"].replace(
        "sampling", "[[CONTEXT]]"
    )
    broken = deepcopy(HI)
    broken["key_facts"][0] = "गलत अनुवाद 78।"
    gen, a, _ = run(
        edit=[data, replacement], hi=[broken, {"key_facts": HI["key_facts"]}]
    )
    assert a["status"] == "published" and a["title"] == data["title"]
    assert gen.stats["hindi_retry"] == 1 and gen.stats["section_repairs"] == 1
    assert gen.stats["short_body"] and gen.stats["missing_context_fact"]
    assert not gen.stats["changed_literal"]
    assert a["localizations"]["hi"] == HI


def test_format_repair_never_changes_a_number_or_converts_units():
    options = L.equivalents(["17 October 2026", "1.50%", "₹1,25,000", "12 km", "-4%"])
    assert (
        L.substitute("October 17, 2026 and ₹125000 or 1.5%", options)
        == "17 October 2026 and ₹1,25,000 or 1.50%"
    )
    for text in (
        "18 October 2026",
        "1.51%",
        "125000",
        "₹125001",
        "12 kg",
        "+4%",
        "4%",
        "17/10/26",
    ):
        assert L.substitute(text, options) == text
    assert L.substitute("1.50%", L.equivalents(["1.5%", "1.500%"])) == "1.50%"


def test_quiz_repairs_a_local_rejection_before_only_one_audit():
    from test_education import examiner, fixture, replies

    article, _, questions = fixture()
    article["explanation_mode"] = "acebrain_study"
    for q in questions:
        hi = q["localizations"]["hi"]
        hi["explanation"] = "लेख में " + hi["options"][0] + " का उल्लेख है।"
    updated = deepcopy(questions[1])
    updated["localizations"]["en"]["question"] = "Who was in charge of the mission?"
    questions[1]["localizations"]["hi"]["explanation"] = "missing Hindi"
    g = edu.Generator(None)
    g.ask = replies(
        {"status": "ready", "questions": deepcopy(questions)},
        updated,
        examiner([*deepcopy(questions), deepcopy(updated)]),
    )
    result = g.quiz(article)
    assert len(result) == 5
    assert updated["localizations"]["en"]["question"] in [q["localizations"]["en"]["question"] for q in result]
    assert g.ask.call_count == 3 and g.stats["validation_retries"] == 1
    assert sum(c.args[0] == edu.QUIZ_REVIEW for c in g.ask.call_args_list) == 1


def test_a_model_that_refuses_the_longer_request_still_makes_the_plan():
    """The request brings the data sheet along. Without it the plan alone is enough to go on."""
    refs = [dict(REF, text=REPORT), REF]
    gen = acebrain.AceBrain(None, translator=Mock())
    asked = []

    def ask(prompt, data, schema, **how):
        asked.append((prompt.endswith(datadesk.SHEET), "acts" in schema["properties"], bool(how)))
        if how:
            raise edu.Unavailable("no model")
        return dict(primary_ids=list(data["primary"])[:3], context_id="NONE", connection="")

    gen.ask = ask
    plan, told = L.select(gen, refs, True, (datadesk.WITH_PLAN, datadesk.SHEET_SCHEMA))
    assert plan["context_source"] == 0 and told is None and gen.stats["plan_without_sheet"] == 1
    assert asked == [(True, True, True), (False, False, False)]
    # A plan that is asked for alone has nothing to leave out, and the story waits as before.
    gen.ask = Mock(side_effect=edu.Unavailable("no model"))
    with pytest.raises(edu.Unavailable):
        L.select(gen, refs, True)
    assert gen.ask.call_count == 1
