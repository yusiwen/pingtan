#!/usr/bin/env python3
"""deck.pptx speaker notes -> per-slide mp3 + timing.json + subs.srt (edge-tts, free).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import subprocess
from pathlib import Path

import edge_tts
from pptx import Presentation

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


async def synth(text: str, voice: str, rate: str, volume: str, dest: Path):
    for attempt in range(3):
        try:
            kw = dict(text=text, voice=voice, rate=rate, volume=volume)
            if dest.exists() and dest.stat().st_size > 2000:
                return
            await edge_tts.Communicate(**kw).save(str(dest))
            if dest.exists() and dest.stat().st_size > 2000:
                return
        except Exception as e:  # noqa: BLE001
            if attempt == 2:
                raise RuntimeError(f"TTS failed for {dest.name}: {e}") from e
            await asyncio.sleep(2 * (attempt + 1))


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
    args = ap.parse_args()

    outdir = Path(args.outdir)
    audio_dir = outdir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    notes = notes_per_slide(Path(args.pptx))
    if not any(notes):
        print("!! 没有找到口播稿：请在 deck.json 里给每页写 notes")
        return 2

    async def run_all():
        for i, n in enumerate(notes, 1):
            if n:
                await synth(n, args.voice, args.rate, args.volume,
                            audio_dir / f"slide-{i:02d}.mp3")

    asyncio.run(run_all())

    slides, cursor, srt_lines = [], 0.0, []
    for i, (n, text) in enumerate(zip(range(1, len(notes) + 1), notes), 1):
        mp3 = audio_dir / f"slide-{i:02d}.mp3"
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
