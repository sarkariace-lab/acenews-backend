"""Publish diagnostics without storing source bodies, private notes or API responses."""

from collections import Counter
import json
import os
from pathlib import Path
from urllib.parse import urlsplit


def clean_title(value):
    return " ".join(str(value).split()).replace("::", " ").replace("##[", "")[:155]


# A story of this exam value should not be missing from the day.
BIG = 80


class Report:
    def __init__(self, publish):
        self.path = os.getenv("ACENEWS_REPORT")
        self.data = dict(
            mode="publish" if publish else "preview",
            outcome="running",
            counts={},
            items=[],
            pending_review=0,
        )
        self.flush()

    def flush(self):
        if self.path:
            path = Path(self.path)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(path)

    def record(self, row, stage, issues=(), **details):
        title = clean_title(row.get("title", ""))
        domain = urlsplit(row["link"]).hostname
        item = dict(
            id=row["id"],
            source=row["source"],
            title=title,
            domain=domain,
            stage=stage,
            issues=list(dict.fromkeys(issues)),
            event=row.get("_event") or row["id"],
            **details
        )
        self.data["items"].append(item)
        if issues:
            print(
                "QUALITY REJECTED:",
                ",".join(item["issues"]),
                "|",
                title,
                "|",
                domain,
                "stage",
                stage,
                "score",
                item.get("score", "-"),
                "words",
                item.get("words", "-"),
                "access",
                item.get("access", "-"),
            )
        self.flush()

    def missed(self, queue):
        """The big stories of the day that got no article, and what stood in the way."""
        why, done = {}, set()
        for item in self.data["items"]:
            if item["stage"] == "validated":
                done.add(item["event"])
            elif item["issues"]:
                why.setdefault(item["event"], []).append(
                    f"{item['source']}: {','.join(item['issues'])[:80]}"
                )
        big = [r for r in queue if r.get("_desk_value", 0) >= BIG]
        rows = [r for r in big if r.get("_event", r["id"]) not in done]
        self.data["big_stories"] = len(big)
        self.data["missed"] = [
            dict(
                value=r["_desk_value"],
                title=clean_title(r["title"]),
                why=why.get(r.get("_event", r["id"]), ["not reached"])[:4],
            )
            for r in rows
        ]
        print("BIG STORIES", len(big), "in the queue,", len(big) - len(rows), "covered")
        for item in self.data["missed"]:
            print("BIG STORY MISSED", item["value"], "|", item["title"][:95], "|", " / ".join(item["why"]))
        self.flush()

    def finish(self, count, gen, reason):
        items = self.data["items"]
        self.data.update(
            accepted=count,
            stop_reason=reason,
            counts=dict(Counter(i["stage"] for i in items)),
            issues=dict(Counter(s for item in items for s in item["issues"])),
            model_stats=dict(gen.stats),
        )
        self.data["outcome"] = "ready" if count else "no_publication"
        self.flush()
        print(
            "RUN REPORT",
            reason,
            "checked",
            len(items),
            "accepted",
            count,
            "pending_review",
            self.data["pending_review"],
        )


def save_run(db, run, gen, *, saved, target, category_counts, source_counts):
    """Write one private scraper_runs summary. Telemetry never fails a run."""
    if not run.apply:
        return None
    from datetime import datetime, timezone
    from firebase_admin import firestore

    now = datetime.now(timezone.utc)
    run_id = os.getenv("GITHUB_RUN_ID") or now.strftime("%H%M%S")
    attempt = os.getenv("GITHUB_RUN_ATTEMPT", "1")
    doc_id = f"{now:%Y-%m-%d}_{run_id}_{attempt}"
    data = run.report.data
    stats = dict(gen.stats)
    summary = dict(
        run_id=run_id,
        code_version=os.getenv("GITHUB_SHA", "local"),
        trigger=os.getenv("GITHUB_EVENT_NAME", "local"),
        target=target,
        articles_saved=saved,
        pending_review=data.get("pending_review", 0),
        stop_reason=data.get("stop_reason", ""),
        outcome=data.get("outcome", ""),
        raw=data.get("raw", 0),
        candidates=data.get("candidates", 0),
        queue=data.get("queue", 0),
        category_counts={k: int(v) for k, v in category_counts.items()},
        source_counts={k: int(v) for k, v in source_counts.items()},
        stage_counts=data.get("counts", {}),
        top_issues=dict(Counter(data.get("issues", {})).most_common(15)),
        failed_feeds=list(getattr(run, "failed_feeds", [])),
        model_calls=int(stats.get("model_calls", 0)),
        qwen_calls=int(stats.get("qwen_calls", 0)),
        static_gk_ready=int(stats.get("static_gk_ready", 0)),
        reviewed=int(stats.get("reviewed", 0)),
        finished_at=firestore.SERVER_TIMESTAMP,
    )
    try:
        db.collection("scraper_runs").document(doc_id).set(summary)
        print("SCRAPER RUN RECORDED", doc_id, "saved", saved)
        return doc_id
    except Exception as exc:  # noqa: BLE001 - telemetry must not break publishing
        print("::warning::scraper_runs write failed:", type(exc).__name__)
        return None
