#!/usr/bin/env python3
"""Any material -> one normalized source.md (author.py only reads this format).

    python ingest.py materials/            # pdf/docx/pptx/md/txt/html
    python ingest.py recording.mp4         # video/audio -> ASR transcript
    python ingest.py materials/ rec.mp4    # mixing is fine
    python ingest.py https://... --out source.md
    python ingest.py 1706.03762          # arXiv id or arxiv.org link -> paper body

    -o/--out output path (default: source.md)
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

MEDIA = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v", ".ts",
         ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}
TEXT = {".md", ".txt", ".csv", ".json", ".yaml", ".yml"}
DOCS = {".pdf", ".docx", ".pptx", ".html", ".htm"}


def from_pdf(p: Path) -> str:
    import pymupdf

    with pymupdf.open(p) as doc:
        pages = [f"\n[p.{i}]\n{pg.get_text('text')}" for i, pg in enumerate(doc, 1)]
    return "".join(pages)


def from_docx(p: Path) -> str:
    import docx

    d = docx.Document(p)
    parts = [x.text for x in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)


def from_pptx(p: Path) -> str:
    from pptx import Presentation

    out = []
    for i, s in enumerate(Presentation(p).slides, 1):
        out.append(f"\n[slide {i}]")
        for sh in s.shapes:
            if sh.has_text_frame and sh.text_frame.text.strip():
                out.append(sh.text_frame.text.strip())
        if s.has_notes_slide and s.notes_slide.notes_text_frame.text.strip():
            out.append("[备注] " + s.notes_slide.notes_text_frame.text.strip())
    return "\n".join(out)


def from_html(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<(br|/p|/div|/li|/h[1-6])>", "\n", raw)
    txt = re.sub(r"(?s)<[^>]+>", " ", raw)
    txt = txt.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"[ \t]{2,}", " ", txt)


BANNER = re.compile(r"(?i)provided proper attribution|hereby grants permission|"
                       r"solely for use in journalistic|preprint\.?\s+under review|"
                       r"under review as a conference paper|^arxiv:\d{4}\.\d{4,5}")
STANDALONE_NO = re.compile(r"^\s*\d{1,3}\s*$")
BARE_CAPTION = re.compile(r"(?i)^\s*(?:figure|fig\.|table)\s*\d+\s*[:.]?\s*$")
EQ_NO = re.compile(r"(?m)^\s*\(\d{1,3}\)\s*$")


def arxiv_clean(body: str) -> str:
    """Drop arXiv's own banner, running heads, loose page/equation numbers and everything after References."""
    keep = []
    for ln in body.splitlines():
        t = ln.strip()
        if not t:
            keep.append("")
            continue
        if BANNER.search(t) or BARE_CAPTION.match(t) or STANDALONE_NO.match(t):
            continue
        keep.append(t)
    text = "\n".join(keep)
    # References live at the end (24% of a paper on average). Cut on the heading line itself: from_pdf
    # puts a "[p.N]" marker between the previous paragraph and the heading, so a plain "\nReferences\n"
    # pattern never matches.
    off = 0
    for ln in text.splitlines(keepends=True):
        if ln.strip().lower() in ("references", "reference") and off > len(text) * 0.3:
            text = text[:off]
            break
        off += len(ln)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def math_heavy(body: str, pages: int) -> bool:
    """Equation numbers on their own line: at least one per page means ar5iv will read better."""
    return pages > 0 and len(EQ_NO.findall(body)) / pages >= 1.0


def from_arxiv(ref: str, workdir: Path) -> str:
    """arXiv id/URL -> markdown that opens with the paper's own title, authors and id.

    The abstract page is boilerplate (submission history, sidebar navigation), so a paper link must
    resolve to the PDF (or ar5iv HTML) plus the API metadata, never to `trafilatura` on `abs/`.
    """
    import fetch_url

    got = fetch_url.arxiv_id(ref)
    if not got:
        raise ValueError(f"不是 arXiv 链接或编号：{ref[:80]}")
    aid, ver = got
    meta = fetch_url.arxiv_meta(aid)
    body = from_pdf(fetch_url.fetch_to_file(fetch_url.arxiv_pdf_url(aid, ver), workdir))
    pages = len(re.findall(r"(?m)^\s*\[p\.\d+\]", body))
    if math_heavy(body, pages):
        try:
            html = fetch_url.fetch_to_file(fetch_url.arxiv_html_url(aid), workdir)
            alt = fetch_url.html_to_text(fetch_url.read_text_file(html))
            if len(alt) > len(body) * 0.4:
                print(f"  [arXiv] 公式密集（{pages} 页），改用 ar5iv HTML", file=sys.stderr)
                body = alt
        except Exception as e:  # noqa: BLE001  ar5iv is a nice-to-have, the PDF is the fallback
            print(f"  [arXiv] ar5iv 不可用（{type(e).__name__}），继续用 PDF", file=sys.stderr)
    body = arxiv_clean(body)
    authors = ", ".join(meta["authors"][:8])
    if len(meta["authors"]) > 8:
        authors += " et al."
    head = (f"# {meta['title']}\n\n{authors}\narXiv:{aid}{ver}\n\n"
            f"## Abstract\n\n{meta['abstract']}\n\n")
    print(f"  [arXiv] {aid}{ver} · {len(meta['authors'])} 位作者 · 正文 {len(body)} 字",
          file=sys.stderr)
    return head + body


