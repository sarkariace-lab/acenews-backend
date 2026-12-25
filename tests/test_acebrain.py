"""Run the real news path with isolated model boundaries and no account credentials."""

from unittest.mock import Mock
import pytest
from acenews import acebrain as A, pipeline as P, media as M, publication, editor
from test_originality import ROW, SOURCE as EXCERPT, TITLE, LEDE

from acenews import study
from copy import deepcopy
from test_education import fixture

# Use full-length synthetic reporting for the study path. The short excerpt
# still exercises older low-level originality checks independently.
SOURCE = EXCERPT + "".join(
    f" The project log for the {area} district includes field observations about local access, water quality and the seasonal use of pumps."
    for area in "north south east west central upper lower coastal highland valley lakeside".split()
)
NOTES = """- Six river sampling stations for villages
- District laboratory tests 84 readings
- Unsafe readings trigger warning without monthly reports
- March review finds 79 usable readings
- Invalid claim of 93 sites"""
DRAFT = "Title: Village water checks\nSummary: Weekly sampling.\nBody: River monitoring.\nFact: March review.\nRevise: Which month?"
REF = dict(
    label="World Bank",
    url="https://documents.worldbank.org/curated/en/12",
    date="2025",
    text="A sampling programme at six public stations provided a baseline for the laboratory.",
)
PLAN = dict(
    context_source=1,
    connection="A fixed sampling site gives the lab a baseline for tracking changes.",
    context_detail="sampling",
    names=[],
    numbers=["79"],
    dates=["March"],
)
REVIEW = dict(
    approved=True,
    exact_details=True,
    context_supported=True,
    problems=[],
    fact_checks=[True] * 3,
)
EDIT = dict(
    title="Six river stations to monitor remote villages",
    story_title="Village water checks get six stations",
    brief="Six stations will track river conditions for remote villages. The district laboratory will use weekly samples to check for contamination and let each council know when a supply becomes unsafe. The timing of the warning is crucial for people deciding whether to collect water.",
    paragraphs=[
        "A technician starts by checking the sample label against the location of the well. A result makes sense only if a council can tell which neighbourhood it covers. Sending the finding to the wrong place would give one village false confidence while another would receive a warning it did not need.",
        "A weekly schedule helps the laboratory compare results from the same place over time. A rise in a reading can prompt a closer look at conditions around that well. It does not by itself establish that an illness in the village came from that water supply.",
        "For a family collecting water on the day a test fails, the useful information is whether to use that source now. A report issued later may still help planners spot a pattern, but it arrives too late for a decision that needs to be made that morning. The public warning and the monthly review therefore serve different purposes.",
    ],
    what_happened="The laboratory changed the way it notifies the council, moving from periodic reports to a warning after an unsafe result.",
    background="A sampling station is a fixed location used to collect water for analysis. Returning to that location helps distinguish a change over time from differences between wells.",
    why_it_matters="A fast warning gives families time to look for another supply before filling their containers for the day.",
    exam_relevance="Distinguish monitoring from treatment. Testing can detect a problem in the supply, whereas removing the contaminant requires a separate intervention at the source.",
    evidence=[
        dict(fact="The laboratory accepted 79 readings in March.", source=0),
        dict(fact="The village sampling programme covers six stations.", source=1),
        dict(
            fact="Monthly reports give way to alerts after unsafe readings.", source=0
        ),
    ],
    revision=[
        dict(
            question="Which authority receives warnings?",
            answer="The local council does.",
        ),
        dict(question="What can sampling reveal?", answer="A change in water quality."),
        dict(
            question="Does testing remove pollutants?",
            answer="Treatment is a separate step.",
        ),
    ],
)
# Length and field-alignment fixture only. Real IndicTrans2 exercises run in model-check.
HI = dict(
    title="गाँवों में नदी की जाँच के छह केंद्र",
    brief="दूरदराज के गाँवों को अब पानी की जाँच के लिए छह केंद्र मिलेंगे। नमूने की जाँच करके नतीजा आने पर प्रयोगशाला संबंधित गाँव को सूचना भेजेगी।",
    content="गाँव के कुएँ पर काम करने वाली टीम जाँच से पहले नमूने की पहचान करती है। नतीजा उसी जगह के लोगों को भेजना ज़रूरी है जहाँ से पानी लिया गया था। नमूना गलत जगह से जोड़ने पर सूचना गलत परिवारों को पहुँच सकती है।\n\nसाप्ताहिक जाँच से अलग समय पर लिए गए नमूनों के नतीजों में फर्क समझ आता है। यह जानने के लिए कि कोई बीमार क्यों पड़ा दूसरी जानकारी भी चाहिए।\n\nसुबह पानी लाने जा रहे परिवार को उसी समय जोखिम की सूचना मिलने पर दूसरा कुआँ चुनने का मौका मिलता है। बाद में आने वाली रिपोर्ट योजना बनाने में काम आती है।",
    what_happened="प्रयोगशाला अब खराब नतीजा आते ही गाँव की परिषद को चेतावनी भेजेगी।",
    background="नदी से बार बार एक ही जगह से पानी लेने पर समय के साथ हुए बदलाव का पता चलता है।",
    why_it_matters="समय से सूचना मिलने पर लोग दूसरा सुरक्षित स्रोत तलाश सकते हैं।",
    exam_relevance="जाँच और शोधन का अंतर समझें। जाँच प्रदूषण बताती है और शोधन उसे हटाता है।",
    key_facts=[
        "मार्च में प्रयोगशाला ने 79 नतीजे स्वीकार किए।",
        "नदी के पास छह केंद्र नमूने लेंगे।",
        "मासिक रिपोर्ट की जगह अब तत्काल सूचना मिलेगी।",
    ],
    revision_points=[
        "सूचना किसके पास जाएगी? → गाँव की परिषद को।",
        "नमूने से क्या पता चलता है? → पानी की गुणवत्ता में बदलाव।",
        "क्या जाँच से प्रदूषण हटता है? → उसके लिए शोधन चाहिए।",
    ],
)


