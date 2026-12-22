"""Relevance core on MADE-UP questions only. This repo is public: never add real PYQ rows here."""

import csv
from collections import Counter
from datetime import date

import pytest

from relevance import cluster as K, loader as L, score as S, verify as V

COLUMNS = [
    "question_id", "exam", "year", "shift", "subject", "topic", "subtopic",
    "question_en", "question_hi",
    "option_a_en", "option_b_en", "option_c_en", "option_d_en",
    "option_a_hi", "option_b_hi", "option_c_hi", "option_d_hi",
    "correct_option", "explanation_en", "explanation_hi", "verification_status",
]
TODAY = date(2026, 12, 1)
PRELIMS = "Mock Civil Services Prelims"
STAFF = "Mock Staff Exam Tier-I"
RIVER = "Which fictional river feeds Lake Mirovan?"
RIVERS = ("Zentar", "Olvia", "Kesmar", "Durnath")


def q(qid, exam=PRELIMS, year="2024", question=RIVER, options=RIVERS, answer="A",
      subject="Geography", topic="Rivers", status="CHECKED", explanation="", shift=""):
    row = dict(question_id=qid, exam=exam, year=year, shift=shift, subject=subject,
               topic=topic, subtopic="", question_en=question, question_hi="काल्पनिक प्रश्न",
               correct_option=answer, explanation_en=explanation, explanation_hi="",
               verification_status=status)
    for letter, text in zip("abcd", options):
        row[f"option_{letter}_en"] = text
        row[f"option_{letter}_hi"] = text
    return row


def write(path, rows, columns=COLUMNS, delimiter=",", bom=False, row_numbers=False):
    with open(path, "w", encoding="utf-8-sig" if bom else "utf-8", newline="") as f:
        w = csv.writer(f, delimiter=delimiter)
        w.writerow(([""] if row_numbers else []) + columns)
        for i, r in enumerate(rows):
            w.writerow(([str(i + 1)] if row_numbers else []) + [r.get(c, "") for c in columns])
    return path


@pytest.fixture
def exam_map(tmp_path):
    path = tmp_path / "exam_map.csv"
    path.write_text(
        "raw_exam,canonical,family,is_pyq\n"
        f"{PRELIMS},Mock CSE Prelims,MockPSC,yes\n"
        f"{STAFF},Mock Staff Tier-I,MockSSC,yes\n"
        "Practice Set,Practice,Practice,no\n",
        encoding="utf-8",
    )
    return L.load_exam_map(path)


def load(tmp_path, exam_map, rows, name="subject.csv", **kw):
    return L.load_csv(write(tmp_path / name, rows, **kw), exam_map)


# ---------------------------------------------------------------- loader

@pytest.mark.parametrize("raw, letter", [
    ("A", "a"), ("a", "a"), ("(b)", "b"), ("Option C", "c"), ("option d", "d"),
    ("1", "a"), ("4", "d"), (" [B]. ", "b"), ("E", ""), ("5", ""), ("", ""), ("AB", ""),
])
def test_answer_letter_formats(raw, letter):
    assert L.answer_letter(raw) == letter


def test_status_answer_and_id_filters(tmp_path, exam_map):
    rows, skipped, _ = load(tmp_path, exam_map, [
        q("MOCK_001", status="checked"),
        q("MOCK_002", status="NEEDS_REVIEW"),
        q("MOCK_003", answer="E"),
        q("", status="CHECKED"),
        q("MOCK_005", question=""),
    ])
    assert [r["question_id"] for r in rows] == ["MOCK_001"]
    assert skipped == [("MOCK_002", "not_checked"), ("MOCK_003", "no_answer"),
                       ("", "missing_id"), ("MOCK_005", "missing_question")]
    assert rows[0]["answer_letter"] == "a" and rows[0]["answer_en"] == "Zentar"


