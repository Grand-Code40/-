"""Small native per-pixel alpha windows, independent of Tk's rectangular paint."""
import ctypes as C
from ctypes import wintypes as W


class Point(C.Structure):_fields_=[('x',W.LONG),('y',W.LONG)]
class MinMaxInfo(C.Structure):
    _fields_=[('reserved',Point),('max_size',Point),('max_position',Point),
              ('min_track',Point),('max_track',Point)]
class Size(C.Structure):_fields_=[('cx',W.LONG),('cy',W.LONG)]
class Blend(C.Structure):_fields_=[('op',W.BYTE),('flags',W.BYTE),('alpha',W.BYTE),('format',W.BYTE)]
class BitmapHeader(C.Structure):
    _fields_=[('size',W.DWORD),('width',W.LONG),('height',W.LONG),('planes',W.WORD),('bits',W.WORD),
              ('compression',W.DWORD),('image_size',W.DWORD),('xp',W.LONG),('yp',W.LONG),('used',W.DWORD),('important',W.DWORD)]
class BitmapInfo(C.Structure):_fields_=[('header',BitmapHeader),('colors',W.DWORD*3)]


def monitor_work(rect,fallback):
    class MonitorInfo(C.Structure):
        _fields_=[('size',W.DWORD),('monitor',W.RECT),('work',W.RECT),('flags',W.DWORD)]
    user=C.PyDLL('user32',use_last_error=True)
    user.MonitorFromRect.argtypes=[C.POINTER(W.RECT),W.DWORD];user.MonitorFromRect.restype=W.HANDLE
    user.GetMonitorInfoW.argtypes=[W.HANDLE,C.POINTER(MonitorInfo)]
    x,y,w,h=rect;bounds=W.RECT(x,y,x+w,y+h);info=MonitorInfo();info.size=C.sizeof(info)
    handle=user.MonitorFromRect(C.byref(bounds),2)
    if handle and user.GetMonitorInfoW(handle,C.byref(info)):
        return info.work.left,info.work.top,info.work.right,info.work.bottom
    return fallback


