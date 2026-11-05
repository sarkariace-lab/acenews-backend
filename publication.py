"""Contract validation and pure last-known-good publication policy."""
import json
import math
from datetime import datetime
from urllib.parse import urlsplit


def validate_payload(article, questions=None):
    for field in ('title', 'brief', 'content'):
        if not isinstance(article.get(field), str) or not article[field].strip():
            raise ValueError('incomplete_article:' + field)
    url = urlsplit(article.get('link', ''))
    if url.scheme not in ('http','https') or not url.hostname or url.username:
        raise ValueError('invalid_source_url')
    if article.get('translation_status') == 'ready':
        from education import english, validate_translation
        validate_translation(english(article), article.get('localizations', {}).get('hi'))
    def safe(value):
        if isinstance(value, float) and not math.isfinite(value): raise ValueError('nonfinite_firestore_number')
        if isinstance(value, dict): return {str(k):safe(v) for k,v in value.items()}
        if isinstance(value, (list,tuple)): return [safe(v) for v in value]
        if isinstance(value, datetime): return value.isoformat()
        if value is None or isinstance(value, (str,int,float,bool)): return value
        return str(value)  # Firestore server timestamp/delete sentinels for size estimation only.
    if len(json.dumps(safe(article), ensure_ascii=False).encode()) > 850_000:
        raise ValueError('article_exceeds_safe_firestore_size')
    for question in questions or []:
        if len(json.dumps(safe(question),ensure_ascii=False).encode()) > 100_000:
            raise ValueError('question_exceeds_safe_firestore_size')


def preserve_previous(old, metadata):
    if old.get('translation_status') == 'ready' and metadata.get('translation_status') != 'ready':
        return True
    if (metadata.get('translation_status') != 'ready'
            and old.get('quiz_status') == 'ready' and metadata.get('quiz_status') != 'ready'
            and old.get('quiz_content_hash') != metadata.get('quiz_content_hash')):
        return True
    return False


def preserve_images_and_dates(old, candidate):
    data = dict(candidate)
    if old.get('image_url'):
        for key in list(data):
            if key.startswith('image_') or key == 'photo_id': data.pop(key)
        data.update({k:v for k,v in old.items() if k.startswith('image_') or k == 'photo_id'})
    for key in ('date','datetime','published_at','published_at_millis'):
        if old.get(key) is not None: data[key] = old[key]
    return data
