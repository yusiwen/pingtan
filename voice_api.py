#!/usr/bin/env python3
"""Voice-preparation endpoints (record -> diagnose -> slice -> audition), shared by studio and the recorder.

A host class only has to inherit VoiceAPI and ask it first inside do_GET / do_POST:

    if self.v_get(path, query):   return
    if self.v_post(path, query, body): return

The host needs no helpers -- responses, Range and error handling all live here.
"""
from __future__ import annotations

import hashlib
import i18n
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:                       # 只为类型检查器，运行时不导入
    from http.server import BaseHTTPRequestHandler
    _Base = BaseHTTPRequestHandler
else:
    _Base = object

HERE = Path(__file__).resolve().parent
PY = sys.executable
VOICES = HERE / "voices"
REFS = VOICES / "refs"
SAMPLES = VOICES / "samples"
TAKES = VOICES / "takes"
SCRIPT = VOICES / "ref.txt"
ME = VOICES / "me.wav"
CHOICE = VOICES / "CHOICE.json"

CLIP_RE = re.compile(r"^clip\d+\.(wav|txt)$")
AUDIO_EXT = {"webm": ".webm", "mp4": ".mp4", "m4a": ".m4a", "ogg": ".ogg",
             "wav": ".wav", "mp3": ".mp3", "amr": ".amr", "aac": ".aac"}

# Audition text for acceptance: deliberately different from the reading script (otherwise you cannot
# tell a clone from playback), with numbers and clause breaks aimed at where voices swallow sounds
SAMPLE_TEXT = (
    "这一页我主要讲三件事。第一，问题到底出在哪里；第二，怎么判断严重程度；"
    "第三，由谁来跟进。这个月的转化率是百分之十二点八，比上个月提高了三个百分点。"
    "如果听完觉得音色和语速都接近你本人，就可以直接拿去给整份课件配音了。"
)


