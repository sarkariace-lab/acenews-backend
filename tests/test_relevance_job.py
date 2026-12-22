"""Relevance job (Phase 3) on made-up places and questions only. No real PYQ text here."""

import json
from datetime import date

import pytest

from relevance import config as C
from relevance import eval as E
from relevance import publish as P
from relevance import index as X
from relevance import qwen as Q
from relevance import run as RUN
from relevance import verify as V

np = pytest.importorskip("numpy")
from relevance import retrieve as R  # noqa: E402

TODAY = date(2026, 12, 22)
TITLE = "Zorvan Stupa panels restored in Kelpur"
BODY = ("Restoration of the Zorvan Stupa began this week in Kelpur, India. "
        "The marble panels of the stupa show the Zorvan dynasty. "
        "Officials said the site will reopen next year.")
HINDI = "केलपुर में ज़ोरवन स्तूप के पैनल फिर से तैयार किए गए।"
ARTICLE = {"id": "a1", "title": TITLE, "body": BODY, "hindi": HINDI, "content_hash": "h"}
STUPA = ["History", "Buddhist Architecture", "Stupas"]


def occ(*years):
    return [{"exam": "Test Exam", "family": "TEST", "year": str(y), "shift": "S1",
             "question_id": f"T_{y}"} for y in years]


def cluster(cid, question, answer, tags, years=(), pyq=True):
    return {"cluster_id": cid, "question_id": cid, "question_en": question, "answer_en": answer,
            "explanation_en": "", "is_pyq": pyq, "occurrences": occ(*years) if pyq else [],
            "tags": [tags], "subject": tags[0], "topic": tags[1]}


CLUSTERS = [
    cluster("C0", "Which stupa near Kelpur was decorated with marble panels showing the Zorvan dynasty?",
            "Zorvan Stupa", STUPA, [2026]),
    cluster("C1", "Which folk dance is performed during the Tarvi harvest festival?", "Melki",
            ["Art and Culture", "Folk Dance", "Dances"], [2025]),
    cluster("C2", "The Zorvan Stupa stands on the banks of which river?", "Kel river", STUPA, pyq=False),
    cluster("C3", "The Zorvan Stupa belongs to which period?", "Early Kelpur period", STUPA, [2025, 2019]),
]
KEYWORDS = ("stupa", "dance", "river")


def fake_vector(text):
    t = text.lower()
    v = np.array([t.count(k) for k in KEYWORDS] + [0.1], dtype=np.float32)
    return v / np.linalg.norm(v)


def make_index(clusters=CLUSTERS):
    vectors = np.stack([fake_vector(X.embed_text(c)) for c in clusters])
    return R.Index(clusters, vectors, X.bm25_build([X.bm25_text(c) for c in clusters]),
                   X.topic_stats(clusters, TODAY), "test-index")


def words(text):
    return {w for w in X.tokenize(text) if len(w) > 3}


class FakeModels:
    def __init__(self, terms=None, verdicts=None, hindi=None):
        self.calls = []
        self.terms = terms or {
            "category": "art_culture",
            "terms": [{"term": "Zorvan Stupa", "aliases": ["ZS", "Kelpur Stupa"]},
                      {"term": "India", "aliases": []}, {"term": "Moon Base", "aliases": []}],
            "concepts": ["Kel river", "Early Kelpur period"]}
        self.verdicts = verdicts or {
            "marble panels": ("direct", "Zorvan Stupa",
                              "Restoration of the Zorvan Stupa began this week in Kelpur, India."),
            "folk dance": ("direct", "Melki", "Melki is danced at the festival."),
            "banks of which river": ("related", "Zorvan Stupa",
                                     "Restoration of the Zorvan Stupa began this week in Kelpur, India."),
            "which period": ("direct", "Early Kelpur period",
                             "The marble panels of the stupa show the Zorvan dynasty."),
        }
        self.hindi = hindi or {"Zorvan Stupa": "ज़ोरवन स्तूप", "Early Kelpur period": "प्रारंभिक काल"}

    def embed(self, texts):
        return np.stack([fake_vector(t) for t in texts])

    def rerank(self, queries, passage):
        p = words(passage)
        return [max(0.1, len(words(q) & p) / max(1, len(words(q)))) for q in queries]

    def qwen(self, system, user, schema, max_tokens):
        self.calls.append(system)
        if system == V.VERIFY_SYSTEM:
            out = []
            for line in user.split("QUESTIONS:\n")[1].splitlines():
                item = json.loads(line)
                kind, term, ev = next((v for k, v in self.verdicts.items() if k in item["question"]),
                                      ("no", "", ""))
                out.append({"question_id": item["question_id"], "type": kind, "term": term, "evidence": ev})
            return json.dumps(out)
        if system == V.HINDI_SYSTEM:
            asked = json.loads(user.split("\n")[0][len("TERMS: "):])
            return json.dumps([{"term": t, "hindi": self.hindi.get(t, "")} for t in asked])
        return json.dumps(self.terms)


