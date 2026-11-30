"""Exercise real HWNDs, alpha rendering, focus, hit testing, capture flags and DPI."""
import argparse
import ctypes
import json
from pathlib import Path
import sys
import tkinter as tk
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from coach_state import CoachState
from coach_overlay import CoachOverlay


def main():
    p=argparse.ArgumentParser();p.add_argument('--temp',type=Path,required=True);p.add_argument('--snapshot',type=Path);p.add_argument('--stress-ticks',type=int,default=0);args=p.parse_args()
    args.temp.mkdir(parents=True,exist_ok=True)
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    root=tk.Tk();root.title('Проверка прозрачного помощника');root.geometry('1100x1300+0+0');root.configure(bg='white')
    root.overrideredirect(True)
    canvas=tk.Canvas(root,bg='white');canvas.pack(fill='both',expand=True)
    for x in range(0,1100,40):canvas.create_line(x,0,1100-x,740,fill='#41516c')
    root.attributes('-topmost',True);root.update()
    foreground=ctypes.windll.user32.GetForegroundWindow()
    actions=[];overlay=CoachOverlay(root,actions.append,args.temp/'overlay-positions.json')
    snapshot=CoachState('overlay-test').snapshot();snapshot['problems']['p1']['title']='Перенос тегов в SCADA'
    if args.snapshot:
        data=json.loads(args.snapshot.read_text(encoding='utf-8'));snapshot=data.get('state',data)
    hint=dict(question='Вспомните последний такой случай. Сколько времени ушло на перенос тегов и что пришлось переделать?')
    report=[]
    try:
        for scale in (1,1.25,1.5):
            overlay.scale=scale
            from coach_overlay import overlay_layout
            rectangles=overlay_layout(overlay.work,scale)
            for area,rect in zip(overlay.areas,rectangles):
                area.user.SetWindowPos(area.hwnd,None,*rect,0x14)
            overlay.render(snapshot,hint=hint);overlay.set_recording(True,83);root.update()
            report.append(dict(scale=scale,rectangles=[a.position() for a in overlay.areas],
                no_activate=foreground==ctypes.windll.user32.GetForegroundWindow(),
                clickable=[not bool(a.user.GetWindowLongPtrW(a.hwnd,-20)&0x20) for a in overlay.areas],
                capture_affinity=overlay.capture_excluded))
        overlay.set_interactive(True);root.update()
        for tick in range(args.stress_ticks):
            root.after(0,lambda:overlay.render(snapshot))
            root.geometry(f'{1100+tick%2}x1300+0+0');root.update()
        if args.stress_ticks:report.append(dict(native_tk_stress_ticks=args.stress_ticks))
        report.append(dict(interactive=all(not(a.user.GetWindowLongPtrW(a.hwnd,-20)&0x20) for a in overlay.areas),hotkey=overlay.hotkey))
        # Actual native messages exercise the same dispatch as a physical click.
        user=overlay.areas[0].user
        user.SendMessageW.argtypes=[ctypes.c_void_p,ctypes.c_uint,ctypes.c_size_t,ctypes.c_ssize_t]
        user.SendMessageW.restype=ctypes.c_ssize_t
        user.IsWindowVisible.argtypes=[ctypes.c_void_p]
        from ctypes import wintypes
        for area in overlay.areas:
            x,y,w,h=area.position()
            for dx,dy,edge in ((2,h//2,10),(w-3,h//2,11),(w//2,h-3,15),(w-4,h-4,17)):
                assert user.SendMessageW(area.hwnd,0x84,0,((y+dy)<<16)|((x+dx)&0xffff))==edge
            for width,height in ((w+75,h+65),(w-10,h-5)):
                rect=wintypes.RECT(x,y,x+width,y+height)
                user.SendMessageW(area.hwnd,0x231,0,0)
                user.SendMessageW(area.hwnd,0x214,8,ctypes.addressof(rect))
                area.user.SetWindowPos(area.hwnd,None,x,y,width,height,0x14)
                user.SendMessageW(area.hwnd,0x232,0,0)
                root.update();overlay.render(snapshot)
                assert area.position()[2:]==(width,height)
        report.append(dict(interactive_resize=True))
        for action in ('details','pause','ack','context','stop','hide'):
            area=next(a for a in overlay.areas if any(name==action for _,name in a.buttons))
            box=next(box for box,name in area.buttons if name==action)
            x=(box[0]+box[2])//2;y=(box[1]+box[3])//2
            left,top,_,_=area.position()
            assert user.SendMessageW(area.hwnd,0x84,0,((top+y)<<16)|(left+x))==1
            user.SendMessageW(area.hwnd,0x202,0,(y<<16)|x);root.update()
        assert actions==['details','pause','ack','context','stop','hidden'],actions
        assert not overlay.visible and all(not user.IsWindowVisible(a.hwnd) for a in overlay.areas)
        overlay.set_visible(True);root.update()
        assert all(user.IsWindowVisible(a.hwnd) for a in overlay.areas)
        user.PostThreadMessageW(ctypes.windll.kernel32.GetCurrentThreadId(),0x312,0x7151,0)
        overlay._poll_hotkey();assert not overlay.visible
        user.PostThreadMessageW(ctypes.windll.kernel32.GetCurrentThreadId(),0x312,0x7151,0)
        overlay._poll_hotkey();assert overlay.visible
        report.append(dict(button_actions=actions,hide_restore=True,hotkey_hide_restore=True))
        for area in overlay.areas:area.user.SetWindowDisplayAffinity(area.hwnd,0)
        overlay.render(snapshot);root.update()
        import time
        time.sleep(.3)
        from PIL import ImageGrab
        # Test-only screen image stays on D:, never part of model context or logs.
        ImageGrab.grab(bbox=(0,0,1100,1300)).save(args.temp/'overlay-native.png')
        (args.temp/'overlay-check.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        assert all(row.get('no_activate',True) and all(row.get('clickable',[True])) for row in report)
        print(json.dumps(report))
    finally:overlay.close();root.destroy()


if __name__=='__main__':main()
