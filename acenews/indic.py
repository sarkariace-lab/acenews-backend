"""Pinned, bounded IndicTrans2 inference. No model import/download at import time."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from decimal import Decimal

MODEL = 'ai4bharat/indictrans2-en-indic-dist-200M'
REVISION = '2cfd0a20057756d756bf3e53528f492afc52f91a'
VERSION = 'indictrans2-cpu-v3.0.5'
SOURCE_LANGUAGE, TARGET_LANGUAGE = 'eng_Latn', 'hin_Deva'
EDITORIAL_HEADINGS = {'WHAT HAPPENED', 'BACKGROUND / CONTEXT', 'KEY FACTS', 'WHY IT MATTERS', 'EXAM RELEVANCE', 'QUICK REVISION'}
MAX_CUSTOM_PROTECTIONS = 6
RETRYABLE_TRANSLATION_ERRORS = {
    'protected_entity_lost_or_repeated', 'numeric_information_changed',
    'official_reference_lost', 'missing_devanagari',
}
PROPER_NAME_STOPWORDS = {
    'a', 'an', 'and', 'as', 'at', 'after', 'before', 'by', 'during', 'for',
    'from', 'in', 'into', 'of', 'on', 'the', 'to', 'with',
}
ROOT = Path(__file__).resolve().parent
ASSETS = ['config.json', 'configuration_indictrans.py', 'modeling_indictrans.py',
          'tokenization_indictrans.py', 'tokenizer_config.json', 'generation_config.json',
          'special_tokens_map.json', 'dict.SRC.json', 'dict.TGT.json', 'model.SRC',
          'model.TGT', 'model.safetensors']


class TranslationError(ValueError):
    """Safe translation failure with optional field-safe diagnostic context."""

    def __init__(self, code, *, phase=None, retry_attempted=False,
                 retry_depth=0, protected_entities=0):
        super().__init__(str(code))
        self.code = str(code)
        self.phase = phase
        self.retry_attempted = bool(retry_attempted)
        self.retry_depth = int(retry_depth or 0)
        self.protected_entities = int(protected_entities or 0)
        self.field = None
        self.list_index = None


def annotate_translation_error(error, *, phase=None, retry_attempted=None,
                               retry_depth=None, protected_entities=None,
                               field=None, list_index=None):
    """Attach only operational metadata; source text is never retained here."""
    if not isinstance(error, TranslationError):
        wrapped = TranslationError('model_generation_error', phase=phase)
        wrapped.__cause__ = error
        error = wrapped
    if phase and not error.phase:
        error.phase = phase
    if retry_attempted is not None:
        error.retry_attempted = error.retry_attempted or bool(retry_attempted)
    if retry_depth is not None:
        error.retry_depth = max(error.retry_depth, int(retry_depth))
    if protected_entities is not None:
        error.protected_entities = max(error.protected_entities, int(protected_entities))
    if field is not None:
        error.field = field
        error.list_index = list_index
    return error


def stable_hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def ascii_digits(value):
    return ''.join(str(unicodedata.digit(c)) if c.isdecimal() else c for c in value)

def numeric_tokens(value):
    text = ascii_digits(value)

    # Normalize thousand separators: 2,000 -> 2000
    text = re.sub(
        r'\b\d{1,3}(?:,\d{3})+\b',
        lambda m: m.group().replace(',', ''),
        text
    )

    # Compare numbers, not punctuation or percent symbols.
    # 6.5% and 6.5 प्रतिशत have the same numeric value.
    return Counter(
        re.findall(r'\d+(?:\.\d+)?', text)
    )

# Canonical numeric magnitudes (Decimal, never floating point). A translation
# may convert between Western and Indian scales without changing the fact.
_SCALE_FACTORS = {
    'thousand': Decimal('1000'), 'हजार': Decimal('1000'),
    'हज़ार': Decimal('1000'), 'हज़ार': Decimal('1000'),
    'lakh': Decimal('100000'), 'lakhs': Decimal('100000'),
    'लाख': Decimal('100000'),
    'million': Decimal('1000000'), 'millions': Decimal('1000000'),
    'मिलियन': Decimal('1000000'),
    'crore': Decimal('10000000'), 'crores': Decimal('10000000'),
    'cr': Decimal('10000000'),
    'करोड़': Decimal('10000000'), 'करोड़': Decimal('10000000'),
    'billion': Decimal('1000000000'), 'billions': Decimal('1000000000'),
    'बिलियन': Decimal('1000000000'), 'अरब': Decimal('1000000000'),
    'trillion': Decimal('1000000000000'), 'trillions': Decimal('1000000000000'),
    'ट्रिलियन': Decimal('1000000000000'), 'खरब': Decimal('100000000000'),
}
_SCALE_SUFFIX = re.compile(
    r'^[ \t]*(?P<unit>' + '|'.join(
        re.escape(key) for key in sorted(_SCALE_FACTORS, key=len, reverse=True)
    ) + r')(?:\.)?(?![\w])', re.I
)
_PERCENT_SUFFIX = re.compile(r'^[ \t]*(?:%|प्रतिशत|per[ \t]+cent|percent)(?![\w])', re.I)
_NUMERIC_SPAN = re.compile(r'(?<![\d])(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?(?![\d])')
_USD_REFERENCE = re.compile(r'\$|\bUSD\b|\bdollars?\b|डॉलर', re.I)
_INR_REFERENCE = re.compile(r'₹|\bINR\b|\bRs\.?\b|\brupees?\b|रुप(?:या|ये|ए|यों)?', re.I)


def _currency_kinds(value):
    kinds = set()
    if _USD_REFERENCE.search(value): kinds.add('USD')
    if _INR_REFERENCE.search(value): kinds.add('INR')
    return kinds


def _numeric_facts(value):
    """Convert EVERY written number into a canonical (kind, magnitude) fact.

    Scale suffixes may contain two words, e.g. 1.09 lakh crore. No arithmetic
    across separate numbers: '1 crore 20 lakh' is deliberately not treated as
    equal to '1.2 crore' without more specialized phrase parsing.
    """
    value = ascii_digits(unicodedata.normalize('NFKC', value))
    facts = Counter()
    for number in _NUMERIC_SPAN.finditer(value):
        quantity = Decimal(number.group().replace(',', ''))
        remainder = value[number.end():]
        scales = 0
        while scales < 2:
            scale = _SCALE_SUFFIX.match(remainder)
            if not scale:
                break
            quantity *= _SCALE_FACTORS[scale.group('unit').lower()]
            remainder = remainder[scale.end():]
            scales += 1
        percentage = _PERCENT_SUFFIX.match(remainder)
        if percentage and scales:
            return None  # unrecognized scaled-percent construction: fail closed
        facts[('percent' if percentage else 'number', quantity)] += 1
    return facts


def equivalent_scaled_quantities(source, target):
    """Accept one-to-one scale conversions, including multiple numbers.

    Wrong values, missing/additional dates, mismatched percentages and changed
    currencies remain invalid. Different currency types in the same field are
    deliberately not converted because their amount-to-currency associations
    cannot be verified from a bag of numbers alone.
    """
    currencies_source = _currency_kinds(source)
    currencies_target = _currency_kinds(target)
    if currencies_source != currencies_target or len(currencies_source) > 1:
        return False
    src = _numeric_facts(source)
    tgt = _numeric_facts(target)
    return bool(src) and src is not None and tgt is not None and src == tgt


def validate_text(source, target, *, allow_literal=False):
    if not isinstance(target, str):
        raise TranslationError('non_text_translation')
    if not source.strip():
        if target.strip(): raise TranslationError('added_content')
        return target
    if not target.strip(): raise TranslationError('missing_hindi')
    if '\ufffd' in target or any(unicodedata.category(c) in ('Cs', 'Cc') and c not in '\n\t\r' for c in target):
        raise TranslationError('invalid_unicode')
    literal = allow_literal and not re.search('[a-z]', source) and len(source) < 40
    if not literal and not re.search('[\u0900-\u097f]', target):
        raise TranslationError('missing_devanagari')
    if (
            numeric_tokens(source) != numeric_tokens(target)
            and not equivalent_scaled_quantities(source, target)
    ):
        raise TranslationError('numeric_information_changed')

    # Also compare the *assignment* of scales and percentages when digit
    # strings happen to match. '6.5% and 7' is NOT '6.5 and 7%'.
    if _numeric_facts(source) != _numeric_facts(target):
        raise TranslationError('numeric_information_changed')

    source_percent = bool(re.search(
        r'\d\s*%|\d\s*(?:percent|per cent)\b',
        ascii_digits(source), re.I
    ))

    target_percent = bool(re.search(
        r'\d\s*%|\d\s*प्रतिशत\b|\d\s*(?:percent|per cent)\b',
        ascii_digits(target), re.I
    ))

    if source_percent != target_percent:
        raise TranslationError('numeric_information_changed')

    # A translation must not silently switch dollars and rupees even when
    # digits are unchanged; accepted variants include symbols and Hindi words.
    if numeric_tokens(source) and _currency_kinds(source) != _currency_kinds(target):
        raise TranslationError('numeric_information_changed')

    if len(source) > 80 and len(target) < len(source) * .30:
        raise TranslationError('suspiciously_short')
    if len(source) > 100 and len(re.findall('[A-Za-z]', target)) > len(target) * .65:
        raise TranslationError('untranslated_passage')
    if source.count('\n') != target.count('\n'):
        raise TranslationError('paragraph_or_heading_lost')
    prose = '\n'.join(line for line in source.splitlines() if line.strip() not in EDITORIAL_HEADINGS)
    acronym_hindi = {
        'RBI': ('आरबीआई',),
        'UGC': ('यूजीसी',),
        'PAC': ('पीएसी',),
        'NASA': ('नासा', 'एनएएसए'),
        'ISRO': ('इसरो', 'आईएसआरओ'),
        'GDP': ('जीडीपी',),
        'IMF': ('आईएमएफ',),
        'WHO': ('डब्ल्यूएचओ',),
        'UN': ('यूएन', 'संयुक्त राष्ट्र'),
        'AI': ('एआई',),
        'SC': ('एससी', 'सुप्रीम कोर्ट', 'सर्वोच्च न्यायालय'),
    }

    for acronym in set(
            re.findall(r'\b[A-Z][A-Z0-9]{1,}\b', prose)
    ):
        if acronym in target:
            continue

        accepted = acronym_hindi.get(acronym, ())

        if any(name in target for name in accepted):
            continue

        # Only enforce exact presence for explicitly known
        # official references. Unknown acronyms are not
        # automatically treated as missing facts.
        if acronym in acronym_hindi:
            raise TranslationError('official_reference_lost')
    sentences = [x.strip() for x in re.split(r'[।.!?]+', target) if len(x.strip()) > 20]
    if len(sentences) > 2 and len(set(sentences)) < len(sentences) and len(set(re.split(r'[.!?]+', source))) >= len(sentences):
        raise TranslationError('repeated_sentence')
    if re.search(r'<\s*ID\s*\d+|ACENEWSPROTECT', target, re.I):
        raise TranslationError('unresolved_placeholder')
    return target


def split_units(text, measure, limit=180):
    """Keep exact newline structure; split prose at sentences, then word boundaries.

    Refuse a single overlong token rather than dropping or slicing information.
    Returns (prefix, prose, suffix); numbering/Markdown heading markers stay literal.
    """
    units = []
    lines = text.splitlines(keepends=True)
    for line in lines:
        match = re.match(r'^([ \t]*(?:#{1,6}[ \t]+|[•*\-][ \t]+|\d+[.)][ \t]+)?)', line)
        prefix = match.group(0)
        body = line[len(prefix):].rstrip('\r\n')
        newline = line[len(line.rstrip('\r\n')):]
        if not body.strip():
            units.append((prefix + body, '', newline)); continue
        # Sentence boundaries include closing quotes; abbreviations are kept when
        # within the token budget by greedy recombination.
        sentences = re.split(r'(?<=[.!?])\s+(?=[A-Z“"\d])', body)
        chunks, current = [], ''
        for sentence in sentences:
            words = sentence.split()
            for word in words:
                proposal = (current + ' ' + word).strip()
                if measure(proposal) <= limit:
                    current = proposal
                else:
                    if current: chunks.append(current)
                    if measure(word) > limit: raise TranslationError('unbreakable_source_token')
                    current = word
            # Prefer complete sentence boundaries once a chunk is half full.
            if current and measure(current) >= limit // 2:
                chunks.append(current); current = ''
        if current: chunks.append(current)
        for i, chunk in enumerate(chunks):
            units.append((prefix if i == 0 else '', chunk, newline if i == len(chunks)-1 else ' '))
    return units


def verify_reviewed_code(snapshot):
    manifest = json.loads((ROOT / 'config/model-code-hashes.json').read_text())
    for name, expected in manifest.items():
        path = Path(snapshot) / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise TranslationError('pinned_model_code_integrity_failure')


def model_snapshot():
    from huggingface_hub import snapshot_download
    args = dict(repo_id=MODEL, revision=REVISION, allow_patterns=ASSETS,
                cache_dir=os.getenv('HF_HUB_CACHE'), token=os.getenv('HF_TOKEN') or False)
    try:
        path = snapshot_download(**args, local_files_only=True)
        if not all((Path(path) / name).is_file() for name in ASSETS):
            raise FileNotFoundError('incomplete_cache')
    except (FileNotFoundError, OSError):
        try:
            path = snapshot_download(**args, max_workers=2)
        except Exception as exc:
            raise TranslationError('model_access_failed: verify existing HF_TOKEN read access to the granted model') from None
    verify_reviewed_code(path)
    return path


class IndicTransEngine:
    def __init__(self, batch_size=None, beams=None, threads=None):
        started = time.perf_counter()
        import torch
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
        from IndicTransToolkit import IndicProcessor
        self.torch = torch
        self.batch_size = batch_size or int(os.getenv('ACENEWS_TRANSLATION_BATCH', '4'))
        self.beams = beams or int(os.getenv('ACENEWS_TRANSLATION_BEAMS', '2'))
        threads = threads or int(os.getenv('ACENEWS_CPU_THREADS', '2'))
        if not 1 <= self.batch_size <= 8 or not 1 <= self.beams <= 5 or not 1 <= threads <= 8:
            raise ValueError('CPU inference settings exceed bounded limits')
        torch.set_num_threads(threads)
        self.device = 'cpu'
        if os.getenv('ACENEWS_CUDA') == '1':
            if not torch.cuda.is_available():
                raise RuntimeError('CUDA PyTorch is required for the Kaggle publisher')
            # Keep Qwen on GPU 0. A single T4 can also fit both small models.
            # The Kaggle runner moves IndicTrans2 to GPU 0 when the open
            # editor model needs GPU 1.
            default = 'cuda:1' if torch.cuda.device_count() > 1 else 'cuda:0'
            self.device = os.getenv('ACENEWS_INDIC_DEVICE', default)
            print('IndicTrans2 float16', self.device, torch.cuda.get_device_name(self.device))
        self.snapshot = model_snapshot()
        # Hash-verified pinned local snapshot: no code from a moving branch can run.
        self.tokenizer = AutoTokenizer.from_pretrained(self.snapshot, trust_remote_code=True,
            revision=REVISION, code_revision=REVISION, local_files_only=True)
        self.model = AutoModelForSeq2SeqLM.from_pretrained(self.snapshot, trust_remote_code=True,
            revision=REVISION, code_revision=REVISION, local_files_only=True,
            use_safetensors=True, torch_dtype=torch.float32 if self.device == 'cpu' else torch.float16,
            low_cpu_mem_usage=True, attn_implementation='eager').to(self.device).eval()
        self.processor = IndicProcessor(inference=True)
        self.meter = IndicProcessor(inference=False)
        self.stats = Counter(model_load_seconds=time.perf_counter() - started)

    def measure(self, value):
        prepared = self.meter.preprocess_batch([value], src_lang=SOURCE_LANGUAGE, tgt_lang=TARGET_LANGUAGE)
        return len(self.tokenizer(prepared[0], truncation=False)['input_ids'])

    def translate_batch(self, texts):
        if len(texts) > self.batch_size: raise ValueError('batch_limit')
        try:
            return self._translate_batch(texts)
        except self.torch.cuda.OutOfMemoryError:
            if self.device == 'cpu':
                raise
            # Discard the toolkit's pending FIFO along with the failed batch.
            from IndicTransToolkit import IndicProcessor
            self.processor = IndicProcessor(inference=True)
        # Leave the except block first so the traceback releases GPU tensors.
        import gc
        gc.collect()
        with self.torch.cuda.device(self.device):
            self.torch.cuda.empty_cache()
        if len(texts) <= 1:
            raise TranslationError('cuda_out_of_memory')
        mid = len(texts) // 2
        self.stats['oom_splits'] += 1
        return self.translate_batch(texts[:mid]) + self.translate_batch(texts[mid:])

    def _translate_batch(self, texts):
        started = time.perf_counter()
        prepared = self.processor.preprocess_batch(texts, src_lang=SOURCE_LANGUAGE, tgt_lang=TARGET_LANGUAGE)
        inputs = self.tokenizer(prepared, truncation=False, padding='longest', return_tensors='pt', return_attention_mask=True)
        if inputs['input_ids'].shape[1] > 256:
            # Processor maintains a FIFO; discard it after a rejected batch.
            from IndicTransToolkit import IndicProcessor
            self.processor = IndicProcessor(inference=True)
            raise TranslationError('source_token_limit')
        with self.torch.inference_mode():
            inputs = {key: value.to(self.device) for key, value in inputs.items()}
            tokens = self.model.generate(**inputs, num_beams=self.beams, max_length=256,
                do_sample=False, use_cache=True, early_stopping=self.beams > 1).cpu()
        decoded = self.tokenizer.batch_decode(tokens, skip_special_tokens=True, clean_up_tokenization_spaces=True)
        outputs = self.processor.postprocess_batch(decoded, lang=TARGET_LANGUAGE)
        for row in tokens.tolist():
            actual = [v for v in row if v != self.tokenizer.pad_token_id]
            if len(actual) >= 256 or actual[-1] != self.tokenizer.eos_token_id:
                raise TranslationError('incomplete_generation')
        self.stats['inference_seconds'] += time.perf_counter() - started
        self.stats['batches'] += 1
        self.stats['segments'] += len(texts)
        return outputs


@lru_cache(maxsize=1)
def shared_engine():
    return IndicTransEngine()


class TranslationCache:
    """Content-addressed, read-through Firestore cache; no source bodies duplicated.

    A run-local map coalesces equal fields. Only validated complete fields are stored.
    Dry runs can read durable entries but never write them. No unbounded scans.
    """
    def __init__(self, db=None, writable=False, max_reads=2500, max_writes=2500):
        self.db, self.writable = db, writable
        self.memory = {}
        self.stats = Counter()
        self.max_reads, self.max_writes = max_reads, max_writes

    def get(self, key):
        if key in self.memory: return self.memory[key]
        if self.db is None or self.stats['reads'] >= self.max_reads: return None
        self.stats['reads'] += 1
        value = self.db.collection('_translation_cache').document(key).get().to_dict() or {}
        if value.get('key') == key and value.get('validation') == 'passed':
            self.memory[key] = value.get('text')
            return value.get('text')
        return None

    def put(self, key, value):
        self.memory[key] = value
        if self.db is None or not self.writable or self.stats['writes'] >= self.max_writes: return
        self.db.collection('_translation_cache').document(key).set({
            'key': key, 'text': value, 'validation': 'passed', 'pipeline': VERSION,
            'expires_at': datetime.now(timezone.utc) + timedelta(days=90)})
        self.stats['writes'] += 1


class TranslationService:
    def __init__(self, engine=None, cache=None, glossary=None):
        self._engine = engine
        self.cache = cache or TranslationCache()
        self.glossary = glossary or json.loads((ROOT / 'config/glossary.json').read_text())
        self.glossary_hash = stable_hash(self.glossary)
        self.stats = Counter()

    @property
    def engine(self):
        if self._engine is None: self._engine = shared_engine()
        return self._engine

    @property
    def identity(self):
        return dict(model=MODEL, revision=REVISION, pipeline=VERSION, glossary=self.glossary_hash,
                    src=SOURCE_LANGUAGE, tgt=TARGET_LANGUAGE)

    def key(self, text):
        return stable_hash({'source': unicodedata.normalize('NFC', text), **self.identity})

    def protect(self, source, *, minimal=False):
        """Protect a small set of terms via the toolkit's native @entity path.

        IndicProcessor recognizes these @ markers and converts them to its own
        <IDn> placeholders before SentencePiece tokenization. Numeric facts use
        the same path and are independently checked by validate_text.
        Glossary values are restored in Hindi; only a bounded number of likely
        multiword names are retained verbatim. Every custom marker is still
        required exactly once after toolkit postprocessing.
        """
        if 'ACENEWSPROTECT' in source: raise TranslationError('reserved_source_marker')
        terms = self.glossary.get('terms', {})
        months = {name.casefold() for name in (
            'January', 'February', 'March', 'April', 'May', 'June', 'July',
            'August', 'September', 'October', 'November', 'December')}
        glossary_pattern = '|'.join(
            re.escape(k) for k in sorted(terms, key=len, reverse=True)
            if k.casefold() not in months
        )
        # Small numbers and decimal quantities can be verbalised or rescaled by
        # the model. Protect them through the toolkit's @entity path as well.
        units = {'million': 'मिलियन', 'billion': 'बिलियन', 'trillion': 'ट्रिलियन',
                 'lakh': 'लाख', 'crore': 'करोड़', 'cr.': 'करोड़', 'cr': 'करोड़',
                 'percent': 'प्रतिशत', 'per cent': 'प्रतिशत'}
        date_pattern = r'\b\d{1,2}\s+(?:' + '|'.join(k for k in terms if k.casefold() in months) + r')(?:\s+\d{4})?\b|'
        number_pattern = (date_pattern + r'\b[A-Z][A-Z0-9]*\d[A-Z0-9]*\b|'
            r'(?:[$₹€£]|\bRs\.?[ \t]*|\bINR[ \t]+|\bUSD[ \t]+)?'
            r'\d+(?:[.,:/-]\d+)*(?:[ \t]*%|[ \t]+(?:million|billion|trillion|lakh|crore|cr\.?|percent|per cent)\b(?:[ \t]+cr\.)?)?|____')
        selected = []
        for match in re.finditer(number_pattern, source):
            value = re.sub(r'\b(?:million|billion|trillion|lakh|crore|cr\.?|percent|per cent)\b',
                           lambda m: units[m.group().lower()], match.group())
            for month, hindi in terms.items():
                if month.casefold() in months:
                    value = re.sub(r'\b' + month + r'\b', hindi, value)
            selected.append((match.start(), match.end(), value, -1))
        if glossary_pattern:
            for match in re.finditer(r'(?<!\w)(?:' + glossary_pattern + r')(?!\w)', source, re.I):
                value = next((v for k, v in terms.items() if k.casefold() == match.group(0).casefold()), match.group(0))
                selected.append((match.start(), match.end(), value, 0))

        for match in re.finditer(r'\b[A-Z][A-Z0-9]{1,}\b', source):
            if match.group(0) not in {'THE', 'AND'}:
                selected.append((match.start(), match.end(), match.group(0), 1))

        name_pattern = re.compile(r'\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2}\b')
        for match in ([] if minimal or source.istitle() else name_pattern.finditer(source)):
            words = match.group(0).split()
            # Sentence-initial articles/prepositions are not themselves names.
            if words[0].casefold() in PROPER_NAME_STOPWORDS:
                if len(words) < 3:
                    continue
                start = match.start() + len(words[0]) + 1
            else:
                start = match.start()
            if any(start < end and match.end() > begin for begin, end, _, _ in selected):
                continue
            selected.append((start, match.end(), source[start:match.end()], 2))

        selected.sort(key=lambda item: (item[3], item[0], -(item[1] - item[0])))
        bounded = []
        for start, end, value, _priority in selected:
            if any(start < selected_end and end > selected_start for selected_start, selected_end, _ in bounded):
                continue
            bounded.append((start, end, value))
        # Never silently drop a factual span to meet the marker budget.
        # Dense segments are split by the caller before inference.
        if len(bounded) > MAX_CUSTOM_PROTECTIONS:
            raise TranslationError('protected_span_limit')
        bounded.sort(key=lambda item: item[0])
        mapping = {}
        pieces = []
        cursor = 0
        for start, end, value in bounded:
            index = len(mapping)
            marker = '@ACENEWSPROTECT' + chr(65 + index // 26) + chr(65 + index % 26)
            pieces.extend((source[cursor:start], marker))
            mapping[marker] = value
            cursor = end
        pieces.append(source[cursor:])
        self.stats['custom_protected_spans'] += len(mapping)
        return ''.join(pieces), mapping

    @staticmethod
    def restore(target, mapping):
        for marker, value in mapping.items():
            if target.count(marker) != 1: raise TranslationError('protected_entity_lost_or_repeated')
            target = target.replace(marker, value)
        return target

    def _translate_batch(self, protected, *, protected_entities, retry_depth=0):
        """Run one model batch and retain only safe operational error details."""
        try:
            outputs = self.engine.translate_batch([value for value, _ in protected])
        except TranslationError as exc:
            raise annotate_translation_error(
                exc, phase='model_generation', retry_attempted=retry_depth > 0,
                retry_depth=retry_depth, protected_entities=protected_entities,
            ) from exc
        except Exception as exc:
            error = TranslationError('model_generation_error')
            raise annotate_translation_error(
                error, phase='model_generation', retry_attempted=retry_depth > 0,
                retry_depth=retry_depth, protected_entities=protected_entities,
            ) from exc
        if len(outputs) != len(protected):
            raise annotate_translation_error(
                TranslationError('batch_count_mismatch'), phase='model_generation',
                retry_attempted=retry_depth > 0, retry_depth=retry_depth,
                protected_entities=protected_entities,
            )
        return outputs

    def _measure(self, value):
        try:
            return self.engine.measure(value)
        except TranslationError as exc:
            raise annotate_translation_error(exc, phase='model_initialization') from exc
        except Exception as exc:
            error = TranslationError('model_initialization_error')
            raise annotate_translation_error(error, phase='model_initialization') from exc

    def _units(self, text, limit):
        units = split_units(text, self._measure, limit=limit)
        result = []
        for prefix, body, suffix in units:
            try:
                self.protect(body)
            except TranslationError as exc:
                if exc.code != 'protected_span_limit' or limit <= 12:
                    raise
                smaller = self._units(body, max(12, limit // 2))
                for i, (a, b, c) in enumerate(smaller):
                    result.append((prefix + a if i == 0 else a, b,
                                   c + suffix if i == len(smaller)-1 else c))
            else:
                result.append((prefix, body, suffix))
        return result

    def _recover_by_splitting(self, source, *, failure, depth=0):
        """Recover incomplete/non-Hindi generation using bounded, source-exact pieces.

        Do not publish partially generated batches or skip invalid segments.
        Split only at word boundaries, preserve source whitespace, and validate
        every translated piece plus the reassembled source.
        """
        if depth >= 5:
            raise annotate_translation_error(
                failure, retry_attempted=True, retry_depth=depth,
            )
        words = list(re.finditer(r'\S+', source))
        if len(words) < 2:
            raise annotate_translation_error(
                failure, retry_attempted=True, retry_depth=depth,
            )
        # A balanced split always shortens both pieces and retains the exact
        # single separator between them. This works for short briefs too.
        mid = len(words) // 2
        split = words[mid].start()
        left = source[:split].rstrip()
        separator = source[len(left):split]
        right = source[split:]
        if not left or not right:
            raise annotate_translation_error(failure, retry_attempted=True, retry_depth=depth)
        pieces = []
        for part in (left, right):
            try:
                protected, mapping = self.protect(part, minimal=True)
                output = self._translate_batch(
                    [(protected, mapping)], protected_entities=len(mapping),
                    retry_depth=depth + 1,
                )[0]
                translated = self.restore(ascii_digits(output), mapping)
                translated = validate_text(part, translated)
            except TranslationError as exc:
                if exc.code not in (
                    RETRYABLE_TRANSLATION_ERRORS | {'incomplete_generation'}
                ):
                    raise
                # On a short failed segment, first try natural Hindi without
                # protected names, while preserving strict final validation.
                if len(part.split()) <= 3 and exc.code != 'incomplete_generation':
                    try:
                        raw = self._translate_batch(
                            [(part, {})], protected_entities=0,
                            retry_depth=depth + 1,
                        )[0]
                        translated = validate_text(part, ascii_digits(raw))
                    except TranslationError:
                        translated = self._recover_by_splitting(
                            part, failure=exc, depth=depth + 1,
                        )
                else:
                    translated = self._recover_by_splitting(
                        part, failure=exc, depth=depth + 1,
                    )
            pieces.append(translated)
        combined = pieces[0] + separator + pieces[1]
        try:
            return validate_text(source, combined)
        except TranslationError as exc:
            raise annotate_translation_error(
                exc, phase='field_validation', retry_attempted=True,
                retry_depth=depth + 1,
            ) from failure

    def translate(self, text, *, allow_literal=False):
        if not text.strip(): return text
        cached = self.cache.get(self.key(text))
        if cached is not None:
            try:
                validate_text(text, cached, allow_literal=allow_literal)
                self.stats['cache_hits'] += 1
                return cached
            except TranslationError: self.stats['invalid_cache'] += 1
        if allow_literal and not re.search('[a-z]', text) and len(text) < 40:
            return text
        direct = self.glossary.get('headings', {}).get(text.strip())
        if direct: return direct
        try:
            units = self._units(text, 120)
        except TranslationError as exc:
            raise annotate_translation_error(exc, phase='source_segmentation') from exc
        headings = self.glossary.get('headings', {})
        results = {i:headings[body] for i, (_, body, _) in enumerate(units) if body in headings}
        indices = [i for i, (_, body, _) in enumerate(units) if body and i not in results]
        for start in range(0, len(indices), self.engine.batch_size):
            group = indices[start:start+self.engine.batch_size]
            bodies = [units[i][1] for i in group]
            protected = [self.protect(body) for body in bodies]
            try:
                outputs = self._translate_batch(
                    protected, protected_entities=sum(len(mapping) for _, mapping in protected),
                )
            except TranslationError as exc:
                if exc.code != 'incomplete_generation':
                    raise
                self.stats['bounded_retries'] += 1
                # The engine raises for the entire batch; never cache partial
                # outputs. Retry individual source segments, then split only
                # the segment that cannot finish.
                for i, source in zip(group, bodies):
                    try:
                        single, mapping = self.protect(source, minimal=True)
                        output = self._translate_batch(
                            [(single, mapping)], protected_entities=len(mapping),
                            retry_depth=1,
                        )[0]
                        results[i] = validate_text(
                            source, self.restore(ascii_digits(output), mapping)
                        )
                    except TranslationError as inner:
                        if inner.code not in (
                            RETRYABLE_TRANSLATION_ERRORS | {'incomplete_generation'}
                        ):
                            raise
                        results[i] = self._recover_by_splitting(source, failure=inner)
                continue
            for i, source, target, (_, mapping) in zip(group, bodies, outputs, protected):
                try:
                    target = self.restore(ascii_digits(target), mapping)
                except TranslationError as exc:
                    exc = annotate_translation_error(
                        exc, phase='entity_restoration', protected_entities=len(mapping),
                    )
                    if str(exc) not in RETRYABLE_TRANSLATION_ERRORS:
                        raise
                    self.stats['bounded_retries'] += 1
                    results[i] = self._retry_smaller(source, depth=0, failure=exc)
                    continue
                try:
                    results[i] = validate_text(source, target)
                except TranslationError as exc:
                    exc = annotate_translation_error(
                        exc, phase='field_validation', protected_entities=len(mapping),
                    )
                    if str(exc) not in RETRYABLE_TRANSLATION_ERRORS:
                        raise
                    self.stats['bounded_retries'] += 1
                    if exc.code == 'missing_devanagari':
                        results[i] = self._recover_by_splitting(source, failure=exc)
                    else:
                        results[i] = self._retry_smaller(source, depth=0, failure=exc)
        result = ''.join(prefix + results.get(i, '') + suffix for i, (prefix, _, suffix) in enumerate(units))
        try:
            validate_text(text, result, allow_literal=allow_literal)
        except TranslationError as exc:
            raise annotate_translation_error(exc, phase='field_validation') from exc
        self.cache.put(self.key(text), result)
        self.stats['translated_fields'] += 1
        return result

    def _retry_without_markers(self, source, *, depth, failure):
        """Final bounded fallback with factual validation."""

        raw = self._translate_batch(
            [(source, {})],
            protected_entities=0,
            retry_depth=depth + 1
        )[0]

        target = ascii_digits(raw)

        try:
            # Numbers, dates, acronyms and content integrity.
            validate_text(source, target)

            # Required glossary translations must remain.
            for english, hindi in self.glossary.get(
                'terms', {}
            ).items():
                if re.search(
                    r'(?<!\w)' + re.escape(english) + r'(?!\w)',
                    source,
                    re.I
                ) and hindi not in target:
                    raise TranslationError(
                        'official_reference_lost'
                    )

            # validate_text above already checked every number, scale,
            # percentage, currency and output placeholder. A second text-level
            # unit-string comparison wrongly rejects 3.2 billion -> 320 करोड़.

            return target

        except TranslationError as exc:
            raise annotate_translation_error(
                exc,
                phase='field_validation',
                retry_attempted=True,
                retry_depth=depth + 1
            ) from failure

    def _retry_smaller(self, source, *, depth, failure):
        """Retry a rejected chunk at most twice with smaller source-preserving pieces."""
        if depth >= 2:
            raise annotate_translation_error(failure, retry_attempted=True, retry_depth=depth)
        limit = 60 if depth == 0 else 30
        try:
            units = self._units(source, limit)
        except TranslationError as exc:
            raise annotate_translation_error(
                exc, phase='source_segmentation', retry_attempted=True,
                retry_depth=depth + 1,
            ) from exc
        if len(units) < 2:
            if depth:
                return self._retry_without_markers(
                    source,
                    depth=depth,
                    failure=failure
                )

            protected, mapping = self.protect(
                source,
                minimal=True
            )

            output = self._translate_batch(
                [(protected, mapping)],
                protected_entities=len(mapping),
                retry_depth=depth + 1
            )[0]

            try:
                target = self.restore(
                    ascii_digits(output),
                    mapping
                )

                return validate_text(
                    source, target
                )

            except TranslationError as exc:
                exc = annotate_translation_error(
                    exc,
                    phase=(
                        'entity_restoration'
                        if exc.code ==
                           'protected_entity_lost_or_repeated'
                        else 'field_validation'
                    ),
                    retry_attempted=True,
                    retry_depth=depth + 1,
                    protected_entities=len(mapping)
                )

                if exc.code in RETRYABLE_TRANSLATION_ERRORS:
                    return self._retry_smaller(
                        source,
                        depth=1,
                        failure=exc
                    )

                raise exc from failure
        rebuilt = []
        for prefix, body, suffix in units:
            if not body:
                rebuilt.append(prefix + body + suffix)
                continue
            protected, mapping = self.protect(body, minimal=True)
            outputs = self._translate_batch(
                [(protected, mapping)], protected_entities=len(mapping), retry_depth=depth + 1,
            )
            try:
                target = self.restore(ascii_digits(outputs[0]), mapping)
            except TranslationError as exc:
                exc = annotate_translation_error(
                    exc, phase='entity_restoration', retry_attempted=True,
                    retry_depth=depth + 1, protected_entities=len(mapping),
                )
                if str(exc) not in RETRYABLE_TRANSLATION_ERRORS:
                    raise
                target = (
                    self._retry_without_markers(
                        body, depth=depth, failure=exc
                    )
                    if depth == 1
                    else self._retry_smaller(
                        body, depth=depth + 1, failure=exc
                    )
                )
            else:
                try:
                    target = validate_text(body, target)
                except TranslationError as exc:
                    exc = annotate_translation_error(
                        exc, phase='field_validation', retry_attempted=True,
                        retry_depth=depth + 1, protected_entities=len(mapping),
                    )
                    if str(exc) not in RETRYABLE_TRANSLATION_ERRORS:
                        raise
                    target = (
                        self._retry_without_markers(
                            body, depth=depth, failure=exc
                        )
                        if depth == 1
                        else self._retry_smaller(
                            body, depth=depth + 1, failure=exc
                        )
                    )
            rebuilt.append(prefix + target + suffix)
        result = ''.join(rebuilt)
        try:
            return validate_text(source, result)
        except TranslationError as exc:
            raise annotate_translation_error(
                exc, phase='field_validation', retry_attempted=True,
                retry_depth=depth + 1,
            ) from exc

    def fields(self, source):
        translated = {}
        for field, value in source.items():
            values = value if isinstance(value, list) else [value]
            target = []
            for index, item in enumerate(values):
                try:
                    target.append(self.translate(item))
                except TranslationError as exc:
                    raise annotate_translation_error(
                        exc, field=field,
                        list_index=index if isinstance(value, list) else None,
                    ) from exc
            translated[field] = target if isinstance(value, list) else target[0]
        return translated
