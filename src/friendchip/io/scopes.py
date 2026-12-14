"""Analysis SCOPES: which cells a growth analysis describes.

A scope is the top level of ``Growth_rates_analysis/``:

* ``whole_chamber`` — every cell, no proximity selection. Every analysis lives here.
* ``interface_<R>um`` — the DEFAULT interface view: the auxotroph's
  cell-frames within R µm of the prototroph (``partner_fraction_<R>um`` ≥ the
  interface threshold, from the ``proximity`` stage's table) beside the
  prototroph over the WHOLE chamber, unselected — the prototroph is taken to be
  unaffected by the auxotroph. One per ``distances_microns`` entry; written only
  where the experiment declares a prototroph and an auxotroph.
* ``interface_both_<R>um`` — both strains' cell-frames within R µm of the
  other (what ``interface_<R>um`` meant in an older tree), written for every
  two-strain experiment, so it is the only interface view of a pair without
  a declared prototroph and auxotroph. A monoculture has no interface.

Only the analyses that mean something on a subset of cells have interface
scopes. Which channel an ``interface_<R>um`` scope leaves unselected is
recorded in ``growth_scopes.json`` (``interface_prototroph``) and read back
through ``unselected_channel`` — never re-resolved by a downstream stage.

Layout: ``Growth_rates_analysis/<scope>/<analysis>/<split>/<name>_<scope>_<split>.ext``,
except for each scope's growth table: the per-split ``growth_data_<split>.csv``
tables sit beside the combined ``growth_data.csv`` in the scope directory, not in
a ``<split>/`` directory. ``growth_data_csv`` locates the combined table, the one
every reader's rows come from; ``growth_data_split_csvs`` lists the per-split ones
(the warehouse reads their names for the split tokens). Scopes are
never pooled, like splits. Experiment-level tables (``factors.csv``/``.json``,
``cm_concentrations.csv``, the split provenance) describe the experiment, not a
scope, and stay at the ``Growth_rates_analysis/`` root.

This module is the only place a scope directory is spelled
(``GrowthDataIsReadThroughTheScopeDoorTests``), and ``growth_data_csv`` is the
only way to locate a scope's table. The doors answer the scoped layout only: a
tree analysed before it is re-analysed, never read from its root
copies (``APreScopeRootLayoutIsNeverReadTests``).
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

WHOLE_CHAMBER = "whole_chamber"
_INTERFACE_PREFIX = "interface_"
_BOTH_PREFIX = "interface_both_"
#: The scope families. ``FAMILY_INTERFACE`` is the default interface view
#: (auxotroph selected, prototroph whole chamber); ``FAMILY_INTERFACE_BOTH``
#: selects both strains.
FAMILY_WHOLE = "whole_chamber"
FAMILY_INTERFACE = "interface"
FAMILY_INTERFACE_BOTH = "interface_both"
_TOKEN = re.compile(r"(\d+(?:p\d+)?)um")
GROWTH_DATA_NAME = "growth_data.csv"
#: Per-split tables beside ``growth_data.csv`` (``growth_data_<split>.csv``).
GROWTH_DATA_SPLIT_GLOB = "growth_data_*.csv"


def distance_token(radius_um: float) -> str:
    """``5um``, ``7p5um`` — the token for a distance in µm, in a column or a path.

    Whole micrometres print without a decimal; anything finer keeps it with the
    point spelled ``p`` so the token is a safe path and column component. The
    ``proximity`` columns and the interface scope names share it.

    Args:
        radius_um: The distance in µm; must be finite and positive (else
            ``ValueError``). Rounded to 6 decimals, then spelled with ``:g``, so
            at most 6 significant digits (7.123456 gives ``7p12346um``).
    """
    value = float(radius_um)
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(f"distance must be a positive number of µm, got {radius_um!r}")
    text = f"{round(value, 6):g}".replace(".", "p")
    return f"{text}um"


def interface_scope(radius_um: float, *, both: bool = False) -> str:
    """The interface scope at ``radius_um``: ``interface_5um`` (the default view:
    auxotroph at the interface, prototroph whole chamber) or, with ``both``,
    ``interface_both_5um`` (both strains at the interface).

    Args:
        radius_um: The interface distance in µm, spelled by `distance_token`.
        both: ``True`` for the both-strains family (``interface_both_<R>um``),
            ``False`` (default) for the default view (``interface_<R>um``).
    """
    return f"{_BOTH_PREFIX if both else _INTERFACE_PREFIX}{distance_token(radius_um)}"


# The radius stage's fixed-distance bundles (``radius_analysis/distance/manual_<R>um/``)
# are not scopes, but their names are spelled from the same configured distances,
# and the radius stage, `friendchip status` and the webapp's save all need the
# rule without importing numpy, so it lives here.

#: What to do about distances that share a bundle name; said after
#: `radius_bundle_collision_note` by `friendchip status` and the webapp's save.
RADIUS_BUNDLE_COLLISION_FIX = (
    "Give each distance its own whole micron, or drop the duplicate."
)


def radius_bundle_name(radius_um: float) -> str:
    """``manual_15um``: a distance's radius bundle, named by its WHOLE micron.

    Unlike `distance_token`, the name rounds, so 15.08 µm names the same bundle
    as 15 µm (`radius_bundle_collisions`).

    Args:
        radius_um: The distance in µm; finite.
    """
    return f"manual_{int(round(float(radius_um)))}um"


def radius_bundle_collisions(distances_microns: object) -> dict[str, list[float]]:
    """Bundle names more than one configured distance rounds to.

    ``{name: [the distance that gets the bundle, the ones that get none]}``, in
    the order listed; the same distance listed twice is one distance. Empty when
    every distance names its own bundle. Read the way the radius stage resolves
    ``growth_radius_analysis.distances_microns``: a value that is not a list
    means the defaults, which never share a name, and an entry that is not a
    finite number above 0 is skipped. Never raises.

    Args:
        distances_microns: The configured distances (µm), as the config holds
            them (``None`` when the key is absent).
    """
    if not isinstance(distances_microns, (list, tuple)):
        return {}
    by_name: dict[str, list[float]] = {}
    for um in distances_microns:
        try:
            value = round(float(um), 6)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(value) or value <= 0.0:
            continue
        shared = by_name.setdefault(radius_bundle_name(value), [])
        if value not in shared:
            shared.append(value)
    return {name: shared for name, shared in by_name.items() if len(shared) > 1}


def radius_bundle_collision_note(collisions: Mapping[str, Sequence[float]]) -> str:
    """The one wording for `radius_bundle_collisions`' result; ``""`` for none.

    The radius stage logs it and puts it in its message; `friendchip status` and
    the webapp's save add `RADIUS_BUNDLE_COLLISION_FIX` after it.

    Args:
        collisions: `radius_bundle_collisions`' result.
    """
    if not collisions:
        return ""
    return (
        "growth_radius_analysis.distances_microns: "
        + "; ".join(
            f"{' and '.join(f'{um:g}' for um in shared)} µm all round to "
            f"{name}, so the bundle is measured at {shared[0]:g} µm and "
            f"{', '.join(f'{um:g}' for um in shared[1:])} µm gets none"
            for name, shared in collisions.items()
        )
        + ". The interface scopes and the partner_effect tables are unaffected."
    )


class ScopeName(NamedTuple):
    """A parsed scope name: its family and, for an interface scope, the distance."""

    family: str
    distance_um: float | None


def parse_scope(name: str) -> ScopeName | None:
    """The ONE reading of a scope name; every predicate below derives from it.

    ``None`` for anything that is not a scope. A stage that treats the two
    interface families differently branches on ``family`` — never on a prefix,
    since ``interface_both_5um`` also starts with ``interface_``.

    Args:
        name: A candidate scope name, e.g. a ``Growth_rates_analysis/`` child's
            name; read through ``str()``.
    """
    name = str(name)
    if name == WHOLE_CHAMBER:
        return ScopeName(FAMILY_WHOLE, None)
    for prefix, family in ((_BOTH_PREFIX, FAMILY_INTERFACE_BOTH),
                           (_INTERFACE_PREFIX, FAMILY_INTERFACE)):
        if name.startswith(prefix):
            m = _TOKEN.fullmatch(name.removeprefix(prefix))
            if m is None:
                return None
            return ScopeName(family, float(m.group(1).replace("p", ".")))
    return None


def is_scope(name: str) -> bool:
    """Does a ``Growth_rates_analysis/`` child name a scope directory?

    Args:
        name: The directory (or candidate scope) name, as for `parse_scope`.
    """
    return parse_scope(name) is not None


def is_interface_scope(scope: str) -> bool:
    """Either interface family (``interface_<R>um`` or ``interface_both_<R>um``).

    Args:
        scope: A scope name; ``whole_chamber`` and non-scopes give ``False``.
    """
    parsed = parse_scope(scope)
    return parsed is not None and parsed.family != FAMILY_WHOLE


def selects_both_channels(scope: str) -> bool:
    """Does the scope select BOTH strains' cell-frames (``interface_both_<R>um``)?

    Args:
        scope: A scope name; any other family or a non-scope gives ``False``.
    """
    parsed = parse_scope(scope)
    return parsed is not None and parsed.family == FAMILY_INTERFACE_BOTH


def scope_output_dir(analysis_dir: Path, scope: str) -> Path:
    """``<analysis_dir>/<scope>/`` — where a scope's analyses write.

    Args:
        analysis_dir: The experiment's ``Growth_rates_analysis/`` directory (or a
            test run's verification root beneath it).
        scope: A scope name; anything `is_scope` rejects raises ``ValueError``.
    """
    if not is_scope(scope):
        raise ValueError(f"not an analysis scope: {scope!r}")
    return Path(analysis_dir) / scope


def scope_file_suffix(scope: str) -> str:
    """``_<scope>`` — the filename token, placed before the split token.

    Args:
        scope: A scope name; anything `is_scope` rejects raises ``ValueError``.
    """
    if not is_scope(scope):
        raise ValueError(f"not an analysis scope: {scope!r}")
    return f"_{scope}"


def growth_data_csv(analysis_dir: Path, scope: str = WHOLE_CHAMBER) -> Path:
    """The ``growth_data.csv`` of ``scope`` under ``analysis_dir``.

    ``analysis_dir`` is ``Growth_rates_analysis/`` (or a test run's verification
    root beneath it). Always the scoped path, present or not, so a "not found"
    names where the table belongs. A root ``growth_data.csv`` (a tree analysed
    before the scope layout) is never read: it was a fallback until the corpus
    rerun, then only a hazard — a missing scoped table read a stale root copy.

    Args:
        analysis_dir: The ``Growth_rates_analysis/`` directory, as above.
        scope: The scope whose table is wanted; default ``whole_chamber``.
    """
    return scope_output_dir(analysis_dir, scope) / GROWTH_DATA_NAME


def growth_data_split_csvs(analysis_dir: Path, scope: str = WHOLE_CHAMBER) -> list[Path]:
    """The per-split ``growth_data_<split>.csv`` beside the scope's table.

    Args:
        analysis_dir: The experiment's ``Growth_rates_analysis/`` directory (or a
            test run's verification root beneath it).
        scope: The scope directory searched; default ``whole_chamber``. The list
            is sorted and empty when none exist.
    """
    return sorted(growth_data_csv(analysis_dir, scope).parent.glob(GROWTH_DATA_SPLIT_GLOB))


def table_home(csv_path: Path) -> Path:
    """The analysis root a growth table belongs to, whichever layout it is in.

    ``…/Growth_rates_analysis/whole_chamber/growth_data.csv`` answers
    ``…/Growth_rates_analysis`` — where the experiment-level tables live. A table
    outside any scope directory answers its own directory.

    Args:
        csv_path: The path of a growth table (any name); only its parent
            directories are inspected, the file need not exist.
    """
    parent = Path(csv_path).parent
    return parent.parent if is_scope(parent.name) else parent


def table_scope(csv_path: Path) -> str | None:
    """The scope a growth table's directory names, or ``None`` outside one.

    ``…/Growth_rates_analysis/interface_10um/growth_data.csv`` answers
    ``interface_10um``. An experiment's own scope table carries no ``scope``
    column, so its directory is the only place its scope is stated.

    Args:
        csv_path: The path of a growth table (any name); only its parent
            directory's name is read, the file need not exist.
    """
    name = Path(csv_path).parent.name
    return name if is_scope(name) else None


#: Written by ``growth_analysis`` at the analysis root: which scopes it wrote.
SCOPE_RECORD_NAME = "growth_scopes.json"


#: ``growth_scopes.json`` key: the channel an ``interface_<R>um`` scope leaves
#: unselected (the prototroph), or null when no ``interface_<R>um`` was written.
INTERFACE_PROTOTROPH_KEY = "interface_prototroph"

#: ``growth_scopes.json`` key: ``{position: channel | null}`` — each position's
#: prototroph for ``interface_<R>um`` from its own sample-sheet row; null = the
#: position has no prototroph/auxotroph pair and no default-scope rows.
#: Absent in a record written before it: every position then
#: takes ``interface_prototroph``.
INTERFACE_PROTOTROPH_BY_POSITION_KEY = "interface_prototroph_by_position"

#: ``growth_scopes.json`` key: the position numbers ``--positions`` narrowed the
#: run to; absent after a run over every position the config selects. The scope
#: tables then hold those positions alone.
POSITIONS_NARROWED_TO_KEY = "positions_narrowed_to"

#: What :func:`unselected_channel` answers for a position the default interface
#: scope does not cover: the caller writes no rows for it there.
NOT_IN_SCOPE = "<position not in scope>"


def interface_distance(scope: str) -> float:
    """The distance (µm) an interface scope of either family selects at —
    ``distance_token`` read back (``7p5um`` → 7.5).

    Args:
        scope: An ``interface_<R>um`` or ``interface_both_<R>um`` name; anything
            else raises ``ValueError``.
    """
    parsed = parse_scope(scope)
    if parsed is None or parsed.distance_um is None:
        raise ValueError(f"not an interface scope: {scope!r}")
    return parsed.distance_um


def _scope_record(analysis_dir: Path) -> dict:
    import json

    path = Path(analysis_dir) / SCOPE_RECORD_NAME
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def unselected_channel(
    analysis_dir: Path, scope: str, position: int | None = None
) -> str | None:
    """The channel ``scope`` keeps over the whole chamber, from the run record.

    The prototroph for an ``interface_<R>um`` scope; ``None`` for
    ``interface_both_<R>um`` and the whole chamber, where no channel is treated
    differently. A downstream stage asks here instead of re-resolving roles, so it
    selects exactly the cells ``growth_analysis`` did ([INV-21]).

    With ``position``: THAT position's prototroph, or
    :data:`NOT_IN_SCOPE` when the position has no pair. Without it: the channel
    every paired position shares, raising when they differ — a caller that keeps
    one channel for the whole run cannot be right on a mixed plate.

    Args:
        analysis_dir: The ``Growth_rates_analysis/`` directory holding
            ``growth_scopes.json``. For an ``interface_<R>um`` scope a missing or
            unreadable record names no prototroph, so it raises ``ValueError``.
        scope: The scope asked about; only the ``interface_<R>um`` family has an
            unselected channel.
        position: A position number (``3`` for ``Pos03``); ``None`` asks for the
            channel shared by every paired position. A position missing from the
            per-position map gives `NOT_IN_SCOPE`; on a record without that map the
            position is ignored and the shared channel is returned.
    """
    parsed = parse_scope(scope)
    if parsed is None or parsed.family != FAMILY_INTERFACE:
        return None
    record = _scope_record(analysis_dir)
    by_position = record.get(INTERFACE_PROTOTROPH_BY_POSITION_KEY)
    if position is not None and isinstance(by_position, dict):
        value = by_position.get(str(int(position)))
        return str(value) if value else NOT_IN_SCOPE
    value = record.get(INTERFACE_PROTOTROPH_KEY)
    if not value:
        if isinstance(by_position, dict) and any(by_position.values()):
            raise ValueError(
                f"{SCOPE_RECORD_NAME} under {analysis_dir}: the positions keep "
                f"different channels whole in {scope!r}; ask per position"
            )
        raise ValueError(
            f"{SCOPE_RECORD_NAME} under {analysis_dir} names no "
            f"{INTERFACE_PROTOTROPH_KEY} for {scope!r}; re-run growth_analysis"
        )
    return str(value)


def unselected_by_position(
    analysis_dir: Path, scope: str
) -> str | dict[int, str] | None:
    """The whole run's answer for a position-parallel stage: None (not a default
    interface scope), ``{position: channel or NOT_IN_SCOPE}`` from the record's
    per-position map, or — for a record written before that map — the one shared
    channel. Resolve per position with
    :func:`resolve_unselected`.

    Args:
        analysis_dir: The ``Growth_rates_analysis/`` directory holding
            ``growth_scopes.json``. For an ``interface_<R>um`` scope a record
            without the per-position map falls back to `unselected_channel`, so a
            missing or unreadable record raises ``ValueError``.
        scope: The scope asked about; only the ``interface_<R>um`` family gives
            an answer other than ``None``.
    """
    parsed = parse_scope(scope)
    if parsed is None or parsed.family != FAMILY_INTERFACE:
        return None
    by_position = _scope_record(analysis_dir).get(INTERFACE_PROTOTROPH_BY_POSITION_KEY)
    if isinstance(by_position, dict):
        return {int(k): (str(v) if v else NOT_IN_SCOPE) for k, v in by_position.items()}
    return unselected_channel(analysis_dir, scope)


def resolve_unselected(
    value: str | Mapping[int, str] | None, position: int
) -> str | None:
    """One position's channel from :func:`unselected_by_position`'s answer.

    Args:
        value: That answer: ``None``, one shared channel name, or
            ``{position: channel}``; a position missing from the map is
            `NOT_IN_SCOPE`.
        position: The position number to resolve.
    """
    if isinstance(value, Mapping):
        return value.get(int(position), NOT_IN_SCOPE)
    return value


def positions_not_recorded(
    analysis_dir: Path, positions: Iterable[int]
) -> list[int]:
    """The positions ``growth_scopes.json`` does not know, sorted.

    Such a position is left out of every ``interface_<R>um`` scope, like one
    recorded without a prototroph/auxotroph pair, but for another reason:
    ``growth_analysis`` never looked at it (it was selected since, or that run was
    narrowed by a version that recorded only the positions it ran). Empty when no
    ``interface_<R>um`` scope was written, and for a record without the
    per-position map, whose one channel stands for every position.

    Args:
        analysis_dir: The ``Growth_rates_analysis/`` directory holding
            ``growth_scopes.json``; a missing or unreadable record reads as empty.
        positions: The position numbers the caller reads.
    """
    by_position = _scope_record(analysis_dir).get(INTERFACE_PROTOTROPH_BY_POSITION_KEY)
    if not isinstance(by_position, dict):
        return []
    families = {p.family for s in scopes_available(analysis_dir) if (p := parse_scope(s))}
    if FAMILY_INTERFACE not in families:
        return []
    return sorted({int(p) for p in positions if str(int(p)) not in by_position})


def scopes_a_narrowed_run_left_out(analysis_dir: Path) -> tuple[list[int], list[str]]:
    """``(positions, scopes)`` of a last ``growth_analysis`` run ``--positions``
    narrowed: what it ran over, and the scopes the experiment has that it wrote no
    rows for. Both empty after a run over every selected position.

    Args:
        analysis_dir: The ``Growth_rates_analysis/`` directory holding
            ``growth_scopes.json``; a missing or unreadable record reads as empty.
    """
    record = _scope_record(analysis_dir)
    positions = record.get(POSITIONS_NARROWED_TO_KEY) or []
    if not positions:
        return [], []
    written = set(scopes_available(analysis_dir))
    wanted = [str(s) for s in record.get("scopes_wanted") or [] if is_scope(str(s))]
    return [int(p) for p in positions], [s for s in wanted if s not in written]


def unselected_channel_record(
    analysis_dir: Path, scope: str, positions: Iterable[int] = ()
) -> str | dict | None:
    """What a resume record states about ``scope``'s unselected channel: the
    shared channel as a string, the form an older record holds, so an unchanged
    experiment's records stay current, when EVERY position keeps it, else the
    per-position map. A position without a pair makes it a map too: it changes
    which rows the scope holds, so a record that kept the string would certify
    tables that still carry that position. So does one of ``positions`` the record
    does not know: the scope's tables lack it until the record names it.

    Args:
        analysis_dir: The ``Growth_rates_analysis/`` directory holding
            ``growth_scopes.json``. For an ``interface_<R>um`` scope a missing or
            unreadable record (or one with neither the per-position map nor the
            shared channel) raises ``ValueError``.
        scope: The scope asked about; any family other than ``interface_<R>um``
            gives ``None``.
        positions: The position numbers the caller's tables are built from.
    """
    parsed = parse_scope(scope)
    if parsed is None or parsed.family != FAMILY_INTERFACE:
        return None
    by_position = _scope_record(analysis_dir).get(INTERFACE_PROTOTROPH_BY_POSITION_KEY)
    if isinstance(by_position, dict) and by_position:
        values = set(by_position.values())
        unknown = any(str(int(p)) not in by_position for p in positions)
        if len(values) == 1 and None not in values and not unknown:
            return str(next(iter(values)))
        return dict(sorted(by_position.items()))
    return unselected_channel(analysis_dir, scope)


def scopes_available(analysis_dir: Path) -> list[str]:
    """The scopes ``growth_analysis`` wrote under ``analysis_dir``, whole chamber first.

    Read from its run record, never from config: an interface scope is absent
    legitimately (a monoculture, no proximity table), and a downstream stage must
    not invent an empty one. No readable record (a pre-scope run) is
    ``[whole_chamber]``.

    Args:
        analysis_dir: The ``Growth_rates_analysis/`` directory holding
            ``growth_scopes.json``; a missing or unreadable record reads as empty.
    """
    try:
        record = _scope_record(analysis_dir)
        written = [str(s) for s in record.get("scopes_written") or [] if is_scope(str(s))]
    except (TypeError, AttributeError):
        written = []
    rest = [s for s in written if s != WHOLE_CHAMBER]
    return [WHOLE_CHAMBER, *rest]



def analysis_output_dir(analysis_dir: Path, scope: str, name: str) -> Path:
    """``<analysis_dir>/<scope>/<name>/`` — where a scoped analysis writes
    (``significance``, ``growth_model``, ``plots``…). The writer half of the pair
    ``find_analysis_dir`` reads through.

    Args:
        analysis_dir: The experiment's ``Growth_rates_analysis/`` directory (or a
            test run's verification root beneath it).
        scope: A scope name; anything `is_scope` rejects raises ``ValueError``.
        name: The analysis directory's name, e.g. ``"significance"``.
    """
    return scope_output_dir(analysis_dir, scope) / name


def find_analysis_dir(analysis_dir: Path, name: str, scope: str = WHOLE_CHAMBER) -> Path:
    """The ``<name>/`` analysis directory of ``scope`` — the reader half.

    The scoped path, present or not; a root ``<analysis_dir>/<name>/`` (a
    pre-scope tree) is never read.

    Args:
        analysis_dir: The experiment's ``Growth_rates_analysis/`` directory (or a
            test run's verification root beneath it).
        name: The analysis directory's name, e.g. ``"growth_model"``.
        scope: The scope it belongs to; default ``whole_chamber``.
    """
    return analysis_output_dir(analysis_dir, scope, name)


def scoped_glob(
    analysis_dir: Path, pattern: str, scope: str = WHOLE_CHAMBER
) -> tuple[Path, list[Path]]:
    """``(base, matches)`` of a glob anchored at an analysis directory's name
    (``significance/**/*.csv``), read through the scope.

    Matches under ``<analysis_dir>/<scope>/`` only; ``base`` is that directory,
    so a caller reading tags off the relative path sees the same components for
    every scope. A pre-scope root copy is never read: it once resurrected a
    retired table.

    Args:
        analysis_dir: The experiment's ``Growth_rates_analysis/`` directory (or a
            test run's verification root beneath it).
        pattern: A ``Path.glob`` pattern relative to the scope directory, e.g.
            ``"significance/**/*.csv"``.
        scope: The scope searched; default ``whole_chamber``.
    """
    base = scope_output_dir(analysis_dir, scope)
    return base, sorted(base.glob(pattern))


#: The experiment's QC verdict, written by ``data_quality`` (whole chamber only).
DATA_QUALITY_VERDICT_NAME = "data_quality_verdict.json"


def data_quality_verdict(analysis_dir: Path) -> Path:
    """The ``data_quality_verdict.json`` an experiment's readers trust.

    ``whole_chamber/data_quality/``. The one door for every reader:
    ``experiments.dq_trustworthy`` filters every warehouse view, so a reader
    left on the old path silently admits an experiment the QC has refused.

    Args:
        analysis_dir: The experiment's ``Growth_rates_analysis/`` directory (or a
            test run's verification root beneath it).
            The file need not exist.
    """
    return find_analysis_dir(analysis_dir, "data_quality") / DATA_QUALITY_VERDICT_NAME


#: The column a cross-experiment table (``unified_growth_data.csv``) names a
#: row's scope in. Absent from a table aggregated before the scope layout, whose
#: rows are all the whole chamber's.
SCOPE_COLUMN = "scope"


def frames_by_scope(df):  # a pandas frame, kept import-free
    """``[(scope, rows)]`` of a combined table, whole chamber first — the one way a
    cross-experiment reader splits a table it must never pool across scopes.

    A table without the column (an aggregate from before the scope layout) is
    one whole-chamber frame.

    Args:
        df: A pandas DataFrame, typically the cross-experiment aggregate, with a
            ``scope`` column. Rows whose scope is missing are in no frame.
    """
    if SCOPE_COLUMN not in getattr(df, "columns", ()):
        return [(WHOLE_CHAMBER, df)]
    values = [str(v) for v in df[SCOPE_COLUMN].dropna().unique()]
    order = sorted(values, key=lambda s: (s != WHOLE_CHAMBER, s))
    return [(s, df[df[SCOPE_COLUMN].astype(str) == s]) for s in order]
