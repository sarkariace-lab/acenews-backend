"""Bounded historical repair; no writes or model calls unless --apply is supplied."""
from education import Generator, digest, publish, validate_translation, english
from translation import TranslationService, TranslationCache, REVISION, VERSION
from pipeline_state import write_summary


def run(db, request, enabled, limit=5, after='', apply=False, *, article_ids=(),
        missing_only=False, retry_failed=False, revalidate=False, resume=False):
    if not 1 <= limit <= 25: raise ValueError('Backfill limit must be 1..25')
    if len(article_ids) > limit or any('/' in v or not v for v in article_ids):
        raise ValueError('Invalid bounded article IDs')
    checkpoint = db.collection('_backfill_state').document('indictrans-v3')
    if resume and not after:
        after = (checkpoint.get().to_dict() or {}).get('after', '')
    collection = db.collection('current_affairs')
    if article_ids:
        docs = [collection.document(value).get() for value in dict.fromkeys(article_ids)]
    else:
        query = collection.order_by('__name__').limit(limit)
        if after: query = query.start_after({'__name__': collection.document(after)})
        docs = list(query.stream())
    generator = Generator(request, enabled, translator=TranslationService(cache=TranslationCache(db,writable=apply)))
    rows=[]
    for doc in docs:
        data = doc.to_dict() or {}
        if not data: rows.append({'id':doc.id,'status':'not_found'});continue
        valid = data.get('translation_status') == 'ready'
        try: validate_translation(english(data), data.get('localizations',{}).get('hi'))
        except ValueError: valid=False
        selected = (not missing_only or not valid) and (not retry_failed or data.get('translation_status') in ('pending','failed'))
        status='skipped_filter'
        if selected:
            current = (valid and data.get('translation_content_hash') == digest(data)
                       and data.get('translation_version') == VERSION and data.get('translation_model_revision') == REVISION)
            status = 'valid' if revalidate and current else 'repair_required'
            if apply:
                status = publish(db,doc.reference,data,generator)
                if status in ('last_good_preserved','concurrent_skipped') or generator.stats['translation_failures']:
                    rows.append({'id':doc.id,'status':status})
                    write_summary({'mode':'backfill','rows':rows,'resume_after':after,'failed_id':doc.id},'reports/backfill.json')
                    raise RuntimeError('backfill_incomplete; checkpoint preserved for retry')
        rows.append({'id':doc.id,'status':status})
        after=doc.id
        if apply and not article_ids: checkpoint.set({'after':after,'model_revision':REVISION})
    summary={'mode':'backfill-apply' if apply else 'backfill-plan','rows':rows,'resume_after':after,
             'stats':dict(generator.stats),'cache':dict(generator.translator.cache.stats)}
    write_summary(summary,'reports/backfill.json')
    return summary
