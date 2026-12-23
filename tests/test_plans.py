"""What a report only announces must not become something that has happened."""

import pytest

from acenews import repairs

REPORT = dict(
    label="Test",
    date="Wed, 23 Dec 2026 08:39:00 +0530",
    text="Sports minister Asha Rao will move the Clean Sport (Amendment) Bill for passage in the Rajya Sabha on Wednesday. "
    "The Asian river summit will be held in Jaipur on January 15, 2027. Foreign ministers of nine countries will sign a water pact there. "
    "On Tuesday, the health ministry said the ministry is set to launch a vaccine portal for villages.",
    dates={"Wednesday": "December 23, 2026", "Tuesday": "December 22, 2026"},
)


def told(sentence, field="brief", report=REPORT["text"]):
    edit = {field: sentence}
    repairs.still_planned(edit, [dict(REPORT, text=report)], dict(title="", context_source=0))
    return edit[field]


@pytest.mark.parametrize(
    "wrong, right",
    [
        # The day of the plan is the day of the report: it is past when the note is read.
        (
            "Sports Minister Asha Rao moved the Clean Sport Amendment Bill in the Rajya Sabha on December 23, 2026. It has five clauses.",
            "Sports Minister Asha Rao was scheduled to move the Clean Sport Amendment Bill in the Rajya Sabha on December 23, 2026. It has five clauses.",
        ),
        ("Who moved the Clean Sport Amendment Bill?", "Who was scheduled to move the Clean Sport Amendment Bill?"),
        ("The Asian river summit was held in Jaipur on January 15, 2027.", "The Asian river summit will be held in Jaipur on January 15, 2027."),
        ("Nine foreign ministers have signed a water pact.", "Nine foreign ministers will sign a water pact."),
        # Tuesday is the day of the statement, not of the launch.
        ("The ministry launched a vaccine portal for villages.", "The ministry will launch a vaccine portal for villages."),
    ],
)
def test_a_plan_stays_a_plan(wrong, right):
    assert told(wrong) == right
    # Every part of an edition is looked at.
    edit = dict(paragraphs=["Nothing new.", wrong], evidence=[dict(fact=wrong, source=0)], revision=[dict(question="What is new?", answer=wrong)])
    repairs.still_planned(edit, [REPORT], dict(title="", context_source=0))
    assert edit["paragraphs"][1] == edit["evidence"][0]["fact"] == edit["revision"][0]["answer"] == right


def test_a_headline_names_the_plan():
    assert told("Sports Minister Moves Clean Sport Bill in Rajya Sabha", "title") == "Sports Minister to Move Clean Sport Bill in Rajya Sabha"
    assert told("Minister to Move Clean Sport Bill", "title") == "Minister to Move Clean Sport Bill"


@pytest.mark.parametrize(
    "sentence",
    [
        "Asha Rao will move the Clean Sport Amendment Bill in the Rajya Sabha.",
        "Asha Rao moved to Delhi as a child.",  # another object
        "The Asian river summit was held in Jaipur in 2019.",  # another time
        "The opposition moved an amendment to the Clean Sport Bill.",  # somebody else
        "The Bill moved by Asha Rao amends the law on clean sport.",
    ],
)
def test_other_sentences_stay_as_they_are(sentence):
    assert told(sentence) == sentence


@pytest.mark.parametrize(
    "also",
    [
        "Later in the day Rao moved the Bill in the House. The summit was held in Agra in 2024.",
        "The Bill was moved by sports minister Asha Rao. The summit, held in Agra in 2024, deals with water.",
        "Rao, who moved the Bill, spoke for an hour. Nepal held the first summit in 2024.",
    ],
)
def test_a_step_that_the_report_also_tells_as_done_is_left_alone(also):
    for sentence in ("Asha Rao moved the Clean Sport Amendment Bill in the Rajya Sabha.", "The Asian river summit was held in Jaipur."):
        assert told(sentence, report=REPORT["text"] + " " + also) == sentence


@pytest.mark.parametrize("verb, past", [("move", "moved"), ("carry", "carried"), ("plan", "planned"), ("open", "opened"), ("play", "played"), ("hold", "held"), ("submit", "submitted")])
def test_the_past_of_a_verb(verb, past):
    assert repairs._past(verb)[0] == past
