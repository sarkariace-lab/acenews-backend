"""Plan/replace existing images. Plans include rollback data; writes are conditional.

Only image_* / photo_id fields change. No Gemini, news generation or quiz writes.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
from datetime import datetime, timezone
from image_client import IMAGE_VERSION, resolve_article_image


def json_default(value):
    if isinstance(value, datetime):
        stamp = value.rfc3339() if hasattr(value, 'rfc3339') else value.isoformat()
        return {'__acenews_firestore_timestamp__': stamp}
    raise TypeError(f'Unsupported backup field type: {type(value).__name__}')


def json_object_hook(value):
    if set(value) == {'__acenews_firestore_timestamp__'}:
        from google.api_core.datetime_helpers import DatetimeWithNanoseconds
        return DatetimeWithNanoseconds.from_rfc3339(value['__acenews_firestore_timestamp__'])
    return value


def save_plan(path, plan):
    temporary=path.with_suffix(path.suffix+'.partial')
    temporary.write_text(json.dumps(plan,indent=2,ensure_ascii=False,default=json_default))
    temporary.chmod(0o600)
    temporary.replace(path)


def image_fields(article):
    return {k:v for k,v in article.items() if k.startswith('image_') or k in ('photo_id','image')}


def content_fingerprint(article):
    content={k:article.get(k) for k in ('title','brief','category','is_active')}
    return hashlib.sha256(json.dumps(content,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def build_plan(db, limit=150):
    from google.cloud.firestore_v1.base_query import FieldFilter
    rows=[]
    docs=db.collection('current_affairs').where(filter=FieldFilter('is_active','==',True)).limit(limit).stream()
    for doc in docs:
        a=doc.to_dict() or {}
        if doc.id == 'acenews-test-001' or not a.get('link'):
            continue
        update=resolve_article_image({**a,'article_id':doc.id},refresh=True)
        row={'id':doc.id,'title':a.get('title',''),'content_fingerprint':content_fingerprint(a),'before':image_fields(a),'after':update}
        rows.append(row)
        print(json.dumps({'id':doc.id,'status':update.get('image_status','unavailable'),'subject':update.get('image_subject','')}),flush=True)
    return {'version':IMAGE_VERSION,'project':db.project,'created_at':datetime.now(timezone.utc).isoformat(),'rows':rows}


def apply_plan(db, plan, restore=False):
    from google.cloud import firestore
    from google.api_core.exceptions import FailedPrecondition
    if plan.get('version') != IMAGE_VERSION or plan.get('project') != db.project:
        raise ValueError('Plan version/project mismatch')
    counts={'updated':0,'skipped':0,'conflict':0}
    for row in plan['rows']:
        if not row['after']:
            counts['skipped']+=1;continue
        ref=db.collection('current_affairs').document(row['id'])
        snap=ref.get();a=snap.to_dict() or {}
        expected=row['after'] if restore else row['before']
        target=row['before'] if restore else row['after']
        if not snap.exists or content_fingerprint(a)!=row['content_fingerprint'] or image_fields(a)!=expected:
            counts['conflict']+=1;continue
        if any(not (k.startswith('image_') or k in ('photo_id','image')) for k in target):
            raise ValueError('Plan contains non-image fields')
        from acenews.media import valid, legacy
        if not valid(target.get("image")) or target != legacy(target["image"]):
            raise ValueError("Disallowed media in plan")
        update={k:firestore.DELETE_FIELD for k in image_fields(a) if k not in target}
        update.update(target)
        try:
            ref.update(update,option=firestore.LastUpdateOption(snap.update_time))
            counts['updated']+=1
        except FailedPrecondition:
            counts['conflict']+=1
    return counts


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--plan',required=True,help='JSON plan and rollback backup path')
    p.add_argument('--limit',type=int,default=150)
    p.add_argument('--apply',action='store_true')
    p.add_argument('--restore',action='store_true')
    args=p.parse_args()
    if not 1 <= args.limit <= 500: p.error('limit must be 1..500')
    import firebase_admin
    from firebase_admin import credentials,firestore
    if not firebase_admin._apps:
        filename=os.getenv('GOOGLE_APPLICATION_CREDENTIALS','firebase-service-account.json')
        firebase_admin.initialize_app(credentials.Certificate(filename))
    db=firestore.client()
    if db.project != 'acenews-a8c01': raise SystemExit('Unexpected Firebase project')
    path=Path(args.plan)
    if args.apply or args.restore:
        plan=json.loads(path.read_text(),object_hook=json_object_hook)
        print(json.dumps(apply_plan(db,plan,restore=args.restore)))
        from acenews import feed
        feed.refresh(db,[row['id'] for row in plan['rows']])
    else:
        if path.exists(): raise SystemExit('Choose a new plan path; never overwrite a rollback backup')
        plan=build_plan(db,args.limit)
        path.parent.mkdir(parents=True,exist_ok=True)
        save_plan(path,plan)
        from collections import Counter
        print(json.dumps(dict(Counter(r['after'].get('image_status','unavailable') for r in plan['rows']))))

if __name__=='__main__': main()
