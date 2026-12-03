#!/usr/bin/env python3
"""slidecast studio：一条龙的网页流水线。

    上传语料（pdf/docx/pptx/md/txt/视频/音频/网页） → 选音色（预置 or 克隆自己的录音）
    → 出片（PPT + 口播 + 字幕 → 1080p mp4）→ 在线看成果、下载 pptx/srt

    .venv/bin/python studio_server.py                  # http://127.0.0.1:8770
    .venv/bin/python studio_server.py --port 8770

任务目录：jobs/<jobid>/（gitignore 掉了），每个任务一次完整跑批，互不干扰。
同一时刻只跑一个渲染（f5 和 ffmpeg 都很吃资源），其余排队。
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import uuid
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from voice_api import VoiceAPI, clone_refs, voice_state  # noqa: F401

HERE = Path(__file__).resolve().parent
PY = sys.executable
JOBS = HERE / "jobs"
VOICES = HERE / "voices"
REFS = VOICES / "refs"
WEB = HERE / "web"
SCRIPT = VOICES / "ref.txt"

# 预置音色（edge-tts，免费无需模型）
EDGE_VOICES = [
    ("zh-CN-YunxiNeural", "云希 · 年轻男声，偏轻快"),
    ("zh-CN-YunjianNeural", "云健 · 男声，播报感强"),
    ("zh-CN-YunyangNeural", "云扬 · 男声，新闻播报"),
    ("zh-CN-XiaoxiaoNeural", "晓晓 · 女声，自然"),
    ("zh-CN-XiaoyiNeural", "晓伊 · 女声，偏年轻"),
]

# CLI 输出 → 进度
STAGE_RULES = [
    (re.compile(r"^\s*\[URL\]"), 8, "下载语料"),
    (re.compile(r"^\s*\[(字幕|音频|视频|ASR)\]"), 12, "处理视频"),
    (re.compile(r"→ .*source\.md"), 18, "语料就绪"),
    (re.compile(r"== 1/4"), 6, "解析材料"),
    (re.compile(r"== 2/4"), 20, "生成讲稿"),
    (re.compile(r"built .*?: (\d+) slides"), 34, "排版 PPT"),
    (re.compile(r"== 3/4"), 40, "配音"),
    (re.compile(r"TTS done"), 70, "配音完成"),
    (re.compile(r"^\s+seg \d+"), 84, "渲染画面"),
    (re.compile(r"拍摄完成"), 98, "封装视频"),
]


class Job:
    def __init__(self, jid: str, filename: str, upload: Path | None = None,
                 src: str | None = None):
        self.id = jid
        self.filename = filename
        self.upload = upload                     # None = 语料来自 URL，没有上传文件
        self.src = src or (str(upload) if upload else "")
        self.dir = upload.parent.parent if upload else (JOBS / jid)   # jobs/<id>
        self.day = self.dir / "day"
        self.created = time.time()
        self.status = "uploaded"                 # uploaded|queued|running|done|failed|canceled
        self.progress = 0
        self.stage = "待配置"
        self.log: list[str] = []
        self.error = ""
        self.config: dict = {}
        self.result: dict = {}
        self.proc: subprocess.Popen | None = None

    @property
    def video(self) -> Path:
        return self.day / "out.mp4"

    def public(self, log_from: int = 0) -> dict:
        d = {
            "id": self.id, "filename": self.filename, "status": self.status,
            "progress": self.progress, "stage": self.stage, "error": self.error,
            "config": self.config, "created": self.created,
            "log": self.log[log_from:], "log_total": len(self.log),
            "result": self.result,
        }
        if self.video.exists():
            d["video"] = f"/api/jobs/{self.id}/out.mp4"
            d["video_size"] = self.video.stat().st_size
        for key, name in (("pptx", "deck.pptx"), ("deck", "deck.json"),
                          ("subs", "build/subs.srt")):
            f = self.day / name
            if f.exists():
                d[key] = f"/api/jobs/{self.id}/{name}"
        return d


JOBS_LOCK = threading.Lock()
JOBS_DB: "OrderedDict[str, Job]" = OrderedDict()
RUN_LOCK = threading.Lock()          # 同一时刻只跑一个


def save_meta(job: Job) -> None:
    """把状态写进 jobs/<id>/meta.json —— 服务重启后据此恢复，而不是当新任务。"""
    try:
        (job.dir / "meta.json").write_text(json.dumps({
            "id": job.id, "filename": job.filename, "created": job.created,
            "status": job.status, "stage": job.stage, "progress": job.progress,
            "config": job.config, "result": job.result, "error": job.error,
            "src": job.src,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def push(job: Job, line: str) -> None:
    line = line.rstrip()
    if not line:
        return
    job.log.append(line)
    for rx, pct, stage in STAGE_RULES:
        if rx.search(line):
            job.progress = max(job.progress, pct)
            job.stage = stage
            break


def worker(job: Job, cfg: dict) -> None:
    """按配置快照拼出 slidecast 命令行，跑完更新状态。

    配置必须是传入的快照：多个 start 请求同时进来时，读 job.config 会拿到别人的。
    """
    engine = cfg.get("engine", "edge")
    cmd = [PY, str(HERE / "slidecast.py"), "run", job.src,
           "-d", str(job.day), "--minutes", str(cfg.get("minutes", 3)),
           "--mode", cfg.get("mode", "auto"), "--engine", engine,
           "--title", job.filename.rsplit(".", 1)[0]]
    if engine == "edge":
        cmd += ["--voice", cfg.get("voice", "zh-CN-YunxiNeural")]
        if cfg.get("rate"):
            cmd += [f"--rate={cfg['rate']}"]
    else:
        cmd += ["--ref", cfg["ref"]]
        if cfg.get("ref_text"):
            cmd += ["--ref-text-file", cfg["ref_text"]]
        if cfg.get("tts_url"):
            cmd += ["--tts-url", cfg["tts_url"]]
    if cfg.get("asr_model"):
        cmd += ["--asr-model", cfg["asr_model"]]

    job.status = "running"
    job.stage = "排队等待资源"
    save_meta(job)
    with RUN_LOCK:
        job.stage = "启动流水线"
        push(job, "$ " + " ".join(cmd))
        try:
            job.proc = subprocess.Popen(
                cmd, cwd=str(HERE), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, bufsize=1,
                env={**__import__("os").environ, "PYTHONUNBUFFERED": "1"})
            assert job.proc.stdout is not None
            for line in job.proc.stdout:
                push(job, re.sub(r"\x1b\[[0-9;]*m", "", line))
            rc = job.proc.wait()
        except Exception as e:                                   # noqa: BLE001
            job.status, job.error = "failed", f"{type(e).__name__}: {e}"
            push(job, traceback.format_exc())
            save_meta(job)
            return
    if rc != 0:
        job.status = "failed"
        job.error = job.error or f"流水线退出码 {rc}，看日志最后几行"
        job.stage = "失败"
        save_meta(job)
        return
    if job.video.exists():
        dur = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(job.video)],
            capture_output=True, text=True).stdout.strip()
        job.result = {"duration": round(float(dur or 0), 1),
                      "size_mb": round(job.video.stat().st_size / 1e6, 1)}
        job.progress, job.stage, job.status = 100, "完成", "done"
    else:
        job.status, job.error, job.stage = "failed", "没有生成 out.mp4", "失败"
    save_meta(job)


def start_job(job: Job, cfg: dict) -> None:
    job.config = cfg
    job.status = "queued"
    job.progress = 0
    job.stage = "排队中"
    job.log.clear()
    job.error = ""
    save_meta(job)
    snapshot = dict(cfg)
    t = threading.Thread(target=worker, args=(job, snapshot), daemon=True)
    t.start()


def list_voices() -> dict:
    refs = clone_refs()
    if refs:                     # 和 ref_cutter / 录音页同一套推荐规则
        best = max(refs, key=lambda c: (min(c["rate"], 4.6), c["chars"]))
        for c in refs:
            c["recommended"] = c["name"] == best["name"]
    return {"edge": [{"id": i, "label": l} for i, l in EDGE_VOICES],
            "clone_refs": refs,
            "script": SCRIPT.read_text(encoding="utf-8") if SCRIPT.exists() else "",
            "has_choice": (VOICES / "CHOICE.json").exists()}


UPLOAD_EXT = {".pdf", ".docx", ".doc", ".pptx", ".ppt", ".md", ".txt", ".html",
              ".htm", ".csv", ".mp4", ".mov", ".mkv", ".avi", ".m4a", ".mp3",
              ".wav", ".webm", ".flac"}
MAX_UPLOAD = 2 * 1024 ** 3      # 2GB


TOKEN = ""            # 空 = 不校验（只在 127.0.0.1 上可以这样）


def _is_loopback(host: str) -> bool:
    return host in ("127.0.0.1", "localhost", "::1")


class Handler(VoiceAPI, BaseHTTPRequestHandler):
    server_version = "slidecast-studio/1.0"
    timeout = 60                     # 客户端半路消失时别把线程卡死

    def log_message(self, format, *args):  # noqa: A002
        if str(args[1] if len(args) > 1 else "").startswith(("4", "5")):
            sys.stderr.write(f"{self.address_string()} {format % args}\n")

    # ------------------------------------------------------------ 鉴权
    def _gate(self) -> bool:
        """绑到局域网/公网时，所有请求都要令牌。带 ?t= 进来顺手种 cookie，
        之后页面里的 fetch / <video> / 下载链接都自动带上，前端不用改。"""
        if not TOKEN:
            return True
        # 从本机（含 SSH 隧道，源地址就是 127.0.0.1）来的免令牌：本机进程本来就能读这些文件，
        # 而隧道那头是可信的你自己。局域网来的才要令牌。
        if _is_loopback(self.client_address[0]):
            return True
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if TOKEN in q.get("t", []):
            self._new_cookie = True
            return True
        if self.headers.get("X-Token") == TOKEN:
            return True
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "sc_token" and v == TOKEN:
                return True
        self._json({"error": "需要令牌：用启动时打印的 http://<地址>/?t=<token> 打开"}, 401)
        return False

    # ------------------------------------------------------------ 基础
    def _send(self, code, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        if getattr(self, "_new_cookie", False):
            self.send_header("Set-Cookie",
                             f"sc_token={TOKEN}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800")
            self._new_cookie = False
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(),
                   "application/json; charset=utf-8")

    def _err(self, msg, code=400):
        self._json({"error": msg}, code)

    def _file(self, path: Path, ctype: str):
        """带 Range 的文件服务，mp4 必须要有才能拖进度条。"""
        if not path.exists():
            return self._err("文件不存在", 404)
        size = path.stat().st_size
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "") or "")
        if not m:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            with path.open("rb") as f:
                shutil.copyfileobj(f, self.wfile, 256 * 1024)
            return
        start = int(m.group(1) or 0)
        end = min(int(m.group(2) or size - 1), size - 1)
        self.send_response(206)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        with path.open("rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(256 * 1024, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def _job(self, jid: str) -> Job | None:
        with JOBS_LOCK:
            return JOBS_DB.get(jid)

    # ------------------------------------------------------------ GET
    def do_GET(self):
        if not self._gate():
            return
        u = urllib.parse.urlparse(self.path)
        p = u.path
        q = urllib.parse.parse_qs(u.query)

        if p in ("/", "/index.html"):
            return self._send(200, (WEB / "studio.html").read_bytes(),
                              "text/html; charset=utf-8")
        if p == "/record":
            return self._send(200, (WEB / "recorder.html").read_bytes(),
                              "text/html; charset=utf-8")
        if p == "/api/voices":
            return self._json(list_voices())
        if self.v_get(p, q):
            return
        if p == "/api/jobs":
            with JOBS_LOCK:
                items = [j.public() for j in reversed(JOBS_DB.values())]
            for d in items:
                d.pop("log", None)
            return self._json({"jobs": items})

        m = re.match(r"^/api/jobs/([0-9a-f]{12})(?:/(.+))?$", p)
        if m:
            job = self._job(m.group(1))
            if job is None:
                return self._err("任务不存在", 404)
            tail = m.group(2) or ""
            if tail == "":
                log_from = int((q.get("from") or ["0"])[0] or 0)
                return self._json(job.public(log_from))
            if tail == "out.mp4":
                return self._file(job.video, "video/mp4")
            if tail == "deck.pptx":
                return self._file(job.day / "deck.pptx",
                                  "application/vnd.openxmlformats-officedocument."
                                  "presentationml.presentation")
            if tail == "deck.json":
                return self._file(job.day / "deck.json", "application/json")
            if tail == "build/subs.srt":
                return self._file(job.day / "build" / "subs.srt", "text/plain; charset=utf-8")
            if tail == "source.md":
                return self._file(job.day / "source.md", "text/markdown; charset=utf-8")
            return self._err("未知资源", 404)
        return self._err("not found", 404)

    # ------------------------------------------------------------ POST
    def do_POST(self):
        if not self._gate():
            return
        u = urllib.parse.urlparse(self.path)
        p = u.path
        q = urllib.parse.parse_qs(u.query)

        # /api/upload 走流式落盘（可能 2GB）；其余接口体量很小，在这里**只读一次** body。
        # 注意：body 绝不能读第二次 —— rfile 已被消费，再读会一直等新字节把连接挂死。
        if p != "/api/upload":
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            if self.v_post(p, q, body):
                return
        else:
            body = b""

        if p == "/api/url":
            return self._import_url(body)

        if p == "/api/upload":
            name = urllib.parse.unquote(self.headers.get("X-Filename") or "")
            name = Path(name).name
            ext = Path(name).suffix.lower()
            if ext not in UPLOAD_EXT:
                return self._err(f"不支持的格式 {ext or '(无扩展名)'}")
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return self._err("文件为空")
            if length > MAX_UPLOAD:
                return self._err("文件超过 2GB")
            jid = uuid.uuid4().hex[:12]
            jdir = JOBS / jid
            updir = jdir / "uploads"
            updir.mkdir(parents=True, exist_ok=True)
            dest = updir / name
            got = 0
            with dest.open("wb") as f:
                while got < length:
                    chunk = self.rfile.read(min(1024 * 1024, length - got))
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
            if got != length:
                shutil.rmtree(jdir, ignore_errors=True)
                return self._err(f"上传中断（{got}/{length} 字节）")
            job = Job(jid, name, dest)
            (jdir / "meta.json").write_text(
                json.dumps({"id": jid, "filename": name, "created": job.created},
                           ensure_ascii=False, indent=2), encoding="utf-8")
            with JOBS_LOCK:
                JOBS_DB[jid] = job
            return self._json({"job": job.public(), "size": got})

        m = re.match(r"^/api/jobs/([0-9a-f]{12})/(start|stop)$", p)
        if m:
            job = self._job(m.group(1))
            if job is None:
                return self._err("任务不存在", 404)
            action = m.group(2)
            if action == "stop":
                if job.proc and job.proc.poll() is None:
                    job.proc.terminate()
                    job.status, job.stage = "canceled", "已取消"
                    push(job, "!! 用户取消")
                return self._json(job.public())
            if job.status in ("running", "queued"):
                return self._err("这个任务正在跑，先中止或等它结束")
            raw = body
            if not raw:
                return self._err("缺少配置（请求体是空的）—— 别让服务拿默认值瞎跑")
            try:
                cfg = json.loads(raw)
            except json.JSONDecodeError:
                return self._err("配置不是合法 JSON")
            if not isinstance(cfg, dict):
                return self._err("配置必须是 JSON 对象")
            engine = cfg.get("engine", "edge")
            if engine not in ("edge", "f5", "http"):
                return self._err(f"未知引擎 {engine}")
            if engine in ("f5", "http"):
                ref = cfg.get("ref") or ""
                refp = (HERE / ref).resolve()
                if not ref or not refp.exists() or HERE not in refp.parents:
                    return self._err("克隆引擎必须选一段已切好的参考音频")
                if not cfg.get("ref_text"):
                    return self._err("克隆引擎缺参考文本")
            start_job(job, cfg)
            return self._json(job.public())

        return self._err("not found", 404)

    def _import_url(self, body: bytes):
        """把公网 URL 建成一个任务。只做校验与登记，抓取留到出片时由流水线做一次。

        这样不会下载两遍（渲染时命中 fetch_url 的缓存），进度也能从流水线输出里读。
        """
        import fetch_url

        try:
            cfg = json.loads(body or b"{}")
        except json.JSONDecodeError:
            return self._err("请求体不是合法 JSON")
        url = str((cfg or {}).get("url") or "").strip()
        if not url:
            return self._err("缺少 url")
        if not url.startswith(("http://", "https://")):
            return self._err("只支持 http/https 链接")
        try:
            fetch_url.check_url(url)          # 内网/协议/解析错误立刻返回，别等到出片
        except fetch_url.FetchError as e:
            return self._err(str(e), 400)

        jid = uuid.uuid4().hex[:12]
        jdir = JOBS / jid
        (jdir / "uploads").mkdir(parents=True, exist_ok=True)
        host = urllib.parse.urlparse(url).hostname or "url"
        jid_name = f"{host}-{hashlib.sha1(url.encode()).hexdigest()[:6]}"
        job = Job(jid, jid_name, src=url)
        job.status, job.stage = "uploaded", "待配置"
        with JOBS_LOCK:
            JOBS_DB[jid] = job
        save_meta(job)
        print(f"  [URL] 新任务 {jid} ← {url[:90]}", file=sys.stderr)
        return self._json({"job": job.public()})

    # ------------------------------------------------------------ DELETE
    def do_DELETE(self):
        m = re.match(r"^/api/jobs/([0-9a-f]{12})$", urllib.parse.urlparse(self.path).path)
        if not m:
            return self._err("not found", 404)
        with JOBS_LOCK:
            job = JOBS_DB.pop(m.group(1), None)
        if job is None:
            return self._err("任务不存在", 404)
        if job.proc and job.proc.poll() is None:
            job.proc.terminate()
        shutil.rmtree(job.dir, ignore_errors=True)
        return self._json({"deleted": m.group(1)})


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def recover() -> None:
    """重启后把已有任务目录挂回来（只读回状态，不自动重跑）。"""
    if not JOBS.is_dir():
        return
    for jdir in sorted(JOBS.iterdir()):
        meta = jdir / "meta.json"
        if not (jdir.is_dir() and meta.exists()):
            continue
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        ups = list((jdir / "uploads").glob("*")) if (jdir / "uploads").is_dir() else []
        src = m.get("src") or ""
        if not ups and not src.startswith(("http://", "https://")):
            continue
        job = Job(m["id"], m.get("filename", ups[0].name if ups else "url"),
                  ups[0] if ups else None, src=src or None)
        job.created = m.get("created", job.created)
        job.config = m.get("config") or {}
        if job.video.exists():
            dur = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(job.video)],
                capture_output=True, text=True).stdout.strip()
            job.status, job.stage, job.progress = "done", "完成", 100
            job.result = m.get("result") or {
                "duration": round(float(dur or 0), 1),
                "size_mb": round(job.video.stat().st_size / 1e6, 1)}
        elif m.get("status") in ("running", "queued"):
            # 上次跑到一半服务没了：别假装它还是新建任务
            job.status = "interrupted"
            job.stage = "上次中断"
            job.progress = m.get("progress", 0)
            job.error = "服务重启打断了这次渲染，用同样配置重跑即可"
            job.log.append("!! 上次渲染被服务重启打断")
        elif m.get("status") == "failed":
            job.status, job.stage = "failed", m.get("stage", "失败")
            job.error = m.get("error", "")
            job.progress = m.get("progress", 0)
        else:
            job.status, job.stage = "uploaded", "待配置"
        with JOBS_LOCK:
            JOBS_DB[job.id] = job


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--token", default=os.environ.get("SLIDECAST_TOKEN", ""),
                    help="绑非回环地址时的访问令牌；不给会自动生成一个")
    args = ap.parse_args()

    global TOKEN
    if _is_loopback(args.host):
        TOKEN = ""                              # 本机回环不用令牌
    else:
        TOKEN = args.token or secrets.token_urlsafe(12)

    JOBS.mkdir(exist_ok=True)
    for need in ("slidecast.py", "web/studio.html"):
        if not (HERE / need).exists():
            print(f"!! 缺 {need}", file=sys.stderr)
    recover()
    n = len(JOBS_DB)

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    if _is_loopback(args.host):
        print(f"studio 已启动：http://127.0.0.1:{args.port}")
    else:
        print(f"studio 已监听：{args.host}:{args.port}（对外）")
        ip = args.host if args.host != "0.0.0.0" else lan_ip()
        tail = f"/?t={TOKEN}" if TOKEN else "/"
        print(f"  局域网：http://{ip}:{args.port}{tail}")
        print(f"  本机：  http://127.0.0.1:{args.port}（源地址是回环，免令牌）")
        if TOKEN:
            print(f"  令牌：{TOKEN}（也可用 SLIDECAST_TOKEN 固定，或请求头 X-Token）")
        print("  !! 浏览器只把 localhost 当安全上下文：从这个地址打开，麦克风录音会被浏览器拒绝。")
        print("     要录音就 ssh -N -L 8770:127.0.0.1:8770 <本机> 走隧道，或用已上传的参考音频。")
    print(f"  已恢复 {n} 个历史任务")
    print("  任务目录：jobs/   Ctrl-C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
