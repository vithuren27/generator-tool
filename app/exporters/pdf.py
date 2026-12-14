"""Render blocks to a clean, print-ready PDF with fpdf2."""

from __future__ import annotations

import io
import logging
import os
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from fpdf import FPDF, FontFace
from fpdf.enums import XPos, YPos

from ..blocks import Block

log = logging.getLogger(__name__)

INK = (17, 24, 39)
MUTED = (100, 108, 122)
RULE = (209, 213, 219)
ACCENT = (79, 70, 229)

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_PUNCT = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
    "•": "·", "…": "...", "→": "->", "™": "(TM)", " ": " ",
})


@lru_cache(maxsize=1)
def _unicode_fonts() -> tuple[str, str] | None:
    """Find a TTF family with full Unicode coverage (regular, bold)."""
    candidates = [
        os.environ.get("PDF_FONT_DIR", ""),
        "/usr/share/fonts/truetype/dejavu",
        "/usr/share/fonts/dejavu",
        "/usr/share/fonts/TTF",
        "/Library/Fonts",
        str(Path.home() / "Library/Fonts"),
    ]
    for directory in filter(None, candidates):
        regular, bold = Path(directory, "DejaVuSans.ttf"), Path(directory, "DejaVuSans-Bold.ttf")
        if regular.is_file() and bold.is_file():
            return str(regular), str(bold)
    return None


