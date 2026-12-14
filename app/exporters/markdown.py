from __future__ import annotations

from ..blocks import Block


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(blocks: list[Block]) -> str:
    out: list[str] = []
    for b in blocks:
        if b.kind == "title":
            out.append(f"# {b.text}")
            if b.subtitle:
                out.append(f"**{b.subtitle}**")
        elif b.kind == "contact":
            out.append(" · ".join(b.items))
        elif b.kind == "section":
            out.append(f"## {b.text}")
        elif b.kind == "entry":
            line = f"### {b.title}"
            if b.subtitle:
                line += f" - {b.subtitle}"
            out.append(line)
            if b.meta:
                out.append(f"*{b.meta}*")
        elif b.kind == "paragraph":
            text = b.text.replace("\n", "  \n")
            out.append(f"*{text}*" if b.style == "muted" else text)
        elif b.kind == "bullets":
            out.append("\n".join(f"- {item}" for item in b.items))
        elif b.kind == "table":
            rows = [b.headers, ["---"] * len(b.headers), *b.rows]
            out.append("\n".join("| " + " | ".join(_cell(c) for c in row) + " |" for row in rows))
        elif b.kind == "swatches":
            out.append("Palette: " + ", ".join(f"{name} `{hex_}`" for hex_, name in b.colors))
        elif b.kind == "svg":
            out.append(f"*[Logo: {b.caption} - see the SVG file]*")
        elif b.kind == "notice":
            out.append(f"> {b.text}")
    return "\n\n".join(out).strip() + "\n"
