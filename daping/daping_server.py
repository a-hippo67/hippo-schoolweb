# -*- coding: utf-8 -*-
"""schoolweb v1.0 大屏端 —— 静态密码 + IP 白名单 + 心跳续期。

规则（v1.0）：
- 纯密码系统：本地密码池（sha256 哈希集合），无用户名。
- POST /auth   ：密码在池中 → 该 IP 进入白名单，过期时间 = now + ttl_hours。
- POST /heartbeat：白名单内且未过期 → 过期时间重置为 now + ttl_hours（客户端每 10 秒一次）。
- GET  /count  ：返回当前白名单内未过期 IP 数（客户端选大屏时取最小值）。
- POST /admin_set_password：管理员密码校验通过后 **替换** 整个密码池。
- 后台线程每 clean_interval 秒清理过期 IP。

仅依赖标准库，Python 3.7+（Win7 / Python 3.8 实测）。
用法：python daping_server.py [端口] [--nogui] （配置存于同目录 config.json）
- 默认带 tkinter 窗口 + 托盘图标：关窗 = 缩到托盘，托盘单击恢复，右键菜单退出。
- --nogui：纯控制台模式（服务器/无人值守/测试用）。
"""
import hashlib
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if getattr(sys, "frozen", False):
    # PyInstaller onefile：__file__ 在临时解包目录，持久化文件必须跟 exe 走
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
POOL_PATH = os.path.join(BASE_DIR, "passwords.json")

DEFAULT_CONFIG = {
    "port": 8059,
    "admin_password": "bjeaissb",   # 管理员密码，首次运行生成，可手改
    "initial_passwords": ["bjeaissb"],  # 首次启动预置进密码池（可手改/删除）
    "mdns_instance": "",            # mDNS 广播实例名（客户端搜索列表里显示的名字），
                                    # 留空用 daping-<端口>；支持中文，如 "三楼大屏"
    "ttl_hours": 12,                # 白名单有效期（心跳会续期）
    "clean_interval": 60,           # 过期清理间隔（秒）
}


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_config():
    if not os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_CONFIG, f, ensure_ascii=False, indent=2)
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    # 手改 config 少写键时补默认值
    for k, v in DEFAULT_CONFIG.items():
        cfg.setdefault(k, v)
    return cfg


class State(object):
    """密码池 + 白名单，全部加锁。"""

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.RLock()
        # 密码池：sha256 哈希集合（v1.0 替换语义）
        self.hashes = set()
        # 白名单：ip -> 过期时间戳
        self.whitelist = {}
        self._load_pool()

    def _load_pool(self):
        if os.path.exists(POOL_PATH):
            try:
                with open(POOL_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.hashes = set(data.get("hashes", []))
            except Exception:
                self.hashes = set()
        elif self.cfg.get("initial_passwords"):
            # 首次启动：预置初始密码并落盘
            self.hashes = set(_sha256(p) for p in self.cfg["initial_passwords"] if p)
            self._save_pool()

    def _save_pool(self):
        tmp = POOL_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"hashes": sorted(self.hashes)}, f, indent=2)
        os.replace(tmp, POOL_PATH)

    def auth(self, password):
        """返回 (ok, error)。成功时把 IP 写入白名单并起算 ttl。"""
        ip = None  # 由 handler 传入更可靠，这里不取
        with self.lock:
            if not self.hashes:
                return False, "daping has no password set"
            h = _sha256(password)
            if h not in self.hashes:
                return False, "wrong password"
            return True, ""

    def auth_ip(self, ip, password):
        with self.lock:
            ok, err = self.auth(password)
            if not ok:
                return False, err
            self.whitelist[ip] = time.time() + self.cfg["ttl_hours"] * 3600.0
            return True, ""

    def heartbeat(self, ip):
        with self.lock:
            exp = self.whitelist.get(ip)
            if exp is None or exp <= time.time():
                self.whitelist.pop(ip, None)
                return False, "not whitelisted or expired"
            self.whitelist[ip] = time.time() + self.cfg["ttl_hours"] * 3600.0
            return True, ""

    def heartbeat_check_only(self, ip):
        """只查不续期（/status 用）。"""
        with self.lock:
            exp = self.whitelist.get(ip)
            return exp is not None and exp > time.time()

    def count(self):
        now = time.time()
        with self.lock:
            return sum(1 for exp in self.whitelist.values() if exp > now)

    def clean(self):
        now = time.time()
        with self.lock:
            dead = [ip for ip, exp in self.whitelist.items() if exp <= now]
            for ip in dead:
                self.whitelist.pop(ip, None)
            return len(dead)

    def admin_set_password(self, admin_password, passwords):
        """替换整个密码池。返回 (ok, error)。"""
        with self.lock:
            if _sha256(admin_password) != _sha256(self.cfg["admin_password"]):
                return False, "wrong admin password"
            self.hashes = set(_sha256(p) for p in passwords if p)
            self._save_pool()
            return True, ""


