"""The last resort when no Gemini model answers: Gemma 4, which Google also runs for free.

It has a quota of its own, so an edition goes on where it used to end: on 22 December the night
stopped at 28 of 50 articles, and on the 23rd one of the two small models was used up before the
night began. It needs half a minute or more for what they answer in five seconds and takes little
text a minute, so it is asked only for what they cannot do."""

import json
import os
import time
from collections import deque

import requests

from . import budget

MODEL = os.getenv("GEMINI_RESERVE_MODEL", "").strip()
# The free tier takes 16,000 tokens of input a minute.
MINUTE = 15000
# Seconds: 11 answers of 23 December took 52 to 166, and two of three tries met a busy model.
PAUSES = (0, 5, 15, 30, 60)
# A quiz in two languages is the longest answer.
ONE_TRY = 300
ALL_TRIES = 420
# After all these tries it is left alone for some minutes, if there is another way to go on.
REST = 300
# With no other model left for the day, giving up loses the story and all the work in it. Two of
# three tries met a busy model, most of them within a second, so it is asked again soon.
ALONE_PAUSES = (0, 3, 5, 8, 10, 12, *(15,) * 6, *(30,) * 12)
ALONE_TRIES = 900
_sent = deque()
_off = set()
_rest_until = 0


def available():
    return bool(MODEL) and MODEL not in _off


def adapted(payload):
    """The same request in the terms of Gemma, which knows only two levels of thinking."""
    config = dict(payload.get("generationConfig") or {}, thinkingConfig={"thinkingLevel": "minimal"})
    config["maxOutputTokens"] = min(config.get("maxOutputTokens") or 8192, 16384)
    return dict(payload, generationConfig=config)


def size(payload):
    """About how many tokens a request has. Hindi needs more of them than English."""
    text = json.dumps(payload, ensure_ascii=False)
    latin = sum(c < "\u0900" for c in text)
    return latin // 4 + (len(text) - latin) // 2


def room(tokens, now):
    """Seconds until the minute has room for so many more tokens."""
    while _sent and _sent[0][0] <= now - 61:
        _sent.popleft()
    used, wait = sum(n for _, n in _sent), 0
    for when, n in _sent:
        if used + tokens <= MINUTE:
            break
        used, wait = used - n, when + 61 - now
    return wait


def too_much(payload):
    """The source plan together with the data sheet got no answer in ten tries. Each alone took one or two."""
    fields = ((payload.get("generationConfig") or {}).get("responseSchema") or {}).get("properties") or {}
    return "primary_ids" in fields and "acts" in fields


def request(payload, last=False, alone=False, others=None):
    """The answer and the model, or (None, None). The article does not pay for the time it takes.
    last: without an answer the story is lost. alone: the small models are used up for today.
    others: asks a small model that may have requests again."""
    global _rest_until
    if not available() or too_much(payload):
        return None, None
    original, payload = payload, adapted(payload)
    tokens = size(payload)
    if tokens > MINUTE or not last and time.monotonic() < _rest_until:
        return None, None
    end = time.monotonic() + (ALONE_TRIES if alone else ALL_TRIES)
    with budget.off_the_clock():
        for pause in ALONE_PAUSES if alone else PAUSES:
            if time.monotonic() >= end:
                break
            budget.wait(max(pause, room(tokens, time.monotonic())))
            if alone and others:
                answer, model = others(original)
                if answer:
                    return answer, model
            began = time.monotonic()
            status, answer = ask(payload)
            if status != 503:
                # A busy model has read nothing. A 429 says that the minute is full.
                _sent.append((began, tokens if answer else MINUTE))
            print("Reserve model", MODEL, "answered" if answer else status, "after", round(time.monotonic() - began), "seconds")
            if answer:
                return answer, MODEL
            if status == 400:
                # It cannot read this request. It may well read the next one.
                return None, None
            if status in (401, 403, 404):
                _off.add(MODEL)
                break
    _rest_until = time.monotonic() + REST
    return None, None


def ask(payload):
    try:
        response = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
            headers={"Content-Type": "application/json", "x-goog-api-key": os.getenv("GEMINI_API_KEY", "").strip()},
            json=payload,
            timeout=budget.timeout(ONE_TRY),
        )
        return response.status_code, response.json() if response.status_code == 200 else None
    except (requests.RequestException, ValueError) as exc:
        return type(exc).__name__, None
