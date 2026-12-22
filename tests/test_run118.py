"""Run 118 regressions. Source bodies and Firestore credentials stay out of git."""

import json
import time
from copy import deepcopy
from unittest.mock import Mock
import pytest
import current_affairs as news
import education as edu
from acenews import (
    budget,
    editor,
    facts as F,
    fetch,
    history,
    precision,
    publication as pub,
    quality,
    repairs,
    study,
)
from acenews.reporting import Report
from test_acebrain import run, ROW
from test_education import fixture


@pytest.mark.parametrize(
    "forms",
    [
        ("3 billion", "3bn", "3,000,000,000", "three billion", "300 crore"),
        ("$3 billion", "US$3bn", "3 billion dollars", "USD 3 billion"),
        (
            "₹92 cr",
            "Rs 92 crore",
            "92 crore rupees",
            "Rs. 92 crore",
            "INR 92,00,00,000",
            "९२ करोड़ रुपये",
        ),
        ("three weeks", "3 weeks", "3-week", "तीन सप्ताह"),
        ("46%", "46 per cent", "46 percent", "46pc", "४६ प्रतिशत"),
        ("25500", "25,500", "25.5k"),
        (
            "25,000-26,100",
            "25,000 to 26,100",
            "25,000–26,100",
            "between 25,000 and 26,100",
        ),
        ("150–200 bps", "150 to 200 basis points"),
        (
            "4 December",
            "December 4",
            "4th Dec",
            "Dec. 4, 2025",
            "2025-12-04",
            "४ दिसंबर २०२५",
        ),
        ("9 months", "9-month", "९ महीने", "नौ महीने", "nine months"),
        ("614-km", "614 kilometres", "614 kilometers"),
        ("one hundred twenty-five million", "125mn", "125,000,000"),
        ("$47K", "47,000 dollars"),
        ("one trillion", "1tn", "1000 billion"),
        ("1 lakh crore", "1000000000000"),
    ],
)
def test_same_value(forms):
    assert F.spans(forms[0])
    for a in forms:
        for b in forms:
            assert not F.unsupported(a, b), (a, b)
            assert F.parallel(a, b), (a, b)


@pytest.mark.parametrize(
    "before,after",
    [
        ("9 months", "3 months"),
        ("9 months plus 3 teams", "3 months"),
        ("46%", "64%"),
        ("2013", "2023"),
        ("€1", "$1"),
        ("150-200 bps", "60%"),
        ("₹92 cr", "₹92 lakh"),
        ("125 kilometres", "125 weeks"),
        ("150 bps", "150%"),
        ("$1.5 billion", "€1.5 billion"),
        ("4 Dec 2025", "4 Dec 2026"),
        ("4 Dec 2025", "5 December"),
        ("614-km", "614"),
        ("9 weeks", "9 months"),
        ("3 months", "-3 months"),
        ("3 months", "3 days"),
        ("11-13%", "11–14%"),
        ("First 25,000. Then 26,100.", "25,000 to 26,100"),
        ("1 lakh crore", "1 lakh"),
    ],
)
def test_changed_value_rejected(before, after):
    assert F.unsupported(after, before), (before, after)


@pytest.mark.parametrize(
    "original,variant",
    [
        ("NIFTY", "Nifty"),
        ("Coast Guard", "Coast guard"),
        ("Southern Command", "southern command"),
        ("US Southern Command", "Southern Command"),
        ("Hyderabad-based", "Hyderabad based"),
        ("Liquid Oxygen Flight Demonstration", "liquid oxygen flight demonstration"),
        ("India’s", "India"),
        ("O’Connor", "O'Connor"),
    ],
)
def test_names(original, variant):
    assert F.named(original, variant)


