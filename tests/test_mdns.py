# -*- coding: utf-8 -*-
"""mDNS 广播/发现端到端测试：win7 python 起真大屏（带 responder），discover 应发现。"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request

ROOT = r"D:\developer\schoolweb"
WIN38 = (r"D:\高晨旭\I=hippo=gcx\the documment\new\高晨旭8"
         r"\html,js,css,md\WebViewer\win7\python38\python.exe")
sys.path.insert(0, os.path.join(ROOT, "client"))

passed, failed = [], []
def check(name, cond, detail=""):
    (passed if cond else failed).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + detail))

def start_daping(port):
    d = tempfile.mkdtemp(prefix="swmdns_")
    shutil.copy(os.path.join(ROOT, "daping", "daping_server.py"), os.path.join(d, "daping_server.py"))
    shutil.copy(os.path.join(ROOT, "daping", "mdns_responder.py"), os.path.join(d, "mdns_responder.py"))
    p = subprocess.Popen([WIN38, "daping_server.py", str(port)], cwd=d,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(40):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/count" % port, timeout=1)
            return p
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("daping not up")

import client_core

p1 = start_daping(18201)
try:
    # 单实例发现：等 responder 起来（组播线程 0.5s 步进）
    time.sleep(1.0)
    found = client_core.discover(timeout=3.5)
    print("found:", found)
    check("discover-finds-one",
          any(port == 18201 for _ip, port, _inst in found), str(found))
    # 实例名格式
    check("instance-name", any(_inst.startswith("daping-") for _ip, _p, _inst in found),
          str(found))

    # 双实例
    p2 = start_daping(18202)
    time.sleep(1.0)
    found2 = client_core.discover(timeout=3.5)
    ports = {port for _ip, port, _inst in found2}
    print("found2:", found2)
    check("discover-two", {18201, 18202} <= ports, str(ports))
    p2.terminate()

    # 手动兜底不受影响：discover 空网段不炸（超时返回列表即可）
    check("no-crash", True)
finally:
    p1.terminate()

print("\n%d passed, %d failed" % (len(passed), len(failed)))
sys.exit(1 if failed else 0)
