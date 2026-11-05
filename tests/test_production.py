import copy
import os
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from education import *
from mcq import candidates, validate_grounding, prepare
from publication import *
from pipeline_state import canonical_url
from security import redact
from test_education import DB, FakeGenerator, fixture, transactional

class ProductionTests(unittest.TestCase):
    def test_canonical_tracking_identity(self):
        self.assertEqual(canonical_url('https://example.org/story?utm_source=a&id=2#top'),canonical_url('https://example.org/story?id=2'))
    def test_source_change_invalidates_hash_image_does_not(self):
        a,_,_=fixture();self.assertNotEqual(digest(a),digest({**a,'source_text':'corrected'}))
        self.assertEqual(digest(a),digest({**a,'image_url':'changed'}))
    def test_secrets_are_redacted(self):
        with patch.dict(os.environ,{'HF_TOKEN':'hf_private_fixture_123456789'}):
            self.assertNotIn('hf_private',redact('Error hf_private_fixture_123456789'))
        self.assertNotIn('abc123',redact('https://example.org?key=abc123'))
        self.assertNotIn('secret',redact('-----BEGIN PRIVATE KEY-----secret-----END PRIVATE KEY-----'))
    def test_payload_rejects_oversize_nan_and_bad_source(self):
        a,_,_=fixture()
        for invalid in ({**a,'content':'a'*900000},{**a,'quality_score':float('nan')},{**a,'link':'javascript:bad'}):
            with self.assertRaises(ValueError):validate_payload(invalid)
    def test_image_metadata_and_original_dates_preserved(self):
        old={'image_url':'valid','image_credit':'credit','image_status':'ready','date':'original','published_at_millis':42}
        got=preserve_images_and_dates(old,{'image_url':'','image_status':'no_match','date':'today'})
        for k,v in old.items():self.assertEqual(got[k],v)
    def test_last_good_translation_and_quiz_survive_failure(self):
        db=DB();ref=db.collection('current_affairs').document('stable');gen=FakeGenerator();a,_,_=fixture()
        fs=SimpleNamespace(transactional=transactional,SERVER_TIMESTAMP='timestamp')
        with patch.dict(sys.modules,{'firebase_admin':SimpleNamespace(firestore=fs)}):
            publish(db,ref,a,gen);before=copy.deepcopy(db.data)
            gen.translate=lambda _: (_ for _ in ()).throw(TranslationError('broken'))
            changed={**a,'brief':'A source correction.'}
            self.assertEqual(publish(db,ref,changed,gen),'last_good_preserved')
            self.assertEqual(db.data[ref.path],before[ref.path])
            failure=db.data['_translation_failures/stable']
            self.assertEqual(failure['translation_error'],'broken')
            self.assertTrue(failure['retryable'])
            self.assertEqual(failure['source_hash'],digest(changed))
            self.assertEqual(failure['translation_diagnostic']['article_id'],'stable')

    def test_preserved_failure_retries_and_clears_after_success(self):
        db=DB();ref=db.collection('current_affairs').document('stable');gen=FakeGenerator();a,_,_=fixture()
        fs=SimpleNamespace(transactional=transactional,SERVER_TIMESTAMP='timestamp')
        with patch.dict(sys.modules,{'firebase_admin':SimpleNamespace(firestore=fs)}):
            publish(db,ref,a,gen)
            changed={**a,'brief':'A source correction.'}
            gen.translate=lambda _: (_ for _ in ()).throw(TranslationError('first attempt failed'))
            self.assertEqual(publish(db,ref,changed,gen),'last_good_preserved')
            failed_hash=db.data['_translation_failures/stable']['source_hash']
            gen.hi['brief']='संपादित सारांश उपलब्ध है।'
            gen.translate=lambda _: copy.deepcopy(gen.hi)
            self.assertEqual(publish(db,ref,changed,gen),'ready')
        self.assertNotIn('_translation_failures/stable',db.data)
        self.assertEqual(db.data[ref.path]['translation_status'],'ready')
        self.assertEqual(failed_hash,digest(changed))
    def test_first_translation_failure_is_durable_and_retryable(self):
        db=DB();ref=db.collection('current_affairs').document('new-story');gen=FakeGenerator();a,_,_=fixture()
        fs=SimpleNamespace(transactional=transactional,SERVER_TIMESTAMP='timestamp')
        gen.translate=lambda _: (_ for _ in ()).throw(TranslationError('protected_entity_lost_or_repeated'))
        with patch.dict(sys.modules,{'firebase_admin':SimpleNamespace(firestore=fs)}):
            publish(db,ref,a,gen)
            failure=db.data['_translation_failures/new-story']
            self.assertEqual(failure['source_hash'],digest(a))
            self.assertEqual(failure['translation_error'],'protected_entity_lost_or_repeated')
            self.assertTrue(failure['retryable'])
            self.assertEqual(db.data[ref.path]['translation_status'],'failed')
            self.assertEqual(failure['translation_diagnostic']['error_code'],'protected_entity_lost_or_repeated')
            commit=next(c for c in db.commits if any(r.path==ref.path for _,r,_,_ in c))
            self.assertTrue(any(r.path=='_translation_failures/new-story' for _,r,_,_ in commit))
            gen.translate=lambda _: copy.deepcopy(gen.hi)
            self.assertEqual(publish(db,ref,a,gen),'ready')
        self.assertNotIn('_translation_failures/new-story',db.data)
    def test_idempotent_article_does_not_rewrite_it(self):
        db=DB();ref=db.collection('current_affairs').document('stable');gen=FakeGenerator();a,_,_=fixture()
        fs=SimpleNamespace(transactional=transactional,SERVER_TIMESTAMP='timestamp')
        with patch.dict(sys.modules,{'firebase_admin':SimpleNamespace(firestore=fs)}):
            publish(db,ref,a,gen);version=db.versions[ref.path]
            publish(db,ref,a,gen);self.assertEqual(db.versions[ref.path],version)
    def test_quiz_outage_does_not_block_hindi_and_retries_later(self):
        db=DB();ref=db.collection('current_affairs').document('stable');gen=FakeGenerator();a,_,_=fixture()
        fs=SimpleNamespace(transactional=transactional,SERVER_TIMESTAMP='timestamp')
        with patch.dict(sys.modules,{'firebase_admin':SimpleNamespace(firestore=fs)}):
            publish(db,ref,a,gen)
            previous=copy.deepcopy(db.data[ref.path+'/mcqs/q01'])
            gen.quiz=lambda _:None
            changed={**a,'brief':'A source correction.'}
            self.assertEqual(publish(db,ref,changed,gen),'pending_review')
            self.assertEqual(db.data[ref.path]['translation_status'],'ready')
            self.assertEqual(db.data[ref.path+'/mcqs/q01'],previous)
            gen.quiz=lambda _:copy.deepcopy(gen.qs)
            self.assertEqual(publish(db,ref,changed,gen),'ready')
    def test_deterministic_mcq_grounding_and_answer_consistency(self):
        source='The national education programme established 25 research centres to support public scientific education.'
        q=next(candidates(source));validate_grounding(q,source)
        self.assertEqual(len(q['localizations']['en']['options']),4)
        self.assertEqual(q['localizations']['en']['options'][q['correct_option_index']],'25')
        bad=copy.deepcopy(q);bad['correct_option_index']=(q['correct_option_index']+1)%4
        with self.assertRaises(ValueError):validate_grounding(bad,source)
    def test_ambiguous_or_multiple_figures_rejected(self):
        for source in ('The government may build 25 education centres across the entire country for public scientific education.',
                       'The government built 25 education centres in 2026 across the entire country for public scientific education.'):
            self.assertEqual(list(candidates(source)),[])
    def test_missing_primary_source_quiz_pending(self):
        self.assertIsNone(prepare({'content':'Generated prose '*100},None))

if __name__=='__main__':unittest.main()
