"""Real bounded preparation and literature calls, with the normal privacy worker."""
import argparse
import json
from pathlib import Path
import sys
import threading
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from coach_budget import shared_budget
from coach_services import service_call
from pipeline import Settings,HOME


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--temp',type=Path,required=True)
    parser.add_argument('--purposes',default='prepare,rules');args=parser.parse_args()
    args.temp.mkdir(parents=True,exist_ok=True);cancel=threading.Event();budget=shared_budget(HOME/'coaching/usage.json')
    budget.begin_session();results=[]
    pages=json.loads((HOME/'coaching/library/documents/d41c632873a9de3af0bee158/pages.json').read_text(encoding='utf-8'))
    excerpt=json.dumps([dict(page=15,text=pages[14][:3000])],ensure_ascii=False)
    for purpose,text in [('prepare','Инженерное интервью о переносе тегов SCADA. Выяснить последний случай, реальные затраты и существующие обходы.'),('rules',excerpt)]:
        if purpose not in args.purposes.split(','):continue
        while budget.next_allowed_at()>budget.clock():time.sleep(.2)
        start=time.monotonic()
        reply=service_call(Settings(),purpose,text,cancel,'gpt-5.6-luna')
        if purpose=='prepare':
            assert reply.get('role') and reply.get('goal') and 1<=len(reply['priorities'])<=3
            assert any(term in json.dumps(reply,ensure_ascii=False).casefold() for term in ('тег','scada','скад'))
        else:
            assert reply['rules'] and all(r['page_start']==r['page_end']==15 for r in reply['rules'])
        results.append(dict(purpose=purpose,seconds=time.monotonic()-start,reply=reply))
        print(json.dumps(dict(purpose=purpose,passed=True,seconds=results[-1]['seconds'])),flush=True)
    report=dict(passed=True,results=results,usage=budget.usage())
    (args.temp/'services.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(passed=True,usage=report['usage'])),flush=True)


if __name__=='__main__':main()
