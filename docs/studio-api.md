# Web service endpoints and state machine

Two processes share one set of voice endpoints:

| Process | Port | Purpose |
|---|---|---|
| `studio_server.py` | 8770 | full pipeline: upload → voice/record → render → review |
| `recorder_server.py` | 8765 | standalone entry when you only want the recording page |

Both listen on `127.0.0.1` only and carry no authentication by default, so **never expose them publicly**.
For remote access use an SSH tunnel (`ssh -N -L 8770:127.0.0.1:8770 user@host`, then open
`http://localhost:8770`). Binding `0.0.0.0` is supported but requires a token — see "Auth" below.

## studio_server.py routes

Dispatch order: `VoiceAPI` first (`v_get`/`v_post`), then this process's own branches.

### GET

| Path | Returns |
|---|---|
| `/` | `web/studio.html` |
| `/record` | `web/recorder.html` (recording page, for embedding) |
| `/api/voices` | `list_voices()`: built-in edge voices + clone clips |
| `/api/jobs` | `{"jobs": [...]}` job list (log field stripped) |
| `/api/jobs/<id>?from=N` | one job's detail, log starting at line N (for polling) |
| `/api/jobs/<id>/out.mp4` | finished video, supports `Range` (206) for scrubbing |
| `/api/jobs/<id>/deck.pptx` | the PPT |
| `/api/jobs/<id>/build/subs.srt` | subtitles |
| `/api/jobs/<id>/source.md` | extracted text |
| `/api/jobs/<id>/deck.json` | page structure |

### POST

| Path | Body | Notes |
|---|---|---|
| `/api/upload` | multipart or **raw bytes** | streamed to disk, **never into memory**; filename from the multipart filename or an `X-Filename` header (URL-encoded); extension allowlist `UPLOAD_EXT`; cap `MAX_UPLOAD = 2GB` |
| `/api/url` | `{"url": "https://..."}` | corpus from a link: validation only (scheme / internal address / DNS) plus registration, **no download**; returns an `uploaded` job. The pipeline fetches once at render time and hits the `day/url/<sha1>/` cache |
| `/api/jobs/<id>/start` | JSON config | submit a render; **empty body / invalid JSON / engine outside edge\|f5\|http are all 400** |
| `/api/jobs/<id>/stop` | empty | kill the child process, status becomes `canceled` |

### DELETE

| Path | Notes |
|---|---|
| `/api/jobs/<id>` | stop first, then delete the whole directory |

### start config fields

```json
{"engine": "edge|f5|http", "voice": "zh-CN-YunxiNeural",
 "ref": "voices/refs/clip01.wav", "ref_text": "voices/refs/clip01.txt",
 "minutes": 3, "mode": "script|llm|auto", "asr_model": "small"}
```

`ref` must be a repository-relative path (resolved and verified to stay under `HERE`) so a start request
cannot be used to read arbitrary files.

URL jobs have no uploaded file: `Job.src` is the URL itself and the worker passes it to
`slidecast.py run` (`ingest.one()` understands the http prefix). `meta.json` records `src` as well, so a
restart recovers these jobs too.

## Language (`X-Lang`)

Both pages are bilingual (Chinese/English, toggled in the UI, remembered in `localStorage`, first visit
follows the browser). Anything the server puts in front of a user is localized on request:

| Mechanism | Where |
|---|---|
| `X-Lang: en` header (or `?lang=en`) | read by `_lang()` in `studio_server.py` and `v_lang()` in `voice_api.py` |
| `{"error": ..., "error_zh": ...}` | `_err` / `v_err` return the localized message plus the original when English is requested; unknown messages fall through untranslated (`i18n.to_en`) |
| `stage` + `stage_key` | jobs carry both: `stage` is the Chinese log-derived text, `stage_key` is the stable key the UI maps to a label (`i18n.STAGE_LABELS`, reverse lookup also covers old `meta.json`) |
| `label_zh` / `label_en` | every entry from `/api/voices` |
| `warnings` / `warnings_en` | the recording diagnosis returns both lists |

CLI output stays Chinese: `STAGE_RULES` matches those exact strings, and the CLI is the tool's native
voice. The dictionary lives in `web/i18n.js` (UI copy) and `i18n.py` (server messages, stage labels).

## Auth (only active when bound to a non-loopback address)

With `--host 0.0.0.0` a token becomes mandatory (`--token` / `SLIDECAST_TOKEN`; when neither is supplied,
`secrets.token_urlsafe(12)` generates one on the spot and prints it). Check order:

