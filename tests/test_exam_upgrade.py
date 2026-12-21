"""Exam-grade upgrade: noise gate, clustering, static GK, statement MCQs, telemetry."""

import copy
from collections import Counter
from unittest.mock import Mock

import pytest
import requests

import current_affairs as news
import education as edu
from acenews import cluster as CL, publication as pub, reporting, study


@pytest.mark.parametrize(
    "title,reason",
    [
        ("Will Nifty bulls deliver a Santa Claus rally? 5 factors to decide D-Street's fate", "market_noise"),
        ("Wealth Erosion! 5 penny stocks plunge up to 66% in last 1-yr", "market_noise"),
        ("Tamil Nadu Woman Gang-Raped At Home. 4, Including Minor, Arrested", "crime_blotter"),
        ("Sonia Gandhi, Rahul should answer on her 'vote chori': BJP on court ordering FIR", "political_rhetoric"),
    ],
)
def test_noise_gate_drops_before_any_model_call(title, reason):
    assert news.pre_reject_article(dict(title=title, source="NDTV")) == (True, reason)


@pytest.mark.parametrize(
    "title",
    [
        "RBI policy affects stocks to buy today",
        "5 held in Leh for Himalayan ibex poaching",
        "Lok Sabha passes bill as Congress slams BJP over delimitation",
    ],
)
def test_noise_gate_keeps_exam_angles(title):
    # Other source-dependent relevance filters may still apply; the new gates must not.
    reason = news.pre_reject_article(dict(title=title, source="The Hindu"))[1]
    assert reason not in {"market_noise", "crime_blotter", "political_rhetoric"}


def row(i, source, title):
    return dict(source=source, link=f"https://example.com/{i}", title=title, date="2026-12-20")


def test_same_event_from_other_outlets_is_clustered_once():
    rows = [
        row(1, "BBC World", "Romania accuses Russia of attacking three cargo ships in Nato country's waters"),
        row(2, "Al Jazeera", "Romania says Russian drones hit three cargo ships in its waters"),
        row(3, "BBC World", "Romania says Russia attacked cargo ships again"),
        row(4, "NDTV", "RBI keeps repo rate unchanged at 5.5%"),
    ]
    primaries, merged = CL.cluster(rows)
    assert [r["link"] for r in primaries][0] == rows[0]["link"]
    assert [s["label"] for s in primaries[0]["_cluster"]] == ["Al Jazeera"]
    # A same-outlet follow-up is not corroboration.
    assert rows[2] not in merged and len(merged) == 1


def fake_gen(points, valid):
    gen = Mock(stats=Counter())
    gen.ask.side_effect = [dict(points=points), dict(valid=valid)]
    return gen


ARTICLE = dict(
    title="Council approves coastal fishing scheme",
    brief="The council approved a coastal fishing scheme.",
    what_happened="The council approved a scheme for coastal fishing families.",
    background="Fishing supports many coastal households.",
    topic="schemes",
    category="National",
    content="", why_it_matters="", exam_relevance="", key_facts=[], revision_points=[],
)
P1 = dict(kind="institution", en="The Department of Fisheries works under the Ministry of Fisheries, Animal Husbandry and Dairying.",
          hi="मत्स्य पालन विभाग मत्स्य पालन, पशुपालन और डेयरी मंत्रालय के अधीन काम करता है।")
P2 = dict(kind="constitution", en="Fisheries is listed as a State subject in Entry 21 of the State List in the Seventh Schedule.",
          hi="मत्स्य पालन सातवीं अनुसूची की राज्य सूची की प्रविष्टि 21 में राज्य का विषय है।")
P3 = dict(kind="geography", en="India has a coastline of about 7516 kilometres touching nine coastal states.",
          hi="भारत की तटरेखा लगभग 7516 किलोमीटर है जो नौ तटीय राज्यों को छूती है।")