def run(
    edit=None,
    hi=None,
    review=None,
    quiz=True,
    extra=(REF,),
    plan=None,
    row=ROW,
    source=SOURCE,
    repaired_brief=None,
    mended=None,
    points=None,
    sheet=None,
):
    """mended: answers of the correction, each a list of parts. sheet: the model's rows for the data sheet."""
    g = A.AceBrain(
        None,
        infer=Mock(
            side_effect=[
                NOTES,
                DRAFT,
            ]
        ),
        translator=Mock(),
    )
    g.translator.translate.side_effect = lambda s: "प्रारूप"

    def ask(prompt, data, schema, **options):
        if prompt.startswith("Repair this one sentence"):
            assert set(data) == {"sentence", "source_sentence", "expected"}
            return {"sentence": data["sentence"]}
        if prompt == study.BRIEF:
            return {
                "brief": repaired_brief
                or (
                    EDIT["brief"] if isinstance(edit, list) else (edit or EDIT)["brief"]
                )
            }
        if prompt == study.STATIC_GK and points is not None:
            return dict(points=points)
        if prompt.startswith(study.mending.MEND):
            return dict(parts=deepcopy(mended.pop(0)) if mended else [])
        if prompt.startswith((study.AUDITOR, study.SINGLE_AUDIT)):
            prompt = study.AUDITOR
        if prompt.startswith((study.EDIT, study.SINGLE_EDIT)):
            prompt = study.EDIT
        if prompt.startswith(study.precision.PLAN):
            goal = plan if plan is not None else dict(PLAN, context_source=len(extra))
            primary = {value: key for key, value in data["primary"].items()}
            selected = next(
                (
                    k
                    for k, v in data["context"].items()
                    if v["source"] == goal["context_source"]
                    and v["detail"] == goal["context_detail"]
                ),
                "NONE",
            )
            return dict(
                primary_ids=[
                    primary.get(v, "bad_id") for v in study.precision.anchors(goal)
                ],
                context_id=selected,
                connection=goal["connection"],
                # The first request for a plan brings the data sheet along.
                **(deepcopy(sheet or {}) if prompt.endswith(study.datadesk.SHEET) else {}),
            )
        if prompt == study.datadesk.SHEET:
            return deepcopy(sheet or {})
        if prompt == study.HINDI and isinstance(hi, list):
            return deepcopy(hi.pop(0))
        if prompt == study.EDIT and isinstance(edit, list):
            return deepcopy(edit.pop(0))
        if prompt == study.AUDITOR and isinstance(review, list):
            return deepcopy(review.pop(0))
        return deepcopy(
            {
                study.EDIT: EDIT if edit is None else edit,
                study.HINDI: HI if hi is None else hi,
                study.AUDITOR: REVIEW if review is None else review,
            }[prompt]
        )

    g.ask = Mock(side_effect=ask)

    def questions(article, focus=False):
        if not quiz:
            return None
        qs = fixture()[2]
        for q, answer, evidence in zip(
            qs,
            ["laboratory", "council", "well", "monitoring", "warnings"],
            [
                article["brief"],
                EDIT["what_happened"],
                EDIT["paragraphs"][0],
                EDIT["exam_relevance"],
                EDIT["revision"][0]["question"],
            ],
        ):
            q["source_evidence"] = evidence
            q["localizations"]["en"]["options"][0] = answer
            q["localizations"]["hi"]["options"][0] = "उत्तर"
        return qs

    g.quiz = Mock(side_effect=questions)
    a, p = P.process(
        {**row, "category": "Economy", "title": TITLE + " under budget scheme"},
        source,
        g,
        research=Mock(for_story=Mock(return_value=extra)) if extra else None,
        resolve=lambda a: M.legacy(M.generated("general", "mock")),
    )
    return g, a, p


