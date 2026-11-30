"""Synthetic official login/inference probe; no credentials or request bodies logged."""
import argparse
import json
from pathlib import Path
import sys
import threading
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from coach_backend import CoachBackend
from coach_context import build_request
from coach_types import CoachConfig, RequestKey, SafeSegment
from coach_state import CoachState
from coach_budget import shared_budget
from coach_knowledge import KnowledgeStore
from pipeline import HOME


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--temp',type=Path,required=True)
    parser.add_argument('--cases',default='0,1,2,3,4')
    parser.add_argument('--model',default='gpt-5.6-luna');args=parser.parse_args()
    backend=CoachBackend(args.model)
    cancel=threading.Event();report=dict(model=args.model,transport='codex-app-server',samples=[])
    budget=shared_budget(HOME/'coaching/usage.json')
    try:
        backend.connect(cancel)
        report['catalog']=[dict(id=m.get('id'),model=m.get('model')) for m in backend.models]
        state=CoachState('synthetic');knowledge=KnowledgeStore(HOME/'coaching/library')
        selected={int(i) for i in args.cases.split(',')}
        for index,text in enumerate(['Вчера вручную переносили теги SCADA, потратили три часа.',
                'Было бы здорово иметь ИИ, мы бы купили.', 'Нет, это нам не мешает.',
                'Я сказал три часа, но проверил: в последний раз потратили десять минут.',
                'Другая проблема: согласование изменений занимает неделю. Вчера снова задержали проект.']):
            if index not in selected:continue
            previous_problem=state.snapshot()['current_problem_id']
            s=SafeSegment('synthetic',str(index),'unknown',index*60000,index*60000+5000,text,1)
            state.add_segments([s]);key=RequestKey('synthetic',str(index),1,state.revision)
            rules=knowledge.retrieve('mom-test',text,1500)
            request=build_request(key,'coach',[s],state.snapshot(),rules,CoachConfig())
            state.register(key,request.segment_ids,{r['id'] for r in rules});start=time.monotonic()
            while not budget.reserve('coach',len(request.text)//2):time.sleep(.2)
            start=time.monotonic()
            try:reply=backend.complete(request,cancel)
            finally:
                u=backend.last_usage
                budget.record_usage(u.get('inputTokens'),u.get('outputTokens'),estimate=len(request.text)//2+600)
            accepted=state.apply(key,reply)
            snapshot=state.snapshot();pid=snapshot['current_problem_id'];statuses={k:v['status'] for k,v in snapshot['problems'][pid]['items'].items()}
            changes=reply.get('checklist_changes',[])
            quality={0:statuses['cost']=='evidence' and statuses['workaround']!='evidence',
                1:not any(c.get('status')=='evidence' for c in changes),
                2:statuses['importance']=='evidence' and any('не мешает' in c.get('quote','') for c in changes),
                3:statuses['cost']=='evidence' and any('десять минут' in c.get('quote','') for c in changes),
                4:pid!=previous_problem and previous_problem in snapshot['problems'] and statuses['frequency']!='evidence'}[index]
            report['samples'].append(dict(case=index,seconds=round(time.monotonic()-start,3),accepted=accepted,quality=quality,
                reply_chars=len(json.dumps(reply,ensure_ascii=False)),usage=backend.last_usage,
                changes=changes,summary=reply.get('summary'),reply=reply))
            (args.temp/'backend-probe-progress.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps(dict(case=index,accepted=accepted,quality=quality,seconds=report['samples'][-1]['seconds'],usage=backend.last_usage)),flush=True)
        report['ok']=all(x['accepted'] and x['quality'] for x in report['samples'])
        report['usage']=budget.usage()
    except Exception as error:
        report.update(ok=False,error_type=type(error).__name__,error=str(error),diagnostics=backend.diagnostics)
        if backend.process and backend.process.poll() is None and backend.phase!='initialize':
            try:
                effective=backend._rpc('config/read',dict(includeLayers=False),cancel)['config']
                report['tool_config']={key:effective.get('features',{}).get(key) for key in ('shell_tool','view_image','multi_agent','apps','hooks')}
                report['plugins_default']=effective.get('plugins',{}).get('_default',{}).get('enabled')
            except Exception:pass
        if backend.phase=='initialize':print('STARTUP',getattr(backend,'startup_errors',[]))
    finally:
        backend.close();args.temp.mkdir(parents=True,exist_ok=True)
        (args.temp/'backend-probe.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=True))


if __name__=='__main__':main()
