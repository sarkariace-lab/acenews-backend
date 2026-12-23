import copy
import sys
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from education import *


def fixture():
    facts=['The council selected Alpha as its headquarters.', 'The mission was led by the institution Beta.',
           'The official research vessel was named Gamma.', 'The funding programme was called Delta.',
           'The award was presented to scientist Epsilon.']
    article={k:'The council selected Alpha.' for k in TEXT_FIELDS}
    article.update(key_facts=facts, revision_points=facts, content='\n\n'.join(facts), category='Science',link='https://example.org/news')
    hi={k:'परिषद ने Alpha को चुना।' for k in TEXT_FIELDS}
    hi.update(key_facts=['यह सत्यापित तथ्य है।']*5,revision_points=['यह सत्यापित तथ्य है।']*5)
    stems=['Which city was selected as the headquarters?', 'Who led the mission?', 'What was the name of the research vessel?', 'Identify the funding programme mentioned in the report.', 'Which scientist received the award?']
    answers=['Alpha','Beta','Gamma','Delta','Epsilon']
    qs=[]
    for i in range(5):
        qs.append({'question_id':f'q{i+1:02}', 'schema_version':1, 'exam_tags':['SSC_CGL'], 'difficulty':'easy','question_type':'factual',
            'correct_option_index':0,'source_evidence':facts[i], 'localizations': {
                'en':{'question':stems[i],'options':[answers[i],'Other place','Another place','Final place'],'explanation':facts[i]},
                'hi':{'question':['मुख्यालय के लिए कौन सा शहर चुना गया?','मिशन का नेतृत्व किसने किया?','अनुसंधान पोत का नाम क्या था?','वित्तपोषण कार्यक्रम का नाम बताएँ।','पुरस्कार किस वैज्ञानिक को दिया गया?'][i], 'options':[answers[i],'दूसरा स्थान','अन्य स्थान','अंतिम स्थान'],'explanation':'यह जानकारी लेख में दी गई है।'}}})
    return article,hi,qs

def examiner(questions, **faults):
    """The review of someone who knows these questions: right marks for each one as it is
    asked. faults={"q2": dict(...)} changes the result of the second question of the request."""
    right = {}
    for q in questions:
        en = q.get('localizations', {}).get('en')
        if not en: continue
        option = en['options'][q['correct_option_index']]
        parts = mcq.statements(en['question']) if q['question_type'] == 'statement' else []
        for n, part in enumerate(parts, 1): right[part] = n in mcq.chosen(option, len(parts))
        if not parts: right[en['question']] = option
    def review(data):
        results = []
        for n, q in enumerate(data['questions'], 1):
            en = q['en']
            marks = ([right[part] for part in mcq.statements(en['question'])] if q['type'] == 'statements'
                     else [option == right[en['question']] for option in en['options']])
            result = dict(question=n, answers=['true' if m else 'false' for m in marks], valid=True, reason='ok')
            results.append({**result, **faults.get(f'q{n}', {})})
        return dict(results=results)
    return review

def replies(*items):
    """ask() with these answers in turn. A function answers from the data of its request."""
    rest = iter(items)
    def ask(instruction, data, *args, **kwargs):
        item = next(rest)
        return item(data) if callable(item) else item
    return Mock(side_effect=ask)

class FakeGenerator(Generator):
    def __init__(self): super().__init__(lambda _: (None,None)); self.a,self.hi,self.qs=fixture()
    def translate(self,en): self.stats['translation_calls']+=1;return copy.deepcopy(self.hi)
    def quiz(self,a): self.stats['quiz_calls']+=1;return copy.deepcopy(self.qs)

class Snapshot:
    def __init__(self,ref,data,version):self.reference=ref;self.id=ref.id;self.data=copy.deepcopy(data);self.update_time=version
    def to_dict(self):return self.data
class Ref:
    def __init__(self,db,path):self.db=db;self.path=path;self.id=path.split('/')[-1]
    def get(self,transaction=None):return Snapshot(self,self.db.data.get(self.path),self.db.versions.get(self.path))
    def collection(self,name):return Collection(self.db,self.path+'/'+name)
