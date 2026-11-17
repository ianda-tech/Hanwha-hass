"""Read enum lists and numeric ranges from attributes.cgi.

Nothing in here invents a range. A parameter is usable only when the
attribute tree states its options or its minimum and maximum.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

_SUBMENUS = frozenset(
    {
        "camera",
        "imageenhancements",
        "irled",
        "defog",
        "flip",
        "videoprofile",
        "wisestream",
    }
)
_CODECS = frozenset({"h264", "h265", "mjpeg", "mpeg4"})
_ENUM_SPLIT = re.compile(r"\s*[,|/]\s*")
_PARAMETER_TAGS = frozenset(
    {
        "daynightmode",
        "compensationmode",
        "wdrlevel",
        "wdrmode",
        "brightness",
        "contrast",
        "sharpness",
        "saturation",
        "defogmode",
        "defoglevel",
        "mode",
        "level",
        "horizontalflip",
        "verticalflip",
        "dnrmode",
        "dnrlevel",
        "ssnrmode",
        "ssnrlevel",
        "encodingtype",
        "resolution",
        "framerate",
        "bitrate",
        "bitratecontroltype",
        "govlength",
        "wisestream",
        "wisestreammode",
        "exposuremode",
        "agcmode",
        "agclevel",
        "shutter",
        "shutterspeed",
        "iris",
        "irismode",
    }
)


@dataclass(frozen=True)
class ParameterCapability:
    """What the camera says a setting may be."""

    submenu: str
    name: str
    options: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None

    @property
    def key(self) -> str:
        return f"{self.submenu}:{self.name}"

    @property
    def is_numeric(self) -> bool:
        return self.minimum is not None and self.maximum is not None and not self.options


def parse_capabilities(document: str) -> dict[str, ParameterCapability]:
    """Parse an attributes document into ``submenu:Name`` capabilities."""
    found: dict[str, ParameterCapability] = {}
    text = document.strip().lstrip("\ufeff")
    if not text:
        return found
    if text.lstrip().startswith("<"):
        root = _parse_root(text)
        if root is not None:
            _walk_xml(root, [], found)
        if not found:
            _walk_markup(text, found)
    _walk_lines(text, found)
    return found


def _parse_root(text: str) -> ET.Element | None:
    for candidate in (text, _strip_namespaces(text)):
        try:
            return ET.fromstring(candidate)
        except ET.ParseError:
            continue
    return None


def _strip_namespaces(text: str) -> str:
    """Drop xmlns declarations and prefixes so a partial document can parse."""
    cleaned = re.sub(r"""\sxmlns(?::[\w.-]+)?=(['"]).*?\1""", "", text)
    return re.sub(r"(</?)[\w.-]+:", r"\1", cleaned)


def _walk_xml(
    element: ET.Element,
    ancestors: list[str],
    found: dict[str, ParameterCapability],
) -> None:
    tag = _local(element.tag)
    name = _node_name(element)
    path = ancestors + [name]
    if tag.lower() in {"parameter", "attribute"} or name.lower() in _PARAMETER_TAGS:
        # The parameter's own name is not an ancestor. WiseStream would
        # otherwise be read as the wisestream submenu.
        spec = _from_parameter(element, ancestors)
        if spec is not None:
            found[spec.key] = spec
    for child in list(element):
        _walk_xml(child, path, found)


def _from_parameter(
    element: ET.Element, path: list[str]
) -> ParameterCapability | None:
    raw_name = element.attrib.get("name") or _local(element.tag)
    if raw_name == "parameter":
        return None
    submenu = _submenu_from_path(path)
    if submenu is None:
        return None
    prefixed = _codec_prefix(path)
    full_name = f"{prefixed}.{raw_name}" if prefixed else raw_name
    options = _enum_items(element)
    minimum, maximum = _limits(element)
    inline = (element.attrib.get("value") or element.attrib.get("values") or "").strip()
    if not inline and element.text and element.text.strip():
        inline = element.text.strip()
    if not options and inline:
        options, minimum, maximum = _interpret_inline(inline, minimum, maximum)
    kind = (element.attrib.get("type") or element.attrib.get("dataType") or "").lower()
    if not options and kind in {"bool", "boolean"} and minimum is None:
        options = ["True", "False"]
    if not options and minimum is None:
        return None
    return ParameterCapability(
        submenu=submenu,
        name=full_name,
        options=tuple(options),
        minimum=minimum,
        maximum=maximum,
    )


def _walk_lines(document: str, found: dict[str, ParameterCapability]) -> None:
    for raw in document.splitlines():
        line = raw.strip()
        if "=" not in line or line.startswith("<"):
            continue
        key, value = line.split("=", 1)
        parts = [part for part in key.split(".") if part]
        if len(parts) < 2:
            continue
        submenu = next((part.lower() for part in parts if part.lower() in _SUBMENUS), None)
        if submenu is None:
            continue
        leaf = parts[-2] if parts[-1].lower() in {"enum", "options", "valuelist", "min", "max"} else parts[-1]
        marker = parts[-1].lower()
        current = found.get(f"{submenu}:{leaf}")
        options = current.options if current else ()
        minimum = current.minimum if current else None
        maximum = current.maximum if current else None
        if marker in {"enum", "options", "valuelist"}:
            options = tuple(_split_enum(value))
        elif marker == "min":
            minimum = _as_float(value)
        elif marker == "max":
            maximum = _as_float(value)
        else:
            continue
        if options or (minimum is not None and maximum is not None):
            found[f"{submenu}:{leaf}"] = ParameterCapability(
                submenu=submenu,
                name=leaf,
                options=options,
                minimum=minimum,
                maximum=maximum,
            )


def _walk_markup(document: str, found: dict[str, ParameterCapability]) -> None:
    """Read ``<attribute name= type= value= min= max=>`` when the XML is broken."""
    stack: list[tuple[str, str]] = []
    for match in re.finditer(r"<(/?)([\w:.-]+)([^>]*?)(/?)>", document):
        closing, raw_tag, attrs, empty = match.groups()
        tag = raw_tag.split(":")[-1].lower()
        named = _markup_attr(attrs, "name")
        if closing:
            if stack and stack[-1][0] == tag:
                stack.pop()
            continue
        if tag in {"attribute", "parameter"} and named:
            path = [item[1] for item in stack]
            spec = _from_markup(named, attrs, path)
            if spec is not None:
                found[spec.key] = spec
        if not empty and tag in {"group", "category", "submenu", "cgi", "action"} and named:
            stack.append((tag, named))


def _from_markup(
    raw_name: str, attrs: str, path: list[str]
) -> ParameterCapability | None:
    submenu = _submenu_from_path(path)
    if submenu is None:
        submenu = _submenu_for_parameter(raw_name)
    if submenu is None:
        return None
    prefixed = _codec_prefix(path)
    full_name = f"{prefixed}.{raw_name}" if prefixed else raw_name
    minimum = _as_float(_markup_attr(attrs, "min") or "")
    maximum = _as_float(_markup_attr(attrs, "max") or "")
    inline = _markup_attr(attrs, "value") or _markup_attr(attrs, "values") or ""
    options: list[str] = []
    if inline:
        options, minimum, maximum = _interpret_inline(inline, minimum, maximum)
    kind = (_markup_attr(attrs, "type") or "").lower()
    if not options and kind in {"bool", "boolean"} and minimum is None:
        options = ["True", "False"]
    if not options and minimum is None:
        return None
    return ParameterCapability(
        submenu=submenu,
        name=full_name,
        options=tuple(options),
        minimum=minimum,
        maximum=maximum,
    )


def _markup_attr(attrs: str, name: str) -> str:
    match = re.search(
        rf"""\b{re.escape(name)}\s*=\s*(['"])(.*?)\1""",
        attrs,
        re.IGNORECASE,
    )
    if not match:
        return ""
    return match.group(2).strip()


_PARAMETER_SUBMENU = {
    "daynightmode": "camera",
    "compensationmode": "camera",
    "wdrlevel": "camera",
    "wdrmode": "camera",
    "brightness": "camera",
    "contrast": "camera",
    "sharpness": "camera",
    "saturation": "camera",
    "exposuremode": "camera",
    "defogmode": "defog",
    "defoglevel": "defog",
    "horizontalflip": "flip",
    "verticalflip": "flip",
    "encodingtype": "videoprofile",
    "resolution": "videoprofile",
    "framerate": "videoprofile",
    "bitrate": "videoprofile",
    "bitratecontroltype": "videoprofile",
    "govlength": "videoprofile",
    "wisestream": "videoprofile",
}


def _submenu_for_parameter(name: str) -> str | None:
    return _PARAMETER_SUBMENU.get(re.sub(r"[^a-z0-9]", "", name.lower()))


def _submenu_from_path(path: list[str]) -> str | None:
    for name in reversed(path):
        if name.lower() in _SUBMENUS:
            return name.lower()
    return None


def _codec_prefix(path: list[str]) -> str | None:
    for name in reversed(path):
        if name.lower() in _CODECS:
            return name.upper() if name.lower() != "mjpeg" else "MJPEG"
    return None


def _node_name(element: ET.Element) -> str:
    """Use the SUNAPI ``name`` attribute for cgi, submenu, action and parameter."""
    tag = _local(element.tag)
    named = element.attrib.get("name")
    if named and tag.lower() in {
        "cgi",
        "submenu",
        "action",
        "parameter",
        "group",
        "category",
        "attribute",
    }:
        return named
    return tag


def _enum_items(element: ET.Element) -> list[str]:
    items: list[str] = []
    for child in element.iter():
        if _local(child.tag).lower() in {
            "item",
            "option",
            "value",
            "enumerationitem",
            "entry",
        }:
            text = (child.text or "").strip() or child.attrib.get("value", "").strip()
            if text and text not in items:
                items.append(text)
    return items


def _limits(element: ET.Element) -> tuple[float | None, float | None]:
    minimum = _number_child(element, "minimum") or _number_attr(element, "min")
    maximum = _number_child(element, "maximum") or _number_attr(element, "max")
    for child in element.iter():
        for key, value in child.attrib.items():
            if key.lower() == "min" and minimum is None:
                minimum = _as_float(value)
            elif key.lower() == "max" and maximum is None:
                maximum = _as_float(value)
    return minimum, maximum


def _number_child(element: ET.Element, name: str) -> float | None:
    for child in element.iter():
        if _local(child.tag).lower() == name and child.text:
            return _as_float(child.text)
    return None


def _number_attr(element: ET.Element, name: str) -> float | None:
    for key, value in element.attrib.items():
        if key.lower() == name:
            return _as_float(value)
    return None


def _interpret_inline(
    text: str, minimum: float | None, maximum: float | None
) -> tuple[list[str], float | None, float | None]:
    if "~" in text and "," not in text:
        left, right = text.split("~", 1)
        return [], _as_float(left) or minimum, _as_float(right) or maximum
    parts = _split_enum(text)
    if len(parts) == 2:
        low, high = _as_float(parts[0]), _as_float(parts[1])
        if low is not None and high is not None and low < high and _numeric(parts[0]):
            return [], low, high
    if len(parts) >= 2:
        return parts, minimum, maximum
    return [], minimum, maximum


def _split_enum(value: str) -> list[str]:
    return [part.strip() for part in _ENUM_SPLIT.split(value) if part.strip()]


def _as_float(value: str) -> float | None:
    try:
        return float(value.strip())
    except (TypeError, ValueError):
        return None


def _numeric(value: str) -> bool:
    try:
        float(value.strip())
    except ValueError:
        return False
    return True


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]
