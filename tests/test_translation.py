"""Deterministic unit tests; the separate Actions model_check is the real inference test."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from translation import *

class Engine:
    batch_size=3
    def __init__(self): self.calls=[]
    def measure(self,s): return len(s.split())+3
    def translate_batch(self,texts):
        self.calls.append(texts)
        return [' '.join(word if word.startswith('@ACENEWSPROTECT') or re.fullmatch(r'\d+(?:[.,:/-]\d+)*%?[.!?,;:]*',word) else 'समाचार' for word in s.split())+' है।' for s in texts]

class MarkerLossOnceEngine(Engine):
    def __init__(self): super().__init__(); self.calls_count=0
    def translate_batch(self,texts):
        self.calls.append(texts); self.calls_count += 1
        if self.calls_count == 1:
            return ['समाचार '*max(30,len(text.split())) for text in texts]
        return [' '.join(word if word.startswith('@ACENEWSPROTECT') or re.fullmatch(r'\d+(?:[.,:/-]\d+)*%?[.!?,;:]*',word) else 'समाचार' for word in text.split())+' है。' for text in texts]

class MarkerLossAlwaysEngine(Engine):
    def translate_batch(self, texts):
        self.calls.append(texts)
        return ['समाचार ' * max(40, len(text.split())) for text in texts]

class TranslationTests(unittest.TestCase):
    def test_language_codes(self):
        self.assertEqual((SOURCE_LANGUAGE,TARGET_LANGUAGE),('eng_Latn','hin_Deva'))
    def test_chunks_retain_all_words_paragraphs_numbering_headings(self):
        text='## Heading\n\n1. '+('A complete statement. '*100)+'\n\nSecond paragraph.'
        units=split_units(text,lambda s:len(s.split()),30)
        self.assertTrue(all(len(body.split())<=30 for _,body,_ in units))
        rebuilt=''.join(a+b+c for a,b,c in units)
        self.assertEqual(rebuilt.split(),text.split());self.assertEqual(rebuilt.count('\n'),text.count('\n'))
    def test_overlong_unbreakable_token_rejected(self):
        with self.assertRaises(TranslationError):split_units('x'*300,len,100)
    def test_numeric_date_percentage_changes_rejected(self):
        for wrong in ('दर 7% है।','दर 6.5 है।','दर है।'):
            with self.assertRaises(TranslationError):validate_text('The rate is 6.5%.',wrong)
        validate_text('The rate is 6.5%.','दर ६.५% है।')
    def test_acronyms_and_invalid_unicode(self):
        for target in ('बैंक ने स्वीकृति दी।','RBI ने \ufffd स्वीकृति दी।','RBI approved.'):
            with self.assertRaises(TranslationError):validate_text('RBI approved.',target)
    def test_missing_paragraph_short_and_untranslated(self):
        cases=[('Hello.\n\nWorld.','नमस्ते दुनिया।'),('A long report. '*30,'रिपोर्ट।'),('This is a long English report. '*10,'हिन्दी '+'This is untranslated prose. '*20)]
        for source,target in cases:
            with self.assertRaises(TranslationError):validate_text(source,target)
    def test_cache_reuse_and_content_glossary_changes(self):
        engine=Engine();cache=TranslationCache();service=TranslationService(engine,cache)
        source='RBI approved 25 projects.'
        first=service.translate(source);self.assertIn('RBI',first);self.assertIn('25',first)
        self.assertEqual(service.translate(source),first);self.assertEqual(len(engine.calls),1)
        self.assertNotEqual(service.key(source),service.key(source+' Correction.'))
        other=TranslationService(engine,cache,{'version':'changed','headings':{},'terms':{}})
        self.assertNotEqual(service.key(source),other.key(source))
    def test_invalid_cached_text_is_not_reused(self):
        engine=Engine();s=TranslationService(engine);s.cache.memory[s.key('RBI approved 25 projects.')]='bad'
        self.assertIn('25',s.translate('RBI approved 25 projects.'));self.assertEqual(s.stats['invalid_cache'],1)
    def test_long_article_bounded_batches_and_no_truncation(self):
        engine=Engine();service=TranslationService(engine)
        source='\n\n'.join(('The institution published a detailed report on education and science. '*70) for _ in range(4))
        result=service.translate(source)
        self.assertEqual(result.count('\n'),source.count('\n'))
        self.assertGreater(len(engine.calls),1);self.assertTrue(all(len(batch)<=3 for batch in engine.calls))
    def test_proper_names_glossary_and_numbers_protected(self):
        s=TranslationService(Engine());protected,mapping=s.protect('Narendra Modi discussed the Union Budget with RBI on 5 November 2026.')
        restored=s.restore(protected,mapping)
        self.assertIn('Narendra Modi',restored);self.assertIn('केंद्रीय बजट',restored)
        self.assertIn('5 नवंबर 2026',mapping.values())
        with self.assertRaises(TranslationError):s.restore('lost',mapping)
    def test_diagnostic_fixture_uses_bounded_native_entity_markers(self):
        fixture=json.loads((Path(__file__).parent/'fixtures/placeholder_diagnostic.json').read_text())
        service=TranslationService(Engine())
        chunks=service._units(fixture['source'],120)
        pairs=[service.protect(body) for _,body,_ in chunks]
        protected=' '.join(p[0] for p in pairs)
        mapping={str(i)+marker:value for i,(_,group) in enumerate(pairs) for marker,value in group.items()}
        native_entity_pattern=re.compile(r'[A-Za-z0-9]*[#|@]\w+')
        markers=[marker for _,group in pairs for marker in group]
        self.assertTrue(all(len(group)<=MAX_CUSTOM_PROTECTIONS for _,group in pairs))
        self.assertEqual(set(markers),set(native_entity_pattern.findall(protected)))
        self.assertTrue(all(not re.search(r'\d',marker) for marker in markers))
        for source_value,expected in fixture['expected_protected_terms'].items():
            self.assertIn(source_value,fixture['source'])
            self.assertIn(expected,mapping.values())
        self.assertIn('6.5%',mapping.values())
        self.assertTrue(any('18.4' in value for value in mapping.values()))
    def test_run24_numeric_fields_and_short_title_retry(self):
        sources=[
            'Centre releases in advance ₹1.09 lakh cr. tax devolution to states',
            'India announces extension of $500 million line of credit for Guyana',
            'The rate remained 6.5% on 5 November 2026.',
            'This supports 25 projects with Rs 18.4 crore in funding.',
            'Supreme Court reviews UGC equity regulations for 2026.',
        ]
        for source in sources:
            with self.subTest(source=source):
                engine=MarkerLossOnceEngine();service=TranslationService(engine)
                result=service.translate(source)
                self.assertEqual(numeric_tokens(source),numeric_tokens(result))
                self.assertGreater(len(engine.calls),1)
                self.assertNotIn('ACENEWSPROTECT',result)
        with self.assertRaises(TranslationError):
            TranslationService(MarkerLossAlwaysEngine()).translate('RBI approved 25 projects.')
    def test_lost_marker_retries_bounded_smaller_chunks(self):
        engine=MarkerLossOnceEngine();service=TranslationService(engine)
        source=' '.join('Narendra Modi reviewed public programmes for rural communities and public services.' for _ in range(40))
        result=service.translate(source)
        self.assertIn('Narendra Modi',result)
        self.assertGreaterEqual(service.stats['bounded_retries'],1)
        self.assertGreater(engine.calls_count,1)
        self.assertEqual(validate_text(source,result),result)

    def test_field_diagnostic_keeps_list_index_and_retry_context(self):
        from unittest.mock import patch

        source = ' '.join(
            'Narendra Modi reviewed rural public services and regional programmes.'
            for _ in range(40)
        )

        service = TranslationService(MarkerLossAlwaysEngine())

        failure = TranslationError(
            'protected_entity_lost_or_repeated',
            phase='entity_restoration',
            retry_attempted=True,
            retry_depth=2,
            protected_entities=1
        )

        with patch.object(
                service,
                'translate',
                side_effect=['नीति स्वीकृत हुई।', failure]
        ):
            with self.assertRaises(TranslationError) as caught:
                service.fields({
                    'key_facts': [
                        'The policy was approved.',
                        source
                    ]
                })

        error = caught.exception

        self.assertEqual(
            error.code,
            'protected_entity_lost_or_repeated'
        )
        self.assertEqual(error.field, 'key_facts')
        self.assertEqual(error.list_index, 1)
        self.assertEqual(error.phase, 'entity_restoration')
        self.assertTrue(error.retry_attempted)
        self.assertGreaterEqual(error.retry_depth, 1)
        self.assertGreater(error.protected_entities, 0)
    def test_failed_batch_never_caches_partial_field(self):
        engine=Engine();engine.translate_batch=lambda _:['']
        service=TranslationService(engine)
        with self.assertRaises(TranslationError):service.translate('An English report.')
        self.assertFalse(service.cache.memory)
    def test_model_cache_miss_downloads_only_required_assets(self):
        import sys
        from types import SimpleNamespace
        calls=[]
        def download(**kw):
            calls.append(kw)
            if kw.get('local_files_only'):raise FileNotFoundError()
            return '/verified/snapshot'
        with patch.dict(sys.modules,{'huggingface_hub':SimpleNamespace(snapshot_download=download)}),patch('translation.verify_reviewed_code'):
            self.assertEqual(model_snapshot(),'/verified/snapshot')
        self.assertEqual(len(calls),2);self.assertEqual(calls[-1]['revision'],REVISION)
        self.assertNotIn('pytorch_model.bin',calls[-1]['allow_patterns'])
    def test_model_cache_hit_needs_no_network_download(self):
        import sys
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            for name in ASSETS:Path(folder,name).write_text('fixture')
            with patch.dict(sys.modules,{'huggingface_hub':SimpleNamespace(snapshot_download=lambda **_:folder)}),patch('translation.verify_reviewed_code'):
                self.assertEqual(model_snapshot(),folder)
    def test_code_hash_tampering_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(TranslationError):verify_reviewed_code(folder)
    def test_headings_and_numbered_sections_preserved(self):
        service=TranslationService(Engine())
        target=service.translate('WHAT HAPPENED\nRBI approved 2 projects.\n\nKEY FACTS\n1. RBI selected 3 cities.')
        self.assertIn('क्या हुआ',target);self.assertIn('मुख्य तथ्य',target);self.assertIn('1.',target)

if __name__=='__main__':unittest.main()
