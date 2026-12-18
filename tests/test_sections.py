from repair_sections import *


def record():
    en = edu.english(
        dict(
            title="Budget allocates new river funding",
            brief="The budget funds better water monitoring across the region.",
            what_happened="The budget funds better water monitoring across the region.",
            background="Local laboratories previously checked samples only during winter.",
            key_facts=[
                "New stations will include automated pressure sensors.",
                "New stations will include automated pressure sensors.",
            ],
            exam_relevance="Aspirants should note these figures.",
            revision_points=["Revise the budget."],
        )
    )
    en["content"] = edu.compose_localized_content(en)
    return dict(
        en,
        is_active=True,
        category="Economy",
        source="Example",
        link="https://example.org/one",
        localizations={"en": en},
    )


def test_dedup_and_facts():
    row = record()
    result = plan(row)
    assert result["hero_eligible"] and not result.get("status")
    assert result["content"] == row["background"] and not result["background"]
    assert not result["what_happened"] and not result["exam_relevance"]
    assert len(result["key_facts"]) == 1 and not result["revision_points"]
    assert not plan({**row, **result})
    assert "image" not in result


def test_low_is_not_a_hero():
    row = record()
    row.update(
        title="Local college pass rate",
        brief="Students celebrated the new local college results this week.",
    )
    result = plan(row)
    assert (
        not result["is_active"]
        and result["quiz"] is None
        and not result["hero_eligible"]
    )


def test_section_corroboration_alone_is_insufficient():
    assert E.score("A training session was cancelled", "Sports")[0] < C.EXAM
    assert E.score("Olympic champion returns", "Sports")[0] >= C.HERO
    assert E.score("Local college pass rate climbs", "Science")[0] < C.EXAM
