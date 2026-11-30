"""Native controls for the recording picker and the two most recent text exports."""
from datetime import datetime, timedelta
from pathlib import Path
import math
import os
import re
import tkinter as tk
from tkinter import font as tkfont


SURFACE = '#1b2025'
RAIL = '#181d21'
HEADER = '#161b1f'
HISTORY = '#14191d'
ACCENT = '#aed6e8'
INK = '#f2f5f6'
MUTED = '#b5bdc3'
RULE = '#2b3238'
ICON_FONT = 'Segoe MDL2 Assets'


def recent_texts(directory):
    """List final files only. Listing the library never loads transcript contents."""
    entries = []
    try:
        with os.scandir(directory) as files:
            for item in files:
                try:
                    if item.name.lower().endswith('.txt') and item.is_file(follow_symlinks=False):
                        entries.append((item.stat().st_mtime, Path(item.path)))
                except OSError:
                    continue  # A file may have been renamed in the open Explorer window.
    except OSError:
        return []
    return sorted(entries, reverse=True)[:2]


def display_title(path):
    # Exporter adds this timestamp. Keep fragment and copy suffixes to distinguish versions.
    return re.sub(r' — \d{4}-\d{2}-\d{2} \d{2}-\d{2}-\d{2}(?=$| — фрагмент| \(\d+\)$)', '', path.stem)


def display_date(timestamp):
    moment = datetime.fromtimestamp(timestamp)
    today = datetime.now().date()
    day = {today: 'Сегодня', today - timedelta(days=1): 'Вчера'}.get(moment.date(), moment.strftime('%d.%m.%Y'))
    return f'{day}, {moment:%H:%M}'


