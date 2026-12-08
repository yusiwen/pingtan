# pingtan · material/video → PPT → narrated presentation video

Named after 评弹 (píngtán), the Suzhou art of one performer holding a room while telling a long story
aloud: that is the job description here. A run reads your material, writes the narration, speaks it and
assembles the video. The voice is synthesized, not recorded — see the risk notes before showing it to
anyone.

One command to a finished video. It eats two kinds of input: **course material (pdf/docx/pptx/md/web page)** and **existing video/audio (transcribed through ASR)**.
Fully local and free: LibreOffice + pdftoppm + ffmpeg + edge-tts + faster-whisper, no API keys.

```bash
cd ~/git/pingtan

# material → video (3 minutes)
.venv/bin/python pingtan.py run lecture3.pdf --minutes 3

# video → new video (transcribe what the original said, then re-lay-out and re-narrate)
.venv/bin/python pingtan.py run screen-recording.mp4 --minutes 3 --asr-model small

# feed both: material + recording as one corpus
.venv/bin/python pingtan.py run materials/ screen-recording.mp4
# → jobs/<today>/day/out.mp4   1920x1080 / 30fps / subtitled
# …and the same run appears in the web page (both write jobs/<name>/meta.json)
```

## Install

Dependencies are managed with [uv](https://docs.astral.sh/uv/): `pyproject.toml` declares the direct
dependencies, `uv.lock` pins the whole tree (60 packages), so `uv sync` gives the same versions on any machine.

```bash
uv sync                                # create .venv and install everything
uv run python pingtan.py doctor      # item-by-item self-check
```

System dependencies (not pip packages, install them separately):
`libreoffice`(soffice) / `poppler`(pdftoppm) / `ffmpeg` / CJK fonts (`Noto Sans CJK SC`).

Prefix everyday commands with `uv run`; no need to activate. `uv run python` is `.venv/bin/python`:

```bash
uv run python pingtan.py run material.pdf --minutes 3
uv run python studio_server.py         # web pipeline
```

Changing dependencies: edit `pyproject.toml` then `uv lock && uv sync`; for a one-off use `uv add <pkg>`
(updates both files). Need a plain text list? `uv export --format requirements-txt`.

Voice cloning needs `f5-tts` installed separately (6GB, CUDA, needs Python 3.11) — see "Using my own voice" below.

## End to end: the studio web app

Besides the CLI there is a web pipeline that chains upload → voice → render → review:

```bash
.venv/bin/python studio_server.py          # http://127.0.0.1:8770
```

**The page speaks Chinese and English** — the toggle in the top-right corner switches the whole UI
(and remembers the choice in `localStorage`; the first visit follows the browser language). Server-produced
error messages and stage labels are localized too, through the `X-Lang` header. The CLI itself stays
Chinese on purpose: its output is what `STAGE_RULES` matches, and it is the tool's native voice.

Four steps, never leaving the page:

1. **Upload material** — drag in PDF/Word/PPT/Markdown/TXT/HTML/CSV/video/audio (≤ 2GB per file)
2. **Pick a voice** — two tabs:
   - *Built-in voices*: 5 edge-tts voices, 30–60 seconds to render
   - *Clone my voice*: the whole flow is embedded — read the script into the mic (timer + level meter) →
     automatic diagnosis (duration/loudness/true peak/SNR/speaking rate + what to fix) → cut into 8–12s
     candidate clips → audition each one → **synthesize a different text as an A/B check** → click
     "sounds right, use this one" and only then is it saved
3. **Render** — progress bar + live log (`== 1/4` … `拍摄完成` streamed line by line), cancellable
4. **Review** — play the mp4 in the page (scrubbable), download pptx / srt / deck.json, rerun with the
   same config, delete the job

### Reaching it from another machine (headless server)

```bash
PINGTAN_TOKEN=some-passphrase-of-yours uv run python studio_server.py --host 0.0.0.0
```

- **A token is mandatory when binding to a non-loopback address**: without `--token` / `PINGTAN_TOKEN`
  one is generated on the spot and printed. Open `http://<lan-ip>:8770/?t=<token>` once and the service
  plants a cookie, after which the page's fetch calls, `<video>` and download links carry it automatically.
  The `X-Token` header works too.
- **Loopback clients need no token**: anything arriving from `127.0.0.1` is allowed (the far end of an SSH
  tunnel is `127.0.0.1`), so the tunnel workflow is unchanged and needs no token.
- The service has **no user system**; the token is the whole authentication. Do not put it on the public
  internet and do not paste the tokenised URL into chats or screenshots.

The microphone belongs to **the machine that opened the page**; browsers only allow `getUserMedia` on
`localhost`. So **picking a voice, rendering, watching, downloading** all work over the LAN IP, while
**recording live** needs `ssh -N -L 8770:127.0.0.1:8770 you@<host>` and then `http://localhost:8770`,
or adding that address to the browser's `unsafely-treat-insecure-origin-as-secure`. If you already have
reference audio in `voices/refs/`, just pick a clip over the LAN IP — no recording needed.

| Endpoint | Purpose |
|---|---|
| `POST /api/upload` | raw bytes + `X-Filename`, creates a job (`jobs/<id>/uploads/`) |
| `POST /api/url` | `{url}`, corpus comes from a link: validation and registration only, the fetch happens once at render time |
| `GET  /api/voices` | built-in voices + usable clone references (with duration/characters/rate) |
| `POST /api/jobs/<id>/start` | `{engine,voice,minutes,mode}` or `{engine:f5,ref,ref_text}` |
| `GET  /api/jobs/<id>?from=N` | status + progress + incremental log |
| `GET  /api/jobs/<id>/out.mp4` | finished video, supports Range |
| `DELETE /api/jobs/<id>` | delete job and artifacts |
| `GET  /i18n.js` | the bilingual dictionary shared by both pages (`web/i18n.js`) |

Only one render runs at a time (`RUN_LOCK`), the rest queue — f5 and ffmpeg are both resource hogs.
Each job's state is written to `jobs/<id>/meta.json`: after a restart finished jobs remain viewable and
**in-flight jobs are marked "interrupted" with their config kept**, never silently degraded into an empty
job. The recording page lives at `http://127.0.0.1:8770/record`.

## Pipeline

```
any input ──ingest.py──> source.md ──author.py──> deck.json ──make_deck.py──> pptx
                                                              │
                            make_voice.py (edge-tts per-slide audio + SRT)
                                                              │
                            make_video.py (PDF→PNG→concatenate by speech length→burn subs)──> out.mp4
```

| File | Purpose |
|---|---|
| `pingtan.py` | CLI entry: `run` / `ingest` / `author` / `build` / `asr` / `doctor` |
| `ingest.py` | any input → `source.md` (pdf/docx/pptx/md/html/URL/**video audio**) |
| `transcribe.py` | video/audio → transcript (local faster-whisper, with timeline + SRT) |
| `author.py` | `source.md` → `deck.json` (LLM rewrite / rule-based split) |
| `make_deck.py` | `deck.json` → 16:9 PPT, `notes` become the speaker notes |
| `make_voice.py` | per-slide notes → edge-tts audio + `timing.json` + `subs.srt` |
| `make_video.py` | PPT → PDF → one 1080p PNG per slide → segments by speech length → burn subs → mp4 |
| `jobmeta.py` | the shared `jobs/<name>/meta.json` contract: stage table, job id, atomic read/write |
| `studio_server.py` | web pipeline: upload/voice/render/review, job and progress management |
| `voice_api.py` | voice-prep endpoints (record/diagnose/cut/audition/accept), one implementation shared by studio and the recorder |
| `recorder_server.py` | standalone entry when you only want the recording page (all rendering logic comes from `voice_api.py`) |
| `i18n.py` | server-side message localization for the bilingual UI (stage keys, English error text) |

## The two switches that matter

**`--mode`: who writes the script**

| Mode | What it does |
|---|---|
| `script` | pure rules: split material into pages by section, use the original wording as narration. No network, no model, always available |
| `llm` | have an LLM rewrite it in a lecturer's voice (a real script; the quality gap is large) |
| `auto` (default) | use `llm` when available; fall back to `script` if the LLM writes too little |

LLM backends are probed in order, configured by environment variables:

```bash
# OpenAI-compatible (DeepSeek / Moonshot / local vLLM / ollama's /v1 all work)
export OPENAI_API_KEY=sk-xxx
export OPENAI_BASE_URL=https://api.deepseek.com/v1
export PINGTAN_MODEL=deepseek-chat

# or a local ollama (pull a chat model first)
export PINGTAN_OLLAMA_MODEL=qwen3:8b

# neither? export the prompt and feed it to Hermes / any model yourself
.venv/bin/python pingtan.py author -d jobs/my-episode/day --dry-run   # → deck.json.prompt.md
```

**`--asr-model`: how big a model transcribes the video**

`tiny` (75MB, meeting-notes quality) < `small` (480MB, default) < `medium` (1.5GB, clearly better on Chinese).
CPU int8 runs small at ≈13x realtime (a 3-minute video in about 15 seconds); medium is about 4x.

> **Always skim the ASR transcript yourself**: small makes homophone errors on real speech
> (「环节→缓解」「握压→卧压」), and those typos end up in both the PPT and the narration.
> Switch to `medium` or edit `source.md` by hand before delivering anything.

## Using my own voice (voice cloning)

The default voice is a Microsoft one — you can hear the broadcast tone. To use your own, record a
reference clip first.

### Recording service (recommended, record in the browser)

```bash
.venv/bin/python recorder_server.py        # listens on 127.0.0.1:8765 only
```

**The microphone is on the machine that opened the page**, not the server: the browser captures through
`getUserMedia` and POSTs the bytes, the server never touches audio hardware. So a machine with no capture
device (DGX Spark for example, HDMI output only) must record from somewhere else.

### Recording on another machine (MacBook / phone)

The catch: browsers only treat `localhost` as a secure context, and **a LAN IP over http is refused
outright for the microphone** (no prompt). The easy fix is not a certificate but an SSH tunnel — making
the remote browser believe it is on localhost:

```bash
# run on the MacBook, keep this terminal open
ssh -N -L 8765:127.0.0.1:8765 you@<your-lan-ip>

# then open in the MacBook browser (localhost, not the IP)
open http://localhost:8765
```

Zero certificates, zero warnings, the Mac microphone works normally.

Alternatives if you do not want a terminal:

| Option | How |
|---|---|
| Chrome flag | add `http://<your-lan-ip>:8765` under `chrome://flags/#unsafely-treat-insecure-origin-as-secure`, restart, direct access then gets the mic (that browser only) |
| Phone / system recorder | record, copy the file over, use the page's "already have a recording? upload it" or run `voice_sample.py`, no browser permission needed |

The page shows: the reading script (read along), a timer, a level meter, record/stop/rerecord, and
"upload an existing recording". Stop and the server returns the diagnosis immediately (duration/loudness/
true peak/SNR/speaking rate + specific advice); "cut into clone references" runs local ASR and produces
2–3 candidate clips, each auditionable.

### Audition before you commit

Clicking "render with this clip" does not save it yet — it **first synthesizes an audition** so you can judge:

1. The server calls f5 with the chosen clip as reference and reads a text **completely different from the
   reading script** (numbers, clause breaks — exactly where voices swallow sounds)
2. The page shows two players side by side: "original reference" / "synthesized", plus audition duration,
   synthesis time, engine and reference filename
3. Happy with it? click "✅ sounds right" → writes `voices/CHOICE.json` (with `accepted_at` and the audition
   path) and prints the render command. Not convincing? click "❌ not it" → panel collapses back to the
   candidates so you can pick another or rerecord

The same reference plus the same audition text is synthesized once (cached by hash under `voices/samples/`),
so reopening it takes 0 seconds.

Measured: a 95-character audition text → 20.26s of audio, 28.4s the first time, 0.0s on a cache hit;
feeding the result back through ASR recovered `这月的转化率是12.8% 比上个月提高了三个百分点`, so numbers
and clause breaks survive.

Recordings stay **on this machine** under `voices/takes/`. The service adds no auth and no TLS and listens
on 127.0.0.1 by default — reach it from another machine through an SSH tunnel, never expose 8765 publicly.

### The command-line equivalent

```bash
# 1. read voices/朗读稿.md into a 30–60s recording (a phone is fine), save as voices/me-original.m4a
# 2. diagnose + normalize: measures duration/loudness/SNR/clipping and tells you to rerecord if it fails
.venv/bin/python voice_sample.py voices/me-original.m4a --ref-text voices/ref.txt

# 3. cut into the 8–12s references a cloning model needs (transcript attached automatically)
.venv/bin/python ref_cutter.py voices/me.wav --script voices/ref.txt
#    → voices/refs/clip01.wav + clip01.txt ... and it tells you which clip to use

# 4. render with the cloned voice
.venv/bin/python pingtan.py run material.pdf --minutes 3 \
    --engine f5 --ref voices/refs/clip01.wav --ref-text-file voices/refs/clip01.txt
```

> **Do not skip step 3.** Measured: feeding 35 seconds of audio with 158 characters of full text made the
> model estimate duration at the wrong rate — the video read 56 characters in 3 seconds and ASR could not
> recover it at all. With an automatically cut 9.7s clip the same text was recovered word for word, pitch
> 130.6Hz against the reference's 132.2Hz, spectral envelope similarity 0.995
> (a female-voice control gave 242Hz / 0.651).

The three engines (`--engine`):

| Engine | What it is | What it needs |
|---|---|---|
| `edge` (default) | built-in voices, free, instant | nothing |
| `f5` | local F5-TTS zero-shot cloning, runs in `.venv-tts` | 30s of reference audio + its text; model downloads on first use |
| `http` | remote cloning service speaking GPT-SoVITS `api_v2` | `--tts-url http://127.0.0.1:9880` + your voice loaded server-side |

Related files: `recorder_server.py` (HTTP service), `web/recorder.html` (page), `voice_sample.py`
(diagnosis), `ref_cutter.py` (cutting), `voices/朗读稿.md` (reading script).

**Installing `f5`** (its own venv, keeps the main environment clean):

```bash
uv venv .venv-tts --python 3.11
uv pip install --python .venv-tts/bin/python f5-tts
```

**`http` with GPT-SoVITS** (the most common cloning setup in China, closer after fine-tuning):

```bash
# on the GPT-SoVITS side: python api_v2.py -a 127.0.0.1 -p 9880 -c GPT_SoVITS/configs/tts_infer.yaml
.venv/bin/python pingtan.py run material.pdf --engine http \
    --tts-url http://127.0.0.1:9880 --ref voices/me.wav --ref-text-file voices/ref.txt
```

Hard requirements for reference audio (`voice_sample.py` checks each one):

| Item | Target | Why |
|---|---|---|
| Total length | 30–60s | enough for `ref_cutter.py` to cut 2–3 candidates |
| Per clip | 8–12s | zero-shot cloning only accepts this much; longer gets truncated and wrecks the rate |
| SNR | > 18 dB | noise gets cloned too, the whole video hisses |
| Peak | < -1 dBTP | clipping becomes permanent distortion |
| Loudness | normalize to -20 LUFS | too quiet and the model amplifies the noise floor |
| Content | matches `ref.txt` exactly | mismatches cause dropped and garbled words |

**Check whether it actually sounds like you** (half the judgement without ears): transcribe the cloned
audio and compare with the source text.

```bash
.venv/bin/python transcribe.py jobs/my-episode/day/build/audio/slide-02-f5-clip01.wav --outdir /tmp/chk
cat /tmp/chk/transcript.txt      # compare with that slide's notes: muddy/dropped words = bad reference
```

> **Compliance**: cloning your own voice is fine; do not clone a colleague, a lecturer, or any third-party
> recording. If your company explicitly requires "the presenter on camera", synthesized speech is still a
> stand-in — the safe route is to use the finished video as a teleprompter and record yourself once.

## URL input (CLI works, web entry exists for single links)

`ingest.py` takes URLs directly now: document links reuse the existing parsers, ordinary pages are
extracted with `trafilatura`, video sites go through `yt-dlp` (manual subtitles > auto subtitles > ASR).

```bash
uv run python ingest.py https://arxiv.org/abs/1706.03762 -o source.md     # paper: 29.8k characters
uv run python ingest.py 1706.03762 -o source.md                           # same, bare arXiv id
uv run python ingest.py "https://www.bilibili.com/video/BV17A411C7Nt"      # no subs → ASR 1.9k characters
uv run python fetch_url.py https://example.com/article -o art.md           # extract the body only
```

**arXiv links resolve to the paper, not to the abstract page.** `abs/`, `pdf/`, bare ids and ar5iv links
all map to the PDF (or ar5iv HTML when the paper is equation-dense), the title / authors / id come from
`export.arxiv.org/api`, the arXiv attribution banner is dropped and the bibliography is cut — so the
narration quotes the paper instead of the submission history. A paper that is mostly English is authored
in English with an `en-US-*` voice; Chinese material keeps `zh-CN-YunxiNeural`. The closing page is a
homework page only when the material has three real section names to hand out, otherwise it is a recap —
it never invents tasks.

Safe by default: http/https only, internal/loopback/link-local addresses rejected (including the cloud
metadata endpoint `169.254.169.254`), **every 302 is re-validated**; 2GB per file / 120s cap. Internal
sites go on the allowlist:

```bash
PINGTAN_URL_ALLOW=wiki.corp.local,198.51.100.50 uv run python ingest.py http://wiki.corp.local/page
```

**YouTube needs cookies**: `Sign in to confirm you're not a bot`. Drop the exported cookies.txt into
`cookies/youtube.txt` (gitignored). Bilibili works anonymously, but subtitles are usually unavailable —
it falls back to audio ASR.

Measured numbers and the arXiv specifics live in [`docs/url-and-arxiv.md`](docs/url-and-arxiv.md)
(the open gaps are multi-URL batch import and download percentages); pitfalls are in
[`docs/pitfalls.md`](docs/pitfalls.md).

## Common flags

```bash
--minutes 5                    # target length (drives page count and narration size)
--voice zh-CN-YunxiNeural      # male; female zh-CN-XiaoxiaoNeural; newsreader zh-CN-YunyangNeural
--rate=-4%                     # speed (mind the equals sign, argparse reads "-4%" as a flag)
--no-subs                      # do not burn in subtitles
--skip-voice                   # re-lay-out only, reuse existing audio
--pip my-photo.png             # corner inset (see the risk notes)
-d jobs/my-episode/day         # work directory, defaults to jobs/<today>/day
.venv/bin/python pingtan.py doctor    # environment self-check
```

## Directory layout

```
jobs/2026-12-03/          # one directory per job, CLI and web alike
  meta.json               # status/progress/config/result — what the web page lists
  day/                    # pipeline output; `-d <dir>` puts this wherever you point it
    source.md             # ingest output (normalized text)
    deck.json             # author output (editable; rebuild after editing)
    deck.pptx
    build/                # audio/ timing.json subs.srt asr/ video/
    out.mp4
```

`-d <dir>` outside `jobs/` writes no `meta.json`, so such a run stays local and never shows up in the
page. See `docs/artifacts.md` for the full tree and the `meta.json` contract.

## deck.json structure

```json
{"title":"Day 3 xxx","subtitle":"subtitle","footer":"footer",
 "slides":[
   {"type":"cover","subtitle":"multi-line subtitle\npresenter: xxx"},
   {"type":"section","kicker":"PART 01","title":"1. xxx","notes":"narration"},
   {"type":"bullets","kicker":"PART 01","title":"title","bullets":["point",{"text":"sub-point","level":1}],"notes":"narration"},
   {"type":"statement","big":"\"one-line takeaway\"","sub":"one more line","notes":"narration"}
 ]}
```

**Each slide's `notes` is the narration** (the single source of truth; never keep a parallel file).
Slides without notes stay silent for 1.2 seconds.

## Controlling length

Chinese TTS runs about 4.6 characters per second (`--rate=-4%`).

| Target | Narration characters | Slides |
|---|---|---|
| 3 minutes | ~800 | 5–7 |
| 5 minutes | ~1350 | 7–9 |
| 8 minutes | ~2200 | 10–12 |

When the material is too short `author.py` warns that it cannot fill X minutes — do not expect it to
invent content.

## Risk notes

- **Subtitle timing is estimated from character counts**, not force-aligned; slow sentences drift a
  little ahead.
- **Titles in `script` mode are derived from the split**: when the material has no section headings
  (a raw ASR transcript, typically), the title is the first sentence and can look random. Use `llm` mode
  for a presentable script, or add `## Section title` lines to `source.md` yourself.
- **`--pip` with a still photo looks fake instantly** (people blink). Screen-share style videos simply do
  not have a presenter.
- **If your company requires "the presenter on camera", a synthesized video is a stand-in.** The safe
  usage is to use `out.mp4` as a teleprompter and layout reference and record yourself once (10 minutes),
  or deliver the synthesized version having actually reviewed the content.

## License

Apache-2.0 — see [LICENSE](LICENSE). Third-party dependencies keep their own terms, and so does anything
you generate: `voices/` and `jobs/` are yours (and gitignored), and only a voice you own may be cloned.