# ---------------------------------------------------------------- step 1 checks

def test_clean_terms_keeps_article_terms_and_drops_places_and_inventions():
    category, terms, concepts = V.clean_terms(FakeModels().terms, TITLE + "\n" + BODY)
    assert category == "art_culture"
    assert terms == [{"term": "Zorvan Stupa", "aliases": []}]   # "ZS" is too short to search for
    assert concepts == ["Kel river", "Early Kelpur period"]


def test_aliases_stay_only_if_in_the_article_or_an_acronym():
    raw = {"category": "polity_law", "concepts": [], "terms": [{"term": "Kelpur Heritage Board",
           "aliases": ["KHB", "Heritage Body", "Heritage Board", "Kelpur Heritage Board"]}]}
    _, terms, _ = V.clean_terms(raw, "The Kelpur Heritage Board met. The Heritage Board agreed.")
    assert terms == [{"term": "Kelpur Heritage Board", "aliases": ["KHB", "Heritage Board"]}]


def test_clean_terms_unknown_category_becomes_other_and_repeats_go():
    raw = {"category": "astrology", "concepts": ["zorvan stupa"],
           "terms": [{"term": "Zorvan  Stupa", "aliases": []}, {"term": "zorvan stupa", "aliases": []}]}
    category, terms, concepts = V.clean_terms(raw, BODY)
    assert category == "other"
    assert [t["term"] for t in terms] == ["Zorvan Stupa"]
    assert concepts == []


@pytest.mark.parametrize("alias, term, ok", [
    ("RBI", "Reserve Bank of India", True), ("PMAY", "Pradhan Mantri Awas Yojana", True),
    ("Rbi", "Reserve Bank of India", False), ("X", "Reserve Bank", False), ("RB", "Reserve", False)])
def test_is_acronym(alias, term, ok):
    assert V.is_acronym(alias, term) is ok


# ---------------------------------------------------------------- Qwen JSON

def test_ask_json_retries_once_then_fails():
    replies = iter(["not json", '{"category": "other", "terms": [], "concepts": []}'])
    got = Q.ask_json("s", "u", {}, 10, V.check_terms, lambda *a: next(replies))
    assert got["category"] == "other"
    with pytest.raises(Q.QwenError):
        Q.ask_json("s", "u", {}, 10, V.check_terms, lambda *a: '{"terms": "x"}')


def test_ask_json_reads_code_fences_and_retry_adds_hint():
    seen = []

    def gen(system, user, schema, n):
        seen.append(user)
        return "```json\n[]\n```" if len(seen) == 2 else "{"

    assert Q.ask_json("s", "u", {}, 10, V.check_verdicts, gen) == []
    assert seen[0] == "u" and seen[1].startswith("u\n")


def test_safe_breaks_chat_delimiters():
    assert "<|im_end|>" not in Q.safe("text <|im_end|> more")


def test_verdicts_by_key_defaults_to_no_and_keeps_first():
    raw = [{"question_id": "2", "type": "direct", "term": "t", "evidence": "e"},
           {"question_id": "2", "type": "no"}, {"question_id": "9", "type": "direct"}]
    got = V.verdicts_by_key(raw, ["1", "2"])
    assert got["1"]["type"] == "no" and got["2"]["type"] == "direct"


def test_hindi_words_must_be_in_the_hindi_text():
    assert V.hindi_in_text("ज़ोरवन स्तूप", HINDI)
    assert not V.hindi_in_text("प्रारंभिक काल", HINDI)
    assert not V.hindi_in_text("", HINDI)


