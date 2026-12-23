"""Important stories that a small fault cost in the edition of 22 December 2026."""

from copy import deepcopy
from datetime import datetime
from unittest.mock import Mock

import pytest

import education as edu
from acenews import config as C, fetch, facts as F, mending, precision, publication as pub, quality as Q, repairs, study
from test_acebrain import EDIT, PLAN as CONTEXT_PLAN, REF, SOURCE, run
from test_bottlenecks import eligible_run
from test_nightly import NEWS, options
from test_originality import ROW

REPORT = (
    "Smriti Mandhana has regained the top spot in the ICC rankings for ODI batting. The India opener scored 117 runs "
    "in the last match against Sri Lanka in Colombo. She now has 811 rating points, eleven more than Laura Wolvaardt."
)
PLAN = dict(
    title="Smriti Mandhana regains top spot in ICC ODI batting rankings",
    context_source=0, context_detail="", names=["Smriti Mandhana"], numbers=["117"], dates=[], required=["117"],
    primary_words=250,
)
REFS = [dict(label="DD News", date="Tue, 22 Dec 2026 11:29:00 +0530", text=REPORT)]


def edit(**changes):
    return deepcopy(dict(EDIT, **changes))


# --- words of a website and words of the news ---------------------------------------


@pytest.mark.parametrize("text", [
    "Atal Pension Yojana crosses 10 crore subscribers.",
    "A subscriber can choose a pension of Rs 1,000 to Rs 5,000 a month.",
    "EPFO added 14.6 lakh net subscribers in October.",
    "The issue was subscribed 3.5 times and the IPO subscription closes on Friday.",
    "One Nation One Subscription gives students access to journals.",
    "Citizens can subscribe to sovereign gold bonds.",
    "S&P announced an upgrade of India's rating.",
    "Railways will upgrade 1,300 stations.",
    "The regulator fined the firm for a misleading advertisement.",
])
def test_pension_and_mobile_subscribers_are_news(text):
    assert not Q.offending(text)
    assert fetch.clean("The minister spoke in Delhi. " + text).endswith(text)


@pytest.mark.parametrize("text", [
    "Subscribe now",
    "Subscribe to our newsletter for more.",
    "SUBSCRIBE",
    "Already a subscriber?",
    "This story is for subscribers only.",
    "Get a digital subscription today.",
    "To finish this story, please subscribe.",
    "Upgrade to Premium",
    "Advertisement",
])
def test_offers_of_a_website_are_still_cut(text):
    assert Q.offending(text)
    assert fetch.clean("The minister spoke in Delhi.\n" + text) == "The minister spoke in Delhi."


# --- category -----------------------------------------------------------------------


LONG = " ".join(["The ministry said that the new rule applies to every applicant from next month."] * 20)


@pytest.mark.parametrize("category, text, topic", [
    ("International", "India resumes visas for technology workers from China.", "international"),
    ("Economy", "The Supreme Court heard the central bank's plea on a scheme.", "economy"),
    ("Science", "The board reviewed emissions and biodiversity in the reserve.", "environment"),
    ("Science", "The defence ministry inducted a trainer aircraft.", "science"),
    ("National", "The state launched a scheme for semiconductor technology, technology and technology.", "schemes"),
    ("National", "The semiconductor technology park opened.", "regional"),
    ("Sports", "The minister opened the games.", "sports"),
])
def test_the_desk_decides_the_category(category, text, topic):
    row = dict(title="Story", category=category, _predicted_category=category, _desk_value=84)
    body = text + " " + LONG.replace("ministry", "office")
    score, found = study.reader_score(row, body)
    assert (score, found) == (84, topic)


def test_the_article_is_filed_where_the_desk_put_it():
    row = dict(ROW, _desk_value=84, _predicted_category="International")
    _, article, _ = run(row=row)
    # run() sets the feed's category to Economy.
    assert article["status"] == "published" and article["category"] == "International"


# --- a day that no report names -----------------------------------------------------


