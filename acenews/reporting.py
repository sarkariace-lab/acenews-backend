"""Publish diagnostics without storing source bodies, private notes or API responses."""

from collections import Counter
import json
import os
from pathlib import Path
from urllib.parse import urlsplit


def clean_title(value):
    return " ".join(str(value).split()).replace("::", " ").replace("##[", "")[:155]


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