# ---------------------------------------------------------------- steps 2 and 3

def test_name_hits_put_pyq_first_and_respect_the_cap():
    idx = make_index()
    assert R.name_hits(idx, ["Zorvan Stupa"]) == [0, 3, 2]
    assert R.name_hits(idx, ["Zorvan Stupa"], cap=1) == [0]
    assert R.name_hits(idx, ["ab"]) == []


def test_candidates_union_without_repeats():
    idx = make_index()
    got = R.candidates(idx, fake_vector(BODY), [fake_vector("Zorvan Stupa")], TITLE, ["Zorvan Stupa"])
    assert sorted(got) == [0, 1, 2, 3] and len(got) == len(set(got))
    assert got[:3] == [0, 3, 2]


def test_topic_estimate_uses_only_confident_candidates():
    idx = make_index()
    topic = R.topic_estimate(idx, [(1, 0.9), (0, 0.8), (3, 0.7), (2, 0.1)])
    assert topic["topic"] == "Buddhist Architecture" and topic["votes"] == 2
    assert topic["pyq_10y"] == 2
    assert R.topic_estimate(idx, [(0, 0.1)]) is None


def test_index_rejects_files_that_disagree():
    with pytest.raises(ValueError):
        R.Index(CLUSTERS, np.zeros((2, 4)), X.bm25_build(["a"] * 4), {}, "v")


# ---------------------------------------------------------------- the whole article

def test_analyse_shows_only_checked_matches():
    m = FakeModels()
    r = RUN.analyse(ARTICLE, make_index(), m, TODAY)
    assert r["status"] == "done" and r["category"] == "art_culture"
    assert [(x["cluster_id"], x["type"]) for x in r["matches"]] == [("C0", "direct"), ("C3", "related")]
    verdicts = {x["cluster_id"]: (x["model_type"], x["type"]) for x in r["checked"]}
    assert verdicts["C1"] == ("direct", "no")          # evidence not in the article
    assert verdicts["C3"] == ("direct", "related")     # concept term is not in the article
    assert r["practice_ids"] == ["C2"]
    assert r["pyq_count"] == 2 and r["level"] in ("High", "Medium")
    assert r["reasons"][0] == "1 direct PYQ match"
    terms = {t["term_en"]: t for t in r["terms"]}
    assert set(terms) == {"Zorvan Stupa", "Early Kelpur period"}
    assert terms["Zorvan Stupa"]["times_asked"] == 3 and terms["Zorvan Stupa"]["kind"] == "article"
    assert terms["Zorvan Stupa"]["term_hi"] == "ज़ोरवन स्तूप"
    assert terms["Early Kelpur period"]["kind"] == "concept" and terms["Early Kelpur period"]["term_hi"] == ""
    assert [o["year"] for o in terms["Zorvan Stupa"]["occurrences"]] == ["2026", "2025", "2019"]
    assert r["topic_heat"]["topic"] == "Buddhist Architecture"
    assert r["hindi_terms"] == "done" and len(m.calls) == 3


def test_analyse_with_no_exam_value_shows_nothing():
    m = FakeModels(terms={"category": "local_crime_entertainment", "terms": [], "concepts": []},
                   verdicts={"zzz": ("direct", "", "")})
    article = {**ARTICLE, "title": "Film star opens a cafe", "body": "A film star opened a cafe downtown.",
               "hindi": ""}
    r = RUN.analyse(article, make_index(), m, TODAY)
    assert r["matches"] == [] and r["terms"] == [] and r["level"] == "Low"
    assert r["reasons"] == ["Category: Local / Crime / Entertainment"]


def test_hindi_failure_keeps_the_article():
    m = FakeModels()
    plain = m.qwen

    def qwen(system, user, schema, n):
        return "broken" if system == V.HINDI_SYSTEM else plain(system, user, schema, n)

    m.qwen = qwen
    r = RUN.analyse(ARTICLE, make_index(), m, TODAY)
    assert r["status"] == "done" and r["hindi_terms"] == "error"
    assert all(t["term_hi"] == "" for t in r["terms"])


