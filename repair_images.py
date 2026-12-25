"""Give every live story its own photo; never touch news text.

Runs after each edition and by hand (photos.yml). A story gets a new photo when it has only a
category card, or when a newer story has the same photo. The photos of all other stories stay,
and all of them go into the record (acenews/photos.py), so that no later story gets one again.
A photo from Pixabay is exchanged as soon as another library has one: it is served by our own
image server, which sleeps when nobody asks, and the first reader would wait a minute for it.
Addresses of Pexels that do not name a format get WebP (media.as_webp). The photo stays the same.
"""
import argparse
import json
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from acenews import feed, media as M, photos, storage as S
from image_client import IMAGE_VERSION
from refresh_images import content_fingerprint, image_fields, save_plan


def live(db, limit):
    """The newest stories in the app, newest first, with what sort_out() needs. A whole story has
    30 KB, and there are more of them every day."""
    from firebase_admin import firestore

    rows = (db.collection('current_affairs').order_by('published_at_millis', direction=firestore.Query.DESCENDING)
            .limit(limit).select(['is_active', 'image', 'link', 'published_at_millis', 'quality_report.passed']))
    found = [(doc.id, doc.to_dict() or {}) for doc in S.quota_read(lambda: list(rows.stream()))]
    return [
        (uid, a) for uid, a in found
        if a.get('is_active') and a.get('quality_report', {}).get('passed') and uid != 'acenews-test-001' and a.get('link')
    ]


def sort_out(stories):
    """(photos that stay, by story; ids of the stories that need a new one)."""
    owners, needed = {}, []
    for uid, a in stories:
        m = a.get('image')
        if not photos.is_photo(m) or not M.valid(m) or photos.key_of(m) in owners:
            needed.append(uid)
        else:
            owners[photos.key_of(m)] = uid
    return owners, needed


def slow(m):
    return photos.is_photo(m) and m['source'] == 'pixabay'


def as_webp(value):
    """The same image fields with addresses that every phone can open."""
    if isinstance(value, dict):
        return {k: as_webp(v) for k, v in value.items()}
    return M.as_webp(value)


def outdated(m):
    return photos.is_photo(m) and as_webp(m) != m


def record(db, owners):
    """Write the photos that stay into the record, which began after they were chosen."""
    from firebase_admin import firestore

    ledger = db.collection(photos.LEDGER)
    index = ledger.document(photos.INDEX)

    @firestore.transactional
    def write(tx):
        keys = photos.text((index.get(transaction=tx).to_dict() or {}).get('keys'))
        new = [key for key in owners if not photos.holds(keys, key)]
        for key in new:
            tx.set(ledger.document(key), {'story': M.digest(owners[key]), 'at': time.time()})
        if new:
            tx.set(index, {'keys': keys + ''.join(key[:photos.SHORT] for key in new)})
        return len(new)

    # A transaction takes 500 writes.
    total, items = 0, list(owners.items())
    for start in range(0, len(items), 400):
        owners = dict(items[start:start + 400])
        total += write(db.transaction())
    return total


def exchange(db, uid, before, after):
    """'updated', or why nothing was written: 'conflict' (the story changed) or 'taken'."""
    from firebase_admin import firestore

    ref = db.collection('current_affairs').document(uid)
    if any(not (k.startswith('image_') or k in ('photo_id', 'image')) for k in after):
        raise ValueError('only image fields may change')

    @firestore.transactional
    def write(tx):
        a = ref.get(transaction=tx).to_dict() or {}
        if content_fingerprint(a) != content_fingerprint(before) or image_fields(a) != image_fields(before):
            return 'conflict'
        if not S.reserve(db, tx, after['image'], uid):
            return 'taken'
        tx.update(ref, {**{k: firestore.DELETE_FIELD for k in image_fields(a) if k not in after}, **after})
        return 'updated'

    return write(db.transaction())


def repair(db, limit=150, apply=True, pause=1.0):
    stories = live(db, limit)
    owners, needed = sort_out(stories)
    counts = Counter()
    report = {'stories': len(stories), 'own_photo': len(owners), 'need_photo': len(needed),
              'slow_photo': sum(slow(a.get('image')) for _, a in stories),
              'old_link': sum(outdated(a.get('image')) for _, a in stories)}
    if apply:
        report['recorded'] = record(db, owners)
        book = photos.Photos.load(db)
        by_id, rows, app = dict(stories), [], feed.Later(db)
        exchangeable = [uid for uid in owners.values() if slow(by_id[uid]['image'])]

        def done(uid, a, after):
            app.add(uid)
            rows.append({'id': uid, 'title': a.get('title', ''), 'content_fingerprint': content_fingerprint(a),
                         'before': image_fields(a), 'after': after})

        for uid in [uid for uid in owners.values() if outdated(by_id[uid]['image'])]:
            a = db.collection('current_affairs').document(uid).get().to_dict() or {}
            after = as_webp(image_fields(a))
            result = exchange(db, uid, a, after) if M.valid(after.get('image')) else 'conflict'
            counts['new_link' if result == 'updated' else result] += 1
            if result == 'updated':
                done(uid, a, after)
        # The oldest first, as an edition would have done it.
        for uid in (*reversed(needed), *exchangeable):
            a = db.collection('current_affairs').document(uid).get().to_dict() or {}
            for _ in range(photos.TRIES):
                after = book.resolve({**a, 'id': uid, 'article_id': uid}, refresh=True)
                if uid in exchangeable and (slow(after['image']) or not photos.is_photo(after['image'])):
                    result = 'still_slow'
                    break
                if not photos.is_photo(after['image']):
                    result = 'still_missing'
                    break
                result = exchange(db, uid, a, after)
                if result != 'taken':
                    break
            counts[result] += 1
            if result == 'updated':
                done(uid, a, after)
            # The catalogues answer a limited number of requests a minute.
            time.sleep(pause)
        app.flush()
        if rows:
            # refresh_images.py --plan FILE --restore brings the former pictures back.
            path = Path('image-repair-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f') + '.json')
            save_plan(path, {'version': IMAGE_VERSION, 'project': db.project,
                             'created_at': datetime.now(timezone.utc).isoformat(), 'rows': rows})
    report.update({k: counts[k] for k in ('updated', 'new_link', 'conflict', 'taken', 'still_missing', 'still_slow')})
    print('IMAGE COVERAGE ' + json.dumps(report), flush=True)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--limit', type=int, default=150)
    p.add_argument('--check', action='store_true', help='only count, write nothing')
    args = p.parse_args()
    if not 1 <= args.limit <= 1000:
        p.error('limit must be 1..1000')
    # The login comes from the environment (photos.yml) or from the file that the edition writes.
    report = repair(S.database(), args.limit, apply=not args.check)
    if report['still_missing'] or report['conflict'] or report['taken']:
        # The edition is out. The next run tries these stories again.
        print('::warning::Some stories still wait for their photo; see IMAGE COVERAGE')


if __name__ == '__main__':
    main()
