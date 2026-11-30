"""Render owned real Tk windows; never start capture or touch a user's window."""
import argparse
import ctypes
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import tkinter as tk
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app


def main():
    p=argparse.ArgumentParser();p.add_argument('--temp',type=Path,required=True);p.add_argument('--snapshot',type=Path);args=p.parse_args()
    args.temp.mkdir(parents=True,exist_ok=True);app.HOME=args.temp/'data'
    ctypes.windll.shcore.SetProcessDpiAwareness(1);app.load_private_fonts()
    from PIL import ImageGrab
    root=tk.Tk();root.attributes('-topmost',True)
    ui=app.App(root,SimpleNamespace(file=None,preview=False,start='00:05:00',autorun=False,exit_after_run=False,status_file=None,no_open=True))
    root.geometry('+30+30');checks=[]
    def capture(window,name):
        window.lift();root.update();time.sleep(.4);root.update()
        x,y=window.winfo_rootx(),window.winfo_rooty();w,h=window.winfo_width(),window.winfo_height()
        ImageGrab.grab(bbox=(x,y,x+w,y+h)).save(args.temp/(name+'.png'))
        checks.append(dict(view=name,width=w,height=h))
    try:
        capture(root,'main');ui.show_settings();capture(root,'settings')
        for control in (ui.timestamp_switch,ui.speaker_button,ui.model_choice,ui.token_spin,ui.back_button):
            assert control.winfo_rooty()+control.winfo_height()<=root.winfo_rooty()+root.winfo_height()
        ui.coach_ui().show()
        if args.snapshot:
            data=json.loads(args.snapshot.read_text(encoding='utf-8'))
            ui.coach_window.render(dict(snapshot=data.get('state',data)))
        capture(ui.coach_window.window,'context')
        assert ui.coach is None and ui.state=='idle'
        (args.temp/'geometry.json').write_text(json.dumps(dict(passed=True,checks=checks),indent=2),encoding='utf-8')
        print(json.dumps(dict(passed=True,checks=checks)))
    finally:
        if ui.coach_window:ui.coach_window.close()
        root.destroy()


if __name__=='__main__':main()
