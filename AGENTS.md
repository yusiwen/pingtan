# AGENTS.md

This file contains **rules only**. Facts, numbers, designs and historical findings live in `docs/` and
`README.md` — use the table below to find them. Do not copy facts back into this file: a measured table
explaining "why" goes stale with the code, a rule does not.

## Where to look

| You want to know | Go to |
|---|---|
| What it does, full invocation, available flags, how to control length | `README.md` §Pipeline §The two switches that matter §Common flags §Controlling length |
| Install, system dependencies (soffice/poppler/ffmpeg/CJK fonts) | `README.md` §Install |
| Directory layout, which artifact is written/read by whom, hard requirements for reference audio | `docs/artifacts.md` |
| Web service routes, job state machine, concurrency and restart recovery, `meta.json` fields | `docs/studio-api.md` |
| URL corpus / arXiv support status, measured data, four-phase plan and acceptance criteria | `docs/url-and-arxiv.md` |
| Pitfalls already hit (flags / ffmpeg / pptx / ASR / HTTP / jsdom) | `docs/pitfalls.md` |
| `deck.json` structure and per-slide fields | `README.md` §deck.json structure |
| Dependencies and pinned versions | `pyproject.toml`, `uv.lock` |
| Honesty boundaries for delivery to others | `README.md` §Risk notes + this file's "Red lines" |

The code is the truth: when behaviour is in question read `ingest.py` / `author.py` / `make_deck.py` /
`make_voice.py` / `make_video.py` / `studio_server.py` / `voice_api.py` instead of guessing.

## Environment

- Use uv for all dependencies: `uv sync` to install, `uv run python ...` to run, `uv add <pkg>` to add.
  Never `pip install` into `.venv` and never write a `requirements.txt` (the single source of truth is
  `pyproject.toml` + `uv.lock`).
- The main environment is pinned to Python 3.12; do not change it. `f5-tts` needs 3.11 + CUDA and must
  stay in its own `.venv-tts` — merging it into the main dependencies makes the main environment uninstallable.
- Write temporary files and test artifacts to `$TMPDIR` (scratch), not into the repo, and do not assume
  `/tmp` survives.

## Writing code

- Read the module before changing it and reuse its functions. Do not rewrite `make_video.py`'s ffmpeg
  graph and do not start a second text-extraction path — that graph carries many "these parameters must
  match" constraints and a rewrite almost certainly desynchronizes audio and video.
- Narration text has exactly one source: `notes` in `deck.json`. Never introduce a side-channel narration
  file; edits would diverge.
- Only a genuinely new module gets a new file, and it gets a row in `README.md` §Pipeline; everything else
  goes into an existing module.
- Keep the frontend (`web/*.html`) build-free: plain static HTML/CSS/JS, no CDN, no package manager.
- When the server handles a request, read the body **once** (`/api/upload` streams to disk, never into
  memory) — a second read waits for bytes that never arrive and hangs the connection.

## Verification gate

Pick by blast radius, but **the first two always run**:

1. Syntax: `uv run python -c "import ast;ast.parse(open('<file>').read())"`
2. Self-check: `uv run python slidecast.py doctor`
3. Touching the pipeline: run end to end
   `uv run python slidecast.py run samples/text-课程文案.md -d <tmpdir> --minutes 1 --mode script`,
   then check duration and resolution with `ffprobe`; when the change touches `jobs/` or `meta.json`,
   run once **without `-d`** as well and re-read `jobs/<today>/meta.json` (status/progress/result)
4. Touching the service: `ss -ltn | grep <port>` first, then cover the changed routes with `curl`,
   **including the 400/404 branches**
5. Touching the frontend: load `web/*.html` in jsdom and assert the DOM, or produce a self-contained snapshot

If a check cannot be run or was not run, say "this was not verified" in the handoff. Vagueness is worse
than skipping.

## Red lines

- **Synthesized is not recorded**: every delivery must state that the audio is TTS and the video is
  assembled, never implying the person recorded it. If a company demands "the presenter on camera",
  say plainly that synthetic voice is a stand-in; the safe route is to use the result as a teleprompter
  and record yourself.
- **Only clone the user's own voice.** Refuse requests to clone colleagues, lecturers or any third-party
  recording.
- **Privacy directories never enter git**: recordings and clone artifacts under `voices/`, every run
  under `jobs/` (CLI or web), and anything rendered inside `samples/`, are all excluded. Check
  `git status` before committing; stop if those paths appear.
- **Listen on `127.0.0.1` without a token by default**; binding `0.0.0.0` requires a token (`--token` or
  `SLIDECAST_TOKEN`, auto-generated in `main()`) with every non-loopback source validated — listening
  publicly without one hands the recordings in `voices/` plus arbitrary upload/render endpoints to the
  whole network segment.
- Binding `0.0.0.0` still means **do not expose it to the public internet**: there is no user system, the
  token is the only credential. Prefer an SSH tunnel for day-to-day remote access (source address
  127.0.0.1, token-free); do not add HTTPS — browsers only treat `localhost` as a secure context and a
  certificate does not fix `getUserMedia` being refused.
- Every outbound fetch goes through `fetch_url.fetch_to_file()`; never call `urllib.request.urlopen`
  directly — it follows 302 on its own and bypasses the per-hop SSRF checks (one redirect reaches
  `169.254.169.254`).
- Only process material the user is allowed to use; paper-derived corpora must credit the source
  (title / authors / arXiv ID) on the cover.

## Services and processes

- Kill a service with `kill <pid>`. Do not use `pkill -f "<script>.py --port N"` — it matches the shell
  running the command itself.
- `ss -ltn | grep <port>` before starting to confirm the old instance is gone; after changing code you
  must restart before verifying, and "the new instance started" in a log is not verification.
- Start long-running services as persistent background processes, not inside a session that will clean
  them up.

## Commits

- Commit messages are **English**, stating what changed and why; one commit, one concern.
- No debug leftovers: temporary scripts, test jobs and throwaway `jobs/<name>` runs are either
  deleted or confirmed to be gitignored.
- Never commit secrets, cookies or tokens; never force push.

## Documentation upkeep

- New facts / measured data go into the matching `docs/` file with the conditions they were measured
  under (version, environment).
- New "must do / must not do" rules go into this file, one rule per line, falsifiable by a diff, each
  with a short reason.
- **Docs, this file, code comments and docstrings are written in English.** CLI output stays Chinese —
  it is what `STAGE_RULES` matches and it is the tool's native voice. `notes`/narration and prompts stay
  Chinese too.
- **Every user-visible web string exists in both languages.** Add the key to `web/i18n.js` (zh + en) and
  keep `i18n.STAGE_LABELS` / error text in sync; a string that only lives in one dictionary shows up as a
  raw key in the other language. Server messages go through `_err`/`v_err` so `X-Lang` localizes them.
- A fact may exist in exactly one place: link to that section instead of copying it. This file should
  split past ~120 lines — move paragraph-sized facts into `docs/` and keep only rules and pointers.
