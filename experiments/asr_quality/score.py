"""Dependency-free WER/CER; no model-specific or outcome-specific corrections."""
import re
import unicodedata
import hashlib

NORMALIZATION = ('Unicode NFKC, lowercase, ё→е; punctuation/underscores become spaces; '
                 'collapse whitespace. Numbers and abbreviations are NOT expanded. '
                 'CER excludes spaces. WER=(substitutions+deletions+insertions)/reference words; '
                 'corpus metrics use summed counts, not a mean of clip percentages.')


def normalize(text):
    text = unicodedata.normalize('NFKC', text).casefold().replace('ё', 'е')
    return ' '.join(re.sub(r'[\W_]+', ' ', text, flags=re.UNICODE).split())


def align(reference, hypothesis):
    """Levenshtein alignment with explicit operations and deterministic ties."""
    n, m = len(reference), len(hypothesis)
    costs = [list(range(m + 1))] + [[i] + [0] * m for i in range(1, n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            costs[i][j] = min(costs[i - 1][j - 1] + (reference[i - 1] != hypothesis[j - 1]),
                              costs[i - 1][j] + 1, costs[i][j - 1] + 1)
    operations = []
    i, j = n, m
    while i or j:
        if i and j and reference[i - 1] == hypothesis[j - 1] and costs[i][j] == costs[i - 1][j - 1]:
            operations.append({'op': 'equal', 'reference': reference[i - 1], 'hypothesis': hypothesis[j - 1]})
            i, j = i - 1, j - 1
        elif i and j and costs[i][j] == costs[i - 1][j - 1] + 1:
            operations.append({'op': 'substitute', 'reference': reference[i - 1], 'hypothesis': hypothesis[j - 1]})
            i, j = i - 1, j - 1
        elif i and costs[i][j] == costs[i - 1][j] + 1:
            operations.append({'op': 'delete', 'reference': reference[i - 1], 'hypothesis': ''})
            i -= 1
        else:
            operations.append({'op': 'insert', 'reference': '', 'hypothesis': hypothesis[j - 1]})
            j -= 1
    return list(reversed(operations))


def distance(reference, hypothesis):
    if len(hypothesis) > len(reference):
        reference, hypothesis = hypothesis, reference
    previous = list(range(len(hypothesis) + 1))
    for i, a in enumerate(reference, 1):
        current = [i]
        for j, b in enumerate(hypothesis, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a != b)))
        previous = current
    return previous[-1]


def compare(reference, hypothesis):
    ref, hyp = normalize(reference), normalize(hypothesis)
    operations = align(ref.split(), hyp.split())
    result = {'reference_words': len(ref.split()), 'hypothesis_words': len(hyp.split()),
              'substitutions': sum(o['op'] == 'substitute' for o in operations),
              'deletions': sum(o['op'] == 'delete' for o in operations),
              'insertions': sum(o['op'] == 'insert' for o in operations),
              'reference_characters': len(ref.replace(' ', '')),
              'character_errors': distance(ref.replace(' ', ''), hyp.replace(' ', '')),
              'alignment': operations}
    result['word_errors'] = result['substitutions'] + result['deletions'] + result['insertions']
    result['wer'] = result['word_errors'] / result['reference_words'] if result['reference_words'] else None
    result['cer'] = result['character_errors'] / result['reference_characters'] if result['reference_characters'] else None
    return result


def aggregate(scores):
    keys = ('reference_words', 'hypothesis_words', 'substitutions', 'deletions', 'insertions',
            'word_errors', 'reference_characters', 'character_errors')
    output = {key: sum(row[key] for row in scores) for key in keys}
    output['wer'] = output['word_errors'] / output['reference_words'] if output['reference_words'] else None
    output['cer'] = output['character_errors'] / output['reference_characters'] if output['reference_characters'] else None
    return output


def validated_privacy(privacy, recognition_bytes, sample_ids):
    if privacy.get('recognition_sha256') != hashlib.sha256(recognition_bytes).hexdigest():
        raise ValueError('Privacy results belong to a different recognition run; rerun anonymize_results.py')
    if privacy.get('complete') is not True:
        raise ValueError('Privacy run is incomplete')
    rows = privacy['samples']
    mapped = {row['id']: row for row in rows}
    if len(mapped) != len(rows) or set(mapped) != set(sample_ids):
        raise ValueError('Privacy sample IDs differ from recognition sample IDs')
    return mapped


def validate_recognition(report):
    if report.get('complete') is not True:
        raise ValueError('Recognition run is incomplete; do not score a checkpoint as a full benchmark')
    requested = report.get('requested_sample_ids', [])
    attempted = [r['id'] for r in report['samples']] + [r['id'] for r in report['failures']]
    if (not requested or len(set(requested)) != len(requested) or
            len(set(attempted)) != len(attempted) or set(requested) != set(attempted)):
        raise ValueError('Recognition sample IDs do not cover the requested benchmark')
