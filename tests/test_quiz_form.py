"""The form of a quiz and its review without the key. The examples are questions of the
edition of 22 December 2026."""

import json
from copy import deepcopy

import pytest

import current_affairs as news
import education as edu
from acenews import acebrain, facts, mcq, precision
from test_education import examiner, fixture, replies

ASK_EN = "Which of the statements given above is/are correct?"
ASK_HI = "ऊपर दिए गए कथनों में से कौन सा/से सही है/हैं?"


def stated(en, hi, explanation, index=0, options=("1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2"), **extra):
    """A statement question as a model writes it."""
    lines = lambda parts: "\n".join(f"{n}. {part}" for n, part in enumerate(parts, 1))
    return dict(
        exam_tags=["UPSC"], difficulty="medium", question_type="statement", correct_option_index=index,
        source_evidence=en[0],
        localizations=dict(
            en=dict(question=f"Consider the following statements:\n{lines(en)}\n{ASK_EN}", options=list(options),
                    explanation=explanation[0]),
            hi=dict(question=f"निम्नलिखित कथनों पर विचार कीजिए:\n{lines(hi)}\n{ASK_HI}",
                    options=["केवल 1", "केवल 2", "1 और 2 दोनों", "न तो 1 और न ही 2"], explanation=explanation[1]),
        ),
        **extra,
    )


def starship():
    return stated(
        ["Full reusability of rockets is intended to increase flight frequency.",
         "SpaceX currently treats Starship components as expendable assets.",
         "The recovery of both stages of Starship Flight 16 occurred at Starbase."],
        ["रॉकेटों की पूर्ण पुन: प्रयोज्यता का उद्देश्य उड़ान आवृत्ति बढ़ाना है।",
         "SpaceX वर्तमान में Starship घटकों को व्यय योग्य संपत्ति मानता है।",
         "Starship Flight 16 के दोनों चरणों की रिकवरी Starbase पर हुई।"],
        ("Statement 1 and 3 are correct. Statement 2 is incorrect because SpaceX aims for reuse.",
         "कथन 1 और 3 सही हैं। कथन 2 गलत है क्योंकि SpaceX का लक्ष्य पुन: उपयोग है।"),
        options=("1 only", "1 and 2 only", "2 and 3 only", "1, 2 and 3"),
    )


def gst():
    return stated(
        ["The GST Council held its 57th meeting in October 2026.",
         "The GST Council is chaired by the Union Finance Minister.",
         "The GST Council was established by the 105th Constitutional Amendment Act."],
        ["जीएसटी परिषद ने अक्टूबर 2026 में अपनी 57वीं बैठक आयोजित की।",
         "जीएसटी परिषद की अध्यक्षता केंद्रीय वित्त मंत्री करते हैं।",
         "जीएसटी परिषद की स्थापना 105वें संवैधानिक संशोधन अधिनियम द्वारा की गई थी।"],
        ("Statement 1 and 2 are correct. Statement 3 is incorrect as GST followed the 101st Constitutional Amendment Act.",
         "कथन 1 और 2 सही हैं। कथन 3 गलत है क्योंकि जीएसटी 101वें संवैधानिक संशोधन अधिनियम के बाद आया।"),
        index=1, options=("1 only", "1 and 2 only", "2 and 3 only", "1, 2 and 3"),
    )


def key(q, lang="en"):
    return q["localizations"][lang]["options"][q["correct_option_index"]]


# --- reading the statements ----------------------------------------------------------


@pytest.mark.parametrize("question", [
    "Consider the following statements:\n1. Alpha is a port in Kerala.\n2. Beta is a river in Assam.\n" + ASK_EN,
    "Consider the following statements: 1. Alpha is a port in Kerala. 2. Beta is a river in Assam. " + ASK_EN,
    # The closing question got a number of its own.
    "Consider the following statements:\n1. Alpha is a port in Kerala.\n2. Beta is a river in Assam.\n3. " + ASK_EN,
    "Consider the following statements:\n1. Alpha is a port in Kerala.\n2. Beta is a river in Assam.\nWhich of the above is/are correct?",
])
def test_statements_are_found_in_every_layout(question):
    assert mcq.statements(question) == ["Alpha is a port in Kerala.", "Beta is a river in Assam."]


