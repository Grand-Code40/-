"""Launch the real installed executable; close only its newly created idle window."""
import argparse
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import subprocess
import time
import psutil


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--exe',type=Path,required=True)
    parser.add_argument('--temp',type=Path,required=True);args=parser.parse_args()
    if args.temp.drive.upper()!='D:':raise ValueError('Artifacts must be on D:')
    args.temp.mkdir(parents=True,exist_ok=True)
    env=os.environ.copy();env.update(TEMP=str(args.temp),TMP=str(args.temp))
    launcher=subprocess.Popen([str(args.exe)],cwd=args.exe.parent,env=env,creationflags=0x8000000)
    child=None;windows=[];user=C.windll.user32
    callback_type=C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
    user.EnumWindows.argtypes=[callback_type,W.LPARAM]
    user.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
    user.GetWindowTextW.argtypes=[W.HWND,W.LPWSTR,C.c_int]
    user.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM]
    try:
        deadline=time.monotonic()+20
        while time.monotonic()<deadline and not windows:
            for process in psutil.process_iter(['pid','ppid','cmdline']):
                if process.info['ppid']==launcher.pid and str(args.exe.parent/'app.py') in (process.info['cmdline'] or []):child=process
            if child:
                def visit(hwnd,param):
                    pid=W.DWORD();user.GetWindowThreadProcessId(hwnd,C.byref(pid))
                    if pid.value==child.pid:
                        title=C.create_unicode_buffer(256);user.GetWindowTextW(hwnd,title,256)
                        if title.value=='Транскрипция':windows.append(hwnd)
                    return True
                user.EnumWindows(callback_type(visit),0)
            time.sleep(.1)
        report=dict(passed=bool(windows),launcher_exit=launcher.wait(timeout=5),owned_window_count=len(windows),
                    no_background_jobs=bool(child and not child.children(recursive=True)))
        assert report['passed'] and report['no_background_jobs'],report
        for hwnd in windows:user.PostMessageW(hwnd,0x10,0,0)
        report['idle_close_exit']=child.wait(timeout=10)
        (args.temp/'launcher.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps(report))
    finally:
        # Never search by process name, and never touch any pre-existing app.
        if child and child.is_running():
            try:child.terminate();child.wait(timeout=5)
            except psutil.NoSuchProcess:pass


if __name__=='__main__':main()