class LayeredArea:
    def __init__(self,rect,on_action):
        # user32 can synchronously dispatch a Tk window procedure. Keep the GIL
        # while entering GUI APIs, including nested DefWindowProc/SetWindowPos.
        self.user=C.PyDLL('user32',use_last_error=True);self.gdi=C.WinDLL('gdi32',use_last_error=True)
        self.on_action=on_action;self.interactive=True;self.rect=rect
        self.buttons=[];self.drag_height=30;self.dragging=False
        self.resize_margin = 6
        self.minimum_size = (160, 100)
        self.manual_size = False
        u,g=self.user,self.gdi
        u.CreateWindowExW.argtypes=[W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,C.c_void_p]
        u.CreateWindowExW.restype=W.HWND
        u.DefWindowProcW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];u.DefWindowProcW.restype=C.c_ssize_t
        u.SetWindowLongPtrW.argtypes=[W.HWND,C.c_int,C.c_ssize_t];u.SetWindowLongPtrW.restype=C.c_ssize_t
        u.GetWindowLongPtrW.argtypes=[W.HWND,C.c_int];u.GetWindowLongPtrW.restype=C.c_ssize_t
        u.SetWindowPos.argtypes=[W.HWND,W.HWND,C.c_int,C.c_int,C.c_int,C.c_int,W.UINT]
        u.GetWindowRect.argtypes=[W.HWND,C.POINTER(W.RECT)]
        u.ShowWindow.argtypes=[W.HWND,C.c_int];u.DestroyWindow.argtypes=[W.HWND]
        u.GetDC.argtypes=[W.HWND];u.GetDC.restype=W.HDC
        u.ReleaseDC.argtypes=[W.HWND,W.HDC]
        u.SetWindowDisplayAffinity.argtypes=[W.HWND,W.DWORD]
        u.UpdateLayeredWindow.argtypes=[W.HWND,W.HDC,C.POINTER(Point),C.POINTER(Size),W.HDC,C.POINTER(Point),W.DWORD,C.POINTER(Blend),W.DWORD]
        g.CreateCompatibleDC.argtypes=[W.HDC];g.CreateCompatibleDC.restype=W.HDC
        g.CreateDIBSection.argtypes=[W.HDC,C.POINTER(BitmapInfo),W.UINT,C.POINTER(C.c_void_p),W.HANDLE,W.DWORD];g.CreateDIBSection.restype=W.HBITMAP
        g.SelectObject.argtypes=[W.HDC,W.HGDIOBJ];g.SelectObject.restype=W.HGDIOBJ
        g.DeleteObject.argtypes=[W.HGDIOBJ];g.DeleteDC.argtypes=[W.HDC]
        x,y,w,h=rect
        self.hwnd=u.CreateWindowExW(0x80000|0x80|0x8000000,'STATIC','Помощник встречи',0x80040000,x,y,w,h,None,None,None,None)
        if not self.hwnd:raise C.WinError(C.get_last_error())
        self.callback_type=C.WINFUNCTYPE(C.c_ssize_t,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
        def proc(hwnd,message,wparam,lparam):
            if message==0x83: return 0  # The layered bitmap covers the native sizing frame.
            if message==0x24:  # WM_GETMINMAXINFO
                result = u.DefWindowProcW(hwnd,message,wparam,lparam)
                info = C.cast(lparam,C.POINTER(MinMaxInfo)).contents
                info.min_track.x,info.min_track.y = self.minimum_size
                return result
            if message==0x84:
                if not self.interactive:return -1
                x=C.c_short(lparam&0xffff).value;y=C.c_short((lparam>>16)&0xffff).value
                left,top,width,height=self.position();x-=left;y-=top
                edge=self.resize_margin
                horizontal = 10 if x<edge else 11 if x>=width-edge else 0
                if y<edge:return {10:13,11:14}.get(horizontal,12)
                if y>=height-edge:return {10:16,11:17}.get(horizontal,15)
                if horizontal:return horizontal
                if self.button_at(x,y):return 1
                return 2 if y<self.drag_height else 1  # Drag only the heading.
            if message==0x21:return 3  # MA_NOACTIVATE
            if message==0x202 and self.interactive:
                action=self.button_at(C.c_short(lparam&0xffff).value,C.c_short((lparam>>16)&0xffff).value)
                if action:self.on_action(action)
                return 0
            if message==0x231:self.dragging=True
            if message==0x214:self.manual_size=True  # WM_SIZING is sent only for an interactive resize.
            if message==0x05 and self.dragging and self.manual_size:self.on_action('resized')
            if message==0x232:self.dragging=False;self.on_action('moved')
            if message==0x205:self.on_action('pause')
            return u.DefWindowProcW(hwnd,message,wparam,lparam)
        self.proc=self.callback_type(proc)
        u.SetWindowLongPtrW(self.hwnd,-4,C.cast(self.proc,C.c_void_p).value)
        self.capture_excluded=bool(u.SetWindowDisplayAffinity(self.hwnd,0x11))

    def button_at(self,x,y):
        return next((action for (left,top,right,bottom),action in self.buttons
                     if left<=x<right and top<=y<bottom),None)

    def position(self):
        rect=W.RECT();self.user.GetWindowRect(self.hwnd,C.byref(rect))
        return (rect.left,rect.top,rect.right-rect.left,rect.bottom-rect.top)

    def render(self,image):
        image=image.convert('RGBa');data=image.tobytes('raw','BGRa')
        width,height=image.size
        screen=self.user.GetDC(None);memory=self.gdi.CreateCompatibleDC(screen)
        info=BitmapInfo();info.header=BitmapHeader(C.sizeof(BitmapHeader),width,-height,1,32,0,len(data),0,0,0,0)
        pixels=C.c_void_p()
        bitmap=self.gdi.CreateDIBSection(screen,C.byref(info),0,C.byref(pixels),None,0)
        if not bitmap:raise C.WinError(C.get_last_error())
        old=self.gdi.SelectObject(memory,bitmap)
        try:
            C.memmove(pixels,data,len(data));x,y,_,_=self.position()
            dest=Point(x,y);size=Size(width,height);source=Point(0,0);blend=Blend(0,0,255,1)
            if not self.user.UpdateLayeredWindow(self.hwnd,screen,C.byref(dest),C.byref(size),memory,C.byref(source),0,C.byref(blend),2):
                raise C.WinError(C.get_last_error())
            self.user.SetWindowPos(self.hwnd,W.HWND(-1),x,y,width,height,0x10)
        finally:
            self.gdi.SelectObject(memory,old);self.gdi.DeleteObject(bitmap);self.gdi.DeleteDC(memory);self.user.ReleaseDC(None,screen)

    def set_interactive(self,value):
        self.interactive=value
        style=self.user.GetWindowLongPtrW(self.hwnd,-20)
        self.user.SetWindowLongPtrW(self.hwnd,-20,style & ~0x20 if value else style|0x20)

    def show(self,value):self.user.ShowWindow(self.hwnd,8 if value else 0)
    def close(self):self.user.DestroyWindow(self.hwnd)
