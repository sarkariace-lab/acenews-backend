"""When no Gemini model answers, a slower free model writes on instead of ending the edition."""

from unittest.mock import Mock

import pytest

import current_affairs as news
from acenews import budget, reserve
from test_gemini import OK, gemini, reply  # noqa: F401  (gemini is a fixture)

DAY = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"


@pytest.fixture
def models(gemini, monkeypatch):
    """The two small models and the reserve behind one stand-in for the network."""
    monkeypatch.setattr(reserve, "MODEL", "gemma")
    monkeypatch.setattr(reserve, "_sent", reserve.deque())
    monkeypatch.setattr(reserve, "_off", set())
    monkeypatch.setattr(reserve, "_rest_until", 0)
    return gemini


def test_the_reserve_writes_on_when_the_requests_of_the_day_are_used_up(models):
    answer, waits = models
    asked = answer(lambda model, n: reply(200) if model == "gemma" else reply(429, DAY))
    assert news.request_gemini_with_fallback({}) == (OK, "gemma")
    assert news.request_gemini_with_fallback({}) == (OK, "gemma")
    assert asked == ["first", "second", "gemma", "gemma"] and not any(waits)
    # The edition goes on, and the reserve does not take over from the others.
    assert news.gemini_available() and news._last_reviewer is None


def test_a_busy_model_gets_a_second_chance_before_the_reserve(models):
    answer, waits = models
    asked = answer(lambda model, n: reply(503 if n <= 6 else 200))
    assert news.request_gemini_with_fallback({}) == (OK, "first") and "gemma" not in asked
    asked = answer(lambda model, n: reply(200 if model == "gemma" else 503))
    waits.clear()
    assert news.request_gemini_with_fallback({}) == (OK, "gemma")
    assert news.GEMINI_BUSY_PAUSES[0] in waits and news.GEMINI_BUSY_PAUSES[1] not in waits
    # The next request goes to a quick model again.
    asked = answer(lambda model, n: reply(200))
    assert news.request_gemini_with_fallback({})[0] == OK and "gemma" not in asked


def test_the_reserve_is_asked_when_the_run_has_no_time_to_wait(models, monkeypatch):
    answer, _ = models
    monkeypatch.setattr(news, "_busy_seconds", news.GEMINI_BUSY_LIMIT)
    answer(lambda model, n: reply(200 if model == "gemma" else 503))
    assert news.request_gemini_with_fallback({}) == (OK, "gemma")


def test_a_busy_reserve_is_left_alone_while_others_may_still_answer(models):
    answer, _ = models
    asked = answer(lambda model, n: reply(503) if model == "gemma" or n <= 12 + len(reserve.PAUSES) else reply(200))
    assert news.request_gemini_with_fallback({}) == (OK, "first")
    assert asked.count("gemma") == len(reserve.PAUSES)
    assert reserve.request({}) == (None, None) and asked.count("gemma") == len(reserve.PAUSES)


def test_the_last_model_of_the_day_is_asked_with_patience(models):
    """Two of three tries met a busy model. Giving up early would lose half the stories."""
    answer, waits = models
    asked = answer(lambda model, n: reply(429, DAY) if model != "gemma" else reply(503 if n < 12 else 200))
    assert news.request_gemini_with_fallback({}) == (OK, "gemma") and asked.count("gemma") == 10
    asked = answer(lambda model, n: reply(503))
    waits.clear()
    assert news.request_gemini_with_fallback({}) == (None, None)
    assert asked == ["gemma"] * len(reserve.ALONE_PAUSES) and sum(waits) == sum(reserve.ALONE_PAUSES)
    # The next story asks again at once, or a pause would run through the whole queue.
    asked = answer(lambda model, n: reply(200))
    assert news.request_gemini_with_fallback({}) == (OK, "gemma")
    assert news.gemini_available() and not news.small_model_left()


