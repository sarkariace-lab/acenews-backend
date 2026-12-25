"""Media descriptors shared across the standalone publisher deployments."""

from datetime import datetime, timezone
from hashlib import sha256
import os, re
from urllib.parse import urlsplit, unquote
import requests
from . import config as C, editorial_photo

VERSION = "acenews-illustration-v4"


def category(value):
    key = str(value).strip().lower()
    key = C.ALIASES.get(key, key)
    return key if key in C.QUERIES else "general"


def digest(value):
    return sha256(value.encode()).hexdigest()


def describe(kind, url, name, author, page, license, uid, **extra):
    credit = f"{name} on Pexels" if kind == "pexels" else name
    return dict(
        source=kind,
        provider=kind,
        url=url,
        thumb_url=url,
        credit_text=credit,
        credit_url=page,
        credit_name=name,
        author_name=name,
        author_url=author,
        source_page_url=page,
        license=license,
        asset_id=str(uid),
        fetched_at=datetime.now(timezone.utc).isoformat(),
        avg_color=None,
        **extra,
    )


def generated(cat, story):
    cat = category(cat)
    uid = digest(story)[:24]
    return describe(
        "generated",
        f"{C.BASE}/cards/{cat}/{uid}.jpg",
        "AceNews",
        None,
        None,
        "AceNews",
        uid,
        width=1200,
        height=675,
    )


def trusted(url, hosts):
    try:
        p = urlsplit(url)
        return (
            p.scheme == "https"
            and p.netloc in hosts
            and "\\" not in url
            and ".." not in unquote(p.path)
        )
    except (ValueError, TypeError, AttributeError):
        return False


def relevant(item, query):
    text = re.sub(
        r"[\W_]+",
        " ",
        unquote(
            str(item.get("alt") or "") + " " + urlsplit(item["url"]).path
        ).casefold(),
    )
    return (
        bool(set(query.casefold().split()) & set(text.split()))
        and not C.PEOPLE.search(text)
        and not C.FOREIGN.search(text)
    )


def valid(m):
    if isinstance(m, dict) and m.get("image_selection_version") == editorial_photo.VERSION:
        return editorial_photo.normalize(m) == m
    if not isinstance(m, dict) or m.get("source") not in C.ALLOWED:
        return False
    source = m["source"]
    if not all(
        isinstance(m.get(k), str) and m[k]
        for k in (
            "url",
            "asset_id",
            "license",
            "credit_text",
            "author_name",
            "fetched_at",
        )
    ):
        return False
    if m["url"] != m.get("thumb_url") or C.JUNK.search(m["credit_text"]):
        return False
    if source == "pexels":
        hosts = {"www.pexels.com", "pexels.com"}
        return (
            trusted(
                m["url"],
                {"videos.pexels.com"} if m.get("video") else {"images.pexels.com"},
            )
            and trusted(m.get("author_url"), hosts)
            and trusted(m.get("credit_url"), hosts)
            and m.get("source_page_url") == m["credit_url"]
            and m["credit_text"] == m["author_name"] + " on Pexels"
        )
    directory = "cards" if source == "generated" else "curated"
    return bool(
        re.fullmatch(
            re.escape(C.BASE) + "/" + directory + r"/[a-z]+/[a-f0-9]{24,64}\.jpg",
            m["url"],
        )
    ) and (
        source == "generated"
        or all(
            trusted(m.get(key), {urlsplit(C.BASE).netloc})
            for key in ("credit_url", "author_url", "source_page_url")
        )
    )


def as_webp(url):
    """Pexels sends the format that the address names. Without one it sends AVIF to every app that
    says it can read it (AceNews 1.9 and 1.10), and not every phone can open these files."""
    if (
        not isinstance(url, str)
        or not url.startswith("https://images.pexels.com/")
        or re.search(r"[?&]fm=", url)
    ):
        return url
    return url + ("&" if "?" in url else "?") + "fm=webp"


def candidate(p, query, video=False):
    if not relevant(p, query):
        return None
    if video:
        files = [
            v
            for v in p["video_files"]
            if v.get("file_type") == "video/mp4"
            and 360 <= int(v.get("width") or 0) <= 1280
        ]
        if not files:
            return None
        file = min(files, key=lambda v: abs(v["width"] - 720))
        url, name, author = file["link"], p["user"]["name"], p["user"]["url"]
    else:
        url, name, author = (
            as_webp(p["src"].get("large2x") or p["src"]["large"]),
            p["photographer"],
            p["photographer_url"],
        )
    if not name or not str(p["id"]).isdigit():
        return None
    m = describe(
        "pexels",
        url,
        name,
        author,
        p["url"],
        "Pexels License",
        ("video-" if video else "photo-") + str(p["id"]),
        video=video,
        width=p.get("width"),
        height=p.get("height"),
        photo_id=p["id"] if not video else None,
    )
    return m if valid(m) else None


def search(cat, video=False):
    key = os.getenv("PEXELS_API_KEY")
    if not key or "pexels" not in C.ALLOWED:
        return
    endpoint = "videos/search" if video else "v1/search"
    for query in C.QUERIES[category(cat)][:2]:
        try:
            r = requests.get(
                "https://api.pexels.com/" + endpoint,
                params={
                    "query": query,
                    "per_page": 25,
                    "orientation": "portrait" if video else "landscape",
                },
                headers={"Authorization": key},
                timeout=(3, 7),
                allow_redirects=False,
            )
            if r.status_code != 200:
                return
            for item in r.json().get("videos" if video else "photos", []):
                try:
                    m = candidate(item, query, video)
                    if m:
                        yield m
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
        except (requests.RequestException, ValueError, AttributeError, TypeError):
            return


def legacy(m):
    if m.get("image_selection_version") == editorial_photo.VERSION:
        return editorial_photo.fields(m)
    kind = m["source"]
    return dict(
        image=m,
        image_url=m["url"],
        image_original_url=m["url"],
        image_fallback_urls=[],
        image_type="illustration",
        image_label="Category illustration",
        image_alt="Category illustration",
        image_width=m.get("width"),
        image_height=m.get("height"),
        image_credit=m["credit_text"],
        image_photographer=m["author_name"],
        image_source_url=m["credit_url"],
        image_provider=kind,
        image_origin=kind,
        image_license=m["license"],
        image_license_url="https://www.pexels.com/license/"
        if kind == "pexels"
        else m["credit_url"],
        image_license_page=m["credit_url"],
        image_subject=None,
        image_wikidata_id=None,
        image_discovery=kind,
        image_match="category",
        image_is_event_photo=False,
        image_selection_version=VERSION,
        photo_id=m.get("photo_id"),
        image_status="ready",
        image_reason=None,
    )