@pytest.mark.parametrize(
    "page,noise",
    [
        (
            "By Eshita Gain\nEconomic Times Digital\nThe medicine costs Rs 50.\n(Disclaimer: Companies Act Section 77, 2013.)",
            "77",
        ),
        (
            "Milan Vaishnav, CMT\nThe medicine costs Rs 50.\nImportant Note: SEBI-registered Research Analyst.\nNifty stuck at 27,100.",
            "Milan",
        ),
        (
            "The medicine costs Rs 50.\nTimeline\nRomania on Friday 4 December\n€1\n£1\n$1",
            "December",
        ),
        (
            "Share\nSave\nThe medicine costs Rs 50.\nAlso read | A separate US event\nRelated links\n253 incidents.",
            "253",
        ),
    ],
)
def test_clean_before_planning(page, noise):
    text = editor.clean(page)
    assert "Rs 50" in text and noise not in text
    plan = F.freeze("", text)
    assert plan["required"] == ["Rs 50"] and not plan["names"]


def test_access_checked_before_stripping():
    with pytest.raises(fetch.Restricted):
        fetch.page_text(
            "<article><aside>Subscribe to continue</aside><p>News.</p></article>"
        )


def test_frozen_limits_coverage_and_generic_terms():
    plan = F.freeze(
        "NIFTY records 46% change",
        "Saturday. Americans. Ecuadorian. Type. Important. Democratic. Indian. Trinidadian. Infrastructure. Santa.",
    )
    assert plan["required"] == ["46%"] and not plan["names"]
    plan = F.freeze(
        "Coast Guard",
        "The amount was 1,200 and 23 months. On 4 Dec it fell 5%. 7 days and 8 months, 9 years and 11 weeks.",
    )
    assert len(plan["required"]) + len(plan["names"]) <= 8
    assert not F.missing(
        ["25,000–26,100"], "The floor is 25,000 and ceiling is 26,100."
    )
    assert F.missing(["25,000–26,100"], "First 25,000. Then 26,100.")
    assert not F.unsupported("three facts", "")


def test_warning_for_omitted_currency_and_missing_name(capsys):
    _, a, _ = run()
    en = edu.english(a)
    refs = [
        dict(ref, text=" ".join(editor.strings(en)) + " Rs 92 crore.")
        for ref in a["evidence_sources"]
    ]
    a["background"] += " The fund had 92 crore."
    plan = dict(
        required=["Rs 92 crore", "79", "84"],
        context_source=1,
        context_detail="sampling",
        names=["Coast Guard"],
        numbers=[],
        dates=[],
        primary_words=400,
    )
    issues = list(study.english_problems(a, refs, editor.Guard("", ""), plan))
    assert not any(k in ("missing_literals", "unsupported_value") for _, k, _ in issues)
    assert all(
        any(w.startswith(x) for w in a["_quality_warnings"])
        for x in ("currency_omitted", "name_soft", "missing_required")
    )
    assert "decision=soft" in capsys.readouterr().out


def test_auto_fix_revalidates_and_never_flips_currency(capsys):
    edit = dict(brief="The satellite test ran for 3 months. The award was $1.")
    refs = [dict(text="The satellite test lasted nine months. A grant was €1.")]
    repairs.auto_fix(edit, refs, dict(context_source=0))
    assert "nine months" in edit["brief"] and "$1" in edit["brief"]
    assert F.unsupported(edit["brief"], refs[0]["text"]) == ["$1"]
    assert "AUTO_FIX" in capsys.readouterr().out


def test_leaked_marker_requires_source_and_boilerplate_removed():
    refs = [dict(text="NIFTY closed lower.")]
    plan = dict(required=[], names=["NIFTY"], numbers=[], dates=[], context_source=0)
    assert (
        precision.restore("[[NIFTY]] closed lower.", plan, refs)
        == "NIFTY closed lower."
    )
    assert quality.offending(precision.restore("[[FAKE]]", plan, refs))
    assert (
        quality.clean_fields(
            "Trade fell. Readers must invest. Investors must act. It highlights the gap."
        )
        == "Trade fell."
    )


@pytest.mark.parametrize(
    "title",
    [
        "Mehul Choksi declared FEO: Court flags refusal to return despite air ambulance offer",
        "Deficient monsoon and depleted water reserves hit rabi sowing",
        "5 held in Leh for Himalayan ibex poaching",
        "Wholesale price index shows a drop in inflation",
        "New antiviral treatment receives national approval",
        "SEBI announces Offer for Sale rules for companies",
        "RBI policy affects stocks to buy today",
        "Government reviews the entertainment sector policy",
    ],
)
def test_prefilter_keeps_exam_coverage(title):
    assert not news.pre_reject_article(dict(title=title, source=""))[0]


