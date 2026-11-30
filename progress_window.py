"""Embedded, bounded live preview. Raw drafts never leave the in-memory model."""
import math
import tkinter as tk
from tkinter import ttk
import home_view as home
from ui_controls import section_header, text_surface


class ProgressPanel:
    def __init__(self, parent, model, *, fonts, px, on_hide):
        self.model = model
        self.on_hide = on_hide
        self.frame = self.window = frame = ttk.Frame(parent)
        frame.columnconfigure(1,weight=1)
        frame.rowconfigure(1,weight=1)
        tk.Frame(frame,bg=home.RULE,width=px(1)).grid(row=0,column=0,rowspan=3,sticky='ns')
        header = section_header(frame,'Ход обработки','\ue9d9',fonts,px)
        header.grid(row=0,column=1,sticky='ew')
        ttk.Button(header,text='Скрыть',style='Header.Quiet.TButton',command=self.hide).grid(row=0,column=2)

        content = ttk.Frame(frame,padding=(px(18),px(14)))
        content.grid(row=1,column=1,sticky='nsew')
        content.columnconfigure(0,weight=1)
        content.rowconfigure(4,weight=1)
        self.source = tk.StringVar(frame)
        self.source_label = ttk.Label(content,textvariable=self.source,foreground=home.MUTED,font=(fonts['body'],10))
        self.source_label.grid(row=0,column=0,sticky='ew',pady=(0,px(4)))
        status = ttk.Frame(content)
        status.grid(row=1,column=0,sticky='ew')
        status.columnconfigure(0,weight=1)
        self.stage = tk.StringVar(frame)
        stage_label = ttk.Label(status,textvariable=self.stage,font=(fonts['title'],14))
        stage_label.grid(row=0,column=0,sticky='w')
        self.percent = tk.StringVar(frame)
        percent_label = ttk.Label(status,textvariable=self.percent,foreground=home.ACCENT,font=(fonts['medium'],13))
        percent_label.grid(row=0,column=1,sticky='e',padx=(px(8),0))
        self.bar = ttk.Progressbar(content,style='Slim.Horizontal.TProgressbar',maximum=100)
        self.bar.grid(row=2,column=0,sticky='ew',pady=(px(8),px(4)))
        self.text_state = tk.StringVar(frame)
        self.preview_label = ttk.Label(content,textvariable=self.text_state,font=(fonts['medium'],11))
        self.preview_label.grid(row=3,column=0,sticky='w',pady=(px(12),px(6)))
        body = tk.Frame(content, bg=home.SURFACE)
        body.grid(row=4,column=0,sticky='nsew')
        body.columnconfigure(0,weight=1)
        body.rowconfigure(0,weight=1)
        background = tk.Canvas(body, bg=home.SURFACE, highlightthickness=0)
        background.px = px
        background.place(x=0, y=0, relwidth=1, relheight=1)
        def draw_background(event):
            background.delete('all')
            radius = min(px(12), event.width/2, event.height/2)
            home.rounded_box(background, 0, 0, event.width, event.height, radius, home.HISTORY)
        background.bind('<Configure>', draw_background)
        text_style = text_surface(fonts,px,12)
        text_style.update(highlightthickness=0, padx=px(6), pady=px(3))
        self.text = tk.Text(body,wrap='word',width=1,height=1,state='disabled',undo=False,
            **text_style, spacing1=px(2),spacing3=px(5),exportselection=False)
        self.text.grid(row=0,column=0,sticky='nsew',padx=(px(8),0),pady=px(8))
        scrollbar = ttk.Scrollbar(body,orient='vertical',command=self.text.yview)
        scrollbar.grid(row=0,column=1,sticky='ns',padx=(0,px(6)),pady=px(10))
        self.text.configure(yscrollcommand=scrollbar.set)
        self.empty = tk.Label(self.text,bg=home.HISTORY,fg=home.MUTED,font=(fonts['body'],11),
                              justify='center',wraplength=px(240),text='')
        self.hint = tk.StringVar(frame)
        self.hint_label = ttk.Label(content,textvariable=self.hint,foreground=home.MUTED,font=(fonts['body'],9))
        self.hint_label.grid(row=5,column=0,sticky='ew',pady=(px(8),0))

        self.log_body = log_body = tk.Frame(frame,bg=home.HEADER,padx=px(18),pady=px(10))
        log_body.grid(row=2,column=1,sticky='ew')
        log_body.columnconfigure(0,weight=1)
        self.log_heading = tk.Label(log_body,text='Этапы обработки',bg=home.HEADER,fg=home.INK,font=(fonts['medium'],10))
        self.log_heading.grid(row=0,column=0,sticky='w',pady=(0,px(4)))
        self.log = tk.Text(log_body,wrap='word',width=1,height=3,state='disabled',undo=False,
            font=(fonts['body'],9),background=home.HEADER,foreground=home.MUTED,
            selectbackground='#345561',selectforeground='#ffffff',relief='flat',borderwidth=0,
            highlightthickness=0,exportselection=False)
        self.log.grid(row=1,column=0,sticky='ew')
        log_scroll = ttk.Scrollbar(log_body,orient='vertical',command=self.log.yview)
        log_scroll.grid(row=1,column=1,sticky='ns')
        self.log.configure(yscrollcommand=log_scroll.set)
        def wrap(event):
            available = max(px(110),event.width-px(42))
            for label in (self.hint_label,self.source_label,self.preview_label,self.empty):
                label.configure(wraplength=available)
            stage_label.configure(wraplength=max(px(80),available-percent_label.winfo_reqwidth()-px(8)))
        frame.bind('<Configure>',wrap)
        self._text_version = self._generation = -1
        self._displayed_chars = 0
        self._trimmed_chars = 0
        self._history = None
        self._stream_job = None
        self._stream_step = 1
        frame.bind('<Destroy>',self._destroyed,add='+')
        self.render()

    def show(self):
        self.frame.grid(row=0,column=1,sticky='nsew')
        self.render(immediate=True)

    def hide(self):
        self.on_hide()
        return 'break'

    def collapse(self):
        self._cancel_stream()
        self.frame.grid_remove()

    def _cancel_stream(self):
        if self._stream_job is not None:
            self.frame.after_cancel(self._stream_job)
            self._stream_job = None

    def _destroyed(self, event):
        if event.widget is self.frame:
            self._cancel_stream()

    def render(self, *, immediate=False):
        model = self.model
        self.percent.set('' if model.stage == 'idle' else model.percent_label)
        self.stage.set(model.caption)
        self.source.set(model.source)
        if model.source:
            self.source_label.grid()
        else:
            self.source_label.grid_remove()
        self.bar.configure(value=model.percent)
        if model.stage == 'idle' or model.live_mode:
            self.bar.grid_remove()
        else:
            self.bar.grid()
        history = '\n'.join(model.history)
        if history != self._history:
            if history:
                self.log_body.grid()
            else:
                self.log_body.grid_remove()
            self.log.configure(state='normal')
            self.log.delete('1.0','end')
            self.log.insert('1.0',history)
            self.log.configure(state='disabled')
            self.log.see('end')
            self._history = history
        if model.live_mode:
            self.text_state.set('Живая обезличенная расшифровка')
            note='После встречи программа обработает полную запись.'
        elif model.anonymized:
            self.text_state.set('Обезличенный текст')
            note = 'Текст сохраняется в файл.' if model.active else 'Готовый текст можно открыть в главном окне.'
        elif model.active:
            self.text_state.set('Черновик · данные ещё не скрыты' if model.text else 'Ожидаю первый фрагмент текста')
            note = 'В файл попадёт только обезличенный текст.'
            if model.speakers_pending:
                note = 'Метки спикеров появятся после распознавания. ' + note
        else:
            self.text_state.set('Текст появится здесь' if model.stage == 'idle' else 'Предпросмотр очищен')
            note = 'Начните запись, выберите файл или укажите ссылку YouTube.' if model.stage == 'idle' else 'Можно запустить обработку снова.'
        if model.truncated:
            note = 'Показан последний фрагмент. ' + note
        self.hint.set(note)
        if model.text:
            self.empty.place_forget()
        else:
            self.empty.configure(text=self.text_state.get())
            self.text_state.set('Текст записи')
            self.empty.place(relx=.5,rely=.5,anchor='center')
        draft = model.active and model.text and not (model.anonymized or model.live_mode)
        self.preview_label.configure(foreground='#f0c993' if draft else home.INK)
        if self._text_version == model.text_version:
            return
        immediate = (immediate or not model.active or not self.frame.winfo_ismapped()
                     or self._generation != model.text_generation or self._trimmed_chars != model.trimmed_chars)
        if immediate:
            self._cancel_stream()
            self._render_text(len(model.text))
        elif self._stream_job is None:
            # Reveal a new chunk over at most ~300 ms; inference never waits for UI.
            self._stream_step = max(48,math.ceil((len(model.text)-self._displayed_chars)/10))
            self._stream_tick()

    def _stream_tick(self):
        self._stream_job = None
        model = self.model
        if not model.active or self._generation != model.text_generation or self._trimmed_chars != model.trimmed_chars:
            self.render(immediate=True)
            return
        target = min(len(model.text),self._displayed_chars+self._stream_step)
        self._render_text(target)
        if target < len(model.text):
            self._stream_job = self.frame.after(30,self._stream_tick)

    def _render_text(self, target):
        model = self.model
        follow = self.text.yview()[1] >= .995
        self.text.configure(state='normal')
        if self._generation != model.text_generation:
            self.text.delete('1.0','end')
            self.text.insert('1.0',model.text[:target])
            # A completed result starts at its beginning; a new/retried draft at its end.
            self.text.yview_moveto(0 if model.anonymized else 1)
        else:
            removed = model.trimmed_chars-self._trimmed_chars
            if removed:
                self.text.mark_set('reading_position','@0,0')
                self.text.mark_gravity('reading_position','left')
                self.text.delete('1.0',f'1.0+{min(removed,self._displayed_chars)}c')
            retained = max(0,self._displayed_chars-removed)
            self.text.insert('end',model.text[retained:target])
            if follow:
                self.text.see('end')
            elif removed:
                self.text.yview('reading_position')
        self.text.configure(state='disabled')
        self._displayed_chars = target
        self._trimmed_chars = model.trimmed_chars
        self._generation = model.text_generation
        self._text_version = model.text_version if target == len(model.text) else -1
