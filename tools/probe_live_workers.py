"""Real warmup and multiple ASR/privacy chunks without sending anything online."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
import threading
import time
import wave
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pipeline import Settings
from live_workers import LiveWorkers
from live_audio import SpeechChunk
from coach_types import RawSegment


def main():
    p=argparse.ArgumentParser();p.add_argument('--temp',type=Path,required=True);p.add_argument('--audio',type=Path,required=True);args=p.parse_args()
    args.temp.mkdir(parents=True,exist_ok=True);events=[];safe=[];start=time.monotonic();done=threading.Event()
    workers=LiveWorkers(Settings(),'probe',args.temp/'workers',capture=False)
    def emit(e):
        if e['stage']!='raw_segment' and e['stage']!='safe_segment':print(json.dumps(e),flush=True)
        if e['stage']=='raw_segment':workers.submit_privacy(RawSegment(**e['segment']))
        elif e['stage']=='safe_segment':safe.append(e['segment'])
        else:events.append(dict(stage=e['stage'],seconds=round(time.monotonic()-start,3),kind=e.get('kind'),health=e.get('health')))
    try:
        workers.start(emit)
        with wave.open(str(args.audio)) as source:
            import audioop
            data=source.readframes(source.getnframes());channels=source.getnchannels();rate=source.getframerate()
            if source.getsampwidth()!=2:raise ValueError('PCM16 required')
        if channels==2:data=audioop.tomono(data,2,.5,.5)
        if rate!=16000:data,_=audioop.ratecv(data,2,1,rate,16000,None)
        for i in range(3):workers.submit_audio(SpeechChunk('probe',str(i),'unknown',i*20*16000,data,True))
        workers.finish_input()
        if not workers.stopped.wait(180):raise RuntimeError('Real workers timed out')
        report=dict(events=events,safe_segments=len(safe),texts=[s['text'] for s in safe],total_seconds=time.monotonic()-start)
        (args.temp/'workers-probe.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=True))
    finally:workers.close()


if __name__=='__main__':main()
