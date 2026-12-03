#!/usr/bin/env python3
"""deck.pptx speaker notes -> per-slide audio + timing.json + subs.srt.

Three voice sources (--engine):
  edge  built-in voices (default, free, no model)
  f5    local voice cloning (--ref your recording --ref-text its transcript)
  http  remote cloning service speaking GPT-SoVITS api_v2 (--tts-url http://127.0.0.1:9880)
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from pptx import Presentation

from tts import ext_for, synthesize

LEAD_MS = 450   # 换页后的停顿
TAIL_S = 0.30


def probe_dur(p: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(p)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    return float(out)


def notes_per_slide(pptx_path: Path) -> list[str]:
    prs = Presentation(pptx_path)
    out = []
    for slide in prs.slides:
        t = ""
        if slide.has_notes_slide:
            t = slide.notes_slide.notes_text_frame.text.strip()
        out.append(re.sub(r"\s+", " ", t))
    return out


def synth(text: str, cfg: dict, dest: Path):
    if dest.exists() and dest.stat().st_size > 2000:   # 断点续跑
        return
    synthesize(text, dest, **cfg)


def split_cues(text: str, max_len: int = 26) -> list[str]:
    text = text.strip()
    if not text:
        return []
    parts = re.split(r"(?<=[。！？!?；;])", text)
    cues: list[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        while len(p) > max_len:
            cut = max(p.rfind(x, 0, max_len) for x in "，、,：:")
            if cut < 8:
                cut = max_len
            cues.append(p[: cut + 1].strip())
            p = p[cut + 1 :].strip()
        if p:
            cues.append(p)
    return cues


def ts(sec: float) -> str:
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pptx")
    ap.add_argument("--voice", default="zh-CN-YunxiNeural",
                    help="zh-CN-YunxiNeural(男) / zh-CN-XiaoxiaoNeural(女) / zh-CN-YunyangNeural(新闻腔)")
    ap.add_argument("--rate", default="-4%", help="语速，负值更慢更稳")
    ap.add_argument("--volume", default="+0%")
    ap.add_argument("--outdir", default="build")
    # voice source
    ap.add_argument("--engine", default="edge", choices=["edge", "f5", "http"])
    ap.add_argument("--ref", help="参考音频（f5/http 必填），如 voices/me.wav")
    ap.add_argument("--ref-text", help="参考音频逐字稿；也可用 --ref-text-file")
    ap.add_argument("--ref-text-file", help="参考文本文件，如 voices/ref.txt")
    ap.add_argument("--tts-url", help="http 引擎地址，兼容 GPT-SoVITS api_v2")
    ap.add_argument("--f5-model", default="F5TTS_v1_Base")
    ap.add_argument("--speed", type=float, default=1.0, help="克隆时的语速倍数")
    args = ap.parse_args()

    ref_text = args.ref_text
    if not ref_text and args.ref_text_file:
        ref_text = Path(args.ref_text_file).read_text(encoding="utf-8").strip()
    cfg = {"engine": args.engine, "voice": args.voice, "rate": args.rate,
           "volume": args.volume, "ref_audio": args.ref, "ref_text": ref_text,
           "url": args.tts_url, "model": args.f5_model, "speed": args.speed}
    ext = ext_for(args.engine)
    # tag the filename with the voice source, otherwise switching engine/voice reuses last round's cache (resume only checks existence)
    ref_stem = Path(args.ref).stem if args.ref else ""
    tag = "" if args.engine == "edge" else f"-{args.engine}" + (f"-{ref_stem}" if ref_stem else "")

    outdir = Path(args.outdir)
    audio_dir = outdir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    notes = notes_per_slide(Path(args.pptx))
    if not any(notes):
        print("!! 没有找到口播稿：请在 deck.json 里给每页写 notes")
        return 2

    print(f"音色来源: {args.engine}"
          + (f"  ref={args.ref}" if args.ref else "")
          + (f"  url={args.tts_url}" if args.tts_url else ""), file=sys.stderr)
    for i, n in enumerate(notes, 1):
        if n:
            synth(n, cfg, audio_dir / f"slide-{i:02d}{tag}{ext}")

    slides, cursor, srt_lines = [], 0.0, []
    for i, (n, text) in enumerate(zip(range(1, len(notes) + 1), notes), 1):
        mp3 = audio_dir / f"slide-{i:02d}{tag}{ext}"
        if not text or not mp3.exists():
            dur_total = 1.2
            slides.append({"slide": i, "audio": None, "audio_s": 0.0,
                           "lead_s": LEAD_MS / 1000, "total_s": round(dur_total, 3)})
            cursor += dur_total
            continue
        d = probe_dur(mp3)
        total = LEAD_MS / 1000 + d + TAIL_S
        slides.append({"slide": i, "audio": str(mp3), "audio_s": round(d, 3),
                       "lead_s": LEAD_MS / 1000, "total_s": round(total, 3)})
        cues = split_cues(text)
        weights = [max(len(c), 4) for c in cues]
        wsum = sum(weights) or 1
        t = cursor + LEAD_MS / 1000
        for j, c in enumerate(cues):
            span = d * weights[j] / wsum
            srt_lines.append(f"{len(srt_lines)+1}\n{ts(t)} --> {ts(t+span)}\n{c}\n")
            t += span
        cursor += total

    (outdir / "timing.json").write_text(json.dumps(slides, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
    (outdir / "subs.srt").write_text("\n".join(srt_lines), encoding="utf-8")
    chars = sum(len(n) for n in notes)
    print(f"TTS done: {len(slides)} slides, 总长约 {cursor/60:.1f} 分钟, 口播 {chars} 字")
    print(f"  {outdir/'timing.json'}\n  {outdir/'subs.srt'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
