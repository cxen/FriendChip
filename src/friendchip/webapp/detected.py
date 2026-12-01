"""What the experiment's own metadata says, for the UI to SHOW — never to save.

The webapp had no reader for this at all, and the consequence was not a missing
convenience: the runners *do* read the sheet, so the two disagreed and the UI was
the wrong one. On a Prototroph + Auxotroph experiment the Movies section showed
"Default (P=white, GFP=green, mCherry=red)" while `movies.py` was already drawing
that position purple/yellow from a per-position preset that OUTRANKS
`movies.colour_preset`. A control whose displayed value is not the effective
value is the status-record defect this codebase keeps banning, wearing a colour
swatch — and it is correct-looking English, so review never catches it.

**This never goes into the config.** It is returned beside it, and the client
treats it as a fallback for display. Writing a derived value into
`friendchip_config.json` would freeze it: a later correction to `Metadata.txt`
would then be silently ignored, and the frozen copy would outrank the sheet at
render time — turning a read-only inference into a stored user choice nobody
made. Same reason `.friendchip/reports/` may not drive resume ([INV-21]).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from friendchip.runners._helpers import (
    COLOUR_PRESETS,
    culture_roles,
    experiment_colour_preset,
    fluorescence_is_expression,
    is_coculture,
)


def _expression(config: dict[str, Any] | None) -> bool:
    """The reporter switch for a hint: a quoted value, which every stage refuses,
    is read as off after one warning, never raised."""
    return bool(config) and fluorescence_is_expression(config or {}, invalid=False)


def detected_settings(
    source_dir: Path | str | None, config: dict[str, Any] | None
) -> dict[str, Any]:
    """Metadata-derived UI defaults. Always a dict; never raises.

    ``config`` matters and must be passed: without it `load_factors` has no
    channel list, so a PACKED culture column ("Prototroph + Auxotroph") cannot be
    split per channel and no role binding is visible — the reader then reports
    nothing on the current Metadata.txt schema.

    Args:
        source_dir: The experiment's source directory, holding ``Metadata.txt``;
            None returns the empty defaults.
        config: The experiment config (copied, not modified), for its channel
            list; None reads the sheet without one.
    """
    empty: dict[str, Any] = {
        "colour_preset": None, "movies_colour_preset": None,
        "channel_colours": {}, "is_coculture": None, "source": None,
        "movies_expression": _expression(config),
    }
    if source_dir is None:
        return empty
    try:
        roles_by_pos = culture_roles(Path(source_dir), dict(config) if config else None)
        style = experiment_colour_preset(Path(source_dir), dict(config) if config else None)
    except Exception:  # noqa: BLE001 - besteffort
        # A UI hint may never take the page down. No metadata, an unreadable
        # sheet and a schema this reader does not know all mean the same thing
        # here: say nothing and let the saved config stand.
        return empty
    table = getattr(style, "table", None) or {}
    if not roles_by_pos or not table:
        return empty
    # The experiment's identity from the one door, over EVERY position (the majority
    # style `experiment_colour_preset` warns about when they disagree) — it used to be
    # the first position's alone. The renderer draws each position from its own sheet
    # row; this is what the tab shows by default. A vocabulary no preset names
    # ("custom") has no preset button but still carries its colours, which the tab shows
    # instead of a fluorophore guess.
    preset = str(style) if str(style) in COLOUR_PRESETS else None
    # A reporter experiment's movie keeps each channel's fluorophore colour: the
    # renderer leaves the sheet's role colours out in `movies._movie_position_styles`,
    # so the Movies tab's hint must too; growth figures still read the role.
    expression = _expression(config)
    return {
        "colour_preset": preset,
        # One vocabulary since schema v8: the Movies tab spells presets as the
        # renderer does, so the two keys carry the same value, except under
        # fluorescence_is_expression, where the movie hint is left empty.
        "movies_colour_preset": None if expression else preset,
        "channel_colours": {} if expression else {
            str(ch): str(m.get("color") or "") for ch, m in table.items()
        },
        "movies_expression": expression,
        # A monoculture prototroph keeps the ProtAux colours by design, so the
        # preset alone cannot answer "are there two strains here?".
        "is_coculture": any(is_coculture(r) for r in roles_by_pos.values()),
        "source": "Metadata.txt",
    }
