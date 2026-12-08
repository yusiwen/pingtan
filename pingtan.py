#!/usr/bin/env python3
"""pingtan — materials/video -> PPT -> narrated presentation video.

    pingtan.py run materials/ rec.mp4          # one command from source material to out.mp4
    pingtan.py ingest materials/               # extract text only   (same workspace, no -d needed)
    pingtan.py author --minutes 5              # text -> deck.json
    pingtan.py build  --voice zh-CN-YunxiNeural
    pingtan.py asr rec.mp4 --model small       # transcript only
    pingtan.py doctor                          # environment self-check

The default workspace is `jobs/<today>/day/`, which is what the web service lists: a run started in a
terminal appears in the page with live progress (both sides write the same meta.json, see jobmeta.py).
`-d <dir>` still points the pipeline at any directory; such a run writes no meta.json and stays local.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import jobmeta

HERE = Path(__file__).resolve().parent
JOBS = jobmeta.JOBS
PY = sys.executable

_ACTIVE: "JobMeta | None" = None      # set while `run` is executing, so every stage line lands in meta.json


def run(cmd: list[str], cwd: Path = HERE) -> int:
    """Run one pipeline stage, echoing its output line by line so progress can be reported live.

    Output is merged onto stdout (as the web service already does) instead of being inherited: that is what
    lets the `built … N slides`, `TTS done`, `seg N` and `拍摄完成` lines advance meta.json mid-stage.
    """
    print("   $ " + " ".join(cmd), flush=True)
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    p = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, bufsize=1, env=env)
    assert p.stdout is not None
    for line in p.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        if _ACTIVE is not None:
            _ACTIVE.line(line)
    return p.wait()


def fail(msg: str):
    print(f"\033[1;31m!! {msg}\033[0m", file=sys.stderr)
    raise SystemExit(1)


def resolve_day(d: str | None) -> Path:
    """The pipeline output directory: pipeline files (source.md, deck.json, build/, out.mp4) live here."""
    if d:
        p = Path(d)
        return p if p.is_absolute() else (HERE / p)
    return JOBS / dt.date.today().isoformat() / "day"


def need_pingtan(dep: str, why: str):
    try:
        __import__(dep)
    except ImportError:
        fail(f"缺依赖 {dep}（{why}）：先 uv sync；确认 pyproject.toml 里声明了对应包")


class JobMeta:
    """Keep `jobs/<name>/meta.json` current while a terminal run advances.

    Only active when the workspace sits under `jobs/`; `-d` pointing anywhere else keeps the old behaviour
    (no meta.json, invisible to the web service). Writes happen only when the stage or status changes, so a
    long render does not hammer the file.
    """

    def __init__(self, day: Path, a):
        self.day = day
        root = day.parent if day.name == "day" else day
        self.dir: Path | None = root if (JOBS in root.parents and root != JOBS) else None
        self.day_rel = "." if root == day else day.name
        self.created = time.time()
        self.dry_run = bool(getattr(a, "dry_run", False))
        self.pct, self.stage = 0, "待配置"
        self.title = a.title or _default_title(a.inputs)
        self.inputs = [s if s.startswith("http") else str(Path(s).resolve())
                       for s in (a.inputs or [str(day / "materials")])]
        cfg = {
            "minutes": a.minutes, "mode": a.mode,
            "engine": getattr(a, "engine", "edge"), "voice": getattr(a, "voice", ""),
            "rate": getattr(a, "rate", ""), "ref": getattr(a, "ref", None),
            "ref_text": getattr(a, "ref_text_file", None),
            "tts_url": getattr(a, "tts_url", None), "speed": getattr(a, "speed", 1.0),
            "asr_model": getattr(a, "asr_model", "small"),
            "no_subs": bool(getattr(a, "no_subs", False)), "pip": getattr(a, "pip", None),
        }
        self.cfg = {k: v for k, v in cfg.items() if v not in (None, "", False)}

    def begin(self) -> None:
        if getattr(self, "dry_run", False):
            self.dir = None                      # --dry-run writes no video, so it is not a job
            return
        self.save("running")

    def line(self, text: str) -> None:
        """Advance progress from one pipeline output line."""
        hit = jobmeta.stage_of(text)
        if hit and hit[0] > self.pct:
            self.pct, self.stage = hit
            self.save("running")

    def finish(self, ok: bool) -> None:
        global _ACTIVE
        _ACTIVE = None
        if self.dir is None:
            return
        out = self.day / "out.mp4"
        if ok and out.exists():
            self.pct, self.stage = 100, "完成"
            self.save("done", result=jobmeta.video_result(out))
        elif ok:
            self.stage = "失败"
            self.save("failed", error="没有生成 out.mp4")
        else:
            self.stage = "失败"
            self.save("failed", error="流水线中断，看终端日志")

    def save(self, status: str, **extra) -> None:
        if self.dir is None:
            return
        jobmeta.write_meta(self.dir, {
            "id": jobmeta.jid_for(self.dir), "kind": "cli", "filename": self.title,
            "created": self.created, "status": status, "stage": self.stage,
            "progress": self.pct, "config": self.cfg, "inputs": self.inputs,
            "day": self.day_rel, **extra,
        })


def _default_title(inputs: list[str]) -> str:
    """Readable job name: the input file or containing directory, so the web sidebar is not all dates."""
    for s in inputs:
        if s.startswith("http"):
            return s.split("//", 1)[-1].rstrip("/")[:60]
        p = Path(s)
        if p.is_dir():
            return p.resolve().name or "materials"
        if p.exists():
            return p.name
    return dt.date.today().isoformat()


# ---------------------------------------------------------------- subcommands
def cmd_ingest(a) -> int:
    day = resolve_day(a.day)
    day.mkdir(parents=True, exist_ok=True)
    src = a.inputs or [str(day / "materials")]
    if not any(Path(s).exists() or s.startswith("http") for s in src):
        fail(f"没有可读的输入: {src}")
    return run([PY, str(HERE / "ingest.py"), *src, "-o", str(day / "source.md"),
                "--model", a.asr_model, "--workdir", str(day / "build")])


def cmd_author(a) -> int:
    day = resolve_day(a.day)
    source = day / "source.md"
    if not source.exists():
        fail(f"缺 {source} —— 先跑 pingtan.py ingest")
    cmd = [PY, str(HERE / "author.py"), str(source), "-o", str(day / "deck.json"),
           "--mode", a.mode, "--minutes", str(a.minutes)]
    if a.title:
        cmd += ["--title", a.title]
    if a.dry_run:
        cmd.append("--dry-run")
    return run(cmd)


DEFAULT_VOICE = {"zh": "zh-CN-YunxiNeural", "en": "en-US-AriaNeural"}


def deck_lang(day: Path) -> str:
    """Language of the deck about to be voiced, so an English script does not get a Chinese voice."""
    try:
        spec = json.loads((day / "deck.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001  a missing/broken deck is author.py's problem, not ours
        return "zh"
    notes = " ".join(s.get("notes") or "" for s in spec.get("slides", []))
    import author

    return author.detect_lang(notes)


def voice_cmd(a, pptx: Path, day: Path) -> list[str]:
    """Turn --engine/--ref/--tts-url voice options into a make_voice.py command line."""
    voice = a.voice or DEFAULT_VOICE[deck_lang(day)]
    cmd = [PY, str(HERE / "make_voice.py"), str(pptx), "--voice", voice,
           f"--rate={a.rate}", "--outdir", str(day / "build")]
    if getattr(a, "engine", "edge") != "edge":
        cmd += ["--engine", a.engine]
        if getattr(a, "ref", None):
            cmd += ["--ref", a.ref]
        if getattr(a, "ref_text_file", None):
            cmd += ["--ref-text-file", a.ref_text_file]
        if getattr(a, "tts_url", None):
            cmd += ["--tts-url", a.tts_url]
        if getattr(a, "speed", None):
            cmd += ["--speed", str(a.speed)]
    return cmd


def cmd_build(a) -> int:
    day = resolve_day(a.day)
    deck, pptx = day / "deck.json", day / "deck.pptx"
    if not deck.exists():
        fail(f"缺 {deck} —— 先跑 pingtan.py author")
    if run([PY, str(HERE / "make_deck.py"), str(deck), "-o", str(pptx)]) != 0:
        return 1
    if not a.skip_voice:
        if run(voice_cmd(a, pptx, day)) != 0:
            return 1
    cmd = [PY, str(HERE / "make_video.py"), str(pptx), "--build", str(day / "build"),
           "-o", str(day / "out.mp4")]
    if a.no_subs:
        cmd.append("--no-subs")
    if a.pip:
        cmd += ["--pip", a.pip]
    return run(cmd)


def cmd_run(a) -> int:
    global _ACTIVE
    day = resolve_day(a.day)
    day.mkdir(parents=True, exist_ok=True)
    meta = JobMeta(day, a)
    _ACTIVE = meta
    meta.begin()
    ok = False
    try:
        print(f"\033[1;36m== 1/4 输入 → 文本 ({day}/source.md)\033[0m", flush=True)
        meta.line("== 1/4")
        if not a.skip_ingest:
            if cmd_ingest(a) != 0:
                fail("抽取失败")
        print("\033[1;36m== 2/4 文本 → deck.json\033[0m", flush=True)
        meta.line("== 2/4")
        if cmd_author(a) != 0:
            fail("生成讲稿失败（没有 LLM 后端时看 source.md.prompt.md，或加 --mode script）")
        print("\033[1;36m== 3/4+4/4 排版 + 配音 + 出片\033[0m", flush=True)
        meta.line("== 3/4")
        if cmd_build(a) != 0:
            fail("渲染失败")
        ok = True
    finally:
        meta.finish(ok)
    print(f"\n\033[1;32m✓ {day / 'out.mp4'}\033[0m")
    return 0


def cmd_asr(a) -> int:
    out = Path(a.outdir)
    return run([PY, str(HERE / "transcribe.py"), a.media, "--model", a.model,
                "--lang", a.lang, "--outdir", str(out)])


def cmd_doctor(a) -> int:
    ok = True
    rows = []
    for dep in ("pptx", "edge_tts", "pymupdf", "faster_whisper", "docx"):
        try:
            __import__(dep)
            rows.append((f"py:{dep}", "ok"))
        except ImportError:
            rows.append((f"py:{dep}", "MISSING"))
            ok = False
    for exe in ("soffice", "pdftoppm", "ffmpeg", "ffprobe"):
        p = shutil.which(exe)
        rows.append((f"bin:{exe}", p or "MISSING"))
        ok = ok and bool(p)
    r = subprocess.run(["fc-list", ":lang=zh"], capture_output=True, text=True)
    zh = len([x for x in r.stdout.splitlines() if x.strip()])
    rows.append(("fonts:zh", f"{zh} faces"))
    ok = ok and zh > 0
    import author

    be = author.backend()
    rows.append(("llm", f"{be[0]}/{be[1]['model']}" if be else "无（用 --mode script 或配合 Hermes）"))
    for k, v in rows:
        print(f"  {k:22s} {v}")
    print("\n" + ("\033[1;32m环境可用\033[0m" if ok else "\033[1;31m有缺件，见上\033[0m"))
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(prog="pingtan", description="材料/视频 → PPT → 口播视频")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, need_day=True):
        if need_day:
            p.add_argument("-d", "--day", help="工作目录（默认 jobs/<今天>/day；指定其他目录则不进网页列表）")
        p.add_argument("--no-subs", action="store_true", help="不烧字幕")
        p.add_argument("--pip", help="右下角小窗用的人像图/短片")
        p.add_argument("--voice", default="", help="默认按 deck.json 的语言选音色（中 zh-CN-YunxiNeural / 英 en-US-AriaNeural）")
        p.add_argument("--rate", default="-4%")
        p.add_argument("--engine", default="edge", choices=["edge", "f5", "http"],
                       help="edge 预置音色 / f5 本地克隆 / http 远程克隆(GPT-SoVITS api_v2)")
        p.add_argument("--ref", help="参考音频，如 voices/me.wav（f5/http 必填）")
        p.add_argument("--ref-text-file", default="voices/ref.txt", help="参考文本")
        p.add_argument("--tts-url", help="http 引擎地址，如 http://127.0.0.1:9880")
        p.add_argument("--speed", type=float, default=1.0)

    p = sub.add_parser("run", help="全流程：输入 → out.mp4")
    p.add_argument("inputs", nargs="*", help="文件/目录/URL/视频")
    common(p)
    p.add_argument("--minutes", type=float, default=5.0, help="目标时长（分钟）")
    p.add_argument("--mode", default="auto", choices=["auto", "script", "llm"])
    p.add_argument("--title", default="")
    p.add_argument("--asr-model", default="small")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--skip-ingest", action="store_true")
    p.add_argument("--skip-voice", action="store_true")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("ingest", help="材料/视频 → source.md")
    p.add_argument("inputs", nargs="*")
    p.add_argument("-d", "--day")
    p.add_argument("--asr-model", default="small")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("author", help="source.md → deck.json")
    p.add_argument("-d", "--day")
    p.add_argument("--minutes", type=float, default=5.0)
    p.add_argument("--mode", default="auto", choices=["auto", "script", "llm"])
    p.add_argument("--title", default="")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_author, skip_voice=False, no_subs=False, pip=None,
                   voice="", rate="")

    p = sub.add_parser("build", help="deck.json → out.mp4")
    common(p)
    p.add_argument("--skip-voice", action="store_true")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("asr", help="视频/音频 → 文字稿")
    p.add_argument("media")
    p.add_argument("--model", default="small")
    p.add_argument("--lang", default="zh")
    p.add_argument("--outdir", default="build/asr")
    p.set_defaults(func=cmd_asr)

    p = sub.add_parser("doctor", help="环境自检")
    p.set_defaults(func=cmd_doctor)

    a = ap.parse_args()
    return a.func(a)


if __name__ == "__main__":
    raise SystemExit(main())
