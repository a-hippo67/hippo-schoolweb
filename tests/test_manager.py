# -*- coding: utf-8 -*-
"""manager 端测试：下载占位 + push_passwords 真推一台测试大屏。"""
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
WIN38 = r"D:\高晨旭\I=hippo=gcx\the documment\new\高晨旭8\html,js,css,md\WebViewer\win7\python38\python.exe"

MGR_PORT = 18060
DP_PORT = 18059
MGR = "http://127.0.0.1:%d" % MGR_PORT
DP = "http://127.0.0.1:%d" % DP_PORT

passed, failed = [], []


def check(name, cond, detail=""):
    (passed if cond else failed).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + detail))


def wait_port(base, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            urllib.request.urlopen(base + "/", timeout=1)
            return True
        except urllib.error.HTTPError:
            return True
        except Exception:
            time.sleep(0.1)
    return False


def http_json(url, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def main():
    daping_dir = tempfile.mkdtemp(prefix="swdp_")
    shutil.copy(os.path.join(ROOT, "daping", "daping_server.py"),
                os.path.join(daping_dir, "daping_server.py"))
    shutil.copy(os.path.join(ROOT, "daping", "mdns_responder.py"),
                os.path.join(daping_dir, "mdns_responder.py"))
    with open(os.path.join(daping_dir, "config.json"), "w") as f:
        json.dump({"port": DP_PORT, "admin_password": "adm1",
                   "ttl_hours": 12, "clean_interval": 60}, f)
    dp = subprocess.Popen([WIN38, "daping_server.py", "--nogui"], cwd=daping_dir,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    mgr_dir = tempfile.mkdtemp(prefix="swmgr_")
    shutil.copy(os.path.join(ROOT, "manager", "manager.py"),
                os.path.join(mgr_dir, "manager.py"))
    dl = os.path.join(mgr_dir, "download")
    os.makedirs(dl)
    payload = b"schoolweb-client-exe-placeholder-" + os.urandom(64)
    with open(os.path.join(dl, "schoolweb-client.exe"), "wb") as f:
        f.write(payload)
    mgr = subprocess.Popen([WIN38, "manager.py", str(MGR_PORT)], cwd=mgr_dir,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    try:
        check("mgr-up", wait_port(MGR))
        # 1) 首页列出下载文件
        st, body = http_json(MGR + "/")
        ok = st == 200 and b"schoolweb-client.exe" in body
        check("mgr-page-lists-file", ok, str(st))

        # 2) 下载字节一致
        st, data = http_json(MGR + "/download/schoolweb-client.exe")
        check("mgr-download-bytes", st == 200 and data == payload, str(st))

        # 3) 不存在的文件 404
        st, _ = http_json(MGR + "/download/nope.exe")
        check("mgr-download-404", st == 404, str(st))

        check("dp-up", wait_port(DP))
        # 4) push_passwords 真跑：替换大屏密码池
        screens = os.path.join(mgr_dir, "screens.txt")
        with open(screens, "w", encoding="utf-8") as f:
            f.write("# 测试大屏\n127.0.0.1:%d\n" % DP_PORT)
        r = subprocess.call([sys.executable,
                             os.path.join(ROOT, "manager", "push_passwords.py"),
                             screens, "adm1", "np1", "np2"])
        check("push-exit-0", r == 0, str(r))

        # 5) 新密码可用、旧密码不可用（替换语义）
        st, _ = http_json(DP + "/auth", {"password": "np1"})
        check("push-new-pw-works", st == 200, str(st))
        st, _ = http_json(DP + "/auth", {"password": "oldpw"})
        check("push-replace-old-rejected", st == 401, str(st))
    finally:
        dp.terminate()
        mgr.terminate()

    print("\n%d passed, %d failed" % (len(passed), len(failed)))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
