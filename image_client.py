"""Publisher contract shared with acenews-backend/image_client.py."""
import os
import time
from urllib.parse import urlparse
import requests

IMAGE_VERSION = "acenews-real-photo-v3"
IMAGE_FIELDS = (
    "image_url", "image_original_url", "image_fallback_urls", "image_type", "image_label", "image_alt", "image_width", "image_height",
    "image_credit", "image_photographer", "image_source_url", "image_provider", "image_origin",
    "image_license", "image_license_url", "image_license_page", "image_subject", "image_wikidata_id",
    "image_discovery", "image_match", "image_is_event_photo", "image_selection_version", "photo_id",
)


def image_update(result):
    if not isinstance(result, dict) or result.get("schema_version") != IMAGE_VERSION:
        return {}
    if result.get("status") == "no_match":
        return {"image_url": "", "image_status": "no_match", "image_reason": result.get("reason", "no_match"),
                "image_selection_version": IMAGE_VERSION}
    if result.get("status") != "success" or not isinstance(result.get("image"), dict):
        return {}  # transient failures must never erase a valid saved image
    image = result["image"]
    if (image.get("image_type") not in ("person_file_photo", "subject_file_photo", "publisher_photo") or
        image.get("image_selection_version") != IMAGE_VERSION or
        not image.get("image_license") or not image.get("image_source_url") or not image.get("image_credit")):
        return {}
    for field in ("image_url", "image_source_url", "image_license_url"):
        try:
            p = urlparse(image.get(field, ""))
            if p.scheme != "https" or not p.hostname or p.username or p.password:
                return {}
        except (ValueError,TypeError):
            return {}
    return {**{k:image[k] for k in IMAGE_FIELDS if k in image}, "image_status":"ready", "image_reason":""}


def resolve_article_image(article, *, refresh=False):
    base = os.getenv("ACENEWS_IMAGE_API_BASE", os.getenv("IMAGE_BACKEND_BASE_URL", "https://acenews-image-backend.onrender.com")).rstrip("/")
    token = os.getenv("ACENEWS_IMAGE_API_TOKEN", "").strip()
    if not base or not token:
        return {}
    payload = {"article_id":str(article.get("article_id") or article.get("id") or ""),
               "title":str(article.get("title") or "")[:500], "brief":str(article.get("brief") or "")[:1500],
               "link":str(article.get("link") or "")[:2048],
               "category":str(article.get("category") or "")[:60], "max_images":1, "refresh":refresh}
    if not payload["article_id"] or not payload["title"]:
        return {}
    for attempt in range(2):
        try:
            r=requests.post(base+"/api/v1/resolve",headers={"X-API-Key":token},json=payload,timeout=(5,100))
            if r.status_code in (429,502,503,504) and attempt == 0:
                time.sleep(3); continue
            r.raise_for_status()
            result=image_update(r.json())
            if result.get("image_status")=="no_match" and article.get("image_url") and article.get("image_status")=="ready":
                return {}  # a failed re-search must not erase a working image
            if result: return result
        except (requests.RequestException,ValueError,TypeError):
            if attempt == 0: time.sleep(3)
    return {}  # Keep saved photos during provider outages; the repair job retries.