def test_static_gk_keeps_only_audited_points():
    gen = fake_gen([P1, P2, P3], [True, True, False])
    gk = study.static_gk(gen, dict(ARTICLE))
    assert gk["en"] == [P1["en"], P2["en"]] and gk["hi"] == [P1["hi"], P2["hi"]]
    assert gen.stats["static_gk_audit_reject"] == 1
    study.validate_static_gk(gk)


def test_static_gk_needs_two_audited_points_and_valid_hindi():
    assert study.static_gk(fake_gen([P1, P2], [True, False]), dict(ARTICLE)) is None
    bad = dict(P2, hi="मत्स्य पालन राज्य सूची की प्रविष्टि 22 में है।")  # number changed
    gen = fake_gen([P1, bad], [True, True])
    assert study.static_gk(gen, dict(ARTICLE)) is None
    assert gen.ask.call_count == 1  # no audit call for fewer than two local passes


def test_static_gk_is_quiz_grounding():
    a = dict(ARTICLE, static_gk=dict(en=[P1["en"], P2["en"]], hi=[P1["hi"], P2["hi"]]))
    assert P2["en"] in edu.grounding(a)
    with pytest.raises(ValueError):
        study.validate_static_gk(dict(en=[P1["en"]], hi=[P1["hi"]]))


SOURCE = "The council approved a coastal fishing scheme worth 500 crore for Kerala and Tamil Nadu on Monday."
STATEMENT_Q = dict(
    exam_tags=["UPSC", "STATE_PSC"], difficulty="medium", question_type="statement", correct_option_index=0,
    source_evidence="The council approved a coastal fishing scheme worth 500 crore for Kerala and Tamil Nadu",
    localizations=dict(
        en=dict(
            question="Consider the following statements:\n1. The scheme is worth 500 crore for coastal fishing.\n"
                     "2. The scheme covers only Kerala and Karnataka states.\nWhich of the statements given above is/are correct?",
            options=["1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2"],
            explanation="Statement 1 is correct; statement 2 is wrong because Tamil Nadu is covered, not Karnataka.",
        ),
        hi=dict(
            question="निम्नलिखित कथनों पर विचार कीजिए:\n1. यह योजना तटीय मत्स्य पालन के लिए 500 करोड़ की है।\n"
                     "2. यह योजना केवल केरल और कर्नाटक राज्यों को कवर करती है।\nऊपर दिए गए कथनों में से कौन सा/से सही है/हैं?",
            options=["केवल 1", "केवल 2", "1 और 2 दोनों", "न तो 1 और न ही 2"],
            explanation="कथन 1 सही है; कथन 2 गलत है क्योंकि तमिलनाडु शामिल है, कर्नाटक नहीं।",
        ),
    ),
)


def test_statement_question_passes_without_verbatim_answer():
    assert edu.is_statement_question(STATEMENT_Q)
    assert len(edu.statement_parts(STATEMENT_Q["localizations"]["en"]["question"])) == 2
    edu.validate_question(copy.deepcopy(STATEMENT_Q), SOURCE)


def test_statement_question_format_is_enforced():
    q = copy.deepcopy(STATEMENT_Q)
    q["localizations"]["en"]["options"][0] = "Kerala only"
    q["localizations"]["hi"]["options"][0] = "केवल केरल"
    with pytest.raises(edu.ValidationError, match="statement option format"):
        edu.validate_question(q, SOURCE)
    q = copy.deepcopy(STATEMENT_Q)
    q["source_evidence"] = "The council approved a scheme for Goa beaches and ports"
    with pytest.raises(edu.ValidationError, match="unsupported evidence"):
        edu.validate_question(q, SOURCE)


def test_statement_stems_are_compared_without_boilerplate():
    other = copy.deepcopy(STATEMENT_Q)
    other["localizations"]["en"]["question"] = (
        "Consider the following statements:\n1. Ports in Goa gained new cargo berths this winter.\n"
        "2. The cargo berths were funded by a central grant.\nWhich of the statements given above is/are correct?"
    )
    from difflib import SequenceMatcher

    assert SequenceMatcher(None, edu.stem_key(STATEMENT_Q), edu.stem_key(other)).ratio() < 0.88


