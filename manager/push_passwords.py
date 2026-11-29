# -*- coding: utf-8 -*-
"""schoolweb v1.0 批量推密码脚本（manager 侧，本地批量，无自动通知）。

用法：
    python push_passwords.py screens.txt admin_password 密码1 密码2 ...

screens.txt 每行一个大屏地址 ip:port（支持 # 注释）。
对每台大屏调 POST /admin_set_password，**替换**整个密码池。
仅用标准库，Python 3.7+ 可跑。
"""
import json
import sys
import urllib.request
import urllib.error


def read_screens(path):
    screens = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                screens.append(line)
    return screens


def push(url_base, admin_password, passwords):
    body = json.dumps({
        "admin_password": admin_password,
        "passwords": passwords,
    }).encode("utf-8")
    r = urllib.request.Request(url_base + "/admin_set_password",
                               data=body, method="POST")
    r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status == 200, ""
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error", "")
        except Exception:
            msg = "http %d" % e.code
        return False, msg
    except Exception as e:
        return False, repr(e)


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        sys.exit(2)
    screens_file, admin_password = sys.argv[1], sys.argv[2]
    passwords = sys.argv[3:]
    screens = read_screens(screens_file)
    if not screens:
        print("no screens in %s" % screens_file)
        sys.exit(2)
    ok = 0
    for s in screens:
        base = "http://%s" % s if "://" not in s else s
        good, err = push(base, admin_password, passwords)
        print(("OK  " if good else "FAIL") + " " + s + ("  " + err if err else ""))
        ok += good
    print("%d/%d screens updated" % (ok, len(screens)))
    sys.exit(0 if ok == len(screens) else 1)


if __name__ == "__main__":
    main()