def test_a_number_inside_a_statement_starts_no_new_one():
    question = f"Consider the following statements:\n1. The project is in phase 2. It costs Rs 40 crore.\n2. It is in Assam.\n{ASK_EN}"
    assert mcq.statements(question) == ["The project is in phase 2. It costs Rs 40 crore.", "It is in Assam."]
    assert mcq.statements("The policy decides which of the states receive funds.") == []


@pytest.mark.parametrize("ask", [ASK_HI, "उपर्युक्त कथनों में से कौन-सा/से सही है/हैं?", "निम्न में से कौन सा विकल्प सही है?"])
@pytest.mark.parametrize("gap", ["\n", " "])
def test_hindi_statements(ask, gap):
    question = gap.join(["निम्नलिखित कथनों पर विचार कीजिए:", "1. अल्फा केरल में है।", "2. बीटा असम में है।", ask])
    assert mcq.statements(question, "hi") == ["अल्फा केरल में है।", "बीटा असम में है।"]


# --- the key ---------------------------------------------------------------------------


def test_the_right_combination_is_always_an_option():
    # Published with the key "1 only", because "1 and 3 only" was no option.
    q = starship()
    assert mcq.arrange(q) == ""
    true = [s for s in mcq.true_statements(q)]
    assert sorted(true) == sorted(["Full reusability of rockets is intended to increase flight frequency.",
                                   "The recovery of both stages of Starship Flight 16 occurred at Starbase."])
    assert key(q) in {"1 and 2 only", "2 and 3 only", "1 and 3 only"}
    assert key(q, "hi") == "केवल " + key(q).removesuffix(" only").replace("and", "और")
    edu.validate_question(q, "\n".join(mcq.statements(starship()["localizations"]["en"]["question"])))


@pytest.mark.parametrize("english,hindi,right", [
    ("Both statements are correct.", "दोनों कथन सही हैं।", "Both 1 and 2"),
    ("Neither of the statements is correct.", "दोनों कथन गलत हैं।", "Neither 1 nor 2"),
    ("Both statements are incorrect: the port is in Goa and the river in Bihar.", "दोनों कथन गलत हैं।", "Neither 1 nor 2"),
    ("Statement 1 is not correct. Statement 2 is correct.", "कथन 1 सही नहीं है। कथन 2 सही है।", None),
])
def test_the_key_follows_the_explanation(english, hindi, right):
    q = stated(["Alpha is a port in Kerala.", "Beta is a river in Assam."], ["अल्फा केरल में है।", "बीटा असम में है।"],
               (english, hindi), index=0)
    assert mcq.arrange(q) == ""
    if right:
        assert key(q) == right
    else:
        assert mcq.true_statements(q) == ["Beta is a river in Assam."]


def test_without_a_ruling_the_marked_option_counts():
    q = stated(["Alpha is a port in Kerala.", "Beta is a river in Assam."], ["अल्फा केरल में है।", "बीटा असम में है।"],
               ("Beta lies in Assam.", "बीटा असम में है।"), index=1)
    assert mcq.arrange(q) == "" and key(q) == "2 only" and key(q, "hi") == "केवल 2"


@pytest.mark.parametrize("change,fault", [
    (dict(en=("is/are correct?", "is/are incorrect?")), "statement_stem"),
    (dict(en=("is/are correct?", "is/are not correct?")), "statement_stem"),
    (dict(hi=("2. बीटा असम में है।", "")), "hindi_statements"),
    (dict(hi_explanation="कथन 1 गलत है। कथन 2 सही है।"), "hindi_explanation_contradicts_key"),
    (dict(explanation="Statement 1 is incorrect because the port is in Goa.", hi_explanation="अल्फा गोवा में है।"),
     "explanation_contradicts_key"),
])
def test_a_question_that_contradicts_itself_is_sent_back(change, fault):
    q = stated(["Alpha is a port in Kerala.", "Beta is a river in Assam."], ["अल्फा केरल में है।", "बीटा असम में है।"],
               ("Statement 1 is correct. Statement 2 is incorrect because the river is in Bihar.",
                "कथन 1 सही है। कथन 2 गलत है क्योंकि नदी बिहार में है।"))
    for lang in ("en", "hi"):
        if lang in change:
            loc = q["localizations"][lang]
            loc["question"] = loc["question"].replace(*change[lang])
    if "explanation" in change:
        q["localizations"]["en"]["explanation"] = change["explanation"]
    if "hi_explanation" in change:
        q["localizations"]["hi"]["explanation"] = change["hi_explanation"]
    before = deepcopy(q)
    assert mcq.arrange(q) == fault and q == before


