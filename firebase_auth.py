"""Existing Firebase identity, with in-memory Actions secret support."""
import json
import os
from pathlib import Path

PROJECT = 'acenews-a8c01'


def initialize():
    import firebase_admin
    from firebase_admin import credentials, firestore
    if not firebase_admin._apps:
        raw = os.environ.get('FIREBASE_SERVICE_ACCOUNT_JSON', '').strip()
        if raw:
            try: data = json.loads(raw)
            except ValueError: raise RuntimeError('invalid_firebase_secret_json') from None
            if data.get('project_id') != PROJECT: raise RuntimeError('wrong_firebase_project')
            cred = credentials.Certificate(data)
        else:
            path = Path(os.getenv('GOOGLE_APPLICATION_CREDENTIALS', 'firebase-service-account.json'))
            if path.is_file(): cred = credentials.Certificate(str(path))
            else: cred = credentials.ApplicationDefault()
        firebase_admin.initialize_app(cred, {'projectId': PROJECT})
    db = firestore.client()
    if db.project != PROJECT: raise RuntimeError('wrong_firebase_project')
    from firestore_metrics import instrument
    instrument(db)
    return db