def test_dry_run_writes_files_and_marks_errors(tmp_path, capsys):
    broken = FakeModels()
    broken.qwen = lambda *a: "never json"
    out = tmp_path / "run.jsonl"
    ok = RUN.dry_run([ARTICLE], make_index(), FakeModels(), out, TODAY)
    assert ok[0]["status"] == "done"
    bad = RUN.dry_run([{**ARTICLE, "id": "a2"}], make_index(), broken, tmp_path / "bad.jsonl", TODAY)
    assert bad[0]["status"] == "error" and bad[0]["error"] == "invalid_json"
    assert json.loads(out.read_text().splitlines()[0])["article_id"] == "a1"
    assert "C0" in out.with_suffix(".md").read_text()
    labels = json.loads((tmp_path / "run-labels.jsonl").read_text())
    assert labels["matches"] == {"C0": "?", "C3": "?"} and labels["exam_value"] is None
    printed = capsys.readouterr().out
    assert "C0" in printed and all(c["question_en"] not in printed for c in CLUSTERS)


def test_dry_run_output_must_be_outside_the_repo(tmp_path):
    with pytest.raises(ValueError):
        RUN.outside_repo(RUN.REPO / "out.jsonl")
    assert RUN.outside_repo(tmp_path / "out.jsonl") == (tmp_path / "out.jsonl").resolve()


def test_dry_run_needs_an_out_file():
    with pytest.raises(SystemExit):
        RUN.main(["--dry-run", "--index", "x"])


def test_article_text_reads_english_and_hindi_sections():
    doc = {"id": "a", "title": "Top", "translation_content_hash": "h", "localizations": {
        "en": {"title": "T", "content": "Body.", "background": "Back.", "key_facts": ["F1."]},
        "hi": {"title": "शीर्षक", "content": "मुख्य।", "key_facts": []}}}
    a = RUN.article_text(doc)
    assert (a["title"], a["body"], a["hindi"]) == ("T", "Body.\nBack.\nF1.", "शीर्षक\nमुख्य।")
    assert RUN.article_text({"id": "b", "title": "X", "content": "Only top."})["body"] == "Only top."


# ---------------------------------------------------------------- gate numbers

def test_gate_numbers():
    results = [
        {"article_id": "a", "status": "done", "matches": [
            {"cluster_id": "1", "type": "direct"}, {"cluster_id": "2", "type": "direct"},
            {"cluster_id": "3", "type": "related"}, {"cluster_id": "4", "type": "related"}]},
        {"article_id": "b", "status": "done", "matches": []},
        {"article_id": "c", "status": "done", "matches": [{"cluster_id": "5", "type": "related"}]},
    ]
    labels = {"a": {"exam_value": True, "matches": {"1": "direct", "2": "related", "3": "direct", "4": "?"}},
              "b": {"exam_value": False, "matches": {}},
              "c": {"exam_value": False, "matches": {"5": "no"}}}
    g = E.gate(results, labels)
    assert g["direct_precision"] == 0.5 and g["related_precision"] == 0.5
    assert g["no_value_clean"] == 0.5 and g["counts"]["unlabelled"] == 1
    assert g["passed"] == {"direct_precision": False, "related_precision": False, "no_value_clean": False}
    assert E.gate([], {})["direct_precision"] is None


def test_prompts_fit_the_context_and_name_every_category():
    system, user = V.terms_prompt(TITLE, "word " * 5000, C.ARTICLE_WORDS)
    assert all(c in system for c in C.CATEGORIES)
    assert len(user.split()) <= C.ARTICLE_WORDS + 20
    schema = V.verify_schema(["1", "2"])
    assert schema["minItems"] == schema["maxItems"] == 2


def test_terms_given_as_plain_strings_are_accepted():
    raw = {"category": "football", "terms": ["Zorvan Stupa", "Kelpur"], "concepts": []}
    V.check_terms(raw)
    category, terms, _ = V.clean_terms(raw, BODY)
    assert category == "other"
    assert terms == [{"term": "Zorvan Stupa", "aliases": []}, {"term": "Kelpur", "aliases": []}]


