"""Config / path / frame-range resolvers, output-dir constants, and the
base logging + progress primitives shared by every runner.

The dependency-free base of the _helpers package: depends only on the stdlib, so
every other submodule (io, compute, imaging, parallel) can import from it without
a cycle.
"""

from __future__ import annotations

import contextlib
import functools
import json
import logging
import math
import re
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from contextvars import ContextVar
from pathlib import Path
from typing import Any, NamedTuple

from friendchip.config.roi_import import rect_outside_frame

# The calibrated per-distance interface cuts and their one legacy-conversion rule
# live with the config schema (they define what a stored value MEANS); re-exported.
from friendchip.config.store import (
    DEFAULT_INTERFACE_THRESHOLDS,
    DEFAULT_PIXEL_SIZE_UM,
    DEFAULT_TIME_BETWEEN_IMAGES_MIN,
    PRE_CALIBRATION_INTERFACE_THRESHOLD,  # noqa: F401 - re-exported by _helpers
    legacy_interface_threshold,
    legacy_pixel_size_disagreement,
    legacy_pixel_size_um,
    save_json_atomic,
)
from friendchip.image.channels import NONFLUOR_CHANNEL, is_nonfluor_channel

from .allocation import _effective_cpu_count

logger = logging.getLogger("friendchip.runners")

ProgressCallback = Callable[[str], None]


def _position_sort_key(name: str) -> tuple[int, str]:
    # The FIRST digit run on purpose: a chamber (``Pos04-02``) sorts beside its
    # image, as its folder does. A sort key, never a position number.
    m = re.search(r"(\d+)", name)
    return (int(m.group(1)) if m else -1, name)


def _n_workers(n_jobs: int, *, cap: int = 4) -> int:
    """Bounded, floored worker count for a thread/process pool.

    The floor of 1 is the point: ``min(len(jobs), os.cpu_count(), cap)`` collapses
    to ``0`` for an empty job list, and ``ThreadPoolExecutor(max_workers=0)`` raises
    ``ValueError``. [INV-13] — pools size workers through here, never a bare
    ``max_workers=min(...)``. The core count is the allocation-aware
    ``_effective_cpu_count`` (SLURM/cgroup ceiling), not raw ``os.cpu_count()``
    ([INV-20]).
    """
    return max(1, min(n_jobs, _effective_cpu_count(), cap))


def _test_reduce_positions(positions: list, *, test: bool) -> list:
    """In test mode, reduce to a single deterministic position (highest index).

    Unifies the two historical idioms — ``positions[:1]`` vs
    ``[max(positions, key=_position_sort_key)]`` — so ``run()`` and ``verify_*``
    share one definition of "which position(s) test mode touches" ([INV-11]).
    Works for string names (``"Pos03"``) and integer indices alike.
    """
    if not test or len(positions) <= 1:
        return positions
    if isinstance(positions[0], str):
        return [max(positions, key=_position_sort_key)]
    return [max(positions)]


def _level_sort_key(value: Any) -> tuple[int, float, str]:
    """Order levels for display/selection. A SORT key, not a coercion.

    The categorical-axis rule bans turning a level into a float where the float is
    used as a *datum*; ordering is the one place a numeric level legitimately sorts
    numerically. Non-numeric levels sort after the numeric ones, lexically, so a
    medium name or strain pairing has a stable order instead of raising.
    """
    try:
        return (0, float(value), "")
    except (TypeError, ValueError):
        return (1, 0.0, str(value))


def test_scope_positions(
    positions: list,
    *,
    test: bool,
    level_of: Mapping[Any, Any] | None = None,
    key: Callable[[Any], Any] | None = None,
    max_levels: int = 2,
) -> list:
    """Which positions ``--test`` touches — the ONE door for every growth stage.

    Without a level map this is :func:`_test_reduce_positions`: the single
    highest-index position, unchanged.

    With one, it keeps the highest-index position at each of up to ``max_levels``
    distinct levels, **lowest level first**. That is the whole point of the
    helper: reducing to one position leaves one level and no control, so a
    dose-response stage reading a test-mode table can never fit anything, and a
    per-level view has nothing to compare. A single-level
    experiment still reduces to one position, exactly as before.

    ``key`` maps an entry to the identifier ``level_of`` is keyed by — the
    runners hold positions as ``(number, path)`` pairs as often as bare numbers.

    Args:
        positions: The stage's positions, as names, numbers or `(number, path)` pairs;
            returned unchanged outside test mode or when there is at most one.
        test: Whether this is a `--test` run; False returns `positions` as is.
        level_of: Identifier to grouping level (a `build_group_map` result). An entry
            with no level is not picked. With fewer than two levels, or `None`: the
            highest-index position.
        key: Maps an entry to the identifier `level_of` is keyed by; `None` uses the
            entry itself.
        max_levels: How many distinct levels to keep a position at: the lowest and the
            highest for 2 (the default), evenly spaced in between for more.
    """
    if not test or len(positions) <= 1:
        return positions
    if not level_of:
        return _test_reduce_positions(positions, test=test)
    ident = key or (lambda item: item)
    by_level: dict[Any, list] = {}
    for item in positions:
        level = level_of.get(ident(item))
        if level is None:
            continue
        by_level.setdefault(level, []).append(item)
    if len(by_level) < 2:
        return _test_reduce_positions(positions, test=test)
    order = sorted(by_level, key=_level_sort_key)
    # Lowest and highest, so a numeric axis keeps its zero AND a dosed level —
    # the pair a dose fit needs. Evenly spaced in between if more are asked for.
    if max_levels >= len(order):
        chosen = order
    elif max_levels <= 1:
        chosen = order[:1]
    else:
        step = (len(order) - 1) / (max_levels - 1)
        chosen = [order[round(i * step)] for i in range(max_levels)]
    picked: list = []
    for level in chosen:
        picked.extend(_test_reduce_positions(by_level[level], test=True))
    return picked


def split_range_for_token(
    config: Mapping[str, Any], split_token: str | None
) -> tuple[int, int] | None:
    """The configured ``(start, end)`` frames of one split token, or ``None``.

    The token is the sanitised spelling and the config keeps the user's, so each
    configured name is compared through `sanitize_split_label` (``starved Drug`` is
    ``starved-drug``), and case-insensitively as written, the comparison three
    runners were making inline. The root token names the whole timelapse and has
    no range.

    Args:
        config: The experiment config; only `splits.split_ranges` is read.
        split_token: The sanitised split token, matched against each configured name,
            sanitised or as written (case ignored). `None`, empty or the root token
            gives `None`.
    """
    from friendchip.io.splits import ROOT_SPLIT_TOKEN, sanitize_split_label

    if not split_token or split_token == ROOT_SPLIT_TOKEN:
        return None
    wanted = str(split_token).strip().lower()
    for name, lo, hi in _resolve_split_ranges(config):
        # a lower-cased compare alone never matched "starved Drug" (starved-drug).
        if wanted in (name.strip().lower(), sanitize_split_label(name)):
            return (lo, hi)
    return None


def test_frame_window(
    start_frame: int,
    end_frame: int,
    split_range: tuple[int, int] | None,
    *,
    max_frames: int,
) -> tuple[int, int]:
    """The frames ``--test`` analyses **within one split**.

    A single window computed once for the whole run is the defect this exists to
    stop: ``start_frame + max_frames`` is frames 0-60, which lies outside every
    split but the first, so a later drug split reported "No valid results" on every
    test run and the drug split — the only one the dose conclusions live in — was
    never exercised. The window is therefore clamped INTO the
    split before it is truncated.

    Args:
        start_frame: The run's first frame.
        end_frame: The run's last frame; negative means open-ended.
        split_range: The split's configured `(start, end)` frames
            (`split_range_for_token`), a negative end being open-ended; `None` applies
            no clamp.
        max_frames: How far past the clamped start the window reaches. The returned end
            is inclusive, so the window holds up to max_frames + 1 frames.
    """
    lo, hi = start_frame, end_frame
    if split_range is not None:
        s_lo, s_hi = split_range
        lo = max(lo, int(s_lo))
        if int(s_hi) >= 0:
            hi = int(s_hi) if hi < 0 else min(hi, int(s_hi))
    if hi < 0:
        return lo, lo + max_frames
    return lo, min(hi, lo + max_frames)


#: Unrecognised (setting, value) pairs already reported. A resolver runs once per
#: dispatch, per position or per save, so without this the same typo prints a line
#: every time — noise that teaches the reader to skip the warning that matters.
#: Keyed by BOTH halves: "off" being invalid for one setting says nothing about
#: another, and two different typos are two different mistakes.
_warned_choices: set[tuple[str, str]] = set()


def _resolve_choice(
    value: Any,
    valid: Iterable[str],
    default: str,
    *,
    setting: str,
    legacy: Iterable[str] = (),
    aliases: Mapping[str, str] | None = None,
    warn: bool = True,
) -> str:
    """Resolve an enumerated config scalar to a canonical member of ``valid``.

    Blank/absent and a ``legacy`` spelling return ``default`` silently; anything else
    WARNS (naming ``setting`` and the valid set, once) and returns ``default``. Matches
    case-insensitively and via ``aliases``; whitespace counts as blank, not wrong.
    ``setting`` is the config path a user edits.

    """
    raw = "" if value is None else str(value).strip()
    if not raw:
        return default
    folded = raw.lower()
    if aliases:
        folded = aliases.get(folded, folded)
    # Match case-insensitively but return the CANONICAL spelling from the valid
    # set, so a set whose members are not lower-case survives. `movies.colour_preset`
    # accepts "P+A"/"A+A": lower-casing the input and testing membership directly
    # would reject every co-culture preset and silently substitute "default" — the
    # exact silent-substitution defect this door exists to end.
    canonical = {str(v).lower(): str(v) for v in valid}
    if folded in canonical:
        return canonical[folded]
    valid_set = frozenset(str(v) for v in valid)
    legacy_folded = frozenset(str(v).lower() for v in legacy)
    if (
        warn
        and folded not in legacy_folded
        and (setting, folded) not in _warned_choices
    ):
        _warned_choices.add((setting, folded))
        logger.warning(
            "[config] unknown %s %r - using %r instead. Valid values: %s.",
            setting,
            raw,
            default,
            ", ".join(sorted(valid_set)),
        )
    return default


#: The backgrounds a reporter's cell reading can be taken against, all measured by
#: lineage and none chosen here: ``gap`` is the median of the
#: in-crop pixels no segmented cell covers, one number per frame (it collects
#: neighbours' light, so it errs high and rises with the signal); ``outside`` is the
#: uncropped frame beyond the crop rectangle, one number per frame (it misses
#: whatever fills the chamber); ``local`` is per cell, the mean of the cell-free
#: pixels in a box around it, so a field that varies across the chamber is not read
#: as expression (it takes in a bright cluster's own light, so it reads a clustered
#: bright cell low); ``band`` is per cell, the median of the cell-free in-chamber
#: pixels in a band of chamber depth centred on the cell, across the chamber, which
#: follows the field without being carried by one cluster. Every
#: reporter view is drawn and tabulated against EACH until a no-cell control
#: settles which is right. The first is the default wherever one is picked
#: (`movies.channels.*.paint_background`), so a new one goes last.
REPORTER_BACKGROUNDS: tuple[str, ...] = ("gap", "outside", "local", "band")
#: The backgrounds of `REPORTER_BACKGROUNDS` that vary per cell; the rest are one
#: number per frame.
CELL_REPORTER_BACKGROUNDS: tuple[str, ...] = ("local", "band")
#: The backgrounds of `REPORTER_BACKGROUNDS` that are one number per frame, the
#: whole field's: what data_quality's switch detector reads as a frame-wide
#: disturbance. ``local`` and ``band`` vary per cell, so they are not.
FRAME_REPORTER_BACKGROUNDS: tuple[str, ...] = tuple(
    bg for bg in REPORTER_BACKGROUNDS if bg not in CELL_REPORTER_BACKGROUNDS
)


#: The two-colour presets: Phase there is the whole chamber, both strains together.
#: Every role preset, the ONE list of them: the CLI's ``--expt-config`` choices,
#: the webapp's preset options and the notebooks' colour tables are held to it
#: (`ColourPresetsAreListedOnceTests`) — AuxProt was missing from five copies.
COLOUR_PRESETS: tuple[str, ...] = ("ProtAux", "AuxProt", "AuxAux", "AuxAuxSwapped")

#: The valid values of each enumerated config key a stage reads, stated ONCE: the
#: stage resolves through `config_choice`, and the webapp's save path imports the
#: same set. A hand-edited typo used to reach the runner as a raw string,
#: and two of these ran their NON-default branch on it: `optical_flow.pairing_mode`
#: anything but "paired" ran unpaired, and `growth_of.analysis_type` anything but
#: "multi" ran the single-ROI analysis.
CONFIG_CHOICES: dict[str, tuple[str, ...]] = {
    "optical_flow.pairing_mode": ("paired", "unpaired"),
    "growth_of.analysis_type": ("single", "multi"),
    "movies.layout": ("single", "multipanel"),
    "movies.tiff_source": (
        "raw",
        "crop_stab",
        "lif",
        "crop_stab_denoised",
        "lif_no_crop_stab",
    ),
    "movies.gpu_encode": ("auto", "gpu", "cpu"),
    "growth_movies.movie_smoothing_method": ("moving_average", "median", "ema"),
    "growth_radius_movies.movie_smoothing_method": ("moving_average", "median", "ema"),
    "growth_movies.brightness_scale.mode": (
        "hybrid",
        "percentile",
        "absolute",
        "legacy",
    ),
    "segmentation.gfp_derivation.identity_rule": ("validated", "mask_only", "plane"),
    "tracking.method": ("strack", "packtrack"),
    # The movie renderer's colour tables: "default" and every role preset. A
    # hand-edited "protaux" drew the default colours while the webapp's save
    # accepted it.
    "movies.colour_preset": ("default", *COLOUR_PRESETS),
    # Name-keyed (a `*` segment, one entry per channel), so `default_config()` holds
    # no default to walk to: the first value is the default. `config_choice` reads
    # them with `name=`.
    "movies.channels.*.paint": ("image", "cell"),
    "movies.channels.*.paint_background": REPORTER_BACKGROUNDS,
    # What `display_min` / `display_max` are in: counts (raw, or above the paint
    # background for a cell paint), or percentiles of the experiment's readings,
    # resolved to counts once per run.
    "movies.channels.*.range_unit": ("counts", "percentile"),
}


@functools.cache
def _config_choice_default(key: str) -> str:
    """``key``'s value in ``default_config()``, walked by its dotted path."""
    if "*" in key.split("."):
        # A name-keyed map (`movies.channels.<channel>.…`) has no static default to
        # walk to; its first valid value is the default.
        return CONFIG_CHOICES[key][0]
    from friendchip.config.store import default_config

    node: Any = default_config()
    for part in key.split("."):
        node = node[part]
    return str(node)


def config_choice(
    config: Mapping[str, Any] | None,
    key: str,
    *,
    warn: bool = True,
    name: str | None = None,
) -> str:
    """The canonical value of the enumerated config key ``key``.

    Reads the dotted path from ``config`` and resolves it through `_resolve_choice`
    against ``CONFIG_CHOICES[key]``: blank or absent gives the ``default_config()``
    value in silence, a pre-migration spelling from ``LEGACY_SCALAR_VALUES`` gives
    what it now means in silence, a case variant gives the canonical spelling, and
    anything else WARNS once and gives the default.

    Args:
        config: The experiment config, or `None` (the default value).
        key: The dotted config path, a key of `CONFIG_CHOICES`, for example
            ``"optical_flow.pairing_mode"``.
        warn: Whether an unrecognised value is reported; `False` only where the
            same value is resolved, and reported, elsewhere in the same run.
        name: For a key with a ``*`` segment (``"movies.channels.*.paint"``), the entry
            to read, such as a channel name. It replaces the ``*``, in warnings too.
    """
    from friendchip.config.store import LEGACY_SCALAR_VALUES

    path = [
        name if (part == "*" and name is not None) else part for part in key.split(".")
    ]
    node: Any = config
    for part in path:
        node = node.get(part) if isinstance(node, Mapping) else None
    legacy = LEGACY_SCALAR_VALUES.get(tuple(key.split(".")))
    aliases = (
        {str(k).lower(): str(v).lower() for k, v in legacy.items()} if legacy else None
    )
    return _resolve_choice(
        node,
        CONFIG_CHOICES[key],
        _config_choice_default(key),
        setting=".".join(path),
        aliases=aliases,
        warn=warn,
    )


@functools.cache
def _config_switch_default(key: str) -> bool:
    """``key``'s ``true``/``false`` in ``default_config()``, walked by its dotted path.

    Raises `KeyError` when the path is absent there or holds no bool: a caller
    reading a key with no shipped switch passes its own ``default``.
    """
    from friendchip.config.store import default_config

    node: Any = default_config()
    for part in key.split("."):
        if not isinstance(node, Mapping) or part not in node:
            raise KeyError(f"{key} has no shipped default; pass default=")
        node = node[part]
    if not isinstance(node, bool):
        raise KeyError(f"{key} is not a true/false key of default_config()")
    return node


#: Where `recorded_config_refusals` collects; ``None`` outside it.
_REFUSALS: ContextVar[list[str] | None] = ContextVar("config_refusals", default=None)