def test_boundaries_and_market_noise():
    for s, term in [
        ("antiviral", "viral"),
        ("wholesale", "sale"),
        ("impact", "act"),
        ("fact", "act"),
        ("billion", "bill"),
    ]:
        assert not news.has_term(s, term)
    assert news.has_term("two tiger reserves", "tiger reserve")
    assert news.pre_reject_article(
        dict(title="Stocks to buy for a profit tomorrow")
    ) == (True, "market_noise")


def test_hindi_translation_and_acronyms():
    edu.validate_pair("India chose Earth", "भारत ने पृथ्वी चुनी", "answer")
    edu.validate_pair(
        "NASA tests for 9 months", "NASA ने नौ महीने परीक्षण किया", "answer"
    )
    assert not edu.protected_acronyms("NOT TRUE FALSE AND THE ONLY EXCEPT OR IT")
    for hi in ("भारत में ९ महीने", "भारत में NASA", "भारत में NASA ८ महीने"):
        with pytest.raises(edu.ValidationError):
            edu.validate_pair("NASA in India for 9 months", hi, "answer")
    precision.parallel("Coast Guard", "तटरक्षक", ["Coast Guard"])


def test_quiz_evidence():
    assert F.contains("Rs 92 crore", "The award totalled ₹92 cr.")
    assert F.contains("India's “response”", "India’s response")
    assert not F.contains("46%", "146%")
    assert not F.contains("$1", "€1")


def test_pending_edition(monkeypatch):
    monkeypatch.delenv("ACENEWS_REQUIRE_QUIZ", raising=False)
    _, article, _ = run(quiz=False)
    assert article["status"] == "published" and not article["has_quiz"]
    assert (
        article["quiz_status"] == "pending"
        and article["quiz_error"] == "insufficient_source"
    )
    assert article["quiz"] is None
    study.validate_edition([dict(article, _quality_pass=True)])
    for corrupt in [
        dict(quiz_error=None),
        dict(quiz_status="ready"),
        dict(quiz=[{}]),
        dict(quiz_question_count=5),
        dict(quiz_content_hash="stale"),
    ]:
        with pytest.raises(ValueError):
            study.validate_saved(dict(article, **corrupt))
    monkeypatch.setenv("ACENEWS_REQUIRE_QUIZ", "1")
    with pytest.raises(ValueError):
        study.validate_saved(article)


def test_eight_candidates_one_audit():
    a, _, qs = fixture()
    g = edu.Generator(None)
    g.ask = Mock(
        side_effect=[
            dict(status="ready", questions=[{}, *deepcopy(qs), *qs[:2]]),
            dict(valid=[True] * 5),
        ]
    )
    valid = g.quiz(a)
    assert len(valid) == 5 and g.ask.call_count == 2
    assert "8 DISTINCT" in g.ask.call_args_list[0].args[0]
    assert len(g.ask.call_args.args[1]["questions"]) == 5


def test_history_and_subscription_streak(monkeypatch):
    r = pub.Run.__new__(pub.Run)
    r.gen = Mock(remaining=12)
    r.gen.expired.return_value = False
    r.blocks = r.seen = set()
    r.crawl = Mock()
    r.history = history.History(Mock(), False)
    r.report = Report(False)
    monkeypatch.setattr(
        pub, "evidence", Mock(side_effect=fetch.Restricted("subscription"))
    )
    assert not list(
        r.eligible([dict(ROW, id=str(i), link=ROW["link"] + str(i)) for i in range(6)])
    )
    assert pub.evidence.call_count == 6
    assert not r.history.db.mock_calls
    assert history.skip(dict(reason="subscription", code_version="older"))
    # A better page reader or check may accept these after an update.
    assert not history.skip(dict(reason="thin_source", code_version="older"))
    assert not history.skip(dict(reason="unsupported_value", code_version="older"))
    assert history.refuses({"attempts": 60, "preflight_failures": 60})
    assert not history.refuses({"attempts": 60, "preflight_failures": 50})
    assert not history.refuses({"attempts": 5, "preflight_failures": 5})
    assert not r.gen.ask.called


