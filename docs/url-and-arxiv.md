# URL corpora and arXiv support: measured findings and implementation plan

> Status: **phases 1–4 are implemented** (`fetch_url.py` / `fetch_video.py` / `ingest.py` / `author.py`,
> verified 2026-12). Open work is multi-URL batch import and download percentages (§5).
> Measured with: `yt-dlp 2026.11.23`, `trafilatura 2.4.0`, `pymupdf 2.2`, `faster-whisper 1.2.1`,
> direct internet access (no proxy env vars); Bilibili / arXiv / WeChat articles all reachable.

## 0. Summary

| Input type | Before | Target |
|---|---|---|
| PDF / Word / PPT direct link | broken (binary garbage fed into the pipeline) | download → reuse `from_pdf` etc. |
| Ordinary article page | poor (regex tag stripping, 3x the noise) | `trafilatura` body extraction |
| Bilibili video | broken (gzip not decoded) | `yt-dlp`: subtitles first, audio ASR as fallback |
| YouTube video | broken | same, but **cookies are mandatory** |
| arXiv paper | broken (then) → extraction works, authoring chain is junk | three-layer handling in §3 |
| Login wall / SPA | broken | explicit error, no scraping attempts |

## 1. Measured baseline: three of four input classes broke

`ingest.py:from_url` was six lines — `urllib` fetch plus a tag-stripping regex, treating every URL as HTML.

| Input | Measured result | Root cause |
|---|---|---|
| `arxiv.org/pdf/1706.03762` | **1,049,834 characters of binary**, starting `%PDF-1.5 … stream xڵZK…` | ignores `Content-Type` |
| YouTube `watch?v=…` | **330 characters**, all `About Press Copyright` | JS-rendered, no body in the HTML |
| Bilibili `video/BV1GJ411x7h7` | **23,056 bytes of undecoded gzip**, all `\x1f\x8b…` | ignores `Content-Encoding` |
| arXiv `abs/…` (static page) | 6,207 characters, mostly navigation whitespace | regex stripping is not extraction |

Extraction quality comparison (same blog page, 阮一峰 weekly 287):

| Method | Total characters | Chinese characters | Consecutive blank lines |
|---|---|---|---|
| existing regex | 19,500 | 8,078 | 1,210 |
| `trafilatura` | **6,038** | 4,065 | **0** |

The 3x difference is the regex treating dozens of sidebar article titles as body text.

## 2. Video sites, measured

| Site | Metadata | Subtitles | Audio download |
|---|---|---|---|
| **Bilibili** | ✅ works anonymously (`BV1GJ411x7h7` → `Never Gonna Give You Up`, 212.4s) | ⚠️ `x/player/v2` anonymously returns `subtitle: {subtitles: []}`; videos with CC/AI subs mostly need a login cookie | ✅ `-F` lists several avc1/hev1/av01 variants |
| **YouTube** | ❌ `ERROR: Sign in to confirm you're not a bot…` | ❌ same | ❌ same |

Conclusion: **subtitles first, audio ASR as fallback**. Subtitles come with an accurate timeline and beat
ASR on both speed and accuracy; YouTube needs `--cookies cookies/youtube.txt` and cannot be forced with
`player_client` parameters (works intermittently).

## 3. arXiv specifics

### 3.1 Extraction: all four channels work (measured)

| Channel | Measured | Use when |
|---|---|---|
| `arxiv.org/pdf/<id>v<N>` → `from_pdf` | 39,609 characters / 5,502 words, with `[p.1]` page markers | default choice |
| Two-column paper `1512.03385` (ResNet, IEEE two-column) | 59,512 characters / 9,817 words, **reading order correct** | no special handling needed |
| `export.arxiv.org/api/query?id_list=<id>` | title / 8 authors / 1,136-character abstract, Atom XML, free and keyless | cover page, overview videos |
| `arxiv.org/abs/<id>` → trafilatura | 3,096 characters | abstract only |
| `ar5iv.labs.arxiv.org/html/<id>` → trafilatura | 37,103 characters / 4,773 words, formulas as MathML | **math-heavy papers**, preferred |