class ConfigRefusedError(ValueError):
    """A config value every reader refuses, named in the message.

    A `ValueError`, so a stage's own refusal catches it as before. Its own class
    because a verifier returns the message as one of its verdict's complaints,
    where it reads like any other: inside `recorded_config_refusals` each one
    raised is noted, so `friendchip verify` can tell "the config is refused"
    from "the outputs are wrong".
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        raised = _REFUSALS.get()
        if raised is not None:
            raised.append(message)


@contextlib.contextmanager
def recorded_config_refusals() -> Generator[list[str], None, None]:
    """The text of every `ConfigRefusedError` raised inside the block, in order.

    One caught and handled inside is listed too: the caller matches the texts
    against what it was told. Raised in another thread or process, one is not.
    """
    raised: list[str] = []
    token = _REFUSALS.set(raised)
    try:
        yield raised
    finally:
        _REFUSALS.reset(token)


#: (setting, value) pairs a non-refusing `config_switch` has already named, so a
#: sender read on every stage says a bad switch once, like `_warned_choices`.
_warned_switches: set[tuple[str, str]] = set()


def config_switch(
    config: Mapping[str, Any] | None,
    key: str,
    *,
    default: bool | None = None,
    name: str | None = None,
    invalid: bool | None = None,
) -> bool:
    """The value of the true/false config key ``key``, or a refusal.

    ``bool()`` reads the string ``"false"`` as on, so a hand-edited quoted switch
    ran the branch it names as off while the webapp drew its box unticked. Here a
    JSON ``true`` or ``false`` passes, an absent or null key gives the default, and
    anything else (a string, a number, a list) raises `ConfigRefusedError`, a
    `ValueError`, naming the key and the value, which a stage returns as rc=1
    before any work.

    Args:
        config: The experiment config, or `None` (the default value).
        key: The dotted config path, for example
            ``"growth_analysis.calculate_growth"``.
        default: The value for an absent or null key; `None` takes the key's
            ``default_config()`` value, and a key with none there raises `KeyError`.
        name: For a key with a ``*`` segment (``"movies.channels.*.natural"``), the
            entry to read, such as a channel name. It replaces the ``*``, in refusals
            too.
        invalid: For a reader that must never raise: the value used for
            anything but a JSON bool, after one warning. `None` (a stage) refuses.
    """
    path = [
        name if (part == "*" and name is not None) else part for part in key.split(".")
    ]
    node: Any = config
    for part in path:
        node = node.get(part) if isinstance(node, Mapping) else None
    if isinstance(node, bool):
        return node
    if node is None:
        return _config_switch_default(key) if default is None else default
    setting = ".".join(path)
    if invalid is not None:
        if (setting, repr(node)) not in _warned_switches:
            _warned_switches.add((setting, repr(node)))
            logger.warning(
                "[config] %s = %r is not a switch value: write true or false without "
                "quotes in friendchip_config.json. Read as %s until then.",
                setting,
                node,
                "on" if invalid else "off",
            )
        return invalid
    raise ConfigRefusedError(
        f"{'.'.join(path)} = {node!r} is not a switch value: write true or false "
        "without quotes in friendchip_config.json. A quoted or numeric value is "
        "refused rather than read as on or off."
    )


#: The mask sets the accessory_masks stage writes; ``optical_flow.mask_types`` naming one of
#: them is what makes the stage needed.
ACCESSORY_MASK_TYPES: tuple[str, ...] = ("binary", "shadow")


def flow_mask_types(config: Mapping[str, Any]) -> list[str]:
    """``optical_flow.mask_types``: the mask sets optical flow reads, one door.

    A list, or a comma-separated string; blank or absent is ``["binary"]``.

    Args:
        config: The experiment config.
    """
    value = _section(config, "optical_flow").get("mask_types")
    if isinstance(value, list):
        return name_list(value)
    if isinstance(value, str) and value.strip():
        return [v.strip() for v in value.split(",") if v.strip()]
    return ["binary"]


def accessory_masks_not_needed(config: Mapping[str, Any]) -> str | None:
    """Why no stage needs this run's masks, or `None` when one does.

    The accessory_masks stage writes them; optical flow is their only reader. The stage runs when
    ``optical_flow.enabled`` is on and ``optical_flow.mask_types`` names a set it
    writes. The pipeline runs this stage on every experiment, so off it returns
    at once (rc=0) instead of writing masks nothing reads. Raises `ValueError`
    for a switch that is not a JSON bool, which run and verify return as a
    refusal.

    Args:
        config: The experiment config.
    """
    if not config_switch(config, "optical_flow.enabled"):
        return (
            "Accessory masks are not needed: optical flow, their only reader, is "
            "disabled (optical_flow.enabled = false)."
        )
    wanted = [m for m in flow_mask_types(config) if m in ACCESSORY_MASK_TYPES]
    if not wanted:
        return (
            "Accessory masks are not needed: optical_flow.mask_types names none of "
            f"{', '.join(ACCESSORY_MASK_TYPES)}."
        )
    return None


def _section(config: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    value = config.get(name)
    return value if isinstance(value, Mapping) else {}


_DEFAULT_PIXEL_SIZE_UM = DEFAULT_PIXEL_SIZE_UM

#: The partner distances (µm) the proximity measurements answer for, absent any
#: config. Read by `proximity` (the per-cell-frame table) and the radius sweep's
#: fixed-distance bundles, so the two measure the same radii.
DEFAULT_DISTANCES_MICRONS = (5.0, 10.0, 15.0)


def _resolve_distances_microns(section: Mapping[str, Any]) -> list[float]:
    """The fixed partner distances (µm), from ``growth_radius_analysis.distances_microns``.

    Absent from the config entirely -> the defaults, so an experiment whose config
    predates the key gains the 5/10/15 µm bundles on its next run rather than
    keeping the `auto`-only tree that made the omission invisible. An explicit
    empty list is honoured as "none wanted" — that is the only way to turn them off.
    A value that is not a list means the defaults, and an entry that is not a
    number or is not above 0 is skipped; each WARNS once per process, naming the
    value, as an unknown enumerated setting does. The resolved distances
    are the same either way.

    Args:
        section: The ``growth_radius_analysis`` config section; only
            ``distances_microns`` is read.
    """
    setting = "growth_radius_analysis.distances_microns"
    raw = section.get("distances_microns")
    if raw is None:
        return list(DEFAULT_DISTANCES_MICRONS)
    if not isinstance(raw, (list, tuple)):
        key = (setting, repr(raw))
        if key not in _warned_choices:
            _warned_choices.add(key)
            logger.warning(
                "[config] %s %r is not a list - using the defaults %s µm instead. "
                "Valid values: a list of distances in µm above 0, or [] for none.",
                setting,
                raw,
                list(DEFAULT_DISTANCES_MICRONS),
            )
        return list(DEFAULT_DISTANCES_MICRONS)
    out: list[float] = []
    skipped: list[Any] = []
    for value in raw:
        try:
            um = float(value)
        except (TypeError, ValueError):
            skipped.append(value)
            continue
        if um > 0.0:
            out.append(um)
        else:
            skipped.append(value)
    if skipped:
        key = (setting, f"skipped {skipped!r}")
        if key not in _warned_choices:
            _warned_choices.add(key)
            logger.warning(
                "[config] %s: skipping %s (not a number above 0); using %s µm.",
                setting,
                ", ".join(repr(v) for v in skipped),
                out,
            )
    return out


def _threshold_distance(key: Any) -> float:
    """A distance key of a per-distance ``interface_threshold``, in µm."""
    try:
        return float(key)
    except (TypeError, ValueError) as exc:
        raise ConfigRefusedError(
            "growth_radius_analysis.interface_threshold is keyed by distance in µm "
            f"(5, 10, 15), got the key {key!r}"
        ) from exc


def _threshold_value(raw: Any, where: str) -> float:
    problem = f"interface_threshold{where} must be in [0, 1], got {raw!r}"
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigRefusedError(problem) from exc
    if not 0.0 <= value <= 1.0:
        raise ConfigRefusedError(problem)
    return value


def interface_thresholds(
    config: Mapping[str, Any], distances_um: Sequence[float]
) -> dict[float, float]:
    """``{distance µm: cut}`` — ``partner_fraction_<R>um >= cut`` puts a cell-frame in
    ``interface_<R>um``. The ONE resolver; every runner reads its cut from here.

    ``growth_radius_analysis.interface_threshold`` is a mapping keyed by distance
    (``{"5": 0.1, "10": 0.2, "15": 0.3}``; keys are µm, as JSON strings or
    numbers) or one number meaning the same cut at every distance. Absent ->
    ``DEFAULT_INTERFACE_THRESHOLDS``. A configured distance with no cut RAISES,
    naming it: a silent fallback is how an uncalibrated 0.1 reached every scope.
    The pre-schema-6 ``growth_radius_movies.partner_fraction_threshold`` is
    carried into this key by ``config.store.load_stage_config``,
    not read here. `is None`, not `or`: 0.0 is a legitimate (every-cell) cut.

    Args:
        config: The experiment config; `growth_radius_analysis.interface_threshold` is
            read (a legacy uncalibrated value is converted to the calibrated default
            first).
        distances_um: The partner distances (µm) to give a cut for, normally
            `growth_radius_analysis.distances_microns`; each must match a key of a
            per-distance mapping to within 1e-6 µm.
    """
    raw = _section(config, "growth_radius_analysis").get("interface_threshold")
    # A config not migrated past schema 6 still holding the uncalibrated 0.1 means
    # the calibrated default, exactly as the schema-7 migration rewrites it.
    converted = legacy_interface_threshold(config)
    if converted is not None:
        raw = converted
    table: Mapping[float, Any]
    if raw is None:
        table = DEFAULT_INTERFACE_THRESHOLDS
    elif isinstance(raw, Mapping):
        table = {_threshold_distance(k): v for k, v in raw.items()}
    else:
        uniform = _threshold_value(raw, "")
        return {float(d): uniform for d in distances_um}
    out: dict[float, float] = {}
    for d in distances_um:
        key = next((k for k in table if abs(k - float(d)) < 1e-6), None)
        if key is None:
            raise ConfigRefusedError(
                f"interface_threshold has no cut for {float(d):g} µm — give one per "
                "growth_radius_analysis.distances_microns entry "
                f"(configured for {sorted(table)} µm)"
            )
        out[float(d)] = _threshold_value(table[key], f" at {float(d):g} µm")
    return out


def _resolve_pixel_size_um(
    config: Mapping[str, Any],
    channel: str | None = None,
    default: float = _DEFAULT_PIXEL_SIZE_UM,
) -> float:
    """The experiment's one µm/px, ``growth_analysis.pixel_size_um`` (schema 12).

    *channel* is accepted and ignored: one calibration covers every channel. A
    pre-schema-12 per-channel map resolves through the store's one rule,
    ``legacy_pixel_size_um`` (its first value: what every run read from it),
    and says so when the map held other values; *default* only
    when the config names no usable value.
    """
    del channel
    raw = _section(config, "growth_analysis").get("pixel_size_um", default)
    if isinstance(raw, Mapping):
        value = legacy_pixel_size_um(config)
        others = legacy_pixel_size_disagreement(config)
        if others:
            # Rare: `load_stage_config` and webapp startup convert a map first.
            logger.warning(
                "growth_analysis.pixel_size_um is a per-channel map (pre-schema 12); "
                "using its first value %g µm/px, as every earlier run did, and NOT "
                "%s. Run `friendchip migrate` to store one value.",
                value,
                ", ".join(f"{v:g}" for v in others),
            )
        return value if value is not None else default
    if isinstance(raw, bool):
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def declared_interval_min(
    config: Mapping[str, Any], section: str = "growth_analysis"
) -> float | None:
    """``<section>.time_between_images_min`` in minutes, or None when it is unset.

    Args:
        config: The experiment config.
        section: The config section holding the key: ``growth_analysis``, or
            ``lineage_selection`` with its own copy.

    Raises:
        ConfigRefusedError: (a ValueError) when it is set to anything but a number
            above zero, so a verify says the config is refused and judges nothing.
    """
    raw = _section(config, section).get("time_between_images_min")
    if raw is None:
        return None
    problem = f"{section}.time_between_images_min must be a number of minutes > 0, got {raw!r}"
    if isinstance(raw, bool):
        raise ConfigRefusedError(problem)
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ConfigRefusedError(problem) from exc
    if not math.isfinite(value) or value <= 0:
        raise ConfigRefusedError(problem)
    return value


def frame_interval_min(config: Mapping[str, Any]) -> float:
    """The nominal minutes between frames: ``growth_analysis.time_between_images_min``,
    or its default when unset (`declared_interval_min`, which refuses a bad value).

    Args:
        config: The experiment config.
    """
    declared = declared_interval_min(config)
    return DEFAULT_TIME_BETWEEN_IMAGES_MIN if declared is None else declared


#: ---------------------------------------------------------------------------
#: THE RESULT-USABILITY CONTRACT — defined once here, honoured by every consumer
#: of a Greulich fit: this runner's MIC bar, its MIC markers and its CLI summary,
#: and `growth_database`'s `v_ic50_across_dates`.
#:
#: `fit_greulich` deliberately keeps finite numbers on a refused fit, because a
#: refusal is a *diagnostic worth reading*, not an error: an interaction between
#: strains can make a dose response non-monotone, which is why the monotonicity
#: guard refuses rather than fits. Those numbers belong in the CSV and NOWHERE in
#: a potency summary; presenting one as an ordinary MIC bar reports a response the
#: model does not describe as a drug potency.
#:
#: An unconstrained fit is a third state, not a second one: the model may be
#: right and the data merely thin, so its estimate is PROVISIONAL — drawn and
#: reported, marked as such, and never averaged in with well-determined ones.
FIT_STATUS_OK = "fit ok"
FIT_STATUS_UNCONSTRAINED = "unconstrained:"


def fit_usability(status: Any) -> str:
    """``"ok"`` | ``"provisional"`` | ``"refused"`` for a fit row's ``status``.

    A blank/absent status is a pre-contract vintage: it made no verdict, so it
    reads as ``"ok"`` rather than having a refusal invented for it (the mirror of
    the defect this contract closes).

    Args:
        status: A dose-response fit row's `status` text (`"fit ok"`,
            `"unconstrained: ..."` or a refusal reason); blank, NaN or `None` reads as
            ok.
    """
    text = "" if status is None else str(status).strip()
    if text.lower() in ("", "nan", "none", "<na>"):
        return "ok"
    if text == FIT_STATUS_OK:
        return "ok"
    if text.startswith(FIT_STATUS_UNCONSTRAINED):
        return "provisional"
    return "refused"


def _emit(callback: ProgressCallback | None, message: str) -> None:
    if callback is not None:
        callback(message)
    else:
        logger.info(message)


def frame_pair_stride(frame_numbers: list[int]) -> int | None:
    """The frame step one flow pair spans: the DOMINANT step of a frame list.

    The one definition of "a pair" shared by the producer (``optical_flow``) and the
    consumer (``growth_of``). A frame pair is a measurement over ONE step of the mask set;
    every rate conversion downstream assumes a single interval per pair (the
    acquisition interval, or ``growth_of.frame_interval_seconds`` for an
    intentionally strided set). So the step is the most common difference between
    consecutive absolute frame numbers — 1 for a full export, whatever the start
    frame, 10 for a uniformly strided one — with ties resolved to the finer step.
    ``None`` when there is no pair at all.

    Args:
        frame_numbers: The absolute frame numbers of the mask set, in any order;
            duplicates count once.
    """
    nums = sorted({int(f) for f in frame_numbers})
    deltas = [b - a for a, b in zip(nums, nums[1:], strict=False) if b > a]
    if not deltas:
        return None
    counts: dict[int, int] = {}
    for d in deltas:
        counts[d] = counts.get(d, 0) + 1
    return min(counts, key=lambda d: (-counts[d], d))


def report_positions_without_data(
    requested: Iterable[int],
    produced: Iterable[int],
    *,
    callback: ProgressCallback | None = None,
    config: Mapping[str, Any] | None = None,
) -> list[int]:
    """Name the positions that were asked for but contributed nothing, and warn.

    A per-split "this split doesn't cover this position" skip is expected in a
    multi-split experiment, so it can't fail a job on its own — but a position that
    produced no data under *any* split has silently vanished from the outputs. Both
    growth runners aggregate over splits and would otherwise report only their
    successes ("N position(s) OK"), which is true and misleading. Returns the sorted
    missing list for the caller's ``details``.

    Args:
        requested: The position numbers the stage was asked to run.
        produced: The position numbers that produced data under at least one split.
        callback: Progress callback the warning is sent to; `None` logs it at INFO
            instead. It is also logged as a warning either way.
        config: The experiment's config, so a chamber is named ``PosNN-kk``
            (`display_position_number`); `None` names every position plain.
    """
    missing = sorted(set(requested) - set(produced))
    if missing:
        names = display_position_list(config, missing)
        _emit(
            callback,
            f"WARNING: {len(missing)} requested position(s) produced no data and are "
            f"absent from the outputs: {names}",
        )
        logger.warning(
            "Positions absent from the outputs (no data in any split): %s", names
        )
    return missing


def read_registry(registry: Path) -> list[str]:
    """A registry is a JSON array of paths, or a newline-delimited list (# comments).

    Args:
        registry: Path to the registry file (`~` is expanded); an unreadable file raises
            `FileNotFoundError`.
    """
    import json

    try:
        text = Path(registry).expanduser().read_text()
    except OSError as exc:
        raise FileNotFoundError(
            f"Registry file not readable: {registry}: {exc}"
        ) from exc
    text_stripped = text.strip()
    if text_stripped.startswith("["):
        data = json.loads(text_stripped)
        return [str(x) for x in data]
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def expand_roots(
    roots: Iterable[str] | None,
    registry: Path | None = None,
    *,
    exclude: Iterable[str] = (),
) -> list[Path]:
    """Expand root globs, and an optional registry file, into directories.

    Every command that reads several experiments resolves its roots here:
    ``growth-database``, ``aggregate`` and the study registry. A glob, a literal path
    and an exclusion therefore mean the same thing in each.

    Patterns are ``~``-expanded and may be globs (``**`` allowed). A literal path is
    kept as it is. Results are deduplicated on their physical path and sorted within
    each pattern, so a registry's order is the output's order.

    ``exclude`` drops paths that an include pattern matches. A study uses it to keep a
    broad glob and leave out one unusable date, with the reason in its registry.

    The working directory is never searched by default: no pattern gives an empty
    result.

    Args:
        roots: Include patterns: literal paths or globs (`~` expanded, `**` allowed);
            `None` means none. Only matches that are directories are kept.
        registry: An optional registry file (`read_registry`) whose entries are appended
            after `roots`.
        exclude: Literal paths or globs dropped even when an include pattern matches
            them, compared by physical path.
    """
    import glob as _glob
    import os

    def _matches(pat: str) -> list[str]:
        pat = os.path.expanduser(pat)
        return (
            sorted(_glob.glob(pat, recursive=True)) if _glob.has_magic(pat) else [pat]
        )

    excluded = {os.path.realpath(m) for pat in exclude for m in _matches(pat)}
    patterns: list[str] = list(roots or [])
    if registry is not None:
        patterns.extend(read_registry(registry))

    found: list[Path] = []
    seen: set[str] = set()
    for pat in patterns:
        for m in _matches(pat):
            p = Path(m)
            if not p.is_dir():
                continue
            key = os.path.realpath(p)
            if key in seen or key in excluded:
                continue
            seen.add(key)
            found.append(p)
    return found


# The one name filter lives in the stdlib-only lower layer so io.splits and
# stages.reports can share it; re-exported for `_helpers`.
from friendchip.io import names as _names  # noqa: E402
from friendchip.io.names import name_list  # noqa: E402


def with_chambers(config: Mapping[str, Any], names: Iterable[str]) -> list[str]:
    """``names`` with each image that has chambers replaced by its chambers.

    An acquired position cut into chambers is not itself analysed:
    selecting ``Pos02`` selects ``Pos02-01`` and ``Pos02-02`` (its chambers, in
    order), so a selection rebuilt from the acquisition (bio2tiff, the webapp's
    position range, ``--positions Pos02``) still reaches them. Order kept, no
    duplicates.

    Args:
        config: The experiment's config.
        names: Position names, as ``positions.selected`` holds them.
    """
    chambers = chambered_images(config)
    out: list[str] = []
    for name in names:
        for each in chambers.get(str(name), [str(name)]):
            if each not in out:
                out.append(each)
    return out


def _resolve_positions(config: Mapping[str, Any]) -> list[str]:
    return with_chambers(
        config, name_list(_section(config, "positions").get("selected"))
    )


def _resolve_positions_int(config: Mapping[str, Any]) -> list[int]:
    """Return integer position indices of the selected position names.

    E.g. "Pos03" → 3, "Pos04-02" → 10402 (`_parse_position_index`). Used by growth analysis runners that key outputs by position number.
    An image with chambers gives its chambers' numbers (`with_chambers`).
    """
    raw = _section(config, "positions").get("selected") or []
    names = with_chambers(
        config, [str(p) for p in raw] if isinstance(raw, list) else []
    )
    result = [n for n in (_parse_position_index(p) for p in names) if n is not None]
    return sorted(set(result))


#: Runtime-only config key the CLI sets beside a ``--positions`` override: the
#: ``positions.selected`` list the config FILE holds, which the override replaced
#: for this run. Also listed in ``config.store.RUNTIME_ONLY_KEYS`` (stripped at
#: the write primitive), spelled twice because this submodule is stdlib-only.
FILE_POSITIONS_KEY = "_file_positions_selected"


def _file_positions_int(config: Mapping[str, Any]) -> list[int]:
    """The position numbers the config FILE selects, whatever ``--positions``
    narrowed this run to: what a declaration about the experiment (an excluded
    position) is checked against. Without the CLI's marker it is
    `_resolve_positions_int`; an empty list means the file selects none."""
    if FILE_POSITIONS_KEY not in config:
        return _resolve_positions_int(config)
    return _resolve_positions_int(
        {
            "positions": {"selected": config.get(FILE_POSITIONS_KEY)},
            # the chambers, so the file's selection expands as the run's does
            "crop_stabilisation": _section(config, "crop_stabilisation"),
        }
    )


def fluorescence_is_expression(
    config: Mapping[str, Any], *, invalid: bool | None = None
) -> bool:
    """``acquisition.fluorescence_is_expression``: fluorescence measures, not labels.

    Read through `config_switch`: ``bool()`` read a quoted
    ``"false"`` as on, which ran a labelled co-culture as one strain with
    reporters. Every stage refuses such a value by name before its runner starts
    (`stages.registry.validate_stage`), so a runner never reaches the raise.

    Args:
        config: The experiment config; only `acquisition.fluorescence_is_expression` is
            read (absent or null means False).
        invalid: For a reader that must never raise (`friendchip status`, the webapp's
            hints): the value for anything but a JSON bool, after one warning. `None`
            refuses.

    Raises:
        ValueError: when the key holds anything but a JSON true or false and
            ``invalid`` is `None`.
    """
    return config_switch(
        config, "acquisition.fluorescence_is_expression", invalid=invalid
    )


def nonfluorescent_strain(
    config: Mapping[str, Any] | None, *, invalid: bool | None = None
) -> bool:
    """``acquisition.nonfluorescent_strain``: one strain of a co-culture has no
    fluorescence, and is what the labelled strain's marker does not call.

    Args:
        config: The experiment config; absent or null means False.
        invalid: As in `fluorescence_is_expression`: the value for anything but a JSON
            bool, for a reader that must never raise. `None` refuses.
    """
    return config_switch(config, "acquisition.nonfluorescent_strain", invalid=invalid)


def reporter_channels(config: Mapping[str, Any]) -> list[str]:
    """The selected channels that are reporters to MEASURE, never strains to track.

    Empty unless `fluorescence_is_expression` is on; then every selected channel
    that is not a transmitted-light one. One strain carrying PptsG-mCherry
    and ParaE-GFP has both in every cell, so sorting its cells by colour would make
    two false strains and turn a promoter switching on into a cell leaving a track.

    Args:
        config: The experiment config; `acquisition.fluorescence_is_expression` and
            `channels.selected` are read.
    """
    if not fluorescence_is_expression(config):
        return []
    return [
        c
        for c in name_list(_section(config, "channels").get("selected"))
        if c.lower() not in NON_STRAIN_CHANNELS
    ]


def reporter_background_column(channel: str, background: str) -> str:
    """The lineage-table column of one reporter background, e.g. ``background_gap_GFP``.

    Args:
        channel: The reporter channel's name, spelled as in the lineage table's columns
            (e.g. `GFP`).
        background: One of `REPORTER_BACKGROUNDS`.
    """
    return f"background_{background}_{channel}"


def reporter_columns(channel: str) -> tuple[str, ...]:
    """``(mean, *backgrounds)``: the lineage-table columns of one reporter.

    The cell's mean first, then one background column per `REPORTER_BACKGROUNDS`
    entry, in that order. The ONE spelling: ``lineage`` writes them and every reader
    looks them up through here, so a rename cannot leave a reader on the old name.

    Args:
        channel: The reporter channel's name, spelled as in the lineage table's columns
            (e.g. `GFP`).
    """
    return (
        f"intensity_mean_{channel}",
        *(reporter_background_column(channel, bg) for bg in REPORTER_BACKGROUNDS),
    )


def expression_column(channel: str, background: str) -> str:
    """The per-cell-frame column name of ``channel`` minus one background.

    Args:
        channel: The reporter channel's name.
        background: The background subtracted, one of `REPORTER_BACKGROUNDS`.
    """
    return f"expression_{channel}_minus_{background}"


def expression_value_column(background: str) -> str:
    """``expression_minus_<background>``: a column of `expression_columns`' frame.

    Args:
        background: One of `REPORTER_BACKGROUNDS`.
    """
    return f"expression_minus_{background}"


def expression_columns(df: Any, channel: str) -> Any:
    """``DataFrame[expression_minus_<bg> for each background]`` for one reporter.

    The cell's mean minus each of `REPORTER_BACKGROUNDS`, per cell-frame, from a
    lineage table, in that order (`expression_value_column` names each). A NaN
    anywhere (an unmeasured frame, a cell with too few cell-free pixels around it)
    stays NaN: never zero, never another background. There is no bleed-through
    correction in any column.

    Args:
        df: A lineage per-cell table (a pandas DataFrame) holding the reporter's
            columns (`reporter_columns`); not modified. A missing column raises
            `KeyError`.
        channel: The reporter channel's name.
    """
    import pandas as pd  # scope stays stdlib-only at import

    mean = pd.to_numeric(df[reporter_columns(channel)[0]], errors="coerce")
    return pd.DataFrame(
        {
            expression_value_column(bg): mean
            - pd.to_numeric(
                df[reporter_background_column(channel, bg)], errors="coerce"
            )
            for bg in REPORTER_BACKGROUNDS
        }
    )


def missing_reporter_columns(
    columns: Iterable[str], reporters: Iterable[str]
) -> list[str]:
    """The reporter columns a lineage table's header lacks, in a stable order.

    A table written before the reporter measurement (or before one of its
    backgrounds) lacks some; the analyses refuse it rather than fall back to the
    Phase ``intensity_mean``.

    Args:
        columns: A lineage table's column names (its header).
        reporters: The reporter channel names (`reporter_channels`); their columns are
            checked in this order.
    """
    have = set(columns)
    return [
        col for name in reporters for col in reporter_columns(name) if col not in have
    ]


def reporter_table_refusal(
    pos_dirs: Iterable[Path],
    channels: Iterable[str],
    split_tokens: Iterable[str],
    reporters: Iterable[str],
) -> str | None:
    """Why a reporter analysis cannot run on these lineage tables, or ``None``.

    Reads each table's HEADER in the analysis's scope and names the first one that
    lacks a reporter column: it was written before the reporter measurement (or
    before one of its backgrounds), and the analysis refuses it rather than fall back
    to the Phase ``intensity_mean``. It runs on the DRIVER, before any
    output: both loaders swallow a worker's exception into a warning and rc=0.

    Args:
        pos_dirs: The analysis's `Tracking/PosNN/` position directories.
        channels: The channels whose lineage tables are checked under each position.
        split_tokens: The split tokens to check each channel under (`ROOT_SPLIT_TOKEN`
            for an unsplit experiment).
        reporters: The reporter channel names whose columns every table must hold; empty
            gives `None` without reading anything.
    """
    import pandas as pd  # scope stays stdlib-only at import

    reporters = list(reporters)
    if not reporters:
        return None
    channels = list(channels)
    tokens = list(split_tokens)
    for pos_dir in pos_dirs:
        for token in tokens:
            for ch in channels:
                files = split_lineage(pos_dir, ch, token)
                if files is None or not files.updated_csv.exists():
                    continue
                # Beside a fit of an earlier lineage run, the table lineage wrote:
                # the fit is growth_analysis's to redo (`stale_cut_refusal`), and
                # "run lineage again" was a dead end.
                csv = files.updated_or_raw()
                try:
                    header = pd.read_csv(csv, nrows=0).columns
                except (ValueError, OSError):
                    continue  # unreadable: the loader's own warning names it
                lacking = missing_reporter_columns(header, reporters)
                if lacking:
                    return (
                        f"{csv} lacks {', '.join(lacking)}: the lineage table "
                        "predates this reporter measurement; run lineage again"
                    )
    return None


#: The lineage setting that leaves the per-cell size, shape and intensity columns
#: out of the lineage tables.
SKIP_CELL_PROPS_KEY = "lineage.skip_cell_props"
#: The per-cell property columns lineage writes: all of them, or none under
#: `SKIP_CELL_PROPS_KEY`. A table holding none of them was built with it on.
CELL_PROP_COLUMNS = (
    "area",
    "edges_min_row",
    "edges_min_col",
    "edges_max_row",
    "edges_max_col",
    "y",
    "x",
    "intensity_mean",
    "intensity_min",
    "intensity_max",
    "minor_axis_length",
    "major_axis_length",
    "perimeter",
    "solidity",
)


def skipped_cell_props_refusal(tables: Iterable[Path]) -> str | None:
    """Why a stage cannot read these lineage tables, or ``None``.

    A table built with `lineage.skip_cell_props` on has none of the `CELL_PROP_COLUMNS`
    (area, centroid, axes, intensity). The growth analyses need them, so the stage
    refuses the table by name. The text names no stage, because the movies and
    the Tracking Viewer show it too.

    A table that holds any of these columns passes, and so does a table with no rows:
    the setting drops all of them together.

    The check reads what is on disk, not the current setting. It reads the table lineage
    wrote (`RAW_LINEAGE_CSV_NAME`) when that sits beside the one given, since an older
    growth-rate table can still carry the columns. It runs on the driver, before any
    output.

    Args:
        tables: Lineage tables (either name) or their `lineage/` directories.
    """
    import pandas as pd  # scope stays stdlib-only at import

    seen: set[Path] = set()
    for table in tables:
        table = Path(table)
        lineage_dir = table if table.is_dir() else table.parent
        if lineage_dir in seen:
            continue
        seen.add(lineage_dir)
        # The table lineage wrote: a split cut out of a whole movie is checked on
        # the movie's own, which exists before the first cut.
        raw = lineage_files(lineage_dir).movie_csv
        csv = raw if raw.is_file() else table
        if csv.is_dir():
            continue
        try:
            head = pd.read_csv(csv, nrows=1)
        except (ValueError, OSError):
            continue  # unreadable or empty: the stage's own reader names it
        if head.empty:
            continue
        if not any(c in head.columns for c in CELL_PROP_COLUMNS):
            return (
                f"{csv} has no cell properties (no area, centroid, axes or "
                f"intensity): lineage was run with {SKIP_CELL_PROPS_KEY} on, which "
                f"leaves them out. Turn {SKIP_CELL_PROPS_KEY} off and run lineage "
                "again."
            )
    return None


def declared_cut_window(
    config: Mapping[str, Any], position: str, split: str
) -> tuple[int, int] | None:
    """The frames a declared split is cut to at one position, or ``None``.

    The split's ``splits.split_ranges`` range within the position's export
    range, clipped as the span tracking ran over is (`io.splits.tracked_span`):
    the window growth_analysis cuts a whole-movie table to.
    ``None`` when no declared split has this name (separators and case ignored).

    Args:
        config: The experiment config.
        position: The position folder name (``PosNN`` or a chamber's
            ``PosNN-kk``).
        split: The split's name or token.
    """
    from friendchip.io.splits import _normalize_token, tracked_span

    key = _normalize_token(str(split).strip())
    for entry in _resolve_split_ranges(config, refuse_collisions=False):
        if _normalize_token(entry[0]) == key:
            return tracked_span(
                [entry], _resolve_frame_range_for_position(config, position)
            )
    return None


def split_left_uncut(config: Mapping[str, Any], split: str) -> bool:
    """Whether ``growth_analysis.selected_splits`` leaves ``split`` out.

    growth_analysis cuts every declared split of a whole-movie tree unless its
    selection names others; a split it leaves out is never cut, so a reader
    skips it, named (`LEFT_UNCUT`), as on a per-split tree. Names
    are compared with separators and case ignored.

    Args:
        config: The experiment config.
        split: The split's name or token.
    """
    from friendchip.io.splits import _normalize_token, normalize_selected_splits

    stage = _section(config, "growth_analysis")
    selection = {
        _normalize_token(str(s).strip())
        for s in normalize_selected_splits(stage.get("selected_splits"))
        if str(s).strip()
    }
    return bool(selection) and _normalize_token(str(split).strip()) not in selection


class _CutVerdict(NamedTuple):
    """One split cut's standing, as `stale_cut_refusal` judges it."""

    handle: SplitLineage
    #: ``PosNN/<Channel>/<split>``, as the refusal names it.
    label: str
    #: `stale_cut_reason`'s answer: ``None`` for a cut a stage reads.
    reason: str | None
    #: ``growth_analysis.selected_splits`` leaves the split out.
    left_out: bool
    #: The cut folder is on disk.
    on_disk: bool


def _cut_verdicts(
    config: Mapping[str, Any], handles: Iterable[SplitLineage]
) -> Iterable[_CutVerdict]:
    """Each declared split cut among ``handles`` with its standing: the one rule.

    A handle that is no cut, and the cut of a split the config no longer
    declares (no stage reads it; growth_analysis removes it), give none.
    `stale_cut_refusal` and `left_out_stale_cuts` both read it, so the cuts
    the cleanup removes are exactly those a stage refuses as left out.
    """
    for lin in handles:
        if not lin.is_cut or lin.stacks_dir is None:
            continue
        position = lin.stacks_dir.parent.parent.name
        declared = declared_cut_window(config, position, lin.split or "")
        if declared is None:
            continue  # a split no longer declared is read by no stage
        left_out = split_left_uncut(config, lin.split or "")
        yield _CutVerdict(
            lin,
            f"{position}/{lin.stacks_dir.parent.name}/{lin.split}",
            stale_cut_reason(lin, declared, left_out=left_out),
            left_out,
            lin.lineage_dir.is_dir(),
        )


def left_out_stale_cuts(
    config: Mapping[str, Any], handles: Iterable[SplitLineage]
) -> list[tuple[SplitLineage, str]]:
    """The stale cuts on disk of splits growth_analysis leaves out, with the reason.

    Exactly the cuts `stale_cut_refusal` refuses with `left_out_cut_advice`:
    on disk, stale (`stale_cut_reason`), of a declared split
    ``growth_analysis.selected_splits`` leaves out. No stage cuts such a split
    again, so `friendchip cleanup` removes them; the split is then skipped
    (`LEFT_UNCUT`). A selected split's stale cut, a current cut and a split
    not cut are never among them.

    Args:
        config: The experiment config, for each split's declared window and
            ``growth_analysis.selected_splits``.
        handles: Lineage handles resolved with ``unfinished=True``, so a stale
            cut is among them.
    """
    return [
        (v.handle, v.reason)
        for v in _cut_verdicts(config, handles)
        if v.reason is not None and v.left_out and v.on_disk
    ]


def _fit_place(lin: SplitLineage) -> tuple[str, str | None]:
    """``(label, split folder)`` of a handle that is no cut: ``PosNN/<Channel>`` and
    ``None`` for a channel's root ``lineage/``, ``PosNN/<Channel>/<split>`` and the
    folder's name for a split's own. Read off the path: a handle wrapped from a
    directory carries neither its channel nor its split."""
    folder = lin.lineage_dir.parent
    above = [folder.name, folder.parent.name, folder.parent.parent.name]
    if (
        above[2].lower().startswith("pos")
        and _parse_position_index(above[2]) is not None
    ):
        return f"{above[2]}/{above[1]}/{above[0]}", above[0]
    return f"{above[1]}/{above[0]}", None


def _stale_fits(
    config: Mapping[str, Any], handles: Iterable[SplitLineage]
) -> list[str]:
    """Each reason some of ``handles`` hold growth_analysis's fit of an earlier
    lineage table (`SplitLineage.stale_fit_reason`), after the ones it holds for.

    A handle that is a cut is judged by its own record (`_cut_verdicts`). With
    splits declared, the root's table and one of a split no longer declared give
    none, as there: no stage reads them and growth_analysis does not refit them,
    unless ``growth_analysis.selected_splits`` names the folder.
    """
    from friendchip.io.splits import normalize_selected_splits, undeclared_split_folder

    declared = [e[0] for e in _resolve_split_ranges(config, refuse_collisions=False)]
    selecting = bool(
        normalize_selected_splits(
            _section(config, "growth_analysis").get("selected_splits")
        )
    )
    by_reason: dict[str, list[str]] = {}
    for lin in handles:
        if lin.is_cut or (why := lin.stale_fit_reason()) is None:
            continue
        label, split = _fit_place(lin)
        left_out = split is not None and split_left_uncut(config, split)
        if undeclared_split_folder(split, declared) and (
            split is None or left_out or not selecting
        ):
            continue
        by_reason.setdefault(
            f"{why}; {LEFT_OUT_FIT_ADVICE if left_out else RECUT_ADVICE}", []
        ).append(label)
    return [f"{', '.join(labels)}: {why}" for why, labels in by_reason.items()]


def stale_cut_refusal(
    config: Mapping[str, Any], handles: Iterable[SplitLineage], *, rates: bool = True
) -> str | None:
    """Why a stage cannot read these splits' growth tables, or ``None``.

    On a whole-movie tree, a split's cut is read only while it matches the current movie
    table and the window the config declares (`stale_cut_reason`). Refused,
    each split named:

    * a stale cut, also of a split that ``growth_analysis.selected_splits`` leaves out;
    * a declared split that is not cut yet (`NOT_CUT_YET`);
    * a split outside the span the movie was tracked over (`RETRACK_ADVICE`).

    A split with no cut that the selection leaves out is skipped with one warning
    (`LEFT_UNCUT`). The cut of a split no longer declared passes, because no
    stage reads it.

    On any other tree, a fitted growth table older than its lineage table is refused too
    (`SplitLineage.stale_fit_reason`).

    Runs on the driver, before any output.

    Args:
        config: The experiment config, for each split's declared window.
        handles: The lineage handles the stage reads, resolved with
            ``unfinished=True`` so a stale cut is among them.
        rates: ``False`` for a stage that can do without growth_analysis's
            rates and reads the table lineage wrote beside a stale fit
            (`SplitLineage.updated_or_raw`): only cuts are judged.
    """
    handles = list(handles)
    stale: list[str] = []
    skipped: list[str] = []
    for verdict in _cut_verdicts(config, handles):
        # A split with no cut folder that growth_analysis.selected_splits leaves
        # out is skipped whatever the reason it has none: not cut yet, or
        # declared outside the tracked span. A cut on disk is
        # refused when stale, left out or not; left out, its reason says that
        # growth_analysis will not cut it again.
        never_cut = verdict.reason is not None and not verdict.on_disk
        if never_cut and verdict.left_out:
            skipped.append(f"{verdict.label}: {LEFT_UNCUT}")
        elif verdict.reason:
            stale.append(f"{verdict.label}: {verdict.reason}")
    if skipped:
        logger.warning("Split(s) not read: %s", "; ".join(skipped))
    fits = _stale_fits(config, handles) if rates else []
    return (
        "; ".join(
            f"{what} not readable: {'; '.join(found)}"
            for what, found in (
                ("split cut(s)", stale),
                ("growth table(s) of an earlier lineage run", fits),
            )
            if found
        )
        or None
    )


#: The bio2tiff export record's per-entry key for a channel's frames the microscope
#: did not acquire (a loop a mixed-cadence file skipped), as runs.
NOT_ACQUIRED_KEY = "not_acquired"


def frame_runs(frames: Iterable[int]) -> list[list[int]]:
    """Sorted frame numbers folded into inclusive ``[first, last]`` runs, the shape
    the export record and the identity records store frame sets in.

    Args:
        frames: Frame numbers, in any order, repeats allowed.
    """
    runs: list[list[int]] = []
    for frame in sorted(set(frames)):
        if runs and frame == runs[-1][1] + 1:
            runs[-1][1] = frame
        else:
            runs.append([frame, frame])
    return runs


def not_acquired_by_dir(
    tiff_root: Path | str | None,
) -> dict[tuple[str, str], frozenset[int]]:
    """``{(PosNN, channel): frames}`` the export recorded as not acquired, for every
    channel that has any. The one parser of the record's ``not_acquired`` runs.

    Read from `Tiff/_bio2tiff_export.json`, never inferred from a missing TIFF: a
    TIFF lost after the export is a gap, not a skipped loop. Empty when
    there is no record or nothing skipped.

    Args:
        tiff_root: The experiment's TIFF root (`Tiff/`); `None` gives an empty map.
    """
    if tiff_root is None:
        return {}
    record = Path(tiff_root) / "_bio2tiff_export.json"
    try:
        files = json.loads(record.read_text(encoding="utf-8")).get("files") or []
    except (OSError, ValueError, AttributeError):
        return {}
    out: dict[tuple[str, str], set[int]] = {}
    for entry in files:
        if not isinstance(entry, Mapping) or not entry.get(NOT_ACQUIRED_KEY):
            continue
        parts = [p for p in str(entry.get("dir") or "").split("/") if p]
        if len(parts) != 2:
            continue
        frames = out.setdefault((parts[0], parts[1]), set())
        for span in entry.get(NOT_ACQUIRED_KEY) or []:
            with contextlib.suppress(TypeError, ValueError, IndexError):
                frames.update(range(int(span[0]), int(span[1]) + 1))
    return {key: frozenset(v) for key, v in out.items() if v}


def not_acquired_frames(
    tiff_root: Path | str | None, position: str, channel: str
) -> frozenset[int]:
    """The frames of ``position``/``channel`` the export recorded as not acquired
    (`not_acquired_by_dir`); empty when none are.

    Args:
        tiff_root: The experiment's TIFF root (`Tiff/`); `None` gives an empty set.
        position: The position directory name (`PosNN`).
        channel: The channel directory name.
    """
    return not_acquired_by_dir(tiff_root).get((position, channel), frozenset())


def export_settings(config: Mapping[str, Any]) -> tuple[str, bool]:
    """``(digitizer_bits, apply_contrast)``: the two settings bio2tiff turns a raw
    frame's counts into a TIFF's with, read once for the run and its preview.

    The one door for both, so a reader of the TIFFs (the movies' display range in
    raw counts) cannot disagree with the writer about whether the counts moved.

    Args:
        config: The experiment config; `acquisition.digitizer_bits` (default
            ``"16"``) and `acquisition.contrast_adjustment` (default off) are read,
            and contrast is never applied with `fluorescence_is_expression` on.

    Raises:
        ValueError: when `acquisition.contrast_adjustment` or
            `acquisition.fluorescence_is_expression` is not a JSON true or false
            (`config_switch`): `bool()` read a quoted
            ``"false"`` as on and stretched every frame. Its callers, bio2tiff's run
            and preview and the movies run, answer it as a refusal.
    """
    acquisition = _section(config, "acquisition")
    # Both switches read whatever the other says, so a quoted reporter switch is
    # refused here too, inside the callers' refusal.
    contrast = config_switch(config, "acquisition.contrast_adjustment")
    expression = fluorescence_is_expression(config)
    return (
        str(acquisition.get("digitizer_bits") or "16"),
        # A per-frame stretch erases what a reporter measures.
        contrast and not expression,
    )


def export_was_raw(tiff_root: Path | str | None, position: str, channel: str) -> bool:
    """Whether ``position``/``channel``'s TIFFs were exported WITHOUT the contrast
    stretch, by the export's own record.

    The one reader of that fact. Read from `Tiff/_bio2tiff_export.json`, never from
    the config: turning `acquisition.contrast_adjustment` on or off does nothing to
    TIFFs already on disk. Raw only when every record entry for the directory says
    ``contrast_adjustment: false``; no record, no entry, or an entry with no recorded
    params is a stretched (legacy) export, so an old tree is never transformed twice.

    Args:
        tiff_root: The experiment's TIFF root (`Tiff/`); `None` reads as stretched.
        position: The position directory name (`PosNN`).
        channel: The channel directory name.

    Raises:
        ValueError: The directory's entries disagree (one source exported raw,
            another stretched), so its frames are not one kind; re-export it.
    """
    if tiff_root is None:
        return False
    record = Path(tiff_root) / "_bio2tiff_export.json"
    try:
        files = json.loads(record.read_text(encoding="utf-8")).get("files") or []
    except (OSError, ValueError, AttributeError):
        return False
    target = f"{position}/{channel}"
    kinds = {
        isinstance(params := entry.get("params"), Mapping)
        and params.get("contrast_adjustment") is False
        for entry in files
        if isinstance(entry, Mapping) and str(entry.get("dir") or "") == target
    }
    if len(kinds) > 1:
        raise ValueError(
            f"{record}: {target} holds frames exported both with and without the "
            "contrast stretch; re-export the channel with one setting"
        )
    return kinds == {True}


def restore_export_contrast(
    config: Mapping[str, Any],
    tiff_root: Path | str | None,
    position: str,
    channel: str,
) -> bool:
    """Whether a stage that computes on ``position``/``channel``'s TIFF pixels applies
    the export's contrast transform to each frame itself.

    Segmentation, stabilisation, denoising, optical flow and the webapp's ROI seeding
    were built and tuned on stretched TIFFs, and the Phase transform is not linear
    (gamma 0.6), so it survives Omnipose's own normalisation. On a raw export
    (`export_was_raw`) they apply `adjust_contrast` to the full frame as read, before
    any crop or shift, and so receive the bytes a stretched export writes: one
    segmentation method across old and new experiments. Never with
    `fluorescence_is_expression` on: those experiments are always exported raw and
    have always been segmented raw.

    Args:
        config: The experiment config; only `acquisition.fluorescence_is_expression`
            is read.
        tiff_root: The experiment's TIFF root (`Tiff/`) whose record is read.
        position: The position's name; a chamber reads its source's record entry
            (`source_position`).
        channel: The channel directory name.
    """
    if fluorescence_is_expression(config):
        return False
    return export_was_raw(tiff_root, source_position(config, position), channel)


def reporter_export_refusal(
    config: Mapping[str, Any], tiff_root: Path | None
) -> str | None:
    """Why this export cannot be measured as expression, or None when it can.

    Checked against the export's own record, not the config: `contrast_adjustment`
    stretches every frame to the full range on its own percentiles, which erases
    the frame-to-frame and cell-to-cell levels, and turning the setting on or off
    does nothing to TIFFs already on disk. An entry with no recorded params could
    be either, so it refuses too.

    Args:
        config: The experiment config; its reporter channels come from
            `reporter_channels`, and none gives `None`.
        tiff_root: The experiment's TIFF root (`Tiff/`), whose `_bio2tiff_export.json`
            is read; `None` (no TIFF directory) refuses.
    """
    reporters = {c.lower() for c in reporter_channels(config)}
    if not reporters:
        return None
    fix = "re-run bio2tiff with acquisition.fluorescence_is_expression on"
    if tiff_root is None:
        return f"no Tiff directory; {fix}"
    record = Path(tiff_root) / "_bio2tiff_export.json"
    try:
        files = json.loads(record.read_text(encoding="utf-8")).get("files") or []
    except (OSError, ValueError) as exc:
        return f"no readable export record at {record} ({exc}); {fix}"
    seen = False
    for entry in files:
        channel = Path(str(entry.get("dir", ""))).name.lower()
        if channel not in reporters:
            continue
        seen = True
        params = entry.get("params") or {}
        if params.get("contrast_adjustment") is not False:
            return (
                f"{entry.get('dir')} was exported with the contrast stretch (or its "
                f"record does not say), so its intensity is not a measurement; {fix}"
            )
    return None if seen else f"the export record lists no reporter channel; {fix}"


def _resolve_channels(config: Mapping[str, Any], stage: str | None = None) -> list[str]:
    """The channels a stage works on: `channels.selected`, narrowed by
    `<stage>.channels`.

    The stages before tracking need every selected channel: Phase is the stabilisation
    reference, and GFP can be derived from it. No growth analysis reads Phase on a
    co-culture, so `<stage>.channels` can leave it out of later stages.

    An empty `<stage>.channels` (the default) inherits `channels.selected`. The
    exception is STRAIN_DEFAULT_STAGES (tracking and lineage), where empty means the
    strain channels: NON_STRAIN_CHANNELS are dropped unless nothing else is selected. List Phase there to track it.

    A name the experiment does not select is dropped with a warning, because no images
    exist for it.
    """
    # The 60-of-180 measurement was the 2026-08-13 experiment.
    selected = name_list(_section(config, "channels").get("selected"))
    reporters = {c.lower() for c in reporter_channels(config)}
    if reporters:
        # Exported (bio2tiff and movies read channels.selected themselves) and
        # measured by lineage, but no stage works on them as a channel.
        selected = [c for c in selected if c.lower() not in reporters]
    elif nonfluorescent_strain(config):
        # As the reporters: `channels.selected` is what is exported; what a stage works
        # on is the marker and the strain it does not label. A colour no
        # strain carries, acquired for the light exposure alone, is not one of them.
        # A back-edge in the helper order, lazy as in `growth_channels`.
        from .factors import marker_channel

        marker, _why = marker_channel(config)
        if marker is not None:
            selected = [
                c for c in selected if c == marker or c.lower() in NON_STRAIN_CHANNELS
            ] + [NONFLUOR_CHANNEL]
    if not stage:
        return selected
    default = selected
    if stage in STRAIN_DEFAULT_STAGES:
        # Empty = the strain channels (user, 2026-11-14): Phase is dropped unless it
        # is all there is (label-free or reporter experiments), the rule
        # `configured_growth_channels` applies to the growth stages.
        default = [
            c for c in selected if c.lower() not in NON_STRAIN_CHANNELS
        ] or selected
    override = name_list(_section(config, stage).get("channels"))
    if not override:
        return default
    known = {c.lower(): c for c in selected}
    kept = [known[c.lower()] for c in override if c.lower() in known]
    unknown = [c for c in override if c.lower() not in known]
    if unknown:
        logger.warning(
            "%s.channels names %s, which channels.selected does not offer (%s) — "
            "ignoring those.",
            stage,
            ", ".join(unknown),
            ", ".join(selected) or "nothing",
        )
    if not kept:
        logger.warning(
            "%s.channels selects no channel the experiment has — falling back to "
            "the stage's default (%s).",
            stage,
            ", ".join(default) or "nothing",
        )
        return default
    if NONFLUOR_CHANNEL in selected and NONFLUOR_CHANNEL not in kept:
        # A narrowing is written in colours (a template's `[GFP, mCherry]`), so it
        # cannot name this strain: left out, the partner was never
        # tracked, at rc=0.
        kept.append(NONFLUOR_CHANNEL)
    return kept


def condition_timeline(config: Mapping[str, Any]) -> list[tuple[str | None, int]]:
    """The DISPLAY condition timeline: ``[(label, start frame), ...]`` as declared.

    ``movies.timelapse_labels`` — what medium the cells are in from frame f on, the
    lab book's switch times (its pre-rename spelling ``movies.lif_splits`` is carried
    into it on load, ``config.store.SUPERSEDED_KEYS``).
    Deliberately NOT ``splits.split_ranges`` (the analysis window, which may be
    inset past a transient). The ONE reader: movies draws its overlay from it and
    single_cell_analysis its post-switch window, which used to be two parsers with
    two rules for a duplicate start. Entries without a usable
    ``start_frame`` are skipped; order and duplicates are the caller's to resolve.

    Args:
        config: The experiment config; only `movies.timelapse_labels` is read (not a
            list means no timeline).
    """
    mv = _section(config, "movies")
    raw = mv.get("timelapse_labels")
    if not isinstance(raw, list):
        return []
    out: list[tuple[str | None, int]] = []
    for entry in raw:
        if not isinstance(entry, Mapping) or entry.get("start_frame") is None:
            continue
        try:
            start = int(entry["start_frame"])
        except (TypeError, ValueError):
            continue
        out.append((str(entry.get("name", "")) or None, start))
    return out


def _resolve_split_ranges(
    config: Mapping[str, Any], *, refuse_collisions: bool = True
) -> list[tuple[str, int, int]]:
    """Return [(split_name, start_frame, end_frame), ...] from config splits.

    Raises ``ValueError`` when two names would share an output folder, or one would get a reserved folder name such as
    ``Verifications`` — a hand-edited config bypasses the webapp's
    check. ``refuse_collisions=False`` returns the names regardless, for a
    reader that only asks which split folders the config declares (a
    fingerprint must not fail on a config every stage would refuse).
    """
    splits_cfg = _section(config, "splits")
    raw = splits_cfg.get("split_ranges", [])
    if not isinstance(raw, list):
        return []
    result: list[tuple[str, int, int]] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        name = str(entry.get("name", "split"))
        rng = entry.get("range")
        if isinstance(rng, list) and len(rng) == 2:
            try:
                result.append((name, int(rng[0]), int(rng[1])))
            except (TypeError, ValueError):
                continue
    if not refuse_collisions:
        return result
    from friendchip.io.splits import split_name_collisions

    problems = split_name_collisions(n for n, _s, _e in result)
    if problems:
        raise ConfigRefusedError(
            "splits.split_ranges: "
            + "; ".join(problems)
            + ". Each split needs a folder of its own: two splits in one folder "
            "overwrite each other's outputs, and a reserved folder name is never "
            "read as a split."
        )
    return result


def _tiff_root(config: Mapping[str, Any], source_dir: Path) -> Path:
    """Return the TIFF root directory from config, resolved relative to source_dir."""
    paths = _section(config, "paths")
    raw = paths.get("tiff_directory") or "Tiff"
    p = Path(str(raw)).expanduser()
    return p if p.is_absolute() else source_dir / p


#: Several chambers on one image: chamber k of acquired
#: position NN is named ``PosNN-kk`` (``Pos02-02``) and numbered
#: CHAMBER_NUMBER_OFFSET + NN x CHAMBER_NUMBER_BASE + k (10202); both convert by
#: arithmetic (`io.names.position_name` / `parse_position_index`). Its
#: ``crop_stabilisation.positions`` entry names the acquired position as
#: ``source``; the raw TIFFs, the frame clock and the export record are the
#: source's. An image with chambers is not itself analysed.
CHAMBER_NUMBER_BASE = _names.CHAMBER_NUMBER_BASE
CHAMBER_NUMBER_OFFSET = _names.CHAMBER_NUMBER_OFFSET
#: The most chambers one image can be cut into: k runs 1 to this.
MAX_CHAMBERS_PER_IMAGE = _names.MAX_CHAMBERS_PER_IMAGE
position_name = _names.position_name
chamber_parts = _names.chamber_parts


def chamber_name(source: str, k: int) -> str:
    """The analysed position name of chamber ``k`` of acquired position ``source``.

    ``chamber_name("Pos02", 2)`` is ``"Pos02-02"``, number 10202.
    Raises `ValueError` for a ``source`` that cannot have chambers (no ``PosNN``
    number, a chamber, or a number over `io.names.MAX_CHAMBERED_IMAGE`) or a
    ``k`` outside 1 to `MAX_CHAMBERS_PER_IMAGE`.

    Args:
        source: The acquired position's name (``PosNN``).
        k: The chamber's number on that image.
    """
    number = _parse_position_index(source)
    if (
        number is None
        or not str(source).startswith("Pos")
        or not 0 < number <= _names.MAX_CHAMBERED_IMAGE
    ):
        raise ValueError(
            f"{source} cannot have chambers: only an acquired position Pos01 to "
            f"Pos{_names.MAX_CHAMBERED_IMAGE} can"
        )
    chamber = _names.chamber_number(number, int(k))
    if chamber is None:
        raise ValueError(
            f"chamber {k} of {source}: an image holds chambers 1 to "
            f"{MAX_CHAMBERS_PER_IMAGE}"
        )
    return position_name(chamber)


def chamber_source(config: Mapping[str, Any] | None, pos_name: str) -> str | None:
    """The acquired position a chamber is cut from, or ``None`` for a plain one.

    A chamber is a ``crop_stabilisation.positions`` entry carrying ``source``
    (``"PosNN"``) under the name of one of that image's chambers (``Pos02-02``
    for ``source: Pos02``). An entry whose ``source`` or name breaks that is not
    a chamber: it is warned about and read as a plain position, so a typo can
    never send a position's reads to another position's TIFFs. That includes a
    chamber under its first name (``Pos202``): the warning names the
    key to write and what to rename by hand.

    Args:
        config: The experiment's config; `None` gives `None`.
        pos_name: The analysed position's name (e.g. `Pos02-02`).
    """
    if config is None:
        return None
    entry = (_section(config, "crop_stabilisation").get("positions") or {}).get(
        str(pos_name)
    )
    if not isinstance(entry, Mapping) or entry.get("source") in (None, ""):
        return None
    source = str(entry["source"]).strip()
    number = _parse_position_index(pos_name)
    src_number = _parse_position_index(source)
    parts = chamber_parts(number)
    if (
        parts is not None
        and src_number == parts[0]
        and source.startswith("Pos")
        and position_name(number) == str(pos_name)
    ):
        return position_name(src_number)
    old = (
        number is not None
        and src_number is not None
        and number // CHAMBER_NUMBER_BASE == src_number
        and number % CHAMBER_NUMBER_BASE > 0
        and 0 < src_number <= _names.MAX_CHAMBERED_IMAGE
    )
    if old:
        logger.warning(
            "crop_stabilisation.positions.%s was named as a chamber of %s by an "
            "older version: it is now %s, and is read as a plain position. To keep "
            "the chamber, rename it in the config and in every folder and file "
            "(never a raw .lif/.nd2), then re-run the analyses",
            pos_name,
            source,
            chamber_name(source, number % CHAMBER_NUMBER_BASE),
        )
    else:
        logger.warning(
            "crop_stabilisation.positions.%s names source %r, which is not the "
            "image a chamber of that name is cut from (chamber k of PosNN is "
            "PosNN-kk); read as a plain position",
            pos_name,
            source,
        )
    return None


def source_position(config: Mapping[str, Any] | None, pos_name: str) -> str:
    """The acquired position whose raw TIFFs and records ``pos_name`` reads.

    A chamber's source (`chamber_source`), else ``pos_name`` itself. The ONE door
    between an analysed position and ``Tiff/<PosNN>/``.

    Args:
        config: The experiment's config; `None` gives ``pos_name``.
        pos_name: The analysed position's name.
    """
    return chamber_source(config, pos_name) or str(pos_name)


def source_position_number(config: Mapping[str, Any], number: int) -> int:
    """`source_position` for a position number: a chamber's acquired number.

    Args:
        config: The experiment's config.
        number: The analysed position's number.
    """
    src = _parse_position_index(source_position(config, position_name(number)))
    return int(number) if src is None else int(src)


def display_position(config: Mapping[str, Any] | None, pos_name: str) -> str:
    """How a position is shown: its name (``Pos02-02`` for a chamber).

    A chamber's shown name is its folder name, so what a reader sees is what
    they type (``--positions Pos02-02``). Kept as the door the display sites go
    through.

    Args:
        config: The experiment's config (unused: the name is the name).
        pos_name: The analysed position's name.
    """
    del config
    return str(pos_name)


#: A chamber as it was once SHOWN (``Pos02.2``): never a name to
#: parse.
_SHOWN_CHAMBER = re.compile(r"(?i)^\s*pos(ition)?\s*\d+\.\d+\s*$")


def shown_chamber_refusal(name: Any) -> str | None:
    """Why ``name`` cannot name a position: it is a chamber's old shown name.

    ``Pos02.2`` parses as position 2 (`_parse_position_index` reads the last
    digit run), which would silently name the image's other chamber or the image
    itself, so where a user writes a position it is refused with the name to
    write instead (``Pos02-02``). `None` for anything else.

    Args:
        name: What the user wrote for a position.
    """
    if not isinstance(name, str) or not _SHOWN_CHAMBER.match(name):
        return None
    image, _dot, k = name.strip().rpartition(".")
    number = _parse_position_index(image)
    try:
        write = (
            chamber_name(position_name(number), int(k)) if number is not None else None
        )
    except ValueError:
        write = None
    hint = f"write {write}" if write else "write the chamber's name (PosNN-kk)"
    return (
        f"{name.strip()!r} is not a position name: {hint} "
        "(chamber k of PosNN is PosNN-kk)"
    )


def display_position_number(config: Mapping[str, Any] | None, number: Any) -> str:
    """`position_name`, for a reader: ``10202`` → ``"Pos02-02"``.

    A chamber's shown name is its name, so this is
    `io.names.position_name`; kept as the display door the figures and messages
    go through.

    Args:
        config: The experiment's config, or `None` (unused).
        number: The analysed position's number (anything ``int()`` accepts).
    """
    del config
    return position_name(number)


def display_position_list(
    config: Mapping[str, Any] | None, numbers: Iterable[Any], sep: str = ", "
) -> str:
    """Position numbers shown for a reader, joined: ``"Pos01, Pos02-02"``.

    Args:
        config: The experiment's config, or `None`.
        numbers: The analysed positions' numbers, in the order to show them.
        sep: What goes between two names.
    """
    return sep.join(display_position_number(config, n) for n in numbers)


def interface_scope_gaps(
    config: Mapping[str, Any] | None, analysis_dir: Path, positions: Iterable[int]
) -> str:
    """What a stage's interface scopes lack because of how ``growth_analysis`` last
    ran, as one sentence per gap for its message; empty when nothing is missing.

    Args:
        config: The experiment's config, or `None`.
        analysis_dir: The ``Growth_rates_analysis/`` directory holding
            ``growth_scopes.json``.
        positions: The position numbers the stage reads.
    """
    from friendchip.io.scopes import (
        positions_not_recorded,
        scopes_a_narrowed_run_left_out,
    )

    notes: list[str] = []
    unknown = positions_not_recorded(analysis_dir, positions)
    if unknown:
        notes.append(
            f"Left out of the interface_<R>um scopes: "
            f"{display_position_list(config, unknown)}, which the last growth_analysis "
            "did not cover; re-run growth_analysis without --positions."
        )
    ran_over, missing = scopes_a_narrowed_run_left_out(analysis_dir)
    if missing:
        notes.append(
            f"No {', '.join(missing)} outputs: the last growth_analysis ran over "
            f"{display_position_list(config, ran_over)} alone, which has no rows "
            "there; re-run growth_analysis without --positions."
        )
    return " ".join(notes)


def position_labels(
    config: Mapping[str, Any] | None, numbers: Iterable[Any]
) -> dict[int, str]:
    """``{number: shown name}`` for code that draws without the config (a worker).

    Args:
        config: The experiment's config, or `None`.
        numbers: The analysed positions' numbers.
    """
    return {int(n): display_position_number(config, n) for n in numbers}


#: The display column written beside a table's integer position column, which
#: carries the identity: ``Pos02-02`` for a chamber, ``Pos01`` for a
#: plain position. Never a sort key, never parsed back.
POSITION_LABEL_COLUMN = "position_label"


def with_position_label(
    df: Any, config: Mapping[str, Any] | None, column: str = "position"
) -> Any:
    """``df`` with `POSITION_LABEL_COLUMN` right after its integer ``column``.

    Raises `KeyError` on a frame without ``column``: the label never stands in
    for the number. A frame that already has the label is relabelled.

    Args:
        df: The table (a pandas DataFrame); an empty one is returned as is.
        config: The experiment's config, or `None` (every label plain).
        column: The integer position column the label is read from.
    """
    if df is None or getattr(df, "empty", True):
        return df
    if column not in df.columns:
        raise KeyError(
            f"{POSITION_LABEL_COLUMN} is written beside an integer {column!r} "
            "column, which this table lacks"
        )
    out = df.drop(columns=[POSITION_LABEL_COLUMN], errors="ignore")
    numbers = position_numbers(out[column])
    labels = position_labels(
        config, sorted({int(n) for n in numbers.dropna().tolist()})
    )
    values = [labels.get(int(n)) if n == n else None for n in numbers.tolist()]
    out.insert(list(out.columns).index(column) + 1, POSITION_LABEL_COLUMN, values)
    return out


def chamber_labels(config: Mapping[str, Any] | None) -> dict[int, str]:
    """``{chamber number: shown name}`` (``{202: "Pos02-02"}``) over every chamber.

    What code that draws without the config carries (a gate, a selection, a
    worker); a number absent here is a plain position, shown ``PosNN``.

    Args:
        config: The experiment's config; `None` gives ``{}``.
    """
    if not config:
        return {}
    return {
        int(n): display_position(config, chamber)
        for chambers in chambered_images(config).values()
        for chamber in chambers
        if (n := _parse_position_index(chamber)) is not None
    }


def display_position_names(text: str, labels: Mapping[int, str] | None) -> str:
    """``text`` with each ``PosNNN`` name in it shown through ``labels``.

    For a label a record already holds (``"Pos02-02/GFP"`` → ``"Pos02-02/GFP"``):
    the raw name is parsed, never the shown one. A name inside a path
    (``Tracking/Pos02-02``) is left alone: that folder is real.

    Args:
        text: A label holding raw position names.
        labels: `chamber_labels`; empty or `None` returns ``text`` unchanged.
    """
    if not labels or not text:
        return str(text)
    return _RAW_POSITION_NAME.sub(
        lambda m: labels.get(int(m.group(1)), m.group(0)), str(text)
    )


#: A raw position name standing alone in a label (``Pos02-02``, ``Pos02-02/GFP``),
#: never one inside a path (``Tracking/Pos02-02``) or another word.
_RAW_POSITION_NAME = re.compile(r"(?<![A-Za-z0-9./\\])Pos(\d+)(?![\d.])")


def unread_table_lines(
    config: Mapping[str, Any] | None,
    *,
    searches: Sequence[Mapping[str, Any]] = (),
    crops_not_read: Sequence[str] = (),
) -> list[str]:
    """The lines naming the lineage tables data_quality's advisory checks went on
    without, as its message and ``friendchip status`` both word them; none when every table was read.

    One line for the medium switch and steady state, one search whose blocks
    list the same ``tables_not_read``: "judged without" them when either block
    was judged on the rest, "not judged" when neither was. One line for the
    crops not checked for a second chamber. Kept free of numpy, so ``status``
    runs where numpy cannot.

    Args:
        config: The experiment config, for the chambers' shown names; `None`
            shows raw position names.
        searches: The ``medium_switch`` and ``steady_state`` blocks of the
            verdict (or of the run's timeline); the first ``tables_not_read``
            found is named.
        crops_not_read: The ``crop_walls`` block's ``positions_not_read``.
    """
    from friendchip.io.splits import split_log_phrase

    labels = chamber_labels(config)
    lines: list[str] = []
    not_read = next(
        (b["tables_not_read"] for b in searches if b.get("tables_not_read")), []
    )
    if not_read:
        named = ", ".join(
            " ".join(
                part
                for part in (
                    display_position_names(str(table["position"]), labels),
                    table.get("channel"),
                    "(the whole movie)"
                    if table.get("split") is None
                    else f"({split_log_phrase(table['split'])})",
                )
                if part
            )
            for table in not_read
        )
        judged = (
            "judged without the"
            if any(b.get("evaluated") for b in searches)
            else "not judged:"
        )
        lines.append(
            f"medium switch and steady state {judged} lineage tables that "
            f"could not be read: {named}"
        )
    if crops_not_read:
        lines.append(
            "crop not checked for a second chamber, a lineage table could not be "
            "read: "
            + ", ".join(display_position_names(str(p), labels) for p in crops_not_read)
        )
    return lines


def chambered_numbers(config: Mapping[str, Any] | None) -> frozenset[int]:
    """The numbers of the acquired positions the config cut into chambers.

    What a folder scan of ``Tracking/`` (or any per-position output root) leaves
    out when nothing is selected: such an image is analysed only as its chambers, and its own folder holds stale outputs.

    Args:
        config: The experiment's config; `None` gives an empty set.
    """
    if not config:
        return frozenset()
    return frozenset(
        n
        for n in (_parse_position_index(s) for s in chambered_images(config))
        if n is not None
    )


def chamber_aliases(config: Mapping[str, Any] | None) -> dict[int, int]:
    """``{chamber number: acquired number}`` for the int-keyed readers.

    What the frame clock (`frame_minutes_by_position`'s ``aliases``) and any other
    record keyed by the acquired position's number take, so a chamber reads its
    source's entry.

    Args:
        config: The experiment's config; `None` gives ``{}``.
    """
    if not config:
        return {}
    out: dict[int, int] = {}
    for source, chambers in chambered_images(config).items():
        src_n = _parse_position_index(source)
        for chamber in chambers:
            n = _parse_position_index(chamber)
            if src_n is not None and n is not None:
                out[int(n)] = int(src_n)
    return out


def chambered_images(config: Mapping[str, Any]) -> dict[str, list[str]]:
    """Each acquired position that has chambers, with its chambers' names in order.

    Args:
        config: The experiment's config.
    """
    out: dict[str, list[str]] = {}
    for name in sorted(
        (_section(config, "crop_stabilisation").get("positions") or {}),
        key=lambda n: (_parse_position_index(n) or 0, str(n)),
    ):
        source = chamber_source(config, name)
        if source is not None:
            out.setdefault(source, []).append(str(name))
    return out


def _crop_roi_from_config(
    config: Mapping[str, Any], pos_name: str
) -> tuple[int, int, int, int] | None:
    """Return (x, y, w, h) from config crop_stabilisation rect, or None."""
    cs = _section(config, "crop_stabilisation")
    positions_data = cs.get("positions") or {}
    pos_data = positions_data.get(pos_name) or {}
    rect = pos_data.get("cropping_rect")
    if isinstance(rect, (list, tuple)) and len(rect) == 4:
        try:
            x0, y0, x1, y1 = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
            return (x0, y0, x1 - x0, y1 - y0)
        except (TypeError, ValueError):
            return None
    return None


def _stab_rect_from_config(
    config: Mapping[str, Any], pos_name: str
) -> list[int] | None:
    cs = _section(config, "crop_stabilisation")
    positions_data = cs.get("positions") or {}
    pos_data = positions_data.get(pos_name) or {}
    raw = pos_data.get("stabilization_rect")
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            return [int(v) for v in raw]
        except (TypeError, ValueError):
            pass
    return None


class _AngleRefused(ValueError):
    """A hand-edited image angle that is no angle (`_rotation_from_config`).

    Its text is ``"<image>: <what>"``, as every stage that fails a position
    with it says; ``what`` alone is kept so `crop_stab_geometry_refusal`, which
    names the position itself, says the name once.
    """

    def __init__(self, image: str, what: str) -> None:
        super().__init__(f"{image}: {what}")
        self.image = image
        self.what = what

    def __reduce__(self) -> tuple[type[_AngleRefused], tuple[str, str]]:
        # Raised in workers: it must unpickle on the driver as it was raised.
        return type(self), (self.image, self.what)


def _rotation_from_config(config: Mapping[str, Any] | None, pos_name: str) -> float:
    """The turn, in degrees, a position's frames get before the crop.

    Read from ``crop_stabilisation.image_rotation_deg`` under the position's
    IMAGE (`source_position`): a chamber turns with its image. Unset is 0, and
    0 keeps every stage's arithmetic exactly what it was before rotation
    existed. The crop and stabilisation rectangles are in the turned frame.

    Args:
        config: The experiment config; `None` gives 0.
        pos_name: The position or chamber as the config keys it.

    Raises:
        ValueError: The value is not an angle `friendchip.image.rotation`
            accepts (hand-edited): a stage applying it fails that position.
    """
    from friendchip.image.rotation import ROTATION_KEY, rotation_refusal

    if config is None:
        return 0.0
    table = _section(config, "crop_stabilisation").get(ROTATION_KEY)
    if table is None:
        return 0.0
    image = source_position(config, pos_name)
    if not isinstance(table, Mapping):
        raise _AngleRefused(
            image,
            f"crop_stabilisation.{ROTATION_KEY} must map image names to degrees, "
            f"not {table!r}",
        )
    value = table.get(image)
    if value is None:
        return 0.0
    refusal = rotation_refusal(value)
    if refusal is not None:
        raise _AngleRefused(image, f"crop_stabilisation.{ROTATION_KEY}: {refusal}")
    return float(value)


def _rotation_record(
    config: Mapping[str, Any] | None, pos_name: str
) -> dict[str, float | str]:
    """``{"rotation_deg": angle}`` for a resume record, or ``{}`` at 0.

    Merged into each stage's geometry record beside ``crop_roi`` / ``stab_rect``.
    Empty at 0, so a record written before rotation existed still matches: a
    turn is a change of geometry, the absence of one is not.

    Never raises: a record is built on the driver, for a resume decision, a
    verification or a plan, and a hand-edited angle that is no angle must refuse
    its own position where the turn is applied (`crop_stab_geometry_refusal`),
    never stop the stage there. Such an angle gives ``{"rotation_refused": why}``,
    which matches no record a run wrote, so the job is dispatched and refused. A valid angle's record is unchanged.

    Args:
        config: The experiment config.
        pos_name: The position or chamber.
    """
    try:
        angle = _rotation_from_config(config, pos_name)
    except ValueError as exc:
        return {"rotation_refused": str(exc)}
    return {"rotation_deg": angle} if angle else {}


def _rects_overlap(left: Sequence[int], right: Sequence[int]) -> bool:
    """Whether two ``[x0, y0, x1, y1]`` rectangles share area ([INV-06]).

    THE overlap test: the webapp doors and the stages that apply the rects both
    ask it here (`CropStabOverlapHasOneDefinitionTests`).
    """
    return (
        left[0] < right[2]
        and left[2] > right[0]
        and left[1] < right[3]
        and left[3] > right[1]
    )


def crop_stab_geometry_refusal(
    config: Mapping[str, Any],
    pos_name: str,
    *,
    listed_frames: Callable[[], Iterable[int]] | None = None,
    frame_shape: Callable[[], tuple[int, int] | None] | None = None,
) -> str | None:
    """Check a position's crop and stabilisation rectangles where a stage applies them.

    Returns a message, else ``None``, when:

    * the two rectangles overlap, or either lies outside the frame ([INV-06]);
    * the image is turned and has no crop, which would keep its empty corners;
    * the crop overlaps that of another chamber of the same image, whose cells would be
      counted twice. Both chambers are refused, each naming the other.

    The webapp refuses some of these at the save. It does save a turn that breaks one,
    and a hand-edited config reaches a stage unchecked. The caller fails that position
    with the message, and the others go on. A stage that only reads the geometry, such
    as a depth axis, does not call this.

    Also warns, never refuses, when ``cropping_rect_frame`` (the frame the webapp showed
    when the rectangle was drawn) is not in the current export.

    Args:
        config: The experiment config; the position's rectangles and
            `cropping_rect_frame` are read from
            `crop_stabilisation.positions.<pos_name>`.
        pos_name: The position's name as the config keys it (e.g. `"Pos03"`).
        listed_frames: Returns the absolute frame numbers the current export holds for
            the position; called only when `cropping_rect_frame` is recorded. `None`
            skips the check.
        frame_shape: Returns the `(height, width)` of the raw frame the rectangles refer
            to; called at most once. `None`, given or returned, skips the bounds check.
    """
    crop = _crop_roi_from_config(config, pos_name)
    stab = _stab_rect_from_config(config, pos_name)
    try:
        rotation = _rotation_from_config(config, pos_name)
    except ValueError as exc:
        # The name once: the error names the image, so a position is named by
        # its own name and a chamber beside its image's.
        if not isinstance(exc, _AngleRefused):
            what = str(exc)
        elif exc.image == pos_name:
            what = exc.what
        else:
            what = f"{exc.what} (the angle of its image {exc.image})"
        return f"{pos_name}: {what}; set it again in the Crop / Stab page"
    if rotation and crop is None:
        # The turned frame's empty corners are filled by reflection, so without a
        # crop inside the turned picture the stage would see mirrored image
        # content as cells (user decision 2026-12-07).
        return (
            f"{pos_name}: the image is turned by {rotation:g} degrees but has no "
            "crop rectangle, so its empty corners would be read as image; draw a "
            "crop in the Crop / Stab page"
        )
    crop_rect = None
    if crop is not None:
        x0, y0, w, h = crop
        crop_rect = [x0, y0, x0 + w, y0 + h]
    shape = frame_shape() if frame_shape is not None and (crop or stab) else None
    if shape is not None:
        for label, rect in (("crop", crop_rect), ("stabilisation", stab)):
            if rect is not None and rect_outside_frame(rect, shape, rotation):
                where = (
                    f"the {shape[1]}x{shape[0]} (width x height) frame"
                    if not rotation
                    else f"the {shape[1]}x{shape[0]} (width x height) frame turned "
                    f"by {rotation:g} degrees (it reaches the empty corners)"
                )
                return (
                    f"{pos_name}: the {label} rectangle {rect} is not inside "
                    f"{where} ([INV-06]); redraw it in the Crop / Stab page"
                )
    if crop_rect is not None and stab is not None and _rects_overlap(crop_rect, stab):
        return (
            f"{pos_name}: the crop rectangle {crop_rect} and the stabilisation "
            f"rectangle {stab} overlap ([INV-06]); redraw one in the Crop / Stab page"
        )
    sibling = (
        _overlapping_sibling_chamber(config, pos_name, crop_rect)
        if crop_rect is not None
        else None
    )
    if sibling is not None:
        other_name, other_rect, source = sibling
        return (
            f"{pos_name}: the crop rectangle {crop_rect} overlaps the crop "
            f"{other_rect} of {other_name}, another chamber of {source}, so cells "
            "would count twice; redraw one in the Crop / Stab page"
        )
    drawn_on = _rect_frame_from_config(config, pos_name)
    if drawn_on is not None and listed_frames is not None:
        listed = set(listed_frames())
        if listed and drawn_on not in listed:
            logger.warning(
                "%s: the crop rectangle was drawn on frame %d, which the current "
                "export does not hold (frames %d-%d): re-check it",
                pos_name,
                drawn_on,
                min(listed),
                max(listed),
            )
    return None


def without_position_prefix(text: str, pos_name: str) -> str:
    """``text`` without the position a refusal begins with, for a line that names it.

    A refusal names its position itself, as ``"<pos>: ..."`` (the crop/stab door)
    or ``"<pos>/<channel>: ..."`` (a denoised set's), and a run, plan or verify
    line that puts the position first would name it twice. The first form loses
    ``"<pos>: "``, the second ``"<pos>/"``, keeping the channel, whose name may
    hold spaces (the user declares it); anything else (a
    sibling chamber's name, an error that begins with a file path) is returned
    as it is.

    Args:
        text: The refusal or error text the line quotes.
        pos_name: The position the line already names.
    """
    return re.sub(
        rf"\A{re.escape(pos_name)}(?:: |/(?=[^/:\s][^/:]*: ))", "", text, count=1
    )


def _overlapping_sibling_chamber(
    config: Mapping[str, Any], pos_name: str, crop_rect: Sequence[int]
) -> tuple[str, list[int], str] | None:
    """The first other chamber of ``pos_name``'s image whose crop overlaps it.

    ``(sibling, its crop as [x0, y0, x1, y1], the image)``, or ``None`` when
    ``pos_name`` is no chamber or no sibling's crop overlaps. Only
    entries naming the same image are asked `chamber_source`, so a malformed
    entry elsewhere is not warned about once per position checked.

    Args:
        config: The experiment config.
        pos_name: The chamber being checked.
        crop_rect: Its crop rectangle as ``[x0, y0, x1, y1]``.
    """
    source = chamber_source(config, pos_name)
    if source is None:
        return None
    source_number = _parse_position_index(source)
    positions = _section(config, "crop_stabilisation").get("positions") or {}
    for name in sorted(
        positions, key=lambda n: (_parse_position_index(n) or 0, str(n))
    ):
        entry = positions[name]
        if (
            str(name) == str(pos_name)
            or not isinstance(entry, Mapping)
            or entry.get("source") in (None, "")
            or _parse_position_index(str(entry["source"]).strip()) != source_number
            or chamber_source(config, name) != source
        ):
            continue
        roi = _crop_roi_from_config(config, name)
        if roi is None:
            continue
        x0, y0, w, h = roi
        other = [x0, y0, x0 + w, y0 + h]
        if _rects_overlap(crop_rect, other):
            return str(name), other, source
    return None


def _rect_frame_from_config(config: Mapping[str, Any], pos_name: str) -> int | None:
    """The absolute frame the crop rectangle was drawn on, or None when unrecorded."""
    cs = _section(config, "crop_stabilisation")
    pos_data = (cs.get("positions") or {}).get(pos_name) or {}
    raw = pos_data.get("cropping_rect_frame")
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw


#: The output of the legacy crop scripts: frames already cropped and stabilised.
LEGACY_CROPPED_TIFF_DIR = "Tiff_crop_stab"


def uses_legacy_cropped_tree(config: Mapping[str, Any], source_dir: Path) -> bool:
    """Whether the experiment's frames come from the legacy pre-cropped tree.

    True when the TIFF root is absent and ``Tiff_crop_stab/`` is present: the
    frames are cropped and stabilised already, so no rectangle is applied (and
    none is needed). The one predicate segmentation and `validate` share.

    Args:
        config: The experiment config; `paths.tiff_directory` names the TIFF root
            (default `Tiff`).
        source_dir: The experiment's source directory, against which a relative TIFF
            root and `Tiff_crop_stab/` are resolved.
    """
    return (
        not _tiff_root(config, source_dir).is_dir()
        and (source_dir / LEGACY_CROPPED_TIFF_DIR).is_dir()
    )


def positions_without_rois(config: Mapping[str, Any]) -> list[str]:
    """Selected positions lacking a usable cropping OR stabilisation rectangle.

    Such a position is segmented on the full, unstabilised frame and skipped by
    every depth reader, and nothing said so. Read through the same
    resolvers the runners use, so a malformed rectangle counts as missing.

    Args:
        config: The experiment config; `positions.selected` and each position's
            rectangles under `crop_stabilisation.positions` are read.
    """
    return [
        pos
        for pos in _resolve_positions(config)
        if _crop_roi_from_config(config, pos) is None
        or _stab_rect_from_config(config, pos) is None
    ]


def _chamber_orientation(
    config: Mapping[str, Any], pos_name: str
) -> tuple[str, float] | None:
    """Resolve ``(opening_side, crop_height_px)`` for a position, or ``None``.

    The chamber has one opening, and its side varies between positions. The opening is
    the edge away from the stabilisation rectangle, which is drawn over the etched
    position label at the closed end. A stabilisation rectangle above the crop (smaller
    y-centre) therefore means that the chamber opens downward.

    Returns ``None``, and the caller skips the position, when either rectangle is
    missing or degenerate, or the two y-centres coincide.

    Callers: the depth functions (``_opening_depth_um`` / ``_depth_um``),
    single_cell_analysis's exit test, optical_flow's frame sheets and kymograph, and
    ``growth_of``, which counts biomass flux only across the open side.
    """
    # Orientation confirmed on the 2026-08-04 experiment 2026-08-12: Pos11 "bottom", Pos12 "top".
    roi = _crop_roi_from_config(config, pos_name)  # (x0, y0, w, h)
    stab = _stab_rect_from_config(config, pos_name)  # [x0, y0, x1, y1]
    if roi is None or stab is None:
        return None
    _, cy, _, ch = roi
    cy0, cy1 = sorted((float(cy), float(cy) + float(ch)))
    crop_height = cy1 - cy0
    if crop_height <= 0:
        return None
    sy0, sy1 = sorted((float(stab[1]), float(stab[3])))
    crop_center_y = (cy0 + cy1) / 2.0
    stab_center_y = (sy0 + sy1) / 2.0
    if stab_center_y > crop_center_y:
        return ("top", crop_height)
    if stab_center_y < crop_center_y:
        return ("bottom", crop_height)
    return None  # equal centres → undecidable → skip


def _parse_frame_range(raw: Any) -> tuple[int, int] | None:
    """Parse a [start, end] frame-range value from config, returning (start, end) or None."""
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        try:
            start = max(1, int(raw[0]))
            return (start, max(start, int(raw[1])))
        except (TypeError, ValueError):
            pass
    return None


def _list_tiff_files(channel_dir: Path) -> list[Path]:
    """Source TIFFs in a channel directory, sorted by frame number.

    Dot-files are excluded, and it is not cosmetic: macOS/SMB drops AppleDouble
    ``._<name>.tif`` sidecars that are not readable TIFFs but are paths
    ``fingerprint_inputs`` stats, so one arriving changes a completed job's input
    fingerprint and forces a full redo. Every other listing site already has the guard.

    """
    files = [
        p
        for p in channel_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() in {".tif", ".tiff"}
        and not p.name.startswith(".")
    ]
    files.sort(key=lambda p: (_frame_number_from_name(p), p.name))
    return files


def _first_listed_frame(channel_dir: Path, *, default: int = 0) -> int:
    """Frame number of the first TIFF in *channel_dir*'s full listing, or *default*.

    The frame ``shifts[0]`` (the ECC reference) aligns to when a channel is read
    positionally. ONE helper: lineage, data_quality, optical_flow and movies each
    had their own (`StabShiftsKeepTheirFramesTests`).
    """
    if not channel_dir.is_dir():
        return default
    files = _list_tiff_files(channel_dir)
    return _frame_number_from_name(files[0]) if files else default


def _collect_masks(channel_dir: Path, mask_suffix: str) -> list[Path]:
    """Return mask files sorted by frame number, deduplicated."""
    files: list[Path] = []
    seen: set[Path] = set()
    for p in channel_dir.rglob(f"*{mask_suffix}"):
        if not p.name.startswith(".") and p not in seen:
            files.append(p)
            seen.add(p)

    def _key(p: Path) -> tuple[int, str]:
        n = _frame_number_from_name(p)
        return (n if n >= 0 else 10**9, p.name)

    files.sort(key=_key)
    return files


# Mask types selectable for optical_flow / growth_of -> the suffix each is written
# with. Only types FriendChip PRODUCES belong here: an unwritten entry is a silent
# dead end (the stage finds no files and skips).
_MASK_SUFFIX_MAP: dict[str, str] = {
    # segmentation
    "cp_masks": "_cp_masks.tif",
    # accessory_masks (run it first, or these match nothing)
    "binary": "_binary.tif",
    "shadow": "_shadow.tif",
}

# Which stage produces each type, for the "you have not generated these yet"
# message. Keyed the same as _MASK_SUFFIX_MAP.
_MASK_PRODUCER: dict[str, str] = {
    "cp_masks": "segmentation",
    "binary": "accessory_masks",
    "shadow": "accessory_masks",
}


#: Mask types no stage writes any more, each with what to say to a config or an
#: old flow tree that names it. Segmentation wrote `_cp_outlines.tif` until
#: 2027-01-01; a file of that name still on disk may be older than the
#: masks beside it, so it is never read.
RETIRED_MASK_TYPES: dict[str, str] = {
    "outlines": (
        "the 'outlines' mask set is retired: segmentation no longer writes "
        "_cp_outlines.tif, and an outline file still on disk is not read. Set "
        "optical_flow.mask_types to cp_masks, binary or shadow."
    ),
}


def retired_mask_type_refusal(mask_types: Iterable[str]) -> str | None:
    """Why a mask-type selection is refused for naming a retired set, or `None`.

    Optical flow asks at its scope and `growth_of` per flow tree, so neither
    looks for a file nothing writes.

    Args:
        mask_types: The mask-set names (``optical_flow.mask_types``, or one flow
            tree's).
    """
    for mask_type in mask_types:
        reason = RETIRED_MASK_TYPES.get(mask_type)
        if reason is not None:
            return reason
    return None


def member_config(exp_dir: Path) -> dict[str, Any] | None:
    """A member experiment's own ``friendchip_config.json``, as stored.

    ``None`` when the experiment has no config file; ``{}`` (with a warning) when
    it cannot be read — a cross-experiment build reads labels and declarations
    from members, and one unreadable file must not fail it. The one reader:
    growth_aggregate, growth_database and growth_model each opened the literal
    filename themselves, one of them with a bare ``json.loads``.
    Not default-merged, like ``config.store.load_config``: a reader asks
    for the keys it needs and supplies its own fallback.

    Args:
        exp_dir: The member experiment's directory, where its `friendchip_config.json`
            would be.
    """
    # From the review that unified growth_model.
    from friendchip.config.store import DEFAULT_CONFIG_FILENAME, load_config

    cfg_path = Path(exp_dir) / DEFAULT_CONFIG_FILENAME
    if not cfg_path.is_file():
        return None
    try:
        return load_config(cfg_path)
    except (OSError, ValueError) as exc:
        logger.warning("Could not read config at %s: %s", cfg_path, exc)
        return {}


def member_tiff_root(exp_dir: Path, config: Mapping[str, Any] | None = None) -> Path:
    """A member experiment's TIFF root, as `_tiff_root` resolves it for that member.

    For a cross-experiment reader (the aggregate's and the warehouse's frame
    clock, the study and warehouse fingerprints), which holds an experiment
    directory rather than a stage config: `paths.tiff_directory` from the
    member's own config, relative to ``exp_dir`` or absolute, else ``Tiff``.
    A reader and the fingerprint of what it read must name the same file, so
    both come through here.

    Args:
        exp_dir: The member experiment's directory (where its config lives).
        config: The member's config when the caller already holds it; ``None``
            reads it with `member_config`. A missing or unreadable config takes
            the default root.
    """
    if config is None:
        config = member_config(exp_dir)
    return _tiff_root(config or {}, Path(exp_dir))


# The one parser lives in the stdlib-only layer io.splits shares.
from friendchip.io.names import parse_position_index as _parse_position_index  # noqa: E402


def position_numbers(values: Any) -> Any:
    """``_parse_position_index`` over a pandas Series, vectorised: float, NaN
    where a name carries no trailing number.

    The door for a whole column. Four inline ``.str.extract`` digit-run
    copies (growth_model, growth_movies' summary path, the output sort) skipped
    the strip, so ``"Pos03 "`` was NaN there and 3 here, and the sort took the
    FIRST digit run.

    A value that is already a number is taken as one: a position column with a
    blank cell reads back float, and the text of ``3.0`` ends in the digit 0.

    Args:
        values: A pandas Series of positions: numbers (``3``, ``3.0``) or names
            (``"Pos03"``, surrounding whitespace ignored).
    """
    # From the review that unified growth_model.
    import pandas as pd

    numeric = pd.to_numeric(values, errors="coerce")
    text = values.astype(str).str.strip()
    digits = pd.to_numeric(text.str.extract(r"(\d+)$", expand=False), errors="coerce")
    # A chamber's name (``Pos04-02``) is its number, 10402; a dashed
    # tail no chamber has is NaN, as the door says.
    is_chamber = text.str.contains(r"\d-\d+$", na=False)
    if is_chamber.any():
        chambers = text[is_chamber].map(_parse_position_index)
        digits = digits.astype(float)
        digits[is_chamber] = pd.to_numeric(chambers, errors="coerce")
    return numeric.where(numeric.notna(), digits)


def _discover_tracking_positions(
    tracking_root: Path,
    requested: list[int] | None = None,
    *,
    config: Mapping[str, Any] | None,
) -> list[tuple[int, Path]]:
    """Discover position directories under a tracking root.

    Returns ``(position_number, path)`` pairs for every immediate subdirectory
    whose name parses as a position (``Pos03`` → 3, via `_parse_position_index`).
    When ``requested`` is given, only those position numbers are returned — in
    the requested order — and any missing ones are logged; otherwise all
    discovered positions are returned sorted by number, less every image the
    config cut into chambers (`chambered_numbers`): its own folder holds the
    outputs from before the cut, and read beside its chambers it would count
    the same cells twice.
    """
    if not tracking_root.is_dir():
        return []
    mapping: dict[int, Path] = {}
    for entry in sorted(tracking_root.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or not entry.name.lower().startswith("pos"):
            continue
        number = _parse_position_index(entry.name)
        if number is None:
            continue
        mapping.setdefault(number, entry)
    if not mapping:
        return []
    if requested:
        missing = [pos for pos in requested if pos not in mapping]
        if missing:
            logger.warning("Positions %s not found in %s", missing, tracking_root)
        selected = [pos for pos in requested if pos in mapping]
    else:
        cut = chambered_numbers(config)
        selected = sorted(n for n in mapping if n not in cut)
    return [(pos, mapping[pos]) for pos in selected]


#: The record key (and `StageResult` details key) naming the positions a run
#: read when ``positions.selected`` left a tracked position out.
POSITIONS_SELECTED_KEY = "positions_selected"


class PositionSelection(NamedTuple):
    """The tracked positions a whole-experiment analysis reads, and why.

    Built only by `analysis_positions`, the one door the stages that read every
    tracked position share for run AND verify ([INV-11]).
    """

    #: ``(number, where it is read)`` the run reads, sorted by number, before
    #: any test-mode cut: the ``Tracking/PosNN`` dir, or the table itself for a
    #: selection over a table's rows (`table_position_selection`).
    entries: list[tuple[int, Path]]
    #: ``positions.selected`` as numbers; empty when nothing is selected.
    selected: list[int]
    #: True when the selection leaves a tracked position out.
    narrowed: bool
    #: ``{number: shown name}`` for a chamber (``Pos02-02``); a number
    #: absent here is shown plain.
    labels: Mapping[int, str] | None = None

    def shown(self, numbers: Iterable[int]) -> str:
        """``numbers`` as a reader sees them, joined: ``"Pos01, Pos02-02"``.

        Args:
            numbers: Position numbers, in the order to name them.
        """
        labels = self.labels or {}
        return ", ".join(
            labels.get(int(p)) or display_position_number(None, p) for p in numbers
        )

    @property
    def numbers(self) -> list[int]:
        """The position numbers read, sorted."""
        return [p for p, _d in self.entries]

    def record(self) -> dict[str, list[int]]:
        """What a job record adds: the positions read, only when narrowed, so an
        all-positions selection (which bio2tiff writes into every config) moves
        no existing record, and a record from another selection reads stale."""
        return {POSITIONS_SELECTED_KEY: self.numbers} if self.narrowed else {}

    def moved_from(self, record: Mapping[str, Any]) -> str | None:
        """Why a record a run wrote (holding its `record`) was written under
        another ``positions.selected`` than this one, else None. A record without
        the key was written from every position, as is any record from before it.

        Args:
            record: The run or skip record, as read from its JSON file.
        """
        recorded = record.get(POSITIONS_SELECTED_KEY)
        recorded = sorted(int(p) for p in recorded) if recorded else None
        wanted = self.record().get(POSITIONS_SELECTED_KEY)
        if recorded == wanted:
            return None

        def _say(numbers: list[int] | None) -> str:
            return self.shown(numbers) if numbers else "every position of the table"

        return (
            f"written from positions {_say(recorded)}; the config's "
            f"positions.selected reads {_say(wanted)}"
        )

    def requested(self, *, test: bool, analysed: Iterable[int]) -> list[int]:
        """The positions a run was asked for, for `report_positions_without_data`:
        the selection plus what was found (a selected position with no
        ``Tracking/PosNN`` dir counts as asked for), except under ``test``,
        whose cut to ``analysed`` is deliberate."""
        if test:
            return sorted(int(p) for p in analysed)
        return sorted(set(self.numbers) | set(self.selected))

    def note(self) -> str:
        """The sentence a narrowed run's message carries; empty otherwise."""
        if not self.narrowed:
            return ""
        names = self.shown(self.numbers)
        return f" Narrowed by positions.selected (--positions) to {names}."

    def refusal(
        self, tracking_root: Path, *, noun: str = "tracked position under"
    ) -> str | None:
        """Why the run cannot go on: a selection that names no tracked position
        (``noun`` says what was looked in: a table's selection names no
        ``"position of"`` it)."""
        if self.entries or not self.selected:
            return None
        names = self.shown(self.selected)
        return (
            f"positions.selected (--positions) names no {noun} "
            f"{tracking_root}: {names}."
        )


def analysis_positions(
    config: Mapping[str, Any], tracking_root: Path | None
) -> PositionSelection:
    """The tracked positions an analysis reads: ``positions.selected`` (which
    ``--positions`` sets for one run) narrows the tracked tree.

    Args:
        config: The experiment config; ``positions.selected`` is read.
        tracking_root: The ``Tracking/`` root (`_resolve_tracking_root`); `None`
            reads nothing.
    """
    selected = _resolve_positions_int(config)
    if tracking_root is None or not tracking_root.is_dir():
        return PositionSelection([], selected, False)
    every = _discover_tracking_positions(tracking_root, None, config=config)
    chosen = set(selected)
    # Silent about a selected position with no Tracking dir: the run names it
    # once, through `report_positions_without_data` (`PositionSelection.requested`).
    entries = [(p, d) for p, d in every if p in chosen] if selected else every
    return PositionSelection(
        entries, selected, len(entries) < len(every), chamber_labels(config)
    )


def table_position_selection(
    config: Mapping[str, Any],
    table: Path,
    positions: Iterable[Any] | None = None,
) -> PositionSelection:
    """`analysis_positions`' twin for a stage that reads a table's rows (a scope's
    ``growth_data.csv``) instead of the tracked tree: ``positions.selected``
    (which ``--positions`` sets for one run) narrows the positions the table
    holds, and "narrowed" means a position of the TABLE is left out. The one
    derivation such a stage's run and verify share ([INV-11]).

    Args:
        config: The experiment config; ``positions.selected`` is read.
        table: The table the rows are read from, named as each entry's source
            and in `PositionSelection.refusal`.
        positions: The table's position numbers (`position_numbers`; NaN and repeats
            ignored). `None` reads them from ``table``; a table without readable
            positions narrows nothing.
    """
    if positions is None:
        positions = _table_position_numbers(table)
    present = sorted(
        {
            int(p)
            for p in positions
            if p is not None and not (isinstance(p, float) and math.isnan(p))
        }
    )
    selected = _resolve_positions_int(config)
    chosen = set(selected)
    kept = [p for p in present if p in chosen] if selected else present
    return PositionSelection(
        [(p, table) for p in kept],
        selected,
        len(kept) < len(present),
        chamber_labels(config),
    )


def _table_position_numbers(table: Path) -> list[float]:
    """The position numbers of a CSV table's ``position`` column; empty when it
    cannot be read or has no such column."""
    import pandas as pd

    try:
        head = pd.read_csv(table, nrows=0)
        if "position" not in head.columns:
            return []
        held = pd.read_csv(table, usecols=["position"])["position"]
    except (ValueError, OSError) as exc:
        logger.debug("Could not read the positions of %s: %s", table, exc)
        return []
    return position_numbers(held).dropna().tolist()


def position_selection_record(config: Mapping[str, Any]) -> dict[str, list[int]]:
    """`PositionSelection.record` for ``config``'s own tracking tree: what a job
    record's parameters add, so run and verify compute it alike.

    Args:
        config: The experiment config; its source directory locates ``Tracking/``.
    """
    from friendchip.config.adapters import source_directory

    source = source_directory(config)
    if not source:
        return {}
    return analysis_positions(config, _resolve_tracking_root(Path(source))).record()


def _frame_number_from_name(path: Path) -> int:
    """Extract trailing frame number from a TIFF filename (last integer in stem)."""
    m = re.search(r"(\d+)\D*$", path.stem)
    return int(m.group(1)) if m else -1


#: Stems this parser strips before looking for a frame number, LONGEST FIRST.
#: Derived from `_MASK_SUFFIX_MAP` — the catalogue of what segmentation and
#: accessory_masks actually write — plus historical spellings kept for masks on
#: disk from other tools, and the `_cp_outlines` segmentation wrote until
#: 2027-01-01. It was a hand-kept literal list, and it had drifted:
#: it carried `_outlines` while the producer writes `_cp_outlines.tif`, so an
#: outline mask stripped to `img_0007_cp` and the terminal-digit regex failed.
#: `optical_flow` imports this as `_frame_number` and therefore dropped every
#: outline silently under a `frame_range` and RAISED without one; `growth_of`
#: substituted ordinal indices instead, so its outline frames could not be
#: aligned at all. Longest-first matters: `_cp_outlines` must win
#: over `_outlines`, or the same truncation comes straight back.
_FRAME_STRIP_SUFFIXES: tuple[str, ...] = tuple(
    sorted(
        {v.removesuffix(".tif") for v in _MASK_SUFFIX_MAP.values()}
        | {
            "_cp_masks",
            "_binary",
            "_shadow",
            "_outlines",
            "_cp_outlines",
            "_ws",
            "_probabilities",
            "_labels",
        },
        key=len,
        reverse=True,
    )
)


def _frame_number_strict(path: Path) -> int:
    """Frame number after stripping a known mask suffix; raise if unparseable.

    Used by mask-consuming runners (optical_flow, growth_of) that must fail
    loudly on a misnamed file rather than silently sort it last.
    """
    stem = path.stem
    # Repeatedly, so a stacked name (`img_005_binary_cp_masks`) reaches its
    # number — tracking's own parser, which this replaced, stepped over tokens
    # one at a time.
    stripped = True
    while stripped:
        stripped = False
        for suffix in _FRAME_STRIP_SUFFIXES:
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
                stripped = True
                break
    m = re.search(r"(\d+)$", stem)
    if m:
        return int(m.group(1))
    raise ValueError(f"Cannot parse frame number from {path.name}")


def _filter_by_frame_range(
    files: list[Path], frame_range: tuple[int, int]
) -> list[Path]:
    """Return only those files whose frame number falls within [start, end]."""
    start, end = frame_range
    return [f for f in files if start <= _frame_number_from_name(f) <= end]


def _resolve_frame_range_for_position(
    config: Mapping[str, Any],
    pos_name: str,
) -> tuple[int, int] | None:
    """The experiment's frame range at *pos_name* — THE frames every stage reads.

    1. ``frame_range`` of the Mark-and-Find group in
       ``positions.mark_and_find_groups_selection`` that holds the position
       (what bio2tiff exported; membership as `_group_holds_position` reads it),
       else
    2. the top-level ``config["frame_range"]``.

    No stage narrows it: the per-stage ``frame_range`` keys (denoising,
    segmentation, tracking, optical_flow, growth_time_analysis,
    growth_radius_analysis) are retired (user 2026-10-17: "we don't
    need per-stage narrowings"). From tracking on, ``splits.split_ranges`` cuts
    the frames into analysis windows. The group tier once matched only a
    ``positions`` list, which bio2tiff and the webapp never write, so every real
    config fell through to an absent top-level range and read None.

    Args:
        config: The experiment config; ``positions.mark_and_find_groups_selection``,
            ``positions.mark_and_find_groups_detected`` and the top-level
            ``frame_range`` are read.
        pos_name: The position folder name, e.g. ``"Pos04"``.
    """
    # A chamber is in its source image's group.
    pos_idx = _parse_position_index(source_position(config, pos_name))
    positions_section = _section(config, "positions")
    groups_selection = positions_section.get("mark_and_find_groups_selection")
    detected = positions_section.get("mark_and_find_groups_detected")

    if isinstance(groups_selection, Mapping) and pos_idx is not None:
        for group_id, meta in groups_selection.items():
            if not isinstance(meta, Mapping):
                continue
            group_detected = (
                detected.get(group_id) if isinstance(detected, Mapping) else None
            )
            if _group_holds_position(meta, group_detected, pos_idx):
                result = _parse_frame_range(meta.get("frame_range"))
                if result is not None:
                    return result
                break

    return _parse_frame_range(config.get("frame_range"))


def _group_holds_position(meta: Mapping[str, Any], detected: Any, pos_idx: int) -> bool:
    """Does this Mark-and-Find group selection hold position *pos_idx*?

    The rule bio2tiff exports by (``build_processing_groups``): the inclusive
    ``position_range`` ``[lo, hi]``, intersected with the group's detected
    positions when that list is recorded, so interleaved groups keep their own
    positions. A legacy ``positions`` list is honoured as written. A malformed
    range holds nothing; this never raises, being read in workers and verifiers.
    """
    pos_list = meta.get("positions")
    if isinstance(pos_list, list) and pos_idx in pos_list:
        return True
    raw = meta.get("position_range")
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        return False
    try:
        lo, hi = int(raw[0]), int(raw[1])
    except (TypeError, ValueError):
        return False
    if not lo <= pos_idx <= hi:
        return False
    if isinstance(detected, (list, tuple)) and detected:
        held: set[int] = set()
        for value in detected:
            try:
                held.add(int(value))
            except (TypeError, ValueError):
                continue
        return pos_idx in held
    return True


# ── growth_of's chamber geometry, shared with optical_flow's figures ─────────
# growth_of measures the biomass flux across ONE line inside its chamber ROI;
# optical_flow draws that line on its diagnostic sheets. Both read the geometry
# here, so the picture and the number cannot sit on different rows (they did:
# optical_flow drew at round(frac * H) of the full field, about 12 px from the
# row growth_of measured across inside its margin-inset ROI).

DEFAULT_FLUX_LINE_DEPTH_FRAC = 0.30
_MAX_FLUX_LINE_DEPTH_FRAC = 0.45


def flux_line_depth_frac(config: Mapping[str, Any]) -> float:
    """``growth_of.flux_line_depth_frac``, clamped to [0, 0.45]; THE resolver.

    ``is not None``, never ``or``: 0 selects the legacy ROI-edge form (the
    opening edge; all four edges only where the orientation is unresolved)
    and must not become 0.30, which is what optical_flow's ``or 0.30`` did.

    Args:
        config: The experiment config; only `growth_of.flux_line_depth_frac` is read.
            Absent or unparseable gives the default 0.30.
    """
    raw = _section(config, "growth_of").get("flux_line_depth_frac")
    try:
        value = float(raw) if raw is not None else DEFAULT_FLUX_LINE_DEPTH_FRAC
    except (TypeError, ValueError):
        value = DEFAULT_FLUX_LINE_DEPTH_FRAC
    return max(0.0, min(_MAX_FLUX_LINE_DEPTH_FRAC, value))


def _parse_roi(value: Any) -> list[int] | None:
    if isinstance(value, list) and len(value) == 4:
        try:
            return [int(v) for v in value]
        except (TypeError, ValueError):
            pass
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list) and len(parsed) == 4:
                return [int(v) for v in parsed]
        except (TypeError, ValueError):
            pass
    return None


def _validate_roi(roi: list[int], mask_shape: tuple[int, int]) -> bool:
    x, y, w, h = roi
    H, W = mask_shape
    return x >= 0 and y >= 0 and w > 0 and h > 0 and x + w <= W and y + h <= H


def _generate_main_roi(H: int, W: int, margin: int) -> list[int]:
    m = int(margin)
    return [m, m, max(1, W - 2 * m), max(1, H - 2 * m)]


def _flux_line_row(roi: list[int], side: str, depth_frac: float) -> int:
    """Row WITHIN the ROI that the control volume is closed by.

    Shared by the measurement and by every figure that draws it, so a figure
    cannot show a line the number was not taken across — which is the whole
    reason the line is drawn at all.
    """
    h = roi[3]
    row = (
        int(round(h * (1.0 - depth_frac)))
        if side == "bottom"
        else int(round(h * depth_frac))
    )
    return min(max(row, 1), h - 2)


class GrowthOfGeometry(NamedTuple):
    """growth_of's analysis geometry, resolved once."""

    analysis_type: str
    roi_config: list[int] | None
    h_slices: int
    v_slices: int
    margin: int
    depth_frac: float


def growth_of_geometry(
    config: Mapping[str, Any], *, warn: bool = True
) -> GrowthOfGeometry:
    """The one reading of ``growth_of``'s geometry keys, for run, verify and figures.

    An absent key takes its ``default_config()`` value, so a run and its verifier agree.
    An unrecognised `analysis_type` warns and runs the default, `multi`. An
    absent or unparseable `roi` gives `None`.

    Args:
        config: The experiment config, read for its `growth_of` section. Absent keys
            take their `default_config()` value. Slice counts are clamped to 1-10, the
            margin to 0-200 px.
        warn: Whether an unrecognised `analysis_type` is reported; `False` where
            the stage that owns the key reports it on its own driver.
    """
    from friendchip.config.store import default_config

    dflt = default_config()["growth_of"]
    gr = _section(config, "growth_of")

    def pick(key: str) -> Any:
        value = gr.get(key)
        return dflt[key] if value is None else value

    return GrowthOfGeometry(
        analysis_type=config_choice(config, "growth_of.analysis_type", warn=warn),
        roi_config=_parse_roi(gr.get("roi")),
        h_slices=max(1, min(10, int(pick("h_slices")))),
        v_slices=max(1, min(10, int(pick("v_slices")))),
        margin=max(0, min(200, int(pick("margin")))),
        depth_frac=flux_line_depth_frac(config),
    )


def chamber_flux_roi(config: Mapping[str, Any], h: int, w: int) -> list[int]:
    """growth_of's chamber ROI ``[x, y, w, h]`` in mask coordinates.

    The configured ``growth_of.roi`` in single-ROI mode when it fits, else the
    field minus ``growth_of.margin`` — exactly what ``_process_channel`` and
    ``_process_multi_roi`` take as the chamber (multi mode's main ROI).

    Args:
        config: The experiment config; `growth_of`'s geometry keys are read through
            `growth_of_geometry`.
        h: The mask frame's height in pixels.
        w: The mask frame's width in pixels.
    """
    # Read per worker (optical_flow's diagnostic sheet); growth_of's driver resolves
    # and reports the same key, so a typo is not repeated once per process here.
    geo = growth_of_geometry(config, warn=False)
    if geo.analysis_type != "multi":
        roi = geo.roi_config
        if roi and _validate_roi(roi, (h, w)):
            return roi
    return _generate_main_roi(h, w, geo.margin)


def flux_line_image_row(
    config: Mapping[str, Any], h: int, w: int, side: str | None
) -> int | None:
    """The image row growth_of's flux line sits on, or None when there is none
    to draw: no resolved opening, or a fraction of 0 (the ROI-edge form).

    Args:
        config: The experiment config; `growth_of`'s geometry keys and
            `growth_of.flux_line_depth_frac` are read (a fraction of 0 gives `None`).
        h: The mask frame's height in pixels.
        w: The mask frame's width in pixels.
        side: The chamber's opening edge, `"top"` or `"bottom"` (from the crop/stab
            rectangles); anything else, `None` included, gives `None`.
    """
    frac = flux_line_depth_frac(config)
    if side not in ("top", "bottom") or frac <= 0:
        return None
    roi = chamber_flux_roi(config, h, w)
    return roi[1] + _flux_line_row(roi, side, frac)


TRACKING_DIR_NAME = "Tracking"

LEGACY_TRACKING_DIR_NAME = "segmentation_and_tracking"

SEGMENTATION_DIR_NAME = "Segmentation_masks"

#: Where denoising writes, under the experiment: ``Denoised_images/<method dir>/PosNN/<Channel>/``.
#: Here, not in imaging, so a command that loads no numpy can name it.
DENOISED_DIR_NAME = "Denoised_images"

# Spelled once, in io.splits (the lower layer); re-exported for `_helpers`
# importers (S3).
from friendchip.io.splits import (  # noqa: E402
    LINEAGE_DIR_NAME,  # noqa: F401 - re-exported for `_helpers` importers
    TRACKING_OUTPUT_DIR,  # noqa: F401 - re-exported for `_helpers` importers
)

from .lineage_outputs import (  # noqa: E402
    LEFT_OUT_FIT_ADVICE,
    LEFT_UNCUT,
    RECUT_ADVICE,
    SplitLineage,
    lineage_files,
    split_lineage,
    stale_cut_reason,
)

# The lineage file names are spelled once, by the lineage-output door;
# re-exported for `_helpers` importers.
from .lineage_outputs import (  # noqa: E402
    LINEAGE_CSV_NAME as LINEAGE_CSV_NAME,
)
from .lineage_outputs import (  # noqa: E402
    RAW_LINEAGE_CSV_NAME as RAW_LINEAGE_CSV_NAME,
)
from .lineage_outputs import (  # noqa: E402
    _discover_midap_dirs as _discover_midap_dirs,
)

#: growth_radius_analysis output roots under Growth_rates_analysis/.
RADIUS_ANALYSIS_DIR = "radius_analysis"
DISTANCE_DIR = "distance"
#: The experiment-level growth-rate summary figures, under
#: Growth_rates_analysis/. `growth_movies` writes the raw-rate family here and
#: `growth_model` the normalised one, so the name is shared and lives here
#: rather than in either runner. The directory stays where it is; what moved is
#: which figures land in it.
PLOTS_DIR_NAME = "plots"

#: The two fluorescence channels every growth analysis defaults to.
DEFAULT_FLUOR_CHANNELS: tuple[str, ...] = (
    "GFP",
    "mCherry",
)  # acquisition-level: what to open when nothing is selected
#: Subdirectories under a channel dir that are NOT split directories: io.splits'
#: one set, re-exported.
from friendchip.io.splits import CHANNEL_SPLIT_EXCLUDES  # noqa: E402 - re-exported

#: Channels that hold no strain: the transmitted-light references. They carry no
#: strain identity on a co-culture, so a growth analysis drops them — but they are
#: dropped only when something else is left, because on a label-free experiment the
#: strain channel IS one of these (see ``growth_channels``).
NON_STRAIN_CHANNELS: frozenset[str] = frozenset(
    {
        "phase",
        "phase_contrast",
        "phasecontrast",
        "brightfield",
        "bright_field",
        "bf",
        "trans",
        "transmitted",
        "dic",
    }
)

#: Stages whose empty ``<stage>.channels`` means the strain channels rather than every
#: selected one (``_resolve_channels``): they run once per channel and nothing reads
#: their Phase output on a co-culture (user, 2026-11-14).
STRAIN_DEFAULT_STAGES: frozenset[str] = frozenset({"tracking", "lineage"})


def configured_growth_channels(
    config: Mapping[str, Any], stage: str | None = None
) -> tuple[str, ...]:
    """`growth_channels` from the config alone, before the sample sheet narrows it.

    Every analysis calls `growth_channels`. This is called directly only by it, by
    `factors.experiment_fluor_channels` for a sheet that cannot say, and by the channel
    pair when fewer than two channels resolve.

    In order:

    1. Take ``channels.selected``, narrowed by ``<stage>.channels``
       (`_resolve_channels`).
    2. Drop ``NON_STRAIN_CHANNELS``. On a co-culture this removes Phase.
    3. If nothing is left, keep the result of step 1: a label-free experiment's strain
       channel is Phase.
    4. If step 1 gave nothing, use ``DEFAULT_FLUOR_CHANNELS``.

    The default pair comes first, in ``DEFAULT_FLUOR_CHANNELS`` order, then the others
    in config order. Callers that take the first two as the pair, and the figure
    palette, depend on this order.

    This decides which folders are read, never which strain a channel holds. The role
    comes from the sample sheet (``channel_roles``).

    Args:
        config: The experiment config; `channels.selected`,
            `acquisition.fluorescence_is_expression` and the stage's own `channels` key
            are read.
        stage: The stage whose `<stage>.channels` narrows the selection
            (`_resolve_channels`); `None` applies no narrowing.
    """
    # The data-loss measurement: 2026-09-19 on a label-free experiment of
    # 2026-09-15.
    resolved = _resolve_channels(config, stage)
    strain = [c for c in resolved if str(c).lower() not in NON_STRAIN_CHANNELS]
    kept = strain or resolved
    if not kept:
        return DEFAULT_FLUOR_CHANNELS
    rank = {c.lower(): i for i, c in enumerate(DEFAULT_FLUOR_CHANNELS)}
    ordered = sorted(
        dict.fromkeys(str(c) for c in kept),
        key=lambda c: rank.get(c.lower(), len(rank)),
    )
    return tuple(ordered)


#: (source_dir, dropped channels) already stated in this stage's log. Reset by
#: `run_stage` between stages (`forget_sheet_narrowing`), so each stage of a
#: one-process `reanalyse` states its own skip once.
_SHEET_NARROWING_STATED: set[tuple[str, tuple[str, ...]]] = set()


def forget_sheet_narrowing() -> None:
    """Let the next stage state its sheet-declared channel skip again."""
    _SHEET_NARROWING_STATED.clear()


def growth_channels(
    config: Mapping[str, Any], stage: str | None = None
) -> tuple[str, ...]:
    """The channels whose tables a growth analysis reads.

    This is `configured_growth_channels` narrowed by the sample sheet. A channel the
    sheet declares absent at every selected position is dropped, with one log line.
    Without this, a config template that selects mCherry on a GFP-only experiment makes
    each stage warn about a missing folder at every position.

    The sheet is read through `experiment_fluor_channels`. With no species column, or
    with a selected position whose channel the sheet does not name, the config's answer
    stands. An experiment that mixes co-culture and monoculture positions keeps both
    channels.

    The narrowing never reorders the channels, and it never leaves none: a label-free
    experiment's only strain channel is Phase, which no sheet names.

    Args:
        config: The experiment config; read as `configured_growth_channels` reads it,
            plus the sample sheet in its source directory (none set: no narrowing).
        stage: The stage whose `<stage>.channels` narrows the selection; `None` applies
            no narrowing.
    """
    # The template case was the 2026 rerun on three GFP-only monoculture experiments
    # (2026-07-15, -22, -29); the mixed experiment is 2026-07-01.
    configured = configured_growth_channels(config, stage)
    from friendchip.config.adapters import source_directory

    source = source_directory(config)
    if not source:
        return configured
    # A back-edge in the helper order (factors imports scope), taken lazily: the
    # sheet is the one fact this door needs that scope does not own.
    from .factors import experiment_fluor_channels

    present = {
        c.lower()
        for c in experiment_fluor_channels(Path(source), dict(config), quiet=True)
    }
    kept = tuple(c for c in configured if c.lower() in present)
    if not kept or kept == configured:
        return configured
    dropped = tuple(c for c in configured if c not in kept)
    key = (str(source), dropped)
    if key not in _SHEET_NARROWING_STATED:
        _SHEET_NARROWING_STATED.add(key)
        logger.info(
            "%s: declared absent by the sample sheet on every selected position — "
            "skipping its outputs",
            ", ".join(dropped),
        )
    return kept


ANALYSIS_DIR_NAME = "Growth_rates_analysis"


class UnscopedTableInAnalysisRoot(ValueError):
    """A scope-less table was given by path where its output would land in an
    experiment's analysis directory; nothing was written or removed."""


class ScopedTableInAnalysisRoot(ValueError):
    """A table with a ``scope`` column was given by path where its per-scope
    output would land in an experiment's ``<scope>/`` directories; nothing was
    written or removed."""


def is_analysis_root(directory: Path) -> bool:
    """Is ``directory`` one experiment's analysis directory: named as one,
    holding growth_analysis's scope record, or holding a scope's growth table.
    A study directory is none of these: its scope directories hold results,
    never a growth table.

    Args:
        directory: The directory a path-driven command would write its scope
            directories (or its own output directory) into; it need not exist.
    """
    from friendchip.io.scopes import (
        SCOPE_RECORD_NAME,
        growth_data_csv,
        growth_data_split_csvs,
        is_scope,
    )

    directory = Path(directory)
    if directory.name == ANALYSIS_DIR_NAME:
        return True
    if (directory / SCOPE_RECORD_NAME).is_file():
        return True
    if not directory.is_dir():
        return False
    return any(
        growth_data_csv(directory, child.name).is_file()
        or bool(growth_data_split_csvs(directory, child.name))
        for child in directory.iterdir()
        if child.is_dir() and is_scope(child.name)
    )


def _analysis_root_at_or_above(directory: Path) -> Path | None:
    """The experiment analysis directory ``directory`` is, or lies anywhere
    below, or ``None``: writing into an analysis directory includes its subtree. A directory that cannot be listed is not one."""
    directory = Path(directory)
    for candidate in (directory, *directory.parents):
        try:
            if is_analysis_root(candidate):
                return candidate
        except OSError:
            continue
    return None


def unscoped_analysis_root(
    data_path: Path, out_root: Path | None = None, *, has_scope_column: bool
) -> Path | None:
    """The experiment analysis directory that makes a growth table given by path
    a refusal, or ``None`` when it is not one.

    A table with no scope (no ``scope`` column, and a directory that is not a
    scope directory) carries no scope into its output names. Written into an
    experiment's analysis directory those names collide with the results of the
    scope tables given by path, so the path-driven study commands
    (``growth-model``, ``growth-significance-multi``) refuse it before anything
    is written or removed, each naming its own hazard. An
    output anywhere below an analysis directory is refused too, and the
    directory returned is that analysis directory. Only where the
    output goes counts: a table sitting in an analysis directory and written
    elsewhere is not refused.

    Args:
        data_path: The growth table given by path.
        out_root: The directory the command writes under (``--output-dir``);
            ``None`` is the table's own directory.
        has_scope_column: Whether the table carries a ``scope`` column; a table
            that does is analysed per scope and is never refused here.
    """
    from friendchip.io.scopes import table_scope

    data_path = Path(data_path)
    if has_scope_column or table_scope(data_path) is not None:
        return None
    target = Path(out_root) if out_root is not None else data_path.parent
    return _analysis_root_at_or_above(target)


def scoped_analysis_root(
    data_path: Path, out_root: Path | None = None, *, has_scope_column: bool
) -> Path | None:
    """The experiment analysis directory that makes a table with a ``scope``
    column given by path a refusal, or ``None`` when it is not one.

    Such a table (an aggregate) is analysed per scope into
    ``<root>/<scope>/<analysis>/``, and each scope it does not carry has its
    earlier results removed there. When ``<root>`` is an experiment's analysis
    directory those are the experiment's own results under the same names, so
    the path-driven study commands (``growth-model``,
    ``growth-significance-multi``) refuse it before anything is written or
    removed, each naming its own hazard; so is a
    ``<root>`` anywhere below one, and the directory returned is that analysis
    directory.

    Args:
        data_path: The growth table given by path.
        out_root: The directory each scope's output directory would go under
            (``--output-dir``); ``None`` is the table's analysis root.
        has_scope_column: Whether the table carries a ``scope`` column; a table
            that does not is never refused here.
    """
    from friendchip.io.scopes import table_home

    if not has_scope_column:
        return None
    root = Path(out_root) if out_root is not None else table_home(Path(data_path))
    return _analysis_root_at_or_above(root)


# Farneback has been the SOLE optical-flow method since the others were removed,
# so the ``<method>`` directory both flow trees carried could only ever hold one
# value: a constant level in every path, for a distinction that no longer exists.
# The level was dropped 2026-08-23. The name survives as a data
# column and as a filename token — those still say which method produced a
# number — but it is no longer a directory.
OPTICAL_FLOW_METHOD = "farneback"

# The dead level, as it is spelled in every tree written before 2026-08-23. Kept
# because a reader must still find those trees: re-running optical flow to
# migrate one is expensive and they live on the share.
LEGACY_OPTICAL_FLOW_METHOD_DIR = "farneback"


def optical_flow_job_dir(
    root: Path,
    pos: str,
    analysis_dir: str,
    channel: str,
    *,
    prefer_existing: bool = False,
) -> Path:
    """The ONE door for an optical-flow job directory, in either flow tree.

    The current layout is ``<root>/<pos>/<mask>_<pairing>/<channel>/``. A WRITER
    always gets that. A READER passes ``prefer_existing=True`` and gets the
    pre-2026-08-23 ``…/<mask>_<pairing>/farneback/<channel>/`` back when that is
    the shape actually on disk.

    Both runners must ask here rather than build the path themselves:
    ``growth_of`` READS what ``optical_flow`` WROTE, so a layout the two disagree
    on makes the second stage silently find nothing — and both stages are
    ``enabled: false`` by default, so nobody would notice until someone turned
    them on.

    Args:
        root: The flow tree's root: `Optical_flow_analysis/` for optical_flow,
            `Optical_flow_GR/` for growth_of.
        pos: The position directory name (e.g. `"Pos03"`).
        analysis_dir: The `<mask>_<pairing>` directory name (e.g. `cp_masks_paired`).
        channel: The channel directory name.
        prefer_existing: True for a reader: when the current directory does not exist
            and the pre-2026-08-23 `farneback/` one does, return that instead. A writer
            leaves it False.
    """
    current = root / pos / analysis_dir / channel
    if not prefer_existing or current.is_dir():
        return current
    # back-compat: [dropped 2026-08-23] a tree written before the dead <method> level was dropped.
    legacy = root / pos / analysis_dir / LEGACY_OPTICAL_FLOW_METHOD_DIR / channel
    return legacy if legacy.is_dir() else current


def optical_flow_channel_dirs(analysis_dir: Path) -> list[tuple[str, Path]]:
    """Return ``(channel, channel_dir)`` under one ``<mask>_<pairing>`` directory.

    The discovery counterpart to :func:`optical_flow_job_dir`: it accepts both
    layouts, so a tree written before 2026-08-23 — whose channel directories sit
    one level down under ``farneback/`` — is still discovered.

    Args:
        analysis_dir: One `<mask>_<pairing>` directory of a flow tree; it must exist.
    """
    found: list[tuple[str, Path]] = []
    for child in sorted(analysis_dir.iterdir()):
        if not child.is_dir():
            continue
        if child.name == LEGACY_OPTICAL_FLOW_METHOD_DIR:
            # back-compat: the dead <method> level, dropped 2026-08-23.
            found.extend(
                (grand.name, grand)
                for grand in sorted(child.iterdir())
                if grand.is_dir()
            )
        else:
            found.append((child.name, child))
    return found


# The two growth trajectories the downstream stats/model stages carry side by side
# (growth_significance, growth_model). ``growth_rate_all_windows`` is signed: it keeps
# shrinking windows, so it reflects net population growth. ``growth_rate`` is the
# positive-only rate. The signed one is the HEADLINE and runs first, because
# on known synthetic truth the positive-only rate read a slow channel too high.
# ``"both"`` (the default for the consuming stages) runs both; a column name restricts
# to one.
GROWTH_TRAJECTORY_METRICS: tuple[str, ...] = (
    "growth_rate_all_windows",
    "growth_rate",
)
GROWTH_METRIC_BOTH = "both"


def resolve_growth_metrics(value: Any) -> list[str]:
    """Resolve a configured growth ``metric`` value to the list of metrics to run.

    A blank value or ``"both"`` expands to both trajectories
    (``GROWTH_TRAJECTORY_METRICS``); any specific column name restricts to it.

    Args:
        value: The configured `metric` value of a growth stage: blank, `None` or
            `"both"` (any case) runs both trajectories; anything else is taken as one
            column name.
    """
    text = str(value).strip() if value is not None else ""
    if not text or text.lower() == GROWTH_METRIC_BOTH:
        return list(GROWTH_TRAJECTORY_METRICS)
    return [text]


#: Legacy tracking roots already warned about: the root is resolved by every
#: stage and by the declared-position disk check on every gate a stage builds,
#: the warning once per process per root.
_WARNED_LEGACY_TRACKING: set[str] = set()


def _resolve_tracking_root(source_dir: Path) -> Path | None:
    """Return the Tracking output root, falling back to the legacy layout
    (warned about once per process per root)."""
    candidate = source_dir / TRACKING_DIR_NAME
    if candidate.is_dir():
        return candidate
    legacy = source_dir / LEGACY_TRACKING_DIR_NAME
    if legacy.is_dir():
        if str(legacy) not in _WARNED_LEGACY_TRACKING:
            _WARNED_LEGACY_TRACKING.add(str(legacy))
            logger.warning(
                "Falling back to legacy '%s' layout under %s; consider migrating "
                "to '%s/'.",
                LEGACY_TRACKING_DIR_NAME,
                legacy,
                TRACKING_DIR_NAME,
            )
        return legacy
    return None


_WARNED_EXTRA_STRAINS: set[tuple[str, ...]] = set()


def channel_pair(config: Mapping[str, Any]) -> tuple[str, str]:
    """The two strain channels this stage's statistics are keyed on, in order.

    `run()`, `verify_*` and every worker ask here, so they agree on the pair ([INV-11]),
    whatever the channels are called.

    The order is that of `growth_channels`. `pair[0]` is the focal channel of the first
    A3/A5 direction and `pair[1]` its partner. The pair says nothing about roles, which
    come from the sheet (`channel_roles`).

    An experiment with fewer than two strain channels has no partner, and the callers
    skip it. This function then pads the names from the default pair and does not raise.

    Args:
        config: The experiment config, read through `growth_channels` (and
            `configured_growth_channels` for the padding).
    """
    resolved = [str(c) for c in (growth_channels(config) or []) if str(c).strip()]
    if len(resolved) > 2 and tuple(resolved) not in _WARNED_EXTRA_STRAINS:
        # A third strain is outside every pairwise statistic: said once, never
        # silently dropped.
        _WARNED_EXTRA_STRAINS.add(tuple(resolved))
        logger.warning(
            "%d strain channels %s: the pairwise analyses use %s and %s; %s "
            "is not paired",
            len(resolved),
            resolved,
            resolved[0],
            resolved[1],
            ", ".join(resolved[2:]),
        )
    if len(resolved) >= 2:
        return (resolved[0], resolved[1])
    # One (or none): the gate above this has already decided to skip. Keep the
    # legacy names so nothing downstream sees a half-built pair — padded from the
    # CONFIG's order, so a sheet-declared mCherry-only monoculture still reads
    # (GFP, mCherry) here, as it did before the sheet narrowed `growth_channels`.
    resolved = [
        str(c) for c in (configured_growth_channels(config) or []) if str(c).strip()
    ]
    if len(resolved) >= 2:
        return (resolved[0], resolved[1])
    fallback = [
        c
        for c in ("GFP", "mCherry")  # acquisition-level: legacy pair padding
        if c not in resolved
    ]
    return (resolved + fallback)[0], (resolved + fallback)[1]


#: What a channel the sample sheet does not bind to a role is called on a figure:
#: its fluorophore and this, never a guessed role.
ROLE_NOT_DECLARED = "(role not declared)"


#: COLOUR FOLLOWS THE CELL TYPE (2026-10-24): the built-in
#: "Culture type -> colour" table, keyed by the sheet's Culture word (folded to
#: `prototroph` / `auxotroph` where it names one). Two cells of one type in a
#: chamber take the colours in order of their strain names. A Culture word with
#: no entry — another lab's vocabulary, a type past the list — falls back to the
#: FLUOROPHORE's colour (user, 2026-10-24).
CULTURE_COLOURS: dict[str, tuple[str, ...]] = {
    "prototroph": ("#800080",),
    "auxotroph": ("#B3B300", "#4D4DB3"),
}
#: A Culture word with no `CULTURE_COLOURS` entry — another lab's vocabulary,
#: a neutral sheet's "Type A + Type B" — takes these, one per (type, copy) in the
#: order the types first appear on the sheet (`other_culture_slots`), so two
#: such types are never drawn in one colour: without it both fall to the same
#: grey when their channels are named Green and Red. Okabe-Ito hues, chosen
#: apart from the role colours (purple, yellow, indigo), the fluorophore
#: green/red that means "role not declared", and Phase's grey. Past the list a
#: type falls back to its fluorophore's colour.
OTHER_CULTURE_COLOURS: tuple[str, ...] = (
    "#E69F00",  # orange
    "#56B4E9",  # sky blue
    "#009E73",  # bluish green
    "#D55E00",  # vermilion
    "#CC79A7",  # reddish purple
    "#0072B2",  # blue
)
#: The fluorophore colours a cell falls back to (and a channel with no declared
#: type takes): green GFP, red mCherry; common others by their emission; any
#: other name grey.
FLUOROPHORE_COLOURS: dict[str, str] = {
    "gfp": "#00FF00",
    "mcherry": "#FF0000",
    "yfp": "#E6E600",
    "cfp": "#00B3E6",
    "bfp": "#3333FF",
    "rfp": "#FF0000",
    "tritc": "#FF4D00",
    "fitc": "#00FF00",
}
_UNKNOWN_FLUOROPHORE_COLOUR = "#777777"
#: A spectral family's colour, for a channel whose name spells a family but no
#: fluorophore above: ``Green`` / ``Red`` (the shipped demo's neutral names),
#: ``mScarlet``, ``Cy5``. Without it two such channels with no Culture word drew
#: grey and grey.
FAMILY_COLOURS: dict[str, str] = {
    "blue": "#3333FF",
    "cyan": "#00B3E6",
    "green": "#00FF00",
    "red": "#FF0000",
    "far-red": "#B0006E",
}


def fluorophore_colour(channel: Any) -> str:
    """A channel's own colour — the fallback when its cell type has none: its
    fluorophore's (`FLUOROPHORE_COLOURS`), else its name's spectral family's
    (`FAMILY_COLOURS`), else grey.

    Args:
        channel: A channel name, matched case-blind: a known fluorophore anywhere in it
            wins, then its spectral family; `None` or empty gives grey.
    """
    from friendchip.image.channels import _name_family

    key = str(channel or "").lower()
    found = next((c for name, c in FLUOROPHORE_COLOURS.items() if name in key), None)
    if found is not None:
        return found
    family = _name_family(key) if key else None
    return FAMILY_COLOURS.get(family or "", _UNKNOWN_FLUOROPHORE_COLOUR)


def _type_key(cell: Mapping[str, Any]) -> str:
    """The cell type a colour is chosen by: the folded role, else the Culture word."""
    return str(cell.get("role") or cell.get("culture") or "").strip().lower()


def _type_ranks(cells: Mapping[str, Mapping[str, Any]]) -> dict[str, tuple[str, int]]:
    """``{channel: (type key, copy)}`` for every typed cell: a type that repeats
    in one chamber numbers its copies in order of their strain names."""
    by_type: dict[str, list[str]] = {}
    for ch, cell in cells.items():
        if key := _type_key(cell):
            by_type.setdefault(key, []).append(ch)
    out: dict[str, tuple[str, int]] = {}
    for key, chans in by_type.items():
        peers = sorted(
            chans, key=lambda c: (str(cells[c].get("strain") or "").lower(), c)
        )
        for ch in chans:
            out[ch] = (key, peers.index(ch))
    return out


def study_type_colours(given: Mapping[str, Sequence[str]]) -> dict[str, str]:
    """Cell type to colour, for a figure that pools several experiments.

    ``given`` holds, for each type, the colours its members' identity records drew it
    in. A Culture word without a role colour takes one from `OTHER_CULTURE_COLOURS`,
    numbered in each member's own sheet order, so two members can give it different
    colours.

    When the members agree (each such type in one colour, no two types sharing one),
    those colours are kept. Otherwise every type drawn only in those neutral colours is
    renumbered over the study, in sorted order, skipping colours another type holds.

    Every other type keeps the colour its members used most often. A type that no member
    coloured is left out, and the caller falls back.

    Args:
        given: Cell type to the colours its member experiments' identity records drew it
            in (one entry per record; blanks are ignored).
    """
    by_upper = {c.upper(): c for c in OTHER_CULTURE_COLOURS}
    out: dict[str, str] = {}
    neutral: dict[str, set[str]] = {}  # type -> the neutral colours it was drawn in
    for cell_type, colours in given.items():
        seen = [str(c).strip() for c in colours if str(c).strip()]
        if not seen:
            continue
        if all(c.upper() in by_upper for c in seen):
            neutral[str(cell_type)] = {c.upper() for c in seen}
        else:
            out[str(cell_type)] = max(set(seen), key=lambda c: (seen.count(c), c))
    held = {c.upper() for c in out.values()}
    kept = [next(iter(cs)) for cs in neutral.values() if len(cs) == 1]
    if (
        len(kept) == len(neutral)
        and len(set(kept)) == len(kept)
        and not set(kept) & held
    ):
        out.update({t: by_upper[next(iter(cs))] for t, cs in neutral.items()})
        return out
    free = [c for c in OTHER_CULTURE_COLOURS if c.upper() not in held]
    for i, cell_type in enumerate(sorted(neutral, key=str.lower)):
        out[cell_type] = free[i % len(free)] if free else OTHER_CULTURE_COLOURS[0]
    return out


def other_culture_slots(
    cells_by_position: Mapping[Any, Mapping[str, Mapping[str, Any]]],
) -> list[tuple[str, int]]:
    """The ``(type key, copy)`` slots of every Culture word with no
    `CULTURE_COLOURS` entry, in the order they first appear on the sheet
    (positions ascending, each row's cells in sheet order) — the index into
    `OTHER_CULTURE_COLOURS`. Experiment-wide, so a type keeps one colour at
    every position (a monoculture of the second type is not recoloured first).

    Args:
        cells_by_position: Position to that position's identity map (the `cells` that
            `identity_table` takes), for every position on the sheet; positions are
            taken in ascending order.
    """
    slots: list[tuple[str, int]] = []
    for pos in sorted(cells_by_position):
        cells = cells_by_position[pos]
        ranks = _type_ranks(cells)
        for ch in cells:
            slot = ranks.get(ch)
            if slot and slot[0] not in CULTURE_COLOURS and slot not in slots:
                slots.append(slot)
    return slots


def identity_table(
    cells: Mapping[str, Mapping[str, Any]],
    other_slots: Iterable[tuple[str, int]] | None = None,
) -> dict[str, dict[str, str]]:
    """``{channel: {label, partner_label, color}}`` for one chamber's cells.

    ``cells`` is ``{channel: {"culture": <the sheet's word>, "role": <folded
    type or "">, "strain": <verbatim>}}`` — one position's identity
    (`factors.cell_identity`). The colour comes from `CULTURE_COLOURS` by type,
    in strain-name order within a type; a Culture word it has no entry for
    takes `OTHER_CULTURE_COLOURS` by its slot in ``other_slots`` (the
    experiment's `other_culture_slots`; without it, this chamber's own order),
    so two such types never share a colour; past either list, the
    `fluorophore_colour`. The label is the Culture word (numbered when a type
    repeats), else "<channel> (role not declared)" in the fluorophore's colour.
    The same shape as a preset table, so every figure reads it through the one
    door (`_get_channel_metadata`).

    Args:
        cells: One position's identity, `{channel: {"culture", "role", "strain"}}`, as
            described above.
        other_slots: The experiment's `other_culture_slots`, so a type keeps its colour
            across positions; `None` uses this chamber's own order.
    """
    ranks = _type_ranks(cells)
    slots = list(other_slots or ())
    slots += [s for s in other_culture_slots({0: cells}) if s not in slots]
    counts: dict[str, int] = {}
    for key, _rank in ranks.values():
        counts[key] = counts.get(key, 0) + 1
    out: dict[str, dict[str, str]] = {}
    for ch, cell in cells.items():
        word = str(cell.get("culture") or "").strip()
        if ch not in ranks:
            out[ch] = {
                "label": f"{ch} {ROLE_NOT_DECLARED}",
                "color": fluorophore_colour(ch),
            }  # identity-door: generic preset table
            continue
        key, rank = ranks[ch]
        if key in CULTURE_COLOURS:
            palette = CULTURE_COLOURS[key]
            colour = palette[rank] if rank < len(palette) else fluorophore_colour(ch)
        else:
            i = slots.index((key, rank))
            colour = (
                OTHER_CULTURE_COLOURS[i]
                if i < len(OTHER_CULTURE_COLOURS)
                else fluorophore_colour(ch)
            )
        label = (word or key).capitalize() if word.islower() else (word or key)
        if counts[key] > 1:
            label = f"{label} {rank + 1}"
        out[ch] = {"label": label, "color": colour}
    for ch, meta in out.items():
        others = [o for o in out if o != ch]
        meta["partner_label"] = (
            out[others[0]]["label"] if len(others) == 1 else "partner"
        )
    return out


class ExperimentStyle(str):
    """The colour/label vocabulary of one experiment, built from its sheet.

    A ``str`` (the derived preset name — one of `COLOUR_PRESETS` when the
    identity matches one, else ``"custom"``) so every runner that compares,
    logs or records ``expt_config`` keeps working, carrying ``table`` — the
    per-channel `identity_table` — which `_get_channel_metadata` reads first.
    Built by `factors.resolve_expt_config`; never constructed by a runner.
    """

    table: dict[str, dict[str, str]]
    #: Lower-cased channel -> colour that outranks the table and the presets:
    #: Phase drawn as the cells, and a reporter in its movie colour
    #: (`figure_colour_overrides`). Empty on every co-culture.
    figure_colours: dict[str, str]
    #: On a plate mixing orientations, each (channel, cell type) group's
    #: ``{"label", "color"}`` (`factors.cell_group_looks`), keyed as the group is
    #: spelled (``GFP-Prototroph``), and the bare mixed channel's; `channel_style`
    #: and `channel_color_map` answer for them. Empty on every other.
    groups: dict[str, dict[str, str]]

    def __new__(
        cls,
        name: str,
        table: Mapping[str, Mapping[str, str]],
        figure_colours: Mapping[str, str] | None = None,
        groups: Mapping[str, Mapping[str, str]] | None = None,
    ) -> ExperimentStyle:
        obj = super().__new__(cls, name)
        obj.table = {str(k): dict(v) for k, v in table.items()}
        obj.figure_colours = {
            str(k).lower(): str(v) for k, v in (figure_colours or {}).items()
        }
        obj.groups = {str(k): dict(v) for k, v in (groups or {}).items()}
        return obj

    def __reduce__(
        self,
    ) -> tuple[
        Any,
        tuple[
            str, dict[str, dict[str, str]], dict[str, str], dict[str, dict[str, str]]
        ],
    ]:
        # A process worker receives it pickled (the movie frame jobs); the
        # default str reduction calls __new__ with the name alone and raises.
        return (
            ExperimentStyle,
            (str(self), self.table, self.figure_colours, self.groups),
        )


def _figure_colours(expt_config: Any) -> dict[str, str]:
    """The style's `ExperimentStyle.figure_colours`; empty for a preset or None."""
    return dict(getattr(expt_config, "figure_colours", None) or {})


def _style_groups(expt_config: Any) -> dict[str, dict[str, str]]:
    """The style's `ExperimentStyle.groups`; empty for a preset or None."""
    return dict(getattr(expt_config, "groups", None) or {})


def style_or_blank(expt_config: str | None) -> str:
    """*expt_config* itself, or ``""`` when nothing resolved.

    For a field that is recorded or compared as a string: ``x or ""`` would also
    replace an empty-named style that still carries figure colours.

    Args:
        expt_config: What `factors.resolve_expt_config` returned.
    """
    return "" if expt_config is None else expt_config


def _get_channel_metadata(expt_config: str | None) -> dict[str, dict[str, str]]:
    """Per-channel label/partner/colour metadata, with the style's figure colours.

    `_preset_channel_metadata` answers; a channel in the style's
    `ExperimentStyle.figure_colours` (a reporter under
    `acquisition.fluorescence_is_expression`) takes that colour. ``None``
    is the role-not-declared table.
    """
    meta = _preset_channel_metadata(expt_config if expt_config is not None else "")
    overrides = _figure_colours(expt_config)
    if not overrides:
        return meta
    out = {
        ch: {**row, "color": overrides[ch.lower()]} if ch.lower() in overrides else row
        for ch, row in meta.items()
    }
    # Phase as the cells is a drawn channel with its own colour: without a row, a
    # figure that builds its palette from this table drew it grey.
    if "phase" in overrides and not any(ch.lower() == "phase" for ch in out):
        out["Phase"] = {
            "label": "Phase",
            "partner_label": "",
            "color": overrides["phase"],
        }
    return out


def with_figure_colours(style: str | None, source: str | None) -> str | None:
    """*style* carrying *source*'s figure colours (`ExperimentStyle.figure_colours`).

    A position's own style (`factors.position_styles`) is read from the sheet
    alone; the experiment's resolved style knows which channel is the cells and
    in what colour the movie draws it. A renderer colouring each position by its
    row passes both through here, or Phase as the cells falls back to grey. Without figure colours on *source*, *style* comes back unchanged.

    Args:
        style: A position's style (an `ExperimentStyle`, a preset name, or `None`).
        source: The experiment's style from `factors.resolve_expt_config`.
    """
    extra = _figure_colours(source)
    if not extra:
        return style
    return ExperimentStyle(
        str(style or ""),
        dict(getattr(style, "table", None) or {}),
        figure_colours={**_figure_colours(style), **extra},
    )


def _preset_channel_metadata(expt_config: str) -> dict[str, dict[str, str]]:
    """Per-channel label, partner and colour metadata for an experiment type.

    An `ExperimentStyle` (`resolve_expt_config`, when the sheet declares the cells)
    answers from its own identity table, for any fluorophores and Culture words. The
    tables below serve an explicit two-channel preset.

    The preset names the channel that carries the prototroph: ``ProtAux`` is GFP and
    ``AuxProt`` is mCherry (`factors.PRESET_PROTOTROPH_CHANNEL`). It comes from the
    sample sheet (`experiment_colour_preset`).

    Colour follows the role, never the fluorophore. The prototroph is purple
    and the auxotroph yellow. Of two auxotrophs, the first by strain name is yellow and
    the second indigo: ``AuxAux`` when the first is on mCherry, ``AuxAuxSwapped`` on
    GFP.

    Without a preset, the channels keep green and red, and the labels say that the role
    is not declared.
    """
    table = getattr(expt_config, "table", None)
    if table:
        # Channels the sheet does not describe still need a row: the fallback's.
        fallback = _preset_channel_metadata("")
        return {**{k: v for k, v in fallback.items() if k not in table}, **table}
    if expt_config == "ProtAux":  # role-hardcoded: preset table dispatch
        return {
            "GFP": {  # role-hardcoded: preset table — the preset itself is read from the sheet
                "label": "Prototroph",
                "partner_label": "Auxotroph",
                "color": "#800080",
            },
            "mCherry": {  # role-hardcoded: preset table
                "label": "Auxotroph",
                "partner_label": "Prototroph",
                "color": "#B3B300",
            },
        }
    if expt_config == "AuxProt":
        return {
            "mCherry": {  # role-hardcoded: preset table
                "label": "Prototroph",
                "partner_label": "Auxotroph",
                "color": "#800080",
            },
            "GFP": {  # role-hardcoded: preset table
                "label": "Auxotroph",
                "partner_label": "Prototroph",
                "color": "#B3B300",
            },
        }
    if expt_config == "AuxAux":
        return {
            "mCherry": {  # role-hardcoded: first auxotroph by strain name
                "label": "Auxotroph 1",
                "partner_label": "Auxotroph 2",
                "color": "#B3B300",
            },
            "GFP": {  # role-hardcoded: second auxotroph
                "label": "Auxotroph 2",
                "partner_label": "Auxotroph 1",
                "color": "#4D4DB3",
            },
        }
    if expt_config == "AuxAuxSwapped":
        return {
            "GFP": {  # role-hardcoded: first auxotroph by strain name
                "label": "Auxotroph 1",
                "partner_label": "Auxotroph 2",
                "color": "#B3B300",
            },
            "mCherry": {  # role-hardcoded: second auxotroph
                "label": "Auxotroph 2",
                "partner_label": "Auxotroph 1",
                "color": "#4D4DB3",
            },
        }
    return {
        "GFP": {  # identity-door: generic preset table
            "label": f"GFP {ROLE_NOT_DECLARED}",
            "partner_label": f"mCherry {ROLE_NOT_DECLARED}",
            "color": "#00FF00",
        },
        "mCherry": {  # identity-door: generic preset table
            "label": f"mCherry {ROLE_NOT_DECLARED}",
            "partner_label": f"GFP {ROLE_NOT_DECLARED}",
            "color": "#FF0000",
        },
    }


# Row order a human reads a data file in: position, channel, grouping level, then
# within-position keys. Position-parallel runners return in completion order, so
# an unsorted table is not reproducible.
_OUTPUT_SORT_PRIORITY: tuple[str, ...] = (
    # Every spelling of the position column a runner emits. `pos` is real: six
    # runners write it, and a frame with no matching column is returned UNTOUCHED,
    # giving non-reproducible bytes across identical runs ([INV-23], `--baseline`).
    "position",
    "position_numeric",
    "Pos",
    "pos",
    "channel",
    # every name the grouping level can carry: internal, factor-named, legacy
    "level",
    "level_label",
    "medium",
    "medium_label",
    "cm_concentration",
    "cm_concentration_label",
    "split_label",
    "correlation_method",
    "phenotype",
    "metric",
    "circle_radius_microns",
    "radius_microns",
    "depth_bin_center_um",
    "frame",
    "trackID",
    "track_id",
)


#: Fewer called (or tracked) cells of a colour than this in a frame is not a
#: population — noise, or the last stragglers of a washout. Segmentation's
#: `gfp_derivation.min_corroborated_cells` default and growth_analysis's presence
#: threshold are the SAME number by construction.
MIN_CORROBORATED_CELLS = 3
#: The presence window is read off a centred rolling MEDIAN of the per-frame count
#: over this many frames. Measured 2026-09-06 on a co-culture experiment of
#: 2026-08-27, Pos02 (the observed
#: washout, median 2 tracked mCherry cells/frame): on the raw count, sporadic frames
#: holding 3-4 stragglers put the last present frame at 598 of 600; over 9 frames it
#: reads 320, which is where the derivation's own per-frame record says the
#: population ended (present at 300, gone by 325). Populated positions are unchanged
#: at 5, 9 and 15; 5 still let one spike through (599).
PRESENCE_SMOOTHING_FRAMES = 9


def presence_window(
    counts_by_frame: Mapping[int, float],
    min_cells: float = MIN_CORROBORATED_CELLS,
    smoothing: int = PRESENCE_SMOOTHING_FRAMES,
    *,
    missing_is_zero: bool,
) -> dict[str, Any]:
    """``{"first", "last", "n_frames"}`` of the frames where the smoothed count of a
    channel's cells is at least *min_cells* — the direct reading of "this strain
    lasted until frame N". The median is centred and shrinks at the edges.

    ``missing_is_zero`` says what a frame ABSENT from *counts_by_frame* means, and the
    two callers differ: a tracked table has no row for a frame with no cells, so
    there it is 0 and the span is filled; the derivation's per-frame record lists
    only the frames that were derived (a frame range, test mode), so there a gap is
    "not measured" and the median runs over the recorded frames in order — filling
    it with zeros read a sampled record as an empty channel. Pure Python on purpose:
    this module is the stdlib-only base every other helper imports from.

    Args:
        counts_by_frame: Absolute frame number to that frame's count of the channel's
            cells.
        min_cells: The smallest smoothed count that counts as present (default 3).
        smoothing: The centred rolling median's width in frames (default 9). An even
            value is rounded up, and the window shrinks at the ends.
        missing_is_zero: What a frame absent from `counts_by_frame` means: True counts
            it as 0 cells over the whole span, False leaves it out (not measured).
    """
    if not counts_by_frame:
        return {"first": None, "last": None, "n_frames": 0}
    if missing_is_zero:
        lo, hi = min(counts_by_frame), max(counts_by_frame)
        frames = list(range(int(lo), int(hi) + 1))
    else:
        frames = sorted(int(f) for f in counts_by_frame)
    values = [float(counts_by_frame.get(f, 0.0)) for f in frames]
    half = max(0, int(smoothing) // 2)
    present: list[int] = []
    for i, f in enumerate(frames):
        window = sorted(values[max(0, i - half) : i + half + 1])
        n = len(window)
        median = (
            window[n // 2] if n % 2 else 0.5 * (window[n // 2 - 1] + window[n // 2])
        )
        if median >= min_cells:
            present.append(f)
    if not present:
        return {"first": None, "last": None, "n_frames": 0}
    return {"first": present[0], "last": present[-1], "n_frames": len(present)}


#: The colour of a Phase channel drawn as the CHAMBER AVERAGE beside coloured
#: strains (Phase as the cells takes `PHASE_CELLS_COLOUR` or a reporter's movie
#: colour).
#: It was black, which works for a line and not for a box: on the first
#: label-free experiment the growth-rate box plot was a solid black rectangle
#: with its median line invisible (user, 2026-09-20). A mid grey reads as a
#: line, shows the median as a fill, and is still no strain's colour.
PHASE_COLOUR = "#7F7F7F"
#: Phase drawn as the cells themselves on an experiment with no fluorescence:
#: a soft blue, because the chamber-average grey read as "no data" on every plot
#: and growth movie of a single-strain run (user, 2026-11-20). The paler
#: #A7C7E7 was tried first and was faint on a white plot. With a fluorescence
#: channel Phase takes that channel's movie colour instead.
PHASE_CELLS_COLOUR = "#6FA8DC"


def _phase_colour(expt_config: Any) -> str:
    """Phase's colour under *expt_config*: its figure colour, else the grey."""
    return _figure_colours(expt_config).get("phase", PHASE_COLOUR)


def movie_channel_colour(config: Mapping[str, Any], channel: str) -> str:
    """``#RRGGBB``: the colour the Movies tab draws ``channel`` in, globally.

    ``movies.channels.<channel>.colour`` when the user set a readable one (alpha
    dropped: a figure line is opaque), else ``movies.colour_preset``'s colour for
    it, else its `fluorophore_colour`. The sheet's per-position styles are not
    read: this answers for a reporter experiment, where the movie leaves them out.

    Args:
        config: The experiment config; ``movies.channels`` and
            ``movies.colour_preset`` are read.
        channel: The channel name, matched case-blind.
    """
    from .colour import format_colour_hex, parse_colour

    movies = _section(config, "movies")
    raw_entries = movies.get("channels")
    entries: Mapping[str, Any] = raw_entries if isinstance(raw_entries, Mapping) else {}
    entry = next(
        (v for k, v in entries.items() if str(k).lower() == str(channel).lower()), None
    )
    spec = entry.get("colour") if isinstance(entry, Mapping) else None
    parsed = parse_colour(spec) if spec else None
    if parsed is None:
        preset = config_choice(config, "movies.colour_preset", warn=False)
        table = _preset_channel_metadata(preset)
        row = next(
            (v for k, v in table.items() if k.lower() == str(channel).lower()), None
        )
        parsed = parse_colour(row["color"]) if row else None
    if parsed is None:
        return fluorophore_colour(channel)
    r, g, b, _alpha = parsed
    return format_colour_hex(r, g, b)


def figure_colour_overrides(config: Mapping[str, Any]) -> dict[str, str]:
    """Lower-cased channel -> colour that figures and growth movies draw it in,
    where the generic tables would not match the movie.

    - When Phase is the only growth channel (`growth_channels`), it is the cells:
      it takes the movie colour of the first selected fluorescence channel (on a
      reporter experiment, the first reporter), else `PHASE_CELLS_COLOUR`.
    - Under `acquisition.fluorescence_is_expression` each reporter takes its
      movie colour (`movie_channel_colour`), not the sheet's role colour.

    Empty on a co-culture, so its role colours and chamber-average grey stand.

    Args:
        config: The experiment config, read as `growth_channels`,
            `reporter_channels` and `movie_channel_colour` read it.
    """
    out = {
        str(ch).lower(): movie_channel_colour(config, ch)
        for ch in reporter_channels(config)
    }
    cells = [str(ch).lower() for ch in growth_channels(config)]
    if cells == ["phase"]:
        fluor = [
            str(ch)
            for ch in _section(config, "channels").get("selected") or []
            if _is_fluor_channel(str(ch))
        ]
        out["phase"] = (
            movie_channel_colour(config, fluor[0]) if fluor else PHASE_CELLS_COLOUR
        )
    return out


#: The colours `figure_colour_overrides` gave an experiment's figures, recorded at its
#: analysis root by a real `growth_analysis` run. Appearance, never
#: analysis: no study hash and no resume record covers it.
FIGURE_COLOURS_RECORD = "figure_colours.json"
#: The same record as JSON text, on each row of a study's aggregate and in the
#: warehouse's ``experiments`` table (`member_figure_colours`).
FIGURE_COLOURS_COLUMN = "figure_colours"


def write_figure_colours(config: Mapping[str, Any], analysis_dir: Path) -> Path:
    """Record the colours this experiment's figures draw its channels in.

    Writes `figure_colour_overrides`'s answer to ``figure_colours.json``, atomically.
    An experiment that draws every channel in its usual colour records ``{}``, so
    "none" is told apart from "not recorded". Study figures follow the record.

    Args:
        config: The experiment config.
        analysis_dir: The experiment's ``Growth_rates_analysis/`` directory.
    """
    path = Path(analysis_dir) / FIGURE_COLOURS_RECORD
    save_json_atomic(path, figure_colour_overrides(config))
    return path


def _recorded_colours(text: Any) -> dict[str, str] | None:
    """``{lower-cased channel: #RRGGBB}`` from a figure-colour record's JSON
    *text*; None when it holds no record."""
    try:
        record = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    return {
        str(ch).lower(): c.upper()
        for ch, c in record.items()
        if isinstance(c, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", c)
    }


def member_figure_colours(config: Mapping[str, Any] | None, analysis_dir: Path) -> str:
    """A study member's figure colours as JSON text, for `FIGURE_COLOURS_COLUMN`.

    The member's ``figure_colours.json`` when it has one. A member analysed before
    that file existed is resolved from its config now, through
    `figure_colour_overrides`. ``"{}"`` means its figures use the usual colours, and
    ``""`` that nothing says.

    Args:
        config: The member's experiment config; None or empty resolves nothing.
        analysis_dir: The member's ``Growth_rates_analysis/`` directory.
    """
    colours = None
    try:
        path = Path(analysis_dir) / FIGURE_COLOURS_RECORD
        colours = _recorded_colours(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if colours is None and config:
        try:
            colours = figure_colour_overrides(config)
        except Exception as exc:  # noqa: BLE001 - besteffort: a colour must not fail a build
            logger.debug("figure colours unreadable for %s: %s", analysis_dir, exc)
    return "" if colours is None else json.dumps(colours, sort_keys=True)


def recorded_group_colours(
    votes: Iterable[tuple[Any, Any, Any]],
) -> tuple[dict[str, str], str]:
    """``({group: #RRGGBB}, note)``: the colours a study draws its groups in where
    its members' own figures use one the usual tables do not give.

    A group takes a recorded colour only when every member that says anything records
    that one. A member recording ``{}`` drew the group in its usual colour, which
    counts as a different one; a blank record says nothing. Where members differ no
    colour is picked: the group keeps its usual one, and the note, ``""`` otherwise,
    names it and the colours.

    Args:
        votes: ``(group, channel, record)`` per member: the study's group, the
            member's channel for it and its `FIGURE_COLOURS_COLUMN` text.
    """
    seen: dict[str, set[str]] = {}
    for group, channel, text in votes:
        record = _recorded_colours(text)
        if record is not None:
            seen.setdefault(str(group), set()).add(record.get(str(channel).lower(), ""))
    agreed = {g: c for g, cs in seen.items() if len(cs) == 1 for c in cs if c}
    differ = "; ".join(
        f"{g} ({', '.join(c or 'the usual colour' for c in sorted(cs))})"
        for g, cs in sorted(seen.items())
        if len(cs) > 1
    )
    if not differ:
        return agreed, ""
    return agreed, (
        f"Members record different figure colours, so the usual one is drawn: {differ}."
    )


#: The disagreements already logged, as ``(stage, note)``: a study is read once per
#: metric.
_COLOURS_DIFFER_STATED: set[tuple[str, str]] = set()


def follow_recorded_colours(frame: Any, stage: str) -> Any:
    """A study's rows with each group's recorded colour as its ``identity_colour``.

    The one place a study runner turns `FIGURE_COLOURS_COLUMN` into the colour it
    draws (`recorded_group_colours` over the cell types, `factors.cell_type_of`).
    Call it on the whole table, before any scope, split or gate, so that a group has
    one colour in every figure. The record column is dropped; a table without it, or
    whose members all use the usual colours, keeps every other column as it is.
    Members that differ are logged once.

    Args:
        frame: The study's rows (a pandas DataFrame); not modified.
        stage: The stage's name, for the log line.
    """
    if not {FIGURE_COLOURS_COLUMN, "channel"} <= set(frame.columns):
        return frame
    from .factors import cell_type_of

    groups = cell_type_of(frame)
    agreed, note = recorded_group_colours(
        set(zip(groups, frame["channel"], frame[FIGURE_COLOURS_COLUMN], strict=True))
    )
    if note and (stage, note) not in _COLOURS_DIFFER_STATED:
        _COLOURS_DIFFER_STATED.add((stage, note))
        logger.warning("%s: %s", stage, note)
    out = frame.drop(columns=[FIGURE_COLOURS_COLUMN])
    if agreed:
        own = out["identity_colour"] if "identity_colour" in out.columns else ""
        out["identity_colour"] = groups.map(agreed).fillna(own)
    return out


class ChannelPalette(dict):
    """Channel -> colour (a plain ``dict`` to every reader) that also carries
    each channel's LEGEND label, so a figure handed only the colour map can
    name the cell type its colour stands for — `channel_legend`."""

    labels: dict[str, str]


def channel_color_map(expt_config: str | None) -> ChannelPalette:
    """Channel -> colour for the growth analyses (`phase` is `PHASE_COLOUR`),
    with the matching legend labels (`channel_legend`).

    Args:
        expt_config: The experiment type: a colour preset name (`COLOUR_PRESETS`) or the
            `ExperimentStyle` that `factors.resolve_expt_config` returns; `None` or
            empty gives the role-not-declared table.
    """
    palette = ChannelPalette(
        {
            **{
                ch: meta["color"]
                for ch, meta in _get_channel_metadata(expt_config).items()
            },
            **{
                ch: c for ch, c in _figure_colours(expt_config).items() if ch != "phase"
            },
            "phase": _phase_colour(expt_config),
        }
    )
    labels, _ = channel_style(expt_config)
    palette.labels = {
        ch: (
            f"{lab} ({ch_name})"
            if (expt_config in COLOUR_PRESETS or getattr(expt_config, "table", None))
            and ch != "phase"
            and lab.lower() != ch
            else lab
        )
        for ch_name in [*(_get_channel_metadata(expt_config)), "Phase"]
        for ch in [ch_name.lower()]
        for lab in [labels.get(ch, ch_name)]
    }
    # A mixed plate's (channel, cell type) groups, already named "<cell type>
    # (<channel>)"; the bare mixed channel's entry replaces its own.
    for group, look in _style_groups(expt_config).items():
        for key in [k for k in palette if str(k).lower() == group.lower()]:
            del palette[key]
        palette[group] = look["color"]
        palette.labels[group.lower()] = look["label"]
    return palette


def channel_colour(palette: Mapping[str, Any] | None, channel: Any) -> str:
    """The colour ``channel`` (or cell type) is drawn in: the door's palette
    entry (`channel_color_map`, `channel_style`'s colours, a cell-type map),
    matched case-blind, else Phase's grey for Phase, else the channel's
    `fluorophore_colour`.

    The ONE fallback for a colour lookup: thirty-odd figure sites
    carried their own ``.get(channel, "#5A5A5A")``, and one palette keyed
    ``GFP`` while another keyed ``gfp``, so a channel the table did not spell
    exactly was drawn grey. `AChannelColourHasOneFallbackTests` holds runners
    to this.

    Args:
        palette: Channel (or cell type) to colour, e.g. a `channel_color_map` result;
            matched exactly, then ignoring case. `None` or a missing entry uses the
            fallbacks.
        channel: The channel name or cell type to colour.
    """
    name = str(channel)
    if palette:
        found = palette.get(name)
        if not found:
            low = name.lower()
            found = next(
                (v for k, v in palette.items() if str(k).lower() == low and v), None
            )
        if found:
            return str(found)
    if name.lower() == "phase":
        return PHASE_COLOUR
    return fluorophore_colour(channel)


def channel_legend(palette: Mapping[str, str] | None, channel: Any) -> str:
    """A legend entry for ``channel``: the cell type its colour stands for
    ("Prototroph (GFP)"; "mCherry (role not declared)" without a binding),
    from the labels a `channel_color_map` palette carries. A figure's legend
    used to say the bare channel under a role colour — "GFP" beside a purple
    prototroph line. A plain dict gives the channel name back.

    Args:
        palette: A `channel_color_map` result, whose `labels` are read; a plain mapping
            or `None` gives the channel name back.
        channel: The channel name, matched case-blind.
    """
    labels = getattr(palette, "labels", None) or {}
    return labels.get(str(channel).lower(), str(channel))


_TWO_COLOUR_PRESETS: tuple[str, ...] = COLOUR_PRESETS
#: How a figure names the Phase trace under a two-colour preset.
PHASE_CHAMBER_LABEL = "Chamber average"


def channel_style(expt_config: str | None) -> tuple[dict[str, str], dict[str, str]]:
    """``(label_of, colour_of)`` for a figure, keyed by LOWER-CASED channel name.

    The one door for a channel's display label and colour.
    Three copies (growth_model, growth_movies' summary figures, the study
    significance figure) keyed the pair as spelled plus a lower-case ``phase``
    a table's ``Phase`` never matched, said "Chamber avg" in two and
    "Chamber average" in one, and left out the ``AuxProt`` preset. Phase is
    the whole chamber under every two-colour preset and takes ``PHASE_COLOUR``.
    Look a channel up with ``.get(str(ch).lower(), …)``.

    Args:
        expt_config: The experiment type: a colour preset name (`COLOUR_PRESETS`) or the
            `ExperimentStyle` that `factors.resolve_expt_config` returns; `None` or
            empty gives the role-not-declared table.
    """
    # From the review that unified growth_model.
    meta = _get_channel_metadata(expt_config)
    labels = {k.lower(): v["label"] for k, v in meta.items()}
    colours = {k.lower(): v["color"] for k, v in meta.items()}
    # Phase with a figure colour is the cells, never the chamber average.
    phase_is_cells = "phase" in _figure_colours(expt_config)
    labels["phase"] = (
        PHASE_CHAMBER_LABEL
        if expt_config in _TWO_COLOUR_PRESETS and not phase_is_cells
        else "Phase"
    )
    colours.update(_figure_colours(expt_config))
    colours["phase"] = _phase_colour(expt_config)
    # A mixed plate's (channel, cell type) groups.
    for group, look in _style_groups(expt_config).items():
        labels[group.lower()] = look["label"]
        colours[group.lower()] = look["color"]
    return labels, colours


def channel_display_order(
    channels: Iterable[Any],
    expt_config: str | None = None,
    *,
    labels: Mapping[str, str] | None = None,
) -> list[Any]:
    """*channels* in the order a figure lists them: by the cell type each one
    shows, never by channel name.

    Alphabetical channel order put ``GFP`` first whatever it carried, so a
    two-auxotroph legend read "Auxotroph 2" above "Auxotroph 1" and a swapped
    pair listed its auxotroph before its prototroph. Order: prototroph, then
    auxotroph (numbered ones by their number), then any other Culture word,
    then channels whose role is not declared, Phase / the chamber average last.
    ``labels`` (channel → label, any case) stands in for *expt_config* when a
    caller already holds them.

    Args:
        channels: The channels to order (names in any case); the items are returned as
            given, only reordered.
        expt_config: The experiment type the labels come from (a preset name or an
            `ExperimentStyle`); ignored when `labels` is given.
        labels: Channel to display label (any case), used instead of `expt_config`'s; a
            channel without an entry is ordered by its own name.
    """
    if labels is None:
        labels, _ = channel_style(expt_config)
    labels = {str(k).lower(): v for k, v in labels.items()}

    def key(ch: Any) -> tuple:
        name = str(ch)
        label = str(labels.get(name.lower(), name))
        low = label.lower()
        if name.lower() == "phase":
            return (4, 0, 0, low, name)
        if ROLE_NOT_DECLARED in label:
            return (3, 0, 0, low, name)
        rank = (
            0
            if low.startswith("prototroph")
            else 1
            if low.startswith("auxotroph")
            else 2
        )
        tail = re.search(r"(\d+)\s*$", label)
        return (rank, 0, int(tail.group(1)) if tail else 0, low, name)

    return sorted(channels, key=key)


def sort_for_output(df: Any) -> Any:
    """Return *df* ordered for a human reading the file, position first.

    Sorts by whichever of the canonical keys are present, in priority order.
    Position is compared NUMERICALLY (so ``Pos10`` follows ``Pos9``, not
    ``Pos1``) via a temporary column that never reaches the file. A frame with
    none of the keys is returned untouched, so this is safe to apply at every
    write site.

    Args:
        df: The table about to be written (a pandas DataFrame); `None` or an empty one
            is returned as is, and it is never modified in place.
    """
    if df is None or getattr(df, "empty", True):
        return df
    keys = [c for c in _OUTPUT_SORT_PRIORITY if c in df.columns]
    if not keys:
        return df
    import pandas as pd

    # The partner-fraction raw table runs to tens of millions of rows, so do the
    # cheap checks first: a frame already in order is returned untouched, and the
    # copy happens only when a numeric helper column is actually needed.
    needs_helper = [
        c
        for c in ("position", "position_numeric", "Pos", "pos")
        if c in df.columns and not pd.api.types.is_numeric_dtype(df[c])
    ]
    if not needs_helper:
        first = df[keys[0]]
        if first.is_monotonic_increasing and len(keys) == 1:
            return df
        return df.sort_values(keys, kind="stable").reset_index(drop=True)

    out = df.copy()
    tmp: list[str] = []
    for col in needs_helper:
        helper = f"__sort_{col}"
        out[helper] = position_numbers(out[col])
        keys[keys.index(col)] = helper
        tmp.append(helper)
    return out.sort_values(keys, kind="stable").drop(columns=tmp).reset_index(drop=True)


# Runtime-only config key set by `--force`. It is deliberately NOT part of
# default_config() and no runner calls save_config, so it can never be persisted
# into an experiment's friendchip_config.json.
#: Also listed in `config.store.RUNTIME_ONLY_KEYS`, which strips it at the write
#: primitive so a `--force` run cannot persist it. Spelled twice
#: because this submodule is stdlib-only by contract; a rule in the maintainers'
#: test suite pins the two equal.
FORCE_KEY = "_force_recompute"


def force_recompute(config: Mapping[str, Any]) -> bool:
    """True when the user asked for a full recompute (``--force``).

    Several stages skip expensive work when its output is already on disk —
    growth_radius_analysis reuses a 2.6 GB raw measurement CSV, for instance.
    That is right by default, but it also means a FIX to how those files are
    produced never reaches disk: a re-run reports rc=0 having reused the old
    output. Before this flag the only lever was deleting the file by hand.

    Args:
        config: The run's config; only the runtime-only `_force_recompute` key that
            `--force` sets is read.
    """
    return bool(config.get(FORCE_KEY, False))


# ---------------------------------------------------------------------------
# Output naming: the metric qualifier
# ---------------------------------------------------------------------------

#: The two growth trajectories write the SAME base filenames, so they need a
#: discriminator. Spell it the way ``plots/`` always has —
#: ``growth_rates_positive_only_<split>.png`` / ``growth_rates_all_windows_…`` —
#: rather than with the raw column name, which says "growth rate" twice in
#: names that already contain it.
METRIC_TOKENS: dict[str, str] = {
    "growth_rate": "positive_only",
    "growth_rate_all_windows": "all_windows",
}

#: The WEIGHTING axis, orthogonal to the sign axis above. The reported
#: rate counts every cell-frame once; the BIOMASS-WEIGHTED rate weights each window
#: by the cell's area at the window's middle frame, so a filament holding three
#: cells' biomass counts three times. Positions are still weighted equally
#: afterwards, then dates — only the within-position mean changes. It is a CHECK
#: beside the reported rate, never a replacement: the reported rate keeps its
#: names and labels. Spelled out in full because ``weighted_per_track_*`` (a
#: track-LENGTH-weighted median) and ``bw`` (box-and-whisker) are both taken.
BIOMASS_WEIGHTED_TOKEN = "biomass_weighted"

#: reported metric column -> its biomass-weighted twin column in growth_data.csv.
#: The column spelling leads with the weighting (``growth_rate_biomass_weighted_
#: <sign>``) so the two sit together in a sorted header; the FILENAME token is
#: ``<sign>_biomass_weighted`` (sign first, weighting second), which is what
#: ``METRIC_TOKENS`` below yields — ``<descriptor>_<sign>_<weighting>_<split>``.
BIOMASS_WEIGHTED_METRICS: dict[str, str] = {
    metric: f"growth_rate_{BIOMASS_WEIGHTED_TOKEN}_{token}"
    for metric, token in METRIC_TOKENS.items()
}
METRIC_TOKENS.update(
    {
        weighted: f"{METRIC_TOKENS[metric]}_{BIOMASS_WEIGHTED_TOKEN}"
        for metric, weighted in BIOMASS_WEIGHTED_METRICS.items()
    }
)

#: |biomass-weighted - reported| above this (h^-1) is the signal that cell size or
#: filamentation is steering a position's reported rate. A starting point, not a
#: calibrated bound: the largest gap in one year's drug-split data was 0.007.
#: Used by the agreement figure's band and data_quality's advisory, one number.
BIOMASS_WEIGHTED_GAP_PER_HOUR = 0.01

#: The cell-number rate needs at least this many frames holding cells; with fewer,
#: its size slope is not taken and the rate is NaN.
CELL_NUMBER_MIN_FRAMES = 3

#: The CELL-NUMBER growth rate: d ln N/dt, the rate the NUMBER of cells
#: grows at, measured without a single division call. N = biomass / mean cell
#: size, so d ln N/dt = (biomass-weighted rate) - d ln(mean cell area)/dt. It
#: equals the biomass-weighted rate whenever the mean cell size is steady, exceeds
#: it when cells divide faster than they grow (reductive division after a
#: shift-down) and falls short of it while they elongate. Division
#: COUNTS cannot give it: recorded ones over-count everywhere and validated ones
#: still over-count under the drug.
#: Two choices, both the user's (2026-09-28): computed over the WHOLE channel,
#: unfiltered — the mean cell area needs every cell, so the biomass rate it pairs
#: with must be the unfiltered one too, and in a proximity-filtered co-culture it
#: therefore differs from ``growth_rate_biomass_weighted_all_windows``; and
#: all-windows only, because a number rate has no positive-only counterpart.
#: A CHECK beside the reported rate, never a replacement, as the biomass-weighted
#: rate is.
CELL_NUMBER_METRIC = "growth_rate_cell_number_all_windows"
#: Filename token (``name_with_metric``): never the raw column name.
METRIC_TOKENS[CELL_NUMBER_METRIC] = "cell_number"
# The filter-moves-the-rate chamber below: Pos17, the auxotroph of a co-culture
# experiment in its drug split, 2025-06-12.
#: growth_data.csv columns the rate is published with: the rate, the drift of the
#: mean cell size that separates it from the biomass rate, and that size at the
#: two ends of the split so a reader sees what the drift was.
#: The biomass-weighted rate the cell-number rate is built on: every window of the
#: channel, NOT the proximity-filtered ``growth_rate_biomass_weighted_all_windows``.
#: Published beside it (user, 2026-09-28) because the filtered column next to the
#: whole-channel number rate reads as a division gap that is not there — on one
#: auxotroph chamber in a drug split the filter alone moves 0.030 to 0.070.
WHOLE_CHANNEL_BIOMASS_METRIC = "growth_rate_biomass_weighted_whole_channel"
CELL_NUMBER_COLUMNS: tuple[str, ...] = (
    CELL_NUMBER_METRIC,
    WHOLE_CHANNEL_BIOMASS_METRIC,
    "mean_cell_area_log_slope",
    "mean_cell_area_um2_start",
    "mean_cell_area_um2_end",
)
#: growth_data.csv: the share of the row's windows that hold a shared disturbance,
#: a frame where at least `DISTURBANCE_SHARE` of the positions jumped at once
#: (`timeline.shared_disturbances`). 0 does not rule out a jolt in this
#: chamber alone; NaN, nobody could look.
SHARED_DISTURBANCE_SHARE_COLUMN = "shared_disturbance_window_share"
#: ``{headline rate: the same rate without those windows}``, the sensitivity beside
#: it; like `BIOMASS_WEIGHTED_METRICS`, no stage fits or tests these.
WITHOUT_SHARED_DISTURBANCE: dict[str, str] = {
    "growth_rate": "growth_rate_without_shared_disturbance",
    "growth_rate_all_windows": "growth_rate_all_windows_without_shared_disturbance",
}


def _frame_window_sums(
    frame_window_sums: Mapping[int, tuple[float, float]],
) -> tuple[float, float]:
    total = weight = 0.0
    for wr, w in frame_window_sums.values():
        if math.isfinite(wr) and math.isfinite(w) and w > 0:
            total += wr
            weight += w
    return total, weight


def cell_number_rate(
    frame_area: Mapping[int, float],
    frame_cells: Mapping[int, float],
    frame_window_sums: Mapping[int, tuple[float, float]],
    *,
    frame_interval_min: float,
    pixel_size_um: float,
    edge_frames: int = 5,
    frame_minutes: Mapping[int, float] | None = None,
) -> dict[str, float]:
    """The cell-number growth rate of one channel over one split.

    ``frame_area`` / ``frame_cells``: the summed mask area (pixels) and the number
    of tracked cells on each frame — every cell in the table, filtered by nothing.
    ``frame_window_sums``: per frame, ``(sum area*rate, sum area)`` over the growth
    windows centred on it, every window of the channel (the unfiltered
    biomass-weighted numerator and denominator). The slope of ln(mean cell area) is
    an OLS fit against hours; the start/end sizes are the median of the first/last
    ``edge_frames`` frames, in µm².

    ``frame_minutes`` (``{absolute frame: minutes}``, ``Tiff/_frame_times.json``)
    puts the slope on the recorded acquisition times when it times every frame
    used, else on ``frame_interval_min`` (``frame_hours``).

    Every value is NaN when it cannot be measured (fewer than three frames, no
    window with a positive area) — never 0.0, which would read as a measured
    steady size.

    Args:
        frame_area: Frame to the summed mask area (pixels) of every tracked cell on it.
        frame_cells: Frame to the number of tracked cells on it; frames with no cells or
            no area are left out.
        frame_window_sums: Frame to `(sum area*rate, sum area)` over the growth windows
            centred on it, every window of the channel.
        frame_interval_min: The nominal interval between frames in minutes; zero,
            negative or empty makes every value NaN.
        pixel_size_um: The pixel size in µm, used to report the start and end sizes in
            µm².
        edge_frames: How many frames at each end the start and end sizes are the median
            of.
        frame_minutes: Absolute frame to recorded acquisition time in minutes
            (`Tiff/_frame_times.json`); `None`, or a record missing any frame used,
            falls back to `frame_interval_min`.
    """
    nan = float("nan")
    out = dict.fromkeys(CELL_NUMBER_COLUMNS, nan)
    frames = sorted(
        f
        for f in frame_area
        if frame_cells.get(f, 0) and frame_cells[f] > 0 and frame_area[f] > 0
    )
    if len(frames) < CELL_NUMBER_MIN_FRAMES or not (
        frame_interval_min and frame_interval_min > 0
    ):
        return out
    from friendchip.io.frame_times import frame_hours

    hours, _source = frame_hours(frames, frame_minutes, frame_interval_min)
    ln_mean = [math.log(frame_area[f] / frame_cells[f]) for f in frames]
    t_bar = sum(hours) / len(hours)
    y_bar = sum(ln_mean) / len(ln_mean)
    sxx = sum((t - t_bar) ** 2 for t in hours)
    if sxx <= 0:
        return out
    slope = (
        sum((t - t_bar) * (y - y_bar) for t, y in zip(hours, ln_mean, strict=True))
        / sxx
    )
    px2 = float(pixel_size_um) ** 2
    k = max(1, min(int(edge_frames), len(frames)))
    out["mean_cell_area_log_slope"] = slope
    out["mean_cell_area_um2_start"] = _median([math.exp(v) for v in ln_mean[:k]]) * px2
    out["mean_cell_area_um2_end"] = _median([math.exp(v) for v in ln_mean[-k:]]) * px2
    total, weight = _frame_window_sums(frame_window_sums)
    if weight > 0:
        out[WHOLE_CHANNEL_BIOMASS_METRIC] = total / weight
        out[CELL_NUMBER_METRIC] = total / weight - slope
    return out


def cell_number_series(
    frame_area: Mapping[int, float],
    frame_cells: Mapping[int, float],
    frame_window_sums: Mapping[int, tuple[float, float]],
    *,
    frame_interval_min: float,
    window_frames: int,
    frame_minutes: Mapping[int, float] | None = None,
) -> list[dict[str, float]]:
    """The cell-number rate frame by frame, for a time course.

    On each frame: the biomass-weighted rate of the windows centred on it, minus
    the slope of ln(mean cell area) over the same ``window_frames`` frames centred
    on it (the growth windows' own length, so both terms see the same stretch of
    time). One record per frame that has both: ``frame``, ``cell_number_rate``,
    ``biomass_rate``, ``mean_cell_area_px``, ``n_cells``. Frames at the ends, where
    the centred stretch is incomplete, are omitted rather than fitted short.
    ``frame_minutes`` as in :func:`cell_number_rate`, decided once for the whole
    table so neighbouring frames never mix recorded and assumed time.

    Args:
        frame_area: Frame to the summed mask area (pixels) of every tracked cell on it.
        frame_cells: Frame to the number of tracked cells on it; frames with no cells or
            no area are left out.
        frame_window_sums: Frame to `(sum area*rate, sum area)` over every growth window
            of the channel centred on it. A frame without a positive sum gets no record.
        frame_interval_min: The nominal interval between frames in minutes; zero,
            negative or empty gives no records.
        window_frames: The growth windows' length in frames. The size slope is fitted
            over that many frames centred on each frame (odd, at least 3).
        frame_minutes: Absolute frame to recorded acquisition time in minutes; `None`,
            or a record missing any frame, falls back to `frame_interval_min` for the
            whole table.
    """
    frames = sorted(
        f
        for f in frame_area
        if frame_cells.get(f, 0) and frame_cells[f] > 0 and frame_area[f] > 0
    )
    if not frames or not (frame_interval_min and frame_interval_min > 0):
        return []
    from friendchip.io.frame_times import frame_hours

    half = max(1, int(window_frames) // 2)
    present = set(frames)
    hours_of = dict(
        zip(
            frames,
            frame_hours(frames, frame_minutes, frame_interval_min)[0],
            strict=True,
        )
    )
    ln_mean = {f: math.log(frame_area[f] / frame_cells[f]) for f in frames}
    records: list[dict[str, float]] = []
    for f in frames:
        span = [g for g in range(f - half, f + half + 1) if g in present]
        if len(span) < 2 * half + 1:
            continue
        wr, w = frame_window_sums.get(f, (0.0, 0.0))
        if not (math.isfinite(wr) and math.isfinite(w) and w > 0):
            continue
        hours = [hours_of[g] for g in span]
        t_bar = sum(hours) / len(hours)
        y_bar = sum(ln_mean[g] for g in span) / len(span)
        sxx = sum((t - t_bar) ** 2 for t in hours)
        slope = (
            sum(
                (t - t_bar) * (ln_mean[g] - y_bar)
                for t, g in zip(hours, span, strict=True)
            )
            / sxx
        )
        biomass = wr / w
        records.append(
            {
                "frame": f,
                "cell_number_rate": biomass - slope,
                "biomass_rate": biomass,
                "mean_cell_area_px": math.exp(ln_mean[f]),
                "n_cells": float(frame_cells[f]),
            }
        )
    return records


def _median(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    if n == 0:
        return float("nan")
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def biomass_weighted_gaps(growth_data: Any, *, min_cells: float | None = None) -> Any:
    """Long table of reported vs biomass-weighted per position x channel x split.

    One row per (position, channel, split_label, metric) where BOTH numbers are
    finite: ``reported``, ``biomass_weighted``, ``gap`` (weighted - reported) and
    ``over_threshold`` (``|gap| > BIOMASS_WEIGHTED_GAP_PER_HOUR``). ``metric`` is
    the REPORTED column (``growth_rate`` / ``growth_rate_all_windows``), the key
    every consumer already tags by. ``sparse`` marks a channel below
    ``min_cells`` tracked cells per frame (the ``drop_sparse_channels`` rule; a
    NaN count is kept, ``None``/``<= 0`` is the gate off): its mean is not a
    replicate, so a reader names it apart rather than acting on its gap.

    The one door for the agreement figure (growth_analysis) and the advisory
    (data_quality), so the two cannot disagree about which positions are over.
    A table predating the columns yields an empty frame, never an error.

    Args:
        growth_data: A `growth_data.csv` table (a pandas DataFrame); `None` or empty
            gives an empty frame.
        min_cells: The sparse-channel threshold in tracked cells per frame, compared
            with `cells_per_frame_median`; `None` or a value at or below 0 turns the
            flag off.
    """
    import pandas as pd

    cols = [
        "position",
        "channel",
        "split_label",
        "metric",
        "reported",
        "biomass_weighted",
        "gap",
        "over_threshold",
        "sparse",
    ]
    if growth_data is None or getattr(growth_data, "empty", True):
        return pd.DataFrame(columns=cols)
    frames = []
    for metric, weighted in BIOMASS_WEIGHTED_METRICS.items():
        if metric not in growth_data.columns or weighted not in growth_data.columns:
            continue
        sub = pd.DataFrame(
            {
                "position": growth_data["position"],
                "channel": growth_data["channel"].astype(str),
                "split_label": (
                    growth_data["split_label"]
                    if "split_label" in growth_data.columns
                    else None
                ),
                "metric": metric,
                "reported": pd.to_numeric(growth_data[metric], errors="coerce"),
                "biomass_weighted": pd.to_numeric(
                    growth_data[weighted], errors="coerce"
                ),
            }
        )
        sub = sub.dropna(subset=["reported", "biomass_weighted"])
        frames.append(
            sub.assign(
                _cells=(
                    pd.to_numeric(
                        growth_data.loc[sub.index, "cells_per_frame_median"],
                        errors="coerce",
                    )
                    if "cells_per_frame_median" in growth_data.columns
                    else float("nan")
                )
            )
        )
    if not frames:
        return pd.DataFrame(columns=cols)
    out = pd.concat(frames, ignore_index=True)
    out["gap"] = out["biomass_weighted"] - out["reported"]
    # A hair of tolerance so a gap that IS the threshold (0.01 in float) is not
    # reported as over it.
    out["over_threshold"] = out["gap"].abs() > BIOMASS_WEIGHTED_GAP_PER_HOUR + 1e-12
    gate_on = min_cells is not None and float(min_cells) > 0
    out["sparse"] = (
        out["_cells"].notna() & (out["_cells"] < float(min_cells)) if gate_on else False
    )
    return out.drop(columns="_cells")[cols]


def metric_token(metric: str | None) -> str | None:
    """Short, self-explaining discriminator for a growth-trajectory metric.

    Args:
        metric: A metric column name; `None` or empty gives `None`, and a column without
            a token is returned as is.
    """
    if not metric:
        return None
    return METRIC_TOKENS.get(metric, metric)


def metric_owner(name: str, metrics: Iterable[str] = ()) -> str | None:
    """The metric a filename is tagged with, or None — by WHOLE token, longest first.

    Ownership used to be a substring test, so ``growth_rate`` claimed
    ``…_growth_rate_all_windows_normalised.csv`` and a positive-only run deleted
    the signed analysis. Every spelling is considered: the current
    token (``positive_only``), the legacy metric prefix (``growth_rate_…``) and
    the normalised re-run's ``<metric>_normalised``.

    Args:
        name: A filename; its extension is ignored.
        metrics: Further metric column names to recognise beside those in
            `METRIC_TOKENS`.
    """
    spellings: dict[str, str] = {}
    for m in (*METRIC_TOKENS, *metrics):
        norm = f"{m}_normalised"
        spellings[norm] = norm
        spellings[m] = m
        token = metric_token(m)
        if token:
            spellings.setdefault(token, m)
    wrapped = f"_{name.rsplit('.', 1)[0]}_"
    hits = [s for s in spellings if f"_{s}_" in wrapped]
    return spellings[max(hits, key=len)] if hits else None


def name_with_metric(base: str, metric: str | None) -> str:
    """``<base>_<metric-token>`` — the qualifier FOLLOWS what the file shows.

    ORDER IS THE POINT. Leading with the metric
    (``growth_rate_all_windows_anova_results_starveddrug.csv``) sorts a directory by
    trajectory instead of by subject and buries the descriptor; ``plots/`` has
    always done it the other way. Enforced by a rule in the maintainers' test
    suite.

    Callers append the split suffix afterwards, so the full form is
    ``<base>_<metric-token>_<split>.ext`` — split always last.

    Args:
        base: The filename's descriptor, without split suffix or extension.
        metric: The metric column the file shows; `None` or empty leaves `base`
            unchanged, and a column without a token is appended as spelled.
    """
    token = metric_token(metric)
    return f"{base}_{token}" if token else base


#: The grouping-axis token in a declared output name's stem (``…_vs_cm``),
#: anchored at a word boundary in front. `_widen_axis_token` widens it, for
#: `_stale_patterns` and `clear_unsplit_root_outputs` alike.
_AXIS_TOKEN = r"(^|_)vs_[a-z0-9]+"


def _widen_axis_token(stem: str) -> str:
    """``stem`` with its grouping-axis token in any spelling (``…_vs_*``).

    Anchored to a word boundary at both ends so only the axis token is
    replaced, wherever in the stem it sits. A token followed by ``*``
    (``vs_cm*``, the split suffix) widens too, its ``*`` folded into the axis
    wildcard; any other ``**`` (a recursive ``**/``) is left alone.
    """
    return re.sub(_AXIS_TOKEN + r"(?:\*|(?=_|$))", r"\1vs_*", stem)


def _stale_patterns(pattern: str) -> tuple[str, ...]:
    """Widen one DECLARED output name into everything a prior run may have left.

    Adds the split suffix (``…_summary_poor.csv`` under ``poor/``) and the grouping-axis
    token (the literal ``cm`` or the bound factor's slug, end- or mid-stem). Widening
    happens here, never in ``_OUTPUT_GLOBS``: the maintainers' output-tree audit reads
    that tuple as precise and gates on ``_vs_<token>.``.

    """
    stem, dot, ext = pattern.rpartition(".")
    if not dot:
        return (pattern,)
    stem = _widen_axis_token(stem)
    # `<stem>.<ext>`, plus `<stem>*.<ext>` for the split suffix — but only when
    # the stem does not already end in `*`, which would glob the same set twice.
    if stem.endswith("*"):
        return (f"{stem}.{ext}",)
    return (f"{stem}.{ext}", f"{stem}*.{ext}")


def _clear_stale_outputs(
    out_dir: Path,
    globs: Iterable[str],
    *,
    keep: Callable[[Path], bool] | None = None,
) -> None:
    """Remove a runner's own earlier output files from *out_dir* (best-effort).

    Only files that match the caller's ``_OUTPUT_GLOBS`` (widened by
    :func:`_stale_patterns`) are removed. Any other file stays.

    Call it after the work has succeeded and before the writes, so a failed run keeps
    the earlier results. Call it once per output directory: called per metric, the
    second call deletes the first metric's new files.

    ``keep`` protects files this run was not asked to produce. A run narrowed to one
    metric, channel or position passes a predicate that returns True for each matched
    file it must leave. Omit it when the run always covers the whole family.
    """
    for declared in globs:
        for pattern in _stale_patterns(declared):
            for stale in out_dir.glob(pattern):
                if keep is not None and keep(stale):
                    continue
                with contextlib.suppress(OSError):
                    stale.unlink()


def read_lineage_csv(
    csv: Path,
    *,
    wanted: Iterable[str],
    required: Iterable[str] = (),
    raise_unreadable: bool = False,
) -> Any | None:
    """Read the columns of a lineage CSV that exist, or ``None`` when it cannot serve.

    ``None`` covers: unreadable header, a ``required`` column absent, unreadable
    body, empty body — each runner maps it to its own empty value. Columns come
    back in FILE order (pandas ignores ``usecols`` order), so callers must not
    rely on the order of ``wanted``.

    With *raise_unreadable*, a table that cannot be read (the header or body
    read raised: not text, not a table, not openable, or zero bytes, since a
    lineage table always has a header) raises that error instead, so the caller
    can count it as a failed read rather than as a table with nothing to give. A ``required`` column absent and an empty body still give
    ``None``.

    Args:
        csv: The lineage per-cell table to read.
        wanted: The columns to read, where present; absent ones are skipped silently.
        required: Columns the header must hold, else `None` is returned without reading
            the body.
        raise_unreadable: True logs a failed read and raises it, instead of returning
            `None`: the `OSError`, or a `ValueError` naming the file for a parse error.
    """
    import pandas as pd  # scope stays stdlib-only at import

    def unreadable(what: str, exc: Exception) -> None:
        logger.warning("Could not read %s%s: %s", what, csv, exc)
        if not raise_unreadable:
            return
        if isinstance(exc, OSError):
            raise exc  # its message names the file already
        # A decode or parse error does not name the file it read.
        raise ValueError(f"could not read {csv}: {exc}") from exc

    try:
        header = set(pd.read_csv(csv, nrows=0).columns)
    except (ValueError, OSError) as exc:
        unreadable("header of ", exc)
        return None
    if not set(required).issubset(header):
        return None
    usecols = [c for c in wanted if c in header]
    try:
        df = pd.read_csv(csv, usecols=usecols)
    except (ValueError, OSError) as exc:
        unreadable("", exc)
        return None
    return None if df.empty else df


def _discover_positions(
    tracking_root: Path,
    configured_positions: list[str],
    *,
    config: Mapping[str, Any] | None,
) -> list[str]:
    """Return positions to process (from config or filesystem scan).

    The scan leaves out every image the config cut into chambers, as
    `_discover_tracking_positions` does.
    """
    if configured_positions:
        return configured_positions
    if not tracking_root.is_dir():
        return []
    cut = chambered_numbers(config)
    return sorted(
        d.name
        for d in tracking_root.iterdir()
        if d.is_dir()
        and re.match(r"Pos\d+", d.name)
        and _parse_position_index(d.name) not in cut
    )


def _is_fluor_channel(name: str) -> bool:
    """Is *name* a fluorescence channel? Any word of a known spectral family
    (`image.channels.raw_channel_family`: a fluorophore — YFP, mScarlet — or a
    filter word — FITC, TRITC), not a fixed list of five substrings that never
    knew YFP, CFP, BFP or FITC. ``mch`` is the lab's short mCherry."""
    from friendchip.image.channels import raw_channel_family, without_channel_number

    lowered = name.lower()
    if lowered in {"lineage", "meta", "tracking_output"}:
        return False
    if is_nonfluor_channel(name):
        return True  # it holds a strain, which is what every caller asks
    # A numbered channel (``GFP2``) is its fluorophore's: the one rule.
    unnumbered = without_channel_number(lowered)
    words = [w for w in re.split(r"[^0-9a-z]+", unnumbered) if w]
    return (
        any(raw_channel_family(w) is not None for w in [lowered, unnumbered, *words])
        or "mch" in words  # acquisition-level: the lab's short mCherry directory name
    )


def _depth_from_y(y_px: Any, opening_side: str, crop_height_px: float) -> Any:
    """Depth INSIDE THE CROP, in pixels, from the imaged opening edge, given the
    raw (crop-relative) centroid-y and the opening side. Not anchored to the true
    chamber mouth: a reported depth adds ``depth_offset_um`` through
    ``_opening_depth_um`` / ``_depth_um``."""
    if opening_side == "top":
        return y_px
    return crop_height_px - y_px


#: Nominal chamber depth (µm) when ``chamber.chamber_depth_microns`` is unset.
DEFAULT_CHAMBER_DEPTH_UM = 60.0


def _chamber_depth_um(config: Mapping[str, Any]) -> float:
    """Nominal chamber depth (µm). ``is None`` fallback so a set value survives."""
    raw = _section(config, "chamber").get("chamber_depth_microns")
    return float(raw if raw is not None else DEFAULT_CHAMBER_DEPTH_UM)


def _opening_depth_um(
    y_px: Any,
    opening_side: str,
    crop_height_px: float,
    pixel_size_um: float,
    chamber_depth_um: float,
    *,
    back_buffer_px: float,
) -> Any:
    """Reported chamber depth (µm): within-crop depth plus the crop's offset.

    The crop ROI excludes the entrance, so the within-crop depth is short of the
    true depth by `depth_offset_um` (a per-position constant). The arithmetic
    runs in ``growth_depth_analysis``'s order — px × pixel size, then + offset —
    so the two agree to the last bit. ``back_buffer_px`` is how far the crop's
    closed edge lies past the back wall (`back_wall.chamber_anchor`),
    required so that no caller anchors on the crop edge by leaving it out. Pure:
    workers that do not carry the config call this one.
    """
    return _depth_from_y(y_px, opening_side, crop_height_px) * pixel_size_um + (
        depth_offset_um(
            crop_height_px,
            pixel_size_um,
            chamber_depth_um,
            back_buffer_px=back_buffer_px,
        )
    )


def depth_offset_um(
    crop_height_px: float,
    pixel_size_um: float,
    chamber_depth_um: float,
    *,
    back_buffer_px: float,
) -> float:
    """How far the imaged opening edge sits inside the true chamber mouth (µm):
    ``chamber_depth_um − (crop_height_px − back_buffer_px) × pixel_size_um``, the
    crop measured from the chamber's back WALL, not its own closed edge. The one spelling of the N4 anchor, for a caller that places
    depths on an axis rather than per cell (optical_flow's kymograph rows).

    Args:
        crop_height_px: The crop rectangle's height along the chamber axis, in pixels.
        pixel_size_um: The pixel size in µm.
        chamber_depth_um: The nominal chamber depth in µm
            (`chamber.chamber_depth_microns`).
        back_buffer_px: How far the crop's closed edge lies past the back wall,
            in pixels (`back_wall.chamber_anchor`; 0 = on the wall).
    """
    return chamber_depth_um - (crop_height_px - back_buffer_px) * pixel_size_um


def depth_axis_label(chamber_depth_um: float) -> str:
    """The one wording for a depth axis or column: zero is the true opening, and
    the offset that places it there assumes the nominal chamber depth.

    Args:
        chamber_depth_um: The nominal chamber depth in µm
            (`chamber.chamber_depth_microns`), named in the label.
    """
    return f"Depth from the opening (µm, {chamber_depth_um:g} µm chamber assumed)"


def _depth_um(
    config: Mapping[str, Any], pos_name: str, y_px: Any, pixel_size_um: float
) -> Any:
    """The one door for a reported chamber depth (µm) from raw centroid-y.

    Orientation and back-wall buffer from `back_wall.chamber_anchor`, depth
    through ``_opening_depth_um``. All-NaN (same shape) when the orientation cannot
    be resolved — a wrong depth is worse than a missing one.
    """
    import numpy as np  # local: scope.py stays numpy-free at import time

    from .back_wall import chamber_anchor  # local: back_wall imports this module

    anchor = chamber_anchor(config, pos_name)
    y = np.asarray(y_px, dtype=float)
    if anchor is None:
        return np.full(y.shape, np.nan, dtype=float)
    return _opening_depth_um(
        y,
        anchor.opening_side,
        anchor.crop_height_px,
        float(pixel_size_um),
        _chamber_depth_um(config),
        back_buffer_px=anchor.back_buffer_px,
    )


#: The two-panel renderer's slots (growth_movies' movies, growth_analysis's
#: per-position histograms, growth_radius_movies' interface movies): a DRAW
#: ORDER and nothing else — slot A's cells are drawn over slot B's. Which channel
#: fills which slot is `renderer_slots`'s decision, and a slot's colour is the
#: colour of the channel in it (`slot_style`), never the slot's.
RENDERER_SLOTS = ("A", "B")


def renderer_slots(
    config: Mapping[str, Any], expt_config: str | None = None
) -> dict[str, str]:
    """``{channel name (lower) → renderer slot}``, from `growth_channels`.

    The channels take the slots in `channel_display_order`, the order in which a legend
    lists their cell types, prototroph first. A slot is only a draw order, the same for
    any fluorophore, and says nothing about colour.

    Without *expt_config* the order falls back to the channel names. Phase on a
    co-culture is not a strain channel and has no slot; on a label-free experiment it is
    the strain channel and has one.

    The renderer draws two channels. A third strain channel has no slot and is skipped
    with a warning.

    Args:
        config: The experiment config, read through `growth_channels`.
        expt_config: The experiment type that gives the cell-type order (a preset name
            or an `ExperimentStyle`). `None`: channels go by name, GFP and mCherry last.
    """
    # The empty-movies run was a label-free experiment of 2026-09-15.
    names = [str(c) for c in growth_channels(config) if str(c).strip()]
    out: dict[str, str] = {}
    for i, ch in enumerate(channel_display_order(names, expt_config)):
        if i >= len(RENDERER_SLOTS):
            logger.warning(
                "the two-slot renderer has no slot for %r; it is skipped",
                ch,
            )
            continue
        out[ch.lower()] = RENDERER_SLOTS[i]
    return out


def slot_style(
    expt_config: str | None, slot_channels: Mapping[str, str]
) -> ExperimentStyle:
    """*expt_config* re-keyed by renderer slot: ``table[slot]`` is the label and
    colour of the CHANNEL in that slot (``slot_channels``: slot → channel).

    The renderer looks its colours up by slot (`_get_channel_metadata(style)[slot]`),
    so this is how a slot is coloured by the cell it holds — any fluorophore, any
    Culture word — rather than by a fixed fluorophore name. A
    channel the style does not describe takes `channel_style`'s colour (Phase:
    `PHASE_COLOUR`), else its `fluorophore_colour`. The name stays
    *expt_config*'s, so a record or comparison of it is unchanged.

    Args:
        expt_config: The experiment type (a preset name or an `ExperimentStyle`); `None`
            or empty gives the role-not-declared table, and the returned style keeps
            this name.
        slot_channels: Renderer slot (`"A"`, `"B"`) to the channel drawn in it, e.g. the
            inverse of `renderer_slots`.
    """
    meta = {k.lower(): v for k, v in _get_channel_metadata(expt_config).items()}
    labels, colours = channel_style(expt_config)
    table: dict[str, dict[str, str]] = {}
    for slot, channel in slot_channels.items():
        key = str(channel).lower()
        known = meta.get(key)
        table[slot] = (
            dict(known)
            if known
            else {
                "label": labels.get(key, str(channel)),
                "color": colours.get(key, fluorophore_colour(channel)),
            }
        )
    return ExperimentStyle(
        str(expt_config or ""), table, figure_colours=_figure_colours(expt_config)
    )


# ── a removed split's analysis outputs ───────────────────────────
#: The token of a split in an output root (`<analysis>/[<split>/]` or a file name).
SPLIT_ROOT_TOKEN = "[<split>/]"
_ROOT_PLACEHOLDER = re.compile(r"\[[^\]]*\]|<[^>]*>")


def _split_output_owner(path: Path, token: str) -> bool:
    """True when a file name carries ``token`` as its split suffix (``*_<token>.ext``)."""
    return path.stem.endswith(f"_{token}")


def kept_split_tokens(config: Any, section: str) -> frozenset[str] | None:
    """The tokens of the split folders whose outputs a reader takes.

    ``None`` when ``splits.split_ranges`` declares no split: every folder and the
    unsplit run's flat files are then read.

    Otherwise the tokens (`sanitize_split_label`) are the declared splits with a valid
    range (`_resolve_split_ranges`), plus the splits ``<section>.selected_splits``
    names. The root is never among them, even when the selection names it: with a split
    declared, the flat files are an earlier run's.

    Folders are judged by name against the config. The tracking tree is not read,
    because a study member may have none.

    This one rule serves the aggregate's table (`undeclared_split_rows`), its time
    course (`growth_time_files`) and the warehouse.

    Args:
        config: The experiment config (a mapping; anything else declares
            nothing).
        section: The config section whose ``selected_splits`` the stage that
            wrote the outputs follows (``growth_time_analysis``); a section the
            config lacks selects nothing.
    """
    from friendchip.io.splits import (
        ROOT_SPLIT_LABEL,
        ROOT_SPLIT_TOKEN,
        normalize_selected_splits,
        sanitize_split_label,
    )

    cfg = config if isinstance(config, Mapping) else {}
    declared = {
        t
        for t in (
            sanitize_split_label(n)
            for n, _s, _e in _resolve_split_ranges(cfg, refuse_collisions=False)
        )
        if t
    }
    if not declared:
        return None
    stage = cfg.get(section)
    selection = normalize_selected_splits(
        stage.get("selected_splits") if isinstance(stage, Mapping) else None
    )
    root = (ROOT_SPLIT_LABEL, ROOT_SPLIT_TOKEN)
    selected = {
        t for t in (sanitize_split_label(s) for s in selection if s not in root) if t
    }
    return frozenset(declared | selected)


def undeclared_split_rows(
    frame: Any, config: Any, section: str, column: str
) -> tuple[Any, list[str]]:
    """``(frame, left_out)``: a table holding every split in its body, less the
    rows of a split the config no longer declares, and those splits' labels.

    The folder rule (`kept_split_tokens` on ``section``) applied to the split
    column a body table carries (a growth table's ``split_label``, the partner
    effect's ``split``), so the aggregate's CSV and the warehouse leave out the
    same rows. A row with no split is not an undeclared split's and stays; with
    no split declared, or no such column, every row stays.

    Args:
        frame: The table (a pandas DataFrame), every split in its body.
        config: The experiment config (a mapping; ``{}`` declares nothing).
        section: The config section whose ``selected_splits`` the stage that
            wrote the table follows (``growth_analysis``).
        column: The column naming each row's split (``split_label``).
    """
    import pandas as pd

    from friendchip.io.splits import split_label_or_none

    kept = kept_split_tokens(config, section)
    if kept is None or column not in frame.columns:
        return frame, []
    tokens = frame[column].map(
        lambda s: None if pd.isna(s) else split_label_or_none(str(s))
    )
    drop = tokens.notna() & ~tokens.isin(kept)
    if not drop.any():
        return frame, []
    left_out = sorted({str(s) for s in frame.loc[drop, column]})
    return frame.loc[~drop].reset_index(drop=True), left_out


def _declared_split_tokens(config: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    """``(declared, kept)`` for the split-output clears.

    ``declared`` is the tokens of ``splits.split_ranges``; ``kept`` adds every
    split a section's ``selected_splits`` names (such a list is taken as it
    stands, so this run may just have written it). A selection naming the
    unsplit run keeps nothing: once splits are declared no stage runs on the
    root, and no reader takes its files. Read through
    `kept_split_tokens`, the rule the readers share, once per section. A collision between two declared names is refused, as every
    stage refuses it.
    """
    _resolve_split_ranges(config)  # raises on a collision, as the stages do
    tokens = kept_split_tokens(config, "")
    if tokens is None:
        return set(), _selected_split_tokens(config)
    declared = set(tokens)
    kept = set(declared)
    for name, section in config.items():
        if isinstance(section, Mapping):
            kept |= kept_split_tokens(config, str(name)) or frozenset()
    return declared, kept


def _selected_split_tokens(config: Mapping[str, Any]) -> set[str]:
    """The splits any section's ``selected_splits`` names: with none declared, a split
    a stage selects is one it may just have written."""
    from friendchip.io.splits import normalize_selected_splits, sanitize_split_label

    return {
        token
        for section in config.values()
        if isinstance(section, Mapping)
        for name in normalize_selected_splits(section.get("selected_splits"))
        if (token := sanitize_split_label(name))
    }


def splits_were_removed(config: Any) -> bool:
    """Whether *config* says the experiment has no splits, for a reader of its outputs.

    True for a config whose ``splits.split_ranges`` is an empty list; False when it
    lists any, an entry with an unusable range included, and when there is no such list
    to say (a member with no config). A split
    folder standing beside an unsplit run's own files is then an earlier run's.

    Args:
        config: The experiment config, or anything else for none.
    """
    return (
        isinstance(config, Mapping)
        and isinstance(config.get("splits"), Mapping)
        and config["splits"].get("split_ranges") == []
        and not _selected_split_tokens(config)
    )


def _removed_every_split(config: Mapping[str, Any], source: Path) -> bool:
    """With no split declared, whether the split outputs are an earlier run's.

    Only once the tree is tracked without splits (`io.splits.tracked_unsplit`): until
    then its split folders are the splits every stage reads."""
    from friendchip.io.splits import tracked_unsplit

    return _section(config, "splits").get("split_ranges") == [] and tracked_unsplit(
        _resolve_tracking_root(source),
        channels=growth_channels(config),
        excludes=CHANNEL_SPLIT_EXCLUDES,
    )


def _literal_suffix(glob: str) -> bool:
    """Whether ``glob`` ends in a literal extension (``x_*.csv``, not ``x*``)."""
    stem, dot, ext = glob.rpartition(".")
    return bool(stem and dot and ext) and not any(c in ext for c in "*?[]")


def _split_parent_dirs(src: Path, root: str) -> list[Path]:
    """The existing directories a ``[<split>/]`` root's parent names, one per
    scope directory under ``Growth_rates_analysis/`` (never a test tree)."""
    from friendchip.io.scopes import is_scope

    prefix = f"{ANALYSIS_DIR_NAME}/"
    if not root.startswith(prefix) or SPLIT_ROOT_TOKEN not in root:
        return []
    parent_pattern = root.split(SPLIT_ROOT_TOKEN, 1)[0]
    glob = _ROOT_PLACEHOLDER.sub("*", parent_pattern[len(prefix) :]).rstrip("/")
    analysis_root = src / ANALYSIS_DIR_NAME
    out = []
    for base in sorted(analysis_root.glob(glob) if glob else [analysis_root]):
        rel = base.relative_to(analysis_root).parts
        if base.is_dir() and rel and is_scope(rel[0]):
            out.append(base)
    return out


def clear_undeclared_split_outputs(
    config: Mapping[str, Any], output_roots: Sequence[str]
) -> list[Path]:
    """Remove the analysis outputs of splits that ``splits.split_ranges`` no longer
    declares.

    Each root is a
    stage's declared output root in a scope under ``Growth_rates_analysis/``:
    ``[<split>/]`` names split folders, and ``<split>`` in a file name names split
    files. A test tree under ``Verifications/`` is never reached.

    A folder goes only when all of this holds:

    * no declared split or ``selected_splits`` entry has its name; with none declared,
      every channel is tracked unsplit;
    * its name is a split token as `sanitize_split_label` spells it;
    * its top-level files are all the split's own (`*_<token>.<ext>`) or records
      (``_*``), with at least one of its own.

    A folder holding anything else is left whole and named in a warning. Tracking and
    lineage folders are never removed.

    A refused delete is warned about, never raised. Returns the paths removed.

    Args:
        config: The experiment config; reads ``splits.split_ranges`` and the
            source directory.
        output_roots: The stage's split-bearing output roots, relative to the
            source directory, as the stage registry spells them.
    """
    import shutil

    from friendchip.config.adapters import source_directory
    from friendchip.io.scopes import is_scope
    from friendchip.io.splits import VERIFICATIONS_DIR_NAME, sanitize_split_label

    ranges, declared = _declared_split_tokens(config)
    source = source_directory(config)
    if not source or (not ranges and not _removed_every_split(config, Path(source))):
        return []
    # A stage's own split list is taken as it stands, declared or not: a split it
    # names may be one this run just wrote (`<section>.selected_splits`), so
    # `declared` holds those too.
    src = Path(source)
    removed: list[Path] = []
    left: list[str] = []  # best-effort: a refused delete never fails the stage
    prefix = f"{ANALYSIS_DIR_NAME}/"

    def _stale_token(name: str) -> str | None:
        token = sanitize_split_label(name)
        if token != name or token in declared or name == VERIFICATIONS_DIR_NAME:
            return None
        return token

    for root in output_roots:
        if not root.startswith(prefix):
            continue
        if SPLIT_ROOT_TOKEN in root:
            parent_pattern, file_pattern = root.split(SPLIT_ROOT_TOKEN, 1)[0], None
        elif "<split>" in Path(root).name:
            parent_pattern, file_pattern = str(Path(root).parent) + "/", Path(root).name
        else:
            continue
        glob = _ROOT_PLACEHOLDER.sub("*", parent_pattern[len(prefix) :]).rstrip("/")
        analysis_root = src / ANALYSIS_DIR_NAME
        for base in sorted(analysis_root.glob(glob) if glob else [analysis_root]):
            rel = base.relative_to(analysis_root).parts
            if not base.is_dir() or not rel or not is_scope(rel[0]):
                continue
            if file_pattern is not None:
                head, _, tail = file_pattern.partition("<split>")
                for table in sorted(base.glob(f"{head}*{tail}")):
                    name = table.name[len(head) : len(table.name) - len(tail)]
                    if table.is_file() and _stale_token(name) is not None:
                        try:
                            table.unlink()
                        except OSError as exc:
                            left.append(f"{table} ({exc.strerror or exc})")
                        else:
                            removed.append(table)
                continue
            for folder in sorted(base.iterdir()):
                if not folder.is_dir() or folder.name.startswith((".", "_")):
                    continue
                token = _stale_token(folder.name)
                if token is None:
                    continue
                files = [p for p in folder.iterdir() if p.is_file()]
                own = [p for p in files if _split_output_owner(p, token)]
                foreign = [
                    p for p in files if p not in own and not p.name.startswith("_")
                ]
                if not own:
                    continue  # not a split's folder (an unsplit run's `distance/`)
                if foreign:
                    logger.warning(
                        "%s is the folder of split %r, which splits.split_ranges no "
                        "longer declares, but it holds %d file(s) FriendChip did not "
                        "write there (first: %s); left in place",
                        folder,
                        token,
                        len(foreign),
                        foreign[0].name,
                    )
                    continue
                try:
                    shutil.rmtree(folder)
                except OSError as exc:  # partly removed at most; said below
                    left.append(f"{folder} ({exc.strerror or exc})")
                else:
                    removed.append(folder)
    if left:
        logger.warning(
            "Could not remove %d output(s) of splits splits.split_ranges no longer "
            "declares (left in place): %s",
            len(left),
            "; ".join(left[:4]),
        )
    if removed:
        logger.info(
            "Removed the outputs of %d split folder(s)/table(s) of splits "
            "splits.split_ranges no longer declares: %s",
            len(removed),
            ", ".join(str(p.relative_to(src)) for p in removed[:6])
            + (" ..." if len(removed) > 6 else ""),
        )
    return removed


def _unsplit_record_outputs(base: Path) -> list[str] | None:
    """The file names ``base``'s ``_job.json`` lists, or ``None``.

    ``None`` when the record cannot be read, lists nothing or names anything
    but a file directly in ``base``: nothing is taken from it on a guess.
    """
    from friendchip.runners._helpers.resume import read_job_manifest

    record = read_job_manifest(base)
    listed = record.get("outputs") if record is not None else None
    if not isinstance(listed, list) or not listed:
        return None
    if not all(isinstance(n, str) and n and Path(n).name == n for n in listed):
        return None
    return listed


def _spent_unsplit_record(base: Path) -> Path | None:
    """``base``'s ``_job.json`` when every file it lists is gone, else ``None``.

    A record that cannot be read, lists nothing or names anything but a file
    directly in ``base`` is never spent: nothing is removed on a guess.
    """
    import os

    from friendchip.runners._helpers.resume import JOB_MANIFEST_NAME

    listed = _unsplit_record_outputs(base)
    if listed is None or any(os.path.lexists(base / n) for n in listed):
        return None
    return base / JOB_MANIFEST_NAME


#: One word of a factor slug, as `_slugify` spells it between underscores.
_SLUG_WORD = r"[a-z0-9]+"


def _glob_regex(glob: str) -> str:
    """``glob`` as a regex: ``*`` any run, ``?`` one character, the rest literal."""
    return "".join(
        ".*" if c == "*" else "." if c == "?" else re.escape(c) for c in glob
    )


def _axis_widened(
    globs: Sequence[str], scope_tail: str = ""
) -> list[tuple[re.Pattern[str], re.Pattern[str]]]:
    """Each glob carrying the axis token, as ``(one word, any slug)`` patterns.

    ``interaction_model_params_vs_cm.png`` gives
    ``interaction_model_params_vs_<slug>[<scope_tail>].png``: a figure an older
    run named after whatever factor it was grouped by, the bound one or one the
    sheet no longer carries (user 2026-11-26), with
    or without the scope token today's runs put after the slug
    (``_whole_chamber``). The first pattern takes a slug of one word
    (``antibiotic``); the second one of any number (``drug_dose``), which by
    name alone is also a copy of the figure with a tail (``…_vs_cm_old.png``),
    so the caller takes it only on the unsplit run's record.
    Narrower than `_stale_patterns`, whose ``*`` also stands for the split
    suffix in a split's own folder.
    """
    out: list[tuple[re.Pattern[str], re.Pattern[str]]] = []
    for glob in globs:
        stem, dot, ext = glob.rpartition(".")
        if not dot:
            continue
        # The axis token's slug marked by a NUL (never in a file name), as
        # `_widen_axis_token` finds it, so the glob around it stays literal.
        marked = re.sub(_AXIS_TOKEN + r"(?:\*|(?=_|$))", "\\1vs_\x00", stem)
        if marked == stem:
            continue
        pieces = [_glob_regex(p) for p in marked.split("\x00")]
        tail = re.escape(f".{ext}")
        one = (
            _SLUG_WORD.join(pieces)
            + (f"(?:{re.escape(scope_tail)})?" if scope_tail else "")
            + tail
        )
        anyslug = f"{_SLUG_WORD}(?:_{_SLUG_WORD})*".join(pieces) + tail
        out.append((re.compile(one), re.compile(anyslug)))
    return out


def clear_unsplit_root_outputs(
    config: Mapping[str, Any],
    output_root: str,
    globs: Sequence[str],
) -> list[Path]:
    """Remove the flat files an unsplit run left beside a stage's split folders.

    With splits declared, a run writes ``<analysis>/<split>/``, and flat files in
    ``<analysis>/`` are an earlier run's. For stages with
    ``StageDefinition.clears_unsplit_root``.

    The directory must sit in a scope under ``Growth_rates_analysis/`` and hold a
    declared or selected split's folder. A file directly in it goes when its name
    matches one of ``globs`` and carries no declared split's suffix. Records (``_*``)
    and hidden files stay. A glob also matches:

    * with the scope token before the extension;
    * with another factor's slug in place of the axis token, when that slug is one word
      or the run's record lists the file;
    * open-ended, only for extensions the stage declares.

    ``_job.json`` goes once no file it lists is on disk. A refused delete
    is warned about, never raised. Returns the paths removed.

    Args:
        config: The experiment config; reads ``splits.split_ranges``, every
            ``selected_splits`` and the source directory.
        output_root: The stage's output root as the registry spells it; one
            without ``[<split>/]`` clears nothing.
        globs: The stage's own declared output names (its runner's
            ``_OUTPUT_GLOBS``); empty clears nothing.
    """
    import fnmatch

    from friendchip.config.adapters import source_directory
    from friendchip.io.scopes import scope_file_suffix

    ranges, kept = _declared_split_tokens(config)
    source = source_directory(config)
    # A glob ending in a literal extension (`*.csv`) names its files; an
    # open-ended one (`*_combined*`) could name a file no stage writes, an
    # acquisition included, so it counts only for an extension the stage spells
    # literally on another of its globs.
    precise = [g for g in globs if _literal_suffix(g)]
    open_ended = [g for g in globs if not _literal_suffix(g)]
    declared_exts = {g.rpartition(".")[2] for g in precise}
    if not precise or not ranges or not source:
        return []

    def _declared(
        name: str,
        recorded: frozenset[str],
        axis_names: list[tuple[re.Pattern[str], re.Pattern[str]]],
        scoped: list[str],
    ) -> bool:
        if any(fnmatch.fnmatchcase(name, g) for g in (*precise, *scoped)):
            return True
        # A dose figure under another factor: by name a slug of one word; one
        # of several only when the unsplit run's own record lists it, since
        # `…_vs_cm_old.png` is a user's copy as readily.
        if any(
            one.fullmatch(name) or (name in recorded and anyslug.fullmatch(name))
            for one, anyslug in axis_names
        ):
            return True
        stem, dot, ext = name.rpartition(".")
        return bool(stem and dot and ext in declared_exts) and any(
            fnmatch.fnmatchcase(name, g) for g in open_ended
        )

    src = Path(source)
    removed: list[Path] = []
    left: list[str] = []
    for base in _split_parent_dirs(src, output_root):
        if not any((base / token).is_dir() for token in kept):
            continue  # no split written here: the flat files may be this run's
        recorded = frozenset(_unsplit_record_outputs(base) or ())
        scope = base.relative_to(src / ANALYSIS_DIR_NAME).parts[0]
        scope_tail = scope_file_suffix(scope)
        axis_names = _axis_widened(precise, scope_tail)
        # Each declared name with this directory's scope token before its
        # extension, the token only `io/scopes.py` spells.
        scoped = [
            f"{stem}{scope_tail}.{ext}"
            for stem, _dot, ext in (g.rpartition(".") for g in precise)
        ]
        for path in sorted(base.iterdir()):
            name = path.name
            if (
                name.startswith(("_", "."))
                or not path.is_file()
                or not _declared(name, recorded, axis_names, scoped)
                or any(_split_output_owner(path, token) for token in kept)
            ):
                continue
            try:
                path.unlink()
            except OSError as exc:
                left.append(f"{path} ({exc.strerror or exc})")
            else:
                removed.append(path)
        # The unsplit run's record goes with its files, once none it lists is
        # left: one still describing a file on disk stays.
        record = _spent_unsplit_record(base)
        if record is not None:
            try:
                record.unlink()
            except OSError as exc:
                left.append(f"{record} ({exc.strerror or exc})")
            else:
                removed.append(record)
    if left:
        logger.warning(
            "Could not remove %d file(s) the unsplit run left beside the split "
            "folders (left in place): %s",
            len(left),
            "; ".join(left[:4]),
        )
    if removed:
        logger.info(
            "Removed %d file(s) the unsplit run left beside the split folders: %s",
            len(removed),
            ", ".join(str(p.relative_to(src)) for p in removed[:6])
            + (" ..." if len(removed) > 6 else ""),
        )
    return removed
