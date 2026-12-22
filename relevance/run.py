"""Relevance job (section 7).

    python -m relevance.run --index data/index --max-articles 10       # Firestore (publish.py)
    python -m relevance.run --dry-run --index ~/exam-data/index --out /outside/repo/run.jsonl

--dry-run writes local files outside this repo and nothing to Firestore.

Standard output carries article text, ids and numbers only, never question text.
The output files (outside the repo) also hold question text for the hand check.
"""

import argparse
import json
import resource
import sys
import time
from pathlib import Path

from . import config as C
from . import eval as E
from . import qwen as Q
from . import retrieve as R
from . import score as S
from . import verify as V
from .loader import norm

REPO = Path(__file__).resolve().parents[1]
OCCURRENCE_FIELDS = ("exam", "family", "year", "shift")


# ---------------------------------------------------------------- input

def article_text(doc):
    """The English and Hindi text the reader sees: title, body, background and key facts."""
    loc = doc.get("localizations") or {}

    def body(part):
        texts = [part.get("content"), part.get("background"), *(part.get("key_facts") or [])]
        return "\n".join(t.strip() for t in texts if isinstance(t, str) and t.strip())

    en, hi = loc.get("en") or {}, loc.get("hi") or {}
    return {"id": doc["id"], "title": (en.get("title") or doc.get("title") or "").strip(),
            "body": body(en) or body(doc),
            "hindi": "\n".join(t for t in ((hi.get("title") or "").strip(), body(hi)) if t),
            "content_hash": doc.get("translation_content_hash") or "",
            "category": (doc.get("category") or "").strip()}


def recent_articles(db, limit, ids=()):
    """Newest published articles (read only)."""
    from google.cloud.firestore_v1 import Query

    col = db.collection("current_affairs")
    snaps = ([col.document(i).get() for i in ids] if ids else
             col.order_by("published_at_millis", direction=Query.DESCENDING).limit(limit * 2).stream())
    out = []
    for snap in snaps:
        doc = snap.to_dict() if snap.exists else None
        if doc and doc.get("status") == "published" and doc.get("is_active") is not False:
            out.append(article_text({**doc, "id": snap.id}))
        if len(out) == limit:
            break
    return out


# ---------------------------------------------------------------- one article

def occurrences(clusters):
    occ = [{k: o.get(k, "") for k in OCCURRENCE_FIELDS} for c in clusters for o in c["occurrences"]]
    return sorted(occ, key=lambda o: (-int(str(o["year"]) if str(o["year"]).isdigit() else 0), o["exam"]))


