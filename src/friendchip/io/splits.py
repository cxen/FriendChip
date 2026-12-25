"""Utilities for split-label discovery and path management.

Ported from the equivalent helpers in ``Python scripts/helper_functions.py``.
Used by the growth-analysis runner family.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from friendchip.io.names import name_list, parse_position_index

ROOT_SPLIT_TOKEN = "__root__"
ROOT_SPLIT_LABEL = "Root (no splits)"

# Directory name written by the lineage runner alongside tracking_output/.
LINEAGE_DIR_NAME = "lineage"
#: Tracking's own output directory under a channel dir (spelled once; scope re-exports).
TRACKING_OUTPUT_DIR = "tracking_output"
#: The record tracking writes beside a split's `TRACKING_OUTPUT_DIR` (its split
#: label, files and fingerprints).
TRACKING_MANIFEST_NAME = "tracking_manifest.json"
#: The record lineage writes inside each `LINEAGE_DIR_NAME` (frame numbering, counts
#: and, on a tree tracked over the whole movie, the layout marker).
LINEAGE_MANIFEST_NAME = "lineage_manifest.json"
#: The layout marker's keys, in `TRACKING_MANIFEST_NAME` and
#: `LINEAGE_MANIFEST_NAME`: the ``layout`` key holds `WHOLE_MOVIE_LAYOUT` or
#: `PER_SPLIT_LAYOUT`, and ``span`` the ``[first, last]`` absolute frames a
#: whole-movie tree covers.
LAYOUT_KEY = "layout"
SPAN_KEY = "span"
#: One tree per channel, tracked once over the declared split hull, at the channel
#: root (``Tracking/PosNN/<Channel>/{tracking_output,lineage}/``).
WHOLE_MOVIE_LAYOUT = "whole_movie"
#: One tree per split (``Tracking/PosNN/<Channel>/<split>/...``), or the unsplit run
#: at the channel root: every tree without the marker.
PER_SPLIT_LAYOUT = "per_split"
#: Where a ``--test`` run writes ([INV-24]). Under a tracking channel dir it is
#: ``lineage --test``'s tree on an unsplit experiment
#: (``Tracking/PosNN/<Channel>/Verifications/lineage/``), which sits exactly where a
#: split would; the split walkers took it for a split named "Verifications" until
#: it joined `CHANNEL_SPLIT_EXCLUDES`.
VERIFICATIONS_DIR_NAME = "Verifications"
#: Subdirectories under a channel dir that are NOT split directories — the ONE set
#: every split walker uses (`_discover_midap_dirs` had its own,
#: which disagreed on tracking_output_backup, masks and meta).
CHANNEL_SPLIT_EXCLUDES = frozenset(
    {
        LINEAGE_DIR_NAME,
        TRACKING_OUTPUT_DIR,
        "tracking_output_backup",
        "masks",
        VERIFICATIONS_DIR_NAME,
    }
)
#: Folder names a split may not have: every name a split walker skips under a
#: channel dir — `CHANNEL_SPLIT_EXCLUDES` plus ``meta``, which lineage's
#: tracking-table walker also skips. A split tracking wrote into one of them would
#: be read by no later stage, so `split_name_collisions` refuses it.
RESERVED_SPLIT_DIR_NAMES = CHANNEL_SPLIT_EXCLUDES | {"meta"}
#: Subdirectories under a POSITION dir of the tracking tree that are not channels.
TRACKING_POSITION_EXCLUDES = frozenset({LINEAGE_DIR_NAME, TRACKING_OUTPUT_DIR, "meta"})


@dataclass(frozen=True)
class TrackedLayout:
    """Which layout one channel's tracked tree has (`tracked_layout`).

    Attributes:
        layout: `WHOLE_MOVIE_LAYOUT` or `PER_SPLIT_LAYOUT`.
        span: The ``(first, last)`` absolute frames a whole-movie tree covers;
            ``None`` per split.
    """

    layout: str = PER_SPLIT_LAYOUT
    span: tuple[int, int] | None = None

    @property
    def whole_movie(self) -> bool:
        """Whether the channel root holds one tree over the whole movie."""
        return self.layout == WHOLE_MOVIE_LAYOUT


#: Every tree without the marker: today's layout.
PER_SPLIT = TrackedLayout()


#: The (record, problem) pairs `_recorded_layout` has already warned about, so a
#: malformed marker every split and every reader asks about is named once per
#: process, not on every read.
_WARNED_LAYOUT_MARKERS: set[tuple[str, str]] = set()


def _warn_marker_once(record: Path, problem: str) -> None:
    """Say once per process that ``record``'s marker is read as per split."""
    seen = (str(record), problem)
    if seen not in _WARNED_LAYOUT_MARKERS:
        _WARNED_LAYOUT_MARKERS.add(seen)
        logging.getLogger("friendchip.splits").warning(
            "%s %s: read as the per-split layout", record, problem
        )


def _recorded_layout(record: Path) -> TrackedLayout:
    """The layout marker ``record`` holds; `PER_SPLIT` when absent or malformed.

    A malformed one is said once per process (`_warn_marker_once`).
    """
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return PER_SPLIT
    except (OSError, ValueError) as exc:
        _warn_marker_once(record, f"is unreadable ({exc})")
        return PER_SPLIT
    if not isinstance(data, dict) or data.get(LAYOUT_KEY) in (None, PER_SPLIT_LAYOUT):
        return PER_SPLIT
    layout, span = data.get(LAYOUT_KEY), data.get(SPAN_KEY)
    if layout != WHOLE_MOVIE_LAYOUT:
        _warn_marker_once(
            record,
            (
                f"records layout {layout!r}, which is neither {WHOLE_MOVIE_LAYOUT!r} "
                f"nor {PER_SPLIT_LAYOUT!r}"
            ),
        )
        return PER_SPLIT
    if not (
        isinstance(span, list)
        and len(span) == 2
        and all(isinstance(v, int) and not isinstance(v, bool) for v in span)
        and 1 <= span[0] <= span[1]
    ):
        _warn_marker_once(
            record,
            (
                f"records the {WHOLE_MOVIE_LAYOUT!r} layout with span {span!r}, not "
                "[first, last] absolute frames"
            ),
        )
        return PER_SPLIT
    return TrackedLayout(WHOLE_MOVIE_LAYOUT, (span[0], span[1]))


def tracked_layout(channel_dir: Path, *, of: str = LINEAGE_DIR_NAME) -> TrackedLayout:
    """Which layout this channel dir's tracked tree has: the one answer.

    The marker (`LAYOUT_KEY` = `WHOLE_MOVIE_LAYOUT`, `SPAN_KEY` = ``[first,
    last]``) sits in the record of the tree at the channel root. For a reader of
    ``lineage/`` (the default) that is `LINEAGE_MANIFEST_NAME` inside
    ``<channel_dir>/lineage/``, the record of the files it reads ([INV-21]); a
    root `TRACKING_MANIFEST_NAME` alone does not make it whole-movie, since
    lineage may not have run over the re-tracked movie yet. A record without the
    marker, or none, is `PER_SPLIT`, today's layout; a malformed marker (another
    layout, a span that is not two absolute frames in order) is `PER_SPLIT` too,
    and said, so the root stays unread rather than read as every split.

    Args:
        channel_dir: One channel's tracking directory, ``Tracking/PosNN/<Channel>/``.
        of: Whose record answers: ``"lineage"`` for readers of the lineage outputs, or
            ``"tracking"`` (the root `TRACKING_MANIFEST_NAME`) for lineage reading what
            tracking wrote.

    Raises:
        ValueError: ``of`` is neither.
    """
    channel_dir = Path(channel_dir)
    if of == LINEAGE_DIR_NAME:
        return _recorded_layout(channel_dir / LINEAGE_DIR_NAME / LINEAGE_MANIFEST_NAME)
    if of == "tracking":
        return _recorded_layout(channel_dir / TRACKING_MANIFEST_NAME)
    raise ValueError(
        f"tracked_layout(of={of!r}): ask {LINEAGE_DIR_NAME!r} or 'tracking'"
    )


