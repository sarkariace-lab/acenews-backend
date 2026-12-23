"""One model keeps the data of a story: whose each number, day and act is. It helps the editor and never refuses a story."""

from collections import Counter
from unittest.mock import Mock

import pytest

import education as edu
from acenews import datadesk, study
from test_acebrain import EDIT, ROW, SOURCE, run

REPORT = dict(
    label="Test",
    date="2026-12-22",
    text="Commerce Minister Piyush Goyal told the Lok Sabha on Tuesday that India had concluded ten trade agreements covering 39 "
    "countries in six years. The Lok Sabha passed the Bill on December 21. The Chief Minister said the result would be the same "
    "with 543 or 850 seats.",
    dates={"Tuesday": "December 22, 2026"},
)


def value(quote="ten trade agreements covering 39 countries in six years", value="39 countries", source=0, **extra):
    return dict(dict(source=source, quote=quote, value=value, owner="India's ten trade agreements", meaning="how many countries they cover", when="not given"), **extra)


def act(quote="The Lok Sabha passed the Bill on December 21", who="The Lok Sabha", did="passed the Bill, one House of two", when="December 21", source=0):
    return dict(source=source, quote=quote, who=who, did=did, when=when)


def view(quote="The Chief Minister said the result would be the same with 543 or 850 seats", who="The Chief Minister", said="expects the same result with 543 or 850 seats", when="not given", source=0):
    return dict(source=source, quote=quote, who=who, said=said, when=when)


def made(*data, acts=(), views=(), mix_ups=(), refs=(REPORT,)):
    return datadesk.verified(dict(data=list(data), acts=list(acts), views=list(views), mix_ups=list(mix_ups)), list(refs))


SHEET = made(value(), acts=[act()], mix_ups=["39 counts the countries, ten counts the agreements."])


# --- the sheet --------------------------------------------------------------------------------


def test_a_row_says_whose_a_value_is():
    [row] = SHEET["data"]
    assert row == dict(id="D1", value="39 countries", owner="India's ten trade agreements", meaning="how many countries they cover", when="not given", source=0)
    [done] = SHEET["acts"]
    assert done["id"] == "A1" and done["who"] == "The Lok Sabha" and done["when"] == "December 21"
    # The words of the report stay out of it, so that the editor does not copy them.
    assert "quote" not in row and "quote" not in done


@pytest.mark.parametrize("row", [
    value(quote="India signed 39 agreements with many partners last week"),  # no such words
    value(value="93 countries"),  # no such value
    value(source=1), value(source="0"), value(owner=""), value(quote="39"), "x", None,
])
def test_a_row_that_the_report_does_not_bear_out_is_left_out(row):
    assert made(row)["data"] == []


def test_a_day_that_the_report_does_not_tell_is_not_given():
    assert made(acts=[act(when="December 23, 2026")])["acts"][0]["when"] == "not given"
    assert made(acts=[act(when="December 22, 2026", quote="told the Lok Sabha on Tuesday that India")])["acts"][0]["when"] == "December 22, 2026"
    assert made(mix_ups=["The Bill passed on December 21, not on December 29."])["mix_ups"] == []


def test_a_view_keeps_its_direction():
    [row] = made(views=[view(), view(who="")])["views"]
    assert row == dict(id="V1", who="The Chief Minister", said="expects the same result with 543 or 850 seats", when="not given", source=0)


def test_a_count_stays_as_the_report_prints_it():
    """The desk wrote "10 agreements" for "ten trade agreements". Our checks would call that 10 invented."""
    found = made(value(value="10 agreements", meaning="how many of the 10 agreements cover 39 countries"), value(value="11 agreements"), mix_ups=["39 counts the countries, 10 counts the agreements."])
    [row] = found["data"]
    assert row["value"] == "ten agreements" and row["meaning"].startswith("how many of the ten agreements cover 39")
    assert found["mix_ups"] == ["39 counts the countries, ten counts the agreements."]


def test_a_sheet_with_hardly_a_row_is_none():
    gen = Mock(stats=Counter(), ask=Mock(return_value=dict(data=[value()], acts=[act()], mix_ups=[])))
    assert datadesk.make(gen, [REPORT]) is None
    gen.ask.return_value["acts"].append(act(who="The House"))
    assert len(datadesk.make(gen, [REPORT, None])["acts"]) == 2
    assert gen.stats == {"data_sheet_missing": 1, "data_sheets": 1}


def test_the_sheet_of_the_main_report_alone():
    other = dict(REPORT, text=REPORT["text"].replace("39", "38"))
    both = made(value(), value(quote="ten trade agreements covering 38 countries in six years", value="38 countries", source=1), refs=(REPORT, other))
    assert [r["value"] for r in datadesk.of_main_report(both)["data"]] == ["39 countries"]
    assert datadesk.of_main_report(None) is None


