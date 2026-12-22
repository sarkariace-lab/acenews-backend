"""Gemini-free editor model adapter. No weights, GPU or network required."""

import json
import os
from unittest.mock import MagicMock, Mock

import pytest

import education as edu
from acenews import budget, local_llm


def payload(schema, **config):
    return {
        "contents": [{"parts": [{"text": "Instruction\n"}, {"text": '{"a": 1}'}]}],
        "generationConfig": {
            "temperature": 0.35,
            "maxOutputTokens": 12000,
            "responseMimeType": "application/json",
            "responseSchema": schema,
            **config,
        },
    }


def test_gemini_schema_becomes_json_schema():
    schema = edu.obj(
        {
            "ok": {"type": "BOOLEAN"},
            "items": {"type": "ARRAY", "items": {"type": "STRING"}, "minItems": 3},
            "n": {"type": "INTEGER", "nullable": True, "format": "int32"},
            "tag": {"type": "STRING", "enum": ["A", "B"]},
        }
    )
    out = local_llm.json_schema(schema)
    assert out["type"] == "object"
    props = out["properties"]
    assert props["ok"] == {"type": "boolean"}
    assert props["items"] == {"type": "array", "items": {"type": "string"}, "minItems": 3}
    assert props["n"] == {"type": ["integer", "null"]}
    assert props["tag"]["enum"] == ["A", "B"]
    assert out["required"] == schema["required"]
    json.dumps(out)


def test_request_body_caps_output_and_disables_thinking():
    body = local_llm.body(payload({"type": "OBJECT", "properties": {}}))
    assert body["messages"] == [{"role": "user", "content": 'Instruction\n{"a": 1}'}]
    assert body["max_tokens"] == local_llm.MAX_OUTPUT
    assert body["temperature"] == 0.35
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["response_format"]["json_schema"]["schema"]["type"] == "object"


def server_reply(monkeypatch, *, finish="stop", content='{"ok": true}', status=200):
    proc = Mock()
    proc.poll.return_value = None
    response = Mock(ok=status == 200, status_code=status)
    response.json.return_value = {
        "choices": [{"message": {"content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 3},
    }
    session = Mock()
    session.post.return_value = response
    monkeypatch.setattr(local_llm, "server", lambda: (proc, session, "http://x"))
    return session


def test_generator_reads_local_answer(monkeypatch):
    session = server_reply(monkeypatch)
    gen = edu.Generator(local_llm.request, max_calls=3)
    assert gen.ask("Check", {"a": 1}, edu.obj({"ok": {"type": "BOOLEAN"}})) == {"ok": True}
    sent = session.post.call_args
    assert sent.args[0] == "http://x/v1/chat/completions"
    assert "x-goog-api-key" not in json.dumps(sent.kwargs)


def test_truncated_answer_is_rejected(monkeypatch):
    server_reply(monkeypatch, finish="length", content='{"ok": tr')
    gen = edu.Generator(local_llm.request, max_calls=3)
    with pytest.raises(edu.ValidationError):
        gen.ask("Check", {}, edu.obj({"ok": {"type": "BOOLEAN"}}))


def test_server_error_is_unavailable(monkeypatch):
    server_reply(monkeypatch, status=500)
    gen = edu.Generator(local_llm.request, max_calls=3)
    with pytest.raises(edu.Unavailable):
        gen.ask("Check", {}, edu.obj({"ok": {"type": "BOOLEAN"}}))


def test_timeout_ends_the_article(monkeypatch):
    session = server_reply(monkeypatch)
    session.post.side_effect = local_llm.requests.Timeout()
    with pytest.raises(budget.Exhausted):
        local_llm.request(payload({"type": "OBJECT", "properties": {}}))


def test_publisher_never_calls_gemini_in_local_mode(monkeypatch):
    import current_affairs as news

    monkeypatch.setattr(news, "LOCAL_LLM", True)
    monkeypatch.setattr(news, "GEMINI_API_KEY", "")
    monkeypatch.setattr(local_llm, "request", lambda p: ({"candidates": []}, "local"))
    post = Mock(side_effect=AssertionError("Gemini must not be called"))
    monkeypatch.setattr(news.requests, "post", post)
    assert news.ai_ready()
    assert news.request_gemini_with_fallback({}) == ({"candidates": []}, "local")
    post.assert_not_called()


@pytest.mark.parametrize("layers", ["49/49", "0/49"])
def test_editor_requires_complete_cuda_offload(monkeypatch, layers):
    monkeypatch.setenv("GEMINI_API_KEY", "sensitive")
    monkeypatch.setenv("ACENEWS_LLM_DEVICE", "CUDA1")
    monkeypatch.setattr(local_llm, "weights", lambda: "editor.gguf")
    monkeypatch.setattr(local_llm.requests, "Session", MagicMock())
    monkeypatch.setattr(local_llm.atexit, "register", Mock())
    proc = Mock()
    proc.poll.return_value = None

    def start(args, **kwargs):
        assert args[args.index("--device") + 1] == "CUDA1"
        assert args[args.index("--reasoning") + 1] == "off"
        assert "GEMINI_API_KEY" not in kwargs["env"]
        os.write(kwargs["stderr"].fileno(), f"offloaded {layers} layers to GPU\n".encode())
        return proc

    monkeypatch.setattr(local_llm.subprocess, "Popen", start)
    local_llm.server.cache_clear()
    try:
        if layers == "49/49":
            assert local_llm.server()[0] is proc
        else:
            with pytest.raises(RuntimeError, match="fully offload"):
                local_llm.server()
            proc.terminate.assert_called()
    finally:
        local_llm.server.cache_clear()


def test_cpu_runner_skips_gpu_offload(monkeypatch):
    monkeypatch.delenv("ACENEWS_LLM_DEVICE", raising=False)
    monkeypatch.setenv("ACENEWS_LLM_THREADS", "4")
    monkeypatch.setattr(local_llm, "weights", lambda: "editor.gguf")
    monkeypatch.setattr(local_llm.requests, "Session", MagicMock())
    monkeypatch.setattr(local_llm.atexit, "register", Mock())
    proc = Mock()
    proc.poll.return_value = None

    def start(args, **kwargs):
        assert args[args.index("-ngl") + 1] == "0"
        assert args[args.index("-t") + 1] == "4"
        assert "--device" not in args
        return proc

    monkeypatch.setattr(local_llm.subprocess, "Popen", start)
    local_llm.server.cache_clear()
    try:
        assert local_llm.server()[0] is proc
    finally:
        local_llm.server.cache_clear()


def test_model_choice_is_pinned(monkeypatch):
    monkeypatch.delenv("ACENEWS_LLM_MODEL", raising=False)
    assert local_llm.label() == "local:Qwen3.5-4B-Q4_K_M"
    for repo, revision, name, digest in local_llm.MODELS.values():
        assert len(revision) == 40 and len(digest) == 64 and name.endswith(".gguf")
    monkeypatch.setenv("ACENEWS_LLM_MODEL", "something-else")
    with pytest.raises(ValueError):
        local_llm.choice()
