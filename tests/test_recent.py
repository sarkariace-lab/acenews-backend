"""Replaced laws and series, and the way an article is written. The sentences come from the
edition of 22 December 2026 and its reports."""

from collections import Counter
from contextlib import nullcontext
from copy import deepcopy
from unittest.mock import Mock

import pytest

from acenews import editor, facts as F, fetch, recent, repairs, study
from test_acebrain import EDIT, SOURCE, run
from test_exam_upgrade import ARTICLE, P1, P2, fake_gen

# --- what no longer holds ----------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "The Foreigners Act of 1946 empowers the central government to regulate the entry of foreign nationals.",
    "Under the Foreigners Act, authorities can now refuse entry to any foreign individual.",
    "The base year for the current Index of Industrial Production series in India is fixed at 2011-2012.",
    "The eight core industries include coal, crude oil, natural gas, steel, cement and electricity.",
    "These industries constitute 40.27 per cent of the Index of Industrial Production.",
    "Section 124A of the Indian Penal Code deals with sedition.",
    "The Factories Act, 1948 sets the working hours in factories.",
    "MGNREGA guarantees 100 days of wage employment to every rural household.",
    "The Income Tax Act, 1961 governs the taxation of income in India.",
    "The Atomic Energy Act of 1962 governs nuclear power in India.",
    "GST has four main tax slabs of 5, 12, 18 and 28 per cent.",
    "ASEAN has 10 member states and its secretariat is in Jakarta.",
])
def test_a_replaced_law_or_series_is_not_current(text):
    assert recent.outdated(text)


@pytest.mark.parametrize("text", [
    "The Immigration and Foreigners Act, 2025 regulates the entry and stay of foreign nationals.",
    "The Immigration and Foreigners Act, 2025 replaced the Foreigners Act, 1946 in September 2025.",
    "The Bharatiya Nyaya Sanhita replaced the Indian Penal Code on 1 July 2024.",
    "Until June 2026 the scheme was called MGNREGA.",
    "The Index of Core Industries covers nine industries, iron ore among them.",
    "The base year of the Index of Industrial Production is 2022-23.",
    "The Income-tax Act, 2025 came into force on 1 April 2026.",
    "Article 262 empowers Parliament to settle disputes over inter-state rivers.",
    "The Wild Life (Protection) Act, 1972 protects wild animals, birds and plants.",
    "The GST Council was set up under Article 279A of the Constitution.",
    "The Reserve Bank of India Act, 1934 set up the central bank.",
    "The Overseas Citizen of India scheme was introduced by the Citizenship (Amendment) Act, 2005.",
])
def test_laws_in_force_and_history_stay(text):
    assert not recent.outdated(text)


def test_one_old_sentence_is_enough():
    assert recent.outdated("Entry rules changed this week. The Foreigners Act, 1946 gives the power. A new order replaced the list.")


def test_static_gk_leaves_out_what_changes(capsys):
    old = dict(kind="law", en="The Foreigners Act of 1946 empowers the central government to regulate the entry of foreign nationals.",
               hi="विदेशी अधिनियम, 1946 केंद्र सरकार को विदेशी नागरिकों के प्रवेश को विनियमित करने का अधिकार देता है।")
    moving = dict(kind="geography", en="India currently has a large number of wetlands on the list of the Ramsar Convention.",
                  hi="भारत में वर्तमान में रामसर सम्मेलन की सूची में बड़ी संख्या में आर्द्रभूमि हैं।")
    gen = fake_gen([old, P1, moving, P2], [True, True])
    gk = study.static_gk(gen, dict(ARTICLE))
    assert gk["en"] == [P1["en"], P2["en"]] and gen.stats["static_gk_outdated"] == 2
    assert gen.ask.call_args.args[1]["points"] == [P1["en"], P2["en"]]
    assert capsys.readouterr().out.count("STATIC GK OUTDATED") == 2


