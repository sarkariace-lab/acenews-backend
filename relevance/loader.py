"""Read subject CSVs and exam_map.csv. Prints nothing: callers report by question_id."""

import csv
import io
import re
from collections import Counter

from . import config as C

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
# UPSC_CSE_PRE_2025_GS1_B_Q050: UPSC Prelims 2025, GS1, Series B, Q50.
# The short form UPSC_PRE_2025_GS1_B_Q50 also occurs.
UPSC_ID = re.compile(r"^UPSC_(?:[A-Z]+_)?PRE_(\d{4})_([A-Z0-9]+)_([A-Z])_Q(\d+)$")
# CHSL_T1_2025_11_14_S3_Q082: SSC CHSL Tier-I, 14 Nov 2025, Shift 3, Q82.
SSC_ID = re.compile(r"^([A-Z]+_T\d)_(\d{4})_(\d{2})_(\d{2})_S(\d+)_Q(\d+)$")


def norm(s):
    return re.sub(r"\s+", " ", s or "").strip().lower()


def year_int(y):
    y = str(y).strip()
    return int(y) if y.isdigit() else None


def answer_letter(s):
    """'A', 'a', '(a)', 'Option A', '1' -> 'a'. Anything else -> ''."""
    s = norm(s).replace("option", "").strip(" ()[].")
    s = {"1": "a", "2": "b", "3": "c", "4": "d"}.get(s, s)
    return s if s in ("a", "b", "c", "d") else ""


def source_from_id(qid):
    """Year and display label encoded in the question_id, or None."""
    m = UPSC_ID.match(qid or "")
    if m:
        year, paper, series, number = m.groups()
        return {"year": year, "shift": f"{paper}, Series {series}",
                "slot": ("UPSC", year, paper, series, int(number))}
    m = SSC_ID.match(qid or "")
    if m:
        exam, year, month, day, shift, number = m.groups()
        if 1 <= int(month) <= 12:
            return {"year": year,
                    "shift": f"{int(day)} {MONTHS[int(month) - 1]} {year}, Shift {int(shift)}",
                    "slot": (exam, year, int(month), int(day), int(shift), int(number))}
    return None


def paper_slot(qid):
    """(paper, question number) encoded in the id, the same for every spelling of it, or None."""
    src = source_from_id(qid)
    return src["slot"] if src else None


def shift_label(qid, shift=""):
    """The shift column is inconsistent, so the id pattern wins."""
    src = source_from_id(qid)
    return src["shift"] if src else re.sub(r"\s+", " ", shift or "").strip()


def load_exam_map(path):
    """exam_map.csv: raw_exam,canonical,family,is_pyq  (is_pyq = yes/no)."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fields = [(c or "").strip() for c in (reader.fieldnames or [])]
        missing = [c for c in C.EXAM_MAP_COLUMNS if c not in fields]
        if missing:
            raise ValueError(f"{path}: missing columns {missing}")
        reader.fieldnames = fields
        out = {}
        for r in reader:
            flag = (r["is_pyq"] or "").strip().lower()
            if flag not in ("yes", "no"):
                raise ValueError(f"{path}: is_pyq must be yes or no for {r['raw_exam']!r}")
            out[norm(r["raw_exam"])] = {"canonical": (r["canonical"] or "").strip(),
                                        "family": (r["family"] or "").strip(),
                                        "is_pyq": flag == "yes"}
        return out


def load_csv(path, exam_map):
    """Returns (rows, skipped, unknown).

    skipped: [(question_id, reason)]. unknown: Counter of exam names missing
    from the map; those rows count as practice, never as asked in an exam."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        raw = f.read()
    header = raw.split("\n", 1)[0]
    delim = "\t" if header.count("\t") > header.count(",") else ","
    reader = csv.DictReader(io.StringIO(raw), delimiter=delim)
    reader.fieldnames = [(c or "").strip() for c in (reader.fieldnames or [])]
    missing = [c for c in C.REQUIRED if c not in reader.fieldnames]
    if missing:
        raise ValueError(f"{path}: missing columns {missing}")
    good, skipped, unknown = [], [], Counter()
    for row in reader:
        # The unnamed row-number column has key "", extra cells have key None.
        row = {k: (v or "").strip() for k, v in row.items() if k and isinstance(v, (str, type(None)))}
        qid = row["question_id"]
        letter = answer_letter(row["correct_option"])
        answer = row.get(f"option_{letter}_en", "") if letter else ""
        if not qid:
            skipped.append(("", "missing_id"))
            continue
        if row["verification_status"].upper() != "CHECKED":
            skipped.append((qid, "not_checked"))
            continue
        if not row["question_en"]:
            skipped.append((qid, "missing_question"))
            continue
        if not answer:
            skipped.append((qid, "no_answer"))
            continue
        info = exam_map.get(norm(row["exam"]))
        if info is None:
            unknown[row["exam"]] += 1
        src = source_from_id(qid)
        row["year"] = row["year"] or (src["year"] if src else "")
        row["shift_label"] = shift_label(qid, row.get("shift", ""))
        row["answer_letter"], row["answer_en"] = letter, answer
        row["is_pyq"] = bool(info and info["is_pyq"])
        row["exam_name"] = info["canonical"] if info else row["exam"]
        row["exam_family"] = info["family"] if info else "Practice"
        good.append(row)
    return good, skipped, unknown


def check_unknown(unknown, total, max_share=C.UNKNOWN_EXAM_MAX_SHARE):
    """Share of usable rows whose exam name is not mapped. Raises above max_share."""
    share = sum(unknown.values()) / total if total else 0.0
    if share > max_share:
        raise ValueError(f"unknown exam names cover {share:.1%} of rows "
                         f"(limit {max_share:.0%}): add them to exam_map.csv")
    return share
