"""English that stays in Hindi articles and quizzes, as found in the edition of 23 December 2026."""

from unittest.mock import Mock

import pytest

import education as edu
from acenews import acebrain as A, facts as F, hindi, mcq, precision, study
from acenews.indic import TranslationError
from test_quiz_form import gst


@pytest.mark.parametrize("text, hindi_text", [
    ("Rs 440 crore का सौदा", "440 करोड़ रुपये का सौदा"),
    ("Rs. 1.97 lakh crore का परिव्यय", "1.97 लाख करोड़ रुपये का परिव्यय"),
    ("Rs 1,10,426.60 crore और ₹1 lakh crore", "1,10,426.60 करोड़ रुपये और 1 लाख करोड़ रुपये"),
    ("Rs 440 करोड़ रुपये की खरीद", "440 करोड़ रुपये की खरीद"),
    ("Rs 239.59 लाख करोड़", "239.59 लाख करोड़ रुपये"),
    ("USD 61.57 Million", "61.57 मिलियन डॉलर"),
    ("$5 billion डॉलर", "5 बिलियन डॉलर"),
    ("252 million tonnes से 38 million टन", "252 मिलियन टन से 38 मिलियन टन"),
    ("37.7 per cent की वृद्धि", "37.7 प्रतिशत की वृद्धि"),
    ("December 22, 2026 को", "22 दिसंबर 2026 को"),
    ("30 September 2026 तक", "30 सितंबर 2026 तक"),
    ("April 2026 में", "अप्रैल 2026 में"),
    ("February 8-11, 2027 को", "8-11 फरवरी 2027 को"),
    ("2026 year तक", "वर्ष 2026 तक"),
    # Already right, or not ours to change.
    ("₹440 करोड़ और $83.6 मिलियन", "₹440 करोड़ और $83.6 मिलियन"),
    ("RBI ने 5.25% रेपो दर रखी", "RBI ने 5.25% रेपो दर रखी"),
    ("Long March 5 रॉकेट", "Long March 5 रॉकेट"),
])
def test_amounts_and_dates_are_written_in_hindi(text, hindi_text):
    assert hindi.values(text) == hindi_text == hindi.values(hindi_text)


@pytest.mark.parametrize("text", [
    "Rs 24.77 lakh crore", "September 30, 2026", "USD 14 billion", "252 million tonnes", "8.7 per cent", "22 hours",
    "Rs 1,05,643 crore", "December 16 to 21",
])
def test_the_value_stays_the_same(text):
    assert F.parallel(text, hindi.values(text)) and not hindi.english_words(hindi.values(text))


@pytest.mark.parametrize("text, hindi_text", [
    ("the World Trade Organization में", "विश्व व्यापार संगठन में"),
    ("Ministry of Youth Affairs and Sports", "युवा कार्यक्रम और खेल मंत्रालय"),
    ("Travel and Tourism Development Index 2026 में", "यात्रा एवं पर्यटन विकास सूचकांक 2026 में"),
    ("Supreme Court Bar Association ने", "Supreme Court Bar Association ने"),
    ("राष्ट्रीय वन्यजीव बोर्ड (National Board for Wildlife) ने", "राष्ट्रीय वन्यजीव बोर्ड (National Board for Wildlife) ने"),
])
def test_official_names_have_one_hindi_form(text, hindi_text):
    assert hindi.clean(text) == hindi_text


HINDI = {
    "National Sports Board": "राष्ट्रीय खेल बोर्ड।", "National Sports Governance Act, 2025": "राष्ट्रीय खेल शासन अधिनियम, 2025",
    "Kisan Credit Card 3": "किसान क्रेडिट कार्ड 5", "Prize for Peace and Development": "शांति Prize और Development Fund",
}


def local(text):
    if text not in HINDI:
        raise TranslationError("incomplete_generation")
    return HINDI[text]


@pytest.mark.parametrize("text, hindi_text", [
    ("National Sports Board ने", "राष्ट्रीय खेल बोर्ड ने"),
    ("National Sports Governance Act, 2025 के तहत", "राष्ट्रीय खेल शासन अधिनियम, 2025 के तहत"),
    ("राष्ट्रीय खेल बोर्ड (National Sports Board) ने", "राष्ट्रीय खेल बोर्ड (National Sports Board) ने"),
    ("RBI, SEBI और ISRO ने", "RBI, SEBI और ISRO ने"),
    # A wrong number, a half translated name and a failure change nothing.
    ("Kisan Credit Card 3 में", "Kisan Credit Card 3 में"),
    ("Prize for Peace and Development मिला", "Prize for Peace and Development मिला"),
    ("Some Other Name ने", "Some Other Name ने"),
])
def test_other_names_come_from_the_local_translator(text, hindi_text):
    assert hindi.names(text, local) == hindi_text


