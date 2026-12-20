"""Bound the complete article, including HTTP retries, independently of the run."""

import time
from contextvars import ContextVar
from contextlib import contextmanager
from dataclasses import dataclass
from education import Unavailable


class Exhausted(Unavailable):
    pass


@dataclass
class Limit:
    deadline: float
    calls: int = 0
    findings: int = 0


current = ContextVar("article_budget", default=None)


@contextmanager
def article(run_end):
    token = current.set(Limit(min(run_end, time.monotonic() + 120)))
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
        if limit.calls >= 6:
            raise Exhausted("article_call_limit")
        limit.calls += 1


def wait(seconds):
    if timeout(seconds) < seconds:
        raise Exhausted("article_timeout")
    time.sleep(seconds)