def test_three_wrong_statements_have_no_option():
    q = starship()
    q["localizations"]["en"]["explanation"] = "All statements are incorrect."
    q["localizations"]["hi"]["explanation"] = "सभी कथन गलत हैं।"
    assert mcq.arrange(q) == "no_true_statement"


# --- the order ---------------------------------------------------------------------------


def test_the_false_statement_does_not_always_come_last():
    q, old = gst(), gst()
    assert mcq.arrange(q) == ""
    en, hi = q["localizations"]["en"], q["localizations"]["hi"]
    parts, before = mcq.statements(en["question"]), mcq.statements(old["localizations"]["en"]["question"])
    assert sorted(parts) == sorted(before) and parts != before
    # Hindi moves along, and both explanations still speak of the same statements.
    translated = dict(zip(before, mcq.statements(old["localizations"]["hi"]["question"], "hi")))
    assert mcq.statements(hi["question"], "hi") == [translated[part] for part in parts]
    wrong = next(n for n, part in enumerate(parts, 1) if "105th" in part)
    for lang in ("en", "hi"):
        said = mcq.rulings(q["localizations"][lang]["explanation"], 3, lang)
        assert said == {n: n != wrong for n in (1, 2, 3)}
    assert mcq.expected(q, edu.is_statement_question) == ["false" if n == wrong else "true" for n in (1, 2, 3)]


def test_last_place_is_not_the_usual_place_of_the_false_statement():
    last = 0
    for n in range(40):
        q = stated([f"Port {n} lies on the coast of Kerala.", f"River {n} flows through Assam to the sea."],
                   [f"बंदरगाह {n} केरल के तट पर है।", f"नदी {n} असम से होकर बहती है।"],
                   ("Statement 1 is correct. Statement 2 is incorrect because it flows through Bihar.",
                    "कथन 1 सही है। कथन 2 गलत है क्योंकि वह बिहार से होकर बहती है।"))
        assert mcq.arrange(q) == ""
        last += key(q) == "1 only"
    assert 10 <= last <= 30


@pytest.mark.parametrize("second,free", [
    ("The scheme aims to widen grassroots sports participation.", False),
    ("It is funded by the Centre and the states.", False),
    ("The event is hosted at the India International Centre.", False),
    ("The mission's strategic focus remains on basic infrastructure.", False),
    ("The GST Council was set up under Article 279A.", True),
    ("The sanctioned capacity of the Supreme Court is 38 judges.", True),
    ("The clearance granted by the National Board for Wildlife allows a survey.", True),
    ("Article 9 of the Constitution bars dual citizenship.", True),
    ("Electricity generation rose in November 2026.", True),
])
def test_a_statement_that_leans_on_another_stays_behind_it(second, free):
    assert bool(mcq._LEANS.match(second)) is not free


def test_an_explanation_that_counts_in_words_keeps_the_order():
    for n in range(12):
        q = stated([f"Port {n} lies on the coast of Kerala.", f"River {n} flows through Assam to the sea."],
                   [f"बंदरगाह {n} केरल के तट पर है।", f"नदी {n} असम से होकर बहती है।"],
                   ("Statement 1 is correct. Statement 2 is incorrect. The second statement names the wrong state.",
                    "कथन 1 सही है। कथन 2 गलत है।"))
        assert mcq.arrange(q) == "" and key(q) == "1 only"


