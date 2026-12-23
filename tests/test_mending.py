"""What the auditor refuses is corrected instead of the story being lost."""

from collections import Counter
from copy import deepcopy
from unittest.mock import Mock

import pytest

from acenews import config as C, mending, repairs, study
from test_acebrain import EDIT, HI, REVIEW, SOURCE, run

EVENT = EDIT["what_happened"]
LAST = "Sending the finding to the wrong place would give one village false confidence while another would receive a warning it did not need."
HINDI_LAST = "नमूना गलत जगह से जोड़ने पर सूचना गलत परिवारों को पहुँच सकती है।"
BETTER = "The laboratory now sends the council a warning after each unsafe result instead of waiting for the next monthly report."
HINDI_BETTER = "प्रयोगशाला अब हर असुरक्षित नतीजे के बाद गाँव की परिषद को चेतावनी भेजती है और मासिक रिपोर्ट का इंतजार नहीं करती।"


def number(sentence, edition=EDIT):
    return next(r["n"] for r in repairs.numbered(edition) if r["sentence"] == sentence)


def refusing(*sentences, verdict="contradicted", words="a warning after an unsafe result", **extra):
    checks = [dict(n=number(s), evidence=words, verdict=verdict) for s in sentences]
    return dict(REVIEW, **dict(dict(approved=False, problems=["Sentence is wrong."], checks=checks), **extra))


def part(field, i=0):
    return [(f, n) for f, n, _ in repairs.places(EDIT)].index((field, i)) + 1


def asked(gen, start):
    return [c for c in gen.ask.call_args_list if c.args[0].startswith(start)]


# --- what the auditor sees ---------------------------------------------------------------


def test_every_text_that_a_student_reads_is_judged():
    rows = repairs.numbered(EDIT)
    assert {r["field"] for r in rows} == set(study.SCHEMA["properties"])
    where = repairs.located(EDIT)
    assert [r["n"] for r in rows] == list(range(1, len(where) + 1))
    assert where[number(LAST) - 1] == ("paragraphs", 0, LAST)
    assert [w[:2] for w in where if w[0] == "revision"] == [("revision", 0), ("revision", 1), ("revision", 2)]


# --- leaving a sentence out ---------------------------------------------------------------


def rows(*sentences, edition=EDIT):
    return [dict(n=number(s, edition), sentence=s, field="", verdict="not_given", reference="") for s in sentences]


def test_a_sentence_is_left_out_in_both_languages():
    edit, hi = mending.cut(EDIT, HI, rows(LAST))
    assert LAST not in edit["paragraphs"][0] and HINDI_LAST not in hi["content"]
    assert edit["paragraphs"][1:] == EDIT["paragraphs"][1:]
    assert len(mending.paragraphs(hi["content"])) == 3
    assert LAST in EDIT["paragraphs"][0] and HINDI_LAST in HI["content"]


def test_what_a_part_needs_is_not_left_out():
    # The only sentence, a title, a fact, and Hindi that is not cut into the same sentences.
    for sentence in (EVENT, EDIT["title"], EDIT["evidence"][0]["fact"], "A weekly schedule helps the laboratory compare results from the same place over time."):
        assert mending.cut(EDIT, HI, rows(sentence)) is None
    # "It does not ..." would speak of nothing.
    leaning = dict(EDIT, paragraphs=[EDIT["paragraphs"][0] + " It also names the well and the hour of the day for every family that asks.", *EDIT["paragraphs"][1:]])
    hindi = dict(HI, content=HI["content"].replace(HINDI_LAST, HINDI_LAST + " इसमें कुएँ का नाम भी होता है।"))
    assert mending.cut(leaning, hindi, rows(LAST, edition=leaning)) is None


def test_the_body_keeps_its_length(monkeypatch):
    monkeypatch.setattr(C, "MIN_BODY_WORDS", sum(len(p.split()) for p in EDIT["paragraphs"]) - 5)
    assert mending.cut(EDIT, HI, rows(LAST)) is None


# --- writing it anew -----------------------------------------------------------------------


def mend(parts, *sentences, problems=()):
    gen = Mock()
    gen.ask.return_value = dict(parts=parts)
    return gen, lambda: mending.mend(gen, EDIT, HI, [dict(text=SOURCE)], rows(*sentences), list(problems))


def test_the_refused_sentence_is_written_anew_in_both_languages():
    fact = dict(part=part("evidence", 2), en="An alert follows every unsafe reading.", hi="हर असुरक्षित नतीजे पर सूचना मिलती है।")
    card = dict(part=part("revision", 1), en="What does sampling show? → How the water changes.", hi="नमूने क्या बताते हैं? → पानी में बदलाव।")
    gen, change = mend([dict(part=part("what_happened"), en=BETTER, hi=HINDI_BETTER), fact, card, dict(part=99, en="x", hi="x"), "x"], EVENT)
    edit, hi = change()
    assert edit["what_happened"] == BETTER and hi["what_happened"] == HINDI_BETTER
    assert edit["evidence"][2] == dict(fact=fact["en"], source=0) and hi["key_facts"][2] == fact["hi"]
    assert edit["revision"][1] == dict(question="What does sampling show?", answer="How the water changes.")
    assert edit["title"] == EDIT["title"] and EDIT["what_happened"] == EVENT
    data = gen.ask.call_args.args[1]
    assert [p["part"] for p in data["parts"]] == list(range(1, 17))
    [wrong] = [p for p in data["parts"] if "wrong" in p]
    assert wrong["field"] == "what_happened" and wrong["wrong"][0]["sentence"] == EVENT and wrong["hi"] == HI["what_happened"]


