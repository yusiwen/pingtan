#!/usr/bin/env python3
"""Video/audio -> transcript (local faster-whisper, CPU int8, no network needed).

    python transcribe.py rec.mp4 --model small
    python transcribe.py talk.mp3 --model medium --lang zh

Outputs (under build/ by default): transcript.json (with timestamps) / transcript.txt / transcript.srt
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

MEDIA = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v", ".ts",
         ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}

ZH_PROMPT = "以下是普通话简体中文的技术培训内容，请转写成简体中文。"


def to_f32(media: Path, sr: int = 16000):
    """Decode with ffmpeg straight to float32 mono, bypassing faster-whisper's PyAV version pinning."""
    import numpy as np

    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(media), "-vn",
         "-f", "f32le", "-ac", "1", "-ar", str(sr), "-"],
        capture_output=True,
    )
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg 解码失败: {r.stderr.decode(errors='replace')[-800:]}")
    return np.frombuffer(r.stdout, dtype=np.float32)


def t2s(text: str) -> str:
    """whisper often emits Traditional Chinese; convert to Simplified when opencc is available."""
    try:
        import opencc

        return opencc.OpenCC("t2s").convert(text)
    except Exception:  # noqa: BLE001
        return text


def ts(sec: float, sep: str = ",") -> str:
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def transcribe(media: Path, model: str, lang: str | None, device: str, compute: str,
               vad: bool = True) -> list[dict]:
    from faster_whisper import WhisperModel

    audio = to_f32(media)
    if audio.size == 0:
        raise RuntimeError("没有解出音频流（纯图视频？）")
    m = WhisperModel(model, device=device, compute_type=compute)
    segs, info = m.transcribe(
        audio,
        language=lang or None,
        beam_size=5,
        vad_filter=vad,
        vad_parameters={"min_silence_duration_ms": 400} if vad else None,
        initial_prompt=ZH_PROMPT if (lang in (None, "zh")) else None,
        condition_on_previous_text=False,
    )
    out = []
    for s in segs:
        txt = t2s(s.text).strip()
        if txt:
            out.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": txt})
    print(f"  ASR: {len(out)} 句 / {out[-1]['end'] if out else 0:.0f}s  "
          f"(model={model}, lang={info.language} p={info.language_probability:.2f})",
          file=sys.stderr)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("media")
    ap.add_argument("--model", default="small",
                    help="tiny/base/small/medium/large-v3（中文建议 small 起步，长讲座用 medium）")
    ap.add_argument("--lang", default="zh")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--compute", default="int8")
    ap.add_argument("--outdir", default="build")
    args = ap.parse_args()

    media = Path(args.media)
    if media.suffix.lower() not in MEDIA:
        print(f"不认识的媒体扩展名: {media.suffix}", file=sys.stderr)
        return 2
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    segs = transcribe(media, args.model, args.lang, args.device, args.compute)
    if not segs:
        print("!! 没转出任何句子（音量太低？语言设错？）", file=sys.stderr)
        return 1

    (outdir / "transcript.json").write_text(
        json.dumps(segs, ensure_ascii=False, indent=1), encoding="utf-8")
    (outdir / "transcript.txt").write_text("\n".join(s["text"] for s in segs) + "\n",
                                           encoding="utf-8")
    (outdir / "transcript.srt").write_text(
        "\n".join(f"{i}\n{ts(s['start'])} --> {ts(s['end'])}\n{s['text']}\n"
                  for i, s in enumerate(segs, 1)),
        encoding="utf-8")
    print(f"→ {outdir/'transcript.json'} / transcript.txt / transcript.srt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