def test_the_place_of_a_direct_answer_gives_nothing_away():
    questions = fixture()[2]
    old = {q["localizations"]["en"]["question"]: deepcopy(q["localizations"]) for q in questions}
    mcq.spread(questions, edu.is_statement_question)
    places = [q["correct_option_index"] for q in questions]
    assert set(places) == {0, 1, 2, 3}
    for q in questions:
        before = old[q["localizations"]["en"]["question"]]
        for lang in ("en", "hi"):
            options = q["localizations"][lang]["options"]
            assert options[q["correct_option_index"]] == before[lang]["options"][0]
            assert sorted(options) == sorted(before[lang]["options"])
    again = fixture()[2]
    assert [q["correct_option_index"] for q in mcq.spread(again, edu.is_statement_question)] == places


def test_none_of_the_above_stays_last():
    q = fixture()[2][0]
    q["localizations"]["en"]["options"][3] = "None of the above"
    before = deepcopy(q)
    assert mcq.spread([q], edu.is_statement_question) == [before]


# --- explanations for a student ------------------------------------------------------------


@pytest.mark.parametrize("lang,text,plain", [
    ("en", "The text states that the international jury was chaired by Shivshankar Menon.",
     "The international jury was chaired by Shivshankar Menon."),
    ("en", "Statement 1 is correct as per the text. Statement 2 is incorrect because the text notes that representation remains uneven.",
     "Statement 1 is correct. Statement 2 is incorrect because representation remains uneven."),
    ("en", "Both statements are factually correct based on the provided text.", "Both statements are correct."),
    ("en", "According to the text, the jury met in Delhi.", "The jury met in Delhi."),
    ("en", "Both statements are correct as per Article 262 of the Constitution.",
     "Both statements are correct as per Article 262 of the Constitution."),
    ("en", "Article 279A provides for the GST Council.", "Article 279A provides for the GST Council."),
    ("hi", "पाठ में उल्लेख है कि अंतरराष्ट्रीय जूरी की अध्यक्षता शिवशंकर मेनन ने की थी।",
     "अंतरराष्ट्रीय जूरी की अध्यक्षता शिवशंकर मेनन ने की थी।"),
    ("hi", "कथन 1 पाठ के अनुसार सही है। कथन 2 गलत है क्योंकि पाठ में कहा गया है कि प्रतिनिधित्व असमान है।",
     "कथन 1 सही है। कथन 2 गलत है क्योंकि प्रतिनिधित्व असमान है।"),
    ("hi", "दिए गए पाठ के आधार पर दोनों कथन सही हैं।", "दोनों कथन सही हैं।"),
    ("en", "The text explicitly identifies the Ministry of Commerce and Industry as the nodal ministry for trade.",
     "The Ministry of Commerce and Industry is the nodal ministry for trade."),
    ("hi", "पाठ स्पष्ट रूप से गृह मंत्रालय को वीजा नीतियों के लिए जिम्मेदार नोडल प्राधिकरण के रूप में पहचानता है।",
     "गृह मंत्रालय वीजा नीतियों के लिए जिम्मेदार नोडल प्राधिकरण है।"),
    ("en", "Statement 2 is incorrect because the text suggests current caps are not the primary barrier.",
     "Statement 2 is incorrect because current caps are not the primary barrier."),
    # No clause follows: without its verb the sentence would be broken.
    ("en", "Statement 2 is incorrect because the text states a different year.",
     "Statement 2 is incorrect because the text states a different year."),
    ("hi", "पाठ में बताए अनुसार राष्ट्रपति ने दो न्यायाधीशों की नियुक्ति की।", "राष्ट्रपति ने दो न्यायाधीशों की नियुक्ति की।"),
])
def test_an_explanation_states_the_fact_itself(lang, text, plain):
    assert mcq.plain(text, lang) == plain


def test_both_languages_say_the_same_after_the_cut():
    q = stated(["Alpha is a port.", "Beta is a river."], ["अल्फा बंदरगाह है।", "बीटा नदी है।"],
               ("Both statements are supported by the provided text.", "दोनों कथन दिए गए पाठ द्वारा समर्थित हैं।"))
    mcq.tidy(q)
    assert q["localizations"]["en"]["explanation"] == "Both statements are correct."
    assert q["localizations"]["hi"]["explanation"] == "दोनों कथन सही हैं।"