def test_concept_far_from_the_article_is_not_shown():
    m = FakeModels(terms={"category": "art_culture", "terms": [{"term": "Zorvan Stupa", "aliases": []}],
                          "concepts": ["Melki"]}, verdicts={"zzz": ("no", "", "")})
    r = RUN.analyse(ARTICLE, make_index(), m, TODAY)
    assert [t["term_en"] for t in r["terms"]] == ["Zorvan Stupa"]   # Melki has a PYQ but reranks low


def test_tiny_hindi_words_are_not_accepted():
    assert not V.hindi_in_text("के", HINDI)


def test_acceptance_cases():
    results = [{"article_id": "x", "status": "done", "matches": [{"cluster_id": "C0"}]},
               {"article_id": "y", "status": "done", "matches": [{"cluster_id": "C1"}]}]
    clusters = {"C0": {"cluster_id": "C0", "member_ids": ["Q_A"], "tags": [STUPA]},
                "C1": {"cluster_id": "C1", "member_ids": ["Q_B"], "tags": [["Art and Culture", "Dance", "x"]]}}
    cases = [{"id": "x", "expect_any": ["Q_A"]}, {"id": "y", "expect_none": True},
             {"id": "y", "forbid_topic_words": ["dance"]}, {"id": "x", "expect_any": ["Q_Z"]},
             {"id": "z", "expect_none": True}]
    assert [ok for _, ok, _ in E.acceptance(results, cases, clusters)] == [True, False, False, False, False]


def test_rerank_pool_keeps_named_pyqs_first():
    idx = make_index()
    got = R.candidates(idx, fake_vector("dance"), [], "x", ["Zorvan Stupa"], pool=3)
    assert set(got[:2]) == {0, 3} and len(got) == 3


def test_plain_words_are_not_terms():
    raw = {"category": "polity_law", "concepts": [],
           "terms": [{"term": "government", "aliases": []}, {"term": "Article 21", "aliases": []}]}
    _, terms, _ = V.clean_terms(raw, "The government cited Article 21 in court.")
    assert [t["term"] for t in terms] == ["Article 21"]


def test_names_found_in_too_many_pyqs_are_dropped():
    many = [cluster(f"G{n}", f"What does the Kelpur Council decide in case {n}?", "x", STUPA, [2025])
            for n in range(6)]
    m = FakeModels(terms={"category": "polity_law", "concepts": ["Kelpur Council"],
                          "terms": [{"term": "Kelpur Council", "aliases": []}]},
                   verdicts={"zzz": ("no", "", "")})
    article = {**ARTICLE, "body": "The Kelpur Council met today."}
    r = RUN.analyse(article, make_index(CLUSTERS + many), m, TODAY)
    assert r["terms"] == []


# ---------------------------------------------------------------- Firestore side (publish.py)

NOW = P.datetime(2026, 12, 22, tzinfo=P.timezone.utc)
FRESH = {"translation_content_hash": "h", "published_at_millis": 1797800000000,
         "relevance_level": "Low", "pyq_count": 0}


def state(**kw):
    return {"status": "done", "attempts": 0, "content_hash": "h", "index_version": "v",
            "prompt_version": C.PROMPT_VERSION, **kw}


@pytest.mark.parametrize("article, st, action", [
    (FRESH, None, "analyse"),
    (FRESH, state(), None),
    ({**FRESH, "translation_content_hash": "new"}, state(), "analyse"),
    (FRESH, state(index_version="old"), "analyse"),
    ({**FRESH, "published_at_millis": 1700000000000}, state(index_version="old"), None),
    (FRESH, state(prompt_version="old"), "analyse"),
    ({k: v for k, v in FRESH.items() if k != "pyq_count"}, state(), "teaser"),
    (FRESH, state(status="pending", attempts=1), "analyse"),
    (FRESH, state(status="error", attempts=3), None),
    ({**FRESH, "translation_content_hash": "new"}, state(status="error", attempts=3), "analyse"),
])
def test_decide(article, st, action):
    assert P.decide(article, st, "v", NOW) == action


def test_failures_count_up_to_error_and_reset_on_new_text():
    st = None
    for expected in ("pending", "pending", "error"):
        st = P.failed_state(st, "h", "QwenError: invalid_json")
        assert st["status"] == expected
    assert P.failed_state(st, "new", "x")["attempts"] == 1


