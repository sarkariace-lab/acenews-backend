"""How the writer recovers: another headline, another translation, the editor's notes."""

from collections import Counter
from types import SimpleNamespace

import pytest

import education as edu
from acenews import editor as E, hindi, study

SOURCE = (
    "The Union Cabinet approved a national mission on critical minerals with an outlay of "
    "Rs 16,300 crore. The mission will run for seven years and support exploration abroad."
)
GUARD = E.Guard("Cabinet clears critical minerals mission worth Rs 16,300 crore", SOURCE)


def test_first_alternative_that_keeps_the_rules_replaces_a_bad_headline():
    edit = dict(
        title="Cabinet clears critical minerals mission worth Rs 16,300 crore",
        story_title="Seven-year minerals mission gets approval",
    )
    study.choose_headlines(
        edit,
        [
            "Mission worth Rs 99,999 crore approved for minerals",
            "[[N1]] approved for minerals",
            "Seven-year minerals mission gets approval",
            "New national mission to secure key minerals approved.",
        ],
        GUARD,
        SOURCE,
    )
    # Not the invented figure, not a leftover marker, not the card's own title.
    assert edit["title"] == "New national mission to secure key minerals approved"
    assert edit["story_title"] == "Seven-year minerals mission gets approval"


def test_good_headlines_and_missing_options_are_left_alone():
    edit = dict(
        title="National mission to secure key minerals gets approval",
        story_title="Seven-year push for mineral exploration abroad",
    )
    for options in (["Something else about minerals entirely here"], None, "text", [None, 4, ""]):
        before = dict(edit)
        study.choose_headlines(edit, options, GUARD, SOURCE)
        assert edit == before


def test_repeated_card_title_gets_its_own_wording():
    edit = dict(
        title="National mission to secure key minerals gets approval",
        story_title="National mission to secure key minerals gets approval",
    )
    study.choose_headlines(edit, ["Seven-year push for mineral exploration abroad"], GUARD, SOURCE)
    assert edit["title"] == "National mission to secure key minerals gets approval"
    assert edit["story_title"] == "Seven-year push for mineral exploration abroad"


class Desk:
    """A translator and an editor with fixed answers. Records which prompt was used."""

    def __init__(self, local, *remote):
        self.stats = Counter()
        self.remaining = 50
        self.asked = []
        self.remote = list(remote)
        self.translator = SimpleNamespace(translate=lambda s: local.get(s, "गलत"))

    def expired(self):
        return False

    def ask(self, prompt, data, schema):
        self.asked.append((prompt, data))
        answer = self.remote.pop(0)
        return {k: answer[k] for k in schema["properties"]}


EMPTY = {**{k: "" for k in edu.TEXT_FIELDS}, **{k: [] for k in edu.LIST_FIELDS}}
EN = {**EMPTY, "title": "Court has 38 judges now", "key_facts": ["Justice Asha Menon took oath on Monday."]}
HI = {**EMPTY, "title": "न्यायालय में अब 38 न्यायाधीश", "key_facts": ["न्यायमूर्ति आशा मेनन ने सोमवार को शपथ ली।"]}


@pytest.fixture(autouse=True)
def short_article(monkeypatch):
    monkeypatch.setattr(study, "section_problems", lambda en, hi=False: [])
    monkeypatch.setattr(edu, "validate_translation", lambda en, hi: None)  # the brief is empty here


def test_sound_local_translation_needs_no_remote_call():
    gen = Desk({EN["title"]: HI["title"], EN["key_facts"][0]: HI["key_facts"][0]})
    assert study.translate(gen, EN, ["Asha Menon"]) == HI and gen.asked == []


def test_a_repair_asks_only_for_the_wrong_field_and_says_what_is_wrong():
    wrong = dict(HI, title="न्यायालय में अब 83 न्यायाधीश")
    gen = Desk({}, wrong, HI)
    assert study.translate(gen, EN, ["Asha Menon"]) == HI
    first, second = (data for _, data in gen.asked)
    assert first["problems"] == {} and second["return_only"] == ["title"]
    assert second["english"] == {"title": EN["title"]}
    assert "Missing in Hindi: 38." in second["problems"]["title"]


def test_name_that_stays_unconfirmed_goes_to_the_audit_after_two_tries():
    other = dict(HI, key_facts=["न्यायमूर्ति मेनन ने सोमवार को शपथ ली।"])
    gen = Desk({}, other, other)
    unsure = []
    assert study.translate(gen, EN, ["Asha Menon"], unsure) == other
    assert unsure == ["Asha Menon"] and len(gen.asked) == 2


def test_english_words_left_in_the_hindi_get_one_more_try():
    english = dict(HI, key_facts=["न्यायमूर्ति Asha Menon ने सोमवार को शपथ ली।"])
    gen = Desk({}, english, HI)
    assert study.translate(gen, EN, ["Asha Menon"]) == HI
    assert gen.asked[1][1]["problems"] == {"key_facts": "Write Asha Menon in Devanagari as Hindi newspapers do."}
    # If it stays, the local translator writes the name.
    gen, unsure = Desk({"Asha Menon": "आशा मेनन"}, english, english), []
    assert study.translate(gen, EN, ["Asha Menon"], unsure) == HI and unsure == []
    # Readable all the same, so it does not end the article or need the audit.
    gen, unsure = Desk({"Asha Menon": "Asha मेनन and Co"}, english, english), []
    assert study.translate(gen, EN, ["Asha Menon"], unsure) == english and unsure == []


@pytest.mark.parametrize(
    "hi, left",
    [
        ("Ministry of Defence ने अनुबंध किया।", "Ministry of Defence"),
        ("State-owned Bharat Electronics Ltd के साथ", "State-owned Bharat Electronics Ltd"),
        ("यह 1.57 lakh crore रुपये है।", "lakh crore"),
        ("EW Systems की खरीद", "EW Systems"),
        ("रक्षा मंत्रालय ने BEL के साथ ₹440 करोड़ का अनुबंध किया।", ""),
        ("75 MSME और RBI, SEBI ने भाग लिया।", ""),
        ("March में 79 नतीजे मिले।", "March"),
    ],
)
def test_english_words_are_found_but_acronyms_may_stay(hi, left):
    assert hindi.english_words(hi) == left


def test_changed_figure_never_passes_however_often_it_is_repeated():
    wrong = dict(HI, title="न्यायालय में अब 83 न्यायाधीश")
    gen = Desk({}, *[wrong] * 9)
    with pytest.raises(ValueError, match="language"):
        study.translate(gen, EN, ["Asha Menon"])


def test_editor_writes_the_notes_when_the_small_model_fails():
    class Gen:
        stats = Counter()

        def __init__(self, error):
            self.error = error

        def extract(self, text, guard):
            raise ValueError(self.error)

        def editor_notes(self, guard):
            return {"what": ["note"]}

    assert study.notes(Gen("invalid_facts"), SOURCE, GUARD) == {"what": ["note"]}
    assert Gen.stats["editor_notes"] == 1
    # A paywalled page is not something another model may summarise.
    with pytest.raises(ValueError, match="restricted"):
        study.notes(Gen("restricted"), SOURCE, GUARD)
