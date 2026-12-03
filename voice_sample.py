#!/usr/bin/env python3
"""Recording diagnosis + normalization: turn a casual phone recording into reference audio a cloner can use.

    python voice_sample.py voices/me-original.m4a --ref-text voices/ref.txt
    python voice_sample.py voices/me-original.m4a -o voices/me.wav --no-normalize

Checks: duration / sample rate / channels / loudness (LUFS) / true peak / rough SNR / silence ratio.
Failing a check only warns, never blocks -- but when SNR or clipping alarms, re-recording beats fixing.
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
    """One loudnorm pass to read LUFS and true peak."""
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
    """Estimate rough SNR and silence ratio from frame energy (good enough; this is not metrology)."""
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
    """Mono 24k, high-pass the rumble, pull overall loudness to target_lufs.

    Pitfall: after `volume=+NdB` the measured level only rises about N/2 (stereo->mono weighting + loudnorm gating),
    so this uses a measure-then-correct loop that converges in two rounds, plus alimiter so peaks never clip.
    Returns the actual LUFS of the result.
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


def analyze(src: Path, out: Path, ref_text: Path | None,
            do_normalize: bool = True) -> dict:
    """Diagnose + normalize, returning a structured result (shared by the CLI and the HTTP service)."""
    info = ffprobe(src)
    loud = loudness(src)
    snr, silent = snr_and_silence(src)

    warn: list[str] = []
    warn_en: list[str] = []          # same items in English, for the bilingual web UI
    ok = True
    if info["dur"] < MIN_OK:
        warn.append(f"太短（{info['dur']:.1f}s）：至少 {MIN_OK:.0f}s，理想 {IDEAL_LO:.0f}–{IDEAL_HI:.0f}s")
        warn_en.append(f"too short ({info['dur']:.1f}s): at least {MIN_OK:.0f}s, ideally "
                       f"{IDEAL_LO:.0f}-{IDEAL_HI:.0f}s")
        ok = False
    elif not (IDEAL_LO <= info["dur"] <= IDEAL_HI):
        warn.append(f"时长 {info['dur']:.1f}s 不在理想区间 {IDEAL_LO:.0f}–{IDEAL_HI:.0f}s"
                    f"（能用，但 30s 左右更稳）")
        warn_en.append(f"duration {info['dur']:.1f}s is outside the ideal {IDEAL_LO:.0f}-{IDEAL_HI:.0f}s"
                       f" (usable, but about 30s is steadier)")
    if info["sr"] < 16000:
        warn.append(f"采样率只有 {info['sr']}Hz，建议 ≥16k")
        warn_en.append(f"sample rate is only {info['sr']}Hz, 16k or higher is recommended")
    if loud:
        if loud["tp"] > -0.5:
            warn.append(f"峰值 {loud['tp']:.1f} dBTP 接近 0，可能已经削波破音——离麦远一点重录")
            warn_en.append(f"peak {loud['tp']:.1f} dBTP is close to 0, likely already clipping — "
                           f"back off the mic and record again")
            ok = False
        if loud["lufs"] < -30:
            warn.append(f"整体太轻（{loud['lufs']:.1f} LUFS），底噪会被放大")
            warn_en.append(f"too quiet overall ({loud['lufs']:.1f} LUFS), the noise floor will be amplified")
            ok = False
        elif loud["lufs"] > -12:
            warn.append(f"整体太响（{loud['lufs']:.1f} LUFS），容易失真")
            warn_en.append(f"too loud overall ({loud['lufs']:.1f} LUFS), distortion is likely")
    if snr < 18:
        warn.append(f"信噪比只有 {snr:.0f} dB，环境噪声偏大；关空调风扇、换小房间、别用免提外放")
        warn_en.append(f"SNR is only {snr:.0f} dB, the room is too noisy; switch off fans and AC, "
                       f"use a smaller room, avoid speakerphone")
        ok = False
    if silent > 0.55:
        warn.append(f"静音占比 {silent*100:.0f}%，停顿太多；长停顿会让克隆模型学出拖音")
        warn_en.append(f"{silent*100:.0f}% silence, too many pauses; long pauses teach the cloning "
                       f"model to drag")

    rate = None
    if ref_text and ref_text.exists():
        text = re.sub(r"\s+", "", ref_text.read_text(encoding="utf-8"))
        if info["dur"] > 0:
            rate = len(text) / info["dur"]
            if rate < 2.2 or rate > 6.5:
                warn.append(f"语速 {rate:.1f} 字/秒，和你念的原文对不上——确认没漏读/多读")
                warn_en.append(f"speaking rate {rate:.1f} chars/s does not match the text you read — "
                               f"check for skipped or extra words")
    elif ref_text:
        warn.append(f"参考文本 {ref_text} 不存在")
        warn_en.append(f"reference text {ref_text} does not exist")

    got = None
    dest = src
    if do_normalize:
        got = normalize(src, out)
        dest = out

    return {
        "file": str(src), "out": str(dest),
        "duration": round(info["dur"], 2), "sample_rate": info["sr"],
        "channels": info["ch"], "codec": info["codec"],
        "lufs": round(loud["lufs"], 1) if loud else None,
        "true_peak": round(loud["tp"], 1) if loud else None,
        "lra": round(loud["lra"], 1) if loud else None,
        "snr": round(snr), "silence_ratio": round(silent, 3),
        "speech_rate": round(rate, 2) if rate else None,
        "normalized_lufs": round(got, 1) if got is not None else None,
        "ok": ok, "warnings": warn, "warnings_en": warn_en,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", help="原始录音（手机 m4a/微信 amr/wav 都行）")
    ap.add_argument("-o", "--out", default="voices/me.wav")
    ap.add_argument("--ref-text", help="参考文本路径，写进 voices/ref.txt 备用")
    ap.add_argument("--no-normalize", action="store_true")
    ap.add_argument("--json", action="store_true", help="只输出 JSON（给服务端用）")
    args = ap.parse_args()

    src = Path(args.src)
    if not src.exists():
        if args.json:
            print(json.dumps({"error": f"找不到 {src}"}, ensure_ascii=False))
        else:
            print(f"找不到 {src}", file=sys.stderr)
        return 2

    rep = analyze(src, Path(args.out), Path(args.ref_text) if args.ref_text else None,
                  not args.no_normalize)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False))
        return 0 if rep["ok"] else 1

    print(f"文件     {rep['file']}  ({rep['codec']}, {rep['duration']:.1f}s, "
          f"{rep['sample_rate']}Hz, {rep['channels']}ch)")
    if rep["lufs"] is not None:
        print(f"响度     {rep['lufs']:.1f} LUFS / 真峰值 {rep['true_peak']:.1f} dBTP / LRA {rep['lra']:.1f}")
    print(f"信噪比   约 {rep['snr']} dB   静音占比 {rep['silence_ratio']*100:.0f}%")
    if rep["speech_rate"]:
        print(f"语速     {rep['speech_rate']:.1f} 字/秒")
    if rep["normalized_lufs"] is not None:
        print(f"归一化   → {rep['out']}  ({rep['normalized_lufs']:.1f} LUFS, 24k mono pcm16)")
    if rep["warnings"]:
        print("\n需要注意：")
        for w in rep["warnings"]:
            print("  ! " + w)
    print("\n" + ("✅ 可以拿去做参考音频" if rep["ok"] else "❌ 建议重录后再用"))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
