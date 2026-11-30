"""Replay only a known synthetic three-fragment case, never user recordings."""
import argparse
import json
from pathlib import Path
import sys
import threading
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from coach_backend import CoachBackend
from coach_budget import shared_budget
from coach_context import build_request
from coach_knowledge import KnowledgeStore
from coach_state import CoachState
from coach_types import CoachConfig,SafeSegment,RequestKey
from pipeline import HOME


def main():
    p=argparse.ArgumentParser();p.add_argument('--temp',type=Path,required=True);args=p.parse_args()
    state=CoachState('synthetic');cancel=threading.Event();backend=CoachBackend()
    texts=['Вчера вручную переносили теги в систему СКАД.','Потратили три часа.','Потом нашли ошибку и переделывали ещё час.']
    segments=[SafeSegment('synthetic',f'unknown-{i+1}','unknown',i*4000,i*4000+3000,text,1) for i,text in enumerate(texts)]
    state.add_segments(segments);key=RequestKey('synthetic','probe',1,0)
    rules=KnowledgeStore(HOME/'coaching/library').retrieve('mom-test',texts[-1],1900)
    request=build_request(key,'coach',segments,state.snapshot(),rules,CoachConfig())
    state.register(key,request.segment_ids,{r['id'] for r in rules})
    budget=shared_budget(HOME/'coaching/usage.json')
    try:
        backend.connect(cancel)
        while not budget.reserve('coach',len(request.text)//2):time.sleep(.2)
        reply=backend.complete(request,cancel);accepted=state.apply(key,reply)
        result=dict(accepted=accepted,reply=reply,usage=backend.last_usage)
        args.temp.mkdir(parents=True,exist_ok=True)
        (args.temp/'synthetic-fragments.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(result,ensure_ascii=True))
    finally:
        u=backend.last_usage;budget.record_usage(u.get('inputTokens'),u.get('outputTokens'))
        backend.close()


if __name__=='__main__':main()
