"""Whitelist the photo chosen by the authenticated resolver before publication."""

import re
from urllib.parse import urlsplit, unquote
from . import config as C

VERSION = "editorial-v6"
PROVIDERS = {"wikimedia", "openverse", "flickr", "unsplash", "pexels", "pixabay"}
TYPES = {
    "subject_file_photo",
    "person_file_photo",
    "representative_photo",
    "flag",
    "logo",
}


def url(value):
    if (
        not isinstance(value, str)
        or len(value) > 2048
        or any(c.isspace() or ord(c) < 32 for c in value)
    ):
        return None
    try:
        p = urlsplit(value)
        if (
            p.scheme == "https"
            and p.hostname
            and p.netloc == p.hostname
            and not p.fragment
            and "\\" not in unquote(value)
            and ".." not in unquote(p.path).split("/")
        ):
            return p
    except ValueError:
        return None


def approved(m):
    src = m["source"]
    asset, page, terms = map(
        url, (m["image_url"], m["image_source_url"], m["image_license_url"])
    )
    if not all((asset, page, terms)):
        return False
    if src == "pexels":
        return (
            asset.netloc == "images.pexels.com"
            and asset.path.startswith("/photos/")
            and page.netloc in ("www.pexels.com", "pexels.com")
            and page.path.startswith("/photo/")
            and terms.netloc == "www.pexels.com"
            and terms.path == "/license/"
            and m["image_license"] == "Pexels License"
        )
    if src == "unsplash":
        profile = url(m.get("author_url"))
        return (
            profile
            and profile.netloc == "unsplash.com"
            and profile.path.startswith("/@")
            and asset.netloc == "images.unsplash.com"
            and asset.path.startswith("/photo-")
            and page.netloc == terms.netloc == "unsplash.com"
            and page.path.startswith("/photos/")
            and terms.path == "/license"
            and m["image_license"] == "Unsplash License"
        )
    if src == "pixabay":
        return (
            asset.netloc == urlsplit(C.BASE).netloc
            and re.fullmatch(r"/api/v1/pixabay/\d{1,12}/[0-9a-f]{32}\.jpg", asset.path)
            and page.netloc == terms.netloc == "pixabay.com"
            and page.path.startswith("/photos/")
            and terms.path == "/service/license-summary/"
            and m["image_license"] == "Pixabay Content License"
        )
    commons = (
        src in {"wikimedia", "openverse"}
        and asset.netloc in ("upload.wikimedia.org", "thumb.wikimedia.org")
        and asset.path.startswith("/wikipedia/commons/")
        and page.netloc == "commons.wikimedia.org"
        and page.path.startswith("/wiki/File:")
    )
    flickr = (
        src in {"openverse", "flickr"}
        and re.fullmatch(r"(live|farm\d+)\.staticflickr\.com", asset.netloc)
        and page.netloc in ("flickr.com", "www.flickr.com")
        and page.path.startswith("/photos/")
    )
    if not (commons or flickr):
        return False
    license = m["image_license"]
    if license == "GODL-India":
        return (
            commons
            and terms.geturl()
            == "https://data.gov.in/sites/default/files/Gazette_Notification_OGDL.pdf"
        )
    paths = {"CC0": "publicdomain/zero/1.0", "Public domain": "publicdomain/mark/1.0"}
    match = re.fullmatch(r"CC (BY(?:-SA)?) (1\.0|2\.0|2\.5|3\.0|4\.0)", license)
    if match:
        paths[license] = f"licenses/{match[1].lower()}/{match[2]}"
    return (
        license in paths
        and terms.geturl().rstrip("/")
        == "https://creativecommons.org/" + paths[license]
    )


def normalize(m):
    if not isinstance(m, dict) or m.get("image_selection_version") != VERSION:
        return None
    src = m.get("source")
    if (
        not isinstance(src, str)
        or src not in PROVIDERS
        or src not in C.ENV.get("allowed_media", PROVIDERS)
    ):
        return None
    if (
        m.get("video")
        or m.get("image_is_event_photo") is not False
        or m.get("image_fallback_urls") != []
    ):
        return None
    text = (
        "asset_id",
        "image_type",
        "image_label",
        "image_alt",
        "image_credit",
        "image_source_url",
        "image_license",
        "image_license_url",
        "image_url",
        "image_photographer",
        "fetched_at",
    )
    if any(
        not isinstance(m.get(k), str)
        or not m[k].strip()
        or len(m[k]) > 2048
        or re.search(r"[\x00-\x08\x0b-\x1f<>]", m[k])
        for k in text
    ):
        return None
    if m["image_type"] not in TYPES or not approved(m):
        return None
    if (
        src in {"unsplash", "pexels", "pixabay"}
        and m["image_type"] != "representative_photo"
    ):
        return None
    if m["image_type"] == "person_file_photo":
        qid = m.get("image_wikidata_id")
        if not isinstance(qid, str) or not re.fullmatch(r"Q[1-9][0-9]{0,18}", qid):
            return None
    if any(
        type(m.get(k)) is not int or m[k] <= 0 for k in ("image_width", "image_height")
    ):
        return None
    if (
        m["image_url"] != m.get("url")
        or m["image_credit"] != m.get("credit_text")
        or m["image_source_url"] != m.get("credit_url")
    ):
        return None
    out = {k: m[k] for k in text}
    for k in (
        "image_subject",
        "image_title",
        "image_subject_kind",
        "image_match",
        "image_discovery",
        "image_wikidata_id",
    ):
        if (
            isinstance(m.get(k), str)
            and len(m[k]) <= 500
            and not re.search(r"[<>\x00-\x1f]", m[k])
        ):
            out[k] = m[k]
    return dict(
        out,
        source=src,
        provider=src,
        image_provider=src,
        image_origin=src,
        url=m["image_url"],
        image_original_url=m["image_url"],
        thumb_url=m["image_url"],
        credit_text=m["image_credit"],
        author_name=m["image_photographer"],
        credit_name=m["image_photographer"],
        credit_url=m["image_source_url"],
        source_page_url=m["image_source_url"],
        author_url=m["author_url"] if src == "unsplash" else None,
        license=m["image_license"],
        image_license_page=m["image_license_url"],
        image_selection_version=VERSION,
        image_status="ready",
        image_is_event_photo=False,
        image_fallback_urls=[],
        photo_id=m["asset_id"],
        image_reason=None,
        width=m["image_width"],
        height=m["image_height"],
        image_width=m["image_width"],
        image_height=m["image_height"],
    )


def fields(m):
    # Keep the same flat keys on every selection, including a reuse-limit fallback.
    # The app reads the full title and subject kind from the nested descriptor.
    aliases = {
        k: v for k, v in m.items()
        if k.startswith("image_") and k not in {"image_title", "image_subject_kind"}
    }
    for key in ("image_match", "image_subject", "image_wikidata_id", "image_discovery"):
        aliases.setdefault(key, None)
    return dict(aliases, image=m, photo_id=m["photo_id"])
