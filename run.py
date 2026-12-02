#!/usr/bin/env python3
"""One command per day:  materials/ + deck.json  ->  out.mp4

    .venv/bin/python run.py days/2026-12-02 --voice zh-CN-YunxiNeural
    .venv/bin/python run.py days/2026-12-02 --skip-voice   # 只重排版式
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable


def step(msg: str):
    print(f"\n\033[1;36m== {msg}\033[0m")


def run(cmd: list[str], cwd: Path):
    print("   $ " + " ".join(cmd))
    r = subprocess.run(cmd, cwd=str(cwd))
    if r.returncode != 0:
        sys.exit(f"!! failed: {cmd[0]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("day", help="当天目录，需含 deck.json（可选 materials/）")
    ap.add_argument("--voice", default="zh-CN-YunxiNeural")
    ap.add_argument("--rate", default="-4%")
    ap.add_argument("--skip-extract", action="store_true")
    ap.add_argument("--skip-voice", action="store_true")
    ap.add_argument("--no-subs", action="store_true")
    ap.add_argument("--pip")
    args = ap.parse_args()

    day = Path(args.day).resolve()
    day.mkdir(parents=True, exist_ok=True)
    deck_json, pptx = day / "deck.json", day / "deck.pptx"

    if not deck_json.exists():
        sys.exit(f"缺 {deck_json} —— 先把材料丢进 {day/'materials'}/，然后让 LLM 按 prompt.md 生成 deck.json")

    mats = day / "materials"
    if mats.is_dir() and not args.skip_extract:
        step("1/4 抽取培训材料文本")
        run([PY, str(HERE / "extract.py"), str(mats), "-o", str(day / "material.txt")], HERE)

    step("2/4 生成 PPT")
    run([PY, str(HERE / "make_deck.py"), str(deck_json), "-o", str(pptx)], HERE)

    if not args.skip_voice:
        step("3/4 合成口播 + 字幕")
        # 注意 --rate=-4% 必须用等号，否则 argparse 把 -4% 当选项
        run([PY, str(HERE / "make_voice.py"), str(pptx), "--voice", args.voice,
             f"--rate={args.rate}", "--outdir", str(day / "build")], HERE)

    step("4/4 渲染视频")
    cmd = [PY, str(HERE / "make_video.py"), str(pptx), "--build", str(day / "build"),
           "-o", str(day / "out.mp4")]
    if args.no_subs:
        cmd.append("--no-subs")
    if args.pip:
        cmd += ["--pip", args.pip]
    run(cmd, HERE)

    print(f"\n\033[1;32m✓ {day/'out.mp4'}\033[0m")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
