"""CSS colour parsing — the ONE door for reading a colour string.

Stdlib-only (`colorsys`, `math`, `re`), so it imports as cheaply as `scope` and
costs nothing to reach from either side of the app.

It lives here rather than in `movies.py` because it has two callers that must
agree: the runner that RENDERS a colour and the webapp that VALIDATES one on the
way into the config. When those two disagreed the webapp's check was
`colour.startswith("#")` — so a typed `rgba(255,0,0,0.5)` was rewritten to
`#ffffff` on save, and the value the user chose was gone before the renderer ever
saw it. A single parser is what makes "the UI accepts exactly what the renderer
understands" a fact rather than a convention.
"""

from __future__ import annotations

import colorsys
import logging
import math
import re
from typing import Any

logger = logging.getLogger(__name__)

# The CSS named colours, so a hand-edited config may say `white` where it means
# `#FFFFFF`. Data, not logic: `parse_colour` is the only reader.
_NAMED_COLOURS: dict[str, str] = {
    "aliceblue": "#f0f8ff",
    "antiquewhite": "#faebd7",
    "aqua": "#00ffff",
    "aquamarine": "#7fffd4",
    "azure": "#f0ffff",
    "beige": "#f5f5dc",
    "bisque": "#ffe4c4",
    "black": "#000000",
    "blanchedalmond": "#ffebcd",
    "blue": "#0000ff",
    "blueviolet": "#8a2be2",
    "brown": "#a52a2a",
    "burlywood": "#deb887",
    "cadetblue": "#5f9ea0",
    "chartreuse": "#7fff00",
    "chocolate": "#d2691e",
    "coral": "#ff7f50",
    "cornflowerblue": "#6495ed",
    "cornsilk": "#fff8dc",
    "crimson": "#dc143c",
    "cyan": "#00ffff",
    "darkblue": "#00008b",
    "darkcyan": "#008b8b",
    "darkgoldenrod": "#b8860b",
    "darkgray": "#a9a9a9",
    "darkgreen": "#006400",
    "darkgrey": "#a9a9a9",
    "darkkhaki": "#bdb76b",
    "darkmagenta": "#8b008b",
    "darkolivegreen": "#556b2f",
    "darkorange": "#ff8c00",
    "darkorchid": "#9932cc",
    "darkred": "#8b0000",
    "darksalmon": "#e9967a",
    "darkseagreen": "#8fbc8f",
    "darkslateblue": "#483d8b",
    "darkslategray": "#2f4f4f",
    "darkslategrey": "#2f4f4f",
    "darkturquoise": "#00ced1",
    "darkviolet": "#9400d3",
    "deeppink": "#ff1493",
    "deepskyblue": "#00bfff",
    "dimgray": "#696969",
    "dimgrey": "#696969",
    "dodgerblue": "#1e90ff",
    "firebrick": "#b22222",
    "floralwhite": "#fffaf0",
    "forestgreen": "#228b22",
    "fuchsia": "#ff00ff",
    "gainsboro": "#dcdcdc",
    "ghostwhite": "#f8f8ff",
    "gold": "#ffd700",
    "goldenrod": "#daa520",
    "gray": "#808080",
    "green": "#008000",
    "greenyellow": "#adff2f",
    "grey": "#808080",
    "honeydew": "#f0fff0",
    "hotpink": "#ff69b4",
    "indianred": "#cd5c5c",
    "indigo": "#4b0082",
    "ivory": "#fffff0",
    "khaki": "#f0e68c",
    "lavender": "#e6e6fa",
    "lavenderblush": "#fff0f5",
    "lawngreen": "#7cfc00",
    "lemonchiffon": "#fffacd",
    "lightblue": "#add8e6",
    "lightcoral": "#f08080",
    "lightcyan": "#e0ffff",
    "lightgoldenrodyellow": "#fafad2",
    "lightgray": "#d3d3d3",
    "lightgreen": "#90ee90",
    "lightgrey": "#d3d3d3",
    "lightpink": "#ffb6c1",
    "lightsalmon": "#ffa07a",
    "lightseagreen": "#20b2aa",
    "lightskyblue": "#87cefa",
    "lightslategray": "#778899",
    "lightslategrey": "#778899",
    "lightsteelblue": "#b0c4de",
    "lightyellow": "#ffffe0",
    "lime": "#00ff00",
    "limegreen": "#32cd32",
    "linen": "#faf0e6",
    "magenta": "#ff00ff",
    "maroon": "#800000",
    "mediumaquamarine": "#66cdaa",
    "mediumblue": "#0000cd",
    "mediumorchid": "#ba55d3",
    "mediumpurple": "#9370db",
    "mediumseagreen": "#3cb371",
    "mediumslateblue": "#7b68ee",
    "mediumspringgreen": "#00fa9a",
    "mediumturquoise": "#48d1cc",
    "mediumvioletred": "#c71585",
    "midnightblue": "#191970",
    "mintcream": "#f5fffa",
    "mistyrose": "#ffe4e1",
    "moccasin": "#ffe4b5",
    "navajowhite": "#ffdead",
    "navy": "#000080",
    "oldlace": "#fdf5e6",
    "olive": "#808000",
    "olivedrab": "#6b8e23",
    "orange": "#ffa500",
    "orangered": "#ff4500",
    "orchid": "#da70d6",
    "palegoldenrod": "#eee8aa",
    "palegreen": "#98fb98",
    "paleturquoise": "#afeeee",
    "palevioletred": "#db7093",
    "papayawhip": "#ffefd5",
    "peachpuff": "#ffdab9",
    "peru": "#cd853f",
    "pink": "#ffc0cb",
    "plum": "#dda0dd",
    "powderblue": "#b0e0e6",
    "purple": "#800080",
    "rebeccapurple": "#663399",
    "red": "#ff0000",
    "rosybrown": "#bc8f8f",
    "royalblue": "#4169e1",
    "saddlebrown": "#8b4513",
    "salmon": "#fa8072",
    "sandybrown": "#f4a460",
    "seagreen": "#2e8b57",
    "seashell": "#fff5ee",
    "sienna": "#a0522d",
    "silver": "#c0c0c0",
    "skyblue": "#87ceeb",
    "slateblue": "#6a5acd",
    "slategray": "#708090",
    "slategrey": "#708090",
    "snow": "#fffafa",
    "springgreen": "#00ff7f",
    "steelblue": "#4682b4",
    "tan": "#d2b48c",
    "teal": "#008080",
    "thistle": "#d8bfd8",
    "tomato": "#ff6347",
    "turquoise": "#40e0d0",
    "violet": "#ee82ee",
    "wheat": "#f5deb3",
    "white": "#ffffff",
    "whitesmoke": "#f5f5f5",
    "yellow": "#ffff00",
    "yellowgreen": "#9acd32",
}

