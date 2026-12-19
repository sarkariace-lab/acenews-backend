from acenews.pipeline import *
from acenews.editor import FIELDS
from unittest.mock import Mock

ROW = dict(
    title="Coastal college announces student pass rates",
    source="Example",
    link="https://example.org/a",
    id="one",
    date="2026-11-01",
)
RAW = "The training college on the coast confirmed on Tuesday that a total of 82 students had cleared their final assessments during June."
F = {k: [] for k in FIELDS}
F.update(
    who=["Coastal College"],
    what=["82 successful candidates"],
    when=["June"],
    numbers=["82"],
)


def synthetic():
    gen = Mock()
    gen.ask.side_effect = [
        F,
        dict(
            title="June assessments yield 82 successful candidates",
            story_title="June exams see 82 qualify",
            brief="Coastal College recorded 82 passes in its June examinations.",
            background="Coastal College recorded 82 passes in its June examinations.",
            exam_relevance="Common Prelims theme.",
            key_facts=[],
            quick_revision=[],
        ),
    ]
    gen.translate.side_effect = lambda en, **kw: {
        k: (
            (
                "जून में 82 विद्यार्थी सफल हुए"
                if k == "title"
                else "कोस्टल कॉलेज की जून की परीक्षाओं में 82 विद्यार्थी सफल हुए।"
            )
            if v
            else v
        )
        for k, v in en.items()
    }
    a, p = process(
        ROW, RAW, gen, resolve=lambda a: M.legacy(M.generated("general", "one"))
    )
    assert gen.ask.call_args_list[1].args[1] == F
    assert not gen.quiz.called
    return a, p


def test_low():
    a, p = synthetic()
    assert a["status"] == "published", a
    assert (
        not a["hero_eligible"]
        and not a["exam_relevance"]
        and not a["background"]
        and not a["quick_revision"]
    )
    assert a["quiz"] is None and a["quiz_status"] is None
    assert "source_title" not in a and RAW not in str(p)
    assert E.duplicate(a["title"], F, [(a["title"], F)])


def test_queue_and_selection(monkeypatch):
    from acenews import publication as pub
    from datetime import datetime

    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    db = Mock()
    db.collection.return_value.select.return_value.stream.return_value = []
    db.collection.return_value.order_by.return_value.limit.return_value.select.return_value.stream.return_value = []
    db.collection.return_value.where.return_value.select.return_value.stream.return_value = []
    gen = Mock(remaining=10)
    run = pub.Run(db, gen)
    monkeypatch.setattr(pub, "generate", lambda *a, **kw: synthetic())
    save = Mock()
    monkeypatch.setattr(pub.S, "save", save)
    row = run.process({**ROW, "datetime": datetime.now()})
    pub.commit_selected(db, [row])
    assert save.called and "_private" not in save.call_args.args[2]
    assert not run.process(ROW)["_quality_pass"]


def test_semantic_review_checks_back_translation():
    from unittest.mock import Mock
    import pytest

    a, _ = synthetic()
    gen = edu.Generator(Mock())
    en = a["localizations"]["en"]
    hi = a["localizations"]["hi"]
    gen.ask = Mock(
        side_effect=[
            hi,
            {"valid": True, "back_translation": ["The training college on the coast"]},
        ]
    )
    with pytest.raises(ValueError, match="back translation overlap"):
        gen.translate(en, facts=F, check=E.Guard(ROW["title"], RAW).ok)


def test_repeated_field_or_image_spoof_cannot_pass():
    a, _ = synthetic()
    report = publish_gate(
        dict(
            a,
            background=a["brief"],
            _guard=E.Guard(ROW["title"], RAW),
            _facts=F,
            image_url="https://publisher.example/x",
        )
    )
    assert not report["passed"]
    assert {"image", "distinct_sections"} <= set(report["reasons"])


def test_deep_reader_never_renders_body_twice():
    facts = {**F, "what": ["equipment calibration", "river sampling", "survey funding"]}
    d = dict(
        brief="The city opened a new river station this week.",
        content="Equipment calibration took place before launch.",
        background="Equipment calibration took place before launch.",
        key_facts=["Sampling begins after the rains."],
    )
    out = sections(d, facts, True)
    assert out["content"] and not out["background"] and out["key_facts"]
    d["content"] = ""
    moved = sections(d, facts, True)
    assert moved["content"] == out["content"] and not moved["background"]
    assert distinct(dict(moved, brief=d["brief"]))
