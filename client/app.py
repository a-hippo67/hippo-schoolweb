# -*- coding: utf-8 -*-
"""schoolweb v1.0 桌面客户端（tkinter + pywin32 托盘）。

- 输入大屏列表与密码 → 连接：拉 count 选最少的一台 → auth → 10 秒心跳
- **关闭窗口 = 缩到托盘**（不退出）；托盘菜单可显示窗口或退出
用法：python app.py   （需要 pywin32）
"""
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import client_core  # noqa: E402

def _app_dir():
    """打包后可执行文件所在目录（prefs 存这里，不能写进临时解包目录）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return HERE


def _ico_path():
    """PyInstaller 放 _MEIPASS，cx_Freeze 放程序目录，源码放 client/。"""
    cands = []
    me = getattr(sys, "_MEIPASS", None)
    if me:
        cands.append(os.path.join(me, "schoolweb.ico"))
    cands.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                              "schoolweb.ico"))
    cands.append(os.path.join(HERE, "schoolweb.ico"))
    for c in cands:
        if os.path.exists(c):
            return c
    return cands[-1]


PREFS = os.path.join(_app_dir(), "client_prefs.json")
ICO = _ico_path()

WM_TASKBAR = None  # make_tray_icon 里按 WM_USER+20 定


# ---------------------------------------------------------------- 托盘图标
# 纯 ctypes 实现（不用 pywin32）：Python WNDPROC 在子线程里与 tkinter 主线程
# 会撞 GIL，所以回调只往队列投事件，由 App._poll 在主线程分发。
import ctypes
from ctypes import wintypes

_TRAY_STATE = {}  # 全局保引用，防 ctypes 回调被 GC

_WM_TASKBAR = win32types_none = None  # 占位，下方赋值

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, ctypes.c_uint,
                             wintypes.WPARAM, wintypes.LPARAM)

WM_TASKBAR_ = 0  # 真正的回调消息号

import ctypes.wintypes as wt

_NID_fields = [
    ("cbSize", wt.DWORD),
    ("hWnd", wt.HWND),
    ("uID", ctypes.c_uint),
    ("uFlags", ctypes.c_uint),
    ("uCallbackMessage", ctypes.c_uint),
    ("hIcon", wintypes.HANDLE),
    ("szTip", wt.WCHAR * 128),
    ("dwState", wt.DWORD),
    ("dwStateMask", wt.DWORD),
    ("szInfo", wt.WCHAR * 256),
    ("uVersion", ctypes.c_uint),
    ("szInfoTitle", wt.WCHAR * 64),
    ("dwInfoFlags", wt.DWORD),
    ("guidItem", ctypes.c_byte * 16),
    ("hBalloonIcon", wintypes.HANDLE),
]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = _NID_fields


NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
WM_LBUTTONUP_, WM_LBUTTONDBLCLK_, WM_RBUTTONUP_ = 0x0202, 0x0203, 0x0205
WM_COMMAND_, WM_DESTROY_, WM_CLOSE_, WM_QUIT_, WM_NULL_ = 0x0111, 0x0010, 0x0010, 0x0012, 0
LR_LOADFROMFILE_ = 0x10
IMAGE_ICON_ = 1

_TRAY_SHOW, _TRAY_EXIT = "show", "exit"

# 64 位下不给 argtypes 的默认 32 位传参会溢出
user32.DefWindowProcW.argtypes = (wintypes.HWND, ctypes.c_uint,
                                  wintypes.WPARAM, wintypes.LPARAM)
user32.DefWindowProcW.restype = LRESULT
user32.PostMessageW.argtypes = (wintypes.HWND, ctypes.c_uint,
                                wintypes.WPARAM, wintypes.LPARAM)
user32.PostMessageW.restype = wintypes.BOOL
user32.SendMessageW.argtypes = (wintypes.HWND, ctypes.c_uint,
                                wintypes.WPARAM, wintypes.LPARAM)
shell32.Shell_NotifyIconW.argtypes = (ctypes.c_uint,
                                      ctypes.POINTER(NOTIFYICONDATAW))
shell32.Shell_NotifyIconW.restype = wintypes.BOOL
user32.CreateWindowExW.argtypes = (
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wintypes.HANDLE, wintypes.HINSTANCE, wintypes.LPVOID)
user32.CreateWindowExW.restype = wintypes.HWND


def _load_hicon():
    hicon = user32.LoadImageW(None, ICO, IMAGE_ICON_, 0, 0,
                              LR_LOADFROMFILE_)
    return hicon if hicon else 0


def make_tray_icon(on_show, on_exit):
    """创建托盘图标，返回 (hwnd, nid, thread, events_queue)。

    事件队列收 _TRAY_SHOW / _TRAY_EXIT，主线程轮询分发，不在
    子线程里碰 tkinter。
    """
    import threading as _t
    global WM_TASKBAR_
    WM_TASKBAR_ = 1024 + 20  # WM_USER + 20

    hinst = kernel32.GetModuleHandleW(None)
    events = queue.Queue()

    def wndproc(hwnd, msg, wparam, lparam):
        if msg == WM_TASKBAR_ and lparam in (WM_LBUTTONUP_, WM_LBUTTONDBLCLK_):
            events.put(_TRAY_SHOW)   # 左键单击/双击→显示窗口
            return 0
        if msg == WM_TASKBAR_ and lparam == WM_RBUTTONUP_:
            menu = user32.CreatePopupMenu()
            user32.AppendMenuW(menu, 0, 1023, "显示窗口")
            user32.AppendMenuW(menu, 0, 1024, "退出")
            pt = wt.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            user32.TrackPopupMenu(menu, 0, pt.x, pt.y, 0, hwnd, None)
            user32.PostMessageW(hwnd, WM_NULL_, 0, 0)
            user32.DestroyMenu(menu)
            return 0
        if msg == WM_COMMAND_ and wparam in (1023, 1024):
            events.put(_TRAY_SHOW if wparam == 1023 else _TRAY_EXIT)
            return 0
        if msg == WM_DESTROY_:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wndproc_ref = WNDPROC(wndproc)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", ctypes.c_uint),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HANDLE),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HANDLE),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    wc = WNDCLASSW()
    wc.style = 0
    wc.lpfnWndProc = wndproc_ref
    wc.hInstance = hinst
    wc.lpszClassName = "schoolweb_tray"
    atom = user32.RegisterClassW(ctypes.byref(wc))

    hwnd = user32.CreateWindowExW(
        0, "schoolweb_tray", "schoolweb-tray", 0,
        0, 0, 0, 0, wintypes.HWND(-3), None, hinst, None)  # HWND_MESSAGE

    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    nid.hWnd = hwnd
    nid.uID = 0
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TASKBAR_
    nid.hIcon = _load_hicon()
    nid.szTip = "schoolweb 客户端"
    shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    tid_holder = {}

    def pump():
        tid_holder["tid"] = kernel32.GetCurrentThreadId()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    t = _t.Thread(target=pump, daemon=True)
    t.start()
    # 等 pump 线程拿到自己的 tid
    import time as _time
    for _ in range(50):
        if tid_holder:
            break
        _time.sleep(0.01)

    _TRAY_STATE.clear()
    _TRAY_STATE.update({"wndproc": wndproc_ref, "nid": nid, "tid": tid_holder.get("tid")})
    return hwnd, nid, t, events


def destroy_tray_icon(hwnd, nid, thread=None, events=None):
    try:
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
    except Exception:
        pass
    try:
        user32.PostMessageW(hwnd, WM_CLOSE_, 0, 0)
        tid = _TRAY_STATE.get("tid")
        if tid:
            kernel32.PostThreadMessageW(tid, WM_QUIT_, 0, 0)
    except Exception:
        pass


# ---------------------------------------------------------------- 主窗口
class App(object):
    def __init__(self, root):
        self.root = root
        root.title("schoolweb 客户端 v1.0")
        root.geometry("430x360")
        if os.path.exists(ICO):
            try:
                root.iconbitmap(ICO)
            except Exception:
                pass
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.q = queue.Queue()
        self.client = client_core.Client(
            on_event=lambda k, t: self.q.put((k, t)))
        self.tray = None
        self.quitting = False

        frm = ttk.Frame(root, padding=10)
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text="大屏地址（ip:port，逗号或换行分隔）：").grid(
            row=0, column=0, sticky="w")
        self.txt_screens = tk.Text(frm, height=4)
        self.txt_screens.grid(row=1, column=0, sticky="ew")

        self.btn_find = ttk.Button(frm, text="搜索大屏（mDNS）",
                                   command=self.on_discover)
        self.btn_find.grid(row=1, column=1, padx=(6, 0), sticky="ns")

        ttk.Label(frm, text="密码：").grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.ent_pw = ttk.Entry(frm, show="*")
        self.ent_pw.grid(row=3, column=0, sticky="ew", columnspan=2)

        self.btn = ttk.Button(frm, text="连接", command=self.on_connect)
        self.btn.grid(row=4, column=0, sticky="ew", pady=8, columnspan=2)

        self.status = tk.Text(frm, height=7, state="disabled",
                              background="#f4f4f4")
        self.status.grid(row=5, column=0, sticky="nsew", columnspan=2)
        frm.columnconfigure(0, weight=1)
        frm.rowconfigure(5, weight=1)

        self._load_prefs()
        root.after(200, self._poll)
        self._log("就绪。填好大屏地址和密码后点连接；关窗会缩到托盘。")

    # ---- 偏好持久化
    def _load_prefs(self):
        try:
            with open(PREFS, "r", encoding="utf-8") as f:
                prefs = json.load(f)
            self.txt_screens.delete("1.0", "end")
            self.txt_screens.insert("1.0", prefs.get("screens", ""))
        except Exception:
            pass

    def _save_prefs(self):
        try:
            with open(PREFS, "w", encoding="utf-8") as f:
                json.dump({"screens": self.txt_screens.get("1.0", "end").strip()},
                          f, ensure_ascii=False)
        except Exception:
            pass

    # ---- UI 事件
    def on_discover(self):
        """mDNS 搜索大屏：后台线程跑 discover，结果合并进地址框。"""
        self.btn_find["state"] = "disabled"
        self.btn_find["text"] = "搜索中…"
        self._log("mDNS 搜索中（约 3 秒）…")

        def work():
            try:
                found = client_core.discover(timeout=3.0)
            except Exception as e:
                found = []
                self.q.put(("find-error", repr(e)))
            self.q.put(("found", found))

        threading.Thread(target=work, daemon=True).start()

    def _merge_found(self, found):
        """把发现结果合并进地址框（去重保序），返回新增数。"""
        existing = client_core.normalize_screens(
            self.txt_screens.get("1.0", "end"))
        merged = list(existing)
        added = 0
        for ip, port, inst in found:
            addr = "%s:%d" % (ip, port)
            if addr not in merged:
                merged.append(addr)
                added += 1
            self._log("  发现大屏 %s -> %s" % (inst, addr))
        self.txt_screens.delete("1.0", "end")
        self.txt_screens.insert("1.0", "\n".join(merged))
        if added:
            self._save_prefs()
        return added

    def on_connect(self):
        if self.btn["text"] == "连接":
            screens = client_core.normalize_screens(
                self.txt_screens.get("1.0", "end"))
            password = self.ent_pw.get()
            if not screens:
                self._log("× 请先填写大屏地址")
                return
            self._save_prefs()
            self.btn["text"] = "断开"
            self.client.start(screens, password)
            self._log("连接中…")
        else:
            self.btn["text"] = "连接"
            self.client.stop()
            self._log("已断开。")

    def on_close(self):
        """关窗 = 缩到托盘；只有托盘『退出』才真退出。"""
        if self.quitting:
            self._really_quit()
            return
        self.root.withdraw()
        if self.tray is None:
            try:
                self.tray = make_tray_icon(self.on_show, self.on_tray_exit)
            except Exception as e:
                self._log("托盘创建失败：%r，改为直接退出" % e)
                self.quitting = True
                self.root.after(50, self._really_quit)

    def on_show(self):
        def show():
            self.root.deiconify()
            self.root.lift()
        self.root.after(0, show)

    def on_tray_exit(self):
        self.root.after(0, self._really_quit)

    def _really_quit(self):
        self.client.stop()
        if self.tray:
            destroy_tray_icon(*self.tray[:3])
            self.tray = None
        self.root.destroy()

    # ---- 后台事件 → UI
    def _poll(self):
        # 托盘事件（ctypes 回调投队列，这里主线程分发，不碰跨线程 tkinter）
        if self.tray is not None:
            try:
                while True:
                    ev = self.tray[3].get_nowait()
                    if ev == "show":
                        self.on_show()
                    elif ev == "exit":
                        self.on_tray_exit()
            except Exception:
                pass
        try:
            while True:
                kind, text = self.q.get_nowait()
                if kind == "connected":
                    self._log("√ " + text)
                elif kind == "beat":
                    self._log("· " + text)
                elif kind == "reconnect":
                    self._log("! " + text)
                elif kind == "found":
                    n = self._merge_found(text)
                    self._log("搜索完成：%d 台大屏，新增 %d 个地址。"
                              % (len(text), n))
                    self.btn_find["state"] = "normal"
                    self.btn_find["text"] = "搜索大屏（mDNS）"
                elif kind == "find-error":
                    self._log("× 搜索失败：" + text)
                    self.btn_find["state"] = "normal"
                    self.btn_find["text"] = "搜索大屏（mDNS）"
                else:
                    self._log("× " + text)
        except queue.Empty:
            pass
        try:
            if self.root.winfo_exists():
                self.root.after(200, self._poll)
        except tk.TclError:
            pass

    def _log(self, text):
        self.status["state"] = "normal"
        self.status.insert("end", "[%s] %s\n"
                           % (time.strftime("%H:%M:%S"), text))
        self.status.see("end")
        self.status["state"] = "disabled"


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
