"""One-minute real-media verification; retain only anonymized outputs and metrics."""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import HOME, run_pipeline


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('--start', type=float, default=300.0)
    args = parser.parse_args()
    before = set((HOME / 'temp').glob('job-*'))
    began = time.perf_counter()
    events = []
    def report_progress(event):
        safe = {key: event[key] for key in ('stage', 'current', 'total', 'replacements') if key in event}
        safe['elapsed_seconds'] = round(time.perf_counter() - began, 3)
        events.append(safe)
        print(json.dumps(safe, ensure_ascii=False), flush=True)
    folder = run_pipeline(args.source, start=args.start, duration=60, speakers=True,
                          text_timestamps=False, emit=report_progress)
    elapsed = time.perf_counter() - began
    payload = json.loads((folder / 'transcript.json').read_text(encoding='utf-8'))
    text = (folder / 'transcript.txt').read_text(encoding='utf-8-sig')
    srt = (folder / 'transcript.srt').read_text(encoding='utf-8-sig')
    assert payload['status'] == 'complete' and payload['anonymized'] is True
    assert payload['speakers'] is True and payload['text_timestamps'] is False
    assert payload['audio_seconds'] == 60 and payload['word_count'] > 0
    assert all(key not in payload for key in ('source', 'private', 'words', 'speaker_turns'))
    assert all(set(segment) == {'start', 'end', 'text', 'speaker'} for segment in payload['segments'])
    assert all(segment['speaker'] is None or type(segment['speaker']) is int and 1 <= segment['speaker'] <= 8
               for segment in payload['segments'])
    assert all(args.start <= segment['start'] < segment['end'] <= args.start + 60 for segment in payload['segments'])
    assert 'Спикер ' in text and 'Спикер ' in srt and '-->' not in text
    assert set((HOME / 'temp').glob('job-*')) == before, 'Raw job data was not removed'
    report = {key: value for key, value in payload.items() if key != 'segments'}
    report.update(status='passed', whole_pipeline_seconds=round(elapsed, 3),
                  final_folder=str(folder), segment_count=len(payload['segments']),
                  scratch_removed=True, metadata_allowlist='passed',
                  bounded_timestamps='passed', anonymous_speaker_labels='passed',
                  word_preservation='checked in ASR before anonymization', events=events)
    (HOME / 'reports' / 'minute-dialogue-pipeline.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key != 'events'},
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
