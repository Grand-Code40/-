"""Verify installed light-Python UI and helper geometry without starting capture/cloud."""
import argparse
import ctypes
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk


def main():
    p=argparse.ArgumentParser();p.add_argument('--app-dir',type=Path,required=True);p.add_argument('--temp',type=Path,required=True);args=p.parse_args()
    sys.path.insert(0,str(args.app_dir))
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    import app
    app.HOME=args.temp/'ui-check';app.HOME.mkdir(parents=True,exist_ok=True)
    app.load_private_fonts()
    root=tk.Tk();root.attributes('-alpha',0)
    ui=app.App(root,SimpleNamespace(file=None,preview=False,start='00:05:00',autorun=False,
        exit_after_run=False,status_file=None,no_open=True))
    ui.coach_ui().show();window=ui.coach_window.window;window.attributes('-alpha',0)
    root.update()
    checks=[]
    def walk(widget):
        for child in widget.winfo_children():
            if isinstance(child,ttk.Button) and child.winfo_ismapped():
                x=child.winfo_rootx()-window.winfo_rootx();y=child.winfo_rooty()-window.winfo_rooty()
                valid=x>=0 and y>=0 and x+child.winfo_width()<=window.winfo_width() and y+child.winfo_height()<=window.winfo_height()
                checks.append(dict(button=child.cget('text'),inside=valid))
            walk(child)
    walk(window)
    expected={'Отправить','Закрыть'}
    missing=sorted(expected-{x['button'] for x in checks})
    report=dict(checks=checks,missing_buttons=missing,helper_geometry=[window.winfo_width(),window.winfo_height()],
        main_geometry=[root.winfo_width(),root.winfo_height()],no_cloud=ui.coach is None,
        passed=not missing and all(x['inside'] for x in checks) and ui.coach is None)
    ui.coach_window.hide();ui.show_settings();root.update()
    report['settings_geometry']=[root.winfo_width(),root.winfo_height()]
    report['settings_fit']=ui.back_button.winfo_rooty()-root.winfo_rooty()+ui.back_button.winfo_height()<=root.winfo_height()
    report['passed']=report['passed'] and report['settings_fit']
    args.temp.mkdir(parents=True,exist_ok=True)
    (args.temp/'installed-ui.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    ui.coach_window.close();root.destroy();print(json.dumps(report,ensure_ascii=True))
    if not report['passed']:raise SystemExit(1)


if __name__=='__main__':main()
