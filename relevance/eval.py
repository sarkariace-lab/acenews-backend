"""Gate numbers (section 15) from a dry-run file and hand labels, plus the hand-check report.

    python -m relevance.eval --results run.jsonl --labels labels.jsonl
    python -m relevance.eval --results run.jsonl --acceptance cases.jsonl --index index/

A label line: {"article_id": "...", "exam_value": true|false,
               "matches": {"<cluster_id>": "direct|related|no"}}
"""

import argparse
import json
import sys
from pathlib import Path

GATES = {"direct_precision": 0.90, "related_precision": 0.75, "no_value_clean": 0.95}
VERDICTS = ("direct", "related", "no")


def gate(results, labels):
    """Precision of shown direct and related PYQ matches, and the share of no-exam-value
    articles that show no match. Unlabelled matches are counted, not guessed."""
    n = {"direct": 0, "direct_ok": 0, "related": 0, "related_ok": 0,
         "no_value": 0, "no_value_clean": 0, "unlabelled": 0, "articles": 0}
    for r in results:
        lab = labels.get(r["article_id"])
        if not lab or r.get("status") != "done":
            continue
        n["articles"] += 1
        for m in r["matches"]:
            truth = (lab.get("matches") or {}).get(m["cluster_id"])
            if truth not in VERDICTS:
                n["unlabelled"] += 1
            elif m["type"] == "direct":
                n["direct"] += 1
                n["direct_ok"] += truth == "direct"
            elif m["type"] == "related":
                n["related"] += 1
                n["related_ok"] += truth in ("direct", "related")
        if lab.get("exam_value") is False:
            n["no_value"] += 1
            n["no_value_clean"] += not r["matches"]

    def share(ok, total):
        return round(ok / total, 3) if total else None

    numbers = {"direct_precision": share(n["direct_ok"], n["direct"]),
               "related_precision": share(n["related_ok"], n["related"]),
               "no_value_clean": share(n["no_value_clean"], n["no_value"])}
    passed = {k: (v is not None and v >= GATES[k]) for k, v in numbers.items()}
    return {**numbers, "counts": n, "passed": passed}


def template(results):
    """One line per article for the hand check: fill exam_value and each match's verdict."""
    return [{"article_id": r["article_id"], "title": r["title"], "exam_value": None,
             "matches": {m["cluster_id"]: "?" for m in r["matches"]}} for r in results]


def report(results, clusters):
    """Markdown for reading the matches by hand. Holds question text: keep it outside the repo."""
    out = ["# Relevance dry run: hand check", ""]
    for n, r in enumerate(results, 1):
        out.append(f"## {n}. {r['title']}")
        if r.get("status") != "done":
            out += [f"ERROR: {r.get('error')}", ""]
            continue
        heat = r.get("topic_heat") or {}
        out += [f"`{r['article_id']}` | **{r['level']}** {r['score']} | {r['category']} | "
                f"topic: {heat.get('topic', '-')} ({heat.get('pyq_10y', 0)} PYQ, 10 yrs) | {r['seconds']}s",
                "", "Reasons: " + "; ".join(r["reasons"]), ""]
        for t in r["terms"]:
            exams = ", ".join(sorted({f"{o['exam']} {o['year']}" for o in t["occurrences"]})) or "-"
            out.append(f"- term **{t['term_en']}** / {t['term_hi'] or '-'} ({t['kind']}): "
                       f"PYQ me {t['times_asked']} baar | {exams}")
        out.append("")
        for title, rows in (("Shown matches", r["matches"]), ("All verdicts", r["checked"])):
            out.append(f"**{title}**")
            for m in rows:
                c = clusters.get(m["cluster_id"], {})
                q = " ".join((c.get("question_en") or "").split()[:40])
                out.append(f"- {m['type']} (model {m['model_type']}, rerank {m['rerank']}, "
                           f"{'PYQ' if m['is_pyq'] else 'Practice'}) `{m['cluster_id']}` "
                           f"term: {m['term'] or '-'}\n  - Q: {q}\n  - A: {c.get('answer_en', '')}\n"
                           f"  - evidence: {m['evidence'] or '-'}")
            out.append("")
    return "\n".join(out) + "\n"


def acceptance(results, cases, clusters):
    """Section 15 acceptance cases: [(case id, passed, reason)].

    A case may expect one of some question ids among the shown matches (expect_any),
    no match at all (expect_none), or no shown match whose tags contain a word."""
    by_id = {r["article_id"]: r for r in results}
    out = []
    for case in cases:
        r = by_id.get(case["id"])
        if not r or r.get("status") != "done":
            out.append((case["id"], False, "not analysed"))
            continue
        shown = [clusters.get(m["cluster_id"], {"cluster_id": m["cluster_id"]}) for m in r["matches"]]
        members = {i for c in shown for i in c.get("member_ids", [])}
        problems = []
        if case.get("expect_any") and not members & set(case["expect_any"]):
            problems.append("expected match missing")
        if case.get("expect_none") and shown:
            problems.append(f"{len(shown)} match(es) shown")
        words = [w.lower() for w in case.get("forbid_topic_words") or []]
        bad = [c["cluster_id"] for c in shown
               if any(w in " ".join(map(str, sum(c.get("tags", []), []))).lower() for w in words)]
        if bad:
            problems.append("forbidden topic: " + ", ".join(bad))
        out.append((case["id"], not problems, "; ".join(problems) or "ok"))
    return out


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()
            if line.strip()]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m relevance.eval")
    ap.add_argument("--results", required=True)
    ap.add_argument("--labels", help="hand labels (gate numbers)")
    ap.add_argument("--acceptance", help="acceptance cases; needs --index")
    ap.add_argument("--index", help="exam-data index/ folder")
    args = ap.parse_args(argv)
    results = read_jsonl(args.results)
    if args.acceptance:
        clusters = {c["cluster_id"]: c for c in read_jsonl(Path(args.index) / "clusters.jsonl")}
        checks = acceptance(results, read_jsonl(args.acceptance), clusters)
        for case, ok, reason in checks:
            print(f"{'PASS' if ok else 'FAIL'} {case}: {reason}")
        if not args.labels:
            return 0 if all(ok for _, ok, _ in checks) else 1
    if not args.labels:
        ap.error("give --labels or --acceptance")
    labels = {x["article_id"]: x for x in read_jsonl(args.labels)}
    g = gate(results, labels)
    for k, limit in GATES.items():
        v = g[k]
        print(f"{k}: {'n/a' if v is None else f'{v:.0%}'} (gate {limit:.0%}) "
              f"{'PASS' if g['passed'][k] else 'FAIL'}")
    print("counts:", json.dumps(g["counts"]))
    return 0 if all(g["passed"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