def test_news_uses_only_notes_then_translation_then_audit():
    gen, a, p = run()
    assert a["status"] == "published" and a["is_active"], (a, gen.stats)
    assert (
        study.validate_saved(a) and a["localizations"]["hi"]["content"] == HI["content"]
    )
    assert (
        gen.infer.call_args_list[0].args[1] == SOURCE
        and gen.infer.call_count == 2
        and REF["text"] not in str(gen.infer.call_args_list[-1].args[1])
        and gen.infer.call_args_list[-1].args[1][: len(p["facts"]["what"])]
        == p["facts"]["what"]
    )
    assert "93" not in str(p["facts"]) and LEDE not in str(a) and TITLE not in str(a)
    assert gen.ask.call_args_list[1].args[1]["draft"] == DRAFT
    assert gen.translator.translate.called and gen.quiz.called
    assert audit_call(gen.ask).args[1]["hindi"] == HI


@pytest.mark.parametrize(
    "change",
    [
        dict(edit=dict(EDIT, paragraphs=[LEDE])),
        dict(edit=dict(EDIT, title=TITLE + " under budget scheme")),
        # The only sentence of its section, so it cannot simply be left out.
        dict(edit=dict(EDIT, what_happened=EDIT["what_happened"].replace("the council", "900 councils"))),
        dict(edit=dict(EDIT, brief="One very short sentence.")),
        dict(edit=dict(EDIT, background="")),
        dict(edit=dict(EDIT, why_it_matters="")),
        dict(edit=dict(EDIT, exam_relevance="")),
        dict(edit=dict(EDIT, revision=[])),
        dict(edit=dict(EDIT, evidence=EDIT["evidence"][:2])),
        dict(edit=dict(EDIT, paragraphs=[EDIT["paragraphs"][0]] * 3)),
        dict(
            edit=dict(
                EDIT,
                paragraphs=[
                    LEDE + " " + EDIT["paragraphs"][0],
                    *EDIT["paragraphs"][1:],
                ],
            )
        ),
        dict(
            hi=dict(
                HI, key_facts=["मार्च में 72 माप स्वीकार किए गए।", *HI["key_facts"][1:]]
            )
        ),
        dict(review=dict(REVIEW, approved=False)),
        dict(review=dict(REVIEW, context_supported=False)),
        dict(review=dict(REVIEW, exact_details=False)),
        dict(review=dict(REVIEW, fact_checks=[True, False, True])),
        dict(review=dict(REVIEW, problems=["overgeneralized survey"])),
        dict(quiz=False),
    ],
)
def test_fail_closed(change, monkeypatch):
    monkeypatch.setenv("ACENEWS_REQUIRE_QUIZ", "1")
    gen, a, _ = run(**change)
    assert a["status"] == "held" and "title" not in a
    if "edit" in change:
        assert not gen.translator.translate.called


