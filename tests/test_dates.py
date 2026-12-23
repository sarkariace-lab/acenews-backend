"""Words such as Tuesday or in May get the calendar date a reader of the report understands."""

from datetime import date, datetime

import pytest

import education as edu
from acenews import dates, editor, facts as F, repairs, study
from test_acebrain import run

TUESDAY = date(2026, 12, 22)


@pytest.mark.parametrize("text,expected", [
    ("The Ministry of Defence on Tuesday signed a contract.", {"Tuesday": "December 22, 2026"}),
    ("The ministry on Monday signed a contract.", {"Monday": "December 21, 2026"}),
    ("On Sunday the minister opened the bridge.", {"Sunday": "December 20, 2026"}),
    ("The panel will meet on Friday.", {"Friday": "December 25, 2026"}),
    ("On Thursday, the court will hear the plea.", {"Thursday": "December 24, 2026"}),
    ("The officer who will lead the team said on Monday that work had begun.", {"Monday": "December 21, 2026"}),
    ("The scheme, which will cover farmers, was cleared on Saturday.", {"Saturday": "December 19, 2026"}),
    ("The last hearing was held last Tuesday.", {"Tuesday": "December 15, 2026"}),
    ("The strength was increased from 34 to 38 in May.", {"May": "May 2026"}),
    ("Earlier this year in the month of May, the strength was raised.", {"May": "May 2026", "this year": "2026"}),
    ("The mission will be launched in March.", {"March": "March 2027"}),
    ("States must finish the work by March.", {"March": "March 2027"}),
    ("Exports rose in January.", {"January": "January 2026"}),
    ("Earlier in October, the minister said the council would consider changes.", {"October": "October 2026"}),
    ("They can expect a cautious approach from January, when a new House takes charge.", {"January": "January 2027"}),
    ("Exports rose in May last year.", {"May": "May 2025"}),
    ("The minister said today that talks begin tomorrow.", {"today": "December 22, 2026", "tomorrow": "December 23, 2026"}),
    ("Output fell last month.", {"last month": "November 2026"}),
    ("Revenue grew in the current financial year.", {"current financial year": "2026-27"}),
    ("Defaults fell from the previous fiscal.", {"previous fiscal": "2025-26"}),
])
def test_words_become_dates(text, expected):
    found = dates.calendar_dates(text, TUESDAY)
    found = {k: v for k, v in found.items() if k in expected or k != "last year"}
    assert found == expected


@pytest.mark.parametrize("text", [
    "He was appointed in May 2023.",
    "In 2021 he was arrested, and he was freed in May.",
    "The case began in 2019. He was freed in May.",
    "Prices may rise.",
    "Markets were shut for Good Friday.",
    "The Sunday Times reported it.",
    "The May Day rally was peaceful.",
    "The court rose on December 16.",
    "In April, the region enters its lean season.",
    "Registration is open from Monday to Friday every week.",
    "We must prepare for the droughts of tomorrow.",
    "The booster was moved on Thursday, Dec. 3, 2026, at the centre.",
    "The hearing is on December 8 (Tuesday).",
])
def test_other_words_get_no_date(text):
    assert not dates.calendar_dates(text, TUESDAY)


@pytest.mark.parametrize("text, expected", [
    ("The Speaker announced the adjournment of the proceedings until 11:00 AM on Wednesday.", "December 23, 2026"),
    ("The court postponed the hearing to 2 pm on Wednesday.", "December 23, 2026"),
    ("The House was adjourned for the day on Wednesday.", "December 16, 2026"),
    ("Rain continued until Wednesday.", "December 16, 2026"),
])
def test_a_sitting_is_put_off_to_a_day_to_come(text, expected):
    """An article of 22 December said that the House met again on December 16."""
    assert dates.calendar_dates(text, date(2026, 12, 22)) == {"Wednesday": expected}


def test_word_with_two_meanings_in_one_report_is_left_out():
    text = "The House rose on Friday. The committee will meet on Friday."
    assert dates.calendar_dates(text, TUESDAY) == {}


def test_month_after_new_year_belongs_to_the_old_year():
    text = "The Bill was passed in December. The rules will apply from April."
    assert dates.calendar_dates(text, date(2027, 1, 4)) == {"December": "December 2026", "April": "April 2027"}
    assert dates.calendar_dates("Growth slowed this fiscal.", date(2027, 1, 4)) == {"this fiscal": "2026-27"}


def test_today_is_the_day_of_the_newsroom():
    evening = datetime(2026, 12, 22, 19, 0)
    assert dates.local_day(evening, "DD News") == date(2026, 12, 23)
    assert dates.local_day(evening, "NASA") == date(2026, 12, 22)
    assert dates.dated(dict(label="NASA", text="The rocket lifted off today."), evening)["dates"] == {"today": "December 22, 2026"}
    assert dates.local_day(None) is None and dates.calendar_dates("today", None) == {}