def test_failed_feeds_are_recorded(monkeypatch):
    monkeypatch.setattr(pub.time, "sleep", lambda s: None)
    crawl = Mock()
    crawl.get.side_effect = requests.ConnectionError("down")
    source = dict(name="Example", feed="https://example.com/rss", base_url="https://example.com",
                  fetch_mode="full_text", blocked=False)
    monkeypatch.setattr(pub.S, "blocked", lambda *a: False)
    failures = []
    assert list(pub.entries(crawl, source, set(), failures)) == []
    assert failures == [dict(source="Example", reason="ConnectionError", status=None)]


def test_scraper_run_summary_is_written_only_when_publishing():
    db = Mock()
    run = Mock(apply=True, failed_feeds=[dict(source="ESPN", reason="empty_feed", status=None)])
    run.report.data = dict(pending_review=2, stop_reason="article_limit", counts={"validated": 1},
                           issues={"short_body": 3}, raw=150, candidates=100, queue=90)
    gen = Mock(stats=Counter(model_calls=12, qwen_calls=4, reviewed=1))
    doc = reporting.save_run(db, run, gen, saved=1, target=5,
                             category_counts={"Science": 1}, source_counts={"NASA": 1})
    summary = db.collection.return_value.document.return_value.set.call_args.args[0]
    db.collection.assert_called_with("scraper_runs")
    assert doc and summary["articles_saved"] == 1 and summary["model_calls"] == 12
    assert summary["failed_feeds"][0]["source"] == "ESPN" and summary["category_counts"] == {"Science": 1}
    run.apply = False
    assert reporting.save_run(Mock(), run, gen, saved=0, target=5, category_counts={}, source_counts={}) is None


def test_build_records_exam_score_and_target_exams():
    from datetime import datetime

    edit = dict(title="T", story_title="S", brief="b", what_happened="w", background="g",
                why_it_matters="m", exam_relevance="e", paragraphs=["p"],
                evidence=[dict(fact="f", source=0)], revision=[dict(question="q?", answer="a")])
    r = dict(id="x", source="NASA", link="https://example.com", datetime=datetime(2026, 12, 20))
    a = study.build(r, edit, [], 84, "science")
    assert a["exam_score"] == 8 and a["target_exams"] == ["UPSC", "SSC_CGL", "RAILWAYS"]


@pytest.mark.parametrize(
    "en,hi,ok",
    [
        ("Liquid Oxygen Flight Demonstration", "लिक्विड ऑक्सीजन फ्लाइट डेमोंस्ट्रेशन", True),
        ("Cryogenic Fluid Management", "क्रायोजेनिक फ्लूइड मैनेजमेंट", True),
        ("New Zealand", "न्यूज़ीलैंड", True),
        ("Sri Lanka", "श्रीलंका", True),
        ("Rajnath Singh", "राजनाथ सिंह", True),
        ("Rajnath Singh", "अमित शाह", False),
        ("Asha Rao", "अमित कुमार", False),
    ],
)
def test_hindi_spellings_of_english_names_match(en, hi, ok):
    from acenews import facts as F

    assert F.translated_name(en, hi) is ok


def test_quiz_name_spelling_is_soft_but_article_name_is_strict(capsys):
    from acenews import precision as L

    en = "Asha Rao led the mission."
    hi = "अमित कुमार ने मिशन का नेतृत्व किया।"
    with pytest.raises(edu.ValidationError):
        L.parallel(en, hi, ["Asha Rao"])
    L.parallel(en, hi, ["Asha Rao"], strict_names=False)
    assert "HINDI NAME soft" in capsys.readouterr().out


EVIDENCE_SOURCE = (
    "The council approved a coastal fishing scheme worth 500 crore for Kerala and Tamil Nadu on Monday. "
    "Officials said the money will buy cold storage units for small harbours."
)