# --- it replaces the outline of the small local model ------------------------------------------------


def test_a_plan_is_marked_as_not_done_yet():
    """"Will move the Bill" became "moved the Bill" in an article, although the sheet called it planned."""
    quote = "The Lok Sabha passed the Bill on December 21"
    states = {}
    for did in ("planned to move the Bill", "will take up the Bill", "is scheduled to vote on the Bill", "to visit Japan", "proposed to raise the tax",
                "passed the Bill", "set up a panel", "proposed a new tax", "scheduled the vote for Friday"):
        [row] = made(acts=[act(quote=quote, did=did)])["acts"]
        states[did] = row.get("state")
    assert [d for d, s in states.items() if s] == ["planned to move the Bill", "will take up the Bill", "is scheduled to vote on the Bill", "to visit Japan", "proposed to raise the tax"]
    assert set(states.values()) == {datadesk.NOT_YET, None}
    assert datadesk.NOT_YET in datadesk.FOR_EDITOR and datadesk.NOT_YET in datadesk.FOR_AUDITOR


def test_a_row_gives_the_date_and_not_the_word_of_the_report():
    [row] = made(value(when="Tuesday"))["data"]
    assert row["when"] == "December 22, 2026"
    assert made(value(meaning="not given"), value(owner="unknown"), value(value="none"))["data"] == []


def test_a_desk_that_does_not_answer_costs_no_story(capsys):
    gen = Mock(stats=Counter())
    for gen.ask in (Mock(side_effect=edu.Unavailable("model_unavailable")), Mock(return_value={}), Mock(side_effect=edu.ValidationError("malformed_model_response"))):
        assert datadesk.make(gen, [REPORT]) is None
    assert datadesk.make(gen, [REPORT], dict(data="x", acts=[None])) is None
    assert gen.stats == {"data_sheet_missing": 4}
    out = capsys.readouterr().out
    assert "no sheet Unavailable" in out and "no sheet too few rows" in out


def told(quotes=None):
    """The model's rows about the story that the stand-ins of these tests tell."""
    quotes = quotes or [" ".join(s.split()[:8]) for s in SOURCE.replace("\n", " ").split(". ") if len(s.split()) >= 8][:4]
    did = ("tells councils about unsafe water results", "checks each sample label before testing", "compares readings with the well location", "keeps sampling the villages every week")
    return dict(data=[], acts=[act(quote=q, who="The laboratory", did=d, when="not given") for q, d in zip(quotes, did)], views=[], mix_ups=["A warning is not a monthly report."])


def test_the_editor_starts_from_the_sheet_and_the_small_model_rests():
    """The local model took two minutes an article for notes and a draft. The desk takes seconds."""
    g, article, private = run(sheet=told())
    assert article["status"] == "published" and not g.infer.called and article["writer_model"] == "Gemini data sheet"
    [edit] = asked(g, (study.EDIT, study.SINGLE_EDIT))
    assert "Fact: The laboratory tells councils about unsafe water results" in edit.args[1]["draft"]
    assert "The laboratory tells councils about unsafe water results" in private["facts"]["what"]
    assert g.stats["desk_outlines"] == g.stats["data_sheets"] == 1 and not g.stats["qwen_drafts"]


def test_the_notes_of_the_sheet_may_keep_the_words_of_the_report(monkeypatch):
    """A short report left fewer than three notes, and the small model took a minute more for its own.
    Only the editor reads these notes. The finished article is still checked for copied wording."""
    seen = []
    parse = study.parse_notes
    monkeypatch.setattr(study, "parse_notes", lambda *a: seen.append(a[2]) or parse(*a))
    copied = told()
    sentences = [s.split() for s in SOURCE.replace("\n", " ").split(". ") if len(s.split()) >= 8]
    for row, words in zip(copied["acts"], sentences):
        row.update(who=words[0], did=" ".join(words[1:8]))
    g, article, private = run(sheet=copied)
    assert article["status"] == "published" and not g.infer.called and seen == [None]
    assert " ".join(sentences[0][:8]) in private["facts"]["what"]


def test_a_note_is_cut_to_the_length_that_its_check_allows():
    base = "The period 1991-2020 is the base for all of the temperature measurements in this report"
    rows = made(value(quote=base, value="1991-2020", meaning="period used as the base for all of the temperature measurements in this report"), refs=(dict(REPORT, text=base),))
    [note] = [n for n in datadesk.notes(rows).splitlines() if "1991" in n]
    assert len(study.E.words(note)) == 12 and note.startswith("- 1991-2020: period used")


