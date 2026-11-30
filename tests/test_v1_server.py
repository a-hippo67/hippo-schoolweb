# -*- coding: utf-8 -*-
"""大屏端 v1.0 端到端测试：服务进程用 Win7 的 Python 3.8 起真实 HTTP 服务。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SERVER_SRC = os.path.join(ROOT, "daping", "daping_server.py")
WIN38 = r"D:\高晨旭\I=hippo=gcx\the documment\new\高晨旭8\html,js,css,md\WebViewer\win7\python38\python.exe"

PORT = 18059
BASE = "http://127.0.0.1:%d" % PORT

passed = []
failed = []


def check(name, cond, detail=""):
    if cond:
        passed.append(name)
        print("PASS %s" % name)
    else:
        failed.append(name)
        print("FAIL %s  %s" % (name, detail))


def req(method, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def start_server(ttl_hours=12):
    """复制脚本到 ASCII 临时目录（可注入测试配置）后启动。"""
    d = tempfile.mkdtemp(prefix="swtest_")
    shutil.copy(SERVER_SRC, os.path.join(d, "daping_server.py"))
    shutil.copy(os.path.join(os.path.dirname(SERVER_SRC), "mdns_responder.py"),
                os.path.join(d, "mdns_responder.py"))
    cfg = {"port": PORT, "admin_password": "admin123",
           "ttl_hours": ttl_hours, "clean_interval": 2}
    with open(os.path.join(d, "config.json"), "w") as f:
        json.dump(cfg, f)
    proc = subprocess.Popen([WIN38, "daping_server.py", "--nogui"], cwd=d,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    # 等端口就绪
    for _ in range(50):
        try:
            req("GET", "/count")
            return proc, d
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("server did not start: %s" % proc.stdout.read())


def main():
    print("server interpreter:", WIN38)
    ver = subprocess.check_output([WIN38, "--version"]).decode().strip()
    check("win7-python38", ver == "Python 3.8.9", ver)

    proc, workdir = start_server()
    try:
        # 1) 空池拒绝认证
        st, body = req("POST", "/auth", {"password": "x"})
        check("empty-pool-reject", st == 401 and not body.get("ok"), str(body))

        # 2) 管理员密码错误
        st, body = req("POST", "/admin_set_password",
                       {"admin_password": "bad", "passwords": ["p1"]})
        check("admin-wrong", st == 403 and not body.get("ok"), str(body))

        # 3) 正确设置密码池（替换语义）
        st, body = req("POST", "/admin_set_password",
                       {"admin_password": "admin123", "passwords": ["p1", "p2"]})
        check("admin-set-ok", st == 200 and body.get("ok"), str(body))
        pool_file = os.path.join(workdir, "passwords.json")
        pool = json.load(open(pool_file))
        check("pool-persisted", len(pool.get("hashes", [])) == 2, str(pool))

        # 4) 错误密码
        st, body = req("POST", "/auth", {"password": "wrong"})
        check("auth-wrong", st == 401, str(body))

        # 5) 正确密码 → 白名单 → count
        st, body = req("POST", "/auth", {"password": "p1"})
        check("auth-ok", st == 200 and body.get("ok"), str(body))
        st, body = req("GET", "/count")
        check("count-1", st == 200 and body.get("count") == 1, str(body))

        # 6) 心跳续期
        st, body = req("POST", "/heartbeat", {})
        check("heartbeat-ok", st == 200 and body.get("ok"), str(body))
    finally:
        proc.terminate()

    # 7) 未认证心跳被拒（老实例已杀，新实例白名单为空）
    proc, _ = start_server()
    try:
        r = urllib.request.Request(BASE + "/heartbeat", data=b"{}", method="POST")
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                st = resp.status
        except urllib.error.HTTPError as e:
            st = e.code
        check("heartbeat-noauth", st == 403, str(st))
    finally:
        proc.terminate()

    # 8) 过期清理：ttl=3.6s，认证后等过期 → count=0、heartbeat 403
    proc, _ = start_server(ttl_hours=0.001)
    try:
        st, body = req("POST", "/admin_set_password",
                       {"admin_password": "admin123", "passwords": ["p9"]})
        st, body = req("POST", "/auth", {"password": "p9"})
        check("shortttl-auth", st == 200, str(body))
        st, body = req("GET", "/count")
        check("shortttl-count-1", body.get("count") == 1, str(body))
        time.sleep(6)  # 超过 ttl(3.6s) + clean_interval(2s)
        st, body = req("GET", "/count")
        check("expired-count-0", body.get("count") == 0, str(body))
        st, body = req("POST", "/heartbeat")
        check("expired-heartbeat-403", st == 403, str(body))
    finally:
        proc.terminate()

    # 9) GUI 模式自检：真开 tkinter 窗口 + 托盘，HTTP 自请求后 autoclose 落盘退出
    gd = tempfile.mkdtemp(prefix="swgui_")
    shutil.copy(SERVER_SRC, os.path.join(gd, "daping_server.py"))
    shutil.copy(os.path.join(os.path.dirname(SERVER_SRC), "mdns_responder.py"),
                os.path.join(gd, "mdns_responder.py"))
    shutil.copy(os.path.join(os.path.dirname(SERVER_SRC), "traywin.py"),
                os.path.join(gd, "traywin.py"))
    shutil.copy(os.path.join(ROOT, "client", "schoolweb.ico"),
                os.path.join(gd, "schoolweb.ico"))
    with open(os.path.join(gd, "config.json"), "w") as f:
        json.dump({"port": 18060, "admin_password": "admin123"}, f)
    p = subprocess.Popen([WIN38, "daping_server.py", "--autoclose", "4"],
                         cwd=gd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        p.wait(timeout=15)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
    st_path = os.path.join(gd, "gui_selfcheck.json")
    st = {}
    if os.path.exists(st_path):
        with open(st_path) as f:
            st = json.load(f)
    check("gui-selfcheck",
          p.returncode == 0 and st.get("tk") and st.get("tray")
          and st.get("http_ok") and st.get("mdns"),
          "rc=%s status=%s" % (p.returncode, st))

    print("\n%d passed, %d failed" % (len(passed), len(failed)))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
