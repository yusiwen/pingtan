# Known pitfalls (symptom → cause → fix)

Every entry below was actually hit. Check here first instead of re-discovering them.

## CLI and flags

| Symptom | Cause | Fix |
|---|---|---|
| `argparse` reports `unrecognized arguments: -4%` | `-4%` starts with `-` and is parsed as a flag | always use the equals form for negative percentages: `--rate=-4%` |
| f5 inference ends with `TypeError: No format specified … '/tmp/x'` | `soundfile` infers the format from the extension and `--output_file` got an extensionless stem | pass `name.wav`, never `name` |
| changed the voice but duration/sound did not change | cached audio is named by slide index, so the old wav is reused | put engine and reference clip in the cache name: `slide-03-f5-clip01.wav` |
| `ollama pull` hangs with `redirect target not allowed` | the proxy TUN resolves the domain to a fake-ip (`198.18.x`) and ollama refuses non-public addresses | bypass the TUN or switch to an OpenAI-compatible endpoint; do not retry in a loop |

## ffmpeg / video

| Symptom | Cause | Fix |
|---|---|---|
| `ffprobe` returns an empty string, `could not convert string to float` | when ffmpeg runs with `cwd=work`, `dest.name` lands inside `work/` | always pass absolute output paths; use cwd-relative names only for **filter arguments** |
| the `subtitles=` filter cannot find the file (path has `:` or `,`) | colon and comma are filter syntax separators | copy the srt into ffmpeg's working directory and reference it by bare filename |
| segment rendering never finishes | `apad` pads silence forever | pair it with `-t (audio length + padding)` |
| audio/video drift or corruption after concat | segment encoding parameters differ | identical codec/crf/fps/sample rate/channels per segment, then `-c copy` |
| subtitle position right but glyphs wrong width | 144 dpi is only exact for 13.333in at 16:9 | for other page sizes use `pdftoppm -scale-to-x 1920 -scale-to-y 1080` |

## PPT and fonts

| Symptom | Cause | Fix |
|---|---|---|
| Chinese does not use the requested font | `python-pptx` only sets `<a:latin>` | CJK runs also need `a:ea` (and `a:cs`) `<typeface>` |
| subtitles render as boxes | no CJK font installed | install `fonts-noto-cjk`; `fc-list :lang=zh` should list dozens of faces |

## ASR

| Symptom | Cause | Fix |
|---|---|---|
| `TypeError: open() got an unexpected keyword argument 'metadata_errors'` | `faster-whisper`'s internal `decode_audio` passes an argument newer PyAV dropped | decode yourself with ffmpeg into `-f f32le -ac 1 -ar 16000 -` and feed `np.frombuffer` to `transcribe()` |
| output is Traditional Chinese | whisper's `zh` leans Traditional by default | `initial_prompt="以下是普通话简体中文…"` plus an `opencc` `t2s` fallback |
| subtitles run slightly ahead of speech | the timeline is apportioned by character count, not force-aligned | acceptable for training videos; only reach for whisperx alignment if complained about |

## HTTP service

| Symptom | Cause | Fix |
|---|---|---|
| request hangs for tens of seconds then `BrokenPipeError` | the handler read the body twice and the second read waits for new bytes | read the body **once** per request; `/api/upload` streams instead of buffering |
| picked a cloned voice but the default built-in voice rendered | `start` silently used defaults on an empty body, and concurrent starts overwrote `job.config` | start must validate body/engine/ref; the worker takes a **config snapshot**, not the shared object |
| `pkill -f "xxx.py --port 8770"` killed itself (exit -15) | the pattern matched the shell command line running it | use `kill <pid>`, or write the pattern as `[x]xx.py` |
| "the new service is up" but nothing connects | the old instance still holds the port and the new one failed to bind | `ss -ltn \| grep <port>` first, then start |

## URL fetching

| Symptom | Cause | Fix |
|---|---|---|
| every public domain is rejected as internal | the proxy TUN uses fake-ip and resolves domains into `198.18.0.0/15`, so `ipaddress.is_private` is true | use an explicit denylist (loopback/RFC1918/link-local/CGNAT/reserved) and allow 198.18/15 |
| a 302 to `169.254.169.254` actually reached the cloud metadata endpoint | `urlopen` follows redirects on its own, so the per-hop check never ran | `build_opener(_StopRedirect)` plus your own loop calling `check_url` per hop |
| docx/pptx downloads land as unknown binary | `head[:2] == b"PK\x03\x04"` (2 bytes compared against 4) is never true | truncate to the right length; for zip containers open them and look for `ppt/`/`word/`/`xl/` |
| a half-written file in the cache is treated as a valid result | `startswith("raw.")` also matches `raw.part` | exclude `.part`: `f.suffix != ".part"` |
| auto captions repeat a sentence twice, or English words fuse together | rolling captions repeat as both "growing word by word" and "whole line at once" | drop prefix containment, trim suffix overlap, and insert spaces at Latin word boundaries |

## Library versions

| Symptom | Cause | Fix |
|---|---|---|
| `FutureWarning: The 'fitz' API is deprecated` | pymupdf 2.x deprecated `import fitz` | `import pymupdf`; the doctor checks `pymupdf`, not `fitz` |

## Frontend testing (jsdom)

| Symptom | Cause | Fix |
|---|---|---|
| page script reports `Cannot find module 'jsdom'` | `/tmp` was cleaned and the temporary install vanished | install into a persistent dir (e.g. `~/git/myAgents/hermes/cache/scratch/domtest`) |
| `jsdomError: Not implemented: HTMLMediaElement's load()` | jsdom does not implement media elements | assert on `src`/DOM only; verify real playback in a browser or with `curl -H 'Range: bytes=0-1023'` expecting 206 |
| `$ is not defined` in a test script | `$` is a page-local shorthand, not present in the test file's scope | define `q = s => document.querySelector(s)` in the test |
