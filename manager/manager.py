# -*- coding: utf-8 -*-
"""schoolweb v1.0 manager 端 —— 客户端下载占位 + 静态文件服务。

v1.0 规则：manager 不参与认证，只提供客户端下载占位。
- GET  /                ：下载页（列出 download/ 目录下的文件）
- GET  /download/<name> ：下载 manager/download/ 下的文件

用法：python manager.py [端口]（默认 8060）
"""
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if getattr(sys, "frozen", False):
    # PyInstaller onefile：__file__ 在临时解包目录，download/ 必须跟 exe 走
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOWNLOAD_DIR = os.path.join(BASE_DIR, "download")

PAGE = u"""<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8">
<title>schoolweb 客户端下载</title>
<style>body{font-family:"Microsoft YaHei",sans-serif;margin:40px;max-width:640px}
a{display:block;padding:10px 14px;border:1px solid #ccc;margin:8px 0;text-decoration:none}
a:hover{background:#f0f6ff}</style></head>
<body><h1>schoolweb 客户端下载</h1>
<p>选择对应平台的客户端：</p>
%s
<p style="color:#888">manager v1.0 —— 仅提供下载占位，不参与认证。</p>
</body></html>"""


def list_files():
    if not os.path.isdir(DOWNLOAD_DIR):
        os.makedirs(DOWNLOAD_DIR)
    rows = []
    for name in sorted(os.listdir(DOWNLOAD_DIR)):
        p = os.path.join(DOWNLOAD_DIR, name)
        if os.path.isfile(p):
            kb = os.path.getsize(p) / 1024.0
            rows.append(u'<a href="/download/%s">%s <small>(%.1f KB)</small></a>'
                        % (name, name, kb))
    if not rows:
        rows.append(u"<p>（暂无文件，把客户端安装包放进 manager/download/ 即可）</p>")
    return "\n".join(rows)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send_bytes(self, code, ctype, data):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            body = (PAGE % list_files()).encode("utf-8")
            self._send_bytes(200, "text/html; charset=utf-8", body)
            return
        if path.startswith("/download/"):
            name = os.path.basename(path[len("/download/"):])
            fp = os.path.join(DOWNLOAD_DIR, name)
            if os.path.isfile(fp):
                with open(fp, "rb") as f:
                    data = f.read()
                self._send_bytes(200, "application/octet-stream", data)
            else:
                self._send_bytes(404, "text/plain; charset=utf-8",
                                 b"not found")
            return
        self._send_bytes(404, "text/plain; charset=utf-8", b"not found")

    def log_message(self, fmt, *args):
        sys.stdout.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))
        sys.stdout.flush()


def main():
    port = 8060
    if len(sys.argv) > 1:
        port = int(sys.argv[1])
    if not os.path.isdir(DOWNLOAD_DIR):
        os.makedirs(DOWNLOAD_DIR)
    srv = ThreadingHTTPServer(("", port), Handler)
    print("manager v1.0 serving on 0.0.0.0:%d" % port)
    print("download dir: %s" % DOWNLOAD_DIR)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
