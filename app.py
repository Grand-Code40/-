"""Minimal meeting recorder and local anonymized transcription desktop app."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import queue
import threading
import webbrowser
import tkinter as tk
from tkinter import filedialog, ttk

import home_view as home
from ui_controls import dark_window, install_styles, section_header
from pipeline import Cancelled, HOME, JobControl, run_pipeline
from preferences import load_settings, save_settings
from session_store import checked_result, load_session_data, save_session, save_text_session, source_stamp
from result_exports import publish_result, recover_exports
from meeting_flow import finalize_recording
from processing_progress import DOWNLOAD_STAGES, ProcessingProgress, STAGES, safe_status_event
from progress_window import ProgressPanel
from transcribe import MEDIA_FILE_TYPES, parse_time
from youtube_input import canonical_url, temporary_youtube_audio

FONTS = {'body':'IBM Plex Sans','medium':'IBM Plex Sans Medium','title':'IBM Plex Sans SemiBold'}
BG, MUTED, ERROR = home.SURFACE, home.MUTED, '#ffb7aa'


def load_private_fonts():
    directory = Path(__file__).parent/'assets/fonts'
    if not directory.is_dir():
        directory = HOME/'app/assets/fonts'
    manifest = directory/'manifest.json'
    if manifest.is_file():
        for item in json.loads(manifest.read_text(encoding='utf-8'))['files']:
            if item['name'].endswith('.ttf'):
                if not ctypes.windll.gdi32.AddFontResourceExW(str(directory/item['name']), 0x10, 0):
                    raise RuntimeError('Не удалось загрузить шрифт IBM Plex.')
                role = 'title' if 'SemiBold' in item['name'] else 'medium' if 'Medium' in item['name'] else 'body'
                FONTS[role] = item['family']
    else:
        for role in FONTS:
            FONTS[role] = 'Bahnschrift'


class App:
    def __init__(self, root, args):
        self.root, self.args = root, args
        self.fonts = FONTS
        self.poll_job=None;self.destroyed=False
        self.events = queue.Queue()
        self.processing = ProcessingProgress()
        self.processing_window = None
        self.processing_visible = False
        self.state = 'idle'
        self.running = self.closing = self.indeterminate = self.settings_visible = False
        startup_warning = ''
        try:
            recover_exports(HOME)
        except (OSError, ValueError):
            startup_warning = 'Не удалось восстановить сохранение текста. Проверьте доступ к папке программы и повторите запуск.'
        self.preferences_path = HOME/'settings.json'
        self.preferences = load_settings(self.preferences_path)
        self.text_timestamps = tk.BooleanVar(value=self.preferences['text_timestamps'])
        self.speakers = tk.BooleanVar(value=self.preferences['speakers'])
        self.cancel, self.io_cancel = JobControl(), threading.Event()
        self.monitor_stop = threading.Event()
        self.recorder = None
        self.coach = self.coach_overlay = self.coach_window = None
        self.coach_session = None
        self.coach_requested=False
        self.stop_after_start=False
        self.drive_url = ''
        self.youtube_window = None
        self.source_kind = 'file'
        self.auth_setup_visible = False
        self.source, self.result = args.file or '', None
        self.export_path = None
        self.file_mode, self.result_preview = bool(args.file), False
        if not self.source and (session := load_session_data(HOME)):
            self.source, self.result = str(session['source']), session['result']
            self.source_kind = session.get('kind','file')
        root.title('Транскрипция')
        root.configure(bg=BG)
        self.scale = max(1, root.winfo_fpixels('1i')/96)
        self.px = lambda n: round(n*self.scale)
        self.width = min(self.px(452), root.winfo_screenwidth()-60)
        root.resizable(True, True)
        self._expanded_layout = None
        self._requested_size = None
        self._user_sizes = {}
        self.content = ttk.Frame(root)
        self.content.pack(fill='both',expand=True)
        self.content.columnconfigure(0,weight=1)
        self.content.rowconfigure(0,weight=1)
        self.left_frame = ttk.Frame(self.content,width=self.width)
        self.left_frame.grid(row=0,column=0,sticky='nsew')
        self.left_frame.pack_propagate(False)
        self.content.bind('<Configure>', lambda e: self.fit_columns(e.width))
        icon = Path(__file__).with_name('app.ico')
        if icon.exists():
            root.iconbitmap(str(icon))
        self.make_styles()
        self.build_main()
        self.build_settings()
        self.build_auth_setup()
        if self.result:
            try:
                self.refresh_result_export()
            except (OSError, ValueError, TypeError):
                startup_warning = 'Готовый текст сохранён. Не удалось обновить локальную копию; повторите выбор формата в настройках.'
        if startup_warning:
            self.status.set(startup_warning)
        self.refresh_controls()
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.bind('<Destroy>',self.root_destroyed,add='+')
        root.bind('<Control-Return>', self.invoke_main_action)
        root.bind('<Escape>', self.escape)
        root.bind('<Alt-o>', lambda e:self.choose())
        root.bind('<Alt-y>', lambda e:self.choose_youtube())
        root.update_idletasks()
        try:
            dark_window(root)
        except (AttributeError,OSError):
            pass
        self.main_action_button().focus_set()
        self.poll_job=root.after(100, self.poll)
        if args.autorun and args.file:
            root.after(300, self.action)

    def fit_columns(self, available_width):
        if self._expanded_layout:
            # Leave room for both panes on narrow screens. Extra space goes to the text.
            width = min(self.width, max(self.px(295), round(available_width * .425)))
            self.left_frame.configure(width=width)

    def set_geometry(self, height):
        expanded = self.processing_visible and not self.settings_visible
        normal = self.root.state() == 'normal' and self.root.winfo_ismapped()
        current = self.root.winfo_width(), self.root.winfo_height()
        if normal and self._requested_size is not None:
            expected = tuple(max(value, minimum) for value, minimum in zip(self._requested_size, self.root.minsize()))
            if current != expected:
                self._user_sizes[self._expanded_layout] = current
        if self._expanded_layout != expanded:
            self.content.columnconfigure(0, weight=0 if expanded else 1)
            self.content.columnconfigure(1, weight=1 if expanded else 0)
            self.left_frame.configure(width=self.width)
            self._expanded_layout = expanded
            if expanded:
                self.fit_columns(self.content.winfo_width())
        if self.auth_setup_visible:
            min_height = self.auth_frame.winfo_reqheight()
        elif self.settings_visible:
            min_height = self.px(230)
        else:
            min_height = max(self.px(230), self.main_frame.winfo_reqheight())
            if expanded:
                min_height = max(min_height,self.px(320),self.processing_window.frame.winfo_reqheight())
        min_width = self.px(625 if expanded else 295)
        self.root.minsize(min(min_width, self.root.winfo_screenwidth()-60),
                          min(min_height, self.root.winfo_screenheight()-80))
        if self.root.state() == 'zoomed':
            return
        width = min(self.width+self.px(610),self.root.winfo_screenwidth()-40) if expanded else self.width
        height = min(self.px(max(height,620) if expanded else height),self.root.winfo_screenheight()-80)
        width, height = self._user_sizes.get(expanded, (width, height))
        min_width, min_height = self.root.minsize()
        width, height = max(min_width, width), max(min_height, height)
        if normal and (width, height) == current:
            self._requested_size = current
            return
        if expanded:
            # Keep the right pane on the same monitor when expanding near its edge.
            x, y = self.root.winfo_x(), self.root.winfo_y()
            left, top, right, bottom = 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            try:
                from ctypes import wintypes
                class MonitorInfo(ctypes.Structure):
                    _fields_ = [('size',wintypes.DWORD),('monitor',wintypes.RECT),
                                ('work',wintypes.RECT),('flags',wintypes.DWORD)]
                user32 = ctypes.windll.user32
                user32.MonitorFromWindow.argtypes = [wintypes.HWND,wintypes.DWORD]
                user32.MonitorFromWindow.restype = wintypes.HANDLE
                user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE,ctypes.POINTER(MonitorInfo)]
                info = MonitorInfo(); info.size = ctypes.sizeof(info)
                if user32.GetMonitorInfoW(user32.MonitorFromWindow(self.root.winfo_id(),2),ctypes.byref(info)):
                    left,top,right,bottom = info.work.left,info.work.top,info.work.right,info.work.bottom
                width, height = min(width,right-left-24), min(height,bottom-top-48)
            except (AttributeError,OSError):
                pass
            x, y = max(left,min(x,right-width-16)), max(top,min(y,bottom-height-40))
            # A leading '+' makes a negative value absolute in Tk; '-N' alone
            # means an offset from the right/bottom edge of the primary screen.
            self.root.geometry(f'{width}x{height}+{x}+{y}')
        else:
            self.root.geometry(f'{width}x{height}')
        self._requested_size = width, height

    def make_styles(self):
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('.', background=BG, foreground=home.INK, font=(FONTS['body'],11))
        style.configure('Header.TFrame', background=home.HEADER)
        install_styles(style, self.root, FONTS, self.px)
        for kind in ('TEntry','TCombobox','TSpinbox'):
            style.configure(kind,fieldbackground=home.HISTORY,background=BG,foreground=home.INK,
                insertcolor=home.INK,arrowcolor=home.MUTED,bordercolor=home.RULE,lightcolor=home.RULE,darkcolor=home.RULE,
                padding=(self.px(8),self.px(5)))
            style.map(kind,fieldbackground=[('readonly',home.HISTORY),('disabled','#222831')],
                foreground=[('disabled','#99a4ab'),('readonly',home.INK)],selectbackground=[('!disabled','#345561')],
                bordercolor=[('focus',home.ACCENT)],lightcolor=[('focus',home.ACCENT)],darkcolor=[('focus',home.ACCENT)])
        self.root.option_add('*TCombobox*Listbox.background','#11151b')
        self.root.option_add('*TCombobox*Listbox.foreground','#eef2f8')
        self.root.option_add('*TCombobox*Listbox.selectBackground','#334e73')
        style.layout('Vertical.TScrollbar', [
            ('Vertical.Scrollbar.trough', {'sticky': 'ns', 'children': [
                ('Vertical.Scrollbar.thumb', {'expand': True, 'sticky': 'nswe'})]})])
        style.configure('Vertical.TScrollbar',background='#39464d',troughcolor=home.HISTORY,
            bordercolor=home.HISTORY,lightcolor=home.HISTORY,darkcolor=home.HISTORY,
            width=self.px(7),arrowsize=self.px(7),borderwidth=0)
        style.map('Vertical.TScrollbar',background=[('disabled',home.HISTORY),('active','#52656e')])

    def label(self, frame, text='', **kwargs):
        return ttk.Label(frame,text=text,wraplength=self.width-self.px(56),**kwargs)

    def build_main(self):
        px = self.px
        self.record_view = False
        frame = self.main_frame = tk.Frame(self.left_frame, bg=home.SURFACE)
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(0, minsize=px(88))
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(1, weight=1)

        bar = tk.Frame(frame, bg=home.HEADER, height=px(54))
        bar.grid(row=0, columnspan=2, sticky='ew')
        bar.grid_propagate(False)
        bar.columnconfigure(1, weight=1)
        bar.rowconfigure(0, weight=1)
        mark = tk.Canvas(bar, bg=home.HEADER, width=px(21), height=px(23), highlightthickness=0)
        mark.grid(row=0, column=0, padx=(px(14), px(8)))
        for x, height in ((2, 7), (10, 16), (18, 11)):
            mark.create_line(px(x), px(11-height/2), px(x), px(11+height/2),
                             fill=home.ACCENT, width=px(3), capstyle='round')
        tk.Label(bar, text='Транскрипция', font=(FONTS['title'], 12), bg=home.HEADER, fg=home.INK).grid(
            row=0, column=1, sticky='w')
        more = tk.Menubutton(bar, text='•••', font=(FONTS['medium'], 11), takefocus=True,
                             bg=home.HEADER, fg=home.MUTED, activebackground=home.RAIL,
                             activeforeground=home.INK, relief='flat', cursor='hand2')
        more.grid(row=0, column=2, padx=px(12))
        self.more_menu = tk.Menu(more, tearoff=False, bg=home.HEADER, fg=home.INK,
                                 activebackground='#32444e', activeforeground=home.INK)
        more.configure(menu=self.more_menu)
        self.more_menu.add_command(label='Ход обработки', command=self.toggle_processing)
        self.more_menu.add_command(label='Папка текстов', command=self.open_texts_folder)
        self.more_menu.add_command(label='Открыть последний текст', command=self.open_result)
        tk.Frame(bar, bg=home.RULE, height=px(1)).grid(row=1, columnspan=3, sticky='ew')

        rail = tk.Frame(frame, bg=home.RAIL)
        rail.grid(row=1, column=0, sticky='nsew')
        rail.columnconfigure(0, weight=1)
        rail.rowconfigure(2, weight=1)
        tk.Frame(rail, bg=home.RULE, width=px(1)).grid(row=0, column=1, rowspan=4, sticky='ns')
        self.youtube_button = home.rail_button(rail, 'YouTube', '\ue71b', self.choose_youtube, FONTS, px)
        self.youtube_button.grid(row=0, column=0, sticky='ew', pady=(px(8), 0))
        self.record_button = home.rail_button(rail, 'Записать', None, self.show_recording_options, FONTS, px)
        self.record_button.grid(row=1, column=0, sticky='ew')
        self.settings_button = home.rail_button(rail, 'Настройки', '\ue713', self.show_settings, FONTS, px)
        self.settings_button.grid(row=3, column=0, sticky='ew', pady=(0, px(6)))

        workspace = tk.Frame(frame, bg=home.SURFACE)
        workspace.grid(row=1, column=1, sticky='nsew')
        workspace.columnconfigure(0, weight=1)
        workspace.rowconfigure(0, weight=1)
        work = tk.Frame(workspace, bg=home.SURFACE)
        work.grid(row=0, column=0, sticky='ew', padx=px(13), pady=px(14))
        work.columnconfigure(0, weight=1)
        self.choose_button = home.DrawButton(work, command=self.choose, paint=home.folder_painter(FONTS),
                                            height=137, background=home.SURFACE, px=px, focus_box=False)
        self.choose_button.grid(row=0, column=0, sticky='ew')
        self.task_title, self.filename = tk.StringVar(), tk.StringVar()
        wrap = self.width - px(120)
        self.task_label = tk.Label(work, textvariable=self.task_title, bg=home.SURFACE, fg=home.INK,
                                   font=(FONTS['title'], 17), wraplength=wrap, justify='left')
        self.task_label.grid(row=1, column=0, sticky='w')
        self.source_label = tk.Label(work, textvariable=self.filename, bg=home.SURFACE, fg=home.MUTED,
                                     font=(FONTS['body'], 10), wraplength=wrap, justify='left')
        self.source_label.grid(row=2, column=0, sticky='w', pady=(0, px(8)))
        self.go = home.TaskButton(work, '', self.action, FONTS, px)
        self.go.grid(row=3, column=0, sticky='ew')
        self.coach_button = home.TaskButton(work, 'Запись с помощником', self.show_coach, FONTS, px)
        self.coach_button.grid(row=4, column=0, sticky='ew', pady=(px(6), 0))
        self.context_button = home.TaskButton(work, 'К выбору записи', self.context_action, FONTS, px)
        self.context_button.grid(row=5, column=0, sticky='ew', pady=(px(6), 0))
        self.status = tk.StringVar()
        self.status_label = tk.Label(work, textvariable=self.status, bg=home.SURFACE, fg=home.MUTED,
                                     font=(FONTS['body'], 10), wraplength=wrap, justify='left')
        self.status_label.grid(row=6, column=0, sticky='w', pady=(px(8), 0))
        self.status_label.bind('<Configure>', self.fit_status_message)
        def wrap_task_text(event):
            for label in (self.task_label, self.source_label, self.status_label):
                label.configure(wraplength=max(1, event.width))
        work.bind('<Configure>', wrap_task_text)
        self.progress = ttk.Progressbar(work, style='Slim.Horizontal.TProgressbar', maximum=100)
        self.progress.grid(row=7, column=0, sticky='ew', pady=(px(8), 0))
        self.progress.grid_remove()
        self.status.trace_add('write', self.show_status)
        self.show_status()
        self.processing_button = home.TaskButton(work, 'Ход обработки', self.toggle_processing, FONTS, px)
        self.processing_button.grid(row=8, column=0, sticky='ew', pady=(px(8), 0))

        self.history = tk.Frame(workspace, bg=home.HISTORY, padx=px(15), pady=px(8))
        self.history.grid(row=1, column=0, sticky='ew')
        self.history.columnconfigure(0, weight=1)
        tk.Label(self.history, text='Готовые тексты', bg=home.HISTORY, fg=home.INK,
                 font=(FONTS['title'], 11)).grid(row=0, column=0, sticky='w')
        def folder_link(c, w, h):
            color = '#e3f6ff' if c.hover else home.ACCENT
            top = h/2 - px(5)
            c.create_line(px(2), top, px(7), top, px(9), top+px(2), px(15), top+px(2),
                          px(15), top+px(11), px(2), top+px(11), px(2), top,
                          fill=color, width=px(1), joinstyle='round')
            c.create_text(w-px(1), h/2, anchor='e', text='Папка', font=(FONTS['body'],10), fill=color)
        self.main_texts_folder_button = home.DrawButton(self.history, command=self.open_texts_folder,
            paint=folder_link, px=px, width=57, height=28, background=home.HISTORY)
        self.main_texts_folder_button.grid(row=0, column=1, sticky='e')
        self.history_rows = tk.Frame(self.history, bg=home.HISTORY)
        self.history_rows.grid(row=1, columnspan=2, sticky='ew')
        self.recent_files = None
        self.refresh_history()
        self.root.bind('<Activate>', self.refresh_library_on_return, add='+')

    def refresh_library_on_return(self, event):
        if event.widget is self.root and self.refresh_history() and not self.settings_visible:
            self.root.update_idletasks()
            self.size_main_window()

    def refresh_history(self):
        files = home.recent_texts(HOME / 'Транскрипции')
        if files == self.recent_files:
            return False
        self.recent_files = files
        for child in self.history_rows.winfo_children():
            child.destroy()
        for index, (modified, path) in enumerate(files):
            if index:
                tk.Frame(self.history_rows, bg=home.RULE, height=self.px(1)).pack(fill='x')
            row = home.text_row(self.history_rows, path, modified, lambda target=path: self.open_recent_text(target),
                                FONTS, self.px)
            row.pack(fill='x')
        if files:
            self.history.grid()
        else:
            self.history.grid_remove()
        return True

    def open_recent_text(self, path):
        try:
            if not path.is_file():
                raise FileNotFoundError
            os.startfile(path)
        except OSError:
            self.status_label.configure(foreground=ERROR)
            self.status.set('Не удалось открыть текст. Проверьте файл в папке «Транскрипции».')
            self.refresh_history()

    def show_recording_options(self):
        if not self.running:
            self.record_view = True
            self.status.set('')
            self.refresh_controls()
            self.go.focus_set()

    def show_status(self, *_):
        if self.status.get():
            self.status_label.grid()
        else:
            self.status_label.grid_remove()

    def fit_status_message(self, event):
        # A file or folder error can add several lines without changing task state.
        if self.main_frame.winfo_ismapped() and self.main_frame.winfo_reqheight() > self.main_frame.winfo_height():
            self.size_main_window()

    def size_main_window(self):
        height = 440 if self.recent_files else 306
        self.set_geometry(max(height, round(self.main_frame.winfo_reqheight() / self.scale) + 2))

    def show_coach(self):
        if self.state in ('starting','recording') and self.coach_requested:
            if self.coach_overlay:self.coach_overlay.set_visible(True)
            self.coach_window.show();return
        if self.running:return
        self.start_recording(assistant=True)

    def coach_ui(self):
        if self.coach_window is None:
            from coach_window import CoachWindow
            self.coach_window = CoachWindow(self)
        return self.coach_window

    def begin_coach(self):
        if not self.coach_requested or (self.coach and self.coach.active):return
        from live_coach import LiveCoach
        from coach_overlay import CoachOverlay
        from pipeline import Settings
        self.coach_ui()
        self.coach = LiveCoach(Settings(home=HOME),None,self.events.put)
        if not self.coach_overlay:self.coach_overlay = CoachOverlay(self.root,self.coach_window.overlay_action)
        try:
            self.coach_session = self.coach.start(self.coach_window.config(),self.coach_window.context())
        except Exception:
            self.coach_overlay.close();self.coach_overlay=None
            raise
        self.processing.begin(source='Живая обезличенная расшифровка')
        self.processing.update(dict(stage='live_health',health='warming'))
        if not self.coach_overlay.hotkey:
            self.coach_status.set('Ctrl+Alt+O занято. Нажмите «Открыть помощника», чтобы вернуть подсказки.')

    def coach_event(self,event):
        stage=event['stage']
        if event.get('session_id') and (event.get('session_id')!=self.coach_session or not self.coach
                or event.get('generation')!=self.coach.generation):
            return
        if stage=='coach_login':
            webbrowser.open(event['url']);return
        if stage=='coach_connected':
            event['message']='ChatGPT подключён'
            if self.coach and self.coach.active:
                threading.Thread(target=self.coach.resume_connection,daemon=True).start()
        if self.coach_window:
            if stage=='coach_ui_idle':self.coach_window.busy=False
            if stage=='coach_imported':
                self.coach_window.document_id=event['reference']['id'];self.coach_window.rules_cursor=dict(page=1,offset=0);self.coach_window.draft_id=None
                event['message']=f'Импортировано страниц: {event["reference"]["pages"]}. Получите черновик правил.'
            elif stage=='coach_rules':
                ui=self.coach_window;ui.draft_id=event['draft_id']
                if event['document_id']==ui.document_id:ui.rules_cursor=event['next_cursor']
                if ui.library_window and ui.library_window.winfo_exists():
                    ui.rule_text.delete('1.0','end');ui.rule_text.insert('1.0',json.dumps(event['rules'],ensure_ascii=False,indent=2))
                event['message']=f'Просмотрена порция из {event["coverage"]} страниц; всего {event["total"]}. Проверьте правила.'
            self.coach_window.render(event)
        if event.get('session_id')!=self.coach_session or not self.coach or event.get('generation')!=self.coach.generation:
            return
        if stage=='coach_health' and event.get('health')=='auth_required' and self.coach_window:
            if self.coach_window.auth_attempted_session!=self.coach_session:
                self.coach_window.auth_attempted_session=self.coach_session;self.coach_window.connect()
        if stage=='coach_health' and event.get('health')=='connected':self.refresh_coach_models()
        if stage=='coach_text' and self.state in ('recording','stopping'):
            self.processing.update(dict(stage='text_preview',text=event['text'],replace=False,anonymized=True))
            self.render_processing()
        elif stage in ('coach_health','coach_usage') and self.state=='recording':
            self.processing.update(dict(stage='live_health',health=event.get('health','ready')))
            self.render_processing()
            if stage=='coach_health' and self.coach_overlay:
                self.coach_overlay.render(self.coach_overlay.snapshot,health=dict(paused=self.coach.paused,agent_status=event.get('message','')))
        elif stage in ('coach_reset','coach_snapshot') and self.coach_overlay and self.state=='recording':
            self.coach_overlay.render(event['snapshot'],hint=event.get('hint'))

    def toggle_processing(self):
        if self.processing_visible:
            self.hide_processing()
        else:
            self.show_processing()

    def show_processing(self):
        if self.result and not self.running and self.processing.stage == 'idle':
            try:
                folder,_ = checked_result(HOME,self.result)
                self.processing.finish((folder/'transcript.txt').read_text(encoding='utf-8-sig'))
            except (OSError,ValueError,TypeError):
                self.processing.abort('failed')
        if self.processing_window is None:
            self.processing_window = ProgressPanel(self.content,self.processing,fonts=FONTS,px=self.px,on_hide=self.hide_processing)
        self.processing_visible = True
        self.processing_window.show()
        self.processing_button.set_label('Скрыть ход обработки')
        self.refresh_controls()

    def hide_processing(self):
        self.processing_visible = False
        if self.processing_window is not None:
            self.processing_window.collapse()
        self.processing_button.set_label('Ход обработки')
        self.refresh_controls()

    def render_processing(self):
        if self.processing_window is not None:
            self.processing_window.render()
        if self.state == 'processing':
            self.progress.stop()
            self.indeterminate = False
            self.progress.configure(mode='determinate',value=self.processing.percent)

    def reset_processing(self):
        self.export_path = None
        self.processing.reset()
        self.render_processing()

    def build_settings(self):
        from ui_controls import ToggleSwitch
        outer=self.settings_frame=ttk.Frame(self.left_frame)
        header=section_header(outer,'Настройки','\ue713',FONTS,self.px)
        header.pack(fill='x')
        self.back_button=ttk.Button(header,text='Назад',style='Header.Quiet.TButton',command=self.show_main)
        self.back_button.grid(row=0,column=2,sticky='e')
        self.settings_canvas=tk.Canvas(outer,bg=BG,highlightthickness=0,width=1,height=self.px(540))
        scroll=ttk.Scrollbar(outer,orient='vertical',command=self.settings_canvas.yview)
        scroll.pack(side='right',fill='y');self.settings_canvas.pack(fill='both',expand=True)
        self.settings_canvas.configure(yscrollcommand=scroll.set)
        frame=ttk.Frame(self.settings_canvas,padding=(self.px(28),self.px(20)))
        content=self.settings_canvas.create_window(0,0,window=frame,anchor='nw')
        self.settings_canvas.bind('<Configure>',lambda e:self.settings_canvas.itemconfigure(content,width=e.width))
        self.root.bind_all('<MouseWheel>',self.scroll_settings,add='+')
        frame.columnconfigure(0,weight=1)
        self.label(frame,'Формат текста',font=(FONTS['title'],14)).grid(row=1,column=0,sticky='w')
        self.timestamp_switch=ToggleSwitch(frame,'Таймкоды',self.text_timestamps,self.save_settings,self.px)
        self.timestamp_switch.grid(row=2,column=0,sticky='ew',pady=self.px(6))
        self.speaker_button=ToggleSwitch(frame,'Разделение по спикерам',self.speakers,self.save_settings,self.px)
        self.speaker_button.grid(row=3,column=0,sticky='ew',pady=self.px(6))
        self.texts_folder_button=ttk.Button(frame,text='Папка текстов',style='Quiet.TButton',command=self.open_texts_folder)
        self.texts_folder_button.grid(row=4,column=0,sticky='w',pady=(0,self.px(10)))
        tk.Frame(frame, bg=home.RULE, height=self.px(1)).grid(row=5,column=0,sticky='ew',pady=self.px(8))
        self.label(frame,'Помощник встречи',font=(FONTS['title'],14)).grid(row=6,column=0,sticky='w',pady=(0,self.px(8)))
        rows=ttk.Frame(frame);rows.grid(row=7,column=0,sticky='ew');rows.columnconfigure(1,weight=1)
        ttk.Label(rows,text='Модель').grid(row=0,column=0,sticky='w',padx=(0,self.px(14)))
        self.coach_model=tk.StringVar(value=self.preferences.get('coach_model','gpt-5.6-luna'))
        self.model_choice=ttk.Combobox(rows,textvariable=self.coach_model,values=[self.coach_model.get()],width=19,state='readonly')
        self.model_choice.grid(row=0,column=1,sticky='ew',pady=self.px(4))
        self.model_choice.bind('<<ComboboxSelected>>',lambda e:self.save_coach_settings())
        self.model_choice.bind('<FocusOut>',lambda e:self.save_coach_settings())
        ttk.Label(rows,text='Лимит токенов').grid(row=1,column=0,sticky='w',padx=(0,self.px(14)))
        self.coach_token_limit=tk.StringVar(value=str(self.preferences.get('coach_session_tokens',150000)))
        self.token_spin=ttk.Spinbox(rows,from_=1000,to=1000000,increment=10000,textvariable=self.coach_token_limit,width=12,command=self.save_coach_settings)
        self.token_spin.grid(row=1,column=1,sticky='ew',pady=self.px(4));self.token_spin.bind('<FocusOut>',lambda e:self.save_coach_settings())
        self.coach_status=tk.StringVar(value='ChatGPT подключается автоматически')
        self.coach_usage=tk.StringVar(value='')
        ttk.Label(frame,textvariable=self.coach_status,wraplength=self.px(365),font=(FONTS['body'],9),foreground=MUTED).grid(row=8,column=0,sticky='w',pady=(self.px(6),0))
        ttk.Label(frame,textvariable=self.coach_usage,wraplength=self.px(365),font=(FONTS['body'],9),foreground=MUTED).grid(row=9,column=0,sticky='w')
        actions=ttk.Frame(frame);actions.grid(row=10,column=0,sticky='ew',pady=self.px(8))
        self.library_button=ttk.Button(actions,text='Литература',style='Quiet.TButton',command=lambda:self.coach_ui().show_library())
        self.library_button.pack(side='left')
        self.coach_login_button=ttk.Button(actions,text='Войти заново',style='Quiet.TButton',command=lambda:self.coach_ui().connect())
        self.coach_login_button.pack(side='right')
        tk.Frame(frame, bg=home.RULE, height=self.px(1)).grid(row=11,column=0,sticky='ew',pady=self.px(8))
        google=ttk.Frame(frame);google.grid(row=12,column=0,sticky='ew',pady=(self.px(4),self.px(8)));google.columnconfigure(0,weight=1)
        self.label(google,'Google Диск',font=(FONTS['title'],14)).grid(row=0,column=0,sticky='w')
        self.auth_settings_button=ttk.Button(google,text='Настройка',style='Quiet.TButton',command=self.show_auth_setup)
        self.auth_settings_button.grid(row=0,column=1,sticky='e')
        self.drive_status=tk.StringVar()
        drive_actions=ttk.Frame(frame);drive_actions.grid(row=13,column=0,sticky='ew')
        drive_actions.columnconfigure(0,weight=1);drive_actions.columnconfigure(1,weight=1)
        self.connect_button=ttk.Button(drive_actions,text='Подключить Google Диск',style='Quiet.TButton',command=self.connect_drive)
        self.connect_button.grid(row=0,column=0,sticky='ew',padx=(0,self.px(6)))
        self.drive_archive_button=ttk.Button(drive_actions,text='Открыть общий архив',style='Quiet.TButton',command=self.open_drive_archive)
        self.drive_archive_button.grid(row=0,column=1,sticky='ew')
        self.preference_status=tk.StringVar(value='')
        self.preference_status_label=self.label(frame,textvariable=self.preference_status,font=(FONTS['body'],9),foreground=ERROR)
        self.preference_status_label.grid(row=14,column=0,sticky='w',pady=(self.px(6),0))
        def fit_settings(event):
            width = max(1, event.width - self.px(56))
            for label in frame.grid_slaves(column=0):
                if isinstance(label, ttk.Label):
                    label.configure(wraplength=width)
            side_by_side = width >= self.connect_button.winfo_reqwidth()+self.drive_archive_button.winfo_reqwidth()+self.px(6)
            self.connect_button.grid_configure(padx=(0,self.px(6) if side_by_side else 0))
            self.drive_archive_button.grid_configure(row=0 if side_by_side else 1,
                column=1 if side_by_side else 0, pady=(0 if side_by_side else self.px(5),0))
            drive_actions.columnconfigure(1, weight=int(side_by_side))
            self.settings_canvas.configure(scrollregion=self.settings_canvas.bbox('all'))
        frame.bind('<Configure>',fit_settings)
        self.update_drive_status();self.refresh_coach_models()

    def refresh_coach_models(self):
        try:
            values=json.loads((HOME/'coaching/models.json').read_text(encoding='utf-8'))['models']
            self.model_choice.configure(values=list(dict.fromkeys([self.coach_model.get()]+[v for v in values if isinstance(v,str)])))
        except (OSError,ValueError,KeyError,TypeError):pass

    def scroll_settings(self,event):
        if self.settings_visible and str(event.widget).startswith(str(self.settings_frame)+'.'):
            self.settings_canvas.yview_scroll(-int(event.delta/120)*3,'units');return 'break'

    def update_choices(self):
        self.timestamp_switch.draw();self.speaker_button.draw()

    def save_coach_settings(self):
        try:
            value=int(self.coach_token_limit.get());model=self.coach_model.get().strip()
            if not 1000<=value<=1000000 or not model or len(model)>80:raise ValueError()
            selected={**self.preferences,'coach_session_tokens':value,'coach_model':model}
            save_settings(self.preferences_path,selected);self.preferences=selected
            self.preference_status.set('');return True
        except (ValueError,OSError):
            self.preference_status.set('Проверьте модель и лимит от 1000 до 1 000 000 токенов.');return False

    def select_format(self,value):
        if not self.running:
            self.text_timestamps.set(value)
            self.save_settings()

    def toggle_speakers(self):
        if not self.running:
            self.speakers.set(not self.speakers.get())
            self.save_settings()

    def update_drive_status(self):
        from google_auth import GoogleAuth
        status = GoogleAuth(home=HOME).status()
        self.drive_connected = status['connected']
        if self.drive_connected:
            self.drive_status.set('Подключён. Мой диск → Транскрипция.\nВидео и текст — в отдельной папке встречи.')
            caption = 'Сменить Google-аккаунт'
        elif status['client_configured']:
            self.drive_status.set('Вход через браузер. Загрузка только по кнопке.')
            caption = 'Войти через Google'
        else:
            self.drive_status.set('Первое подключение: настройка приложения Google.')
            caption = 'Подключить Google Диск'
        self.connect_button.configure(text=caption)
        self.drive_archive_button.configure(state='normal' if self.drive_connected and not self.running else 'disabled')

    def build_auth_setup(self):
        outer = self.auth_frame = ttk.Frame(self.left_frame)
        header = section_header(outer,'Google Диск','\ue753',FONTS,self.px)
        header.pack(fill='x')
        ttk.Button(header,text='Назад',style='Header.Quiet.TButton',command=self.show_settings).grid(row=0,column=2)
        frame = ttk.Frame(outer,padding=(self.px(24),self.px(20)))
        frame.pack(fill='both',expand=True)
        frame.columnconfigure(0,weight=1)
        self.label(frame,'Подключение аккаунта',font=(FONTS['title'],17)).grid(row=1,column=0,sticky='w',pady=(0,self.px(10)))
        self.label(frame,'Google требует зарегистрировать приложение. В Google Cloud включите Google Drive API и создайте OAuth-клиент типа Desktop app.',
            font=(FONTS['body'],10),foreground='#c8d0dc').grid(row=2,column=0,sticky='w')
        ttk.Button(frame,text='Открыть Google Cloud',style='Quiet.TButton',
            command=lambda:webbrowser.open('https://console.cloud.google.com/apis/credentials')).grid(
            row=3,column=0,sticky='ew',pady=(self.px(18),self.px(12)))
        self.label(frame,'Скачайте JSON этого клиента и выберите его здесь. После настройки вход будет открываться обычной кнопкой в браузере.',
            font=(FONTS['body'],10),foreground=MUTED).grid(row=4,column=0,sticky='w')
        self.import_client_button=ttk.Button(frame,text='Выбрать файл Google (.json)',style='Primary.TButton',command=self.import_google_client)
        self.import_client_button.grid(row=5,column=0,sticky='ew',pady=(self.px(14),0))
        self.auth_setup_status=tk.StringVar(value='')
        self.label(frame,textvariable=self.auth_setup_status,font=(FONTS['body'],9),foreground=ERROR).grid(
            row=6,column=0,sticky='w',pady=(self.px(10),0))
        def wrap_auth(event):
            for label in frame.winfo_children():
                if isinstance(label, ttk.Label):
                    label.configure(wraplength=max(1,event.width-self.px(48)))
            if self.auth_setup_visible:
                self.root.minsize(self.root.minsize()[0], min(outer.winfo_reqheight(),self.root.winfo_screenheight()-80))
        frame.bind('<Configure>',wrap_auth)

    def show_auth_setup(self):
        if self.running:
            return
        self.main_frame.pack_forget()
        self.settings_frame.pack_forget()
        self.auth_frame.pack(fill='both',expand=True)
        self.settings_visible = self.auth_setup_visible = True
        if self.processing_window:
            self.processing_window.collapse()
        self.auth_frame.update_idletasks()
        self.set_geometry(round(self.auth_frame.winfo_reqheight() / self.scale) + 34)
        self.import_client_button.focus_set()

    def import_google_client(self):
        if self.running:
            return
        chosen=filedialog.askopenfilename(parent=self.root,title='JSON клиента Google Desktop app',
                                          filetypes=[('Настройка Google','*.json')])
        if not chosen:
            return
        try:
            from google_auth import GoogleAuth
            GoogleAuth(home=HOME).import_client_file(Path(chosen))
        except (OSError,ValueError,RuntimeError) as error:
            self.auth_setup_status.set(str(error)[:200])
            return
        self.drive_url=''
        self.show_settings()
        self.update_drive_status()
        self.preference_status.set('Настройка готова. Нажмите «Войти через Google».')

    def show_main_actions(self):
        idle = self.state == 'idle'
        recording_options = idle and self.record_view
        picked = idle and self.file_mode and not recording_options
        library = idle and not (picked or recording_options)
        coach_open = self.coach_requested and self.state in ('starting', 'recording')
        titles = {'starting':'Подготовка записи', 'recording':'Идёт запись', 'stopping':'Сохранение записи',
                  'processing':'Расшифровка', 'downloading':'Запись с YouTube', 'uploading':'Отправка на Диск',
                  'connecting':'Вход в Google', 'archive':'Архив встреч'}
        self.task_title.set(titles.get(self.state, 'Запись встречи' if recording_options else 'Выбранный файл'))
        name = Path(self.source).name
        if len(name) > 84:
            name = name[:42] + '…' + name[-36:]
        self.filename.set('Экран, системный звук и микрофон' if recording_options else name)
        captions = {'starting':'Запускаю запись…','recording':'Завершить запись',
                    'stopping':'Сохраняю запись…','processing':'Остановить обработку',
                    'downloading':'Остановить загрузку','uploading':'Остановить отправку',
                    'connecting':'Подключение…','archive':'Открываю общий архив…'}
        self.go.set_label(captions.get(self.state, 'Преобразовать в текст' if picked else 'Начать запись'),
                          'stop' if self.state == 'recording' else 'primary' if idle else 'secondary')
        self.go.configure(state='disabled' if self.state in ('starting','stopping','connecting','archive') else 'normal')
        self.coach_button.set_label('Открыть помощника' if coach_open else 'Запись с помощником')
        for widget, visible in ((self.choose_button, library), (self.task_label, not library),
                                (self.source_label, not library and bool(self.filename.get())),
                                (self.go, not library), (self.coach_button, recording_options or coach_open),
                                (self.context_button, picked or recording_options),
                                (self.processing_button, not idle or self.processing_visible)):
            if visible:
                widget.grid()
            else:
                widget.grid_remove()
        self.more_menu.entryconfigure(0, label=self.processing_button.caption)
        self.more_menu.entryconfigure(2, state='normal' if self.result and idle else 'disabled')
        if self.more_menu.index('end') == 3:
            self.more_menu.delete(3)
        if self.can_upload_result() and idle:
            self.more_menu.add_command(label='Открыть на Google Диске' if self.drive_url else 'Отправить на Google Диск',
                                       command=self.upload)
        self.refresh_history()

    def main_action_button(self):
        if self.running or self.record_view or self.file_mode:
            return self.go
        return self.choose_button

    def refresh_controls(self):
        idle = self.state == 'idle'
        self.show_main_actions()
        for button in (self.choose_button,self.youtube_button,self.record_button,self.settings_button,self.context_button):
            button.configure(state='normal' if idle else 'disabled')
        for button in [self.timestamp_switch,self.speaker_button,self.auth_settings_button,self.model_choice,self.token_spin,self.library_button,self.coach_login_button]:
            button.configure(state=('readonly' if button is self.model_choice else 'normal') if idle else 'disabled')
        opening_archive = self.state == 'archive'
        self.drive_archive_button.configure(text='Отменить' if opening_archive else 'Открыть общий архив',
            state='normal' if opening_archive or (idle and self.drive_connected) else 'disabled')
        self.connect_button.configure(state='normal' if idle or self.state=='connecting' else 'disabled')
        if not self.settings_visible:
            self.root.update_idletasks()
            self.size_main_window()

    def set_state(self, state, message=''):
        self.state, self.running = state, state != 'idle'
        self.status_label.configure(foreground='#b1b8c5')
        if message:
            self.status.set(message)
        if state == 'processing':
            self.progress.grid()
            self.render_processing()
        elif state in ('starting','stopping','uploading','connecting','archive','downloading'):
            self.progress.grid()
            self.progress.configure(mode='indeterminate')
            self.progress.start(12)
            self.indeterminate = True
        else:
            self.progress.stop(); self.progress.grid_remove(); self.indeterminate=False
        self.refresh_controls()

    def show_settings(self):
        if self.running:
            return
        self.main_frame.pack_forget()
        if hasattr(self,'auth_frame'):
            self.auth_frame.pack_forget()
        self.auth_setup_visible=False
        self.settings_frame.pack(fill='both',expand=True)
        self.settings_visible = True
        if self.processing_window:
            self.processing_window.collapse()
        self.set_geometry(650)
        self.back_button.focus_set()

    def show_main(self):
        if self.settings_visible and not self.auth_setup_visible and not self.save_coach_settings():return
        self.settings_frame.pack_forget()
        self.auth_frame.pack_forget()
        self.auth_setup_visible=False
        self.main_frame.pack(fill='both',expand=True)
        self.settings_visible = False
        if self.processing_visible:
            self.processing_window.show()
        self.refresh_controls()
        self.main_action_button().focus_set()

    def save_settings(self):
        selected={**self.preferences,'text_timestamps':self.text_timestamps.get(),'speakers':self.speakers.get()}
        try:
            output=self.refresh_result_export(settings=selected) if self.result else None
            if output is None:
                save_settings(self.preferences_path,selected)
            self.preferences=selected
            self.preference_status_label.configure(foreground=MUTED)
            message=''
            if output:
                self.drive_url=''
                message='Готовый текст обновлён. Локальная копия сохранена.'
                if output.preserved_edit:
                    message='Ваши правки сохранены в прежнем файле. Обновлённый текст — в новой копии.'
                if selected['speakers'] and not output.speakers_available:
                    message='В этой записи спикеры не определялись. Для их добавления обработайте запись заново.'
            self.preference_status.set(message)
        except (OSError,ValueError,TypeError) as error:
            self.preferences = load_settings(self.preferences_path)
            self.text_timestamps.set(self.preferences['text_timestamps'])
            self.speakers.set(self.preferences['speakers'])
            self.preference_status_label.configure(foreground=ERROR)
            self.preference_status.set(str(error)[:220] if isinstance(error,ValueError) else
                'Не удалось сохранить формат. Проверьте доступ к папке программы и повторите выбор.')
        self.update_drive_status()
        self.update_choices()
        self.refresh_controls()

    def refresh_result_export(self, settings=None):
        selected=settings if settings is not None else self.preferences
        output=publish_result(HOME,self.source,self.result,
            text_timestamps=selected['text_timestamps'],speakers=selected['speakers'],
            settings=settings,preview=self.result_preview)
        self.export_path=output.path
        self.processing.source=Path(self.source).name
        self.processing.finish(output.text)
        if output.changed:
            self.drive_url=''
        self.render_processing()
        return output

    def open_texts_folder(self):
        try:
            directory=HOME/'Транскрипции'
            directory.mkdir(parents=True,exist_ok=True)
            os.startfile(directory)
        except OSError:
            self.preference_status_label.configure(foreground=ERROR)
            self.preference_status.set('Не удалось открыть папку текстов. Проверьте доступ к папке программы.')
            if not self.settings_visible:
                self.status_label.configure(foreground=ERROR)
                self.status.set(self.preference_status.get())

    def choose(self):
        if self.running:
            return
        chosen = filedialog.askopenfilename(parent=self.root, title='Выберите аудио или видео',
                                            filetypes=MEDIA_FILE_TYPES)
        if chosen:
            self.record_view = False
            self.source, self.result, self.file_mode = chosen, None, True
            self.source_kind = 'file'
            self.drive_url=''
            self.reset_processing()
            self.status.set('')
            self.show_main()

    def context_action(self):
        if self.running:
            return
        if self.record_view:
            self.record_view = False
        else:
            self.file_mode, self.source = False, ''
            self.source_kind = 'file'
            self.reset_processing()
        self.status.set('')
        self.refresh_controls()
        self.main_action_button().focus_set()

    def choose_youtube(self):
        if self.running:
            return
        if self.youtube_window is not None:
            self.youtube_window.lift()
            self.youtube_entry.focus_set()
            return
        window = self.youtube_window = tk.Toplevel(self.root)
        window.title('Ссылка YouTube')
        window.configure(bg=BG)
        window.transient(self.root)
        window.resizable(True,True)
        header = section_header(window,'YouTube','\ue71b',FONTS,self.px)
        header.pack(fill='x')
        ttk.Button(header,text='Отмена',style='Header.Quiet.TButton',command=self.cancel_youtube_dialog).grid(row=0,column=2)
        frame = ttk.Frame(window,padding=(self.px(22),self.px(18)))
        frame.pack(fill='both',expand=True)
        frame.columnconfigure(0,weight=1)
        frame.rowconfigure(3,weight=1)
        self.label(frame,'Ссылка на видео',font=(FONTS['title'],16)).grid(row=0,column=0,sticky='w')
        self.youtube_url = tk.StringVar()
        entry_row = ttk.Frame(frame)
        entry_row.grid(row=2,column=0,sticky='ew')
        entry_row.columnconfigure(0,weight=1)
        self.youtube_entry = ttk.Entry(entry_row,textvariable=self.youtube_url,font=(FONTS['body'],11),width=1)
        self.youtube_entry.grid(row=0,column=0,sticky='ew')
        entry_row.grid_configure(pady=(self.px(8),self.px(9)))
        self.youtube_entry.bind('<Control-KeyPress>',self.youtube_keypress)
        self.youtube_entry.bind('<Shift-Insert>',lambda event:self.paste_youtube())
        self.youtube_paste_button = ttk.Button(entry_row,text='Вставить',style='Quiet.TButton',command=self.paste_youtube)
        self.youtube_paste_button.grid(row=0,column=1,sticky='ns',padx=(self.px(8),0))
        self.youtube_error = tk.StringVar()
        help_text = 'Если у видео есть субтитры, используем их. Иначе распознаем речь.'
        help_label = self.label(frame,text=help_text,
                                font=(FONTS['body'],10),foreground=MUTED,justify='left')
        help_label.grid(row=3,column=0,sticky='nw')
        def show_feedback(*_):
            error = self.youtube_error.get()
            help_label.configure(text=error or help_text,
                                 foreground=ERROR if error else MUTED)
        self.youtube_error.trace_add('write',show_feedback)
        buttons = ttk.Frame(frame)
        buttons.grid(row=4,column=0,sticky='ew',pady=(self.px(16),0))
        buttons.columnconfigure(0,weight=1)
        ttk.Button(buttons,text='Преобразовать в текст',style='Primary.TButton',
            command=self.submit_youtube).grid(row=0,column=0,sticky='ew')
        window.protocol('WM_DELETE_WINDOW',self.cancel_youtube_dialog)
        window.bind('<Escape>',lambda event:self.cancel_youtube_dialog())
        window.bind('<Control-KeyPress>',self.youtube_keypress)
        self.youtube_entry.bind('<Return>',lambda event:self.submit_youtube())
        dark_window(window)
        window.geometry(f'{self.width}x{max(window.winfo_reqheight(),self.px(263))}')
        def fit_dialog(event):
            help_label.configure(wraplength=max(1,event.width-self.px(44)))
            window.after_idle(update_dialog_minimum)
        def update_dialog_minimum():
            if window.winfo_exists():
                window.minsize(min(self.width,self.px(285)),window.winfo_reqheight())
        frame.bind('<Configure>',fit_dialog)
        update_dialog_minimum()
        window.grab_set()
        self.youtube_entry.focus_set()

    def youtube_keypress(self, event):
        # Windows virtual key V stays 86 in both English and Russian layouts.
        # Return break to prevent Tk's class binding from inserting it twice.
        if event.state & 4 and not event.state & (8 | 0x20000) and (event.keycode == 86 or event.keysym.lower() == 'v'):
            return self.paste_youtube()

    def paste_youtube(self):
        try:
            text = self.youtube_entry.clipboard_get()
        except tk.TclError:
            self.youtube_error.set('В буфере нет текста. Скопируйте ссылку и нажмите «Вставить».')
            return 'break'
        if self.youtube_entry.selection_present():
            self.youtube_entry.delete('sel.first','sel.last')
        self.youtube_entry.insert('insert',text.strip())
        self.youtube_error.set('')
        self.youtube_entry.focus_set()
        return 'break'

    def cancel_youtube_dialog(self):
        if self.youtube_window is not None:
            self.youtube_window.grab_release()
            self.youtube_window.destroy()
            self.youtube_window = None
            self.main_action_button().focus_set()

    def submit_youtube(self):
        try:
            url = canonical_url(self.youtube_url.get())
        except ValueError as error:
            self.youtube_error.set(str(error))
            self.youtube_entry.focus_set()
            return
        self.cancel_youtube_dialog()
        self.start_youtube(url)

    def start_youtube(self, url):
        if self.running:
            return
        try:
            url = canonical_url(url)
        except ValueError as error:
            self.status.set(str(error))
            return
        self.cancel = JobControl()
        control = self.cancel
        timestamps, speakers = self.text_timestamps.get(), self.speakers.get()
        label = 'YouTube_' + url.rsplit('=',1)[1]
        self.record_view = False
        self.source, self.result, self.file_mode = label, None, False
        self.source_kind, self.result_preview = 'youtube', False
        self.drive_url = ''
        self.export_path = None
        self.processing.begin(speakers=speakers,source=label,downloading=True)
        self.render_processing()
        self.show_main()
        self.set_state('downloading','Подключаюсь к YouTube…')
        def work():
            complete = {}
            def progress(event):
                if event.get('stage') == 'complete':
                    complete.update(event)
                else:
                    self.events.put(event)
            with temporary_youtube_audio(url,home=HOME,cancel=control,emit=self.events.put,prefer_captions=True) as source:
                if control.is_set():
                    raise Cancelled()
                captions = source.suffix == '.json'
                self.events.put({'stage':'youtube_processing','source':label,'captions':captions})
                result = run_pipeline(source,text_timestamps=timestamps,speakers=speakers and not captions,
                    cancel=control,emit=progress,source_kind='youtube',language='auto',
                    on_transcribed=lambda: source.unlink(missing_ok=True))
            warning = ''
            try:
                save_text_session(HOME,label,result)
            except (OSError,ValueError):
                warning = 'Текст готов. Не удалось запомнить его для следующего запуска.'
            self.events.put({**complete,'stage':'complete','folder':str(result),
                'source':label,'source_kind':'youtube','preview':False,'warning':warning})
        self.background(work)

    def background(self, action):
        def work():
            try:
                action()
            except Cancelled:
                self.events.put({'stage':'cancelled'})
            except Exception as error:
                self.events.put({'stage':'failed','message':str(error)})
        threading.Thread(target=work,daemon=False).start()

    def invoke_main_action(self, event):
        if not self.settings_visible:
            self.main_action_button().invoke()
        return 'break'

    def escape(self, event):
        if self.settings_visible:
            self.show_main()
        elif self.running:
            self.stop()
        elif self.record_view or self.file_mode:
            self.context_action()
        return 'break'

    def action(self):
        if self.settings_visible:
            return
        if self.state == 'recording':
            self.finish_recording()
        elif self.running:
            self.stop()
        elif self.record_view:
            self.start_recording()
        elif self.file_mode:
            self.start_conversion(language='auto')
        else:
            self.choose()

    def start_recording(self,assistant=False):
        if self.running:
            return
        self.record_view = False
        self.source_kind = 'file'
        self.result, self.source, self.file_mode = None, '', False
        self.drive_url=''
        self.coach_session = None
        self.coach_requested=assistant
        self.stop_after_start=False
        if self.coach_overlay:
            self.coach_overlay.close();self.coach_overlay=None
        self.reset_processing()
        self.set_state('starting','Подготавливаю запись экрана и звука…')
        if self.processing_visible:self.hide_processing()
        if assistant:
            from coach_overlay import CoachOverlay
            from coach_state import CoachState
            ui=self.coach_ui();ui.hide();ui.preparation='';ui.snapshot=None;ui.auth_attempted_session=None
            ui.context_draft='';ui.answer_values={};ui.visible_questions=();ui.pending_submission=None
            self.coach_overlay=CoachOverlay(self.root,ui.overlay_action)
            self.coach_overlay.render(CoachState('starting').snapshot(),health=dict(recording=False,caption='Запускаю запись…'))
            try:self.begin_coach()
            except Exception:self.coach_status.set('Помощник недоступен. Запись продолжается.')
            ui.show()
        def work():
            from recorder import Recorder
            self.recorder = Recorder(home=HOME)
            try:
                path = self.recorder.start()
            except Exception:
                self.recorder.close()
                self.recorder = None
                raise
            self.events.put({'stage':'recording','source':str(path)})
        self.background(work)

    def monitor_recording(self):
        self.monitor_stop = threading.Event()
        stop, recorder = self.monitor_stop, self.recorder
        def watch():
            while not stop.wait(0.75):
                try:
                    self.events.put({'stage':'recording_tick',**recorder.status()})
                except Exception as error:
                    self.events.put({'stage':'recording_tick','active':False,'error':str(error)})
                    return
        threading.Thread(target=watch,daemon=True).start()

    def finish_recording(self, convert=True):
        if self.state != 'recording':
            return
        self.monitor_stop.set()
        self.set_state('stopping','Завершаю сохранение видео…')
        if self.coach_overlay:self.coach_overlay.render(self.coach_overlay.snapshot,health=dict(caption='Сохраняю запись…'))
        recorder = self.recorder
        def work():
            path = finalize_recording(recorder)
            self.recorder = None
            if self.coach and self.coach.active:
                self.coach.stop(drain=convert)
            self.events.put({'stage':'recorded','source':str(path),'convert':convert})
        self.background(work)

    def start_conversion(self, *, language='ru'):
        if self.running:
            return
        if not self.source or not Path(self.source).is_file():
            self.status.set('Не удалось найти файл. Нажмите «К выбору записи» и укажите его заново.')
            return
        self.result = None
        self.export_path = None
        self.drive_url=''
        self.cancel = JobControl()
        control, source = self.cancel, Path(self.source).resolve()
        stamp = source_stamp(source)
        preview = bool(self.args.preview)
        start = parse_time(self.args.start) if preview else 0.0
        timestamps, speakers = self.text_timestamps.get(), self.speakers.get()
        self.processing.begin(speakers=speakers,source=source.name)
        self.set_state('processing','Начинаю обработку…')
        def work():
            complete = {}
            def progress(event):
                if event.get('stage') == 'complete':
                    complete.update(event)
                else:
                    self.events.put(event)
            result = run_pipeline(source,start=start,duration=60.0 if preview else None,
                text_timestamps=timestamps,speakers=speakers,cancel=control,emit=progress,language=language)
            warning = ''
            if not preview:
                try:
                    save_session(HOME,source,result,expected_stamp=stamp)
                except (OSError,ValueError):
                    warning = 'Текст готов. Не удалось сохранить связь с исходным файлом.'
            self.events.put({**complete,'stage':'complete','folder':str(result),
                             'source':str(source),'preview':preview,'warning':warning})
        self.background(work)

    def open_result(self):
        if self.result:
            try:
                path=self.export_path if self.export_path and self.export_path.is_file() else self.result/'transcript.txt'
                os.startfile(path)
            except OSError:
                self.status.set('Текст сохранён в папке results программы.')

    def connect_drive(self):
        if self.state == 'connecting':
            self.stop()
            return
        if self.running:
            return
        from google_auth import GoogleAuth
        auth = GoogleAuth(home=HOME)
        if not auth.status()['client_configured']:
            self.show_auth_setup()
            return
        self.io_cancel = JobControl()
        control=self.io_cancel
        self.preference_status.set('Войдите в Google-аккаунт в открывшемся браузере.')
        self.set_state('connecting','Ожидаю вход в Google через браузер…')
        self.connect_button.configure(text='Отменить вход',state='normal')
        def work():
            auth.connect(emit=self.events.put,cancel=control)
            self.events.put({'stage':'connected'})
        self.background(work)

    def open_drive_archive(self):
        if self.state == 'archive':
            self.stop()
            return
        if self.running or not self.drive_connected:
            return
        self.io_cancel = control = JobControl()
        self.preference_status.set('Открываю папку «Транскрипция» на Google Диске…')
        self.set_state('archive','Открываю общий архив…')
        def work():
            from drive_api import prepare_archive
            archive = prepare_archive(home=HOME,cancel=control,emit=self.events.put)
            self.events.put({'stage':'archive_opened',**archive})
        self.background(work)

    def can_upload_result(self):
        from drive_api import VIDEO_EXTENSIONS
        return bool(self.result and not self.result_preview and self.source_kind == 'file'
                    and Path(self.source).suffix.lower() in VIDEO_EXTENSIONS)

    def upload(self):
        if self.running or not self.can_upload_result():
            return
        if self.drive_url:
            webbrowser.open(self.drive_url)
            return
        session = load_session_data(HOME)
        if session and session.get('kind') == 'youtube':
            return
        if not session or (session['source'],session['result']) != (Path(self.source).resolve(),self.result.resolve()):
            self.status.set('Видео или текст изменились. Сначала обработайте выбранный файл заново.')
            return
        from google_auth import GoogleAuth
        if not GoogleAuth(home=HOME).status()['connected']:
            self.show_settings()
            self.preference_status.set('Войдите через Google. Затем вернитесь и нажмите отправку.')
            return
        source,result = Path(self.source),self.result
        self.io_cancel = JobControl()
        control = self.io_cancel
        self.set_state('uploading','Готовлю видео и обезличенный текст к загрузке…')
        def work():
            from drive_api import upload_meeting
            uploaded = upload_meeting(source,result,home=HOME,cancel=control,emit=self.events.put,
                expected_source_stamp=session['source_stamp'],expected_text_sha256=session['text_sha256'])
            self.events.put({'stage':'uploaded',**uploaded})
        self.background(work)

    def stop(self):
        if self.state == 'recording':
            self.finish_recording()
        elif self.state == 'processing':
            accepted = self.cancel.set()
            if accepted:
                self.processing.abort('stopping')
                self.render_processing()
            self.status.set('Останавливаю обработку…' if accepted else 'Результат уже сохранён…')
            self.go.configure(state='disabled')
        elif self.state == 'downloading':
            accepted = self.cancel.set()
            self.processing.abort('stopping')
            self.render_processing()
            self.status.set('Останавливаю загрузку…' if accepted else 'Текст уже сохранён…')
            self.go.configure(state='disabled')
        elif self.state in ('uploading','connecting','archive'):
            accepted=self.io_cancel.set()
            completed = {'connecting':'Вход уже завершён…','uploading':'Загрузка уже завершена…','archive':'Папка уже готова…'}
            message='Останавливаю…' if accepted else completed[self.state]
            self.status.set(message)
            if self.state=='connecting':
                self.preference_status.set(message)
                self.connect_button.configure(state='disabled')
            elif self.state=='archive':
                self.preference_status.set(message)
                self.drive_archive_button.configure(state='disabled')
            self.go.configure(state='disabled')

    def close(self):
        self.closing = True
        if self.coach_window:self.coach_window.close()
        if self.coach_overlay:self.coach_overlay.close();self.coach_overlay=None
        if self.state == 'recording':
            self.finish_recording(convert=False)
        elif self.running:
            self.stop()
        else:
            self.root.destroy()

    def cancel_poll(self):
        if self.poll_job:
            try:self.root.after_cancel(self.poll_job)
            except tk.TclError:pass
            self.poll_job=None

    def root_destroyed(self,event):
        if event.widget is self.root:
            self.destroyed=True;self.cancel_poll()

    def terminal(self, event):
        stage, prior = event['stage'], self.state
        if stage == 'complete':
            try:
                folder,_ = checked_result(HOME,event['folder'])
                final_text = (folder/'transcript.txt').read_text(encoding='utf-8-sig')
            except (OSError,ValueError,TypeError,KeyError):
                stage = 'failed'
                event = {'stage':'failed','message':'Не удалось прочитать готовый обезличенный текст.'}
            else:
                self.processing.finish(final_text)
        if stage in ('failed','cancelled') and prior in ('processing','downloading'):
            self.processing.abort(stage)
        self.render_processing()
        self.set_state('idle')
        self.connect_button.configure(state='normal')
        if stage == 'complete':
            self.source,self.result,self.file_mode = event['source'],Path(event['folder']),False
            self.source_kind = event.get('source_kind','file')
            self.result_preview = event.get('preview',False)
            warning=event.get('warning','')
            self.export_path=None
            try:
                self.refresh_result_export()
            except (OSError,ValueError,TypeError):
                warning=warning or 'Текст готов в results. Локальная копия не сохранена; повторите выбор формата в настройках.'
            self.status.set(warning or 'Готово. Текст сохранён в папке «Транскрипции».')
            if not self.args.no_open and not self.closing:
                self.open_result()
        elif stage == 'uploaded':
            if event.get('remote_verified') is True:
                self.drive_url=event['folder_url']
                self.status.set('Видео и обезличенный текст загружены на Google Диск.')
            else:
                self.status.set('Не удалось подтвердить загрузку. Повторите отправку.')
        elif stage == 'connected':
            self.drive_url=''
            self.preference_status.set('Google Диск подключён. Отправка запускается отдельно.')
            self.status.set('Google Диск подключён. Можно отправить готовую запись.')
        elif stage == 'archive_opened':
            message = 'Общая папка «Транскрипция» готова. Выберите её на телефоне.'
            self.preference_status.set(message)
            self.status.set(message)
            if not self.closing:
                webbrowser.open(event['folder_url'])
        elif stage == 'failed':
            if prior=='starting':
                if self.coach_overlay:self.coach_overlay.close();self.coach_overlay=None
                if self.coach and self.coach.active:self.background(lambda:self.coach.stop(drain=False))
                if self.coach_window:self.coach_window.hide()
            if prior in ('processing','stopping'):
                self.file_mode = bool(self.source) and self.source_kind != 'youtube'
            message = 'Не удалось завершить: '+event.get('message','Ошибка')[:220]
            self.status.set(message)
            self.preference_status.set(message if prior in ('connecting','archive') else '')
            self.status_label.configure(foreground=ERROR)
        elif stage == 'cancelled':
            self.status.set('YouTube: обработка отменена, временное аудио удалено.' if prior=='downloading' or self.source_kind=='youtube' else
                            'Загрузка остановлена. Повторная отправка продолжит её.' if prior=='uploading' else
                            'Отменено. Локальная запись сохранена.' if self.source else 'Отменено.')
            if prior=='connecting':
                self.preference_status.set('Вход отменён.')
            elif prior=='archive':
                self.preference_status.set('Открытие архива отменено.')
            if prior == 'processing':
                self.file_mode = bool(self.source) and self.source_kind != 'youtube'
        self.refresh_controls()
        if stage == 'complete':
            self.main_action_button().focus_set()
        self.update_drive_status()
        if self.closing or (self.args.exit_after_run and stage in ('complete','failed','cancelled')):
            self.root.after(100,self.root.destroy)
        return event

    def poll(self):
        self.cancel_poll()
        while not self.events.empty():
            event = self.events.get()
            stage = event.get('stage')
            if stage and stage.startswith('coach_'):
                self.coach_event(event)
            elif stage in ('complete','failed','cancelled','uploaded','connected','archive_opened'):
                event = self.terminal(event)
            elif stage == 'youtube_processing' and self.state == 'downloading':
                if self.cancel.is_set() or self.closing:
                    continue
                self.source,self.result,self.file_mode = event['source'],None,True
                self.source_kind, self.file_mode = 'youtube', False
                self.result_preview = False
                self.drive_url = ''
                if event.get('captions'):
                    self.processing.speakers_pending = False
                    self.processing.update({'stage':'privacy_loading'})
                    self.set_state('processing','Субтитры получены. Обезличиваю текст…')
                else:
                    self.processing.update({'stage':'decoding'})
                    self.set_state('processing','Преобразую аудио в текст…')
            elif stage in DOWNLOAD_STAGES and self.state == 'downloading' and not self.cancel.is_set():
                self.processing.update(event)
                self.render_processing()
                total = event.get('total_bytes',0)
                downloaded = event.get('downloaded_bytes',0)
                if stage == 'youtube_downloading' and total > 0:
                    percent = min(100,max(0,100*downloaded/total))
                    self.progress.stop(); self.indeterminate=False
                    self.progress.configure(mode='determinate',value=percent)
                    self.status.set(f'Скачиваю аудио с YouTube · {percent:.0f}%')
                else:
                    if not self.indeterminate:
                        self.progress.configure(mode='indeterminate')
                        self.progress.start(12); self.indeterminate=True
                    self.status.set(DOWNLOAD_STAGES[stage])
            elif stage == 'recording':
                self.source = event['source']
                self.set_state('recording','Запись идёт · 00:00')
                if self.coach_overlay:self.coach_overlay.set_recording(True,0)
                if self.closing or self.stop_after_start:
                    self.finish_recording(convert=False)
                else:
                    self.monitor_recording()
                    try:self.begin_coach()
                    except Exception:
                        self.status.set('Запись идёт. Для проверки помощника нажмите «Открыть помощника».')
            elif stage == 'recorded':
                if self.coach_overlay:self.coach_overlay.close();self.coach_overlay=None
                if self.coach_window:self.coach_window.hide()
                self.source,self.file_mode = event['source'],True
                self.set_state('idle','Видео сохранено.')
                if self.closing:
                    self.root.after(100,self.root.destroy)
                elif event.get('convert'):
                    self.start_conversion()
            elif stage == 'recording_tick' and self.state == 'recording':
                if not event.get('active'):
                    self.monitor_stop.set()
                    recorder = self.recorder
                    self.set_state('stopping','Проверяю остановившуюся запись…')
                    def finish_failed(rec=recorder, message=event.get('error') or 'Запись неожиданно остановилась. Видео осталось в папке recordings.'):
                        try:
                            rec.close()
                        finally:
                            self.recorder = None
                            if self.coach and self.coach.active:self.coach.stop(drain=False)
                        raise RuntimeError(message)
                    self.background(finish_failed)
                else:
                    seconds = int(event.get('seconds',0))
                    elapsed = f'{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}' if seconds>=3600 else f'{seconds//60:02}:{seconds%60:02}'
                    self.status.set(f'Запись идёт · {elapsed} · {event.get("bytes",0)/1_000_000:.0f} МБ')
                    if self.coach_overlay:self.coach_overlay.set_recording(True,seconds)
            elif (stage in STAGES or stage == 'text_preview') and self.state == 'processing' and not self.cancel.is_set():
                self.processing.update(event)
                if stage in STAGES:
                    self.status.set(STAGES[stage])
                self.render_processing()
            elif stage == 'drive_uploading' and self.state == 'uploading' and event.get('total_bytes'):
                percent = min(100,100*event.get('uploaded_bytes',0)/event['total_bytes'])
                self.progress.stop(); self.indeterminate=False
                self.progress.configure(mode='determinate',value=percent)
                self.status.set(f'Загружаю видео и текст на Google Диск · {percent:.0f}%')
            elif stage == 'drive_verifying' and self.state == 'uploading':
                self.status.set('Проверяю загруженные файлы…')
            elif stage == 'drive_retrying' and self.state == 'uploading':
                self.status.set('Связь прервалась. Повторяю загрузку…')
            if self.args.status_file:
                try:
                    path = Path(self.args.status_file).resolve()
                    if path.is_relative_to(HOME.resolve()):
                        path.parent.mkdir(parents=True,exist_ok=True)
                        path.write_text(json.dumps(safe_status_event(event),ensure_ascii=False),encoding='utf-8')
                except OSError:
                    pass  # Optional diagnostics must never stop live updates or cleanup.
        if not self.destroyed:self.poll_job=self.root.after(100,self.poll)


def main():
    parser = argparse.ArgumentParser(description='Транскрипция')
    parser.add_argument('--file')
    parser.add_argument('--preview',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--start',default='00:05:00',help=argparse.SUPPRESS)
    parser.add_argument('--autorun',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--exit-after-run',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--status-file',help=argparse.SUPPRESS)
    parser.add_argument('--no-open',action='store_true',help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError,OSError):
        pass
    load_private_fonts()
    root = tk.Tk()
    App(root,args)
    root.mainloop()


if __name__ == '__main__':
    main()