def test_an_explanation_may_not_bring_a_number_of_its_own():
    article = dict(fixture()[0], content="The Outer Space Treaty was signed in 1967. SpaceX moved Booster 24 to Florida.")
    q = stated(["SpaceX moved Booster 24 to Florida this week.", "The Outer Space Treaty was signed in 1958."],
               ["SpaceX ने इस सप्ताह Booster 24 को फ्लोरिडा भेजा।", "Outer Space Treaty पर 1958 में हस्ताक्षर हुए।"],
               ("Statement 1 is correct. Statement 2 is incorrect because it was signed in 1967, not 1958.",
                "कथन 1 सही है। कथन 2 गलत है क्योंकि इस पर 1967 में हस्ताक्षर हुए, 1958 में नहीं।"))
    precision.verify_question(q, article)
    for lang in ("en", "hi"):
        loc = q["localizations"][lang]
        loc["explanation"] = loc["explanation"].replace("1967", "1972")
    with pytest.raises(edu.ValidationError, match="unsupported_value"):
        precision.verify_question(q, article)


# --- the review ------------------------------------------------------------------------------


def generator(*answers):
    g = edu.Generator(None)
    g.ask = replies(*answers)
    return g


def test_the_reviewer_is_not_told_the_key():
    _, _, questions = fixture()
    q = gst()
    q["localizations"]["en"]["explanation"] = "Statement 1 and 2 are correct. Statement 3 is incorrect: SECRET."
    everything = [*questions, q]
    g = generator(examiner(everything))
    assert g.reviewed(everything, "source text") == everything
    prompt, data = g.ask.call_args.args[:2]
    sent = json.dumps(data, ensure_ascii=False)
    assert "SECRET" not in sent and "correct_option_index" not in sent and "explanation" not in sent
    assert "source_evidence" not in sent and data["source"] == "source text"
    assert [b["type"] for b in data["questions"]] == ["direct"] * 5 + ["statements"]
    assert prompt == edu.QUIZ_REVIEW and "not told the answer key" in prompt


@pytest.mark.parametrize("answers", [
    ["true", "true", "true"],
    ["true", "not_given", "false"],  # "resumed in June 2025" was not in the report at all
    ["true", "true", "not_given"],
    ["true", "true"],
    [],
    None,
])
def test_a_different_answer_drops_the_question(answers, capsys):
    q = gst()
    others = fixture()[2][:3]
    g = generator(examiner([q, *others], q1=dict(answers=answers)))
    assert g.reviewed([q, *others], "source") == others
    assert "QUIZ AUDIT 1 wrong_key key ttf reviewer" in capsys.readouterr().out


def test_two_right_options_drop_a_direct_question():
    questions = fixture()[2]
    g = generator(examiner(questions, q2=dict(answers=["true", "true", "false", "false"])))
    assert g.reviewed(questions, "source") == [questions[0], *questions[2:]]


def test_a_review_counted_from_zero_or_unnumbered_is_read_in_order():
    questions = fixture()[2]
    for first in (0, None):
        def shifted(data, first=first):
            review = examiner(questions, q5=dict(valid=False, reason="hindi_mismatch"))(data)
            for n, result in enumerate(review["results"]):
                result["question"] = n if first == 0 else None
            return review
        assert generator(shifted).reviewed(questions, "source") == questions[:4]


def test_a_missing_result_drops_only_its_question():
    questions = fixture()[2]

    def short(data):
        review = examiner(questions)(data)
        del review["results"][1]
        return review

    assert generator(short).reviewed(questions, "source") == [questions[0], *questions[2:]]


@pytest.mark.parametrize("review", [None, [], {}, dict(results=[]), dict(results="ok"), dict(results=["ok"])])
def test_an_unusable_review_passes_nothing(review):
    with pytest.raises(edu.ValidationError, match="invalid_quiz_review"):
        generator(review).reviewed(fixture()[2], "source")