def test_thin_and_copied_notes_never_reach_writer():
    g = A.AceBrain(None, infer=Mock(return_value=LEDE), translator=Mock())
    with pytest.raises(ValueError, match="thin_source"):
        g.extract("Just a headline", editor.Guard(TITLE, SOURCE))
    assert not g.infer.called
    with pytest.raises(ValueError, match="invalid_facts"):
        g.extract(SOURCE, editor.Guard(TITLE, SOURCE))
    assert g.infer.call_count == 2


def test_rejected_story_does_not_consume_document_id(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "news@example.org")
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    db = Mock()
    db.collection.return_value.select.return_value.stream.return_value = []
    db.collection.return_value.order_by.return_value.limit.return_value.select.return_value.stream.return_value = (
        []
    )
    db.collection.return_value.where.return_value.select.return_value.stream.return_value = (
        []
    )
    job = publication.Run(db, Mock(remaining=10))
    monkeypatch.setattr(
        publication, "generate", lambda *a, **kw: (P.held("network"), {})
    )
    save = Mock()
    monkeypatch.setattr(publication.S, "save", save)
    assert not job.process(ROW)["_quality_pass"]
    save.assert_not_called()


def test_public_boundary_refuses_source_payload(monkeypatch):
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    _, a, p = run()
    with pytest.raises(ValueError, match="public_source_material"):
        publication.commit_selected(
            Mock(), [dict(a, _private=p, _quality_pass=True, rss_summary=SOURCE)]
        )


def test_old_two_line_draft_cannot_pass():
    g = A.AceBrain(
        None,
        infer=Mock(return_value="Title: News\nSummary: Short.\nBody: Only two lines."),
    )
    with pytest.raises(ValueError, match="incomplete_generation"):
        g.draft({"what": ["field notes"]})


def test_hindi_words_do_not_collapse_to_consonants():
    assert editor.words("पानी की गुणवत्ता।") == ["पानी", "की", "गुणवत्ता"]
    assert not editor.repeats(
        "नदी की सफाई जारी है।", ["मौसम विभाग ने बारिश की चेतावनी दी है।"]
    )
    assert editor.repeats("नदी की सफाई जारी है।", ["नदी की सफाई जारी है।"])


def test_reviewed_story_round_trips_through_firestore_transaction(monkeypatch):
    from acenews import storage
    from test_education import DB, Snapshot, transactional

    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    monkeypatch.setattr(storage.firestore, "transactional", transactional)
    monkeypatch.setattr(
        Snapshot, "exists", property(lambda s: s.data is not None), raising=False
    )
    db = DB()
    _, a, p = run()
    publication.commit_selected(db, [dict(a, _private=p, _quality_pass=True)])
    saved = db.data["current_affairs/" + ROW["id"]]
    assert saved["is_active"] and saved["publish_state"] == "published"
    assert saved["localizations"]["hi"]["brief"] == HI["brief"]
    assert saved["translation_status"] == "ready" and saved["link"] == ROW["link"]
    assert "source_title" not in saved and SOURCE not in str(db.data)
    assert db.data["_article_sources/" + ROW["id"]]["source_title"] == p["source_title"]


