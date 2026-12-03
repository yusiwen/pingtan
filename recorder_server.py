#!/usr/bin/env python3
"""Standalone recording service, for when you only want one reference clip (studio has the same feature built in).

    .venv/bin/python recorder_server.py            # http://127.0.0.1:8765
    ssh -N -L 8765:127.0.0.1:8765 you@<host>       # from the laptop, open the tunnel then use localhost

All endpoints come from voice_api.VoiceAPI, shared with studio so the two cannot drift apart.
"""
from __future__ import annotations

import argparse
import getpass
import shutil
import socket
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from voice_api import SCRIPT, VoiceAPI

HERE = Path(__file__).resolve().parent
WEB = HERE / "web"


def audio_input_present() -> bool:
    """Whether this host has a capture device (DGX Spark-class boxes only expose HDMI output)."""
    try:
        return "card " in subprocess.run(["arecord", "-l"], capture_output=True,
                                         text=True).stdout
    except FileNotFoundError:
        return True      # 判不了就别吓人


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Handler(VoiceAPI, BaseHTTPRequestHandler):
    server_version = "slidecast-recorder/1.1"

    def log_message(self, format, *args):  # noqa: A002
        if str(args[1] if len(args) > 1 else "").startswith(("4", "5")):
            sys.stderr.write(f"{self.address_string()} {format % args}\n")

    def do_GET(self):
        import urllib.parse
        u = urllib.parse.urlparse(self.path)
        if u.path in ("/", "/index.html"):
            page = WEB / "recorder.html"
            if not page.exists():
                return self.v_err("web/recorder.html 不存在", 500)
            return self.v_send(200, page.read_bytes(), "text/html; charset=utf-8")
        if self.v_get(u.path, urllib.parse.parse_qs(u.query)):
            return
        self.v_err("not found", 404)

    def do_POST(self):
        import urllib.parse
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if self.v_post(u.path, q, body):
            return
        self.v_err("not found", 404)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()

    if not SCRIPT.exists():
        print(f"!! 缺 {SCRIPT}（朗读稿正文）", file=sys.stderr)
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            print(f"!! 缺 {tool}", file=sys.stderr)

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"录音服务已启动：http://127.0.0.1:{args.port}")
    if args.host == "0.0.0.0":
        print(f"  局域网直连：http://{lan_ip()}:{args.port}（浏览器会拒绝麦克风，只能上传文件）")
    print("  另一台机器要录音，用 SSH 隧道把它变成 localhost：")
    print(f"    ssh -N -L {args.port}:127.0.0.1:{args.port} "
          f"{getpass.getuser()}@{lan_ip()}")
    print(f"    然后在本机浏览器打开 http://localhost:{args.port}")
    if not audio_input_present():
        print("  ⚠ 本机没有录音设备（只有播放口），录音请走上面的隧道或上传文件")
    print("  Ctrl-C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
