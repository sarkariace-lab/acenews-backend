"""Bounded freshness monitoring and publication diagnostics."""
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def canonical_url(url):
    value = urlsplit(url.strip())
    params = [(k,v) for k,v in parse_qsl(value.query,keep_blank_values=True)
              if not k.lower().startswith('utm_') and k.lower() not in ('fbclid','gclid')]
    return urlunsplit((value.scheme.lower(),value.netloc.lower(),value.path or '/',urlencode(sorted(params)),''))


def freshness(db, now=None):
    now = now or datetime.now(timezone.utc)
    data = db.collection('_publication_state').document('nightly').get().to_dict() or {}
    last = data.get('last_success_at')
    age = max(0,(now-last).total_seconds()/3600) if isinstance(last,datetime) else None
    return {'age_hours': age, 'catch_up_days': min(7,max(3,int((age or 72)/24)+1)),
            'stale': age is None or age > 30}


def write_summary(summary, path='reports/publication.json'):
    dest=Path(path);dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_text(json.dumps(summary,indent=2,default=str)+'\n')
    print('PUBLICATION SUMMARY:',json.dumps(summary,sort_keys=True,default=str))


def record_success(db, summary):
    from firebase_admin import firestore
    db.collection('_publication_state').document('nightly').set({
        'last_success_at':firestore.SERVER_TIMESTAMP,'summary':summary},merge=True)
