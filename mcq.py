"""Conservative extractive MCQs. IndicTrans2 translates; it never invents questions."""
from __future__ import annotations
from decimal import Decimal
import hashlib
import re

VERSION = 3


def candidates(source, category='National'):
    """Numeric cloze questions only when a single exact source span determines it.

    Distractors are hypothetical answer choices, never added as source facts.
    No world-knowledge claims or model-produced entailment scores are trusted.
    Unsupported material deliberately yields fewer than five candidates.
    """
    seen = set()
    for sentence in re.split(r'(?<=[.!?])\s+(?=[A-Z“"\d])|\n+', source):
        sentence = sentence.strip()
        if not 55 <= len(sentence) <= 400: continue
        if re.search(r'\b(?:may|might|could|estimated|approximately|between|either|or)\b', sentence, re.I): continue
        matches = list(re.finditer(r'(?<![\w.,/-])\d+(?:\.\d+)?%?(?![\w.,/-])', sentence))
        if len(matches) != 1 or len(re.findall(r'\d+(?:\.\d+)?', sentence)) != 1: continue
        match = matches[0]; answer = match.group()
        suffix = '%' if answer.endswith('%') else ''
        number = Decimal(answer.rstrip('%'))
        if number <= 0 or number > 999999: continue
        step = Decimal('1') if number == number.to_integral_value() else Decimal('0.1')
        choices = [answer]
        for offset in (-2, -1, 1, 2, 3):
            value = number + step * offset
            if value < 0 or suffix and value > 100: continue
            formatted = format(value, 'f') + suffix
            if formatted not in choices: choices.append(formatted)
            if len(choices) == 4: break
        if len(choices) != 4: continue
        masked = sentence[:match.start()] + '____' + sentence[match.end():]
        if masked.casefold() in seen: continue
        seen.add(masked.casefold())
        identity = hashlib.sha256((sentence + '|numeric-cloze-v3').encode()).hexdigest()
        shift = int(identity[:2], 16) % 4
        choices = choices[shift:] + choices[:shift]
        yield {
            'stable_id': identity, 'template': 'numeric-cloze-v3',
            'subject': category, 'topic': sentence[:100], 'difficulty': 'easy',
            'exam_tags': ['SSC_CGL', 'SSC_CHSL', 'RAILWAYS'] + (['BANKING_IBPS'] if category == 'Economy' else ['UPSC']),
            'question_type': 'factual', 'correct_option_index': choices.index(answer),
            'correct_option_id': f'o{choices.index(answer)}', 'option_ids': ['o0','o1','o2','o3'],
            'source_evidence': sentence,
            'localizations': {'en': {'question': 'Complete the statement from the source: “' + masked + '”',
                                     'options': choices, 'explanation': 'The source states: “' + sentence + '”'}},
        }


def validate_grounding(question, source):
    """Reconstruct this template and its answer from evidence, not model opinion."""
    evidence = question.get('source_evidence', '')
    if not evidence or evidence not in source: raise ValueError('evidence_not_in_source')
    expected = next(candidates(evidence, question.get('subject', 'National')), None)
    if expected is None: raise ValueError('unsupported_template')
    en = question['localizations']['en']
    for key in ('question', 'options', 'explanation'):
        if en.get(key) != expected['localizations']['en'][key]: raise ValueError('question_evidence_mismatch')
    for key in ('correct_option_index','stable_id','correct_option_id','option_ids'):
        if question.get(key) != expected[key]: raise ValueError('answer_identity_mismatch')


def prepare(article, service):
    source = article.get('source_text', '')
    # Historical generated prose is not relabelled as primary-source evidence.
    if not isinstance(source, str) or len(source.strip()) < 500 or article.get('source_sufficient') is False:
        return None
    questions = []
    for candidate in candidates(source, article.get('category', 'National')):
        en = candidate['localizations']['en']
        hi = {'question': service.translate(en['question']),
              'explanation': service.translate(en['explanation']),
              'options': [service.translate(option, allow_literal=True) for option in en['options']]}
        candidate['localizations']['hi'] = hi
        candidate.update(question_id=f'q{len(questions)+1:02}', schema_version=1,
                         generation_version=VERSION, validation_state='validated_extractive')
        validate_grounding(candidate, source)
        questions.append(candidate)
        if len(questions) == 5: return questions
    return None
