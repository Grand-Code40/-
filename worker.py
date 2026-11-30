"""One isolated process per model stage. Called by pipeline.py, never by a server."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

from runtime_paths import DIARIZATION_HOME

def emit(**event):
    print('@@' + json.dumps(event, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', choices=['transcribe', 'anonymize'])
    parser.add_argument('job', type=Path)
    args = parser.parse_args()
    job = args.job.resolve()
    request = json.loads((job/'request.json').read_text(encoding='utf-8'))
    from transcribe import configure_environment, Recognizer, transcribe_file, write_outputs
    home = Path(request['home'])
    # Keep decoded audio and every unredacted intermediate inside this job.
    # The parent removes the entire job even if this process is cancelled.
    configure_environment(job)
    os.environ.update(TRANSFORMERS_OFFLINE='1', TOKENIZERS_PARALLELISM='false',
                      TORCH_HOME=str(home/'cache'/'torch'))
    if args.stage == 'transcribe':
        asr_home = Path(request['asr_home'])
        from gigaam_asr import prepare_runtime
        prepare_runtime(asr_home)
        speakers = bool(request.get('speakers', False))
        language = request.get('language', 'ru')
        diarization_home = Path(request.get('diarization_home', DIARIZATION_HOME))
        class ReportingRecognizer(Recognizer):
            def load(self, force_cpu=False):
                emit(stage='asr_loading')
                super().load(force_cpu)
        recognizer = ReportingRecognizer(asr_home/'models'/'gigaam',
                                          'CPU', job/'temp'/'recognizer',
                                          word_timestamps=speakers)
        select_recognizer = None
        if language != 'ru':
            import whisper_asr
            english_home = Path(request['english_home'])
            english = whisper_asr.Recognizer(english_home, word_timestamps=speakers,
                                             fast=request.get('source_kind') == 'youtube')
            if language == 'en':
                recognizer = english
            else:
                def select_recognizer(audio):
                    if audio is None:
                        return 'und', recognizer
                    emit(stage='language_detection')
                    detected = whisper_asr.detect_language(audio, english_home, english)
                    emit(stage=f'language_{detected}')
                    return detected, english if detected == 'en' else recognizer
        settings = SimpleNamespace(home=job, output_dir=job/'raw', start=request['start'],
                                   duration=request['duration'], audio_track=0, language=language,
                                   speakers=speakers, diarization_home=diarization_home, emit=emit,
                                   vad_enabled=bool(request.get('vad_enabled',False)),
                                   vad_model_path=asr_home/'models/silero-vad/silero_vad_openvino_16k.onnx',
                                   text_timestamps=bool(request.get('text_timestamps',True)))
        emit(stage='decoding')
        folder = transcribe_file(Path(request['source']), settings, recognizer, select_recognizer=select_recognizer)
        (job/'recognition-result.json').write_text(json.dumps({'file': str(folder/'transcript.json')}), encoding='utf-8')
    else:
        from privacy import Metrika
        reference = json.loads((job/'recognition-result.json').read_text(encoding='utf-8'))
        raw_path = Path(reference['file']).resolve()
        if not raw_path.is_relative_to(job):
            raise ValueError('Некорректный путь временной расшифровки.')
        original = json.loads(raw_path.read_text(encoding='utf-8'))
        language = original['language']
        privacy_path = Path(request['pii_home'])/'models/metrika'
        privacy_model = 'metrika-labs/ru-pii-ner-gliner2.5'
        privacy_revision = '7a410193d83373e61d029944aac77ae47ffb5d9a'
        if language == 'en':
            from whisper_asr import PRIVACY_ID, PRIVACY_REVISION
            privacy_path = Path(request['english_home'])/'models/pii'
            privacy_model, privacy_revision = PRIVACY_ID, PRIVACY_REVISION
        started = time.perf_counter()
        if any(s['text'].strip() for s in original['segments']):
            detector = Metrika(privacy_path, emit, language=language)
            segments, count = detector.anonymize(original['segments'])
            load = detector.load_seconds
        else:
            segments, count, load = [], 0, 0.0
        metadata = {key: original[key] for key in ('language', 'start_seconds', 'audio_seconds', 'timestamps_relative_to')}
        metadata.update(status='complete', anonymized=True, privacy_model=privacy_model,
                        source_kind=request.get('source_kind','file'),
                        text_timestamps=bool(request.get('text_timestamps',True)),
                        speakers=bool(request.get('speakers', False)),
                        privacy_revision=privacy_revision, replacements=count,
                        transcription_seconds=original['total_seconds'],
                        privacy_seconds=round(time.perf_counter()-started, 3), privacy_load_seconds=round(load, 3))
        for key in ('model', 'model_revision', 'device', 'decode_seconds', 'model_load_seconds', 'recognition_seconds', 'diarization_seconds',
                    'diarization_model', 'diarization_device', 'diarization_preset', 'word_count',
                    'speaker_count', 'unassigned_segments', 'vad_enabled', 'vad_seconds',
                    'speech_audio_seconds','speech_intervals'):
            if key in original:
                metadata[key] = original[key]
        emit(stage='saving')
        final = job/'final'
        final.mkdir()
        write_outputs(final, segments, metadata)
        emit(stage='saved', replacements=count)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        emit(stage='error', message=str(error))
        raise SystemExit(1)
