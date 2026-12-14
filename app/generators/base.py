"""Base class for generator tools.

A generator is one file that declares:

* ``fields``: the input form (rendered and validated generically)
* ``output_model``: a Pydantic model, which becomes Claude's JSON schema
* ``system_prompt`` and ``build_prompt()``: what Claude is asked
* ``blocks()``: how the output is laid out (shared by preview/PDF/DOCX/Markdown)
* ``demo_output()``: sample output for running without an API key
* optionally ``custom_export()`` for formats like CSV or ZIP
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar, Mapping

from pydantic import BaseModel

from ..blocks import Block


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    kind: str = "text"  # text | textarea | select | number | email
    required: bool = False
    placeholder: str = ""
    help: str = ""
    options: tuple[str, ...] = ()
    default: str = ""
    max_length: int = 200
    rows: int = 4
    min_value: int | None = None
    max_value: int | None = None
    half: bool = False  # render at half width on wide screens


@dataclass
class ExportFile:
    content: bytes
    media_type: str
    extension: str


FORMAT_LABELS = {
    "pdf": "PDF",
    "docx": "Word (.docx)",
    "md": "Markdown (.md)",
    "csv": "CSV",
    "zip": "ZIP",
}


def tagged(name: str, value: Any) -> str:
    """Wrap user-provided text in tags so the model can tell it apart from instructions."""
    text = str(value).strip() if value is not None else ""
    if not text:
        return ""
    return f"<{name}>\n{text}\n</{name}>\n"


class Generator(ABC):
    id: ClassVar[str]
    name: ClassVar[str]
    tagline: ClassVar[str]
    description: ClassVar[str]
    icon: ClassVar[str]  # key into the icon set in templates/_icons.html
    fields: ClassVar[tuple[Field, ...]]
    output_model: ClassVar[type[BaseModel]]
    export_formats: ClassVar[tuple[str, ...]] = ("pdf", "docx", "md")
    format_labels: ClassVar[dict[str, str]] = {}
    system_prompt: ClassVar[str]
    submit_label: ClassVar[str] = "Generate"

    # --- inputs -------------------------------------------------------------

    def parse_inputs(self, form: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
        """Validate submitted form data against ``fields``."""
        values: dict[str, Any] = {}
        errors: dict[str, str] = {}
        for f in self.fields:
            raw = form.get(f.name)
            text = raw.strip() if isinstance(raw, str) else ""
            if not text:
                if f.required:
                    errors[f.name] = "This field is required."
                values[f.name] = f.default if f.kind == "select" else ""
                continue
            if len(text) > f.max_length:
                errors[f.name] = f"Keep this under {f.max_length:,} characters."
            if f.kind == "select" and text not in f.options:
                errors[f.name] = "Choose one of the options."
            if f.kind == "number":
                try:
                    number = int(text)
                except ValueError:
                    errors[f.name] = "Enter a whole number."
                else:
                    if f.min_value is not None and number < f.min_value:
                        errors[f.name] = f"Use at least {f.min_value}."
                    elif f.max_value is not None and number > f.max_value:
                        errors[f.name] = f"Use at most {f.max_value}."
                    text = str(number)
            values[f.name] = text
        return values, errors

    def label_for(self, fmt: str) -> str:
        return self.format_labels.get(fmt, FORMAT_LABELS.get(fmt, fmt.upper()))

    # --- prompting ----------------------------------------------------------

    @abstractmethod
    def build_prompt(self, inputs: dict[str, Any]) -> str: ...

    def refine_prompt(self, inputs: dict[str, Any], current: dict[str, Any], instruction: str) -> str:
        return (
            self.build_prompt(inputs)
            + "\nYou already produced this version (JSON):\n"
            + tagged("current_version", json.dumps(current, ensure_ascii=False, indent=1))
            + "\nThe user asked for this change:\n"
            + tagged("change_request", instruction)
            + "\nReturn the complete revised version. Apply the requested change, keep everything "
            "else that still fits, and keep following every rule in your instructions."
        )

    # --- output -------------------------------------------------------------

    def normalize_output(self, output: BaseModel) -> dict[str, Any]:
        """Hook to clean up validated model output before it's stored."""
        return output.model_dump()

    @abstractmethod
    def title(self, inputs: dict[str, Any], output: dict[str, Any]) -> str: ...

    @abstractmethod
    def blocks(self, inputs: dict[str, Any], output: dict[str, Any]) -> list[Block]: ...

    @abstractmethod
    def demo_output(self, inputs: dict[str, Any]) -> dict[str, Any]: ...

    def custom_export(self, fmt: str, inputs: dict[str, Any], output: dict[str, Any], title: str) -> ExportFile | None:
        return None
