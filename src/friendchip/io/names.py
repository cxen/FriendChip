"""The one filter for a configured list of names (positions, channels, splits).

Stdlib-only and below `runners._helpers`, so the lower layers (`io.splits`,
`stages.reports`) clean a selection by the same rule as the runners and the webapp;
`_helpers.scope` re-exports it as `name_list`.
"""

from __future__ import annotations

import re
from typing import Any


def name_list(raw: object) -> list[str]:
    """A configured list of names — positions, channels — as clean strings.

    The ONE filter for "which names did the user select". A list or tuple, each
    item stripped; ``None`` and blank items dropped; anything that is not a list
    is no selection at all. The webapp used ``if str(x)``, which lets ``None``
    through as the name ``"None"``, while the runners used ``if x``, which drops
    it — so the webapp could validate a selection by a different rule than the
    runner then read it by — the shape of an earlier colour-validator bug.

    Args:
        raw: The configured value, e.g. ``positions.selected``. A list or tuple is read
            item by item; any other value gives an empty list.
    """
    if not isinstance(raw, (list, tuple)):
        return []
    return [s for s in (str(x).strip() for x in raw if x is not None) if s]


def parse_position_index(pos_name: object) -> int | None:
    """The number of a position name: ``'Pos03'`` → 3, ``'Pos04-02'`` → 10402.

    The only parser for a position name. It reads the digits at the end
    of the name, and ``None`` when there are none.

    A chamber's name (``PosNN-kk``) gives its own number, `chamber_number`,
    never that of its image or of another position. A ``-`` ending that no chamber has
    (``Pos100-02``) is ``None``.

    A column of position numbers with one blank cell is read as floats, so ``"2.0"`` is
    position 2. A fraction such as ``"1.5"`` is ``None``. ``Pos02.2`` is
    not a bare number, and its last digits give 2.

    `_helpers.scope.position_numbers` reads a whole column in the same way.

    Args:
        pos_name: A position name such as ``"Pos03"``; any value is read through
            ``str()`` and stripped, so an int, a float and its text also parse.
    """
    text = str(pos_name).strip()
    dashed = _DASHED_NAME.search(text)
    if dashed is not None:
        return chamber_number(int(dashed.group(1)), int(dashed.group(2)))
    decimal = _DECIMAL_NUMBER.fullmatch(text)
    if decimal is not None:
        return None if decimal.group(2).strip("0") else int(decimal.group(1))
    m = re.search(r"(\d+)$", text)
    return int(m.group(1)) if m else None


#: Several chambers on one image. Chamber k (1 to 99) of
#: acquired position NN (1 to 99) is named ``PosNN-kk`` (``Pos04-02``) in its
#: folders, file names, config keys and every figure, and numbered
#: CHAMBER_NUMBER_OFFSET + NN x CHAMBER_NUMBER_BASE + k (10402) in every integer
#: column and the sample sheet. A dash, not ``_``, which separates the sections
#: of a file name (``Pos04-02_track_3.png``); k padded, so ``ls``, a plain sort
#: and a file browser's natural sort all list a chamber right after its image.
#: The offset puts every chamber's number above any acquisition's (bio2tiff
#: refuses one with that many positions), so the name and the number convert
#: by arithmetic alone, with no config: a door that needed one would spell a
#: chamber wrong, silently, wherever none was at hand.
CHAMBER_NUMBER_BASE = 100
CHAMBER_NUMBER_OFFSET = 10000
#: The most chambers one image can be cut into: k runs 1 to this.
MAX_CHAMBERS_PER_IMAGE = CHAMBER_NUMBER_BASE - 1
#: The highest acquired position number an image with chambers can have.
MAX_CHAMBERED_IMAGE = CHAMBER_NUMBER_BASE - 1
#: A name ending in ``Pos<digits>-<digits>``: a chamber's, or no position.
_DASHED_NAME = re.compile(r"(?i)pos(?:ition)?\s*(\d+)-(\d+)$")
#: A bare decimal number (``"2.0"``): a position number a float column wrote.
_DECIMAL_NUMBER = re.compile(r"(\d+)\.(\d+)")


def chamber_number(image: int, k: int) -> int | None:
    """The position number of chamber ``k`` of image ``image``, or ``None``.

    ``chamber_number(4, 2)`` is 10402. ``None`` when either is out of range (an
    image 1 to `MAX_CHAMBERED_IMAGE`, a chamber 1 to `MAX_CHAMBERS_PER_IMAGE`), so
    a malformed name is no number rather than another position's.

    Args:
        image: The acquired position's number.
        k: The chamber's number on that image.
    """
    if not (
        0 < int(image) <= MAX_CHAMBERED_IMAGE and 0 < int(k) <= MAX_CHAMBERS_PER_IMAGE
    ):
        return None
    return CHAMBER_NUMBER_OFFSET + int(image) * CHAMBER_NUMBER_BASE + int(k)


def chamber_parts(number: Any) -> tuple[int, int] | None:
    """``(image, k)`` for a chamber's position number (10402 → ``(4, 2)``), else ``None``.

    Args:
        number: A position number (anything ``int()`` accepts); a non-number is
            ``None``.
    """
    try:
        n = int(number)
    except (TypeError, ValueError):
        return None
    image, k = divmod(n - CHAMBER_NUMBER_OFFSET, CHAMBER_NUMBER_BASE)
    if n < CHAMBER_NUMBER_OFFSET or chamber_number(image, k) != n:
        return None
    return image, k


def position_name(number: Any) -> str:
    """THE name of position ``number``: ``PosNN``, or ``PosNN-kk`` for a chamber.

    ``3`` → ``"Pos03"``, ``150`` → ``"Pos150"``, ``10402`` → ``"Pos04-02"``. The
    inverse of `parse_position_index`; every name spelt from a number goes
    through here.

    Args:
        number: A position number (anything ``int()`` accepts).
    """
    n = int(number)
    parts = chamber_parts(n)
    if parts is not None:
        return f"Pos{parts[0]:02d}-{parts[1]:02d}"
    return f"Pos{n:02d}"