def test_a_quiz_reads_hindi_in_the_hindi_version():
    q = gst()
    q["localizations"]["hi"].update(
        question="National Sports Board ने December 22, 2026 को क्या किया?",
        options=["World Trade Organization", "Ministry of Commerce and Industry", "National Sports Board", "Rs 5 crore"],
    )
    gen = A.AceBrain(None, infer=Mock(), translator=Mock(translate=local))
    mcq.tidy(q)
    gen.hindi_names(q)
    assert q["localizations"]["hi"]["question"] == "राष्ट्रीय खेल बोर्ड ने 22 दिसंबर 2026 को क्या किया?"
    assert q["localizations"]["hi"]["options"] == [
        "विश्व व्यापार संगठन", "वाणिज्य और उद्योग मंत्रालय", "राष्ट्रीय खेल बोर्ड", "5 करोड़ रुपये",
    ]
    assert q["localizations"]["en"]["options"] == gst()["localizations"]["en"]["options"]


def test_the_writer_of_the_quiz_is_asked_for_hindi_names():
    asked = []
    gen = edu.Generator(None, True, 5)
    gen.ask = lambda prompt, *a, **k: asked.append(prompt) or dict(status="insufficient_source", questions=[])
    gen.quiz(dict(explanation_mode="acebrain_study", localizations=dict(en={k: "" for k in edu.TEXT_FIELDS} | {k: [] for k in edu.LIST_FIELDS})))
    assert "Write every name" in asked[0] and "proper names may stay" not in asked[0]


def test_an_article_shows_no_english_amounts():
    text = "2026 year तक, इन कार्यक्रमों ने Rs 24.77 lakh crore का उत्पादन किया। September 30, 2026 तक Lok Sabha ने"
    assert study.tidy_hindi(text) == "वर्ष 2026 तक, इन कार्यक्रमों ने 24.77 लाख करोड़ रुपये का उत्पादन किया। 30 सितंबर 2026 तक लोकसभा ने।"


@pytest.mark.parametrize("en, hi", [
    # The figure is compared together with its unit or currency.
    ("The deal is worth USD 14 billion.", "यह सौदा 14 अरब डॉलर का है।"),
    ("The plant has 300 MW of capacity.", "संयंत्र की क्षमता 300 मेगावाट है।"),
    ("It covers 125 KM of road.", "इसमें 125 किलोमीटर सड़क शामिल है।"),
    ("The launch was at 11:00 AM IST.", "प्रक्षेपण भारतीय समयानुसार सुबह 11:00 बजे हुआ।"),
    # Hindi newspapers write these out.
    ("The UN General Assembly met.", "संयुक्त राष्ट्र महासभा की बैठक हुई।"),
    ("The US Senate passed it.", "अमेरिकी सीनेट ने इसे पारित किया।"),
    ("She leads the ODI ranking.", "वह वनडे रैंकिंग में शीर्ष पर हैं।"),
    ("The caves date from the 3rd century BC.", "ये गुफाएं तीसरी शताब्दी ईसा पूर्व की हैं।"),
])
def test_units_and_acronyms_may_be_written_out(en, hi):
    edu.validate_pair(en, hi, "brief")
    assert not precision.parallel(en, hi, [])


@pytest.mark.parametrize("en, hi", [
    ("The deal is worth USD 14 billion.", "यह सौदा 14 अरब का है।"),
    ("The deal is worth USD 14 billion.", "यह सौदा 14 अरब रुपये का है।"),
    ("The plant has 300 MW of capacity.", "संयंत्र की क्षमता 300 है।"),
    ("The RBI raised the rate.", "बैंक ने दर बढ़ाई।"),
    ("The UN met.", "परिषद की बैठक हुई।"),
    ("The MP spoke.", "मंत्री ने भाषण दिया।"),
])
def test_a_lost_unit_or_acronym_still_fails(en, hi):
    with pytest.raises(edu.ValidationError):
        edu.validate_pair(en, hi, "brief")
    with pytest.raises(edu.ValidationError):
        precision.parallel(en, hi, [])


def test_the_official_names_pass_the_check_that_follows_them():
    for name, official in hindi.NAMES.items():
        edu.validate_pair(f"The {name} met.", official + " की बैठक हुई।", "brief")
