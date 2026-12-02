#!/usr/bin/env python3
"""Pull plain text out of whatever the training dropped on you.

Usage:  extract.py <dir-or-file> [-o material.txt]
Handles .pdf .docx .pptx .md .txt .html and skips junk (.png/.mp4/.zip).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SUFFIXES = {".pdf", ".docx", ".pptx", ".md", ".txt", ".html", ".htm", ".csv"}


def from_pdf(p: Path) -> str:
    import pymupdf

    out = []
    with pymupdf.open(p) as doc:
        for i, page in enumerate(doc, 1):
            out.append(f"\n--- p.{i} ---\n" + page.get_text("text"))
    return "".join(out)


def from_docx(p: Path) -> str:
    import docx

    d = docx.Document(p)
    parts = [para.text for para in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)


def from_pptx(p: Path) -> str:
    from pptx import Presentation

    prs = Presentation(p)
    out = []
    for i, slide in enumerate(prs.slides, 1):
        out.append(f"\n--- slide {i} ---")
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                out.append(shape.text_frame.text.strip())
        if slide.has_notes_slide:
            n = slide.notes_slide.notes_text_frame.text.strip()
            if n:
                out.append(f"[备注] {n}")
    return "\n".join(out)


def extract_one(p: Path) -> str:
    suf = p.suffix.lower()
    if suf == ".pdf":
        return from_pdf(p)
    if suf == ".docx":
        return from_docx(p)
    if suf == ".pptx":
        return from_pptx(p)
    if suf in {".md", ".txt", ".csv"}:
        return p.read_text(encoding="utf-8", errors="replace")
    if suf in {".html", ".htm"}:
        raw = p.read_text(encoding="utf-8", errors="replace")
        raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
        return re.sub(r"(?s)<[^>]+>", " ", raw)
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", help="file or directory of materials")
    ap.add_argument("-o", "--out", default="material.txt")
    args = ap.parse_args()

    src = Path(args.src)
    files = sorted(src.iterdir()) if src.is_dir() else [src]
    chunks, skipped = [], []
    for f in files:
        if not f.is_file() or f.name.startswith("."):
            continue
        if f.suffix.lower() not in SUFFIXES:
            skipped.append(f.name)
            continue
        try:
            text = extract_one(f).strip()
        except Exception as e:  # noqa: BLE001
            skipped.append(f"{f.name} ({e})")
            continue
        if text:
            chunks.append(f"===== {f.name} =====\n{text}")

    body = "\n\n".join(chunks)
    body = re.sub(r"\n{3,}", "\n\n", body)
    Path(args.out).write_text(body, encoding="utf-8")
    print(f"wrote {args.out}: {len(body)} chars from {len(chunks)} file(s)")
    if skipped:
        print(f"skipped: {', '.join(skipped)}", file=sys.stderr)
    return 0 if body else 1


if __name__ == "__main__":
    raise SystemExit(main())
