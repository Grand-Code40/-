"""Real-Metrika boundary checks; synthetic originals live only in RAM."""
import argparse
from pathlib import Path
import sys
import time
import json
import re
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from live_workers import LiveWorkers
from pipeline import Settings
from coach_types import RawSegment


def main():
    p=argparse.ArgumentParser();p.add_argument('--temp',type=Path,required=True);args=p.parse_args()
    workers=LiveWorkers(Settings(),'privacy-probe',args.temp/'privacy-probe',capture=False,modes=('privacy',))
    safe=[]
    try:
        workers.start(lambda e:safe.append(e['segment']) if e['stage']=='safe_segment' else None)
        deadline=time.monotonic()+120
        while 'privacy' not in workers.ready and time.monotonic()<deadline:time.sleep(.1)
        if 'privacy' not in workers.ready:raise RuntimeError('Privacy warmup timeout')
        workers.submit_privacy(RawSegment('privacy-probe','held-first','mic',0,1000,'Телефон +7 999'))
        time.sleep(8)  # Beyond the worker's six-second idle flush.
        idle_partial_emitted=any(s['segment_id']=='held-first' for s in safe)
        workers.submit_privacy(RawSegment('privacy-probe','held-second','mic',1000,2000,'123 45 67. Спасибо.'))
        parts=['Меня зовут Иван','Петров. Телефон +7 999','123 45 67. Почта ivan.petrov@','example.com. Иван Петров проверяет систему SCADA.']
        for i,text in enumerate(parts):workers.submit_privacy(RawSegment('privacy-probe',str(i),'unknown',i*1000,(i+1)*1000,text))
        workers.submit_privacy(RawSegment('privacy-probe','final-email','loopback',0,1000,'Почта unfinished@exa'))
        workers.finish_input()
        if not workers.stopped.wait(120):raise RuntimeError('Privacy timeout')
        output=' '.join(s['text'] for s in safe)
        forbidden=['Иван','Петров','999','123 45 67','ivan.petrov','example.com','unfinished@exa']
        stable_labels=not bool(re.search(r'\[[^\]]*\[',output))
        report=dict(passed=not idle_partial_emitted and stable_labels and all(x not in output for x in forbidden) and 'SCADA' in output,
            stable_labels=stable_labels,
            idle_partial_emitted=idle_partial_emitted,safe_segments=len(safe),safe_text=output)
        (args.temp/'real-privacy-check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=True))
        if not report['passed']:raise SystemExit(1)
    finally:workers.close()


if __name__=='__main__':main()
