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
用法：python daping_server.py [端口] （配置存于同目录 config.json）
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
        sys.stdout.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))
        sys.stdout.flush()


def _cleaner_loop(state):
    interval = state.cfg["clean_interval"]
    while True:
        time.sleep(interval)
        try:
            n = state.clean()
            if n:
                sys.stdout.write("cleaned %d expired ip(s)\n" % n)
                sys.stdout.flush()
        except Exception as e:
            sys.stdout.write("clean error: %r\n" % e)
            sys.stdout.flush()


def main():
    global STATE
    cfg = load_config()
    if len(sys.argv) > 1:
        cfg["port"] = int(sys.argv[1])
    STATE = State(cfg)
    t = threading.Thread(target=_cleaner_loop, args=(STATE,), daemon=True)
    t.start()
    host = ""
    port = int(cfg["port"])
    # mDNS 广播（_schoolweb._tcp.local），客户端可自动搜索；失败不影响手动输入
    import mdns_responder
    instance = str(cfg.get("mdns_instance") or "").strip()
    try:
        mdns_responder.Responder(port, instance or None).start()
        mdns_ok = True
    except Exception as e:
        sys.stdout.write("mDNS broadcast unavailable: %r\n" % e)
        mdns_ok = False
    srv = ThreadingHTTPServer((host, port), Handler)
    print("daping v1.0 serving on 0.0.0.0:%d (ttl=%dh, clean=%ds)"
          % (port, cfg["ttl_hours"], cfg["clean_interval"]))
    print("address for manual input: %s:%d" % (mdns_responder.local_ip(), port))
    print("mDNS broadcast: %s  instance: %s"
          % ("ON (_schoolweb._tcp)" if mdns_ok else "OFF",
             instance or ("daping-%d" % port)))
    print("admin password: %s  (config.json)" % cfg["admin_password"])
    print("password pool: %s" % ("%d hash(es)" % len(STATE.hashes)
                                 if STATE.hashes else "EMPTY - set via admin_set_password"))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
