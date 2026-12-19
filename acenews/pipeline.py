"""One path for new articles, backfill, translations and quizzes."""

from datetime import datetime, timezone
from . import config as C, editor as E, media as M
import education as edu
from .acebrain import AceBrain
from image_client import resolve_article_image

BODY = edu.obj(
    {
        **{
            k: edu.STR
            for k in (
                "title",
                "story_title",
                "brief",
                "content",
                "what_happened",
                "background",
                "why_it_matters",
                "exam_relevance",
                "key_takeaway",
            )
        },
        "key_facts": edu.arr(edu.STR),
        "quick_revision": edu.arr(edu.obj({"question": edu.STR, "answer": edu.STR})),
    }
)


def sections(d, f, relevant):
    seen = [d["brief"]]

    def add(s):
        if not s or not E.safe(s) or E.repeats(s, seen) or not E.grounded(s, f):
            return ""
        seen.append(s)
        return s

    out = {"content": add(d.get("content"))}
    for k in (
        "what_happened",
        "background",
        "key_facts",
        "why_it_matters",
        "exam_relevance",
        "quick_revision",
        "key_takeaway",
    ):
        v = d.get(k)
        if k == "key_facts":
            out[k] = [s for b in (v or []) if (s := add(b))][:3]
        elif k == "quick_revision":
            out[k] = []
            out["revision_points"] = []
            for card in (v or []) if relevant else []:
                q, a = card["question"], card["answer"]
                if q.endswith("?") and a and add(q + " " + a):
                    out[k].append(dict(question=q, answer=a))
                    out["revision_points"].append(q + " → " + a)
                    if len(out[k]) == 3:
                        break
        elif k == "exam_relevance":
            out[k] = add(v) if relevant and v and E.hook(v, f) else ""
        else:
            out[k] = add(v)
    out["key_takeaway"] = out["key_takeaway"] or None
    if not out["content"]:
        # The reader renders DNA fields and body together. Move, never mirror.
        for name in ("background", "why_it_matters", "what_happened"):
            if out[name]:
                out["content"], out[name] = out[name], ""
                break
    if not out["content"] and out["key_facts"]:
        out["content"] = out["key_facts"].pop(0)
    return out


def distinct(a):
    seen = [a.get("brief") or ""]
    if len(a.get("key_facts", [])) > 3 or len(a.get("quick_revision", [])) > 3:
        return False
    for k in ("content", *edu.SECTION_KEYS, "key_takeaway"):
        for value in E.strings(a.get(k)):
            if not value:
                continue
            if E.repeats(value, seen):
                return False
            seen.append(value)
    return True


def valid_quiz(a):
    try:
        return bool(
            a.get("has_quiz") and edu.validate_quiz(a["quiz"], edu.grounding(a))
        )
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


def publish_gate(article):
    a = article
    f = a.get("_facts", {})
    guard = a.get("_guard")
    score = a.get("exam_relevance_score", -1)
    relevant = score >= C.EXAM
    texts = list(
        E.strings(
            [
                a.get(k)
                for k in (
                    *edu.TEXT_FIELDS,
                    *edu.LIST_FIELDS,
                    "story_title",
                    "key_takeaway",
                    "quick_revision",
                    "localizations",
                    "quiz",
                )
            ]
        )
    )
    lang = a.get("localizations", {})
    try:
        edu.validate_translation(edu.english(a), lang["hi"])
        language = lang["en"] == edu.english(a) and distinct(lang["hi"])
    except (ValueError, KeyError, TypeError):
        language = False
    image = a.get("image")
    checks = {
        "image": M.valid(image)
        and not image.get("video")
        and all(a.get(k) == v for k, v in M.legacy(image).items()),
        "headline": bool(
            guard
            and E.headline(a.get("title"), guard, C.TITLE)
            and E.headline(a.get("story_title"), guard, C.CARD)
        ),
        "overlap": bool(guard and all(guard.ok(s) for s in texts)),
        "clean": all(E.safe(s) for s in texts),
        "brief": E.brief_ok(a.get("brief")),
        "facts": E.facts_ok(f)
        and (score < C.HERO or len({E.norm(x) for x in f["what"]}) >= C.MIN_FACTS),
        "added_value": score < C.HERO
        or bool(
            a.get("content")
            and E.grounded(a["content"], f)
            and len(E.words(a["content"])) >= C.MIN_BRIEF
        ),
        "distinct_sections": distinct(a),
        "quiz": (a.get("quiz") is None and not a.get("has_quiz"))
        or (relevant and valid_quiz(a)),
        "grounded": bool(
            f
            and all(
                E.grounded(a.get(k, ""), f) for k in ("title", "story_title", "brief")
            )
        ),
        "language": language,
        "unique": not E.duplicate(a.get("title", ""), f, a.get("_prior", [])),
        "relevance": 0 <= score <= 100
        and a.get("hero_eligible") == (score >= C.HERO)
        and a.get("exam_relevant") == relevant
        and (not a.get("exam_relevance") or E.hook(a["exam_relevance"], f))
        and (
            relevant
            or not any(
                a.get(k)
                for k in ("exam_relevance", "quick_revision", "revision_points", "quiz")
            )
        ),
    }
    reasons = [k for k, v in checks.items() if not v]
    return dict(passed=not reasons, checks=checks, reasons=reasons)


