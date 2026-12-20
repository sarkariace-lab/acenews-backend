"""Regressions for the zero-publication run: per-article budget, Qwen timeouts,
repair headroom and the subscription streak."""

import time
from collections import Counter
from unittest.mock import Mock

import pytest
import requests

from acenews import budget, fetch, history, models, publication as pub, study
from acenews.reporting import Report
from test_acebrain import ROW


def eligible_run():
    r = pub.Run.__new__(pub.Run)
    r.gen = Mock(remaining=50)
    r.gen.expired.return_value = False
    r.blocks = r.seen = set()
    r.crawl = Mock()
    r.history = history.History(Mock(), False)
    r.report = Report(False)
    return r


def rows(n):
    return [dict(ROW, id=str(i), link=ROW["link"] + str(i)) for i in range(n)]


def test_subscription_streak_probes_instead_of_dropping_source(monkeypatch):
    r = eligible_run()
    monkeypatch.setattr(
        pub, "evidence", Mock(side_effect=fetch.Restricted("subscription"))
    )
    assert not list(r.eligible(rows(8)))
    # Three paywalls open the streak; the 4th deferred row is fetched again.
    assert pub.evidence.call_count == 4


def test_accessible_probe_reopens_source(monkeypatch):
    r = eligible_run()
    calls = iter([fetch.Restricted("subscription")] * 3)

    def evidence(*_):
        exc = next(calls, None)
        if exc:
            raise exc
        return "readable report"

    monkeypatch.setattr(pub, "evidence", evidence)
    monkeypatch.setattr(study, "reader_score", lambda row, text: (80, "polity"))
    passed = list(r.eligible(rows(10)))
    # Row 6 is the first probe; once it reads, the streak resets and the rest flow.
    assert [row["id"] for row in passed] == ["6", "7", "8", "9"]
    assert r.history.streak[ROW["source"]] == 0


def test_qwen_timeout_is_article_timeout_not_network(monkeypatch):
    session = Mock()
    session.post.side_effect = requests.ReadTimeout("slow cpu")
    proc = Mock()
    proc.poll.return_value = None
    monkeypatch.setattr(models, "cpu_writer", lambda: (proc, session, "http://q"))
    with budget.article(time.monotonic() + 300):
        with pytest.raises(budget.Exhausted, match="article_timeout"):
            models.cpu_generate("p", "{}", 10, True)


def test_edit_repairs_stop_with_calls_left_for_audit(monkeypatch):
    gen = Mock(remaining=100, stats=Counter())
    gen.expired.return_value = False
    output = {k: "x" for k in study.SCHEMA["properties"]}

    def ask(*_):
        budget.reserve()  # request_gemini_with_fallback reserves every attempt
        return output

    gen.ask.side_effect = ask
    monkeypatch.setattr(study.precision, "restore", lambda edit, plan, refs: edit)
    monkeypatch.setattr(study.precision, "omissions", lambda plan, draft: [])
    monkeypatch.setattr(study.Q, "clean_fields", lambda edit: edit)
    monkeypatch.setattr(study.repairs, "auto_fix", lambda *a: None)
    monkeypatch.setattr(
        study, "build", lambda *a: dict(content="body words", brief="brief")
    )
    monkeypatch.setattr(
        study,
        "english_problems",
        lambda *a: iter([("content", "short_body", "longer")]),
    )
    plan = dict(context_source=0, primary_words=400)
    with budget.article(time.monotonic() + 300):
        budget.current.get().calls = budget.ARTICLE_CALLS - 3
        with pytest.raises(study.DraftRejected):
            study.edit_article(
                gen, dict(title="t"), "draft", [{}], None, 80, "polity", None, [], plan
            )
    # The first edit runs; the repair is skipped so the audit keeps its calls.
    assert gen.ask.call_count == 1
    assert gen.stats["repair_budget_stop"] == 1


def test_ordinary_hindi_words_are_not_boilerplate():
    from acenews import quality as Q

    assert not Q.offending("अदालत में मामला लंबित है।")
    assert not Q.offending("भारत की नाटो सदस्यता पर चर्चा हुई।")
    assert Q.offending("अनुवाद लंबित")
    assert Q.offending("Translation pending")


def test_hindi_may_read_or_spell_acronyms():
    import education as edu
    from acenews import precision as L

    for hi in ("नासा ने 3 मिशन भेजे।", "NASA ने 3 मिशन भेजे।"):
        edu.validate_pair("NASA sent 3 missions.", hi, "brief")
    edu.validate_pair("The BBC reported it.", "बीबीसी ने यह बताया।", "brief")
    L.parallel("NASA and NASA staff", "नासा कर्मचारी", [])
    with pytest.raises(edu.ValidationError):
        edu.validate_pair("The BBC reported it.", "समाचार ने यह बताया।", "brief")


