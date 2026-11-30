# -*- coding: utf-8 -*-
"""schoolweb 大屏端托盘模块（纯 ctypes，无第三方依赖）。

与 client/app.py 同一套实现思路：
- Python WNDPROC 在子线程里与 tkinter 主线程撞 GIL，所以回调只往
  queue.Queue 投事件，由主线程轮询分发。
- ctypes 必须设 argtypes（64 位下默认 32 位传参会溢出）。
- Shell_NotifyIconW 收 NOTIFYICONDATAW 结构体。

用法：
    hwnd, nid, thread, events = traywin.make_tray_icon(tip, icon_path)
    # events 收 "show" / "exit" 字符串，主线程 after() 轮询
    traywin.destroy_tray_icon(hwnd, nid, thread)

Win7 / Python 3.8 实测兼容。
"""
import ctypes
import queue
import threading
from ctypes import wintypes

_LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(
    _LRESULT, wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM)

_NID_fields = [
    ("cbSize", wintypes.DWORD),
    ("hWnd", wintypes.HWND),
    ("uID", ctypes.c_uint),
    ("uFlags", ctypes.c_uint),
    ("uCallbackMessage", ctypes.c_uint),
    ("hIcon", wintypes.HANDLE),
    ("szTip", wintypes.WCHAR * 128),
    ("dwState", wintypes.DWORD),
    ("dwStateMask", wintypes.DWORD),
    ("szInfo", wintypes.WCHAR * 256),
    ("uVersion", ctypes.c_uint),
    ("szInfoTitle", wintypes.WCHAR * 64),
    ("dwInfoFlags", wintypes.DWORD),
    ("guidItem", ctypes.c_byte * 16),
    ("hBalloonIcon", wintypes.HANDLE),
]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = _NID_fields


_NIM_ADD, _NIM_DELETE = 0, 2
_NIF_MESSAGE, _NIF_ICON, _NIF_TIP = 1, 2, 4
_WM_LBUTTONUP, _WM_LBUTTONDBLCLK, _WM_RBUTTONUP = 0x0202, 0x0203, 0x0205
_WM_COMMAND, _WM_DESTROY, _WM_CLOSE, _WM_QUIT, _WM_NULL = (
    0x0111, 0x0010, 0x0010, 0x0012, 0)
_LR_LOADFROMFILE = 0x10
_IMAGE_ICON = 1

_STATE = {}  # 全局保引用，防 ctypes 回调被 GC

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_shell32 = ctypes.windll.shell32

# 64 位下不给 argtypes 的默认 32 位传参会溢出
_user32.DefWindowProcW.argtypes = (wintypes.HWND, ctypes.c_uint,
                                   wintypes.WPARAM, wintypes.LPARAM)
_user32.DefWindowProcW.restype = _LRESULT
_user32.PostMessageW.argtypes = (wintypes.HWND, ctypes.c_uint,
                                 wintypes.WPARAM, wintypes.LPARAM)
_user32.PostMessageW.restype = wintypes.BOOL
_user32.SendMessageW.argtypes = (wintypes.HWND, ctypes.c_uint,
                                 wintypes.WPARAM, wintypes.LPARAM)
_shell32.Shell_NotifyIconW.argtypes = (ctypes.c_uint,
                                       ctypes.POINTER(_NOTIFYICONDATAW))
_shell32.Shell_NotifyIconW.restype = wintypes.BOOL
_user32.CreateWindowExW.argtypes = (
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HANDLE, wintypes.HINSTANCE, wintypes.LPVOID)
_user32.CreateWindowExW.restype = wintypes.HWND

_TASKBAR_MSG = 1024 + 20  # WM_USER + 20


def make_tray_icon(tip, icon_path, on_show_id="show", on_exit_id="exit"):
    """创建托盘图标，返回 (hwnd, nid, thread, events_queue)。

    events 队列收 on_show_id（左键单击/双击或菜单“显示窗口”）与
    on_exit_id（菜单“退出”），由调用方主线程轮询分发。
    """
    hinst = _kernel32.GetModuleHandleW(None)
    events = queue.Queue()

    def wndproc(hwnd, msg, wparam, lparam):
        if msg == _TASKBAR_MSG and lparam in (_WM_LBUTTONUP, _WM_LBUTTONDBLCLK):
            events.put(on_show_id)
            return 0
        if msg == _TASKBAR_MSG and lparam == _WM_RBUTTONUP:
            menu = _user32.CreatePopupMenu()
            _user32.AppendMenuW(menu, 0, 1023, u"显示窗口")
            _user32.AppendMenuW(menu, 0, 1024, u"退出")
            pt = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            _user32.SetForegroundWindow(hwnd)
            _user32.TrackPopupMenu(menu, 0, pt.x, pt.y, 0, hwnd, None)
            _user32.PostMessageW(hwnd, _WM_NULL, 0, 0)
            _user32.DestroyMenu(menu)
            return 0
        if msg == _WM_COMMAND and wparam in (1023, 1024):
            events.put(on_show_id if wparam == 1023 else on_exit_id)
            return 0
        if msg == _WM_DESTROY:
            _user32.PostQuitMessage(0)
            return 0
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wndproc_ref = _WNDPROC(wndproc)

    class _WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", ctypes.c_uint),
            ("lpfnWndProc", _WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HANDLE),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HANDLE),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    wc = _WNDCLASSW()
    wc.style = 0
    wc.lpfnWndProc = wndproc_ref
    wc.hInstance = hinst
    wc.lpszClassName = u"schoolweb_daping_tray"
    _user32.RegisterClassW(ctypes.byref(wc))

    hwnd = _user32.CreateWindowExW(
        0, u"schoolweb_daping_tray", u"schoolweb-daping-tray", 0,
        0, 0, 0, 0, wintypes.HWND(-3), None, hinst, None)  # HWND_MESSAGE

    hicon = 0
    if icon_path and ctypes.windll.kernel32.GetFileAttributesW(icon_path) != -1:
        hicon = _user32.LoadImageW(None, icon_path, _IMAGE_ICON, 0, 0,
                                   _LR_LOADFROMFILE)

    nid = _NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
    nid.hWnd = hwnd
    nid.uID = 0
    nid.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
    nid.uCallbackMessage = _TASKBAR_MSG
    nid.hIcon = hicon
    nid.szTip = tip
    added = _shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid))

    tid_holder = {}

    def pump():
        tid_holder["tid"] = _kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    for _ in range(50):
        if tid_holder:
            break
        import time
        time.sleep(0.01)

    _STATE.clear()
    _STATE.update({"wndproc": wndproc_ref, "nid": nid,
                   "tid": tid_holder.get("tid")})
    return hwnd, nid, t, events, added


def destroy_tray_icon(hwnd, nid, thread=None):
    try:
        _shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(nid))
    except Exception:
        pass
    try:
        _user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
        tid = _STATE.get("tid")
        if tid:
            _kernel32.PostThreadMessageW(tid, _WM_QUIT, 0, 0)
    except Exception:
        pass
