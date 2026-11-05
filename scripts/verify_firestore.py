"""Bounded read-only production contract verification; no credentials in output."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from firebase_auth import initialize
from education import english,validate_translation,validate_quiz,grounding
from pipeline_state import write_summary, freshness


def verify(limit=5,article_id=''):
    if not 1<=limit<=50:raise ValueError('limit')
    db=initialize();collection=db.collection('current_affairs')
    docs=[collection.document(article_id).get()] if article_id else list(collection.where('is_active','==',True).limit(limit).stream())
    rows=[];reads=len(docs)+1
    for doc in docs:
        data=doc.to_dict() or {};row={'id':doc.id,'translation_status':data.get('translation_status'),'quiz_status':data.get('quiz_status'),
            'model':data.get('translation_model'),'revision':data.get('translation_model_revision'),'has_image':bool(data.get('image_url')),
            'has_source_evidence':bool(data.get('source_text'))}
        if data.get('translation_status')=='ready':validate_translation(english(data),data.get('localizations',{}).get('hi'))
        if data.get('quiz_status')=='ready':
            qs=[q.to_dict() for q in doc.reference.collection('mcqs').limit(6).stream()];reads+=len(qs)
            validate_quiz(qs,data.get('source_text') or grounding(data))
            if any(q.get('content_hash')!=data.get('quiz_content_hash') for q in qs):raise ValueError('quiz_version_mismatch')
        rows.append(row)
    summary={'rows':rows,'document_reads':reads,'writes':0,'freshness':freshness(db)}
    write_summary(summary,'reports/firestore-verification.json');return summary

if __name__=='__main__':verify()
