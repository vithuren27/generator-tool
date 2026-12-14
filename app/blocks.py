"""A tiny document model shared by every generator and every renderer.

Generators turn their structured output into a list of blocks; the HTML
preview, PDF, DOCX and Markdown renderers each know how to draw every block.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Union


@dataclass
class Title:
    text: str
    subtitle: str = ""
    kind: ClassVar[str] = "title"


@dataclass
class Contact:
    items: list[str]
    kind: ClassVar[str] = "contact"


@dataclass
class Section:
    text: str
    kind: ClassVar[str] = "section"


@dataclass
class Entry:
    """A titled item: a job, a degree, a meal, a name idea."""

    title: str
    subtitle: str = ""
    meta: str = ""
    kind: ClassVar[str] = "entry"


@dataclass
class Paragraph:
    text: str
    style: str = "body"  # body | muted | small
    kind: ClassVar[str] = "paragraph"


@dataclass
class Bullets:
    items: list[str]
    kind: ClassVar[str] = "bullets"


@dataclass
class Table:
    headers: list[str]
    rows: list[list[str]]
    kind: ClassVar[str] = "table"


@dataclass
class Swatches:
    colors: list[tuple[str, str]] = field(default_factory=list)  # (hex, name)
    kind: ClassVar[str] = "swatches"


@dataclass
class Svg:
    markup: str  # already sanitized
    caption: str = ""
    kind: ClassVar[str] = "svg"


@dataclass
class Notice:
    text: str
    kind: ClassVar[str] = "notice"


Block = Union[Title, Contact, Section, Entry, Paragraph, Bullets, Table, Swatches, Svg, Notice]
