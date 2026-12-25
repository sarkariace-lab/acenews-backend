"""Use only reviewed descriptors. Rebuild all legacy aliases from trusted fields."""

import os, time
import requests
from acenews import config as C, media as M, editorial_photo

IMAGE_VERSION = M.VERSION
IMAGE_FIELDS = tuple(M.legacy(M.generated("general", "schema")))
KEYS = set(M.generated("general", "schema")) | {"photo_id", "video"}


def image_update(result):
    if (
        not isinstance(result, dict)
        or result.get("schema_version") != IMAGE_VERSION
        or result.get("status") != "success"
    ):
        return {}
    item = result.get("image")
    if not isinstance(item, dict):
        return {}
    if item.get("image_selection_version") == editorial_photo.VERSION:
        photo = editorial_photo.normalize(item)
        return M.legacy(photo) if photo else {}
    m = {k: item[k] for k in KEYS if k in item}
    if not M.valid(m) or m.get("video"):
        return {}
    # Never propagate supplied fallback links, labels, alt text or unknown metadata.
    if m["source"] == "generated":
        if any(
            m.get(k) is not None
            for k in ("credit_url", "source_page_url", "author_url")
        ):
            return {}
    return M.legacy(m)


def resolve_article_image(article, *, refresh=False, used="", recent=()):
    """used: the keys of all photos that stories have had (acenews/photos.py), recent: the
    subjects of the latest ones. The service leaves out the first and avoids the second."""
    token = os.getenv("ACENEWS_IMAGE_API_TOKEN", "").strip()
    story = str(
        article.get("article_id")
        or article.get("id")
        or M.digest(article.get("link", ""))
    )
    cat = M.category(article.get("topic") or article.get("category"))
    payload = {
        "article_id": story,
        "category": cat,
        "title": str(article.get("title") or "").strip()[:500] or "Category illustration",
        "brief": str(article.get("brief") or "").strip()[:1500],
        "max_images": 1,
        "refresh": refresh,
    }
    if used:
        payload["used"] = used
    if recent:
        payload["recent"] = [str(s)[:200] for s in recent][-100:]
    if token and C.BASE.startswith("https://"):
        for attempt in range(2):
            try:
                r = requests.post(
                    C.BASE + "/api/v1/resolve",
                    headers={"X-API-Key": token},
                    json=payload,
                    timeout=(5, 40),
                    allow_redirects=False,
                )
                if r.status_code in (429, 502, 503, 504) and not attempt:
                    time.sleep(2)
                    continue
                r.raise_for_status()
                result = image_update(r.json())
                if result:
                    return result
            except (requests.ConnectionError, requests.Timeout):
                if not attempt:
                    time.sleep(2)
                    continue
            except (requests.RequestException, ValueError, TypeError):
                pass
            break
    return M.legacy(M.generated(cat, story))