def run_json(cmd: list[str], timeout: int = 900) -> dict:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    for line in reversed((r.stdout or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return {"error": f"命令没有返回 JSON：{(r.stderr or r.stdout)[-600:]}"}


def ffprobe_dur(path: Path) -> float:
    try:
        return float(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True).stdout.strip() or 0)
    except ValueError:
        return 0.0


def latest_take() -> Path | None:
    if not TAKES.is_dir():
        return None
    takes = sorted(TAKES.glob("take-*"), key=lambda p: p.stat().st_mtime)
    return takes[-1] if takes else None


def clone_refs() -> list[dict]:
    """Ready-made reference clips (text, duration, speaking rate) for the voice picker."""
    out = []
    if not REFS.is_dir():
        return out
    for w in sorted(REFS.glob("clip*.wav")):
        t = REFS / (w.stem + ".txt")
        txt = t.read_text(encoding="utf-8").strip() if t.exists() else ""
        chars = len(re.sub(r"\s+", "", txt))
        dur = ffprobe_dur(w)
        out.append({"ref": str(w.relative_to(HERE)),
                    "ref_text": str(t.relative_to(HERE)) if t.exists() else None,
                    "name": w.stem, "dur": round(dur, 2), "chars": chars,
                    "rate": round(chars / dur, 2) if dur else 0, "text": txt})
    return out


def voice_state() -> dict:
    take = latest_take()
    refs = clone_refs()
    if refs:                     # 与 ref_cutter 同一套推荐规则
        best = max(refs, key=lambda c: (min(c["rate"], 4.6), c["chars"]))
        for c in refs:
            c["recommended"] = c["name"] == best["name"]
    choice = None
    if CHOICE.exists():
        try:
            choice = json.loads(CHOICE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            choice = None
    return {"take": str(take.relative_to(HERE)) if take else None,
            "take_name": take.name if take else None,
            "normalized": ME.exists(),
            "clips": refs, "choice": choice,
            "script": SCRIPT.read_text(encoding="utf-8") if SCRIPT.exists() else "",
            "script_chars": len(re.sub(r"\s+", "", SCRIPT.read_text(encoding="utf-8")))
            if SCRIPT.exists() else 0}


class VoiceAPI(_Base):
    """HTTP endpoints for voice preparation. Every method starts with v_ to avoid clashing with the host.

    Write the host as class Handler(VoiceAPI, BaseHTTPRequestHandler);
    at runtime VoiceAPI's base is object, so method resolution goes to the host.
    """

    # ------------------------------------------------------------ responses
    def v_send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def v_json(self, obj, code: int = 200):
        self.v_send(code, json.dumps(obj, ensure_ascii=False).encode(),
                    "application/json; charset=utf-8")

    def v_lang(self) -> str:
        """Browser language; the host may override. Falls back to zh."""
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        return i18n.normalize_lang((q.get("lang") or [None])[0],
                                   self.headers.get(i18n.LANG_HEADER))

    def v_err(self, msg: str, code: int = 400):
        if self.v_lang() == "en":
            return self.v_json({"error": i18n.to_en(msg), "error_zh": msg}, code)
        self.v_json({"error": msg}, code)

    def serv_file(self, path: Path, ctype: str):
        """File serving with Range (audio needs a scrubbable progress bar)."""
        if not path.exists():
            return self.v_err("文件不存在", 404)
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

    # ------------------------------------------------------------ GET
    def v_get(self, path: str, query: dict) -> bool:
        if path == "/api/script":
            if not SCRIPT.exists():
                self.v_err("voices/ref.txt 不存在", 404)
            else:
                self.v_json({"text": SCRIPT.read_text(encoding="utf-8")})
            return True

        if path == "/api/state":
            self.v_json(voice_state())
            return True

        if path.startswith("/api/clip/"):
            name = urllib.parse.unquote(path.rsplit("/", 1)[-1])
            if not CLIP_RE.match(name):
                self.v_err("非法文件名")
            else:
                f = REFS / name
                self.serv_file(f, "audio/wav" if name.endswith(".wav")
                               else "text/plain; charset=utf-8")
            return True

        if path.startswith("/api/sample/"):
            name = urllib.parse.unquote(path.rsplit("/", 1)[-1])
            if not re.match(r"^sample-[\w-]+-[0-9a-f]{8}\.wav$", name):
                self.v_err("非法文件名")
            else:
                self.serv_file(SAMPLES / name, "audio/wav")
            return True

        if path.startswith("/api/take/"):
            name = urllib.parse.unquote(path.rsplit("/", 1)[-1])
            if not re.match(r"^take-[\w.\-]+$", name):
                self.v_err("非法文件名")
            else:
                self.serv_file(TAKES / name, "audio/webm")
            return True

        return False

    # ------------------------------------------------------------ POST
    def v_post(self, path: str, query: dict, body: bytes) -> bool:
        if path == "/api/record":
            if len(body) < 4000:
                self.v_err("音频太小（浏览器没录到东西？）")
                return True
            name = (self.headers.get("X-Filename") or "rec.webm").lower()
            ext = AUDIO_EXT.get(Path(name).suffix.lstrip("."), ".webm")
            TAKES.mkdir(parents=True, exist_ok=True)
            take = TAKES / f"take-{int(time.time())}{ext}"
            take.write_bytes(body)
            rep = run_json([PY, str(HERE / "voice_sample.py"), str(take),
                            "-o", str(ME), "--ref-text", str(SCRIPT), "--json"])
            rep["take"] = str(take.relative_to(HERE))
            rep["take_name"] = take.name
            self.v_json(rep)
            return True

        if path == "/api/split":
            take = latest_take()
            if take is None:
                self.v_err("还没有录音", 404)
                return True
            src = ME if ME.exists() else take
            self.v_json(run_json([PY, str(HERE / "ref_cutter.py"), str(src),
                                  "--script", str(SCRIPT), "--outdir", str(REFS),
                                  "--json"]))
            return True

        if path == "/api/preview":
            name = (query.get("name") or [""])[0]
            if not CLIP_RE.match(name) or not name.endswith(".wav"):
                self.v_err("非法片段名")
                return True
            clip, txt = REFS / name, REFS / (Path(name).stem + ".txt")
            if not clip.exists() or not txt.exists():
                self.v_err("片段不存在", 404)
                return True
            key = hashlib.sha1((SAMPLE_TEXT + clip.name +
                                str(clip.stat().st_size)).encode()).hexdigest()[:8]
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
                    self.v_json({"error": f"合成失败：{(r.stderr or r.stdout)[-400:]}"}, 500)
                    return True
            self.v_json({
                "sample_url": f"/api/sample/{dst.name}",
                "sample": str(dst.relative_to(HERE)),
                "duration": round(ffprobe_dur(dst), 2),
                "elapsed": round(time.time() - t0, 1), "cached": cached,
                "engine": "f5", "text": SAMPLE_TEXT,
                "ref": str(clip.relative_to(HERE)),
                "ref_text": txt.read_text(encoding="utf-8").strip(),
            })
            return True

        if path in ("/api/accept", "/api/choose"):
            name = (query.get("name") or [""])[0]
            if not CLIP_RE.match(name) or not name.endswith(".wav"):
                self.v_err("非法片段名")
                return True
            clip, txt = REFS / name, REFS / (Path(name).stem + ".txt")
            if not clip.exists():
                self.v_err("片段不存在", 404)
                return True
            obj = {"clip": str(clip.relative_to(HERE)),
                   "text": str(txt.relative_to(HERE)) if txt.exists() else None,
                   "cmd": (f"--engine f5 --ref {clip.relative_to(HERE)} "
                           f"--ref-text-file {txt.relative_to(HERE)}")}
            if path == "/api/accept":
                obj["sample"] = (query.get("sample") or [""])[0] or None
                obj["accepted_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            CHOICE.write_text(json.dumps(obj, ensure_ascii=False, indent=2),
                              encoding="utf-8")
            self.v_json(obj)
            return True

        return False
