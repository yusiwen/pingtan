#!/usr/bin/env python3
"""TTS adapter layer: one interface, three voice sources.

  edge        Microsoft edge-tts built-in voices (default, free, no model)
  f5          local F5-TTS zero-shot cloning (your own reference audio, runs in .venv-tts)
  http        remote cloning service speaking GPT-SoVITS api_v2 (/tts?text=&ref_audio_path=&prompt_text=)

Usage (normally called by make_voice.py):
    from tts import synthesize
    synthesize("text", Path("out.wav"), engine="f5",
               ref_audio="voices/me.wav", ref_text="...")
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
F5_VENV = HERE / ".venv-tts"
F5_PY = F5_VENV / "bin" / "python"

# these engines produce wav, edge produces mp3 — the caller decides the suffix
EXT = {"edge": ".mp3", "f5": ".wav", "http": ".wav"}


def ext_for(engine: str) -> str:
    return EXT.get(engine, ".wav")


# ---------------------------------------------------------------- edge
def _edge(text: str, dest: Path, voice: str, rate: str, volume: str) -> None:
    import asyncio

    import edge_tts

    async def go():
        for attempt in range(3):
            try:
                await edge_tts.Communicate(text=text, voice=voice, rate=rate,
                                           volume=volume).save(str(dest))
                if dest.exists() and dest.stat().st_size > 2000:
                    return
            except Exception:  # noqa: BLE001
                if attempt == 2:
                    raise
                await asyncio.sleep(2 * (attempt + 1))

    asyncio.run(go())


# ---------------------------------------------------------------- f5 (local cloning)
def f5_available() -> tuple[bool, str]:
    if not F5_PY.exists():
        return False, f"没装引擎环境：{F5_VENV}（uv venv .venv-tts --python 3.11 && uv pip install --python .venv-tts/bin/python f5-tts）"
    r = subprocess.run([str(F5_PY), "-c", "import f5_tts"], capture_output=True, text=True)
    return (r.returncode == 0, "" if r.returncode == 0 else r.stderr[-300:])


def _f5(text: str, dest: Path, ref_audio: Path, ref_text: str, model: str,
        speed: float = 1.0) -> None:
    ok, why = f5_available()
    if not ok:
        raise RuntimeError(why)
    if not ref_audio or not Path(ref_audio).exists():
        raise RuntimeError(f"f5 需要参考音频，没找到 {ref_audio}")
    if not ref_text:
        raise RuntimeError("f5 需要参考文本（ref.txt），否则克隆会跑偏")
    dest.parent.mkdir(parents=True, exist_ok=True)
    # clear same-named leftovers; F5 renames its own output when the target exists
    for old in dest.parent.glob("slide*"):
        if old.suffix in {".wav", ".mp3"}:
            pass
    cli = F5_VENV / "bin" / "f5-tts_infer-cli"
    base_cmd = [str(cli)] if cli.exists() else [str(F5_PY), "-m", "f5_tts.infer.infer_cli"]
    cmd = [*base_cmd,
           "--model", model,
           "--ref_audio", str(Path(ref_audio).resolve()),
           "--ref_text", ref_text,
           "--gen_text", text,
           "--output_dir", str(dest.parent.resolve()),
           "--output_file", dest.name]   # 必须带扩展名，否则 soundfile 拒绝
    if speed != 1.0:
        cmd += ["--speed", f"{speed:g}"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    produced = dest.parent / (dest.stem + ".wav")
    if not produced.exists():
        raise RuntimeError(f"f5 没有产出音频：\n{(r.stderr or r.stdout)[-1500:]}")
    if produced != dest:
        shutil.move(str(produced), str(dest))


# ---------------------------------------------------------------- http (remote cloning)
def _http(text: str, dest: Path, url: str, ref_audio: Path, ref_text: str,
          speed: float = 1.0) -> None:
    """Compatible with GPT-SoVITS api_v2: GET {url}/tts?text=&text_lang=zh
    &ref_audio_path=&prompt_text=&prompt_lang=zh&media_type=wav"""
    qs = urllib.parse.urlencode({
        "text": text, "text_lang": "zh",
        "ref_audio_path": str(Path(ref_audio).resolve()) if ref_audio else "",
        "prompt_text": ref_text or "", "prompt_lang": "zh",
        "media_type": "wav", "speed_factor": f"{speed:g}",
    })
    full = url.rstrip("/") + "/tts?" + qs
    req = urllib.request.Request(full, headers={"Accept": "audio/wav,*/*"})
    with urllib.request.urlopen(req, timeout=300) as r:
        data = r.read()
    if len(data) < 2000:
        raise RuntimeError(f"服务返回太小（{len(data)}B）：{data[:200]!r}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)


# ---------------------------------------------------------------- unified entry point
def synthesize(text: str, dest: Path, *, engine: str = "edge", voice: str = "",
               rate: str = "-4%", volume: str = "+0%", ref_audio: str | Path | None = None,
               ref_text: str | None = None, url: str | None = None,
               model: str = "F5TTS_v1_Base", speed: float = 1.0) -> None:
    dest = Path(dest)
    if engine == "edge":
        _edge(text, dest, voice or "zh-CN-YunxiNeural", rate, volume)
    elif engine == "f5":
        _f5(text, dest, Path(ref_audio) if ref_audio else Path(""), ref_text or "",
            model, speed)
    elif engine == "http":
        if not url:
            raise RuntimeError("http 引擎需要 --tts-url（GPT-SoVITS api_v2 地址）")
        _http(text, dest, url, Path(ref_audio) if ref_audio else Path(""),
              ref_text or "", speed)
    else:
        raise RuntimeError(f"未知引擎 {engine}，可选 edge / f5 / http")


def describe(engine: str) -> str:
    if engine == "edge":
        return "edge-tts 预置音色"
    if engine == "f5":
        ok, why = f5_available()
        return "F5-TTS 本地克隆" + ("" if ok else f"（未就绪：{why}）")
    if engine == "http":
        return f"远程克隆服务 {os.getenv('SLIDECAST_TTS_URL', '(--tts-url)')}"
    return engine


if __name__ == "__main__":
    # smoke test: python tts.py "text" out.wav --engine f5 --ref ... --ref-text ...
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("text")
    ap.add_argument("out")
    ap.add_argument("--engine", default="edge")
    ap.add_argument("--voice", default="zh-CN-YunxiNeural")
    ap.add_argument("--ref", default=None)
    ap.add_argument("--ref-text", default=None)
    ap.add_argument("--ref-text-file", default=None)
    ap.add_argument("--url", default=None)
    ap.add_argument("--model", default="F5TTS_v1_Base")
    a = ap.parse_args()
    rt = a.ref_text or (Path(a.ref_text_file).read_text(encoding="utf-8").strip()
                        if a.ref_text_file else None)
    synthesize(a.text, Path(a.out), engine=a.engine, voice=a.voice, ref_audio=a.ref,
               ref_text=rt, url=a.url, model=a.model)
    print(f"→ {a.out}")