def tracked_span(
    split_ranges: Sequence[tuple[str, int, int]],
    frame_range: tuple[int, int] | None,
) -> tuple[int, int] | None:
    """The frames tracking and lineage run over at one position.

    The declared split hull, from the first split's start to the last split's
    end (frames between splits included, so every medium switch is tracked),
    within the position's export range, and from frame 1 at the earliest (frames
    are numbered from 1). It is what a whole-movie tree's `SPAN_KEY` records, so
    a reader can tell a tree tracked over another span. ``None`` when no split
    is declared: the unsplit run takes the export range. A span with nothing
    inside comes back with its first frame after its last.

    Args:
        split_ranges: ``(name, first, last)`` per declared split, as the runners'
            split-range resolver returns them.
        frame_range: The position's inclusive export range, or ``None`` when no
            range is recorded.
    """
    if not split_ranges:
        return None
    first = max(1, min(int(start) for _name, start, _end in split_ranges))
    last = max(int(end) for _name, _start, end in split_ranges)
    if frame_range is not None:
        first, last = max(first, int(frame_range[0])), min(last, int(frame_range[1]))
    return first, last


class WholeMovieSplitNotCut(RuntimeError):
    """A split's lineage was asked of a channel tracked over the whole movie.

    That tree holds every split's rows in one table, and cutting a split's rows
    out of it is not built yet; handing the whole movie out as the
    split's table would pool the splits, so the door refuses.
    """


def tracking_channel_names(pos_tracking_dir: Path) -> list[str]:
    """The channel directories under ``Tracking/PosNN/``, sorted — one answer.

    lineage, growth_movies (twice) and growth_radius_movies each spelled this walk
    with the same literal exclude set (found by one-split-dir-walker).

    Args:
        pos_tracking_dir: One position's tracking directory,
            ``Tracking/PosNN/``. A missing directory gives ``[]``; ``lineage``,
            ``tracking_output`` and ``meta`` are never channels.
    """
    if not pos_tracking_dir.is_dir():
        return []
    return [
        d.name
        for d in sorted(pos_tracking_dir.iterdir())
        if d.is_dir() and d.name not in TRACKING_POSITION_EXCLUDES
    ]


#: Everything that is NOT a letter, a digit or a SIGN becomes a separator. The
#: signs are kept verbatim: a user names a split ``-CA`` (no cholic acid) in one
#: experiment and ``+CA`` in the next, and until 2026-09-20 both became ``ca`` —
#: the same directory, the same filename suffix and the same ``split_label``, so
#: a warehouse over the two could not tell them apart. The token is
#: still lower-cased like every other split.
_SANITIZE_RE = re.compile(r"[^a-z0-9+-]+")
_HAS_ALNUM_RE = re.compile(r"[a-z0-9]")


#: A single ``-`` between two letters or digits: where `sanitize_split_label` put a
#: separator, or the user typed one, never the sign of a name like ``-CA``.
_JOINING_HYPHEN_RE = re.compile(r"(?<=[a-z0-9])-(?=[a-z0-9])")


def _normalize_token(label: str) -> str:
    """The MATCHING key for a Tracking split directory: letters, digits and signs.

    Coarser than `sanitize_split_label` on separators (``a_b``, ``a-b`` and ``ab``
    meet here), and it keeps the signs for the same reason that function does.

    A name, its tracking folder and its analysis token all give one key. The token
    of ``media_drug`` is ``media-drug``: read as a sign, that ``-`` found no folder,
    and `growth_significance` dropped the split's per-cell outputs.
    """
    return _JOINING_HYPHEN_RE.sub("", sanitize_split_label(label) or "")


def tracking_split_dir_name(name: str) -> str:
    """The folder a split's tracking tree has: ``Tracking/PosNN/<Channel>/<this>/``.

    A per-split tracking wrote each split here; a tracking over the declared
    split span writes none, but the folders already on disk are
    still read by this name, and the analyses' output folders share it.

    Keeps case, letters, digits and ``._+-``; any other run becomes ``_``, then
    ``.`` and ``_`` are stripped from the ends (``treatment A`` is
    ``treatment_A``, ``+CA`` is ``+CA``). An empty result is ``split``. The
    folder reads back as the configured name under `sanitize_split_label` and the
    matcher, which every analysis relies on: it takes its split names from these
    folders. A ``+`` used to become ``_`` and be stripped, so ``+CA`` was written
    to ``CA/`` and analysed as ``ca``. Lives here, not in the
    tracking runner, so `split_name_collisions` can check the folder a name will
    really get.

    Args:
        name: The split name as configured in ``splits.split_ranges``.
    """
    cleaned = re.sub(r"[^0-9A-Za-z._+-]+", "_", str(name).strip())
    return cleaned.strip("._") or "split"


def _tracking_split_dir_name_before_signs(name: str) -> str:
    """The folder tracking wrote a split into before it kept ``+``.

    ``+`` became ``_`` and was stripped from the ends (``+CA`` → ``CA``,
    ``a+b`` → ``a_b``). Read only to find such a folder and refuse it
    (`split_folders_spelt_without_sign`).
    """
    # back-compat: 2026-11-17 tracking trees written before a "+" was kept in
    # split folder names.
    cleaned = re.sub(r"[^0-9A-Za-z._-]+", "_", str(name).strip())
    return cleaned.strip("._") or "split"