# `rgb(…)` / `hsl(…)` / `hwb(…)` and their `a`-suffixed legacy spellings.
_COLOUR_FUNC_RE = re.compile(r"(rgba?|hsla?|hwb)\(([^()]*)\)")
_HEX_BODY_RE = re.compile(r"[0-9a-f]+")
# "grad" ends with "rad", so the longest unit must be tested first.
_ANGLE_UNITS: tuple[tuple[str, float], ...] = (
    ("turn", 360.0),
    ("grad", 0.9),
    ("deg", 1.0),
    ("rad", 180.0 / math.pi),
)


def _unit(value: float) -> float:
    """Clamp to 0-1 — a CSS component out of range is clipped, not refused."""
    return min(1.0, max(0.0, value))


def _css_number(token: str, *, full_scale: float) -> float | None:
    """A CSS number or percentage as a 0-1 fraction, or ``None`` if unreadable.

    `full_scale` is the bare-number value that means 1.0 (255 for an sRGB
    component, 1 for an alpha); a percentage ignores it by definition.
    """
    text = token.strip()
    if not text:
        return None
    try:
        if text.endswith("%"):
            return float(text[:-1]) / 100.0
        return float(text) / full_scale
    except ValueError:
        return None


def _css_angle_turns(token: str) -> float | None:
    """A CSS angle as a fraction of a full turn, or ``None`` if unreadable."""
    text = token.strip()
    for unit, degrees_per_unit in _ANGLE_UNITS:
        if text.endswith(unit):
            try:
                return float(text[: -len(unit)]) * degrees_per_unit / 360.0
            except ValueError:
                return None
    try:
        return float(text) / 360.0
    except ValueError:
        return None


