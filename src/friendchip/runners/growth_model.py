"""Dose-response fit of growth rates (the Greulich model), with its figures.

Builds on the ideas of the Image Analysis Applet (A. Vaidyanathan): the Greulich et al.
(2015) fit of growth normalised to the drug-free mean. Written for FriendChip from a
behaviour specification; see THIRD_PARTY_NOTICES.

Reads ``unified_growth_data.csv`` (``friendchip aggregate``), or one experiment's
``growth_data.csv`` with its dose column or ``cm_concentrations.csv``.

Writes to ``[<scope>/]growth_model/[<split>/]`` under the experiment's analysis root,
the study or ``--output-dir``. Every name is
``<descriptor>_<trajectory>[_<scope>][_<split>].ext`` (``decorate_output_name``), with
``positive_only`` or ``all_windows`` as the trajectory. The descriptors:

* ``greulich_model_fit``, ``greulich_model_results``: the fit and its table. The table
  of the second fit, on the biomass-weighted rate, adds ``_biomass_weighted``;
* ``mic_per_channel``, only when a channel has a MIC;
* ``normalized_growth_rates``;
* with more than one acquisition (date and microscope): ``greulich_growth_rates``,
  ``greulich_growth_rates_bw``, ``multi_growth_rates``,
  ``multi_normalized_growth_rates``, ``multi_growth_rates_bw``.

``run()`` is the registry stage. ``run_from_paths()`` is the ``growth-model`` command,
which also fits a study.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import re
import textwrap
from collections.abc import Callable, Collection, Iterable, Mapping
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

from friendchip.config.adapters import source_directory
from friendchip.io.scopes import (
    SCOPE_COLUMN,
    WHOLE_CHAMBER,
    analysis_output_dir,
    frames_by_scope,
    growth_data_csv,
    is_interface_scope,
    is_scope,
    scope_file_suffix,
    scopes_available,
    selects_both_channels,
    table_home,
    table_scope,
)
from friendchip.io.splits import (
    ROOT_SPLIT_TOKEN,
    VERIFICATIONS_DIR_NAME,
    refuse_pooled_splits,
    require_path_component,
    require_within,
    sanitize_split_label,
    split_file_suffix,
    split_output_dir,
)
from friendchip.runners._helpers import (
    ANALYSIS_DIR_NAME,
    AXIS_FACTOR_COLUMN,
    BIOMASS_WEIGHTED_METRICS,
    CELL_NUMBER_COLUMNS,
    CELL_TYPE_COLOUR_COLUMN,
    CELL_TYPE_COLUMN,
    DOSE_FACTOR_COLUMN,
    DOSE_LEVEL_COLUMN,
    JOB_MANIFEST_NAME,
    LEGACY_LEVEL_COLUMNS,
    LEGEND_WRAP_CHARS,
    LEVEL_COLUMN,
    PLOT_DPI,
    PLOTS_DIR_NAME,
    SENSITIVITY_MIN_CELLS,
    DeclaredExclusionError,
    GroupAxis,
    PartialLevelCoverage,
    ProgressCallback,
    ReplicateGate,
    ScopedTableInAnalysisRoot,
    TableOlderThanItsLineage,
    UnscopedTableInAnalysisRoot,
    _apply_plot_style,
    _check_monotonic,
    _emit,
    _ensure_mpl_agg,
    _get_channel_metadata,
    _is_fluor_channel,
    _resolve_split_ranges,
    _save_figure_atomic,
    _section,
    active_exclusions,
    active_footnote,
    active_scope,
    axis_from_factor_name,
    axis_label,
    axis_title_suffix,
    build_group_map,
    cell_type_of,
    channel_colour,
    channel_display_order,
    channel_style,
    declared_positions,
    display_position_list,
    dose_axis,
    dose_splits,
    dose_unit,
    drop_sparse_channels,
    drop_untrustworthy_acquisitions,
    experiment_cell_groups,
    find_level_column,
    fingerprint_inputs,
    fit_usability,
    group_axis,
    has_cell_identity,
    has_positive_baseline,
    inputs_fingerprint_matches,
    left_out_items,
    legend_beside_panels,
    level_coverage,
    level_group_label,
    levels_are_dose,
    load_factors,
    log_declared_exclusions,
    manifest_contradicts_disk,
    member_cell_identity,
    member_config,
    min_cells_per_frame,
    name_with_metric,
    note_coupling_by_split,
    note_sparse_by_split,
    plot_growth_rate_boxplot,
    pooled_table_refusal,
    position_numbers,
    read_csv_keeping_text,
    replicate_gate,
    replicate_gate_record,
    report_positions_without_data,
    resolve_expt_config,
    resolve_growth_metrics,
    resolve_pooled_axis,
    resolve_pooled_dose,
    save_csv_atomic,
    save_json_atomic,
    scoped_analysis_root,
    sensitivity_gate,
    study_replicate_gate,
    study_type_colours,
    table_position_selection,
    unscoped_analysis_root,
    wrap_footnote,
    wrap_labels,
    write_job_manifest,
)
from friendchip.runners._helpers import (
    FIT_STATUS_OK as _FIT_STATUS_OK,
)
from friendchip.runners._helpers import (
    FIT_STATUS_UNCONSTRAINED as _FIT_STATUS_UNCONSTRAINED,
)
from friendchip.stages.base import StageResult
from friendchip.study import record_analysis, study_path, table_fingerprint

logger = logging.getLogger("friendchip.growth_model")

OUTPUT_DIR_NAME = "growth_model"

#: back-compat: the record an earlier version of this runner wrote beside its
#: normalised figures in the shared ``<scope>/plots/[<split>/]``.
#: The figures and their record now live in ``growth_model/[<split>/]`` (one
#: ``_job.json``); kept only so a run clears what an earlier one left in ``plots/``.
GROWTH_MODEL_PLOTS_MANIFEST = "_growth_model_job.json"
#: back-compat: the summary family's names in that legacy location.
_LEGACY_PLOTS_GLOBS: tuple[str, ...] = (
    "normalized_growth_rates_*.png",
    "multi_*.png",
    GROWTH_MODEL_PLOTS_MANIFEST,
)
#: The growth-rate summary family, which shares ``growth_model/[<split>/]`` with
#: the fit: a split the dose does not reach holds these alone.
_SUMMARY_FAMILY_GLOBS: tuple[str, ...] = (
    "normalized_growth_rates_*.png",
    "multi_*.png",
)
#: The across-replicate counterparts of that family, drawn only on more than one
#: replicate. One list for the writer and its clear, so the two cannot drift.
_MULTI_SUMMARY_NAMES: tuple[str, ...] = (
    "multi_growth_rates.png",
    "multi_normalized_growth_rates.png",
    "multi_growth_rates_bw.png",
)
#: Every summary name one `_summary_plots` call may draw, undecorated.
_SUMMARY_NAMES: tuple[str, ...] = ("normalized_growth_rates.png", *_MULTI_SUMMARY_NAMES)
#: Every name `_fit_and_plot` may write, undecorated; the biomass-weighted
#: table is `greulich_model_results.csv` under the weighted metric's token.
_FIT_NAMES: tuple[str, ...] = (
    "greulich_model_fit.png",
    "mic_per_channel.png",
    "greulich_model_results.csv",
    "greulich_growth_rates.png",
    "greulich_growth_rates_bw.png",
)

#: The INTERNAL working name for the dose column. It is the aggregate's
#: long-standing spelling and ~20 references downstream use it; the input is
#: renamed to it once at the entry point whatever the bound factor is called,
#: so the name never leaves this module (nothing emitted carries a dose column).
CM_COLUMN = "chloramphenicol_concentration"
UNIFIED_CSV_NAME = "unified_growth_data.csv"

# ---------------------------------------------------------------------------
# Style helpers
# ---------------------------------------------------------------------------

# Presentation-only styling (marker / linestyle / x-offset) — not duplicated
# elsewhere. Channel labels and colours come from the shared door
# (`channel_style`). Keyed by the CELL TYPE the channel's label names, so a
# prototroph keeps its marker whichever fluorophore carries it; a
# channel with no declared role keeps the fluorophore's (the table's fallback).
_ROLE_PLOT_STYLE: dict[str, tuple[str, str, float]] = {
    "prototroph": ("o", "-", -0.05),
    "auxotroph": ("s", "--", 0.05),
    "auxotroph 1": ("s", "--", 0.05),
    "auxotroph 2": ("^", ":", -0.05),
}
_CHANNEL_PLOT_STYLE: dict[str, tuple[str, str, float]] = {
    "gfp": ("o", "-", -0.05),
    "mcherry": ("s", "--", 0.05),
    "phase": ("D", "-.", 0.0),
}


def _style(expt_config: str | None) -> dict[str, dict]:
    """Per-channel plot style: labels/colours from the one door
    (``channel_style``) + this runner's markers. Keyed as tables spell the
    channels (``GFP``, ``mCherry``, ``Phase``) and lower-case ``phase``: the old
    table had only ``phase``, so a ``Phase`` row fell to grey and its raw name.
    Every channel the style names is keyed too, as its table spells it: a
    channel called ``Green`` fell to grey under its raw name."""
    labels, colours = channel_style(expt_config)
    names = tuple(
        dict.fromkeys(
            (*_get_channel_metadata(expt_config), "GFP", "mCherry", "Phase", "phase")
        )
    )

    def _look(name: str) -> tuple[str, str, float]:
        # A mixed plate's group is labelled "<cell type> (<channel>)": its look
        # is the cell type's, as on every other plate.
        role = re.sub(r"\s*\([^()]*\)$", "", str(labels.get(name.lower(), "")))
        return _ROLE_PLOT_STYLE.get(role.lower()) or _CHANNEL_PLOT_STYLE.get(
            name.lower(), ("o", "-", 0.0)
        )

    # A mixed plate's (channel, cell type) groups, keyed as its
    # tables spell them (``GFP-Auxotroph``): every figure looks a group up by
    # its table's key, and a lower-cased key alone left the legend, the
    # parameter boxes and the second panel saying the raw key.
    groups = tuple(str(g) for g in (getattr(expt_config, "groups", None) or {}))
    names = tuple(dict.fromkeys((*names, *groups)))
    # Every other name the style answers for, as it keys it (lower-cased),
    # looked up case-blind by `_series_look`.
    names = (*names, *(k for k in labels if k not in {n.lower() for n in names}))
    return {
        "label": {n: labels[n.lower()] for n in names if n.lower() in labels},
        "colour": {n: colours[n.lower()] for n in names if n.lower() in colours},
        "marker": {n: _look(n)[0] for n in names},
        "ls": {n: _look(n)[1] for n in names},
        "off": {n: _look(n)[2] for n in names},
    }


def _group_by_cell_type(df: Any) -> Any:
    """A STUDY's rows grouped by cell type, not channel (user,
    2026-10-25): a swapped member's mCherry prototroph is fitted with the other
    members' GFP prototrophs.

    This runner's group column is ``channel`` throughout (the fit, the summary
    figures, the tables), so the study's rows are relabelled at this one door:
    ``channel`` becomes the cell type (`cell_type_of`), the fluorophore moves
    to ``fluor_channel``, and the type's colour rides in
    `CELL_TYPE_COLOUR_COLUMN` (which is also how the figure style and the table
    writers know the group is a cell type: `_by_cell_type`). A frame without
    cell identity (an experiment's growth table, a pre-identity aggregate) is
    returned unchanged, so experiment outputs are byte-identical.
    """
    if not has_cell_identity(df) or "channel" not in df.columns:
        return df
    out = df.copy()
    out["fluor_channel"] = out["channel"]
    out["channel"] = cell_type_of(df)
    out[CELL_TYPE_COLOUR_COLUMN] = (
        df["identity_colour"].fillna("").astype(str)
        if "identity_colour" in df.columns
        else ""
    )
    return out


def _cell_type_kept_whole(df: Any, scope: str) -> str | None:
    """The cell type every row of a study's ``interface_<R>um`` table says the
    scope keeps over the whole chamber, as the figures' legends name it, or
    None (the scope line then says "partner").

    A study has no scope record to ask, as one experiment's figures do, but
    growth_analysis keeps the prototroph whole, so it is the cell type of the
    rows declared prototroph, whichever channel carries it in a member. None
    when nothing says (an aggregate without the identity columns, or any strain
    row its member's record does not bind, whose kept channel is unknown) and
    when the members name different types.

    Args:
        df: The scope's rows of the study's table, before any gate.
        scope: The scope's name.
    """
    if not is_interface_scope(scope) or selects_both_channels(scope):
        return None
    if not {"channel", "identity_role", "identity_label"} <= set(df.columns):
        return None
    strains = df[df["channel"].astype(str).map(_is_fluor_channel)]
    named = strains["identity_label"].fillna("").astype(str).str.strip()
    if not len(strains) or named.eq("").any():
        return None
    role = strains["identity_role"].fillna("").astype(str).str.strip().str.lower()
    kept = set(cell_type_of(strains)[role == "prototroph"])
    return kept.pop() if len(kept) == 1 else None


def _by_cell_type(df: Any) -> bool:
    """Is *df*'s ``channel`` column a cell type (`_group_by_cell_type`)?"""
    return CELL_TYPE_COLOUR_COLUMN in getattr(df, "columns", ())


def _cell_type_style(df: Any, expt_config: str | None) -> dict[str, dict]:
    """`_style` keyed by cell type: the label is the type, the colour the
    identity record's (else the preset's for the type's fluorophore), the marker
    the type's (`_ROLE_PLOT_STYLE`). Several members' records are reconciled
    by `study_type_colours`.

    A type the record does not bind (``identity_label`` blank on every row: the
    ``<channel> (role not declared)`` type) takes its fluorophore's colour, as
    the record draws it (`identity_table`), never the preset's: under a preset
    naming the roles, an unbound GFP type was drawn in the prototroph's purple. A declared type with no colour keeps the preset's."""
    base = _style(expt_config)
    style: dict[str, dict] = {k: {} for k in base}
    agreed = study_type_colours(
        {
            str(t): [
                c
                for c in rows[CELL_TYPE_COLOUR_COLUMN].fillna("").astype(str)
                if c.strip()
            ]
            for t, rows in df.groupby("channel")
        }
    )
    for cell_type, rows in df.groupby("channel"):
        name = str(cell_type)
        given = [agreed[name]] if name in agreed else []
        fluor = str(rows["fluor_channel"].iloc[0]) if "fluor_channel" in rows else name
        marker, ls, off = _ROLE_PLOT_STYLE.get(name.lower()) or (
            base["marker"].get(fluor, "o"),
            base["ls"].get(fluor, "-"),
            base["off"].get(fluor, 0.0),
        )
        style["label"][name] = name
        unbound = "identity_label" in rows and not (
            rows["identity_label"].fillna("").astype(str).str.strip().ne("").any()
        )
        fallback = (
            channel_colour(None, fluor)
            if unbound and _is_fluor_channel(fluor)
            else base["colour"].get(fluor)
        )
        colour = given[0] if given else fallback
        if colour:
            style["colour"][name] = colour
        style["marker"][name], style["ls"][name], style["off"][name] = marker, ls, off
    return style


#: The columns a study's per-level group carries beside its ``channel`` key
#: (`_group_by_level`): the cell type (or channel) the key splits, the grouping
#: factor's name and the level's text. Internal: a written table names them
#: ``cell_type`` / ``channel``, `AXIS_FACTOR_COLUMN` and `LEVEL_COLUMN`.
_GROUP_BASE = "_group_base"
_GROUP_FACTOR = "_group_factor"
_GROUP_LEVEL = "_group_level"
#: How a per-level group is named on a figure and in the run's summary:
#: ``Prototroph [Medium: M9]``. The bracket keeps the cell type's own words first
#: (`channel_display_order` reads the label's start, and a trailing number as an
#: auxotroph's), and a level never ends the name.
_LEVEL_GROUP_NAME = "{base} [{factor}: {level}]"
#: A level's line style and marker on a figure, in level order; its colour stays
#: its cell type's.
_LEVEL_LINESTYLES = ("-", "--", ":", "-.")
_LEVEL_MARKERS = ("o", "^", "s", "D", "v", "P")


def _blank(value: Any) -> bool:
    """A missing or blank cell."""
    return value is None or value != value or not str(value).strip()


def _grouping_factor_apart_from_dose(df: Any, dose_factor: str | None) -> str | None:
    """The grouping factor a STUDY's dose-response is fitted within, or None.

    Members may bind ``analysis.factors.group_by`` to one factor (a medium) and
    ``analysis.factors.dose`` to another (an antibiotic). Each level of the first then
    gets its own curve, because one curve pooled over them describes no medium (user,
    2026-12-07).

    The name is returned when the frame, an aggregate with ``axis_factor`` and
    ``level``, binds exactly ONE grouping factor other than ``dose_factor``, with more
    than one level. Otherwise the answer is None and the curve is not split. The rule
    cannot tell a medium from any other treatment, so a numeric inducer splits the curve
    too.

    Never raises: two grouping factors, which `friendchip aggregate` refuses, split
    nothing. The caller resolves the dose past the gates (`_pooled_dose_name`), so a
    member the gates leave out has no say in it.

    Args:
        df: A study's rows, read for ``axis_factor`` and ``level``; a frame
            without them (one experiment's table) gives None.
        dose_factor: The dose factor's name (`_pooled_dose_name`); None when no
            dose is bound.
    """
    cols = set(getattr(df, "columns", ()))
    if dose_factor is None or not {AXIS_FACTOR_COLUMN, LEVEL_COLUMN} <= cols:
        return None
    names = {str(v).strip() for v in df[AXIS_FACTOR_COLUMN] if not _blank(v)}
    if len(names) != 1:
        return None
    axis = axis_from_factor_name(next(iter(names))).name
    if axis.casefold() == axis_from_factor_name(dose_factor).name.casefold():
        return None
    levels = {level_group_label(v) for v in df[LEVEL_COLUMN] if not _blank(v)}
    return axis if len(levels) > 1 else None


def _experiment_grouping_levels(
    root: Path,
    config: Mapping[str, Any],
    table: Any,
    *,
    declared: Iterable[int] = (),
) -> tuple[str, dict[int, Any]] | None:
    """``(factor, {position: level})`` when ONE experiment is fitted within levels, else
    None.

    This is `_grouping_factor_apart_from_dose`'s rule for one experiment, read off its
    sample sheet (user, 2026-12-07). ``analysis.factors.group_by`` must bind
    a factor other than the dose's, and the positions in ``table`` must carry more than
    one of its levels. Count the levels on ``table`` before the sparse and coupled
    gates: a verdict drawn from the data must not rename a group.

    Positions the user DECLARED excluded are not counted, because they
    leave every per-level statistic. A blank level on one is no gap, and a
    level only they carry adds no curve.

    Raises `PartialLevelCoverage` when the sheet gives a level to some of the counted
    positions and not to others. That is a data error, and the stage returns a named
    rc=1 for it.

    Args:
        root: The experiment's source directory (the sample sheet's home).
        config: The experiment config; ``analysis.factors`` binds the roles.
        table: The scope's rows before any gate, read for ``position``.
        declared: The position numbers the user declared excluded (the
            replicate gate's ``excluded``); none by default.
    """
    if "position" not in getattr(table, "columns", ()):
        return None
    factors = load_factors(root, dict(config))
    dose, group = factors.role("dose"), factors.role("group_by")
    if dose is None or group is None:
        return None
    axis = axis_from_factor_name(group.name).name
    if axis.casefold() == axis_from_factor_name(dose.name).name.casefold():
        return None
    level_map = build_group_map(root, dict(config))
    left_out = {int(p) for p in declared}
    positions = sorted(
        {int(p) for p in position_numbers(table["position"]).dropna()} - left_out
    )
    covered = {p: level_map.get(p) for p in positions}
    coverage = level_coverage(positions, covered)
    if coverage.status == "partial":
        raise PartialLevelCoverage(
            coverage.missing,
            group_axis(root, dict(config)),
            extra="The dose-response is fitted once per level of this factor, "
            "so a position without one has no curve to join.",
        )
    levels = {level_group_label(v) for v in covered.values() if not _blank(v)}
    return (axis, covered) if len(levels) > 1 else None


def _pooled_dose_name(df: Any) -> str | None:
    """The dose factor a study's rows bind (`resolve_pooled_dose`), or None: a
    frame without the dose columns, or one binding none. Raises where that
    door does (two dose factors; a level missing), as the fit would."""
    cols = set(getattr(df, "columns", ()))
    if not {DOSE_FACTOR_COLUMN, DOSE_LEVEL_COLUMN} <= cols:
        return None
    dose, _unbound = resolve_pooled_dose(df)
    return dose.name if dose is not None else None


def _level_group_name(base: str, factor: str, level: str) -> str:
    """The key a per-level group is fitted, drawn and reported under."""
    return _LEVEL_GROUP_NAME.format(base=base, factor=factor, level=level)


def _group_by_level(df: Any, factor: str | None) -> Any:
    """A study's rows keyed by (cell type, grouping level) when ``factor`` (from
    `_grouping_factor_apart_from_dose`) is set: ``channel`` becomes
    `_level_group_name`, so every per-``channel`` step (the normalisation to
    dose 0, the fit, the MIC, every figure) runs once per level and nothing
    pools the levels. The cell type (or channel) and the level ride in
    `_GROUP_BASE` / `_GROUP_LEVEL`, from which `_as_written` writes them.

    Phase, the chamber average, is never fitted and keeps its name. A row with
    no level is partial metadata, refused (``ValueError``) rather than pooled
    into a bucket of its own.

    Args:
        df: The study's rows after `_group_by_cell_type`.
        factor: The grouping factor's name, or None to return ``df`` unchanged.
    """
    if factor is None or "channel" not in df.columns:
        return df
    blank = df[LEVEL_COLUMN].map(_blank)
    if blank.any():
        keys = [c for c in ("date", "microscope") if c in df.columns]
        members = (
            sorted(
                {
                    "/".join(str(r[c]) for c in keys if not _blank(r[c])) or "(unnamed)"
                    for _i, r in df.loc[blank, keys].iterrows()
                }
            )
            if keys
            else ["(unnamed)"]
        )
        raise ValueError(
            f"{', '.join(members)}: no {factor!r} level on some rows, while the "
            f"study fits one dose-response per {factor!r} level. Re-run "
            "`friendchip aggregate` on experiments that each bind "
            "analysis.factors.group_by."
        )
    out = df.copy()
    base = out["channel"].astype(str)
    phase = base.str.lower() == "phase"
    level = out[LEVEL_COLUMN].map(level_group_label)
    out[_GROUP_BASE] = base
    out[_GROUP_FACTOR] = factor
    out[_GROUP_LEVEL] = level.where(~phase, None)
    out["channel"] = [
        b if p else _level_group_name(b, factor, lv)
        for b, p, lv in zip(base, phase, level, strict=True)
    ]
    return out


def _level_order(levels: Any) -> list[str]:
    """Levels in figure order: numbers ascending, then text."""

    def key(text: str) -> tuple:
        try:
            return (0, float(text), "")
        except ValueError:
            return (1, 0.0, text)

    return sorted({str(v) for v in levels}, key=key)


def _level_style(base: dict[str, dict], df: Any) -> dict[str, dict]:
    """``base`` (keyed by cell type or channel) extended to every per-level key
    in ``df``: the cell type's colour and label words with the level after them
    (``Prototroph [Medium: M9]``, never the raw key's ``GFP``), the
    level's line style and marker, so two levels of one cell type are told
    apart."""
    style = {k: dict(v) for k, v in base.items()}
    if _GROUP_BASE not in df.columns:
        return style
    groups = df[[_GROUP_BASE, _GROUP_FACTOR, _GROUP_LEVEL, "channel"]].drop_duplicates(
        "channel"
    )
    order = _level_order(groups[_GROUP_LEVEL].dropna())
    for _i, row in groups.iterrows():
        key, cell = str(row["channel"]), str(row[_GROUP_BASE])
        if key == cell:
            continue
        rank = order.index(str(row[_GROUP_LEVEL]))
        style["label"][key] = _level_group_name(
            _series_look(base, cell)[3],
            str(row[_GROUP_FACTOR]),
            str(row[_GROUP_LEVEL]),
        )
        style["colour"][key] = channel_colour(base["colour"], cell)
        style["marker"][key] = _LEVEL_MARKERS[rank % len(_LEVEL_MARKERS)]
        style["ls"][key] = _LEVEL_LINESTYLES[rank % len(_LEVEL_LINESTYLES)]
        style["off"][key] = base["off"].get(cell, 0.0)
    return style


def _figure_style(df: Any, expt_config: str | None) -> dict[str, dict]:
    """The figure style for a frame: per cell type on a study, per channel on
    one experiment, then per (cell type, level) where the study splits."""
    plain = df
    if _GROUP_BASE in df.columns:
        plain = df.assign(channel=df[_GROUP_BASE])
    base = (
        _cell_type_style(plain, expt_config)
        if _by_cell_type(plain)
        else _style(expt_config)
    )
    return _level_style(base, df)


def _as_written(table: Any, source: Any) -> Any:
    """A fit table as written: a cell-type grouping (``source`` grouped by
    `_group_by_cell_type`) names its column ``cell_type``; a per-level study
    (`_group_by_level`) writes each row's cell type (or channel) there, and its
    grouping factor and level beside it (`AXIS_FACTOR_COLUMN`, `LEVEL_COLUMN`).

    Args:
        table: The fit table, keyed by ``channel``.
        source: The frame the table was fitted from.
    """
    if "channel" not in table.columns:
        return table
    if _GROUP_BASE in getattr(source, "columns", ()):
        groups = (
            source[["channel", _GROUP_BASE, _GROUP_FACTOR, _GROUP_LEVEL]]
            .drop_duplicates("channel")
            .set_index("channel")
        )
        keys = table["channel"].astype(str)
        table = table.copy()
        at = list(table.columns).index("channel")
        table["channel"] = keys.map(groups[_GROUP_BASE]).fillna(keys)
        level = keys.map(groups[_GROUP_LEVEL])
        table.insert(
            at + 1,
            AXIS_FACTOR_COLUMN,
            keys.map(groups[_GROUP_FACTOR]).where(level.notna()),
        )
        table.insert(at + 2, LEVEL_COLUMN, level)
    if not _by_cell_type(source):
        return table
    return table.rename(columns={"channel": CELL_TYPE_COLUMN})


# ---------------------------------------------------------------------------
# Aggregation helpers
# ---------------------------------------------------------------------------

#: The two value columns of a dose summary (`_dose_summary`, `_normalised_group`).
SUMMARY_MEAN = "mean_rate"
SUMMARY_SPREAD = "spread"


def _dose_summary(df: Any, metric: str = "growth_rate") -> Any:
    """Mean and SD (ddof=1) of ``metric`` per (channel, dose), sorted by both.

    Rows missing a channel or a dose are left out (the group-by default). The SD
    is across whatever rows are handed in: positions for a position-level frame,
    replicates for ``_replicate_means(...)``. A one-row group has no SD (NaN),
    which `_draw_dose_series` draws as a zero-length bar.
    """
    return (
        df.groupby(["channel", CM_COLUMN])[metric]
        .agg(**{SUMMARY_MEAN: "mean", SUMMARY_SPREAD: "std"})
        .reset_index()
    )


def _fit_y_window(ax: Any, low: float, high: float, *, min_span: float = 0.20) -> None:
    """Set the y-limits to ``[low, high]`` widened to ``min_span`` and padded 10%.

    A non-finite bound leaves the axes alone (`_draw_dose_series` returns
    ``(inf, -inf)`` for a group it drew nothing for). There is NO floor at 0: the
    signed metric is negative, and a floor clipped it and could reverse the axis; the zero reference comes from `_apply_plot_style`, which both
    callers apply straight after.
    """
    if not (math.isfinite(low) and math.isfinite(high)):
        return
    if high < low:
        low, high = high, low
    if high - low < min_span:
        centre = (high + low) / 2
        low, high = centre - min_span / 2, centre + min_span / 2
    margin = 0.10 * (high - low)
    ax.set_ylim(low - margin, high + margin)


# ---------------------------------------------------------------------------
# Greulich 2015 model
# ---------------------------------------------------------------------------

#: Below this lambda0_star the Greulich cubic is bistable over a band of doses,
#: so the model curve jumps (see `_greulich_roots`). The value is where the
#: cubic's discriminant closes to a triple root.
GREULICH_BISTABLE_BELOW = 2.0 / (3.0 * 3.0**0.5)


#: The Greulich fit's curve_fit box: rho = lambda0*/lambda0 in [0.2, 3.0], IC50*
#: in [0.01, ceiling], the ceiling `_greulich_ic50_ceiling` of the top dose.
GREULICH_RHO_BOUNDS = (0.2, 3.0)
GREULICH_IC50_FLOOR = 0.01
#: A fitted parameter within this share of its box's span of a bound is ON it.
#: Measured 2026-10-28: planted fits pinned on a rho bound land
#: within 2.6e-8 of it (the Fig. S1(e) example 3.6e-7), interior fits at least
#: 0.048 away; at 1e-4 the rule sits about six orders inside both.
GREULICH_BOUND_TOL = 1e-4
#: The IC50* ceiling of the fit's box, as a multiple of the top tested dose.
GREULICH_IC50_CEILING_MULT = 5
#: A channel with fewer distinct doses than this (the drug-free one included) is
#: not fitted: ``skipped: fewer than 4 concentrations``.
GREULICH_MIN_DOSES = 4


def _greulich_ic50_ceiling(c_top: float) -> float:
    """The IC50* upper bound the fit is given: `GREULICH_IC50_CEILING_MULT` times
    the top dose."""
    return max(0.02, GREULICH_IC50_CEILING_MULT * c_top)


def _greulich_at_bound(ic50: float, lambda0_star: float, ic50_ceiling: float) -> str:
    """The clause naming every parameter on its fit bound, or "".

    curve_fit clips a parameter the data push past its box to the box, and its
    covariance there is not an uncertainty: a planted rho of 4 or 6 came back as
    exactly 3.0 with IC50* biased 30-90% high and read ``fit ok`` in every seed,
    while the rho interval ran to 5-6, past the bound. So a pinned fit is
    ``unconstrained``. Its curve and half-inhibition dose stay identified (21.9
    vs a planted 21.25 at rho 4), so it stays drawn, with its intervals.
    """
    import numpy as np

    clauses = []
    for name, value, lo, hi in (
        ("rho = lambda0*/lambda0", lambda0_star, *GREULICH_RHO_BOUNDS),
        ("IC50", ic50, GREULICH_IC50_FLOOR, ic50_ceiling),
    ):
        if not (np.isfinite(value) and np.isfinite(hi)):
            continue
        tol = GREULICH_BOUND_TOL * (hi - lo)
        if abs(value - lo) <= tol:
            clauses.append(f"{name} on its lower fit bound ({lo:.3g})")
        elif abs(value - hi) <= tol:
            clauses.append(f"{name} on its upper fit bound ({hi:.3g})")
    return "; ".join(clauses)


def _greulich_fit_status(
    r2: float,
    ic50: float,
    ic50_se: float,
    lambda0_star: float,
    ic50_ceiling: float,
    misfit: str | None = None,
) -> str:
    """The fit's verdict, in the ladder's order (held to the notebook copies).

    R² ≤ 0 refuses; lack of fit refuses; a parameter on its fit
    bound or an IC50 standard error that is not estimable or reaches the IC50 makes it ``unconstrained``, the reason
    naming every cause that applies; anything else is ``fit ok``.
    """
    import numpy as np

    if not np.isfinite(r2) or r2 <= 0:
        return f"refused: no dose-response (R² = {r2:.3f} ≤ 0)"
    if misfit is not None:
        # Before `unconstrained`: a curve that misses its points has no
        # potency to report, however well its IC50 is pinned.
        return misfit
    reasons = []
    bound = _greulich_at_bound(ic50, lambda0_star, ic50_ceiling)
    if bound:
        reasons.append(bound)
    if np.isfinite(ic50) and not np.isfinite(ic50_se):
        reasons.append(f"IC50 standard error not estimable ({ic50_se:.3g})")
    elif np.isfinite(ic50) and abs(ic50_se) >= abs(ic50):
        reasons.append(f"IC50 standard error ({ic50_se:.3g}) >= IC50 ({ic50:.3g})")
    if reasons:
        return FIT_STATUS_UNCONSTRAINED + " " + "; ".join(reasons)
    return FIT_STATUS_OK


def _flag_true(value: Any) -> bool:
    """Whether a results-table flag reads true. A blank flag (NaN, ``None``, an
    absent column) is not true: a bare truthiness test reads NaN as true."""
    if isinstance(value, str):
        return value.strip().lower() == "true"
    try:
        return bool(value) and value == value  # NaN != NaN
    except (TypeError, ValueError):
        return False


def _ci_text(lo: float, hi: float) -> str:
    """A 95% CI as the figures print it: ``[lo, hi]``, an open upper end as
    ``no upper bound``. The table's intervals are profile likelihoods, asymmetric
    and open at the fit's box, so a figure printing ``± SE`` told a
    different story from the table beside it."""
    import numpy as np

    lo, hi = float(lo), float(hi)
    if np.isnan(lo) and np.isnan(hi):
        return "[CI not available]"
    lo_text = f"{lo:.3g}" if np.isfinite(lo) else "?"
    hi_text = (
        "no upper bound"
        if np.isposinf(hi)
        else (f"{hi:.3g}" if np.isfinite(hi) else "?")
    )
    return f"[{lo_text}, {hi_text}]"


def _unconstrained_text(row: Any) -> str:
    """Why a fit reads ``unconstrained``, with the number that earned it.

    The status is local curvature (the Wald SE, or a parameter on its box), not
    the profile interval the figure prints, so an unconstrained fit can sit beside
    a closed, tight-looking CI (a rule its review kept). Printing the
    SE here is what lets a reader of the figure see why."""
    return "IC50* not constrained: " + _unconstrained_causes(row)


def _unconstrained_causes(row: Any) -> str:
    """The causes `_unconstrained_text` names, without its lead: what a figure
    that already says "not constrained" adds."""
    import numpy as np

    status = str(row.get("status", ""))
    ic50 = float(row.get("IC50", np.nan))
    se = float(row.get("IC50_se", np.nan))
    causes = []
    if "fit bound" in status:
        causes.append("on a fit bound")
    if np.isfinite(ic50) and not np.isfinite(se):
        causes.append("SE not estimable")
    elif np.isfinite(ic50) and abs(se) >= abs(ic50):
        causes.append(f"SE {se:.2g} ≥ estimate")
    return "; ".join(causes) or status


def _greulich_fold(lambda0_star: float) -> float:
    """c / IC50 where the growing (largest-root) branch ends, for a bistable fit.

    Solved for the dose, the cubic is ``c(z) = 2·IC50·(1 − z)(l²/4 + z²)/(l·z)``.
    Below ``GREULICH_BISTABLE_BELOW`` it has a local minimum and a local maximum
    in ``(0, 1/2)``, both on ``8z³ − 4z² + l² = 0`` (from ``1 − 2z = l²/(4z²)``);
    the maximum is the larger root, and past its dose the largest root drops to
    the lower branch. NOT ``16/(27·l)``: that is the triple root's dose only AT
    the critical ``l = 2/(3√3)``, and 13-17% too high deep in the band (5.93 vs
    5.05 at l = 0.1). NaN at or above the threshold: no fold.
    """
    import numpy as np

    lam = float(lambda0_star)
    if not 0.0 < lam < GREULICH_BISTABLE_BELOW:
        return float("nan")
    # Two positive roots and one negative; next to the threshold the positive
    # pair is a near-double root that np.roots may return as a complex pair, so
    # take the larger REAL PART rather than filtering on the imaginary residue.
    z = float(np.max(np.roots([8.0, -4.0, 0.0, lam**2]).real))
    return 2.0 * (1.0 - z) * (lam**2 / 4.0 + z**2) / (lam * z)


def _greulich_roots(a: Any, IC50: float, lambda0_star: float) -> Any:
    """Normalised growth rate of the Greulich 2015 two-parameter model, per
    concentration.

    Solves the model's cubic and returns its largest real root in [0, 1]. `curve_fit`
    differentiates this function numerically, so it must be CONTINUOUS in both
    parameters:

    * c = 0 returns exactly 1.0, the model's definition. Solving can lose that root to
      rounding.
    * A root is real when its imaginary part is below 1e-6 of its magnitude. An absolute
      tolerance has no scale.
    * With no root in [0, 1] the result is NaN, never a made-up 0.0.

    One discontinuity belongs to the model. Below ``lambda0_star`` = 2/(3√3) ≈ 0.385
    (``GREULICH_BISTABLE_BELOW``) the cubic has three real roots in [0, 1] over a band
    of doses. The largest follows the growing branch, then drops at the fold
    (``_greulich_fold``). ``fit_greulich`` warns there, because a covariance
    next to a jump is not a real uncertainty.
    """
    import numpy as np

    concentrations = np.atleast_1d(np.asarray(a, dtype=float))
    roots = np.empty_like(concentrations, dtype=float)
    for i, c in enumerate(concentrations):
        if c == 0.0:
            roots[i] = 1.0
            continue
        coeffs = [
            1.0,
            -1.0,
            0.25 * lambda0_star**2 + (c / (2 * IC50)) * lambda0_star,
            -0.25 * lambda0_star**2,
        ]
        candidates = np.roots(coeffs)
        scale = np.maximum(np.abs(candidates), 1e-12)
        real = candidates.real[np.abs(candidates.imag) / scale < 1e-6]
        valid = real[(real >= 0.0) & (real <= 1.0)]
        roots[i] = np.max(valid) if valid.size else np.nan
    return roots


def _ic50_start(x: Any, y: Any) -> float:
    """Where the IC50 search starts: the dose at which the data cross 0.5.

    Walking up the doses, the first point sitting exactly at 0.5, or else the
    linear interpolate across the first pair straddling it; with no crossing, the
    dose of the (first) point nearest 0.5. A start that is not positive becomes
    half the highest dose (1.0 when that is not positive either), and no finite
    point at all gives 1.0.

    The start moves the poorly constrained fits — one ulp of it changes the
    fitted IC50 of about half the real study fits — so the interpolate is
    evaluated in one fixed association: the fraction first, then times the dose
    step, then plus the lower dose.
    """
    import numpy as np

    doses = np.asarray(x, dtype=float)
    values = np.asarray(y, dtype=float)
    finite = np.isfinite(doses) & np.isfinite(values)
    doses, values = doses[finite], values[finite]
    if doses.size == 0:
        return 1.0
    top = float(doses.max())
    half_top = top / 2 if top > 0 else 1.0
    order = np.argsort(doses)
    doses, values = doses[order], values[order]
    for i in range(doses.size - 1):
        c_lo, c_hi = doses[i], doses[i + 1]
        v_lo, v_hi = values[i], values[i + 1]
        if v_lo == 0.5:
            return float(c_lo) if c_lo > 0 else half_top
        if (v_lo - 0.5) * (v_hi - 0.5) < 0 and c_hi != c_lo:
            crossing = c_lo + ((0.5 - v_lo) / (v_hi - v_lo)) * (c_hi - c_lo)
            return float(crossing) if crossing > 0 else half_top
    nearest = doses[int(np.argmin(np.abs(values - 0.5)))]
    return float(nearest) if nearest > 0 else half_top


def _replicate_key(df: Any) -> Any:
    """The acquisition a row belongs to: date, plus microscope when one is known.

    One door, because two consumers must agree on it — ``_date_level_normalised``
    (which the fit reads) and ``_plot_multi`` (which draws one trace per
    replicate). Keying the traces on the bare ``date`` while the fit keyed on the
    acquisition would have drawn one overlay for two instruments and then shown
    it beside an average computed from two.
    """
    dates = df["date"].astype(str)
    if "microscope" not in df.columns:
        return dates
    scope = df["microscope"].fillna("").astype(str).str.strip()
    return dates.where(scope == "", dates + "_" + scope)


def _normalising_rows(df: Any, metric: str, *, quiet: bool = False) -> Any:
    """The rows the normaliser divides: ``df`` with an acquisition key
    (``_replicate``), a numeric metric and dose, and no row missing either. None
    when nothing is left. Shared by :func:`_date_level_normalised` and
    :func:`level0_baselines`, so the baseline reported beside a fit is computed
    from exactly the rows it normalised."""
    import pandas as pd

    if (
        df.empty
        or metric not in df.columns
        or "chloramphenicol_concentration" not in df.columns
    ):
        return None

    df = df.copy()
    if "date" not in df.columns:
        df["date"] = "unknown"
    df["date"] = df["date"].astype(str)
    # THE REPLICATE IS THE ACQUISITION, date plus microscope where one is recorded,
    # never the date alone. Two instruments imaged on one day have different
    # baselines. Pooled, the normalised means can still look right, but `within_sem` at
    # the anchor takes in the gap between the instruments. The fit is weighted by that
    # column, so the false spread would reach every IC50 and CI. A single
    # experiment's growth_data.csv has no `microscope`, so only an aggregate is
    # affected.
    df["_replicate"] = _replicate_key(df)
    df[metric] = pd.to_numeric(df[metric], errors="coerce")
    df["chloramphenicol_concentration"] = pd.to_numeric(
        df["chloramphenicol_concentration"], errors="coerce"
    )
    # A dose-response fit genuinely can't place a dose-less row on the x-axis, so
    # rows missing a dose/metric are dropped — but warn rather than dropping them
    # silently (softer than the growth_significance fail-fast, since the fit can't
    # use them at all).
    before = len(df)
    df = df.dropna(subset=[metric, "chloramphenicol_concentration"])
    dropped = before - len(df)
    if dropped and not quiet:
        logger.warning(
            "Dropping %d row(s) missing %s or "
            "chloramphenicol_concentration "  # lab-term-exempt: the column it reads
            "before the dose-response fit",
            dropped,
            metric,
        )
    if df.empty:
        return None
    return df


def _replicate_baselines(df: Any, metric: str) -> Any:
    """Per-REPLICATE, per-channel dose-0 mean of ``metric`` (``_cm0``): the
    denominator of :func:`_date_level_normalised`. ``df`` is :func:`_normalising_rows`'s."""
    return (
        df[df["chloramphenicol_concentration"] == 0]
        .groupby(["_replicate", "channel"], dropna=False)[metric]
        .mean()
        .rename("_cm0")
        .reset_index()
    )


#: The two columns beside every Greulich fit (user 2026-11-05: "report the
#: gain at 40 beside it"): the dose-0 mean the fit's normaliser divided by, and the
#: same at the sensitivity gate. Blank = no usable baseline there.
#: The one line on a normalised figure whose level-0 baseline moves at 40 cells.
_BASELINE_FOOTNOTE = (
    "Level-0 baseline differs at 40 cells per frame (baseline_level0_min_cells_40)."
)

BASELINE_COLUMN = "baseline_level0"
BASELINE_SENSITIVITY_COLUMN = "baseline_level0_min_cells_40"

#: Marks, on the gated frame, the rows that survive the 40-cell sensitivity gate. A
#: column rather than a second frame so both go through the SAME preparation
#: (`_fit_frame`); `run_growth_model` splits it off before anything is fitted.
SENSITIVITY_KEEP_COLUMN = "_survives_min_cells_40"


def level0_baselines(df: Any, metric: str) -> dict[str, float]:
    """``{channel: dose-0 mean the fit's normaliser used}``: the per-replicate
    baselines (:func:`_replicate_baselines`, the ones that are strictly positive -
    a channel/acquisition without one is left out of the fit, so out of this)
    averaged over replicates. One acquisition (every experiment): exactly the
    mean ``_date_level_normalised`` divided by. A channel without a usable dose-0
    baseline is absent (blank in the table).

    Args:
        df: A growth table with `channel`, the dose column
            `chloramphenicol_concentration`, the acquisition columns and `metric`; it is
            not modified.
        metric: The growth-rate column the fit normalises (e.g. `growth_rate`,
            `growth_rate_all_windows`).
    """
    rows = _normalising_rows(df, metric, quiet=True)
    if rows is None:
        return {}
    base = _replicate_baselines(rows, metric)
    if base.empty:
        return {}
    base = base[has_positive_baseline(base["_cm0"])]
    return {
        str(ch): float(v) for ch, v in base.groupby("channel")["_cm0"].mean().items()
    }


def with_baseline_columns(
    results: Any, df: Any, sensitivity_df: Any, metric: str
) -> tuple[Any, bool]:
    """``results`` (a fit table, one row per channel) with :data:`BASELINE_COLUMN`
    and :data:`BASELINE_SENSITIVITY_COLUMN` added, and whether any channel's two
    baselines differ (the figure footnote). Nothing in the fit is touched. The
    sensitivity column is blank when ``sensitivity_df`` is None (the stage's own
    gate is off or already at least as strict).

    Args:
        results: The fit table from `fit_greulich`, one row per `channel`; a copy gains
            the two baseline columns, the input is not modified.
        df: The rows the fit normalised, at the stage's own cells-per-frame gate.
        sensitivity_df: The same rows at the stricter 40-cell gate, or `None` when that
            gate does not apply (the sensitivity column is then blank).
        metric: The growth-rate column the fit normalises.
    """
    out = results.copy()
    base = level0_baselines(df, metric)
    sens = (
        level0_baselines(sensitivity_df, metric) if sensitivity_df is not None else None
    )
    chans = out["channel"].astype(str)
    out[BASELINE_COLUMN] = chans.map(base).astype(float)
    out[BASELINE_SENSITIVITY_COLUMN] = (
        chans.map(sens).astype(float) if sens is not None else float("nan")
    )
    differs = baselines_differ(base, sens)
    return out, differs


def baselines_differ(
    base: Mapping[str, float], sens: Mapping[str, float] | None
) -> bool:
    """Does the 40-cell baseline move any channel's (or take its baseline away)?

    Args:
        base: `{channel: dose-0 mean}` at the stage's own gate (`level0_baselines`).
        sens: The same map at the 40-cell gate; `None` (no sensitivity) answers `False`.
    """
    if sens is None:
        return False
    for ch, b in base.items():
        s40 = sens.get(ch)
        if s40 is None or abs(s40 - b) > 1e-9 * max(abs(b), 1.0):
            return True
    return False


def _date_level_normalised(df: Any, metric: str) -> Any:
    """Per-date, per-channel growth normalised to that date's Cm=0 mean.

    Returns a DataFrame with columns date, channel, chloramphenicol_concentration,
    value (normalised growth averaged over positions). Shared by `_build_fit_input`
    (which averages across dates) and `_compute_data_mic` (which reads a MIC per
    date before aggregating) so both use one normalisation contract.
    """
    import numpy as np
    import pandas as pd

    df = _normalising_rows(df, metric)
    if df is None:
        return pd.DataFrame()
    baseline = _replicate_baselines(df, metric)
    if baseline.empty:
        return pd.DataFrame()

    df = df.merge(baseline, on=["_replicate", "channel"], how="left")
    # THE DENOMINATOR MUST BE STRICTLY POSITIVE; non-zero is not enough.
    # The signed metric (`growth_rate_all_windows`) can be negative, and dividing by a
    # negative baseline REVERSES the order: a rate that rose would be filed as reduced
    # growth. A noisy but positive baseline is a different question and only warns
    # (`BASELINE_REL_ERR_WARN`).
    valid = has_positive_baseline(df["_cm0"])
    excluded = baseline[~has_positive_baseline(baseline["_cm0"])]
    for _, row in excluded.iterrows():
        logger.warning(
            "%s / %s: the drug-free baseline is %.4g, not above zero, so nothing "
            "can be normalised to it. This acquisition and channel leave the "
            "normalised values, the fit and the MIC.",
            row["_replicate"],
            row["channel"],
            float(row["_cm0"]),
        )
    df["_norm"] = np.where(valid, df[metric] / df["_cm0"], np.nan)
    df = df.dropna(subset=["_norm"])
    if df.empty:
        return pd.DataFrame()

    # Average normalised value per (date, channel, Cm), keeping the WITHIN-date
    # spread across positions. It used to be discarded here, which left
    # `_build_fit_input` with nothing to report on a single-date experiment —
    # and growth_model runs per experiment, so that is every experiment.
    out = (
        df.groupby(
            ["_replicate", "date", "channel", "chloramphenicol_concentration"],
            dropna=False,
        )
        .agg(
            value=("_norm", "mean"),
            within_sem=("_norm", lambda x: x.std(ddof=1) / max(len(x) ** 0.5, 1)),
            n_positions=("_norm", "size"),
        )
        .reset_index()
    )
    return _propagate_baseline_error(out)


# Measured over the 2026 corpus, starvedDrug split.
#: A baseline whose own relative spread exceeds this is too soft to divide by
#: without saying so. Measured over 34 experiments' drug-treated splits:
#: the prototroph's drug-free baseline has a median relative SEM of 4.6%, the
#: auxotroph's 15.6% — and six auxotroph baselines exceed 30%, the worst at 94%.
#: At that point a "fold change" is mostly denominator noise. Flagged, not
#: dropped: the ratio is still the portable quantity across dates.
BASELINE_REL_ERR_WARN = 0.30


def _propagate_baseline_error(out: Any) -> Any:
    """Fold each replicate's own drug-free uncertainty into its dosed points.

    On entry ``within_sem`` is the spread of the numerator only, scaled by the baseline
    mean. A normalised value is a ratio of independent samples, so the relative
    variances ADD. Without this step every dosed error is too small, most of
    all where the baseline is noisiest.

    The drug-free row must NOT be propagated. Its value is 1.0 by construction, and its
    error is already the baseline's own relative spread. A dosed point keeps its error
    when its replicate has no usable baseline spread.

    Warns when a baseline's relative spread is above ``BASELINE_REL_ERR_WARN``. Changes
    ``out`` in place and returns it. The fit and the normalised figure both read these
    numbers (`_normalised_group`).
    """
    import numpy as np

    if out.empty:
        return out
    at_zero = out["chloramphenicol_concentration"] == 0
    rel_z = (
        out[at_zero]
        .set_index(["_replicate", "channel"])["within_sem"]
        .groupby(level=[0, 1])
        .first()
    )
    keys = list(zip(out["_replicate"], out["channel"], strict=True))
    rel = np.array([rel_z.get(k, np.nan) for k in keys], dtype=float)

    value = out["value"].astype(float).to_numpy()
    err = out["within_sem"].astype(float).to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        rel_x = np.where(value != 0, err / np.abs(value), np.nan)
        propagated = np.abs(value) * np.hypot(rel_x, rel)
    usable = np.isfinite(rel) & (rel > 0) & np.isfinite(propagated)
    out["within_sem"] = np.where(usable & ~at_zero.to_numpy(), propagated, err)

    for (rep, ch), r in rel_z.items():
        if np.isfinite(r) and r > BASELINE_REL_ERR_WARN:
            logger.warning(
                "%s / %s: the drug-free baseline has a relative spread of "
                "%.0f%% — above the %.0f%% mark, so a fold change against it is "
                "largely denominator noise.",
                rep,
                ch,
                r * 100,
                BASELINE_REL_ERR_WARN * 100,
            )
    return out


#: The result-usability contract lives in `_helpers/scope.py` — TWO runners must agree
#: on it (this one produces the status, `growth_database` filters on it), and a
#: runner->runner import is exactly what the one-door rule exists to avoid.
#: Re-exported here because this module is where every existing reader and test imports
#: it from.
FIT_STATUS_OK = _FIT_STATUS_OK
FIT_STATUS_UNCONSTRAINED = _FIT_STATUS_UNCONSTRAINED


def _usable_model_mic(row: Any) -> float:
    """A row's model MIC, or NaN when the fit it was read off was refused.

    The MIC is bisected on the fitted curve, so it inherits the fit's verdict
    exactly — a refused fit has no potency to report, whatever number came back.
    """
    if fit_usability(row.get("status")) == "refused":
        return float("nan")
    try:
        return float(row.get("mic_model", float("nan")))
    except (TypeError, ValueError):
        return float("nan")


#: What the error bars on the fit figure are the spread OF. Two different
#: questions; the figure says which one it is answering.
SEM_ACROSS_DATES = "across replicates"
SEM_ACROSS_POSITIONS = "across positions (single replicate)"


def _build_fit_input(df: Any, metric: str) -> Any:
    """Mean ± SEM per (channel, dose), each replicate normalised to its own dose-0 mean.

    Returns the columns channel, chloramphenicol_concentration, value, sem, n_dates,
    sem_basis and n_sem, or an empty frame when nothing can be normalised.

    The replicate is the acquisition, so ``n_dates`` counts two instruments on one day
    as two. With two or more, ``sem`` is the SEM across them. One alone has no
    such SEM, so ``sem`` is then the spread across the POSITIONS within it. That is
    smaller than a true across-date SEM and no substitute for replication: ``sem_basis``
    says which one it is, and the figure prints it.

    ``n_sem`` is the number of units behind that SEM, dates or positions.
    ``_greulich_ci_df`` takes the Student-t degrees of freedom from it, so
    count it here and nowhere else.
    """
    import pandas as pd

    date_level = _date_level_normalised(df, metric)
    if date_level.empty:
        return pd.DataFrame()

    out = (
        date_level.groupby(["channel", "chloramphenicol_concentration"], dropna=False)
        .agg(
            value=("value", "mean"),
            sem=("value", lambda x: x.std(ddof=1) / max(len(x) ** 0.5, 1)),
            # Replicates, not calendar dates: two instruments on one day are
            # two acquisitions.
            n_dates=("_replicate", "nunique"),
            _within=("within_sem", "mean"),
            _positions=("n_positions", "sum"),
        )
        .reset_index()
    )
    single = out["n_dates"] <= 1
    out["sem"] = out["sem"].where(~single, out["_within"])
    out["sem_basis"] = pd.Series(
        [SEM_ACROSS_POSITIONS if s else SEM_ACROSS_DATES for s in single],
        index=out.index,
    )
    out["n_sem"] = out["n_dates"].where(~single, out["_positions"]).astype(int)
    return out.drop(columns=["_within", "_positions"])


def _normalised_group(df: Any, metric: str) -> Any:
    """The points the Greulich fit is fitted to, in ``_dose_summary`` shape.

    The normalised figure used to pool every replicate's rows and divide by the
    POOLED Cm=0 mean, while the fit divides each replicate by ITS OWN baseline
    (``_date_level_normalised``). So on a multi-replicate study the two drew the
    same nominal quantity from the same rows and disagreed — measured 2026-09-12
    on a co-culture study's drug split: the auxotroph at Cm 12 read
    **2.073** on the figure against **1.835** in the fit, 12.9% apart, and the
    prototroph 4.5% the other way. Same class as pooling two instruments into one
    baseline, reached through a different door.

    There is one route now, so ``normalized_growth_rates_*.png`` IS the fit's
    input plotted without the curve — which is what it was always described as.
    Single-replicate experiments are unaffected: with one baseline, pooling and
    per-replicate normalisation are the same arithmetic.
    """
    fit_input = _build_fit_input(df, metric)
    if fit_input.empty:
        return fit_input
    return fit_input.rename(columns={"value": SUMMARY_MEAN, "sem": SUMMARY_SPREAD})


# ---------------------------------------------------------------------------
# MIC (minimum inhibitory concentration)
# ---------------------------------------------------------------------------

DEFAULT_MIC_THRESHOLD = 0.01  # growth = 1% of drug-free baseline (99% inhibition)
#: The level whose crossing is the half-inhibition dose.
HALF_INHIBITION_LEVEL = 0.5
_MIC_SEARCH_MULT = 10.0  # search MIC out to this multiple of the max tested Cm


def _mic_from_curve(
    IC50: float,
    lambda0_star: float,
    threshold: float,
    c_max: float,
) -> float:
    """Model-based MIC: the Cm at which the fitted normalised-growth curve falls
    to ``threshold``. The Greulich curve is monotone-decreasing in Cm, so we
    bracket-and-bisect ``z(c) - threshold`` on ``[0, c_max]``. Returns NaN when
    growth never drops to the threshold within ``c_max`` (censored)."""
    import numpy as np

    if not (np.isfinite(IC50) and np.isfinite(lambda0_star)) or c_max <= 0:
        return float("nan")

    def f(c: float) -> float:
        return float(_greulich_roots(np.array([c]), IC50, lambda0_star)[0]) - threshold

    f_hi = f(c_max)
    if f_hi > 0:  # still above threshold at the search ceiling → censored
        return float("nan")
    try:
        from scipy.optimize import brentq

        return float(brentq(f, 0.0, c_max, maxiter=200, xtol=1e-6))
    except Exception:  # noqa: BLE001 - besteffort
        return float("nan")


def _compute_data_mic(df: Any, metric: str, threshold: float) -> Any:
    """Data-driven (classic) MIC: per (date, channel) the lowest *tested* Cm whose
    normalised growth is ≤ threshold, aggregated across dates to mean ± 95% CI
    (t, df = n_dates − 1). Returns a per-channel DataFrame with columns channel,
    mic_data, mic_data_ci95_low, mic_data_ci95_high, n_dates_mic."""
    import numpy as np
    import pandas as pd
    from scipy.stats import t as student_t

    date_level = _date_level_normalised(df, metric)
    if date_level.empty:
        return pd.DataFrame()

    per_date: list[dict[str, Any]] = []
    for (_rep, channel), g in date_level.groupby(
        ["_replicate", "channel"], dropna=False
    ):
        if str(channel).lower() == "phase":
            continue
        g = g.sort_values("chloramphenicol_concentration")
        inhibited = g[g["value"] <= threshold]
        if inhibited.empty:
            continue  # never inhibited within tested range → censored for this date
        per_date.append(
            {
                "channel": channel,
                "mic": float(inhibited["chloramphenicol_concentration"].iloc[0]),
            }
        )

    if not per_date:
        return pd.DataFrame()

    pdf = pd.DataFrame(per_date)
    rows: list[dict[str, Any]] = []
    for channel, g in pdf.groupby("channel"):
        vals = g["mic"].to_numpy(dtype=float)
        n = vals.size
        mean = float(np.mean(vals))
        if n > 1:
            sem = float(np.std(vals, ddof=1) / np.sqrt(n))
            half = float(student_t.ppf(0.975, n - 1)) * sem
        else:
            half = float("nan")
        rows.append(
            {
                "channel": channel,
                "mic_data": mean,
                "mic_data_ci95_low": mean - half if np.isfinite(half) else float("nan"),
                "mic_data_ci95_high": mean + half
                if np.isfinite(half)
                else float("nan"),
                "n_dates_mic": int(n),
            }
        )
    return pd.DataFrame(rows)


def _fit_sigma(x: Any, sem: Any, channel: Any) -> Any:
    """The per-point sigma handed to ``curve_fit``, or None for an unweighted fit.

    Every DOSED point needs a usable SEM, finite and above 1e-12. If one lacks it the
    fit runs unweighted and a warning says so. Mixing in a made-up weight would rank the
    points by a number nobody measured. With no dosed point the answer is None too.

    The drug-free anchor is exempt from that test. On two or more replicates
    its value is 1.0 in each by construction, so its SEM is 0 and is no sign of missing
    uncertainty. It takes the smallest sigma of the dosed points. That weight has no
    effect, because the model is exactly 1.0 at c = 0 and the residual is zero. On one replicate the anchor keeps its own across-position SEM.
    """
    import numpy as np

    x = np.asarray(x, dtype=float)
    sem = np.asarray(sem, dtype=float).copy()
    usable = np.isfinite(sem) & (sem > 1e-12)
    anchor = x == 0.0
    dosed = ~anchor
    if not dosed.any():
        return None
    if not usable[dosed].all():
        logger.warning(
            "%s: %d of %d dosed point(s) have no usable SEM — the Greulich fit "
            "runs UNWEIGHTED, and its IC50 ± comes from the unweighted covariance.",
            channel,
            int((~usable[dosed]).sum()),
            int(dosed.sum()),
        )
        return None
    sem[anchor & ~usable] = float(np.min(sem[dosed]))
    return sem


# Written between the SEMs-as-known fit and the profile-likelihood
# intervals; a table without the column predates the first, and the
# profile methods are the second.
#: What `ci_method` said in tables written by the intermediate CI method:
#: IC50*/λ0* ± t·SE and a multivariate-t Monte-Carlo for the doses, on the
#: known-SEM (or the unweighted, anchor-free) covariance. A table without the
#: column predates that method: its CIs scaled the covariance by chi2/(n − 2) with
#: the anchor counted, used t(n_points − 2) and drew the MC from a normal. A
#: current table's column reads ``CI_METHOD_PROFILE`` / ``CI_METHOD_PROFILE_MODEL``.
CI_METHOD_KNOWN_SEM = "absolute_sigma_t"
CI_METHOD_UNWEIGHTED = "unweighted_anchor_free_t"


def _covariance_rule(x: Any, sigma: Any) -> tuple[bool, float]:
    """``(absolute_sigma, pcov_factor)`` for the Greulich ``curve_fit``.

    Weighted: ``(True, 1.0)``. The SEMs are taken as known, so the covariance is not
    rescaled by how well the points fall on the curve (the user's decision, 2026-10-26).
    The SEMs' own uncertainty enters through the t's degrees of freedom
    (``_greulich_ci_df``).

    Unweighted (``_fit_sigma`` returned None): the residuals must estimate sigma, so
    ``absolute_sigma`` is False. By default scipy divides chi2 by (n − 2) with the
    anchor counted, but the anchor's residual is zero by construction. The
    factor changes the divisor to (n_dosed − 2), at least 1.

    ``GreulichParityTests`` holds the notebook copies to this rule.
    """
    import numpy as np

    if sigma is not None:
        return True, 1.0
    x = np.asarray(x, dtype=float)
    n = int(x.size)
    n_dosed = int(np.count_nonzero(x != 0.0))
    return False, (n - 2) / max(n_dosed - 2, 1)


def _greulich_ci_df(x: Any, n_sem: Any, sem: Any, weighted: bool) -> int:
    """Student-t degrees of freedom for every Greulich CI, never below 1.

    Weighted: the replicate units behind each SEM (``_build_fit_input``'s ``n_sem``),
    minus one. The units are dates when the SEM is across dates, and positions when it
    is across one date's positions (5 positions → df 4). Where the points differ the
    SMALLEST n wins, so a dose imaged on fewer dates lowers the df for the whole fit.

    The anchor's n counts only when its own SEM is usable, because only then was its
    spread folded into the dosed SEMs (``_propagate_baseline_error``). On several dates
    that SEM is 0 by construction, and ``_fit_sigma``'s stand-in is not a measurement.

    Unweighted: the dosed points' residuals estimated sigma (``_covariance_rule``), so
    df = n_dosed − 2.
    """
    import numpy as np

    x = np.asarray(x, dtype=float)
    if not weighted:
        return max(int(np.count_nonzero(x != 0.0)) - 2, 1)
    n = np.asarray(n_sem, dtype=float)
    sem = np.asarray(sem, dtype=float)
    anchor = x == 0.0
    counts = n[~anchor].tolist()
    anchor_measured = anchor & np.isfinite(sem) & (sem > 1e-12)
    counts += n[anchor_measured].tolist()
    finite = [c for c in counts if np.isfinite(c)]
    if not finite:
        return 1
    return max(int(min(finite)) - 1, 1)


#: What `ci_basis` says in the results table: which spread the CIs
#: rest on. `ci_df` alone cannot tell a one-date fit (df from the positions of
#: one chip, media-coupled technical replicates: within-day precision) from a
#: study's (df from its replicates), and the one-date interval comes out the
#: NARROWER of the two. Blank on a row with no fit.
CI_BASIS_REPLICATES = "replicates"
CI_BASIS_POSITIONS = "positions"
CI_BASIS_MIXED = "mixed"
CI_BASIS_RESIDUALS = "residuals"


def _ci_basis(x: Any, sem_basis: Any, weighted: bool) -> str:
    """``ci_basis`` for one fit: the spread behind its dosed points' SEMs.

    Weighted: ``replicates`` when every dosed SEM is across replicates (dates),
    ``positions`` when every one is across the positions of a single replicate,
    ``mixed`` when a dose was imaged on fewer replicates than the others (the
    df then comes from the smallest count, `_greulich_ci_df`). Unweighted:
    ``residuals`` — the scatter of the points about the curve set sigma. The
    anchor is left out: its value is 1.0 by construction.
    """
    import numpy as np

    if not weighted:
        return CI_BASIS_RESIDUALS
    x = np.asarray(x, dtype=float)
    seen = {str(b) for b, dose in zip(sem_basis, x, strict=True) if dose != 0.0}
    if seen == {SEM_ACROSS_DATES}:
        return CI_BASIS_REPLICATES
    if seen == {SEM_ACROSS_POSITIONS}:
        return CI_BASIS_POSITIONS
    return CI_BASIS_MIXED if len(seen) > 1 else ""


#: The lack-of-fit refusal. A "refused:" status, so the result-
#: usability contract (`fit_usability`) already sends it everywhere a refused
#: fit goes: no curve, no usable MIC, its own panel, the warehouse's filter.
FIT_STATUS_LACK_OF_FIT = "refused: lack of fit"
#: Significance level of that test. Measured on planted curves (part i): no
#: correct-model fit refused at this level, and 89-100% of 5-10% rebounds at
#: CV <= 0.10.
LACK_OF_FIT_ALPHA = 0.05

#: What a lack-of-fit refusal means, ending its ``status`` (the results table and
#: the notebook's copy keep it); a figure draws the status without it, its
#: numbers kept (`_status_on_figure`).
_LACK_OF_FIT_MEANING = "the curve misses the points by more than their SEMs allow"


def _status_on_figure(status: str) -> str:
    """A fit's ``status`` as a figure draws it: a lack-of-fit refusal keeps its
    numbers and drops the sentence saying what they mean, which the wiki's How
    to interpret carries."""
    return str(status).removesuffix(f": {_LACK_OF_FIT_MEANING}")


def _lack_of_fit(
    x: Any, y: Any, fitted: Any, sigma: Any, df: int
) -> tuple[float, float, float, str | None]:
    """``(F, residual_df, p, refusal)``: does the curve miss the points beyond their
    SEMs?

    The fit takes the SEMs as known (``_covariance_rule``), so the IC50
    standard error does not grow when the curve misses. This test refuses a shape the
    model cannot draw, such as a rebound above the drug-free rate. The
    ``unconstrained`` rule cannot see one.

    chi2 is the sum of ((y − fit) / SEM)² over the DOSED points, with nu1 = n_dosed − 2.
    The anchor does not count: its residual is zero by construction. The SEMs
    are estimated from ``df`` + 1 units (``_greulich_ci_df``), so chi2/nu1 is referred
    to F(nu1, ``df``). The fit is refused when the upper-tail p is below
    ``LACK_OF_FIT_ALPHA``.

    An unweighted fit (``sigma`` None) gives NaNs, never a refusal: its residuals ARE
    the estimate of the spread. Nor is a fit tested when nu1 or ``df`` is below 1.
    """
    import numpy as np
    from scipy.stats import f as f_dist

    nan = float("nan")
    if sigma is None:
        return nan, nan, nan, None
    x = np.asarray(x, dtype=float)
    dosed = x != 0.0
    nu1 = int(np.count_nonzero(dosed)) - 2
    if nu1 < 1 or df < 1:
        return nan, nan, nan, None
    z = (np.asarray(y, dtype=float) - np.asarray(fitted, dtype=float)) / np.asarray(
        sigma, dtype=float
    )
    chi2 = float(np.sum(z[dosed] ** 2))
    if not np.isfinite(chi2):
        return nan, float(nu1), nan, None
    stat = chi2 / nu1
    p = float(f_dist.sf(stat, nu1, df))
    reason = None
    if p < LACK_OF_FIT_ALPHA:
        reason = (
            f"{FIT_STATUS_LACK_OF_FIT} (chi2/df = {stat:.3g}, "
            f"F({nu1}, {df}) p = {p:.2g} < {LACK_OF_FIT_ALPHA:g}): "
            f"{_LACK_OF_FIT_MEANING}"
        )
    return stat, float(nu1), p, reason


# ---------------------------------------------------------------------------
# Confidence intervals: profile likelihood, sandwich-adjusted cut
# ---------------------------------------------------------------------------

#: What ``ci_method`` says for the intervals below. ``CI_METHOD_PROFILE`` when
#: the replicate design carried the adjustment; ``CI_METHOD_PROFILE_MODEL``
#: when it could not (a replicate with no positive baseline, a singular
#: covariance) and the cut fell back to the fit's own covariance.
CI_METHOD_PROFILE = "profile_sandwich_cut"
CI_METHOD_PROFILE_MODEL = "profile_model_cut"

#: Nuisance-parameter grid behind each profile point, refined by a bounded
#: scalar search between the grid neighbours of the best point.
_PROFILE_NUISANCE_GRID = 121
#: How far an interval end is searched from the estimate (a factor each way);
#: an end not found within it reads open (0 below, +inf above).
_PROFILE_SEARCH_SPAN = 200.0
#: Half-width of the grid curves the outward walk tests before it computes a
#: full profile point (``_profile_interval``); None computes every point. Speed
#: only: no interval moves with it.
_PROFILE_WALK_PROBE: int | None = 2


def _greulich_roots_batch(c: Any, ic50: Any, lambda0_star: Any) -> Any:
    """``_greulich_roots`` for many parameter pairs at once: shape (K, D).

    The same root rule (largest real root in [0, 1], real by a RELATIVE imaginary
    test, NaN when none; 1.0 analytically at c = 0), solved as the eigenvalues
    of the cubic's companion matrices so a profile can evaluate thousands of
    (IC50*, rho) pairs in one call. Held to ``_greulich_roots`` by a test.
    """
    import numpy as np

    c = np.asarray(c, dtype=float)
    ic50 = np.asarray(ic50, dtype=float).reshape(-1, 1)
    lam = np.asarray(lambda0_star, dtype=float).reshape(-1, 1)
    a1 = 0.25 * lam**2 + (c[None, :] / (2 * ic50)) * lam
    a0 = np.broadcast_to(-0.25 * lam**2, a1.shape)
    comp = np.zeros(a1.shape + (3, 3))
    comp[..., 0, 0] = 1.0
    comp[..., 0, 1] = -a1
    comp[..., 0, 2] = -a0
    comp[..., 1, 0] = 1.0
    comp[..., 2, 1] = 1.0
    ev = np.linalg.eigvals(comp)
    real = np.abs(ev.imag) / np.maximum(np.abs(ev), 1e-12) < 1e-6
    ok = real & (ev.real >= 0.0) & (ev.real <= 1.0)
    best = np.where(ok, ev.real, -np.inf).max(axis=-1)
    out = np.where(np.isfinite(best), best, np.nan)
    out[:, c == 0.0] = 1.0
    return out


def _fold_roots(lambda0_star: Any) -> tuple[Any, Any]:
    """``(z_min, z_max)``: where the dose ``c(z)`` has its local minimum and
    maximum on (0, 1/2), the two positive roots of ``8z³ − 4z² + l² = 0``
    (``_greulich_fold``). NaN at or above ``GREULICH_BISTABLE_BELOW``."""
    import numpy as np

    lam = np.atleast_1d(np.asarray(lambda0_star, dtype=float))
    z_min = np.full(lam.shape, np.nan)
    z_max = np.full(lam.shape, np.nan)
    bistable = (lam > 0) & (lam < GREULICH_BISTABLE_BELOW)
    if bistable.any():
        comp = np.zeros((int(bistable.sum()), 3, 3))
        comp[:, 0, 0] = 0.5  # z³ − z²/2 + 0·z + l²/8
        comp[:, 0, 2] = -(lam[bistable] ** 2) / 8.0
        comp[:, 1, 0] = 1.0
        comp[:, 2, 1] = 1.0
        ev = np.sort(np.linalg.eigvals(comp).real, axis=-1)
        z_min[bistable], z_max[bistable] = ev[:, 1], ev[:, 2]
    return z_min, z_max


def _dose_factor(lambda0_star: Any, level: float) -> Any:
    """The dose at which the curve's growing root first reaches ``level``, per
    unit IC50*: ``_mic_from_curve(1, l, level, ∞)``, vectorised over l.

    The curve depends on the dose only through c / IC50*, so every dose read off
    it (half-inhibition, MIC) is IC50* × this factor, and a dose's profile is a
    profile over rho with IC50* = dose / factor. Closed form
    ``c(z) = 2(1 − z)(l²/4 + z²)/(l z)``; in the bistable band
    (``l < GREULICH_BISTABLE_BELOW``) the growing root ends at the fold
    ``c(z_max)`` and drops to the lower branch, so a level on that branch is
    reached at the larger of the fold and its own closed form, and a level on
    the unstable middle branch at the fold. Held to ``_mic_from_curve`` by a
    test.
    """
    import numpy as np

    lam = np.atleast_1d(np.asarray(lambda0_star, dtype=float))
    with np.errstate(divide="ignore", invalid="ignore"):
        closed = 2.0 * (1.0 - level) * (lam**2 / 4.0 + level**2) / (lam * level)
        z_min, z_max = _fold_roots(lam)
        fold = 2.0 * (1.0 - z_max) * (lam**2 / 4.0 + z_max**2) / (lam * z_max)
    out = closed.copy()
    bistable = np.isfinite(z_max)
    lower = bistable & (level <= z_min)
    middle = bistable & (level > z_min) & (level < z_max)
    out[lower] = np.maximum(closed[lower], fold[lower])
    out[middle] = fold[middle]
    return np.where(lam > 0, out, np.nan)


def _replicate_design(df: Any, metric: str, channel: Any, doses: Any) -> Any:
    """Per replicate and dose: the normalised mean and its position variance.

    Returns ``(y, pos_var, n)``, each (replicates x doses), or None when a
    replicate cannot be built (no positive drug-free baseline). ``y[r, d]`` is
    the replicate's mean of positions normalised by its OWN drug-free mean, the
    arithmetic `_build_fit_input` averages; ``pos_var[r, d]`` is the variance of
    that mean from its positions (s^2 / n of the normalised values, NaN with
    fewer than two); at the drug-free dose it is the baseline mean's own relative
    variance, the error every dose of that replicate shares. NaN where a
    replicate did not image a dose.
    """
    import numpy as np
    import pandas as pd

    rows = df[df["channel"] == channel].copy() if "channel" in df.columns else df.copy()
    if rows.empty or metric not in rows.columns:
        return None
    if "date" not in rows.columns:
        rows["date"] = "unknown"
    rows["date"] = rows["date"].astype(str)
    rows["_replicate"] = _replicate_key(rows)
    rows[metric] = pd.to_numeric(rows[metric], errors="coerce")
    rows[CM_COLUMN] = pd.to_numeric(rows[CM_COLUMN], errors="coerce")
    rows = rows.dropna(subset=[metric, CM_COLUMN])
    reps = sorted(rows["_replicate"].unique())
    doses = np.asarray(doses, dtype=float)
    y = np.full((len(reps), doses.size), np.nan)
    pos_var = np.full_like(y, np.nan)
    n = np.zeros_like(y)
    for i, rep in enumerate(reps):
        mine = rows[rows["_replicate"] == rep]
        base = mine.loc[mine[CM_COLUMN] == 0, metric]
        b = float(base.mean()) if len(base) else float("nan")
        if not (np.isfinite(b) and b > 0):
            return None
        for j, c in enumerate(doses):
            v = mine.loc[mine[CM_COLUMN] == c, metric].to_numpy(dtype=float) / b
            n[i, j] = v.size
            if v.size:
                y[i, j] = float(v.mean())
            if v.size >= 2:
                pos_var[i, j] = float(v.var(ddof=1) / v.size)
    return y, pos_var, n


def _interval_covariances(
    design: Any, doses: Any, sems: Any, weights: Any, popt: Any
) -> dict[str, Any] | None:
    """The covariances the interval cut is scaled by, or None when the design has none.

    The fit weights the dosed means as if they were independent.
    They are not: a replicate's doses share one drug-free mean and one day effect.
    Linearised, the estimates are ``B y`` with ``B = (J'WJ)⁻¹ J'W``. Their covariance
    under the real error ``S`` is ``B S B'``, with ``S`` estimated twice:

    * ``V_bp``, structured: each dose's position variance, the baseline term
      ``y_i y_j v_b / R`` the doses share, and a per-dose day term for any SEM² beyond
      these;
    * ``V_cr``, cluster-robust (R ≥ 2, df R − 1): the replicates' own residual vectors,
      which catch a day effect shared across doses.

    ``V_model`` is ``(J'WJ)⁻¹``, the fit's own covariance. A replicate that skipped a
    dose leaves only that dose out. A one-position mean borrows the others' pooled CV
    and df.
    """
    import numpy as np

    if design is None or weights is None:
        return None
    y_rd, pos_var, n_rd = design
    x = np.asarray(doses, dtype=float)
    dosed = x != 0
    if not dosed.any() or not (x == 0).any():
        return None
    j0 = int(np.flatnonzero(x == 0)[0])
    xd = x[dosed]
    R = y_rd.shape[0]
    y_d = y_rd[:, dosed]
    present = np.isfinite(y_d)
    k = present.sum(axis=0).astype(float)  # replicates behind each dosed mean
    if (k == 0).any():
        return None
    has = np.isfinite(pos_var) & (n_rd >= 2)
    pool_df = float("nan")
    if not (has | ~np.isfinite(y_rd)).all():
        pool = has & (y_rd > 0)
        if not pool.any():
            return None
        rel = np.where(pool, n_rd * pos_var / np.where(pool, y_rd, 1.0) ** 2, 0.0)
        pool_df = float(((n_rd - 1) * pool).sum())
        pool_rel = float(((n_rd - 1) * rel).sum() / pool_df)
        pos_var = np.where(has, pos_var, y_rd**2 * pool_rel / np.maximum(n_rd, 1))
    pv_d = pos_var[:, dosed]
    vb = pos_var[:, j0]
    yz = np.where(present, y_d, 0.0)
    pz = np.where(present, pv_d, 0.0)
    s_pos = np.diag((pz / k**2).sum(axis=0))
    s_pos = s_pos + np.einsum("r,ri,rj->ij", vb, yz, yz) / np.outer(k, k)
    sd = np.asarray(sems, dtype=float)[dosed]
    day = np.maximum(np.where(np.isfinite(sd), sd, 0.0) ** 2 - np.diag(s_pos), 0.0)
    day = day if R > 1 else np.zeros_like(day)
    own = has | ~np.isfinite(y_rd)
    col_df = np.where(own.all(axis=0), ((n_rd - 1) * has).sum(axis=0), pool_df)
    df_pos = max(int(min(col_df[dosed].min(), col_df[j0])), 1)

    p = np.asarray(popt, dtype=float)
    h = np.maximum(np.abs(p) * 1e-6, 1e-8)
    J = np.empty((xd.size, 2))
    for i in range(2):
        a, b = p.copy(), p.copy()
        a[i] += h[i]
        b[i] -= h[i]
        J[:, i] = (_greulich_roots(xd, *a) - _greulich_roots(xd, *b)) / (2 * h[i])
    w = np.broadcast_to(np.asarray(weights, dtype=float), (x.size,))[dosed]
    try:
        A = np.linalg.inv(J.T @ (w[:, None] * J))
    except np.linalg.LinAlgError:
        return None
    if not np.all(np.isfinite(A)):
        return None
    B = A @ (J.T * w)
    V_cr = None
    if R >= 2:
        u = np.where(present, y_d - _greulich_roots(xd, *p), 0.0) / k
        V_cr = B @ ((u.T @ u) * R / (R - 1)) @ B.T
    return {
        "B": B,
        "S_pos": s_pos,
        "S_day": np.diag(day),
        "df_pos": df_pos,
        "df_day": max(R - 1, 1),
        "R": R,
        "V_model": A,
        "V_bp": B @ (s_pos + np.diag(day)) @ B.T,
        "V_cr": V_cr,
    }


def _interval_cut(g: Any, cov: dict[str, Any] | None, ci_df: int) -> tuple[float, int]:
    """``(cut, df)``: the chi² rise that bounds one quantity's 95% interval.

    The profile of the fit's own weighted chi² has curvature ``V_model⁻¹``
    along the quantity's gradient ``g``; scaling the usual F(1, df) cut by
    ``g'V g / g'V_model g`` makes the interval as wide as the real covariance
    ``V`` says, in the profile's (asymmetric) shape. ``V`` is the structured
    sandwich with its Satterthwaite df, and on two or more replicates the
    larger of that cut and the cluster-robust one with R − 1. Without the
    covariances (or along a degenerate gradient), the plain F(1, ci_df).
    """
    import numpy as np
    from scipy.stats import f as f_dist

    base = (float(f_dist.ppf(0.95, 1, ci_df)), int(ci_df))
    if cov is None or not np.all(np.isfinite(g)):
        return base
    v_model = float(g @ cov["V_model"] @ g)
    if not (np.isfinite(v_model) and v_model > 0):
        return base
    bg = cov["B"].T @ g
    c_pos = float(bg @ cov["S_pos"] @ bg)
    c_day = float(bg @ cov["S_day"] @ bg)
    den = c_pos**2 / cov["df_pos"] + (c_day**2 / cov["df_day"] if c_day > 0 else 0.0)
    df_s = int(max(round((c_pos + c_day) ** 2 / den), 1)) if den > 0 else cov["df_pos"]
    best = (float(f_dist.ppf(0.95, 1, df_s)) * (c_pos + c_day) / v_model, df_s)
    if cov["V_cr"] is not None:
        r_cr = float(g @ cov["V_cr"] @ g) / v_model
        cr = (float(f_dist.ppf(0.95, 1, cov["R"] - 1)) * r_cr, int(cov["R"] - 1))
        if np.isfinite(cr[0]) and cr[0] > best[0]:
            best = cr
    return best if np.isfinite(best[0]) and best[0] > 0 else base


def _profile_interval(
    x: Any,
    y: Any,
    weights: Any,
    popt: Any,
    bounds: tuple[Any, Any],
    target: str,
    cut: float,
    *,
    fraction: float | None = None,
    open_above: float = float("inf"),
) -> tuple[float, float]:
    """The set of values of one quantity the fit's weighted chi² cannot reject.

    ``prof(t)`` = the smallest chi² (dosed points, the fit's own ``weights``)
    over every curve whose quantity equals ``t``; the interval is
    ``{t : prof(t) − chi²(estimate) <= cut}``, walked out from the reported
    estimate (which it therefore always contains). ``target`` is ``"ic50"``
    (rho the nuisance), ``"rho"`` (IC50* the nuisance) or ``"dose"``: the dose
    at normalised growth ``fraction``, IC50* = t / ``_dose_factor(rho, fraction)``.

    Every curve stays inside the fit's box, so an end that reaches it, or runs
    past ``open_above`` or ``_PROFILE_SEARCH_SPAN`` without crossing, is open:
    0 below, +inf above. Never negative. The outward walk tests a few grid
    curves before it computes a full profile point; that changes no value.
    """
    import numpy as np
    from scipy.optimize import brentq, minimize_scalar

    x = np.asarray(x, dtype=float)
    dosed = x != 0
    xd, yd = x[dosed], np.asarray(y, dtype=float)[dosed]
    w = np.broadcast_to(np.asarray(weights, dtype=float), (x.size,))[dosed]
    (ic_lo, rho_lo), (ic_hi, rho_hi) = bounds
    p = np.asarray(popt, dtype=float)
    lv = float("nan") if fraction is None else fraction

    def chi(ic: Any, rho: Any) -> Any:
        ic, rho = np.broadcast_arrays(
            np.atleast_1d(np.asarray(ic, dtype=float)),
            np.atleast_1d(np.asarray(rho, dtype=float)),
        )
        inside = (
            (ic >= ic_lo)
            & (ic <= ic_hi)
            & (rho >= rho_lo)
            & (rho <= rho_hi)
            & np.isfinite(ic)
        )
        out = np.full(ic.shape, np.inf)
        if inside.any():
            r = yd - _greulich_roots_batch(xd, ic[inside], rho[inside])
            c = (w * r**2).sum(axis=1)
            out[inside] = np.where(np.isfinite(c), c, np.inf)
        return out

    if target == "rho":
        grid = np.exp(np.linspace(np.log(ic_lo), np.log(ic_hi), _PROFILE_NUISANCE_GRID))
    else:
        grid = np.exp(
            np.linspace(np.log(rho_lo), np.log(rho_hi), _PROFILE_NUISANCE_GRID)
        )
    factors = _dose_factor(grid, lv) if target == "dose" else None

    def curve_at(t: float, u: Any, k: Any = None) -> tuple[Any, Any]:
        if target == "ic50":
            return t, u
        if target == "rho":
            return u, t
        k = _dose_factor(u, lv) if k is None else k
        return t / k, u

    cache: dict[float, float] = {}
    # Where along the grid a curve last sat within the cut: the walk's probe
    # looks there first. It steers only which points are probed, never a value.
    hint = [0]

    def prof(t: float) -> float:
        if t in cache:
            return cache[t]
        c = chi(*curve_at(t, grid, factors))
        i = int(np.argmin(c))
        hint[0] = i
        best = float(c[i])
        if np.isfinite(best):
            a, b = grid[max(i - 1, 0)], grid[min(i + 1, grid.size - 1)]
            # A curve outside the box reads +inf by design, and the bounded
            # search's parabolic step then takes inf - inf; it falls back to a
            # golden-section step, so nothing is wrong but the warning, which
            # only alarmed a stage log. Silencing it changes no value.
            with np.errstate(invalid="ignore"):
                res = minimize_scalar(
                    lambda u: float(chi(*curve_at(t, u))[0]),
                    bounds=(a, b),
                    method="bounded",
                    options={"xatol": 1e-6 * b},
                )
            best = min(best, float(res.fun))
        cache[t] = best
        return best

    if target == "ic50":
        t0 = float(p[0])
    elif target == "rho":
        t0 = float(p[1])
    else:
        t0 = float(p[0] * _dose_factor(p[1], lv)[0])
    floor = float(chi(p[0], p[1])[0])
    if not (np.isfinite(t0) and t0 > 0 and np.isfinite(floor)):
        return float("nan"), float("nan")
    # The grid index nearest the fit's own nuisance value: the probe's start.
    nuisance = p[0] if target == "rho" else p[1]
    start = int(np.argmin(np.abs(np.log(grid) - np.log(nuisance))))
    steps = np.concatenate(
        [
            np.linspace(0.01, 0.3, 30),
            np.linspace(0.35, np.log(_PROFILE_SEARCH_SPAN), 50),
        ]
    )

    def excess(t: float) -> float:
        return prof(t) - floor - cut

    # The walk asks of each step only whether ``excess`` is still <= 0, and
    # ``prof(t)`` is a minimum over the grid's curves: one grid curve within the
    # cut answers it, so the full grid and its refinement run only at a step
    # where no probed curve passes. Float subtraction is monotone, so the
    # probe's ``(chi - floor) - cut <= 0`` implies the full one, and ``chi`` on a
    # few grid rows is those rows of the full call; ``brentq`` still sees every
    # value through ``prof``. Every interval is unchanged bit for bit; the walk
    # was two thirds of the profile calls.
    width = _PROFILE_WALK_PROBE

    def within_cut(t: float) -> bool:
        if width is None:
            return False
        j = hint[0]
        idx = np.arange(max(j - width, 0), min(j + width + 1, grid.size))
        k = None if factors is None else factors[idx]
        ok = (chi(*curve_at(t, grid[idx], k)) - floor) - cut <= 0
        if not ok.any():
            return False
        hint[0] = int(idx[int(np.argmax(ok))])
        return True

    def end(sign: int) -> float:
        open_end = float("inf") if sign > 0 else 0.0
        prev = t0
        hint[0] = start
        for step in np.exp(sign * steps):
            t = t0 * step
            if sign > 0 and t > open_above:
                return open_end
            if within_cut(t):
                prev = t
                continue
            e = excess(t)
            if not np.isfinite(e):
                return open_end
            if e > 0:
                try:
                    return float(
                        brentq(excess, min(prev, t), max(prev, t), xtol=1e-9 * t)
                    )
                except ValueError:
                    return float(t)
            prev = t
        return open_end

    return end(-1), end(+1)


def _greulich_intervals(
    df: Any,
    metric: str,
    channel: Any,
    doses: Any,
    values: Any,
    sems: Any,
    sigma: Any,
    popt: Any,
    bounds: tuple[Any, Any],
    ci_df: int,
    *,
    mic_threshold: float,
    mic_ceiling: float,
) -> dict[str, Any]:
    """Every 95% interval of one fit, and how it was cut.

    ``IC50``, ``lambda0_star``, ``half`` and ``mic`` each hold (low, high, df). Each is
    a profile-likelihood interval of the fit's own weighted chi²
    (``_profile_interval``). It is centred on the reported estimate, follows the curve's
    asymmetry and never runs below zero. Its cut is scaled by the covariance that
    carries the shared baseline and day errors (``_interval_cut``); ``method`` says when
    only the fit's own covariance was available.

    Two simpler intervals failed: IC50* ± t·SE ran below zero, and dropping
    out-of-domain parameter draws pulled the upper bound down. The fit's
    diagonal covariance alone ignores the shared baseline error.

    The MIC is censored: an upper end past ``mic_ceiling`` is +inf, and a lower end past
    it reads ``mic_ceiling`` ("MIC > ceiling"). Without finite weights every interval is
    NaN and ``method`` is blank.
    """
    import numpy as np

    x = np.asarray(doses, dtype=float)
    p = np.asarray(popt, dtype=float)
    dosed = x != 0
    if sigma is not None:
        weights = 1.0 / np.asarray(sigma, dtype=float) ** 2
    else:
        # Unweighted: the residuals set the scale, with the anchor out of the
        # dof — the same scale `_covariance_rule` gives the fit's covariance.
        resid = np.asarray(values, dtype=float)[dosed] - _greulich_roots(x[dosed], *p)
        rss = float(np.sum(resid**2))
        n_free = max(int(dosed.sum()) - 2, 1)
        weights = np.full(x.size, n_free / rss if rss > 0 else np.nan)
    if not np.all(np.isfinite(weights[dosed])):
        nan = float("nan")
        return {k: (nan, nan, nan) for k in ("IC50", "lambda0_star", "half", "mic")} | {
            "method": ""
        }
    design = _replicate_design(df, metric, channel, x)
    cov = _interval_covariances(design, x, sems, weights, p)

    def gradient(fraction: float) -> Any:
        k0 = float(_dose_factor(p[1], fraction)[0])
        h = max(abs(p[1]) * 1e-5, 1e-7)
        dk = float(
            (_dose_factor(p[1] + h, fraction) - _dose_factor(p[1] - h, fraction))[0]
            / (2 * h)
        )
        return np.array([k0, p[0] * dk])

    out: dict[str, Any] = {}
    for key, target, g, fraction in (
        ("IC50", "ic50", np.array([1.0, 0.0]), None),
        ("lambda0_star", "rho", np.array([0.0, 1.0]), None),
        ("half", "dose", gradient(HALF_INHIBITION_LEVEL), HALF_INHIBITION_LEVEL),
        ("mic", "dose", gradient(mic_threshold), mic_threshold),
    ):
        cut, cut_df = _interval_cut(g, cov, ci_df)
        lo, hi = _profile_interval(
            x,
            values,
            weights,
            p,
            bounds,
            target,
            cut,
            fraction=fraction,
            open_above=mic_ceiling if key == "mic" else float("inf"),
        )
        if key == "mic" and np.isfinite(lo) and lo > mic_ceiling:
            lo = float(mic_ceiling)
        out[key] = (lo, hi, float(cut_df))
    out["method"] = CI_METHOD_PROFILE if cov is not None else CI_METHOD_PROFILE_MODEL
    return out


def fit_greulich(
    df: Any,
    metric: str = "growth_rate",
    *,
    mic_threshold: float = DEFAULT_MIC_THRESHOLD,
) -> tuple[Any, Any]:
    """Fit the Greulich model per channel to growth over its acquisition's dose-0 mean.

    Returns ``(results, curve)``: one row per channel with the estimates, their 95% CIs,
    R²/RMSE, the model MIC and a ``status``, and the curve of every usable fit.

    ``status``, first match wins:

    * ``skipped``: Phase, fewer than ``GREULICH_MIN_DOSES`` doses, or a non-monotone
      response;
    * ``fit failed``: the optimiser raised an error;
    * ``refused``: R² is not above 0;
    * ``refused: lack of fit``: the curve misses its points by more than their SEMs
      allow (``_lack_of_fit``);
    * ``unconstrained``: the IC50 or ρ is at a bound, or the IC50's standard
      error is unknown or reaches it;
    * ``fit ok``.

    Refused fits keep their numbers. R² and RMSE are unweighted.

    Standard errors follow ``_covariance_rule``. The CIs are
    profile-likelihood intervals (``_greulich_intervals``), never below zero.
    An end that reaches the fit's bounds is open (0 or +inf).

    Args:
        df: A growth table, one row per position and channel, not normalised. Without
            the dose or `metric` column both results are empty.
        metric: The growth-rate column to fit.
        mic_threshold: The inhibition cutoff for the model MIC, as a fraction of the
            drug-free baseline (default 0.01, i.e. growth at 1% of it).
    """
    import numpy as np
    import pandas as pd
    from scipy.optimize import curve_fit

    points = _build_fit_input(df, metric)
    if points.empty:
        return pd.DataFrame(), pd.DataFrame()

    nan = float("nan")
    rows: list[dict[str, Any]] = []
    curve_rows: list[dict[str, Any]] = []
    for channel in sorted(points["channel"].dropna().unique()):
        mine = points[points["channel"] == channel].dropna(subset=[CM_COLUMN, "value"])
        mine = mine.sort_values(CM_COLUMN)
        doses = mine[CM_COLUMN].to_numpy(dtype=float)
        values = mine["value"].to_numpy(dtype=float)
        sems = mine["sem"].to_numpy(dtype=float)
        row: dict[str, Any] = {
            "channel": channel,
            "IC50": nan,
            "IC50_se": nan,
            "IC50_ci95_low": nan,
            "IC50_ci95_high": nan,
            "lambda0_star": nan,
            "lambda0_star_se": nan,
            "lambda0_star_ci95_low": nan,
            "lambda0_star_ci95_high": nan,
            "R2": nan,
            "RMSE": nan,
            "half_inhibition_dose": nan,
            "half_inhibition_dose_ci95_low": nan,
            "half_inhibition_dose_ci95_high": nan,
            # Past the top dose? The IC50_extrapolated flag tests the SCALE
            # IC50*, which the half dose is never below, so the
            # half dose carries its own. Blank until a fit returns, and blank
            # when the curve never halves within the search range.
            "half_inhibition_dose_extrapolated": nan,
            "mic_model": nan,
            "mic_model_ci95_low": nan,
            "mic_model_ci95_high": nan,
            "mic_model_extrapolated": False,
            "monotonic": True,
            "n_points": int(mine[CM_COLUMN].nunique()),
            "n_dates": int(mine["n_dates"].max()) if "n_dates" in mine.columns else 1,
            # How the CIs below were computed: a table without these
            # two columns predates it. Blank until a fit returns.
            "ci_method": "",
            "ci_df": nan,
            # The df behind each interval's cut: the sandwich's
            # Satterthwaite df, or R - 1 where the cluster-robust cut was wider.
            "IC50_ci_df": nan,
            "lambda0_star_ci_df": nan,
            "half_inhibition_dose_ci_df": nan,
            "mic_model_ci_df": nan,
            # Which spread those CIs rest on: replicates, the
            # positions of one replicate, mixed, or the residuals.
            "ci_basis": "",
            # The lack-of-fit test: chi2/df over the dosed points,
            # its residual df, and the F(df, ci_df) p. NaN when not testable.
            "lack_of_fit_F": nan,
            "lack_of_fit_df": nan,
            "lack_of_fit_p": nan,
            "IC50_extrapolated": nan,
        }
        rows.append(row)

        if str(channel).lower() == "phase":
            row["status"] = "skipped: phase channel"
            continue
        if row["n_points"] < GREULICH_MIN_DOSES:
            row["status"] = f"skipped: fewer than {GREULICH_MIN_DOSES} concentrations"
            continue
        # Before the shape check on purpose: its unweighted-fit warning is
        # emitted for a channel the shape check then refuses, too.
        sigma = _fit_sigma(doses, sems, channel)
        monotone, why = _check_monotonic(doses, values)
        if not monotone:
            row["monotonic"] = False
            row["status"] = f"skipped: non-monotone dose-response ({why})"
            continue

        # The CI's Student-t df and covariance rule: known SEMs →
        # absolute_sigma + t(replicate units − 1); no SEMs → residual-scaled,
        # with the anchor out of the dof.
        absolute, pcov_factor = _covariance_rule(doses, sigma)
        n_sem = (
            mine["n_sem"].to_numpy(dtype=float)
            if "n_sem" in mine.columns
            else np.full(doses.shape, np.nan)
        )
        ci_df = _greulich_ci_df(doses, n_sem, sems, weighted=sigma is not None)
        ci_basis = _ci_basis(
            doses,
            mine["sem_basis"].to_numpy()
            if "sem_basis" in mine.columns
            else [""] * len(doses),
            weighted=sigma is not None,
        )
        if "sem_basis" in mine.columns and mine["sem_basis"].nunique() > 1:
            logger.warning(
                "%s: some doses have one replicate only, so their SEM is across "
                "positions and the others' across replicates. The CIs take the "
                "smallest count behind any SEM (t df %d).",
                channel,
                ci_df,
            )
        try:
            c_top = np.nanmax(doses)
            ic50_ceiling = _greulich_ic50_ceiling(c_top)
            start = float(
                np.clip(_ic50_start(doses, values), 0.0101, 0.999 * ic50_ceiling)
            )
            popt, pcov = curve_fit(
                _greulich_roots,
                doses,
                values,
                p0=[start, 1.0],
                sigma=sigma,
                absolute_sigma=absolute,
                bounds=(
                    [GREULICH_IC50_FLOOR, GREULICH_RHO_BOUNDS[0]],
                    [ic50_ceiling, GREULICH_RHO_BOUNDS[1]],
                ),
                max_nfev=20000,
            )
            pcov = pcov * pcov_factor
            ic50, lam = popt[0], popt[1]
            residual = values - _greulich_roots(doses, ic50, lam)
            ss_res = np.sum(residual**2)
            ss_tot = np.sum((values - np.mean(values)) ** 2)
            r2 = 1.0 - ss_res / ss_tot if ss_tot != 0 else nan
            rmse = np.sqrt(np.mean(residual**2))
            se = np.sqrt(np.diag(pcov))
            mic_ceiling = _MIC_SEARCH_MULT * c_top
            mic = _mic_from_curve(ic50, lam, mic_threshold, mic_ceiling)
            try:
                ci = _greulich_intervals(
                    df,
                    metric,
                    channel,
                    doses,
                    values,
                    sems,
                    sigma,
                    popt,
                    (
                        [GREULICH_IC50_FLOOR, GREULICH_RHO_BOUNDS[0]],
                        [ic50_ceiling, GREULICH_RHO_BOUNDS[1]],
                    ),
                    ci_df,
                    mic_threshold=mic_threshold,
                    mic_ceiling=mic_ceiling,
                )
            except Exception as exc:  # noqa: BLE001 - besteffort: the fit stands without its intervals
                logger.warning("%s: no confidence intervals (%s)", channel, exc)
                ci: dict[str, Any] = {
                    k: (nan, nan, nan) for k in ("IC50", "lambda0_star", "half", "mic")
                }
                ci["method"] = ""
            # The fitted `IC50` is Greulich's concentration SCALE IC50*, not the
            # dose that halves growth: setting z = 1/2 in the cubic
            # gives c = IC50*·(1 + l²)/(2l), equal to IC50* only at l = 1. The
            # half-inhibition dose is read off the drawn curve by the MIC's own
            # root-finder, and it equals that closed form for every l, the
            # bistable regime included: the fold that ends the growing branch
            # satisfies 1 - 2z = l²/(4z²), so it lies below z = 1/2, and the
            # largest root always crosses 1/2 at the closed form.
            half = _mic_from_curve(ic50, lam, HALF_INHIBITION_LEVEL, mic_ceiling)
            fitted = {
                "IC50": ic50,
                "IC50_se": se[0],
                "IC50_ci95_low": ci["IC50"][0],
                "IC50_ci95_high": ci["IC50"][1],
                "lambda0_star": lam,
                "lambda0_star_se": se[1],
                "lambda0_star_ci95_low": ci["lambda0_star"][0],
                "lambda0_star_ci95_high": ci["lambda0_star"][1],
                "R2": r2,
                "RMSE": rmse,
                "half_inhibition_dose": half,
                "half_inhibition_dose_ci95_low": ci["half"][0],
                "half_inhibition_dose_ci95_high": ci["half"][1],
                "half_inhibition_dose_extrapolated": (
                    bool(half > c_top) if np.isfinite(half) else nan
                ),
                "mic_model": mic,
                "mic_model_ci95_low": ci["mic"][0],
                "mic_model_ci95_high": ci["mic"][1],
                "mic_model_extrapolated": bool(np.isfinite(mic) and mic > c_top),
                "ci_method": ci["method"],
                "ci_df": ci_df,
                "IC50_ci_df": ci["IC50"][2],
                "lambda0_star_ci_df": ci["lambda0_star"][2],
                "half_inhibition_dose_ci_df": ci["half"][2],
                "mic_model_ci_df": ci["mic"][2],
                "ci_basis": ci_basis,
            }
            lof_f, lof_df, lof_p, misfit = _lack_of_fit(
                doses, values, _greulich_roots(doses, ic50, lam), sigma, ci_df
            )
            fitted.update(
                lack_of_fit_F=lof_f, lack_of_fit_df=lof_df, lack_of_fit_p=lof_p
            )
            ic50_beyond = bool(np.isfinite(ic50) and ic50 > c_top)
            status = _greulich_fit_status(r2, ic50, se[0], lam, ic50_ceiling, misfit)
            at_bound = _greulich_at_bound(ic50, lam, ic50_ceiling)
            drawn = []
            if not status.startswith("refused"):
                grid = np.linspace(0, 1.05 * c_top, 160)
                drawn = [
                    {"channel": channel, CM_COLUMN: float(d), "value": float(v)}
                    for d, v in zip(grid, _greulich_roots(grid, ic50, lam), strict=True)
                ]
            row.update(fitted)
            row["IC50_extrapolated"] = ic50_beyond
            row["status"] = status
        except Exception as exc:  # noqa: BLE001 - boundary: recorded as the row's status
            row["status"] = f"fit failed: {exc}"
            continue

        curve_rows.extend(drawn)
        if status.startswith(FIT_STATUS_LACK_OF_FIT):
            logger.warning(
                "%s: %s. The model's curve only falls with dose and cannot follow "
                "these points, so no curve, IC50 or MIC is reported as usable. "
                "Check for a small rebound above the drug-free rate.",
                channel,
                status,
            )
            continue
        if status.startswith("refused"):
            logger.warning(
                "%s: %s — the model explains none of the dose-response, so no "
                "curve, IC50 or MIC is reported as usable.",
                channel,
                status,
            )
            continue
        if status.startswith(FIT_STATUS_UNCONSTRAINED) and at_bound:
            logger.warning(
                "%s: %s. That parameter is at a bound of the fit, so IC50*, rho and "
                "the MIC are not determined and their ± is unreliable. The curve "
                "and its half-inhibition dose may still hold.",
                channel,
                at_bound,
            )
        elif status.startswith(FIT_STATUS_UNCONSTRAINED):
            logger.warning(
                "%s: the IC50's standard error (%.3g) reaches the IC50 (%.3g), so "
                "the data constrain neither the potency nor the MIC. R² (%.3f) "
                "describes the curve, not the parameter.",
                channel,
                se[0],
                ic50,
                r2,
            )
        if lam < GREULICH_BISTABLE_BELOW:
            logger.warning(
                "%s: rho = lambda0*/lambda0 = %.3g is below %.3f, where the Greulich "
                "curve collapses abruptly near c* = %.3g. The ± is estimated beside "
                "that jump, so do not rely on it.",
                channel,
                lam,
                GREULICH_BISTABLE_BELOW,
                _greulich_fold(lam) * ic50,
            )

    return pd.DataFrame(rows), (
        pd.DataFrame(curve_rows) if curve_rows else pd.DataFrame()
    )


# ---------------------------------------------------------------------------
# Plot functions
# ---------------------------------------------------------------------------

#: The most fitted groups whose parameter boxes are drawn inside the fit
#: figure's panel, under its top right. More (the dose crossed with another
#: factor, a box per curve) and the boxes go in a grid under the panels, where
#: they cannot cover a curve or a point.
PARAMETER_BOXES_IN_PANEL_MAX = 2

#: The largest share of the second fit's panel its IC50* comparison note may
#: take. The panel's range is raised until no point or curve lies under the
#: note, so a taller note would squeeze the data into the rest; it hangs under
#: the panel instead.
COMPARISON_NOTE_MAX_SHARE = 0.5

# The fit figure's grey-keyed marks, each as (line style, width, opacity), read
# by the drawn artist and by its legend swatch alike so the two cannot drift
# apart. Each has a dash pattern of its own: the MIC marker and the reported
# rate's curve were both dotted, told apart by opacity alone, and the level-0
# baseline dotted too, told apart by width alone, so their swatches read as one
# mark. The half baseline (``--``) and the MIC threshold (``-.``)
# keep theirs.
_BASELINE_MARK: dict[str, Any] = {"ls": "-", "lw": 0.8}
#: The 1.0 line's legend entry on every panel of the fit figure. Named by the
#: level it divides by, not by a drug: the dose axis may be any numeric
#: factor.
_BASELINE_LABEL = "Level-0 baseline (1.0)"
#: The heads of the fit figure's two refusal lists when it has the second fit's
#: panel. The figure's one legend hangs beside that panel, so a bare "Not
#: fitted:" there read as the second fit's while that panel listed its own: each
#: names its fit. A figure with one fit keeps the bare head.
NOT_FITTED_REPORTED = "Not fitted, reported rate (left):"
NOT_FITTED_SECOND = "Not fitted, biomass-weighted rate:"
_MIC_MARK: dict[str, Any] = {"ls": ":", "lw": 1.2, "alpha": 0.85}
_MIC_PROVISIONAL_MARK: dict[str, Any] = {"ls": (0, (1, 3)), "lw": 1.2, "alpha": 0.45}
# Dash-dot-dot: no group's own line style (`_LEVEL_LINESTYLES` and the role
# styles), so the curve also stands apart from the second fit's own curve of
# the same colour beside it.
_REPORTED_FIT_MARK: dict[str, Any] = {
    "ls": (0, (6, 2, 1, 2, 1, 2)),
    "lw": 1.2,
    "alpha": 0.7,
}


def _channel_namer(expt_config: Callable[[], Any]) -> Callable[[str], str]:
    """How this runner's figures name a channel (`_style`, `_series_look`), for
    the scope caption's channel kept whole. *expt_config* is called
    only when a channel is named, so a run with no interface scope reads no
    sheet for it."""
    return lambda channel: _series_look(_style(expt_config()), channel)[3]


def _series_look(
    style: dict[str, dict], channel: Any
) -> tuple[str, str, str, str, float]:
    """One channel's (marker, line style, colour, label, x-offset) from `_style`."""
    return (
        style["marker"].get(channel, "o"),
        style["ls"].get(channel, "-"),
        channel_colour(style["colour"], channel),
        style["label"].get(channel)
        or style["label"].get(str(channel).lower(), str(channel)),
        style["off"].get(channel, 0),
    )


def _draw_dose_series(
    grp: Any,
    style: dict[str, dict],
    ax: Any,
    *,
    alpha: float = 1.0,
    suffix: str = "",
) -> tuple[float, float]:
    """Draw a dose summary as one error-bar series per channel; return its y-extent.

    ``grp`` is in `_dose_summary` shape. Channels are drawn in cell-type order
    (`channel_display_order`, which
    fixes z-order and the legend), each channel's rows in the frame's own order;
    a missing spread draws as a zero-length bar. Returns the lowest ``mean −
    spread`` and highest ``mean + spread`` drawn, ``(inf, -inf)`` when nothing
    was, for `_fit_y_window`.
    """
    lowest, highest = float("inf"), float("-inf")
    for channel in channel_display_order(
        grp["channel"].dropna().unique(), labels=style["label"]
    ):
        series = grp[grp["channel"] == channel]
        marker, linestyle, colour, label, x_shift = _series_look(style, channel)
        centre = series[SUMMARY_MEAN]
        bar = series[SUMMARY_SPREAD].fillna(0)
        ax.errorbar(
            series[CM_COLUMN] + x_shift,
            centre,
            yerr=bar,
            fmt=f"{marker}{linestyle}",
            color=colour,
            markersize=8,
            capsize=4,
            linewidth=2 if alpha == 1 else 1,
            alpha=alpha,
            label=f"{label}{suffix}",
        )
        lowest = min(lowest, (centre - bar).min())
        highest = max(highest, (centre + bar).max())
    return float(lowest), float(highest)


#: The characters a row of bar labels shares under one axis: each bar's label is
#: wrapped to its share, never narrower than `_TICK_WRAP_MIN_CHARS`, so the
#: labels of neighbouring bars do not run into each other.
_TICK_ROW_CHARS = 48
_TICK_WRAP_MIN_CHARS = 10
#: The bar labels' lines the MIC figure's 5 inches hold, and the inches each
#: further line adds to its height.
_TICK_LINES_IN_FIGURE = 3
_TICK_LINE_IN = 0.17


def _fitted_and_refused(results_df: Any, fit_input: Any) -> tuple[set[str], set[str]]:
    """``(fitted, refused)``: the groups of one fit, and of its plotted groups
    (Phase apart) those it declined. "Fitted" is the usability contract's, not
    ``== "fit ok"``: an `unconstrained` fit is provisional, its curve is drawn,
    so its points belong with it."""
    import pandas as pd

    fitted = set()
    if not results_df.empty and "status" in results_df.columns:
        fitted = {
            str(r["channel"])
            for _, r in results_df.iterrows()
            if pd.notna(r["channel"]) and fit_usability(r.get("status")) != "refused"
        }
    plotted = (
        {
            str(c)
            for c in fit_input["channel"].dropna().unique()
            if str(c).lower() != "phase"
        }
        if not fit_input.empty
        else set()
    )
    return fitted, plotted - fitted


def _plot_greulich(
    axis: GroupAxis | None,
    results_df: Any,
    curve_df: Any,
    fit_input: Any,
    style: dict[str, dict],
    out_dir: Path,
    *,
    mic_threshold: float = DEFAULT_MIC_THRESHOLD,
    filename: str = "greulich_model_fit.png",
    biomass_weighted: tuple[Any, Any, Any] | None = None,
) -> None:
    """The fit figure; ``biomass_weighted`` = ``(results, curve, fit_input)`` of the
    SECOND fit adds one panel on the right — never a figure of its own."""
    _ensure_mpl_agg()
    import matplotlib.pyplot as plt
    import numpy as np

    # A channel whose fit was REFUSED goes in its own panel, sharing the dose
    # axis. A monotone fit lives in 0–1, while a refused channel can rebound
    # to many times its baseline and would flatten the fitted curve on one axis. The
    # split is keyed on the FIT STATUS, not on a strain role, so it holds for any
    # channel pairing. When every channel fits, or none does, there is one panel.
    fitted, refused = _fitted_and_refused(results_df, fit_input)
    split = bool(fitted) and bool(refused)

    ax_bw = ax_bw_lo = None
    if biomass_weighted is not None:
        # The second fit on the right, laid out by the same rule on its OWN
        # verdicts (the two fits can refuse different groups): its refused
        # groups' points under its fitted ones, or one panel.
        bw_fitted, bw_refused = _fitted_and_refused(
            biomass_weighted[0], biomass_weighted[2]
        )
        bw_split = bool(bw_fitted) and bool(bw_refused)
        fig = plt.figure(figsize=(17, 8 if split or bw_split else 6))
        left, right = fig.add_gridspec(1, 2, width_ratios=[10, 7], wspace=0.18)

        def _column(cell: Any, two: bool) -> tuple[Any, Any]:
            if not two:
                only = fig.add_subplot(cell)
                return only, only
            rows = cell.subgridspec(2, 1, hspace=0.12)
            top = fig.add_subplot(rows[0])
            top.tick_params(labelbottom=False)
            return top, fig.add_subplot(rows[1], sharex=top)

        ax, ax_lo = _column(left, split)
        ax_bw, ax_bw_lo = _column(right, bw_split)
    elif split:
        fig, (ax, ax_lo) = plt.subplots(
            2,
            1,
            figsize=(10, 8),
            sharex=True,
            gridspec_kw={"hspace": 0.12, "height_ratios": [1, 1]},
        )
    else:
        fig, ax = plt.subplots(figsize=(10, 6))
        ax_lo = ax

    def _axis_for(ch: str) -> Any:
        return ax_lo if (split and str(ch) in refused) else ax

    if not fit_input.empty:
        for ch in sorted(fit_input["channel"].dropna().unique()):
            if str(ch).lower() == "phase":
                continue
            d = fit_input[fit_input["channel"] == ch].sort_values(
                "chloramphenicol_concentration"
            )
            if d.empty:
                continue
            colour = channel_colour(style["colour"], ch)
            label = style["label"].get(ch, ch)
            sem = d["sem"].to_numpy(dtype=float)
            sigma = sem if np.isfinite(sem).all() else None
            _axis_for(ch).errorbar(
                d["chloramphenicol_concentration"] + style["off"].get(ch, 0),
                d["value"],
                yerr=sigma,
                fmt=style["marker"].get(ch, "o"),
                color=colour,
                markersize=8,
                capsize=4,
                label=f"{label} data",
            )

    if not curve_df.empty:
        for ch in sorted(curve_df["channel"].dropna().unique()):
            if str(ch).lower() == "phase":
                continue
            c = curve_df[curve_df["channel"] == ch].sort_values(
                "chloramphenicol_concentration"
            )
            colour = channel_colour(style["colour"], ch)
            label = style["label"].get(ch, ch)
            _axis_for(ch).plot(
                c["chloramphenicol_concentration"],
                c["value"],
                style["ls"].get(ch, "-"),
                color=colour,
                lw=2,
                label=f"{label} fit",
            )

    # Annotate fit parameters
    param_boxes = None
    boxes: list[tuple[str, str, bool]] = []
    if not results_df.empty:
        # Include the unconstrained fits: their curve IS drawn (the model
        # fitted; it is the parameter that is not pinned down), so omitting them
        # would leave a curve on the figure with no numbers and no reason.
        shown = results_df[
            results_df["status"].astype(str).str.startswith(("fit ok", "unconstrained"))
        ].reset_index(drop=True)
        for _, row in shown.iterrows():
            unconstrained = str(row.get("status", "")).startswith("unconstrained")
            ch = row["channel"]
            colour = channel_colour(style["colour"], ch)
            label = style["label"].get(ch, ch)
            # The extrapolation flags are stored in the CSV; showing them here
            # too keeps the figure from reading as measured what lies beyond the
            # highest dose applied. Each flag tags its own number, and a blank or
            # absent flag (an older table) draws no tag: IC50* past the top dose
            # says nothing about the half dose, which is never below it.
            extrap = (
                " (extrapolated)" if _flag_true(row.get("IC50_extrapolated")) else ""
            )
            half = row.get("half_inhibition_dose", float("nan"))
            half_extrap = (
                " (extrapolated)"
                if _flag_true(row.get("half_inhibition_dose_extrapolated"))
                else ""
            )
            half_text = (
                f"{half:.3g} "
                + _ci_text(
                    row.get("half_inhibition_dose_ci95_low", np.nan),
                    row.get("half_inhibition_dose_ci95_high", np.nan),
                )
                + half_extrap
                if np.isfinite(half)
                else "beyond the search range"
            )
            # The table's 95% CIs, not ± SE: they are profile intervals,
            # asymmetric and often open at the top.
            ic50_ci = _ci_text(
                row.get("IC50_ci95_low", np.nan), row.get("IC50_ci95_high", np.nan)
            )
            lam_ci = _ci_text(
                row.get("lambda0_star_ci95_low", np.nan),
                row.get("lambda0_star_ci95_high", np.nan),
            )
            text = (
                f"{label}  (95% CI)\n"
                f"IC50* (scale) = {row['IC50']:.3g} {ic50_ci}{extrap}\n"
                f"half-inhibition dose = {half_text}\n"
                f"λ0*/λ0 = {row['lambda0_star']:.3g} {lam_ci}\n"
                f"R² = {row['R2']:.3f}  RMSE = {row['RMSE']:.3f}"
            )
            if unconstrained:
                # R² alone reads as a good fit here — median 0.91 among these —
                # and the CI can look tight, so the box names the cause and the
                # number that earned the status.
                text += "\n" + _unconstrained_text(row)
            boxes.append((text, colour, unconstrained))
    if len(boxes) <= PARAMETER_BOXES_IN_PANEL_MAX:
        # A few boxes fit under the panel's top right, the range raised clear of
        # them once laid out. More are hung under the panels then:
        # five stacked boxes reached down over the curves and the top doses'
        # points, past where raising the range could clear them.
        param_boxes = _draw_parameter_boxes(fig, ax, boxes)

    # Every reference line says what it is. These two were drawn unlabelled while
    # the MIC threshold beside them carried a legend entry, so a reader met three
    # grey horizontals and could identify one (found 2026-08-19 by the user). The
    # y-axis is NORMALISED growth, so 1.0 is the level-0 baseline every channel
    # is scaled to and 0.5 is the half-baseline level whose crossing is the
    # half-inhibition dose — NOT the fitted IC50*, which is Greulich's
    # concentration scale and crosses 0.5 only when λ0* = 1.
    ax.axhline(1.0, color="grey", **_BASELINE_MARK, label=_BASELINE_LABEL)
    ax.axhline(
        0.5,
        color="grey",
        lw=0.8,
        ls="--",
        alpha=0.4,
        label="Half baseline (half-inhibition dose)",
    )
    if split:
        # The lower panel is normalised too, so 1.0 means the same thing there
        # and a reader needs it to see that the channel ROSE. The half-baseline
        # and MIC lines are properties of a fit and would be furniture without
        # one, so they stay on the fitted panel.
        ax_lo.axhline(1.0, color="grey", **_BASELINE_MARK, label=_BASELINE_LABEL)

    # MIC: threshold line + per-channel vertical marker at the model MIC.
    # Markers beyond the plotted x-range (extrapolated MICs) are left off the plot
    # to avoid distorting the axis — they remain in greulich_model_results.csv.
    x_plot_max = (
        float(curve_df["chloramphenicol_concentration"].max())
        if not curve_df.empty
        else None
    )
    ax.axhline(
        mic_threshold,
        color="grey",
        lw=0.8,
        ls="-.",
        alpha=0.5,
        label=f"MIC threshold ({mic_threshold:g})",
    )
    drew_mic_marker = False
    drew_provisional_marker = False
    mic_marks: list[tuple[Any, str]] = []
    if not results_df.empty and "mic_model" in results_df.columns:
        for _, row in results_df.iterrows():
            # A REFUSED fit's MIC is a diagnostic, not a potency — see the
            # result-usability contract. Drawing it put an ordinary MIC marker
            # on the channel whose refusal is the finding.
            usability = fit_usability(row.get("status"))
            if usability == "refused":
                continue
            mic = _usable_model_mic(row)
            if not np.isfinite(mic):
                continue
            if x_plot_max is not None and mic > x_plot_max:
                continue
            ch = row["channel"]
            provisional = usability == "provisional"
            ax.axvline(
                float(mic),
                color=channel_colour(style["colour"], ch),
                **(_MIC_PROVISIONAL_MARK if provisional else _MIC_MARK),
            )
            drew_mic_marker = True
            drew_provisional_marker = drew_provisional_marker or provisional
    if drew_mic_marker:
        # A neutral proxy: these verticals are coloured per channel, so a single
        # coloured swatch would name one channel for a mark that belongs to
        # several. The legend explains the STYLE; the colour is already keyed by
        # the fit lines above. Added only when one was actually drawn — an
        # extrapolated MIC is left off the plot, and a legend entry for a line
        # that is not there is the same lie as a missing one.
        from matplotlib.lines import Line2D

        mic_marks.append(
            (
                Line2D([], [], color="grey", **_MIC_MARK),
                "Model MIC (per channel)",
            )
        )
        if drew_provisional_marker:
            # A provisional MIC comes off a fit whose IC50 error spans zero. It
            # is drawn faintly so it cannot be mistaken for a measured one, and
            # the legend has to say which mark is which or the difference is
            # just an unexplained change of ink.
            mic_marks.append(
                (
                    Line2D([], [], color="grey", **_MIC_PROVISIONAL_MARK),
                    "Model MIC (provisional — IC50 unconstrained)",
                )
            )

    _apply_plot_style(
        ax,
        # With a lower panel the dose axis belongs to IT, or the label lands
        # between the two panels naming neither.
        xlabel="" if split else axis_label(axis),
        ylabel="Normalised growth rate",
        title="Two-parameter dose-response fit",
    )
    # Name each refusal in the legend that keys its points. Without this a
    # refused channel is a set of points with no curve, which reads as a fit
    # that failed rather than one the model was declined for.
    reasons = []
    declined = []  # refused outright (no curve), as opposed to provisional
    if not results_df.empty and "status" in results_df.columns:
        for _, row in results_df.iterrows():
            if str(row.get("channel")) in refused and row.get("status"):
                lbl = style["label"].get(row["channel"], row["channel"])
                reasons.append(
                    textwrap.fill(
                        f"{lbl}: {_status_on_figure(row['status'])}",
                        width=LEGEND_WRAP_CHARS,
                    )
                )
                if fit_usability(row.get("status")) == "refused":
                    declined.append(reasons[-1])
    # The reasons head the figure's one legend, as its title, so the two share
    # one box and cannot overlap. With a lower panel they name its
    # refused groups, whose points the legend keys (the panel's own
    # legend sat inside it, over its error bars, and a long group name ran it
    # onto the next panel). When NO channel fits there is no lower panel, and
    # the one panel used to show bare points with nothing saying why (
    # what the sparse gate leaves of a co-culture experiment, 2026-08-27).
    not_fitted = reasons if split else declined if not drew_mic_marker else []
    head = NOT_FITTED_REPORTED if ax_bw is not None else "Not fitted:"
    legend_title = f"{head}\n" + "\n".join(not_fitted) if not_fitted else None
    if split:
        _apply_plot_style(
            ax_lo,
            xlabel=axis_label(axis),
            ylabel="Normalised growth rate",
        )
    # What the bars are the spread OF — across dates, or across positions within
    # a single date. The two answer different questions and the figure must not
    # leave a reader guessing which one it is showing.
    basis = ""
    if not fit_input.empty and "sem_basis" in fit_input.columns:
        seen = sorted({str(b) for b in fit_input["sem_basis"].dropna().unique()})
        if seen:
            basis = f"error bars: SEM {', '.join(seen)}"
    second = _SecondFitPanel(False, {})
    if ax_bw is not None and biomass_weighted is not None:
        second = _draw_biomass_weighted_panel(
            ax_bw,
            ax_bw_lo,
            *biomass_weighted,
            reported_results=results_df,
            reported_curve=curve_df,
            style=style,
            axis=axis,
            dose_xlim=ax.get_xlim(),
        )
    if not split and ax_bw is None:
        # Not beside the second fit's panel: its grid sets its own spacing,
        # which `tight_layout` cannot lay out, so it only warned there and
        # moved nothing.
        fig.tight_layout()
    # After the layout, which sets the panel sizes the boxes are measured in.
    if param_boxes is not None:
        _clear_parameter_boxes(fig, ax, param_boxes)
    elif boxes:
        _hang_parameter_boxes_below(fig, ax_lo, boxes)
    # One legend for every panel, outside them all: inside, in a
    # lower corner, it covered the curves of a fit falling towards zero, and the
    # second fit's own legend did so in every kind of fit figure. The second
    # panel draws the same groups in the same colours, markers and line styles,
    # so the entries name both; only its dash-dot-dot reported-rate curve is its own.
    # The refused groups' points on the lower panel are keyed here too; its
    # baseline is the upper panel's, named once.
    handles, labels = ax.get_legend_handles_labels()
    if split:
        for handle, label in zip(*ax_lo.get_legend_handles_labels(), strict=True):
            if label not in labels:
                handles.append(handle)
                labels.append(label)
    # A group only the second fit accepted has its curve there alone: without
    # its own entry, its points were keyed and its curve was not.
    for ch, line in second.fit_lines.items():
        name = style["label"].get(ch, ch)
        if f"{name} fit" not in labels:
            handles.append(line)
            labels.append(f"{name} fit (second fit only)")
    for handle, label in mic_marks:
        handles.append(handle)
        labels.append(label)
    if second.drew_reported:
        from matplotlib.lines import Line2D

        handles.append(Line2D([], [], color="grey", **_REPORTED_FIT_MARK))
        labels.append("Fit to the reported rate (second fit's panel)")
    # A label wider than the reasons is wrapped to them, so a long group name
    # (a level of 166 characters) makes the legend taller, never the figure
    # thousands of pixels wider.
    ax.legend(
        handles,
        wrap_labels(labels),
        fontsize=9,
        title=legend_title,
        title_fontsize=8,
        alignment="left",
    )
    # The right is the one side free in every layout: a lower panel of refused
    # groups below, the second fit's panel to the right, the parameter boxes
    # under the panels when there are many.
    legend_beside_panels(ax, panels=(ax, ax_lo, ax_bw, ax_bw_lo))
    # The basis joins the stamped foot caption (below any run-wide note): a text
    # of its own in the corner ran into the caption once it wrapped.
    with active_footnote(wrap_footnote(fig, basis)):
        _save_figure_atomic(fig, out_dir / filename, dpi=PLOT_DPI, bbox_inches="tight")
    plt.close(fig)


def _parameter_box_grid(
    fig: Any, boxes: list[tuple[str, str, bool]], room: float, *, first_right: bool
) -> Any:
    """The parameter boxes packed into as many columns as ``room`` (display
    units) holds: one row when it fits, else a grid, the last row short. A
    box wider than ``room`` on its own has its lines wrapped to it, so no box
    runs past its panel.

    ``boxes`` is ``(text, colour, provisional)`` per group. Each keeps its
    group's colour, and a provisional one its dashed edge. ``first_right``
    puts the first group at the top right (the boxes inside the panel),
    else at the top left (the grid under the panels, read left to right).
    """
    from matplotlib.offsetbox import HPacker, PaddedBox, TextArea, VPacker

    def _framed(text: str, colour: str, provisional: bool) -> Any:
        return PaddedBox(
            TextArea(text, textprops={"color": colour, "fontsize": 8}),
            # 0.3 × the 8 pt font: the padding the boxes had as text bboxes.
            pad=2.4,
            draw_frame=True,
            patch_attrs={
                # Opaque, as the second fit's note is: a reference line under
                # a box ran through its numbers.
                "facecolor": "white",
                "edgecolor": colour,
                # The frame's units are pixels, so the corner the boxes had as
                # text bboxes (0.3 × 8 pt) is converted at the saving dpi.
                "boxstyle": f"round,pad=0,rounding_size={2.4 * PLOT_DPI / 72:g}",
                # Dashed edge, so the box reads as provisional at a glance
                # without disturbing the group's colour key.
                "linestyle": "--" if provisional else "-",
            },
        )

    def _row(row: list[tuple[str, str, bool]]) -> Any:
        # HPacker packs left to right, so a row that starts at the right is
        # reversed.
        ordered = list(reversed(row)) if first_right else row
        return HPacker(
            children=[_framed(*b) for b in ordered], align="top", pad=0, sep=4
        )

    def _grid(columns: int) -> Any:
        rows = [boxes[i : i + columns] for i in range(0, len(boxes), columns)]
        packer = (
            _row(rows[0])
            if len(rows) == 1
            else VPacker(
                children=[_row(row) for row in rows],
                align="right" if first_right else "left",
                pad=0,
                sep=4,
            )
        )
        packer.set_figure(fig)  # measured before it is added, so it needs the dpi
        return packer

    renderer = fig.canvas.get_renderer()

    def _width(box: tuple[str, str, bool]) -> float:
        framed = _framed(*box)
        framed.set_figure(fig)
        return float(framed.get_bbox(renderer).width)

    def _within_room(box: tuple[str, str, bool]) -> tuple[str, str, bool]:
        # A box is as wide as its longest line, and one column is as narrow as
        # the grid gets, so a box wider than the room ran past its panel: under
        # the panels, beneath the second fit's dose-axis labels; inside, over
        # its own y-axis labels. Its lines are wrapped to the room,
        # narrower until it fits; only the line breaks change.
        text, colour, provisional = box
        width = _width(box)
        if width <= room:
            return box
        lines = text.splitlines()
        chars = max(int(max(map(len, lines)) * room / width), 1)
        while True:
            wrapped = "\n".join(
                line if len(line) <= chars else textwrap.fill(line, chars)
                for line in lines
            )
            if chars <= 12 or _width((wrapped, colour, provisional)) <= room:
                return wrapped, colour, provisional
            chars -= max(1, chars // 20)

    boxes = [_within_room(box) for box in boxes]
    # As many columns as the room holds: one row when it fits, else a grid,
    # filled into a second column and on when there are more boxes than one
    # column holds.
    packer = None
    for columns in range(len(boxes), 0, -1):
        packer = _grid(columns)
        if columns == 1 or packer.get_bbox(renderer).width <= room:
            break
    return packer


def _draw_parameter_boxes(fig: Any, ax: Any, boxes: list[tuple[str, str, bool]]) -> Any:
    """The fit figure's per-group parameter boxes, inside the panel.

    ``boxes`` is ``(text, colour, provisional)`` per group, the first drawn
    rightmost. They were placed at a fixed axes-fraction stride whatever their
    width, so a wide box (an unconstrained group's ``IC50* not constrained``
    line) covered its neighbour's left half. They are packed from
    their measured extents instead (`_parameter_box_grid`), under the panel's
    top-right corner. Returns the anchored artist, for `_clear_parameter_boxes`,
    or None when nothing is drawn. Up to `PARAMETER_BOXES_IN_PANEL_MAX` boxes
    are drawn here; more go under the panels (`_hang_parameter_boxes_below`).
    """
    if not boxes:
        return None
    from matplotlib.offsetbox import AnchoredOffsetbox

    renderer = fig.canvas.get_renderer()
    packer = _parameter_box_grid(
        fig, boxes, 0.96 * ax.get_window_extent(renderer).width, first_right=True
    )
    anchored = AnchoredOffsetbox(
        loc="upper right",
        child=packer,
        pad=0.0,
        borderpad=0.0,
        frameon=False,
        bbox_to_anchor=(0.98, 0.97),
        bbox_transform=ax.transAxes,
    )
    ax.add_artist(anchored)
    return anchored


def _hang_parameter_boxes_below(
    fig: Any, ax: Any, boxes: list[tuple[str, str, bool]]
) -> None:
    """The parameter boxes in a grid under the panel ``ax``, below its dose
    axis label, as wide as the panel, the first group top left.

    Called once the layout is set, since the boxes hang from the panel's drawn
    extent. The figure grows at the foot to hold them, every panel keeping its
    size in inches, so the foot caption stamped at save is placed under them
    rather than over them.
    """
    from matplotlib.offsetbox import AnchoredOffsetbox

    renderer = fig.canvas.get_renderer()
    packer = _parameter_box_grid(
        fig, boxes, ax.get_window_extent(renderer).width, first_right=False
    )
    below = ax.get_tightbbox(renderer).y0 - 6.0  # under the dose axis label
    y = ax.transAxes.inverted().transform((0.0, below))[1]
    anchored = AnchoredOffsetbox(
        loc="upper left",
        child=packer,
        pad=0.0,
        borderpad=0.0,
        frameon=False,
        bbox_to_anchor=(0.0, y),
        bbox_transform=ax.transAxes,
    )
    # Unclipped, so the panel's drawn extent counts the boxes: the foot
    # caption measures that extent to find its room.
    anchored.set_clip_on(False)
    ax.add_artist(anchored)
    _grow_foot(fig, anchored.get_window_extent(renderer).y0)


def _grow_foot(fig: Any, bottom: float) -> None:
    """Make the figure taller at its foot until something hung under a panel,
    whose lowest edge is ``bottom`` (display units), is on it. Every panel
    keeps its size in inches."""
    margin = 4.0  # px, at the figure's own dpi
    if bottom >= margin:
        return
    grow = (margin - bottom) / fig.dpi
    height = float(fig.get_figheight())
    for panel in fig.axes:
        pos = panel.get_position(original=True)
        panel.set_position(
            [
                pos.x0,
                (pos.y0 * height + grow) / (height + grow),
                pos.width,
                pos.height * height / (height + grow),
            ]
        )
    fig.set_figheight(height + grow)


def _clear_parameter_boxes(fig: Any, ax: Any, anchored: Any) -> None:
    """Raise the panel's top until no plotted point under the boxes is covered.

    The boxes are a fixed size under the top-right corner, so a tall one (two
    stacked, or the half-height upper panel of a split figure) landed on the
    points and error bars there. Only what is drawn in data
    coordinates beneath the boxes' horizontal span counts: points, cap ends and
    the fitted curves; the reference lines are furniture and stay under them.
    A box taller than four fifths of the panel cannot be cleared this way, so
    the scale is left alone.
    """
    renderer = fig.canvas.get_renderer()
    _raise_range_clear_of(ax, anchored.get_window_extent(renderer), max_share=0.8)


def _raise_range_clear_of(ax: Any, box: Any, *, max_share: float) -> bool:
    """Raise ``ax``'s top until nothing plotted lies under ``box``, a drawn
    extent (display units) that stays put near the panel's top. False, the
    range left alone, when the box takes ``max_share`` of the panel or more.
    """
    import numpy as np

    # The share of the panel left below the box, less a little air.
    bottom = ax.transAxes.inverted().transform((box.x0, box.y0))[1] - 0.02
    if bottom <= 1.0 - max_share:
        return False
    tops: list[float] = []
    for line in ax.lines:
        if line.get_transform() is not ax.transData:
            continue
        xy = np.column_stack(
            [
                np.asarray(line.get_xdata(), dtype=float),
                np.asarray(line.get_ydata(), dtype=float),
            ]
        )
        xy = xy[np.isfinite(xy).all(axis=1)]
        if not len(xy):
            continue
        x_disp = ax.transData.transform(xy)[:, 0]
        under = (x_disp >= box.x0) & (x_disp <= box.x1)
        tops.extend(xy[under, 1].tolist())
    lo, hi = ax.get_ylim()
    if tops and (max(tops) - lo) / (hi - lo) > bottom:
        ax.set_ylim(lo, lo + (max(tops) - lo) / bottom)
    return True


def _place_comparison_note(ax: Any, lowest: Any, text: str) -> None:
    """The second fit's IC50* comparison (and its refusals), placed where it
    covers nothing plotted: under the panel's top right with the range raised
    clear of it, or, taller than `COMPARISON_NOTE_MAX_SHARE` of the panel, under
    the dose axis label of ``lowest``, the column's bottom panel (``ax`` itself
    when the column has one).

    Placed by its DRAWN extent. The headroom was once a guess per line of text,
    so a note of long group names lay over the points and curves.
    Call it once the panel is styled: styling moves the range.
    """
    fig = ax.figure
    look: dict[str, Any] = {
        "va": "top",
        "fontsize": 8,
        "color": "0.25",
        # Opaque: a reference line under the note would run through its text.
        "bbox": {"facecolor": "white", "edgecolor": "0.8", "boxstyle": "round,pad=0.3"},
    }

    def _drawn(note: Any) -> Any:
        renderer = fig.canvas.get_renderer()
        note.update_bbox_position_size(renderer)
        return note.get_bbox_patch().get_window_extent(renderer)

    note = ax.text(0.98, 0.97, text, transform=ax.transAxes, ha="right", **look)
    if _raise_range_clear_of(ax, _drawn(note), max_share=COMPARISON_NOTE_MAX_SHARE):
        return
    note.remove()
    frame = 0.3 * 8 * fig.dpi / 72  # px: the note's frame stands off its text
    x = ax.get_window_extent().x0 + frame
    y = lowest.get_tightbbox(fig.canvas.get_renderer()).y0 - 6.0 - frame
    note = ax.text(
        *ax.transAxes.inverted().transform((x, y)),
        text,
        transform=ax.transAxes,
        ha="left",
        **look,
    )
    _grow_foot(fig, _drawn(note).y0)


class _SecondFitPanel(NamedTuple):
    """What the figure's one legend keys from the second fit's panel."""

    #: Whether a reported-rate curve was drawn over a group.
    drew_reported: bool
    #: group -> its fit curve on the panel.
    fit_lines: dict[str, Any]


def _draw_biomass_weighted_panel(
    ax: Any,
    ax_refused: Any,
    results_df: Any,
    curve_df: Any,
    fit_input: Any,
    *,
    reported_results: Any,
    reported_curve: Any,
    style: dict[str, dict],
    axis: GroupAxis | None,
    dose_xlim: tuple[float, float] | None = None,
) -> _SecondFitPanel:
    """Draw the SECOND fit's panel: the Greulich model on the biomass-weighted rate.

    A channel this fit accepted or left ``unconstrained`` is drawn as points and curve.
    The REPORTED fit's curve goes over it dash-dot-dot in the same colour, so the
    overlap shows the agreement. 1.0 is each channel's drug-free baseline.

    A refused channel is drawn as its points alone, on ``ax_refused``, and the note
    names it with its reason (user, 2026-12-19). ``ax_refused`` is a lower
    panel when the fit accepted some groups and refused others, else ``ax``. On one axis
    a rebound far above baseline would flatten the fitted curves.

    With no point to draw, the panel takes ``dose_xlim``, the reported panel's dose
    range. It draws no legend, because the figure's one legend names its
    groups. Returns what that legend keys from it: whether a
    reported-rate curve was drawn, and each group's fit curve.
    """
    import numpy as np

    shown: list[str] = []
    refused: list[str] = []
    drew_reported = False
    fit_lines: dict[str, Any] = {}

    def _points(panel: Any, ch: str) -> bool:
        if fit_input is None or fit_input.empty:
            return False
        d = fit_input[fit_input["channel"].astype(str) == ch].sort_values(
            "chloramphenicol_concentration"
        )
        if d.empty:
            return False
        sem = d["sem"].to_numpy(dtype=float)
        panel.errorbar(
            d["chloramphenicol_concentration"] + style["off"].get(ch, 0),
            d["value"],
            yerr=sem if np.isfinite(sem).all() else None,
            fmt=style["marker"].get(ch, "o"),
            color=channel_colour(style["colour"], ch),
            markersize=7,
            capsize=3,
            label=f"{style['label'].get(ch, ch)} data (biomass-weighted)",
        )
        return True

    drew_points = False
    if results_df is not None and not results_df.empty:
        for _, row in results_df.iterrows():
            ch = str(row["channel"])
            if ch.lower() == "phase":
                continue
            status = str(row.get("status", ""))
            label = style["label"].get(ch, ch)
            if status.startswith(("fit ok", "unconstrained")):
                shown.append(ch)
            else:
                refused.append(f"{label}: {_status_on_figure(status) or 'not fitted'}")
                drew_points = _points(ax_refused, ch) or drew_points
    for ch in shown:
        colour = channel_colour(style["colour"], ch)
        label = style["label"].get(ch, ch)
        drew_points = _points(ax, ch) or drew_points
        if curve_df is not None and not curve_df.empty:
            c = curve_df[curve_df["channel"].astype(str) == ch].sort_values(
                "chloramphenicol_concentration"
            )
            (line,) = ax.plot(
                c["chloramphenicol_concentration"],
                c["value"],
                style["ls"].get(ch, "-"),
                color=colour,
                lw=2,
                label=f"{label} fit (biomass-weighted)",
            )
            if not c.empty:
                fit_lines[ch] = line
        if reported_curve is not None and not reported_curve.empty:
            r = reported_curve[reported_curve["channel"].astype(str) == ch]
            if not r.empty:
                r = r.sort_values("chloramphenicol_concentration")
                ax.plot(
                    r["chloramphenicol_concentration"],
                    r["value"],
                    color=colour,
                    **_REPORTED_FIT_MARK,
                    label=f"{label} fit (reported rate)",
                )
                drew_reported = True
    ax.axhline(1.0, color="grey", **_BASELINE_MARK, label=_BASELINE_LABEL)
    ax.axhline(
        0.5,
        color="grey",
        lw=0.8,
        ls="--",
        alpha=0.4,
        label="Half baseline (half-inhibition dose)",
    )
    if ax_refused is not ax:
        # What its points are a multiple of, as on the reported fit's own.
        ax_refused.axhline(1.0, color="grey", **_BASELINE_MARK, label=_BASELINE_LABEL)
    if not shown and not drew_points and dose_xlim is not None:
        ax.set_xlim(dose_xlim)

    def _ic50(frame: Any, ch: str, *, cause: bool) -> str:
        if frame is None or frame.empty:
            return "—"
        row = frame[frame["channel"].astype(str) == ch]
        if row.empty or not np.isfinite(float(row.iloc[0]["IC50"])):
            return "—"
        r = row.iloc[0]
        text = f"{float(r['IC50']):.3g} " + _ci_text(
            r.get("IC50_ci95_low", np.nan), r.get("IC50_ci95_high", np.nan)
        )
        if str(r.get("status", "")).startswith("unconstrained"):
            # The cause once, for this panel's own fit; the reported fit's is in
            # its parameter box on the left.
            text += (
                f", not constrained ({_unconstrained_causes(r)})"
                if cause
                else ", not constrained"
            )
        return text

    lines = [
        f"{style['label'].get(ch, ch)}: IC50* {_ic50(results_df, ch, cause=True)}; "
        f"reported {_ic50(reported_results, ch, cause=False)}"
        for ch in shown
    ]
    if refused:
        lines += [NOT_FITTED_SECOND, *refused]
    if not shown and not refused:
        lines = ["No channel to fit on the biomass-weighted rate"]
    lines = [w for line in lines for w in textwrap.wrap(line, 58) or [""]]
    _apply_plot_style(
        # With a lower panel the dose axis is that one's.
        ax,
        xlabel=axis_label(axis) if ax_refused is ax else "",
        ylabel="Normalised growth rate",
        title="Second fit — biomass-weighted rate",
    )
    if ax_refused is not ax:
        _apply_plot_style(
            ax_refused, xlabel=axis_label(axis), ylabel="Normalised growth rate"
        )
    _place_comparison_note(ax, ax_refused, "\n".join(lines))
    return _SecondFitPanel(drew_reported, fit_lines)


def decorate_output_name(
    base: str,
    *,
    metric: str | None = None,
    split: str | None = None,
    scope: str | None = None,
) -> str:
    """``<base>_<metric-token>[_<scope>]_<split>.ext`` — the repo-wide output naming form.

    ``scope`` is the analysis scope (``whole_chamber``, ``interface_5um``) of a
    single-experiment fit, between the metric and the split like every scoped
    analysis; ``None`` — a study or a hand-given table, which
    has no scope — leaves the name as it was.

    ORDER MATTERS and is set by what `plots/` already does: the descriptor comes
    first, then the qualifier, then the split. Leading with the metric
    (`all_windows_greulich_model_fit_starveddrug.png`) sorts every file by trajectory
    instead of by what it shows, and buries the subject.

    growth_model used to write UN-TOKENED names (``greulich_model_fit.png``), which
    is why `reanalyse` had to separate the two trajectories with an extra
    ``growth_model/<metric>/`` directory level *above* the split subdirs — a tree
    shape no other analysis has. Tokening the filename the way `significance`
    already does (``growth_rate_all_windows_anova_results_starveddrug.csv``) lets the
    directory level go, so growth_model matches ``<analysis>/<split>/`` like
    everything else.

    Args:
        base: The undecorated file name, extension included (e.g.
            `greulich_model_fit.png`).
        metric: The metric column the file shows; `None` adds no metric token.
        split: The split label; sanitised into the suffix, `None` or empty adds none (an
            unsplit run).
        scope: The analysis scope; `None` adds none.
    """
    p = Path(base)
    # The shared doors: the metric token, the scope, then the
    # split through `split_file_suffix` (sanitised, `""` for an unsplit run).
    stem = name_with_metric(p.stem, metric)
    if scope:
        stem = f"{stem}{scope_file_suffix(scope)}"
    return stem + split_file_suffix(split) + p.suffix


def _plot_mic_bar(
    results_df: Any,
    style: dict[str, dict],
    out_dir: Path,
    filename: str = "mic_per_channel.png",
    axis: GroupAxis | None = None,
) -> bool:
    """Per-channel MIC bar chart: model MIC (solid) and data-driven MIC (hatched)
    with 95% CI error bars. Returns True when a plot was written.

    **A REFUSED fit contributes no model bar.** Its `mic_model` is finite only as
    a diagnostic (the result-usability contract above), and a solid bar is the
    figure's own word for "this is the potency" — so a channel refused for a
    rebound was reported here as if its MIC had been measured. An UNCONSTRAINED fit still gets a bar, drawn hollow, because
    its estimate is provisional rather than absent. The data-driven MIC is
    independent of the model fit and is unaffected by either.
    """
    _ensure_mpl_agg()
    import matplotlib.pyplot as plt
    import numpy as np
    from matplotlib.patches import Patch

    if results_df.empty:
        return False
    has_data = "mic_data" in results_df.columns

    rows = [
        r
        for _, r in results_df.iterrows()
        if str(r["channel"]).lower() != "phase"
        and (
            np.isfinite(_usable_model_mic(r))
            or (has_data and np.isfinite(r.get("mic_data", float("nan"))))
        )
    ]
    if not rows:
        return False
    provisional = [fit_usability(r.get("status")) == "provisional" for r in rows]

    def _yerr(vals: list[float], los: list[Any], his: list[Any]) -> Any:
        # A whisker is a length, never negative. A censored MC interval can lie
        # wholly above its estimate (lower bound at the search ceiling),
        # and a negative whisker raised inside matplotlib and failed
        # the whole metric; that side is said in words below.
        lo = [
            max(v - lo_i, 0.0) if (np.isfinite(v) and np.isfinite(lo_i)) else 0.0
            for v, lo_i in zip(vals, los, strict=False)
        ]
        hi = [
            max(hi_i - v, 0.0) if (np.isfinite(v) and np.isfinite(hi_i)) else 0.0
            for v, hi_i in zip(vals, his, strict=False)
        ]
        return np.array([lo, hi])

    share = max(_TICK_WRAP_MIN_CHARS, _TICK_ROW_CHARS // len(rows))
    labels = wrap_labels(
        [style["label"].get(r["channel"], r["channel"]) for r in rows], share
    )
    colours = [channel_colour(style["colour"], r["channel"]) for r in rows]
    x = np.arange(len(rows))

    model = [_usable_model_mic(r) for r in rows]
    model_err = _yerr(
        model,
        [r.get("mic_model_ci95_low", np.nan) for r in rows],
        [r.get("mic_model_ci95_high", np.nan) for r in rows],
    )
    # Hollow = provisional. A filled bar and an empty one are distinguishable
    # at a glance; a legend entry alone would not be.
    face = ["none" if p else c for c, p in zip(colours, provisional, strict=True)]

    # The figure grows taller by the wrapped labels' extra lines, so they do
    # not squeeze the bars into a strip, and wider only by a word longer than a
    # bar's share, so neighbouring labels do not meet.
    widest = max(len(line) for label in labels for line in label.split("\n"))
    tallest = max(label.count("\n") + 1 for label in labels)
    fig, ax = plt.subplots(
        figsize=(
            7 * max(1.0, widest / share),
            5 + _TICK_LINE_IN * max(0, tallest - _TICK_LINES_IN_FIGURE),
        )
    )
    if has_data:
        data = [float(r.get("mic_data", np.nan)) for r in rows]
        data_err = _yerr(
            data,
            [r.get("mic_data_ci95_low", np.nan) for r in rows],
            [r.get("mic_data_ci95_high", np.nan) for r in rows],
        )
        w = 0.38
        ax.bar(
            x - w / 2,
            model,
            w,
            yerr=model_err,
            capsize=4,
            color=face,
            edgecolor=colours,
            linewidth=1.4,
        )
        ax.bar(
            x + w / 2,
            data,
            w,
            yerr=data_err,
            capsize=4,
            color=colours,
            hatch="///",
            alpha=0.55,
        )
        handles = [
            Patch(facecolor="#777", label="Model MIC"),
            Patch(facecolor="#777", hatch="///", alpha=0.55, label="Data MIC"),
        ]
        if any(provisional):
            handles.append(
                Patch(
                    facecolor="none",
                    edgecolor="#777",
                    label="Model MIC provisional (IC50 unconstrained)",
                )
            )
        ax.legend(handles=handles, fontsize=9)
    else:
        ax.bar(
            x,
            model,
            0.6,
            yerr=model_err,
            capsize=4,
            color=face,
            edgecolor=colours,
            linewidth=1.4,
        )
        if any(provisional):
            ax.legend(
                handles=[
                    Patch(facecolor="#777", label="Model MIC"),
                    Patch(
                        facecolor="none",
                        edgecolor="#777",
                        label="Model MIC provisional (IC50 unconstrained)",
                    ),
                ],
                fontsize=9,
            )

    # An upper bound past the search ceiling is +inf in the table,
    # and a lower bound can sit above the estimate: `_yerr` draws no
    # whisker for either, so say so instead of letting the bar read as tightly
    # bounded around its own value.
    model_x = x - 0.19 if has_data else x
    for xi, v, r in zip(model_x, model, rows, strict=True):
        lo = float(r.get("mic_model_ci95_low", np.nan))
        hi = float(r.get("mic_model_ci95_high", np.nan))
        if not np.isfinite(v):
            continue
        words = []
        if np.isfinite(lo) and lo > v:
            words.append(f"CI from {lo:g}")
        if np.isfinite(hi) and hi < v:
            words.append(f"CI up to {hi:g}")
        if np.isinf(hi):
            words.append("no upper bound")
        if words:
            ax.annotate(
                "↑ " + ", ".join(words),
                (xi, v),
                xytext=(0, 4),
                textcoords="offset points",
                ha="center",
                fontsize=8,
            )

    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    _apply_plot_style(
        ax,
        xlabel="Channel",
        ylabel=f"MIC ({unit})" if (unit := dose_unit(axis)) else "MIC",
        title="Minimum inhibitory concentration (95% CI)",
    )
    fig.tight_layout()
    _save_figure_atomic(fig, out_dir / filename, dpi=PLOT_DPI, bbox_inches="tight")
    plt.close(fig)
    return True


def _plot_single(
    axis: GroupAxis | None,
    df: Any,
    proc: Any,
    style: dict[str, dict],
    out_dir: Path,
    fname: str,
    ylabel: str,
    *,
    norm: bool = False,
    metric: str = "growth_rate",
) -> None:
    _ensure_mpl_agg()
    import matplotlib.pyplot as plt

    # The normalised view goes through the FIT's own input (`_normalised_group`),
    # not through `proc` + a pooled baseline — see that helper for the 12.9%
    # this was worth on a five-replicate study.
    grp = _normalised_group(df, metric) if norm else proc(df)
    if grp.empty:
        return

    fig, ax = plt.subplots(figsize=(8, 5))
    ymin, ymax = _draw_dose_series(grp, style, ax)
    _fit_y_window(ax, ymin, ymax)
    _apply_plot_style(ax, xlabel=axis_label(axis), ylabel=ylabel)
    fig.tight_layout()
    # Beside the panel, as on the fit figure: inside, a long group name's
    # wrapped legend sat over the points.
    handles, labels = ax.get_legend_handles_labels()
    ax.legend(handles, wrap_labels(labels), fontsize=9)
    legend_beside_panels(ax, panels=(ax,))
    _save_figure_atomic(fig, out_dir / fname, dpi=PLOT_DPI, bbox_inches="tight")
    plt.close(fig)


#: Names this runner no longer writes HERE. Two reasons, one glob list:
#: `growth_rates_*` belongs to `growth_movies` alone (the same filename in TWO
#: directories, built from different rows); the whole growth-rate
#: SUMMARY family (`normalized_*`, every `multi_*`) moved to the shared `plots/`
#: because it shows a growth rate, not a fit, and leaving the old copy beside
#: the model would show two answers to one question with nothing saying which is
#: current — which is exactly what a study tree did on the first pass.
_SUPERSEDED_PLOT_GLOBS: tuple[str, ...] = (
    "growth_rates_*.png",
    "normalized_growth_rates_*.png",
    "multi_*.png",
)


def _clear_superseded_plots(out_dir: Path, *, summary_moved: bool = True) -> None:
    """Remove the pre-2026-08-19 spellings from this runner's own directory.

    Runs BEFORE the plots are written, and every name this runner still writes
    into ``out_dir`` is prefixed ``greulich_``, which none of the globs match — so it cannot delete what this run just produced. The
    normalised family now lands in ``plots/``, a different directory, so its
    glob here reaches only the pre-move copy. Narrow by construction; nothing a
    user keeps here is touched.

    ``summary_moved=False`` is the single-directory layout (``plots_dir`` unset
    or equal to ``out_dir``): there the summary family is CURRENT, so a second
    metric's call deleted the first metric's figures. Only the
    names this layout no longer writes are cleared then.
    """
    patterns = _SUPERSEDED_PLOT_GLOBS if summary_moved else ("growth_rates_*.png",)
    for pattern in patterns:
        for stale in Path(out_dir).glob(pattern):
            with contextlib.suppress(OSError):
                stale.unlink()


def _clear_legacy_summary(plots_dir: Path) -> None:
    """back-compat: remove the normalised family and its record from
    ``<scope>/plots/[<split>/]``, where this runner wrote them until the
    figures moved to ``growth_model/<split>/``.

    Only names growth_analysis (the directory's owner) never writes: it draws
    ``growth_rates_*``, ``PosNN_*`` and the agreement figures there.
    """
    if not plots_dir.is_dir():
        return
    for pattern in _LEGACY_PLOTS_GLOBS:
        for stale in plots_dir.glob(pattern):
            with contextlib.suppress(OSError):
                stale.unlink()


def _clear_fit_outputs(split_dir: Path, *, split: str, scope: str | None) -> int:
    """Remove a split's fit files from ``growth_model/<split>/``, every metric's,
    but not the growth-rate summary family; return how many went. The skip
    path's clear: the fit is not made there, the figures are.

    With a ``scope``, only the files carrying that scope's token before the
    split's (the suffix `decorate_output_name` gives them) and the split's
    record: one experiment's scope tables fitted by path share one directory,
    and fitting one scope must not delete another's fit. Un-tokened
    files are left. Without a scope (a study, a table outside any experiment's
    analysis directory), every file: a scope-less table whose fit would land
    in an experiment's analysis directory never gets here
    (`unscoped_table_refusal`).
    """
    removed = 0
    keep = {p for g in _SUMMARY_FAMILY_GLOBS for p in split_dir.glob(g)}
    if scope:
        suffix = scope_file_suffix(scope) + split_file_suffix(split)
        mine = [
            f
            for f in split_dir.iterdir()
            if f.stem.endswith(suffix) or f.name == JOB_MANIFEST_NAME
        ]
    else:
        mine = list(split_dir.iterdir())
    for f in mine:
        if f.is_file() and f not in keep:
            with contextlib.suppress(OSError):
                f.unlink()
                removed += 1
    return removed


def _call_output_names(
    metric: str, *, split: str | None, scope: str | None
) -> list[str]:
    """Every file ONE `run_growth_model` call (one metric, split and scope) may
    write into its directory: the fit's names, the biomass-weighted table and the
    summary family. The writers and the clears below read the same two tuples."""
    name = partial(decorate_output_name, metric=metric, split=split, scope=scope)
    names = [name(base) for base in (*_FIT_NAMES, *_SUMMARY_NAMES)]
    weighted = BIOMASS_WEIGHTED_METRICS.get(metric)
    if weighted is not None:
        names.append(name("greulich_model_results.csv", metric=weighted))
    return names


def _clear_metric_outputs(
    resolved_out: Path,
    *,
    metric: str,
    scope: str | None,
    drawn: Iterable[str | None] = (),
) -> list[Path]:
    """Remove ``metric``'s outputs from every split slot under ``resolved_out``
    that this run does not draw into; return what went.

    A slot is the root (``None``, the unsplit layout) or a subdirectory, whose
    name is the split token the writer used for it. ``drawn`` holds the tokens
    this run writes (each such call clears its own names first), so a whole-table
    skip passes nothing and a rerun on fewer splits passes the ones it kept.

    THIS metric's and scope's exact names only (`_call_output_names`): another
    metric's figures share these directories and are a valid result. A subdirectory left empty is removed, as an empty split
    directory reads like a fit that produced nothing.
    """
    root = Path(resolved_out)
    if not root.is_dir():
        return []
    keep = {sanitize_split_label(t) if t else None for t in drawn}
    slots: list[tuple[str | None, Path]] = [(None, root)]
    slots += sorted(
        (d.name, d) for d in root.iterdir() if d.is_dir() and not d.is_symlink()
    )
    removed: list[Path] = []
    for token, folder in slots:
        if token in keep:
            continue
        require_within(folder, root)
        for fname in _call_output_names(metric, split=token, scope=scope):
            path = folder / fname
            if path.is_file() and not path.is_symlink():
                with contextlib.suppress(OSError):
                    path.unlink()
                    removed.append(path)
        if folder != root:
            with contextlib.suppress(OSError):
                folder.rmdir()  # only when nothing else is left in it
    return removed


def _report_cleared(
    removed: list[Path], reason: str, progress_callback: ProgressCallback | None
) -> None:
    """Say which earlier outputs a run removed and why: a file that vanishes
    unexplained reads like a lost one."""
    if not removed:
        return
    logger.info(
        "Removed %d earlier growth_model output(s) (%s): %s",
        len(removed),
        reason,
        ", ".join(str(p) for p in removed),
    )
    _emit(
        progress_callback,
        f"  Removed {len(removed)} earlier output(s) of this metric ({reason})",
    )


def _splits_left_alone(
    config: Mapping[str, Any] | None, df: Any, resolved_out: Path
) -> list[str]:
    """The split folders a clear here must not touch: the splits the experiment
    configures that this table does not hold.

    `growth_analysis.selected_splits` narrows a run, and the narrowed run
    rewrites `growth_data.csv` with the selected splits only, so a split absent
    from the table may simply not have been asked for; its earlier fit is then
    unknown, not stale. Only a split the experiment no longer
    configures is gone. A study (``config`` None) has no such declaration: its
    aggregate carries every split its members have. An unreadable split
    declaration leaves every existing split folder alone.
    """
    if config is None:
        return []
    try:
        configured = [name for name, _s, _e in _resolve_split_ranges(config)]
    except ValueError:
        root = Path(resolved_out)
        return [d.name for d in root.iterdir() if d.is_dir()] if root.is_dir() else []
    # Compared as folder tokens: growth_analysis writes `split_label` as the
    # sanitised token (`starveddrug`), the config keeps the typed name (`starvedDrug`),
    # and a held split read as "left alone" keeps a stale fit.
    held = set()
    if "split_label" in getattr(df, "columns", ()):
        held = {
            sanitize_split_label(str(v).strip())
            for v in df["split_label"].dropna().unique()
        }
    return [name for name in configured if sanitize_split_label(name) not in held]


def _plot_bw(
    df: Any,
    style: dict[str, dict],
    out_dir: Path,
    metric: str = "growth_rate",
    filename: str = "greulich_growth_rates_bw.png",
    axis: GroupAxis | None = None,
) -> None:
    """Box-and-whisker of the distribution the Greulich fit is taken over.

    Named for this runner, not `growth_rates_bw.png`: `growth_movies` writes a
    figure of that name from ONE experiment's `growth_data.csv` per split, x
    taken from the bound axis, for each metric (the signed one first). This one is over
    `unified_growth_data.csv` — CROSS-DATE — under whichever `--metric` was asked
    for, keyed on the numeric dose column the fit requires. Sharing
    `plot_growth_rate_boxplot` makes the two look identical, which is exactly why
    one name for both hid that they are different figures.
    """
    df = df.copy()
    df["channel_label"] = df["channel"].map(style["label"]).fillna(df["channel"])
    palette = {
        style["label"].get(ch, ch): channel_colour(style["colour"], ch)
        for ch in df["channel"].unique()
    }

    # Shared dose-response BW plot (also used by growth_movies); growth_model look:
    # "tight" bbox, no zero line. `axis` labels the figure after the BOUND factor
    # ([INV-22]); `legend_title` because seaborn titles the legend with the COLUMN
    # name (`channel_label`) — visible only by looking at the output ([INV-23]).
    if not plot_growth_rate_boxplot(
        df,
        out_dir / filename,
        x_col="chloramphenicol_concentration",
        y_col=metric,
        hue_col="channel_label",
        palette=palette,
        axis=axis,
        title=f"Growth-rate distribution per {axis_title_suffix(axis)}",
        legend_title="Channel",
        bbox_inches="tight",
    ):
        logger.warning("seaborn not available; skipping box-and-whisker plot")


def _plot_multi(
    axis: GroupAxis | None,
    df: Any,
    proc: Any,
    style: dict[str, dict],
    out_dir: Path,
    fname: str,
    ylabel: str,
    *,
    norm: bool = False,
    alpha: float = 0.35,
    metric: str = "growth_rate",
) -> None:
    """Overlay per-replicate traces (semi-transparent) + bold average.

    One trace per ACQUISITION, not per calendar date (`_replicate_key`): two
    instruments on one day are two replicates everywhere else in this runner,
    and drawing them as one trace under an average that counted them as two is
    a figure that contradicts its own fit.
    """
    _ensure_mpl_agg()
    import matplotlib.pyplot as plt

    reps = _replicate_key(df)
    labels = sorted(reps.unique())
    if len(labels) < 2:
        return

    # The normalised view divides each replicate by ITS OWN baseline, which is
    # what the fit does — `_normalised_group`.
    if norm:
        per_date = [_normalised_group(df[reps == r], metric) for r in labels]
        avg = _normalised_group(df, metric)
    else:
        per_date = [proc(df[reps == r]) for r in labels]
        # The bold curve is the mean of the replicate curves beside it.
        # Positions are media-coupled TECHNICAL replicates and the acquisition is the
        # unit, as in `_replicate_means` and `_normalised_group`. Averaging every
        # POSITION row (`proc`, `_dose_summary`) would weight an acquisition by its
        # position count. The per-replicate traces do use it, because they are
        # position-level by construction.
        avg = proc(_replicate_means(df, metric))

    # NOTHING to draw is not a blank figure. On a categorical axis with no
    # zero-dose level the normalised frames all come back empty, and this used to
    # save an empty pair of axes anyway — a figure asserting a dose-response was
    # measured, which is exactly the empty-panel failure the categorical-axis
    # rules ban. Measured 2026-09-12: one study's Species arm (bound to
    # Species, whose levels are strain pairings) got 28 blank
    # `multi_normalized_growth_rates_*` files this way.
    if avg.empty and all(p.empty for p in per_date):
        logger.info(
            "Skipping %s: no normalisable data on this axis (a normalised view "
            "needs a zero-dose level to divide by)",
            fname,
        )
        return

    fig, ax = plt.subplots(figsize=(8, 5))
    ymin, ymax = float("inf"), float("-inf")
    for p in per_date:
        if p.empty:
            continue
        ymn, ymx = _draw_dose_series(p, style, ax, alpha=alpha, suffix=" (rep)")
        ymin, ymax = min(ymin, ymn), max(ymax, ymx)
    if not avg.empty:
        ymn, ymx = _draw_dose_series(avg, style, ax, suffix=" (avg)")
        ymin, ymax = min(ymin, ymn), max(ymax, ymx)

    if ymin < ymax:
        _fit_y_window(ax, ymin, ymax)
    _apply_plot_style(ax, xlabel=axis_label(axis), ylabel=ylabel)
    fig.tight_layout()
    # Deduplicate legend entries; the legend hangs beside the panel, as on the
    # fit figure: inside, a long group name's wrapped legend sat over the
    # points.
    handles, labels = ax.get_legend_handles_labels()
    seen: dict[str, Any] = {}
    for h, lbl in zip(handles, labels, strict=False):
        seen.setdefault(lbl, h)
    ax.legend(seen.values(), wrap_labels(seen.keys()), fontsize=9)
    legend_beside_panels(ax, panels=(ax,))
    _save_figure_atomic(fig, out_dir / fname, dpi=PLOT_DPI, bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def run_growth_model(
    df: Any,
    out_dir: Path,
    *,
    expt_config: str | None = None,
    metric: str = "growth_rate",
    mic_threshold: float = DEFAULT_MIC_THRESHOLD,
    progress_callback: ProgressCallback | None = None,
    axis: GroupAxis | None = None,
    split_label: str | None = None,
    plots_dir: Path | None = None,
    fit: bool = True,
    scope: str | None = None,
) -> dict[str, Any]:
    """Run the full growth model analysis on one growth table.

    ``df`` must contain position, channel, growth_rate,
    ``chloramphenicol_concentration`` and date.

    With ``fit=False`` only the summary figures are drawn. A split without the drug gets
    no fit but still gets these figures: they show whether the chambers were alike
    before the drug.

    ``axis`` defaults to None (the Cm wording), because a table pooled over experiments
    has no single bound factor. A caller with one experiment should always pass it, or
    another dose is mislabelled.

    Returns a stats dict with keys plots_written, fit_status and mic.

    Args:
        df: The growth table of one split and one scope, with the columns above; not
            modified. Several splits in ``split_label`` raise `ValueError`
            (`refuse_pooled_splits`).
        out_dir: The directory every fit table and figure of this call is written to
            (created if needed).
        expt_config: The experiment type (preset name or `ExperimentStyle`) that names
            and colours each channel; `None` labels the role not declared. A study's
            identity record wins.
        metric: The growth-rate column to fit; a frame without it raises `ValueError`.
        mic_threshold: The inhibition cutoff for the model and data MIC, as a fraction
            of the drug-free baseline.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
        axis: The bound dose factor, for the figures' axis labels.
        split_label: The split this frame is, carried into every file name; `None` for
            an unsplit run.
        plots_dir: Where the summary figures go; `None` puts them in `out_dir`.
        fit: `False` draws only the summary figures and fits nothing.
        scope: The analysis scope, carried into every file name.
    """
    import pandas as pd

    # One dose curve over two splits is a curve over two media.
    refuse_pooled_splits(df)
    out_dir = Path(out_dir)
    style = _figure_style(df, expt_config)
    # Every output carries its metric and (when split) its split, so the two
    # trajectories coexist in ONE directory — see decorate_output_name.
    name = partial(decorate_output_name, metric=metric, split=split_label, scope=scope)

    # Ensure numeric types
    df = df.copy()
    # The rows that also pass the 40-cell sensitivity gate ride on the gated frame
    # as a marker (so both went through one preparation); split them off here.
    sensitivity_df = None
    if SENSITIVITY_KEEP_COLUMN in df.columns:
        survives = df[SENSITIVITY_KEEP_COLUMN].fillna(False).astype(bool)
        sensitivity_df = df[survives].drop(columns=[SENSITIVITY_KEEP_COLUMN]).copy()
        df = df.drop(columns=[SENSITIVITY_KEEP_COLUMN])
    df["date"] = df["date"].astype(str)
    df["chloramphenicol_concentration"] = pd.to_numeric(
        df["chloramphenicol_concentration"], errors="coerce"
    )
    if metric not in df.columns:
        raise ValueError(
            f"Growth data missing metric column {metric!r}; "
            f"available: {sorted(df.columns)}"
        )
    df = df.dropna(subset=["chloramphenicol_concentration", metric])
    # Whether the 40-cell baseline moves any channel's: said on the normalised
    # figures. The tables carry the numbers.
    baseline_moves = baselines_differ(
        level0_baselines(df, metric),
        level0_baselines(sensitivity_df, metric)
        if sensitivity_df is not None
        else None,
    )

    # ONE acquisition-count contract for the whole runner. `date.nunique()` was the odd
    # one out: `_replicate_key` (the fit, `_plot_multi`, `_replicate_means` and the
    # study path) has counted date+microscope since the two-instrument baseline fix,
    # so two instruments on ONE calendar date produced `n_dates = 2` inside the fit
    # while the caller reported one replicate and scheduled no `multi_*` figure at all.
    # `_plot_multi` had already been corrected; its caller kept it out of reach.
    n_dates = int(_replicate_key(df).nunique())
    multi = n_dates > 1
    _emit(
        progress_callback,
        f"growth_model: {n_dates} replicate(s), expt_config={expt_config!r}",
    )

    plots: list[str] = []
    mic_summary: dict[str, dict[str, float]] = {}
    fit_status: dict[str, str] = {}

    if fit:
        plots, mic_summary, fit_status = _fit_and_plot(
            df,
            out_dir,
            style=style,
            metric=metric,
            name=name,
            mic_threshold=mic_threshold,
            axis=axis,
            progress_callback=progress_callback,
            split_label=split_label,
            summary_moved=(
                plots_dir is not None
                and Path(plots_dir).resolve() != Path(out_dir).resolve()
            ),
            multi=multi,
            sensitivity_df=sensitivity_df,
            baseline_moves=baseline_moves,
        )

    return _summary_plots(
        df,
        out_dir,
        plots_dir,
        style=style,
        metric=metric,
        name=name,
        axis=axis,
        multi=multi,
        n_dates=n_dates,
        plots=plots,
        mic_summary=mic_summary,
        fit_status=fit_status,
        mic_threshold=mic_threshold,
        progress_callback=progress_callback,
        baseline_moves=baseline_moves,
    )


def _fit_and_plot(
    df: Any,
    out_dir: Path,
    *,
    style: dict[str, dict],
    metric: str,
    name: Any,
    mic_threshold: float,
    axis: GroupAxis | None,
    progress_callback: ProgressCallback | None,
    summary_moved: bool = True,
    split_label: str | None = None,
    multi: bool = True,
    sensitivity_df: Any = None,
    baseline_moves: bool = False,
) -> tuple[list[str], dict[str, dict[str, float]], dict[str, str]]:
    """The model's own outputs: the Greulich fit, its table, the MIC figures.

    Split out of ``run_growth_model`` so a split the dose does not reach can be
    given the summary figures WITHOUT it — the fit is the only part that needs a
    dose, and gating the figures on it silently cost `rich`/`poor` every plot.
    """

    plots: list[str] = []

    # The fit's outputs are CONDITIONAL — no usable fit, no MIC bar; nothing to
    # fit, no table — so a rerun that now writes fewer of them (the sparse gate
    # refusing a fit that the ungated data allowed) must not leave
    # the previous run's copy beside the new result. This call's exact names only.
    for stale in _FIT_NAMES:
        (Path(out_dir) / name(stale)).unlink(missing_ok=True)
    weighted = BIOMASS_WEIGHTED_METRICS.get(metric)
    if weighted is not None:
        (Path(out_dir) / name("greulich_model_results.csv", metric=weighted)).unlink(
            missing_ok=True
        )

    # --- Greulich fit + MIC ---
    _emit(progress_callback, "  Fitting Greulich model")
    results_df, curve_df = _fit_with_data_mic(df, metric, mic_threshold)
    fit_input = _build_fit_input(df, metric)
    if not results_df.empty:
        # The dose-0 mean the normaliser divided by, and at 40 cells per frame:
        # columns on the rows, no refit.
        results_df, _ = with_baseline_columns(results_df, df, sensitivity_df, metric)

    # --- The SECOND fit, on the biomass-weighted rate ---
    # Beside the reported fit, never instead of it: its own table, and one panel
    # in the fit figure. Not a twin of the summary figures — those stay on the
    # reported rate alone.
    second = _biomass_weighted_second_fit(
        df,
        metric,
        mic_threshold=mic_threshold,
        name=name,
        out_dir=out_dir,
        progress_callback=progress_callback,
        sensitivity_df=sensitivity_df,
    )
    if second is not None:
        plots.append(second[3])

    mic_summary: dict[str, Any] = {}
    if not results_df.empty:
        with active_footnote(_BASELINE_FOOTNOTE if baseline_moves else None):
            _plot_greulich(
                axis,
                results_df,
                curve_df,
                fit_input,
                style,
                out_dir,
                mic_threshold=mic_threshold,
                filename=name("greulich_model_fit.png"),
                biomass_weighted=second[:3] if second is not None else None,
            )
        plots.append(name("greulich_model_fit.png"))
        _emit(progress_callback, f"  Saved {name('greulich_model_fit.png')}")

        if _plot_mic_bar(
            results_df, style, out_dir, filename=name("mic_per_channel.png"), axis=axis
        ):
            plots.append(name("mic_per_channel.png"))
            _emit(progress_callback, f"  Saved {name('mic_per_channel.png')}")

        save_csv_atomic(
            out_dir / name("greulich_model_results.csv"),
            _as_written(results_df, df),
            index=False,
        )
        plots.append(name("greulich_model_results.csv"))

        for _, r in results_df.iterrows():
            # `mic_model` is the USABLE one: a refused fit reports NaN here, and
            # the channel keeps its entry with the verdict attached rather than
            # disappearing — "not a measurement" and "not attempted" are
            # different answers. The raw number stays in the CSV.
            usability = fit_usability(r.get("status"))
            mic_summary[str(r["channel"])] = {
                "mic_model": _usable_model_mic(r),
                "mic_data": float(r.get("mic_data", float("nan")))
                if "mic_data" in results_df.columns
                else float("nan"),
                "status": str(r.get("status", "")),
                "mic_model_usability": usability,
            }

    fit_status = (
        results_df.set_index("channel")["status"].to_dict()
        if not results_df.empty
        else {}
    )

    # Bind the metric so the bar/box plots use the chosen trajectory (not a
    # hardcoded growth_rate); the proc helpers aggregate that column.
    _stats = partial(_dose_summary, metric=metric)
    _emit(progress_callback, "  Generating growth-rate plots")
    _clear_superseded_plots(out_dir, summary_moved=summary_moved)
    # Across replicates only (user, 2026-10-18). Over ONE
    # experiment these are growth_analysis's `growth_rates_*` figures again, from
    # the same table but without its sparse-channel gate, so a stage run no longer
    # draws them; a study's fit (`growth-model --base-dir <study>`) still does. `greulich_`
    # because `growth_rates[_<metric>].png` is growth_analysis' filename in `plots/`.
    if multi:
        _plot_single(
            axis,
            df,
            _stats,
            style,
            out_dir,
            name("greulich_growth_rates.png"),
            "Growth rate (h⁻¹)",
        )
        _plot_bw(
            df,
            style,
            out_dir,
            metric,
            filename=name("greulich_growth_rates_bw.png"),
            axis=axis,
        )
        plots += [
            name("greulich_growth_rates.png"),
            name("greulich_growth_rates_bw.png"),
        ]
    return plots, mic_summary, fit_status


def _fit_with_data_mic(df: Any, metric: str, mic_threshold: float) -> tuple[Any, Any]:
    """``fit_greulich`` plus the data-driven MIC merged into its table — the one
    route both the reported fit and the biomass-weighted second fit take."""
    results_df, curve_df = fit_greulich(df, metric, mic_threshold=mic_threshold)
    # Data-driven MIC (per-date → mean ± 95% CI) merged into the per-channel table
    # alongside the model MIC already in results_df.
    data_mic = _compute_data_mic(df, metric, mic_threshold)
    if not results_df.empty and not data_mic.empty:
        results_df = results_df.merge(data_mic, on="channel", how="left")
        # A non-monotone channel gets no MIC of any kind: the model MIC is already
        # NaN (fit refused), and the data-driven MIC would be just as misleading
        # for a dose-response that isn't monotone-decreasing (item 3). Suppress it
        # so mic_per_channel.png doesn't report an auxotroph "MIC".
        if "monotonic" in results_df.columns:
            non_mono = ~results_df["monotonic"].fillna(True).astype(bool)
            for col in ("mic_data", "mic_data_ci95_low", "mic_data_ci95_high"):
                if col in results_df.columns:
                    results_df.loc[non_mono, col] = float("nan")
    return results_df, curve_df


def _biomass_weighted_second_fit(
    df: Any,
    metric: str,
    *,
    mic_threshold: float,
    name: Any,
    out_dir: Path,
    progress_callback: ProgressCallback | None,
    sensitivity_df: Any = None,
) -> tuple[Any, Any, Any, str] | None:
    """Fit the Greulich model to the BIOMASS-WEIGHTED twin of ``metric``.

    Returns ``(results, curve, fit_input, table_name)`` with the table written as
    ``greulich_model_results_<sign>_biomass_weighted[_<scope>][_<split>].csv``, or None with
    the reason logged: ``metric`` has no twin (it is one already), the input
    predates the column, or no row carries it. The literature's growth laws and
    the Greulich model are built on the bulk MASS rate (Scott 2010, Greulich
    2015); the per-window mean the reported fit uses is neither mass nor number,
    so this second fit is the one whose estimand matches the model's
    (as the biomass-weighted rate's notes argue). The reported fit
    stays the headline.
    """
    weighted = BIOMASS_WEIGHTED_METRICS.get(metric)
    if weighted is None:
        return None
    if weighted not in df.columns or not df[weighted].notna().any():
        _emit(
            progress_callback,
            f"  No {weighted} in the input (growth_data.csv predates it — re-run "
            "growth_analysis); the biomass-weighted second fit is skipped",
        )
        return None
    sub = df.dropna(subset=[weighted])
    results, curve = _fit_with_data_mic(sub, weighted, mic_threshold)
    if results.empty:
        _emit(progress_callback, "  Biomass-weighted second fit: nothing to fit")
        return None
    sens_sub = (
        sensitivity_df.dropna(subset=[weighted])
        if sensitivity_df is not None and weighted in sensitivity_df.columns
        else None
    )
    results, _ = with_baseline_columns(results, sub, sens_sub, weighted)
    # The caller's namer (split and scope bound), with the WEIGHTED metric.
    table = name("greulich_model_results.csv", metric=weighted)
    save_csv_atomic(out_dir / table, _as_written(results, sub), index=False)
    _emit(progress_callback, f"  Saved {table} (biomass-weighted second fit)")
    return results, curve, _build_fit_input(sub, weighted), table


def _summary_plots(
    df: Any,
    out_dir: Path,
    plots_dir: Path | None,
    *,
    style: dict[str, dict],
    metric: str,
    name: Any,
    axis: GroupAxis | None,
    multi: bool,
    n_dates: int,
    plots: list[str],
    mic_summary: dict[str, dict[str, float]],
    fit_status: dict[str, str],
    mic_threshold: float,
    progress_callback: ProgressCallback | None,
    baseline_moves: bool = False,
) -> dict[str, Any]:
    """The growth-rate SUMMARY family, beside the fit (``plots_dir`` unset).

    Paths come back ABSOLUTE and in their own key: the caller prefixes
    ``plots_written`` with the split directory it passed as ``out_dir``, and a
    library caller may still send these to another directory.

    On a STUDY (more than one replicate) each family also gets a ``multi_``
    counterpart — every replicate's own curve, thin and semi-transparent, under
    the bold mean with its error bars. The box-plot counterpart is taken over the
    per-replicate MEANS rather than every position, because the replicate is the
    unit: a box over positions answers "how variable were the chambers", which is
    not the question a cross-experiment figure is asked.
    """
    _stats = partial(_dose_summary, metric=metric)
    norm_dir = Path(plots_dir) if plots_dir is not None else out_dir
    norm_dir.mkdir(parents=True, exist_ok=True)
    summary: list[str] = []

    def _record(fname: str) -> None:
        if (norm_dir / fname).is_file():
            summary.append(str(norm_dir / fname))

    # Every name below is CONDITIONAL (the `multi_` family on more than one
    # replicate, all four on a drug-free group), so a rerun that draws fewer must
    # not leave the previous run's copy beside the new result: a study rebuilt on
    # one replicate kept three-replicate figures naming dates it no
    # longer had. This call's exact names only: a glob here deleted another
    # metric's figures once.
    cleared = [
        fname
        for fname in (name(base) for base in _SUMMARY_NAMES)
        if (norm_dir / fname).is_file()
    ]
    for fname in cleared:
        (norm_dir / fname).unlink(missing_ok=True)

    # A split with no drug-free group cannot be normalised — say so rather than
    # writing nothing, which reads exactly like a stage that was never run.
    if _normalised_group(df, metric).empty:
        reason = (
            "no drug-free (dose 0) group in this split, so there is nothing to "
            "normalise against"
        )
        logger.info("Skipping the normalised figures: %s", reason)
        _emit(progress_callback, f"  Skipping normalised figures — {reason}")
        if cleared:
            _emit(
                progress_callback,
                f"  Removed the earlier run's {', '.join(cleared)} (not drawn: "
                f"{reason})",
            )
        return {
            "plots_written": plots,
            "normalised_plots": summary,
            "fit_status": fit_status,
            "n_dates": n_dates,
            "mic": mic_summary,
            "mic_threshold": mic_threshold,
            "normalised_skipped": reason,
        }

    # The normalised family says when its baseline moves at 40 cells per frame;
    # the numbers are in the fit table's baseline columns.
    with active_footnote(_BASELINE_FOOTNOTE if baseline_moves else None):
        _plot_single(
            axis,
            df,
            _stats,
            style,
            norm_dir,
            name("normalized_growth_rates.png"),
            "Normalised growth rate",
            norm=True,
            metric=metric,
        )
    _record(name("normalized_growth_rates.png"))

    if multi:
        _emit(
            progress_callback,
            f"  Generating mean-over-replicate plots ({n_dates} replicates)",
        )
        _plot_multi(
            axis,
            df,
            _stats,
            style,
            norm_dir,
            name("multi_growth_rates.png"),
            "Growth rate (h⁻¹)",
            metric=metric,
        )
        with active_footnote(_BASELINE_FOOTNOTE if baseline_moves else None):
            _plot_multi(
                axis,
                df,
                _stats,
                style,
                norm_dir,
                name("multi_normalized_growth_rates.png"),
                "Normalised growth rate",
                norm=True,
                metric=metric,
            )
        _plot_bw(
            _replicate_means(df, metric),
            style,
            norm_dir,
            metric,
            filename=name("multi_growth_rates_bw.png"),
            axis=axis,
        )
        for fname in _MULTI_SUMMARY_NAMES:
            _record(name(fname))
    else:
        gone = [f for f in cleared if f in {name(b) for b in _MULTI_SUMMARY_NAMES}]
        if gone:
            _emit(
                progress_callback,
                f"  Removed the earlier run's {', '.join(gone)} (not drawn: "
                f"{n_dates} replicate)",
            )

    # A split whose fit was skipped or refused leaves an EMPTY `growth_model/`
    # subdirectory behind, which reads as a fit that produced nothing rather
    # than one that was never attempted. Remove it; a directory that still holds
    # anything is untouched.
    if norm_dir != out_dir and out_dir.is_dir():
        with contextlib.suppress(OSError):
            out_dir.rmdir()

    _emit(
        progress_callback,
        f"  Done — {len(plots)} output(s) in {out_dir}"
        + (
            f", {len(summary)} summary figure(s) in {norm_dir}"
            if norm_dir != out_dir
            else ""
        ),
    )
    return {
        "plots_written": plots,
        "normalised_plots": summary,
        "fit_status": fit_status,
        "n_dates": n_dates,
        "mic": mic_summary,
        "mic_threshold": mic_threshold,
    }


def _replicate_means(df: Any, metric: str) -> Any:
    """One row per (replicate, channel, dose) — the unit a study's box is over.

    Positions are media-coupled technical replicates, so a box drawn over them
    on a cross-experiment figure shows chamber-to-chamber spread where the
    reader is asking about experiment-to-experiment spread.
    """
    out = (
        df.assign(_replicate=_replicate_key(df))
        .groupby(
            ["_replicate", "channel", "chloramphenicol_concentration"], as_index=False
        )[metric]
        .mean()
    )
    return out.assign(date=out["_replicate"])


def splits_with_dose(
    labels: list[str], config: Mapping[str, Any] | None
) -> tuple[list[str], list[str]]:
    """Split the label list into (fit these, skip these) by where the dose applies.

    ``analysis.factors.dose_splits`` declares the splits that hold the drug. Splits can
    be sequential media switches (``baseline`` → ``starved`` → ``starvedDrug``) with the
    drug only in the last. Outside it, a position's dose label only says which block of
    positions it is in, and an IC50 fitted to it describes the noise between positions.

    The declaration is read, never inferred from a split's name. When ``dose_splits`` is
    empty or absent, every split is fitted.

    Matching ignores case, because configs say ``starvedDrug`` while the data's
    ``split_label`` is ``starveddrug``.

    Args:
        labels: The split labels found in the data, as the table spells them.
        config: The experiment config (the loaded `friendchip_config.json`) or `None`;
            only `analysis.factors.dose_splits` is read, and `None` or no declaration
            keeps every split.
    """
    declared = _declared_dose_splits(config)
    if not declared:
        return list(labels), []
    keep = [lab for lab in labels if _split_token(lab) in declared]
    return keep, [lab for lab in labels if lab not in keep]


def _declared_dose_splits(config: Mapping[str, Any] | None) -> list[str]:
    """``analysis.factors.dose_splits`` as split tokens, through the one resolver
    (``factors.dose_splits``); ``[]`` when undeclared."""
    return list(dose_splits(config))


def _split_token(label: Any) -> str:
    """A split label as the declaration spells it (``sanitize_split_label``)."""
    return sanitize_split_label(str(label)) or ""


def _member_dose_splits(source_file: Any) -> list[str] | None:
    """One aggregate row's own experiment's ``dose_splits``, or ``None``.

    ``growth_aggregate`` writes ``source_file`` = the member's
    ``<experiment>/Growth_rates_analysis/<scope>/growth_data.csv``, so the member's
    config — and with it its dose declaration — is reachable from a study
    aggregate with no new column. ``None`` means that member declares nothing,
    which is NOT the same as declaring no splits.
    """
    if source_file is None:
        return None
    text = str(source_file).strip()
    if not text or text.lower() == "nan":
        return None
    for parent in list(Path(text).parents)[:3]:
        cfg = member_config(parent)
        if cfg is None:
            continue
        # Unreadable comes back `{}` (warned by the reader): declares nothing.
        return _declared_dose_splits(cfg) or None
    return None


def splits_with_dose_across_members(
    labels: list[str], df: Any, config: Mapping[str, Any] | None
) -> tuple[list[str], list[str], dict[str, str]]:
    """``(fit these, skip these, {skipped label: reason})``, also for a study's table.

    A study has no experiment config, so each member's own declaration of
    ``analysis.factors.dose_splits`` is read through the ``source_file`` column.

    A declaration on the config passed in decides alone. Otherwise, per split:

    * No contributing member declares: fit.
    * Every declaring member includes the split: fit.
    * Every declaring member excludes it: skip, because the dose is not there.
    * They disagree: skip, and name the disagreement. The drug is present in one
      experiment and absent in another, and the two cannot be averaged.

    Args:
        labels: The split labels found in the data.
        df: The growth table, possibly of several experiments. Its `split_label` and
            `source_file` columns name each row's member; without them every split is
            kept.
        config: The experiment config, or `None` for a study; a config that declares
            `analysis.factors.dose_splits` decides alone.
    """
    if _declared_dose_splits(config):
        keep, skip = splits_with_dose(labels, config)
        return (
            keep,
            skip,
            {
                lab: "the config's analysis.factors.dose_splits does not list it"
                for lab in skip
            },
        )
    if (
        df is None
        or "split_label" not in getattr(df, "columns", ())
        or "source_file" not in getattr(df, "columns", ())
    ):
        return list(labels), [], {}

    cache: dict[str, list[str] | None] = {}

    def _for(src: Any) -> list[str] | None:
        key = str(src)
        if key not in cache:
            cache[key] = _member_dose_splits(src)
        return cache[key]

    keep: list[str] = []
    skip: list[str] = []
    reasons: dict[str, str] = {}
    for label in labels:
        sub = df[df["split_label"].astype(str).str.strip() == label]
        members = sorted({str(s) for s in sub["source_file"].dropna().unique()})
        applies = {
            m
            for m in members
            if (d := _for(m)) is not None and _split_token(label) in d
        }
        excludes = {
            m
            for m in members
            if (d := _for(m)) is not None and _split_token(label) not in d
        }
        if excludes and applies:
            skip.append(label)
            reasons[label] = (
                f"{len(applies)} contributing experiment(s) declare the dose "
                f"applies in {label!r} and {len(excludes)} declare it does not; "
                "a split cannot be fitted where the members disagree about "
                "whether the drug is present"
            )
        elif excludes:
            skip.append(label)
            reasons[label] = (
                "every contributing experiment declares (analysis.factors."
                f"dose_splits) that the dose does not apply in {label!r}"
            )
        else:
            keep.append(label)
    return keep, skip, reasons


def _dose_levels_for_fit(
    root: Path, config: dict[str, Any] | None
) -> tuple[dict[int, Any], GroupAxis | None]:
    """``({position: level}, axis)`` for the factor bound to the **dose** role.

    A Greulich curve is a dose-response, so the values on its x axis must come
    from the ``dose`` binding. ``build_group_map`` and ``group_axis`` are the
    ``group_by`` role BY DEFINITION (`_helpers/factors.py`), and this loader used
    them — so a supported config binding ``group_by=Medium`` and
    ``dose=Antibiotic_uM`` passed the stage's dose gate (which asks ``dose_axis``)
    and then mapped MEDIUM NAMES into the dose column, to be skipped as
    categorical; and a numeric ``group_by`` carrying a zero would have been
    FITTED in the declared dose's place, with every message still naming
    ``analysis.factors.dose``.

    ``group_by`` remains the fallback when NO dose role is bound — the
    single-axis design every legacy experiment has, where the two roles are the
    same factor — and the substitution is logged rather than made silently.
    """
    table = load_factors(root, config)
    dose_factor = table.role("dose")
    if dose_factor is not None:
        axis = dose_axis(root, config)
        if axis is None:
            # Bound but not a usable dose axis (categorical, or constant). Keep
            # the levels so the gate below refuses with the RIGHT reason instead
            # of reporting "no dose column"; the label names the declared factor.
            axis = axis_from_factor_name(dose_factor.name, numeric=False)
        return {int(k): v for k, v in dose_factor.values.items()}, axis
    group = table.role("group_by")
    if group is not None:
        logger.info(
            "No factor is bound to analysis.factors.dose; fitting the grouping "
            "factor %r, which is the single-axis design (bind `dose` explicitly "
            "if the two differ)",
            group.name,
        )
    return build_group_map(root, config), group_axis(root, config)


def iter_channel_entries(
    section: Mapping[str, Any] | None,
) -> list[tuple[str | None, str, Any]]:
    """``(split, channel, value)`` for a `fit_status` or `mic` map of either shape.

    `run_from_paths` returns a flat ``{channel: value}`` for an unsplit experiment and
    ``{split: {channel: value}}`` for a split one, and nothing in the result says which.
    Read it through this function: code that assumes the flat shape reports a split
    experiment's fits as skipped.

    A split's value is a map of channels. A channel's value is a status string or a MIC
    record. Each entry is checked on its own, so a result that mixes a skipped split
    with a fitted one is read correctly.

    Args:
        section: The `fit_status` or `mic` map of a `run_from_paths` result, flat or
            split-nested; `None` gives an empty list.
    """
    entries: list[tuple[str | None, str, Any]] = []
    for key, value in (section or {}).items():
        if isinstance(value, Mapping) and not _is_mic_record(value):
            for channel, inner in value.items():
                entries.append((str(key), str(channel), inner))
        else:
            entries.append((None, str(key), value))
    return entries


class OutputDirNamedLikeScope(ValueError):
    """A fit by path was given an output directory inside a directory named
    like a scope; nothing was read further, written or removed."""


def _where(target: Path, root: Path) -> str:
    """``target`` named against the analysis directory it is in or below."""
    return (
        f"{root} is an experiment's analysis directory"
        if Path(target) == root
        else f"{target} lies inside {root}, an experiment's analysis directory"
    )


def scope_named_output_refusal(out_root: Path) -> str | None:
    """Why an output directory named like a scope is refused, or ``None``.

    ``out_root`` is the directory a fit by path writes its ``growth_model/``
    under (``--output-dir``). Named like a scope it is, in an experiment, the
    growth_model stage's tree: the same file names, checked against a record
    this command does not write, so the command never writes there, and `run_from_paths` refuses it alike.

    Args:
        out_root: The directory whose ``growth_model/`` the fit would write to.
    """
    name = Path(out_root).name
    if not is_scope(name):
        return None
    return (
        f"--output-dir is named like a scope ('{name}'), and that directory's "
        f"{OUTPUT_DIR_NAME}/ belongs to the growth_model stage. Give the "
        "experiment's analysis directory, or one not named like a scope. "
        "Nothing was written or removed."
    )


def unscoped_table_refusal(
    data_path: Path, out_root: Path | None = None, *, has_scope_column: bool
) -> str | None:
    """Why a growth table given by path is refused, or ``None`` when it is not.

    A table with no scope (no ``scope`` column, and a directory that is not a
    scope directory) is fitted into ``growth_model/`` under un-tokened names,
    and in a split without a dose its clear removes every fit file there. In an
    experiment's analysis directory that folder holds the fits of the scope
    tables fitted by path, so a fit that would be written there, or anywhere
    below it (a scope directory's ``growth_model/`` included), is
    refused before anything is read further, written or removed. A
    table sitting there and fitted into a directory outside it is not.

    Args:
        data_path: The growth table given by path.
        out_root: The directory whose ``growth_model/`` the fit would write
            to; ``None`` is the table's own directory.
        has_scope_column: Whether the table carries a ``scope`` column; a table
            that does is fitted per scope and is never refused here.
    """
    data_path = Path(data_path)
    # The shared door decides; the target is only for the message.
    root = unscoped_analysis_root(
        data_path, out_root, has_scope_column=has_scope_column
    )
    if root is None:
        return None
    target = Path(out_root) if out_root is not None else data_path.parent
    here = data_path.parent
    return (
        f"{data_path.name} carries no scope (no '{SCOPE_COLUMN}' column, and "
        f"{here.name}/ is not a scope directory), and {_where(target, root)}. "
        f"{OUTPUT_DIR_NAME}/ there holds the scope tables' fits, which this would "
        "mix with. Nothing was written or removed. Give a scope's own table "
        f"(--growth-data {growth_data_csv(root, WHOLE_CHAMBER)}), or an "
        "--output-dir outside the experiment's analysis directory."
    )


def scoped_table_refusal(
    data_path: Path, out_root: Path | None = None, *, has_scope_column: bool
) -> str | None:
    """Why a table with a ``scope`` column given by path is refused, or
    ``None`` when it is not.

    Such a table (an aggregate) is fitted per scope into
    ``<root>/<scope>/growth_model/``, and each scope it does not carry has this
    metric's earlier fits removed there. When ``<root>`` is an experiment's
    analysis directory those are the growth_model stage's own fits, under the
    same names and checked against a record this command does not write, so
    the fit is refused before anything is written or removed, as a scope-named
    ``--output-dir`` is; so is a ``<root>`` anywhere
    below one.

    Args:
        data_path: The growth table given by path.
        out_root: The directory each scope's ``growth_model/`` would go under
            (``--output-dir``); ``None`` is the table's analysis root.
        has_scope_column: Whether the table carries a ``scope`` column; a
            table that does not is never refused here.
    """
    data_path = Path(data_path)
    # The shared door decides; the target is only for the message.
    root = scoped_analysis_root(data_path, out_root, has_scope_column=has_scope_column)
    if root is None:
        return None
    target = Path(out_root) if out_root is not None else table_home(data_path)
    return (
        f"{data_path.name} carries a '{SCOPE_COLUMN}' column, so each scope is "
        f"fitted into <dir>/<scope>/{OUTPUT_DIR_NAME}/, and {_where(target, root)}. "
        "That would replace or remove the growth_model stage's own fits. "
        "Nothing was written or removed. Give an --output-dir outside "
        "the experiment's analysis directory."
    )


def _is_mic_record(value: Mapping[str, Any]) -> bool:
    """A per-channel MIC record, as against a split's ``{channel: record}`` map."""
    return any(k in value for k in ("mic_model", "mic_data"))


def run_from_paths(
    data_path: Path,
    cm_path: Path | None = None,
    out_dir: Path | None = None,
    *,
    expt_config: str | None = None,
    metric: str = "growth_rate",
    mic_threshold: float = DEFAULT_MIC_THRESHOLD,
    progress_callback: ProgressCallback | None = None,
    config: dict[str, Any] | None = None,
    source_dir: Path | None = None,
    scope: str | None = None,
    positions: Collection[int] | None = None,
    gate: ReplicateGate | None = None,
) -> dict[str, Any]:
    """Load a growth table from disk and run `run_growth_model` on it.

    The table is ``unified_growth_data.csv``, or a ``growth_data.csv`` with its dose
    column or a ``cm_path``.

    Refused, with nothing written or removed:

    * `UnscopedTableInAnalysisRoot`: a table with no scope whose fit would land in an
      experiment's analysis directory;
    * `ScopedTableInAnalysisRoot`: a table with a `scope` column whose scope directories
      would land there;
    * `OutputDirNamedLikeScope`: no `scope` given, and an `out_dir` inside a directory
      named like a scope;
    * `TableOlderThanItsLineage`: an experiment's own table older than a lineage table
      it was pooled from.

    A table without a `scope` column takes the scope its directory names, and every file
    name carries it.

    Args:
        data_path: The growth table to fit: a single experiment's `growth_data.csv` or a
            study's `unified_growth_data.csv`. A missing file raises
            `FileNotFoundError`.
        cm_path: The older per-position dose table (`cm_concentrations.csv`), read only
            when the table has no dose column. `None` looks at the table's analysis
            root.
        out_dir: The output directory. `None` uses `growth_model/` at the table's
            analysis root. With a `scope` column and no `scope` given, `<scope>/` goes
            above the last part.
        expt_config: The experiment type that names and colours each channel; `None`
            labels the role as not declared. On a study the rows' identity record wins.
        metric: The growth-rate column to fit.
        mic_threshold: The inhibition cutoff for the MIC, as a fraction of the drug-free
            baseline.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
        config: The experiment config: replicate gate, dose axis and
            `analysis.factors.dose_splits`. `None` (a study) uses the study gate, cell
            types and the `dose` column.
        source_dir: The experiment's source directory, for the sample sheet and cell
            identity. `None` reads no identity, so no channel is split by cell type.
        scope: The table's analysis scope. `None` takes it from the `scope` column, one
            fit each, or from the table's directory.
        positions: The position numbers whose rows are fitted; `None` fits every row.
            Only the experiment stage passes it, from ``positions.selected``.
        gate: The fit's replicate gate, built once by the stage for every scope and
            metric. `None` builds it from `config`, or the study gate.
    """
    data_path = Path(data_path).expanduser().resolve()
    if not data_path.exists():
        raise FileNotFoundError(f"Data file not found: {data_path}")
    # By path (no scope given), a directory named like a scope is the stage's
    # tree, refused as the command refuses that `--output-dir`.
    if scope is None and out_dir is not None:
        named = scope_named_output_refusal(Path(out_dir).parent)
        if named:
            raise OutputDirNamedLikeScope(named)
    # The directory the table's siblings live in: a scope's growth_data.csv sits
    # one level below the analysis root, whose experiment-level
    # tables (cm_concentrations.csv) and output dirs this function addresses.
    data_home = table_home(data_path)
    # Taken before the read, so a study's record names the table this fit was
    # made from; nothing else records one.
    in_study = scope is None and study_path(data_path.parent).is_file()
    table_sha256 = table_fingerprint(data_path) if in_study else ""

    # The level columns are read as the text written: a level spelt NA is not a
    # missing dose to drop, and TRUE/FALSE are not the doses 1 and 0.
    # A numeric dose that lost nothing keeps its numbers.
    df = read_csv_keeping_text(
        data_path,
        (
            LEVEL_COLUMN,
            AXIS_FACTOR_COLUMN,
            DOSE_LEVEL_COLUMN,
            DOSE_FACTOR_COLUMN,
            *LEGACY_LEVEL_COLUMNS,
        ),
    )
    if positions is not None and "position" in df.columns:
        df = df[position_numbers(df["position"]).isin(list(positions))]
        df = df.reset_index(drop=True)

    # A cross-experiment table carries every scope its members wrote under
    # `scope`: fit each on its own, never pooled, into
    # `<scope>/growth_model/` (its summary figures beside the fit).
    if scope is None and SCOPE_COLUMN in df.columns:
        results: dict[str, dict[str, Any]] = {}
        scope_root = Path(out_dir).parent if out_dir is not None else data_home
        analysis_name = Path(out_dir).name if out_dir is not None else OUTPUT_DIR_NAME
        # An experiment's `<scope>/growth_model/` is the stage's tree: its fits
        # would be replaced, and removed for a scope not in the table.
        refusal = scoped_table_refusal(data_path, scope_root, has_scope_column=True)
        if refusal:
            raise ScopedTableInAnalysisRoot(refusal)
        # A scope the table no longer carries gets no fit below, so this metric's
        # earlier outputs under `<scope>/growth_model/` would look current, and
        # they go. Only here, where the table names EVERY scope: the
        # stage calls this once per scope, and there the others are not absent.
        in_table = {name for name, _sub in frames_by_scope(df)}
        if scope_root.is_dir():
            for gone in sorted(scope_root.iterdir()):
                if gone.name in in_table or not is_scope(gone.name):
                    continue
                removed = _clear_metric_outputs(
                    gone / analysis_name, metric=metric, scope=gone.name
                )
                _report_cleared(
                    removed,
                    f"scope '{gone.name}' is not in the table any more",
                    progress_callback,
                )
        for scope_name, sub in frames_by_scope(df):
            if sub.empty:
                continue
            target = scope_root / scope_name / analysis_name
            _emit(progress_callback, f"══ growth_model scope '{scope_name}' ══")
            # The aggregate back-fills a column a member's interface table lacks
            # (the cell-number rate is whole-chamber only) as NaN, so the fit
            # would drop every row and say nothing. That scope does not apply:
            # a skip with the stage's reason. On the
            # whole chamber an absent column stays the fit's own error.
            if is_interface_scope(scope_name) and (
                metric not in sub.columns or bool(sub[metric].isna().all())
            ):
                results[scope_name] = _skip_absent_metric(
                    target,
                    metric=metric,
                    scope=scope_name,
                    progress_callback=progress_callback,
                )
                continue
            # An interface figure names the cell type kept whole, as one
            # experiment's does from its scope record.
            with active_scope(scope_name, whole=_cell_type_kept_whole(sub, scope_name)):
                results[scope_name] = _run_from_frame(
                    sub.drop(columns=[SCOPE_COLUMN]),
                    data_path,
                    data_home,
                    cm_path,
                    target,
                    expt_config=expt_config,
                    metric=metric,
                    mic_threshold=mic_threshold,
                    progress_callback=progress_callback,
                    config=config,
                    source_dir=source_dir,
                    scope=scope_name,
                    gate=gate,
                )
        if (
            in_study
            and scope_root.expanduser().resolve() == data_path.parent
            and analysis_name == OUTPUT_DIR_NAME
        ):
            # A study's own fit of its own aggregate: the manifest says which
            # table it was made from, for `friendchip study status`.
            record_analysis(
                data_path.parent, OUTPUT_DIR_NAME, [metric], data_path, table_sha256
            )
        return _merge_scope_results(results)
    if scope is None and SCOPE_COLUMN not in df.columns:
        # One experiment's own scope table has no `scope` column; its directory
        # names the scope. Without it the file names carried no scope, so two
        # scopes fitted by path into one directory replaced each other.
        # The output directory stays the caller's.
        inferred = table_scope(data_path)
        if inferred is not None:
            # The stage's own table in place, so the stage's own refusal: its
            # rows are another tracking's. Only the
            # table the scope record describes, not another file beside it.
            if data_path == growth_data_csv(data_home, inferred):
                refusal = pooled_table_refusal(
                    data_home, Path(source_dir or data_home.parent)
                )
                if refusal:
                    raise TableOlderThanItsLineage(refusal)
            # Its figures name the channel the experiment's scope record keeps
            # whole, as their legends do.
            with active_scope(
                inferred,
                record_dir=data_home,
                legend=_channel_namer(lambda: expt_config),
            ):
                return _run_from_frame(
                    df,
                    data_path,
                    data_home,
                    cm_path,
                    out_dir,
                    expt_config=expt_config,
                    metric=metric,
                    mic_threshold=mic_threshold,
                    progress_callback=progress_callback,
                    config=config,
                    source_dir=source_dir,
                    scope=inferred,
                    gate=gate,
                )
        # No scope anywhere: in an experiment's analysis directory its un-tokened
        # fit shares `growth_model/` with the scope tables' fits, and its clear
        # of a split without a dose would remove them.
        refusal = unscoped_table_refusal(
            data_path,
            Path(out_dir).parent if out_dir is not None else None,
            has_scope_column=False,
        )
        if refusal:
            raise UnscopedTableInAnalysisRoot(refusal)
    return _run_from_frame(
        df,
        data_path,
        data_home,
        cm_path,
        out_dir,
        expt_config=expt_config,
        metric=metric,
        mic_threshold=mic_threshold,
        progress_callback=progress_callback,
        config=config,
        source_dir=source_dir,
        scope=scope,
        gate=gate,
    )


def _merge_scope_results(results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """One stats dict over every scope's fit: the whole chamber's fits are the
    headline (``fit_status``/``mic``), every scope's files are counted, and the
    run is a skip only when every scope skipped."""
    head = dict(results.get(WHOLE_CHAMBER) or next(iter(results.values()), {}))
    head["plots_written"] = [
        f"{s}/{p}" for s, r in results.items() for p in r.get("plots_written") or []
    ]
    head["normalised_plots"] = [
        p for r in results.values() for p in r.get("normalised_plots") or []
    ]
    head["scopes"] = {
        s: {
            "skipped": bool(r.get("skipped")),
            **(
                {"skipped_reason": str(r["skipped_reason"])}
                if r.get("skipped") and r.get("skipped_reason")
                else {}
            ),
            "sparse_excluded": list(r.get("sparse_excluded") or []),
            "coupled_excluded": list(r.get("coupled_excluded") or []),
            "sparse_gate_notes": dict(r.get("sparse_gate_notes") or {}),
            "declared_excluded": dict(r.get("declared_excluded") or {}),
            "dq_untrustworthy_excluded": list(r.get("dq_untrustworthy_excluded") or []),
            "fit_status": r.get("fit_status") or {},
            "files": len(r.get("plots_written") or [])
            + len(r.get("normalised_plots") or []),
            **(
                {"dose_axis_note": str(r["dose_axis_note"])}
                if r.get("dose_axis_note")
                else {}
            ),
        }
        for s, r in results.items()
    }
    if not all(r.get("skipped") for r in results.values()):
        head.pop("skipped", None)
        head.pop("skipped_reason", None)
    return head


def _run_from_frame(
    df: Any,
    data_path: Path,
    data_home: Path,
    cm_path: Path | None,
    out_dir: Path | None,
    *,
    expt_config: str | None,
    metric: str,
    mic_threshold: float,
    progress_callback: ProgressCallback | None,
    config: dict[str, Any] | None,
    source_dir: Path | None,
    scope: str | None,
    gate: ReplicateGate | None = None,
) -> dict[str, Any]:
    """`run_from_paths` over a table already read: one scope's rows, one metric.

    The gates are applied here, once, before anything is normalised or fitted:

    * an acquisition data_quality judged untrustworthy leaves a study's table;
    * THE SPARSE-CHANNEL GATE leaves out a position x channel with too few cells. The level-0 mean is the normalisation BASELINE, so one sparse chamber
      there distorts the whole curve;
    * the same door leaves out positions the user DECLARED excluded, from
      the config, or from each row's ``declared_excluded`` in a study (``config`` None).
      Each figure names them with the reason.

    The verdicts are returned, not logged, because this runs once per METRIC and the
    callers name them once per scope: ``sparse_excluded``, ``coupled_excluded``,
    ``declared_excluded`` and, per split, ``sparse_gate_notes``, what a gate could not
    do. ``gate`` is the stage's one gate; ``None`` builds it
    here.
    """
    # A whole-table skip below fits and draws nothing, so this metric's earlier
    # outputs here, in every split, would otherwise look current.
    resolved_out = out_dir or data_home / OUTPUT_DIR_NAME
    table = df  # before any gate: the splits it holds are the ones judged

    def _skip(stats: dict[str, Any]) -> dict[str, Any]:
        removed = _clear_metric_outputs(
            resolved_out,
            metric=metric,
            scope=scope,
            drawn=_splits_left_alone(config, table, resolved_out),
        )
        _report_cleared(
            removed, f"not fitted: {stats['skipped_reason']}", progress_callback
        )
        return {**stats, "removed_outputs": [str(p) for p in removed]}

    # An acquisition data_quality judged untrustworthy leaves a STUDY's fit, the
    # warehouse's rule (False leaves, True and None stay). A single
    # experiment's own growth_data.csv has no such column and passes untouched.
    dq = drop_untrustworthy_acquisitions(df)
    if dq.dropped:
        df = dq.kept
        if getattr(df, "empty", False):
            return _skip(
                {
                    "plots_written": [],
                    "fit_status": {},
                    "mic": {},
                    "skipped": True,
                    "skipped_reason": "every acquisition is judged untrustworthy by "
                    f"data_quality ({', '.join(dq.dropped)})",
                    "sparse_excluded": [],
                    "coupled_excluded": [],
                    "declared_excluded": {},
                    "dq_untrustworthy_excluded": list(dq.dropped),
                }
            )
    if gate is None:
        gate = replicate_gate(config) if config is not None else study_replicate_gate()
    declared = declared_positions(df, gate)
    sparse = drop_sparse_channels(df, gate)
    kept = sparse.kept
    if sparse.applied and 0 < float(gate.min_cells or 0) < SENSITIVITY_MIN_CELLS:
        # The 40-cell sensitivity: which of the kept rows also pass
        # the same door at the stricter gate. No row leaves the fit for it; the
        # marker rides to `run_growth_model`, which reports the dose-0 baseline
        # both ways beside the fit.
        survivors = drop_sparse_channels(df, sensitivity_gate(gate)).kept.index
        kept = kept.assign(**{SENSITIVITY_KEEP_COLUMN: kept.index.isin(survivors)})
    if config is None:
        # A study (no single config) pools by cell type. After the
        # gate, which judges each member's (position, channel) on its own cells.
        kept = _group_by_cell_type(kept)
        # And within each level of a grouping factor other than the dose (a
        # medium beside an antibiotic): one curve per (cell type, level), never
        # one across the levels. The levels are counted on the
        # table before any gate, so a gate's verdict cannot rename a group; the
        # dose is the one past the gates, as the fit resolves it.
        kept = _group_by_level(
            kept, _grouping_factor_apart_from_dose(table, _pooled_dose_name(kept))
        )
    elif source_dir is not None:
        # One experiment: the group is (channel, cell type), which splits a
        # channel only on a plate mixing orientations.
        identity, _source = member_cell_identity(
            Path(source_dir), dict(config), Path(source_dir) / ANALYSIS_DIR_NAME
        )
        kept = experiment_cell_groups(kept, identity)
        # And within each level of a grouping factor other than the dose, one
        # curve per (channel, level), as a study's. The level rides
        # in the group columns only: `_fit_frame` reads the dose off the sheet
        # where the table has no level column, so none is left behind.
        within = _experiment_grouping_levels(
            Path(source_dir),
            config,
            table,
            declared=gate.excluded or {},
        )
        if within is not None:
            factor, level_map = within
            pos = position_numbers(kept["position"])
            kept = _group_by_level(
                kept.assign(
                    **{
                        LEVEL_COLUMN: [
                            level_map.get(int(p)) if p == p else None for p in pos
                        ]
                    }
                ),
                factor,
            ).drop(columns=[LEVEL_COLUMN])
    if (sparse.dropped or sparse.coupled or declared) and getattr(
        sparse.kept, "empty", False
    ):
        return _skip(
            {
                "plots_written": [],
                "fit_status": {},
                "mic": {},
                "skipped": True,
                "skipped_reason": "every row is a sparse channel or declared excluded "
                f"({sparse.reason or 'growth_analysis.excluded_positions'})",
                "sparse_excluded": list(sparse.dropped),
                "coupled_excluded": list(sparse.coupled),
                "declared_excluded": declared,
                "dq_untrustworthy_excluded": list(dq.dropped),
            }
        )
    # An aggregate written before the dose columns is fitted on its grouping level
    # (the reader in `_fit_frame`); said here, once per scope and metric.
    dose_note = (
        _PRE_DOSE_AGGREGATE_NOTE
        if AXIS_FACTOR_COLUMN in df.columns and DOSE_FACTOR_COLUMN not in df.columns
        else None
    )
    if dose_note:
        _emit(progress_callback, f"growth_model: {dose_note}")
    # Every per-level figure names what it leaves out; `_fit_frame`
    # draws one directory per split, so it opens the block per split with THAT
    # split's chambers from this verdict.
    stats = _fit_frame(
        kept,
        data_path,
        data_home,
        cm_path,
        out_dir,
        expt_config=expt_config,
        metric=metric,
        mic_threshold=mic_threshold,
        progress_callback=progress_callback,
        config=config,
        source_dir=source_dir,
        scope=scope,
        exclusions=(declared, sparse, gate),
    )
    stats["sparse_excluded"] = list(sparse.dropped)
    stats["coupled_excluded"] = list(sparse.coupled)
    stats["declared_excluded"] = declared
    stats["dq_untrustworthy_excluded"] = list(dq.dropped)
    if dose_note:
        stats["dose_axis_note"] = dose_note
    # Per split, what each gate could not do, unlogged: this
    # runs once per metric, and `_run_scope` says it once per split.
    notes: dict[str, str] = {}
    note_sparse_by_split(None, "growth_model", df, sparse, notes)
    note_coupling_by_split(None, "growth_model", df, sparse, notes)
    stats["sparse_gate_notes"] = notes
    return stats


def coupled_exclusions(stats: Mapping[str, Any]) -> dict[str | None, list[str]]:
    """:func:`sparse_exclusions`' twin for the rows a partner's count left out
    (the coupled gate).

    Args:
        stats: A `run_from_paths` result (one scope's, or several under `scopes`).
    """
    scopes = stats.get("scopes")
    if isinstance(scopes, Mapping):
        return {
            str(s): list(r.get("coupled_excluded") or [])
            for s, r in scopes.items()
            if r.get("coupled_excluded")
        }
    gone = list(stats.get("coupled_excluded") or [])
    return {None: gone} if gone else {}


def gate_notes(stats: Mapping[str, Any]) -> dict[str | None, dict[str, str]]:
    """What each gate could not do, per scope (``None`` when the result is one
    scope's) and per split: the ``sparse_gate_notes`` a `run_from_paths` result
    carries (the sparse gate's "could not run" reason, the coupled gate's "not
    applied" note). For a caller that runs several metrics and says
    each note once.

    Args:
        stats: A `run_from_paths` result (one scope's, or several under `scopes`).
    """
    scopes = stats.get("scopes")
    if isinstance(scopes, Mapping):
        return {
            str(s): {str(k): str(v) for k, v in r["sparse_gate_notes"].items()}
            for s, r in scopes.items()
            if isinstance(r, Mapping) and r.get("sparse_gate_notes")
        }
    notes = stats.get("sparse_gate_notes") or {}
    return {None: {str(k): str(v) for k, v in notes.items()}} if notes else {}


def sparse_exclusions(stats: Mapping[str, Any]) -> dict[str | None, list[str]]:
    """The sparse channels a `run_from_paths` result left out, per scope (``None``
    when the result is one scope's). For a caller that runs several metrics and
    reports the exclusion once.

    Args:
        stats: A `run_from_paths` result (one scope's, or several under `scopes`).
    """
    scopes = stats.get("scopes")
    if isinstance(scopes, Mapping):
        return {
            str(s): list(r.get("sparse_excluded") or [])
            for s, r in scopes.items()
            if r.get("sparse_excluded")
        }
    dropped = list(stats.get("sparse_excluded") or [])
    return {None: dropped} if dropped else {}


def _fit_frame(
    df: Any,
    data_path: Path,
    data_home: Path,
    cm_path: Path | None,
    out_dir: Path | None,
    *,
    expt_config: str | None,
    metric: str,
    mic_threshold: float,
    progress_callback: ProgressCallback | None,
    config: dict[str, Any] | None,
    source_dir: Path | None,
    scope: str | None,
    exclusions: tuple[Any, Any, Any] | None = None,
) -> dict[str, Any]:
    """`_run_from_frame` after the sparse-channel gate. ``exclusions``:
    ``(declared, verdict, gate)``, what each split's figures name as left out
    (``active_exclusions``)."""
    import pandas as pd

    def _excluded(label: str | None) -> Any:
        if exclusions is None:
            return contextlib.nullcontext()
        declared, verdict, gate = exclusions
        return active_exclusions(
            declared, left_out_items(verdict, gate, split=label or "")
        )

    resolved_out = out_dir or data_home / OUTPUT_DIR_NAME

    def _not_a_dose(reason: str, cleared: str) -> dict[str, Any]:
        logger.info("Skipping growth_model: %s", reason)
        _emit(progress_callback, f"growth_model skipped — {reason}")
        # Nothing is fitted or drawn, so this metric's earlier outputs go, in
        # every split: a fit from when the axis was a dose is not current.
        removed = _clear_metric_outputs(
            resolved_out,
            metric=metric,
            scope=scope,
            drawn=_splits_left_alone(config, df, resolved_out),
        )
        _report_cleared(removed, cleared, progress_callback)
        return {
            "plots_written": [],
            "fit_status": {},
            "mic": {},
            "skipped": True,
            "skipped_reason": reason,
            "removed_outputs": [str(p) for p in removed],
        }

    # A STUDY's dose is the members' `dose` binding, which `growth_aggregate`
    # carries beside the grouping level; never `level` itself, so a study grouped
    # by medium fits its antibiotic, and a numeric grouping factor with a zero is
    # never fitted in the dose's place. Mixed dose factors, or a member
    # with no level for a position, raise: the CLI's rc=1 refusal.
    study_dose: GroupAxis | None = None
    if DOSE_FACTOR_COLUMN in df.columns and DOSE_LEVEL_COLUMN in df.columns:
        study_dose, unbound = resolve_pooled_dose(df)
        if study_dose is None or unbound:
            return _not_a_dose(
                f"{_NO_DOSE_REASON} ({', '.join(unbound)}: no factor bound to "
                "analysis.factors.dose)",
                "not fitted: a member binds no dose",
            )
        df = df.drop(columns=[CM_COLUMN], errors="ignore").rename(
            columns={DOSE_LEVEL_COLUMN: CM_COLUMN}
        )

    # If cm data not yet merged, merge it now
    if "chloramphenicol_concentration" not in df.columns:
        if cm_path is None:
            # Both the candidate AND its existence test belong inside this
            # branch. The test had been dedented out of it, so the documented
            # explicit `--cm-csv` path raised UnboundLocalError before it could
            # read the file the caller supplied.
            cm_candidate = data_home / "cm_concentrations.csv"
            # derived-table-fallback: single-experiment mode accepts the legacy
            # table beside growth_data.csv when --cm-csv is unset; it is READ,
            # not gated on.
            if cm_candidate.exists():
                cm_path = cm_candidate
        if cm_path is not None:
            cm_df = pd.read_csv(cm_path)
            if "Pos" in cm_df.columns:
                cm_df = cm_df.rename(columns={"Pos": "position"})
            if "Cm" in cm_df.columns:
                cm_df = cm_df.rename(columns={"Cm": "chloramphenicol_concentration"})
            # Joined on the position NUMBER through the one door: the legacy
            # table spells `Pos` as an int, growth_data.csv as `PosNN`, and a
            # merge on the raw column raised (int64 vs str) — found when
            # growth_model joined the split-emission test.
            df = (
                df.assign(_pos_num=position_numbers(df["position"]))
                .merge(
                    cm_df.assign(_pos_num=position_numbers(cm_df["position"])).drop(
                        columns=["position"]
                    ),
                    on="_pos_num",
                    how="left",
                )
                .drop(columns=["_pos_num"])
            )

    # Ensure date column exists (single-experiment fallback)
    if "date" not in df.columns:
        df["date"] = data_home.name

    # SINGLE-EXPERIMENT MODE: `growth_data.csv` carries no dose column and the legacy
    # `cm_concentrations.csv` merge is a DERIVED table a current-schema experiment lacks.
    # Resolve via `build_group_map` (sample sheet; the path is a source_dir carrier).
    # Kept beside the name-derived axis: `display_label` can say "Cm (µM)", it cannot.
    sheet_axis: GroupAxis | None = None
    if find_level_column(df) is None and CM_COLUMN not in df.columns:
        root = Path(source_dir) if source_dir else data_home.parent
        axis_here: GroupAxis | None = None
        try:
            gmap, axis_here = _dose_levels_for_fit(root, config)
        except (ValueError, OSError) as exc:
            logger.warning("Could not resolve the dose axis for %s: %s", root, exc)
            gmap = {}
        if gmap and axis_here is not None and "position" in df.columns:
            pos = position_numbers(df["position"])
            # Partial coverage is a data error, decided at the one door
            # (`level_coverage`, _helpers/factors.py): an unlisted
            # position otherwise became a silent `None` and the fit grouped over a quiet
            # subset at rc=0. Raises, because this is a loader; the stage turns it
            # into a named rc=1 (`_run_scope`).
            covered = {int(v): gmap.get(int(v)) for v in pos.dropna().unique()}
            coverage = level_coverage(sorted(covered), covered)
            if coverage.status == "partial":
                raise PartialLevelCoverage(
                    coverage.missing,
                    axis_here,
                    extra="A dose-response fit over a partly-covered sheet would "
                    "silently drop them.",
                )
            df[LEVEL_COLUMN] = [gmap.get(int(p)) if pd.notna(p) else None for p in pos]
            sheet_axis = axis_here
            df[AXIS_FACTOR_COLUMN] = axis_here.name or "Cm"
            logger.info(
                "Resolved the dose axis from the factor table: %s (%d position(s))",
                axis_here.name or "Cm",  # lab-term-exempt: unnamed = legacy Cm axis
                len(gmap),
            )

    # WHICH COLUMN IS THE DOSE, AND IS IT ONE? Gating on a literal
    # `chloramphenicol_concentration` column (emitted ONLY for a Cm axis) read an empty
    # frame on every other numeric dose, at rc=0. Resolve the column, keep the INTERNAL
    # name downstream; the axis reaches the FIGURES through `axis=` below.
    if study_dose is not None:
        resolved_axis, level_col = study_dose, CM_COLUMN
    else:
        # One experiment's table (its dose resolved from the sheet above), or
        # back-compat: 2026-11-22 an aggregate without the dose columns, whose
        # grouping level is fitted as before: right only where each member binds
        # `group_by` and `dose` to one factor (`dose_axis_note`).
        resolved_axis, level_col = resolve_pooled_axis(df)
    # Prefer the sheet-resolved axis when it describes the SAME factor: it is the
    # same axis with a better label. Guarded on the name so a frame that mixes
    # experiments cannot borrow one experiment's substance for all of them.
    if sheet_axis is not None and sheet_axis.name == resolved_axis.name:
        resolved_axis = sheet_axis
    if level_col is None:
        raise ValueError(
            "The growth data has no dose column, so no dose response can be "
            "fitted. Run `friendchip aggregate`, or check that the experiment "
            "binds `analysis.factors.dose`."
        )
    if level_col != CM_COLUMN:
        # The aggregate writes a Cm axis twice (`chloramphenicol_concentration` and
        # `level`): renaming onto the other made two same-named columns, and every
        # Cm study was skipped as "not a dose".
        df = df.drop(columns=[CM_COLUMN], errors="ignore").rename(
            columns={level_col: CM_COLUMN}
        )

    # A Greulich fit is a monotone INHIBITION curve normalised to the zero dose:
    # it needs an ordered numeric axis WITH a zero. A categorical axis has
    # neither, and a numeric one without a zero has no baseline. Skip with a
    # stated reason — never coerce, and never silently produce nothing.
    if not levels_are_dose(df[CM_COLUMN].dropna()):
        role = "dose factor" if study_dose is not None else "grouping axis"
        return _not_a_dose(
            f"the {role} {resolved_axis.name or 'Cm'!r} is not a dose "
            "(a Greulich fit needs ordered numeric levels including a zero, "
            "because every curve is normalised to the zero-dose mean)",
            "not fitted: the axis is not a dose",
        )

    # The normalised growth-rate figures are "literally the fit's input"
    # (`_normalised_group`), so they live beside the fit in
    # `growth_model/[<split>/]` for EVERY split; `<scope>/plots/` is
    # growth_analysis's alone. Where they used to go: the sibling
    # `plots/`, cleared of them below.
    legacy_plots_root = resolved_out.parent / PLOTS_DIR_NAME

    # Splits are sequential MEDIA SWITCHES (never pooled), so a
    # pooled dose-response fits one curve across different media — and, worse,
    # duplicates every position once per split, which inflates n and narrows the
    # IC50 confidence interval on data that is not independent. Fit each split
    # separately into its own subfolder; an unsplit experiment has no
    # `split_label` and stays flat, so its output is unchanged.
    labels: list[str] = []
    if "split_label" in df.columns:
        labels = sorted(
            {
                str(v).strip()
                for v in df["split_label"].dropna().unique()
                if str(v).strip()
            }
        )
        # Every label is joined onto `resolved_out`, and a skipped one is then
        # DELETED there, so a hand-assembled CSV must not be able to name a
        # path outside it. Refuse before anything is touched.
        for lab in labels:
            require_path_component(lab)

    # A split the table no longer holds (or the root, once the table is split, or
    # the split folders, once it is not) gets no call below, so its earlier
    # outputs of this metric would stay beside the new ones looking current,
    # and they go. Each drawn split clears its own names in
    # `run_growth_model`.
    removed = _clear_metric_outputs(
        resolved_out,
        metric=metric,
        scope=scope,
        drawn=[*(labels or [None]), *_splits_left_alone(config, df, resolved_out)],
    )
    _report_cleared(removed, "a split the table no longer holds", progress_callback)

    if not labels:
        _clear_legacy_summary(legacy_plots_root)
        with _excluded(None):
            return run_growth_model(
                df,
                resolved_out,
                expt_config=expt_config,
                metric=metric,
                mic_threshold=mic_threshold,
                progress_callback=progress_callback,
                axis=resolved_axis,
                scope=scope,
            )

    all_labels = list(labels)
    # The config's declaration when there is one; otherwise each contributing
    # member's own, read off the rows' `source_file` provenance — a study root
    # has no config, which is where the declaration used to be lost.
    labels, skipped_splits, skip_reasons = splits_with_dose_across_members(
        labels, df, config
    )
    if skipped_splits:
        # REMOVE what a previous run fitted in a split this run skips. Left on disk, the
        # old fits show a dose-response the runner has decided not to make, and every
        # existence check accepts them. Remove files, not the directory: the split's
        # summary figures live there too, and this runs once per METRIC,
        # so an rmtree would delete the previous metric's figures. The split's record
        # goes too; `run()` writes the current one.
        for lab in skipped_splits:
            stale_dir = split_output_dir(resolved_out, lab)
            if stale_dir.is_dir() and not stale_dir.is_symlink():
                require_within(stale_dir, resolved_out)
                removed = _clear_fit_outputs(stale_dir, split=lab, scope=scope)
                if removed:
                    logger.info(
                        "Removed %d fit output(s) from %s: fitted before the dose "
                        "factor's scope was honoured",
                        removed,
                        stale_dir,
                    )
        for lab in skipped_splits:
            logger.info(
                "Skipping the dose-response fit in %r: %s",
                lab,
                skip_reasons.get(lab, "the dose factor does not apply there"),
            )
        _emit(
            progress_callback,
            f"growth_model: fitting {', '.join(labels) or 'no split'}; "
            f"skipped {', '.join(skipped_splits)} (no dose there) — their "
            "summary figures are still drawn",
        )

    merged: dict[str, Any] = {
        "plots_written": [],
        "normalised_plots": [],
        "fit_status": {},
        "mic": {},
        "splits": labels,
        "splits_skipped_no_dose": skipped_splits,
        "splits_skipped_reasons": skip_reasons,
    }
    # EVERY split gets the summary figures; only the dose splits get a fit. The
    # dose's scope is a statement about where a dose-RESPONSE is meaningful, and
    # it was gating the growth-rate plots too — so `rich` and `poor`, the splits
    # the control reading lives in, produced nothing at all.
    for label in all_labels:
        sub = df[df["split_label"].astype(str).str.strip() == label]
        if sub.empty:
            continue
        _clear_legacy_summary(split_output_dir(legacy_plots_root, label))
        with _excluded(label):
            stats = run_growth_model(
                sub,
                split_output_dir(resolved_out, label),
                expt_config=expt_config,
                metric=metric,
                mic_threshold=mic_threshold,
                progress_callback=progress_callback,
                split_label=label,
                axis=resolved_axis,
                fit=label in labels,
                scope=scope,
            )
        merged["plots_written"].extend(
            f"{label}/{p}" for p in stats.get("plots_written", []) or []
        )
        merged["normalised_plots"].extend(stats.get("normalised_plots") or [])
        for key in ("fit_status", "mic"):
            value = stats.get(key)
            if isinstance(value, dict):
                merged[key][label] = value
    return merged


# ---------------------------------------------------------------------------
# The config-driven stage entry
# ---------------------------------------------------------------------------


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Fit the Greulich dose-response for one experiment, from its config.

    This is the registry stage, so every pipeline script, `friendchip batch` and the
    SLURM scripts run it and it writes a stage report. The ``growth-model``
    command fits a study, or one table by its path.

    It makes one fit per analysis scope growth_analysis wrote (``scopes_available``),
    each in ``<scope>/growth_model/`` with its summary figures. Scopes are never pooled.

    The whole chamber decides the stage's success. An interface scope that cannot be
    fitted is reported. A metric that an interface scope's table lacks (the cell-number
    rate is whole-chamber only) skips that scope with the reason; on the whole chamber
    it fails the metric.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory`, the dose factor, the replicate gate and the
            `growth_significance` metric and experiment type are read.
        test: Test mode: fits the full run's tables, since `growth_analysis --test`
            keeps too few positions. Writes under
            `Growth_rates_analysis/Verifications/<scope>/growth_model/`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    # Measured 2026-09-11: the 39-experiment rerun produced no growth_model output
    # while it was path-driven only.
    src_str = source_directory(config)
    if not src_str:
        return StageResult("growth_model", 1, "source_directory not set in config")
    try:
        # Built once and handed to every scope, the gate its records name; an
        # unreadable declaration fails fast here.
        gate = replicate_gate(config)
    except DeclaredExclusionError as exc:
        return StageResult("growth_model", 1, str(exc))
    # The tables are pooled from lineage tables rebuilt since: another
    # tracking's rows, refused before anything is written.
    if refusal := pooled_table_refusal(_input_root(Path(src_str)), Path(src_str)):
        return StageResult("growth_model", 1, refusal, {"outputs_changed": False})
    results: dict[str, StageResult] = {}
    # How the figures name a channel, resolved only when a scope keeps one whole.
    namer = _channel_namer(
        lambda: resolve_expt_config(config, Path(src_str), "growth_significance")
    )
    for scope in scopes_available(_input_root(Path(src_str))):
        # Every figure saved for an interface scope says so on its face, naming
        # the channel kept whole as the legends do.
        with active_scope(scope, record_dir=_input_root(Path(src_str)), legend=namer):
            results[scope] = _run_scope(
                config,
                analysis_scope=scope,
                gate=gate,
                test=test,
                progress_callback=progress_callback,
            )
    whole = results[WHOLE_CHAMBER]
    others = {s: r for s, r in results.items() if s != WHOLE_CHAMBER}
    if whole.return_code != 0 or not others:
        return whole
    failed = {s: r.message for s, r in others.items() if r.return_code != 0}
    msg = (
        f"{whole.message} Interface scopes: {len(others) - len(failed)}/{len(others)} "
        "fitted or skipped with a reason."
    )
    if failed:
        msg += " Not fitted: " + "; ".join(f"{s}: {m}" for s, m in failed.items())
    details = dict(whole.details)
    details["scopes"] = {
        s: {"return_code": r.return_code, "message": r.message}
        for s, r in results.items()
    }
    return StageResult("growth_model", 0, msg, details)


def _input_root(source_dir: Path) -> Path:
    """Where the growth tables come from: the full run's, under ``--test`` too, as `growth_significance --test` reads them. Only the OUTPUT moves
    under ``Verifications/`` in test mode ([INV-24], ``_output_dir``), so a test
    run never writes over the real fit."""
    return source_dir / ANALYSIS_DIR_NAME


def _output_dir(source_dir: Path, scope: str, *, test: bool) -> Path:
    """``<scope>/growth_model/`` — under ``Verifications/`` in test mode ([INV-24]).
    The summary figures go there too."""
    base = source_dir / ANALYSIS_DIR_NAME
    if test:
        base = base / VERIFICATIONS_DIR_NAME
    return analysis_output_dir(base, scope, OUTPUT_DIR_NAME)


_NO_DOSE_REASON = "no numeric dose axis is bound — a dose-response fit does not apply"
#: Said when a study aggregate predates the `dose` / `dose_factor` columns.
_PRE_DOSE_AGGREGATE_NOTE = (
    "this aggregate has no dose columns (dose, dose_factor), so its grouping level "
    "is fitted as the dose, which is wrong where a member binds two factors; "
    "re-run `friendchip aggregate`"
)


def _resolve_scope_job(
    config: Mapping[str, Any],
    source_dir: Path,
    analysis_scope: str,
    *,
    test: bool,
    quiet: bool = False,
) -> tuple[Path, Path, str | None]:
    """``(growth_csv, out_dir, skip_reason)`` for one scope — the ONE derivation
    ``_run_scope`` and ``_verify_scope`` share ([INV-11]).

    ``skip_reason`` is set when the bound axis is known and is not a dose: a
    deliberate rc=0 skip both sides must agree on. Only when the factors are
    KNOWN; with no factor table the fit detects the axis for itself. ``quiet``
    (the verifier) reads the sheet without logging its warnings again.
    """
    growth_csv = growth_data_csv(_input_root(source_dir), analysis_scope)
    out_dir = _output_dir(source_dir, analysis_scope, test=test)
    return growth_csv, out_dir, no_dose_reason(config, source_dir, quiet=quiet)


def no_dose_reason(
    config: Mapping[str, Any], source_dir: Path, *, quiet: bool = False
) -> str | None:
    """Why a dose-response fit does not apply to this experiment, or None.

    Set when the experiment's factors are KNOWN and no numeric, varying factor is
    bound to the dose role (``dose`` unbound, ``"none"``, or a categorical or
    constant factor). The stage and the path-driven ``growth-model --growth-data``
    both skip at rc=0 on it, so neither fits the grouping factor in the dose's
    place. With no factor table the fit detects the axis itself.

    Args:
        config: The experiment config (``analysis.factors`` binds the roles).
        source_dir: The experiment's source directory, holding the sample sheet.
        quiet: True reads the sheet without logging its warnings, for the
            verifier: the stage logged them when it ran.
    """
    cfg = dict(config)
    if (
        load_factors(source_dir, cfg, quiet=quiet)
        and dose_axis(source_dir, cfg, quiet=quiet) is None
    ):
        return _NO_DOSE_REASON
    return None


#: The ``_job.json`` key naming the factors ``group_by`` and ``dose`` resolved to.
FACTOR_BINDINGS_KEY = "factor_bindings"


def _factor_bindings(config: Mapping[str, Any], source_dir: Path) -> dict[str, Any]:
    """The factors ``analysis.factors`` binds to ``group_by`` and ``dose``, as
    resolved against the sample sheet (``"auto"`` read as what it picked), the
    one derivation the stage records and its verifier compares.

    The fit is drawn per level of the grouping factor when it is not the dose, so a changed binding changes the outputs without touching
    ``growth_data.csv``. Read quietly: the stage logs the sheet through its own
    read, and a status read must not print.

    Args:
        config: The experiment config.
        source_dir: The experiment's source directory, holding the sample sheet.
    """
    # No factor table at all binds nothing; an empty one keeps the roles it
    # resolved, so a record drawn from it reads the same.
    table = load_factors(source_dir, dict(config), quiet=True)
    roles = table.roles if table is not None else {}
    return {role: roles.get(role) for role in ("group_by", "dose")}


#: The records' key naming the replicate gate the fit ran with
#: (`replicate_gate_record`): a declared exclusion or another threshold changes
#: the fit, and can regroup its curves, without touching ``growth_data.csv``,
#: so a fit drawn under another gate is stale. That includes a
#: reworded exclusion reason: the figures' foot caption names each declared
#: position with its reason (`active_exclusions`), so the outputs carry the old
#: text.
REPLICATE_GATE_KEY = "replicate_gate"


def _recorded_settings(
    config: Mapping[str, Any], source_dir: Path, gate: ReplicateGate
) -> dict[str, Any]:
    """What every growth_model record carries beside its fingerprints and its
    verifier compares: the factor bindings (`_factor_bindings`) and the
    replicate gate (`replicate_gate_record`), keyed by `FACTOR_BINDINGS_KEY` and
    `REPLICATE_GATE_KEY`.

    Args:
        config: The experiment config.
        source_dir: The experiment's source directory, holding the sample sheet.
        gate: The replicate gate `run` or the verifier built once for the whole
            call (`replicate_gate`), never one built here per scope.
    """
    return {
        FACTOR_BINDINGS_KEY: _factor_bindings(config, source_dir),
        REPLICATE_GATE_KEY: replicate_gate_record(gate),
    }


def _settings_moved(data: Any, current: Mapping[str, Any]) -> str | None:
    """Why a record drawn under other settings is stale, else None.

    A key the record lacks (written before the stage recorded it) reads as
    current, or every fit on disk would read stale; an unreadable record is
    left to the check that names it.

    Args:
        data: A record the stage wrote, as parsed (anything else reads current).
        current: `_recorded_settings` of the config being verified.
    """
    if not isinstance(data, Mapping):
        return None
    reasons: list[str] = []
    recorded = data.get(FACTOR_BINDINGS_KEY)
    if isinstance(recorded, Mapping):
        changed = [
            f"{role} {recorded.get(role)!r} -> {value!r}"
            for role, value in current[FACTOR_BINDINGS_KEY].items()
            if recorded.get(role) != value
        ]
        if changed:
            reasons.append(
                "drawn under other factor bindings (" + ", ".join(changed) + ")"
            )
    recorded = data.get(REPLICATE_GATE_KEY)
    if isinstance(recorded, Mapping):
        gate = current[REPLICATE_GATE_KEY]
        changed = [
            key
            for key in sorted({*recorded, *gate})
            if recorded.get(key) != gate.get(key)
        ]
        if changed:
            reasons.append(
                "drawn under another replicate gate ("
                + ", ".join(changed)
                + " changed)"
            )
    if not reasons:
        return None
    return "; ".join(reasons) + "; re-run growth_model"


def _record_moved(record: Path, current: Mapping[str, Any]) -> str | None:
    """`_settings_moved` of a record on disk; an unreadable one reads current.

    Args:
        record: A ``_job.json`` the stage wrote.
        current: `_recorded_settings` of the config being verified.
    """
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return _settings_moved(data, current)


# The verifier's record (finding GM-1 of the growth_model review).
#: The run's own record at ``<scope>/growth_model/``: every directory it wrote a
#: ``_job.json`` into. Without it the verifier could only check the records it
#: happened to FIND, so a deleted ``<split>/`` directory verified clean.
RUN_RECORD_NAME = "_growth_model_run.json"


def _absent_metric_reason(metric: str, scope: str) -> str:
    """Why an interface scope's table is not fitted on ``metric``: it has no
    such column.

    ``growth_significance.metric`` names any column; the cell-number rate is
    written for the whole chamber only (an interface row is a partner-rich
    subset, and the mean cell area that rate is built on needs every cell), so
    on an interface scope the fit does not apply. That is a skip with this
    reason, not a failure; on the whole chamber an absent column stays a failure.
    A study's aggregate holds such a column blank on the interface rows, which
    is the same skip.
    """
    if metric in CELL_NUMBER_COLUMNS:
        return (
            f"{metric} is a whole-channel quantity, written for the whole chamber "
            f"only; the {scope} table carries no such column, so it is not fitted "
            "there"
        )
    return f"the {scope} table carries no {metric} values, so it is not fitted there"


def _skip_absent_metric(
    out_dir: Path,
    *,
    metric: str,
    scope: str,
    progress_callback: ProgressCallback | None,
) -> dict[str, Any]:
    """A study's interface scope that carries no ``metric`` values, not fitted:
    the skip `run_from_paths` records for it, with `_absent_metric_reason`, and
    this metric's earlier outputs there removed."""
    reason = _absent_metric_reason(metric, scope)
    _emit(progress_callback, f"[{metric}] {scope} not fitted: {reason}")
    removed = _clear_metric_outputs(out_dir, metric=metric, scope=scope)
    _report_cleared(removed, "this scope's table has no such column", progress_callback)
    return {
        "plots_written": [],
        "normalised_plots": [],
        "fit_status": {},
        "mic": {},
        "skipped": True,
        "skipped_reason": reason,
        "sparse_excluded": [],
        "coupled_excluded": [],
        "declared_excluded": {},
        "dq_untrustworthy_excluded": [],
        "removed_outputs": [str(p) for p in removed],
    }


def _run_scope(
    config: Mapping[str, Any],
    *,
    analysis_scope: str,
    gate: ReplicateGate | None = None,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """The Greulich fit of ONE scope's growth_data.csv. ``gate`` is the one
    `run` built for every scope; ``None`` builds it here."""
    # The one resolver — the local `Path(... or "")` read "." when unset, which
    # is a directory, so an unset config fitted whatever the cwd held.
    src_str = source_directory(config)
    if not src_str:
        return StageResult("growth_model", 1, "source_directory not set in config")
    source_dir = Path(src_str)
    if not source_dir.is_dir():
        return StageResult(
            "growth_model", 1, f"Source directory not found: {source_dir}"
        )

    growth_csv, out_dir, no_dose = _resolve_scope_job(
        config, source_dir, analysis_scope, test=test
    )
    if not growth_csv.is_file():
        return StageResult(
            "growth_model",
            1,
            f"growth_data.csv not found: {growth_csv}. Run growth_analysis first"
            + (
                " (a full run: --test fits the full run's table, because the one "
                "`growth_analysis --test` writes holds one position per level)."
                if test
                else "."
            ),
        )
    # positions.selected (which --positions sets for one run) narrows the rows
    # fitted, as in the other analyses, by the one derivation verify shares
    # ([INV-11]). A selection naming no position of the table stops
    # here, before anything is cleared.
    selection = table_position_selection(config, growth_csv)
    read_positions: list[int] | None = None
    if selection.narrowed:
        refusal = selection.refusal(growth_csv, noun="position of")
        if refusal:
            return StageResult("growth_model", 1, refusal)
        read_positions = selection.numbers

    # The model-fit companion to growth_significance: it must use the same
    # dose-response metric and expt_config or the two disagree about the same
    # data. The type comes through the one door every figure-producing stage
    # uses (stage key, `general.experiment_type`, then the sample sheet), as the
    # `growth-model` command's does; this stage once skipped
    # `general.experiment_type`, so the two could label one experiment
    # differently.
    sig_cfg = _section(config, "growth_significance")
    metrics = resolve_growth_metrics(sig_cfg.get("metric") or "both")

    # A dose-response fit needs a numeric DOSE; on a categorical axis an IC50 is
    # meaningless, so skip with rc=0 — a deliberate skip is not a failure.
    cfg = dict(config)
    if no_dose:
        msg = (
            "Skipping growth_model: no numeric dose factor is bound "
            "(analysis.factors.dose). A dose-response curve needs a dose."
        )
        _emit(progress_callback, msg)
        # A fit from when a dose was bound is not current: this run's
        # metrics' outputs and the records naming them go. The verifier reads the
        # same skip off the config, not off the disk.
        if out_dir.is_dir():
            for record in (SKIP_RECORD_NAME, RUN_RECORD_NAME):
                (out_dir / record).unlink(missing_ok=True)
            for record in out_dir.rglob(JOB_MANIFEST_NAME):
                record.unlink(missing_ok=True)
        removed = [
            p
            for m in metrics
            for p in _clear_metric_outputs(out_dir, metric=m, scope=analysis_scope)
        ]
        _report_cleared(removed, "no numeric dose factor is bound", progress_callback)
        return StageResult(
            "growth_model",
            0,
            msg,
            {"skipped": "no numeric dose axis", "removed_outputs": len(removed)},
        )

    expt_config = resolve_expt_config(config, source_dir, "growth_significance")

    # [INV-24] test mode must not overwrite the real fit: `out_dir` comes from
    # `_resolve_scope_job`, which puts it under Verifications/ in test mode.
    written: list[str] = []
    normalised: list[str] = []
    failures: list[str] = []
    skipped: list[str] = []
    sparse_excluded: set[str] = set()
    coupled_excluded: set[str] = set()
    # Per split, what each gate could not do.
    sparse_notes: dict[str, str] = {}
    if gate is None:
        gate = replicate_gate(config)
    declared_excluded = log_declared_exclusions(
        gate, f"growth_model ({analysis_scope})"
    )
    # What every record of this run carries and verify compares: the factors
    # the fit was grouped and dosed by, and the replicate gate the fit ran
    # with.
    settings = _recorded_settings(config, source_dir, gate)
    # A skip is recorded beside the outputs so the verifier can agree with it;
    # an earlier run's record must not outlive this one.
    (out_dir / SKIP_RECORD_NAME).unlink(missing_ok=True)
    (out_dir / RUN_RECORD_NAME).unlink(missing_ok=True)
    import pandas as pd

    # The configured metric may be a column this scope's table does not carry
    # (the cell-number rate is whole-chamber only), read off the header. On an
    # interface scope that does not apply: skipped with the reason before the
    # fit, which raises on it. On the whole chamber it fails the metric.
    columns = set(pd.read_csv(growth_csv, nrows=0).columns)
    # The same for the per-directory records: one is written below for every
    # directory this run draws into, so an earlier one elsewhere names files the
    # run just cleared, which the verifier (it walks every one it finds) called
    # stale. Except in a split the run was narrowed away from
    # (`_splits_left_alone`): its fit is kept, so its record is too, or nothing
    # checks those files any more.
    if out_dir.is_dir():
        held = (
            pd.read_csv(growth_csv, usecols=["split_label", "position"], dtype=str)
            if {"split_label", "position"} <= columns
            else pd.read_csv(growth_csv, usecols=["split_label"], dtype=str)
            if "split_label" in columns
            else pd.DataFrame()
        )
        if read_positions is not None and "position" in held.columns:
            held = held[position_numbers(held["position"]).isin(read_positions)]
        kept = {
            split_output_dir(out_dir, name)
            for name in _splits_left_alone(cfg, held, out_dir)
        } - {out_dir}
        for record in out_dir.rglob(JOB_MANIFEST_NAME):
            if record.parent not in kept:
                record.unlink(missing_ok=True)
    for metric in metrics:
        if metric not in columns and is_interface_scope(analysis_scope):
            reason = _absent_metric_reason(metric, analysis_scope)
            logger.info("growth_model [%s]: %s", analysis_scope, reason)
            _report_cleared(
                _clear_metric_outputs(out_dir, metric=metric, scope=analysis_scope),
                "this scope's table has no such column",
                progress_callback,
            )
            skipped.append(reason)
            continue
        _emit(progress_callback, f"growth_model: fitting {metric}")
        try:
            stats = run_from_paths(
                growth_csv,
                out_dir=out_dir,
                expt_config=expt_config,
                metric=metric,
                progress_callback=progress_callback,
                # Single-experiment mode: growth_data.csv carries no dose column
                # and a current-schema experiment has no derived
                # cm_concentrations.csv either, so the runner resolves the axis
                # from the SAMPLE SHEET — which needs these two.
                config=cfg,
                source_dir=source_dir,
                scope=analysis_scope,
                positions=read_positions,
                # The gate the records name, never a second build per metric
                # inside the fit.
                gate=gate,
            )
        except FileNotFoundError as exc:
            failures.append(f"{metric}: {exc}")
            continue
        except PartialLevelCoverage as exc:
            # A data error of the sheet, not of a metric: the same for every metric,
            # so the stage stops here with the positions named, rc=1 and a report,
            # never a traceback that leaves the report open.
            _emit(progress_callback, f"growth_model: {exc}")
            return StageResult(
                "growth_model",
                1,
                str(exc),
                {"missing_level_positions": exc.labels},
            )
        except ValueError:
            # On the whole chamber an absent column is a failure of that metric,
            # named, not a stage crash; any other ValueError is not ours to hide.
            if metric in columns:
                raise
            failures.append(
                f"{metric}: growth_data.csv has no {metric!r} column ({growth_csv})"
            )
            continue
        written.extend(str(p) for p in (stats.get("plots_written") or []))
        normalised.extend(str(p) for p in (stats.get("normalised_plots") or []))
        for dropped in sparse_exclusions(stats).values():
            sparse_excluded.update(dropped)
        for dropped in coupled_exclusions(stats).values():
            coupled_excluded.update(dropped)
        for key, note in (stats.get("sparse_gate_notes") or {}).items():
            sparse_notes.setdefault(str(key), str(note))
        if stats.get("skipped"):
            skipped.append(str(stats.get("skipped_reason") or "skipped"))

    # Once per scope, not once per metric: the gate reads cells, not a rate.
    if sparse_excluded:
        logger.warning(
            "growth_model [%s]: excluded sparse channel(s) %s (below "
            "growth_analysis.min_cells_per_frame=%g)",
            analysis_scope,
            ", ".join(sorted(sparse_excluded)),
            min_cells_per_frame(config),
        )
        _emit(
            progress_callback,
            f"growth_model: excluded sparse channel(s) "
            f"{', '.join(sorted(sparse_excluded))}",
        )
    if coupled_excluded:
        logger.warning(
            "growth_model [%s]: excluded %s because the prototroph / auxotroph "
            "partner is below growth_analysis.min_cells_per_frame=%g (coupled "
            "gate)",
            analysis_scope,
            ", ".join(sorted(coupled_excluded)),
            min_cells_per_frame(config),
        )
        _emit(
            progress_callback,
            f"growth_model: excluded with a sparse partner "
            f"{', '.join(sorted(coupled_excluded))}",
        )
    for key, note in sorted(sparse_notes.items()):
        # Each entry names its gate (`note_sparse`, `note_coupling`).
        logger.warning("growth_model [%s], split %s: %s", analysis_scope, key, note)

    if skipped and len(skipped) == len(metrics) and not written and not normalised:
        # The fit's own dose gate refused the DATA (e.g. a table whose positions
        # carry one level and no zero). rc=0 with the reason, and a record the
        # verifier reads, or it reports the absent directory as a loss
        # (found on 20260910, 2026-09-17).
        save_json_atomic(
            out_dir / SKIP_RECORD_NAME,
            {
                "stage": "growth_model",
                "reason": skipped[0],
                "inputs_fingerprint": fingerprint_inputs([growth_csv]),
                # The positions read, only when the selection narrowed the run, so
                # the verifier reads a skip from another selection as stale.
                **selection.record(),
                # A skip reached under another grouping or gate is not current.
                **settings,
            },
        )
        # A narrowed run says so on every outcome, as in the other analyses.
        msg = f"Skipping growth_model: {skipped[0]}" + selection.note()
        _emit(progress_callback, msg)
        return StageResult(
            "growth_model",
            0,
            msg,
            {"skipped": skipped[0], **selection.record()},
        )

    if failures and not written and not normalised:
        return StageResult(
            "growth_model",
            1,
            f"growth_model produced no output: {'; '.join(failures[:3])}"
            + selection.note(),
            {"failures": failures, **selection.record()},
        )
    # The record THIS run wrote, beside the outputs it describes. Without it the
    # verifier could accept an earlier run's fit. Write one PER SPLIT DIRECTORY:
    # `write_job_manifest` records BASENAMES, so one manifest at the root would report
    # every file in `<split>/` missing ([INV-23]). The normalised figures share those
    # directories, so ONE record names both families. An unsplit
    # experiment has one group, keyed ROOT_SPLIT_TOKEN.
    by_dir: dict[Path, list[str]] = {}
    for w in written:
        rel = Path(w)
        by_dir.setdefault(
            out_dir / rel.parent if rel.parent != Path(".") else out_dir, []
        ).append(rel.name)
    for n in normalised:
        path = Path(n)
        by_dir.setdefault(path.parent, []).append(path.name)
    for d, names in by_dir.items():
        write_job_manifest(
            d,
            stage="growth_model",
            job=d.name if d != out_dir else ROOT_SPLIT_TOKEN,
            outputs=[d / n for n in dict.fromkeys(names)],
            inputs=[growth_csv],
            # The positions read, only when positions.selected leaves a position
            # of the table out: an all-positions selection moves no existing
            # record.
            params={
                "metrics": list(metrics),
                "expt_config": expt_config,
                **selection.record(),
            },
            extra=settings,
        )
    if by_dir:
        save_json_atomic(
            out_dir / RUN_RECORD_NAME,
            {
                "stage": "growth_model",
                "scope": analysis_scope,
                "metrics": list(metrics),
                "dirs": sorted(
                    "." if d == out_dir else d.relative_to(out_dir).as_posix()
                    for d in by_dir
                ),
                "inputs_fingerprint": fingerprint_inputs([growth_csv]),
                **selection.record(),
                **settings,
            },
        )

    where = f"{out_dir}" + (" (test mode)" if test else "")
    msg = (
        f"Greulich fit: {len(written)} figure/table file(s) and "
        f"{len(normalised)} normalised figure(s) under {where}"
    )
    if failures:
        msg += f"; {len(failures)} metric(s) failed: {'; '.join(failures[:2])}"
    # A narrowed run says so, and a position asked for that the table does not
    # hold is named, as in the other analyses.
    positions_missing = report_positions_without_data(
        selection.requested(test=test, analysed=selection.numbers),
        selection.numbers,
        callback=progress_callback,
        config=config,
    )
    if positions_missing:
        msg += (
            f"; {len(positions_missing)} position(s) produced no data: "
            + display_position_list(config, positions_missing)
        )
    if declared_excluded:
        msg += "; declared excluded: " + "; ".join(
            f"{p} ({r})" for p, r in declared_excluded.items()
        )
    if sparse_excluded:
        msg += f"; excluded sparse channel(s): {', '.join(sorted(sparse_excluded))}"
    if coupled_excluded:
        msg += (
            f"; excluded with a sparse partner: {', '.join(sorted(coupled_excluded))}"
        )
    msg += selection.note()
    return StageResult(
        "growth_model",
        0,
        msg,
        {
            "files_written": len(written) + len(normalised),
            "metrics": list(metrics),
            "failures": failures,
            "sparse_channels_excluded": sorted(sparse_excluded),
            # What the partner's count left out: always present, so a
            # report from before the coupled gate is recognisable by its absence.
            "coupled_excluded": sorted(coupled_excluded),
            # Per split, the sparse gate's "could not run" reason and the coupled
            # gate's "not applied" note, the key every gating
            # stage reports them under; always present.
            "sparse_gate_notes": sparse_notes,
            # The user's declared exclusions, with their reasons:
            # out of the fit AND its level-0 baseline.
            "declared_excluded": declared_excluded,
            # The positions read, when positions.selected narrowed the run, and
            # those asked for that the table does not hold.
            **selection.record(),
            "positions_without_data": positions_missing,
            # What a notification carries: the whole chamber's only.
            "key_plots": [p for p in written if str(p).endswith(".png")]
            if analysis_scope == WHOLE_CHAMBER
            else [],
            "normalised_plots": normalised,
        },
    )


#: Written into the output dir when every metric's fit refused the data.
SKIP_RECORD_NAME = "_growth_model_skipped.json"


def verify_growth_model_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
) -> dict[str, Any]:
    """Check the Greulich fit against the record THIS run wrote beside it.

    [INV-11] mirrors ``run()``: the same output root (``Verifications/`` under
    ``--test``), and the same SKIP — a categorical axis has no dose, so run()
    returns rc=0 having written nothing and the verifier must agree rather than
    report the absent directory as a loss.

    Outputs here are never cleared, so an existence check gets strictly more
    permissive with time: last week's fit satisfies this week's verifier. Hence
    ``manifest_contradicts_disk`` on the ``_job.json`` ``run()`` writes last.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Check what a `test=True` run writes, under
            `Growth_rates_analysis/Verifications/<scope>/growth_model/`, instead of the
            full run's outputs, in the same scope ([INV-11]).
    """
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}
    source_dir = Path(src_str)
    # The records carry the replicate gate: an unreadable
    # declaration is the verdict run() returns for it, never a traceback.
    # [INV-11] like run(), the gate is built once and every scope shares it,
    # never one built per scope. Read quietly: the same roles, so
    # the same gate, without printing the sheet's warnings run() printed.
    try:
        gate = replicate_gate(config, quiet=True)
    except DeclaredExclusionError as exc:
        return {"ok": False, "error": str(exc)}
    # [INV-11] what run() refuses.
    if refusal := pooled_table_refusal(_input_root(source_dir), source_dir):
        return {"ok": False, "error": refusal}
    # [INV-11] the scopes run() fitted: the same call on the same root.
    parts = {
        scope: _verify_scope(config, source_dir, scope, gate=gate, test=test)
        for scope in scopes_available(_input_root(source_dir))
    }
    whole = parts[WHOLE_CHAMBER]
    if len(parts) == 1:
        return whole
    out: dict[str, Any] = {
        "ok": all(r.get("ok") for r in parts.values()),
        "found": [f for r in parts.values() for f in r.get("found") or []],
        "missing": [m for r in parts.values() for m in r.get("missing") or []],
    }
    stale = "; ".join(f"{s}: {r['stale']}" for s, r in parts.items() if r.get("stale"))
    if stale:
        out["stale"] = stale
    skipped = {s: r["skipped"] for s, r in parts.items() if r.get("skipped")}
    if skipped:
        out["skipped"] = skipped
    for key in ("error",):
        if whole.get(key):
            out[key] = whole[key]
    return out


def _verify_scope(
    config: Mapping[str, Any],
    source_dir: Path,
    analysis_scope: str,
    *,
    gate: ReplicateGate,
    test: bool,
) -> dict[str, Any]:
    """One scope's fit against the record its run wrote, under ``gate``, the
    one `verify_growth_model_outputs` built for every scope."""
    # [INV-11] the same derivation run() uses: input, output and skip, read
    # without printing the sheet's warnings again.
    growth_csv, out_dir, no_dose = _resolve_scope_job(
        config, source_dir, analysis_scope, test=test, quiet=True
    )
    if no_dose:
        return {"ok": True, "skipped": no_dose, "found": [], "missing": []}
    if not growth_csv.is_file():
        return {"ok": False, "missing": [str(growth_csv)], "found": []}
    # The positions run() read: a record from another selection is stale.
    selection = table_position_selection(config, growth_csv)
    skip_record = out_dir / SKIP_RECORD_NAME
    if skip_record.is_file():
        try:
            rec = json.loads(skip_record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rec = {}
        # The matcher, not `==`: it also accepts a record written before the
        # mtime grid went in.
        if not inputs_fingerprint_matches(
            str(rec.get("inputs_fingerprint") or ""), [growth_csv]
        ):
            return {
                "ok": False,
                "stale": [
                    f"{skip_record.name}: recorded for a different growth_data.csv"
                ],
                "found": [],
                "missing": [],
            }
        moved = selection.moved_from(rec) or _settings_moved(
            rec, _recorded_settings(config, source_dir, gate)
        )
        if moved:
            return {
                "ok": False,
                "stale": [f"{skip_record.name}: {moved}"],
                "found": [],
                "missing": [],
            }
        return {
            "ok": True,
            "skipped": rec.get("reason", ""),
            "found": [],
            "missing": [],
        }
    if not out_dir.is_dir():
        return {"ok": False, "missing": [str(out_dir)], "found": []}

    # Mirror the write: a manifest per split directory, plus the root for an
    # unsplit experiment. A directory with no manifest is deliberately NOT a
    # contradiction — every experiment fitted before this stage recorded one has
    # none — so an absent record reports clean rather than failing the corpus.
    stale_parts = [
        f"{d.name}: {reason}"
        for d in sorted({out_dir, *(p.parent for p in out_dir.rglob("_job.json"))})
        if d.is_dir() and (reason := manifest_contradicts_disk(d, owns_dir=False))
    ]
    # A fit drawn under other factor bindings (a group_by change regroups the
    # curves) or another replicate gate (a declared exclusion leaves the fit);
    # a record from before the keys reads as current.
    run_record = out_dir / RUN_RECORD_NAME
    records = sorted(out_dir.rglob(JOB_MANIFEST_NAME))
    settings = (
        _recorded_settings(config, source_dir, gate)
        if records or run_record.is_file()
        else {}
    )
    stale_parts += [
        f"{r.parent.name}: {moved}"
        for r in records
        if (moved := _record_moved(r, settings))
    ]
    # The normalised figures are in these same directories, named
    # by the same record. The run record says which directories those are, so a
    # directory deleted whole is a contradiction too, not a silent pass.
    if run_record.is_file():
        try:
            rec = json.loads(run_record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rec = {}
        if not inputs_fingerprint_matches(
            str(rec.get("inputs_fingerprint") or ""), [growth_csv]
        ):
            stale_parts.append(
                f"{RUN_RECORD_NAME}: recorded for a different growth_data.csv"
            )
        moved = selection.moved_from(rec)
        if moved:
            stale_parts.append(f"{RUN_RECORD_NAME}: {moved}")
        moved = _settings_moved(rec, settings)
        if moved:
            stale_parts.append(f"{RUN_RECORD_NAME}: {moved}")
        for rel in rec.get("dirs") or []:
            if not (out_dir / rel / JOB_MANIFEST_NAME).is_file():
                stale_parts.append(f"{rel}: the run wrote it and its record is gone")
    stale = "; ".join(stale_parts)
    found = [
        str(p.relative_to(source_dir))
        for p in sorted(out_dir.rglob("*"))
        if p.is_file() and p.suffix in (".png", ".csv") and p.stat().st_size > 0
    ]
    return {
        "ok": bool(found) and not stale,
        "found": found,
        "missing": [] if found else [f"{out_dir}: no non-empty figure or table"],
        **({"stale": stale} if stale else {}),
    }
