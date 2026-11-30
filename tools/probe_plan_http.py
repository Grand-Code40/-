"""Bounded check of the documented subscription HTTP route using our own login.

Never reads the desktop app's auth, never copies credentials, never uses API keys.
Only status codes, catalog slugs and synthetic inference usage are persisted.
"""
import json
from pathlib import Path
import sys
import time
import urllib.request
import urllib.error
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pipeline import HOME
from coach_budget import shared_budget


def main():
    root=Path(sys.argv[1]);root.mkdir(parents=True,exist_ok=True)
    own=HOME/'coaching/transport/codex-home/auth.json'
    access=json.loads(own.read_text(encoding='utf-8'))['tokens']['access_token']
    report=dict(route='https://api.openai.com/v1',oauth_only=True)
    headers={'Authorization':'Bearer '+access,'Content-Type':'application/json'}
    budget=shared_budget(HOME/'coaching/usage.json');reserved=False
    try:
        request=urllib.request.Request('https://api.openai.com/v1/models',headers=headers)
        with urllib.request.urlopen(request,timeout=20) as response:
            catalog=json.load(response)
            report['models_http']=response.status
            report['models']=[x.get('slug',x.get('id')) for x in catalog.get('models',catalog.get('data',[]))]
        if 'gpt-5.6-luna' not in report['models']:
            report['ok']=False;return
        while not budget.reserve('coach',100):time.sleep(.2)
        reserved=True;started=time.monotonic()
        body=dict(model='gpt-5.6-luna',store=False,stream=True,input=[dict(role='user',content='Ответь только JSON: {"ok":true}.')])
        request=urllib.request.Request('https://api.openai.com/v1/responses',data=json.dumps(body).encode(),headers=headers)
        with urllib.request.urlopen(request,timeout=25) as response:
            report['inference_http']=response.status
            for line in response:
                if not line.startswith(b'data: '):continue
                payload=line[6:].strip()
                if payload==b'[DONE]':break
                event=json.loads(payload)
                if event.get('type')=='response.completed':
                    report.update(ok=True,seconds=time.monotonic()-started,usage=event['response'].get('usage',{}))
                elif event.get('type') in ('response.failed','error'):
                    report.update(ok=False,error_code=event.get('error',{}).get('code'))
    except urllib.error.HTTPError as error:
        report.update(ok=False,http=error.code)
        try:
            code=json.loads(error.read()).get('error',{}).get('code')
            if isinstance(code,str) and code.replace('_','').isalnum():report['error_code']=code[:100]
        except (ValueError,AttributeError):pass
    except Exception as error:report.update(ok=False,error_type=type(error).__name__)
    finally:
        if reserved:
            usage=report.get('usage',{})
            budget.record_usage(usage.get('input_tokens'),usage.get('output_tokens'),estimate=100)
        (root/'plan-http-probe.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps(report))


if __name__=='__main__':main()
