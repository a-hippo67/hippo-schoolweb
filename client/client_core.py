# -*- coding: utf-8 -*-
"""schoolweb v1.0 客户端核心逻辑（无 GUI，可无头测试）。

- fetch_counts：并发拉各台大屏 GET /count
- pick_screen ：选未过期白名单 IP 数最少的大屏
- Client      ：auth → 心跳线程（每 10 秒 POST /heartbeat），掉线自动重连
仅标准库。
"""
import json
import threading
import time
import urllib.request
import urllib.error

HEARTBEAT_INTERVAL = 10.0


def _http_json(url, body=None, timeout=5):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(url, data=data,
                               method="POST" if data else "GET")
    r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {}
    except Exception as e:
        return None, {"error": repr(e)}


def normalize_screens(text):
    """"ip:port, ip:port" 或多行 → 列表，去重保序。"""
    out = []
    for chunk in text.replace(",", "\n").replace(";", "\n").split("\n"):
        s = chunk.strip()
        if s and "://" not in s:
            s = "http://" + s
        if s and s not in out:
            out.append(s)
    return out


def fetch_counts(screens):
    """并发查 count → [(screen, count 或 None)]。"""
    results = [None] * len(screens)

    def one(i, s):
        st, body = _http_json(s + "/count")
        results[i] = (s, body.get("count") if st == 200 else None)

    threads = [threading.Thread(target=one, args=(i, s), daemon=True)
               for i, s in enumerate(screens)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=6)
    return [r for r in results if r is not None]


def pick_screen(counts):
    """选 count 最少的（count 未知的不选）。返回 screen 或 None。"""
    known = [(c, s) for s, c in counts if c is not None]
    if not known:
        return None
    return min(known)[1]


class Client(object):
    """认证 + 心跳。on_event(kind, text) 在工作线程回调，UI 层自行调度。"""

    def __init__(self, on_event=None):
        self.on_event = on_event or (lambda kind, text: None)
        self._stop = threading.Event()
        self._thread = None
        self.screen = None
        self.password = None
        self.expires_at = None

    def start(self, screens, password):
        self.stop()
        norm = []
        for s in screens:
            s = s.strip()
            if s and "://" not in s:
                s = "http://" + s
            if s and s not in norm:
                norm.append(s)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run,
                                        args=(norm, password),
                                        daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=12)
        self._thread = None
        self.screen = None

    def _emit(self, kind, text):
        try:
            self.on_event(kind, text)
        except Exception:
            pass

    def _run(self, screens, password):
        fail = 0
        while not self._stop.is_set():
            if self.screen is None:
                counts = fetch_counts(screens)
                target = pick_screen(counts)
                if target is None:
                    self._emit("error", "所有大屏都不可达，%d 秒后重试" % 5)
                    self._stop.wait(5.0)
                    continue
                st, body = _http_json(target + "/auth", {"password": password})
                if st == 200 and body.get("ok"):
                    self.screen = target
                    self.password = password
                    self.expires_at = body.get("expires_at")
                    fail = 0
                    self._emit("connected", "%s 连接成功（在线设备 %s 台）"
                               % (target, dict(fetch_counts([target]))[target]))
                else:
                    self._emit("auth-failed",
                               "%s 认证失败：%s" % (target, body.get("error", st)))
                    self._stop.wait(5.0)
                    continue
            else:
                self._stop.wait(HEARTBEAT_INTERVAL)
                if self._stop.is_set():
                    break
                st, body = _http_json(self.screen + "/heartbeat", {})
                if st == 200 and body.get("ok"):
                    self.expires_at = body.get("expires_at")
                    fail = 0
                    self._emit("beat", "心跳正常，过期时间 %s"
                               % time.strftime("%m-%d %H:%M",
                                               time.localtime(self.expires_at)))
                else:
                    fail += 1
                    self._emit("lost", "心跳失败 %d 次（%s）" % (fail, body.get("error")))
                    if fail >= 3:
                        self.screen = None
                        self._emit("reconnect", "重新认证…")
