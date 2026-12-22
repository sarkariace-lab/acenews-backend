"""Free editor chain: Gemini free tier -> optional free API -> local model. No network."""

import json
import time
from unittest.mock import Mock

import pytest

import education as edu
from acenews import budget, free_api, local_llm

SCHEMA = {"type": "OBJECT", "properties": {"ok": {"type": "BOOLEAN"}}, "required": ["ok"]}


def payload(**config):
    return {
        "contents": [{"parts": [{"text": "Instruction "}, {"text": "source"}]}],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 12000,
            "responseMimeType": "application/json",
            "responseSchema": SCHEMA,
            **config,
        },
    }


def reply(status, data=None, headers=None, text=""):
    response = Mock(status_code=status, headers=headers or {}, text=text or json.dumps(data or {}))
    response.json.return_value = data or {}
    return response


def ok(content='{"ok": true}', finish="stop"):
    return reply(
        200,
        {
            "choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 3},
        },
    )


@pytest.fixture
def chain(monkeypatch):
    import current_affairs as news

    monkeypatch.setattr(news, "LOCAL_LLM", False)
    monkeypatch.setattr(news, "CHAIN_LLM", True)
    monkeypatch.setattr(news, "GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(news, "_gemini_refused", False)
    monkeypatch.setattr(news, "GEMINI_CIRCUIT_STATE", {})
    monkeypatch.setattr(news, "_last_reviewer", None)
    monkeypatch.setattr(budget, "wait", lambda t: None)
    monkeypatch.setenv("FREE_API_URL", "https://api.example.test/v1/")
    monkeypatch.setenv("FREE_API_KEY", "fixture-token")
    monkeypatch.setenv("FREE_API_MODELS", "openai/a,openai/b")
    monkeypatch.setattr(free_api, "_spent", set())
    monkeypatch.setattr(free_api, "_plain_json", set())
    return news


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(budget, "wait", lambda t: None)
    monkeypatch.setenv("FREE_API_URL", "https://api.example.test/v1/")
    monkeypatch.setenv("FREE_API_KEY", "fixture-token")
    monkeypatch.setenv("FREE_API_MODELS", "openai/a,openai/b")
    monkeypatch.setattr(free_api, "_spent", set())
    monkeypatch.setattr(free_api, "_plain_json", set())
    post = Mock()
    monkeypatch.setattr(free_api.requests, "post", post)
    return post


def test_chain_needs_no_key_and_uses_local_weights(chain, monkeypatch):
    monkeypatch.setattr(chain, "GEMINI_API_KEY", "")
    assert chain.ai_ready()
    monkeypatch.setenv("ACENEWS_LLM", "chain")
    assert local_llm.enabled()


def test_gemini_answers_first(chain, monkeypatch):
    gemini = Mock(return_value=({"candidates": []}, "gemini-x"))
    api = Mock(side_effect=AssertionError("free API must not be called"))
    local = Mock(side_effect=AssertionError("local must not be called"))
    monkeypatch.setattr(chain, "_request_gemini", gemini)
    monkeypatch.setattr(free_api, "request", api)
    monkeypatch.setattr(local_llm, "request", local)
    with budget.article(time.monotonic() + 300):
        assert chain.request_gemini_with_fallback(payload()) == ({"candidates": []}, "gemini-x")
        assert budget.current.get().calls == 1
    assert gemini.call_args.kwargs == {"reserve": False}


def test_falls_through_to_api_then_local_for_one_article_call(chain, monkeypatch):
    monkeypatch.setattr(chain, "_request_gemini", Mock(return_value=(None, None)))
    api = Mock(return_value=({"candidates": [1]}, "api:openai/a"))
    monkeypatch.setattr(free_api, "request", api)
    local = Mock(return_value=({"candidates": [2]}, "local:q"))
    monkeypatch.setattr(local_llm, "request", local)
    with budget.article(time.monotonic() + 300):
        assert chain.request_gemini_with_fallback(payload())[1] == "api:openai/a"
        api.return_value = (None, None)
        assert chain.request_gemini_with_fallback(payload())[1] == "local:q"
        assert budget.current.get().calls == 2
    assert local.call_args.kwargs == {"reserve": False}


def test_skips_gemini_without_key_and_api_without_key(chain, monkeypatch):
    monkeypatch.setattr(chain, "GEMINI_API_KEY", "")
    monkeypatch.delenv("FREE_API_KEY")
    monkeypatch.setattr(chain.requests, "post", Mock(side_effect=AssertionError))
    monkeypatch.setattr(free_api.requests, "post", Mock(side_effect=AssertionError))
    monkeypatch.setattr(local_llm, "request", Mock(return_value=({"c": 1}, "local:q")))
    assert chain.request_gemini_with_fallback(payload()) == ({"c": 1}, "local:q")


def test_gemini_daily_quota_disables_it_for_the_run(chain, monkeypatch):
    post = Mock(return_value=reply(429, text='{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}'))
    monkeypatch.setattr(chain.requests, "post", post)
    monkeypatch.setattr(free_api, "request", Mock(return_value=(None, None)))
    monkeypatch.setattr(local_llm, "request", Mock(return_value=({"c": 1}, "local:q")))
    assert chain.request_gemini_with_fallback(payload())[1] == "local:q"
    # One request per model, no retries, then never again this run.
    assert post.call_count == len(chain.get_enabled_gemini_models())
    assert chain.gemini_spent()
    chain.request_gemini_with_fallback(payload())
    assert post.call_count == len(chain.get_enabled_gemini_models())


def test_gemini_auth_error_disables_it_for_the_run(chain, monkeypatch):
    post = Mock(return_value=reply(403))
    monkeypatch.setattr(chain.requests, "post", post)
    monkeypatch.setattr(free_api, "request", Mock(return_value=(None, None)))
    monkeypatch.setattr(local_llm, "request", Mock(return_value=({"c": 1}, "local:q")))
    chain.request_gemini_with_fallback(payload())
    chain.request_gemini_with_fallback(payload())
    assert post.call_count == 1


def test_api_body_and_gemini_shaped_answer(api):
    body = free_api.body(payload(), "openai/a")
    assert body["model"] == "openai/a" and body["max_tokens"] == free_api.MAX_OUTPUT
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"]["type"] == "object"
    assert body["messages"] == [{"role": "user", "content": "Instruction source"}]
    api.return_value = ok()
    data, model = free_api.request(payload())
    assert model == "api:openai/a"
    assert data["candidates"][0] == {
        "content": {"parts": [{"text": '{"ok": true}'}]},
        "finishReason": "STOP",
    }
    headers = api.call_args.kwargs["headers"]
    assert headers["Authorization"] == "Bearer fixture-token"


def test_generator_reads_api_answer(api):
    api.return_value = ok()
    schema = edu.obj({"ok": {"type": "BOOLEAN"}})
    gen = edu.Generator(free_api.request, max_calls=3)
    assert gen.ask("Check", {"a": 1}, schema) == {"ok": True}
    api.return_value = ok(content='{"ok": tr', finish="length")
    with pytest.raises(edu.ValidationError):
        edu.Generator(free_api.request, max_calls=3).ask("Check", {}, schema)


def test_api_daily_limit_moves_to_next_model(api):
    api.side_effect = [
        reply(429, {"error": {"code": "RateLimitReached", "message": "Rate limit of 150 per 86400s exceeded for UserByModelByDay."}}, {"retry-after": "40000"}),
        ok(),
    ]
    assert free_api.request(payload())[1] == "api:openai/b"
    assert free_api._spent == {"openai/a"}
    api.side_effect = None
    api.return_value = ok()
    free_api.request(payload())
    assert api.call_args.kwargs["json"]["model"] == "openai/b"


def test_api_minute_limit_waits_and_retries_same_model(api, monkeypatch):
    waits = []
    monkeypatch.setattr(budget, "wait", waits.append)
    api.side_effect = [reply(429, {"error": {"message": "per 60s"}}, {"retry-after": "12"}), ok()]
    assert free_api.request(payload())[1] == "api:openai/a"
    assert waits == [12.0] and not free_api._spent


def test_api_auth_error_stops_the_tier(api):
    api.return_value = reply(401, {"error": {"code": "unauthorized", "message": "no models: read"}})
    assert free_api.request(payload()) == (None, None)
    assert api.call_count == 1 and not free_api.available()


def test_api_without_json_schema_support_gets_plain_json(api):
    api.side_effect = [
        reply(400, {"error": {"code": "invalid_request", "message": "response_format json_schema not supported"}}),
        ok(),
    ]
    assert free_api.request(payload())[1] == "api:openai/a"
    second = api.call_args.kwargs["json"]
    assert second["response_format"] == {"type": "json_object"}
    assert "JSON Schema" in second["messages"][0]["content"]


def test_api_oversized_prompt_tries_next_model_then_gives_up(api):
    api.return_value = reply(413, {"error": {"code": "tokens_limit_reached", "message": "too large"}})
    assert free_api.request(payload()) == (None, None)
    assert api.call_count == 2 and not free_api._spent


def test_api_errors_never_print_token_or_prompt(api, capsys):
    api.return_value = reply(500, {"error": {"message": "boom"}})
    assert free_api.request(payload()) == (None, None)
    out = capsys.readouterr().out
    assert "fixture-token" not in out and "Instruction" not in out


def test_api_timeout_respects_article_deadline(api):
    with budget.article(time.monotonic() - 1):
        with pytest.raises(budget.Exhausted):
            free_api.request(payload())
    assert not api.called


def test_probe_reports_status_without_secrets(api):
    api.return_value = ok()
    assert free_api.probe() == "ok (openai/a)"
    api.return_value = reply(403, {"error": {"code": "no_access", "message": "denied"}})
    status = free_api.probe()
    assert status.startswith("HTTP 403") and "fixture-token" not in status


def test_free_api_is_off_without_configuration(api, monkeypatch):
    monkeypatch.delenv("FREE_API_URL")
    assert not free_api.available()
    assert free_api.request(payload()) == (None, None)
    assert free_api.probe() == "not configured -> skipped"
    assert not api.called


def test_endpoint_from_base_url(api):
    api.return_value = ok()
    free_api.request(payload())
    assert api.call_args.args[0] == "https://api.example.test/v1/chat/completions"


def test_non_json_success_is_a_failed_tier_not_a_parse_error(api, capsys):
    # A retired endpoint answered 200 text/plain "OK" (GitHub Models, Dec 2026).
    bad = reply(200, headers={"content-type": "text/plain"}, text="OK")
    bad.json.side_effect = ValueError("not json")
    api.return_value = bad
    assert free_api.request(payload()) == (None, None)
    assert free_api._spent == {"openai/a", "openai/b"}
    assert "no chat answer" in capsys.readouterr().out
    assert free_api.probe().endswith("no chat answer")