@pytest.mark.parametrize("parts, reason", [
    ([], "mend_nothing"),
    ([dict(part=4, en=EVENT, hi=HI["what_happened"] + " ")], "mend_nothing"),
    ([dict(part=4, en=EVENT + " It is new.", hi=HINDI_BETTER)], "mend_refused"),
    ([dict(part=1, en="Six river stations for villages", hi="गाँवों के लिए छह केंद्र")], "mend_refused"),
    ([dict(part=4, en=BETTER, hi="")], "mend_nothing"),
])
def test_a_correction_that_keeps_the_mistake_does_not_count(parts, reason):
    with pytest.raises(ValueError, match=reason):
        mend(parts, EVENT)[1]()


def test_an_edition_that_is_wrong_as_a_whole_is_not_patched():
    gen, change = mend([], *[r["sentence"] for r in repairs.numbered(EDIT)][: mending.MOST + 1])
    with pytest.raises(ValueError, match="mend_too_much"):
        change()
    assert not gen.ask.called


# --- the whole way of an article -------------------------------------------------------------


MENDED = [dict(part=4, en=BETTER, hi=HINDI_BETTER)]


def test_one_wrong_sentence_does_not_cost_a_second_article(capsys):
    words = "sends a warning once a well fails"
    g, article, _ = run(review=[refusing(EVENT, words=words)], mended=[MENDED])
    assert article["status"] == "published" and article["what_happened"] == BETTER
    assert article["localizations"]["hi"]["what_happened"] == HINDI_BETTER
    assert g.stats["mended"] == 1 and len(asked(g, (study.EDIT, study.SINGLE_EDIT))) == 1
    out = capsys.readouterr().out
    assert "REFUSED contradicted what_happened | " + EVENT[:60] in out and "STUDY MEND mended" in out and words not in out


def test_a_sentence_that_cannot_be_corrected_is_left_out():
    g, article, _ = run(review=[refusing(LAST, verdict="not_given")], mended=[[]])
    assert article["status"] == "published" and LAST not in article["content"]
    assert HINDI_LAST not in article["localizations"]["hi"]["content"]
    assert g.stats["mend_failed"] == g.stats["shortened"] == 1


def test_an_approved_edition_is_not_lost_over_a_sentence_that_goes_beyond_the_report():
    """The brief needs this sentence, so it can neither be corrected nor left out."""
    event = EDIT["what_happened"]
    g, article, _ = run(review=[refusing(event, verdict="not_given", approved=True, problems=[])], mended=[[]])
    assert article["status"] == "published" and article["what_happened"] == event
    assert g.stats["kept_not_given"] == 1 and len(asked(g, (study.EDIT, study.SINGLE_EDIT))) == 1


def test_an_edition_that_cannot_be_corrected_is_written_anew():
    g, article, _ = run(edit=[deepcopy(EDIT), deepcopy(EDIT)], review=[refusing(EVENT), REVIEW], mended=[[]])
    assert article["status"] == "published" and len(asked(g, (study.EDIT, study.SINGLE_EDIT))) == 2


def test_only_the_wrong_hindi_of_a_corrected_edition_is_asked_for():
    """The other fields have passed. A new text for all of them costs time and may be wrong elsewhere."""
    _, article, _ = run()
    en = study.edu.english(article)
    hi = {key: article["localizations"]["hi"][key] for key in en}
    key = max((k for k in hi if isinstance(hi[k], str) and k not in ("title", "content")), key=lambda k: len(hi[k]))
    gen = Mock(stats=Counter(), remaining=20, expired=lambda: False)
    gen.ask = Mock(return_value={key: hi[key]})
    assert study.translate(gen, en, draft={**hi, key: None}, changed=[key]) == hi
    [question] = gen.ask.call_args_list
    assert question.args[1]["return_only"] == [key] == list(question.args[1]["english"]) == list(question.args[1]["problems"])
    assert not gen.translator.translate.called


def test_a_corrected_edition_must_pass_our_own_checks_too():
    """The number is in no report, so the correction is refused and the sentence goes."""
    worse = dict(part=part("paragraphs"), en=EDIT["paragraphs"][0].replace(LAST, "A wrong label misled 912 families in one village last year."), hi="गलत लेबल से 912 परिवारों को गलत सूचना मिली।")
    g, article, _ = run(review=[refusing(LAST)], mended=[[worse]])
    assert article["status"] == "published" and LAST not in article["content"]
    assert "912" not in article["content"] + article["localizations"]["hi"]["content"]
