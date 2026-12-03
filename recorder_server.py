#!/usr/bin/env python3
"""录音服务：浏览器打开就能照着稿子录，服务端自动体检 + 切克隆片段。

    .venv/bin/python recorder_server.py                 # http://127.0.0.1:8765
    .venv/bin/python recorder_server.py --host 0.0.0.0  # 手机也能连（会打印局域网地址）

接口（都是本机/局域网内部用，不鉴权，别暴露到公网）：
    GET  /                    录音页面
    GET  /api/script          朗读稿正文
    GET  /api/state           当前已有哪些产物
    POST /api/record          原始音频字节，返回体检结果
    POST /api/split           对已存录音跑 ASR 切片，返回候选片段
    GET  /api/clip/<name>     取片段音频/文本（支持 Range，方便拖进度条）
    POST /api/choose?name=    选定最终参考片段
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable
VOICES = HERE / "voices"
TAKES = VOICES / "takes"
REFS = VOICES / "refs"
SAMPLES = VOICES / "samples"
SCRIPT = VOICES / "ref.txt"

# 验收用的试听文本：故意和朗读稿不同（否则听不出是"克隆"还是"回放"），
# 中间带数字和分句，顺便暴露吃字/卡顿
SAMPLE_TEXT = (
    "这一页我主要讲三件事。第一，问题到底出在哪里；第二，怎么判断严重程度；"
    "第三，由谁来跟进。这个月的转化率是百分之十二点八，比上个月提高了三个百分点。"
    "如果听完觉得音色和语速都接近你本人，就可以直接拿去给整份课件配音了。"
)
PAGE = HERE / "web" / "recorder.html"

CLIP_RE = re.compile(r"^clip\d+\.(wav|txt)$")
AUDIO_EXT = {"webm": ".webm", "mp4": ".mp4", "m4a": ".m4a", "ogg": ".ogg",
             "wav": ".wav", "mp3": ".mp3", "amr": ".amr", "aac": ".aac"}


def run_json(cmd: list[str], timeout: int = 900) -> dict:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    out = (r.stdout or "").strip().splitlines()
    for line in reversed(out):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return {"error": f"命令没有返回 JSON：{(r.stderr or r.stdout)[-600:]}"}


def latest_take() -> Path | None:
    if not TAKES.is_dir():
        return None
    takes = sorted(TAKES.glob("take-*"), key=lambda p: p.stat().st_mtime)
    return takes[-1] if takes else None


def state() -> dict:
    take = latest_take()
    clips = sorted(REFS.glob("clip*.wav")) if REFS.is_dir() else []
    choice = None
    cj = VOICES / "CHOICE.json"
    if cj.exists():
        try:
            choice = json.loads(cj.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            choice = None
    items = []
    for p in clips:
        txtf = REFS / (p.stem + ".txt")
        txt = txtf.read_text(encoding="utf-8").strip() if txtf.exists() else ""
        dur = float(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(p)],
            capture_output=True, text=True).stdout.strip() or 0)
        chars = len(re.sub(r"\s+", "", txt))
        items.append({"name": p.name, "text": txt, "dur": round(dur, 2),
                      "chars": chars, "rate": round(chars / dur, 2) if dur else 0})
    # 与 ref_cutter 同一套推荐规则，刷新页面也不会丢"推荐"标记
    if items:
        best = max(items, key=lambda c: (min(c["rate"], 4.6), c["chars"]))
        for c in items:
            c["recommended"] = c["name"] == best["name"]
    return {
        "take": str(take.relative_to(HERE)) if take else None,
        "normalized": (VOICES / "me.wav").exists(),
        "clips": items,
        "choice": choice,
        "script_chars": len(re.sub(r"\s+", "", SCRIPT.read_text(encoding="utf-8")))
        if SCRIPT.exists() else 0,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "slidecast-recorder/1.0"

    def log_message(self, format, *args):  # noqa: A002  安静点，只记 4xx/5xx
        if str(args[1] if len(args) > 1 else "").startswith(("4", "5")):
            sys.stderr.write(f"{self.address_string()} {format % args}\n")

    # ------------------------------------------------------------ helpers
    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _err(self, msg: str, code: int = 400):
        self._json({"error": msg}, code)

    def _range_file(self, path: Path, ctype: str):
        data = path.read_bytes()
        rng = self.headers.get("Range", "")
        m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
        if not m:
            return self._send(200, data, ctype)
        start = int(m.group(1) or 0)
        end = int(m.group(2) or len(data) - 1)
        end = min(end, len(data) - 1)
        chunk = data[start:end + 1]
        self.send_response(206)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
        self.send_header("Content-Length", str(len(chunk)))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        self.wfile.write(chunk)

    # ------------------------------------------------------------ GET
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = u.path
        if p in ("/", "/index.html"):
            if not PAGE.exists():
                return self._err("web/recorder.html 不存在", 500)
            return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if p == "/api/script":
            if not SCRIPT.exists():
                return self._err("voices/ref.txt 不存在", 404)
            return self._json({"text": SCRIPT.read_text(encoding="utf-8")})
        if p == "/api/state":
            return self._json(state())
        if p.startswith("/api/clip/"):
            name = urllib.parse.unquote(p.rsplit("/", 1)[-1])
            if not CLIP_RE.match(name):
                return self._err("非法文件名", 400)
            f = REFS / name
            if not f.exists():
                return self._err("片段不存在", 404)
            ctype = "audio/wav" if name.endswith(".wav") else "text/plain; charset=utf-8"
            return self._range_file(f, ctype)
        if p.startswith("/api/sample/"):
            name = urllib.parse.unquote(p.rsplit("/", 1)[-1])
            if not re.match(r"^sample-\w+-\w+\.wav$", name):
                return self._err("非法文件名", 400)
            f = SAMPLES / name
            if not f.exists():
                return self._err("试听不存在", 404)
            return self._range_file(f, "audio/wav")
        if p.startswith("/api/take/"):
            name = urllib.parse.unquote(p.rsplit("/", 1)[-1])
            if not re.match(r"^take-[\w.\-]+$", name):
                return self._err("非法文件名", 400)
            f = TAKES / name
            if not f.exists():
                return self._err("录音不存在", 404)
            return self._range_file(f, "audio/webm")
        return self._err("not found", 404)

    # ------------------------------------------------------------ POST
    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""

        if u.path == "/api/record":
            if len(body) < 4000:
                return self._err("音频太小（浏览器没录到东西？）")
            name = (self.headers.get("X-Filename") or "rec.webm").lower()
            ext = AUDIO_EXT.get(Path(name).suffix.lstrip("."), ".webm")
            TAKES.mkdir(parents=True, exist_ok=True)
            take = TAKES / f"take-{int(time.time())}{ext}"
            take.write_bytes(body)
            rep = run_json([PY, str(HERE / "voice_sample.py"), str(take),
                            "-o", str(VOICES / "me.wav"),
                            "--ref-text", str(SCRIPT), "--json"])
            rep["take"] = str(take.relative_to(HERE))
            rep["take_name"] = take.name
            return self._json(rep)

        if u.path == "/api/split":
            take = latest_take()
            if take is None:
                return self._err("还没有录音", 404)
            src = VOICES / "me.wav" if (VOICES / "me.wav").exists() else take
            rep = run_json([PY, str(HERE / "ref_cutter.py"), str(src),
                            "--script", str(SCRIPT), "--outdir", str(REFS), "--json"])
            return self._json(rep)

        if u.path == "/api/preview":
            name = (q.get("name") or [""])[0]
            if not CLIP_RE.match(name) or not name.endswith(".wav"):
                return self._err("非法片段名")
            clip = REFS / name
            txt = REFS / (clip.stem + ".txt")
            if not clip.exists() or not txt.exists():
                return self._err("片段不存在", 404)
            # 同一段参考 + 同一试听文本只合成一次（f5 每轮要重载模型，别浪费）
            key = hashlib.sha1(
                (SAMPLE_TEXT + clip.name + str(clip.stat().st_size)).encode()).hexdigest()[:8]
            SAMPLES.mkdir(parents=True, exist_ok=True)
            dst = SAMPLES / f"sample-{clip.stem}-{key}.wav"
            t0 = time.time()
            cached = dst.exists()
            if not cached:
                r = subprocess.run(
                    [PY, str(HERE / "tts.py"), SAMPLE_TEXT, str(dst),
                     "--engine", "f5", "--ref", str(clip),
                     "--ref-text-file", str(txt)],
                    capture_output=True, text=True, timeout=600)
                if r.returncode != 0 or not dst.exists():
                    return self._json(
                        {"error": f"合成失败：{(r.stderr or r.stdout)[-400:]}"}, 500)
            elapsed = round(time.time() - t0, 1)
            dur = float(subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(dst)],
                capture_output=True, text=True).stdout.strip() or 0)
            return self._json({
                "sample_url": f"/api/sample/{dst.name}",
                "sample": str(dst.relative_to(HERE)),
                "duration": round(dur, 2), "elapsed": elapsed, "cached": cached,
                "engine": "f5", "text": SAMPLE_TEXT,
                "ref": str(clip.relative_to(HERE)),
                "ref_text": txt.read_text(encoding="utf-8").strip(),
            })

        if u.path == "/api/accept":
            name = (q.get("name") or [""])[0]
            sample = (q.get("sample") or [""])[0]
            if not CLIP_RE.match(name) or not name.endswith(".wav"):
                return self._err("非法片段名")
            clip = REFS / name
            txt = REFS / (clip.stem + ".txt")
            if not clip.exists():
                return self._err("片段不存在", 404)
            obj = {"clip": str(clip.relative_to(HERE)),
                   "text": str(txt.relative_to(HERE)) if txt.exists() else None,
                   "sample": sample or None,
                   "accepted_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "cmd": (f"--engine f5 --ref {clip.relative_to(HERE)} "
                           f"--ref-text-file {txt.relative_to(HERE)}")}
            (VOICES / "CHOICE.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
            return self._json(obj)

        if u.path == "/api/choose":
            name = (q.get("name") or [""])[0]
            if not CLIP_RE.match(name) or not name.endswith(".wav"):
                return self._err("非法片段名")
            clip = REFS / name
            if not clip.exists():
                return self._err("片段不存在", 404)
            txt = REFS / (clip.stem + ".txt")
            obj = {"clip": str(clip.relative_to(HERE)),
                   "text": str(txt.relative_to(HERE)) if txt.exists() else None,
                   "cmd": (f"--engine f5 --ref {clip.relative_to(HERE)} "
                           f"--ref-text-file {txt.relative_to(HERE)}")}
            (VOICES / "CHOICE.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
            return self._json(obj)

        return self._err("not found", 404)


def audio_input_present() -> bool:
    """本机有没有采集设备（DGX Spark 这类机器只有 HDMI 输出）。"""
    try:
        r = subprocess.run(["arecord", "-l"], capture_output=True, text=True)
        return "card " in r.stdout
    except FileNotFoundError:
        return True   # 判不了就别吓人


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()

    VOICES.mkdir(exist_ok=True)
    if not SCRIPT.exists():
        print(f"!! 缺 {SCRIPT}（朗读稿正文），先按 voices/朗读稿.md 建一个", file=sys.stderr)
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            print(f"!! 缺 {tool}", file=sys.stderr)

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"录音服务已启动：http://127.0.0.1:{args.port}")
    if args.host == "0.0.0.0":
        print(f"  局域网直连：http://{lan_ip()}:{args.port}"
              f"  （浏览器会拒绝麦克风，只能浏览/上传文件）")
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
