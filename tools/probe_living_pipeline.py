"""Real local privacy + account model diagnostic, without UI, capture or ASR."""
import argparse
import json
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import live_coach
from coach_types import CoachConfig
from pipeline import Settings


def main():
    p=argparse.ArgumentParser();p.add_argument('--temp',type=Path,required=True);args=p.parse_args()
    args.temp.mkdir(parents=True,exist_ok=True);events=[];replies=[]
    workers=live_coach.LiveWorkers;sanitize=live_coach.LiveCoach._sanitize_reply
    def privacy_only(settings,sid,temp_root,**kwargs):return workers(settings,sid,temp_root,capture=False,modes=('privacy',))
    def filtered(self,reply):
        safe=sanitize(self,reply);replies.append(safe)
        (args.temp/'filtered-replies.json').write_text(json.dumps(replies,ensure_ascii=False,indent=2),encoding='utf-8')
        return safe
    def emit(event):
        if event['stage']=='coach_health':
            events.append({k:v for k,v in event.items() if k in ('stage','health','failure_stage','error_type','message')})
            print(json.dumps(events[-1],ensure_ascii=True),flush=True)
    live_coach.LiveWorkers=privacy_only;live_coach.LiveCoach._sanitize_reply=filtered
    coach=live_coach.LiveCoach(Settings(home=args.temp/'data'),None,emit);start=time.monotonic()
    try:
        coach.start(CoachConfig(enabled=True),'Участник — Иван Петров. Разговор про SCADA. Цель ещё не сформулирована.',capture=False)
        while time.monotonic()-start<190 and not coach.metrics:
            if coach.paused:break
            time.sleep(.1)
        result=dict(passed=bool(coach.metrics),events=events,metrics=coach.metrics,usage=coach.budget.usage(),state=coach.state.snapshot())
        (args.temp/'pipeline.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({k:v for k,v in result.items() if k!='state'},ensure_ascii=True),flush=True)
        assert result['passed']
    finally:
        coach.stop(drain=False);live_coach.LiveWorkers=workers;live_coach.LiveCoach._sanitize_reply=sanitize


if __name__=='__main__':main()
