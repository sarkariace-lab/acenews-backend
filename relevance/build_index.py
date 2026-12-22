"""Build the relevance index from the exam-data repo. Run only in the PRIVATE exam-data workflow.

    python -m relevance.build_index --data <exam-data> [--out <dir>] [--audit-only]

Writes index/{clusters.jsonl, vectors.npy, bm25.json, topic_stats.json, meta.json}.
Prints file names, counts and question_ids only, never question text. Exits 1 on
a file with missing columns or too many unmapped exam names.
"""

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from . import config as C, index as X, loader as L
from .cluster import build_clusters, slot_clashes


def load_all(data, log=print):
    exam_map = L.load_exam_map(data / "exam_map.csv")
    files = sorted((data / "csv").glob("*.csv"))
    if not files:
        raise ValueError(f"no CSV files in {data / 'csv'}")
    rows, unknown = [], Counter()
    for path in files:
        good, skipped, unk = L.load_csv(path, exam_map)
        reasons = defaultdict(list)
        for qid, why in skipped:
            reasons[why].append(qid or "<blank id>")
        line = f"FILE {path.name}: rows {len(good) + len(skipped)}, usable {len(good)}"
        for why, ids in sorted(reasons.items()):
            line += f" | skipped {why}: {', '.join(ids)}"
        for name, n in sorted(unk.items()):
            line += f" | unknown exam {name!r} x{n}"
        log(line)
        rows += good
        unknown.update(unk)
    return rows, unknown


def audit(data, max_unknown=C.UNKNOWN_EXAM_MAX_SHARE, log=print):
    """Load, validate and cluster. Returns (clusters, report)."""
    rows, unknown = load_all(data, log)
    share = L.check_unknown(unknown, len(rows), max_unknown)
    clusters, conflicts = build_clusters(rows)
    clashes = slot_clashes(rows)
    pyq = [c for c in clusters if c["is_pyq"]]
    occurrences = Counter((o["exam"], o["year"]) for c in pyq for o in c["occurrences"])
    log(f"ROWS usable {len(rows)} | unknown exam share {share:.1%}")
    log(f"CLUSTERS {len(clusters)} | PYQ {len(pyq)} | practice {len(clusters) - len(pyq)}")
    for (exam, year), n in sorted(occurrences.items()):
        log(f"PYQ {exam} {year}: {n}")
    for ids in conflicts:
        log("CONFLICT (skipped until fixed): " + ", ".join(ids))
    for ids in clashes:
        log("SAME PAPER QUESTION, DIFFERENT IDS: " + ", ".join(ids))
    return clusters, {"conflicts": conflicts, "slot_clashes": clashes}


def read_previous(out):
    try:
        meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
        import numpy as np

        vectors = np.load(out / "vectors.npy")
        if vectors.shape != (len(meta["cluster_ids"]), X.DIM):
            return None, None
        return meta, vectors
    except (OSError, ValueError, KeyError):
        return None, None


def write(path, text):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def build(data, out, embedder=None, today=None, max_unknown=C.UNKNOWN_EXAM_MAX_SHARE, log=print):
    import numpy as np

    clusters, report = audit(data, max_unknown, log)
    clusters.sort(key=lambda c: c["cluster_id"])
    ids = [c["cluster_id"] for c in clusters]
    texts = [X.embed_text(c) for c in clusters]
    hashes = [X.text_hash(t) for t in texts]

    out.mkdir(parents=True, exist_ok=True)
    previous, old_vectors = read_previous(out)
    reuse = X.plan_embeddings(ids, hashes, previous)
    vectors = np.zeros((len(clusters), X.DIM), dtype=np.float16)
    for i, row in enumerate(reuse):
        if row is not None:
            vectors[i] = old_vectors[row]
    todo = [i for i, row in enumerate(reuse) if row is None]
    if todo:
        fresh = (embedder or X.Embedder())([texts[i] for i in todo])
        if fresh.shape != (len(todo), X.DIM):
            raise ValueError(f"embedder returned shape {fresh.shape}")
        vectors[todo] = fresh.astype(np.float16)
    log(f"EMBEDDINGS new {len(todo)} | reused {len(clusters) - len(todo)}")

    # Reworded copies of one question: very close vectors AND the same answer.
    answers = {c["question_id"]: L.norm(c["answer_en"]) for c in clusters}
    duplicates = [p for p in X.near_duplicates(vectors, [c["question_id"] for c in clusters])
                  if answers[p[1]] == answers[p[2]]]
    for sim, a, b in duplicates:
        log(f"NEAR DUPLICATE {sim}: {a}, {b}")

    version = hashlib.sha256(json.dumps([X.REVISION, ids, hashes]).encode()).hexdigest()[:16]
    same = previous and previous.get("index_version") == version
    meta = {
        "index_version": version,
        "built_at": previous["built_at"] if same else (today or date.today()).isoformat(),
        "model": {"name": X.MODEL, "revision": X.REVISION, "dim": X.DIM,
                  "max_tokens": X.MAX_TOKENS, "pooling": "cls", "normalized": True,
                  "dtype": "float16", "explanation_words": X.EXPLANATION_WORDS},
        "bm25": {"k1": X.BM25_K1, "b": X.BM25_B, "tokenizer": "lower-case \\w+, length > 1"},
        "counts": {"clusters": len(clusters), "pyq": sum(c["is_pyq"] for c in clusters),
                   "occurrences": sum(len(c["occurrences"]) for c in clusters)},
        "cluster_ids": ids,
        "hashes": hashes,
        **report,
        "near_duplicates": [list(p) for p in duplicates],
    }
    write(out / "clusters.jsonl", "".join(
        json.dumps(X.record(c), ensure_ascii=False, sort_keys=True) + "\n" for c in clusters))
    write(out / "bm25.json", json.dumps(X.bm25_build([X.bm25_text(c) for c in clusters]),
                                        ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    write(out / "topic_stats.json", json.dumps(X.topic_stats(clusters, today), ensure_ascii=False,
                                               sort_keys=True, indent=1) + "\n")
    tmp = out / "vectors.tmp.npy"
    np.save(tmp, vectors)
    os.replace(tmp, out / "vectors.npy")
    write(out / "meta.json", json.dumps(meta, ensure_ascii=False, sort_keys=True, indent=1) + "\n")
    log(f"INDEX {version} written: {len(clusters)} clusters")
    return meta


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data", type=Path, required=True, help="exam-data folder (csv/ and exam_map.csv)")
    p.add_argument("--out", type=Path, help="output folder, default <data>/index")
    p.add_argument("--audit-only", action="store_true", help="load and cluster only, write nothing")
    p.add_argument("--max-unknown", type=float, default=C.UNKNOWN_EXAM_MAX_SHARE,
                   help="largest allowed share of rows with unmapped exam names")
    args = p.parse_args(argv)
    try:
        if args.audit_only:
            audit(args.data, args.max_unknown)
        else:
            build(args.data, args.out or args.data / "index", max_unknown=args.max_unknown)
    except ValueError as exc:
        print("BUILD FAILED:", exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
