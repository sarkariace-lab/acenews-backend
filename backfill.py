"""Bounded, read-only by default repair. Existing document IDs/images stay intact."""
from education import Generator, digest, publish, VERSION

def run(db, request, enabled, limit=5, after='', apply=False):
    if not 1 <= limit <= 25: raise ValueError('Backfill limit must be 1..25')
    collection = db.collection('current_affairs')
    query = collection.order_by('__name__').limit(limit)
    if after: query = query.start_after({'__name__': collection.document(after)})
    generator = Generator(request, enabled)
    docs = list(query.stream())
    for doc in docs:
        data = doc.to_dict()
        if not data.get('is_active'): continue
        h = digest(data)
        ready = (data.get('translation_status') == 'ready' and data.get('translation_content_hash') == h
                 and data.get('translation_version') == VERSION and data.get('quiz_status') == 'ready'
                 and data.get('quiz_content_hash') == h and data.get('quiz_generation_version') == VERSION)
        print('BACKFILL', doc.id, 'verify/reuse' if ready else 'repair', 'APPLY' if apply else 'DRY RUN; no writes or AI calls')
        if apply: publish(db, doc.reference, data, generator)
    if docs: print('Resume with --after', docs[-1].id)
    print('Backfill counters:', dict(generator.stats))
