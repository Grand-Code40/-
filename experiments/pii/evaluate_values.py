"""Re-evaluate saved predictions under the user's revised scoring policy.

This changes evaluation only. Frozen text, model predictions and timings stay
unchanged. Neutral ranges are explicit annotations of this fixed probe, not a
general-purpose rule that strips words from arbitrary addresses or names.
"""
from copy import deepcopy
import re

from benchmark import aggregate, significant_positions

POLICY = {
    'version': 2,
    'failure': 'A gold identifier is a failure only if none of its sensitive letters/digits were masked.',
    'success': 'Both fully and partially masked identifiers are accepted at the user request.',
    'unit': 'The original annotated entity: a full name, an address, an individual number, etc.',
    'neutral': 'Generic address field labels and the word года inside the annotated date may remain or be masked.',
    'scope': 'Evaluation criteria revised after the original runs; no model changes or new inference.',
}

# Entity index and neutral words within that entity, reviewed against corpus v1.
# Address values (including city/street names, postal codes and numbers) remain sensitive.
NEUTRAL_ANNOTATIONS = {
    'case_14': (0, ('г.', 'ул.', 'д.', 'кв.')),
    'case_15': (0, ('улицу', 'дом', 'квартира')),
    'case_16': (0, ('г.', 'переулок', 'д.')),
    'case_17': (0, ('года',)),
    'case_32': (2, ('г.', 'ул.', 'д.')),
    'case_38': (0, ('года',)),
}


def neutral_spans(case):
    annotation = NEUTRAL_ANNOTATIONS.get(case['id'])
    if annotation is None:
        return []
    entity_index, words = annotation
    entity = case['gold'][entity_index]
    assert entity['label'] in ('ADDRESS', 'DOB')
    fragment = case['text'][entity['start']:entity['end']]
    result = []
    for word in words:
        matches = list(re.finditer(r'(?<!\w)' + re.escape(word) + r'(?!\w)', fragment))
        assert len(matches) == 1, (case['id'], word)
        match = matches[0]
        result.append({'start': entity['start'] + match.start(),
                       'end': entity['start'] + match.end(), 'text': word})
    return sorted(result, key=lambda s: s['start'])


def score_values(text, gold, predicted, neutral):
    allowed = significant_positions(text, gold)
    optional = significant_positions(text, neutral)
    assert optional <= allowed
    required = allowed - optional
    actual = significant_positions(text, predicted)
    full, partial, missed = [], [], []
    for entity in gold:
        characters = significant_positions(text, [entity]) - optional
        assert characters, 'Each gold identifier must contain a sensitive value.'
        covered = characters & actual
        target = full if covered == characters else partial if covered else missed
        target.append(entity)
    false_spans = [s for s in predicted if significant_positions(text, [s]) - allowed
                   and not significant_positions(text, [s]) & required]
    return {
        'gold_entities': len(gold), 'accepted_entities': len(full) + len(partial),
        'fully_hidden': len(full), 'partially_hidden': len(partial), 'missed': len(missed),
        'gold_characters': len(required), 'masked_characters': len(actual - optional),
        'correct_characters': len(required & actual), 'extra_characters': len(actual - allowed),
        'neutral_characters': len(optional), 'neutral_characters_masked': len(optional & actual),
        'false_spans': len(false_spans), 'fully_hidden_entities': full,
        'partial_entities': partial, 'missed_entities': missed, 'false_positive_spans': false_spans,
    }


def aggregate_values(rows):
    result = aggregate(rows)
    result['accepted_entities'] = result['fully_hidden'] + result['partially_hidden']
    result['accepted_entity_fraction'] = result['accepted_entities'] / max(1, result['gold_entities'])
    result['cases_with_fully_exposed_identifiers'] = sum(r['score']['missed'] > 0 for r in rows)
    return result


def reevaluate(report):
    revised = deepcopy(report)
    revised['evaluation_policy'] = POLICY
    revised['summary_v1_strict_spans'] = deepcopy(report['summary'])
    for case in revised['cases']:
        case['score_v1_strict_spans'] = case['score']
        case['neutral_spans'] = neutral_spans(case)
        case['score'] = score_values(case['text'], case['gold'], case['spans'], case['neutral_spans'])
    revised['summary'] = aggregate_values(revised['cases'])
    revised['groups'] = {group: aggregate_values([c for c in revised['cases'] if c['group'] == group])
                         for group in ['core', 'challenge', 'negative', 'actual']}
    return revised
