#!/usr/bin/env python3
"""slides + narration -> 1080p mp4 (full-screen PPT + narration + optional burned-in subs/persona inset).

Requires: soffice, pdftoppm, ffmpeg. Inputs come from make_deck.py (pptx) and make_voice.py (build/).
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

FPS = 30
SUBFONT = "Noto Sans CJK SC"


def sh(cmd: list[str], **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed:\n{r.stderr[-3000:]}")
    return r


def pptx_to_png(pptx: Path, work: Path) -> list[Path]:
    pdfdir = work / "pdf"
    pdfdir.mkdir(parents=True, exist_ok=True)
    sh(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(pdfdir), str(pptx)])
    pdf = pdfdir / (pptx.stem + ".pdf")
    if not pdf.exists():
        raise RuntimeError("soffice 没有产出 PDF")
    pngdir = work / "png"
    pngdir.mkdir(parents=True, exist_ok=True)
    for old in pngdir.glob("*.png"):
        old.unlink()
    # 144 dpi on a 13.333x7.5in page => 1920x1080
    sh(["pdftoppm", "-r", "144", "-png", str(pdf), str(pngdir / "slide")])
    return sorted(pngdir.glob("slide*.png"))


def build_segment(png: Path, audio: Path | None, dur: float, dest: Path, lead_ms: int):
    af = f"adelay={lead_ms}|{lead_ms},apad"
    if audio is None:
        sh(["ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", str(png),
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-t", f"{dur:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "2",
            "-shortest", str(dest)])
        return
    sh(["ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", str(png),
        "-i", str(audio), "-af", af, "-t", f"{dur:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-tune", "stillimage",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "2", str(dest)])


def concat(segments: list[Path], dest: Path, work: Path):
    lst = work / "concat.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in segments), encoding="utf-8")
    sh(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", lst.name,
        "-c", "copy", "-movflags", "+faststart", dest.name], cwd=str(work))


def finish(raw: Path, subs: Path | None, pip: Path | None, dest: Path, work: Path):
    args = ["ffmpeg", "-y", "-i", raw.name]
    filt = []
    if subs and subs.exists() and subs.stat().st_size > 10:
        # ffmpeg runs inside work/, so copy the subtitle file in to keep the path relative (no escaping in the filter)
        shutil.copy(subs, work / "subs.srt")
        filt.append(
            f"subtitles={subs.name}:force_style="
            f"'FontName={SUBFONT},Fontsize=16,PrimaryColour=&H00FFFFFF,"
            "OutlineColour=&H80000000,BorderStyle=1,Outline=1.4,Shadow=0,"
            "MarginV=26,Alignment=2'"
        )
    if pip:
        shutil.copy(pip, work / f"pip{pip.suffix}")
        args += ["-stream_loop", "-1", "-i", f"pip{pip.suffix}"]
        filt.append("[1:v]scale=440:-2[pipv];[0:v][pipv]overlay=W-w-48:H-h-48")
        args += ["-map", "0:a"]
    vf = ",".join(filt) if filt else None
    args += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p"]
    if vf:
        args += ["-filter_complex" if pip else "-vf", vf]
    args += ["-c:a", "copy", "-movflags", "+faststart", str(dest)]
    sh(args, cwd=str(work))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pptx")
    ap.add_argument("--build", default="build")
    ap.add_argument("-o", "--out", default="out.mp4")
    ap.add_argument("--no-subs", action="store_true")
    ap.add_argument("--pip", help="右下角小窗用的人像图/短片（可选）")
    args = ap.parse_args()

    work = Path(args.build) / "video"
    work.mkdir(parents=True, exist_ok=True)
    timing = json.loads((Path(args.build) / "timing.json").read_text(encoding="utf-8"))

    pngs = pptx_to_png(Path(args.pptx), work)
    if len(pngs) != len(timing):
        print(f"!! 页数不一致: pptx {len(pngs)} 页, timing {len(timing)} 页 —— 请重跑 make_voice.py")
        return 2

    segs = []
    for entry, png in zip(timing, pngs):
        seg = work / f"seg-{entry['slide']:02d}.mp4"
        audio = Path(entry["audio"]) if entry.get("audio") else None
        build_segment(png, audio, entry["total_s"], seg, int(entry["lead_s"] * 1000))
        segs.append(seg)
        print(f"  seg {entry['slide']:02d}  {entry['total_s']:.1f}s")

    raw = work / "raw.mp4"
    concat(segs, raw, work)
    out = Path(args.out).resolve()
    subs = None if args.no_subs else Path(args.build) / "subs.srt"
    pip = Path(args.pip).resolve() if args.pip else None
    finish(raw, subs, pip, out, work)
    d = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(out)], capture_output=True, text=True).stdout.strip())
    print(f"\n拍摄完成: {out}  {int(d//60)}:{int(d%60):02d}  {out.stat().st_size/1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
