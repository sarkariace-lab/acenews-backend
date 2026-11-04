"""Bounded live check of the same image client used by nightly publication."""
import json
import requests
import current_affairs
from image_client import resolve_article_image
from google.cloud.firestore_v1.base_query import FieldFilter
from firebase_admin import firestore


def main():
    current_affairs.initialize_firebase();db=firestore.client()
    if db.project!='acenews-a8c01':raise SystemExit('Wrong Firebase project')
    docs=list(db.collection('current_affairs').where(filter=FieldFilter('is_active','==',True)).limit(10).stream())
    for doc in docs:
        a=doc.to_dict() or {}
        if doc.id=='acenews-test-001' or not a.get('link'):continue
        update=resolve_article_image({**a,'article_id':doc.id},refresh=True)
        if update.get('image_status')!='ready':raise SystemExit('Image resolution did not return a ready photograph')
        urls=[update['image_url'],*update.get('image_fallback_urls',[])]
        # Verify the media endpoint too, not only the source CDN.
        for url in urls:
            with requests.get(url,headers={'User-Agent':'AceNews/3.1 (https://github.com/sarkariace-lab/acenews-image-backend)'},stream=True,timeout=(10,100)) as r:
                r.raise_for_status()
                if not r.headers.get('Content-Type','').startswith('image/'):raise SystemExit('Image delivery returned non-image data')
                if not next(r.iter_content(1024),b''):raise SystemExit('Empty image delivery response')
        print('IMAGE PIPELINE VERIFIED '+json.dumps({'article_id':doc.id,'provider':update.get('image_provider'),'delivery_urls_verified':len(urls),'firebase_write':False}),flush=True)
        return
    raise SystemExit('No active article available for live check')
if __name__=='__main__':main()