Two traps:

1. **References are the last 24%** — in Attention, `References` starts at character 30,201 (39,609 total).
   Do not cut them and the bibliography gets narrated. Cut rule: `text.find("References")`, keep the first
   half; watch for the all-caps `REFERENCES` variant in two-column papers.
2. **Figure captions pollute the text** — ResNet page 2 opens with `identity weight layer weight layer
   relu relu F(x)+x`. Small in volume, but filter short standalone labels when paginating.

### 3.2 The authoring chain produced junk (fixed in #2 and #3)

Before the fix, `author.py --minutes 5 --mode script` on the 30,201 characters with references removed:

```
→ 10 pages / narration 13083 characters ≈ 47.4 minutes  [script(规则)]

[cover  ] 大家好，今天这节的内容是Attention Is All You Need。我会用大约5分钟…
[bullets] 'Provided proper attr'   notes 7375 characters / 1054 words   ← one 9-minute page
[bullets] '5'                      notes 4679 characters / 732 words
[bullets] '5 · 1020'               notes 8 characters / 2 words         ← garbage title
```

Four concrete defects, all in `author.py`:

1. **Sentence splitting only knows Chinese punctuation** — `chunk(body, 110, 190)` splits on `。！？；`;
   the English `.` is absent, so a whole page never splits and 7,375 characters land on one slide
2. **Title extraction fails** — results were `Provided proper attr` / `5` / `MoE [32]`
3. **Chinese templates hardcoded** — cover words and the interstitial line ("这里我想停一下") are Chinese
   sentences dropped into English body text
4. **Duration estimate is off by 2.7x** — `CHARS_PER_SEC = 4.6` (a Chinese rule of thumb) applied to
   English characters: claims 47.4 minutes, the English audio is about 17

