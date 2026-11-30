"""Run production Metrika once, then inspect each public benchmark transcript."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from transcribe import configure_environment
from privacy import Metrika
from run_current import save_json
from score import compare, validate_recognition


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--recognition', type=Path, required=True)
    parser.add_argument('--model', type=Path, default=Path(r'D:\DrawingAI_runs\pii-comparison-2026-11-01\models\metrika'))
    args = parser.parse_args()
    configure_environment(args.recognition.parent)
    recognition_bytes = args.recognition.read_bytes()
    report = json.loads(recognition_bytes)
    validate_recognition(report)
    model = Metrika(args.model)
    result = {'model': 'metrika ru-pii-ner-gliner2.5', 'load_seconds': model.load_seconds,
              'recognition_sha256': hashlib.sha256(recognition_bytes).hexdigest(), 'complete': False,
              'note': 'Intentional privacy masks are not ASR errors. Compare input/output manually.', 'samples': []}
    for row in report['samples']:
        data = json.loads((Path(row['result_folder']) / 'transcript.json').read_text(encoding='utf-8'))
        started = time.perf_counter()
        segments, count = model.anonymize(data['segments'])
        text = ' '.join(s['text'] for s in segments)
        result['samples'].append({'id': row['id'], 'replacement_count': count, 'text': text,
                                  'segments': segments, 'seconds': round(time.perf_counter() - started, 3),
                                  'changes_from_asr': compare(row['aligned_text'], text)})
        save_json(args.recognition.parent / 'privacy.json', result)
        print(json.dumps({'id': row['id'], 'replacement_count': count}), flush=True)
    result['complete'] = True
    save_json(args.recognition.parent / 'privacy.json', result)


if __name__ == '__main__':
    main()