def test_another_model_checks_the_static_gk():
    inside = []

    class Second(nullcontext):
        def __enter__(self):
            inside.append("in")

        def __exit__(self, *exc):
            inside.append("out")

    gen = Mock(stats=Counter(), second_opinion=Second)
    answers = [dict(points=[P1, P2]), dict(valid=[True, True])]
    gen.ask.side_effect = lambda *a: inside.append(a[0][:12]) or answers.pop(0)
    assert study.static_gk(gen, dict(ARTICLE))
    assert inside == [study.STATIC_GK[:12], "in", study.STATIC_GK_AUDIT[:12], "out"]


def test_every_judge_of_facts_knows_the_changes():
    for prompt in (study.STATIC_GK, study.STATIC_GK_AUDIT, study.AUDITOR, study.SINGLE_AUDIT):
        assert "Immigration and Foreigners Act, 2025" in prompt and "nine industries" in prompt
        assert prompt.endswith(recent.CHANGES)
    assert "even if a reference does so" in study.SINGLE_AUDIT


# --- a report with old or spoken text -------------------------------------------------------


CORE = (
    "India’s eight core infrastructure industries recorded a growth of 4.5 per cent in November. Among the eight core sectors, "
    "electricity rose by 12.1 per cent. The eight core industries, namely coal, crude oil and steel, account for 40.27 per cent of the "
    "weight of items in the Index of Industrial Production. According to the ministry, iron ore led the growth."
)


def test_the_standing_text_on_core_industries_is_left_out():
    text = fetch.clean(CORE)
    assert "40.27" not in text and "eight" not in text
    assert text.startswith("India’s core infrastructure industries recorded a growth of 4.5 per cent in November.")
    assert "electricity rose by 12.1 per cent" in text and text.endswith("iron ore led the growth.")


def test_eight_of_anything_else_stays():
    for text in ("Eight industries will set up plants in the core area of the city.",
                 "The core sector grew. The minister met eight industry leaders.",
                 "The eight key sectors of the plan include health."):
        assert fetch.clean(text) == text


@pytest.mark.parametrize("spoken,written", [
    ("sought about one thousand 660 crore rupees", "sought about 1,660 crore rupees"),
    ("one lakh 57 thousand crore rupees", "1.57 lakh crore rupees"),
    ("12 thousand 300 crore rupees", "12,300 crore rupees"),
    ("two lakh 50 thousand people", "2.5 lakh people"),
    ("3 lakh 57 thousand 250 voters", "3,57,250 voters"),
    ("one crore 20 lakh families", "1.2 crore families"),
    ("5 thousand 5 hundred metres", "5,500 metres"),
])
def test_numbers_as_read_on_the_radio(spoken, written):
    assert recent.spoken(spoken) == written == recent.spoken(written)


@pytest.mark.parametrize("text", [
    "in 2026 one thousand people", "one lakh rupees", "one thousand 100-bed hospitals", "one lakh to 2 lakh",
    "1.5 lakh 20 thousand", "one hundred 5 thousand", "Rs 1,660 crore", "250 students in 12 classes", "two hundred and ninety",
])
def test_other_numbers_are_not_touched(text):
    assert recent.spoken(text) == text


# --- the way it is written -------------------------------------------------------------------


@pytest.mark.parametrize("text,better", [
    ("On 22 Dec, the Air Force inducted three aircraft.", "On December 22, the Air Force inducted three aircraft."),
    ("Three aircraft joined on 22 Dec.", "Three aircraft joined on December 22."),
    ("It joined on 22 Dec. The base is in Tamil Nadu.", "It joined on December 22. The base is in Tamil Nadu."),
    ("It was signed on 5 Nov. 2026 in Delhi.", "It was signed on November 5, 2026 in Delhi."),
    ("The Sept 15 meeting", "The September 15 meeting"),
    ("Between 5 and 7 Dec, 2026", "Between 5 and 7 December, 2026"),
    ("This involves drilling Twenty boreholes.", "This involves drilling twenty boreholes."),
])
def test_dates_and_counts_are_written_alike(text, better):
    assert repairs.polish(text) == better
    assert repairs.polish(dict(a=[text, 3], b=text)) == dict(a=[better, 3], b=better)
    assert repairs.polish(better) == better


@pytest.mark.parametrize("text", [
    "Formula One racing and Phase Two trials", "Three players came. Two cities agreed.", "22 December 2026",
    "Rain may 5 times a year mar the event", "The Sun set at 5", "Jan Dhan Yojana has 55 crore accounts",
])
def test_names_and_full_dates_stay(text):
    assert repairs.polish(text) == text