def test_multiline_cell_kept(tmp_path, exam_map):
    text = "Consider the following statements:\n1. Olvia is tidal.\n2. Zentar is glacial.\nWhich is correct?"
    rows, _, _ = load(tmp_path, exam_map, [q("MOCK_001", question=text)])
    assert len(rows) == 1 and rows[0]["question_en"] == text


def test_unknown_exam_counts_as_practice(tmp_path, exam_map):
    rows, _, unknown = load(tmp_path, exam_map, [q("MOCK_001", exam="Mystery Board Exam")])
    assert rows[0]["is_pyq"] is False and rows[0]["exam_family"] == "Practice"
    assert unknown == Counter({"Mystery Board Exam": 1})


def test_exam_map_is_case_and_space_insensitive(tmp_path, exam_map):
    rows, _, unknown = load(tmp_path, exam_map, [q("MOCK_001", exam="  mock CIVIL   services prelims ")])
    assert rows[0]["is_pyq"] and rows[0]["exam_name"] == "Mock CSE Prelims" and not unknown


def test_exam_map_fails_loudly(tmp_path):
    bad_flag = tmp_path / "flag.csv"
    bad_flag.write_text("raw_exam,canonical,family,is_pyq\nX,X,X,maybe\n", encoding="utf-8")
    with pytest.raises(ValueError, match="yes or no"):
        L.load_exam_map(bad_flag)
    no_column = tmp_path / "cols.csv"
    no_column.write_text("raw_exam,canonical,family\nX,X,X\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing columns"):
        L.load_exam_map(no_column)


def test_missing_columns_fail_loudly(tmp_path, exam_map):
    columns = [c for c in COLUMNS if c != "correct_option"]
    with pytest.raises(ValueError, match="correct_option"):
        load(tmp_path, exam_map, [q("MOCK_001")], columns=columns)


@pytest.mark.parametrize("kw", [dict(bom=True), dict(row_numbers=True), dict(delimiter="\t", bom=True)])
def test_bom_row_number_column_and_tabs(tmp_path, exam_map, kw):
    rows, skipped, _ = load(tmp_path, exam_map, [q("MOCK_001"), q("MOCK_002", answer="b")], **kw)
    assert [r["question_id"] for r in rows] == ["MOCK_001", "MOCK_002"] and not skipped
    assert "" not in rows[0] and rows[1]["answer_en"] == "Olvia"


def test_shift_label_and_year_from_id(tmp_path, exam_map):
    rows, _, _ = load(tmp_path, exam_map, [
        q("UPSC_CSE_PRE_2024_GS1_B_Q050", year="", shift="General Studies Paper-I, Series B"),
        q("CHSL_T1_2025_11_14_S3_Q082", exam=STAFF, year="2025", shift="Morning (Set B)"),
        q("MOCK_003", shift="  Shift   2 "),
    ])
    assert [r["shift_label"] for r in rows] == ["GS1, Series B", "14 Nov 2025, Shift 3", "Shift 2"]
    assert rows[0]["year"] == "2024"


def test_check_unknown_limit():
    assert L.check_unknown(Counter({"X": 5}), 100) == 0.05
    with pytest.raises(ValueError, match="exam_map.csv"):
        L.check_unknown(Counter({"X": 6}), 100)
    assert L.check_unknown(Counter(), 0) == 0.0


# ---------------------------------------------------------------- clusters

def test_shuffled_options_are_one_cluster_with_both_exams(tmp_path, exam_map):
    shuffled = ("Kesmar", "Durnath", "Zentar", "Olvia")
    rows, _, _ = load(tmp_path, exam_map, [
        q("UPSC_CSE_PRE_2024_GS1_A_Q001"),
        q("CHSL_T1_2025_03_02_S1_Q010", exam=STAFF, year="2025", options=shuffled, answer="C"),
    ])
    clusters, conflicts = K.build_clusters(rows)
    assert not conflicts and len(clusters) == 1
    c = clusters[0]
    assert c["is_pyq"] and c["member_ids"] == ["CHSL_T1_2025_03_02_S1_Q010", "UPSC_CSE_PRE_2024_GS1_A_Q001"]
    assert {(o["exam"], o["year"], o["shift"]) for o in c["occurrences"]} == {
        ("Mock CSE Prelims", "2024", "GS1, Series A"),
        ("Mock Staff Tier-I", "2025", "2 Mar 2025, Shift 1"),
    }


