"""Days, counts, studies and Houses that an article may not add to its reports (23 December 2026)."""

from copy import deepcopy
from datetime import date, datetime
from unittest.mock import Mock

import pytest

from acenews import dates, facts as F, repairs, research
from test_acebrain import EDIT

POLICY = (
    "The Health Ministry has expanded the National Policy for Rare Diseases, 2021, by five diseases. The new diseases "
    "were brought under Group 1 and Group 2 of the policy. This financial support is given at 16 centres."
)
WEATHER = (
    "The World Meteorological Organization (WMO) said on Tuesday that the El Nino will peak in January. The effects may "
    "last. In its December policy assessment, the Reserve Bank of India had warned of risks to the rabi crop."
)
TUESDAY = {"Tuesday": "December 22, 2026"}


def refs(text, **more):
    return [dict(label="DD News", date="Wed, 23 Dec 2026 04:01:33 +0000", text=text, **more)]


def undated(text, given, title="", field="what_happened"):
    edit = dict(deepcopy(EDIT), **{field: text})
    repairs.undate(edit, given, dict(title=title, context_source=len(given) - 1))
    return edit[field]


# --- how exact a date may be --------------------------------------------------------


@pytest.mark.parametrize("draft, source, fine", [
    ("It was expanded on December 23, 2026.", "Spending rose in 2026-27.", False),
    ("It was expanded on December 23, 2026.", "It was expanded in December 2026.", False),
    ("It began in March 2021.", "It began in 2021.", False),
    ("It began in 2021.", "It began in March 2021.", True),
    ("It met on November 7, 2026.", "It met on November 7.", True),
    ("It met in December 2026.", "It met on December 7, 2026.", True),
])
def test_an_article_is_never_more_exact_than_its_report(draft, source, fine):
    assert bool(F.unsupported(draft, source)) is not fine


@pytest.mark.parametrize("text, found", [
    ("This financial support is given at 16 centres.", {}),
    ("This fiscal deficit is the lowest in years.", {}),
    ("Exports rose this financial year.", {"this financial year": "2026-27"}),
    ("Exports rose this fiscal.", {"this fiscal": "2026-27"}),
    # Counted from the year in the sentence, not from today.
    ("In 2025-26, patent filings grew by 37.5 per cent over the previous year.", {}),
    ("Output grew by 4.5 per cent in November against 6 per cent in the previous month.", {"November": "November 2026"}),
    # A year to come does not make a month of this year doubtful, a past one does.
    ("He will be Chief Justice till 2034. The strength was raised in May.", {"May": "May 2026"}),
    ("He was held in 2021. He was freed in May.", {}),
])
def test_words_that_stand_for_a_date(text, found):
    assert dates.calendar_dates(text, date(2026, 12, 23)) == found


# --- whose day it is ----------------------------------------------------------------


def test_the_day_a_report_came_out_is_not_the_day_of_the_event():
    text = "On December 23, 2026, the Health Ministry expanded the National Policy for Rare Diseases, 2021."
    kept = "The Health Ministry expanded the National Policy for Rare Diseases, 2021."
    assert undated(text, refs(POLICY)) == kept
    # The date of the second report is given to the editor, but no sentence speaks of that day.
    second = dict(label="The Tribune", date="2026-12-22", text=POLICY)
    assert undated(text.replace("23", "22"), [*refs(POLICY), second]) == kept
    assert undated("AIIMS is one of 16 centres under the policy as of December 22, 2026.", [*refs(POLICY), second]) == (
        "AIIMS is one of 16 centres under the policy."
    )


def test_a_day_belongs_to_the_body_that_spoke_then():
    given = refs(WEATHER, dates=TUESDAY)
    assert undated("The Reserve Bank of India warned on December 22, 2026, that the rabi crop is at risk.", given) == (
        "The Reserve Bank of India warned that the rabi crop is at risk."
    )
    for name in ("The World Meteorological Organization", "WMO", "The UN agency WMO"):
        text = f"{name} said on December 22, 2026, that the El Nino will peak in January."
        assert undated(text, given) == text


def test_initials_in_the_report_name_the_body():
    given = refs("The RBI warned on Tuesday that inflation may rise. It kept its rate.", dates=TUESDAY)
    text = "The Reserve Bank of India warned on December 22, 2026, that inflation may rise."
    assert undated(text, given) == text
    given = refs("The Reserve Bank of India warned on Tuesday that inflation may rise.", dates=TUESDAY)
    text = "The RBI warned on December 22, 2026, that inflation may rise."
    assert undated(text, given) == text