def from_url(url: str, model: str = "small", workdir: Path | None = None) -> str:
    """URL -> text. Fetching and safety checks live in fetch_url.py; parsing reuses this module's suffix dispatch."""
    import fetch_url

    wd = workdir or Path(".")
    if fetch_url.arxiv_id(url):
        return from_arxiv(url, wd)
    if fetch_url.is_video_site(url):
        import fetch_video

        return fetch_video.from_video_url(url, model, wd)
    p = fetch_url.fetch_to_file(url, wd)
    suf = p.suffix.lower()
    if suf in {".html", ".htm"}:
        return fetch_url.html_to_text(fetch_url.read_text_file(p))
    if suf == ".pdf":
        return from_pdf(p)
    if suf == ".docx":
        return from_docx(p)
    if suf == ".pptx":
        return from_pptx(p)
    if suf in TEXT:
        return fetch_url.read_text_file(p)
    if suf in MEDIA:
        print(f"  [ASR] {p.name}（远程媒体）", file=sys.stderr)
        return from_media(p, model, wd)
    raise ValueError(f"不支持的内容类型 {suf or '未知'}（抓到的是 {p.name}）")


def from_media(p: Path, model: str, workdir: Path) -> str:
    """Video/audio -> ASR transcript, keeping the timeline so you can trace back to the source."""
    out = workdir / "asr"
    out.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("transcribe.py")), str(p),
         "--model", model, "--outdir", str(out)],
        stdout=sys.stdout, stderr=subprocess.PIPE, text=True,
    )
    if r.returncode != 0:
        # surface transcribe.py's "!! reason" instead of reporting only the file name
        tail = [ln.strip() for ln in (r.stderr or "").splitlines() if ln.strip()]
        why = next((ln.lstrip("! ").strip() for ln in reversed(tail)
                    if ln.startswith("!!")), "")
        if why:                       # 已经有可读原因，就别把 stderr 再抖一遍
            raise RuntimeError(f"转写失败：{why}")
        sys.stderr.write(r.stderr or "")
        raise RuntimeError("转写失败（见上面的日志）")
    import json

    segs = json.loads((out / "transcript.json").read_text(encoding="utf-8"))
    lines = []
    for s in segs:
        lines.append(f"[{int(s['start'])//60:02d}:{int(s['start'])%60:02d}] {s['text']}")
    return "\n".join(lines)


def one(src: str, model: str, workdir: Path) -> str | None:
    if src.startswith(("http://", "https://")):
        return from_url(src, model, workdir)
    p = Path(src)
    suf = p.suffix.lower()
    if suf in MEDIA:
        print(f"  [ASR] {p.name}", file=sys.stderr)
        return from_media(p, model, workdir)
    if suf == ".pdf":
        return from_pdf(p)
    if suf == ".docx":
        return from_docx(p)
    if suf == ".pptx":
        return from_pptx(p)
    if suf in TEXT:
        return p.read_text(encoding="utf-8", errors="replace")
    if suf in {".html", ".htm"}:
        return from_html(p.read_text(encoding="utf-8", errors="replace"))
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("inputs", nargs="+", help="文件/目录/URL 混搭")
    ap.add_argument("-o", "--out", default="source.md")
    ap.add_argument("--model", default="small", help="ASR 模型（仅视频/音频输入用）")
    ap.add_argument("--workdir", default=".", help="ASR 中间产物目录")
    args = ap.parse_args()

    files: list[str] = []
    for i in args.inputs:
        p = Path(i)
        if p.is_dir():
            files += [str(f) for f in sorted(p.iterdir())
                      if f.is_file() and not f.name.startswith(".")
                      and (f.suffix.lower() in MEDIA | TEXT | DOCS)]
        else:
            files.append(i)

    chunks, skipped = [], []
    for f in files:
        try:
            print(f"读 {Path(f).name}", file=sys.stderr)
            t = one(f, args.model, Path(args.workdir))
        except Exception as e:  # noqa: BLE001
            skipped.append(f"{Path(f).name}: {e}")
            continue
        if t and t.strip():
            chunks.append(f"## 来源: {Path(f).name}\n\n{t.strip()}")
        else:
            skipped.append(f"{Path(f).name}: 无文本/不支持的格式")

    body = re.sub(r"\n{3,}", "\n\n", "\n\n".join(chunks))
    Path(args.out).write_text(body, encoding="utf-8")
    print(f"→ {args.out}: {len(body)} 字，来自 {len(chunks)} 个来源")
    for s in skipped:
        print(f"   跳过 {s}", file=sys.stderr)
    return 0 if body else 1


if __name__ == "__main__":
    raise SystemExit(main())
