"""Index build on MADE-UP questions only. This repo is public: never add real PYQ rows here."""

import hashlib
import json
from datetime import date

import pytest

from relevance import build_index as B, index as X, loader as L
from relevance.cluster import build_clusters, slot_clashes
from test_relevance import PRELIMS, STAFF, q, write

TODAY = date(2026, 12, 1)
SECRET = "Which fictional river feeds Lake Mirovan?"


def data_dir(tmp_path, rows, exam_map=None):
    (tmp_path / "csv").mkdir()
    write(tmp_path / "csv" / "geo.csv", rows)
    (tmp_path / "exam_map.csv").write_text(exam_map or (
        "raw_exam,canonical,family,is_pyq\n"
        f"{PRELIMS},Mock CSE Prelims,MockPSC,yes\n"
        f"{STAFF},Mock Staff Tier-I,MockSSC,yes\n"
        "Practice Set,Practice,Practice,no\n"), encoding="utf-8")
    return tmp_path


def rows_for_build():
    return [
        q("UPSC_CSE_PRE_2024_GS1_A_Q001", question=SECRET, explanation="Zentar rises in the Vell hills."),
        q("CHSL_T1_2025_03_02_S1_Q010", exam=STAFF, year="2025", question="The Green Ledger Mission maps what?",
          options=("Wetlands", "Ports", "Birds", "Forests"), subject="Environment", topic="Wetlands"),
        q("UPSC_CSE_PRE_2024_GS1_A_Q002", question="The Green Ledger Mission is meant to map what?",
          options=("Wetlands", "Roads", "Rivers", "Forts"), subject="Environment", topic="Wetlands"),
        q("MOCK_P1", exam="Practice Set", year="", question="Lake Mirovan lies in which basin?",
          options=("Talor", "Vesk", "Orrin", "Pell")),
    ]


# ---------------------------------------------------------------- ids

def test_short_upsc_id_gets_label_year_and_slot():
    short, canonical = "UPSC_PRE_2025_GS1_B_Q58", "UPSC_CSE_PRE_2025_GS1_B_Q058"
    assert L.source_from_id(short)["year"] == "2025"
    assert L.shift_label(short) == L.shift_label(canonical) == "GS1, Series B"
    assert L.paper_slot(short) == L.paper_slot(canonical) == ("UPSC", "2025", "GS1", "B", 58)
    assert L.paper_slot("CHSL_T1_2025_11_14_S3_Q082") == ("CHSL_T1", "2025", 11, 14, 3, 82)
    assert L.paper_slot("MOCK_001") is None


def test_slot_clashes_report_two_ids_for_one_paper_question():
    rows = [{"question_id": i} for i in (
        "UPSC_CSE_PRE_2025_GS1_B_Q007", "UPSC_PRE_2025_GS1_B_Q7", "UPSC_CSE_PRE_2025_GS1_B_Q008",
        "UPSC_CSE_PRE_2025_GS1_C_Q007", "CHSL_T1_2025_11_14_S3_Q007", "MOCK_7", "UPSC_CSE_PRE_2025_GS1_B_Q007")]
    assert slot_clashes(rows) == [["UPSC_CSE_PRE_2025_GS1_B_Q007", "UPSC_PRE_2025_GS1_B_Q7"]]


# ---------------------------------------------------------------- embedding inputs

def test_embed_text_and_hash():
    c = dict(question_en="Q?", answer_en="Zentar", topic="Rivers", subtopic="Myths",
             explanation_en=" ".join(f"w{i}" for i in range(400)))
    text = X.embed_text(c)
    assert text.startswith("Q?\nAnswer: Zentar\nRivers\nMyths\nw0 ")
    assert "w299" in text and "w300" not in text
    assert X.text_hash(text) == X.text_hash(text) != X.text_hash(text + " ")


def test_plan_embeddings_reuses_only_unchanged_clusters():
    previous = {"cluster_ids": ["a", "b", "c"], "hashes": ["1", "2", "3"]}
    assert X.plan_embeddings(["c", "a", "b", "d"], ["3", "1", "changed", "4"], previous) == [2, 0, None, None]
    assert X.plan_embeddings(["a"], ["1"], None) == [None]


def test_record_keeps_display_fields_only():
    rows = rows_for_build()[:1]
    for r in rows:
        r.update(answer_letter="a", answer_en="Zentar", is_pyq=True, exam_name="Mock CSE Prelims",
                 exam_family="MockPSC", shift_label="GS1, Series A")
    (c,), _ = build_clusters(rows)
    rec = X.record(c)
    assert rec["question_hi"] and rec["option_d_hi"] == "Durnath" and rec["occurrences"]
    assert rec["tags"] == [["Geography", "Rivers", ""]]
    assert "verification_status" not in rec and "correct_option" not in rec
    json.dumps(rec)


# ---------------------------------------------------------------- BM25 and topics

def test_bm25_ranks_exact_names_and_survives_json():
    docs = ["The Green Ledger Mission maps wetlands", "The river feeds the lake",
            "The lake and the river and the hills", "Green paint for the ledger room"]
    index = json.loads(json.dumps(X.bm25_build(docs)))
    assert X.bm25_top(index, "Green Ledger Mission", 2) == [0, 3]
    assert X.bm25_top(index, "hills river", 3)[0] == 2
    assert X.bm25_top(index, "Atlantis", 3) == [] and X.bm25_top(index, "", 3) == []
    assert X.bm25_scores(index, "the")[1] < X.bm25_scores(index, "lake")[1]