def test_one_failing_article_does_not_cost_the_rest_of_the_edition(monkeypatch, capsys):
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    _, a, p = run()
    good = dict(a, _private=p, _quality_pass=True)
    late = dict(good, id="late")
    broken = dict(good, id="broken", rss_summary=SOURCE)
    write = Mock(side_effect=lambda db, uid, *_: (_ for _ in ()).throw(RuntimeError("stale_write")) if uid == "late" else None)
    monkeypatch.setattr(publication.S, "save", write)
    assert publication.commit_selected(Mock(), [late, broken, good]) == [good]
    out = capsys.readouterr().out
    assert "ARTICLE NOT SAVED late stale_write" in out and "TOTAL ARTICLES SAVED 1" in out
    assert "ARTICLE NOT SAVED broken public_source_material" in out and SOURCE not in out
    # Nothing saved at all is an error the run must show.
    with pytest.raises(RuntimeError, match="stale_write"):
        publication.commit_selected(Mock(), [late])


def test_edition_never_saves_an_article_of_the_old_format(monkeypatch, capsys):
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    _, a, p = run()
    good = dict(a, _private=p, _quality_pass=True)
    old = dict(good, id="old", explanation_mode="facts", content_version="facts_v1")
    write = Mock()
    monkeypatch.setattr(publication.S, "save", write)
    assert publication.commit_selected(Mock(), [old, good], edition=True) == [good]
    assert write.call_count == 1 and "ARTICLE NOT SAVED old unreviewed_edition" in capsys.readouterr().out


def test_no_phantom_success_on_empty_feeds(monkeypatch):
    import current_affairs as news

    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    monkeypatch.setenv("CONTACT_EMAIL", "test@example.org")
    monkeypatch.setattr(news, "GEMINI_API_KEY", "fixture")
    db = Mock()
    db.collection.return_value.select.return_value.stream.return_value = []
    db.collection.return_value.order_by.return_value.limit.return_value.select.return_value.stream.return_value = (
        []
    )
    db.collection.return_value.where.return_value.select.return_value.stream.return_value = (
        []
    )
    monkeypatch.setattr(news, "initialize_firebase", lambda: db)
    monkeypatch.setattr(news, "RSS_SOURCES", [])
    monkeypatch.setattr(news, "NEWS_SITEMAPS", [])
    save = Mock()
    monkeypatch.setattr(publication.S, "save", save)
    with pytest.raises(RuntimeError, match="Zero articles"):
        news.main()
    save.assert_not_called()


def test_feed_promotions_and_stock_tips_are_excluded():
    from acenews.fetch import clean

    text = "Weekly sampling begins in April. Get the latest market news on Telegram. Follow us for more."
    assert clean(text) == "Weekly sampling begins in April."
    assert not editor.safe("Investors should consider two banks for potential gains.")
    assert not editor.safe("Stocks to watch this week")
    assert editor.safe(
        "The central bank reported higher deposits from retail investors."
    )


def test_available_reviewer_is_reused_for_the_rest_of_the_run(monkeypatch):
    import current_affairs as news

    monkeypatch.setattr(news, "_last_reviewer", None)
    monkeypatch.setattr(news, "GEMINI_CIRCUIT_STATE", {})
    monkeypatch.setattr(news, "GEMINI_MODELS", ["primary", "second", "third"])
    assert news.get_enabled_gemini_models()[0] == "primary"
    news.mark_gemini_success("third")
    assert news.get_enabled_gemini_models() == ["third", "primary", "second"]


def test_duplicate_reads_are_bounded_to_feed_and_recent_stories():
    from acenews import storage

    db = Mock()
    col = db.collection.return_value
    col.where.return_value.select.return_value.stream.return_value = [Mock(id="a")]
    ids = [str(i) for i in range(63)] * 2
    assert storage.existing_articles(db, ids) == {"a"}
    assert [len(c.kwargs["filter"].value) for c in col.where.call_args_list] == [
        30,
        30,
        3,
    ]
    recent = col.order_by.return_value.limit.return_value
    recent.select.return_value.stream.return_value = [
        Mock(id="a", to_dict=lambda: {"status": "published"}),
        Mock(id="b", to_dict=lambda: {"status": "held"}),
    ]
    db.get_all.return_value = [
        Mock(
            id="a",
            to_dict=lambda: {"title": "Verified", "facts": {"what": ["new event"]}},
        )
    ]
    assert set(storage.prior_articles(db)) == {"a"}
    col.order_by.return_value.limit.assert_called_once_with(200)
    assert len(db.get_all.call_args.args[0]) == 1
    col.select.assert_not_called()


