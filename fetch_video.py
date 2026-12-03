#!/usr/bin/env python3
"""Video sites -> text: subtitles first (manual > auto), falling back to audio download + ASR.

    python fetch_video.py https://www.bilibili.com/video/BV1xxx -o /tmp/v.md

YouTube needs cookies: drop the exported cookies.txt into `cookies/youtube.txt` (gitignored).
Without cookies yt-dlp reports `Sign in to confirm you're not a bot`; we translate that into a readable hint.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
COOKIE_DIR = HERE / "cookies"
TIMEOUT = 900
PREFER_LANGS = ("zh-Hans", "zh-CN", "zh", "zh-Hant", "en", "en-US", "en-GB")


class VideoError(RuntimeError):
    """The message is shown to users."""


def _ytdlp() -> str:
    exe = shutil.which("yt-dlp") or str(Path(sys.executable).with_name("yt-dlp"))
    if not Path(exe).exists() and not shutil.which("yt-dlp"):
        raise VideoError("找不到 yt-dlp：uv sync 应该会装；若在别处跑，先 uv add yt-dlp")
    return exe


def _cookies_for(url: str) -> Path | None:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    for name, pat in (("youtube.txt", "youtube."), ("bilibili.txt", "bilibili.")):
        if pat in host:
            p = COOKIE_DIR / name
            return p if p.exists() else None
    return None


def _friendly(stderr: str, url: str) -> str:
    s = stderr.lower()
    if "sign in to confirm you" in s or "confirm you’re not a bot" in s:
        return (f"YouTube 要求登录验证（bot 检测）。导出 cookies.txt 放到 "
                f"{COOKIE_DIR / 'youtube.txt'} 再试；或者直接把视频/字幕文件上传。")
    if "private video" in s or "login required" in s or "需要登录" in s:
        return f"这个视频需要登录才能取：{url[:80]}（把浏览器 cookies 放到 {COOKIE_DIR}/<站点>.txt）"
    if "video unavailable" in s or "does not exist" in s:
        return f"视频不存在或已删除：{url[:80]}"
    if "unsupported url" in s:
        return f"yt-dlp 不认识这个地址，可能不是视频页：{url[:80]}"
    if "http error 403" in s:
        return f"站点拒绝访问（403），可能需要 cookies：{url[:80]}"
    return stderr.strip().splitlines()[-1][:200] if stderr.strip() else "yt-dlp 失败（无输出）"


def _run(url: str, extra: list[str], workdir: Path) -> subprocess.CompletedProcess:
    args = [_ytdlp(), "--no-playlist", "--no-warnings", "--newline", "--no-check-certificates",
            "--retries", "3", "--socket-timeout", "30"]
    ck = _cookies_for(url)
    if ck:
        args += ["--cookies", str(ck)]
    args += extra + [url]
    workdir.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(args, cwd=workdir, capture_output=True, text=True, timeout=TIMEOUT)
    if r.returncode != 0:
        raise VideoError(_friendly(r.stderr, url))
    return r


def probe(url: str, workdir: Path) -> dict:
    """Metadata: title, duration, available subtitle languages."""
    r = _run(url, ["-J", "--skip-download"], workdir)
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError as e:
        raise VideoError(f"yt-dlp 返回的元数据不是 JSON：{e}") from e


def _pick_lang(meta: dict) -> tuple[str, bool] | None:
    """Return (language code, is_auto); manual subtitles win."""
    for key, auto in (("subtitles", False), ("automatic_captions", True)):
        avail = meta.get(key) or {}
        if not avail:
            continue
        for want in PREFER_LANGS:
            for code in avail:
                if code == want or code.startswith(want + "-"):
                    return code, auto
        return next(iter(avail)), auto
    return None


VTT_NOISE = re.compile(r"^(WEBVTT.*|NOTE.*|Kind:.*|Language:.*|\d+|\d\d:\d\d:\d\d\.\d+ --> .*)$")
TAG = re.compile(r"<[^>]+>")


def _overlap(prev: str, new: str, floor: int = 4) -> int:
    """Longest suffix-of-prev / prefix-of-new overlap (rolling captions dedupe on this)."""
    for n in range(min(len(prev), len(new), 80), floor - 1, -1):
        if prev.endswith(new[:n]):
            return n
    return 0


def vtt_to_text(vtt: str) -> str:
    """VTT -> plain text.

    Auto captions are **rolling**: the same sentence appears repeatedly, once growing word by word
    and once as a whole line, so dropping identical lines is not enough: handle prefix containment
    and suffix overlap too.
    """
    lines: list[str] = []
    for raw in vtt.splitlines():
        line = TAG.sub("", raw).strip()
        if not line or VTT_NOISE.match(line):
            continue
        if lines:
            prev = lines[-1]
            if line == prev or prev.startswith(line):   # 完全重复，或上一条是它的超集
                continue
            if line.startswith(prev):                    # 这条把上一条吃进去了
                lines[-1] = line
                continue
            n = _overlap(prev, line)                     # 尾部重叠：切掉重复再接
            if n:
                rest = line[n:]
                if rest[:1] not in "，,、;；。.！!？? ":      # 保留句读，别把逗号吃掉
                    rest = rest.lstrip()
                if (rest and re.match(r"[A-Za-z0-9]", rest)
                        and re.search(r"[A-Za-z0-9]$", prev)):
                    prev += " "                          # 英文单词之间要有空格
                lines[-1] = prev + rest
                continue
        lines.append(line)
    # join into paragraphs: break at sentence-final punctuation or around 200 chars
    out: list[str] = []
    for line in lines:
        if out and len(out[-1]) < 200 and not re.search(r"[。！？.!?]$", out[-1]):
            ascii_line = bool(re.match(r"[A-Za-z0-9]", line))
            sep = "" if line[:1] in "，,、。！？.!?" else (" " if ascii_line else "，")
            out[-1] = out[-1].rstrip("，,、") + sep + line
        else:
            out.append(line)
    return "\n".join(out)


def fetch_subs(url: str, workdir: Path, meta: dict | None = None) -> str | None:
    meta = meta or probe(url, workdir)
    pick = _pick_lang(meta)
    if not pick:
        return None
    lang, auto = pick
    print(f"  [字幕] {'自动' if auto else '人工'}字幕 {lang}", file=sys.stderr)
    outdir = workdir / "subs"
    outdir.mkdir(parents=True, exist_ok=True)
    flag = "--write-auto-subs" if auto else "--write-subs"
    _run(url, [flag, "--sub-langs", lang, "--sub-format", "vtt", "--skip-download",
               "-o", str(outdir / "%(id)s.%(ext)s")], workdir)
    vtts = sorted(outdir.glob("*.vtt"))
    if not vtts:
        return None
    return vtt_to_text(vtts[0].read_text(encoding="utf-8", errors="replace"))


def fetch_audio(url: str, workdir: Path) -> Path:
    """Fetch the best audio stream (no re-encode; ffmpeg/whisper handle it)."""
    outdir = workdir / "media"
    outdir.mkdir(parents=True, exist_ok=True)
    print("  [音频] 无字幕，下载音频走 ASR…", file=sys.stderr)
    _run(url, ["-f", "bestaudio/best", "--extract-audio", "--audio-format", "mp3",
               "--audio-quality", "5", "--no-part",
               "-o", str(outdir / "media.%(ext)s")], workdir)
    files = [p for p in outdir.iterdir() if p.suffix.lower() in (".mp3", ".m4a", ".webm", ".wav")]
    if not files:
        raise VideoError("音频下载完成但找不到输出文件")
    return files[0]


def from_video_url(url: str, model: str, workdir: Path) -> str:
    # one directory per URL, otherwise two videos in the same run overwrite each other's media/subs
    import hashlib

    key = hashlib.sha1(url.encode()).hexdigest()[:16]
    wd = workdir / "url" / key / "video"
    meta = probe(url, wd)
    title = meta.get("title") or url
    dur = meta.get("duration")
    header = f"来源: {title}" + (f"（{int(dur) // 60}:{int(dur) % 60:02d}）" if dur else "")
    text = fetch_subs(url, wd, meta)
    how = "字幕"
    if not text or len(text.strip()) < 100:
        audio = fetch_audio(url, wd)
        from ingest import from_media      # 延迟导入：ingest 反过来依赖本模块
        try:
            text = from_media(audio, model, wd)
        except RuntimeError as e:      # ingest 已经给了可读原因，别套娃
            raise VideoError(str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise VideoError(f"音频已下载（{audio.name}）但转写出错：{e}") from e
        how = f"音频 ASR（{model}）"
        header += "，无可用字幕"
    print(f"  [视频] {title[:40]} · {len(text)} 字 · 来源={how}", file=sys.stderr)
    return f"（{header}）\n\n{text.strip()}"


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="视频站 → 文本（字幕优先，ASR 兜底）")
    ap.add_argument("url")
    ap.add_argument("-o", "--out", default="video.md")
    ap.add_argument("-d", "--workdir", default=".")
    ap.add_argument("--model", default="small")
    args = ap.parse_args()
    try:
        text = from_video_url(args.url, args.model, Path(args.workdir))
    except VideoError as e:
        print(f"!! {e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001
        print(f"!! 处理失败（{type(e).__name__}）：{e}", file=sys.stderr)
        return 2
    Path(args.out).write_text(text, encoding="utf-8")
    print(f"→ {args.out}: {len(text)} 字")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
