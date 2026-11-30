"""Let the official app-server own a separate browser login for the assistant."""
from pathlib import Path
import sys
import threading
import time
import argparse
import webbrowser
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from coach_backend import CoachBackend,AuthRequired

parser=argparse.ArgumentParser();parser.add_argument('--open-browser',action='store_true');args=parser.parse_args()
backend=CoachBackend();cancel=threading.Event()
try:
    try:backend.connect(cancel);print('ALREADY_CONNECTED',flush=True)
    except AuthRequired:
        result=backend.login(cancel)
        print('LOGIN_URL '+result['authUrl'],flush=True)
        if args.open_browser:webbrowser.open(result['authUrl'])
        deadline=time.monotonic()+1200
        while time.monotonic()<deadline:
            time.sleep(3)
            account=backend._rpc('account/read',dict(refreshToken=False),cancel).get('account')
            if account and account.get('type')=='chatgpt':
                print('CONNECTED',flush=True);break
finally:backend.close()
