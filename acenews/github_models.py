"""GitHub Models: the free middle tier of the editor chain (ACENEWS_LLM=chain).

Inside GitHub Actions the workflow's own GITHUB_TOKEN (permission models: read)
authorises these calls, so no extra key or bill is needed. Each model has its
own small daily allowance; when a model's day is spent it is skipped for the
rest of the run and the next one is tried. The caller falls back to the local
model when every one is spent. No network at import.
"""

import json
import os
import time

import requests

from .local_llm import json_schema

ENDPOINT = "https://models.github.ai/inference/chat/completions"
DEFAULT_MODELS = "openai/gpt-4.1-mini,openai/gpt-4o-mini,openai/gpt-4.1-nano"
MAX_OUTPUT = 4000
# A 429 asking us to wait longer than this is a spent daily allowance, not a
# per-minute limit worth sleeping through.
MAX_WAIT = 75
ATTEMPTS = 3

_spent = set()
_plain_json = set()  # models that rejected json_schema; use json_object instead


def token():
    return (os.getenv("GITHUB_MODELS_TOKEN") or "").strip()


def models():
    names = os.getenv("ACENEWS_GITHUB_MODELS", DEFAULT_MODELS)
    return [name.strip() for name in names.split(",") if name.strip()]


def available():
    return bool(token()) and any(name not in _spent for name in models())


def label(model):
    return "github:" + model


def _text(payload):
    return "".join(
        part.get("text", "")
        for content in payload.get("contents", [])
        for part in content.get("parts", [])
    )


def body(payload, model):
    config = payload.get("generationConfig", {})
    prompt = _text(payload)
    schema = config.get("responseSchema")
    request = {
        "model": model,
        "temperature": float(config.get("temperature", 0.1)),
        "max_tokens": min(int(config.get("maxOutputTokens", MAX_OUTPUT)), MAX_OUTPUT),
    }
    if schema and model not in _plain_json:
        request["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "response", "schema": json_schema(schema), "strict": False},
        }
    elif schema or config.get("responseMimeType") == "application/json":
        request["response_format"] = {"type": "json_object"}
        if schema:
            prompt += "\n\nReturn only JSON matching this JSON Schema:\n" + json.dumps(
                json_schema(schema)
            )
    request["messages"] = [{"role": "user", "content": prompt}]
    return request


def _retry_after(response):
    try:
        return float(response.headers.get("retry-after", "0"))
    except ValueError:
        return 0.0


def _error(response):
    # Status and a short provider message only; never headers or the prompt.
    try:
        detail = response.json().get("error", {})
        if isinstance(detail, dict):
            return str(detail.get("code") or "") + " " + str(detail.get("message") or "")[:160]
        return str(detail)[:160]
    except ValueError:
        return response.text[:160]


def probe():
    """One tiny request at startup so every run log says whether this tier works."""
    key, names = token(), models()
    if not key or not names:
        return "no token"
    try:
        response = requests.post(
            ENDPOINT,
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
            json={
                "model": names[0],
                "messages": [{"role": "user", "content": "Reply OK"}],
                "max_tokens": 3,
            },
            timeout=30,
        )
    except requests.RequestException as exc:
        return "network " + type(exc).__name__
    if 200 <= response.status_code < 300:
        return "ok (" + names[0] + ")"
    return "HTTP " + str(response.status_code) + " " + _error(response)


def request(payload):
    """Same contract as request_gemini_with_fallback: (response, model) or (None, None).

    The caller reserves the article call; this only spends the article deadline.
    """
    from . import budget

    key = token()
    if not key:
        return None, None
    for model in models():
        if model in _spent:
            continue
        for attempt in range(ATTEMPTS):
            started = time.monotonic()
            try:
                response = requests.post(
                    ENDPOINT,
                    headers={
                        "Authorization": "Bearer " + key,
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                    json=body(payload, model),
                    timeout=budget.timeout(120),
                )
            except budget.Exhausted:
                raise
            except requests.RequestException as exc:
                print("GitHub Models network error:", model, type(exc).__name__)
                if attempt < ATTEMPTS - 1:
                    budget.wait(2 * (attempt + 1))
                    continue
                break
            status = response.status_code
            if 200 <= status < 300:
                data = response.json()
                answer = data["choices"][0]
                finish = {"stop": "STOP", "length": "MAX_TOKENS"}.get(
                    answer.get("finish_reason"), "OTHER"
                )
                usage = data.get("usage") or {}
                print(
                    "Editor model success:",
                    label(model),
                    "| seconds",
                    round(time.monotonic() - started, 1),
                    "| tokens in",
                    usage.get("prompt_tokens"),
                    "out",
                    usage.get("completion_tokens"),
                    "| finish",
                    finish,
                )
                return {
                    "candidates": [
                        {
                            "content": {
                                "parts": [{"text": answer["message"].get("content") or ""}]
                            },
                            "finishReason": finish,
                        }
                    ]
                }, label(model)
            message = _error(response)
            if status == 429:
                wait = _retry_after(response)
                if wait > MAX_WAIT or "day" in message.lower():
                    _spent.add(model)
                    print("GitHub Models daily limit reached:", model, "-> next model")
                    break
                if attempt < ATTEMPTS - 1:
                    print("GitHub Models rate limit:", model, "| waiting", round(wait or 10), "s")
                    budget.wait(wait or 10)
                    continue
                break
            if status in (401, 403):
                # Token lacks models: read, or the account cannot use the
                # service: no model will work for the rest of the run.
                _spent.update(models())
                print("GitHub Models unavailable: HTTP", status, "|", message)
                return None, None
            if status == 400 and "response_format" in message and model not in _plain_json:
                _plain_json.add(model)
                print("GitHub Models: json_schema not accepted by", model, "-> plain JSON")
                continue
            if status == 404 or "unknown_model" in message:
                _spent.add(model)
                print("GitHub Models model not found:", model)
                break
            if status in (500, 502, 503, 504, 408) and attempt < ATTEMPTS - 1:
                budget.wait(2 * (attempt + 1))
                continue
            # 413 / tokens_limit_reached and other request errors: this model
            # cannot answer this payload; a later tier may.
            print("GitHub Models HTTP", status, "|", model, "|", message)
            break
    return None, None