class Collection:
    def __init__(self,db,path):self.db=db;self.path=path;self.n=99
    def document(self,id):return Ref(self.db,self.path+'/'+id)
    def order_by(self,_):return self
    def limit(self,n):self.n=n;return self
    def stream(self):return [Ref(self.db,k).get() for k in sorted(self.db.data) if k.startswith(self.path+'/') and '/' not in k[len(self.path)+1:]][:self.n]
class Tx:
    def __init__(self,db):self.db=db;self.ops=[]
    def set(self,ref,data,merge=False):self.ops.append(('set',ref,data,merge))
    def delete(self,ref):self.ops.append(('delete',ref,None,None))
    def commit(self):
        if self.db.fail_publication and any(r.path.startswith('current_affairs/') for _,r,_,_ in self.ops):raise RuntimeError('commit failed')
        for op,r,data,merge in self.ops:
            if op=='delete':self.db.data.pop(r.path,None);self.db.versions.pop(r.path,None)
            else:
                self.db.data[r.path]={**(self.db.data.get(r.path,{}) if merge else {}),**copy.deepcopy(data)}
                self.db.versions[r.path]=self.db.versions.get(r.path,0)+1
        self.db.commits.append(self.ops)
class DB:
    def __init__(self):self.data={};self.versions={};self.commits=[];self.fail_publication=False
    def collection(self,path):return Collection(self,path)
    def transaction(self):return Tx(self)
def transactional(fn):
    def call(tx):
        value=fn(tx);tx.commit();return value
    return call

