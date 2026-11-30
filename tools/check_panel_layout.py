"""Owned Tk-window layout smoke check; never controls an existing user window."""
import argparse
import ctypes
import json
from pathlib import Path
import sys
import tempfile
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--temp',type=Path,required=True)
    args = parser.parse_args()
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    app.load_private_fonts()
    checks = []
    with tempfile.TemporaryDirectory(dir=args.temp,prefix='layout-') as temporary:
        with patch.object(app,'HOME',Path(temporary)):
            root = tk.Tk()
            root.withdraw()
            ui = app.App(root,SimpleNamespace(file=None,preview=False,start='00:05:00',
                autorun=False,exit_after_run=False,status_file=None,no_open=True))
            # Transparent owned test window still gets real Windows/Tk layout.
            root.attributes('-alpha',0.0)
            root.deiconify()
            root.update()
            def inside(widget, container):
                x = widget.winfo_rootx()-container.winfo_rootx()
                y = widget.winfo_rooty()-container.winfo_rooty()
                assert x >= 0 and y >= 0, (widget,x,y)
                assert x+widget.winfo_width() <= container.winfo_width(), (widget,'right')
                assert y+widget.winfo_height() <= container.winfo_height(), (widget,'bottom')
            for result in (False,True):
                ui.source = 'meeting.mkv' if result else ''
                ui.result = Path(temporary)/'result' if result else None
                if result:
                    library = Path(temporary)/'Транскрипции'
                    library.mkdir()
                    (library/'Планёрка команды.txt').touch()
                    (library/'Интервью о прототипе.txt').touch()
                for expanded in (False,True):
                    ui.hide_processing()
                    ui.refresh_controls()
                    if expanded:
                        ui.show_processing()
                    root.update()
                    for button in (ui.choose_button,ui.youtube_button,ui.record_button,ui.settings_button):
                        assert button.winfo_ismapped()
                        inside(button,root)
                    assert bool(ui.history.winfo_ismapped()) == result
                    if result:
                        inside(ui.main_texts_folder_button,root)
                        assert ui.choose_button.winfo_rooty()+ui.choose_button.winfo_height() <= ui.history.winfo_rooty()
                    assert ui.choose_button.winfo_reqwidth() <= ui.choose_button.winfo_width()
                    if expanded:
                        panel=ui.processing_window
                        inside(panel.text,root)
                        if panel.log.winfo_ismapped():
                            inside(panel.log,root)
                        assert panel.text.winfo_width() >= ui.px(230)
                        assert panel.text.winfo_height() >= ui.px(120)
                        assert panel.frame.winfo_reqwidth() <= panel.frame.winfo_width()
                    checks.append({'result':result,'expanded':expanded,'geometry':root.geometry()})
            ui.result = None
            ui.source = 'Выбранная аудиозапись.wav'
            ui.file_mode = True
            ui.hide_processing()
            root.update()
            inside(ui.go,root)
            assert ui.go.winfo_ismapped() and ui.go.winfo_reqwidth() <= ui.go.winfo_width()
            assert not ui.coach_button.winfo_ismapped()
            assert ui.go.winfo_rooty() + ui.go.winfo_height() <= ui.context_button.winfo_rooty()
            ui.show_settings(); root.update()
            inside(ui.back_button,root)
            for button in (ui.connect_button, ui.drive_archive_button):
                inside(button, root)
                assert button.winfo_reqwidth() <= button.winfo_width()
            ui.show_main(); ui.choose_youtube(); root.update()
            inside(ui.youtube_paste_button,ui.youtube_window)
            assert ui.youtube_window.winfo_reqheight() <= ui.youtube_window.winfo_height()
            ui.cancel_youtube_dialog()
            # A status refresh or a panel toggle must not overwrite a dragged window size.
            ui.source='';ui.file_mode=False;ui.refresh_controls()
            root.geometry(f'{ui.px(340)}x{ui.px(470)}')
            root.update()
            def extent(widget):
                return widget.winfo_width(),widget.winfo_height()
            compact=extent(root)
            ui.refresh_controls();root.update()
            assert all(root.resizable()) and extent(root)==compact
            assert ui.left_frame.winfo_width()==root.winfo_width()
            ui.show_processing();root.update()
            root.geometry(f'{ui.px(650)}x{ui.px(490)}');root.update()
            expanded=extent(root)
            ui.refresh_controls();root.update()
            assert extent(root)==expanded
            for item in ui.choose_button.find_all():
                if ui.choose_button.type(item)=='text':
                    assert ui.choose_button.bbox(item)[2]<=ui.choose_button.winfo_width()
            ui.hide_processing();root.update()
            assert extent(root)==compact
            ui.show_processing();root.update()
            assert extent(root)==expanded
            ui.choose_youtube();dialog=ui.youtube_window
            for width,height in ((310,290),(575,360)):
                dialog.geometry(f'{ui.px(width)}x{ui.px(height)}');root.update()
                assert all(dialog.resizable()) and dialog.winfo_width()==ui.px(width)
                inside(ui.youtube_entry,dialog);inside(ui.youtube_paste_button,dialog)
            ui.cancel_youtube_dialog()
            ui.progress.stop()
            for timer in root.tk.splitlist(root.tk.call('after','info')):
                root.tk.call('after','cancel',timer)
            root.destroy()
    print(json.dumps({'checks':checks,'ok':True},ensure_ascii=False))


if __name__=='__main__':
    main()