def test_a_polished_date_still_counts_as_the_reported_one():
    assert F.contains("22 Dec", repairs.polish("On 22 Dec, the Air Force inducted three aircraft."))
    assert F.contains("Twenty boreholes", repairs.polish("This involves drilling Twenty boreholes."))


TALK = dict(question="Does the evidence prove that rivers are clean?", answer="No, the evidence only describes sampling.")


@pytest.mark.parametrize("text", [
    "Does the evidence prove that reserves will stop all attacks?",
    "No, the evidence only specifies that production has commenced.",
    "The second source confirms the financial scale of the contract.",
    "A 2025 research paper identifies the approach as a strategy.",
    "Research indicates that the medal haul rose.",
    "The report does not state that these centres replace private clinics.",
])
def test_talk_about_sources_is_found(text):
    [(key, code, advice)] = study.wording(dict(key_facts=["The council met.", text]))
    assert (key, code) == ("key_facts", "source_talk") and "Item 2" in advice


@pytest.mark.parametrize("text", [
    "The Evidence Act was replaced in 2024.",
    "The source of the river lies in the Brahmagiri hills.",
    "Where is the source of the Cauvery?",
    "The court found no evidence of fraud.",
    "The committee will report within three months.",
    "The report states that sea levels rose by 4 mm.",
    "Researchers at the institute published a study on malaria.",
    "The survey document was signed in Delhi.",
])
def test_ordinary_words_are_no_talk_about_sources(text):
    assert study.wording(dict(content=text)) == []


def test_a_shortened_name_of_a_law_gets_one_repair():
    """The report said Immigration and Foreigners Act, 2025. The article said Foreigners Act."""
    sentence = " Under the Foreigners Act, officers can refuse entry."
    [(key, code, advice)] = study.wording(dict(content="The rules changed." + sentence, title="Entry rules change"))
    assert (key, code) == ("content", "outdated_fact") and "full name" in advice
    first = deepcopy(dict(EDIT, why_it_matters=EDIT["why_it_matters"] + sentence))
    g, article, _ = run(edit=[first, dict(why_it_matters=EDIT["why_it_matters"])])
    assert article["status"] == "published" and "Foreigners" not in article["why_it_matters"]
    assert g.stats["outdated_fact"] == 1 and g.stats["section_repairs"] == 1


def test_talk_about_sources_costs_one_repair():
    first = deepcopy(dict(EDIT, revision=[*EDIT["revision"][:2], TALK]))
    g, article, _ = run(edit=[first, dict(revision=EDIT["revision"])])
    assert article["status"] == "published" and g.stats["source_talk"] == 1
    [repair] = [c for c in g.ask.call_args_list if c.args[1].get("problems") and "previous" in c.args[1]]
    assert repair.args[1]["return_only"] == ["revision"]
    assert not any("evidence" in point for point in article["revision_points"])


def test_talk_about_sources_never_costs_the_article(capsys):
    first = deepcopy(dict(EDIT, revision=[*EDIT["revision"][:2], TALK]))
    wrong = dict(revision=[*EDIT["revision"][:2], dict(question="How many wells failed?", answer="In all 512 wells failed the test.")])
    g, article, _ = run(edit=[first, wrong, deepcopy(wrong), deepcopy(wrong)])
    assert article["status"] == "published" and "512" not in str(article["revision_points"])
    assert "keeps the first version" in capsys.readouterr().out
    # The same talk after the repair is accepted.
    g, article, _ = run(edit=[deepcopy(first), dict(revision=first["revision"])])
    assert article["status"] == "published" and g.stats["section_repairs"] == 1


def test_the_editor_knows_the_rules_of_wording():
    for prompt in (study.EDIT, study.SINGLE_EDIT):
        text = " ".join(prompt.split())
        for rule in ("Never ask what the evidence proves", "stage reached", "full name and year"):
            assert rule in text
    assert "what the evidence cannot establish" not in study.SINGLE_EDIT
    assert "presents a plan, proposal or survey as done" in " ".join(study.SINGLE_AUDIT.split())
