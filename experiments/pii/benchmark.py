"""Reproducible CPU comparison of three local PII detectors (experimental).

One process per detector. Only local pinned model files are used at inference.
Output includes raw spans, masked text and label-agnostic masking coverage.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import statistics
import sys
import threading
import time

ROOT = Path(r'D:\DrawingAI_runs\pii-comparison-2026-11-01')
THREADS = 8
EXCLUDED = {'ORG', 'COMPANY_NAME', 'POSITION', 'AGE', 'GENDER'}
KINDS = {
    'ru_pii_person': 'PERSON', 'ru_pii_location': 'ADDRESS', 'ru_pii_date': 'DATE',
    'ru_pii_phone': 'PHONE', 'ru_pii_email': 'EMAIL', 'ru_pii': 'PII',
    'PER': 'PERSON', 'GIVEN_NAME': 'PERSON', 'SURNAME': 'PERSON',
    'CITY': 'ADDRESS', 'STREET_ADDRESS': 'ADDRESS', 'STREET_NAME': 'ADDRESS',
    'BUILDING_NUMBER': 'ADDRESS', 'SECONDARY_ADDRESS': 'ADDRESS',
    'STATE': 'ADDRESS', 'ZIP_CODE': 'ADDRESS', 'COUNTRY': 'ADDRESS',
    'DATE_OF_BIRTH': 'DATE', 'ACCOUNT_NUMBER': 'BANK_ACCOUNT',
    'CREDIT_DEBIT_CARD': 'CARD', 'TAX_ID': 'TAX_ID', 'INN': 'TAX_ID',
    'SSN': 'SNILS',
}


def configure():
    for variable, relative in [('TEMP', 'temp'), ('TMP', 'temp'), ('HF_HOME', 'cache/huggingface'),
                               ('TORCH_HOME', 'cache/torch'), ('XDG_CACHE_HOME', 'cache')]:
        os.environ[variable] = str(ROOT/relative)
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                      HF_HUB_DISABLE_TELEMETRY='1', DO_NOT_TRACK='1',
                      TOKENIZERS_PARALLELISM='false', OMP_NUM_THREADS=str(THREADS),
                      MKL_NUM_THREADS=str(THREADS), PYTHONDONTWRITEBYTECODE='1')


def load_corpus():
    raw = (ROOT/'data'/'corpus.json').read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    assert digest == (ROOT/'data'/'corpus.sha256').read_text(encoding='ascii').strip()
    return json.loads(raw), digest


def canonical_spans(text, spans):
    filtered = []
    for span in spans:
        if span['label'] in EXCLUDED:
            continue
        first, last = int(span['start']), int(span['end'])
        if not 0 <= first < last <= len(text):
            raise ValueError(f'Invalid span: {span}')
        filtered.append({'start': first, 'end': last,
                         'label': KINDS.get(span['label'], span['label'])})
    result = []
    for span in sorted(filtered, key=lambda s: (s['start'], s['end'])):
        if result:
            prior = result[-1]
            gap = text[prior['end']:span['start']]
            same_word_group = (prior['label'] == span['label'] and span['start'] >= prior['end']
                               and (not gap or gap.isspace()))
            if span['start'] < prior['end'] or same_word_group:
                prior['end'] = max(prior['end'], span['end'])
                if prior['label'] != span['label'] and span['label'] != 'PII':
                    prior['label'] = span['label'] if prior['label'] == 'PII' else 'PII'
                continue
        result.append(dict(span))
    return result


def masked_text(text, spans, mapping=None):
    mapping = {} if mapping is None else mapping
    pieces, offset = [], 0
    for span in spans:
        if 'replacement' in span:
            pieces.extend([text[offset:span['start']], span['replacement']])
            offset = span['end']
            continue
        key = (span['label'], ' '.join(text[span['start']:span['end']].casefold().split()))
        if key not in mapping:
            number = 1 + sum(k[0] == key[0] for k in mapping)
            mapping[key] = f'[{key[0]}_{number}]'
        pieces.extend([text[offset:span['start']], mapping[key]])
        offset = span['end']
    pieces.append(text[offset:])
    return ''.join(pieces)


def significant_positions(text, spans):
    return {index for s in spans for index in range(s['start'], s['end']) if text[index].isalnum()}


def score_case(text, gold, predicted):
    expected, actual = significant_positions(text, gold), significant_positions(text, predicted)
    full, partial, missed = [], [], []
    for span in gold:
        chars = significant_positions(text, [span])
        assert chars
        covered = chars & actual
        target = full if covered == chars else partial if covered else missed
        target.append(span)
    false_spans = [s for s in predicted if significant_positions(text, [s]) - expected
                   and not significant_positions(text, [s]) & expected]
    return {'gold_entities': len(gold), 'fully_hidden': len(full), 'partially_hidden': len(partial),
            'missed': len(missed), 'gold_characters': len(expected), 'masked_characters': len(actual),
            'correct_characters': len(expected & actual), 'extra_characters': len(actual - expected),
            'false_spans': len(false_spans), 'fully_hidden_entities': full,
            'partial_entities': partial, 'missed_entities': missed, 'false_positive_spans': false_spans}


def verify_scoring():
    text = 'Иван 123 тест'
    gold = [{'start': 0, 'end': 4, 'label': 'PERSON'}]
    assert score_case(text, gold, gold)['fully_hidden'] == 1
    partial = score_case(text, gold, [{'start': 0, 'end': 2, 'label': 'PERSON'}])
    assert partial['partially_hidden'] == 1 and partial['correct_characters'] == 2
    extra = score_case(text, gold, [{'start': 0, 'end': len(text), 'label': 'PII'}])
    assert extra['fully_hidden'] == 1 and extra['extra_characters'] == 7
    wrong = score_case(text, gold, [{'start': 5, 'end': 8, 'label': 'PII'}])
    assert wrong['missed'] == 1 and wrong['false_spans'] == 1
    assert masked_text(text, gold) == '[PERSON_1] 123 тест'
    merged = canonical_spans(text, gold + [{'start': 0, 'end': 4, 'label': 'ru_pii'}])
    assert len(merged) == 1 and merged[0]['label'] == 'PERSON'


def load_detector(name):
    from transformers import AutoTokenizer
    if name == 'nym':
        import numpy as np
        import onnxruntime as ort
        directory = ROOT/'models'/'nym'/'int8'
        tokenizer = AutoTokenizer.from_pretrained(directory, local_files_only=True)
        config = json.loads((directory/'config.json').read_text(encoding='utf-8'))
        options = ort.SessionOptions()
        options.intra_op_num_threads = THREADS
        options.inter_op_num_threads = 1
        session = ort.InferenceSession(str(directory/'model_int8.onnx'), sess_options=options,
                                       providers=['CPUExecutionProvider'])
        input_names = {item.name for item in session.get_inputs()}

        def detect(text):
            encoded = tokenizer(text, return_offsets_mapping=True, return_tensors='np', truncation=False)
            assert encoded['input_ids'].shape[1] <= 2048, 'Split input explicitly before increasing the probe size.'
            offsets = encoded.pop('offset_mapping')[0]
            feeds = {key: np.asarray(value, dtype=np.int64) for key, value in encoded.items() if key in input_names}
            logits = session.run(None, feeds)[0][0]
            logits -= logits.max(axis=-1, keepdims=True)
            probs = np.exp(logits)
            probs /= probs.sum(axis=-1, keepdims=True)
            choices = probs.argmax(axis=-1)
            spans, current = [], None
            for (start, end), choice, token_probs in zip(offsets, choices, probs):
                if start == end:
                    continue
                label = config['id2label'][str(int(choice))]
                if token_probs[choice] < 0.5:
                    label = 'O'
                if label.startswith('B-'):
                    if current:
                        spans.append(current)
                    current = {'start': int(start), 'end': int(end), 'label': label[2:]}
                elif label.startswith('I-'):
                    if current and current['label'] == label[2:]:
                        current['end'] = int(end)
                    else:
                        if current:
                            spans.append(current)
                        current = {'start': int(start), 'end': int(end), 'label': label[2:]}
                else:
                    if current:
                        spans.append(current)
                    current = None
            if current:
                spans.append(current)
            # Native Nym also merges contiguous same-type BIO fragments and
            # trims punctuation. Keep that boundary behavior, without its CLI
            # regex detectors and heuristic validators (a model-only probe).
            merged = []
            for span in spans:
                if merged and merged[-1]['label'] == span['label']:
                    gap = text[merged[-1]['end']:span['start']]
                    if not gap or gap.isspace():
                        merged[-1]['end'] = span['end']
                        continue
                merged.append(dict(span))
            edge = ";,:!?.\"'`|()[]{}<>="
            result = []
            for span in merged:
                first, last = span['start'], span['end']
                while first < last and (text[first].isspace() or text[first] in edge):
                    first += 1
                while last > first and (text[last-1].isspace() or text[last-1] in edge):
                    last -= 1
                if first < last:
                    result.append({**span, 'start': first, 'end': last})
            return result
        return detect, {'backend': 'ONNX Runtime CPU', 'weights': 'v3 compact int8 folder (mixed weight precision)',
                        'decoding': 'BIO argmax; token confidence >=0.5; native-style fragment merge and punctuation trim; no CLI regex/validators',
                        'reference_commit': '7806040e61e3bf584af396e67fa1d45f15af039c'}

    import torch
    torch.set_num_threads(THREADS)
    torch.set_num_interop_threads(1)
    if name == 'llaim':
        from transformers import AutoModelForTokenClassification
        directory = ROOT/'models'/'llaim'
        tokenizer = AutoTokenizer.from_pretrained(directory, local_files_only=True)
        model = AutoModelForTokenClassification.from_pretrained(directory, local_files_only=True).eval()
        spec = importlib.util.spec_from_file_location('llaim_reference', directory/'llaim_ner.py')
        reference = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reference)

        def detect(text):
            for _, chunk in reference._chunks(text):
                if len(tokenizer(chunk)['input_ids']) > 384:
                    raise ValueError('Reference LLAIM decoder would truncate a probe; explicit chunking is required.')
            return reference.extract(text, tokenizer, model, postprocess_boundaries=True)
        return detect, {'backend': 'PyTorch CPU float32', 'weights': 'v2.3',
                        'decoding': 'Pinned author reference greedy BIO + boundary postprocessing; no added regex'}

    if name == 'metrika':
        from gliner2 import AutoExtractor
        model = AutoExtractor.from_pretrained(str(ROOT/'models'/'metrika')).to('cpu').eval()
        labels = ['ru_pii_person', 'ru_pii_location', 'ru_pii_date',
                  'ru_pii_phone', 'ru_pii_email', 'ru_pii']

        def detect(text):
            with torch.inference_mode():
                data = model.extract_entities(text, labels, threshold=0.5,
                                              include_confidence=True, include_spans=True)
            return [{'start': span['start'], 'end': span['end'], 'label': label,
                     'confidence': float(span.get('confidence', span.get('score', 0.0)))}
                    for label, spans in data['entities'].items() for span in spans]
        return detect, {'backend': 'PyTorch CPU float32', 'weights': 'GLiNER2.5 RU pinned revision',
                        'decoding': 'Author labels; threshold=0.5; union of specific and generic ru_pii spans'}
    raise ValueError(name)


def aggregate(rows):
    keys = ['gold_entities', 'fully_hidden', 'partially_hidden', 'missed', 'gold_characters',
            'masked_characters', 'correct_characters', 'extra_characters', 'false_spans']
    totals = {key: sum(row['score'][key] for row in rows) for key in keys}
    totals['character_recall'] = totals['correct_characters']/max(1, totals['gold_characters'])
    totals['character_precision'] = totals['correct_characters']/max(1, totals['masked_characters'])
    totals['full_entity_coverage'] = totals['fully_hidden']/max(1, totals['gold_entities'])
    negatives = [row for row in rows if not row['gold']]
    totals['negative_examples'] = len(negatives)
    totals['negative_examples_changed'] = sum(bool(row['spans']) for row in negatives)
    totals['inference_seconds'] = sum(row['inference_seconds'] for row in rows)
    return totals


def export_transcript(row, destination):
    segments, cursor = [], 0
    mapping = {}
    masked_text(row['text'], row['spans'], mapping)
    for original in row['segments']:
        start, end = cursor, cursor + len(original['text'])
        overlaps = [{'start': max(s['start'], start)-start, 'end': min(s['end'], end)-start, 'label': s['label'],
                     'replacement': mapping[(s['label'], ' '.join(row['text'][s['start']:s['end']].casefold().split()))]}
                    for s in row['spans'] if s['start'] < end and s['end'] > start]
        segments.append({**original, 'text': masked_text(original['text'], overlaps)})
        cursor = end + 1
    def stamp(value):
        ms = round(value*1000)
        sec, millis = divmod(ms, 1000)
        minute, second = divmod(sec, 60)
        hour, minute = divmod(minute, 60)
        return f'{hour:02}:{minute:02}:{second:02}.{millis:03}'
    text = '\n'.join(f'[{stamp(s["start"])} --> {stamp(s["end"])}] {s["text"]}' for s in segments)+'\n'
    (destination/'transcript.anonymized.txt').write_text(text, encoding='utf-8-sig')
    (destination/'transcript.anonymized.json').write_text(json.dumps({'segments': segments}, ensure_ascii=False, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('model', choices=['metrika', 'nym', 'llaim', 'verify'])
    args = parser.parse_args()
    configure()
    verify_scoring()
    corpus, corpus_hash = load_corpus()
    if args.model == 'verify':
        print('Scoring and frozen corpus checks passed.')
        return
    import psutil
    process, stop = psutil.Process(), threading.Event()
    peak = [process.memory_info().rss]
    def monitor():
        while not stop.wait(0.1):
            peak[0] = max(peak[0], process.memory_info().rss)
    monitor_thread = threading.Thread(target=monitor, daemon=True)
    monitor_thread.start()
    started = time.perf_counter()
    detector, configuration = load_detector(args.model)
    load_seconds = time.perf_counter()-started
    print(f'{args.model}: loaded in {load_seconds:.2f}s', flush=True)
    warmup_start = time.perf_counter()
    detector('Техническая проверка загрузки модели, персональных данных здесь нет.')
    warmup_seconds = time.perf_counter()-warmup_start
    rows = []
    for case in corpus['cases']:
        start = time.perf_counter()
        raw_spans = detector(case['text'])
        elapsed = time.perf_counter()-start
        spans = canonical_spans(case['text'], raw_spans)
        row = {**case, 'raw_spans': raw_spans, 'spans': spans,
               'masked': masked_text(case['text'], spans), 'inference_seconds': elapsed,
               'score': score_case(case['text'], case['gold'], spans)}
        rows.append(row)
        print(f'{args.model}: {case["id"]} {elapsed:.3f}s; {len(spans)} spans', flush=True)
    actual = next(row for row in rows if row['id'] == 'actual_transcript')
    repeat_times = []
    for _ in range(3):
        start = time.perf_counter()
        prediction = canonical_spans(actual['text'], detector(actual['text']))
        repeat_times.append(time.perf_counter()-start)
        assert prediction == actual['spans'], 'Nondeterministic predictions on the actual transcript'
    stop.set()
    monitor_thread.join()
    selection = json.loads((ROOT/'reports'/'model-selection.json').read_text())
    report = {'model': args.model, 'model_source': selection[args.model], 'corpus_sha256': corpus_hash,
              'harness_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'created_at': datetime.now().astimezone().isoformat(), 'device': 'CPU', 'threads': THREADS,
              'configuration': configuration, 'policy': corpus['policy'],
              'excluded_raw_labels': sorted(EXCLUDED), 'load_seconds': load_seconds,
              'warmup_seconds': warmup_seconds, 'process_peak_rss_bytes': peak[0],
              'transcript_repeat_seconds': repeat_times,
              'transcript_median_seconds': statistics.median(repeat_times),
              'summary': aggregate(rows), 'groups': {g: aggregate([r for r in rows if r['group'] == g])
                                                    for g in ['core', 'challenge', 'negative', 'actual']},
              'cases': rows}
    destination = ROOT/'results'/args.model
    destination.mkdir(parents=True, exist_ok=True)
    if (destination/'benchmark.json').exists():
        raise RuntimeError('Refusing to overwrite an existing experiment result.')
    (destination/'benchmark.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    export_transcript(actual, destination)
    print(json.dumps({'model': args.model, 'summary': report['summary'], 'peak_rss': peak[0]}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
