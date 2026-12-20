"""Retry missing images after publication; never touch news text or erase a photo."""
import argparse
import json
from pathlib import Path
from datetime import datetime,timezone
from refresh_images import image_fields,content_fingerprint,save_plan,apply_plan
from image_client import IMAGE_VERSION,resolve_article_image


def repair(db,limit=150):
    from google.cloud.firestore_v1.base_query import FieldFilter
    rows=[]; missing=[]; ready=0
    docs=list(db.collection('current_affairs').where(filter=FieldFilter('is_active','==',True)).limit(limit).stream())
    for doc in docs:
        a=doc.to_dict() or {}
        if not a.get('quality_report',{}).get('passed'):continue
        if doc.id=='acenews-test-001' or not a.get('link'):continue
        if a.get('image_url') and a.get('image_status')=='ready':ready+=1;continue
        update=resolve_article_image({**a,'article_id':doc.id},refresh=True)
        if update.get('image_status')!='ready':missing.append(doc.id);continue
        rows.append({'id':doc.id,'title':a.get('title',''),'content_fingerprint':content_fingerprint(a),
                     'before':image_fields(a),'after':update})
    plan={'version':IMAGE_VERSION,'project':db.project,'created_at':datetime.now(timezone.utc).isoformat(),'rows':rows}
    path=Path('image-repair-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')+'.json')
    save_plan(path,plan)
    counts=apply_plan(db,plan)
    report={'already_ready':ready,**counts,'still_missing':len(missing),'missing_ids':missing}
    print('IMAGE COVERAGE '+json.dumps(report),flush=True)
    return report


def main():
    import current_affairs
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--limit',type=int,default=150);args=p.parse_args()
    if not 1<=args.limit<=500:p.error('limit must be 1..500')
    current_affairs.initialize_firebase()
    from firebase_admin import firestore
    db=firestore.client()
    if db.project!='acenews-a8c01':raise SystemExit('Unexpected Firebase project')
    report=repair(db,args.limit)
    if report['still_missing'] or report['conflict']:
        raise SystemExit('Some image assignments need another retry; see IMAGE COVERAGE')
if __name__=='__main__':main()
