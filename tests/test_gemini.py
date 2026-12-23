"""Gemini outages and daily quotas must not burn the stories of the queue."""

import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

import current_affairs as news
import education as edu
from acenews import budget

OK = {"candidates": []}


def reply(status, quota=""):
    violation = {"quotaId": quota, "quotaValue": "20"}
    body = OK if status == 200 else {"error": {"details": [{"violations": [violation]}]}}
    return Mock(status_code=status, json=lambda: body)


@pytest.fixture
def gemini(monkeypatch):
    monkeypatch.setattr(news, "GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(news, "GEMINI_MODELS", ["first", "second"])
    monkeypatch.setattr(news, "GEMINI_CIRCUIT_STATE", {})
    monkeypatch.setattr(news, "_last_reviewer", None)
    monkeypatch.setattr(news, "_busy_seconds", 0)
    monkeypatch.setattr(news, "_patient_seconds", 0)
    waits = []
    monkeypatch.setattr(budget, "wait", waits.append)

    def answer(replies):
        asked = []

        def post(url, **_):
            model = url.split("/models/")[1].split(":")[0]
            asked.append(model)
            return replies(model, len(asked))

        monkeypatch.setattr(news.requests, "post", post)
        return asked

    return answer, waits


def test_request_waits_out_an_outage_of_every_model(gemini):
    answer, waits = gemini
    # Both models are overloaded for the first round of three tries each.
    asked = answer(lambda model, n: reply(503 if n <= 6 else 200))
    assert news.request_gemini_with_fallback({}) == (OK, "first")
    assert len(asked) == 7 and news.GEMINI_BUSY_PAUSES[0] in waits


def test_open_circuits_are_a_reason_to_wait_not_to_fail(gemini):
    answer, waits = gemini
    answer(lambda model, n: reply(200))
    for model in ("first", "second"):
        news.get_gemini_circuit_state(model)["skip_calls_remaining"] = 12
    assert news.request_gemini_with_fallback({}) == (OK, "first")
    assert waits == [news.GEMINI_BUSY_PAUSES[0]]


def test_daily_quota_disables_the_model_without_retries(gemini, capsys):
    answer, waits = gemini
    day = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
    asked = answer(lambda model, n: reply(429, day) if model == "first" else reply(200))
    assert news.request_gemini_with_fallback({}) == (OK, "second")
    assert news.request_gemini_with_fallback({}) == (OK, "second")
    assert asked == ["first", "second", "second"] and not waits
    assert "first | daily limit 20" in capsys.readouterr().out
    assert news.gemini_available()
    answer(lambda model, n: reply(429, day))
    assert news.request_gemini_with_fallback({}) == (None, None)
    assert not news.gemini_available() and not waits


def test_a_used_up_model_is_asked_again_after_a_rest(gemini, monkeypatch, capsys):
    """Google said "in 17 hours", and 43 minutes later the model answered 14 requests in a row."""
    answer, waits = gemini
    clock = [5000.0]
    monkeypatch.setattr(news, "time", Mock(monotonic=lambda: clock[0]))
    day = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
    used_up = {"first"}
    asked = answer(lambda model, n: reply(429, day) if model in used_up else reply(200))
    ask = lambda: news.request_gemini_with_fallback({})[1]
    assert ask() == ask() == "second" and asked == ["first", "second", "second"]
    assert "asked again in 20 minutes" in capsys.readouterr().out
    # Still nothing: that costs one short question, then it rests again.
    news._last_reviewer = None
    clock[0] += news.GEMINI_USED_UP_REST + 1
    assert ask() == ask() == "second" and asked.count("first") == 2 and not waits
    used_up.clear()
    news._last_reviewer = None
    assert ask() == "second" and asked.count("first") == 2
    news._last_reviewer = None
    clock[0] += news.GEMINI_USED_UP_REST + 1
    assert ask() == ask() == "first"


def test_the_model_that_wrote_a_quiz_does_not_review_it(gemini, monkeypatch):
    """On 23 December one model wrote and reviewed all 25 quizzes of the day."""
    from acenews import acebrain

    monkeypatch.setattr(news, "GEMINI_MODELS", ["first", "second", "gemini-3.6-flash"])
    gen = acebrain.AceBrain(news.request_gemini_with_fallback, translator=Mock())
    answer, _ = gemini
    busy = set()
    asked = answer(lambda model, n: reply(503 if model in busy else 200))
    with gen.second_opinion():  # nothing was written yet
        assert news.request_gemini_with_fallback({})[1] == "second"
    assert news.request_gemini_with_fallback({})[1] == "first"
    with gen.second_opinion():
        assert news.request_gemini_with_fallback({})[1] == "second"
    # The review does not change who writes the next story.
    assert news.request_gemini_with_fallback({})[1] == "first"
    busy.add("first")
    assert news.request_gemini_with_fallback({})[1] == "second"
    busy.clear()
    with gen.second_opinion():
        assert news.request_gemini_with_fallback({})[1] == "first"
    # A busy second model does not cost the quiz: the writer answers itself.
    busy.add("first")
    with gen.second_opinion():
        assert news.request_gemini_with_fallback({})[1] == "second"
    assert "gemini-3.6-flash" not in asked


def test_the_script_and_its_parts_share_one_module():
    """GitHub runs the file as a script. A second copy had its own choice of a model."""
    script = """
import argparse, runpy, sys
def begin(self):
    import current_affairs
    from acenews import publication
    print(current_affairs is sys.modules["__main__"], publication.RSS_SOURCES is current_affairs.RSS_SOURCES)
    raise SystemExit
argparse.ArgumentParser.parse_args = begin
runpy.run_path("current_affairs.py", run_name="__main__")
"""
    out = subprocess.run([sys.executable, "-c", script], cwd=Path(news.__file__).parent, capture_output=True, text=True, timeout=60)
    assert out.stdout.split()[-2:] == ["True", "True"], out.stderr[-600:]


def test_minute_quota_is_retried(gemini):
    answer, _ = gemini
    asked = answer(lambda model, n: reply(429, "GenerateRequestsPerMinute") if n == 1 else reply(200))
    assert news.request_gemini_with_fallback({}) == (OK, "first") and len(asked) == 2


def test_waiting_is_bounded_for_the_whole_run(gemini, monkeypatch):
    answer, waits = gemini
    answer(lambda model, n: reply(503))
    monkeypatch.setattr(news, "GEMINI_BUSY_LIMIT", 60)
    assert news.request_gemini_with_fallback({}) == (None, None)
    assert [w for w in waits if w >= 20] == [20]


def test_preferred_models_do_not_change_the_order_of_later_requests(gemini):
    answer, _ = gemini
    asked = answer(lambda model, n: reply(200))
    with news.prefer_gemini_models("second"):
        news.request_gemini_with_fallback({})
    news.request_gemini_with_fallback({})
    assert asked == ["second", "first"]


def test_scarce_model_helps_once_and_does_not_take_over(gemini, monkeypatch):
    answer, _ = gemini
    monkeypatch.setattr(news, "GEMINI_MODELS", ["small", "gemini-3.5-flash"])
    asked = answer(lambda model, n: reply(404 if n == 1 else 200))
    news.request_gemini_with_fallback({})
    assert asked == ["small", "gemini-3.5-flash"]
    assert news.get_enabled_gemini_models()[0] == "small"


def test_pause_extends_the_article_but_never_the_run(monkeypatch):
    monkeypatch.setattr(budget.time, "sleep", lambda s: None)
    with budget.article(time.monotonic() + 10_000):
        before = budget.current.get().deadline
        budget.pause(45)
        assert budget.current.get().deadline == before + 45
    with budget.article(time.monotonic() + 30):
        with pytest.raises(budget.Exhausted):
            budget.pause(45)


def test_busy_judge_of_the_exam_desk_gets_more_time(gemini, monkeypatch):
    answer, waits = gemini
    judge = news.GEMINI_SCARCE_MODELS[0]
    monkeypatch.setattr(news, "GEMINI_MODELS", ["first", judge])
    asked = answer(lambda model, n: reply(503 if model == judge and n <= 3 else 200))
    with news.prefer_gemini_models(judge):
        assert news.request_gemini_with_fallback({}) == (OK, judge)
    assert asked == [judge] * 4 and waits == [8, 16, 32]
    # An article does not wait that long for it.
    monkeypatch.setattr(news, "GEMINI_MODELS", [judge, "second"])
    asked = answer(lambda model, n: reply(503 if model == judge else 200))
    waits.clear()
    assert news.request_gemini_with_fallback({}) == (OK, "second")
    assert asked == [judge] * 3 + ["second"] and sum(waits) < 5


def test_the_exam_desk_stops_waiting_for_busy_models(gemini, monkeypatch):
    answer, waits = gemini
    monkeypatch.setattr(news, "GEMINI_MODELS", ["small"])
    monkeypatch.setattr(news, "GEMINI_PATIENT_LIMIT", 100)
    monkeypatch.setattr(news, "get_enabled_gemini_models", lambda: [*news.GEMINI_SCARCE_MODELS, "small"])
    asked = answer(lambda model, n: reply(200 if model == "small" else 503))
    with news.prefer_gemini_models(*news.GEMINI_SCARCE_MODELS):
        assert news.request_gemini_with_fallback({}) == (OK, "small")
        # 56 seconds for the first model, 44 for the second one. The third gets one try.
        assert waits == [8, 16, 32, 8, 16] and sum(waits) < 100
        assert [asked.count(m) for m in news.GEMINI_SCARCE_MODELS] == [4, 3, 1]
        asked.clear(), waits.clear()
        assert news.request_gemini_with_fallback({}) == (OK, "small")
        assert asked == [*news.GEMINI_SCARCE_MODELS, "small"] and not waits


def test_preferred_models_of_an_outer_block_come_back(gemini):
    answer, _ = gemini
    asked = answer(lambda model, n: reply(200))
    with news.prefer_gemini_models("second"):
        with news.prefer_gemini_models("first"):
            news.request_gemini_with_fallback({})
        news.request_gemini_with_fallback({})
    news.request_gemini_with_fallback({})
    assert asked == ["first", "second", "first"]


def test_request_sets_the_answer_length_and_the_thinking_level():
    sent = []
    done = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{}"}]}}]}
    gen = edu.Generator(lambda payload: (sent.append(payload["generationConfig"]) or done, "first"), True, 5)
    assert gen.ask("Sort", {}, {}, output=60000, thinking="medium") == {} == gen.ask("Write", {}, {})
    assert sent[0]["maxOutputTokens"] == 60000 and sent[0]["thinkingConfig"] == {"thinkingLevel": "medium"}
    assert sent[1]["maxOutputTokens"] == 12000 and "thinkingConfig" not in sent[1]