def test_transient_quota_backoff_never_returns_partial_blocklist(monkeypatch):
    from acenews import storage

    sleep = Mock()
    monkeypatch.setattr(storage.time, "sleep", sleep)
    db = Mock()
    query = db.collection.return_value.select.return_value
    exhausted = storage.ResourceExhausted("limit")
    query.stream.side_effect = [exhausted, [Mock(id="blocked")]]
    assert storage.blocklist(db) == {"blocked"}
    sleep.assert_called_once_with(15)
    query.stream.side_effect = exhausted
    with pytest.raises(storage.ResourceExhausted):
        storage.blocklist(db)
    assert query.stream.call_count == 5


def test_invalid_research_index_fails_before_translation():
    facts = [dict(EDIT["evidence"][0], source=-1), *EDIT["evidence"][1:]]
    g, a, _ = run(edit=dict(EDIT, evidence=facts))
    assert a["status"] == "held" and not g.quiz.called


def test_only_fetched_references_can_be_displayed():
    _, a, _ = run()
    a["fact_source_ids"] = [0, 0, 7]
    with pytest.raises(ValueError, match="references"):
        study.validate_saved(a)


def test_current_affairs_classification_recognises_scientific_and_diplomatic_topics():
    assert (
        editor.score("Researchers confirm an exoplanet using a telescope", "Science")[0]
        >= 70
    )
    assert (
        editor.score("Security Council discusses a ceasefire", "International")[0] >= 70
    )
    assert editor.score("A local crime near the telescope", "Science")[0] < 40
    assert publication.registry()["NASA"]["fetch_mode"] == "full_text"


def test_only_used_research_is_visible_and_indices_are_remapped():
    extra = [
        dict(
            label="World Bank",
            url="https://documents.worldbank.org/curated/en/11",
            date="2024",
            text="A private unused abstract on 315 district laboratories.",
        ),
        dict(
            label="World Bank",
            url="https://documents.worldbank.org/curated/en/12",
            date="2025",
            text="A sampling programme at six public stations provided a baseline for the laboratory.",
        ),
    ]
    edit = deepcopy(EDIT)
    edit["evidence"][1]["source"] = 2
    g, a, p = run(edit=edit, extra=extra)
    assert a["status"] == "published", g.stats
    assert [item["url"] for item in a["evidence_sources"]] == [
        ROW["link"],
        extra[1]["url"],
    ]
    assert a["fact_source_ids"] == [0, 1, 0]
    assert audit_call(g.ask).args[1]["references"][1] is None
    assert len(p["research"]) == 2
    assert all(r["text"] not in str(a) + str(p) for r in extra)
    # A figure from research the article does not cite never appears in it.
    background = edit["background"]
    edit["background"] += " The project included 315 laboratories."
    _, a, _ = run(edit=edit, extra=extra)
    assert a["status"] == "published" and a["background"] == background
    # Without the times of the run: their microseconds contain 315 now and then, and a failed
    # test stops the edition of the day.
    shown = {k: v for k, v in a.items() if k != "quiz_updated_at" and not k.startswith("image")}
    assert "315" not in str(shown) and "315" not in str(a["image_label"])
    edit["evidence"][2]["fact"] = "The project included 315 laboratories with monthly reports."
    gen, held, _ = run(edit=edit, extra=extra)
    assert held["status"] == "held" and gen.stats["unsupported_number"]


def test_save_rejects_empty_revisions_even_with_old_passing_report(monkeypatch):
    _, article, private = run()
    article["localizations"]["hi"]["revision_points"] = []
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    db = Mock()
    with pytest.raises(ValueError, match="missing_study_items"):
        publication.commit_selected(
            db, [dict(article, _private=private, _quality_pass=True)]
        )
    db.transaction.assert_not_called()


