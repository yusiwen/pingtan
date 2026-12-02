#!/usr/bin/env python3
"""录音体检 + 归一化：把手机随手录的声音变成克隆模型能吃的参考音频。

    python voice_sample.py voices/me-original.m4a --ref-text voices/ref.txt
    python voice_sample.py voices/me-original.m4a -o voices/me.wav --no-normalize

检查项：时长 / 采样率 / 声道 / 响度(LUFS) / 峰值 / 大致信噪比 / 静音占比。
不达标只警告不阻断——但如果 SNR 或削波报警，重录比修更省事。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

IDEAL_LO, IDEAL_HI = 12.0, 40.0   # 参考音频理想时长（秒）：克隆模型只用前 10-15s 也够
MIN_OK = 6.0


def ffprobe(path: Path) -> dict:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=sample_rate,channels,codec_name",
         "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True)
    d = json.loads(r.stdout)
    st = d["streams"][0]
    return {"dur": float(d["format"]["duration"]),
            "sr": int(st["sample_rate"]),
            "ch": int(st["channels"]),
            "codec": st.get("codec_name", "?")}


def loudness(path: Path) -> dict:
    """ffmpeg loudnorm 一次分析：拿 LUFS、真峰值。"""
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
         "-af", "loudnorm=print_format=json", "-f", "null", "-"],
        capture_output=True, text=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
    if not m:
        return {}
    d = json.loads(m.group(0))
    try:
        return {"lufs": float(d["input_i"]), "tp": float(d["input_tp"]),
                "lra": float(d["input_lra"]), "thresh": float(d["input_thresh"])}
    except (KeyError, ValueError):
        return {}


def snr_and_silence(path: Path, sr: int = 16000) -> tuple[float, float]:
    """按帧能量估一个粗糙 SNR 和静音占比（够用就行，不做专业测量）。"""
    import numpy as np

    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1",
                          "-ar", str(sr), "-f", "f32le", "-"], capture_output=True).stdout
    a = np.frombuffer(raw, dtype=np.float32)
    if a.size == 0:
        return 0.0, 0.0
    frame = int(0.02 * sr)
    n = a.size // frame
    if n < 5:
        return 0.0, 0.0
    e = np.sqrt((a[: n * frame].reshape(n, frame) ** 2).mean(axis=1) + 1e-12)
    db = 20 * np.log10(e)
    speech = np.percentile(db, 90)
    floor = np.percentile(db, 5)
    silent_ratio = float((db < speech - 25).mean())
    return float(speech - floor), silent_ratio


def normalize(src: Path, dest: Path, target_lufs: float = -20.0) -> float:
    """单声道 24k、高通去掉低频轰鸣、把整体响度拉到 target_lufs。

    踩过的坑：`volume=+NdB` 之后实测只涨约 N/2（stereo→mono 权重 + loudnorm 门限），
    所以这里用**测出来再补**的反馈环，2 轮就收敛；配 alimiter 保证峰值不爆。
    返回成品实际 LUFS。
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    meas = loudness(src)
    gain = (target_lufs - meas["lufs"]) if meas else 0.0
    out = meas
    for _ in range(4):
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(src),
             "-af", (f"highpass=f=60,volume={gain:.2f}dB,"
                     "alimiter=limit=0.891:attack=5:release=50:level=false"),
             "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(dest)],
            check=True)
        out = loudness(dest)
        if not out:
            return float("nan")
        delta = target_lufs - out["lufs"]
        if abs(delta) < 0.8:
            break
        gain += delta
    return out["lufs"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", help="原始录音（手机 m4a/微信 amr/wav 都行）")
    ap.add_argument("-o", "--out", default="voices/me.wav")
    ap.add_argument("--ref-text", help="参考文本路径，写进 voices/ref.txt 备用")
    ap.add_argument("--no-normalize", action="store_true")
    args = ap.parse_args()

    src = Path(args.src)
    if not src.exists():
        print(f"找不到 {src}", file=sys.stderr)
        return 2

    info = ffprobe(src)
    loud = loudness(src)
    snr, silent = snr_and_silence(src)

    warn: list[str] = []
    ok = True
    print(f"文件     {src}  ({info['codec']}, {info['dur']:.1f}s, "
          f"{info['sr']}Hz, {info['ch']}ch)")
    if info["dur"] < MIN_OK:
        warn.append(f"太短（{info['dur']:.1f}s）：至少 {MIN_OK:.0f}s，理想 {IDEAL_LO:.0f}–{IDEAL_HI:.0f}s")
        ok = False
    elif not (IDEAL_LO <= info["dur"] <= IDEAL_HI):
        warn.append(f"时长 {info['dur']:.1f}s 不在理想区间 {IDEAL_LO:.0f}–{IDEAL_HI:.0f}s（能用，但一段 30s 的更稳）")
    if info["sr"] < 16000:
        warn.append(f"采样率只有 {info['sr']}Hz，建议 ≥16k（手机录音一般 44.1k/48k，说明被压缩过）")
    if loud:
        print(f"响度     {loud['lufs']:.1f} LUFS / 真峰值 {loud['tp']:.1f} dBTP / LRA {loud['lra']:.1f}")
        if loud["tp"] > -0.5:
            warn.append(f"峰值 {loud['tp']:.1f} dBTP 接近 0，可能已经削波破音——离麦远一点重录")
            ok = False
        if loud["lufs"] < -30:
            warn.append(f"整体太轻（{loud['lufs']:.1f} LUFS），底噪会被放大")
            ok = False
        elif loud["lufs"] > -12:
            warn.append(f"整体太响（{loud['lufs']:.1f} LUFS），容易失真")
    print(f"信噪比   约 {snr:.0f} dB   静音占比 {silent*100:.0f}%")
    if snr < 18:
        warn.append(f"信噪比只有 {snr:.0f} dB，环境噪声偏大；关空调风扇、换小房间、别用免提外放")
        ok = False
    if silent > 0.55:
        warn.append(f"静音占比 {silent*100:.0f}%，停顿太多；参考音频里长停顿会让克隆模型学出拖音")

    if args.ref_text:
        rt = Path(args.ref_text)
        if rt.exists():
            text = re.sub(r"\s+", "", rt.read_text(encoding="utf-8"))
            print(f"参考文本 {rt}（{len(text)} 字，无空格版）")
            if info["dur"] > 0:
                rate = len(text) / info["dur"]
                hint = "  ← 和录音时长对不上，确认没漏读/多读" if (rate < 2.2 or rate > 6.5) else ""
                print(f"          语速 {rate:.1f} 字/秒{hint}")
        else:
            warn.append(f"参考文本 {args.ref_text} 不存在")

    out = Path(args.out)
    if not args.no_normalize:
        got = normalize(src, out)
        print(f"归一化   → {out}  ({got:.1f} LUFS, 24k mono pcm16)")
    else:
        out = src

    if warn:
        print("\n需要注意：")
        for w in warn:
            print("  ! " + w)
    print("\n" + ("✅ 可以拿去做参考音频" if ok else "❌ 建议重录后再用"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
