"""One bad sentence or a few words too many must not cost a whole article."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

import education as edu
from acenews import facts as F, repairs, study
from test_acebrain import EDIT, run

REPORT = (
    "President Droupadi Murmu appointed Ashwani Kumar Mishra and K. M. Nataraj as judges of the Supreme Court "
    "on December 21. The court now works with its full strength of 38 judges. The Collegium recommended both names "
    "on December 15. Parliament raised the strength from 34 to 38 earlier this year."
)
PLAN = dict(
    title="President appoints two Supreme Court judges",
    context_source=0,
    context_detail="",
    names=["Ashwani Kumar Mishra"],
    numbers=["38"],
    dates=["December 15"],
    required=["38", "December 15"],
    primary_words=308,
)
REFS = [dict(label="The Hindu BusinessLine", date="2026-12-22", text=REPORT)]
KEPT = (
    "Aspirants should separate the sanctioned strength of the Supreme Court from its working strength. "
    "Parliament fixes the first by law, while vacancies change the second whenever a judge retires."
)


def edit(**changes):
    return deepcopy(dict(EDIT, **changes))


def test_an_article_number_from_memory_goes_and_its_section_stays():
    e = edit(exam_relevance=KEPT + " Article 124 governs these appointments.")
    repairs.drop_inventions(e, REFS, PLAN)
    assert e["exam_relevance"] == KEPT


def test_the_date_of_a_second_source_supports_a_sentence():
    """The checks and the repairs have to read the same evidence."""
    refs = [*REFS, dict(label="World Bank", date="2025-06-01", text="Courts with more judges close more cases.")]
    text = KEPT + " The World Bank described the link in 2025."
    e = edit(background=text)
    repairs.drop_inventions(e, refs, dict(PLAN, context_source=1))
    assert e["background"] == text
    repairs.drop_inventions(e, refs, PLAN)
    assert e["background"] == KEPT


def test_an_article_number_is_never_corrected_to_the_only_number_of_the_report():
    refs = [dict(REFS[0], text="The Supreme Court now has 38 judges.")]
    plan = dict(PLAN, title="New judges")
    e = edit(exam_relevance=KEPT + " Article 124 governs these appointments.")
    repairs.drop_inventions(e, refs, plan)
    assert e["exam_relevance"] == KEPT
    e = edit(exam_relevance="Article 124 governs these appointments.")
    gen = Mock()
    assert not repairs.targeted(gen, e, refs, plan, {"exam_relevance"})
    assert not gen.ask.called


def test_a_sentence_the_section_needs_is_left_to_the_editor():
    only = "Article 124 governs the appointment of judges, and aspirants should know which authority recommends the names and which one signs the warrant of appointment."
    e = edit(exam_relevance=only)
    repairs.drop_inventions(e, REFS, PLAN)
    assert e["exam_relevance"] == only
    # Facts and revision cards have a fixed number of items.
    e = edit(evidence=[dict(fact="The court has 77 judges.", source=0)] * 3)
    repairs.drop_inventions(e, REFS, PLAN)
    assert e["evidence"][0]["fact"] == "The court has 77 judges."


def test_a_figure_with_one_possible_original_is_corrected_and_not_dropped():
    refs = [dict(REFS[0], text="The bridge cost Rs 500 crore. Work took three years.")]
    text = KEPT + " The bridge cost Rs 50 crore."
    e = edit(background=text)
    repairs.drop_inventions(e, refs, dict(PLAN, title="Bridge opens"))
    assert e["background"] == text


@pytest.mark.parametrize(
    "text, count",
    [
        ("Dr. Rao joined in 1995. She leads the lab.", 2),
        ("Mr. Modi met Lt. Gen. R. Singh on Dec. 5 at St. John. Both left at 5 p.m. The talks go on.", 2),
        ("The firm paid Rs. 500 crore. It grew by 5.2 per cent.", 2),
        ("Justice A. K. Mishra took oath.", 1),
    ],
)
def test_abbreviations_do_not_end_a_sentence(text, count):
    parts = repairs.sentences(text)
    assert len(parts) == count and " ".join(parts) == text


def paragraph(n, *extra):
    first = f"Opening {n} explains in plain words what changed for the court and why the change came at this time of the year."
    more = f"Sentence {n} adds a further point about the way courts share work among benches of different sizes every day."
    return " ".join([first, more, *extra, more.replace("adds", "repeats")])


def words(e):
    return sum(len(p.split()) for p in e["paragraphs"])


def test_a_long_body_is_shortened_from_the_end_and_keeps_every_required_detail():
    required = "The Collegium had sent both names on December 15."
    body = [paragraph("one"), paragraph("two"), paragraph("three", required)]
    e = edit(paragraphs=body)
    before = words(e)
    plan = dict(PLAN, primary_words=int((before - 15) / 0.75) + 1)
    repairs.fit_body(e, REFS, plan, 0.25)
    assert words(e) <= repairs.longest_body(REFS, plan) < before
    assert [p.split(".")[0] for p in e["paragraphs"]] == [p.split(".")[0] for p in body]
    assert required in e["paragraphs"][2]
    assert all(len(p.split()) >= 25 for p in e["paragraphs"])


def test_a_body_that_fits_or_cannot_fit_stays_as_it_is():
    body = [paragraph("one"), paragraph("two"), paragraph("three")]
    for primary in (900, 130):
        e = edit(paragraphs=body)
        repairs.fit_body(e, REFS, dict(PLAN, primary_words=primary))
        assert e["paragraphs"] == body
    # A cut of more than the given share is left to the editor.
    e = edit(paragraphs=body)
    plan = dict(PLAN, primary_words=int(words(e) * 0.7 / 0.75))
    repairs.fit_body(e, REFS, plan, 0.25)
    assert e["paragraphs"] == body
    repairs.fit_body(e, REFS, plan)
    assert words(e) <= repairs.longest_body(REFS, plan)


def test_an_invented_figure_without_an_original_gets_a_second_try():
    """The correction of one sentence needs one possible original. Without it the
    whole section goes back to the editor instead of ending the article."""
    wrong = EDIT["what_happened"].replace("the council", "900 councils")
    g, a, _ = run(edit=[dict(EDIT, what_happened=wrong), dict(what_happened=EDIT["what_happened"])])
    # Without the times of the run, whose microseconds can contain 900 too.
    shown = {k: v for k, v in a.items() if k != "quiz_updated_at" and not k.startswith("image")}
    assert a["status"] == "published" and "900" not in str(shown)
    repair = g.ask.call_args_list[2].args[1]
    assert repair["return_only"] == ["what_happened"]
    assert "900" in str(repair["problems"])


@pytest.mark.parametrize(
    "en, hi, right",
    [
        # A name may be said again, written in both scripts or replaced by "it".
        ("The HTT-40 trainer joined the force.", "एचटीटी-40 (HTT-40) विमान वायु सेना में शामिल हुआ।", True),
        ("The HTT-40 joined. It trains pilots.", "HTT-40 शामिल हुआ। HTT-40 पायलटों को प्रशिक्षण देता है।", True),
        ("Agni-5 flew. The Agni-5 range is long.", "अग्नि-5 ने उड़ान भरी। इसकी मारक दूरी लंबी है।", True),
        ("Article 370 was read down.", "अनुच्छेद 370 हटाया गया। अनुच्छेद 370 अस्थायी था।", True),
        # The name itself has to be there, and amounts still count one by one.
        ("The HTT-40 trainer joined the force.", "नया विमान वायु सेना में शामिल हुआ।", False),
        ("The HTT-40 trainer joined the force.", "एचटीटी-45 विमान शामिल हुआ।", False),
        ("Prices rose 40 per cent.", "कीमतें 40 प्रतिशत बढ़ीं और 40 प्रतिशत घटीं।", False),
        ("It bought 40 jets.", "उसने 40 विमान और 40 इंजन खरीदे।", False),
    ],
)
def test_the_number_in_a_name_need_not_occur_equally_often(en, hi, right):
    assert F.parallel(en, hi) is right


def test_the_translator_is_told_which_number_is_wrong():
    with pytest.raises(edu.ValidationError) as caught:
        edu.validate_pair("Exports rose 8 per cent to $40 billion.", "निर्यात 9 प्रतिशत बढ़कर 40 अरब डॉलर हुआ।", "brief")
    text = str(caught.value)
    assert "Missing in Hindi: 8 per cent." in text and text.endswith("too often: 9 प्रतिशत")


def test_the_editor_is_warned_about_numbers_from_memory():
    for prompt in (study.EDIT, study.SINGLE_EDIT):
        assert "Name no Article, Section, year or figure" in prompt


@pytest.mark.parametrize(
    "term, hi, right",
    [
        ("Hindustan Aeronautics Ltd", "हिंदुस्तान एयरोनॉटिक्स लिमिटेड ने विमान बनाया।", True),
        ("Overseas Citizen of India", "भारत के प्रवासी नागरिकों पर नया आदेश लागू होगा।", True),
        ("Overseas Citizen of India", "ओवरसीज सिटीजन ऑफ इंडिया कार्डधारक", True),
        ("Special Provisions", "विशेष प्रावधान विधेयक पारित हुआ।", True),
        ("Members of Parliament", "संसद सदस्यों ने चर्चा की।", True),
        ("Central Goods and Services Tax", "केंद्रीय वस्तु एवं सेवा कर विधेयक", True),
        ("National Sports Governance Act", "राष्ट्रीय खेल शासन अधिनियम लागू हुआ।", True),
        ("Bharat Electronics Limited", "भारत इलेक्ट्रॉनिक्स लिमिटेड को ठेका मिला।", True),
        # The part that names the body still has to be there.
        ("Hindustan Aeronautics Ltd", "भारत इलेक्ट्रॉनिक्स लिमिटेड ने विमान बनाया।", False),
        ("Bharat Electronics Limited", "हिंदुस्तान एयरोनॉटिक्स लिमिटेड को ठेका मिला।", False),
        ("Justice Asha Rao", "न्यायमूर्ति अमित कुमार ने शपथ ली।", False),
    ],
)
def test_translated_words_inside_a_name_are_recognised(term, hi, right):
    assert F.translated_name(term, hi) is right