def test_translated_institution_is_soft_but_swapped_person_is_hard():
    import education as edu
    from acenews import precision as L

    en = "The Government of National Unity met Asha Rao."
    L.parallel(en, "राष्ट्रीय एकता सरकार ने Asha Rao से भेंट की।",
               ["Government of National Unity", "Asha Rao"])
    with pytest.raises(edu.ValidationError):
        L.parallel(en, "राष्ट्रीय एकता सरकार ने अमित कुमार से भेंट की।",
                   ["Government of National Unity", "Asha Rao"])


def test_key_facts_and_evidence_skip_overlap():
    from acenews import editor as E, quality as Q

    material = ("The ministry approved a scheme worth 500 crore for coastal "
                "fishing villages in Kerala and Tamil Nadu on Monday evening.")
    guard = E.Guard("Scheme", material)
    restated = "The ministry approved a scheme worth 500 crore for coastal fishing villages."
    hard, _ = Q.overlap({"key_facts": [restated]}, guard, [])
    assert "key_facts" not in hard
    hard, _ = Q.overlap({"key_facts": [material], "evidence": [material]}, guard, [])
    assert not hard
    hard, _ = Q.overlap({"content": material}, guard, [])
    assert "content" in hard


def test_only_fields_over_their_own_limit_are_flagged():
    from acenews import config as C, editor as E, quality as Q

    material = " ".join(f"word{i}" for i in range(200))
    guard = E.Guard("Run", material)
    unique = " ".join(f"fresh{i}" for i in range(100))
    # content shares ~20% of its runs: over 0.15 overall, under the 0.25 body limit
    shared = " ".join(f"word{i}" for i in range(27))
    content = shared + " " + unique
    hard, ratio = Q.overlap({"content": content}, guard, [])
    assert ratio > C.OVERLAP and C.CONTENT_OVERLAP == 0.25 and not hard
    hard, _ = Q.overlap({"content": content, "brief": shared}, guard, [])
    assert set(hard) == {"brief"}


@pytest.mark.parametrize(
    "en,hi,ok",
    [
        ("There are 3 reasons.", "इसके तीन कारण हैं।", True),
        ("There are 3 reasons.", "इसके ३ कारण हैं।", True),
        ("There are three reasons.", "इसके 3 कारण हैं।", True),
        ("It sent 5 missions.", "इसने पाँच मिशन भेजे।", True),
        ("There are 3 reasons.", "इसके चार कारण हैं।", False),
        ("There are 3 reasons.", "इसके कारण हैं।", False),
        ("It cost Rs 92 crore.", "इसकी लागत 93 करोड़ रुपये थी।", False),
    ],
)
def test_hindi_number_words_and_digits_are_equivalent(en, hi, ok):
    from acenews import facts as F

    assert F.parallel(en, hi) is ok


def test_body_minimum_is_100_words():
    from acenews import config as C

    assert C.MIN_BODY_WORDS == 100


def test_unresolvable_value_markers_are_dropped_but_fake_names_stay():
    from acenews import precision, quality as Q

    refs = [dict(text="NIFTY closed lower at 5 points.")]
    plan = dict(required=[], names=["NIFTY"], numbers=["5"], dates=[], context_source=0)
    out = precision.restore("[[D0]] fell [[D9]] today [[CONTEXT]].", plan, refs)
    assert out == "NIFTY fell today." and not Q.offending(out)
    assert Q.offending(precision.restore("[[FAKE]] rose.", plan, refs))


def test_facts_and_revision_may_recall_the_body_but_sections_may_not_repeat():
    en = {
        "title": "t", "brief": " ".join(["word"] * 45) + ".",
        "content": "\n\n".join([" ".join(f"p{j}w{i}" for i in range(40)) + "." for j in range(4)]),
        "what_happened": "The council approved the new coastal fishing scheme on Monday for three states.",
        "background": "The council approved the new coastal fishing scheme on Monday for three states.",
        "why_it_matters": " ".join(f"m{i}" for i in range(25)) + ".",
        "exam_relevance": " ".join(f"e{i}" for i in range(30)) + ".",
        "key_facts": ["The council approved the new coastal fishing scheme on Monday for three states.",
                      "Fact two is entirely different here today.", "Fact three covers another detail now."],
        "revision_points": ["What did the council approve? → The council approved the new coastal fishing scheme on Monday for three states.",
                            "Why is it new? → It replaces older rules in the region.", "Who benefits? → Fishing families gain new support."],
    }
    found = {(f, c) for f, c, _ in study.section_problems(en)}
    assert ("background", "duplicate_section") in found
    assert ("key_facts", "duplicate_section") not in found
    assert ("revision_points", "duplicate_section") not in found


def test_source_names_do_not_count_as_copied_prose():
    from acenews import editor as E, quality as Q

    name = "Space Technology Early Stage Innovations Smallsat Technology Partnerships Program"
    guard = E.Guard("Award", f"{name} picked eleven teams this year after a long review.")
    hard, _ = Q.overlap({"content": f"Students should know that the {name} funds small spacecraft research."}, guard, [])
    assert not hard