def test_topic_stats_counts_pyq_clusters_in_window():
    def cluster(year, tags, pyq=True):
        occ = [dict(exam="X", family="X", year=year, shift="", question_id="id")] if pyq else []
        return dict(is_pyq=pyq, occurrences=occ, tags=tags)

    stats = X.topic_stats([
        cluster("2024", [("Geography", "Rivers", "Myths"), ("Geography", " rivers ", "Maps")]),
        cluster("2015", [("Geography", "Rivers", "")]),
        cluster("2025", [("Environment", "Wetlands", ""), ("Geography", "Rivers", "")]),
        cluster("2025", [("Geography", "Rivers", "")], pyq=False),
        cluster("2025", [("Geography", "", "")]),
    ], TODAY)
    assert set(stats) == {"geography||rivers", "environment||wetlands"}
    rivers = stats["geography||rivers"]
    assert rivers["pyq_clusters"] == 3 and rivers["years"] == [2015, 2024, 2025] and rivers["pyq_10y"] == 2
    assert X.pyq_in_window(rivers["years"], date(2034, 1, 1)) == 1


# ---------------------------------------------------------------- build_index CLI

def test_audit_only_prints_ids_and_never_question_text(tmp_path, capsys):
    rows = rows_for_build() + [
        q("UPSC_PRE_2024_GS1_A_Q1", question=SECRET, explanation="Zentar rises in the Vell hills."),
        q("UPSC_CSE_PRE_2024_GS1_A_Q003", answer="B"),
        q("UPSC_CSE_PRE_2024_GS1_A_Q003", answer="C"),
        q("MOCK_BAD", status="NEEDS_REVIEW"),
    ]
    assert B.main(["--data", str(data_dir(tmp_path, rows)), "--audit-only"]) == 0
    out = capsys.readouterr().out
    assert "FILE geo.csv: rows 8, usable 7 | skipped not_checked: MOCK_BAD" in out
    assert "CONFLICT (skipped until fixed): UPSC_CSE_PRE_2024_GS1_A_Q003" in out
    assert "SAME PAPER QUESTION, DIFFERENT IDS: UPSC_CSE_PRE_2024_GS1_A_Q001, UPSC_PRE_2024_GS1_A_Q1" in out
    assert "PYQ Mock CSE Prelims 2024" in out
    for text in (SECRET, "Lake Mirovan", "Green Ledger", "Zentar", "Vell hills"):
        assert text not in out
    assert not (tmp_path / "index").exists()


def test_missing_columns_and_unknown_exams_fail(tmp_path, capsys):
    data = data_dir(tmp_path, [q("MOCK_1", exam="Mystery Board")])
    assert B.main(["--data", str(data), "--audit-only"]) == 1
    assert "unknown exam names cover 100.0%" in capsys.readouterr().err
    write(data / "csv" / "geo.csv", [q("MOCK_1")], columns=["question_id", "exam"])
    assert B.main(["--data", str(data), "--audit-only"]) == 1
    assert "missing columns" in capsys.readouterr().err


# ---------------------------------------------------------------- full build (numpy only, fake model)

class FakeEmbedder:
    """Unit vectors from the correct answer, so reworded questions with one answer collide."""

    def __init__(self):
        self.calls = []

    def __call__(self, texts):
        np = pytest.importorskip("numpy")
        self.calls.append(len(texts))
        out = np.zeros((len(texts), X.DIM), dtype=np.float32)
        for i, t in enumerate(texts):
            answer = t.split("\n")[1]
            out[i, int(hashlib.sha256(answer.encode()).hexdigest(), 16) % X.DIM] = 1.0
        return out


def test_build_writes_index_reuses_vectors_and_reports_near_duplicates(tmp_path, capsys):
    np = pytest.importorskip("numpy")
    data = data_dir(tmp_path, rows_for_build())
    out = tmp_path / "index"
    fake = FakeEmbedder()
    meta = B.build(data, out, embedder=fake, today=TODAY)
    files = {p.name: p.read_bytes() for p in out.iterdir()}
    assert set(files) == {"clusters.jsonl", "vectors.npy", "bm25.json", "topic_stats.json", "meta.json"}
    assert meta["counts"] == {"clusters": 4, "pyq": 3, "occurrences": 3} and fake.calls == [4]
    vectors = np.load(out / "vectors.npy")
    assert vectors.shape == (4, X.DIM) and vectors.dtype == np.float16
    records = [json.loads(line) for line in files["clusters.jsonl"].decode().splitlines()]
    assert [r["cluster_id"] for r in records] == meta["cluster_ids"] == sorted(meta["cluster_ids"])
    assert meta["near_duplicates"] == [[1.0, "CHSL_T1_2025_03_02_S1_Q010", "UPSC_CSE_PRE_2024_GS1_A_Q002"]]
    stats = json.loads(files["topic_stats.json"])
    assert stats["environment||wetlands"]["pyq_10y"] == 2
    log = capsys.readouterr().out
    assert "EMBEDDINGS new 4 | reused 0" in log and SECRET not in log

    meta2 = B.build(data, out, embedder=fake, today=date(2026, 12, 20))
    assert fake.calls == [4] and meta2 == meta                     # nothing re-embedded
    assert {p.name: p.read_bytes() for p in out.iterdir()} == files  # byte-identical: no new commit

    write(data / "csv" / "geo.csv", rows_for_build()[:3] + [q("MOCK_P2", exam="Practice Set", year="",
                                                              question="A new practice question?")])
    meta3 = B.build(data, out, embedder=fake, today=TODAY)
    assert fake.calls == [4, 1] and meta3["index_version"] != meta["index_version"]
