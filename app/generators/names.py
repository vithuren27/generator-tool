from __future__ import annotations

import csv
import io
import re
from typing import Any

from pydantic import BaseModel
from pydantic import Field as PField

from ..blocks import Entry, Notice, Paragraph, Section, Title
from .base import ExportFile, Field, Generator, tagged

NAME_STYLES = ["Invented", "Compound", "Real word", "Metaphor", "Descriptive", "Acronym"]


class NameIdea(BaseModel):
    name: str
    tagline: str = PField(description="A short tagline that pairs with the name")
    rationale: str = PField(description="One sentence on why the name works")
    category: str = PField(description="Naming style, one of: " + ", ".join(NAME_STYLES))
    domain_ideas: list[str] = PField(
        description="1-3 domain name suggestions (availability unchecked); empty list when not relevant"
    )


class NamesOutput(BaseModel):
    summary: str = PField(description="1-2 sentences on the naming direction taken")
    ideas: list[NameIdea]


class NameGenerator(Generator):
    id = "names"
    name = "Name Idea Generator"
    tagline = "Brandable names for businesses, products, apps and more."
    description = (
        "Describe what you're naming and the feeling you want. Get a shortlist of "
        "distinctive names with taglines, rationale and domain ideas."
    )
    icon = "names"
    output_model = NamesOutput
    export_formats = ("pdf", "csv", "md")
    submit_label = "Generate names"

    fields = (
        Field("subject", "What are you naming?", kind="select", half=True, default="Business or brand",
              options=("Business or brand", "Product", "App or software", "Podcast or channel", "Event", "Pet", "Other")),
        Field("style", "Style", kind="select", half=True, default="Modern & minimal",
              options=("Modern & minimal", "Playful", "Premium / luxury", "Techy", "Classic & trustworthy", "Bold")),
        Field("description", "Describe it", kind="textarea", required=True, max_length=3000, rows=5,
              placeholder="A subscription service delivering single-origin coffee from small farms...",
              help="What it is, who it's for and what makes it different."),
        Field("keywords", "Words or themes to draw on", max_length=300, half=True, placeholder="sunrise, craft, origin"),
        Field("avoid", "Words to avoid", max_length=300, half=True, placeholder="bean, brew"),
        Field("count", "How many ideas?", kind="select", options=("10", "20", "30"), default="20"),
    )

    system_prompt = """You are a senior brand naming strategist.

Rules:
- Return exactly the number of ideas requested, each one distinct.
- Mix naming styles (invented, compound, real word, metaphor, descriptive, acronym) unless the brief suggests otherwise.
- Names are short (1-3 words), easy to say and spell, and fit the requested style.
- Avoid names of well-known existing brands or trademarks, and any word the user wants to avoid.
- Domain ideas are only suggestions (.com, .co, .app, a prefix such as "get" or "try"). You cannot check availability, so never claim a domain is available.
- For pets, events, or anything where a domain makes no sense, return an empty domain_ideas list.
- Each rationale is one sentence."""

    def build_prompt(self, inputs: dict[str, Any]) -> str:
        return (
            f"Generate {inputs['count']} name ideas for a {inputs['subject'].lower()}. "
            f"Style: {inputs['style']}.\n\n"
            + tagged("description", inputs["description"])
            + tagged("words_to_draw_on", inputs.get("keywords"))
            + tagged("words_to_avoid", inputs.get("avoid"))
        )

    def title(self, inputs: dict[str, Any], output: dict[str, Any]) -> str:
        snippet = re.sub(r"\s+", " ", inputs["description"]).strip()
        if len(snippet) > 48:
            snippet = snippet[:48].rsplit(" ", 1)[0] + "..."
        return f"Name ideas - {snippet}"

    def blocks(self, inputs: dict[str, Any], output: dict[str, Any]):
        blocks: list = [
            Title("Name ideas", f"{inputs['subject']} · {inputs['style']}"),
            Paragraph(output["summary"]),
            Section(f"{len(output['ideas'])} ideas"),
        ]
        for idea in output["ideas"]:
            blocks.append(Entry(idea["name"], idea["tagline"], idea["category"]))
            blocks.append(Paragraph(idea["rationale"], "muted"))
            if idea["domain_ideas"]:
                blocks.append(Paragraph("Domain ideas: " + ", ".join(idea["domain_ideas"]), "small"))
        blocks.append(Notice("Name, domain and trademark availability hasn't been checked. Search before you commit."))
        return blocks

    def custom_export(self, fmt, inputs, output, title):
        if fmt != "csv":
            return None
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["Name", "Tagline", "Style", "Rationale", "Domain ideas"])
        for idea in output["ideas"]:
            writer.writerow([idea["name"], idea["tagline"], idea["category"], idea["rationale"],
                             " ".join(idea["domain_ideas"])])
        return ExportFile(buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", "csv")

    def demo_output(self, inputs: dict[str, Any]) -> dict[str, Any]:
        words = [w.strip().lower() for w in re.split(r"[,\s]+", inputs.get("keywords") or "") if len(w.strip()) > 2]
        if not words:
            words = [w.lower() for w in re.findall(r"[A-Za-z]{4,}", inputs["description"])][:6] or ["nova", "bright"]
        avoid = {w.strip().lower() for w in (inputs.get("avoid") or "").split(",") if w.strip()}
        suffixes = ["ly", "io", "wise", "hub", "lab", "nest", "craft", "loop", "spark", "able"]
        prefixes = ["true", "bright", "north", "kin", "every", "open"]
        ideas, seen = [], set()
        i = 0
        while len(ideas) < int(inputs["count"]) and i < 200:
            base = words[i % len(words)]
            if i % 2 == 0:
                name = (base[:6] + suffixes[i % len(suffixes)]).capitalize()
                category = "Invented"
            else:
                name = prefixes[i % len(prefixes)].capitalize() + base.capitalize()
                category = "Compound"
            i += 1
            if name.lower() in seen or any(a in name.lower() for a in avoid):
                continue
            seen.add(name.lower())
            domains = [] if inputs["subject"] in ("Pet", "Event") else [f"{name.lower()}.com", f"get{name.lower()}.co"]
            ideas.append({"name": name, "tagline": f"{base.capitalize()}, made simple.",
                          "rationale": f"Builds on '{base}' with a short, memorable ending.",
                          "category": category, "domain_ideas": domains})
        return {"summary": "Short, sayable names built from your themes. (Demo output: connect Claude for "
                           "creative, strategic suggestions.)", "ideas": ideas}