def test_same_id_in_two_subjects_is_one_question_asked_once(tmp_path, exam_map):
    qid = "UPSC_CSE_PRE_2024_GS1_A_Q002"
    geo, _, _ = load(tmp_path, exam_map, [q(qid, question="Statements I and II about Olvia", explanation="short")], "geo.csv")
    env, _, _ = load(tmp_path, exam_map, [q(qid, question="Statements 1 and 2 about Olvia", subject="Environment",
                                            topic="Wetlands", explanation="a longer explanation")], "env.csv")
    clusters, conflicts = K.build_clusters(geo + env)
    assert not conflicts and len(clusters) == 1
    c = clusters[0]
    assert len(c["occurrences"]) == 1 and c["explanation_en"] == "a longer explanation"
    assert {t[0] for t in c["tags"]} == {"Geography", "Environment"}


def test_same_id_with_different_answer_letters_is_a_conflict(tmp_path, exam_map):
    qid = "UPSC_CSE_PRE_2024_GS1_A_Q003"
    a, _, _ = load(tmp_path, exam_map, [q(qid, answer="C")], "a.csv")
    b, _, _ = load(tmp_path, exam_map, [q(qid, answer="D")], "b.csv")
    clusters, conflicts = K.build_clusters(a + b)
    assert clusters == [] and conflicts == [[qid]]


def test_repeat_with_different_answer_text_is_a_conflict(tmp_path, exam_map):
    rows, _, _ = load(tmp_path, exam_map, [q("MOCK_B", answer="A"), q("MOCK_A", year="2025", answer="B")])
    clusters, conflicts = K.build_clusters(rows)
    assert clusters == [] and conflicts == [["MOCK_A", "MOCK_B"]]


def test_practice_copy_never_hides_a_pyq_occurrence(tmp_path, exam_map):
    qid = "UPSC_CSE_PRE_2024_GS1_A_Q004"
    practice, _, _ = load(tmp_path, exam_map, [q(qid, exam="Practice Set", explanation="much longer text here")], "p.csv")
    pyq, _, _ = load(tmp_path, exam_map, [q(qid)], "y.csv")
    clusters, _ = K.build_clusters(practice + pyq)
    assert clusters[0]["is_pyq"] and len(clusters[0]["occurrences"]) == 1


def test_practice_only_cluster_has_no_occurrences(tmp_path, exam_map):
    rows, _, _ = load(tmp_path, exam_map, [q("MOCK_001", exam="Practice Set", year="")])
    clusters, _ = K.build_clusters(rows)
    assert clusters[0]["is_pyq"] is False and clusters[0]["occurrences"] == []


# ---------------------------------------------------------------- terms and guard

def clusters_for_terms(tmp_path, exam_map):
    rows, _, _ = load(tmp_path, exam_map, [
        q("UPSC_CSE_PRE_2024_GS1_A_Q005", question="Lake Mirovan lies in which fictional basin?",
          options=("Talor", "Vesk", "Orrin", "Pell")),
        q("CHSL_T1_2025_01_09_S2_Q011", exam=STAFF, year="2025", question="Lake Mirovan lies in which fictional basin?",
          options=("Pell", "Orrin", "Vesk", "Talor"), answer="D"),
        q("MOCK_PRACTICE", exam="Practice Set", question="Lake Mirovan is fed by which river?"),
        q("UPSC_CSE_PRE_2024_GS1_A_Q006", question="Where is the Mirovania plateau?",
          options=("North", "South", "East", "West")),
        q("UPSC_CSE_PRE_2024_GS1_A_Q007", question="The Green Ledger Mission aims to do what?",
          options=("Map wetlands", "Build ports", "Count birds", "Plant forests")),
    ])
    clusters, conflicts = K.build_clusters(rows)
    assert not conflicts and len(clusters) == 4
    return clusters