@pytest.mark.parametrize("text, kept", [
    ("Smriti Mandhana regained the top spot in the rankings on December 22, 2026.",
     "Smriti Mandhana regained the top spot in the rankings."),
    ("On December 22, 2026, she moved to the top of the ODI batting list.",
     "She moved to the top of the ODI batting list."),
    ("She scored 117 runs. On 22 December 2026 the ICC placed her at the top of the list.",
     "She scored 117 runs. The ICC placed her at the top of the list."),
    ("The ICC, on Tuesday, December 22, 2026, placed her at the top of its list.",
     "The ICC placed her at the top of its list."),
    ("She regained the top spot on December 22, 2026, after a century against Sri Lanka.",
     "She regained the top spot after a century against Sri Lanka."),
    ("The India opener returned to the top of the batting list in December 2026.",
     "The India opener returned to the top of the batting list."),
])
def test_an_unreported_day_leaves_the_sentence(text, kept):
    e = edit(evidence=[dict(fact=text, source=0), *EDIT["evidence"][1:]])
    repairs.undate(e, REFS, PLAN)
    assert e["evidence"][0]["fact"] == kept


@pytest.mark.parametrize("field, value", [
    # The answer is the date, the date belongs to a noun, a list of days, too little would be left.
    ("revision", [dict(question="When did Smriti Mandhana regain the top spot?",
                       answer="She regained the top spot in the list on December 22, 2026.")]),
    ("what_happened", "The December 22, 2026 update of the ICC list moved Smriti Mandhana to the top."),
    ("what_happened", "The ICC updated its list for batters on December 22 and 23, 2026."),
    ("what_happened", "It changed on December 22, 2026."),
])
def test_a_date_that_carries_the_sentence_is_left_to_the_editor(field, value):
    e = edit(**{field: value})
    repairs.undate(e, REFS, PLAN)
    assert e[field] == value


def test_a_reported_day_stays():
    refs = [dict(REFS[0], text=REFS[0]["text"] + " The new list came out on Tuesday.", dates={"Tuesday": "December 22, 2026"})]
    text = "Smriti Mandhana regained the top spot in the rankings on December 22, 2026."
    e = edit(what_happened=text)
    repairs.undate(e, refs, PLAN)
    assert e["what_happened"] == text


ANTI_DOPING = dict(
    text=(
        "The Rajya Sabha is scheduled to take up the National Anti-Doping (Amendment) Bill for consideration on "
        "Wednesday. The Bill was introduced in the Upper House on Monday by Union Minister Mansukh Mandaviya. "
        "The Lok Sabha passed the Sports Governance Bill on December 23, 2026."
    ),
    dates={"Monday": "December 21, 2026", "Wednesday": "December 23, 2026"},
)


@pytest.mark.parametrize("text, kept", [
    # It was the day of the debate.
    ("Union Minister Mansukh Mandaviya introduced the National Anti-Doping (Amendment) Bill in the Rajya Sabha on December 23, 2026.",
     "Union Minister Mansukh Mandaviya introduced the National Anti-Doping (Amendment) Bill in the Rajya Sabha."),
    ("On December 23, 2026, Union Minister Mansukh Mandaviya introduced the National Anti-Doping (Amendment) Bill in Parliament.",
     "Union Minister Mansukh Mandaviya introduced the National Anti-Doping (Amendment) Bill in Parliament."),
    # The right day, another step, another Bill.
    ("Union Minister Mansukh Mandaviya introduced the National Anti-Doping (Amendment) Bill on December 21, 2026.", None),
    ("The Rajya Sabha takes up the National Anti-Doping (Amendment) Bill of Minister Mandaviya on December 23, 2026.", None),
    ("The Lok Sabha passed the Sports Governance Bill of Minister Mandaviya on December 23, 2026.", None),
    ("The minister said on December 23, 2026, that he introduced the National Anti-Doping (Amendment) Bill this week.", None),
])
def test_a_step_keeps_no_day_of_another_step(text, kept):
    e = edit(what_happened=text)
    repairs.undate(e, [dict(REFS[0], **ANTI_DOPING)], PLAN)
    assert e["what_happened"] == (kept or text)