def test_a_small_model_that_has_requests_again_takes_over_from_a_busy_reserve(models, monkeypatch):
    answer, waits = models
    clock = [5000.0]
    for module in (news, reserve):
        monkeypatch.setattr(module, "time", Mock(monotonic=lambda: clock[0]))
    monkeypatch.setattr(budget, "wait", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(news, "GEMINI_USED_UP_REST", 60)
    asked = answer(lambda model, n: reply(200) if model == "second" and clock[0] > 5060 else reply(503) if model == "gemma" else reply(429, DAY))
    assert news.request_gemini_with_fallback({}) == (OK, "second")
    # Nobody bothers the used-up models before their rest is over.
    assert asked[:3] == ["first", "second", "gemma"] and asked[-2:] == ["first", "second"] and set(asked[2:-2]) == {"gemma"}
    assert clock[0] < 5100 and news.small_model_left()


BOTH = dict(generationConfig=dict(responseSchema=dict(properties=dict(primary_ids={}, acts={}))))


def test_the_reserve_is_spared_the_plan_together_with_the_sheet(models):
    """Ten tries got no answer. The caller then asks for the two parts one after the other."""
    answer, waits = models
    asked = answer(lambda model, n: reply(200) if model == "gemma" else reply(429, DAY))
    assert news.request_gemini_with_fallback(BOTH) == (None, None) and "gemma" not in asked and not waits
    assert news.request_gemini_with_fallback({}) == (OK, "gemma")


def test_nobody_waits_long_for_what_can_be_asked_in_two_parts(models):
    answer, waits = models
    asked = answer(lambda model, n: reply(200) if model == "gemma" else reply(503))
    assert news.request_gemini_with_fallback(BOTH) == (None, None) and "gemma" not in asked
    assert [w for w in waits if w >= 20] == [news.GEMINI_BUSY_PAUSES[0]]
    # A small model that is back after the first wait still answers both.
    news.GEMINI_CIRCUIT_STATE.clear()
    asked = answer(lambda model, n: reply(503 if n <= 6 else 200))
    assert news.request_gemini_with_fallback(BOTH)[0] == OK


def test_nobody_waits_for_a_large_model_once_the_small_ones_are_used_up(models, monkeypatch):
    """A large model has 20 requests a day and may stay busy for hours."""
    answer, waits = models
    monkeypatch.setattr(news, "GEMINI_MODELS", ["first", "second", "large"])
    monkeypatch.setattr(news, "GEMINI_SCARCE_MODELS", ("large",))
    monkeypatch.setattr(reserve, "_rest_until", reserve.time.monotonic() + 1000)
    replies = dict(gemma=reply(200), large=reply(503))
    asked = answer(lambda model, n: replies.get(model) or reply(429, DAY))
    for _ in range(3):
        assert news.request_gemini_with_fallback({}) == (OK, "gemma")
    assert asked.count("large") <= 6 and max(waits) < 5
    # Without a reserve the large model is all there is, and the request waits for it as before.
    monkeypatch.setattr(reserve, "MODEL", "")
    assert news.request_gemini_with_fallback({}) == (None, None) and news.GEMINI_BUSY_PAUSES[0] in waits


def test_a_request_that_it_cannot_read_does_not_switch_it_off(models):
    answer, _ = models
    asked = answer(lambda model, n: reply(400))
    assert reserve.request({}, True, True) == (None, None) and asked == ["gemma"]
    answer(lambda model, n: reply(200))
    assert reserve.request({}) == (OK, "gemma")


def test_a_silent_reserve_does_not_hold_up_the_run(models, monkeypatch):
    answer, _ = models
    clock = [1000.0]
    monkeypatch.setattr(reserve, "time", Mock(monotonic=lambda: clock[0]))

    def silent(model, n):
        clock[0] += reserve.ONE_TRY
        raise news.requests.ReadTimeout()

    asked = answer(silent)
    assert reserve.request({}) == (None, None) and len(asked) == 2


def test_a_retired_reserve_ends_the_edition_as_before(models):
    answer, _ = models
    asked = answer(lambda model, n: reply(404) if model == "gemma" else reply(429, DAY))
    assert news.request_gemini_with_fallback({}) == (None, None)
    assert asked.count("gemma") == 1 and not news.gemini_available()


def test_without_a_reserve_nothing_changes(models, monkeypatch):
    answer, _ = models
    monkeypatch.setattr(reserve, "MODEL", "")
    asked = answer(lambda model, n: reply(429, DAY))
    assert news.request_gemini_with_fallback({}) == (None, None)
    assert asked == ["first", "second"] and not news.gemini_available()


def test_the_request_is_put_in_its_terms():
    payload = dict(contents=[1], generationConfig=dict(maxOutputTokens=60000, temperature=0.1, thinkingConfig={"thinkingLevel": "medium"}))
    config = reserve.adapted(payload)["generationConfig"]
    assert config == dict(maxOutputTokens=16384, temperature=0.1, thinkingConfig={"thinkingLevel": "minimal"})
    assert payload["generationConfig"]["maxOutputTokens"] == 60000


def test_it_keeps_to_the_text_that_a_minute_allows(monkeypatch):
    monkeypatch.setattr(reserve, "_sent", reserve.deque([(100.0, 9000), (110.0, 4000)]))
    assert reserve.room(2000, 120) == 0
    assert reserve.room(5000, 120) == 41  # when the first request is a minute old
    assert reserve.room(14000, 120) == 51
    assert reserve.room(14000, 172) == 0 and not reserve._sent
    assert reserve.size(dict(a="abcd" * 100)) < 120 < 190 < reserve.size(dict(a="जाँच" * 100))


def test_a_busy_model_has_read_nothing_and_a_full_minute_is_waited_for(models):
    """With 7,000 tokens a try, the third one after two refusals waited a minute for nothing."""
    answer, waits = models
    payload = dict(contents="word " * 5600)
    asked = answer(lambda model, n: reply(503 if n < 4 else 200))
    assert reserve.request(payload, True, True) == (OK, "gemma") and len(asked) == 4 and max(waits) < 10
    assert reserve.room(9000, reserve.time.monotonic()) > 50
    reserve._sent.clear()
    waits.clear()
    asked = answer(lambda model, n: reply(429 if n < 2 else 200))
    assert reserve.request(payload, True, True) == (OK, "gemma") and len(asked) == 2 and max(waits) > 50


def test_a_request_that_is_too_long_for_it_is_not_sent(models):
    answer, _ = models
    asked = answer(lambda model, n: reply(200))
    assert reserve.request(dict(contents="word " * 20000)) == (None, None) and not asked


def test_the_article_does_not_pay_for_the_time(models, monkeypatch):
    """An answer takes half a minute and more, and an article needs about ten of them."""
    answer, _ = models
    clock = [1000.0]
    monkeypatch.setattr(reserve, "time", Mock(monotonic=lambda: clock[0]))
    monkeypatch.setattr(budget, "time", Mock(monotonic=lambda: clock[0]))

    def slow(model, n):
        clock[0] += 90
        return reply(200)

    answer(slow)
    with budget.article(clock[0] + 5000):
        clock[0] += budget.ARTICLE_SECONDS - 20
        assert reserve.request({}) == (OK, "gemma")
        assert budget.timeout() == 20  # as much as before
    with budget.article(clock[0] + 100):
        reserve.request({})
        assert budget.timeout() == 10  # never beyond the end of the run
        with pytest.raises(budget.Exhausted):
            clock[0] += 10
            reserve.request({})


def test_static_gk_is_left_out_when_only_the_reserve_is_left(monkeypatch):
    """It takes two requests an article. At a minute each the next story is worth more."""
    from acenews import acebrain, study
    from test_acebrain import run

    points = [dict(kind=sorted(study.STATIC_KINDS)[0], en=en, hi=hi) for en, hi in (
        ("The Water Act of 1974 set up the pollution control boards.", "जल अधिनियम 1974 ने प्रदूषण नियंत्रण बोर्ड बनाए।"),
        ("The Central Ground Water Board works under the Jal Shakti ministry.", "केंद्रीय भूजल बोर्ड जल शक्ति मंत्रालय के अधीन है।"))]
    for quick in (True, False):
        monkeypatch.setattr(acebrain.AceBrain, "quick", lambda self: quick)
        g, article, _ = run(points=points)
        assert article["status"] == "published" and any(c.args[0] == study.STATIC_GK for c in g.ask.call_args_list) is quick
