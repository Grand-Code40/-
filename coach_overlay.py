"""Two compact translucent, clickable areas: checklist above, rare hints midway."""
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
from coach_runtime import optional_dependencies
from coach_types import ITEMS
from pipeline import HOME
from preferences import atomic_json
from home_view import ACCENT, INK, MUTED


def fit_rect(rect,work):
    x,y,w,h=rect;left,top,right,bottom=work
    w=min(w,right-left);h=min(h,bottom-top)
    return max(left,min(x,right-w)),max(top,min(y,bottom-h)),w,h


def overlay_layout(work,scale=1):
    left,top,right,bottom=work
    width=min(round(326*scale),right-left-24)
    upper=fit_rect((left+20,top+20,width,round(180*scale)),work)
    lower=fit_rect((left+20,max(top+round(220*scale),top+int((bottom-top)*.48)),width,round(250*scale)),work)
    return upper,lower


class OverlayMessages:
    def __init__(self):self.items=[];self.read=False;self.problem_id=None
    def select_problem(self,problem_id):
        if problem_id!=self.problem_id:self.items=[];self.read=False;self.problem_id=problem_id
    def add(self,hint):
        if hint and (not self.items or hint!=self.items[-1]):self.items=(self.items+[hint])[-2:];self.read=False
    def acknowledge(self):self.read=True


