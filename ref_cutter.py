#!/usr/bin/env python3
"""把一段长录音自动切成克隆模型能用的参考片段（8–12 秒）＋逐字稿。

为什么要切：F5-TTS / GPT-SoVITS 这类零样本克隆只吃 5–12 秒参考。
喂 35 秒音频配 158 字全文，模型会按错误的语速估算时长——实测成片 3 秒读完 56 个字、
ASR 完全还原不出来。切准了才像。

    python ref_cutter.py voices/me.wav --script voices/ref.txt

做法：ASR 拿到每句的时间轴 → 用 difflib 把它对齐回你念的原文（原文才是准确文本）
      → 在句子边界上切出 8–12 秒的片段，输出 voices/refs/clip01.wav + clip01.txt
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np


def to_f32(media: Path, sr: int = 16000) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(media), "-vn",
                        "-f", "f32le", "-ac", "1", "-ar", str(sr), "-"], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace")[-500:])
    return np.frombuffer(r.stdout, dtype=np.float32)


def asr_segments(media: Path, model: str = "small") -> list[dict]:
    from faster_whisper import WhisperModel

    a = to_f32(media)
    m = WhisperModel(model, device="cpu", compute_type="int8")
    segs, _ = m.transcribe(a, language="zh", beam_size=5, vad_filter=True,
                           initial_prompt="以下是普通话简体中文的技术培训内容。")
    out = []
    for s in segs:
        t = re.sub(r"\s+", "", s.text)
        if t:
            out.append({"start": s.start, "end": s.end, "text": t})
    return out


def split_sent(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[。！？；])", text) if s.strip()]


def align_to_script(segs: list[dict], script: str) -> list[dict]:
    """给每句 ASR 配上原文句子（原文才是准确文本），按字符数就近对齐。

    比逐字 difflib 稳：ASR 的错字不影响"这段音频对应原文哪几句"的判断。
    """
    sents = split_sent(script)
    out, si = [], 0
    for k, s in enumerate(segs):
        want = len(s["text"])
        take: list[str] = []
        # 一直吃到字符数最接近 ASR 这句为止
        while si < len(sents):
            cur = sum(len(x) for x in take)
            if take and abs(cur + len(sents[si]) - want) > abs(cur - want):
                break
            take.append(sents[si])
            si += 1
            if sum(len(x) for x in take) >= want:
                break
        text = "".join(take)
        out.append({"start": s["start"], "end": s["end"], "asr": s["text"],
                    "script": text,
                    "ratio": round(len(text) / max(want, 1), 2)})
    return out


SENT_END = "。！？；"


def cut_clips(audio: Path, aligned: list[dict], script: str, outdir: Path,
              lo: float, hi: float, max_clips: int) -> list[dict]:
    outdir.mkdir(parents=True, exist_ok=True)
    for old in outdir.glob("clip*"):
        old.unlink()
    clips, i, n = [], 0, 0
    while i < len(aligned) and n < max_clips:
        j = i
        # 往前吃到 lo–hi 秒之间、且落在句末的边界
        while j < len(aligned) and aligned[j]["end"] - aligned[i]["start"] < lo:
            j += 1
        while j + 1 < len(aligned) and aligned[j + 1]["end"] - aligned[i]["start"] <= hi:
            j += 1
        dur = aligned[j]["end"] - aligned[i]["start"]
        if dur < lo:            # 尾巴太短，不要
            break
        start = max(aligned[i]["start"] - 0.15, 0.0)
        end = aligned[j]["end"] + 0.15
        text = "".join(x["script"] for x in aligned[i:j + 1]).strip()
        n += 1
        dst = outdir / f"clip{n:02d}.wav"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}",
                        "-to", f"{end:.2f}", "-i", str(audio),
                        "-af", "highpass=f=60,alimiter=limit=0.891:level=false",
                        "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(dst)],
                       check=True)
        (outdir / f"clip{n:02d}.txt").write_text(text + "\n", encoding="utf-8")
        clips.append({"clip": str(dst), "text": str(outdir / f"clip{n:02d}.txt"),
                      "dur": round(end - start, 2), "chars": len(text), "body": text})
        i = j + 1
    return clips


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("audio", help="你的录音，如 voices/me.wav（已过 voice_sample.py 归一化最好）")
    ap.add_argument("--script", required=True, help="你念的原文，如 voices/ref.txt")
    ap.add_argument("--outdir", default="voices/refs")
    ap.add_argument("--lo", type=float, default=8.0)
    ap.add_argument("--hi", type=float, default=12.0)
    ap.add_argument("--max-clips", type=int, default=3)
    ap.add_argument("--asr-model", default="small")
    ap.add_argument("--json", action="store_true", help="只输出 JSON（给服务端用）")
    args = ap.parse_args()

    script = re.sub(r"\s+", "", Path(args.script).read_text(encoding="utf-8"))
    segs = asr_segments(Path(args.audio), args.asr_model)
    if not segs:
        if args.json:
            print(json.dumps({"error": "ASR 没拿到内容"}, ensure_ascii=False))
        else:
            print("ASR 没拿到内容", file=sys.stderr)
        return 1
    aligned = align_to_script(segs, script)
    clips = cut_clips(Path(args.audio), aligned, script, Path(args.outdir),
                      args.lo, args.hi, args.max_clips)
    if not clips:
        msg = f"没切出 {args.lo:g}-{args.hi:g} 秒的片段——录音太短或停顿太少"
        if args.json:
            print(json.dumps({"error": msg}, ensure_ascii=False))
        else:
            print(msg, file=sys.stderr)
        return 1

    best = max(clips, key=lambda c: (min(c["chars"] / c["dur"], 4.6), c["chars"]))
    for c in clips:
        c["name"] = Path(c["clip"]).name
        c["text_name"] = Path(c["text"]).name
        c["rate"] = round(c["chars"] / c["dur"], 2)
        c["recommended"] = c["name"] == Path(best["clip"]).name
    if args.json:
        print(json.dumps({"clips": clips,
                          "best": Path(best["clip"]).name,
                          "cmd": f"--engine f5 --ref {best['clip']} "
                                 f"--ref-text-file {best['text']}"},
                         ensure_ascii=False))
        return 0

    print(f"切出 {len(clips)} 段参考片段（{args.outdir}/）:")
    for c in clips:
        rate = c["chars"] / c["dur"]
        print(f"  {Path(c['clip']).name}  {c['dur']:.1f}s  {c['chars']} 字  "
              f"语速 {rate:.1f} 字/秒")
        print(f"      {c['body'][:40]}{'…' if len(c['body'])>40 else ''}")
    print(f"\n推荐先用 {Path(best['clip']).name}")
    print(f"  用法：--engine f5 --ref {best['clip']} --ref-text-file {best['text']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
