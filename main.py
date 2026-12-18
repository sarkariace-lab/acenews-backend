"""Optional HTTP API alongside existing direct Firestore readers."""

from collections import OrderedDict
from threading import Lock
import re, time
from flask import Flask, jsonify, request, abort
from google.cloud.firestore_v1.base_query import FieldFilter
from acenews import storage as S, config as C, media as M, editor as E
from acenews.publication import registry, active

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 8192
limits = OrderedDict()
lock = Lock()


def public(row, blocks):
    if (
        not row
        or row.get("status") != "published"
        or not row.get("quality_report", {}).get("passed")
    ):
        return None
    if S.blocked(blocks, row["link"], row["source"]) or not active(
        registry().get(row["source"]), blocks
    ):
        return None
    m = row.get("image")
    if not M.valid(m) or not all(row.get(k) == v for k, v in M.legacy(m).items()):
        return None
    forbidden = {
        "source_title",
        "raw_text",
        "source_text",
        "facts",
        "rss_summary",
        "source_material",
        "publisher_image",
        "og_image",
        "thumbnail",
    }
    data = {
        k: v for k, v in row.items() if not k.startswith("_") and k not in forbidden
    }
    if any(
        not E.safe(s)
        for k, v in data.items()
        if k != "link" and not k.startswith("image")
        for s in E.strings(v)
    ):
        return None
    return data


@app.after_request
def no_cache(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/v1/config")
def config():
    return jsonify(features={"ask_ace": False})


@app.get("/v1/sources")
def sources():
    blocks = S.blocklist(S.database())
    all_sources = registry()
    for name, base_url in C.SCIENCE_SOURCES.items():
        all_sources[name] = {
            "name": name,
            "base_url": base_url,
            "fetch_mode": "full_text",
            "blocked": False,
            **C.setting("sources", {}).get(name, {}),
        }
    return jsonify(
        [
            {"name": s["name"], "base_url": s["base_url"]}
            for s in all_sources.values()
            if active(s, blocks)
        ]
    )


@app.get("/v1/articles")
def articles():
    db = S.database()
    blocks = S.blocklist(db)
    q = (
        db.collection("current_affairs")
        .where(filter=FieldFilter("status", "==", "published"))
        .limit(100)
    )
    rows = [a for doc in q.stream() if (a := public(doc.to_dict(), blocks))]
    rows.sort(
        key=lambda a: (a["hero_eligible"], a["exam_relevance_score"]), reverse=True
    )
    return jsonify(rows)


@app.get("/v1/articles/<uid>")
def detail(uid):
    db = S.database()
    item = public(
        db.collection("current_affairs").document(uid).get().to_dict(), S.blocklist(db)
    )
    if not item:
        abort(404)
    return jsonify(item)


@app.post("/v1/report")
def report():
    now = time.monotonic()
    ip = request.remote_addr
    with lock:
        hits = [t for t in limits.get(ip, []) if now - t < 60]
        if len(hits) >= C.REPORT_LIMIT:
            abort(429)
        limits[ip] = hits + [now]
        limits.move_to_end(ip)
        if len(limits) > 4096:
            limits.popitem(last=False)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400)
    uid, reason, contact = [body.get(k) for k in ("article_id", "reason", "contact")]
    if not isinstance(uid, str) or not re.fullmatch(r"[\w-]{1,160}", uid):
        abort(400)
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000:
        abort(400)
    if contact is not None and (not isinstance(contact, str) or len(contact) > 254):
        abort(400)
    S.database().collection("_reports").document().create(
        dict(
            article_id=uid,
            reason=reason.strip(),
            contact=contact,
            at=S.firestore.SERVER_TIMESTAMP,
        )
    )
    return jsonify(received=True), 201
