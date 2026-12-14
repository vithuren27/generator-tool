"""Turn a document into a downloadable file."""

from __future__ import annotations

import re
from typing import Any

from ..generators.base import ExportFile, Generator
from .docx import render_docx
from .markdown import render_markdown
from .pdf import render_pdf


def export_document(gen: Generator, fmt: str, inputs: dict[str, Any], output: dict[str, Any], title: str) -> ExportFile:
    if fmt not in gen.export_formats:
        raise ValueError(f"{gen.id} does not export {fmt}")
    custom = gen.custom_export(fmt, inputs, output, title)
    if custom is not None:
        return custom
    blocks = gen.blocks(inputs, output)
    if fmt == "pdf":
        return ExportFile(render_pdf(blocks, title), "application/pdf", "pdf")
    if fmt == "docx":
        return ExportFile(
            render_docx(blocks, title),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "docx",
        )
    if fmt == "md":
        return ExportFile(render_markdown(blocks).encode("utf-8"), "text/markdown; charset=utf-8", "md")
    raise ValueError(f"No exporter for {fmt}")


def export_filename(title: str, extension: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-").lower()[:80] or "document"
    return f"{slug}.{extension}"