def test_retry_tail_is_bounded():
    r = pub.Run.__new__(pub.Run)
    r.seen = {ROW["id"]}
    r.retry = []
    r.report = Report(False)
    r.unavailable(dict(ROW, _metrics={}))
    assert len(r.retry) == 1 and not r.seen
    r.unavailable(r.retry[0])
    assert len(r.retry) == 1


def test_model_deadline_and_call_limit():
    with budget.article(time.monotonic() + 500):
        assert budget.timeout() == 100
        for _ in range(budget.ARTICLE_CALLS):
            budget.reserve()
        assert budget.left() == 0
        with pytest.raises(budget.Exhausted):
            budget.reserve()
    with budget.article(time.monotonic() - 1):
        with pytest.raises(budget.Exhausted):
            budget.reserve()


def test_feed_retry_status_and_robots(monkeypatch, capsys):
    monkeypatch.setattr(pub.time, "sleep", Mock())
    crawl = Mock()
    s = pub.registry()["NASA"]
    crawl.get.side_effect = fetch.FetchFailure("source_unavailable", 503)
    assert list(pub.entries(crawl, s, set())) == []
    assert crawl.get.call_count == 3 and pub.time.sleep.call_count == 2
    assert "503" in capsys.readouterr().out
    crawl.get.side_effect = ValueError("robots_denied")
    assert not list(pub.entries(crawl, s, set()))
    assert crawl.get.call_count == 4


def test_backfill_ready_atomic_stale_and_blocked(monkeypatch):
    from acenews import quiz_backfill as q

    monkeypatch.delenv("ACENEWS_REQUIRE_QUIZ", raising=False)
    _, pending, _ = run(quiz=False)
    _, ready, _ = run()
    quiz = deepcopy(ready["quiz"])
    for item in quiz:
        en, hi = [item["localizations"][k] for k in ("en", "hi")]
        hi["explanation"] = "स्रोत इसकी पुष्टि करता है।"
    update = q.ready_update(pending, quiz)
    assert update["has_quiz"] and update["quiz_status"] == "ready"
    assert study.validate_saved(dict(pending, **update))
    tx, db, snap = Mock(), Mock(), Mock()
    now = snap.reference.get.return_value
    now.to_dict.return_value = pending
    now.update_time = 2
    snap.update_time = 1
    assert not q.write_quiz(tx, db, snap, update)
    snap.update_time = 2
    blocked = db.collection.return_value.document.return_value.get.return_value
    blocked.exists = True
    assert not q.write_quiz(tx, db, snap, update)
    assert not tx.mock_calls
    blocked.exists = False
    assert q.write_quiz(tx, db, snap, update)
    assert tx.set.call_count == 5 and tx.update.call_count == 1
    assert "content" not in tx.update.call_args.args[1]


def test_schedule_zero_reports_error(monkeypatch, capsys, tmp_path):
    from acenews import storage

    for key in ("ACENEWS_PUBLISH", "ACENEWS_FAIL_ON_ZERO"):
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    path = tmp_path / "out.json"
    monkeypatch.setenv("ACENEWS_REPORT", str(path))
    monkeypatch.setattr(news, "GEMINI_API_KEY", "fixture")
    db = Mock()
    db.collection.return_value.where.return_value.limit.return_value.stream.return_value = (
        []
    )
    monkeypatch.setattr(news, "initialize_firebase", lambda: db)
    monkeypatch.setattr(news.time, "sleep", lambda t: None)
    monkeypatch.setattr(storage, "blocklist", lambda db: set())
    monkeypatch.setattr(storage, "prior_articles", lambda db: {})
    monkeypatch.setattr(pub.Run, "feeds", lambda *_: [])
    with pytest.raises(RuntimeError, match="Zero articles accepted"):
        news.main()
    assert "::error::" in capsys.readouterr().out
    assert json.loads(path.read_text())["accepted"] == 0


def test_no_preview_writes(monkeypatch):
    from acenews import quiz_backfill

    monkeypatch.delenv("ACENEWS_PUBLISH", raising=False)
    db = Mock()
    assert quiz_backfill.backfill(db, Mock()) == 0
    pub.commit_selected(db, [])
    assert not db.mock_calls


