# -*- coding: utf-8 -*-
"""schoolweb v1.0 客户端核心逻辑（无 GUI，可无头测试）。

- fetch_counts：并发拉各台大屏 GET /count
- pick_screen ：选未过期白名单 IP 数最少的大屏
- Client      ：auth → 心跳线程（每 10 秒 POST /heartbeat），掉线自动重连
仅标准库。
"""
import json
import socket
import struct
import threading
import time
import urllib.request
import urllib.error

HEARTBEAT_INTERVAL = 10.0

MDNS_GROUP = "224.0.0.251"
MDNS_PORT = 5353
SERVICE = "_schoolweb._tcp.local"
TYPE_PTR, TYPE_A, TYPE_SRV = 12, 1, 33


def _enc_name(name):
    out = b""
    for part in name.rstrip(".").split("."):
        b = part.encode("ascii")
        out += bytes([len(b)]) + b
    return out + b"\x00"


def _dec_name(data, offset):
    labels = []
    pos = offset
    end = None
    while True:
        n = data[pos]
        if n == 0:
            pos += 1
            break
        if n & 0xC0 == 0xC0:
            ptr = struct.unpack(">H", data[pos:pos + 2])[0] & 0x3FFF
            if end is None:
                end = pos + 2
            pos = ptr
            continue
        pos += 1
        labels.append(data[pos:pos + n].decode("utf-8", "replace"))
        pos += n
    return ".".join(labels), (end if end is not None else pos)


def discover(timeout=2.5):
    """mDNS 搜索大屏：返回 [("ip", port, 实例名), ...]，按 ip:port 去重排序。"""
    results = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.settimeout(0.5)
    qid = int(time.time() * 1000) & 0xFFFF
    query = (struct.pack(">6H", qid, 0, 1, 0, 0, 0)
             + _enc_name(SERVICE) + struct.pack(">HH", TYPE_PTR, 1))
    sock.sendto(query, (MDNS_GROUP, MDNS_PORT))
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            data, _addr = sock.recvfrom(4096)
        except socket.timeout:
            continue
        except OSError:
            break
        try:
            if len(data) < 12:
                continue
            _qid, flags, qd, an, _ns, _ar = struct.unpack(">6H", data[:12])
            if not flags & 0x8000:
                continue
            pos = 12
            for _ in range(qd):  # 跳过回显的 question
                _n, pos = _dec_name(data, pos)
                pos += 4
            inst, ip, port = None, None, None
            for _ in range(an):
                _n, pos = _dec_name(data, pos)
                rtype, _c, _ttl, rdlen = struct.unpack(">HHIH", data[pos:pos + 10])
                pos += 10
                rdata = data[pos:pos + rdlen]
                pos += rdlen
                if rtype == TYPE_PTR:
                    inst, _ = _dec_name(data, pos - rdlen)
                elif rtype == TYPE_SRV:
                    port = struct.unpack(">H", rdata[4:6])[0]
                elif rtype == TYPE_A:
                    ip = socket.inet_ntoa(rdata)
            if inst and ip and port:
                results[(ip, port)] = (ip, port, inst)
        except Exception:
            continue
    sock.close()
    return sorted(results.values())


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