def test_evidence_supports_the_written_out_date_and_no_other():
    ref = dates.dated(dict(text="The ministry on Tuesday signed a contract for two systems."), datetime(2026, 12, 22, 13, 0))
    assert not F.unsupported("The contract was signed on December 22, 2026.", dates.evidence(ref))
    assert F.unsupported("The contract was signed on December 21, 2026.", dates.evidence(ref))
    assert dates.dated(dict(text="No date here."), datetime(2026, 12, 22)) == dict(text="No date here.")


def days(text):
    return [(s.value.day, s.value.month, s.value.year) if isinstance(s.value, F.Date) else s.raw for s in F.spans(text)]


@pytest.mark.parametrize("text,expected", [
    ("meetings held on November 5, 7 and 18, and December 11", [(5, 11, None), (7, 11, None), (18, 11, None), (11, 12, None)]),
    ("November 5, 7, 18 and December 11", [(5, 11, None), (7, 11, None), (18, 11, None), (11, 12, None)]),
    ("The oath was taken on December 21 and 22.", [(21, 12, None), (22, 12, None)]),
    ("The festival runs from December 16-21, 2026.", [(16, 12, 2026), (21, 12, 2026)]),
    ("यह 16-21 दिसंबर 2026 तक चलेगा।", [(16, 12, 2026), (21, 12, 2026)]),
    ("बैठक 5, 7 और 18 नवंबर को हुई।", [(5, 11, None), (7, 11, None), (18, 11, None)]),
    ("from 16 to 21 December 2026", [(16, 12, 2026), (21, 12, 2026)]),
    ("The panel was formed on 3rd of September.", [(3, 9, None)]),
    ("as on 31.03.2026", [(31, 3, 2026)]),
])
def test_each_day_of_a_list_is_a_date(text, expected):
    assert days(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("On December 21, 22 people died.", [(21, 12, None), "22"]),
    ("On December 21 and 22 people died.", [(21, 12, None), "22"]),
    ("Prices rose from December 3 to 9%.", [(3, 12, None), "9%"]),
    ("With the toll at 15, 18 November was a day of mourning.", ["15", (18, 11, None)]),
    ("The fee was Rs 5 and 18 November was the last day.", ["Rs 5", (18, 11, None)]),
    ("December 21, 2026 and 5 others", [(21, 12, 2026), "5"]),
])
def test_a_count_beside_a_date_stays_a_count(text, expected):
    assert days(text) == expected


@pytest.mark.parametrize("en,hi,right", [
    ("It runs from December 16-21, 2026.", "यह 16-21 दिसंबर 2026 तक चलेगा।", True),
    ("It met on November 5, 7 and 18.", "इसकी बैठक 5, 7 और 18 नवंबर को हुई।", True),
    ("It will be held from December 16 to 21.", "यह 16 से 21 दिसंबर तक होगा।", True),
    ("It met on December 21 and 23.", "इसकी बैठक 21 और 22 दिसंबर को हुई।", False),
])
def test_hindi_with_the_same_days_is_accepted(en, hi, right):
    assert F.parallel(en, hi) is right


def test_one_day_of_a_list_supports_a_claim_and_the_plan_names_its_month():
    source = "The Collegium met on November 5, 7 and 18 and recommended two names."
    assert not F.unsupported("It met on November 7.", source)
    assert F.unsupported("It met on November 8.", source)
    plan = F.freeze("Collegium recommends two names", source)
    assert "7" not in plan["required"] and all("November" in d for d in plan["dates"])
    assert not F.missing(plan["dates"], "The Collegium met on November 5, 7 and 18.")


def test_article_with_the_date_behind_a_weekday_passes_the_editor_check():
    _, article, _ = run()
    article["background"] += " The contract was signed on December 22, 2026."
    text = " ".join(editor.strings(edu.english(article))).replace("on December 22, 2026", "on Tuesday")
    plain = [dict(ref, text=text) for ref in article["evidence_sources"]]
    plan = dict(required=[], context_source=1, context_detail="sampling", names=[], numbers=[], dates=[], primary_words=400)

    def values(refs):
        found = study.english_problems(article, refs, editor.Guard("", ""), plan)
        return [reason for _, reason, _ in found if reason in ("unsupported_value", "evidence_mismatch")]

    assert values(plain) == ["unsupported_value"]
    dated = [dates.dated(ref, datetime(2026, 12, 22, 13, 0)) for ref in plain]
    assert values(dated) == []
    # A report of the next week's Tuesday does not support the same date.
    assert values([dates.dated(ref, datetime(2026, 12, 30, 13, 0)) for ref in plain]) == ["unsupported_value"]


def test_repair_step_knows_the_date_behind_a_weekday():
    ref = dates.dated(dict(text="The contract was signed on Tuesday."), datetime(2026, 12, 22, 13, 0))
    plan = dict(title="Contract signed", context_source=0)
    assert not list(repairs.repairs(dict(brief="It was signed on December 22, 2026."), [ref], plan))
    assert list(repairs.repairs(dict(brief="It was signed on December 24, 2026."), [ref], plan))