class _Doc(FPDF):
    def __init__(self, title: str):
        super().__init__(format="Letter")
        self.set_title(title)
        self.set_creator("AI Generator Studio")
        self.set_margins(20, 18, 20)
        self.set_auto_page_break(True, margin=18)
        fonts = _unicode_fonts()
        if fonts:
            self.add_font("Body", "", fonts[0])
            self.add_font("Body", "B", fonts[1])
            self._body_family = "Body"
            self._unicode_ok = True
        else:
            self._body_family = "Helvetica"
            self._unicode_ok = False

    def t(self, text: str) -> str:
        text = _CONTROL.sub("", text or "")
        if self._unicode_ok:
            return text
        # Core PDF fonts only cover Latin-1: map smart punctuation, then
        # decompose accents where possible and drop the rest.
        text = text.translate(_PUNCT)
        out = []
        for ch in text:
            if ord(ch) < 256:
                out.append(ch)
            else:
                base = unicodedata.normalize("NFKD", ch).encode("latin-1", "ignore").decode("latin-1")
                out.append(base or "?")
        return "".join(out)

    def font(self, size: float, bold: bool = False, color=INK) -> None:
        self.set_font(self._body_family, "B" if bold else "", size)
        self.set_text_color(*color)

    def para(self, text: str, size: float = 10.5, color=INK, bold: bool = False, line: float = 5.4) -> None:
        self.font(size, bold, color)
        self.multi_cell(0, line, self.t(text), align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def footer(self) -> None:
        if self.page_no() > 1:
            self.set_y(-12)
            self.font(8, color=MUTED)
            self.cell(0, 6, str(self.page_no()), align="R")


def _ensure_space(pdf: _Doc, height: float) -> None:
    if pdf.get_y() + height > pdf.page_break_trigger:
        pdf.add_page()


def render_pdf(blocks: list[Block], title: str) -> bytes:
    pdf = _Doc(title)
    pdf.add_page()
    first_block = True

    for b in blocks:
        if b.kind == "title":
            pdf.para(b.text, size=22, bold=True, line=10)
            if b.subtitle:
                pdf.para(b.subtitle, size=12.5, color=ACCENT, line=7)
            pdf.ln(1.5)
        elif b.kind == "contact":
            pdf.para("  ·  ".join(b.items), size=9.5, color=MUTED, line=5)
            pdf.ln(1)
        elif b.kind == "section":
            _ensure_space(pdf, 20)
            pdf.ln(0 if first_block else 4)
            pdf.para(b.text.upper(), size=10, bold=True, color=ACCENT, line=6)
            y = pdf.get_y() + 0.5
            pdf.set_draw_color(*RULE)
            pdf.set_line_width(0.3)
            pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
            pdf.ln(2.5)
        elif b.kind == "entry":
            _ensure_space(pdf, 14)
            pdf.ln(1)
            meta_w = 0.0
            if b.meta:
                pdf.font(9.5)
                meta_w = pdf.get_string_width(pdf.t(b.meta)) + 2
            start_y, start_page = pdf.get_y(), pdf.page
            pdf.font(11, bold=True)
            pdf.multi_cell(pdf.epw - meta_w - 3, 6, pdf.t(b.title), align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            end_y = pdf.get_y()
            if b.meta and pdf.page == start_page:
                pdf.set_xy(pdf.l_margin + pdf.epw - meta_w, start_y)
                pdf.font(9.5, color=MUTED)
                pdf.cell(meta_w, 6, pdf.t(b.meta), align="R")
                pdf.set_xy(pdf.l_margin, end_y)
            elif b.meta:
                pdf.para(b.meta, size=9.5, color=MUTED, line=5)
            if b.subtitle:
                pdf.para(b.subtitle, size=10, color=MUTED, line=5)
            pdf.ln(0.8)
        elif b.kind == "paragraph":
            size, color = {"muted": (10, MUTED), "small": (9, MUTED)}.get(b.style, (10.5, INK))
            pdf.para(b.text, size=size, color=color)
            pdf.ln(1.6)
        elif b.kind == "bullets":
            for item in b.items:
                _ensure_space(pdf, 6)
                pdf.font(10.5)
                pdf.set_x(pdf.l_margin + 2)
                pdf.cell(4, 5.4, pdf.t("•") if pdf._unicode_ok else "-")
                pdf.multi_cell(pdf.epw - 6, 5.4, pdf.t(item), align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                pdf.ln(0.6)
            pdf.ln(1)
        elif b.kind == "table":
            pdf.font(9.5)
            with pdf.table(
                first_row_as_headings=True,
                headings_style=FontFace(emphasis="BOLD", color=INK, fill_color=(243, 244, 246)),
                borders_layout="HORIZONTAL_LINES",
                line_height=5.6,
                text_align="LEFT",
                col_widths=tuple([2] + [1] * (len(b.headers) - 1)),
            ) as table:
                for row in [b.headers, *b.rows]:
                    r = table.row()
                    for cell in row:
                        r.cell(pdf.t(cell))
            pdf.ln(2)
        elif b.kind == "swatches":
            _ensure_space(pdf, 12)
            x, y = pdf.l_margin, pdf.get_y() + 1
            pdf.font(8.5, color=MUTED)
            for hex_, name in b.colors:
                r, g, bl = (int(hex_[i : i + 2], 16) for i in (1, 3, 5))
                pdf.set_fill_color(r, g, bl)
                pdf.set_draw_color(*RULE)
                pdf.rect(x, y, 8, 8, style="DF")
                pdf.set_xy(x + 10, y + 1.5)
                label = pdf.t(f"{name} {hex_}")
                pdf.cell(pdf.get_string_width(label) + 1, 5, label)
                x += 10 + pdf.get_string_width(label) + 8
            pdf.set_xy(pdf.l_margin, y + 11)
        elif b.kind == "svg":
            size = 52
            _ensure_space(pdf, size + 4)
            try:
                pdf.image(io.BytesIO(b.markup.encode()), x=pdf.l_margin, y=pdf.get_y(), w=size, h=size)
                pdf.set_y(pdf.get_y() + size + 3)
            except Exception as exc:  # fpdf2 supports a subset of SVG
                log.info("Could not embed SVG %r in PDF: %s", b.caption, exc)
                pdf.para(f"[Logo preview for {b.caption} is in the SVG export]", size=9, color=MUTED)
        elif b.kind == "notice":
            _ensure_space(pdf, 14)
            pdf.ln(3)
            pdf.para(b.text, size=8.5, color=MUTED, line=4.5)
        first_block = False

    return bytes(pdf.output())