def analyse(a, idx, m, today=None):
    """Steps 1 to 6 for one article. m: .qwen(system, user, schema, max_tokens), .embed(texts),
    .rerank(queries, passage). Raises QwenError when a required Qwen step fails twice."""
    timings, clock = {}, [time.perf_counter()]

    def lap(name):
        now = time.perf_counter()
        timings[name] = round(now - clock[0], 2)
        clock[0] = now

    text = a["title"] + "\n" + a["body"]
    passage = " ".join(text.split()[:C.ARTICLE_WORDS])

    # 1. category, terms, concepts
    system, user = V.terms_prompt(a["title"], a["body"], C.ARTICLE_WORDS)
    raw = Q.ask_json(system, user, V.terms_schema(), 600, V.check_terms, m.qwen)
    category, terms, concepts = V.clean_terms(raw, text)
    category = C.PIPELINE_CATEGORY.get(a.get("category", "").lower(), category)
    # A name found in too many PYQs ('Parliament', 'Constitution') says nothing about the article.
    generic = max(C.GENERIC_MIN, C.GENERIC_SHARE * sum(c["is_pyq"] for c in idx.clusters))
    hits = {t["term"]: V.pyq_hits(t["term"], t["aliases"], idx.clusters, idx.texts) for t in terms}
    terms = [t for t in terms if len(hits[t["term"]]) <= generic]
    hits = {t["term"]: hits[t["term"]] for t in terms}
    concept_hits = {c: V.pyq_hits(c, [], idx.clusters, idx.texts) for c in concepts}
    concepts = [c for c in concepts if 0 < len(concept_hits[c]) <= generic]
    given = [t if isinstance(t, str) else t["term"] for t in raw["terms"]]
    dropped = [t for t in given if " ".join(t.split()) not in hits] + \
              [c for c in raw["concepts"] if " ".join(c.split()) not in concepts]
    lap("terms")

    # 2. candidates
    names = [t["term"] for t in terms] + concepts
    vectors = m.embed([text] + names)
    cands = R.candidates(idx, vectors[0], vectors[1:], " ".join([a["title"], *names]),
                         names + [x for t in terms for x in t["aliases"]])
    lap("retrieve")

    # 3. rerank and topic
    scores = m.rerank([R.rerank_query(idx.clusters[i]) for i in cands], passage) if cands else []
    ranked = sorted(zip(cands, scores), key=lambda p: (-p[1], p[0]))
    top = [(i, s) for i, s in ranked if s >= C.RERANK_MIN][:C.RERANK_KEEP]
    topic = R.topic_estimate(idx, ranked)
    lap("rerank")

    # 4. verify all kept candidates in one call
    keys = [str(n) for n in range(1, len(top) + 1)]
    verdicts = {}
    if top:
        questions = [(k, idx.clusters[i]["question_en"], idx.clusters[i]["answer_en"])
                     for k, (i, _) in zip(keys, top)]
        system, user = V.verify_prompt(a["title"], a["body"], questions, C.ARTICLE_WORDS,
                                       C.QUESTION_WORDS)
        raw_verdicts = Q.ask_json(system, user, V.verify_schema(keys), 1200, V.check_verdicts, m.qwen)
        verdicts = V.verdicts_by_key(raw_verdicts, keys)
    lap("verify")

    # 5. guard, terms, score
    checked = []
    for k, (i, s) in zip(keys, top):
        c, v = idx.clusters[i], verdicts[k]
        checked.append({"cluster": c, "rerank": round(s, 3), "model_type": v["type"],
                        "type": V.check_match(v, text, c), "term": v["term"], "evidence": v["evidence"]})
    shown = [x for x in checked if x["type"] != "no"]
    matches = sorted((x for x in shown if x["cluster"]["is_pyq"]),
                     key=lambda x: (x["type"] != "direct", -x["rerank"]))[:C.SHOW_MATCHES]
    practice = [x["cluster"]["cluster_id"] for x in shown if not x["cluster"]["is_pyq"]]

    # A background concept shows only if one of its PYQs is close to the article (rerank)
    # or verified; the model can name concepts that have nothing to do with it.
    score_of = {idx.clusters[i]["cluster_id"]: s for i, s in ranked}
    near = {cid for cid, s in score_of.items() if s >= C.TOPIC_MIN_SCORE}
    rows = []
    named = {norm(t["term"]) for t in terms} | {norm(c) for c in concepts}
    for x in matches:
        term = " ".join(x["term"].split())
        if (norm(term) not in named and V.usable(term) and V.looks_like_name(term) and not V.generic(term)
                and V.in_text(term, text)):
            pyq = V.pyq_hits(term, [], idx.clusters, idx.texts)
            if len(pyq) <= generic:
                named.add(norm(term))
                terms.append({"term": term, "aliases": []})
                hits[term] = pyq
    sources = [("article", t["term"], t["aliases"], hits[t["term"]]) for t in terms]
    sources += [("concept", c, [], concept_hits[c]) for c in concepts]
    for kind, name, aliases, pyq in sources:
        known = {norm(name), *map(norm, aliases)}
        verified = [x["cluster"]["cluster_id"] for x in matches if norm(x["term"]) in known]
        asked = V.times_asked(pyq)
        if (not asked and not verified) or \
                (kind == "concept" and not verified and not near & {c["cluster_id"] for c in pyq}):
            continue
        ids = list(dict.fromkeys([c["cluster_id"] for c in pyq] + verified))
        best = max((score_of.get(c["cluster_id"], 0.0) for c in pyq), default=0.0)
        rows.append({"term_en": name, "term_hi": "", "kind": kind, "aliases": aliases,
                     "times_asked": asked, "occurrences": occurrences(pyq), "cluster_ids": ids,
                     "best_rerank": round(best, 3)})
    rows = sorted(rows, key=lambda r: -r["times_asked"])[:C.SHOW_TERMS]

    scored = [{"is_pyq": True, "type": x["type"], "occurrences": x["cluster"]["occurrences"]}
              for x in matches]
    total, level = S.score(scored, category, topic["pyq_10y"] if topic else 0, today)
    lap("score")

    # 6. Hindi words for the kept terms, accepted only if the Hindi text has them
    hindi_status = "skipped"
    for r in rows:
        r["term_hi"] = next((n for n in [r["term_en"], *r["aliases"]]
                             if V.hindi_in_text(n, a["hindi"])), "")
    need = [r["term_en"] for r in rows if not r["term_hi"]]
    if need and a["hindi"]:
        try:
            system, user = V.hindi_prompt(a["hindi"], need, C.HINDI_WORDS)
            got = Q.ask_json(system, user, V.hindi_schema(need), 400, V.check_hindi, m.qwen)
            words = {g["term"]: g["hindi"] for g in got}
            for r in rows:
                if r["term_en"] in words and V.hindi_in_text(words[r["term_en"]], a["hindi"]):
                    r["term_hi"] = " ".join(words[r["term_en"]].split())
            hindi_status = "done"
        except Q.QwenError:
            hindi_status = "error"           # chips still show, without Hindi highlighting
    lap("hindi")

    def match_out(x):
        c = x["cluster"]
        return {"cluster_id": c["cluster_id"], "type": x["type"], "model_type": x["model_type"],
                "is_pyq": c["is_pyq"], "rerank": x["rerank"], "term": x["term"],
                "evidence": x["evidence"], "occurrences": occurrences([c])}

    return {
        "article_id": a["id"], "title": a["title"], "status": "done", "category": category,
        "score": total, "level": level, "reasons": S.reasons(scored, category, topic),
        "pyq_count": len(matches), "topic_heat": topic, "terms": rows,
        "matches": [match_out(x) for x in matches], "practice_ids": practice,
        "checked": [match_out(x) for x in checked], "dropped_terms": dropped,
        "ranked": [[idx.clusters[i]["cluster_id"], round(s, 3)] for i, s in ranked[:15]],
        "candidates": len(cands), "hindi_terms": hindi_status,
        "index_version": idx.version, "prompt_version": C.PROMPT_VERSION,
        "content_hash": a["content_hash"], "timings": timings,
    }