class EducationTest(unittest.TestCase):
    def setUp(self):self.a,self.hi,self.qs=fixture()
    def test_malformed_legacy_fields_remain_readable(self):
        old={'title':'Legacy','brief':'Available summary','content':None,'revision_points':'invalid','key_facts':None}
        meta,questions=Generator(lambda _:(None,None),enabled=False).enrich(old)
        self.assertEqual(meta['localizations']['en']['brief'],'Available summary')
        self.assertIsNone(questions)
    def test_editorial_headings_translate_but_acronyms_are_protected(self):
        validate_pair('WHAT HAPPENED\nISRO launched 2 satellites.', 'क्या हुआ\nISRO ने 2 उपग्रह प्रक्षेपित किए।', 'content')
        with self.assertRaises(ValidationError):validate_pair('ISRO launched 2 satellites.', 'संस्था ने 2 उपग्रह प्रक्षेपित किए।', 'content')
    def test_composed_hindi_body_keeps_all_section_numbers(self):
        en={k:'ISRO selected 2 sites.' for k in TEXT_FIELDS}
        en.update(key_facts=['ISRO selected 2 sites.'],revision_points=['ISRO selected 2 sites.'])
        en['content']=compose_localized_content(en)
        hi={k:'ISRO ने 2 स्थल चुने।' for k in TEXT_FIELDS}
        hi.update(key_facts=['ISRO ने 2 स्थल चुने।'],revision_points=['ISRO ने 2 स्थल चुने।'])
        hi['content']=compose_localized_content(hi,True)
        validate_translation(en,hi)
        self.assertEqual(numbers(en['content']),numbers(hi['content']))
    def test_valid_translation(self):validate_translation(english(self.a),self.hi)
    def test_point_count(self):
        self.hi['revision_points'].pop()
        with self.assertRaises(ValidationError):validate_translation(english(self.a),self.hi)
    def test_numbers_and_acronyms(self):
        for en,hi in [('RBI approved 25 units.','RBI ने 26 इकाइयाँ मंजूर कीं।'),('RBI approved.','बैंक ने मंजूरी दी।')]:
            with self.assertRaises(ValidationError):validate_pair(en,hi,'fact')
    def test_five_bilingual(self):self.assertEqual(len(validate_quiz(self.qs,grounding(self.a))),5)
    def test_four_options(self):
        self.qs[0]['localizations']['hi']['options'].pop()
        with self.assertRaises(ValidationError):validate_quiz(self.qs,grounding(self.a))
    def test_index(self):
        for value in (-1,4,True,'0'):
            self.qs[0]['correct_option_index']=value
            with self.assertRaises(ValidationError):validate_quiz(self.qs,grounding(self.a))
    def test_duplicate_stem(self):
        self.qs[1]=self.qs[0]
        with self.assertRaises(ValidationError):validate_quiz(self.qs,grounding(self.a))
    def test_duplicate_options(self):
        self.qs[0]['localizations']['en']['options'][1]='Alpha'
        with self.assertRaises(ValidationError):validate_quiz(self.qs,grounding(self.a))
    def test_missing_explanation(self):
        self.qs[0]['localizations']['hi']['explanation']=''
        with self.assertRaises(ValidationError):validate_quiz(self.qs,grounding(self.a))
    def test_unsupported_evidence(self):
        self.qs[0]['source_evidence']='An invented fact about an unrelated planet.'
        with self.assertRaises(ValidationError):validate_quiz(self.qs,grounding(self.a))
    def test_unsupported_answer(self):
        self.qs[0]['localizations']['en']['options'][0]='Invented'
        with self.assertRaises(ValidationError):validate_quiz(self.qs,grounding(self.a))
    def test_missing_key_preserves_english(self):
        g=Generator(lambda _:self.fail('must not call'),enabled=False)
        meta,qs=g.enrich(self.a)
        self.assertEqual(meta['localizations']['en'],english(self.a));self.assertEqual(meta['quiz_status'],'pending');self.assertIsNone(qs)
    def test_rate_limit(self):
        meta,qs=Generator(lambda _:(None,None)).enrich(self.a)
        self.assertEqual(meta['quiz_status'],'pending');self.assertIsNone(qs)
    def test_malformed_json(self):
        g=Generator(lambda _:({'candidates':[{'content':{'parts':[{'text':'bad json'}]}}]},'test'))
        meta,qs=g.enrich(self.a);self.assertEqual(meta['quiz_status'],'failed');self.assertIsNone(qs)
    def test_reuse_and_content_change(self):
        g=FakeGenerator();meta,qs=g.enrich(self.a)
        g.enrich(self.a,meta,qs)
        self.assertEqual(g.stats['translation_calls'],1);self.assertEqual(g.stats['quiz_calls'],1)
        self.a['brief']='Changed source summary.'
        g.enrich(self.a,meta,qs)
        self.assertEqual(g.stats['translation_calls'],2);self.assertEqual(g.stats['quiz_calls'],2)
    def test_missing_cached_question_regenerates(self):
        g=FakeGenerator();meta,qs=g.enrich(self.a);g.enrich(self.a,meta,qs[:4]);self.assertEqual(g.stats['quiz_calls'],2)
    def test_hash_ignores_image(self):
        self.assertEqual(digest(self.a),digest({**self.a,'image_url':'https://example.org/image.jpg'}))
    def test_call_budget(self):
        meta,qs=Generator(lambda _:self.fail('no budget'),max_calls=0).enrich(self.a)
        self.assertEqual(meta['quiz_status'],'pending')
    def test_insufficient_source(self):
        g=FakeGenerator();g.quiz=lambda _:None
        meta,qs=g.enrich(self.a);self.assertEqual(meta['quiz_status'],'insufficient_source');self.assertEqual(meta['quiz_question_count'],0)
    def test_atomic_publication_and_image_preservation(self):
        db=DB();ref=db.collection('current_affairs').document('stable')
        db.data[ref.path]={'image_url':'existing.jpg','user_metadata':'preserved'};db.versions[ref.path]=1
        fake=SimpleNamespace(transactional=transactional,SERVER_TIMESTAMP='timestamp')
        with patch.dict(sys.modules,{'firebase_admin':SimpleNamespace(firestore=fake)}):
            g=FakeGenerator();publish(db,ref,{**self.a,'image_url':''},g)
            self.assertEqual(db.data[ref.path]['quiz_status'],'ready')
            self.assertEqual(db.data[ref.path]['image_url'],'existing.jpg')
            self.assertEqual(db.data[ref.path]['user_metadata'],'preserved')
            commit=next(c for c in db.commits if any(r.path==ref.path for _,r,_,_ in c))
            self.assertEqual(sum('/mcqs/' in r.path for _,r,_,_ in commit),5)
            publish(db,ref,self.a,g);self.assertEqual(g.stats['quiz_calls'],1)
    def test_commit_failure_never_ready(self):
        db=DB();db.fail_publication=True;ref=db.collection('current_affairs').document('stable')
        fake=SimpleNamespace(transactional=transactional,SERVER_TIMESTAMP='timestamp')
        with patch.dict(sys.modules,{'firebase_admin':SimpleNamespace(firestore=fake)}):
            with self.assertRaises(RuntimeError):publish(db,ref,self.a,FakeGenerator())
        self.assertNotIn(ref.path,db.data)
    def test_failed_generation_still_publishes(self):
        db=DB();ref=db.collection('current_affairs').document('stable')
        fake=SimpleNamespace(transactional=transactional,SERVER_TIMESTAMP='timestamp')
        with patch.dict(sys.modules,{'firebase_admin':SimpleNamespace(firestore=fake)}):publish(db,ref,self.a,Generator(lambda _:(None,None),enabled=False))
        self.assertEqual(db.data[ref.path]['title'],self.a['title']);self.assertNotEqual(db.data[ref.path]['quiz_status'],'ready')
    def test_concurrent_lease_skips_model_calls(self):
        from datetime import datetime, timedelta, timezone
        db=DB();ref=db.collection('current_affairs').document('stable')
        db.data['_publisher_locks/stable']={'token':'other','expires_at':datetime.now(timezone.utc)+timedelta(minutes=10)}
        fake=SimpleNamespace(transactional=transactional,SERVER_TIMESTAMP='timestamp')
        with patch.dict(sys.modules,{'firebase_admin':SimpleNamespace(firestore=fake)}):
            g=FakeGenerator();self.assertEqual(publish(db,ref,self.a,g),'concurrent_skipped');self.assertEqual(g.stats['quiz_calls'],0)
    def test_extra_question_removed_atomically(self):
        db=DB();ref=db.collection('current_affairs').document('stable')
        db.data[ref.path+'/mcqs/q06']={'stale':True}
        fake=SimpleNamespace(transactional=transactional,SERVER_TIMESTAMP='timestamp')
        with patch.dict(sys.modules,{'firebase_admin':SimpleNamespace(firestore=fake)}):publish(db,ref,self.a,FakeGenerator())
        self.assertEqual(len(list(ref.collection('mcqs').stream())),5)
    def test_concurrent_article_change_prevents_overwrite(self):
        db=DB();ref=db.collection('current_affairs').document('stable');g=FakeGenerator()
        def change(_):
            db.data[ref.path]={'title':'Concurrent edit'};db.versions[ref.path]=1
            return g.qs
        g.quiz=change
        fake=SimpleNamespace(transactional=transactional,SERVER_TIMESTAMP='timestamp')
        with patch.dict(sys.modules,{'firebase_admin':SimpleNamespace(firestore=fake)}):
            with self.assertRaises(RuntimeError):publish(db,ref,self.a,g)
        self.assertEqual(db.data[ref.path]['title'],'Concurrent edit');self.assertNotIn('quiz_status',db.data[ref.path])
    def test_same_pipeline_entrypoint(self):
        from current_affairs import save_articles_to_firestore
        with patch.dict("os.environ", {"ACENEWS_PUBLISH":"1"}):
            with self.assertRaisesRegex(ValueError, "missing_quality_report"):
                save_articles_to_firestore(DB(), [{"title": "raw feed row"}])

if __name__=='__main__':unittest.main()