@pytest.mark.parametrize("report, title", [
    ("The Air Force will induct three HTT-40 aircraft.", "Three HTT-40 aircraft to be inducted on 22 Dec"),
    ("The Air Force will induct three HTT-40 aircraft on Dec. 22 at Tambaram.", ""),
])
def test_a_day_in_the_headline_or_with_a_short_month_counts(report, title):
    text = "The Air Force inducted three HTT-40 trainer aircraft at Tambaram on December 22, 2026."
    assert undated(text, refs(report), title) == text


@pytest.mark.parametrize("text, kept", [
    ("The action plan for the gharial, released on December 22, 2026, protects its habitat along the river.",
     "The action plan for the gharial protects its habitat along the river."),
    ("The action plan for the gharial was released on December 22, 2026, in the capital of the country.",
     "The action plan for the gharial was released in the capital of the country."),
    ("Three trainer aircraft were inducted at the Tambaram air base on 22 Dec.",
     "Three trainer aircraft were inducted at the Tambaram air base."),
    # Without the day "a report published" would be left over. The editor has to rewrite it.
    ("A bank report published on December 20, 2026, puts the loss of grain at 38 million tonnes.", None),
])
def test_a_sentence_stays_whole_without_its_day(text, kept):
    assert undated(text, refs("The plan protects the gharial.")) == (kept or text)


# --- the size of a scheme -----------------------------------------------------------


def test_two_named_groups_are_not_all_groups():
    text = (
        "Students should note that the policy sorts diseases into two groups by the length of the treatment. A common trap "
        "is to assume that all rare diseases are covered, because only the listed ones qualify for the financial assistance."
    )
    edit = dict(deepcopy(EDIT), exam_relevance=text)
    repairs.drop_inventions(edit, refs(POLICY), dict(title="", context_source=0))
    assert edit["exam_relevance"].startswith("A common trap")
    edit = dict(deepcopy(EDIT), exam_relevance=text)
    repairs.drop_inventions(edit, refs(POLICY + " The policy has 2 groups."), dict(title="", context_source=0))
    assert edit["exam_relevance"] == text


# --- one House or Parliament --------------------------------------------------------


@pytest.mark.parametrize("report, title, right", [
    ("Meanwhile, Lok Sabha approved more money for solar power.", "Parliament Approves More Money for Solar Power",
     "Lok Sabha Approves More Money for Solar Power"),
    ("The Bill was passed by voice vote in the Rajya Sabha.", "Delhi Bill Passed by Parliament",
     "Delhi Bill Passed by the Rajya Sabha"),
    # Both Houses, or the report itself says Parliament.
    ("The Rajya Sabha passed the Bill. The Lok Sabha had cleared it on Monday.", "Parliament Passes Sports Bill", None),
    ("Parliament on Tuesday passed the Bill after the Rajya Sabha approved it.", "Parliament Passes Sports Bill", None),
    ("The minister spoke in the Lok Sabha.", "Parliament Passes Sports Bill", None),
])
def test_one_house_is_not_parliament(report, title, right):
    edit = dict(deepcopy(EDIT), title=title)
    repairs.right_house(edit, refs(report), dict(title="", context_source=0))
    assert edit["title"] == (right or title)


@pytest.mark.parametrize("text, right", [
    ("Parliament has approved more money for solar power. It goes to roofs.",
     "The Lok Sabha has approved more money for solar power. It goes to roofs."),
    ("The minister said that Parliament approved the money on Tuesday.",
     "The minister said that the Lok Sabha approved the money on Tuesday."),
    ("The money flows once Parliament approves the demand.", None),
    ("Parliament's committee approved the report.", None),
])
def test_a_sentence_names_the_house(text, right):
    edit = dict(deepcopy(EDIT), what_happened=text)
    repairs.right_house(edit, refs("Lok Sabha approved the money."), dict(title="", context_source=0))
    assert edit["what_happened"] == (right or text)


# --- research papers ----------------------------------------------------------------


@pytest.mark.parametrize("report, topic, asked", [
    ("The pension scheme has reached ten crore members.", "economy", ["economy"]),
    ("The UN climate fund approved 83 million dollars.", "environment", ["economy"]),
    ("Researchers in Pune found a new frog.", "environment", ["environment", "economy"]),
])
def test_a_paper_joins_only_a_report_on_research(monkeypatch, report, topic, asked):
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    finder = research.Research(set())
    finder.lookup = Mock(return_value=[])
    row = dict(title="Story of the day", source="DD News", link="https://ddnews.gov.in/1", datetime=datetime(2026, 12, 23))
    finder.for_story(row, report, [], topic)
    assert [call.args[-1] for call in finder.lookup.call_args_list] == asked