def test_pyq_hits_whole_words_aliases_and_practice(tmp_path, exam_map):
    clusters = clusters_for_terms(tmp_path, exam_map)
    texts = V.search_texts(clusters)
    hits = V.pyq_hits("lake mirovan", [], clusters, texts)
    assert len(hits) == 1 and V.times_asked(hits) == 2          # one PYQ, asked in two exams
    assert V.pyq_hits("Mirovan", [], clusters) == hits           # not the Mirovania plateau, not practice
    assert len(V.pyq_hits("GLM", ["Green Ledger Mission"], clusters)) == 1
    assert V.pyq_hits("Mi", [], clusters) == []                  # too short to match


def test_guard_checks_every_claim():
    article = ("The state signed the Green Ledger Mission on Monday. "
               "Officials said Lake Mirovan will get new wetland sensors.")
    question = dict(question_en="The Green Ledger Mission aims to do what?", answer_en="Map wetlands")
    real = "Officials said Lake Mirovan will get new wetland sensors."

    def verdict(kind, term, evidence):
        return V.guard(dict(type=kind, term=term, evidence=evidence), article, question)

    assert verdict("direct", "Green Ledger Mission", "The state signed the Green Ledger Mission on Monday.") == "direct"
    assert verdict("direct", "Green Ledger Mission", "The Mission was praised by every expert.") == "no"   # fake evidence
    assert verdict("direct", "Green Ledger Mission", "") == "no"
    assert verdict("direct", "Wetland Ledger", real) == "related"         # concept not in the article
    assert verdict("direct", "Lake Mirovan", real) == "related"           # not in the question
    assert verdict("direct", "Green Ledger", "  the STATE signed the green ledger mission on monday. ") == "direct"
    assert verdict("related", "", real) == "related"
    assert verdict("no", "Green Ledger Mission", real) == "no"
    assert verdict("maybe", "Green Ledger Mission", real) == "no"
    assert V.in_text("Ledger", article) and not V.in_text("Ledg", article)


# ---------------------------------------------------------------- score

def match(kind, years=("2024",), pyq=True):
    occurrences = [dict(exam="Mock CSE Prelims", family="MockPSC", year=y, shift="", question_id=f"ID{i}")
                   for i, y in enumerate(years)] if pyq else []
    return dict(type=kind, is_pyq=pyq, occurrences=occurrences)


def test_recency_bands():
    assert [S.recency(y, TODAY) for y in ("2024", "2020", "2010", "")] == [1.0, 0.7, 0.4, 0.5]


def test_one_direct_match_reaches_high():
    assert S.score([match("direct")], "polity_law", topic_pyq_10y=6, today=TODAY) == (61, "High")


def test_hot_topic_without_a_match_is_medium():
    assert S.score([], "economy", topic_pyq_10y=10, today=TODAY) == (40, "Medium")


def test_related_matches_alone_never_reach_high():
    total, level = S.score([match("related", ("2024", "2025"))] * 3, "polity_law", 10, TODAY)
    assert total >= 60 and level == "Medium"


def test_practice_only_is_low_and_never_counts():
    assert S.score([match("direct", pyq=False)] * 5, "other", today=TODAY) == (5, "Low")
    assert S.reasons([match("direct", pyq=False)], "other") == ["Category: Other"]


def test_rejected_matches_add_nothing():
    assert S.score([match("no")], "economy", today=TODAY) == (25, "Low")


def test_reasons_for_the_ui():
    matches = [match("direct"), match("direct"), match("related")]
    topic = dict(topic="Buddhist architecture", pyq_10y=9)
    assert S.reasons(matches, "art_culture", topic) == [
        "2 direct PYQ matches", "1 related PYQ match",
        "Topic: Buddhist architecture, 9 PYQ (10 yrs)", "Category: Art & Culture",
    ]