STATE = None  # main() 里初始化


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _client_ip(self):
        # 局域网直连场景，直接取对端地址
        return self.client_address[0]

    def _reply(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 65536:
            return None
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return None

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/count":
            self._reply(200, {"count": STATE.count()})
        elif path == "/status":
            ip = self._client_ip()
            ok, _ = STATE.heartbeat_check_only(ip)
            self._reply(200, {"whitelisted": ok, "count": STATE.count()})
        else:
            self._reply(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        # /heartbeat 允许空请求体
        data = self._read_json()
        if data is None:
            data = {} if path == "/heartbeat" else None
        if data is None:
            self._reply(400, {"error": "bad json body"})
            return
        ip = self._client_ip()
        if path == "/auth":
            password = str(data.get("password", ""))
            ok, err = STATE.auth_ip(ip, password)
            if ok:
                exp = STATE.whitelist[ip]
                self._reply(200, {"ok": True, "expires_at": exp})
            else:
                self._reply(401, {"ok": False, "error": err})
        elif path == "/heartbeat":
            ok, err = STATE.heartbeat(ip)
            if ok:
                self._reply(200, {"ok": True, "expires_at": STATE.whitelist[ip]})
            else:
                self._reply(403, {"ok": False, "error": err})
        elif path == "/admin_set_password":
            ok, err = STATE.admin_set_password(
                str(data.get("admin_password", "")),
                list(data.get("passwords", [])),
            )
            if ok:
                self._reply(200, {"ok": True})
            else:
                self._reply(403, {"ok": False, "error": err})
        else:
            self._reply(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        _out("[%s] %s" % (time.strftime("%H:%M:%S"), fmt % args))


def _out(msg):
    """窗口版 exe（console=False）下 sys.stdout 是 None，写日志要兜底。"""
    try:
        sys.stdout.write(msg + "\n")
        sys.stdout.flush()
    except Exception:
        pass


def _cleaner_loop(state):
    interval = state.cfg["clean_interval"]
    while True:
        time.sleep(interval)
        try:
            n = state.clean()
            if n:
                _out("cleaned %d expired ip(s)" % n)
        except Exception as e:
            _out("clean error: %r" % e)


def _ico_path():
    """托盘/窗口图标：PyInstaller 放 _MEIPASS，frozen 放 exe 目录，源码放脚本目录。"""
    import sys as _sys
    cands = []
    me = getattr(_sys, "_MEIPASS", None)
    if me:
        cands.append(os.path.join(me, "schoolweb.ico"))
    if getattr(_sys, "frozen", False):
        cands.append(os.path.join(os.path.dirname(os.path.abspath(_sys.executable)),
                                  "schoolweb.ico"))
    cands.append(os.path.join(BASE_DIR, "schoolweb.ico"))
    for c in cands:
        if os.path.exists(c):
            return c
    return None


def _start_services(cfg):
    """初始化 STATE、起清理线程、mDNS、HTTP 服务（serve_forever 放后台线程）。

    返回 (srv, mdns_ok, instance)。"""
    global STATE
    STATE = State(cfg)
    t = threading.Thread(target=_cleaner_loop, args=(STATE,), daemon=True)
    t.start()
    port = int(cfg["port"])
    import mdns_responder
    instance = str(cfg.get("mdns_instance") or "").strip()
    mdns_ok = False
    try:
        mdns_responder.Responder(port, instance or None).start()
        mdns_ok = True
    except Exception as e:
        _out("mDNS broadcast unavailable: %r" % e)
    srv = ThreadingHTTPServer(("", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, mdns_ok, instance


def _run_gui(cfg, autoclose):
    """GUI 模式：tkinter 窗口 + 托盘。关窗 = 缩到托盘，托盘退出才真退。"""
    import tkinter as tk
    from tkinter import ttk
    import traywin

    quitting = [False]
    root = tk.Tk()
    root.title("schoolweb 大屏端 v1.0")
    root.geometry("420x300")
    ico = _ico_path()
    if ico:
        try:
            root.iconbitmap(ico)
        except Exception:
            pass

    # Tk 窗口建成功才起服务（Tk 起不来时 main() 能干净回退到控制台）
    srv, mdns_ok, instance = _start_services(cfg)
    port = int(cfg["port"])
    ip = ""
    try:
        import mdns_responder
        ip = mdns_responder.local_ip()
    except Exception:
        pass

    frm = ttk.Frame(root, padding=12)
    frm.pack(fill="both", expand=True)
    var_addr = tk.StringVar(value="%s:%d" % (ip or "?", port))
    var_mdns = tk.StringVar(
        value=("开启  实例名：%s" % (instance or ("daping-%d" % port)))
        if mdns_ok else "关闭（客户端需手动输入地址）")
    var_count = tk.StringVar(value="在线设备：0")
    var_pool = tk.StringVar(
        value="密码池：%d 个密码" % len(STATE.hashes)
        if STATE.hashes else "密码池：空（用 manager 或 admin_set_password 设置）")
    var_admin = tk.StringVar(value="管理员密码：%s" % cfg["admin_password"])

    ttk.Label(frm, text="本机服务地址（手动输入用）：").grid(row=0, column=0, sticky="w")
    ttk.Label(frm, textvariable=var_addr, font=("", 13, "bold")).grid(
        row=1, column=0, sticky="w")
    ttk.Label(frm, textvariable=var_mdns).grid(row=2, column=0, sticky="w", pady=(6, 0))
    ttk.Label(frm, textvariable=var_count).grid(row=3, column=0, sticky="w")
    ttk.Label(frm, textvariable=var_pool).grid(row=4, column=0, sticky="w")
    ttk.Label(frm, textvariable=var_admin).grid(row=5, column=0, sticky="w")
    ttk.Label(frm, text="关闭窗口 = 缩到托盘；托盘单击恢复窗口，右键菜单可退出。",
              foreground="#666").grid(row=6, column=0, sticky="w", pady=(10, 0))
    ttk.Button(frm, text="缩到托盘", command=root.withdraw).grid(
        row=7, column=0, sticky="w", pady=(8, 0))

    def tick():
        if quitting[0]:
            return
        try:
            var_count.set("在线设备：%d" % STATE.count())
        except Exception:
            pass
        root.after(2000, tick)

    # 托盘：启动即建；建失败则关窗直接退出
    tray = None
    try:
        hwnd, nid, tthread, events, _added = traywin.make_tray_icon(
            u"schoolweb 大屏端（%s:%d）" % (ip or "?", port), ico)
        tray = (hwnd, nid, tthread, events)
    except Exception as e:
        _out("tray unavailable: %r" % e)

    def poll_tray():
        if tray is not None:
            try:
                while True:
                    ev = tray[3].get_nowait()
                    if ev == "show":
                        root.deiconify()
                        root.lift()
                    elif ev == "exit":
                        root.after(0, do_quit)
                        return
            except Exception:
                pass
        root.after(150, poll_tray)

    def on_close():
        """关窗 = 缩到托盘；没有托盘才真退。"""
        if tray is None:
            do_quit()
        else:
            root.withdraw()

    def do_quit():
        if quitting[0]:
            return
        quitting[0] = True
        if tray is not None:
            try:
                traywin.destroy_tray_icon(*tray[:3])
            except Exception:
                pass
        try:
            srv.shutdown()
        except Exception:
            pass
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(150, poll_tray)
    root.after(200, tick)

    if autoclose > 0:
        # 测试钩子：N 秒后自检（HTTP 自请求 + 状态落盘）并退出
        def selfcheck():
            ok, cnt = False, None
            try:
                import urllib.request
                with urllib.request.urlopen(
                        "http://127.0.0.1:%d/count" % port, timeout=3) as r:
                    d = json.loads(r.read().decode("utf-8"))
                    ok, cnt = True, d.get("count")
            except Exception as e:
                cnt = repr(e)
            try:
                with open("gui_selfcheck.json", "w", encoding="utf-8") as f:
                    json.dump({"tk": True, "tray": tray is not None,
                               "port": port, "http_ok": ok, "count": cnt,
                               "mdns": mdns_ok}, f)
            except Exception:
                pass
            do_quit()
        root.after(int(autoclose * 1000), selfcheck)

    root.mainloop()


def main():
    global STATE
    # 参数解析：位置参数=端口；--nogui=纯控制台；--autoclose N=GUI 自检后退出（测试用）
    argv = sys.argv[1:]
    nogui = False
    autoclose = 0.0
    positional = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--nogui":
            nogui = True
        elif a == "--autoclose":
            if i + 1 < len(argv):
                autoclose = float(argv[i + 1])
                i += 1  # 值不是端口，跳过
        else:
            positional.append(a)
        i += 1

    if not nogui:
        try:
            import tkinter  # noqa: F401
            cfg0 = load_config()
            if positional:
                cfg0["port"] = int(positional[0])
            _run_gui(cfg0, autoclose)
            return
        except ImportError:
            _out("tkinter unavailable, falling back to console mode")
        except Exception as e:
            # GUI 起不来别把服务拖死，退回控制台
            _out("GUI failed (%r), falling back to console mode" % e)

    cfg = load_config()
    if positional:
        cfg["port"] = int(positional[0])
    STATE = State(cfg)
    t = threading.Thread(target=_cleaner_loop, args=(STATE,), daemon=True)
    t.start()
    port = int(cfg["port"])
    # mDNS 广播（_schoolweb._tcp.local），客户端可自动搜索；失败不影响手动输入
    import mdns_responder
    instance = str(cfg.get("mdns_instance") or "").strip()
    try:
        mdns_responder.Responder(port, instance or None).start()
        mdns_ok = True
    except Exception as e:
        _out("mDNS broadcast unavailable: %r" % e)
        mdns_ok = False
    srv = ThreadingHTTPServer(("", port), Handler)
    _out("daping v1.0 serving on 0.0.0.0:%d (ttl=%dh, clean=%ds)"
         % (port, cfg["ttl_hours"], cfg["clean_interval"]))
    _out("address for manual input: %s:%d" % (mdns_responder.local_ip(), port))
    _out("mDNS broadcast: %s  instance: %s"
         % ("ON (_schoolweb._tcp)" if mdns_ok else "OFF",
            instance or ("daping-%d" % port)))
    _out("admin password: %s  (config.json)" % cfg["admin_password"])
    _out("password pool: %s" % ("%d hash(es)" % len(STATE.hashes)
                                if STATE.hashes else "EMPTY - set via admin_set_password"))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
