"""Replay recorded real model questions through the display filter; no inference."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from coach_context import HintPolicy


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--sessions',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    paths=list(args.sessions.glob('*/snapshot.json'));assert len(paths)==1
    snapshot=json.loads(paths[0].read_text(encoding='utf-8'));policy=HintPolicy();results=[]
    for index,hint in enumerate(snapshot['hints']):
        results.append(dict(question=hint['question'],accepted=policy.accept(hint,index*80,hint['problem_id'])))
    repeated='Как вы справились тогда и что пробовали до ручного переноса?'
    assert any(r['question']==repeated and not r['accepted'] for r in results),results
    report=dict(passed=True,source='recorded real model hints',new_inference=False,results=results)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(passed=True,questions=len(results),suppressed=sum(not r['accepted'] for r in results))))


if __name__=='__main__':main()
