"""Run the actual app recognition stages on fixed, public reference samples.

Use the installed ASR virtualenv. Only model lifetime is reused between files;
decoding, VAD, word alignment and Nemotron use production functions/settings.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP))
from transcribe import Recognizer, configure_environment, transcribe_file, MODEL_ID, MODEL_REVISION
from score import compare, NORMALIZATION


def save_json(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temporary, path)


class CapturingRecognizer(Recognizer):
    native = None

    def generate(self, *args, **kwargs):
        result = super().generate(*args, **kwargs)
        self.native = {
            'text': ''.join(result.texts),
            'words': [{'text': w.word, 'start': w.start_ts, 'end': w.end_ts} for w in result.words],
            'chunks': [{'text': c.text, 'start': c.start_ts, 'end': c.end_ts} for c in result.chunks],
        }
        return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--asr-home', type=Path, default=Path(r'D:\DrawingAI_runs\transcription-2026-11-01'))
    parser.add_argument('--diarization-home', type=Path, default=Path(r'D:\DrawingAI_runs\diarization-2026-11-01'))
    parser.add_argument('--no-vad', action='store_true')
    parser.add_argument('--ids', nargs='*', help='Explicit diagnostic follow-up subset, never silently alter baseline')
    options = parser.parse_args()
    options.output.mkdir(parents=True, exist_ok=True)
    configure_environment(options.output)
    manifest_bytes = options.manifest.read_bytes()
    manifest = json.loads(manifest_bytes)
    manifest_hash = hashlib.sha256(manifest_bytes).hexdigest()
    if manifest.get('complete') is not True:
        raise ValueError('Acquisition manifest is incomplete; freeze a complete subset or wait for acquisition')
    samples = manifest['samples']
    if options.ids:
        samples = [s for s in samples if s['id'] in options.ids]
        if {s['id'] for s in samples} != set(options.ids):
            raise ValueError('Requested sample ID missing')
    report_path = options.output / 'recognition.json'
    report = {'manifest': str(options.manifest), 'manifest_sha256': manifest_hash,
              'model': MODEL_ID, 'model_revision': MODEL_REVISION, 'normalization': NORMALIZATION,
              'settings': {'language': 'ru', 'speakers': True, 'vad_enabled': not options.no_vad,
                           'word_timestamps': True, 'device_request': 'auto'},
              'protocol': 'Production recognition functions; model loaded once, explicit per-clip durations. '
                          'Privacy measured separately; no speaker-accuracy score without speaker ground truth.',
              'code_sha256': {name: hashlib.sha256((APP / name).read_bytes()).hexdigest()
                              for name in ('transcribe.py', 'diarization.py', 'speech_activity.py', 'privacy.py')},
              'complete': False, 'requested_sample_ids': [s['id'] for s in samples],
              'samples': [], 'failures': []}
    save_json(report_path, report)
    recognizer = CapturingRecognizer(options.asr_home / 'models/whisper-large-v3-turbo-int8-ov', 'auto',
                                    options.diarization_home / 'cache/whisper-words', word_timestamps=True)
    wall_start = time.perf_counter()
    for index, sample in enumerate(samples, 1):
        source = Path(sample['local_audio_path'])
        if hashlib.sha256(source.read_bytes()).hexdigest() != sample['sha256']:
            raise ValueError(f'Audio hash mismatch: {sample["id"]}')
        print(f'BENCHMARK {index}/{len(samples)} {sample["id"]}', flush=True)
        recognizer.native = None
        args = SimpleNamespace(home=options.output, output_dir=options.output / 'results',
                               start=0., duration=None, audio_track=0, language='ru', speakers=True,
                               diarization_home=options.diarization_home, vad_enabled=not options.no_vad,
                               vad_model_path=options.asr_home / 'models/silero-vad/silero_vad_openvino_16k.onnx',
                               text_timestamps=True, emit=lambda **event: None)
        start = time.perf_counter()
        try:
            folder = transcribe_file(source, args, recognizer)
            data = json.loads((folder / 'transcript.json').read_text(encoding='utf-8'))
            aligned_text = ' '.join(s['text'] for s in data['segments'])
            native = recognizer.native or {'text': '', 'words': [], 'chunks': []}
            save_json(folder / 'native.json', native)
            row = {**sample, 'result_folder': str(folder),
                   'native_text': native['text'], 'aligned_text': aligned_text,
                   'native_score': compare(sample['reference'], native['text']),
                   'aligned_score': compare(sample['reference'], aligned_text),
                   'native_vs_aligned': compare(native['text'], aligned_text),
                   'metadata': {k: v for k, v in data.items() if k != 'segments'},
                   'wall_seconds': round(time.perf_counter() - start, 3)}
            report['samples'].append(row)
            print(json.dumps({'sample': sample['id'], 'wer': row['aligned_score']['wer'],
                              'cer': row['aligned_score']['cer'],
                              'alignment_word_errors': row['native_vs_aligned']['word_errors'],
                              'wall_seconds': row['wall_seconds']}, ensure_ascii=False), flush=True)
        except Exception as error:
            report['failures'].append({'id': sample['id'], 'type': type(error).__name__, 'message': str(error)})
            print(f'FAILED {sample["id"]}: {error}', flush=True)
        report['total_wall_seconds'] = round(time.perf_counter() - wall_start, 3)
        save_json(report_path, report)
    report['complete'] = True
    save_json(report_path, report)
    if report['failures']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