1. `TOKEN` is empty (bound to `127.0.0.1`) → allow
2. Client address is loopback (includes SSH tunnels, whose source is 127.0.0.1) → allow
3. `?t=<token>` → allow and set `Set-Cookie: sc_token=...; HttpOnly; SameSite=Lax; Max-Age=604800`
4. Header `X-Token: <token>` → allow
5. Otherwise → 401; the error message stays Chinese because users read it

`_gate()` runs on the first line of `do_GET` / `do_POST`, before the body is read, so a 401 never has to
consume the request body. The page's fetch calls, `<video>` elements and download links are same-origin,
so the cookie rides along and the frontend needs no changes.

## State machine

```
uploaded ──start──> queued ──> running ──> done
   │                  │           │ └────> failed
   │                  │           └──────> canceled  (user pressed stop)
   └──────────────────┴──────────────────> interrupted (in-flight job detected at restart)
```

- Status values: `uploaded | queued | running | done | failed | canceled | interrupted`
- `RUN_LOCK` is a **global single slot**: f5 and ffmpeg both saturate CPU/GPU and concurrency only makes
  them fight, so every other job queues
- `jobmeta.STAGE_RULES` maps child-process stdout (`== 1/4 …`, `TTS done`, `拍摄完成`, `[URL]`,
  `→ source.md`) onto progress percentages; the CLI uses the same table to write its own meta
- Every key transition calls `save_meta(job)`, so killing the process loses no state

## Restart recovery (`recover()`)

At startup it scans `jobs/*/meta.json`:

| Status in meta | Recovered as |
|---|---|
| `running` / `queued` | `interrupted`, stage "上次中断", error "服务重启打断了这次渲染，用同样配置重跑即可" |
| `done` | `done`, progress 100 |
| `failed` | `failed`, original stage kept |
| no config | `uploaded` (awaiting configuration) |

Those stage/error strings are user-visible and intentionally Chinese. Because `config` is preserved
intact, the page can offer a one-click rerun with identical settings.

## CLI jobs on the same page (`kind`)

`slidecast.py run` writes the same `jobs/<name>/meta.json`, so a terminal run is a first-class job:

| Step | Where |
|---|---|
| `kind: "cli"`, `inputs: [absolute paths]` | written by `slidecast.py`; lets the page rerun a terminal run |
| discovery of a run started **after** boot | `scan_new_jobs()`, throttled to 1.5s, called from `/api/jobs`; disappearing directories are dropped |
| live progress of a run this process did not spawn | `refresh_from_meta()` reads `meta.json` on every poll |
| rerun / delete from the page | identical to a web job; `worker()` passes `job.inputs` when present |
| rerun of an imported legacy directory with no inputs | **400** "这个任务没有可用的输入文件或链接，无法重跑" |

## meta.json fields

```json
{"id": "12 hex chars", "kind": "cli|web", "filename": "original name", "created": "unix seconds",
 "status": "done", "stage": "完成", "progress": 100,
 "config": {...}, "result": {"duration": 135.9, "size_mb": 3.5}, "error": "",
 "src": "path or URL", "inputs": ["absolute paths"], "day": "day|."}
```

Written atomically (`jobmeta.write_meta`: temp file + `os.replace`) and **merged** into the existing
file, because the CLI and the service both write it for the same job — an overwrite would drop
`inputs`/`kind`. `day` says where the pipeline wrote, relative to the job directory.

## VoiceAPI (voice_api.py) — shared by both processes

`v_get` / `v_post` return `True` when they handled the request and the host stops dispatching. **The host
must read the body itself**, exactly once (`/api/upload` excepted; it streams).

| Method | Path | Notes |
|---|---|---|
| GET | `/api/script` | the reading script (`voices/ref.txt`) |
| GET | `/api/state` | current recording state: take name, diagnosis, clip list, accepted or not |
| GET | `/api/clip/<name>` | a reference clip (Range supported) |
| GET | `/api/sample/<name>` | a synthesized audition |
| GET | `/api/take/<name>` | playback of the raw recording |
| POST | `/api/record` | upload recording bytes → diagnosis + normalization → `voices/me.wav` + `takes/` |
| POST | `/api/split` | cut into 8–12s candidates (`ref_cutter.py`, pure ffmpeg hard cuts, no synthesis) |
| POST | `/api/preview` | synthesize the fixed audition text (`SAMPLE_TEXT`, 95 characters) with the chosen clip, cached by sha1 |
| POST | `/api/choose` | which clip is selected |
| POST | `/api/accept` | acceptance → writes `CHOICE.json` (with `accepted_at`) |

Every path parameter is guarded against directory traversal (`..` is always 400).