def _manifest_split_label(split_dir: Path) -> str | None:
    """The ``split_label`` a tracking manifest in ``split_dir`` records, or None."""
    try:
        data = json.loads(
            (split_dir / TRACKING_MANIFEST_NAME).read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return None
    label = data.get("split_label") if isinstance(data, dict) else None
    return label if isinstance(label, str) else None


def split_folders_spelt_without_sign(
    channel_dir: Path, names: Sequence[str]
) -> list[tuple[str, str]]:
    """Folders an older tracking wrote a configured split into, ``[(old, new)]``.

    Tracking dropped a ``+`` from the folder name until it was kept, so
    split ``+CA`` sits in ``CA/``. Re-tracked, it goes to ``+CA/``, and the old folder
    left beside it is named and left unread by lineage and every analysis, never read
    as a second split. A folder is reported
    when it is a split's old spelling, differs from the new one, and either its
    ``tracking_manifest.json`` records that split, or it has no readable manifest and no
    configured split owns it (``+CA`` and ``CA`` are two legal splits; compared without
    case, as the experiment shares are).

    Args:
        channel_dir: One channel's tracking directory, ``Tracking/PosNN/<Channel>/``.
        names: Every configured split name (``splits.split_ranges``), so a folder
            belonging to another split is not reported.
    """
    owned = {tracking_split_dir_name(n).lower() for n in names}
    found: list[tuple[str, str]] = []
    for name in names:
        new = tracking_split_dir_name(name)
        old = _tracking_split_dir_name_before_signs(name)
        if old == new or not (channel_dir / old).is_dir():
            continue
        recorded = _manifest_split_label(channel_dir / old)
        if (
            recorded == str(name).strip()
            if recorded is not None
            else old.lower() not in owned
        ):
            found.append((old, new))
    return found


def unsigned_split_folders(
    tracking_root: Path,
    names: Sequence[str],
    positions: Iterable[str],
    channels: Iterable[str] | None = None,
) -> list[tuple[str, str, str]]:
    """`split_folders_spelt_without_sign` over a tracking tree: ``[(where, old, new)]``.

    ``where`` is ``PosNN/<Channel>``. The one walk ``friendchip status`` reports; tracking refused beside one until it stopped writing split folders. Nothing is read
    when no configured split holds a ``+``, the only sign an older tracking dropped.
    A channel tracked over the whole movie (`tracked_layout`, by its lineage or
    its tracking record) is skipped: every split folder beside it is superseded,
    to delete, not to rename, as the split door names it.

    Args:
        tracking_root: The tracking tree, ``Tracking/`` (or a ``--test`` run's
            ``Tracking/Verifications/``).
        names: Every configured split name (``splits.split_ranges``).
        positions: The positions to look under (``PosNN``).
        channels: The channels to look under; ``None`` means every channel folder
            on disk under each position (`tracking_channel_names`).
    """
    names = [str(n) for n in names]
    if not any("+" in n for n in names):
        return []
    found: list[tuple[str, str, str]] = []
    for pos in positions:
        pos_dir = tracking_root / pos
        chans = tracking_channel_names(pos_dir) if channels is None else channels
        for channel in chans:
            if _marked_whole_movie(pos_dir / channel):
                continue
            found.extend(
                (f"{pos}/{channel}", old, new)
                for old, new in split_folders_spelt_without_sign(
                    pos_dir / channel, names
                )
            )
    return found


#: How a channel still tracked per split moves to the whole-movie layout: the next
#: tracking run tracks the declared split span once and resumes no per-split tree.
#: The one wording, in ``friendchip status``, tracking's verify and ``friendchip
#: plan``.
RETRACK_ADVICE = "re-track to get the whole-movie layout"
#: What those say of such a channel while splits are declared.
PER_SPLIT_TRACKING_NOTE = f"tracked per split (the older layout): {RETRACK_ADVICE}"


def _marked_whole_movie(channel_dir: Path) -> bool:
    """Whether either record of a channel dir marks the whole movie."""
    return (
        tracked_layout(channel_dir).whole_movie
        or tracked_layout(channel_dir, of="tracking").whole_movie
    )


def tracked_per_split(channel_dir: Path) -> bool:
    """Whether a channel dir holds per-split tracking and no whole-movie tree.

    A split folder (any child but a hidden one or `CHANNEL_SPLIT_EXCLUDES`)
    holding a ``tracking_output/`` or a ``lineage/``, beside a root neither of
    whose records (`tracked_layout`, by lineage or by tracking) marks the whole
    movie. A folder beside a whole-movie tree is superseded, to delete, so such a
    channel is not per split.

    Args:
        channel_dir: ``Tracking/PosNN/<Channel>/``.
    """
    if _marked_whole_movie(channel_dir):
        return False
    return bool(_split_trees(channel_dir))


def _split_trees(channel_dir: Path) -> list[Path]:
    """The per-split trees under a channel dir, sorted by name: the one test.

    A child that is a directory, not hidden, not a name a split may not have
    (`RESERVED_SPLIT_DIR_NAMES`), and holding a ``tracking_output/`` or a
    ``lineage/``. An unreadable channel dir has none.
    """
    try:
        children = sorted(channel_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    return [
        child
        for child in children
        if child.is_dir()
        and not child.name.startswith(".")
        and child.name not in RESERVED_SPLIT_DIR_NAMES
        and (
            (child / TRACKING_OUTPUT_DIR).is_dir()
            or (child / LINEAGE_DIR_NAME).is_dir()
        )
    ]


def superseded_split_folders(channel_dir: Path) -> list[Path]:
    """The per-split tracking folders a whole-movie tracking replaced, sorted.

    Every per-split tree (a split folder holding a ``tracking_output/`` or a
    ``lineage/``) beside a channel root whose tracking record marks the whole
    movie (`tracked_layout` with ``of="tracking"``): the folders lineage names
    superseded and builds none of, the one definition ``friendchip
    cleanup`` and ``friendchip status`` read too. Whether the root's
    lineage is built yet, which decides whether the analyses still read them, is
    the caller's question. A symbolic link to a directory is listed as it
    stands; the caller decides whether to follow it.

    Args:
        channel_dir: One channel's tracking directory, ``Tracking/PosNN/<Channel>/``.
    """
    channel_dir = Path(channel_dir)
    if not tracked_layout(channel_dir, of="tracking").whole_movie:
        return []
    return _split_trees(channel_dir)


def tracking_layouts(
    tracking_root: Path, positions: Iterable[str] | None = None
) -> dict[str, list[str]]:
    """Each tracked channel's layout: ``{WHOLE_MOVIE_LAYOUT: [...], PER_SPLIT_LAYOUT: [...]}``.

    Each entry is ``PosNN/<Channel>``; a channel with neither (nothing tracked
    yet, or the unsplit run) is in neither list. What ``friendchip status`` names
    while splits are declared.

    Args:
        tracking_root: The experiment's ``Tracking/`` directory.
        positions: The positions to look under (``PosNN``); ``None`` or empty
            means every numbered position folder on disk.
    """
    found: dict[str, list[str]] = {WHOLE_MOVIE_LAYOUT: [], PER_SPLIT_LAYOUT: []}
    for pos, channel, channel_dir in tracked_channel_dirs(tracking_root, positions):
        if _marked_whole_movie(channel_dir):
            found[WHOLE_MOVIE_LAYOUT].append(f"{pos}/{channel}")
        elif tracked_per_split(channel_dir):
            found[PER_SPLIT_LAYOUT].append(f"{pos}/{channel}")
    return found


def tracked_channel_dirs(
    tracking_root: Path, positions: Iterable[str] | None = None
) -> list[tuple[str, str, Path]]:
    """Every channel dir of the tracking tree: ``[(PosNN, channel, dir)]``, in order.

    The one walk over positions and channels that `tracking_layouts` and the
    superseded-folder sweep share.

    Args:
        tracking_root: The experiment's ``Tracking/`` directory; a missing one
            has none.
        positions: The positions to look under (``PosNN``); ``None`` or empty
            means every numbered position folder on disk, sorted.
    """
    tracking_root = Path(tracking_root)
    if not tracking_root.is_dir():
        return []
    names = list(positions or ())
    if not names:
        names = sorted(
            p.name
            for p in tracking_root.iterdir()
            if p.is_dir() and parse_position_index(p.name) is not None
        )
    found: list[tuple[str, str, Path]] = []
    for pos in names:
        pos_dir = tracking_root / pos
        if not pos_dir.is_dir():
            continue
        found.extend(
            (pos, channel, pos_dir / channel)
            for channel in tracking_channel_names(pos_dir)
        )
    return found


def sanitize_split_label(label: str | None) -> str | None:
    """The split token every analysis writes: ``<analysis>/<token>/…_<token>.ext``.

    Lower-cased; runs of separators collapse to one ``-`` and are dropped at
    the ends; ``+`` and ``-`` that the user typed are kept where they were, so
    ``-CA`` is ``-ca`` and ``+CA`` is ``+ca``. A name with no letter or digit has
    nothing to name a folder with and is ``None``.

    Args:
        label: The split label as the user typed it (``splits.split_ranges``
            key or a tracking directory name); ``None`` or empty gives ``None``.
    """
    if not label:
        return None
    text = str(label).strip().lower()
    if not text or not _HAS_ALNUM_RE.search(text):
        return None
    parts = _SANITIZE_RE.split(text)
    # Separators at either end name nothing (``(rich)`` is ``rich``); a sign
    # there is not a separator and survives, because it is in `parts`.
    while parts and not parts[0]:
        parts.pop(0)
    while parts and not parts[-1]:
        parts.pop()
    return "-".join(parts) or None


def in_declared_order(tokens: Iterable[str], declared: Sequence[str]) -> list[str]:
    """``tokens`` (split tokens or labels) in the order ``splits.split_ranges``
    declares them, compared as `sanitize_split_label` tokens; a token no declared
    split matches keeps its place after them. A figure with a panel per split
    reads in the order the media came, not alphabetically.

    Args:
        tokens: The splits to order, as a stage holds them.
        declared: The declared split names, in declaration order.
    """
    rank = {sanitize_split_label(d): i for i, d in enumerate(declared)}
    items = list(dict.fromkeys(tokens))
    return sorted(
        items,
        key=lambda t: (rank.get(sanitize_split_label(t), len(rank)), items.index(t)),
    )


def build_split_suffix(
    split_labels: Mapping[str, str | None],
) -> tuple[str, str | None]:
    """The file-name suffix for the split each channel is read from, and the same without
    its underscore.

    One shared split gives ``_<split>``. Different ones name each channel, such as
    ``_gfp-early_mcherry-late``. No split gives an empty suffix and ``None``.

    Args:
        split_labels: The split of each channel; ``None`` where it has none.
    """
    sanitized = {k: sanitize_split_label(v) for k, v in split_labels.items()}
    unique = sorted({v for v in sanitized.values() if v})
    if not unique:
        return "", None
    if len(unique) == 1:
        return f"_{unique[0]}", unique[0]
    parts = [f"{k.lower()}-{v}" for k, v in sorted(sanitized.items()) if v]
    descriptor = "_".join(parts)
    return f"_{descriptor}", descriptor


def apply_suffix_to_path(path: Path, suffix: str) -> Path:
    """``path`` with ``suffix`` added to its name, before the extension.

    Args:
        path: The file or folder path.
        suffix: What to add; empty leaves the path as it is.
    """
    if not suffix:
        return path
    if path.suffix:
        return path.with_name(f"{path.stem}{suffix}{path.suffix}")
    return path.with_name(f"{path.name}{suffix}")


# ---------------------------------------------------------------------------
# The one split output layout: <analysis>/<split>/<name>_<split>.ext
# Subdirectory: the analysis dir name never varies (no `radius_analysis*/` globs).
# Suffix: a file stays self-describing once it leaves. Unsplit gets neither.


def require_path_component(value: object, *, what: str = "split label") -> str:
    """``value`` as ONE relative path component, or ``ValueError``.

    Split labels, variants and condition names are read from CSVs and then
    joined onto an output root — and one caller deletes what the join names.
    ``"../archive"`` or an absolute label would point that join outside the
    root, so a data-derived component is validated at the read
    boundary rather than trusted.

    Args:
        value: The candidate component, read through ``str()`` and stripped.
            Empty, ``.``/``..``, anything with a path separator or NUL, or an
            absolute path is refused.
        what: What the value is, named in the error message.
    """
    text = str(value).strip()
    if (
        not text
        or text in {".", ".."}
        or "/" in text
        or "\\" in text
        or "\x00" in text
        or Path(text).is_absolute()
        or Path(text).name != text
    ):
        raise ValueError(f"unsafe {what} {value!r}: must be one path component")
    return text


def require_within(path: Path, root: Path) -> Path:
    """``path`` if it resolves inside ``root``; ``ValueError`` otherwise.

    Args:
        path: The path to check; returned unchanged (not resolved) when it passes.
        root: The directory it must stay inside, after both are resolved
            (symlinks followed).
    """
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError(f"{path} resolves outside {root}")
    return path


def split_name_collisions(names: Iterable[str]) -> list[str]:
    """Problems that would make two configured splits share an output path.

    Split names are changed in three ways on their way to disk:

    * tracking keeps case and ``._+-`` (`tracking_split_dir_name`);
    * the analyses lower-case and hyphenate (`sanitize_split_label`);
    * a selected split is matched to its folder without separators (`_normalize_token`).

    Each can merge names the others keep apart, so a pair is checked under all three,
    and the tracking folder without case, because network shares can ignore it.
    ``starved_drug`` and ``starved-drug`` collide, for example, and the later split
    would overwrite the earlier one's tables. ``-CA``, ``+CA`` and ``CA``
    are distinct everywhere.

    A name whose tracking folder is one of `RESERVED_SPLIT_DIR_NAMES` is a problem too,
    because everything that lists splits skips that folder.

    An empty list means no problem.

    Args:
        names: The configured split names, in order; each is stripped. A name with no
            letter or digit is itself a problem.
    """
    problems: list[str] = []
    seen: dict[tuple[str, str], str] = {}
    reserved = {r.lower(): r for r in RESERVED_SPLIT_DIR_NAMES}
    for raw in names:
        name = str(raw).strip()
        key = sanitize_split_label(name)
        if key is None:
            problems.append(
                f"split name {raw!r} has no letters or digits to name a folder with"
            )
            continue
        folder = tracking_split_dir_name(name)
        if folder.lower() in reserved:
            problems.append(
                f"split name {raw!r} would be stored in a folder named {folder!r}, "
                f"a reserved name ({reserved[folder.lower()]!r}) that no stage "
                "reads as a split; rename it"
            )
            continue
        keys = [
            ("analysis", key, key),
            ("matcher", _normalize_token(name), _normalize_token(name)),
            ("folder", folder.lower(), folder),
        ]
        for kind, k, shown in keys:
            if (kind, k) in seen:
                first = seen[(kind, k)]
                problems.append(
                    f"split names {first!r} and {name!r} cannot be told apart on "
                    f"disk (both read as {shown!r}); rename one"
                    if first != name
                    else f"split name {name!r} is used twice"
                )
                break
        else:
            for kind, k, _shown in keys:
                seen[(kind, k)] = name
    return problems


def split_output_dir(base: Path, split_token: str | None) -> Path:
    """``base/<split>/`` for a real split; ``base/`` for the root (unsplit) run.

    Args:
        base: The analysis output directory the split subdirectory goes under.
        split_token: A split label or token as the runners carry it; ``None``,
            empty or `ROOT_SPLIT_TOKEN` means the unsplit run. The
            subdirectory is its `sanitize_split_label` token.
    """
    label = (
        None
        if not split_token or split_token == ROOT_SPLIT_TOKEN
        else (sanitize_split_label(split_token))
    )
    return (base / label) if label else base


def split_label_or_none(split_token: str | None) -> str | None:
    """The sanitised split label, or ``None`` for the unsplit root token.

    Args:
        split_token: A split label or token; `ROOT_SPLIT_TOKEN`, ``None`` and a
            label with no letter or digit give ``None``.
    """
    return (
        None if split_token == ROOT_SPLIT_TOKEN else sanitize_split_label(split_token)
    )


def refuse_pooled_splits(table: Any) -> None:
    """Raise when a growth table handed in as one split's rows carries several.

    The check of the direct Python entry points that take one split at a time
    (`growth_model.run_growth_model`, `growth_significance_multi.run_significance_multi`):
    splits are sequential media switches (medium, drug and time window all
    change), so one fit or one test over two of them compares media, not levels.
    Rows with no ``split_label``, or a blank one, name no split, and a table
    without the column is an unsplit run's.

    Args:
        table: The growth table (a pandas DataFrame) the caller was given.

    Raises:
        ValueError: ``split_label`` names more than one split.
    """
    if "split_label" not in table.columns:
        return
    labels = sorted(
        {
            str(v).strip()
            for v in table["split_label"].dropna().unique()
            if str(v).strip()
        }
    )
    if len(labels) > 1:
        raise ValueError(
            f"This frame carries more than one split ({', '.join(labels)}). "
            "Splits are media switches and are never pooled: pass one split's "
            "rows, or call `run_from_paths`, which analyses each split apart."
        )


def split_file_suffix(split_token: str | None) -> str:
    """``"_<split>"`` for a real split; ``""`` for the root (unsplit) run.

    Args:
        split_token: A split label or token as the runners carry it; ``None``,
            empty or `ROOT_SPLIT_TOKEN` means the unsplit run.
    """
    label = (
        None
        if not split_token or split_token == ROOT_SPLIT_TOKEN
        else (sanitize_split_label(split_token))
    )
    return f"_{label}" if label else ""


#: The (config key, value) pairs `normalize_selected_splits` has already warned
#: about, so a value several stages read is named once per process, not per read.
_WARNED_SELECTED_SPLITS: set[tuple[str, str]] = set()


# Every ``selected_splits`` a runner reads, as dotted config keys. The webapp's
# raw-JSON save checks exactly these.
SELECTED_SPLITS_KEYS: tuple[str, ...] = (
    "growth_analysis.selected_splits",
    "growth_time_analysis.selected_splits",
    "growth_radius_analysis.selected_splits",
)


def is_split_selection(value: object) -> bool:
    """Whether a config value is a split selection a run reads without a warning.

    A list (or tuple) of names is one; ``None`` and a blank string are the unset
    selection. Anything else (a comma-separated string, a number, an object) is
    not: `normalize_selected_splits` reads it as every split and says so, and the
    webapp's raw-JSON save refuses it.

    Args:
        value: The selection as the config holds it.
    """
    if isinstance(value, (list, tuple)) or value is None:
        return True
    return isinstance(value, str) and not value.strip()


def non_list_split_selections(config: Mapping[str, object]) -> list[tuple[str, object]]:
    """Each `SELECTED_SPLITS_KEYS` entry whose value is not a split selection.

    Args:
        config: A whole config; a missing section or key, and a section that is
            not an object, hold no selection and are skipped.

    Returns:
        ``(dotted key, value)`` pairs in `SELECTED_SPLITS_KEYS` order, empty when
        every selection is a list, ``null`` or blank (`is_split_selection`).
    """
    found: list[tuple[str, object]] = []
    for key in SELECTED_SPLITS_KEYS:
        section_name, name = key.split(".", 1)
        section = config.get(section_name)
        if not isinstance(section, Mapping) or name not in section:
            continue
        if not is_split_selection(section[name]):
            found.append((key, section[name]))
    return found


def normalize_selected_splits(value: object, *, key: str | None = None) -> list[str]:
    """A config's split selection as a list of names; empty means every split.

    A list (or tuple) gives its non-blank names. ``None`` and a blank string are
    the unset selection. Any other value, a comma-separated string included, is
    also read as every split, and is said once per process when ``key`` names
    where it was read: a hand-edited ``"a,b"`` would otherwise analyse every
    split in silence.

    Args:
        value: The selection as the config holds it.
        key: The dotted config key the value was read from (for example
            ``growth_analysis.selected_splits``), named in the warning; ``None``
            (a value a caller already resolved) never warns.
    """
    if isinstance(value, (list, tuple)):
        return name_list(value)
    if key is not None and not is_split_selection(value):
        seen = (key, repr(value))
        if seen not in _WARNED_SELECTED_SPLITS:
            _WARNED_SELECTED_SPLITS.add(seen)
            logging.getLogger("friendchip.splits").warning(
                "%s is %r, not a list: it is read as every split. Write the "
                'split names as a JSON list, for example ["a", "b"].',
                key,
                value,
            )
    return []


def describe_split_token(token: str | None) -> str:
    """How a message names a split: its cleaned name, or the word for an unsplit
    experiment.

    Args:
        token: The split's name; ``None`` or the unsplit token for no split.
    """
    if not token or token == ROOT_SPLIT_TOKEN:
        return ROOT_SPLIT_LABEL
    sanitized = sanitize_split_label(token)
    return sanitized if sanitized else str(token)


def split_title_part(token: str | None) -> str:
    """The split's name for a title or log line, ``""`` for the root (unsplit) run.

    ``describe_split_token`` returns ``ROOT_SPLIT_LABEL`` for the root; that is an
    internal key, not something to show next to an unsplit experiment.

    Args:
        token: A split label or token; ``None``, empty or `ROOT_SPLIT_TOKEN`
            gives ``""``. A real split is shown as its sanitised token.
    """
    if not token or token == ROOT_SPLIT_TOKEN:
        return ""
    return describe_split_token(token)


def split_log_phrase(token: str | None, *, capital: bool = False) -> str:
    """``"split 'poor'"`` for a real split, ``"the unsplit run"`` for the root.

    The one wording for a log line that names its split:
    ``describe_split_token``'s "Root (no splits)" is a dict key, and
    "split 'Root (no splits)'" read as if the user had named a split that.
    ``capital`` upper-cases only the phrase's first letter, never the split's name,
    which is its sanitised (lower-case) token: ``"Split 'starveddrug'"``.

    Args:
        token: A split label or token; ``None``, empty or `ROOT_SPLIT_TOKEN` is
            the unsplit run.
        capital: Upper-case the phrase's first letter, for the start of a
            sentence.
    """
    part = split_title_part(token)
    phrase = f"split '{part}'" if part else "the unsplit run"
    return phrase[:1].upper() + phrase[1:] if capital else phrase


def split_title_suffix(token: str | None) -> str:
    """``" (<split>)"`` for a real split, ``""`` for the root run.

    Args:
        token: A split label or token, as for `split_title_part`.
    """
    part = split_title_part(token)
    return f" ({part})" if part else ""


def resolve_midap_like_dir(
    channel_dir: Path,
    *,
    channel_label: str | None = None,
    excludes: Iterable[str] | None = None,
    logger: logging.Logger | None = None,
    selected_splits: Iterable[str] | None = None,
) -> tuple[Path, str | None] | None:
    """Return (midap_path, split_name) for *channel_dir*, or None if not found.

    A split label matches its folder ignoring case and every separator except ``+`` and
    ``-`` (``starved_drug`` finds ``starvedDrug``; ``starved-drug`` does not).
    `ROOT_SPLIT_TOKEN` asks for the unsplit ``lineage/``.

    A folder whose ``tracking_manifest.json`` records another split than its name is
    never returned, and a warning names it. On a channel tracked over the whole movie
    (`tracked_layout`) no split folder is returned: the root ``lineage/`` answers for
    `ROOT_SPLIT_TOKEN` and for no selection.

    Args:
        channel_dir: One channel's tracking directory,
            ``Tracking/PosNN/<Channel>/``; its own ``lineage/`` is the unsplit
            run, each child's ``lineage/`` a split.
        channel_label: The channel's name in warnings; ``None`` uses the
            directory name.
        excludes: Child directory names that are never splits (callers pass
            `CHANNEL_SPLIT_EXCLUDES`); hidden directories are always skipped.
        logger: Where the warnings go; ``None`` uses ``friendchip.splits``.
        selected_splits: Split labels in preference order; the first that exists wins,
            else ``None`` and a warning. Empty prefers the unsplit ``lineage/``, then
            the first alphabetically.

    Raises:
        WholeMovieSplitNotCut: A named split comes first among
            ``selected_splits`` on a whole-movie channel: its rows would have to
            be cut out of the whole movie's table, which nothing does yet.
    """
    log = logger or logging.getLogger("friendchip.splits")
    label = channel_label or channel_dir.name
    if not channel_dir.is_dir():
        log.warning("Channel folder missing for %s under %s", label, channel_dir.parent)
        return None
    layout = tracked_layout(channel_dir)
    if layout.whole_movie:
        # The whole movie wins over any split folder left beside it.
        asked = [t for t in (str(e).strip() for e in selected_splits or ()) if t]
        if selected_splits and not asked:
            return None  # nothing asked, as below
        if asked and asked[0] != ROOT_SPLIT_TOKEN:
            first, last = layout.span or (0, 0)
            raise WholeMovieSplitNotCut(
                f"{label} under {channel_dir.parent.name} is tracked over the whole "
                f"movie (frames {first}-{last}): its table holds every split's rows, "
                f"and this version cannot cut split {asked[0]!r} out of it"
            )
        return channel_dir / LINEAGE_DIR_NAME, None

    exclude_set = set(excludes or ())
    direct_midap = channel_dir / LINEAGE_DIR_NAME
    direct_available = direct_midap.is_dir()

    candidates: list[tuple[str, Path]] = []
    try:
        children = sorted(channel_dir.iterdir(), key=lambda p: p.name.lower())
    except FileNotFoundError:
        children = []
    for child in children:
        if not child.is_dir() or child.name.startswith("."):
            continue
        if child.name in exclude_set:
            continue
        midap = child / LINEAGE_DIR_NAME
        if not midap.is_dir():
            continue
        recorded = _manifest_split_label(child)
        if recorded is not None and _normalize_token(recorded) != _normalize_token(
            child.name
        ):
            # Its tracking manifest names another split: an older tracking wrote
            # `+CA` into `CA/`. Read by name it would pass for split `CA` at this
            # position even where a real `CA` sits elsewhere.
            log.warning(
                "'%s' under %s/%s holds split %r by its tracking manifest; not read "
                "as '%s' (rename it to %r if it holds that split)",
                child.name,
                channel_dir.parent.name,
                label,
                recorded,
                child.name,
                tracking_split_dir_name(recorded),
            )
            continue
        candidates.append((child.name, midap))

    normalized_candidates: dict[str, tuple[str, Path]] = {}
    for name, path in candidates:
        nk = _normalize_token(name)
        if nk and nk not in normalized_candidates:
            normalized_candidates[nk] = (name, path)

    if selected_splits:
        preference_labels: list[str] = []
        preferences: list[tuple[str, str | None]] = []
        for entry in selected_splits:
            token = str(entry).strip()
            if not token:
                continue
            if token == ROOT_SPLIT_TOKEN:
                preferences.append(("root", None))
                preference_labels.append(ROOT_SPLIT_LABEL)
            else:
                nk = _normalize_token(token)
                if nk:
                    preferences.append(("split", nk))
                    preference_labels.append(token)

        for pref_type, token in preferences:
            if pref_type == "root":
                if direct_available:
                    return direct_midap, None
                continue
            if token is None:
                continue
            match = normalized_candidates.get(token)
            if match:
                return match[1], match[0]

        if preference_labels:
            # A folder an older tracking spelt without the "+" is named, never
            # matched: `CA/` may be a split of its own.
            unsigned = sorted(
                {
                    f"{old!r} (rename it to {new!r} if it holds that split)"
                    for old, new in split_folders_spelt_without_sign(
                        channel_dir, preference_labels
                    )
                }
            )
            log.warning(
                "Requested splits %s not found for %s under %s%s",
                ", ".join(preference_labels),
                label,
                channel_dir,
                "; an older tracking wrote a '+' split without its sign into "
                + ", ".join(unsigned)
                if unsigned
                else "",
            )
        return None

    if direct_available:
        return direct_midap, None
    if not candidates:
        log.warning("No lineage outputs detected for %s under %s", label, channel_dir)
        return None
    split_name, midap_dir = candidates[0]
    if len(candidates) > 1:
        others = ", ".join(n for n, _ in candidates[1:])
        log.warning(
            "Multiple lineage outputs for %s under %s; using '%s' (others: %s)",
            label,
            channel_dir,
            split_name,
            others,
        )
    return midap_dir, split_name


def discover_split_directories(
    tracking_root: Path | None,
    *,
    positions: Sequence[int] | None = None,
    channels: Sequence[str],
    excludes: Iterable[str],
) -> tuple[list[str], bool]:
    """The split folders found under a tracking tree, and whether its unsplit output is
    there too.

    Args:
        tracking_root: The ``Tracking/`` folder; ``None`` finds nothing.
        positions: Position numbers to look under; ``None`` looks under all.
        channels: The channel folders to look in.
        excludes: Folder names that are never a split, such as ``lineage``.
    """
    # `channels` and `excludes` are REQUIRED: a default of the
    # literal GFP/mCherry pair is the data loss on a Phase-only experiment
    # (hardcoded strain channels), and no exclude set discovers
    # `lineage/` and `tracking_output/` as splits. Every caller already passes both.
    folders, root_available = _discover_split_folders(
        tracking_root,
        positions=positions,
        channels=channels,
        excludes=excludes,
    )
    return sorted(folders), root_available


def _discover_split_folders(
    tracking_root: Path | None,
    *,
    positions: Sequence[int] | None = None,
    channels: Sequence[str],
    excludes: Iterable[str],
) -> tuple[dict[str, list[Path]], bool]:
    """`discover_split_directories`' walk, keeping where each folder name was found.

    Returns ``(folders, root_available)``: ``folders`` maps a split folder's name
    to every ``Tracking/PosNN/<Channel>/`` directory holding one, a folder beside
    a whole-movie tree left out (`_TrackedTree.superseded`); ``root_available``
    is whether any channel root holds a ``lineage/``.
    """
    tree = _walk_tracked_tree(
        tracking_root,
        positions=positions,
        channels=channels,
        excludes=excludes,
    )
    return tree.folders, tree.root_available or bool(tree.whole_movie)


@dataclass
class _TrackedTree:
    """What `_walk_tracked_tree` found under ``Tracking/``.

    Attributes:
        folders: Split folder name -> the per-split channel dirs holding one.
        root_available: Whether a per-split channel dir holds a root
            ``lineage/`` (the unsplit run).
        whole_movie: The channel dirs tracked over the whole movie.
        superseded: ``(channel_dir, folder)`` for every split folder beside a
            whole-movie tree: the per-split run's, which the whole movie
            replaced.
        rooted: The per-split channel dirs whose root ``lineage/`` the lineage
            stage wrote.
    """

    folders: dict[str, list[Path]] = field(default_factory=dict)
    root_available: bool = False
    whole_movie: list[Path] = field(default_factory=list)
    superseded: list[tuple[Path, str]] = field(default_factory=list)
    rooted: list[Path] = field(default_factory=list)

    def supersede_beside_roots(self) -> None:
        """Move the split folders beside an unsplit run's ``lineage/`` to
        ``superseded``. Only while no split is declared: the splits were removed, and
        the unsplit run is the result asked for."""
        for name in list(self.folders):
            left = [d for d in self.folders[name] if d not in self.rooted]
            self.superseded += [
                (d, name) for d in self.folders[name] if d in self.rooted
            ]
            if left:
                self.folders[name] = left
            else:
                del self.folders[name]


def _walk_tracked_tree(
    tracking_root: Path | None,
    *,
    positions: Sequence[int] | None = None,
    channels: Sequence[str],
    excludes: Iterable[str],
) -> _TrackedTree:
    """The one walk of the tracking tree, asking each channel dir its layout."""
    tree = _TrackedTree()
    if tracking_root is None or not tracking_root.is_dir():
        return tree

    channel_names = list(channels)
    exclude_set = set(excludes)

    # Position directories by NUMBER, through the one parser: it
    # tried only `Pos{idx:02d}`/`Pos{idx}` (so `Pos003` was never found) and, with
    # no positions given, took every `pos*` dir (`Pos03_old` included), where the
    # runner's `_discover_tracking_positions` skips a name with no number.
    by_number: dict[int, Path] = {}
    for e in sorted(tracking_root.iterdir(), key=lambda p: p.name.lower()):
        if e.is_dir() and e.name.lower().startswith("pos"):
            number = parse_position_index(e.name)
            if number is not None:
                by_number.setdefault(number, e)
    pos_dirs = (
        [by_number[i] for i in positions if i in by_number]
        if positions
        else [by_number[n] for n in sorted(by_number)]
    )

    for pos_dir in pos_dirs:
        for channel in channel_names:
            channel_dir = pos_dir / channel
            if not channel_dir.is_dir():
                continue
            whole = tracked_layout(channel_dir).whole_movie
            if whole:
                tree.whole_movie.append(channel_dir)
            elif (channel_dir / LINEAGE_DIR_NAME).is_dir():
                tree.root_available = True
                # The stage's own record, not the folder: another stage's record may
                # sit in one lineage never wrote.
                if (channel_dir / LINEAGE_DIR_NAME / LINEAGE_MANIFEST_NAME).is_file():
                    tree.rooted.append(channel_dir)
            try:
                children = sorted(channel_dir.iterdir(), key=lambda p: p.name.lower())
            except FileNotFoundError:
                continue
            for child in children:
                if not child.is_dir() or child.name.startswith("."):
                    continue
                if child.name in exclude_set:
                    continue
                if whole:
                    tree.superseded.append((channel_dir, child.name))
                else:
                    tree.folders.setdefault(child.name, []).append(channel_dir)

    return tree


def _superseded_labels(tree: _TrackedTree) -> list[str]:
    """Each superseded split folder as ``PosNN/<Channel>/<folder>``, sorted."""
    return sorted(
        f"{channel_dir.parent.name}/{channel_dir.name}/{folder}"
        for channel_dir, folder in tree.superseded
    )


def determine_split_run_order(
    tracking_root: Path | None,
    *,
    selected_splits: Sequence[str] | None = None,
    positions: Sequence[int] | None = None,
    channels: Sequence[str],
    excludes: Iterable[str],
) -> list[str]:
    """Return an ordered list of split tokens to process.

    When *selected_splits* is provided, those tokens are returned directly.
    Otherwise, all discovered split names are returned, with ROOT_SPLIT_TOKEN
    prepended when an unsplit lineage/ directory exists.

    Args:
        tracking_root: The experiment's ``Tracking/`` directory; ``None`` or
            missing discovers nothing, so the answer is the root token alone.
        selected_splits: The configured split selection; blank items dropped,
            `ROOT_SPLIT_LABEL` read as `ROOT_SPLIT_TOKEN`, order kept, repeats
            removed. Non-empty means no discovery.
        positions: Position numbers to search; ``None`` or empty searches every
            ``PosNN`` directory with a number.
        channels: The channel directories to search under each position.
        excludes: Child directory names that are never splits (callers pass
            `CHANNEL_SPLIT_EXCLUDES`).
    """
    sequence: list[str] = []

    provided = normalize_selected_splits(selected_splits)
    for raw_token in provided:
        token = str(raw_token).strip()
        if not token:
            continue
        if token == ROOT_SPLIT_LABEL:
            token = ROOT_SPLIT_TOKEN
        if token not in sequence:
            sequence.append(token)
    if sequence:
        return sequence

    split_labels, root_available = discover_split_directories(
        tracking_root,
        positions=positions,
        channels=channels,
        excludes=excludes,
    )
    return _discovered_order(split_labels, root_available)


def _discovered_order(split_labels: Sequence[str], root_available: bool) -> list[str]:
    """The discovery order: the root token when a root is read, then each folder;
    the root token alone when nothing is found."""
    sequence = [ROOT_SPLIT_TOKEN] if root_available else []
    for label in split_labels:
        if label not in sequence:
            sequence.append(label)
    return sequence or [ROOT_SPLIT_TOKEN]


#: How a stale folder of the channel root (the unsplit run) is named in a stage's
#: message and its ``stale_split_folders`` detail.
STALE_ROOT_FOLDER_LABEL = "(root)"


def warn_split_folder_without_sign(
    folder: str, signed: str, *, where: str | None = None
) -> None:
    """Log that a tracking folder is a ``+`` split's old spelling, with its rename.

    The one wording, on the ``friendchip.splits`` logger, for the discovery
    door and lineage.

    Args:
        folder: The folder's name under ``Tracking/PosNN/<Channel>/``.
        signed: The split it holds, as configured (``+CA``).
        where: ``PosNN/<Channel>`` when one folder is meant; ``None`` when the
            name is meant wherever it sits.
    """
    logging.getLogger("friendchip.splits").warning(
        "Tracking folder %r%s is split %r written without its '+' by an "
        "older tracking: not read as a split. Rename it to %r "
        "(friendchip status lists where).",
        folder,
        f" under {where}" if where else "",
        signed,
        tracking_split_dir_name(signed),
    )


def _folders_recording_a_signed_split(
    folders: Mapping[str, Sequence[Path]], declared: Sequence[str]
) -> dict[str, list[tuple[Path, str]]]:
    """The folders a declared split owns by name whose manifest records a ``+`` split.

    With ``+CA`` and ``CA`` both declared, ``CA/`` is the split ``CA`` by name
    (`split_spelt_without_sign`), yet an older tracking may have written
    ``+CA`` into it: its ``tracking_manifest.json`` then says so
    (`split_folders_spelt_without_sign`, the same rule here).
    Returns ``{folder name: [(channel_dir, signed split)]}``. No manifest is
    read unless a declared split holds a ``+`` whose old spelling a discovered
    folder has.

    Args:
        folders: `_discover_split_folders`' map of folder name to channel dirs.
        declared: Every configured split name (``splits.split_ranges``).
    """
    names = name_list(list(declared))
    old_spellings = {
        _tracking_split_dir_name_before_signs(n).lower()
        for n in names
        if _tracking_split_dir_name_before_signs(n) != tracking_split_dir_name(n)
    }
    found: dict[str, list[tuple[Path, str]]] = {}
    for folder, channel_dirs in folders.items():
        if folder.lower() not in old_spellings or undeclared_split_folder(
            folder, names
        ):
            # Not a `+` split's old spelling, or stale by its name already.
            continue
        for channel_dir in channel_dirs:
            for old, new in split_folders_spelt_without_sign(channel_dir, names):
                if old.lower() == folder.lower():
                    found.setdefault(folder, []).append((channel_dir, new))
    return found


def split_spelt_without_sign(folder: str | None, declared: Sequence[str]) -> str | None:
    """The declared ``+`` split a tracking folder is the unsigned spelling of, or None.

    An older tracking dropped a ``+`` from a split's folder (``CA/`` for
    ``+CA``). The rule of `split_folders_spelt_without_sign`, by
    name alone, as split discovery sees a folder: its name is a declared split's
    old spelling and no declared split owns it (``+CA`` and ``CA`` are two legal
    splits, so with both declared ``CA/`` is the split ``CA``, unless its
    tracking manifest records ``+CA``, which `declared_split_run_order` and
    lineage read through `split_folders_spelt_without_sign`).

    Args:
        folder: The folder's name under ``Tracking/PosNN/<Channel>/``; ``None``
            or `ROOT_SPLIT_TOKEN` (the channel root) is never one.
        declared: Every configured split name (``splits.split_ranges``).
    """
    if folder is None or folder == ROOT_SPLIT_TOKEN:
        return None
    names = name_list(list(declared))
    key = _normalize_token(folder)
    if any(key == _normalize_token(name) for name in names):
        return None
    for name in names:
        # back-compat: 2026-11-17 tracking trees written before a "+" was kept
        # in split folder names.
        if "+" in name and key == _normalize_token(
            _tracking_split_dir_name_before_signs(name)
        ):
            return name
    return None


def undeclared_split_folder(folder: str | None, declared: Sequence[str]) -> bool:
    """Whether a tracking folder holds a split the config no longer declares.

    A per-split tracking wrote one folder per ``splits.split_ranges`` entry
    (`tracking_split_dir_name`) and nothing at the channel root. While splits are
    declared, these are therefore an earlier run's:

    * a folder that no declared split matches, case and separators ignored and signs
      kept;
    * the channel root, which is the unsplit run;
    * a folder that holds a declared ``+`` split under a name without its sign (``CA/``
      for ``+CA``, `split_spelt_without_sign`). Renamed with the sign, it is that
      split's folder.

    With no split declared, no folder is stale.

    Only the name is judged. Whether the root was tracked over the whole movie is a
    question for `tracked_layout`, which `declared_split_run_order` asks.

    Args:
        folder: The folder's name under ``Tracking/PosNN/<Channel>/``; ``None``
            or `ROOT_SPLIT_TOKEN` is the channel root (the unsplit run).
        declared: Every configured split name (``splits.split_ranges``); empty
            means no split is declared.
    """
    names = name_list(list(declared))
    if not names:
        return False
    if folder is None or folder == ROOT_SPLIT_TOKEN:
        return True
    key = _normalize_token(folder)
    return not any(key == _normalize_token(name) for name in names)


def declared_split_run_order(
    tracking_root: Path | None,
    *,
    declared: Sequence[str],
    positions: Sequence[int] | None = None,
    channels: Sequence[str],
    excludes: Iterable[str],
) -> tuple[list[str], list[str]]:
    """The splits to process from disk, without the folders of undeclared splits.

    Returns ``(order, stale)``. With no split declared, ``order`` is the discovery of
    `determine_split_run_order`, less the split folders beside an unsplit
    run's ``lineage/``, which are ``stale``.

    With splits declared, ``order`` keeps the folders a declared split matches, in
    discovery order and spelt as on disk. ``stale`` names the rest
    (`undeclared_split_folder`), the root as `STALE_ROOT_FOLDER_LABEL`. A folder whose
    every record names the ``+`` split an older tracking wrote into it is stale too. ``order`` can be empty: the root is no fallback.

    A channel tracked over the whole movie (`tracked_layout`) holds every declared split
    in its root ``lineage/``. Each joins ``order`` (`tracking_split_dir_name`), and the
    split folders beside it go to ``stale`` as ``PosNN/<Channel>/<folder>``. A name
    leaves ``order`` only where no per-split channel still holds it, so a partly
    re-tracked tree keeps the rest.

    Args:
        tracking_root: The experiment's ``Tracking/`` directory; ``None`` or
            missing discovers nothing.
        declared: Every configured split name (``splits.split_ranges``).
        positions: Position numbers to search; ``None`` or empty searches every
            ``PosNN`` directory with a number.
        channels: The channel directories to search under each position.
        excludes: Child directory names that are never splits (callers pass
            `CHANNEL_SPLIT_EXCLUDES`).
    """
    tree = _walk_tracked_tree(
        tracking_root,
        positions=positions,
        channels=channels,
        excludes=excludes,
    )
    if not name_list(list(declared)):
        tree.supersede_beside_roots()
    superseded = _superseded_labels(tree)
    if not name_list(list(declared)):
        return _discovered_order(
            sorted(tree.folders), tree.root_available or bool(tree.whole_movie)
        ), superseded
    folders, root_available = tree.folders, tree.root_available
    names = sorted(folders)
    # A folder a declared split owns by name, whose manifest records the `+`
    # split an older tracking wrote into it. The name leaves the
    # order only when every folder of that name is one: a real split of that
    # name elsewhere keeps it, and each such folder is still named.
    recorded = _folders_recording_a_signed_split(folders, declared)
    misspelt = {n for n, hits in recorded.items() if len(hits) == len(folders[n])}

    def is_stale(name: str) -> bool:
        return undeclared_split_folder(name, declared) or name in misspelt

    stale = [STALE_ROOT_FOLDER_LABEL] if root_available else []
    stale += [n for n in names if is_stale(n)]
    order = [n for n in names if not is_stale(n)]
    if tree.whole_movie:
        # A whole-movie tree holds every declared split, spelt as tracking would
        # name its folder, so no token or output dir moves.
        keys = {_normalize_token(n) for n in order}
        for name in name_list(list(declared)):
            folder = tracking_split_dir_name(name)
            if _normalize_token(folder) not in keys:
                keys.add(_normalize_token(folder))
                order.append(folder)
        order.sort()
    for folder in stale:
        signed = split_spelt_without_sign(folder, declared)
        if signed is not None:
            warn_split_folder_without_sign(folder, signed)
    for folder in sorted(recorded):
        for channel_dir, signed in recorded[folder]:
            warn_split_folder_without_sign(
                folder,
                signed,
                where=f"{channel_dir.parent.name}/{channel_dir.name}",
            )
    return order, stale + superseded


def tracked_unsplit(
    tracking_root: Path | None, *, channels: Sequence[str], excludes: Iterable[str]
) -> bool:
    """Whether every tracked channel is read as one unsplit run, no split declared.

    True once tracking and lineage have run without splits; False while any channel
    still holds split folders alone, which are then its splits, and for an empty tree.

    Args:
        tracking_root: The experiment's ``Tracking/`` directory.
        channels: The channel directories to search under each position.
        excludes: Child directory names that are never splits.
    """
    tree = _walk_tracked_tree(tracking_root, channels=channels, excludes=excludes)
    tree.supersede_beside_roots()
    return not tree.folders and bool(tree.rooted or tree.whole_movie)


def analysis_split_run_order(
    tracking_root: Path | None,
    *,
    declared: Sequence[str],
    selected_splits: Sequence[str] | None = None,
    positions: Sequence[int] | None = None,
    channels: Sequence[str],
    excludes: Iterable[str] = CHANNEL_SPLIT_EXCLUDES,
) -> tuple[list[str], list[str]]:
    """The splits an analysis processes, and the stale tracking folders it leaves
    unread.

    Every stage that discovers splits asks here. Returns ``(order, stale)``.

    A split selection is used as given, with nothing stale. Without one, the splits come
    from the tracking tree (`declared_split_run_order`). While ``declared`` names
    splits, the folder of an undeclared split and the channel root are ``stale``, and
    ``order`` can be empty, because the root is no fallback. With nothing
    declared, ``order`` is the discovery and never empty.

    Raises ``ValueError`` when the selection lists the unsplit run while ``declared``
    names splits: one growth rate across media switches is not a result.
    The caller refuses the run with it.

    Args:
        tracking_root: The experiment's ``Tracking/`` directory; ``None`` or
            missing discovers nothing.
        declared: Every configured split name (``splits.split_ranges``); empty
            means no split is declared.
        selected_splits: The stage's split selection; blank or ``None`` means
            discover.
        positions: Position numbers to search; ``None`` or empty searches every
            ``PosNN`` directory with a number.
        channels: The channel directories to search under each position.
        excludes: Child directory names that are never splits.
    """
    if normalize_selected_splits(selected_splits):
        order = determine_split_run_order(
            tracking_root,
            selected_splits=selected_splits,
            positions=positions,
            channels=channels,
            excludes=excludes,
        )
        if declared and ROOT_SPLIT_TOKEN in order:
            raise ValueError(
                f"selected_splits lists {ROOT_SPLIT_LABEL!r}, but this experiment "
                f"declares splits ({', '.join(declared)}), which a whole-movie table "
                "would mix. List declared splits, or leave it blank for all."
            )
        return order, []
    return declared_split_run_order(
        tracking_root,
        declared=declared,
        positions=positions,
        channels=channels,
        excludes=excludes,
    )


def stale_split_output_dirs(
    base: Path, order: Sequence[str], stale: Sequence[str]
) -> set[Path]:
    """The output directories under ``base`` that only stale split folders feed.

    A verifier that walks its output tree instead of a split list leaves these
    out: an earlier run wrote them for a split the config no longer declares
    (or, for ``base`` itself, the unsplit run from before splits were added),
    and this run neither rewrote nor read them. A directory one of
    ``order``'s splits also writes to is never left out.

    Args:
        base: The analysis output directory the split subdirectories sit under.
        order: The splits the run processed, as `analysis_split_run_order`
            returned them.
        stale: The stale folders it returned beside them.
    """
    kept = {split_output_dir(base, token) for token in order}
    # A superseded folder (`PosNN/<Channel>/<folder>`) fed the folder's split dir.
    return {
        base
        if folder == STALE_ROOT_FOLDER_LABEL
        else split_output_dir(base, folder.rpartition("/")[2])
        for folder in stale
    } - kept


def stale_split_note(stale: Sequence[str], *, verb: str = "Not analysed") -> str:
    """A stage message's sentence naming the stale split folders; ``""`` for none.

    It starts with a space, to be appended to a message, and names each folder
    as `analysis_split_run_order` returned it (the root as
    `STALE_ROOT_FOLDER_LABEL`), a folder a whole-movie tree
    superseded (``PosNN/<Channel>/<folder>``) in a sentence of its own.

    Args:
        stale: The stale folders, as `analysis_split_run_order` returns them.
        verb: What the stage did not do with them (``"Not fitted"``,
            ``"Not measured"``, ...).
    """
    undeclared = [f for f in stale if "/" not in f]
    superseded = [f for f in stale if "/" in f]
    note = ""
    if undeclared:
        note += (
            f" {verb}: {len(undeclared)} tracking folder(s) of splits "
            "splits.split_ranges does not declare. Delete them or re-run tracking; "
            "rename one that lost its '+' (friendchip status lists them): "
            + ", ".join(undeclared)
            + "."
        )
    if superseded:
        note += (
            f" {verb}: {len(superseded)} per-split tracking folder(s) beside a "
            "channel tracked over the whole movie, which is read instead (an "
            "earlier run's; delete them): " + ", ".join(superseded) + "."
        )
    return note


def selected_split_dirs(base: Path, selected_splits: object) -> set[Path] | None:
    """The split directories under ``base`` that a split selection restricts a stage to.

    ``None`` when nothing is selected: the stage takes every split it finds. A
    non-empty selection goes through `determine_split_run_order`, the resolver
    every split-aware ``run()`` asks, so a verifier or a downstream reader that
    filters by this set covers exactly the splits that run swept. Paths,
    never names: a selected label is as typed, its directory the sanitised token,
    and the root (unsplit) label is ``base`` itself.

    Args:
        base: The analysis output directory the split subdirectories sit under.
        selected_splits: The configured selection as read from the config (a list
            of split names); anything `normalize_selected_splits` reads as empty
            means no restriction.
    """
    if not normalize_selected_splits(selected_splits):
        return None
    order = determine_split_run_order(
        None,
        selected_splits=normalize_selected_splits(selected_splits),
        channels=(),
        excludes=(),
    )
    return {split_output_dir(base, token) for token in order}