class CoachOverlay:
    def __init__(self,root,on_action,positions_path=None):
        optional_dependencies()
        from PIL import Image,ImageDraw,ImageFont
        from win32_overlay import LayeredArea,monitor_work
        self.Image,self.ImageDraw,self.ImageFont=Image,ImageDraw,ImageFont
        self.root,self.on_action=root,on_action;self.scale=max(1,root.winfo_fpixels('1i')/96)
        self.user=ctypes.PyDLL('user32',use_last_error=True)
        self.monitor_work=monitor_work;self.monitor_tick=0
        self.positions_path=positions_path or HOME/'coaching/overlay.json'
        self.messages=OverlayMessages();self.visible=True;self.interactive=True;self.closed=False
        self.snapshot=None;self.health={};self.resize_job=None
        rect=wintypes.RECT();self.user.SystemParametersInfoW(0x30,0,ctypes.byref(rect),0)
        self.work=(rect.left,rect.top,rect.right,rect.bottom)
        rectangles=list(overlay_layout(self.work,self.scale))
        try:
            saved=json.loads(self.positions_path.read_text(encoding='utf-8'))
            for i in range(2):
                rect=tuple(saved['positions'][i][:2])+rectangles[i][2:]
                rectangles[i]=fit_rect(rect,monitor_work(rect,self.work))
        except (OSError,ValueError,KeyError,IndexError,TypeError):pass
        self.areas=[LayeredArea(r,self._action) for r in rectangles]
        self.capture_excluded=all(a.capture_excluded for a in self.areas)
        self.hotkey=bool(self.user.RegisterHotKey(None,0x7151,0x4003,ord('O')))
        self._poll_hotkey()

    def _font(self,size):
        file=Path(__file__).parent/'assets/fonts/IBMPlexSans-Regular.ttf'
        if not file.is_file():file=HOME/'app/assets/fonts/IBMPlexSans-Regular.ttf'
        return self.ImageFont.truetype(str(file),round(size*self.scale))

    def _text(self,draw,position,text,font,fill=INK):
        draw.text(position,text,font=font,fill=fill,stroke_width=1,stroke_fill=(10,15,22,220))

    def _wrapped(self,draw,text,font,width,max_lines):
        lines=[];line=''
        for word in text.split():
            if draw.textlength(line+' '+word,font=font)>width and line:lines.append(line);line=word
            else:line=(line+' '+word).strip()
        if line:lines.append(line)
        if len(lines)>max_lines:lines=lines[:max_lines];lines[-1]=lines[-1][:-2]+'…'
        return lines

    def render(self,snapshot,health=None,hint=None):
        self.snapshot=snapshot;self.health.update(health or {})
        if snapshot:self.messages.select_problem(snapshot.get('current_problem_id'))
        if hint:self.messages.add(hint)
        if not snapshot:return
        scale=self.scale;font=self._font(13);small=self._font(11.5)
        problem=snapshot.get('problems',{}).get(snapshot.get('current_problem_id'),{})
        points=[v for v in problem.get('checkpoints',{}).values() if not v.get('retired')]
        points.sort(key=lambda p:p['status']=='evidence')
        for index,area in enumerate(self.areas):
            x,top,width,height=area.position();pad=round(10*scale)
            user_height = height if area.manual_size else None
            area.resize_margin = max(4,round(5*scale))
            area.minimum_size = (round((225 if index==0 else 285)*scale),
                                 round((112 if index==0 else 180)*scale))
            measure=self.ImageDraw.Draw(self.Image.new('RGBA',(1,1)))
            hint_lines=[]
            if index==0:
                rows=sum(len(self._wrapped(measure,p['title'],small,width-pad*2-round(17*scale),2))*18+6 for p in points[:4])
                height=round(min(180,max(112,61+rows))*scale) if points else round(130*scale)
            else:
                stage_lines=self._wrapped(measure,snapshot.get('stage',''),small,width-pad*2,2)
                hint_lines=self._wrapped(measure,'Вопрос: '+self.messages.items[-1]['question'],small,width-pad*2,100) if self.messages.items else []
                needed=35+len(stage_lines)*18+(5 if stage_lines else 0)+17+6+len(hint_lines)*17+66
                height=round(max(250,needed if hint_lines else 0)*scale)
            rect=fit_rect((x,top,width,user_height or height),self.monitor_work((x,top,width,height),self.work))
            if rect!=area.position():area.user.SetWindowPos(area.hwnd,None,*rect,0x14)
            _,_,width,height=rect
            image=self.Image.new('RGBA',(width,height),(0,0,0,0));draw=self.ImageDraw.Draw(image)
            pad=round(10*scale);header=round(32*scale)
            draw.rounded_rectangle((1,1,width-2,height-2),radius=round(13*scale),
                fill=(22,27,31,232),outline=(96,119,127,160),width=max(1,round(scale)))
            area.buttons=[];area.drag_height=header
            def button(label,action,x,y,w):
                box=(x,y,x+w,y+round(28*scale))
                fill, ink = '#2a373e', INK
                if action == 'context':
                    fill, ink = ACCENT, '#15333e'
                elif action == 'stop':
                    fill, ink = '#533438', '#ffdbd0'
                draw.rounded_rectangle(box,radius=round(14*scale),fill=fill)
                draw.text((x+w/2,y+round(14*scale)),label,font=small,fill=ink,anchor='mm')
                area.buttons.append((box,action))
            button('Скрыть','hide',width-round(65*scale),round(5*scale),round(58*scale))
            if index==0:
                title=problem.get('title','')
                if title in ('','Проблема'):title='Чек-лист встречи'
                title=self._wrapped(draw,title,font,width-round(105*scale),1)[0]
                color='#ff817c' if self.health.get('recording') else '#e1b867'
                draw.ellipse((pad,round(12*scale),pad+round(7*scale),round(19*scale)),fill=color)
                self._text(draw,(pad+round(14*scale),round(5*scale)),title,font)
                colors={'unknown':'#c5cbd6','partial':'#f0d294','evidence':'#a0e4be','na':'#b5bfcd'}
                y=round(36*scale);shown=0
                for point in points:
                    lines=self._wrapped(draw,point['title'],small,width-pad*2-round(17*scale),2)
                    h=round((len(lines)*18+6)*scale)
                    if y+h>height-round(25*scale):break
                    color=colors[point['status']];r=round(4*scale)
                    draw.ellipse((pad,y+round(6*scale),pad+2*r,y+round(6*scale)+2*r),outline=color,
                        fill=color if point['status']=='evidence' else None,width=1)
                    for line in lines:self._text(draw,(pad+round(16*scale),y),line,small,color);y+=round(18*scale)
                    area.buttons.append(((pad,y-h,width-pad,y+round(6*scale)),'details'));y+=round(6*scale);shown+=1
                if not points:
                    text='Готовлю список по контексту…' if snapshot.get('owner_notes') else 'Добавьте контекст или начните разговор.'
                    for line in self._wrapped(draw,text,small,width-pad*2,3):
                        self._text(draw,(pad,y),line,small,MUTED);y+=round(19*scale)
                footer=f'Ещё пунктов: {len(points)-shown} · нажмите для подробностей' if len(points)>shown else 'Пункты и основания — по нажатию'
                self._text(draw,(pad,height-round(20*scale)),footer,self._font(10),'#aebdce')
                area.buttons.append(((pad,round(30*scale),width-pad,height),'details'))
            else:
                y=round(6*scale)
                seconds=int(self.health.get('elapsed',0))
                caption=self.health.get('caption') or (f'Запись · {seconds//60:02}:{seconds%60:02}' if self.health.get('recording') else 'Помощник')
                self._text(draw,(pad,y),caption+(' · пауза' if self.health.get('paused') else ''),small,'#c1cbd9');y+=round(29*scale)
                stage=snapshot.get('stage','')
                if stage:
                    for line in self._wrapped(draw,stage,small,width-pad*2,2):
                        self._text(draw,(pad,y),line,small,ACCENT);y+=round(18*scale)
                    y+=round(5*scale)
                step=round(17*scale);bottom=height-round(66*scale)
                max_hint_lines = max(0,(bottom-y)//step)
                if len(hint_lines)>max_hint_lines:
                    hint_lines = hint_lines[:max_hint_lines]
                    if hint_lines:hint_lines[-1]=hint_lines[-1].rstrip()+'…'
                reserve=len(hint_lines)*step+(round(6*scale) if hint_lines else 0)
                available=max(0,(bottom-y-reserve)//step)
                for update_index,update in enumerate(reversed(snapshot.get('updates',[])[-2:])):
                    count=min(3 if update_index==0 else 2,available)
                    if not count:break
                    color='#edf2f8' if update_index==0 else '#b0bccd'
                    lines=self._wrapped(draw,update['text'],small,width-pad*2,count)
                    for line in lines:self._text(draw,(pad,y),line,small,color);y+=step
                    y+=round(6*scale);available=max(0,(bottom-y-reserve)//step)
                for line in hint_lines:
                    self._text(draw,(pad,y),line,small,ACCENT if not self.messages.read else MUTED);y+=step
                if not hint_lines and not snapshot.get('updates'):
                    text=self.health.get('agent_status') or 'Слушаю. Здесь появится, что удалось понять.'
                    for line in self._wrapped(draw,text,small,width-pad*2,3):
                        self._text(draw,(pad,y),line,small,MUTED);y+=round(19*scale)
                y=height-round(52*scale)
                pause='Продолжить' if self.health.get('paused') else 'Пауза'
                gap=round(6*scale)
                button_width=(width-2*pad-2*gap)//3
                for idx,(label,action) in enumerate(((pause,'pause'),('Контекст','context'),('Завершить','stop'))):
                    button(label,action,pad+idx*(button_width+gap),y,button_width)
                area.buttons.append(((pad,round(35*scale),width-pad,height-round(65*scale)),'ack'))
                self._text(draw,(pad,height-round(21*scale)),'Ctrl+Alt+O — обе панели',self._font(10),'#aebdce')
            area.render(image);area.show(self.visible)

    def _action(self,action):
        if action=='resized':
            if self.resize_job is None:
                self.resize_job=self.root.after_idle(self._redraw_resized)
        elif action=='hide':
            self.set_visible(False);self.on_action('hidden')
        elif action=='ack':
            self.acknowledge();self.on_action(action)
        elif action=='moved':
            atomic_json(self.positions_path,dict(positions=[a.position() for a in self.areas]))
        else:self.on_action(action)

    def _redraw_resized(self):
        self.resize_job=None
        if self.snapshot and not self.closed:self.render(self.snapshot)

    def set_interactive(self,enabled):
        self.interactive=enabled
        for area in self.areas:area.set_interactive(enabled)
        if self.snapshot:self.render(self.snapshot)

    def set_visible(self,visible):
        self.visible=visible
        for area in self.areas:area.show(visible)

    def set_recording(self,recording,elapsed=0):
        if self.snapshot:self.render(self.snapshot,health=dict(recording=recording,elapsed=elapsed,caption=''))

    def reset_positions(self):
        for area,rect in zip(self.areas,overlay_layout(self.work,self.scale)):
            area.manual_size=False
            area.user.SetWindowPos(area.hwnd,None,*rect,0x14)
        self._action('moved')
        if self.snapshot:self.render(self.snapshot)

    def acknowledge(self):
        self.messages.acknowledge()
        if self.snapshot:self.render(self.snapshot)

    def _poll_hotkey(self):
        if self.closed:return
        message=wintypes.MSG()
        # PeekMessage also dispatches sent messages to Tk, even with a filter.
        while self.user.PeekMessageW(ctypes.byref(message),None,0x312,0x312,1):
            if message.wParam==0x7151:
                self.set_visible(not self.visible);self.on_action('visibility')
        self.monitor_tick+=1
        if self.monitor_tick%20==0:
            for area in self.areas:
                if area.dragging:continue
                rect=area.position();visible=fit_rect(rect,self.monitor_work(rect,self.work))
                if rect!=visible:area.user.SetWindowPos(area.hwnd,None,*visible,0x14)
        self.root.after(100,self._poll_hotkey)

    def close(self):
        self.closed=True
        if self.resize_job is not None:self.root.after_cancel(self.resize_job)
        if self.hotkey:self.user.UnregisterHotKey(None,0x7151)
        for area in self.areas:area.close()
