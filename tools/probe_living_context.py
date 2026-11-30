"""Real model contract probe: initial goals, owner answer, facts, new direction."""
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
from coach_types import SafeSegment,RequestKey,CoachConfig
from pipeline import HOME


def main():
    p=argparse.ArgumentParser();p.add_argument('--temp',type=Path,required=True);p.add_argument('--cases',type=int,default=4);args=p.parse_args()
    args.temp.mkdir(parents=True,exist_ok=True);backend=CoachBackend();cancel=threading.Event()
    state=CoachState('living-probe');knowledge=KnowledgeStore(HOME/'coaching/library')
    budget=shared_budget(HOME/'coaching/usage.json');budget.begin_session();results=[]
    data=[('owner',['Встреча с инженером по SCADA. Я ещё не указал, что именно хочу выяснить.']),
        ('owner',['Ответ владельца: цель — разобраться в последнем ручном переносе тегов, затратах и причинах ошибок.']),
        ('loopback',['Вчера вручную переносили теги SCADA. Потратили три часа.','Потом нашли ошибку и переделывали ещё час.']),
        ('loopback',['Нет, сам перенос нам не мешает. Другая проблема — неделю ждём согласование изменений.'])]
    try:
        backend.connect(cancel)
        for index,(source,texts) in enumerate(data[:args.cases]):
            if index==1:state.data['answered_question_ids']=[q['id'] for q in state.data['questions']]
            segments=[SafeSegment('living-probe',f'{index}-{i}',source,index*60000,index*60000+5000,text,1) for i,text in enumerate(texts)]
            state.add_segments(segments);key=RequestKey('living-probe',str(index),1,state.revision)
            rules=knowledge.retrieve('mom-test',' '.join(texts),1900)
            request=build_request(key,'coach',segments,state.snapshot(),rules,CoachConfig())
            state.register(key,request.segment_ids,set(request.rule_ids))
            while not budget.reserve('coach',len(request.text)//2):time.sleep(.2)
            start=time.monotonic()
            try:reply=backend.complete(request,cancel)
            finally:
                u=backend.last_usage;budget.record_usage(u.get('inputTokens'),u.get('outputTokens'),estimate=len(request.text)//2+600)
            accepted=state.apply(key,reply)
            result=dict(case=index,accepted=accepted,seconds=time.monotonic()-start,context_chars=request.context_chars,reply=reply,usage=backend.last_usage)
            results.append(result)
            (args.temp/'probe.json').write_text(json.dumps(dict(results=results,state=state.snapshot(),usage=budget.usage()),ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps({k:v for k,v in result.items() if k!='reply'}),flush=True)
            assert accepted,'Model contract rejected'
            assert state.snapshot()['problems'][state.data['current_problem_id']]['checkpoints']
        print(json.dumps(dict(passed=True,calls=len(results),usage=budget.usage())),flush=True)
    finally:backend.close()


if __name__=='__main__':main()
