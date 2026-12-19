import pytest
from acenews.editor import *

TITLE = "River labs launch a new water testing project"
RAW = "A pilot opened on Monday near the river where engineers collected water samples. One visitor said “clearer than ever” during the launch."


def test_overlap():
    g = Guard(TITLE, RAW)
    assert not g.ok(
        "Engineers collected water samples near the river where engineers worked."
    )
    assert not g.ok("Water is clearer than ever today.")
    assert Guard("Update", "Members of North Delta River Council met").ok(
        "North Delta River Council met"
    )
    assert not g.ok("Engineers collected water samples today.")


@pytest.mark.parametrize(
    "bad",
    [
        TITLE,
        TITLE + " today",
        "A monitoring system for",
        "River quality improves…",
        "Supreme Court bans construction in entire 100-year",
    ],
)
def test_title(bad):
    assert not headline(bad, Guard(TITLE, RAW), 90)


def test_filler():
    assert not safe("Common Prelims theme.")
    assert not safe("Note the Article, Act or constitutional body involved.")
    assert not safe("Quiz preparation is pending")
    assert repeats("Sampling starts in April", ["In April sampling starts at sunrise"])


def test_score():
    assert score("College pass rate rises after budget")[0] < 40
    assert score("Supreme Court reviews the Constitution")[0] >= 70


def test_local_arrests_are_not_hero_material():
    assert score("Seven arrested in a local dispute near a bank")[0] < C.EXAM


def test_actual_page_headline_and_trimmed_quotes():
    guard = Guard(
        "Short feed descriptor",
        "A participant said “the whole valley will remain dry until May”.",
        ["Water shortage affects entire valley"],
    )
    assert not headline("Entire valley affected by water shortage", guard, 90)
    assert not guard.ok("The reservoirs will remain dry this month.")


def test_standalone_missing_model_is_held(monkeypatch):
    import current_affairs

    monkeypatch.setattr(current_affairs, "GEMINI_API_KEY", "")
    held = current_affairs.process_article({"title": TITLE, "rss_summary": RAW})
    assert held["status"] == "held" and "title" not in held and RAW not in str(held)
