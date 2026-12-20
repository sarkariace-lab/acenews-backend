from copy import deepcopy
import json
from unittest.mock import Mock
import pytest
import current_affairs as news
from acenews import (
    quality as Q,
    publication as pub,
    study,
    storage,
    editor as E,
    precision as L,
)
from acenews.reporting import Report
from test_acebrain import run, EDIT, PLAN, ROW, SOURCE
from test_education import DB, Snapshot, transactional


def single(extra=()):
    edit = deepcopy(EDIT)
    for fact in edit["evidence"]:
        fact["source"] = 0
    row = dict(ROW, source="NASA", link="https://www.nasa.gov/river", _full_report=True)
    report = (
        SOURCE
        + " "
        + ("The district has published a monitoring plan for this pilot. " * 10)
    )
    return run(
        edit=edit,
        extra=extra,
        plan=dict(PLAN, context_source=0),
        row=row,
        source=report,
    )


def test_allowlisted_primary_needs_full_text_and_can_decline_unrelated_context():
    from test_acebrain import REF

    for extra in [(), (REF,)]:
        g, article, p = single(extra)
        assert article["status"] == "published", (article, g.stats)
        assert article["source_mode"] == "single_source" and article[
            "fact_source_ids"
        ] == [0, 0, 0]
        assert [v["label"] for v in article["evidence_sources"]] == ["NASA"]
        assert len(audit_call(g.ask).args[1]["references"]) == 1
        assert p["research"] == [] and study.validate_saved(article)
    for source, full, words in [
        ("NASA", False, 500),
        ("Google News - World", True, 500),
        ("NASA", True, 99),
    ]:
        assert not Q.can_use_primary(dict(source=source, _full_report=full), words)


@pytest.mark.parametrize("count", [38, 41])
def test_near_target_brief_does_not_require_rewrite(count):
    brief = " ".join(EDIT["brief"].split()[:count]) + "."
    gen, a, _ = run(edit=dict(EDIT, brief=brief))
    assert a["status"] == "published"
    assert ("brief_length" in a["quality_report"]["warnings"]) == (count < 40)
    assert not gen.stats["brief_repairs"]


def test_brief_is_repaired_once_without_regenerating_body():
    g, a, _ = run(edit=dict(EDIT, brief="Short report."), repaired_brief=EDIT["brief"])
    assert a["status"] == "published" and g.stats["brief_repairs"] == 1
    assert g.ask.call_args_list[2].args[0] == study.BRIEF
    assert not g.stats["section_repairs"]


def test_literal_format_round_trip_and_no_wrong_value():
    variants = L.equivalents(["5 per cent", "Rs 1,200 crore", "Dec 12"])
    assert (
        L.substitute("5%, ₹1,200 crore on 12 December", variants)
        == "5 per cent, Rs 1,200 crore on Dec 12"
    )
    assert (
        L.substitute("6%, ₹1,300 crore on 13 December", variants)
        == "6%, ₹1,300 crore on 13 December"
    )


def test_cleanup_and_log_trigger_only(capsys):
    assert Q.clean_fields("**Why it matters:** This matters.") == "This matters."
    assert Q.clean_fields("Here is the revised brief: A new report.") == "A new report."
    assert not Q.offending("Residents received clear information.")
    _, a, _ = run()
    en = a["localizations"]["en"]
    en["why_it_matters"] = (
        "Unpublished private phrase. Click here for important information."
    )
    assert any(r == "unclean" for f, r, _ in study.section_problems(en))
    log = capsys.readouterr().out.lower()
    assert "click here" in log and "unpublished private" not in log


def test_overlap_uses_whole_edition_and_keeps_hard_copy_guard():
    material = "The report lists eight distinct results from field visits throughout the country last week."
    guard = E.Guard("Study details", material)
    assert Q.overlap({"brief": material}, guard, [])[0]
    clip = "The report lists eight distinct results from field"
    unique = " ".join("item" + str(i) for i in range(80))
    hard, ratio = Q.overlap(dict(brief=clip, content=unique), guard, [])
    assert not hard and 0 < ratio < 0.15
    names = "Asha Rao presented a grant worth ₹1,25,000 in Lucknow on 17 October 2026."
    guard = E.Guard("Grant", names)
    assert Q.overlap(
        {
            "brief": "Asha Rao announced support of ₹1,25,000 in Lucknow on 17 October 2026."
        },
        guard,
        ["Asha Rao", "Lucknow"],
    ) == ({}, 0)