def test_all_good_candidates_are_reviewed_and_the_best_five_stay():
    article, _, questions = fixture()
    more = []
    for name, fact, en, hi in (
        ("Zeta", "The river near the site is called Zeta by local people.", "What do local people call the river?",
         "स्थानीय लोग नदी को क्या कहते हैं?"),
        ("Eta", "A bridge named Eta carries the railway to the port.", "Which bridge carries the railway?",
         "रेलवे किस पुल से गुजरती है?"),
        ("Theta", "The old museum Theta keeps the first maps of the coast.", "Where are the first maps of the coast kept?",
         "तट के पहले नक्शे कहाँ रखे हैं?"),
    ):
        article["key_facts"] = [*article["key_facts"], fact]
        q = deepcopy(questions[0])
        q["source_evidence"] = fact
        q["localizations"]["en"].update(question=en, options=[name, "Kappa", "Lambda", "Sigma"], explanation=fact)
        q["localizations"]["hi"].update(question=hi, options=[name, "Kappa", "Lambda", "Sigma"])
        more.append(q)
    eight = [*questions, *more]
    wrong = dict(answers=["false"] * 4)
    g = generator(dict(status="ready", questions=deepcopy(eight)), examiner(eight, q1=wrong, q3=wrong))
    quiz = g.quiz(article)
    assert len(g.ask.call_args.args[1]["questions"]) == 8 and len(quiz) == 5
    asked = [q["localizations"]["en"]["question"] for q in quiz]
    assert not {eight[0]["localizations"]["en"]["question"], eight[2]["localizations"]["en"]["question"]} & set(asked)
    assert [q["question_id"] for q in quiz] == ["q01", "q02", "q03", "q04", "q05"]
    assert len({q["correct_option_index"] for q in quiz}) == 4


def test_a_quiz_teaches_no_replaced_law():
    article, _, questions = fixture()
    old = "The Foreigners Act of 1946 empowers the central government to regulate the entry of foreign nationals."
    ministry = "The Ministry of Home Affairs administers the Citizenship Act of 1955 in India."
    article["static_gk"] = dict(en=[old, ministry], hi=["क", "ख"])
    q = stated([ministry, old], ["गृह मंत्रालय भारत में नागरिकता अधिनियम, 1955 का प्रशासन करता है।",
                                 "फॉरेनर्स एक्ट, 1946 केंद्र सरकार को विदेशी नागरिकों के प्रवेश को विनियमित करने का अधिकार देता है।"],
               ("Both statements are correct.", "दोनों कथन सही हैं।"), index=2)
    g = generator(dict(status="ready", questions=[q, *deepcopy(questions)]), examiner(questions))
    asked = [x["localizations"]["en"]["question"] for x in g.quiz(article)]
    assert len(asked) == 5 and not any("1946" in question for question in asked)


def test_another_model_than_the_writer_checks_the_quiz(monkeypatch):
    monkeypatch.setattr(news, "_last_reviewer", "gemini-3.5-flash-lite")
    g = acebrain.AceBrain(None, translator=object())
    assert news.get_enabled_gemini_models()[0] == "gemini-3.5-flash-lite"
    asked = []

    def ask(*args, **kwargs):
        asked.append(news.get_enabled_gemini_models()[0])
        return examiner(fixture()[2])(args[1])

    g.ask = ask
    assert len(g.reviewed(fixture()[2], "source")) == 5
    assert asked == ["gemini-3.1-flash-lite"] and news.get_enabled_gemini_models()[0] == "gemini-3.5-flash-lite"


def test_the_request_asks_for_statements_that_can_change_places():
    for wanted in ("stands alone", "1 and 3 only", "on which the text is silent", "never write \"the text\"", "Article 263"):
        assert wanted in edu.QUIZ_PROMPT
    fields = edu.QUIZ_REVIEW_SCHEMA["properties"]["results"]["items"]["properties"]
    assert fields["answers"]["items"]["enum"] == ["false", "not_given", "true"]