def test_paraphrased_evidence_is_anchored_to_the_real_sentence():
    quote = "The council approved coastal fishing scheme worth 500 crore for Kerala and Tamil Nadu"
    anchored = edu.anchor_evidence(quote, EVIDENCE_SOURCE)
    assert anchored.startswith("The council approved a coastal fishing scheme worth 500 crore")
    from acenews import facts as F

    assert F.contains(anchored, EVIDENCE_SOURCE)


@pytest.mark.parametrize(
    "quote",
    [
        "The council approved a coastal fishing scheme worth 700 crore for Kerala",  # number changed
        "The ministry rejected a plan to close ports in Goa and Odisha last year",  # invented
    ],
)
def test_invented_or_changed_evidence_still_fails(quote):
    assert edu.anchor_evidence(quote, EVIDENCE_SOURCE) is None


def test_question_stores_verbatim_evidence_after_anchoring():
    q = copy.deepcopy(STATEMENT_Q)
    q["source_evidence"] = "The council approved coastal fishing scheme worth 500 crore for Kerala and Tamil Nadu"
    edu.validate_question(q, SOURCE)
    assert q["source_evidence"] in SOURCE


def test_topic_follows_the_feed_section_and_main_subject():
    from acenews import editor as E

    text = ("Honeybee seminal fluid contains natural chemical defenses against parasites. "
            "Scientists found biological compounds; bees are economically important pollinators.")
    assert E.score(text, "Science")[1] == "science"
    assert E.score(text, "")[1] == "science"
    assert E.score("RBI keeps repo rate unchanged as inflation eases", "")[1] == "economy"


def test_statement_evidence_joined_from_two_passages_is_anchored():
    q = copy.deepcopy(STATEMENT_Q)
    q["source_evidence"] = ("The council approved a coastal fishing scheme worth 500 crore for Kerala ... "
                            "the money will buy cold storage units for small harbours")
    edu.validate_question(q, EVIDENCE_SOURCE)
    assert q["source_evidence"] in EVIDENCE_SOURCE
    q = copy.deepcopy(STATEMENT_Q)
    q["source_evidence"] = ("The council approved a coastal fishing scheme worth 500 crore for Kerala ... "
                            "the ministry closed every port in Goa last year")
    with pytest.raises(edu.ValidationError, match="unsupported evidence"):
        edu.validate_question(q, EVIDENCE_SOURCE)


def test_translated_place_and_office_names_are_soft_but_people_stay_strict(capsys):
    from acenews import precision as L

    L.parallel("The Pacific Ocean is warming.", "प्रशांत महासागर गर्म हो रहा है।", ["Pacific Ocean"])
    L.parallel("Technology Readiness Levels rose.", "प्रौद्योगिकी तत्परता स्तर बढ़े।", ["Technology Readiness Levels"])
    assert "HINDI NAME soft" in capsys.readouterr().out
    with pytest.raises(edu.ValidationError):
        L.parallel("Asha Rao led the mission.", "अमित कुमार ने मिशन का नेतृत्व किया।", ["Asha Rao"])


def test_title_case_keeps_acronyms_and_apostrophes():
    from acenews import editor as E

    assert (E.title_case("malaysia's coalition quits anwar government")
            == "Malaysia's Coalition Quits Anwar Government")
    assert E.title_case("ISRO tests low-cost engine for iPhone-sized satellites") == (
        "ISRO Tests Low-Cost Engine for iPhone-sized Satellites")


def test_exam_institutions_skip_low_relevance_but_who_word_does_not():
    assert not news.pre_reject_article(dict(title="ICMR study flags antibiotic resistance", source="ThePrint"))[0]
    assert news.pre_reject_article(dict(title="Who will win the toss today", source="ThePrint")) == (
        True, "low_exam_relevance")


def test_spelled_out_year_matches_digits():
    from acenews import facts as F

    assert not F.unsupported("In two thousand twenty-two output rose.", "Output rose in 2022.")
    assert F.unsupported("Output rose in 2023.", "Output rose in 2022.")
    assert not F.unsupported("Two thousand workers marched.", "2,000 workers marched.")


