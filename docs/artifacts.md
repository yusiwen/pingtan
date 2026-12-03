# Workspace layout and artifacts

One job workspace, `jobs/`, written by **both** the CLI and the web service, plus `voices/` for shared
voice assets. `samples/` holds the sample corpus the docs and the verification gate point at — inputs and
a reference `deck.json` only, never a workspace.

## jobs/ — one directory per job (CLI and web alike)

`slidecast.py run` defaults to `jobs/<today>/day/`; the service creates `jobs/<12 hex>/day/`. Both write
the same `meta.json` (contract in `jobmeta.py`), which is what makes a terminal run show up in the web
sidebar with live progress and be rerunnable/deletable there. `-d <dir>` still points the pipeline at any
directory: such a run writes no `meta.json` and stays out of the page.

```
jobs/<name>/            # <name> = 12 hex chars (web) or a readable slug like 2026-12-03 (CLI)
  meta.json             # id/kind/status/stage/progress/config/result; the CLI advances it while running
  uploads/<original>    # web only: the raw bytes you uploaded (streamed to disk, 2GB max)
  day/                  # pipeline output (below); `meta.day` says where, "." when there is no subdir
    materials/          # raw material you drop in (pdf/docx/pptx/md/txt/video/audio)
    source.md           # ingest.py output: normalized text, video corpora carry [mm:ss] prefixes
    material.txt        # legacy name of the extract.py entry point (equivalent to source.md)
    deck.json           # author.py output: page structure + per-page notes (notes ARE the narration)
    deck.json.prompt.md # full prompt handed to the model under --mode llm, for debugging
    deck.pptx           # make_deck.py output: editable by hand, just rebuild afterwards
    build/
      audio/slide-NN.mp3 # make_voice.py: one audio file per slide
      timing.json        # make_voice.py: per-slide duration (cumulative seconds), drives frame hold time
      subs.srt           # make_voice.py: subtitles (timeline apportioned by character count)
      asr/               # transcribe.py intermediates
      pdf/               # make_video.py: deck.pdf produced by soffice
      png/               # make_video.py: 1920x1080 per-slide images from pdftoppm -r 144
      video/             # make_video.py: per-slide mp4 segments + concat.txt
    frames/              # make_video.py: png frames for spot checks
    out.mp4              # finished video (1920x1080 h264 + aac)
```

`meta.json` fields:

| Field | Meaning |
|---|---|
| `id` | 12 hex chars. Routes only accept this shape (`/api/jobs/<id>/<file>`), so a readable directory name never reaches the file server as a path |
| `kind` | `cli` (`slidecast.py run`) or `web` (upload / URL import) |
| `status` | `uploaded` / `queued` / `running` / `done` / `failed` / `canceled`; `interrupted` exists only after a service restart |
| `stage`, `progress` | Chinese stage label + percent; both sides advance them from `jobmeta.STAGE_RULES`, so a CLI run's bar is real, not a 0→100 jump |
| `config` | render settings (`engine`, `voice`/`ref`, `minutes`, `mode`, …) reused verbatim for a one-click rerun |
| `inputs` | CLI only: absolute input paths, so the page can rerun a run started in a terminal |
| `result` | `{duration, size_mb}` from ffprobe once `out.mp4` exists |
| `day` | pipeline directory relative to the job directory (`.` or `day`) |

How the service treats that shared directory: `recover()` at startup, `scan_new_jobs()` on each
`/api/jobs` poll (throttled to 1.5s) to adopt a CLI run started after boot, and `refresh_from_meta()` to
mirror a CLI run's progress while it renders. Deleting such a job from the page removes its directory —
that is the intended semantics, the same as deleting a web job.

Writer/reader map for the pipeline artifacts:

| Artifact | Written by | Read by |
|---|---|---|
| `source.md` | `ingest.py` | `author.py` |
| `deck.json` | `author.py` (or by hand) | `make_deck.py` |
| `deck.pptx` | `make_deck.py` | `make_voice.py` / `make_video.py` |
| `build/audio/*.mp3`, `timing.json`, `subs.srt` | `make_voice.py` | `make_video.py` |
| `build/pdf`, `build/png`, `build/video`, `frames/` | `make_video.py` | itself |
| `out.mp4` | `make_video.py` | humans |
| `meta.json` | `slidecast.py` (CLI) / `studio_server.py` (service) | both, and the sidebar |

`samples/` is the only sample under version control, with exactly two files: `deck.json` (a complete,
hand-checked deck) and `text-课程文案.md` (its source corpus). Use the corpus as an input
(`slidecast.py run samples/text-课程文案.md`); the output lands in `jobs/` like any other run.

## voices/ — voice assets (shared by CLI and web)

```
voices/
  ref.txt              # reading script (158 characters) to read while recording
  朗读稿.md             # same text in a human-friendly layout (with line breaks)
  me.wav               # normalized full recording (24k mono pcm16)
  takes/take-<ts>.<ext># every raw recording uploaded
  refs/clipNN.wav|.txt # cut 8-12s clone references + their verbatim text
  samples/             # synthesized auditions from /api/preview (cached by sha1)
  CHOICE.json          # acceptance result: {"ref": ..., "ref_text": ..., "accepted_at": ...}
```

`--ref` / `--ref-text-file` are exactly the pair copied out of `CHOICE.json`.

### Hard requirements for reference audio (`voice_sample.py` checks each)

| Item | Requirement | Consequence when missed |
|---|---|---|
| Original recording | 25–35 seconds | too short to cut clips; too long makes the model misjudge the rate |
| After cutting | 8–12 seconds | over 12s produces garbled output at 17 characters/second |
| SNR | > 18 dB | the noise floor gets cloned into the synthesized voice |
| True peak | < −1 dBTP | clipping is not repairable |
| Loudness | −20 LUFS | output level drifts |
| Text | **verbatim match** with the audio | mismatch makes the voice drift |

## .gitignore red lines (never relax these)

```
/samples/**/build/   # only the two sample files are tracked; anything rendered there is not
/samples/**/out.mp4
/samples/**/frames/
/samples/**/*.pptx
/jobs/               # every run, including CLI ones, may contain internal material
voices/*.wav|mp3|m4a|amr|flac
voices/takes/ refs/ samples/ CHOICE.json me.wav me-original.*
cookies/             # used by URL fetching
```
