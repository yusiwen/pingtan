"""Job state on disk: one `jobs/<name>/meta.json` per run, written by both the CLI and the web service.

`jobs/` is the only workspace. A job is one directory:

    jobs/<name>/            # <name> is 12 hex chars for web jobs, a readable slug (e.g. 2026-12-03) for CLI runs
      meta.json             # this module's contract: id/kind/status/stage/progress/config/result
      uploads/              # web only: the raw bytes you uploaded (CLI records `inputs` instead)
      day/                  # pipeline output (source.md, deck.json, deck.pptx, build/, out.mp4)

The pipeline itself always writes into a plain directory passed with `-d`, so the CLI can still run loose
(`-d /tmp/demo-work`) outside `jobs/` -- such a run writes no meta.json and stays invisible to the service.

The same STAGE_RULES table drives progress in both places: the server parses a child's stdout, the CLI
parses its own, so a run started in a terminal shows a live progress bar in the web sidebar too.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOBS = HERE / "jobs"

# Pipeline console line -> (progress percent, stage label). Both writers must agree, so keep it here.
# Matched against Chinese CLI output on purpose -- that is the pipeline's native voice.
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

META = "meta.json"


def stage_of(line: str) -> tuple[int, str] | None:
    """Progress/stage for one pipeline output line, or None when the line carries no stage."""
    for rx, pct, label in STAGE_RULES:
        if rx.search(line):
            return pct, label
    return None


def jid_for(path: Path) -> str:
    """Stable 12-hex id for a job directory.

    Web jobs are created under a hex name already; CLI runs keep a readable directory name, so the id is
    derived from the path instead. Routes only accept [0-9a-f]{12}, which keeps `/api/jobs/<id>/<file>`
    from ever serving an arbitrary path.
    """
    try:
        rel = path.resolve().relative_to(HERE).as_posix()
    except ValueError:
        rel = path.resolve().as_posix()
    return hashlib.sha1(rel.encode()).hexdigest()[:12]


def read_meta(job_dir: Path) -> dict:
    try:
        data = json.loads((job_dir / META).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def write_meta(job_dir: Path, data: dict) -> None:
    """Merge into the existing meta.json and replace it atomically.

    Merging matters: the CLI and the service both write this file for the same job (the service spawns
    `slidecast.py run`, which then reports its own progress). An overwrite would drop `inputs`/`kind`.
    """
    merged = {**read_meta(job_dir), **data}
    tmp = job_dir / f".{META}.tmp"
    try:
        tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, job_dir / META)
    except OSError:
        pass


def video_result(path: Path) -> dict:
    """{duration, size_mb} for a finished out.mp4; empty dict when ffprobe cannot read it."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=30).stdout.strip()
        return {"duration": round(float(out or 0), 1),
                "size_mb": round(path.stat().st_size / 1e6, 1)}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def day_path(job_dir: Path, meta: dict) -> Path:
    """Where the pipeline wrote, relative to the job directory (`day` for both web and CLI jobs by default)."""
    rel = str(meta.get("day") or "day")
    return job_dir / rel if rel not in (".", "") else job_dir