def test_thin_report_is_rescued_by_a_fuller_same_event_report(monkeypatch, capsys):
    import sys

    sys.path.insert(0, "tests")
    from test_bottlenecks import ROW, eligible_run

    r = eligible_run()
    sibling = dict(ROW, id="sib", source="ThePrint", link="https://theprint.in/x")
    thin = dict(ROW, id="thin", _siblings=[sibling],
                _cluster=[dict(label="ThePrint", url=sibling["link"], date="")])
    texts = {ROW["link"]: "short", sibling["link"]: "full report"}
    monkeypatch.setattr(pub, "evidence", lambda crawl, row, blocks: texts[row["link"]])

    def score(row, text):
        if text == "short":
            raise ValueError("thin_source")
        return 80, "polity"

    monkeypatch.setattr(study, "reader_score", score)
    [out] = list(r.eligible([thin]))
    assert out["link"] == sibling["link"] and out["_prepared_text"] == "full report"
    assert [c["url"] for c in out["_cluster"]] == [ROW["link"]] and "_siblings" not in out
    assert "THIN SOURCE RESCUED" in capsys.readouterr().out
    # Without a same-event sibling a thin report is still dropped.
    assert not list(eligible_run().eligible([dict(ROW, id="alone")]))


@pytest.mark.parametrize("title", [
    "NSE shares drop after a 9-day rally as lock-in period ends",
    "LCC Projects stock rallies after new contract wins",
    "Adani Ports shares jump 5% on Q3 results",
])
def test_single_stock_moves_are_market_noise(title):
    assert news.pre_reject_article(dict(title=title, source="Hindustan Times")) == (True, "market_noise")


def test_unsafe_or_copied_questions_are_dropped_one_by_one(monkeypatch):
    qs = [dict(localizations=dict(en=dict(question=f"q{i}")), question_id=f"q{i:02}") for i in range(1, 6)]
    monkeypatch.setattr(study.E, "strings", lambda q: [q["localizations"]["en"]["question"]])
    monkeypatch.setattr(study.E, "safe", lambda s: s != "q2")
    monkeypatch.setattr(study.Q, "overlap", lambda d, g, l: (d["questions"][0]["en"]["question"] == "q4", None))
    kept = study.clean_questions(qs, None, ())
    assert [q["localizations"]["en"]["question"] for q in kept] == ["q1", "q3", "q5"]
    assert [q["question_id"] for q in kept] == ["q01", "q02", "q03"]
    monkeypatch.setattr(study.E, "safe", lambda s: s in {"q1", "q3"})
    with pytest.raises(edu.ValidationError, match="unsafe_quiz_text"):
        study.clean_questions(qs, None, ())


def test_fallback_quiz_uses_only_verified_facts():
    a = dict(ARTICLE, key_facts=["The council approved the scheme on Monday"],
             static_gk=dict(en=[P1["en"], P2["en"]], hi=[P1["hi"], P2["hi"]]))
    assert edu.focused(a) == ["The council approved the scheme on Monday", P1["en"], P2["en"]]


def test_queue_gives_national_more_turns_than_sports(monkeypatch):
    monkeypatch.setattr(news, "pre_reject_article", lambda a: (False, ""))
    cats = {"n": "National", "s": "Sports", "e": "Economy"}
    monkeypatch.setattr(news, "categorize_article", lambda t, s, src: cats[t[0]])
    monkeypatch.setattr(news, "exam_relevance_score", lambda *a: 50)
    rows = [dict(title=f"{k}{i}", source="X", link=f"https://x/{k}{i}") for k in "nse" for i in range(6)]
    queue = news.build_balanced_processing_queue(rows)
    first_round = [r["_predicted_category"] for r in queue[:6]]
    assert first_round.count("National") == 3 and first_round.count("Sports") == 1


def test_sports_feeds_are_categorized_as_sports():
    for source in ("BBC Sport", "Indian Express Sports", "Hindustan Times Sports"):
        assert news.categorize_article("India beat Australia in third ODI at Perth", "", source) == "Sports"
