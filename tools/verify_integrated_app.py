"""One synthetic real-Metrika check of a chosen anonymization worker."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

ROOT=Path(r'D:\DrawingAI_runs\transcriber-app-2026-11-01')
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--app-dir',type=Path,default=ROOT/'app')
    args=parser.parse_args()
    app=args.app_dir.resolve()
    sys.path.insert(0,str(app))
    from pipeline import run_stage
    events=[]
    neutral=' Мы обсуждаем рабочие задачи и дальнейшие планы.'*70
    segments=[{'start':0.0,'end':5.0,'text':'Меня зовут Иван','private':'do not export','speaker':1},
              {'start':5.0,'end':10.0,'text':'Петров, телефон +7 (999) 123-45-67.','speaker':1},
              {'start':10.0,'end':30.0,'text':'Моя почта ivan.petrov@example.com.'+neutral,'speaker':2}]
    document={'status':'complete','source':'C:\\private\\unredacted-name.mp4',
              'language':'ru','start_seconds':0.0,'audio_seconds':30.0,
              'timestamps_relative_to':'original source','total_seconds':0.0,
              'private_note':'do not export','segments':segments}
    env=os.environ.copy()
    env.pop('PYTHONDONTWRITEBYTECODE',None)
    env.update(PYTHONUTF8='1',PYTHONPYCACHEPREFIX=str(ROOT/'cache'/'python'),HF_HUB_OFFLINE='1',
               TRANSFORMERS_OFFLINE='1',TEMP=str(ROOT/'temp'),TMP=str(ROOT/'temp'))
    start=time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='privacy-check-',dir=ROOT/'temp') as scratch:
        job=Path(scratch)
        raw=job/'raw.json'
        raw.write_text(json.dumps(document,ensure_ascii=False),encoding='utf-8')
        (job/'request.json').write_text(json.dumps({'home':str(ROOT),'pii_home':r'D:\DrawingAI_runs\pii-comparison-2026-11-01','text_timestamps':False,'speakers':True}),encoding='utf-8')
        (job/'recognition-result.json').write_text(json.dumps({'file':str(raw)}),encoding='utf-8')
        run_stage([r'D:\DrawingAI_runs\pii-comparison-2026-11-01\.venv\Scripts\python.exe',str(app/'worker.py'),'anonymize',str(job)],env,threading.Event(),events.append)
        payload=json.loads((job/'final/transcript.json').read_text(encoding='utf-8'))
        text=(job/'final/transcript.txt').read_text(encoding='utf-8-sig')
        for value in ('Иван','Петров','123-45-67','ivan.petrov@example.com','do not export','unredacted-name.mp4'):
            assert value not in text and value not in json.dumps(payload,ensure_ascii=False),value
        assert payload['status']=='complete' and payload['anonymized'] is True
        assert 'source' not in payload and 'private_note' not in payload
        assert payload['replacements']>=3
        assert payload['text_timestamps'] is False and '-->' not in text
        assert '\n\n' in text
        assert [(s['start'],s['end']) for s in payload['segments']]==[(s['start'],s['end']) for s in segments]
        assert all(set(s)=={'start','end','text','speaker'} for s in payload['segments'])
        assert [s['speaker'] for s in payload['segments']]==[1,1,2]
        assert 'Спикер 1:' in text and 'Спикер 2:' in text
        windows=max(e.get('total',0) for e in events)
        assert windows>=2
        result={'status':'passed','replacements':payload['replacements'],'windows':windows,
                'seconds':round(time.perf_counter()-start,2),'metadata_allowlist':'passed',
                'cross_segment_name':'passed','plain_text_paragraphs':'passed',
                'anonymous_speakers':'passed',
                'privacy_seconds':payload['privacy_seconds'],'privacy_load_seconds':payload['privacy_load_seconds'],
                'sanitized_example':payload['segments'][:2]}
    assert not job.exists()
    result['scratch_removed']=True
    (ROOT/'reports/privacy-check.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
