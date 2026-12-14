from __future__ import annotations

import io
import logging
import re
import zipfile
from typing import Any
from xml.sax.saxutils import escape

from pydantic import BaseModel
from pydantic import Field as PField

from ..blocks import Notice, Paragraph, Section, Svg, Swatches, Title
from ..svg import SvgError, monogram_svg, normalize_hex, sanitize_svg
from .base import ExportFile, Field, Generator, tagged

log = logging.getLogger(__name__)


class LogoColor(BaseModel):
    hex: str = PField(description="Color as #RRGGBB")
    name: str = PField(description="Short descriptive color name")


class LogoConcept(BaseModel):
    name: str = PField(description="Short concept name, e.g. 'Rising Sun Monogram'")
    description: str = PField(description="2 sentences describing the mark")
    symbolism: str = PField(description="1 sentence on what the mark communicates")
    palette: list[LogoColor] = PField(description="2-4 colors used in the SVG")
    typography: str = PField(description="A real typeface suggestion for the wordmark and why")
    svg: str = PField(description="Complete self-contained SVG markup following the SVG rules")


class LogoOutput(BaseModel):
    brand_summary: str = PField(description="1-2 sentences on the visual direction")
    concepts: list[LogoConcept]


class LogoGenerator(Generator):
    id = "logo"
    name = "Logo Idea Generator"
    tagline = "Logo concepts with SVG mockups, palettes and type pairings."
    description = (
        "Describe your brand's personality. Get several distinct logo directions, each "
        "with a vector mockup, color palette and typography suggestion."
    )
    icon = "logo"
    output_model = LogoOutput
    export_formats = ("zip", "pdf", "md")
    format_labels = {"zip": "SVG files (.zip)"}
    submit_label = "Sketch my logos"

    fields = (
        Field("brand_name", "Brand name", required=True, max_length=60, half=True, placeholder="Brightly"),
        Field("industry", "Industry", required=True, max_length=100, half=True, placeholder="Specialty coffee"),
        Field("description", "About the brand", kind="textarea", max_length=2000, rows=4,
              placeholder="Who it's for, what it stands for, where the logo will be used..."),
        Field("personality", "Personality", kind="select", half=True, default="Modern",
              options=("Modern", "Minimal", "Playful", "Elegant", "Bold", "Organic", "Techy", "Vintage")),
        Field("count", "Number of concepts", kind="select", options=("3", "4", "6"), default="4", half=True),
        Field("colors", "Color preferences", max_length=200, half=True, placeholder="Navy and gold, or 'surprise me'"),
        Field("symbols", "Icon ideas (optional)", max_length=200, half=True, placeholder="A sunrise, a coffee cherry"),
    )

    system_prompt = """You are an award-winning brand identity designer who also writes clean, hand-tuned SVG.

Design meaningfully different logo concepts: for example an abstract mark, a lettermark or monogram, a pictorial mark and a wordmark. Each must be simple, memorable and legible at small sizes.

SVG rules for every concept:
- The root element is exactly <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240"> with no width or height attributes.
- Use only these elements: g, path, rect, circle, ellipse, line, polyline, polygon, text, tspan, defs, linearGradient, radialGradient, stop.
- Use presentation attributes (fill, stroke, stroke-width, opacity, transform, font-family, font-size, font-weight, text-anchor). No <style> elements, CSS classes, scripts, event handlers, images, filters, external links or web fonts.
- Any text uses font-family="Helvetica, Arial, sans-serif" or "Georgia, 'Times New Roman', serif", sized to fit, with text-anchor="middle" for centered text.
- Keep all artwork inside x/y 16-224. Use bold shapes and at most 3 colors, taken from the concept's palette.
- Keep each SVG under 2,500 characters.

The palette lists 2-4 colors as #RRGGBB. The typography suggestion names a real, widely available typeface (Google Fonts preferred)."""

    def build_prompt(self, inputs: dict[str, Any]) -> str:
        return (
            f"Create {inputs['count']} logo concepts. Personality: {inputs['personality']}.\n\n"
            + tagged("brand_name", inputs["brand_name"])
            + tagged("industry", inputs["industry"])
            + tagged("about_the_brand", inputs.get("description"))
            + tagged("color_preferences", inputs.get("colors"))
            + tagged("icon_ideas", inputs.get("symbols"))
        )

    def normalize_output(self, output: BaseModel) -> dict[str, Any]:
        data = output.model_dump()
        for concept in data["concepts"]:
            for color in concept["palette"]:
                color["hex"] = normalize_hex(color["hex"])
            try:
                concept["svg"] = sanitize_svg(concept["svg"])
            except SvgError as exc:
                log.info("Replacing unusable SVG for concept %r: %s", concept["name"], exc)
                colors = [c["hex"] for c in concept["palette"]] + ["#1F2937", "#F59E0B"]
                concept["svg"] = monogram_svg(concept["name"], colors[0], colors[1])
        return data

    def title(self, inputs: dict[str, Any], output: dict[str, Any]) -> str:
        return f"Logo concepts - {inputs['brand_name']}"

    def blocks(self, inputs: dict[str, Any], output: dict[str, Any]):
        blocks: list = [
            Title(f"Logo concepts for {inputs['brand_name']}", f"{inputs['industry']} · {inputs['personality']}"),
            Paragraph(output["brand_summary"]),
        ]
        for i, concept in enumerate(output["concepts"], 1):
            blocks += [
                Section(f"{i}. {concept['name']}"),
                Svg(concept["svg"], concept["name"]),
                Paragraph(concept["description"]),
                Paragraph("Symbolism: " + concept["symbolism"], "muted"),
                Swatches([(c["hex"], c["name"]) for c in concept["palette"]]),
                Paragraph("Typography: " + concept["typography"], "small"),
            ]
        blocks.append(Notice("AI concepts are a starting point. Have a designer refine your final mark and "
                             "run a trademark search before using it."))
        return blocks

    def custom_export(self, fmt, inputs, output, title):
        if fmt != "zip":
            return None
        from ..exporters.markdown import render_markdown

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for i, concept in enumerate(output["concepts"], 1):
                slug = re.sub(r"[^a-z0-9]+", "-", concept["name"].lower()).strip("-") or "concept"
                zf.writestr(f"{i:02d}-{slug}.svg", '<?xml version="1.0" encoding="UTF-8"?>\n' + concept["svg"])
            zf.writestr("brief.md", render_markdown(self.blocks(inputs, output)))
        return ExportFile(buf.getvalue(), "application/zip", "zip")

    def demo_output(self, inputs: dict[str, Any]) -> dict[str, Any]:
        name = inputs["brand_name"]
        palettes = [
            [("#0F172A", "Midnight"), ("#F59E0B", "Amber")],
            [("#065F46", "Forest"), ("#FDE68A", "Butter")],
            [("#7C3AED", "Violet"), ("#F472B6", "Pink")],
            [("#B91C1C", "Brick"), ("#FEF3C7", "Cream")],
            [("#0E7490", "Teal"), ("#F97316", "Tangerine")],
            [("#1F2937", "Charcoal"), ("#10B981", "Mint")],
        ]
        initial = (re.sub(r"[^A-Za-z0-9]", "", name)[:1] or "A").upper()
        word = escape(name)
        font = "Helvetica, Arial, sans-serif"
        marks = [
            ("Orbit Mark", lambda a, b: f'<circle cx="120" cy="92" r="52" fill="{a}"/><circle cx="148" cy="70" r="18" fill="{b}"/>'
             f'<text x="120" y="196" text-anchor="middle" font-family="{font}" font-size="30" font-weight="700" fill="{a}">{word}</text>'),
            ("Bold Monogram", lambda a, b: f'<rect x="40" y="40" width="160" height="160" rx="36" fill="{a}"/>'
             f'<text x="120" y="152" text-anchor="middle" font-family="{font}" font-size="96" font-weight="700" fill="{b}">{escape(initial)}</text>'),
            ("Peak Emblem", lambda a, b: f'<polygon points="40,170 100,70 140,130 160,100 200,170" fill="{a}"/><circle cx="170" cy="70" r="14" fill="{b}"/>'
             f'<text x="120" y="210" text-anchor="middle" font-family="{font}" font-size="26" font-weight="700" fill="{a}">{word}</text>'),
            ("Wave Wordmark", lambda a, b: f'<path d="M30 120 Q60 90 90 120 T150 120 T210 120" fill="none" stroke="{b}" stroke-width="10" stroke-linecap="round"/>'
             f'<text x="120" y="170" text-anchor="middle" font-family="Georgia, serif" font-size="34" fill="{a}">{word}</text>'),
        ]
        concepts = []
        for i in range(int(inputs["count"])):
            label, draw = marks[i % len(marks)]
            palette = palettes[i % len(palettes)]
            svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240">{draw(palette[0][0], palette[1][0])}</svg>'
            concepts.append({
                "name": label if i < len(marks) else f"{label} {i // len(marks) + 1}",
                "description": f"A {inputs['personality'].lower()} take on {name}'s identity built from simple geometry.",
                "symbolism": "Clean shapes signal confidence and stay legible at any size.",
                "palette": [{"hex": h, "name": n} for h, n in palette],
                "typography": "Inter, a crisp, highly legible sans serif that pairs with any mark.",
                "svg": svg,
            })
        output = LogoOutput.model_validate({
            "brand_summary": "Simple geometric directions to react to. (Demo output: connect Claude for "
                             "custom-designed concepts.)",
            "concepts": concepts,
        })
        return self.normalize_output(output)