# --- repairs ------------------------------------------------------------------------


def test_two_wrong_figures_are_repaired_together():
    """HTT-40: 60 per cent became 100 per cent in one section and 40 per cent in another."""
    source = SOURCE + " The new stations will serve 60 per cent of the villages."
    bad = edit(what_happened=EDIT["what_happened"][:-1] + " in 100 per cent of the villages.",
               exam_relevance=EDIT["exam_relevance"][:-1] + " in 40 per cent of the villages.")
    good = {k: EDIT[k] for k in ("what_happened", "exam_relevance")}
    g, article, _ = run(edit=[bad, good], source=source)
    assert article["status"] == "published"
    prompts = [c.args[0] for c in g.ask.call_args_list]
    assert not any(p.startswith("Repair this one sentence") for p in prompts)
    [repair] = [c for c in g.ask.call_args_list if c.args[1].get("problems") and "previous" in c.args[1]]
    assert set(repair.args[1]["return_only"]) == {"what_happened", "exam_relevance"}


def test_a_new_small_problem_after_the_first_repair_gets_one_more():
    first = edit(paragraphs=EDIT["paragraphs"][:2])
    second = dict(paragraphs=[*EDIT["paragraphs"][:2], EDIT["paragraphs"][2][:-1]])
    g, article, _ = run(edit=[first, second, dict(paragraphs=EDIT["paragraphs"])])
    assert article["status"] == "published" and g.stats["section_repairs"] == 2


def test_the_same_problem_twice_ends_the_story():
    first = edit(paragraphs=EDIT["paragraphs"][:2])
    g, held, _ = run(edit=[first, dict(paragraphs=EDIT["paragraphs"][:2]), dict(paragraphs=EDIT["paragraphs"])])
    assert held["status"] == "held" and g.stats["repeat_stop"] == 1


# --- a second source without a place in the article ---------------------------------


ALONE = edit(evidence=[dict(item, source=0) for item in EDIT["evidence"]],
             background="A fixed location used to collect water for analysis lets a laboratory compare results. Returning "
                        "to that location helps distinguish a change over time from differences between wells.")
FULL = dict(ROW, source="DD News")


def single(monkeypatch, **kw):
    monkeypatch.setattr(Q, "can_use_primary", lambda row, words: True)
    return run(row=FULL, **kw)


def test_a_good_report_stands_alone_if_the_second_one_is_not_used(monkeypatch, capsys):
    g, article, private = single(monkeypatch, edit=ALONE)
    assert article["status"] == "published" and article["source_mode"] == "single_source"
    assert [s["label"] for s in article["evidence_sources"]] == ["DD News"]
    assert article["fact_source_ids"] == [0, 0, 0] and private["research"] == []
    assert private["source_plan"]["context_source"] == 0
    # No repair was paid for, and the audit read the main report only.
    assert g.stats["section_repairs"] == 0
    audit = next(c for c in g.ask.call_args_list if c.args[0] == study.SINGLE_AUDIT)
    assert len(audit.args[1]["references"]) == 1
    assert "SECOND SOURCE UNUSED" in capsys.readouterr().out


def test_it_does_not_stand_alone_with_a_figure_of_the_second_source(monkeypatch):
    ref = dict(REF, text=REF["text"] + " It ran for 412 days.")
    e = edit(evidence=ALONE["evidence"], background=ALONE["background"] + " An earlier programme ran for 412 days.")
    _, held, _ = single(monkeypatch, edit=e, extra=(ref,))
    assert held["status"] == "held"


def test_a_weak_report_never_stands_alone():
    _, held, _ = run(edit=ALONE)
    assert held["status"] == "held"


# --- two short reports of one event -------------------------------------------------