def _split_colour_components(body: str) -> tuple[list[str], str | None] | None:
    """``([c1, c2, c3], alpha)`` from a colour function's argument list.

    Handles both CSS syntaxes in one place: the legacy comma form
    (`rgba(255, 0, 0, 0.5)`) and the modern space form with a slashed alpha
    (`rgb(255 0 0 / 50%)`).
    """
    if "/" in body:
        head, _, tail = body.partition("/")
        if "/" in tail:
            return None
        alpha: str | None = tail.strip() or None
        components = head.replace(",", " ").split()
    else:
        components = body.replace(",", " ").split()
        alpha = components.pop() if len(components) == 4 else None
    if len(components) != 3:
        return None
    return components, alpha


def _hue_to_rgb(turns: float) -> tuple[float, float, float]:
    """Fully-saturated sRGB for a hue, hue given in turns."""
    return colorsys.hls_to_rgb(turns % 1.0, 0.5, 1.0)


def parse_colour(value: Any) -> tuple[float, float, float, float] | None:
    """``(r, g, b, a)`` in 0-1 from any CSS colour form, ``None`` if unreadable.

    The ONE door for reading a colour in this module. It accepts what a person
    can reasonably type and what a browser can emit: 3-, 4-, 6- and 8-digit hex
    with an optional `#`, `rgb()`/`rgba()`, `hsl()`/`hsla()` and `hwb()` in both
    the legacy comma syntax and the modern space-plus-slashed-alpha syntax, the
    CSS named colours, and `transparent`.

    It answers ``None`` — never a colour — for anything it cannot read, because
    what an unreadable colour MEANS is the caller's decision, not the parser's.
    `movies._hex_to_rgb` used to answer WHITE for any string that was not exactly six
    hex digits, so an `#RRGGBBAA` value did not merely lose its alpha: it turned
    the channel white, which is the loudest possible wrong answer and silent.
    Nothing may reach that fallback again without saying so.

    Args:
        value: The colour as typed or emitted; anything that is not a string reads
            as unreadable.
    """
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text:
        return None
    if text == "transparent":
        return (0.0, 0.0, 0.0, 0.0)
    text = _NAMED_COLOURS.get(text, text)

    if text.startswith("#"):
        # A leading `#` says "hex" — never fall through and guess something else.
        return _parse_hex_body(text[1:])
    if _HEX_BODY_RE.fullmatch(text) and len(text) in (6, 8):
        # A bare body is accepted only at full length: `#abc` is a colour, but a
        # bare `abc` is far more likely to be a typo than a shorthand.
        return _parse_hex_body(text)

    match = _COLOUR_FUNC_RE.fullmatch(text)
    if match is None:
        return None
    split = _split_colour_components(match.group(2))
    if split is None:
        return None
    components, alpha_token = split

    alpha = 1.0
    if alpha_token is not None:
        parsed_alpha = _css_number(alpha_token, full_scale=1.0)
        if parsed_alpha is None:
            return None
        alpha = _unit(parsed_alpha)

    kind = match.group(1).rstrip("a") if match.group(1) != "hwb" else "hwb"
    if kind == "rgb":
        raw_r, raw_g, raw_b = (_css_number(c, full_scale=255.0) for c in components)
        if raw_r is None or raw_g is None or raw_b is None:
            return None
        return (_unit(raw_r), _unit(raw_g), _unit(raw_b), alpha)

    hue = _css_angle_turns(components[0])
    raw_first, raw_second = (_css_number(c, full_scale=100.0) for c in components[1:])
    if hue is None or raw_first is None or raw_second is None:
        return None
    first, second = _unit(raw_first), _unit(raw_second)
    if kind == "hsl":
        r, g, b = colorsys.hls_to_rgb(hue % 1.0, second, first)
        return (r, g, b, alpha)
    # hwb: whiteness and blackness mix into the pure hue.
    white, black = first, second
    if white + black >= 1.0:
        grey = white / (white + black)
        return (grey, grey, grey, alpha)
    r, g, b = _hue_to_rgb(hue)
    span = 1.0 - white - black
    return (r * span + white, g * span + white, b * span + white, alpha)


