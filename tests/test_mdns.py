# -*- coding: utf-8 -*-
"""mDNS 广播/发现端到端测试：win7 python 起真大屏（带 responder），discover 应发现。
含自定义 mdns_instance（中文实例名）验证。"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request

ROOT = r"D:\developer\schoolweb"
WIN38 = (r"D:\高晨旭\I=hippo=gcx\the documment\new\高晨旭8"
         r"\html,js,css,md\WebViewer\win7\python38\python.exe")
sys.path.insert(0, os.path.join(ROOT, "client"))

passed, failed = [], []
def check(name, cond, detail=""):
    (passed if cond else failed).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + detail))

def start_daping(port, mdns_instance=None):
    d = tempfile.mkdtemp(prefix="swmdns_")
    shutil.copy(os.path.join(ROOT, "daping", "daping_server.py"), os.path.join(d, "daping_server.py"))
    shutil.copy(os.path.join(ROOT, "daping", "mdns_responder.py"), os.path.join(d, "mdns_responder.py"))
    cfg = {"port": port, "admin_password": "adm"}
    if mdns_instance:
        cfg["mdns_instance"] = mdns_instance
    with open(os.path.join(d, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    p = subprocess.Popen([WIN38, "daping_server.py", str(port), "--nogui"], cwd=d,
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
p2 = start_daping(18202, mdns_instance=u"三楼大屏")
try:
    time.sleep(1.2)
    found = client_core.discover(timeout=3.5)
    print("found:", found)
    check("discover-two", {18201, 18202} <= {port for _ip, port, _i in found}, str(found))
    # 默认实例名
    check("default-instance-name",
          any(_inst.startswith("daping-18201") for _ip, _p, _inst in found), str(found))
    # 自定义中文实例名（服务名 = "三楼大屏._schoolweb._tcp.local"）
    check("custom-cn-instance",
          any(_inst.startswith(u"三楼大屏") and port == 18202
              for _ip, port, _inst in found), str(found))
    check("no-crash", True)
finally:
    p1.terminate()
    p2.terminate()

print("\n%d passed, %d failed" % (len(passed), len(failed)))
sys.exit(1 if failed else 0)
