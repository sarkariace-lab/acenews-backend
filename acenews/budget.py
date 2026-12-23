"""Bound the complete article, including HTTP retries, independently of the run."""

import time
from contextvars import ContextVar
from contextlib import contextmanager
from dataclasses import dataclass
from education import Unavailable
from . import config as C

# One article spans the Gemini source plan, two CPU Qwen calls, the Gemini edit
# and its repairs, IndicTrans2 on CPU and the Gemini audit. 120 s / 6 calls left
# no room for a single repair or a slow CPU translation.
# The slowest article of 23 December took 360 s. The data desk and a correction may add 60 s.
ARTICLE_SECONDS = C.setting("article_seconds", 480)
ARTICLE_CALLS = C.setting("article_calls", 20)
if ARTICLE_SECONDS < 60 or ARTICLE_CALLS < 6:
    raise ValueError("article budget too small")


class Exhausted(Unavailable):
    pass


@dataclass
class Limit:
    deadline: float
    run_end: float = float("inf")
    calls: int = 0
    findings: int = 0


current = ContextVar("article_budget", default=None)


@contextmanager
def article(run_end):
    token = current.set(Limit(min(run_end, time.monotonic() + ARTICLE_SECONDS), run_end))
    try:
        yield
    finally:
        current.reset(token)


def timeout(default=100):
    limit = current.get()
    if limit is None:
        return default
    remaining = limit.deadline - time.monotonic()
    if remaining <= 0:
        raise Exhausted("article_timeout")
    return min(default, remaining)


def reserve():
    timeout()
    limit = current.get()
    if limit:
        if limit.calls >= ARTICLE_CALLS:
            raise Exhausted("article_call_limit")
        limit.calls += 1


def left():
    """Model calls still available to the current article."""
    limit = current.get()
    return ARTICLE_CALLS - limit.calls if limit else ARTICLE_CALLS


def wait(seconds):
    if timeout(seconds) < seconds:
        raise Exhausted("article_timeout")
    time.sleep(seconds)


def pause(seconds):
    """Wait out a provider outage. The article keeps its own time; the run does not."""
    limit = current.get()
    if limit:
        limit.deadline = min(limit.run_end, limit.deadline + seconds)
    wait(seconds)


@contextmanager
def off_the_clock():
    """The article does not pay for the time of a slow helper; the run does."""
    limit = current.get()
    if not limit:
        yield
        return
    own = limit.deadline - time.monotonic()
    limit.deadline = limit.run_end
    try:
        yield
    finally:
        limit.deadline = min(limit.run_end, time.monotonic() + own)
