"""Actual WASAPI -> persistent ASR -> privacy while owned OBS is recording."""
import argparse
import json
from pathlib import Path
import sys
import time
import wave
import winsound
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pipeline import Settings
from live_workers import LiveWorkers
from coach_types import RawSegment
from recorder import Recorder


def main():
    p=argparse.ArgumentParser();p.add_argument('--temp',type=Path,required=True);p.add_argument('--audio',type=Path,required=True);args=p.parse_args()
    args.temp.mkdir(parents=True,exist_ok=True)
    safe=[];health=[];started=time.monotonic();recording=Recorder(media_source=args.audio)
    recording.directory=args.temp/'recordings';recording.state_path=args.temp/'recorder-session.json'
    workers=LiveWorkers(Settings(),'capture-probe',args.temp/'workers',capture=True)
    def emit(event):
        if event['stage']=='raw_segment':workers.submit_privacy(RawSegment(**event['segment']))
        elif event['stage']=='safe_segment':safe.append(dict(segment=event['segment'],seconds=time.monotonic()-started))
        else:health.append({k:event[k] for k in ('stage','health','kind','seconds') if k in event})
    try:
        path=recording.start();workers.start(emit)
        deadline=time.monotonic()+120
        while len(workers.ready)<2 and time.monotonic()<deadline:time.sleep(.1)
        if len(workers.ready)<2:raise RuntimeError('Capture/model warmup timeout')
        with wave.open(str(args.audio)) as source:duration=source.getnframes()/source.getframerate()
        winsound.PlaySound(str(args.audio),winsound.SND_FILENAME|winsound.SND_ASYNC)
        time.sleep(duration+12)
        before_stop=len(safe);obs_active=recording.status()['active']
        recording.stop();recording.close()
        workers.finish_input()
        if not workers.stopped.wait(45):raise RuntimeError('Capture drain timeout')
        report=dict(passed=before_stop>0 and obs_active,safe_before_mkv_closed=before_stop,
            safe_segments=len(safe),elapsed_s=time.monotonic()-started,health=health,
            recording_bytes=path.stat().st_size,safe_text=[x['segment']['text'] for x in safe])
        (args.temp/'live-capture.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=True))
    finally:
        winsound.PlaySound(None,0);recording.close();workers.close()


if __name__=='__main__':main()
