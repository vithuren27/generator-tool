"""Render blocks to an editable Word document with python-docx."""

from __future__ import annotations

import io
import re

from docx import Document
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.shared import Inches, Pt, RGBColor

from ..blocks import Block

INK = RGBColor(0x11, 0x18, 0x27)
MUTED = RGBColor(0x64, 0x6C, 0x7A)
ACCENT = RGBColor(0x4F, 0x46, 0xE5)
_XML_UNSAFE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _t(text: str) -> str:
    return _XML_UNSAFE.sub("", text or "")


def _run(paragraph, text: str, *, size: float | None = None, bold: bool = False,
         italic: bool = False, color: RGBColor | None = None):
    run = paragraph.add_run(_t(text))
    run.bold = bold
    run.italic = italic
    if size:
        run.font.size = Pt(size)
    if color is not None:
        run.font.color.rgb = color
    return run


def render_docx(blocks: list[Block], title: str) -> bytes:
    doc = Document()
    doc.core_properties.title = _t(title)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(4)
    section = doc.sections[0]
    section.left_margin = section.right_margin = Inches(0.8)
    section.top_margin = section.bottom_margin = Inches(0.7)
    text_width = section.page_width - section.left_margin - section.right_margin

    for b in blocks:
        if b.kind == "title":
            p = doc.add_paragraph()
            _run(p, b.text, size=22, bold=True, color=INK)
            p.paragraph_format.space_after = Pt(0)
            if b.subtitle:
                _run(doc.add_paragraph(), b.subtitle, size=12.5, color=ACCENT)
        elif b.kind == "contact":
            _run(doc.add_paragraph(), "  ·  ".join(b.items), size=9.5, color=MUTED)
        elif b.kind == "section":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(12)
            p.paragraph_format.space_after = Pt(4)
            _run(p, b.text.upper(), size=10.5, bold=True, color=ACCENT)
        elif b.kind == "entry":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(1)
            p.paragraph_format.tab_stops.add_tab_stop(text_width, WD_TAB_ALIGNMENT.RIGHT)
            _run(p, b.title, size=11, bold=True, color=INK)
            if b.meta:
                _run(p, "\t" + b.meta, size=9.5, color=MUTED)
            if b.subtitle:
                sub = doc.add_paragraph()
                sub.paragraph_format.space_after = Pt(2)
                _run(sub, b.subtitle, size=10, color=MUTED)
        elif b.kind == "paragraph":
            p = doc.add_paragraph()
            if b.style == "muted":
                _run(p, b.text, size=10, color=MUTED)
            elif b.style == "small":
                _run(p, b.text, size=9, color=MUTED)
            else:
                _run(p, b.text)
        elif b.kind == "bullets":
            for item in b.items:
                p = doc.add_paragraph(style="List Bullet")
                p.paragraph_format.space_after = Pt(2)
                _run(p, item)
        elif b.kind == "table":
            table = doc.add_table(rows=1, cols=len(b.headers))
            table.style = "Table Grid"
            for cell, header in zip(table.rows[0].cells, b.headers):
                cell.text = ""
                _run(cell.paragraphs[0], header, bold=True, size=9.5)
            for row in b.rows:
                cells = table.add_row().cells
                for cell, value in zip(cells, row):
                    cell.text = ""
                    _run(cell.paragraphs[0], value, size=9.5)
        elif b.kind == "swatches":
            p = doc.add_paragraph()
            for hex_, name in b.colors:
                _run(p, "■ ", size=14, color=RGBColor.from_string(hex_.lstrip("#")))
                _run(p, f"{name} {hex_}    ", size=9, color=MUTED)
        elif b.kind == "svg":
            _run(doc.add_paragraph(), f"[Logo: {b.caption} - see the SVG export]", size=9, italic=True, color=MUTED)
        elif b.kind == "notice":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(10)
            _run(p, b.text, size=8.5, italic=True, color=MUTED)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
