"""Shared appearance for the Windows application and its secondary screens."""
import math
import tkinter as tk
from tkinter import ttk

from home_view import ACCENT, HEADER, HISTORY, ICON_FONT, INK, RULE, SURFACE


def section_header(parent, title, glyph, fonts, px):
    bar = ttk.Frame(parent, style='Header.TFrame', padding=(px(18), px(12)))
    bar.columnconfigure(1, weight=1)
    ttk.Label(bar, text=glyph, background=HEADER, foreground=ACCENT,
              font=(ICON_FONT, 14)).grid(row=0, column=0, padx=(0, px(10)))
    ttk.Label(bar, text=title, background=HEADER, foreground=INK,
              font=(fonts['title'], 14)).grid(row=0, column=1, sticky='w')
    return bar


def install_styles(style, root, fonts, px):
    """Stretch the centre of each raster; corners retain their radius at any width."""
    radius = max(3, px(14))
    cache = {}

    def surface(color, edge=None, r=radius):
        key = color, edge, r
        if key in cache:
            return cache[key]
        # A wide centre tile keeps the native nine-slice renderer inexpensive at high DPI.
        width, height = 2*r+px(64), 2*r+px(10)
        image = tk.PhotoImage(master=root, width=width, height=height)
        inset = max(1,px(1))
        for y in range(height):
            dy = max(r-y, y-(height-r-1), 0)
            dx = r-round(math.sqrt(r*r-dy*dy))
            image.put(edge or color,to=(dx,y,width-dx,y+1))
            if edge and inset <= y < height-inset:
                inner = r-inset
                inner_dx = r-round(math.sqrt(max(0,inner*inner-dy*dy)))
                image.put(color,to=(inner_dx,y,width-inner_dx,y+1))
        cache[key] = image
        return image

    for name, base, hover, ink in (
        ('Primary', ACCENT, '#c4e6f6', '#15333e'),
        ('Quiet', '#2a373e', '#384b54', INK),
    ):
        element = name+'.capsule'
        style.element_create(element, 'image', surface(base),
                             ('disabled', surface('#282f32')), ('focus', surface(hover, '#e6f7ff')),
                             ('pressed', surface(hover)), ('active', surface(hover)),
                             border=radius, width=2*radius, height=2*radius, padding=0, sticky='nsew')
        style.layout(name+'.TButton', [(element, {'sticky':'nsew', 'children':[
            ('Button.padding', {'sticky':'nsew', 'children':[('Button.label', {'sticky':'nsew'})]})]})])
        style.configure(name+'.TButton', font=(fonts['medium'], 10), foreground=ink,
                        anchor='center', width=-1, padding=(px(13), px(8)))
        style.map(name+'.TButton', foreground=[('disabled','#9aa6ac')],
                  background=[('disabled', SURFACE), ('!disabled', SURFACE)])
    style.configure('Header.Quiet.TButton',background=HEADER)
    style.map('Header.Quiet.TButton', background=[('disabled', HEADER), ('!disabled', HEADER)])
    corner = px(8)
    style.element_create('Input.field','image',surface(HISTORY,'#58686e',corner),
                         ('focus',surface(HISTORY,ACCENT,corner)),border=corner,
                         width=2*corner, height=2*corner, padding=0, sticky='nsew')
    style.layout('TEntry',[('Input.field',{'sticky':'nsew','children':[
        ('Entry.padding',{'sticky':'nsew','children':[('Entry.textarea',{'sticky':'nsew'})]})]})])
    # Keep the native element names used by Tk's mouse and keyboard bindings.
    for direction in ('up', 'down'):
        width, height = px(23), px(11)
        arrow = tk.PhotoImage(master=root, width=width, height=height)
        half = max(2, px(3))
        for x in range(-half, half + 1):
            offset = abs(x) if direction == 'up' else half - abs(x)
            y = (height-half)//2 + offset
            arrow.put(INK, to=(width//2+x, y, width//2+x+1, y+max(1, px(1))))
        cache[direction] = arrow
        style.element_create('Input.'+direction+'arrow', 'image', arrow, sticky='')
    for name in ('Combobox', 'Spinbox'):
        arrows = ('Input.downarrow', {'side':'right', 'sticky':'ns'})
        if name == 'Spinbox':
            arrows = ('null', {'side':'right', 'sticky':'', 'children': [
                ('Input.uparrow', {'side':'top'}), ('Input.downarrow', {'side':'bottom'})]})
        style.layout('T'+name, [('Input.field', {'sticky':'nsew', 'children': [
            arrows, (name+'.padding', {'sticky':'nsew', 'children': [
                (name+'.textarea', {'sticky':'nsew'})]})]})])
    for element, color in (('Transcript.trough', '#334047'), ('Transcript.pbar', ACCENT)):
        corner = max(1, px(2))
        style.element_create(element, 'image', surface(color, r=corner), border=corner,
                             width=2*corner, height=px(5), padding=0, sticky='nsew')
    style.configure('Slim.Horizontal.TProgressbar', background=SURFACE, troughcolor=SURFACE)
    style.layout('Slim.Horizontal.TProgressbar', [
        ('Transcript.trough', {'sticky': 'ew', 'children': [
            ('Transcript.pbar', {'side': 'left', 'sticky': 'ns'})]})])
    root._theme_images = cache  # Tcl themes refer to the image names.


def text_surface(fonts, px, size=10):
    return dict(bg=HISTORY, fg=INK, insertbackground=INK, selectbackground='#345561',
                selectforeground='white', font=(fonts['body'], size), relief='flat', borderwidth=0,
                highlightthickness=px(1), highlightbackground=RULE, highlightcolor=ACCENT,
                padx=px(12), pady=px(8))


def dark_window(window):
    import ctypes
    from ctypes import wintypes
    window.update_idletasks()
    user=ctypes.windll.user32
    user.GetParent.argtypes=[wintypes.HWND];user.GetParent.restype=wintypes.HWND
    hwnd=user.GetParent(window.winfo_id())
    for attribute, value in ((20,1),(33,2),(35,0x1f1b16),(36,0xf6f5f2)):
        setting = ctypes.c_int(value)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd,attribute,ctypes.byref(setting),ctypes.sizeof(setting))


class ToggleSwitch(ttk.Frame):
    def __init__(self,parent,text,variable,command,px):
        super().__init__(parent)
        self.variable,self.command,self.px=variable,command,px
        self.enabled=True
        self.columnconfigure(0,weight=1)
        self.label=ttk.Label(self,text=text);self.label.grid(row=0,column=0,sticky='w')
        self.track=tk.Canvas(self,width=px(48),height=px(28),bg=SURFACE,highlightthickness=0,takefocus=True)
        self.track.grid(row=0,column=1,sticky='e',padx=(px(12),0))
        for widget in (self.track,self.label):widget.bind('<Button-1>',lambda e:self.invoke())
        for key in ('<space>','<Return>'):self.track.bind(key,lambda e:self.invoke())
        self.track.bind('<FocusIn>',lambda e:self.draw());self.track.bind('<FocusOut>',lambda e:self.draw())
        self.trace=variable.trace_add('write',lambda *args:self.draw())
        self.bind('<Destroy>',self._destroy,add='+');self.draw()

    def _destroy(self,event):
        if event.widget is self:
            self.variable.trace_remove('write',self.trace)

    def invoke(self):
        if self.enabled:
            self.variable.set(not self.variable.get());self.command()

    def configure(self,**kwargs):
        if 'state' in kwargs:
            self.enabled=kwargs.pop('state')!='disabled';self.draw()
        if kwargs:super().configure(**kwargs)

    config=configure

    def draw(self):
        c,p=self.track,self.px;c.delete('all')
        color=(ACCENT if self.variable.get() else '#455259') if self.enabled else '#2c323c'
        c.create_oval(p(1),p(3),p(23),p(25),fill=color,outline=color)
        c.create_oval(p(25),p(3),p(47),p(25),fill=color,outline=color)
        c.create_rectangle(p(12),p(3),p(36),p(25),fill=color,outline=color)
        x=26 if self.variable.get() else 4
        knob = '#193640' if self.variable.get() else INK
        c.create_oval(p(x),p(6),p(x+18),p(24),fill=knob if self.enabled else '#798391',outline='')
        if c.focus_get() is c:c.create_rectangle(0,0,p(48)-1,p(28)-1,outline='#b8d4ff')