def test_transport_counts_timeouts_and_hides_errors(monkeypatch, capsys):
    import requests

    monkeypatch.setattr(news, "GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(
        news, "get_enabled_gemini_models", lambda: ["model1", "model2", "model3"]
    )
    monkeypatch.setattr(news, "GEMINI_CIRCUIT_STATE", {})
    monkeypatch.setattr(news, "should_skip_gemini_model", lambda name: False)
    monkeypatch.setattr(news, "mark_gemini_capacity_failure", lambda name: None)
    monkeypatch.setattr(news, "_busy_seconds", 0)
    monkeypatch.setattr(budget, "wait", lambda t: None)
    post = Mock(side_effect=requests.ReadTimeout("sensitive_request_data"))
    monkeypatch.setattr(news.requests, "post", post)
    with budget.article(time.monotonic() + 300):
        # Every model and retry is tried, but the request costs one article call.
        assert news.request_gemini_with_fallback({}) == (None, None)
        assert budget.current.get().calls == 1
    rounds = 1 + len(news.GEMINI_BUSY_PAUSES)
    assert post.call_count == 9 * rounds and post.call_args.kwargs["timeout"] == 100
    assert "sensitive_request_data" not in capsys.readouterr().out
    # The per-article call cap still applies to each new request.
    monkeypatch.setattr(budget, "ARTICLE_CALLS", 1)
    with budget.article(time.monotonic() + 300):
        news.request_gemini_with_fallback({})
        with pytest.raises(budget.Exhausted):
            news.request_gemini_with_fallback({})
    # And the article deadline still stops retries.
    post.reset_mock()
    with budget.article(time.monotonic() - 1):
        with pytest.raises(budget.Exhausted):
            news.request_gemini_with_fallback({})
    assert not post.called


def test_budget_stops_save_pending_after_editor(monkeypatch):
    monkeypatch.setattr(
        study, "translate", Mock(side_effect=budget.Exhausted("article_timeout"))
    )
    g, held, private = run()
    assert held["status"] == "held" and private["pending"]["issues"] == [
        "article_timeout"
    ]
    assert not g.quiz.called


def test_saved_replay_exports_when_available():
    import os
    from pathlib import Path
    import replay_pending

    root = os.getenv("ACENEWS_PRIVATE_FIXTURES")
    if not root:
        # The public suite always exercises the same replay function on a
        # synthetic record in test_pending_replay. Production exports stay local.
        return
    paths = sorted(Path(root).rglob("*.json"))
    records = [json.loads(p.read_text()) for p in paths]
    assert [r["run"] for r in records].count(117) == 9
    assert [r["run"] for r in records].count(118) == 5
    items = [replay_pending.replay(r) for r in records]
    assert all(
        not v["english_issues"]
        for v in items
        if v["run"] == 118 and v["saved_issues"] == ["quiz"]
    )
    assert any(
        "nine months" in str(v["details"]) and "3 months" in str(v["details"])
        for v in items
        if v["run"] == 117
    )


def test_spelled_out_quantity_and_partial_date_evidence():
    assert F.parallel("two hundred and ninety-nine weeks", "299 weeks")
    assert F.contains("on 4th Dec", "Launched on December 4, 2025.")
    assert not F.contains("on December 4, 2026", "Launched on 4 December.")
    assert not F.contains("on 4 December", "Launched on 14 December 2025.")


def test_quiz_disallows_same_amount_twice():
    article, _, qs = fixture()
    qs[0]["localizations"]["en"]["options"][1:3] = ["Rs 92 crore", "₹92 cr"]
    with pytest.raises(edu.ValidationError, match="duplicate options"):
        edu.validate_question(qs[0], edu.grounding(article))
    assert F.canon("कला") != F.canon("कल")


def test_empty_feed_retries_without_bypassing_crawler(monkeypatch):
    monkeypatch.setattr(pub.time, "sleep", Mock())
    crawl = Mock()
    crawl.get.return_value = Mock(status_code=200, content=b"<rss/>")
    assert not list(pub.entries(crawl, pub.registry()["NASA"], set()))
    assert crawl.get.call_count == 3 and pub.time.sleep.call_count == 2