def test_pending_is_private_idempotent_and_cleared_by_verified_article(monkeypatch):
    monkeypatch.setattr(storage.firestore, "transactional", transactional)
    monkeypatch.setattr(
        Snapshot, "exists", property(lambda s: s.data is not None), raising=False
    )
    db = DB()
    g, held, p = run(edit=dict(EDIT, brief="Still too short."))
    assert held["status"] == "held" and "brief=brief_length" in p["pending"]["issues"]
    monkeypatch.setenv("ACENEWS_PUBLISH", "0")
    assert not storage.save_pending(db, ROW["id"], ROW, p["pending"]) and not db.data
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    for _ in range(2):
        assert storage.save_pending(db, ROW["id"], ROW, p["pending"])
    assert list(db.data) == ["_pending_review/test"]
    saved = db.data["_pending_review/test"]
    assert (
        saved["status"] == "pending_review"
        and not saved["is_active"]
        and SOURCE not in str(saved)
    )
    _, live, private = run()
    pub.commit_selected(db, [dict(live, _quality_pass=True, _private=private)])
    assert "_pending_review/test" not in db.data
    assert not storage.save_pending(db, ROW["id"], ROW, p["pending"])


def test_preflight_holds_restricted_and_irrelevant_before_inference(
    monkeypatch, tmp_path, capsys
):
    gen = Mock(remaining=20)
    gen.expired.return_value = False
    gen.stats = {}
    monkeypatch.setenv("ACENEWS_REPORT", str(tmp_path / "report.json"))
    batch = pub.Run.__new__(pub.Run)
    batch.gen, batch.seen, batch.crawl, batch.blocks = gen, set(), Mock(), set()
    batch.report = Report(False)
    monkeypatch.setattr(
        pub,
        "evidence",
        Mock(
            side_effect=[
                ValueError("restricted"),
                "The choir performs a collection of local melodies for residents in an open theatre next to the city library. " * 15,
            ]
        ),
    )
    rows = [dict(ROW, id=str(i), title="District concert") for i in range(2)]
    assert list(batch.eligible(rows)) == []
    assert not gen.extract.called and not gen.ask.called
    batch.report.finish(0, gen, "queue_complete")
    rep = json.loads((tmp_path / "report.json").read_text())
    assert rep["outcome"] == "no_publication"
    assert rep["issues"] == {"restricted": 1, "below_reader_threshold": 1}
    assert rep["items"][1]["words"] > 15 and rep["items"][1]["score"] < 70
    text = capsys.readouterr().out
    assert "District concert" in text and "example.org" in text and "choir" not in text


def test_zero_valid_stories_generates_report_without_public_writes(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    monkeypatch.setenv("ACENEWS_REPORT", str(tmp_path / "report.json"))
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    monkeypatch.setattr(news, "GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(news, "initialize_firebase", lambda: Mock())
    monkeypatch.setattr(news.time, "sleep", lambda _: None)
    monkeypatch.setattr(storage, "blocklist", lambda _: set())
    monkeypatch.setattr(storage, "prior_articles", lambda _: {})
    monkeypatch.setattr(pub.Run, "feeds", lambda *args: [])
    monkeypatch.setattr(news, "select_candidates", lambda rows: [ROW])
    monkeypatch.setattr(news, "build_balanced_processing_queue", lambda rows: rows)
    monkeypatch.setattr(pub, "evidence", Mock(side_effect=ValueError("restricted")))
    save = Mock()
    monkeypatch.setattr(pub, "commit_selected", save)
    news.main()
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["outcome"] == "no_publication" and report["accepted"] == 0
    assert report["items"][0]["issues"] == ["restricted"]
    assert "TOTAL ARTICLES SAVED 0" in capsys.readouterr().out
    save.assert_not_called()


def audit_call(ask):
    """The editorial audit call; static GK and quiz calls may follow it."""
    from acenews import study as _s
    return next(c for c in reversed(ask.call_args_list) if c.args[0] in (_s.AUDITOR, _s.SINGLE_AUDIT))