def test_analysis_and_concept_docs_carry_bilingual_questions():
    r = RUN.analyse(ARTICLE, make_index(), FakeModels(), TODAY)
    clusters = {c["cluster_id"]: {**c, "question_hi": "प्रश्न", "option_a_en": "A1",
                                  "answer_letter": "a"} for c in CLUSTERS}
    doc = P.analysis_doc(r, clusters)
    assert doc["level"] == r["level"] and doc["practice_ids"] == ["C2"]
    m = doc["matches"][0]
    assert (m["cluster_id"], m["type"], m["question_hi"], m["options_en"][0], m["correct_option"]) == \
        ("C0", "direct", "प्रश्न", "A1", "a")
    assert set(m["occurrences"][0]) == {"exam", "family", "year", "shift"}
    assert doc["practice"][0]["cluster_id"] == "C2" and doc["terms"][0]["concept_id"] == "zorvan-stupa"
    concept = P.concept_doc(r["terms"][0], clusters)
    assert [q["cluster_id"] for q in concept["questions"]] == ["C0", "C3"]
    assert P.teaser(r) == {"relevance_level": r["level"], "pyq_count": 2}


def test_run_job_records_failures_and_stops_on_repeated_crashes(monkeypatch):
    class Snap:
        def __init__(self, i):
            self.id = i

        def to_dict(self):
            return {"title": "T", "content": BODY, "translation_content_hash": "h"}

    saved, failed = [], []
    monkeypatch.setattr(P, "work", lambda db, v, n: [(Snap(f"a{i}"), None, "analyse") for i in range(4)])
    monkeypatch.setattr(P, "save", lambda db, i, h, r, c: saved.append(i) or True)
    monkeypatch.setattr(P, "save_failure", lambda db, i, st, h, e: failed.append((i, e)))
    monkeypatch.setattr(P, "cleanup", lambda db: 0)
    calls = iter([None, Q.QwenError("invalid_json"), KeyError("x"), KeyError("y")])

    def analyse(article, idx, models):
        err = next(calls)
        if err:
            raise err
        return {"level": "Low", "score": 5, "pyq_count": 0, "terms": []}

    with pytest.raises(RuntimeError):
        P.run_job(None, make_index(), None, analyse, 10, 999, log=lambda line: None)
    assert saved == ["a0"]
    assert failed == [("a1", "QwenError: invalid_json"), ("a2", "KeyError"), ("a3", "KeyError")]


def test_lone_plain_word_is_not_a_concept():
    raw = {"category": "art_culture", "terms": [], "concepts": ["singer", "classical music", "Raga"]}
    assert V.clean_terms(raw, BODY)[2] == ["classical music", "Raga"]


def test_place_as_shared_term_is_not_a_match():
    q = CLUSTERS[1]
    verdict = {"type": "direct", "term": "India", "evidence": "Restoration of the Zorvan Stupa began this week in Kelpur, India."}
    assert V.check_match(verdict, BODY, {**q, "question_en": "Which dance of India is Melki?"}) == "no"


def test_pipeline_category_wins_where_it_is_clear():
    m = FakeModels()
    assert RUN.analyse({**ARTICLE, "category": "Sports"}, make_index(), m, TODAY)["category"] == "sports"
    assert RUN.analyse({**ARTICLE, "category": "National"}, make_index(), m, TODAY)["category"] == "art_culture"


def test_checked_match_term_becomes_a_chip():
    m = FakeModels(terms={"category": "art_culture", "terms": [], "concepts": []})
    r = RUN.analyse(ARTICLE, make_index(), m, TODAY)
    assert "Zorvan Stupa" in [t["term_en"] for t in r["terms"]]


def test_generic_titles_are_not_terms():
    article = "The Prime Minister met Ministers at the International Border near the Zorvan Stupa."
    raw = {"category": "art_culture", "concepts": ["Home Affairs"],
           "terms": [{"term": t, "aliases": []} for t in ["Prime Minister", "Ministers", "International Border", "Zorvan Stupa"]]}
    _, terms, concepts = V.clean_terms(raw, article)
    assert [t["term"] for t in terms] == ["Zorvan Stupa"] and concepts == []