UN = (
    "The Security Council on Monday recommended Catherine Pollard as caretaker Secretary-General of the United Nations. "
    "All fifteen members backed her in a closed meeting in New York. She will lead the organisation until the General "
    "Assembly elects a successor, which diplomats expect in the spring. Pollard has worked for the United Nations for "
    "more than three decades and ran its management department. The vote followed the sudden resignation of the previous "
    "chief last week. The Charter gives the Council the right to propose a candidate and the Assembly the right to appoint. "
    "Her term begins on the first day of January."
)
AIR = (
    "Catherine Pollard will take charge as caretaker head of the United Nations this week. India welcomed the decision and "
    "said it would work closely with her office. The External Affairs Ministry called for an early and open election of the "
    "next Secretary-General. Pollard, who comes from Guyana, is the first woman to lead the world body. She has promised to "
    "keep the peacekeeping missions running and to protect the budget for food aid. Member states will meet again in January."
)


def report(uid, source, host, text, title="Security Council recommends Catherine Pollard as caretaker UN chief", **extra):
    return dict(ROW, id=uid, source=source, link=f"https://{host}/{uid}", title=title, _predicted_category="International",
                _desk_value=98, datetime=datetime(2026, 12, 22, 9), date="Tue, 22 Dec 2026 09:00:00 GMT", _text=text, **extra)


def queue(monkeypatch, first, *siblings):
    r = eligible_run()
    r.seen = set()

    def evidence(crawl, row, blocks):
        if row["_text"] is None:
            raise fetch.Restricted("subscription")
        return row["_text"]

    monkeypatch.setattr(pub, "evidence", evidence)
    return list(r.eligible([dict(first, _siblings=list(siblings), _cluster=[])]))


def test_two_short_reports_carry_an_important_event(monkeypatch, capsys):
    un, air = report("un", "UN News", "news.un.org", UN), report("air", "Akashvani News", "newsonair.gov.in", AIR)
    third = report("hindu", "The Hindu", "www.thehindu.com", None)
    [out] = queue(monkeypatch, un, third, air)
    assert out["id"] == "un" and out["_prepared_text"] == UN
    assert out["_joined"]["label"] == "Akashvani News" and out["_joined"]["date"] == "2026-12-22"
    assert out["_metrics"]["words"] == len(UN.split()) + len(AIR.split())
    assert {c["label"] for c in out["_cluster"]} == {"The Hindu", "Akashvani News"}
    assert [s["id"] for s in out["_siblings"]] == ["hindu"]
    assert "SHORT REPORTS JOINED UN News + Akashvani News" in capsys.readouterr().out
    # The same when the report that led the event is closed.
    [out] = queue(monkeypatch, third, air, un)
    assert out["id"] == "un" and out["_joined"]["label"] == "Akashvani News"


@pytest.mark.parametrize("second", [
    report("copy", "Akashvani News", "newsonair.gov.in", UN),
    report("same", "UN News", "news.un.org", AIR),
    report("tiny", "Akashvani News", "newsonair.gov.in", "Catherine Pollard will lead the United Nations from this week."),
    report("other", "Akashvani News", "newsonair.gov.in", AIR.replace("Catherine", "Nita").replace("Pollard", "Rao").replace(
        "caretaker", "interim").replace("United Nations", "world body").replace("Secretary-General", "chief")),
])
def test_a_copy_or_another_story_adds_nothing(monkeypatch, second):
    assert queue(monkeypatch, report("un", "UN News", "news.un.org", UN), second) == []


def test_the_article_of_two_short_reports_uses_exactly_these_two():
    joined = dict(REF)
    other = dict(REF, label="Crossref", url="https://doi.org/10.1000/1")
    row = dict(ROW, _joined=joined)
    g, article, private = run(row=row, extra=(other,), plan=dict(CONTEXT_PLAN, context_source=1))
    assert article["status"] == "published"
    assert [s["url"] for s in article["evidence_sources"]] == [article["link"], joined["url"]]
    assert private["primary_words"] > len(REF["text"].split())


# --- labels of a question -----------------------------------------------------------


STATEMENTS = (
    "Consider the following statements:\n1. Bharat Electronics Limited built the Shakti system.\n"
    "2. The contract is worth Rs 440 crore for the Navy.\nWhich of the statements given above is/are correct?"
)


