"""Replay local private drafts through the deterministic English checks only."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from acenews import facts, editor, precision, quality, study


def replay(record):
    doc = record.get("firestore") or record["firestore_document"]
    if doc["status"] != "pending_review" or doc["is_active"] is not False:
        raise ValueError("expected an inactive pending document")
    fetched = record.get("retrieved") or record["source_retrieval"]
    raw = fetched["text"]
    digest = sha256(raw.encode()).hexdigest()
    if any(
        v and v != digest for v in (fetched.get("sha256"), doc.get("source_sha256"))
    ):
        raise ValueError("source hash mismatch")
    info = record.get("report", {})
    title = info.get("title") or doc.get("source_title")
    if not title:
        raise ValueError(
            "include the original report title for headline and relevance checks"
        )
    row = dict(
        id=doc["article_id"],
        title=title,
        source=doc["source"],
        link=doc["link"],
    )
    refs = [
        dict(
            ref,
            text=record["secondary"][ref["url"]] if i else editor.clean(raw)[:10500],
        )
        for i, ref in enumerate(doc["sources"])
    ]
    if refs[0]["url"] != row["link"]:
        raise ValueError("source URL mismatch")
    try:
        study.reader_score(row, raw)
        preflight = "eligible"
    except ValueError as exc:
        preflight = str(exc)
    # For older exports only restore equivalent forms against the cited sources.
    # Do not guess which values the editor required, or invent a second source.
    plan = doc.get("source_plan")
    draft = doc["draft"]
    context = next((f["source"] for f in draft["evidence"] if f["source"]), 0)
    format_plan = plan or dict(
        context_source=context, context_detail="", names=[], numbers=[], dates=[]
    )
    for ref in refs[1:]:
        ref["text"] = editor.clean(ref["text"])
    if "required" not in format_plan:
        format_plan = dict(
            format_plan,
            **facts.freeze(editor.clean(title), editor.clean(raw)),
            title=editor.clean(title),
            primary_words=row["_metrics"]["words"],
        )
    clean = quality.clean_fields(precision.restore(draft, format_plan, refs))
    guard = editor.Guard(row["title"], "\n".join([raw, *(r["text"] for r in refs[1:])]))
    article = study.build(row, clean, refs, info.get("score", 0), "general")
    faults = list(study.english_problems(article, refs, guard, format_plan))
    return dict(
        id=row["id"],
        run=record.get("run"),
        source=row["source"],
        title=title,
        saved_issues=doc["issues"],
        saved_quiz_reason=doc.get("quiz_reason"),
        primary_hash_verified_against_run=bool(doc.get("source_sha256")),
        source_plan_available=bool(plan),
        original_words=fetched.get("words"),
        cleaned_words=row["_metrics"]["words"],
        preflight=preflight,
        changed_by_cleanup=clean != draft,
        english_issues=sorted({f"{k}={reason}" for k, reason, _ in faults}),
        details=[
            dict(field=k, issue=reason, advice=advice) for k, reason, advice in faults
        ],
        body_words=len(article["content"].split()),
        paragraph_words=[len(p.split()) for p in study.paragraphs(article["content"])],
        required=format_plan.get("required", []),
        warnings=article.get("_quality_warnings", []),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("--report", type=Path)
    args = p.parse_args()
    files = sorted(args.input.rglob("*.json")) if args.input.is_dir() else [args.input]
    if not files or (
        args.report and any(args.report.resolve() == f.resolve() for f in files)
    ):
        p.error("supply local fixtures and a separate output path")
    start = monotonic()
    results = []
    for path in files:
        print("REPLAY", path.name)
        item = replay(json.loads(path.read_text(encoding="utf-8")))
        print(item["preflight"], item["english_issues"])
        results.append(item)
    summary = dict(
        checks="Offline primary length, reader score and English validators only. No publishing.",
        limitations="Re-fetched text, missing headings, category and RSS data may differ from the run. Older exports rebuild required facts from cleaned text. Missing context plans cannot be reconstructed. Hindi, editorial audit, quiz, image and database checks are excluded.",
        total=len(results),
        english_passed=sum(not r["english_issues"] for r in results),
        eligible_english=sum(
            not r["english_issues"] and r["preflight"] == "eligible" for r in results
        ),
        thin_sources=sum(r["preflight"] == "thin_source" for r in results),
        plans_available=sum(r["source_plan_available"] for r in results),
        items=results,
    )
    if args.report:
        args.report.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(
        f"Replayed {len(results)} in {monotonic()-start:.2f}s. English passed {summary['english_passed']}. No live checks."
    )


if __name__ == "__main__":
    main()
