# -*- coding: utf-8 -*-
"""客户端测试：client_core 逻辑（真实大屏实例）+ GUI/托盘冒烟。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIN38 = r"D:\高晨旭\I=hippo=gcx\the documment\new\高晨旭8\html,js,css,md\WebViewer\win7\python38\python.exe"
sys.path.insert(0, os.path.join(ROOT, "client"))

import os  # noqa: E402

passed, failed = [], []


def check(name, cond, detail=""):
    (passed if cond else failed).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + detail))


def start_dp(port):
    import shutil as sh
    d = tempfile.mkdtemp(prefix="swdp_")
    sh.copy(os.path.join(ROOT, "daping", "daping_server.py"),
            os.path.join(d, "daping_server.py"))
    sh.copy(os.path.join(ROOT, "daping", "mdns_responder.py"),
            os.path.join(d, "mdns_responder.py"))
    with open(os.path.join(d, "config.json"), "w") as f:
        json.dump({"port": port, "admin_password": "adm",
                   "ttl_hours": 12, "clean_interval": 60}, f)
    p = subprocess.Popen([WIN38, "daping_server.py", "--nogui"], cwd=d,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    t0 = time.time()
    while time.time() - t0 < 5:
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/count" % port, timeout=1)
            return p
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("dp not up")


def post(url, body):
    r = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST")
    r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


import client_core  # noqa: E402

P1, P2 = 18101, 18102
d1, d2 = start_dp(P1), start_dp(P2)
try:
    post("http://127.0.0.1:%d/admin_set_password" % P1,
         {"admin_password": "adm", "passwords": ["pw1"]})
    post("http://127.0.0.1:%d/admin_set_password" % P2,
         {"admin_password": "adm", "passwords": ["pw2"]})

    ns = client_core.normalize_screens(
        "127.0.0.1:%d\n http://127.0.0.1:%d ,127.0.0.1:%d" % (P1, P2, P1))
    check("normalize-dedupe", len(ns) == 2, str(ns))

    counts = [("http://127.0.0.1:%d" % P1, 5),
              ("http://127.0.0.1:%d" % P2, 2),
              ("http://bad", None)]
    check("pick-min", client_core.pick_screen(counts) == "http://127.0.0.1:%d" % P2)
    check("pick-all-none", client_core.pick_screen([("a", None)]) is None)

    # P1 上占一个设备，让 P1 count=1、P2 count=0
    post("http://127.0.0.1:%d/auth" % P1, {"password": "pw1"})

    evs = []
    client_core.HEARTBEAT_INTERVAL = 1.0  # 先调小再启动，便于观察心跳
    c = client_core.Client(on_event=lambda k, t: evs.append((k, t)))
    c.start(["127.0.0.1:%d" % P1, "127.0.0.1:%d" % P2], "pw2")  # 裸地址
    deadline = time.time() + 10
    while time.time() < deadline and c.screen is None:
        time.sleep(0.2)
    check("client-picks-least", c.screen == "http://127.0.0.1:%d" % P2, str(c.screen))
    check("client-connected-ev", any(k == "connected" for k, _ in evs), str(evs[:3]))

    evs.clear()
    time.sleep(2.5)
    check("client-beats", any(k == "beat" for k, _ in evs), str(evs[:3]))
    c.stop()

    evs.clear()
    c = client_core.Client(on_event=lambda k, t: evs.append((k, t)))
    c.start(["127.0.0.1:%d" % P2], "wrongpw")
    time.sleep(2)
    check("client-badpw", any(k == "auth-failed" for k, _ in evs), str(evs[:3]))
    c.stop()

    # ---- GUI 冒烟：真开窗、真托盘、关窗隐藏、托盘恢复
    import tkinter as tk
    import app as gui
    root = tk.Tk()
    a = gui.App(root)
    root.withdraw()
    a.txt_screens.delete("1.0", "end")
    a.txt_screens.insert("1.0", "127.0.0.1:%d" % P2)
    a.ent_pw.insert(0, "pw2")
    a.on_connect()
    deadline = time.time() + 8
    while time.time() < deadline and a.client.screen is None:
        root.update()
        time.sleep(0.1)
    check("gui-connects", a.client.screen == "http://127.0.0.1:%d" % P2, str(a.client.screen))
    a.on_connect()
    check("gui-disconnects", a.btn["text"] == "连接")
    root.update()
    a.on_close()  # 关窗 → withdraw + 真建托盘
    root.update()
    check("gui-close-hides", root.state() == "withdrawn", root.state())
    check("gui-tray-created", a.tray is not None, str(a.tray))
    a.on_show()
    root.update()
    check("gui-show-again", root.state() == "normal", root.state())
    a._really_quit()
    print("GUI smoke done")
finally:
    d1.terminate()
    d2.terminate()

print("\n%d passed, %d failed" % (len(passed), len(failed)))
sys.exit(1 if failed else 0)