def _parse_hex_body(body: str) -> tuple[float, float, float, float] | None:
    """A 3-, 4-, 6- or 8-digit hex body (no `#`) as ``(r, g, b, a)``, else `None`.

    Every character is checked as a hex digit before `int(..., 16)` reads a pair:
    `int` raises on ``gg``, and takes a sign or a space, so ``#gggggg`` crashed a
    save and ``#+f+f+f`` was read as a grey.
    """
    if not _HEX_BODY_RE.fullmatch(body):
        return None
    if len(body) in (3, 4):
        body = "".join(ch * 2 for ch in body)
    if len(body) not in (6, 8):
        return None
    pairs = [int(body[i : i + 2], 16) / 255.0 for i in range(0, len(body), 2)]
    r, g, b = pairs[0], pairs[1], pairs[2]
    return (r, g, b, pairs[3] if len(pairs) == 4 else 1.0)


_WARNED_COLOURS: set[tuple[str, str]] = set()


def colour_rgba(
    colour: Any, *, where: str = "colour"
) -> tuple[float, float, float, float]:
    """`parse_colour` with a fallback to opaque white, said out loud.

    The white fallback is kept because a movie that renders is worth more than a
    movie that raises, but it is now announced. See `parse_colour`.

    Args:
        colour: Any value `parse_colour` accepts.
        where: What the colour belongs to, named in the warning (once per distinct
            value and place).
    """
    parsed = parse_colour(colour)
    if parsed is None:
        # Once per distinct value: this runs per channel per FRAME, and a warning
        # repeated 600 times is one a reader scrolls past.
        key = (where, repr(colour))
        if key in _WARNED_COLOURS:
            return (1.0, 1.0, 1.0, 1.0)
        _WARNED_COLOURS.add(key)
        logger.warning(
            "%s: unreadable colour %r — falling back to opaque white. Accepted: "
            "#RGB/#RGBA/#RRGGBB/#RRGGBBAA, rgb()/rgba(), hsl()/hsla(), hwb(), "
            "a CSS colour name, or transparent.",
            where,
            colour,
        )
        return (1.0, 1.0, 1.0, 1.0)
    return parsed


def format_colour_hex(r: float, g: float, b: float, a: float = 1.0) -> str:
    """``#RRGGBB``, or ``#RRGGBBAA`` when the colour is not fully opaque.

    The alpha digits are omitted at full opacity so a round-trip through here
    leaves an ordinary six-digit colour exactly as long as it was.

    Args:
        r: Red, 0-1 (clipped).
        g: Green, 0-1 (clipped).
        b: Blue, 0-1 (clipped).
        a: Alpha, 0-1 (clipped); 1 writes no alpha digits.
    """
    head = f"#{round(_unit(r) * 255):02X}{round(_unit(g) * 255):02X}{round(_unit(b) * 255):02X}"
    return head if a >= 1.0 else head + f"{round(_unit(a) * 255):02X}"