def test_without_a_useful_sheet_the_small_model_drafts_as_before():
    for sheet in (None, told(["These words stand in no report of the day"] * 4)):
        g, article, _ = run(sheet=sheet)
        assert article["status"] == "published" and g.infer.call_count == 2 and g.stats["qwen_drafts"] == 1
        assert article["writer_model"].startswith("Qwen")


def test_the_sheet_costs_no_request_when_a_second_source_is_chosen():
    """The free models answer about a thousand requests a day, and two editions need nearly all of them."""
    with_sheet, without = run(sheet=told())[0], run()[0]
    assert with_sheet.ask.call_count == without.ask.call_count
    [plan] = asked(with_sheet, study.precision.PLAN)
    assert plan.args[0].endswith(datadesk.WITH_PLAN) and {"primary_ids", "data", "acts", "views", "mix_ups"} <= set(plan.args[2]["properties"])
    assert not asked(with_sheet, datadesk.SHEET)


def test_the_reserve_model_makes_plan_and_sheet_one_after_the_other(monkeypatch):
    """It did not manage both in one answer in ten tries, but each alone."""
    monkeypatch.setattr("acenews.acebrain.AceBrain.quick", lambda self: False)
    g, article, _ = run(sheet=told())
    [plan] = asked(g, study.precision.PLAN)
    [sheet] = asked(g, datadesk.SHEET)
    assert article["status"] == "published" and "acts" not in plan.args[2]["properties"] and g.stats["data_sheets"] == 1


def test_a_story_with_one_report_gets_its_sheet_by_a_request_of_its_own():
    row = dict(ROW, source="NASA", link="https://www.nasa.gov/river", _full_report=True)
    report = SOURCE + " " + "The district has published a monitoring plan for this pilot. " * 10
    g, article, _ = run(sheet=told(), extra=(), row=row, source=report, edit=dict(EDIT, evidence=[dict(e, source=0) for e in EDIT["evidence"]]))
    assert article["status"] == "published" and article["source_mode"] == "single_source" and not g.infer.called
    [sheet] = asked(g, datadesk.SHEET)
    assert len(sheet.args[1]["references"]) == 1 and g.stats["data_sheets"] == 1 and not asked(g, study.precision.PLAN)


def test_a_plan_that_is_asked_for_again_does_not_bring_a_second_sheet():
    refs = [dict(label="Test", text=SOURCE), dict(label="Other", text="A sampling programme at six public stations gave the laboratory a baseline.")]
    wrong = dict(primary_ids=["none"], context_id="NONE", connection="", **told())
    gen = Mock(stats=Counter(), remaining=20, expired=lambda: False)

    def ask(prompt, data, schema, **how):
        if gen.ask.call_count == 1:
            return wrong
        assert not how and "acts" not in schema["properties"] and data["repair"] == "unknown primary id".replace(" ", "_")
        return dict(primary_ids=list(data["primary"])[:3], context_id="NONE", connection="")

    gen.ask = Mock(side_effect=ask)
    plan, answer = study.precision.select(gen, refs, True, (datadesk.WITH_PLAN, datadesk.SHEET_SCHEMA))
    assert plan["context_source"] == 0 and answer is wrong and gen.ask.call_count == 2


# --- the editor and the auditor get it ----------------------------------------------------------------


def asked(gen, start):
    return [c for c in gen.ask.call_args_list if c.args[0].startswith(start)]


def test_the_editor_and_the_auditor_get_the_sheet():
    g, article, _ = run(sheet=told())
    assert article["status"] == "published"
    [edit] = asked(g, (study.EDIT, study.SINGLE_EDIT))
    sheet = edit.args[1]["data_sheet"]
    assert datadesk.FOR_EDITOR in edit.args[0] and [r["id"] for r in sheet["acts"]] == ["A1", "A2", "A3", "A4"]
    [audit] = asked(g, (study.AUDITOR, study.SINGLE_AUDIT))
    assert audit.args[0].endswith(datadesk.FOR_AUDITOR) and audit.args[1]["data_sheet"] == sheet


def test_an_auditor_may_judge_every_sentence_where_three_facts_were_asked_for():
    """The reserve model answered with one value for each of 32 sentences."""
    audit = dict(approved=True, context_supported=True, exact_details=True, problems=[])
    assert study.passed(dict(audit, fact_checks=[True] * 3), []) and study.passed(dict(audit, fact_checks=[True] * 3 + [False] * 29), [])
    assert not any(study.passed(dict(audit, fact_checks=facts), []) for facts in ([True] * 2, [True, False, True], None, []))
    assert not study.passed(dict(audit, fact_checks=[True] * 32), [dict(verdict="contradicted")])


def test_a_story_without_a_sheet_goes_on_as_before():
    g, article, _ = run()
    assert article["status"] == "published"
    assert "data_sheet" not in str([c.args[1].keys() for c in g.ask.call_args_list])
