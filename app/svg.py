"""Allowlist sanitizer for model-generated SVG logos.

The SVG is parsed and rebuilt from scratch: only known-safe drawing elements
and presentation attributes survive, so scripts, event handlers, external
references, embedded images and foreign content can't get through. The app
also displays SVGs through <img src="data:..."> (which never runs scripts) as a
second layer of defense.
"""

from __future__ import annotations

import base64
import re
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
MAX_SVG_CHARS = 30_000

ALLOWED_ELEMENTS = {
    "svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "text", "tspan", "defs", "linearGradient", "radialGradient", "stop", "title",
    "desc", "clipPath", "mask", "use",
}

ALLOWED_ATTRS = {
    "id", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry", "fx", "fy",
    "width", "height", "d", "points", "viewBox", "preserveAspectRatio", "transform",
    "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-linecap",
    "stroke-linejoin", "stroke-opacity", "stroke-dasharray", "stroke-dashoffset",
    "stroke-miterlimit", "opacity", "offset", "stop-color", "stop-opacity",
    "gradientUnits", "gradientTransform", "spreadMethod", "clip-path", "clip-rule",
    "mask", "maskUnits", "clipPathUnits", "font-family", "font-size", "font-weight",
    "font-style", "letter-spacing", "word-spacing", "text-anchor",
    "dominant-baseline", "alignment-baseline", "dx", "dy", "rotate", "textLength",
    "lengthAdjust", "paint-order", "vector-effect",
}

# Attributes whose value may reference another element via url(#id).
_URL_ATTRS = {"fill", "stroke", "clip-path", "mask"}
_INTERNAL_URL = re.compile(r"^\s*url\(\s*#[A-Za-z0-9_.:-]+\s*\)\s*$")
_UNSAFE_VALUE = re.compile(r"(javascript|vbscript|data)\s*:|expression\s*\(|url\s*\(|@import|[<>]", re.I)
_HEX = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


class SvgError(ValueError):
    pass


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _safe_value(attr: str, value: str) -> bool:
    if len(value) > 10_000:
        return False
    if attr in _URL_ATTRS and _INTERNAL_URL.match(value):
        return True
    return not _UNSAFE_VALUE.search(value)


def _style_to_attrs(style: str) -> dict[str, str]:
    """Turn an inline style into allowed presentation attributes."""
    out: dict[str, str] = {}
    for decl in style.split(";"):
        if ":" not in decl:
            continue
        prop, _, value = decl.partition(":")
        prop, value = prop.strip(), value.strip()
        if prop in ALLOWED_ATTRS and _safe_value(prop, value):
            out[prop] = value
    return out


def _copy(src: ET.Element) -> ET.Element | None:
    name = _local(src.tag)
    if not isinstance(src.tag, str) or name not in ALLOWED_ELEMENTS:
        return None
    if src.tag.startswith("{") and not src.tag.startswith("{" + SVG_NS + "}"):
        return None  # elements from other namespaces

    attrs: dict[str, str] = {}
    style = src.attrib.get("style")
    if style:
        attrs.update(_style_to_attrs(style))
    for raw_key, value in src.attrib.items():
        key = _local(raw_key)
        if key == "href":
            # Only same-document references, e.g. <use href="#shape">.
            if name == "use" and re.fullmatch(r"#[A-Za-z0-9_.:-]+", value.strip()):
                attrs["href"] = value.strip()
            continue
        if raw_key.startswith("{") and key != "href":
            continue  # namespaced attributes (xml:space etc.) are not needed
        if key in ALLOWED_ATTRS and _safe_value(key, value):
            attrs[key] = value

    dst = ET.Element(name, attrs)
    if name in ("text", "tspan", "title", "desc") and src.text:
        dst.text = src.text[:500]
    for child in src:
        copied = _copy(child)
        if copied is not None:
            dst.append(copied)
            if name in ("text", "tspan") and child.tail:
                copied.tail = child.tail[:500]
    return dst


def sanitize_svg(markup: str) -> str:
    """Return a cleaned, self-contained SVG string or raise SvgError."""
    if not markup or len(markup) > MAX_SVG_CHARS:
        raise SvgError("SVG is empty or too large")
    lowered = markup.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise SvgError("DTDs and entities are not allowed")
    start = lowered.find("<svg")
    end = lowered.rfind("</svg>")
    if start == -1 or end == -1:
        raise SvgError("No <svg> element found")
    markup = markup[start : end + len("</svg>")]

    try:
        root = ET.fromstring(markup)
    except ET.ParseError as exc:
        raise SvgError(f"Invalid SVG: {exc}") from exc
    if _local(root.tag) != "svg":
        raise SvgError("Root element must be <svg>")

    clean = _copy(root)
    if clean is None or len(clean) == 0:
        raise SvgError("SVG has no drawable content")

    view_box = clean.attrib.get("viewBox")
    if not view_box:
        w = re.sub(r"[^0-9.]", "", clean.attrib.get("width", "")) or "240"
        h = re.sub(r"[^0-9.]", "", clean.attrib.get("height", "")) or "240"
        clean.set("viewBox", f"0 0 {w} {h}")
        view_box = clean.attrib["viewBox"]
    # Give the root an intrinsic size (PDF rendering needs one); CSS still
    # scales it freely in the browser.
    parts = view_box.replace(",", " ").split()
    if len(parts) == 4:
        clean.set("width", parts[2])
        clean.set("height", parts[3])
    clean.set("xmlns", SVG_NS)

    return ET.tostring(clean, encoding="unicode")


def normalize_hex(value: str, default: str = "#333333") -> str:
    m = _HEX.match(value.strip())
    if not m:
        return default
    digits = m.group(1)
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    return "#" + digits.upper()


def monogram_svg(text: str, color: str = "#1F2937", accent: str = "#F59E0B") -> str:
    """A simple fallback mark used when a generated SVG can't be salvaged."""
    letters = "".join(ch for ch in text.upper() if ch.isalnum())[:2] or "AI"
    color, accent = normalize_hex(color, "#1F2937"), normalize_hex(accent, "#F59E0B")
    root = ET.Element("svg", {"xmlns": SVG_NS, "viewBox": "0 0 240 240", "width": "240", "height": "240"})
    ET.SubElement(root, "rect", {"x": "20", "y": "20", "width": "200", "height": "200", "rx": "48", "fill": color})
    ET.SubElement(root, "circle", {"cx": "176", "cy": "64", "r": "18", "fill": accent})
    label = ET.SubElement(
        root,
        "text",
        {
            "x": "120", "y": "146", "text-anchor": "middle", "fill": "#FFFFFF",
            "font-family": "Helvetica, Arial, sans-serif", "font-size": "84", "font-weight": "700",
        },
    )
    label.text = letters
    return ET.tostring(root, encoding="unicode")


def svg_data_uri(markup: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(markup.encode()).decode()