class DrawButton(tk.Canvas):
    """Resizable drawing surface with button activation, keyboard focus and hover."""
    def __init__(self, parent, *, command, paint, px, height, background, width=1, focus_box=True):
        super().__init__(parent, width=px(width), height=px(height), bg=background,
                         borderwidth=0, highlightthickness=0, takefocus=True, cursor='hand2')
        self.command, self.paint, self.px = command, paint, px
        self.focus_box = focus_box
        self.hover = self.pressed = False
        for event in ('<Configure>', '<FocusIn>', '<FocusOut>'):
            self.bind(event, self.redraw)
        self.bind('<Enter>', lambda e: self.set_hover(True))
        self.bind('<Leave>', lambda e: self.set_hover(False))
        self.bind('<ButtonPress-1>', self.press)
        self.bind('<ButtonRelease-1>', self.release)
        self.bind('<space>', self.activate)
        self.bind('<Return>', self.activate)

    def set_hover(self, hover):
        self.hover = hover
        self.redraw()

    def press(self, event):
        if self['state'] != 'disabled':
            self.pressed = True
            self.focus_set()

    def release(self, event):
        pressed, self.pressed = self.pressed, False
        if pressed and 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.invoke()

    def activate(self, event):
        if event.keysym == 'Return' and event.state & 4:
            return  # The toplevel handles Ctrl+Enter as the main action.
        self.invoke()
        return 'break'

    def invoke(self):
        if self['state'] != 'disabled':
            return self.command()

    def configure(self, **options):
        if 'state' in options:
            active = options['state'] != 'disabled'
            options.update(takefocus=active, cursor='hand2' if active else '')
        super().configure(**options)
        self.redraw()

    def redraw(self, event=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 2 or h < 2:
            return
        self.delete('all')
        self.paint(self, w, h)
        if self.focus_box and self.focus_get() is self:
            self.create_rectangle(1, 1, w-2, h-2, outline=ACCENT, dash=(2, 3))

def arc(cx, cy, radius, start):
    """Points along a clockwise quarter circle in canvas coordinates."""
    points = []
    for i in range(13):
        angle = math.radians(start + 90*i/12)
        points.extend((cx + radius*math.cos(angle), cy + radius*math.sin(angle)))
    return points


def rounded_box(canvas, x, y, w, h, r, fill, outline=''):
    points = (arc(x+r,y+r,r,180) + arc(x+w-r,y+r,r,270) +
              arc(x+w-r,y+h-r,r,0) + arc(x+r,y+h-r,r,90))
    canvas.create_polygon(points, fill=fill, outline=outline, width=canvas.px(1.5))


class TaskButton(DrawButton):
    def __init__(self, parent, label, command, fonts, px):
        self.caption, self.kind, self.fonts = label, 'secondary', fonts
        super().__init__(parent, command=command, paint=self.draw_label, px=px, height=37,
                         background=SURFACE, focus_box=False)

    def set_label(self, label, kind='secondary'):
        self.caption, self.kind = label, kind
        self.redraw()

    def draw_label(self, c, w, h):
        bg, fg = '#2a373e', '#edf5f8'
        if self.kind == 'primary':
            bg, fg = ACCENT, '#15333e'
        elif self.kind == 'stop':
            bg, fg = '#533438', '#ffdbd0'
        if self['state'] == 'disabled':
            bg, fg = '#2b3034', '#a1a9ae'
        edge = '#e5f6ff' if self.focus_get() is self or self.hover else ''
        rounded_box(c, 2, 2, w-4, h-4, (h-4)/2, bg, edge)
        c.create_text(w/2, h/2, text=self.caption, font=(self.fonts['medium'],10), fill=fg)


def folder_painter(fonts):
    title_fonts = []
    def draw(c, w, h):
        p = c.px
        color = '#c1e2f0' if c.hover else ACCENT
        tab, radius, step = round(w * .4), p(21), p(12)
        points = (arc(step+1, step+1, step, 180) + arc(tab-step, step+1, step, 270) +
                  arc(w-radius-1, step+radius+1, radius, 270) +
                  arc(w-radius-1, h-radius-1, radius, 0) + arc(radius+1,h-radius-1,radius,90))
        c.create_polygon(points, fill=color, outline='#effaff' if c.focus_get() is c else '', width=p(1.5))
        x, cy = p(19), p(49)
        c.create_line(x, cy, x+p(16), cy, fill='#15333e', width=p(1.5))
        c.create_line(x+p(8), cy-p(8), x+p(8), cy+p(8), fill='#15333e', width=p(1.5))
        if not title_fonts:
            title_fonts.extend(tkfont.Font(root=c, family=fonts['title'], size=size) for size in (17,15,13,11))
        title = 'Выбрать запись'
        title_font = next((font for font in title_fonts if font.measure(title) <= w-2*x), title_fonts[-1])
        c.create_text(x, p(70), anchor='nw', text=title, font=title_font, fill='#15333e')
        c.create_text(x, p(101), anchor='nw', text='Аудио или видео', font=(fonts['body'], 10), fill='#15333e')
    return draw


def rail_button(parent, caption, glyph, command, fonts, px):
    def draw(c, w, h):
        disabled = c['state'] == 'disabled'
        color = '#77848c' if disabled else '#d0d9de'
        if c.hover and not disabled:
            c.create_rectangle(0, 0, w, h, fill='#263137', outline='')
        if glyph:
            c.create_text(w/2, px(18), text=glyph, font=(ICON_FONT, 14), fill=color)
        else:
            x, y = w/2, px(18)
            color_dot = color if disabled else '#eca694'
            for size, fill in ((7, ''), (3, color_dot)):
                r = px(size)
                c.create_oval(x-r, y-r, x+r, y+r, fill=fill, outline=color_dot, width=px(1.5))
        c.create_text(w/2, px(42), text=caption, font=(fonts['body'], 9), fill=color)
    return DrawButton(parent, command=command, paint=draw, px=px, height=58, background=RAIL)


def text_row(parent, path, modified, command, fonts, px):
    title_font = tkfont.Font(root=parent, family=fonts['title'], size=11)
    title = display_title(path)
    def draw(c, w, h):
        if c.hover:
            c.create_rectangle(0, 0, w, h, fill='#202b31', outline='')
        rounded_box(c, 0, px(10), px(28), h-px(20), px(4), '#26363e')
        c.create_text(px(14), h/2, text='TXT', font=(fonts['medium'], 8), fill='#bad9e4')
        available = w-px(63)
        shown = title
        if title_font.measure(shown) > available:
            while shown and title_font.measure(shown + '…') > available:
                shown = shown[:-1]
            shown += '…'
        c.create_text(px(38), px(7), text=shown, font=title_font, fill=INK, anchor='nw')
        c.create_text(px(38), px(29), text=display_date(modified), font=(fonts['body'], 9), fill=MUTED, anchor='nw')
        c.create_text(w-px(8), h/2, text='\ue8a7', font=(ICON_FONT, 10), fill=MUTED)
    return DrawButton(parent, command=command, paint=draw, px=px, height=54, background=HISTORY)
