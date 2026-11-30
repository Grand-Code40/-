"""Measure cold-process imports and model load using production worker settings."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from transcribe import configure_environment
from privacy import Metrika

ROOT = Path(r'D:\DrawingAI_runs\transcriber-app-2026-11-01')
MODEL = Path(r'D:\DrawingAI_runs\pii-comparison-2026-11-01\models\metrika')


def main():
    phases = {}
    began = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='startup-check-', dir=ROOT/'temp') as scratch:
        configure_environment(Path(scratch))
        expected = str(ROOT/'cache'/'python')
        assert sys.pycache_prefix == expected, (sys.pycache_prefix, expected)
        def finish(name, started):
            phases[name] = round(time.perf_counter() - started, 3)
            print(json.dumps({name: phases[name]}), flush=True)
        installed = Path(sys.prefix)/'Lib'/'site-packages'
        before = {}
        for module in ('torch', 'gliner2', 'transformers'):
            cached = Path(importlib.util.cache_from_source(str(installed/module/'__init__.py')))
            before[module] = {'path': str(cached), 'exists_before': cached.is_file()}
        started = time.perf_counter()
        import torch
        finish('import_torch_seconds', started)
        started = time.perf_counter()
        from gliner2 import AutoExtractor
        finish('import_gliner2_seconds', started)
        started = time.perf_counter()
        from transformers.initialization import no_init_weights
        finish('import_no_init_seconds', started)
        started = time.perf_counter()
        detector = Metrika(MODEL)
        finish('production_model_seconds', started)
        started = time.perf_counter()
        masked, count = detector.anonymize([
            {'start': 0, 'end': 5, 'text': 'Меня зовут Иван Петров, телефон +7 (999) 123-45-67.', 'speaker': 1},
            {'start': 5, 'end': 10, 'text': 'Моя почта ivan.petrov@example.com.', 'speaker': None}])
        finish('synthetic_inference_seconds', started)
        serialized = json.dumps(masked, ensure_ascii=False)
        assert all(value not in serialized for value in ('Иван', 'Петров', '123-45-67', 'ivan.petrov@example.com'))
        assert [s['speaker'] for s in masked] == [1, None]
        report = dict(status='passed', **phases, pycache_prefix=sys.pycache_prefix,
                      bytecode_writing=not sys.dont_write_bytecode, module_cache=before,
                      replacements=count, all_seconds=round(time.perf_counter()-began, 3))
    report['scratch_removed'] = not Path(scratch).exists()
    (ROOT/'reports'/'privacy-startup-phases.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