@pytest.mark.parametrize("given, tags, kind, level", [
    (dict(exam_tags=["SSC_CGL/SSC_CHSL", "UPSC"], question_type="factual/institution", difficulty="Easy"),
     ["SSC_CGL", "SSC_CHSL", "UPSC"], "factual", "easy"),
    (dict(exam_tags="SSC CGL, Banking", question_type="Direct", difficulty="moderate"),
     ["SSC_CGL", "BANKING_IBPS"], "factual", "medium"),
    (dict(exam_tags=["UPSC_CSE", "State PSC"], question_type="conceptual", difficulty="hard",
          localizations=dict(en=dict(question=STATEMENTS))), ["UPSC", "STATE_PSC"], "statement", "hard"),
    (dict(exam_tags=["NEET"], question_type="statement", difficulty=None, localizations=[1]),
     ["SSC_CGL", "RAILWAYS"], "factual", "medium"),
])
def test_labels_are_read_as_meant(given, tags, kind, level):
    edu.tidy_labels(given)
    assert (given["exam_tags"], given["question_type"], given["difficulty"]) == (tags, kind, level)


def test_the_request_names_the_allowed_labels():
    fields = edu.QUESTION_SCHEMA["properties"]
    assert set(fields["exam_tags"]["items"]["enum"]) == edu.EXAMS
    assert set(fields["question_type"]["enum"]) == edu.TYPES


# --- figures and names --------------------------------------------------------------


def test_office_abbreviations_for_tonnes():
    source = "Ports handled a record 915.17 MT of cargo. Procurement was 1,084 LMT. The city clears 540 MT of waste. A 10 MTPA plant opened."
    for text in ("915.17 million tonnes", "1,084 lakh tonnes", "108.4 million tonnes", "540 metric tonnes", "10 million tonnes"):
        assert not F.unsupported(text, source), text
    for text in ("916 million tonnes", "1,084 million tonnes", "915.17 km"):
        assert F.unsupported(text, source), text
    assert F.parallel("Ports handled 218 MT of cargo.", "बंदरगाहों ने 218 मिलियन टन माल संभाला।")
    assert not F.parallel("Ports handled 218 MT of cargo.", "बंदरगाहों ने 219 मिलियन टन माल संभाला।")


def test_an_adjective_is_no_part_of_a_name():
    assert F.proper_name("State-owned Bharat Electronics Ltd", set()) == "Bharat Electronics Ltd"
    assert F.proper_name("Jean-Marie Le Pen", set()) == "Jean-Marie Le Pen"


@pytest.mark.parametrize("name, en, hi", [
    ("Foreign Portfolio Investors", "Foreign Portfolio Investors sold shares.", "विदेशी पोर्टफोलियो निवेशकों ने शेयर बेचे।"),
    ("House of Representatives", "The House of Representatives must vote.", "प्रतिनिधि सभा को मतदान करना है।"),
    ("Super Heavy Booster", "The Super Heavy Booster returned.", "भारी प्रक्षेपक वापस लौटा।"),
])
def test_a_translated_term_is_left_to_the_audit(name, en, hi):
    assert precision.parallel(en, hi, [name], True) == [name]


def test_a_wrong_person_still_asks_for_a_repair():
    with pytest.raises(edu.ValidationError, match="Ashwani Kumar Mishra"):
        precision.parallel("Ashwani Kumar Mishra took oath.", "राजेश शर्मा ने शपथ ली।", ["Ashwani Kumar Mishra"], True)


def test_a_smaller_second_edition_of_the_day():
    assert "25" in options(NEWS, "article_limit")
    assert "inputs.article_limit == '25' && '320'" in NEWS


def test_config_keeps_three_edit_passes():
    assert C.EDIT_ROUNDS == 3


# --- the edition of the afternoon of 23 December ------------------------------------


def test_a_small_count_is_no_required_detail():
    # The India-Germany summit was refused twice because the article did not say "two".
    assert not F.weighty("two") and not F.weighty("Three")
    assert F.weighty("20 December") and F.weighty("Rs 2 crore") and F.weighty("two years") and F.weighty("24")
    assert not F.missing(["two"], "The two nations signed eight agreements.")
    assert F.missing(["two"], "India and Germany signed eight agreements.") == ["two"]