def held(reason):
    return dict(
        status="held",
        is_active=False,
        publish_state="held",
        quality_report=dict(passed=False, checks={reason: False}, reasons=[reason]),
    )


def process(row, raw, gen, prior=(), resolve=resolve_article_image, stored=None):
    title = row["title"]
    guard = E.Guard(
        title, raw + "\n" + (row.get("rss_summary") or ""), row.get("_headings", ())
    )
    brain = isinstance(gen, AceBrain)
    if brain:
        facts = gen.extract(raw, guard)
    else:
        facts = stored if stored and E.facts_ok(stored) else E.extract(gen, raw, title)
    private = dict(
        source=row["source"],
        link=row["link"],
        published_at=row.get("date"),
        source_title=title,
        sha256=M.digest(raw),
        facts=facts,
    )
    score, topic = E.score(
        title + " " + " ".join(E.strings(facts)), row.get("category", "")
    )
    relevant = score >= C.EXAM
    if brain and row.get("_active_required") and score < C.HERO:
        return held("below_reader_threshold"), private
    base = dict(
        id=row["id"],
        article_id=row["id"],
        date=row.get("date"),
        link=row["link"],
        source=row["source"],
        topic=topic,
        category={
            "international": "International",
            "economy": "Economy",
            "science": "Science",
            "sports": "Sports",
            "environment": "Science",
        }.get(topic, "National"),
        exam_relevant=relevant,
        exam_relevance_score=score,
        hero_eligible=score >= C.HERO,
        quality_score=score,
        source_type="news",
        source_sufficient=True,
        explanation_mode="facts",
        content_version="facts_v1",
        language="en",
    )
    if brain:
        base.update(
            content_version="acebrain_news_v1",
            explanation_mode="acebrain",
            writer_model="Qwen2.5-1.5B-Instruct",
            translation_model="IndicTrans2-en-hi-200M",
            published_at_millis=int(
                row["datetime"].replace(tzinfo=timezone.utc).timestamp() * 1000
            )
            if isinstance(row.get("datetime"), datetime)
            else int(datetime.now(timezone.utc).timestamp() * 1000),
        )
    last = held("writing")
    for i in range(C.ATTEMPTS):
        try:
            d = (
                gen.draft(facts, i, last["quality_report"]["reasons"][0])
                if brain
                else gen.ask(
                    E.WRITE
                    + " Provide content as a standalone explanatory paragraph using additional facts and connections beyond the brief. Never concatenate study sections. Do not repeat its details in any section. If there is insufficient material, use an empty string."
                    + f" Headline <= {C.TITLE} characters. Story title <= {C.CARD} characters."
                    + i * E.RETRY,
                    facts,
                    BODY,
                )
            )
            for k, limit in (("title", C.TITLE), ("story_title", C.CARD)):
                if not E.headline(d.get(k), guard, limit):
                    if not brain and i == C.ATTEMPTS - 1:
                        d[k] = E.template(facts, guard, limit)
                    if not E.headline(d.get(k), guard, limit):
                        raise ValueError("headline")
            if brain:
                # Do not move an overlapping optional detail into the body.
                d["key_facts"] = [v for v in d["key_facts"] if guard.ok(v)]
                if not guard.ok(d["content"]):
                    raise ValueError("overlap")
                if E.repeats(d["content"], [d["brief"]]):
                    raise ValueError("insufficient_body")
            a = {
                **base,
                **{k: d[k] for k in ("title", "brief", "story_title")},
                **sections(d, facts, relevant),
            }
            if not E.brief_ok(a["brief"]):
                raise ValueError("brief")
            if not all(
                E.safe(v) and guard.ok(v)
                for v in E.strings([a[k] for k in BODY["properties"]])
            ):
                raise ValueError("overlap")
            if not all(
                E.grounded(a[k], facts) for k in ("title", "story_title", "brief")
            ):
                raise ValueError("grounded")
            if brain and (
                not a["content"]
                or len(E.words(a["content"])) < C.MIN_BRIEF
                or not a["content"].endswith((".", "!", "?"))
            ):
                raise ValueError("insufficient_body")
            if not a["content"] and a["hero_eligible"]:
                raise ValueError("insufficient_body")
            a["reading_time_minutes"] = max(1, (len(a["content"].split()) + 199) // 200)
            en = edu.english(a)
            hi = gen.translate(
                en,
                facts=facts,
                check=guard.ok,
                story={"title": a["story_title"], "key_takeaway": a["key_takeaway"]},
            )
            edu.validate_translation(en, hi)
            if not all(E.safe(s) and guard.ok(s) for s in E.strings(hi)):
                raise ValueError("language")
            h = edu.digest(a)
            qs = None
            if relevant:
                try:
                    questions = gen.quiz(a)
                    if questions and all(
                        E.safe(s) and guard.ok(s) for s in E.strings(questions)
                    ):
                        qs = [
                            {**q, "content_hash": h}
                            for q in edu.validate_quiz(questions, edu.grounding(a))
                        ]
                except (ValueError, RuntimeError, KeyError, AttributeError, TypeError):
                    pass
            a.update(
                localizations={"en": en, "hi": hi},
                translation_status="ready",
                translation_error=None,
                translation_version=edu.VERSION,
                translation_content_hash=h,
                content_schema_version=3,
                quiz=qs,
                has_quiz=bool(qs),
                quiz_status="ready" if qs else None,
                quiz_question_count=len(qs or []),
                quiz_error=None,
                quiz_schema_version=edu.VERSION,
                quiz_content_hash=h if qs else None,
                quiz_generation_version=edu.VERSION,
                quiz_updated_at=datetime.now(timezone.utc),
            )
            a.update(resolve(a))
            report = publish_gate(dict(a, _guard=guard, _facts=facts, _prior=prior))
            if report["passed"]:
                # Legacy clients always promote their first active result, even after filtering.
                a.update(
                    status="published",
                    publish_state="published",
                    is_active=a["hero_eligible"],
                    quality_report=report,
                )
                return a, private
            last = {**held("gate"), "quality_report": report}
            if "unique" in report["reasons"]:
                break
        except (KeyError, ValueError, TypeError, AttributeError, IndexError) as e:
            if brain:
                gen.stats[
                    str(e)
                    if str(e)
                    in {
                        "insufficient_body",
                        "editorial_review",
                        "back_translation",
                        "language",
                        "headline",
                        "brief",
                        "overlap",
                        "grounded",
                    }
                    else "invalid_draft"
                ] += 1
            last = held(
                str(e)
                if str(e)
                in {
                    "headline",
                    "brief",
                    "overlap",
                    "language",
                    "grounded",
                    "insufficient_body",
                    "editorial_review",
                    "back_translation",
                    "incomplete_generation",
                }
                else "invalid_generation"
            )
    return last, private
