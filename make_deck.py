#!/usr/bin/env python3
"""deck.json -> deck.pptx  (16:9, CJK-safe fonts, narration in speaker notes).

deck.json shape:
{
  "title": "Day 3 Security Awareness Training",
  "subtitle": "Security Operations · 2026-12-02",
  "slides": [
    {"type": "cover"},                                   # uses title/subtitle
    {"type": "section", "title": "1. Why me", "kicker": "PART 01"},
    {"type": "bullets", "title": "...", "bullets": ["a", {"text": "b", "level": 1}],
     "notes": "narration script ..."},
    {"type": "statement", "big": "\"one-line takeaway\"", "notes": "..."}
  ]
}
Every slide's "notes" becomes the spoken script; make_voice.py reads it.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

NAVY = RGBColor(0x14, 0x25, 0x3D)
INK = RGBColor(0x1F, 0x29, 0x37)
MUTED = RGBColor(0x6B, 0x74, 0x85)
ACCENT = RGBColor(0xE8, 0x54, 0x2E)
PAPER = RGBColor(0xFF, 0xFF, 0xFF)
SOFT = RGBColor(0xF3, 0xF4, 0xF6)

CJK = "Noto Sans CJK SC"
W, H = Inches(13.333), Inches(7.5)


def style_run(run, size, bold=False, color=INK, font=CJK, italic=False):
    f = run.font
    f.size = Pt(size)
    f.bold = bold
    f.italic = italic
    f.color.rgb = color
    f.name = font
    # python-pptx only sets <a:latin>; CJK glyphs need <a:ea> too.
    rPr = run._r.get_or_add_rPr()
    for tag in ("a:ea", "a:cs"):
        el = rPr.find(f"{{http://schemas.openxmlformats.org/drawingml/2006/main}}{tag.split(':')[1]}")
        if el is None:
            el = rPr.makeelement(
                f"{{http://schemas.openxmlformats.org/drawingml/2006/main}}{tag.split(':')[1]}", {}
            )
            rPr.append(el)
        el.set("typeface", font)


def textbox(slide, left, top, width, height, anchor=MSO_ANCHOR.TOP):
    tb = slide.shapes.add_textbox(left, top, width, height)
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_top = tf.margin_bottom = tf.margin_left = tf.margin_right = 0
    return tf


def put(tf, text, size, bold=False, color=INK, space_after=0, line=1.0, align=PP_ALIGN.LEFT,
        first=True):
    p = tf.paragraphs[0] if first else tf.add_paragraph()
    p.alignment = align
    p.line_spacing = line
    p.space_after = Pt(space_after)
    r = p.add_run()
    r.text = text
    style_run(r, size, bold, color)
    return p


def rect(slide, left, top, width, height, fill, line=None):
    from pptx.enum.shapes import MSO_SHAPE

    shp = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height)
    shp.fill.solid()
    shp.fill.fore_color.rgb = fill
    if line is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line
    shp.shadow.inherit = False
    return shp


def chrome(slide, cfg, idx, total, footer):
    """Footer + accent rule shared by content slides."""
    rect(slide, Emu(0), H - Inches(0.62), W, Inches(0.02), RGBColor(0xE5, 0xE7, 0xEB))
    tf = textbox(slide, Inches(0.9), H - Inches(0.52), Inches(9.0), Inches(0.32))
    put(tf, footer, 11, color=MUTED)
    tf2 = textbox(slide, W - Inches(1.9), H - Inches(0.52), Inches(1.0), Inches(0.32))
    put(tf2, f"{idx} / {total}", 11, color=MUTED, align=PP_ALIGN.RIGHT)


def build(spec: dict, out: Path):
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    blank = prs.slide_layouts[6]
    slides = spec.get("slides") or [{"type": "cover"}]
    total = len(slides)
    footer = spec.get("footer") or spec.get("title", "")

    for i, s in enumerate(slides, 1):
        slide = prs.slides.add_slide(blank)
        kind = s.get("type", "bullets")

        if kind == "cover":
            rect(slide, Emu(0), Emu(0), W, H, NAVY)
            rect(slide, Inches(1.1), Inches(2.45), Inches(0.09), Inches(1.55), ACCENT)
            tf = textbox(slide, Inches(1.45), Inches(2.35), Inches(10.4), Inches(1.9))
            put(tf, spec.get("title", ""), 40, True, PAPER, line=1.15)
            tf2 = textbox(slide, Inches(1.45), Inches(4.35), Inches(10.4), Inches(1.2))
            put(tf2, s.get("subtitle") or spec.get("subtitle", ""), 18, False,
                RGBColor(0xC7, 0xCF, 0xDA), line=1.3)

        elif kind == "section":
            rect(slide, Emu(0), Emu(0), W, H, SOFT)
            rect(slide, Emu(0), Emu(0), Inches(0.16), H, ACCENT)
            tf = textbox(slide, Inches(1.2), Inches(2.5), Inches(10.5), Inches(2.2))
            if s.get("kicker"):
                put(tf, s["kicker"], 14, True, ACCENT, space_after=14)
                put(tf, s.get("title", ""), 36, True, NAVY, line=1.2, first=False)
            else:
                put(tf, s.get("title", ""), 36, True, NAVY, line=1.2)

        elif kind == "statement":
            rect(slide, Emu(0), Emu(0), W, H, NAVY)
            tf = textbox(slide, Inches(1.3), Inches(2.4), Inches(10.7), Inches(3.0),
                         anchor=MSO_ANCHOR.MIDDLE)
            put(tf, s.get("big") or s.get("title", ""), 34, True, PAPER, line=1.35)
            if s.get("sub"):
                tf2 = textbox(slide, Inches(1.3), Inches(5.35), Inches(10.7), Inches(1.0))
                put(tf2, s["sub"], 17, False, RGBColor(0x9F, 0xAA, 0xBB), line=1.4)

        else:  # bullets
            if s.get("kicker"):
                tf0 = textbox(slide, Inches(0.9), Inches(0.55), Inches(9.0), Inches(0.35))
                put(tf0, s["kicker"], 12, True, ACCENT)
            tf = textbox(slide, Inches(0.9), Inches(0.98), Inches(11.5), Inches(1.15))
            put(tf, s.get("title", ""), 30, True, NAVY, line=1.15)
            rect(slide, Inches(0.9), Inches(1.98), Inches(1.5), Inches(0.05), ACCENT)

            body = s.get("bullets") or []
            tf3 = textbox(slide, Inches(0.9), Inches(2.3), Inches(11.5), Inches(4.1))
            first = True
            for b in body:
                txt, lvl = (b, 0) if isinstance(b, str) else (b.get("text", ""), b.get("level", 0))
                size = 21 if lvl == 0 else 17
                color = INK if lvl == 0 else MUTED
                bullet = "▪  " if lvl == 0 else "–  "
                indent = Inches(0) if lvl == 0 else Inches(0.42)
                p = tf3.paragraphs[0] if first else tf3.add_paragraph()
                p.line_spacing = 1.28
                p.space_after = Pt(14 if lvl == 0 else 8)
                p.space_before = Pt(0)
                p._pPr.set("marL", str(int(indent)))
                p._pPr.set("indent", str(int(-Inches(0.28))))
                r = p.add_run()
                r.text = bullet + txt
                style_run(r, size, lvl == 0, color)
                first = False
            chrome(slide, spec, i, total, footer)

        if s.get("notes"):
            slide.notes_slide.notes_text_frame.text = s["notes"]
        elif kind == "cover":
            slide.notes_slide.notes_text_frame.text = ""

    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(out)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("-o", "--out", default="deck.pptx")
    args = ap.parse_args()
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    build(spec, Path(args.out))
    n = len(spec.get("slides") or [])
    chars = sum(len(s.get("notes") or "") for s in spec.get("slides", []))
    print(f"built {args.out}: {n} slides, ~{chars} 字 口播 ≈ {chars/4.6/60:.1f} 分钟")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
