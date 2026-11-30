# -*- coding: utf-8 -*-
"""极简 mDNS/DNS-SD responder（纯标准库，Win7/Py3.8 兼容）。

广播 _schoolweb._tcp.local. 服务：PTR(实例) + SRV(端口) + A(本机 IP)。
客户端发 PTR 查询到 224.0.0.251:5353，本模块单播回复整套记录，一次响应即可拿到
实例名、IP、端口。不用压缩指针，编解码双方都按全名处理。
"""
import socket
import struct
import threading

MDNS_GROUP = "224.0.0.251"
MDNS_PORT = 5353
SERVICE = "_schoolweb._tcp.local"

TYPE_PTR, TYPE_A, TYPE_SRV = 12, 1, 33


def local_ip():
    """探测本机出网用的局域网 IP（不真正发包）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def enc_name(name):
    out = b""
    for part in name.rstrip(".").split("."):
        b = part.encode("utf-8")   # 允许中文实例名（RFC 6763 服务名即 UTF-8）
        if not 0 < len(b) < 64:
            raise ValueError("label too long: %r" % part)
        out += bytes([len(b)]) + b
    return out + b"\x00"


def dec_name(data, offset):
    """解码域名（支持压缩指针），返回 (name, next_offset)。"""
    labels = []
    pos = offset
    end = None
    while True:
        if pos >= len(data):
            raise ValueError("truncated name")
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


class Responder(threading.Thread):
    """mDNS 应答线程。instance 留空则用 daping-<port>。"""

    def __init__(self, port, instance=None):
        threading.Thread.__init__(self)
        self.daemon = True
        self.port = int(port)
        self.instance = instance or ("daping-%d" % self.port)
        self.host = self.instance + ".local"
        self.full = self.instance + "." + SERVICE
        self._stop = threading.Event()

    def run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", MDNS_PORT))
        except OSError:
            return  # 5353 被占（系统 mDNS 等）→ 广播不可用，客户端走手动输入
        mreq = socket.inet_aton(MDNS_GROUP) + socket.inet_aton("0.0.0.0")
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        sock.settimeout(0.5)
        while not self._stop.is_set():
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                reply = self._handle(data)
                if reply:
                    sock.sendto(reply, addr)
            except Exception:
                continue
        sock.close()

    def stop(self):
        self._stop.set()

    def _handle(self, data):
        if len(data) < 12:
            return None
        qid, flags, qd, _an, _ns, _ar = struct.unpack(">6H", data[:12])
        if flags & 0x8000:  # 不是查询
            return None
        pos = 12
        matched = False
        for _ in range(qd):
            name, pos = dec_name(data, pos)
            if pos + 4 > len(data):
                return None
            qtype, _qclass = struct.unpack(">HH", data[pos:pos + 4])
            pos += 4
            if (name == SERVICE or name.endswith("." + SERVICE)) and \
                    qtype in (TYPE_PTR, 255):
                matched = True
        if not matched:
            return None
        return self._reply(qid)

    def _reply(self, qid):
        ip = local_ip()
        records = []
        # PTR: _schoolweb._tcp.local -> 实例全名
        records.append((SERVICE, TYPE_PTR, 4500,
                        enc_name(self.full)))
        # SRV: 实例 -> 端口 + 目标主机
        srv = struct.pack(">HHH", 0, 0, self.port) + enc_name(self.host)
        records.append((self.full, TYPE_SRV, 120, srv))
        # A: 目标主机 -> 本机 IP
        records.append((self.host, TYPE_A, 120,
                        socket.inet_aton(ip)))
        out = [struct.pack(">6H", qid, 0x8400, 1, len(records), 0, 0),
               enc_name(SERVICE) + struct.pack(">HH", TYPE_PTR, 1)]
        for name, rtype, ttl, rdata in records:
            out.append(enc_name(name) +
                       struct.pack(">HHIH", rtype, 1, ttl, len(rdata)) + rdata)
        return b"".join(out)