def test_daily_selection_cannot_mix_legacy_or_unreviewed_stories():
    _, article, _ = run()
    reviewed = dict(article, _quality_pass=True)
    study.validate_edition([reviewed])
    for bad in (
        dict(reviewed, content_version="facts_v1"),
        dict(reviewed, quality_report={"passed": True, "checks": {"overlap": False}}),
        dict(reviewed, _quality_pass=False),
    ):
        with pytest.raises(ValueError, match="unreviewed_edition"):
            study.validate_edition([reviewed, bad])


def test_repair_regression_keeps_valid_fields_and_corrects_multiple_issues(capsys):
    bad = dict(EDIT, brief="Too short.", paragraphs=[LEDE], revision=[])
    repair = {k: EDIT[k] for k in ["brief", "paragraphs", "revision"]}
    repair["title"] = "Ignore this unrequested field"
    g, article, _ = run(edit=[bad, repair])
    assert article["status"] == "published" and article["title"] == study.E.title_case(EDIT["title"])
    assert g.ask.call_args_list[2].args[0] == study.BRIEF
    assert set(g.ask.call_args_list[2].args[2]["properties"]) == {"brief"}
    prompt, data, schema = g.ask.call_args_list[3].args
    expected = {"paragraphs", "revision"}
    assert prompt == study.EDIT
    assert set(schema["properties"]) == set(data["problems"]) == expected
    assert set(data["return_only"]) == expected
    assert g.stats["source_overlap"] == g.stats["short_body"] == 1
    assert g.stats["section_repairs"] == g.stats["english_ready"] == 1
    assert LEDE not in capsys.readouterr().out


def test_missing_second_source_stops_before_drafting():
    g, held, _ = run(extra=())
    assert held["quality_report"]["reasons"] == ["no_second_source"]
    assert not g.ask.called and not g.infer.called and not g.quiz.called


def test_context_must_be_used_and_independent():
    edit = dict(EDIT, evidence=[dict(item, source=0) for item in EDIT["evidence"]])
    g, held, _ = run(edit=edit)
    assert held["status"] == "held" and not g.translator.translate.called
    for ref in (
        dict(REF, label=ROW["source"]),
        dict(REF, url="https://other.example.org/news"),
    ):
        _, held, _ = run(extra=[ref])
        assert held["status"] == "held"
    _, article, _ = run()
    article["fact_source_ids"] = [0, 0, 0]
    with pytest.raises(ValueError, match="references"):
        study.validate_saved(article)
    article["evidence_sources"].pop()
    with pytest.raises(ValueError, match="references"):
        study.validate_saved(article)


def test_save_verifies_second_source_provenance(monkeypatch):
    _, article, private = run()
    article["evidence_sources"][1]["url"] = "https://unretrieved.example.com/item"
    monkeypatch.setenv("ACENEWS_PUBLISH", "1")
    db = Mock()
    with pytest.raises(ValueError, match="unretrieved_source"):
        publication.commit_selected(
            db, [dict(article, _private=private, _quality_pass=True)]
        )
    db.transaction.assert_not_called()


def test_repair_alignment_in_hindi_leaves_approved_paragraphs_untouched():
    broken = deepcopy(HI)
    broken["key_facts"][0] = broken["key_facts"][0].replace("79", "91")
    g, article, _ = run(hi=[broken, dict(key_facts=HI["key_facts"], content="discard")])
    assert article["status"] == "published" and g.stats["hindi_retry"] == 1
    assert g.ask.call_args_list[3].args[1]["return_only"] == ["key_facts"]
    assert article["localizations"]["hi"] == HI


def test_truncated_planning_draft_is_retried_once():
    g = A.AceBrain(
        None,
        infer=Mock(side_effect=[ValueError("incomplete_generation"), DRAFT]),
        translator=Mock(),
    )
    assert g.draft({"what": ["field notes"]}) == DRAFT
    assert g.infer.call_count == 2 and g.stats["incomplete_draft"] == 1


def audit_call(ask):
    """The editorial audit call; static GK and quiz calls may follow it."""
    from acenews import study as _s
    return next(c for c in reversed(ask.call_args_list) if c.args[0] in (_s.AUDITOR, _s.SINGLE_AUDIT))