@pytest.mark.parametrize("required, blocked", [(["two"], False), (["two", "three"], False), (["Rs 40 crore"], True)])
def test_only_weighty_details_stop_an_article(required, blocked):
    _, article, _ = run()
    refs = [dict(ref, text="\n".join(study.E.strings(edu.english(article)))) for ref in article["evidence_sources"]]
    plan = dict(required=required, context_source=1, context_detail="sampling", names=[], numbers=[], dates=[],
                primary_words=400)
    codes = {code for _, code, _ in study.english_problems(article, refs, study.E.Guard("", ""), plan)}
    assert ("missing_literals" in codes) is blocked


@pytest.mark.parametrize("en, hi, right", [
    ("Two women aged 50 and 59 are stable.", "50 और 59 वर्ष की दो महिलाएं स्थिर हैं।", True),
    ("Mandhana, 30, leads the list.", "30 वर्षीय मंधाना सूची में सबसे आगे हैं।", True),
    ("The patients are between 59 and 80 years old.", "मरीजों की आयु 59 और 80 के बीच है।", True),
    ("Mandhana, 30, leads the list.", "31 वर्षीय मंधाना सूची में सबसे आगे हैं।", False),
    ("The fund gives Rs 30 crore.", "कोष 30 वर्ष देता है।", False),
    ("The treaty of 1,960 pages.", "1,960 वर्ष की संधि।", False),
])
def test_an_age_reads_the_same_in_hindi(en, hi, right):
    assert F.parallel(en, hi) is right


UNRELATED = dict(
    approved=False, context_supported=False, exact_details=True, fact_checks=[True, False, True],
    problems=["Reference 1 is a judgment of another country."],
)


def test_a_refused_second_source_is_left_out_and_not_the_story(monkeypatch, capsys):
    from test_acebrain import REVIEW

    g, article, private = single(monkeypatch, edit=[deepcopy(EDIT), deepcopy(ALONE)], review=[UNRELATED, REVIEW])
    assert article["status"] == "published" and article["source_mode"] == "single_source"
    assert len(article["evidence_sources"]) == 1 and private["research"] == []
    assert g.stats["context_dropped"] == g.stats["context_rejected"] == 1
    second = [c for c in g.ask.call_args_list if c.args[0].startswith((study.EDIT, study.SINGLE_EDIT))][-1].args[1]
    assert len(second["references"]) == 1 and REF["text"] not in str(second)
    assert "SECOND SOURCE DROPPED" in capsys.readouterr().out


def test_a_weak_report_is_still_held_if_its_second_source_is_refused():
    g, held, _ = run(edit=[deepcopy(EDIT), deepcopy(EDIT)], review=[UNRELATED, UNRELATED])
    assert held["status"] == "held" and not g.stats["context_dropped"]


def test_a_cited_detail_that_the_background_leaves_out_costs_one_repair(monkeypatch):
    plain = edit(background=ALONE["background"])
    g, article, _ = single(monkeypatch, edit=[plain, deepcopy(plain)])
    assert article["status"] == "published" and 1 in article["fact_source_ids"]
    assert g.stats["unused_context"] == g.stats["section_repairs"] == 1


def test_a_report_of_160_words_carries_an_important_story():
    row = dict(FULL, _full_report=True, _desk_value=86, category="National", _predicted_category="National")
    words = "The government named Tarun Chhabra as head of BSNL for three years on Wednesday".split()
    report = lambda n: " ".join((words * 20)[: n - 1] + ["today."])
    assert study.reader_score(dict(row), report(159))[0] == 86
    with pytest.raises(ValueError, match="thin_source"):
        study.reader_score(dict(row), report(150))
    assert C.MIN_BODY_WORDS + C.BODY_MARGIN <= 159 * 0.75