# ---------------------------------------------------------------- dry run

class Models:
    """All models load once per run: BGE-M3, the reranker and the pipeline's Qwen."""

    def __init__(self):
        from acenews import models

        from . import index as X

        self.embed = X.Embedder()
        self.rerank = R.Reranker()
        if Q.use_server():
            models.cpu_writer()
        else:
            models.writer()
        self.qwen = Q.generate


def peak_ram_mb():
    """Peak resident memory of this process, plus llama-server's when it runs (Linux)."""
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    total = rss / 2**20 if sys.platform == "darwin" else rss / 1024
    try:
        from acenews import models

        if Q.use_server() and models.cpu_writer.cache_info().currsize:
            pid = models.cpu_writer()[0].pid
            if sys.platform == "linux":
                status = Path(f"/proc/{pid}/status").read_text()
                total += int(next(x for x in status.splitlines() if x.startswith("VmHWM")).split()[1]) / 1024
            else:   # current, not peak, resident size of llama-server
                import subprocess
                total += int(subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True,
                                            text=True, check=False).stdout.strip()) / 1024
    except (OSError, StopIteration, ImportError, ValueError):
        pass
    return round(total)


def outside_repo(path):
    p = Path(path).expanduser().resolve()
    if p == REPO or REPO in p.parents:
        raise ValueError("dry-run output must be outside the code repo")
    return p


def dry_run(articles, idx, m, out, today=None):
    """Analyse each article; write JSONL, a hand-check report and a labels template."""
    out.parent.mkdir(parents=True, exist_ok=True)
    results = []
    with out.open("w", encoding="utf-8") as f:
        for a in articles:
            started = time.perf_counter()
            try:
                r = analyse(a, idx, m, today)
            except Q.QwenError as e:
                r = {"article_id": a["id"], "title": a["title"], "status": "error", "error": str(e),
                     "matches": [], "terms": [], "reasons": []}
            r["seconds"] = round(time.perf_counter() - started, 1)
            results.append(r)
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
            f.flush()
            print(summary_line(len(results), r), flush=True)
    by_id = {c["cluster_id"]: c for c in idx.clusters}
    out.with_suffix(".md").write_text(E.report(results, by_id), encoding="utf-8")
    labels = out.with_name(out.stem + "-labels.jsonl")
    labels.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in E.template(results)),
                      encoding="utf-8")
    return results


