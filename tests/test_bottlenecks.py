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
