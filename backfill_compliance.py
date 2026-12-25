"""Reprocess published records with versioned exports and resumable progress."""

import argparse, json, os
from collections import Counter
from pathlib import Path
from acenews import feed, publication as P, storage as S, media as M, editor as E
from education import Unavailable
from acenews.acebrain import AceBrain
from current_affairs import request_gemini_with_fallback, GEMINI_API_KEY


def run(db, gen, limit=None, apply=False, after="", backup=None, resume=False):
    if apply and (not gen.enabled or not backup):
        raise ValueError("Apply requires Gemini and --backup PATH")
    if limit is not None and limit < 1:
        raise ValueError("limit must be positive")
    state = Path(str(backup if apply else ".compliance-preview") + ".cursor")
    if resume and state.exists():
        after = state.read_text().strip()
    totals = Counter(processed=0, passed=0, held=0)
    reasons = Counter()
    blocks = S.blocklist(db)
    prior = S.prior_articles(db)
    crawl = P.crawler(blocks) if gen.enabled else None
    col = db.collection("current_affairs")
    for snap in S.pages(col):
        if snap.id <= after:
            continue
        old = snap.to_dict()
        if (
            not old.get("legacy_hold")
            and not old.get("is_active")
            and old.get("status") != "published"
        ):
            continue
        if not gen.enabled:
            failures = ["model_not_configured"]
            if not old.get("quality_report", {}).get("passed"):
                failures.append("unverified_legacy")
            if not M.valid(old.get("image")):
                failures.append("image")
            if not E.brief_ok(old.get("brief")):
                failures.append("brief")
            if old.get("source_text"):
                failures.append("stored_source_text")
            if not all(
                E.safe(s)
                for s in E.strings(
                    [
                        old.get("localizations"),
                        old.get("quiz_status"),
                        old.get("translation_status"),
                    ]
                )
            ):
                failures.append("unclean")
        else:
            if gen.remaining < 4:
                print("Budget reached before", snap.id)
                break
            src = db.collection("_article_sources").document(snap.id).get()
            meta = src.to_dict() or {}
            row = {
                **old,
                "id": snap.id,
                "title": meta.get("source_title") or old.get("title", ""),
            }
            if S.blocked(blocks, row["link"], row["source"]):
                continue
            try:
                data, private = P.generate(
                    crawl,
                    row,
                    gen,
                    [v for k, v in prior.items() if k != snap.id],
                    blocks,
                    meta.get("facts") or old.get("facts"),
                    preview=not apply,
                )
            except Unavailable as e:
                print("Generation stopped before", snap.id, str(e))
                break
            failures = data["quality_report"]["reasons"]
            if apply:
                if set(failures) & {
                    "host_backoff",
                    "network",
                    "robots_unavailable",
                    "source_unavailable",
                }:
                    print("Transient source error, stopped before", snap.id)
                    break
                questions = list(snap.reference.collection("mcqs").stream())
                S.backup(backup, [snap, src, *questions])
                S.save(db, snap.id, data, private, snap.update_time, questions)
            if failures:
                prior.pop(snap.id, None)
            else:
                prior[snap.id] = (data["title"], private["facts"])
        totals["processed"] += 1
        totals["held" if failures else "passed"] += 1
        reasons.update(failures)
        state.write_text(snap.id)
        if limit and totals["processed"] >= limit:
            break
    if apply:
        feed.rebuild(db)
    print(
        "APPLY" if apply else "DRY RUN",
        "generation" if gen.enabled else "offline audit, no rewrites",
    )
    print("processed | passed | held | reasons")
    print(
        totals["processed"],
        totals["passed"],
        totals["held"],
        json.dumps(dict(reasons), sort_keys=True),
        sep=" | ",
    )
    return totals


def main(argv=None):
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--after", default="")
    p.add_argument("--backup")
    p.add_argument("--limit", type=int)
    a = p.parse_args(argv)
    run(
        S.database(),
        AceBrain(request_gemini_with_fallback, enabled=bool(GEMINI_API_KEY)),
        a.limit,
        a.apply,
        a.after,
        a.backup,
        a.resume,
    )


if __name__ == "__main__":
    main()
