"""Preparation, official account, source review, evidence and manual corrections."""
import json
import threading
import time
import tkinter as tk
from tkinter import ttk,filedialog
import webbrowser
import uuid
from coach_types import CoachConfig,ITEMS,STATUSES
from coach_backend import CoachBackend,AuthRequired
from coach_knowledge import KnowledgeStore
from coach_runtime import optional_dependencies
from pipeline import Settings
from preferences import save_settings
import home_view as home
from ui_controls import dark_window, section_header, text_surface


class CoachWindow:
    def __init__(self,app):
        self.app=app;self.root=app.root;self.window=None;self.cancel=threading.Event()
        self.knowledge=KnowledgeStore(app.preferences_path.parent/'coaching/library')
        self.preparation='';self.snapshot=None;self.last_health='';self.draft_id=None;self.document_id=None
        self.enabled=tk.BooleanVar(value=True)
        self.library_window=self.details_window=None
        self.status=tk.StringVar(value='');self.usage=tk.StringVar(value='')
        self.account=None;self.connected=False;self.busy=False;self.rules_cursor=dict(page=1,offset=0)
        self.auth_attempted_session=None
        self.answer_values={};self.visible_questions=();self.pending_submission=None
        self.context_draft='';self.item_ids=[]

    def config(self):
        p=self.app.preferences
        return CoachConfig(enabled=self.enabled.get(),model_id=p.get('coach_model','gpt-5.6-luna'),
            profile_id=p.get('coach_profile','mom-test'),profile_version=p.get('coach_profile_version',1),
            session_tokens=p.get('coach_session_tokens',150000))

    def context(self):
        if self.window and self.window.winfo_exists():
            return self.prep.get('1.0','end-1c')
        return self.preparation

    def show(self):
        if self.window and self.window.winfo_exists():self.window.deiconify();self.window.lift();self.refresh_context();return
        w=self.window=tk.Toplevel(self.root);w.title('Контекст встречи');w.configure(bg=home.SURFACE)
        w.geometry(f'{min(self.app.px(480),w.winfo_screenwidth()-80)}x{min(self.app.px(540),w.winfo_screenheight()-100)}')
        w.minsize(min(self.app.px(420),w.winfo_screenwidth()-80),self.app.px(400))
        w.transient(self.root);w.protocol('WM_DELETE_WINDOW',self.hide)
        header = section_header(w,'Контекст встречи','\ue8bd',self.app.fonts,self.app.px)
        header.pack(fill='x')
        ttk.Button(header,text='Закрыть',style='Header.Quiet.TButton',command=self.hide).grid(row=0,column=2)
        frame=ttk.Frame(w,padding=self.app.px(16));frame.pack(fill='both',expand=True)
        controls=ttk.Frame(frame);controls.pack(side='bottom',fill='x',pady=(10,0))
        ttk.Button(controls,text='Отправить',style='Primary.TButton',command=self.apply_context).pack(side='right')
        ttk.Label(frame,text='Как агент понимает встречу',font=(self.app.fonts['title'],13)).pack(anchor='w')
        understanding=ttk.Frame(frame);understanding.pack(fill='both',expand=True,pady=(8,10))
        self.agent_view=tk.Text(understanding,height=4,wrap='word',**text_surface(self.app.fonts,self.app.px))
        scroll=ttk.Scrollbar(understanding,orient='vertical',command=self.agent_view.yview)
        scroll.pack(side='right',fill='y');self.agent_view.pack(side='left',fill='both',expand=True)
        self.agent_view.configure(state='disabled',yscrollcommand=scroll.set)
        self.question_frame=ttk.Frame(frame);self.question_frame.pack(fill='x')
        ttk.Label(frame,text='Дополнить контекст',font=('IBM Plex Sans Medium',10)).pack(anchor='w',pady=(6,4))
        self.prep=tk.Text(frame,height=3,wrap='word',undo=True,**text_surface(self.app.fonts,self.app.px))
        self.prep.pack(fill='x')
        self.prep.insert('1.0',self.context_draft)
        ttk.Label(frame,textvariable=self.status,wraplength=self.app.px(430),foreground='#a7b2c3',font=('IBM Plex Sans',9)).pack(fill='x',pady=(6,0))
        self.visible_questions=();self.refresh_context()
        w.bind('<Control-Return>',lambda e:self.apply_context());w.bind('<Escape>',lambda e:self.hide())
        self.prep.focus_set()
        dark_window(w)

    def refresh_context(self):
        if not self.window or not self.window.winfo_exists():return
        snapshot=self.snapshot or {};lines=[]
        lines+=['Сейчас: '+(snapshot.get('stage') or 'Знакомимся с контекстом'),'']
        lines+=[snapshot.get('summary') or 'Добавьте контекст встречи. Агент составит первые приоритеты и уточнит их по разговору.']
        if snapshot.get('interpretation'):lines+=['','Оценка и следующий фокус:',snapshot['interpretation']]
        hints=[h for h in snapshot.get('hints',[]) if h.get('problem_id')==snapshot.get('current_problem_id')]
        if hints:lines+=['','Предложение для разговора:',hints[-1]['question']]
        current=snapshot.get('problems',{}).get(snapshot.get('current_problem_id'),{})
        if current.get('checkpoints'):
            lines+=['','Рабочий список:']
            for point in current['checkpoints'].values():
                lines.append(('В истории · ' if point.get('retired') else STATUSES[point['status']]+' · ')+point['title'])
                if point.get('reason'):lines.append('  '+point['reason'])
                for e in point['evidence'][-1:]:lines.append('  Основание: «'+e['quote']+'»')
        if snapshot.get('updates'):lines+=['','Новые выводы:']+[v['text'] for v in snapshot['updates'][-3:]]
        if snapshot.get('owner_notes'):lines+=['','Ваши дополнения:']+snapshot['owner_notes'][-2:]
        position=self.agent_view.yview();self.agent_view.configure(state='normal');self.agent_view.delete('1.0','end')
        self.agent_view.insert('1.0','\n'.join(lines));self.agent_view.configure(state='disabled')
        if position:self.agent_view.yview_moveto(position[0])
        answered=set(snapshot.get('answered_question_ids',[]))
        desired=[]
        for ident,(question,value) in self.answer_values.items():
            if value.get().strip():desired.append((ident,question))
        for question in snapshot.get('questions',[]):
            ident=question['id']
            if ident not in answered and ident not in {i for i,q in desired}:desired.append((ident,question['question']))
        desired=tuple(desired[:2])
        if desired!=self.visible_questions:
            for child in self.question_frame.winfo_children():child.destroy()
            if desired:ttk.Label(self.question_frame,text='Уточнения агента — можно ответить здесь',font=('IBM Plex Sans Medium',10)).pack(anchor='w',pady=(0,4))
            for ident,question in desired:
                if ident not in self.answer_values:self.answer_values[ident]=(question,tk.StringVar())
                ttk.Label(self.question_frame,text=question,wraplength=self.app.px(430),font=('IBM Plex Sans',9)).pack(anchor='w')
                ttk.Entry(self.question_frame,textvariable=self.answer_values[ident][1],font=('IBM Plex Sans',10)).pack(fill='x',pady=(2,6))
            self.visible_questions=desired

    def apply_context(self):
        if self.busy:self.status.set('Дополнение ещё обрабатывается.');return
        text=self.context();coach=self.app.coach
        answers=[dict(id=ident,question=question,answer=self.answer_values[ident][1].get().strip())
            for ident,question in self.visible_questions if self.answer_values[ident][1].get().strip()]
        if not text.strip() and not answers:return
        if not coach or not coach.active:self.status.set('Начните встречу кнопкой в главном окне.');return
        ident=uuid.uuid4().hex;self.pending_submission=(ident,text,answers)
        self.status.set('Обезличиваю дополнение…')
        def send():
            coach.update_context(text,answers)
            self.app.events.put(dict(stage='coach_context_applied',submission_id=ident))
        self._work(send)

    def show_library(self):
        if self.library_window and self.library_window.winfo_exists():self.library_window.lift();return
        optional_dependencies()
        w=self.library_window=tk.Toplevel(self.root);w.title('Литература помощника');w.configure(bg=home.SURFACE)
        w.geometry(f'{min(self.app.px(660),w.winfo_screenwidth()-80)}x{min(self.app.px(500),w.winfo_screenheight()-100)}')
        w.minsize(self.app.px(300), min(self.app.px(290),w.winfo_screenheight()-100))
        section_header(w,'Литература помощника','\ue736',self.app.fonts,self.app.px).pack(fill='x')
        frame=ttk.Frame(w,padding=self.app.px(16));frame.pack(fill='both',expand=True)
        sources=ttk.Frame(frame);sources.pack(fill='x')
        buttons=[]
        for label,command in [('Импорт PDF / TXT',self.import_source),('Получить правила',self.generate_rules),('Активировать',self.activate)]:
            style = 'Primary.TButton' if command == self.import_source else 'Quiet.TButton'
            button=ttk.Button(sources,text=label,style=style,command=command)
            button.grid(row=0,column=len(buttons),sticky='w',padx=(0,8))
            buttons.append(button)
        def fit_actions(event):
            widths = [button.winfo_reqwidth()+8 for button in buttons]
            columns = 3 if sum(widths)<=event.width else 2 if sum(widths[:2])<=event.width else 1
            for index,button in enumerate(buttons):
                button.grid_configure(row=index//columns,column=index%columns,pady=(0,4 if columns<3 else 0))
        sources.bind('<Configure>',fit_actions)
        ttk.Label(frame,text='Профиль правил',font=(self.app.fonts['medium'],11)).pack(anchor='w',pady=(self.app.px(12),0))
        self.profile=ttk.Combobox(frame,state='readonly');self.profile.pack(fill='x',pady=10)
        self.profile.bind('<<ComboboxSelected>>',lambda e:self.select_profile())
        self.rule_text=tk.Text(frame,wrap='word',height=1,**text_surface(self.app.fonts,self.app.px));self.rule_text.pack(fill='both',expand=True)
        ttk.Label(frame,textvariable=self.status,wraplength=self.app.px(610),foreground=home.MUTED).pack(fill='x',pady=8)
        self.refresh_profiles()
        dark_window(w)

    def show_details(self):
        if self.details_window and self.details_window.winfo_exists():self.details_window.lift();return
        w=self.details_window=tk.Toplevel(self.root);w.title('Факты встречи');w.configure(bg=home.SURFACE)
        w.geometry(f'{min(self.app.px(620),w.winfo_screenwidth()-80)}x{min(self.app.px(480),w.winfo_screenheight()-100)}')
        w.minsize(self.app.px(305), min(self.app.px(300),w.winfo_screenheight()-100))
        section_header(w,'Факты встречи','\ue8a5',self.app.fonts,self.app.px).pack(fill='x')
        frame=ttk.Frame(w,padding=self.app.px(16));frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='Тема встречи',font=(self.app.fonts['medium'],11)).pack(anchor='w',pady=(0,4))
        self.problems=ttk.Combobox(frame,state='readonly');self.problems.pack(fill='x')
        self.problems.bind('<<ComboboxSelected>>',lambda e:self.render_details())
        self.details=tk.Text(frame,wrap='word',height=1,**text_surface(self.app.fonts,self.app.px));self.details.pack(fill='both',expand=True,pady=8)
        edit=ttk.Frame(frame);edit.pack(fill='x')
        self.item=ttk.Combobox(edit,values=[],state='readonly',width=12);self.item.pack(side='left',fill='x',expand=True)
        self.status_choice=ttk.Combobox(edit,values=list(STATUSES.values()),state='readonly',width=15);self.status_choice.current(1);self.status_choice.pack(side='left',padx=8)
        ttk.Label(frame,text='Причина исправления',font=(self.app.fonts['medium'],10)).pack(anchor='w',pady=(8,0))
        self.reason=ttk.Entry(frame);self.reason.pack(fill='x',pady=8)
        ttk.Button(frame,text='Исправить',style='Primary.TButton',command=self.correct).pack(anchor='e')
        self.render_details()
        dark_window(w)

    def _work(self,operation):
        if self.busy:
            if self.window and self.window.winfo_exists():self.status.set('Предыдущее действие ещё выполняется.')
            return
        self.busy=True
        def work():
            try:operation()
            except Exception as error:
                message=str(error) if isinstance(error,(AuthRequired,ValueError)) else 'Действие не завершено. Проверьте вход, бюджет и локальные модели.'
                self.app.events.put(dict(stage='coach_ui',message=message))
            finally:self.app.events.put(dict(stage='coach_ui_idle'))
        threading.Thread(target=work,daemon=True).start()

    def connect(self):
        if self.account:return
        self.status.set('Проверяю официальный вход…')
        model=self.config().model_id
        def operation():
            backend=self.account=CoachBackend(model)
            try:
                try:backend.connect(self.cancel)
                except AuthRequired:
                    result=backend.login(self.cancel)
                    self.app.events.put(dict(stage='coach_login',url=result['authUrl']))
                    deadline=time.monotonic()+600
                    while not self.cancel.wait(2):
                        data=backend._rpc('account/read',dict(refreshToken=False),self.cancel)
                        if (data.get('account') or {}).get('type') in ('chatgpt','chatgptAuthTokens'):break
                        if time.monotonic()>deadline:raise AuthRequired('Время входа истекло. Нажмите «Подключить ChatGPT» снова.')
                if not self.cancel.is_set():self.app.events.put(dict(stage='coach_connected'))
            finally:backend.close();self.account=None
        def run():
            try:operation()
            except Exception:
                self.app.events.put(dict(stage='coach_ui',message='Вход не завершён. Повторите его в настройках.'))
        threading.Thread(target=run,daemon=True).start()

    def import_source(self):
        path=filedialog.askopenfilename(parent=self.library_window,title='Добавить литературу',filetypes=[('Текстовые PDF и TXT','*.pdf *.txt')])
        if not path:return
        def operation():
            reference=self.knowledge.import_document(path)
            self.app.events.put(dict(stage='coach_imported',reference=reference))
        self._work(operation)

    def generate_rules(self):
        if not self.document_id:self.status.set('Сначала импортируйте источник.');return
        if self.app.coach and self.app.coach.active:self.status.set('Генерация правил доступна после встречи.');return
        model=self.config().model_id
        document_id=self.document_id;cursor=self.rules_cursor
        if cursor is None:self.status.set('Все порции источника просмотрены. Выберите правила в черновике.');return
        try:prior_cards=json.loads(self.rule_text.get('1.0','end-1c')) if self.draft_id else []
        except ValueError:self.status.set('Сначала исправьте JSON текущего черновика.');return
        def operation():
            from coach_services import service_call
            excerpts,total,next_cursor=self.knowledge.excerpt_batch(document_id,cursor,3800)
            result=service_call(Settings(home=self.app.preferences_path.parent),'rules',json.dumps(excerpts,ensure_ascii=False),self.cancel,model)
            allowed={e['page'] for e in excerpts}
            if any(c['page_start'] not in allowed or c['page_end'] not in allowed for c in result['rules']):raise ValueError('Ссылка на непрочитанную страницу.')
            cards=list(prior_cards);seen={c['instruction'].casefold().strip() for c in cards}
            for index,card in enumerate(result['rules']):
                if card['instruction'].casefold().strip() not in seen:
                    card['id']=f'b{cursor["page"]}-{cursor["offset"]}-{index}'
                    cards.append(card);seen.add(card['instruction'].casefold().strip())
            identity=self.knowledge.save_draft(document_id,cards)
            self.app.events.put(dict(stage='coach_rules',draft_id=identity,rules=cards,coverage=len(excerpts),total=total,
                document_id=document_id,next_cursor=next_cursor))
        self.status.set('Готовлю черновик по ограниченной порции источника…');self._work(operation)

    def activate(self):
        if not self.draft_id:self.status.set('Сначала получите и просмотрите черновик.');return
        try:
            # Edits are reviewed as literal JSON, never evaluated as code.
            cards=json.loads(self.rule_text.get('1.0','end-1c'))
            identity=self.knowledge.save_draft(self.document_id,cards)
            self.knowledge.activate_profile(identity);self.refresh_profiles()
            self.status.set('Профиль сохранён. Выберите его для следующей встречи.')
        except (ValueError,KeyError,TypeError):self.status.set('Проверьте JSON правил и номера страниц.')

    def refresh_profiles(self):
        self.profile_refs=self.knowledge.profiles();self.profile['values']=[p['title'] for p in self.profile_refs]
        selected=next((i for i,p in enumerate(self.profile_refs) if p['id']==self.config().profile_id),0)
        self.profile.current(selected)
        self.rule_text.delete('1.0','end');self.rule_text.insert('1.0',json.dumps(self.knowledge.profile(**dict(profile_id=self.profile_refs[selected]['id'],version=self.profile_refs[selected]['version']))['rules'],ensure_ascii=False,indent=2))

    def select_profile(self):
        self.draft_id=None
        reference=self.profile_refs[self.profile.current()]
        self.app.preferences.update(coach_profile=reference['id'],coach_profile_version=reference['version'])
        save_settings(self.app.preferences_path,self.app.preferences);self.refresh_profiles()

    def render_details(self):
        if not self.snapshot or not self.details_window or not self.details_window.winfo_exists():return
        values=list(self.snapshot['problems']);selected=self.problems.current()
        self.problem_ids=values;self.problems['values']=[self.snapshot['problems'][p]['title'] for p in values]
        self.problems.current(max(0,min(selected,len(values)-1)))
        value=self.snapshot['problems'][values[self.problems.current()]]
        lines=[self.snapshot.get('summary',''),'']
        items=value.get('checkpoints',{})
        if not items and self.snapshot.get('checklist_version',1)<2:items=value['items']
        self.item_ids=list(items);self.item['values']=[v.get('title') or ITEMS.get(k,k) for k,v in items.items()]
        if self.item_ids:self.item.current(max(0,min(self.item.current(),len(self.item_ids)-1)))
        else:
            self.item.set('');lines.append('Агент создаст список по контексту и разговору.')
        for key,item in items.items():
            lines.append((item.get('title') or ITEMS.get(key,key))+' · '+STATUSES[item['status']]+(' · вручную' if item['manual'] else ''))
            if item['reason']:lines.append(item['reason'])
            for e in item['evidence']:lines.append(f'  {e["start_ms"]/1000:.1f} с · «{e["quote"]}»')
        lines+=['','Предложенные вопросы:']+[h['question'] for h in self.snapshot.get('hints',[])[-8:]]
        self.details.configure(state='normal');self.details.delete('1.0','end');self.details.insert('1.0','\n'.join(lines));self.details.configure(state='disabled')

    def correct(self):
        if not self.snapshot or not self.app.coach or not self.app.coach.active:return
        if not self.item_ids or self.item.current()<0:
            self.status.set('Сначала дождитесь пунктов агента.');return
        pid=self.problem_ids[self.problems.current()];item=self.item_ids[self.item.current()]
        status=list(STATUSES)[self.status_choice.current()];reason=self.reason.get()
        self._work(lambda:self.app.coach.correct_item(pid,item,status,reason))

    def pause(self):
        if self.app.coach and self.app.coach.active:self.app.coach.pause_analysis(not self.app.coach.paused)
    def hint(self):
        if self.app.coach and self.app.coach.active:self.app.coach.request_hint()
    def ack(self):
        if self.app.coach_overlay:self.app.coach_overlay.acknowledge()
    def toggle_overlay(self):
        if self.app.coach_overlay:self.app.coach_overlay.set_visible(not self.app.coach_overlay.visible)
        self.sync_overlay()
    def move_overlay(self):
        if self.app.coach_overlay:self.app.coach_overlay.reset_positions()

    def sync_overlay(self):pass

    def overlay_action(self,action):
        if action=='pause':self.pause()
        elif action=='hint':self.hint()
        elif action=='details':self.show_details()
        elif action=='context':self.show()
        elif action=='stop':
            if self.app.state=='starting':self.app.stop_after_start=True
            else:self.app.finish_recording()

    def render(self,event):
        if event.get('snapshot'):self.snapshot=event['snapshot']
        if event.get('message'):self.last_health=event['message']
        if event.get('message'):self.status.set(event['message'])
        if event.get('usage'):
            u=event['usage'];self.usage.set(f'{self.config().model_id} · вызовов за час {u["calls"]}/90 · сессия: вход {u.get("session_input_tokens",u["input_tokens"])} / выход {u.get("session_output_tokens",u["output_tokens"])} токенов · оценка отдельно {u.get("session_estimated_tokens",u["estimated_tokens"])}')
            if event.get('health')=='budget_wait':
                wait=max(0,int(u['next_at']-time.time()+.999))
                self.status.set('Достигнут лимит токенов сессии. Запись продолжается.' if u.get('token_limit_reached') else
                    f'Бюджет анализа · следующий запрос не раньше чем через {wait} с. Запись продолжается.')
        if event.get('message'):self.app.coach_status.set(event['message'])
        if event.get('usage'):self.app.coach_usage.set(self.usage.get())
        if event.get('stage')=='coach_context_applied' and self.pending_submission:
            ident,text,answers=self.pending_submission
            if ident==event.get('submission_id'):
                if self.window and self.window.winfo_exists() and self.context()==text:self.prep.delete('1.0','end')
                self.context_draft=''
                for answer in answers:
                    current=self.answer_values.get(answer['id'])
                    if current and current[1].get().strip()==answer['answer']:current[1].set('')
                self.pending_submission=None;self.status.set('Дополнение принято. Агент обновит понимание и список.')
        if event.get('snapshot'):self.render_details()
        self.refresh_context()

    def hide(self):
        if self.window and self.window.winfo_exists():
            self.context_draft=self.context();self.window.destroy()
        self.window=None

    def close(self):
        self.cancel.set()
        if self.account:self.account.interrupt()
        for window in (self.window,self.library_window,self.details_window):
            if window and window.winfo_exists():window.destroy()