def summary_line(n, r):
    """Article text, ids and numbers only."""
    if r["status"] != "done":
        return f"[{n}] ERROR {r.get('error')} | {r['title']} | {r['seconds']}s"
    terms = ", ".join(f"{t['term_en']} ({t['times_asked']})" for t in r["terms"]) or "-"
    lines = [f"[{n}] {r['level']} {r['score']} | {r['title']} | {r['seconds']}s",
             f"    reasons: {'; '.join(r['reasons'])}", f"    terms: {terms}"]
    lines += [f"    {m['type']}: {m['cluster_id']} | evidence: {m['evidence']}" for m in r["matches"]]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m relevance.run")
    ap.add_argument("--dry-run", action="store_true", help="write local files only, never Firestore")
    ap.add_argument("--index", help="exam-data index/ folder")
    ap.add_argument("--prefetch", action="store_true", help="download and verify the models, then stop")
    ap.add_argument("--out", help="dry run: JSONL file outside this repo")
    ap.add_argument("--limit", type=int, default=20, help="dry run: articles to read")
    ap.add_argument("--max-articles", type=int, default=10, help="publish: articles per run")
    ap.add_argument("--ids", default="", help="comma-separated article ids")
    ap.add_argument("--articles", help="JSONL of {id, title, body, hindi} instead of Firestore")
    args = ap.parse_args(argv)
    if args.prefetch:
        prefetch()
        return 0
    if not args.index:
        ap.error("--index is required")
    if not args.dry_run:
        return publish_main(args)
    if not args.out:
        ap.error("--dry-run needs --out")
    out = outside_repo(args.out)
    idx = R.load_index(Path(args.index).expanduser())
    if args.articles:
        articles = [{"hindi": "", "content_hash": "", **a} for a in E.read_jsonl(args.articles)]
    else:
        from acenews import storage

        articles = recent_articles(storage.database(), args.limit,
                                   [i for i in args.ids.split(",") if i])
    started = time.perf_counter()
    models = Models()
    load = time.perf_counter() - started
    print(f"MODELS loaded in {load:.0f}s | INDEX {idx.version} | ARTICLES {len(articles)}", flush=True)
    results = dry_run(articles, idx, models, out)
    seconds = sorted(r["seconds"] for r in results)
    if seconds:
        print(f"TIME per article: mean {sum(seconds) / len(seconds):.1f}s, "
              f"median {seconds[len(seconds) // 2]:.1f}s, max {seconds[-1]:.1f}s")
    print(f"PEAK RAM {peak_ram_mb()} MB | errors {sum(r['status'] != 'done' for r in results)}")
    print(f"WROTE {out}, {out.with_suffix('.md').name}, {out.stem}-labels.jsonl")
    return 0


QWEN_GGUF_SHA256 = "d7efb072e7724d25048a4fda0a3e10b04bdef5d06b1403a1c93bd9f1240a63c8"


def prefetch():
    """Download the three pinned models once (for the Actions cache) and check their hashes."""
    import hashlib

    from acenews import models

    from . import index as X

    X.snapshot(X.MODEL, X.REVISION, X.MODEL_FILES, "pytorch_model.bin", X.WEIGHTS_SHA256)
    X.snapshot(R.RERANKER, R.RERANKER_REVISION, R.RERANKER_FILES, R.RERANKER_WEIGHTS, R.RERANKER_SHA256)
    if Q.use_server():
        with Path(models.cpu_path()).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != QWEN_GGUF_SHA256:
                raise RuntimeError("model integrity failure: Qwen GGUF")
    print("MODELS verified", flush=True)


def publish_main(args):
    """Analyse pending articles and write them to Firestore. Logs ids and numbers only."""
    import os

    from acenews import storage

    from . import publish as P

    idx = R.load_index(Path(args.index).expanduser())
    db = storage.database()
    started = time.perf_counter()
    models = Models()
    print(f"MODELS loaded in {time.perf_counter() - started:.0f}s", flush=True)
    budget = float(os.getenv("RELEVANCE_RUN_SECONDS", "10800"))
    counts = P.run_job(db, idx, models, analyse, args.max_articles, budget,
                       log=lambda line: print(line, flush=True))
    print(f"RELEVANCE SUMMARY {counts} | PEAK RAM {peak_ram_mb()} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
