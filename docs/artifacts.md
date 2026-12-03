# Workspace layout and artifacts

Three separate workspaces, do not mix them: `days/` for the CLI, `jobs/` for the web service,
`voices/` for shared voice assets.

## days/ — CLI workspace, one episode per day

Default directory `days/<today>` (`slidecast.py:resolve_day()`), overridable with `-d`; relative paths
resolve against the repository root.

```
days/2026-12-03/
  materials/          # raw material you drop in (pdf/docx/pptx/md/txt/video/audio)
  source.md           # ingest.py output: normalized plain text, video corpora carry [mm:ss] prefixes
  material.txt        # legacy name of the extract.py entry point (equivalent to source.md)
  deck.json           # author.py output: page structure + per-page notes (notes ARE the narration, sole source)
  deck.json.prompt.md # full prompt handed to the model under --mode llm, for debugging
  deck.pptx           # make_deck.py output: editable by hand, just rebuild afterwards
  build/
    audio/slide-NN.mp3   # make_voice.py: one audio file per slide
    timing.json          # make_voice.py: per-slide duration (cumulative seconds), drives frame hold time
    subs.srt             # make_voice.py: subtitles (timeline apportioned by character count)
    asr/                 # transcribe.py intermediates
    pdf/                 # make_video.py: deck.pdf produced by soffice
    png/                 # make_video.py: 1920x1080 per-slide images from pdftoppm -r 144
    video/               # make_video.py: per-slide mp4 segments + concat.txt
  frames/              # make_video.py: png frames for spot checks
  out.mp4              # finished video (1920x1080 h264 + aac)
```

Writer/reader map:

| Artifact | Written by | Read by |
|---|---|---|
| `source.md` | `ingest.py` | `author.py` |
| `deck.json` | `author.py` (or by hand) | `make_deck.py` |
| `deck.pptx` | `make_deck.py` | `make_voice.py` / `make_video.py` |
| `build/audio/*.mp3`, `timing.json`, `subs.srt` | `make_voice.py` | `make_video.py` |
| `build/pdf`, `build/png`, `build/video`, `frames/` | `make_video.py` | itself |
| `out.mp4` | `make_video.py` | humans |

`days/demo/` is the only sample under version control, with exactly two files: `deck.json` and
`text-课程文案.md`.

## jobs/ — web service workspace, one directory per job

```
jobs/<12 hex chars>/
  meta.json           # status/progress/config/result; restart recovery reads this
  uploads/<original name>   # the raw bytes you uploaded (streamed to disk, 2GB max)
  day/                # identical in structure to days/<date>, written by slidecast.py run -d
```

Job directories are managed by `studio_server.py`: created on upload, deleted wholesale by
`DELETE /api/jobs/<id>`. All of `jobs/` is gitignored.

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
/days/**             # except the two files in days/demo
/jobs/
voices/*.wav|mp3|m4a|amr|flac
voices/takes/ refs/ samples/ CHOICE.json me.wav me-original.*
days/*/materials/    # may be internal company material
cookies/             # used by URL fetching
```