@pytest.mark.parametrize("text, dates", [
    ("1. The laboratory accepted 79 readings in March.\n2. Testing removes nothing.", []),
    ("1. The rules apply from May.\n3. They end in Dec.", []),
    ("The scheme starts in April. 15 states have joined.", []),
    ("It was launched on Dec. 22, 2026 in Pune.", ["Dec. 22, 2026"]),
    ("It was launched on 22 Dec. 2026 in Pune.", ["22 Dec. 2026"]),
    ("It was launched on May 3 and ended on 5 June.", ["May 3", "5 June"]),
])
def test_a_month_at_the_end_of_a_statement_takes_no_number(text, dates):
    """"... in March." and the "2." of the next statement were read as March 2. The Hindi has
    no such date, so a right question was thrown away."""
    assert [s.raw for s in facts.spans(text) if isinstance(s.value, facts.Date)] == dates


def test_a_quiz_uses_the_words_of_hindi_newspapers():
    hi = dict(question="भारत के उच्च आयुक्त कौन हैं?", options=["उप उच्च आयुक्त", "क", "ख", "ग"], explanation="एक सामान्य जाल यह है।")
    q = dict(localizations=dict(en=dict(question="", options=[], explanation="A common trap."), hi=hi))
    mcq.tidy(q)
    assert (hi["question"], hi["options"][0]) == ("भारत के उच्चायुक्त कौन हैं?", "उप उच्चायुक्त")
    assert "आम गलती" in hi["explanation"]


# --- a day belongs to its event ------------------------------------------------------

CENTRES = (
    "The initiative follows a review by the Union Health Secretary on December 20, 2026. The Union Health Secretary has "
    "already approved these operational guidelines. Training starts at six institutions."
)


@pytest.mark.parametrize("statement, wrong", [
    ("The Union Health Secretary approved the operational guidelines on December 20, 2026.", True),
    ("The Union Health Secretary carried out a review on December 20, 2026.", False),
    ("The Union Health Secretary reviewed the initiative on 20 December 2026.", False),
    ("The Union Health Secretary approved the operational guidelines in December 2026.", False),
    ("The Union Health Secretary has approved the operational guidelines.", False),
])
def test_an_undated_event_does_not_take_the_day_of_another(statement, wrong):
    other = "The training of health workers starts at sixteen institutions."
    q = stated([statement, other], ["क", "ख"], ("", ""))
    assert mcq.day_of_another_event(q, edu.is_statement_question, CENTRES) == (statement if wrong else "")


def test_a_false_statement_may_have_any_day():
    q = stated(["Training starts at six institutions of the country.",
                "The Union Health Secretary approved the operational guidelines on December 20, 2026."], ["क", "ख"], ("", ""))
    assert mcq.day_of_another_event(q, edu.is_statement_question, CENTRES) == ""


def test_a_direct_question_may_use_its_own_words_for_the_event():
    q = direct_question("On which date did the Union Health Secretary inspect the plan?", "December 20, 2026",
                        "The initiative follows a review by the Union Health Secretary on December 20, 2026.")
    assert mcq.day_of_another_event(q, edu.is_statement_question, CENTRES) == ""
    q = direct_question("What did the Union Health Secretary approve on December 20, 2026?", "operational guidelines",
                        "The Union Health Secretary has already approved these operational guidelines.")
    assert mcq.day_of_another_event(q, edu.is_statement_question, CENTRES)


def direct_question(question, answer, evidence):
    return dict(correct_option_index=0, source_evidence=evidence,
                localizations=dict(en=dict(question=question, options=[answer, "x", "y", "z"], explanation="")))


def test_a_quiz_leaves_out_a_day_of_another_event():
    article, _, questions = fixture()
    article["background"] = CENTRES
    wrong = "The Union Health Secretary approved the operational guidelines on December 20, 2026."
    right = "Training for the new centres starts at six institutions."
    q = stated([right, wrong], ["नए केंद्रों के लिए प्रशिक्षण छह संस्थानों में शुरू होता है।",
                                "केंद्रीय स्वास्थ्य सचिव ने 20 दिसंबर, 2026 को परिचालन दिशानिर्देशों को मंजूरी दी।"],
               ("Both statements are correct.", "दोनों कथन सही हैं।"), index=2)
    q["source_evidence"] = "Training starts at six institutions."
    g = generator(dict(status="ready", questions=[q, *deepcopy(questions)]), examiner(questions))
    asked = [x["localizations"]["en"]["question"] for x in g.quiz(article)]
    assert len(asked) == 5 and not any("December 20" in question for question in asked)