def test_the_editor_hears_why_its_notes_were_refused(capsys):
    from acenews import acebrain as A

    gen = A.AceBrain(None, infer=Mock(return_value="nothing useful"), translator=Mock())
    good = ["Mandhana regained first ODI place", "Opener made 117 against Sri Lanka", "Points tally reached 811 this week"]
    gen.ask = Mock(side_effect=[
        dict(notes=["Mandhana scored 212 in Colombo", "The India opener scored 117 runs in the last match", *good[:1]]),
        dict(notes=good),
    ])
    facts = study.notes(gen, REPORT, study.E.Guard(PLAN["title"], REPORT))
    assert facts["what"] == good and gen.stats["editor_notes"] == 1
    first, second = (c.args for c in gen.ask.call_args_list)
    assert len(second[1]["refused"]) == 2
    assert "Write new ones." in second[0] and "Write new ones." not in first[0]
    assert "EDITOR NOTES refused" in capsys.readouterr().out


def test_notes_that_stay_unusable_end_the_story():
    from acenews import acebrain as A

    gen = A.AceBrain(None, infer=Mock(return_value="nothing useful"), translator=Mock())
    gen.ask = Mock(return_value=dict(notes=["Mandhana scored 212 in Colombo"]))
    with pytest.raises(ValueError, match="invalid_facts"):
        study.notes(gen, REPORT, study.E.Guard(PLAN["title"], REPORT))
    assert gen.ask.call_count == 2


# --- the auditor gives a verdict on every sentence before it decides ------------------


def test_every_sentence_of_an_edition_is_numbered_for_the_auditor():
    rows = repairs.numbered(edit(brief="The U.S. gave Rs. 5 crore. It asks for no return."))
    assert [r["n"] for r in rows] == list(range(1, len(rows) + 1))
    assert [r["sentence"] for r in rows if r["field"] == "brief"] == ["The U.S. gave Rs. 5 crore.", "It asks for no return."]
    text = " ".join(r["sentence"] for r in rows)
    for value in (EDIT["title"], *EDIT["paragraphs"], EDIT["background"], EDIT["evidence"][2]["fact"], EDIT["revision"][2]["answer"]):
        assert value in text


def test_the_auditor_decides_after_it_has_looked_at_every_sentence():
    assert list(study.AUDIT["properties"])[0] == "checks" and list(study.AUDIT["properties"])[-1] == "approved"
    assert "First fill checks" in study.SINGLE_AUDIT and "First fill checks" in study.AUDITOR


def test_a_contradicted_sentence_is_repaired_although_the_edition_was_approved(capsys):
    from test_acebrain import REVIEW, audit_call

    words = "ten agreements that cover 39 countries"
    review = dict(REVIEW, checks=[
        dict(n=1, evidence="six river stations", verdict="supported"),
        dict(n=2, evidence=words, verdict="contradicted"),
        dict(n=3, evidence="none", verdict="general"),
        dict(n=99, evidence="no such sentence", verdict="contradicted"),
    ])
    fine = dict(REVIEW, checks=[dict(n=1, evidence="six river stations", verdict="supported")])
    g, article, _ = run(edit=[deepcopy(EDIT), deepcopy(EDIT)], review=[review, fine])
    assert article["status"] == "published"
    asked = audit_call(g.ask)
    assert asked.args[1]["sentences"] == repairs.numbered(asked.args[1]["edition"])
    assert asked.kwargs == dict(output=20000, thinking="medium")
    repair = [c.args[1] for c in g.ask.call_args_list if c.args[0].startswith((study.EDIT, study.SINGLE_EDIT))][-1]
    second = asked.args[1]["sentences"][1]
    assert repair["problems"][0] == f'{second["field"]}: "{second["sentence"]}" The report says: "{words}"'
    # The log of the public repository shows no words of a report.
    out = capsys.readouterr().out
    assert "contradicted 1" in out and words not in out


def test_an_answer_without_verdicts_still_counts():
    from test_acebrain import REVIEW

    assert mending.refused(REVIEW, repairs.numbered(EDIT)) == []
    assert mending.refused(dict(checks=["x", dict(verdict="contradicted")]), repairs.numbered(EDIT)) == []
