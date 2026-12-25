"""Every story gets a photo that no other story has ever had.

The image service (IMAGE_BACKEND_BASE_URL) chooses the photo. This module tells it which photos
are used and which subjects readers have just seen, and storage.reserve keeps the record:

  _media_usage/index   {keys}: a short key of every photo that a story has had, in one string.
                       One read for all of them. A document has room for 130,000.
  _media_usage/{key}   {story, at}: whose photo it is, so that a story can be saved again.
"""

import hashlib
import re
from collections import deque
from urllib.parse import unquote, urlsplit

from . import media as M

LEDGER, INDEX = "_media_usage", "index"
SHORT = 8
RECENT = 40
TRIES = 3


def photo_key(source, asset_id, page):
    """The same picture has the same key, whichever catalogue found it.

    Keep in step with photo_key() in ledger.py of acenews-image-backend."""
    parts = urlsplit(str(page or ""))
    path = unquote(parts.path)
    host = (parts.hostname or "").removeprefix("www.")
    name = f"{source}:{asset_id}"
    if host == "commons.wikimedia.org" and path.startswith("/wiki/File:"):
        file = path.removeprefix("/wiki/File:").replace("_", " ").strip()
        name = "commons:" + file[:1].upper() + file[1:]
    elif host == "flickr.com" and (found := re.fullmatch(r"/photos/[^/]+/(\d+)/?", path)):
        name = "flickr:" + found[1]
    elif host in ("pexels.com", "pixabay.com") and (found := re.search(r"(\d+)/?$", path)):
        name = host.split(".")[0] + ":" + found[1]
    return hashlib.sha256(name.encode()).hexdigest()[:16]


def is_photo(m):
    """Category cards may repeat. They are no photos, and the repair replaces them."""
    return isinstance(m, dict) and m.get("source") not in (None, "generated")


def key_of(m):
    return photo_key(m["source"], m.get("asset_id"), m.get("image_source_url") or m.get("credit_url"))


def holds(keys, key):
    """Whether the string of short keys has this one, at a place where a key begins."""
    at = keys.find(key[:SHORT])
    while at % SHORT and at != -1:
        at = keys.find(key[:SHORT], at + 1)
    return at != -1


def text(value):
    return value if isinstance(value, str) else ""


class Photos:
    """The record as one run knows it."""

    def __init__(self, keys="", recent=()):
        self.keys = keys
        self.recent = deque(recent, maxlen=RECENT)

    @classmethod
    def load(cls, db):
        """If it cannot be read, the run goes on: storage.reserve looks again at every save."""
        try:
            index = db.collection(LEDGER).document(INDEX).get().to_dict() or {}
            latest = (
                db.collection("current_affairs")
                .order_by("updated_at", direction="DESCENDING")
                .limit(RECENT)
                .select(["image"])
            )
            images = [(doc.to_dict() or {}).get("image") for doc in latest.stream()]
        except Exception as exc:
            print("::warning::PHOTO RECORD NOT READ", type(exc).__name__)
            return cls()
        photos = cls(text(index.get("keys")))
        for m in reversed(images):
            photos.add(m)
        return photos

    def add(self, m):
        if not is_photo(m):
            return
        if not holds(self.keys, key_of(m)):
            self.keys += key_of(m)[:SHORT]
        if m.get("image_subject"):
            self.recent.append(m["image_subject"])

    def resolve(self, article, refresh=False):
        """The image fields for a story: a new photo, or a category card when there is none."""
        from image_client import resolve_article_image

        update = resolve_article_image(article, refresh=refresh, used=self.keys, recent=list(self.recent))
        m = update["image"]
        if is_photo(m) and holds(self.keys, key_of(m)):
            update = card(article)
        self.add(update["image"])
        return update


def card(article):
    return M.legacy(M.generated(article.get("topic") or article.get("category"), article["id"]))