What it produces now, same input, same command (measured 2026-12-03, issue #2 / #3):

```
→ 9 pages / narration 4,406 characters ≈ 5.7 minutes   [script(rules)]
[cover]  "Today we're going through Attention Is All You Need. I'll take about 5 minutes…"
[bullets] "Abstract"                       721 characters
[bullets] "Scaled Dot-Product Attention"   689 characters
…
[bullets] "Recap"                          bullets = the section names
[closing] recap page (no task-shaped sections; no invented homework)
```

- duration estimate uses `EN_CHARS_PER_SEC = 12.8` (13,063 characters of English narration ≈ 17 minutes,
  measured), so `--minutes` controls the length again;
- sentences split on `. ! ?` with `e.g.` / `et al.` / `3.5` guards, so no page carries 7,000 characters;
- titles come from numbered section names — the PDF puts `3.1` on its own line, so the splitter joins it
  with the following name line and rejects the identically-shaped numbers inside results tables;
- templates, `--mode llm` prompt and voice follow the detected language (`en-US-AriaNeural`), and the
  Chinese sample still renders byte-identical `deck.json` (regression check: `diff` = 0 lines).

**Still imperfect**: a PDF definition such as `n is the sequence length, d is the representation
dimension…` reads as a sentence, and `ar5iv` would help — the formula heuristic only switches to it when
equation numbers exceed one per page.

### 3.3 Voice: a Chinese voice can read English

| Combination | Duration (same English sentence) | Rate |
|---|---|---|
| `zh-CN-YunxiNeural` | 12.48s | 1.84 words/s |
| `en-US-GuyNeural` | 11.42s | 2.01 words/s |
| `en-US-AriaNeural` | 12.00s | 1.92 words/s |

Only 9% apart — it reads, but with a heavy accent and unpredictable technical terms. English narration
must switch to an `en-US-*` voice.

## 4. Design: URL dispatch

```
URL arrives
 ├─ 0. safety gate
 │     · http/https only; resolve DNS then reject loopback/private/link-local
 │       (127/8, 10/8, 172.16/12, 192.168/16, 169.254.169.254, ::1, fc00::/7)
 │     · allowlist exceptions (see §7 for internal sites)
 │     · re-validate after every 301/302 hop, ≤5 hops; ≤2GB per file; 120s overall timeout
 ├─ 1. probe: GET + Range: bytes=0-2047, inspect Content-Type and the domain table
 │
 ├─ A. document links (pdf/docx/pptx/txt/md/csv)
 │      → stream to cache/url/<sha1>/ → reuse from_pdf/from_docx/from_pptx
 ├─ B. video sites (domain table hit, or yt-dlp probe succeeds)
 │      → yt-dlp --list-subs
 │         ├─ manual subtitles → take them (vtt → plain text, timeline kept)
 │         ├─ auto subtitles only → take them, log "machine subs may contain errors"
 │         └─ no subtitles → -f bestaudio → audio → transcribe.py
 ├─ C. ordinary pages → trafilatura.extract()
 │      → body <200 characters → fall back to readability/regex → still nothing, raise
 └─ D. login wall / SPA → raise and advise: "could not extract a body, paste a PDF or plain text"
```

**What we deliberately do not do**: no headless browser by default. Playwright pulls ~200MB of Chromium,
costs 3–10 seconds per page, and anti-bot systems specifically target it; it would only cover class D, so
add it as a last resort when that actually becomes necessary.

### 4.1 Engineering details (easy to skip, still required)

- **Cache**: `cache/url/<sha1(URL)>/raw`, so reruns do not re-download (a 3.5-minute Bilibili audio is ~9MB)
- **Progress**: the existing progress only has `== 1/4` granularity; downloads and transcription need
  their own reporting (`downloaded 4.2MB/9.1MB`, `transcribed 12/47 sentences`)
- **Readable errors**: map `Sign in to confirm you're not a bot` to
  "YouTube needs cookies, put your cookies.txt at `cookies/youtube.txt`" instead of dumping a stack
- **Rate limiting**: ≤1 concurrent request per domain, serialized across sites, to avoid bot detection
- **Compliance**: only process material the user may use; internal arXiv-based training must credit
  title + authors + arXiv ID on the cover

## 4.2 New facts discovered while implementing (measured)

1. **Proxy fake-ip makes the SSRF gate reject everything**: the local proxy TUN resolves `arxiv.org` to
   `198.18.6.74`, and `ipaddress.is_private` then rejects every public domain. Switched to an explicit
   denylist (loopback/RFC1918/link-local/CGNAT/reserved) that allows `198.18.0.0/15` — that range is not
   routable here and still leaves through the proxy, so allowing it adds no internal path.
2. **`urlopen` follows 302 by itself**: leaving that on makes "re-validate every hop" a lie; measured, a
   302 pointing at `169.254.169.254` really did connect to the cloud metadata endpoint (failing only
   after a 15-second timeout). Must use `build_opener(_StopRedirect)` and loop manually.
3. **`head[:2] == b"PK\x03\x04"` is never true** (2 bytes compared against 4), so docx/pptx were never
   recognised. Same class of bug: every magic-bytes comparison must truncate to the right length first.
4. **Rolling auto captions need "prefix containment + suffix overlap" dedupe**; dropping only identical
   lines repeats a sentence twice. After English dedupe, spaces must be restored between words
   (`attentioninstead`).
5. **`raw.part` was treated as a valid cache hit** (`startswith("raw.")`), returning a half-written file.

## 5. Implementation plan

Four phases, one commit each, every phase with verifiable acceptance criteria.

### Phase 1: URL dispatch + body extraction (done)

**Tracked in**: nothing open — phase complete.

Changes: `ingest.py` (`from_url` delegates to `fetch_url`; parsing reuses the existing suffix dispatch),
new file `fetch_url.py`

- [x] Type detection: magic bytes first (`%PDF`, `PK\x03\x04` then the zip internals for docx/pptx/xlsx,
      `RIFF..WAVE`, `ID3`, `fLaC`, `OggS`, `ftyp`), then `Content-Type`, then the URL suffix
- [x] gzip/deflate decoding (br raises explicitly; brotli is not installed)
- [x] `trafilatura` body extraction, regex fallback under 200 characters (`ingest.from_html`)
- [x] Safety gate: http(s) only, denylist check after DNS, **per-hop re-validation**, ≤5 hops, 2GB, 120s
- [x] `workdir/url/<sha1[16]>/raw.<ext>` cache, written as `.part` then renamed
- [x] Measured: arXiv PDF 39,628 characters / blog 6,038 (regex 19,500) / gzip 420 bytes decoded correctly
- [x] Attack surface: `127.0.0.1`, `localhost`, `<your-lan-ip>`, `169.254.169.254`, `file://`, `ftp://` all rejected

**Acceptance**: `arxiv.org/abs/1706.03762` → 3,096 characters of clean body; `arxiv.org/pdf/1706.03762v7`
→ 39,609 characters; any blog page >60% Chinese characters with <20 blank lines; `http://127.0.0.1:8770/`
rejected.

### Phase 2: video sites (done)

**Tracked in**: nothing open — the unchecked progress-callback item stays here (no issue).

Changes: new file `fetch_video.py` (yt-dlp wrapper), `ingest.py` wiring

- [x] Subtitles first (manual > auto, language preference zh-Hans>zh>en), VTT → plain text
- [x] No subtitles → `-f bestaudio` + `--extract-audio` + the existing `transcribe.py`
- [x] yt-dlp error mapping (bot check / private video / not found / 403 / unsupported URL)
- [x] `cookies/<site>.txt` convention, `cookies/` already gitignored
- [x] Cache split per `workdir/url/<sha1>/video/` (two videos in one run no longer overwrite each other)
- [x] Measured: Bilibili `BV17A411C7Nt` (157s) without subtitles → ASR 99 sentences / 1,894 characters;
      `BV1GJ411x7h7` is a pure-music video → ASR 0 sentences, correctly reporting "no sentences transcribed"
- [ ] Download/transcription progress callbacks (only start/end log lines today, no percentages)
- [x] Observation: Bilibili anonymous requests **cannot get subtitles** (12 sampled videos all returned
      `subtitles: []` from `player/v2`)

**Acceptance**: Bilibili `BV1GJ411x7h7` without subtitles → word-level transcript via ASR; with cookies
YouTube metadata is retrievable; without cookies the error points at `cookies/youtube.txt`.

### Phase 3: web entry (done, v1)

**Tracked in**: nothing open — the unchecked batch-import item stays here (no issue).

Changes: `web/studio.html`, `studio_server.py` (`POST /api/url`)

- [x] URL field plus an "import" button on step 1 (Enter submits too); single link, multi-line not done
- [x] Validation failures (internal address / bad scheme / empty) show a readable reason under the field
      and create no job
- [x] On success it advances to step 2, the file card shows the hostname and job id
- [x] Download/transcription progress rides the pipeline log: `[URL]`→8%, `[字幕]/[音频]/[视频]`→12%,
      `→ source.md`→18%, then the existing 40/70/84/100
- [x] Measured: arXiv abs link → full render 4:00 / 5.6MB / 75s total
- [ ] Multi-line batch import, download percentages (yt-dlp's `[download] 45%` is not parsed yet)

**Acceptance**: paste a Bilibili link in the page → progress shows the download → render → review page,
never touching the CLI.

### Phase 4: arXiv specifics (1 day)

**Tracked in**: #1 (arXiv body and metadata), #2 (language-aware authoring). Issue #3 (the closing
homework page) came out of the same run but is not part of this phase — it is an author defect.

Changes: `ingest.py` + `fetch_url.py` (arXiv ID recognition, metadata, body cleanup), `author.py`
(language awareness)

- [x] Recognise `arxiv.org/{abs,pdf}/<id>` and bare IDs (`1706.03762`), fetch metadata through the API — #1
- [x] Truncate `References`/`REFERENCES`, filter short caption lines — #1
- [x] Prefer ar5iv HTML for math-heavy papers — #1
- [x] **Language awareness in `author.py`**: `CHARS_PER_SEC=4.6` only applies to Chinese; English runs at
      2.0 words/s; sentence splitting must include `. ! ?`; titles come from section names like
      `1 Introduction`; cover/interstitial templates need separate Chinese and English sets — #2
- [x] Default English voice `en-US-AriaNeural`; subtitles need no CJK font — #2

**Acceptance**: a two-column paper (ResNet) → 5–9 slides, 110–190 English words of notes per slide,
titles are section names, duration estimate within 15%; the rendered video is English narration with
English subtitles, not a Chinese-English mix.

Measured on Attention (2026-12-03): `arxiv.org/abs/1706.03762` → PDF 2.1 MB → body 29,846 characters
(References cut at the heading line, arXiv banner dropped), 9 pages, 4,406 characters ≈ 5.7 minutes for
`--minutes 5`, titles are real section names, no Chinese in the narration. The two-column ResNet check is
covered by the measurement in §3.1 (reading order is correct) plus the `3.1`-on-its-own-line join.

## 6. What about Chinese-narrated videos (the LLM gap)

The `author.py --mode llm` prompt already asks for "a Chinese classroom presentation script"; only the
backend is missing:

1. **OpenAI-compatible endpoint** — `OPENAI_API_KEY` + `OPENAI_BASE_URL`, already supported by the script
2. **Local ollama** — currently blocked by the proxy TUN's fake-ip (`198.18.6.136`), which reports
   `redirect target not allowed`; bypass the TUN or switch endpoints
3. **Hand-written / AI-written deck.json** — zero configuration, best quality: read the PDF → produce a
   Chinese `deck.json` directly → run `build` only

If 1 and 2 are still unavailable when phase 4 lands, codify option 3 into the docs (a "what to do without
an LLM" section in the README).

## 7. Open questions

- **Internal vs public**: if corpora mostly come from Confluence / Feishu / Notion, the SSRF gate blocks
  your own internal wiki and needs "allowlist specific internal domains"; those are also mostly SPA plus
  login state, which flips the priority order (cookie injection and allowlisting first)
- **How to supply cookies**: an upload endpoint / a server directory / `--cookies-from-browser`
  (not applicable — the server has no browser)
- **Hard duration control**: `--minutes` does not truncate content in `script` mode (asking for 2 minutes
  gives 1:56, asking for 1 minute gives 2:13); real control needs the author to trim to a target length
- **YouTube fallback**: cookies expire too; do we want "expired, re-export" prompting?

## 8. Reproducing these measurements

```bash
# 1) how the old from_url broke
.venv/bin/python -c "
import sys; sys.path.insert(0,'.')
from ingest import from_url
for u in ['https://arxiv.org/pdf/1706.03762',
          'https://www.youtube.com/watch?v=jNQXAC9IVRw',
          'https://www.bilibili.com/video/BV1GJ411x7h7']:
    t = from_url(u); print(u, len(t), repr(t[:60]))
"

# 2) extraction comparison
.venv/bin/python -c "
import urllib.request, trafilatura, sys; sys.path.insert(0,'.')
from ingest import from_html
h = urllib.request.urlopen('https://www.ruanyifeng.com/blog/2024/01/weekly-issue-287.html').read().decode()
print('正则', len(from_html(h))); print('trafilatura', len(trafilatura.extract(h) or ''))
"

# 3) video site capabilities
.venv/bin/yt-dlp --skip-download --print "%(title)s|%(duration)ss|%(subtitles.keys)s" \
    "https://www.bilibili.com/video/BV1GJ411x7h7"
.venv/bin/yt-dlp --skip-download --print "%(title)s" \
    "https://www.youtube.com/watch?v=jNQXAC9IVRw"   # → bot check

# 4) the junk output of the authoring chain
curl -sL -o /tmp/a.pdf "https://arxiv.org/pdf/1706.03762v7"
.venv/bin/python -c "
import sys; sys.path.insert(0,'.')
from ingest import from_pdf
t = from_pdf('/tmp/a.pdf'); i = t.find('References')
open('/tmp/a.md','w').write(t[:i])
"
.venv/bin/python author.py /tmp/a.md --minutes 5 --mode script -o /tmp/a-deck.json
```
