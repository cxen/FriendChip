"""Growth significance between the grouping levels of one experiment.

Reads each scope's ``growth_data.csv`` and the grouping factor. Writes to
``Growth_rates_analysis/<scope>/significance/[<split>/]``, per channel and for each
growth metric:

* a summary of each group, and a one-way ANOVA with Tukey HSD and effect sizes;
* Kruskal–Wallis with Dunn, which assume no distribution, as a check on the ANOVA;
* Dunnett against level 0, on a numeric dose with a zero;
* box plots with letters on any axis, and group means with their 95% CI on a numeric
  dose;
* ``percell_growth_violins_*``: the per-window rates of every split, with the tables
  behind them.

The wiki page gives the file names. The axis in them is the bound factor's
(``axis_slug``).

Builds on ideas of the Image Analysis Applet (A. Vaidyanathan), written for FriendChip
from a behaviour specification; see THIRD_PARTY_NOTICES.
"""

from __future__ import annotations

import contextlib
import filecmp
import hashlib
import json
import logging
import math
import os
import shutil
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
import statsmodels.api as sm
import statsmodels.formula.api as smf
from matplotlib.colors import to_rgb
from scipy.stats import f_oneway, kruskal, norm, rankdata
from scipy.stats import t as student_t
from statsmodels.stats.multicomp import pairwise_tukeyhsd

from friendchip.config.adapters import source_directory
from friendchip.config.store import DEFAULT_DORMANT_THRESHOLD_PER_HOUR
from friendchip.io.names import position_name
from friendchip.io.scopes import (
    FAMILY_INTERFACE,
    FAMILY_INTERFACE_BOTH,
    NOT_IN_SCOPE,
    WHOLE_CHAMBER,
    growth_data_csv,
    interface_scope,
    is_interface_scope,
    parse_scope,
    resolve_unselected,
    scope_file_suffix,
    scope_output_dir,
    scopes_available,
    unselected_by_position,
)
from friendchip.io.splits import (
    ROOT_SPLIT_TOKEN,
    VERIFICATIONS_DIR_NAME,
    split_file_suffix,
    split_log_phrase,
    split_output_dir,
)
from friendchip.io.tempnames import TEMP_SUFFIX
from friendchip.runners._helpers import (
    ANALYSIS_DIR_NAME,
    PLOT_DPI,
    PROXIMITY_CSV_NAME,
    SENSITIVITY_MIN_CELLS,
    VIOLIN_MIN_OBSERVATIONS,
    BinnedValues,
    DeclaredExclusionError,
    GroupAxis,
    GroupingUnavailable,
    PositionSelection,
    ProgressCallback,
    ReplicateGate,
    ResumeDecision,
    SplitLineage,
    ViolinPanel,
    _apply_plot_style,
    _clear_stale_outputs,
    _emit,
    _fit_random_intercept,
    _fit_title,
    _random_intercept_variance,
    _resolve_split_ranges,
    _resolve_tracking_root,
    _save_figure_atomic,
    _section,
    _stale_patterns,
    active_exclusions,
    active_footnote,
    active_scope,
    analysis_positions,
    axis_column,
    axis_is_numeric,
    axis_label,
    axis_slug,
    axis_title_suffix,
    axis_vs_phrase,
    bin_values,
    build_group_map,
    chamber_violin,
    channel_color_map,
    channel_colour,
    channel_display_order,
    channel_legend,
    channel_styles,
    count_only_gate,
    coverage_message,
    deterministic_jitter,
    display_position_list,
    display_position_number,
    dose_axis,
    dose_splits,
    draw_violins,
    drop_sparse_channels,
    dunnett_against_level_zero,
    experiment_cell_group,
    experiment_cell_groups,
    fingerprint_inputs,
    force_recompute,
    friendchip_tempdir,
    group_map_or_pooled,
    growth_channels,
    has_positive_baseline,
    inputs_fingerprint_matches,
    interface_thresholds,
    interface_verdicts,
    job_is_complete,
    job_manifest_path,
    kept_warnings,
    left_out_items,
    level_coverage,
    level_group_label,
    level_text,
    levels_are_dose,
    log_declared_exclusions,
    log_resume_decision,
    member_cell_identity,
    metric_label,
    metric_owner,
    metric_token,
    metric_unit,
    name_axis_columns,
    name_with_metric,
    note_coupling,
    note_sparse,
    pooled_table_refusal,
    position_numbers,
    read_job_manifest,
    rekey_by_source_track,
    replicate_gate,
    replicate_gate_record,
    report_positions_without_data,
    resolve_expt_config,
    resolve_growth_metrics,
    run_jobs_parallel,
    save_csv_atomic,
    save_json_atomic,
    sensitivity_gate,
    set_active_axis,
    shown_names,
    sort_for_output,
    split_lineage,
    split_rate_tables,
    split_record_decision,
    splits_preview,
    stale_cut_refusal,
    table_position_selection,
    tint,
    violin_limits,
    wrap_level,
    write_job_manifest,
)
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.growth_significance")

#: A re-run skips a split whose outputs are current. Read by
#: ``friendchip plan``; ``preview_resume`` counts them.
RESUMES_WORK = True

#: What the tables and figures MEAN, recorded in each split's ``_job.json``. A
#: split whose record still matches is reused as it stands, so bump this with any
#: change to what a file here holds or shows: without it the change reaches an
#: analysed experiment only under ``--force``.
_OUTPUT_DEFINITION = "per-split-resume-v1"

#: Record keys: the fingerprint of the split's own ``growth_data.csv`` rows, the
#: warnings its analysis gave (repeated while the split is kept), the per-cell
#: files it wrote, and the parts that raised (the split is then redone).
_ROWS = "growth_rows"
_WARNINGS = "warnings"
_PERCELL_FILES = "percell_outputs"
_NOT_WRITTEN = "parts_not_written"

#: The key of a scope's run record (`RUN_RECORD_NAME`) naming the splits the run
#: found no row to test in and cleared; absent when there is none.
_EMPTIED = "splits_emptied"

# Runner-local: single use, no cross-runner duplication to centralise.
SIGNIFICANCE_DIR_NAME = "significance"

# A --test run keeps the first this-many channels (sorted) and the first
# this-many rows of each (channel, level) group.
_TEST_MAX_CHANNELS = 2
_TEST_ROWS_PER_GROUP = 5

_DEFAULTS: dict[str, Any] = {
    "metric": "both",
    "alpha": 0.05,
    "dormant_threshold": DEFAULT_DORMANT_THRESHOLD_PER_HOUR,
}

# Conservative per-position RAM budget for the single-cell read (probe→size→cap):
# each worker loads one position's two updated CSVs (single column).
_SINGLE_CELL_RAM_PER_JOB_BYTES = 512 * 2**20

_SINGLE_CELL_COL = "growth_rate_sliding_window"

#: Track identity on the lineage CSV, best first. A tracked cell supplies MANY
#: sliding-window rows, so a row count is a WINDOW count and never a cell count.
#: `source_trackID` is the pre-jump-gate cell; `trackID` is the gated segment, several
#: of which can belong to one cell — so the first present is the one that counts
#: distinct cells.
_TRACK_ID_COLS: tuple[str, ...] = ("source_trackID", "trackID")

#: The per-cell family's observation unit, stated in every table it writes. The
#: estimator is WINDOW-weighted (one row per sliding window, not per cell); that
#: is the shipped scientific policy and this column says so rather than changing it.
_OBSERVATION_UNIT = "sliding_window"

#: Normalised track-identity column on the frame `_single_cell_job` returns.
_TRACK_KEY = "track_key"

#: ``attrs`` key of that frame: the tables the job found and could not read.
_UNREADABLE = "unreadable_tables"

# Both growth trajectories (positive-only + signed) are carried side-by-side via
# the shared resolver (`resolve_growth_metrics`); `metric="both"` (the default)
# runs both. Output files are {metric}_-tokened so they coexist without collision.
_resolve_metrics = resolve_growth_metrics


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


#: The prefix a position identifier may carry (`Pos03`, `pos3`), any case.
_POSITION_PREFIX = "pos"


def _position_join_key(value: object) -> str:
    """The string key a growth row and a level row are joined on.

    ``Pos03`` / ``pos3`` / ``3`` / ``3.0`` / ``"016"`` all name position 3 or 16:
    surrounding whitespace and a leading ``pos`` (any case) are dropped, and a
    numeric remainder is TRUNCATED to its integer digits (``3.7`` → ``3``).
    Anything that does not read as a number is returned as the stripped text
    (``PosA`` → ``A``); ``None`` is the empty key, and a NaN is the text ``nan``.
    """
    if value is None:
        return ""
    text = str(value).strip()
    if text[: len(_POSITION_PREFIX)].lower() == _POSITION_PREFIX:
        text = text[len(_POSITION_PREFIX) :]
    try:
        return str(int(float(text)))
    except (TypeError, ValueError):
        # Not a number — or a NaN, whose truncation is a ValueError too.
        return text


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------


def _discover_split_labels(
    growth_path: str,
    positions: Collection[int] | None = None,
) -> list[str]:
    """Distinct non-empty ``split_label`` values in growth_data.csv, sorted; with
    ``positions``, only those the rows of these position numbers hold (a
    ``positions.selected`` narrowing).

    Splits are sequential MEDIA SWITCHES (never pooled), so a
    pooled test both pseudoreplicates — one position contributes one row per
    split — and averages different media together, with the variance dominated
    by the media change rather than by dose. An empty list means the experiment
    is unsplit and the analysis stays flat, which is also the pre-split-awareness
    behaviour for such experiments (so their outputs are unchanged).
    """
    try:
        head = pd.read_csv(growth_path, nrows=0)
        if "split_label" not in head.columns:
            return []
        wanted = ["split_label"] + (
            ["position"] if positions is not None and "position" in head.columns else []
        )
        rows = pd.read_csv(growth_path, usecols=wanted)
        if len(wanted) > 1:
            rows = rows[position_numbers(rows["position"]).isin(list(positions or ()))]
        col = rows["split_label"]
    except (ValueError, OSError) as exc:
        logger.debug("Could not read split_label from %s: %s", growth_path, exc)
        return []
    labels = {str(v).strip() for v in col.dropna().unique() if str(v).strip()}
    return sorted(labels)


def _resolve_split_labels(
    analysis_dir: Path,
    scope: str = WHOLE_CHAMBER,
    selection: PositionSelection | None = None,
) -> list[str]:
    """The split scopes this runner analyses — the ONE resolver ``run()`` and
    ``verify_*`` share, so the verifier cannot re-derive a different set ([INV-11]).

    The canonical ``growth_data.csv`` states its splits in a column; no table,
    no splits. A narrowing ``selection`` (`table_position_selection`) keeps the splits
    its positions' rows hold: a split only other positions reach is not
    analysed, so not expected.
    """
    growth_csv = growth_data_csv(analysis_dir, scope)
    if growth_csv.exists():
        positions = (
            selection.numbers if selection is not None and selection.narrowed else None
        )
        return _discover_split_labels(str(growth_csv), positions)
    return []


def _level_frame(cm_path: str, axis: GroupAxis | None) -> pd.DataFrame:
    """``position_norm`` + ``level`` for every position the experiment declares.

    The AXIS is the source. ``cm_concentrations.csv`` is a table this pipeline
    DERIVES, and its writer is a legacy-schema parser: against the current
    ``Metadata.txt`` schema its ``Cm`` column holds the carbon source, so on
    the 2026-08-04 experiment reading it grouped growth by ``"Glucose"``. It only escaped
    notice because a *categorical* axis already bypassed the column — the file
    was still the position list, and a numeric or unbound axis fell straight
    through to it.

    Levels may be numeric OR categorical; they are group keys either way
    (the grouping axis may be categorical). The derived table stays
    as the fallback for a pre-F2 experiment that has no sample sheet at all, and
    is read exactly as before there.
    """
    if axis is not None and axis.values:
        rows = [
            {"position_norm": _position_join_key(pos), "level": level}
            for pos, level in axis.values.items()
        ]
        df = pd.DataFrame(rows, columns=["position_norm", "level"])
        if not axis.numeric:
            return df
        # A numeric axis keeps its float dtype, as the pre-2026-08-09 read did.
        df["level"] = pd.to_numeric(df["level"], errors="coerce")
        return df

    # derived-table-fallback: no sample sheet resolved, so the legacy table is
    # the only statement of the axis a pre-F2 experiment has.
    if not Path(cm_path).exists():
        raise FileNotFoundError(
            f"No grouping axis: Metadata.txt did not resolve one and {cm_path} "
            "does not exist either. Every grouped analysis needs a sample sheet "
            "— see wiki/Experiment-Factors.md."
        )
    derived = pd.read_csv(cm_path)
    if "Pos" not in derived.columns:
        raise ValueError("cm_concentrations.csv must contain a 'Pos' column")
    if "Cm" not in derived.columns:
        raise ValueError("cm_concentrations.csv must contain a 'Cm' column")
    derived = derived.copy()
    derived["position_norm"] = derived["Pos"].apply(_position_join_key)
    # Detect a categorical axis from the DATA: coercing blindly turns every
    # medium name into NaN, and the fail-fast downstream then reports "Missing Cm
    # concentration" for all 20 positions — a misleading error for a file that is
    # perfectly populated.
    numeric = pd.to_numeric(derived["Cm"], errors="coerce")
    populated = derived["Cm"].astype(str).str.strip().ne("")
    if numeric.isna().all() and bool(populated.any()):
        derived["level"] = derived["Cm"]
    else:
        derived["level"] = numeric
    return derived[["position_norm", "level"]]


#: Growth-table columns every level statistic needs besides the metric.
_GROWTH_KEY_COLUMNS: tuple[str, ...] = ("position", "channel")


def read_growth_with_levels(
    growth_csv: str,
    level_table_csv: str,
    metric: str,
    axis: GroupAxis | None = None,
    *,
    gate: ReplicateGate | None = None,
    positions: Collection[int] | None = None,
    dropped_out: list[str] | None = None,
    declared_out: list[str] | None = None,
    coupled_out: list[str] | None = None,
    sensitivity_out: list[pd.DataFrame] | None = None,
    verdict_out: list[Any] | None = None,
    quiet: bool = False,
) -> pd.DataFrame:
    """One scope's growth rows, each with its grouping level and group label.

    The order of the steps changes the result. ``positions`` removes the other
    positions' rows first. Whether every position has a level is judged on the
    rows left. Then the replicate gate removes rows, and last, rows without a
    measured metric go.

    ``level_table_csv`` is read only when no ``axis`` resolves (:func:`_level_frame`).

    What each gate left out is added to the list given for it: ``dropped_out``,
    ``declared_out`` and ``coupled_out``. ``verdict_out`` gets
    the gate's verdict for the figures' captions.

    ``sensitivity_out`` gets the same rows through the stricter gate
    (:func:`sensitivity_gate`). The returned frame does not change.

    Raises FileNotFoundError when the growth table is absent. Raises ValueError for a
    missing column ("missing required columns", which ``_run_scope`` reads as a skip),
    for levels on only some positions, and when no row is left.

    Args:
        growth_csv: Path of the scope's `growth_data.csv`.
        level_table_csv: Path of the derived `cm_concentrations.csv`, the fallback level
            source when `axis` has no values.
        metric: The growth-rate column analysed; it becomes `metric_value`.
        axis: The bound grouping factor, whose per-position values give each row its
            level; `None` falls back to `level_table_csv`.
        gate: The stage's replicate gate; `None` turns the sparse, declared and coupled
            exclusions off.
        positions: The position numbers to keep, read before anything else; `None`
            keeps every position of the table.
        dropped_out: Appended to with the sparse position × channel names, when given.
        declared_out: Appended to with the declared-out positions and their reasons,
            when given.
        coupled_out: Appended to with the rows the coupled gate left out, when given.
        sensitivity_out: Appended to with the `SENSITIVITY_MIN_CELLS` sensitivity
            frame, when given and it applies.
        verdict_out: Appended to with the gate's verdict over the whole table, when
            given.
        quiet: Say nothing of what the gates left out: a check or a preview of a run
            that says it itself.
    """
    say = logger.debug if quiet else logger.warning
    if not Path(growth_csv).exists():
        raise FileNotFoundError(f"Growth data not found: {growth_csv}")
    frame = pd.read_csv(growth_csv)
    absent = sorted({*_GROWTH_KEY_COLUMNS, metric} - set(frame.columns))
    if absent:
        raise ValueError(f"Growth data missing required columns: {absent}")
    if positions is not None:
        frame = frame[position_numbers(frame["position"]).isin(list(positions))]
        frame = frame.reset_index(drop=True)

    frame["position_norm"] = frame["position"].apply(_position_join_key)
    frame["channel"] = frame["channel"].astype(str).str.strip()
    frame = frame.merge(
        _level_frame(level_table_csv, axis), on="position_norm", how="left"
    )

    level_by_position = dict(
        zip(frame["position"].astype(str), frame["level"], strict=True)
    )
    coverage = level_coverage(
        frame["position"].astype(str).unique().tolist(), level_by_position
    )
    if coverage.status == "partial":
        raise ValueError(
            coverage_message(
                coverage,
                axis,
                extra="Every position needs a level for the significance tests.",
            )
        )

    sparse = drop_sparse_channels(
        frame, gate if gate is not None else count_only_gate(0.0)
    )
    if verdict_out is not None:
        verdict_out.append(sparse)
    if sparse.declared:
        say(
            "Left %d declared-excluded position(s) out of the level statistics: %s",
            len(sparse.declared),
            ", ".join(sparse.declared),
        )
        if declared_out is not None:
            declared_out.extend(sparse.declared)
    if sparse.dropped:
        say(
            "Excluded %d sparse position/channel row(s) from the level "
            "statistics (%s): %s",
            len(sparse.dropped),
            sparse.reason,
            ", ".join(sparse.dropped),
        )
        if dropped_out is not None:
            dropped_out.extend(sparse.dropped)
    elif not sparse.applied and sparse.reason and verdict_out is None:
        # A caller collecting the verdict says it once per split itself
        # (`note_sparse`); this runs once per (split, metric).
        say("Sparse-channel gate: %s", sparse.reason)
    if sparse.coupled:
        say(
            "Excluded %d position/channel row(s) whose prototroph / auxotroph "
            "partner is below the gate (coupled gate): %s",
            len(sparse.coupled),
            ", ".join(sparse.coupled),
        )
        if coupled_out is not None:
            coupled_out.extend(sparse.coupled)
    if (
        sensitivity_out is not None
        and gate is not None
        and sparse.applied
        and 0 < float(gate.min_cells or 0) < SENSITIVITY_MIN_CELLS
    ):
        # Nothing surviving the stricter gate is not an error, and not silence:
        # an EMPTY frame is appended, so the *_min_cells_40 columns are written
        # blank (n 0) and the footnote fires - the baseline moved to nothing
        # (review).
        strict = drop_sparse_channels(frame, sensitivity_gate(gate)).kept
        try:
            sensitivity_out.append(_prepare_level_frame(strict, metric, quiet=True))
        except ValueError:
            sensitivity_out.append(strict.iloc[0:0].assign(metric_value=[]))
    return _prepare_level_frame(sparse.kept, metric, quiet=quiet)


def _prepare_level_frame(
    kept: pd.DataFrame, metric: str, *, quiet: bool = False
) -> pd.DataFrame:
    """The tail of :func:`read_growth_with_levels`, shared with its sensitivity
    frame: a numeric ``metric_value`` (rows without one dropped) and the group
    label of each level. Raises ValueError for a frame with nothing left."""
    frame = kept.copy()
    frame["metric_value"] = pd.to_numeric(frame[metric], errors="coerce")
    unmeasured = int(frame["metric_value"].isna().sum())
    if unmeasured:
        if not quiet:
            logger.info("Dropping %d row(s) with no %s value", unmeasured, metric)
        frame = frame[frame["metric_value"].notna()]
    if frame.empty:
        raise ValueError(
            "No records remain after merging growth and cm concentration data."
        )

    frame = frame.copy()
    if pd.api.types.is_numeric_dtype(frame["level"]):
        frame["level"] = frame["level"].astype("float64")
        frame["level_label"] = frame["level"].map(level_group_label)
    else:
        # A categorical level is its own group key, verbatim: the formatter would
        # turn a numeric-LOOKING name ("0.00010") into another string.
        frame["level_label"] = [str(v) for v in frame["level"]]
    return frame


# ---------------------------------------------------------------------------
# Statistical helpers
# ---------------------------------------------------------------------------


def compact_letter_display(comparisons: pd.DataFrame | None) -> pd.DataFrame | None:
    """Compute compact letter display assignments from a Tukey HSD table.

    Insert-and-absorb algorithm: a letter denotes a set of groups that are pairwise
    *not* significantly different. Start with every group in one set, then for each
    significantly-different pair split any set containing both (dropping sets that
    become a subset of another). The naive "first letter wins then drop" greedy is
    wrong on overlapping comparisons — e.g. A≈B, B≈C, A≠C must yield A=a, B=ab, C=b,
    but the greedy drops B after it takes A's letter and never shares with C.

    Args:
        comparisons: A Tukey HSD table with `group1`, `group2` and `reject` columns;
            `None` or empty gives `None`.
    """
    if comparisons is None or comparisons.empty:
        return None

    pairs = comparisons[["group1", "group2", "reject"]].drop_duplicates(
        subset=["group1", "group2"]
    )
    groups = sorted(
        str(g) for g in pd.unique(pd.concat([pairs["group1"], pairs["group2"]]))
    )
    different = {
        (str(r["group1"]), str(r["group2"]))
        for _, r in pairs.iterrows()
        if bool(r["reject"])
    }

    def are_different(a: str, b: str) -> bool:
        return (a, b) in different or (b, a) in different

    columns: list[set[str]] = [set(groups)]
    for i, a in enumerate(groups):
        for b in groups[i + 1 :]:
            if not are_different(a, b):
                continue
            split: list[set[str]] = []
            for col in columns:
                if a in col and b in col:
                    split.append(col - {a})
                    split.append(col - {b})
                else:
                    split.append(col)
            # Absorb: keep only maximal sets (drop empties and strict subsets).
            kept: list[set[str]] = []
            for col in split:
                if not col or col in kept:
                    continue
                if any(col < other for other in split if other is not col):
                    continue
                kept.append(col)
            columns = kept

    # One letter per set; order by smallest member so the lowest group keeps "a".
    columns.sort(key=min)
    letters: dict[str, str] = {g: "" for g in groups}
    for idx, col in enumerate(columns):
        letter = chr(ord("a") + idx)
        for g in col:
            letters[g] += letter

    return pd.DataFrame(
        {
            "level_label": list(letters.keys()),
            "CLD": list(letters.values()),
        }
    )


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------


#: (threshold, stars) for an adjusted p-value, strictest first. FIXED cut-offs,
#: independent of the configured alpha.
_STAR_THRESHOLDS: tuple[tuple[float, str], ...] = (
    (0.001, "***"),
    (0.01, "**"),
    (0.05, "*"),
)

# Box + strip geometry, as fractions of the channel's value range R. The CLD
# letters sit LETTER_LIFT·R above their own group; the brackets start
# BRACKET_BASE·R above the tallest point they span AND LETTER_CLEAR·R above the
# top of every letter under them (letters and legs share x, so a
# leg used to run through the taller group's letter), and stack in tiers
# BRACKET_STEP·R apart. The y-limits leave FLOOR_PAD·R under the data and at
# least MIN_TOP_ROOM·R + TOP_PAD·R over it.
_BRACKET_BASE = 0.12
_BRACKET_STEP = 0.08
_BRACKET_TIP = 0.4  # bracket height, in steps
_STAR_LIFT = 0.05  # stars above the bracket, in steps
_LETTER_LIFT = 0.07
_LETTER_CLEAR = 0.04
_FLOOR_PAD = 0.1
_MIN_TOP_ROOM = 0.18
_TOP_PAD = 0.12
#: A tick label longer than this asks for the smaller tick font.
_LONG_TICK_CHARS = 12


def _significance_stars(p_value: float) -> str:
    """``***`` / ``**`` / ``*`` for p < 0.001 / 0.01 / 0.05, else ``""`` (NaN too)."""
    for threshold, stars in _STAR_THRESHOLDS:
        if p_value < threshold:
            return stars
    return ""


def _value_span(values: pd.Series) -> tuple[float, float, float]:
    """(min, max, range) of a value column; a flat column has range 1.0."""
    top = float(values.max())
    bottom = float(values.min())
    spread = top - bottom
    return bottom, top, (spread if spread != 0 else 1.0)


def _draw_significance_brackets(
    ax: plt.Axes,
    frame: pd.DataFrame,
    comparisons: pd.DataFrame | None,
    ticks: list[str],
    value_col: str,
    letter_tops: dict[int, float] | None = None,
    *,
    draw: bool = True,
    glyph: float = 0.0,
) -> float:
    """Draw stacked significance brackets over a box plot whose tick i sits at x = i.

    Each rejected pair with stars gets one bracket when both its groups are ticks,
    narrowest span first, then smallest p. A bracket clears the tallest point of every
    group it spans, intermediate ticks included, and the top of every CLD letter over
    those ticks (``letter_tops``: tick → the letter's top in data units). It sits one
    tier above any bracket already drawn over one of those ticks.

    Returns the room the brackets need above the data maximum, the top star included, or
    0.0 when there is no bracket. ``draw=False`` returns the room without drawing,
    because :func:`plot_levels_box_strip` needs it before the limits exist.

    ``glyph`` is a star's height in data units under the final limits. A tier is at
    least tall enough that a star clears the bracket above it.
    """
    if comparisons is None or comparisons.empty:
        return 0.0
    position = {label: idx for idx, label in enumerate(ticks)}
    spans: list[tuple[int, float, int, int, str]] = []
    for order_idx, (_, row) in enumerate(comparisons.iterrows()):
        try:
            first, second = str(row["group1"]), str(row["group2"])
            rejected = bool(row["reject"])
            if "p-adj" in row.index:
                p_value = float(row["p-adj"])
            elif "pvalue" in row.index:
                p_value = float(row["pvalue"])
            else:
                p_value = float("nan")
        except (KeyError, TypeError, ValueError):
            continue
        stars = _significance_stars(p_value)
        if not rejected or not stars or first not in position or second not in position:
            continue
        left, right = sorted((position[first], position[second]))
        spans.append((order_idx, p_value, left, right, stars))
    if not spans:
        return 0.0
    spans.sort(key=lambda s: (s[3] - s[2], s[1], s[0]))

    _, top, spread = _value_span(frame[value_col])
    base = _BRACKET_BASE * spread
    # Within a tier: the tip (TIP·step), the star's lift (STAR_LIFT·step), the
    # star (glyph) and a clearance the size of the lift again.
    step = max(
        _BRACKET_STEP * spread,
        glyph / (1.0 - _BRACKET_TIP - 2 * _STAR_LIFT) if glyph > 0 else 0.0,
    )
    tier = [0] * len(ticks)
    labels = frame["level_label"]
    reach = float("-inf")
    for _, _, left, right, stars in spans:
        covered = frame.loc[labels.isin(ticks[left : right + 1]), value_col]
        tallest = float(covered.max()) if len(covered) else top
        stack = max(tier[left : right + 1])
        floor = tallest + base
        if letter_tops:
            under = [letter_tops[i] for i in range(left, right + 1) if i in letter_tops]
            if under:
                floor = max(floor, max(under) + _LETTER_CLEAR * spread)
        y_low = floor + stack * step
        y_high = y_low + _BRACKET_TIP * step
        star_y = y_high + _STAR_LIFT * step
        if draw:
            ax.plot(
                [left, left, right, right],
                [y_low, y_high, y_high, y_low],
                color="black",
                linewidth=0.9,
            )
            ax.text(
                (left + right) / 2,
                star_y,
                stars,
                ha="center",
                va="bottom",
                fontsize=10,
            )
        for idx in range(left, right + 1):
            tier[idx] = stack + 1
        reach = max(reach, star_y + glyph - top)
    return max(reach, base)


def _glyph_height_fraction(fig: Any, ax: Any, texts: list[Any]) -> float:
    """The tallest of ``texts`` as a fraction of the axes' height, after a tight
    layout of the figure as it stands (a 10 pt ``**`` probe when ``texts`` is
    empty, removed again). A fraction of
    the axes is what stays constant while the limits move, so the caller can
    convert it to data units for any range."""
    probe = None
    if not texts:
        # No letters (no CLD): measure a star, the brackets' own glyph.
        probe = ax.text(0, 0, "**", fontsize=10, va="bottom")
        texts = [probe]
    try:
        fig.tight_layout()
        renderer = fig.canvas.get_renderer()
        axes_px = ax.get_window_extent(renderer).height
        if axes_px <= 0:
            return 0.0
        return max(t.get_window_extent(renderer).height for t in texts) / axes_px
    finally:
        if probe is not None:
            probe.remove()


def _tick_order(frame: pd.DataFrame) -> list[str]:
    """The frame's own group labels, ordered by their level.

    Built from ``level_label`` itself — never by re-formatting ``level`` — so the
    ``order=`` handed to seaborn names exactly the groups the data contains.
    Levels that cannot be compared keep first-occurrence order.
    """
    first_level: dict[str, Any] = {}
    for label, level in zip(frame["level_label"], frame["level"], strict=True):
        first_level.setdefault(str(label), level)
    labels = list(first_level)
    try:
        return sorted(labels, key=lambda lab: first_level[lab])
    except TypeError:
        return labels


def plot_levels_box_strip(
    frame: pd.DataFrame,
    channel: str,
    metric: str,
    out_path: str | Path,
    value_col: str,
    comparisons: pd.DataFrame | None,
    colours: dict[str, str],
    axis: GroupAxis | None = None,
    y_label: str | None = None,
) -> None:
    """Box + jittered strip of one channel's values per level, with CLD letters
    and significance brackets from ``comparisons`` (a Tukey table, or None).

    Shared by this runner and ``growth_significance_multi``. Draw order is
    pixel-visible (later artists sit on top, and the style door reads the
    limits set before it), so it is fixed: boxes, strip, letters, provisional
    limits, ticks, style, title, then the brackets — stacked above the letters
    and solved against the final floor and layout — and the final
    limits. An empty frame draws and writes nothing.

    Args:
        frame: One channel's rows, with `level_label` and `value_col`; empty draws
            nothing.
        channel: The channel (or cell type) drawn, for its colour and the title.
        metric: The metric column the values are of, for the default y label and the
            title.
        out_path: The PNG written (atomically).
        value_col: The column of `frame` plotted.
        comparisons: A Tukey HSD table for the letters and brackets, or `None` for
            neither.
        colours: The channel palette (`channel_color_map`).
        axis: The bound grouping factor, for the x label and the title; `None` uses the
            default dose wording.
        y_label: The y-axis label; `None` uses the metric's label.
    """
    if frame.empty:
        return
    ticks = _tick_order(frame)
    point_colour = channel_colour(colours, channel)
    box_colour = sns.desaturate(point_colour, 0.4)

    fig, ax = plt.subplots(figsize=(7, 5))
    sns.boxplot(
        data=frame,
        x="level_label",
        y=value_col,
        order=ticks,
        color=box_colour,
        showcaps=True,
        showfliers=False,
        boxprops={"edgecolor": "black", "linewidth": 1.0},
        whiskerprops={"linewidth": 0.9},
        medianprops={"color": "black", "linewidth": 1.2},
        ax=ax,
    )
    face = (*to_rgb(box_colour), 0.5)
    for patch in ax.patches:
        patch.set_facecolor(face)
        patch.set_edgecolor("black")
    with deterministic_jitter():
        sns.stripplot(
            data=frame,
            x="level_label",
            y=value_col,
            order=ticks,
            color=point_colour,
            size=6,
            jitter=0.14,
            dodge=False,
            alpha=0.85,
            ax=ax,
        )

    bottom, top, spread = _value_span(frame[value_col])
    #: tick → the letter's baseline (data units).
    letter_base: dict[int, float] = {}
    letter_artists = []
    letters = compact_letter_display(comparisons)
    if letters is not None:
        tick_index = {label: idx for idx, label in enumerate(ticks)}
        for label, cld in zip(letters["level_label"], letters["CLD"], strict=True):
            if label not in tick_index:
                continue
            own = frame.loc[frame["level_label"] == label, value_col]
            y = (float(own.max()) if len(own) else top) + _LETTER_LIFT * spread
            letter_artists.append(
                ax.text(
                    tick_index[label], y, cld, ha="center", va="bottom", fontsize=10
                )
            )
            letter_base[tick_index[label]] = y

    def _solve(floor: float) -> tuple[float, dict[int, float], float]:
        """(the top limit, tick → letter top, a glyph's height) — data units —
        with the bottom limit at ``floor``.

        A letter's height is fixed in POINTS, so in data units it grows with
        the y-range — which the brackets stacked above the letters set. The
        glyph is measured once as a fraction of the axes height (under the
        current limits and layout), then letters → bracket floor → top limit is
        iterated to a fixed point; the glyph is a few % of the axes, so it
        contracts in a step or two."""
        glyph_frac = _glyph_height_fraction(fig, ax, letter_artists)
        hi = top + (_MIN_TOP_ROOM + _TOP_PAD) * spread
        tops: dict[int, float] = {}
        glyph = 0.0
        for _ in range(8):
            glyph = glyph_frac * (hi - floor)
            tops = {i: y + glyph for i, y in letter_base.items()}
            room = max([0.0, *(y - top for y in tops.values())])
            room = max(
                room,
                _draw_significance_brackets(
                    ax,
                    frame,
                    comparisons,
                    ticks,
                    value_col,
                    tops,
                    draw=False,
                    glyph=glyph,
                ),
            )
            new_hi = top + max(room, _MIN_TOP_ROOM * spread) + _TOP_PAD * spread
            converged = abs(new_hi - hi) <= 1e-6 * spread
            hi = new_hi
            if converged:
                break
        return hi, tops, glyph

    # Provisional limits for the style door below (it may lower the floor to
    # show zero); the brackets are placed after it, against the FINAL layout.
    floor = bottom - _FLOOR_PAD * spread
    ax.set_ylim(floor, _solve(floor)[0])

    counts = frame["level_label"].value_counts()
    ax.set_xticks(range(len(ticks)))
    tick_text = [
        f"{wrap_level(label)}\n(n={int(counts.get(label, 0))})" for label in ticks
    ]
    if max((len(label) for label in ticks), default=0) > _LONG_TICK_CHARS:
        ax.set_xticklabels(tick_text, fontsize=8)
    else:
        ax.set_xticklabels(tick_text)

    _apply_plot_style(
        ax,
        xlabel=axis_label(axis),
        ylabel=y_label if y_label else metric_label(metric),
    )
    # Through the wrap helper: a raw set_title clipped "Auxotroph 1 (mCherry)
    # growth vs Antibiotic (µM) — …" at BOTH edges of the 7 in figure.
    ax.set_title(
        _fit_title(
            ax,
            f"{channel_legend(colours, channel)} growth{axis_vs_phrase(axis)} — "
            f"{metric_label(metric, units=False)}",
        ),
        fontsize=13,
        pad=10,
    )
    # The brackets go on last, solved against the final floor (the style door's,
    # which may have widened it to zero) and the final ticks/title layout, so the
    # glyph measured is the glyph saved.
    floor, styled_top = ax.get_ylim()
    hi, letter_tops, glyph = _solve(floor)
    _draw_significance_brackets(
        ax, frame, comparisons, ticks, value_col, letter_tops, glyph=glyph
    )
    ax.set_ylim(floor, max(hi, styled_top))
    fig.tight_layout()
    _save_figure_atomic(fig, out_path, dpi=PLOT_DPI)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Core analysis
# ---------------------------------------------------------------------------


def _plot_strain_overlay(
    summary_df: pd.DataFrame,
    out_dir: str,
    metric: str,
    channel_color_map: dict[str, str],
    axis: GroupAxis | None = None,
    split_suffix: str = "",
) -> str | None:
    """Overlay every channel's growth-vs-Cm (mean ± 95% CI) on one axis.

    Puts the channels the per-channel plots draw apart on one axis, so their
    dose responses can be compared directly. Returns the written filename, or
    ``None`` if there's nothing to plot.
    """
    if summary_df.empty:
        return None
    if not axis_is_numeric(summary_df):
        # A "vs dose" overlay needs an ordered numeric x. The per-level box
        # plots and the ANOVA/Tukey tables carry the categorical comparison.
        logger.info("Categorical grouping axis — skipping the strain overlay vs dose")
        return None
    fig, ax = plt.subplots(figsize=(7, 5))
    plotted = False
    for channel in sorted(summary_df["channel"].astype(str).unique()):
        cdf = summary_df[summary_df["channel"].astype(str) == channel].sort_values(
            "level"
        )
        if cdf.empty:
            continue
        means = cdf["mean"].to_numpy(dtype=float)
        lo = means - cdf["ci95_low"].to_numpy(dtype=float)
        hi = cdf["ci95_high"].to_numpy(dtype=float) - means
        ax.errorbar(
            cdf["level"].to_numpy(dtype=float),
            means,
            yerr=np.vstack([lo, hi]),
            fmt="o-",
            capsize=4,
            label=channel_legend(channel_color_map, channel),
            color=channel_colour(channel_color_map, channel),
        )
        plotted = True
    if not plotted:
        plt.close(fig)
        return None
    metric_title = metric_label(metric, units=False)
    _apply_plot_style(
        ax,
        xlabel=axis_label(axis),
        ylabel=f"Mean {metric_label(metric, units=False, lower=True)} ({metric_unit(metric)}, 95% CI)",
        y_from_zero=True,
        title=f"Growth{axis_vs_phrase(axis)} by strain — {metric_title}",
    )
    ax.legend(fontsize=9)
    fig.tight_layout()
    fname = f"{name_with_metric(f'strain_overlay_vs_{axis_slug(axis)}', metric)}{split_suffix}.png"
    _save_figure_atomic(fig, Path(out_dir) / fname, dpi=PLOT_DPI)
    plt.close(fig)
    return fname


def _plot_strain_paired_scatter(
    axis: GroupAxis | None,
    df: pd.DataFrame,
    out_dir: str,
    metric: str,
    split_suffix: str = "",
    palette: Mapping[str, str] | None = None,
) -> str | None:
    """Plot the two strains' growth against each other, one point per position.

    Colour encodes the grouping level. A point below the parity line (y = x) means that
    the x-axis cell type out-grows the y-axis one at that position.

    The axes are named by cell type (`channel_legend` over ``palette``, a
    `channel_color_map`) and ordered by it (`channel_display_order`: the prototroph on
    x). A swapped pair therefore draws the same figure, whatever the fluorophores.

    The figure must also draw on a categorical axis, where colour is the level's rank
    and the colour bar carries the level names. Never cast a level to float here: the
    caller is best-effort, so the error would lose the figure with only a log line.

    Returns the file name, or ``None`` without exactly two strain channels (Phase is not
    one) or without a position that holds both.
    """
    strains = [c for c in df["channel"].astype(str).unique() if c.lower() != "phase"]
    if len(strains) != 2:
        return None
    x_ch, y_ch = channel_display_order(
        strains, labels={c: channel_legend(palette, c) for c in strains}
    )
    # One value per position×channel (mean over any split rows).
    pivot = (
        df.groupby(["position", "channel"])["metric_value"].mean().unstack("channel")
    )
    pivot = pivot.dropna(subset=[x_ch, y_ch])
    if pivot.empty:
        return None
    cm_by_pos = df.groupby("position")["level"].first().reindex(pivot.index)

    numeric_axis = pd.api.types.is_numeric_dtype(cm_by_pos)
    if numeric_axis:
        colour_values = cm_by_pos.to_numpy(dtype=float)
        level_order: list[Any] = []
    else:
        level_order = sorted(cm_by_pos.dropna().unique(), key=str)
        ranks = {lvl: idx for idx, lvl in enumerate(level_order)}
        colour_values = np.array([ranks.get(v, np.nan) for v in cm_by_pos], dtype=float)

    fig, ax = plt.subplots(figsize=(6, 6))
    sc = ax.scatter(
        pivot[x_ch].to_numpy(dtype=float),
        pivot[y_ch].to_numpy(dtype=float),
        c=colour_values,
        cmap="viridis",
        s=55,
        edgecolor="black",
        linewidth=0.5,
        zorder=3,
    )
    lo = float(min(pivot[x_ch].min(), pivot[y_ch].min()))
    hi = float(max(pivot[x_ch].max(), pivot[y_ch].max()))
    ax.plot(
        [lo, hi],
        [lo, hi],
        "--",
        color="#777",
        linewidth=1.0,
        zorder=1,
        label="parity (y = x)",
    )
    cbar = fig.colorbar(sc, ax=ax)
    cbar.set_label(axis_label(axis))
    if not numeric_axis and level_order:
        # The bar's positions are ranks, so it must be labelled with the levels
        # they stand for — an unlabelled 0…N-1 ramp names nothing.
        cbar.set_ticks(range(len(level_order)))
        cbar.set_ticklabels([wrap_level(level_text(lvl, axis)) for lvl in level_order])
        # A wrapped strain pairing is four lines tall; at the default tick size
        # three of them overflow the canvas top and bottom (measured on
        # the 2026-07-01 experiment). tight_layout cannot recover clipped colourbar ticks.
        cbar.ax.tick_params(labelsize=6)
    metric_title = metric_label(metric, units=False)
    _apply_plot_style(
        ax,
        xlabel=(
            f"{channel_legend(palette, x_ch)} "
            f"{metric_label(metric, units=False, lower=True)} ({metric_unit(metric)})"
        ),
        ylabel=(
            f"{channel_legend(palette, y_ch)} "
            f"{metric_label(metric, units=False, lower=True)} ({metric_unit(metric)})"
        ),
        y_from_zero=True,
        title=f"Paired per-position growth — {metric_title}",
    )
    ax.legend(fontsize=9)
    fig.tight_layout()
    fname = f"{name_with_metric('strain_paired_scatter', metric)}{split_suffix}.png"
    _save_figure_atomic(fig, Path(out_dir) / fname, dpi=PLOT_DPI)
    plt.close(fig)
    return fname


def _dunn_posthoc(groups: dict[str, Any], alpha: float) -> pd.DataFrame:
    """Dunn's post-hoc test (Bonferroni-adjusted) — the non-parametric analogue of
    Tukey HSD, and the correct follow-up to Kruskal–Wallis.

    Ranks all observations jointly (average ranks for ties), then for each pair
    forms z = (R̄_i − R̄_j) / SE, where SE uses the pooled rank variance with the
    standard tie correction. Two-sided p from the normal, Bonferroni-adjusted over
    the number of pairs. Returns rows: group1, group2, z, p_raw, p_bonferroni,
    reject.
    """
    labels = list(groups.keys())
    all_vals = np.concatenate([np.asarray(groups[g], dtype=float) for g in labels])
    n = int(all_vals.size)
    ranks = rankdata(all_vals)  # average ranks for ties
    mean_ranks: dict[str, float] = {}
    ns: dict[str, int] = {}
    idx = 0
    for g in labels:
        gn = int(np.asarray(groups[g]).size)
        mean_ranks[g] = float(ranks[idx : idx + gn].mean())
        ns[g] = gn
        idx += gn

    # Tie correction: Σ(t³ − t) over tie groups, folded into the rank variance.
    _, counts = np.unique(all_vals, return_counts=True)
    ties = float(np.sum(counts.astype(float) ** 3 - counts.astype(float)))
    sigma_factor = (n * (n + 1) / 12.0) - ties / (12.0 * (n - 1)) if n > 1 else 0.0

    pairs = [
        (labels[i], labels[j])
        for i in range(len(labels))
        for j in range(i + 1, len(labels))
    ]
    m = len(pairs)
    rows: list[dict[str, Any]] = []
    for a, b in pairs:
        se = (
            math.sqrt(sigma_factor * (1.0 / ns[a] + 1.0 / ns[b]))
            if sigma_factor > 0
            else 0.0
        )
        z = (mean_ranks[a] - mean_ranks[b]) / se if se > 0 else 0.0
        p_raw = 2.0 * float(norm.sf(abs(z)))
        p_bonf = min(p_raw * m, 1.0)
        rows.append(
            {
                "group1": a,
                "group2": b,
                "z": float(z),
                "p_raw": p_raw,
                "p_bonferroni": p_bonf,
                "reject": bool(p_bonf < alpha),
            }
        )
    return pd.DataFrame(rows)


#: Conventional η² benchmarks drawn on the effect-size figure (Cohen 1988).
_ETA2_BENCHMARKS: tuple[tuple[float, str], ...] = (
    (0.01, "small"),
    (0.06, "medium"),
    (0.14, "large"),
)


def _clear_metric_outputs(out_dir: Path, metric: str) -> None:
    """Delete this metric's earlier files in ``out_dir`` (not recursive).

    Ownership is by WHOLE token (``metric_owner``), so the positive-only run
    never deletes the signed analysis beside it; a file owned by
    another metric, or by none, stays. Deletion errors are ignored.
    """
    token = metric_token(metric)
    patterns = (
        f"*{token}*.png",
        f"*{token}*.csv",
    )
    for pattern in patterns:
        for path in out_dir.glob(pattern):
            if metric_owner(path.name, [metric]) != metric:
                continue
            with contextlib.suppress(OSError):
                path.unlink()


def _describe_group(values: np.ndarray) -> dict[str, float | int]:
    """n / mean / sd / sem / 95% CI half-width bounds for one group's values."""
    n = int(values.size)
    mean = float(np.mean(values))
    if n > 1:
        sd = float(np.std(values, ddof=1))
        sem = sd / math.sqrt(n)
        half = float(student_t.ppf(0.975, n - 1)) * sem
    else:
        sd = sem = half = 0.0
    return {
        "n": n,
        "mean": mean,
        "sd": sd,
        "sem": sem,
        "ci95_low": mean - half,
        "ci95_high": mean + half,
    }


def _effect_size_row(frame: pd.DataFrame) -> dict[str, float]:
    """η², ω² and Cohen's f from a Type-II one-way OLS ANOVA on ``frame``."""
    fit = smf.ols("metric_value ~ C(level_label)", data=frame).fit()
    table = sm.stats.anova_lm(fit, typ=2)
    is_resid = table.index == "Residual"
    ss_total = float(table["sum_sq"].sum())
    ss_resid = float(table.loc[is_resid, "sum_sq"].sum()) if is_resid.any() else 0.0
    df_resid = float(table.loc[is_resid, "df"].sum()) if is_resid.any() else 0.0
    if (~is_resid).any():
        ss_between = float(table.loc[~is_resid, "sum_sq"].sum())
        df_between = float(table.loc[~is_resid, "df"].sum())
    else:
        ss_between = ss_total - ss_resid
        df_between = float(table["df"].sum()) - df_resid
    eta2 = ss_between / ss_total if ss_total > 0 else 0.0
    ms_resid = ss_resid / df_resid if df_resid > 0 else 0.0
    denom = ss_total + ms_resid
    omega2 = (ss_between - df_between * ms_resid) / denom if denom > 0 else 0.0
    # `** 0.5`, not `math.sqrt`: the two can differ in the last bit.
    cohens_f = (eta2 / (1.0 - eta2)) ** 0.5 if 0.0 < eta2 < 1.0 else 0.0
    return {"eta2": eta2, "omega2": omega2, "cohens_f": cohens_f}


def _tukey_table(frame: pd.DataFrame, alpha: float) -> pd.DataFrame:
    """statsmodels' Tukey HSD table (``group1 … reject``) for ``frame``'s groups."""
    result = pairwise_tukeyhsd(
        endog=frame["metric_value"].to_numpy(),
        groups=frame["level_label"].to_numpy(),
        alpha=alpha,
    )
    summary = result.summary()
    return pd.DataFrame(data=summary.data[1:], columns=summary.data[0])


def _write_dunnett(
    rows: pd.DataFrame,
    samples: dict[str, Any],
    channel: str,
    alpha: float,
    axis: GroupAxis | None,
    named: Any,
    *,
    failed: list[str],
    metric: str,
) -> None:
    """Dunnett's test of each dose against level 0, for one channel.

    Only on a numeric dose with a zero (`levels_are_dose`): a categorical axis
    has no drug-free reference, and the skip is logged with that reason. In the
    normalised view every value is divided by the same level-0 mean, so the
    table's tests equal the raw view's (Dunnett is scale-invariant); only the
    means and the interval are in ratio units.
    """
    if not levels_are_dose(rows["level"]):
        logger.info(
            "%s: Dunnett skipped (the %s axis is not a numeric dose with a zero)",
            channel,
            axis_title_suffix(axis),
        )
        return
    levels = {
        str(label): group["level"].iloc[0]
        for label, group in rows.groupby("level_label")
    }
    try:
        table = dunnett_against_level_zero(samples, levels, alpha=alpha)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Dunnett failed for %s: %s", channel, exc)
        failed.append(f"Dunnett ({channel}, {metric})")
        return
    if isinstance(table, str):
        logger.info("%s: Dunnett skipped (%s)", channel, table)
        return
    _write_table(table, named(f"dunnett_{channel}", "csv"), axis)


def _write_table(frame: pd.DataFrame, path: Path, axis: GroupAxis | None) -> None:
    """Sort for a reader, name the level columns after the axis, write atomically."""
    save_csv_atomic(path, name_axis_columns(sort_for_output(frame), axis), index=False)


def _plot_mean_ci95(
    summary: pd.DataFrame,
    out_dir: Path,
    metric: str,
    colours: dict[str, str],
    axis: GroupAxis | None,
    split_suffix: str,
    *,
    failed: list[str],
) -> None:
    """Per channel: group means ± 95% CI against a NUMERIC level axis.

    A categorical axis has no order to draw a line through, so it is skipped
    (with one info line); the per-level box plots carry that comparison.
    """
    if not axis_is_numeric(summary):
        logger.info("Categorical grouping axis — skipping the mean ± 95% CI plots")
        return
    for channel in sorted(summary["channel"].astype(str).unique()):
        try:
            rows = summary[summary["channel"].astype(str) == channel].sort_values(
                "level"
            )
            means = rows["mean"].to_numpy(dtype=float)
            below = means - rows["ci95_low"].to_numpy(dtype=float)
            above = rows["ci95_high"].to_numpy(dtype=float) - means
            fig, ax = plt.subplots(figsize=(6, 4))
            ax.errorbar(
                rows["level"].to_numpy(dtype=float),
                means,
                yerr=np.vstack([below, above]),
                fmt="o-",
                capsize=4,
                color=channel_colour(colours, channel),
            )
            _apply_plot_style(
                ax,
                xlabel=axis_label(axis),
                ylabel=(
                    f"Mean {metric_label(metric, units=False, lower=True)} "
                    f"({metric_unit(metric)}, 95% CI)"
                ),
                y_from_zero=True,
                title=f"{channel_legend(colours, channel)} — group means ± 95% CI",
            )
            fig.tight_layout()
            stem = name_with_metric(f"mean_ci95_vs_{axis_slug(axis)}_{channel}", metric)
            _save_figure_atomic(
                fig, out_dir / f"{stem}{split_suffix}.png", dpi=PLOT_DPI
            )
            plt.close(fig)
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Mean ± CI plot failed for %s: %s", channel, exc)
            failed.append(f"mean ± CI plot ({channel}, {metric})")
            plt.close("all")


def _plot_effect_sizes(
    effects: pd.DataFrame,
    out_dir: Path,
    metric: str,
    colours: dict[str, str],
    split_suffix: str,
) -> None:
    """η² per channel as bars, with the conventional benchmarks marked.

    Each bar is named by the cell type it shows and the bars run in legend order
    (`channel_legend`, `channel_display_order`), like every sibling figure; they
    were labelled and ordered by channel name.
    """
    by_channel = dict(
        zip(
            effects["channel"].astype(str),
            effects["eta2"].to_numpy(dtype=float),
            strict=True,
        )
    )
    labels = {ch: channel_legend(colours, ch) for ch in by_channel}
    channel_names = channel_display_order(list(by_channel), labels=labels)
    eta2 = np.array([by_channel[ch] for ch in channel_names], dtype=float)
    fig, ax = plt.subplots(figsize=(5.5, 4))
    ax.bar(
        [labels[ch] for ch in channel_names],
        eta2,
        color=[channel_colour(colours, ch) for ch in channel_names],
    )
    ax.set_ylim(0, max(0.2, 1.2 * float(np.max(eta2))))
    for threshold, word in _ETA2_BENCHMARKS:
        ax.axhline(threshold, color="grey", linestyle="--", linewidth=0.7)
        ax.text(
            0.99,
            threshold,
            word,
            transform=ax.get_yaxis_transform(),
            ha="right",
            va="bottom",
            color="grey",
            fontsize=9,
        )
    _apply_plot_style(
        ax,
        ylabel="η² (variance explained)",
        title=(
            f"Effect size by cell type ({metric_label(metric, units=False, lower=True)})"
        ),
    )
    fig.tight_layout()
    stem = name_with_metric("effect_sizes_eta2", metric)
    _save_figure_atomic(fig, out_dir / f"{stem}{split_suffix}.png", dpi=PLOT_DPI)
    plt.close(fig)


def analyse_levels(
    frame: pd.DataFrame,
    out_dir: str,
    metric: str,
    alpha: float,
    expt_config: str | None,
    *,
    channels: list[str] | None = None,
    axis: GroupAxis | None = None,
    split_suffix: str = "",
    sensitivity: pd.DataFrame | None = None,
    failed: list[str] | None = None,
) -> None:
    """Compare the grouping levels within each channel, and write every table
    and figure of one (scope, split, metric) into ``out_dir``.

    Per channel: descriptive statistics per level; then, with ≥ 2 levels, a
    one-way ANOVA, a Kruskal–Wallis test, Dunn's post-hoc, effect sizes and Tukey
    HSD (each best-effort), and the box + strip figure (not guarded: a failure
    there fails the stage). Groups are taken in lexicographic label order.
    ``sensitivity`` (:func:`sensitivity_level_columns`, normalised view only) is
    merged onto the summary's rows as columns, after the figures that read the
    summary were drawn; it changes no row, test or figure statistic.
    ``channels`` restricts the per-channel analysis; the paired-strain scatter
    still sees the whole frame. Within one experiment these statistics are
    DESCRIPTIVE — dose is assigned by position block, so it is confounded with chamber position;
    ``growth_significance_multi`` is the inferential runner.

    Args:
        frame: One split's rows from `read_growth_with_levels` (`channel`, `level`,
            `level_label`, `metric_value`).
        out_dir: The (scope, split) output directory; this metric's earlier files there
            are cleared first.
        metric: The metric the values are of; it tokens every file name.
        alpha: The significance level for Tukey, Dunn and Dunnett.
        expt_config: The experiment type that names and colours each channel (a colour
            preset name, or the `ExperimentStyle` `resolve_expt_config` returns); `None`
            gives the role-not-declared table.
        channels: Analyse only these channels; `None` analyses all.
        axis: The bound grouping factor, for labels and the `vs_<axis>` file names;
            `None` uses the default dose wording.
        split_suffix: Appended to every file stem: the scope suffix plus the split
            suffix (e.g. `_whole_chamber_<split>`).
        sensitivity: The `SENSITIVITY_MIN_CELLS` columns from
            `sensitivity_level_columns`, merged onto the summary; `None` adds none.
        failed: Appended to with the name of each best-effort part that raised (it is
            also in the log), when given.
    """
    failed = [] if failed is None else failed
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    _clear_metric_outputs(out, metric)
    colours = channel_color_map(expt_config)

    summary_rows: list[dict[str, Any]] = []
    anova_rows: list[dict[str, Any]] = []
    kruskal_rows: list[dict[str, Any]] = []
    effect_rows: list[dict[str, Any]] = []

    def _named(stem: str, ext: str) -> Path:
        return out / f"{name_with_metric(stem, metric)}{split_suffix}.{ext}"

    for channel, channel_rows in frame.groupby("channel"):
        channel = str(channel)
        if channels is not None and channel not in channels:
            continue
        rows = channel_rows.sort_values("level")
        by_label = list(rows.groupby("level_label"))
        for label, group in by_label:
            level = group["level"].iloc[0]
            summary_rows.append(
                {
                    "channel": channel,
                    "metric": metric,
                    "level": level,
                    "level_numeric": _numeric_or_nan(level),
                    "level_label": label,
                    **_describe_group(group["metric_value"].to_numpy(dtype=float)),
                }
            )

        if len(by_label) < 2:
            logger.info(
                "%s: fewer than two grouping levels — no between-level tests", channel
            )
            continue
        samples = {
            str(label): group["metric_value"].to_numpy(dtype=float)
            for label, group in by_label
        }
        n_groups = len(samples)
        n_total = int(sum(v.size for v in samples.values()))

        try:
            f_stat, f_p = f_oneway(*samples.values())
            anova_rows.append(
                {
                    "channel": channel,
                    "metric": metric,
                    "F": float(f_stat),
                    "p": float(f_p),
                    "df_between": int(n_groups - 1),
                    "df_resid": int(n_total - n_groups),
                    "k_groups": int(n_groups),
                    "n_total": n_total,
                }
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("One-way ANOVA failed for %s: %s", channel, exc)
            failed.append(f"ANOVA ({channel}, {metric})")

        try:
            h_stat, h_p = kruskal(*samples.values())
            kruskal_rows.append(
                {
                    "channel": channel,
                    "metric": metric,
                    "H": float(h_stat),
                    "p": float(h_p),
                    "df": int(n_groups - 1),
                    "k_groups": int(n_groups),
                    "n_total": n_total,
                }
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Kruskal–Wallis failed for %s: %s", channel, exc)
            failed.append(f"Kruskal–Wallis ({channel}, {metric})")

        try:
            _write_table(
                _dunn_posthoc(samples, alpha), _named(f"dunn_{channel}", "csv"), axis
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Dunn post-hoc failed for %s: %s", channel, exc)
            failed.append(f"Dunn ({channel}, {metric})")

        try:
            effect_rows.append(
                {"channel": channel, "metric": metric, **_effect_size_row(rows)}
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Effect sizes failed for %s: %s", channel, exc)
            failed.append(f"effect sizes ({channel}, {metric})")

        comparisons: pd.DataFrame | None = None
        try:
            comparisons = _tukey_table(rows, alpha)
            _write_table(comparisons, _named(f"tukey_{channel}", "csv"), axis)
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Tukey HSD failed for %s: %s", channel, exc)
            failed.append(f"Tukey HSD ({channel}, {metric})")
            comparisons = None

        _write_dunnett(
            rows, samples, channel, alpha, axis, _named, failed=failed, metric=metric
        )

        plot_levels_box_strip(
            rows,
            channel,
            metric,
            _named(f"vs_{axis_slug(axis)}_{channel}", "png"),
            "metric_value",
            comparisons,
            colours,
            axis=axis,
        )

    if summary_rows:
        summary = pd.DataFrame(summary_rows)
        written_summary = (
            summary.merge(sensitivity, on=["channel", "level_label"], how="left")
            if sensitivity is not None
            else summary
        )
        _write_table(written_summary, _named("significance_summary", "csv"), axis)
        try:
            _plot_strain_overlay(summary, out_dir, metric, colours, axis, split_suffix)
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Strain overlay failed: %s", exc)
            failed.append(f"strain overlay ({metric})")
        try:
            _plot_strain_paired_scatter(
                axis, frame, out_dir, metric, split_suffix, palette=colours
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Paired strain scatter failed: %s", exc)
            failed.append(f"paired scatter ({metric})")
        _plot_mean_ci95(
            summary, out, metric, colours, axis, split_suffix, failed=failed
        )

    for table_rows, stem in (
        (anova_rows, "anova_results"),
        (kruskal_rows, "kruskal_results"),
        (effect_rows, "effect_sizes_eta2"),
    ):
        if table_rows:
            _write_table(pd.DataFrame(table_rows), _named(stem, "csv"), axis)

    if effect_rows:
        try:
            _plot_effect_sizes(
                pd.DataFrame(effect_rows), out, metric, colours, split_suffix
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Effect-size plot failed: %s", exc)
            failed.append(f"effect-size plot ({metric})")
            plt.close("all")


# ---------------------------------------------------------------------------
# Single-cell distributions (Phase 2 — heterogeneity / persisters)
# ---------------------------------------------------------------------------


def _single_cell_job(
    job: tuple[int, Path],
    *,
    cm_map: dict[int, Any],
    channels: tuple[str, ...],
    split_token: str = ROOT_SPLIT_TOKEN,
    eligible: frozenset[tuple[int, str]] | None = None,
) -> pd.DataFrame:
    """Read one position's per-cell signed sliding-window growth, both channels.

    Module-level (picklable) worker for ``run_jobs_parallel``. Returns a compact
    long-form frame [channel, position, level, track_key,
    growth_rate_sliding_window] — only the needed columns are read, so the pickle
    stays small. ``track_key`` preserves the observation's provenance: one tracked
    cell supplies many sliding-window rows, so without it a row count reads as a
    cell count. It is NaN when the lineage CSV predates track
    identity — missing evidence, never a fabricated id.

    ``eligible`` is the split-specific (position, channel) set that entered the
    level statistics. A position × channel too sparse to be a replicate is
    excluded there (`drop_sparse_channels`), and was silently restored here; ``None`` means "no growth rows defined a scope" and reads
    everything, as before.
    """
    pos_num, pos_dir = job
    frames: list[pd.DataFrame] = []
    unreadable: list[str] = []
    wanted = {_SINGLE_CELL_COL, *_TRACK_ID_COLS}
    for ch in channels:
        if eligible is not None and (pos_num, ch) not in eligible:
            continue
        lin = split_lineage(pos_dir, ch, split_token, log=logger)
        if lin is None:
            continue
        csv = lin.updated_csv
        if not csv.exists():
            continue
        try:
            # A callable `usecols` takes what is there instead of raising on an
            # absent optional column, so track identity costs no second read.
            d = pd.read_csv(csv, usecols=lambda c: c in wanted)
        except OSError as exc:
            # Named by the driver: a table that could not be read is not an empty one.
            unreadable.append(f"{display_position_number(None, pos_num)}/{ch}: {exc}")
            continue
        except ValueError:
            continue  # no such column, or no table in it (older CSV)
        if _SINGLE_CELL_COL not in d.columns:
            continue
        vals = pd.to_numeric(d[_SINGLE_CELL_COL], errors="coerce")
        keep = vals.notna()
        if not bool(keep.any()):
            continue
        track_col = next((c for c in _TRACK_ID_COLS if c in d.columns), None)
        track_key = (
            d.loc[keep, track_col].astype(str).to_numpy()
            if track_col is not None
            else np.full(int(keep.sum()), None, dtype=object)
        )
        frames.append(
            pd.DataFrame(
                {
                    "channel": ch,
                    "position": pos_num,
                    "level": cm_map.get(pos_num, float("nan")),
                    _TRACK_KEY: track_key,
                    _SINGLE_CELL_COL: vals[keep].to_numpy(dtype=float),
                }
            )
        )
    held = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    held.attrs[_UNREADABLE] = unreadable
    return held


def _stale_cuts(
    config: Mapping[str, Any],
    entries: list[tuple[int, Path]],
    channels: tuple[str, ...],
    split_token: str,
) -> str | None:
    """Why the per-cell tables of one split cannot be read: its stale split cuts."""
    return stale_cut_refusal(
        config,
        [
            lin
            for _number, pos_dir in entries
            for ch in channels
            if (lin := split_lineage(pos_dir, ch, split_token, unfinished=True))
            is not None
        ],
    )


def _load_single_cell_growth(
    source_dir: Path,
    cm_map: dict[int, Any],
    channels: tuple[str, ...],
    config: Mapping[str, Any],
    progress_callback: ProgressCallback | None,
    split_token: str = ROOT_SPLIT_TOKEN,
    eligible: frozenset[tuple[int, str]] | None = None,
    failed: list[str] | None = None,
) -> pd.DataFrame:
    """Gather per-cell signed growth across positions (position-parallel).

    Best-effort: returns an empty frame when no tracking root / lineage CSVs are
    present (e.g. significance run from an exported growth_data.csv only).

    ``eligible`` restricts the read to the (position, channel) pairs that entered
    THIS split's level statistics, so the per-cell distributions and the
    mixed-effects fit describe the same population the ANOVA does.
    The difference from what is on disk is NAMED rather than left implicit.
    The positions are `analysis_positions`': ``positions.selected`` narrows the
    tracked tree, with or without ``eligible``.

    Raises ``ValueError`` naming each split cut out of date (cut from a movie
    table since rebuilt, or over a window the config no longer declares) rather
    than read it; the caller's boundary reports it. A position whose
    read failed is logged and added to ``failed``, when given.
    """
    failed = [] if failed is None else failed
    tracking_root = _resolve_tracking_root(source_dir)
    if tracking_root is None:
        return pd.DataFrame()
    pos_entries = analysis_positions(config, tracking_root).entries
    if not pos_entries:
        return pd.DataFrame()
    refusal = _stale_cuts(config, pos_entries, channels, split_token)
    if refusal:
        raise ValueError(refusal)

    if eligible is None:
        logger.info(
            "Per-cell read for %s is unrestricted: no growth rows defined "
            "an eligible position/channel set for it.",
            split_log_phrase(split_token),
        )
    else:
        on_disk = {int(p) for p, _d in pos_entries}
        skipped = sorted(on_disk - {p for p, _c in eligible})
        if skipped:
            logger.info(
                "Per-cell read for %s skips %d position(s) absent from the "
                "level statistics: %s",
                split_log_phrase(split_token),
                len(skipped),
                display_position_list(config, skipped),
            )

    results, failures = run_jobs_parallel(
        list(pos_entries),
        partial(
            _single_cell_job,
            cm_map=cm_map,
            channels=channels,
            split_token=split_token,
            eligible=eligible,
        ),
        config=config,
        ram_per_job_bytes=_SINGLE_CELL_RAM_PER_JOB_BYTES,
        progress_callback=progress_callback,
        dashboard_title=f"growth_significance · {split_token}",
    )
    for job, exc in failures:
        logger.warning(
            "Single-cell read failed for %s: %s",
            display_position_number(config, job[0]),
            exc,
        )
        failed.append(f"per-cell read ({display_position_number(config, job[0])})")
    for held in results:
        for table in held.attrs.get(_UNREADABLE, ()) if held is not None else ():
            logger.warning("Single-cell read failed for %s", table)
            failed.append(f"per-cell read ({table})")
    dfs = [r for r in results if isinstance(r, pd.DataFrame) and not r.empty]
    return pd.concat(dfs, ignore_index=True) if dfs else pd.DataFrame()


# The DECLARATION of what this runner writes (`_OUTPUT_GLOBS` below), cleared per directory when the staged run is swapped in; keep it PRECISE, `_stale_patterns` widens the axis slug and split suffix at use. An element the maintainers' output-tree audit must not demand carries an
# `audit-exempt:` marker naming its gate.
#: Metric-free families (per-cell statistics of the growth metric, once per scope);
#: the metric-scope guard in `run()` must tell them from another metric's files.
_METRIC_FREE_PREFIXES: tuple[str, ...] = ("percell_", "singlecell_")

#: The files `_run_violins` writes: one figure over every split, so they sit in
#: ``significance/`` itself, on an unsplit experiment beside the split's own files.
_VIOLIN_PREFIX = "percell_growth_violins_"

#: The record a scope's run writes into its ``significance/`` directory after the
#: swap: the table it read (fingerprinted) and the positions, when narrowed. The
#: verifier reads a tree from another table or another selection as stale; without
#: it a `--positions` run's files passed the full config's verify.
RUN_RECORD_NAME = "_significance_run.json"

_OUTPUT_GLOBS: tuple[str, ...] = (
    # The one unconditional output: reaching the clear means the scope has rows,
    # and `analyse_levels` writes this from them.
    "significance_summary_*.csv",
    # audit-exempt: written only for a channel with >= 2 levels — a
    # single-level (pooled) experiment legitimately has neither.
    "anova_results_*.csv",
    "kruskal_results_*.csv",  # audit-exempt: needs >= 2 levels
    "tukey_*.csv",  # audit-exempt: needs >= 2 levels
    "dunn_*.csv",  # audit-exempt: needs >= 2 levels
    "dunnett_*.csv",  # audit-exempt: needs a numeric dose with a zero and >= 2 levels
    "effect_sizes_eta2_*.csv",  # audit-exempt: needs >= 2 levels
    "effect_sizes_eta2_*.png",  # audit-exempt: needs >= 2 levels
    # The axis token is the BOUND factor's slug, which a static declaration
    # cannot spell, so these three are CLEAR patterns and never writes:
    # `_stale_patterns` rewrites `vs_cm` to `vs_*` at the point of use, and the
    # writers build the real name with `axis_slug(axis)`.
    # back-compat: the pre-2026-08-18 spelling is what is on disk to clear.
    # audit-exempt: the audit cannot resolve the bound axis either.
    "vs_cm_*.png",
    "mean_ci95_vs_cm_*.png",  # back-compat: clear pattern; audit-exempt
    "strain_overlay_vs_cm_*.png",  # back-compat: [pre-2026-08-18 spelling] clear pattern; audit-exempt
    "strain_paired_scatter_*.png",  # audit-exempt: needs both channels
    # The single-cell family: metric-independent, best-effort, and skipped
    # wholesale in test mode.
    "percell_growth_distribution_*.png",  # audit-exempt: best-effort
    "percell_distribution_summary*.csv",  # audit-exempt: best-effort
    "percell_mixed_effects_summary*.csv",  # audit-exempt: needs a converged fit
    # Written by `_run_violins` beside the split folders, not by a split's run.
    "percell_growth_violins_*.png",  # audit-exempt: needs chambers with enough windows
    "percell_growth_violins_*.csv",  # audit-exempt: whole chamber, as the lineage read
    # back-compat: [pre-2026-08-18 spelling] axis-slug clear patterns, as above — audit-exempt.
    "percell_dormant_fraction_vs_cm*.png",
    "percell_mixed_effects_fit_vs_cm*.png",  # back-compat: clear pattern; audit-exempt
)


def _plot_single_cell_distributions(
    axis: GroupAxis | None,
    sc_df: pd.DataFrame,
    out_dir: str,
    dormant_threshold: float,
    channel_color_map: dict[str, str],
    split_suffix: str = "",
    failed: list[str] | None = None,
) -> list[str]:
    """Per-dose violins of signed single-cell growth + dormant-fraction-vs-Cm.

    The mean hides a heterogeneous, partly growth-arrested population; these
    surface it. Writes one violin per channel, a dormant-fraction line plot, and
    a per (channel, Cm) summary CSV (n / mean / median / CV / dormant fraction).
    Returns the written filenames.

    The OBSERVATION is one sliding window, not one cell, so the dormant fraction
    is a share of WINDOWS. That weighting is the shipped policy and is unchanged;
    what the summary now carries is the denominators that say so — ``n_windows``,
    ``n_tracks`` (distinct tracked cells, NaN when the lineage CSVs recorded no
    track identity), ``n_positions``, ``observation_unit`` and
    ``dormant_fraction_basis``.
    """
    if sc_df.empty:
        return []
    written: list[str] = []
    out = Path(out_dir)
    col = _SINGLE_CELL_COL

    # Per-channel violins across dose.
    for channel in sorted(sc_df["channel"].astype(str).unique()):
        cdf = sc_df[sc_df["channel"].astype(str) == channel].dropna(
            subset=["level", col]
        )
        if cdf.empty:
            continue
        order = sorted(cdf["level"].unique())
        labels = [level_group_label(v) for v in order]
        plot_df = cdf.assign(cm_label=cdf["level"].map(level_group_label))
        fig, ax = plt.subplots(figsize=(7, 5))
        colour = channel_colour(channel_color_map, channel)
        try:
            sns.violinplot(
                data=plot_df,
                x="cm_label",
                y=col,
                order=labels,
                color=sns.desaturate(colour, 0.5),
                inner="quartile",
                cut=0,
                ax=ax,
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Violin failed for %s: %s", channel, exc)
            if failed is not None:
                failed.append(f"per-cell violin ({channel})")
            plt.close(fig)
            continue
        ax.axhline(0.0, color="#444", linewidth=0.8, linestyle="dashed")
        _apply_plot_style(
            ax,
            xlabel=axis_label(axis),
            ylabel="Single-cell growth rate (h⁻¹, signed)",
            y_from_zero=True,
            title=f"{channel_legend(channel_color_map, channel)} — per-cell growth distribution",
        )
        fig.tight_layout()
        fname = f"percell_growth_distribution_{channel}{split_suffix}.png"
        _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
        plt.close(fig)
        written.append(fname)

    # Per (channel, Cm) summary + dormant-fraction line plot.
    rows: list[dict] = []
    # Iterate the unique (channel, Cm) pairs explicitly rather than over a
    # multi-key groupby — keeps ty happy (its pandas stubs don't model the
    # list-grouper's __iter__) and the pair count is tiny (channels × doses).
    pairs = sc_df[["channel", "level"]].dropna().drop_duplicates()
    for _, pr in pairs.iterrows():
        # Group by the level AS IT IS. `_numeric_or_nan` is for emitting a numeric
        # COLUMN, never for a group key: on a categorical axis it returns NaN for
        # every level, and `level == NaN` matches nothing (NaN != NaN), so every
        # group came back empty, `rows` stayed empty and the summary CSV was never
        # written — silently, on an axis the comment three lines below says the
        # table is valid for. Measured on the 2026-07-01 experiment.
        channel, cm = pr["channel"], pr["level"]
        grp = sc_df[(sc_df["channel"] == channel) & (sc_df["level"] == cm)]
        vals = pd.to_numeric(grp[col], errors="coerce").dropna().to_numpy(dtype=float)
        if vals.size == 0:
            continue
        mean = float(np.mean(vals))
        sd = float(np.std(vals, ddof=1)) if vals.size > 1 else 0.0
        rows.append(
            {
                "channel": str(channel),
                "level": cm,
                # `n` is kept under its old name for every reader that already has
                # it, but it counts sliding-WINDOW rows, not cells: one tracked cell
                # supplies many windows. The three columns beside it
                # state the denominators rather than leaving `n` to be read as cells.
                "n": int(vals.size),
                "n_windows": int(vals.size),
                "n_tracks": _distinct_tracks(grp),
                "n_positions": int(grp["position"].nunique()),
                "observation_unit": _OBSERVATION_UNIT,
                "mean": mean,
                "median": float(np.median(vals)),
                "sd": sd,
                "cv": (sd / abs(mean)) if mean != 0 else float("nan"),
                "dormant_fraction": float(np.mean(np.abs(vals) < dormant_threshold)),
                # The estimator is window-weighted; naming the denominator is the
                # fix, not switching it (the weighting policy is a science decision).
                "dormant_fraction_basis": "windows",
            }
        )
    if rows:
        summary = pd.DataFrame(rows).sort_values(["channel", "level"])
        summary_path = out / f"percell_distribution_summary{split_suffix}.csv"
        save_csv_atomic(summary_path, name_axis_columns(summary, axis), index=False)
        written.append(summary_path.name)

        # The dormant-fraction curve is a dose-response view; the table is not.
        if not axis_is_numeric(summary):
            logger.info("Categorical grouping axis — skipping dormant-fraction vs dose")
            return written

        fig, ax = plt.subplots(figsize=(7, 5))
        for channel in sorted(summary["channel"].unique()):
            cdf = summary[summary["channel"] == channel].sort_values("level")
            ax.plot(
                cdf["level"].to_numpy(dtype=float),
                cdf["dormant_fraction"].to_numpy(dtype=float),
                "o-",
                label=channel_legend(channel_color_map, channel),
                color=channel_colour(channel_color_map, channel),
            )
        _apply_plot_style(
            ax,
            xlabel=axis_label(axis),
            ylabel=f"Dormant fraction (|growth| < {dormant_threshold:g} /h)",
            title=f"Growth-arrested sub-population{axis_vs_phrase(axis)}",
        )
        ax.legend(fontsize=9)
        fig.tight_layout()
        fname = f"percell_dormant_fraction_vs_{axis_slug(axis)}{split_suffix}.png"
        _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
        plt.close(fig)
        written.append(fname)

    return written


def _numeric_or_nan(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def _distinct_tracks(frame: pd.DataFrame) -> float:
    """Distinct tracked cells behind *frame*'s sliding-window rows.

    A track id is unique only within a position, so the cell is the
    (position, track_key) pair. Returns NaN — never 0 — when the lineage CSVs
    carried no track identity: "not recorded" and "no cells" must stay
    distinguishable.
    """
    if frame.empty or _TRACK_KEY not in frame.columns:
        return float("nan")
    keyed = frame[["position", _TRACK_KEY]].dropna()
    if keyed.empty:
        return float("nan")
    return float(len(keyed.drop_duplicates()))


def _fit_mixed_effects(
    axis: GroupAxis | None,
    sc_df: pd.DataFrame,
    out_dir: str,
    channel_color_map: dict[str, str],
    split_suffix: str = "",
    failed: list[str] | None = None,
) -> list[str]:
    """Fit growth against dose with a random intercept per position, for each channel.

    The model ``growth ~ level + (1 | position)`` uses the single-cell data and still
    credits the position, not the cell, as the replication unit. A position carries one
    dose, so a random slope within it is not identifiable.

    Writes a per-channel summary CSV and a dose-response overlay, and returns their file
    names. The rate is always the signed sliding window.

    An observation is one sliding window, and a tracked cell supplies many. The fit is
    weighted by windows, and the summary reports ``n_windows``, ``n_tracks`` and
    ``observation_unit``.

    Best-effort: a categorical axis has no dose slope and returns an empty list. A
    channel with fewer than 2 doses, 2 positions or 20 windows is skipped, and a fit
    that raises is named in ``failed``. A row with ``random_intercept_degenerate`` set
    is good for its point estimate only.
    """
    # A dose SLOPE needs a dose. With a categorical axis (five medium names)
    # there is no ordering and no zero, so the regression is not merely weaker —
    # it is undefined. Skip rather than coerce (`float("ICH [GROUPB]-M9")`).
    if not axis_is_numeric(sc_df):
        logger.info("Categorical grouping axis — skipping the dose-slope fit")
        return []

    if sc_df.empty:
        return []
    written: list[str] = []
    out = Path(out_dir)
    col = _SINGLE_CELL_COL
    slope_prefix = axis_slug(axis)

    rows: list[dict] = []
    fits: dict[str, Any] = {}  # channel -> fitted MixedLMResults
    for channel in sorted(sc_df["channel"].astype(str).unique()):
        cdf = sc_df[sc_df["channel"].astype(str) == channel].dropna(
            subset=["level", "position", col]
        )
        # Need ≥2 doses, ≥2 positions, and enough cells for a stable fit.
        if (
            cdf.empty
            or cdf["level"].nunique() < 2
            or cdf["position"].nunique() < 2
            or len(cdf) < 20
        ):
            logger.info(
                "Mixed-effects skipped for %s: insufficient dose/position/cell "
                "coverage",
                channel,
            )
            continue
        data = cdf[[col, "level", "position"]].copy()
        try:
            model = smf.mixedlm(f"{col} ~ level", data, groups=data["position"])
            result, optimiser = _fit_random_intercept(model)
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Mixed-effects fit failed for %s: %s", channel, exc)
            if failed is not None:
                failed.append(f"mixed-effects fit ({channel})")
            continue
        slope = float(result.params.get("level", float("nan")))
        slope_se = float(result.bse.get("level", float("nan")))
        try:
            ci = result.conf_int().loc["level"]
            ci_low, ci_high = float(ci.iloc[0]), float(ci.iloc[1])
        except Exception:  # noqa: BLE001 - besteffort
            ci_low = ci_high = float("nan")
        group_var = _random_intercept_variance(result)
        try:
            resid_var = float(result.scale)
        except Exception:  # noqa: BLE001 - besteffort
            resid_var = float("nan")
        # A variance is unreadable without its scale — which is why the bare
        # `position_intercept_var` could sit at 0.0 beside `converged=True` and
        # mean nothing to a reader. The ICC says how much of the total variance
        # is BETWEEN positions (the quantity this model exists to estimate) and
        # the degenerate flag says when there is none to report. Same field set
        # as single_cell_analysis, so the two summaries read side by side.
        # A variance the optimiser never moved from its start is not an estimate
        # (ICC exactly 0.5): blank it rather than print it.
        at_start = optimiser == "start"
        if at_start:
            group_var = float("nan")
        total_var = group_var + resid_var
        icc = group_var / total_var if total_var > 0 else float("nan")
        boundary = bool(np.isfinite(group_var) and group_var <= 0.0)
        degenerate = boundary or at_start
        # The slope columns are named after the BOUND factor, not after Cm. The
        # `axis_slug` prefix is the same one door filenames use, and it returns the
        # literal "cm" on a Cm axis — so `cm_slope` and friends are byte-identical
        # on every legacy experiment while a Medium-grouped run stops reporting a
        # "cm_slope" for something that is not a drug dose. (Deliberately
        # `axis_slug` and not `axis_column`: the latter returns `cm_concentration`,
        # which would rename the legacy columns.)
        rows.append(
            {
                "channel": channel,
                # Was `n_cells`, which it never was: `data` is one row per sliding
                # WINDOW, and a tracked cell contributes many. The model
                # is fitted on windows — that is the shipped weighting policy — so the
                # count is renamed to say what it counts, with the cell count beside it.
                "n_windows": int(len(data)),
                "n_tracks": _distinct_tracks(cdf),
                "n_positions": int(data["position"].nunique()),
                "n_doses": int(data["level"].nunique()),
                "observation_unit": _OBSERVATION_UNIT,
                "intercept": float(result.params.get("Intercept", float("nan"))),
                f"{slope_prefix}_slope": slope,
                f"{slope_prefix}_slope_se": slope_se,
                f"{slope_prefix}_slope_ci_low": ci_low,
                f"{slope_prefix}_slope_ci_high": ci_high,
                f"{slope_prefix}_slope_p": float(
                    result.pvalues.get("level", float("nan"))
                ),
                "position_intercept_var": group_var,
                "residual_var": resid_var,
                "position_icc": icc,
                # Keep the row and FLAG it, never drop it — the rule every
                # non-identifiable-fit site in this repo follows. `converged` is NOT
                # the gate: it reads True on every degenerate fit measured.
                "random_intercept_degenerate": int(degenerate),
                "fit_optimiser": optimiser,
                "read_instead": (
                    f"{slope_prefix}_slope is the OLS slope; SE/CI/p pool cells "
                    "as independent"
                    if boundary
                    else f"the random-intercept variance was not estimated (every "
                    f"optimiser stayed at its start); {slope_prefix}_slope is a point "
                    "estimate only, its SE/CI/p are not MLEs"
                    if at_start
                    else ""
                ),
                "converged": bool(getattr(result, "converged", False)),
            }
        )
        if at_start:
            logger.warning(
                "Mixed-effects for %s: every optimiser returned its starting "
                "random-effect variance, so it is not an estimate. Read the slope "
                "as a point estimate only.",
                channel,
            )
        elif degenerate:
            logger.warning(
                "Mixed-effects for %s: the between-position variance is 0 with "
                "every optimiser, so the SE, CI and p treat cells as independent. "
                "Read the slope as a point estimate only.",
                channel,
            )
        fits[channel] = result

    if not rows:
        return []
    summary = pd.DataFrame(rows).sort_values("channel")
    summary_path = out / f"percell_mixed_effects_summary{split_suffix}.csv"
    save_csv_atomic(summary_path, name_axis_columns(summary, axis), index=False)
    written.append(summary_path.name)

    # Fitted dose-response overlay: per-position mean growth (points) + the
    # mixed-model fixed-effect line with a proper 95% CI band (from the fixed-
    # effect covariance), per channel.
    fig, ax = plt.subplots(figsize=(7, 5))
    plotted = False
    for channel, result in fits.items():
        cdf = sc_df[sc_df["channel"].astype(str) == channel].dropna(
            subset=["level", "position", col]
        )
        colour = channel_colour(channel_color_map, channel)
        pos_means = cdf.groupby(["position", "level"])[col].mean().reset_index()
        ax.scatter(
            pos_means["level"].to_numpy(dtype=float),
            pos_means[col].to_numpy(dtype=float),
            color=colour,
            alpha=0.5,
            s=25,
            edgecolor="none",
        )
        cms = np.linspace(
            float(cdf["level"].min()),
            float(cdf["level"].max()),
            50,
        )
        design = np.column_stack([np.ones_like(cms), cms])
        beta = np.array(
            [
                float(result.params.get("Intercept", 0.0)),
                float(result.params.get("level", 0.0)),
            ]
        )
        pred = design @ beta
        ax.plot(
            cms,
            pred,
            color=colour,
            linewidth=2,
            label=channel_legend(channel_color_map, channel),
        )
        try:
            cov = result.cov_params()
            cov_fe = cov.loc[["Intercept", "level"], ["Intercept", "level"]].to_numpy(
                dtype=float
            )
            # A boundary fit (singular random-effects covariance — common when
            # between-position variance collapses to ~0) can leave cov_fe non-PSD,
            # so the per-point quadratic form goes slightly negative → sqrt NaN →
            # gappy CI band. Clip at 0 before sqrt.
            quad = np.einsum("ij,jk,ik->i", design, cov_fe, design)
            se_pred = np.sqrt(np.clip(quad, 0.0, None))
            band = 1.96 * se_pred
            ax.fill_between(cms, pred - band, pred + band, color=colour, alpha=0.15)
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.debug("Mixed-effects CI band failed for %s: %s", channel, exc)
        plotted = True

    if plotted:
        ax.axhline(0.0, color="#444", linewidth=0.8, linestyle="dashed")
        _apply_plot_style(
            ax,
            xlabel=axis_label(axis),
            ylabel="Single-cell growth rate (h⁻¹, signed)",
            y_from_zero=True,
            title="Mixed-effects dose response (random intercept per position)",
        )
        ax.legend(fontsize=9)
        fig.tight_layout()
        fname = f"percell_mixed_effects_fit_vs_{axis_slug(axis)}{split_suffix}.png"
        _save_figure_atomic(fig, out / fname, dpi=PLOT_DPI)
        written.append(fname)
    plt.close(fig)

    return written


# ---------------------------------------------------------------------------
# Runner entry point
# ---------------------------------------------------------------------------


def _sig_dir(analysis_dir: Path, scope: str, *, test: bool) -> Path:
    """``<scope>/significance/`` — or, under --test, ``Verifications/<scope>/significance/``
    (the test root outermost, [INV-24])."""
    if test:
        return analysis_dir / VERIFICATIONS_DIR_NAME / scope / SIGNIFICANCE_DIR_NAME
    return scope_output_dir(analysis_dir, scope) / SIGNIFICANCE_DIR_NAME


# --- the SENSITIVITY_MIN_CELLS sensitivity beside the normalised summary

#: Said on the face of every normalised figure whose baseline moves at
#: SENSITIVITY_MIN_CELLS cells. The count is the constant's; the column names it
#: points at are public schema and keep their spelling.
_SENSITIVITY_FOOTNOTE = (
    f"Level-0 baseline also counted at {SENSITIVITY_MIN_CELLS:g} cells per frame "
    "(*_min_cells_40 columns)."
)


def _level0_baselines(source_df: pd.DataFrame) -> dict[str, float]:
    """Each channel's level-0 mean of ``metric_value`` - the denominator the
    normalised view divides by; the ONE computation (the sensitivity reuses it)."""
    baselines: dict[str, float] = {}
    if source_df.empty or "level" not in source_df.columns:
        return baselines
    cm0 = source_df[source_df["level"] == 0]
    if cm0.empty:
        return baselines
    for ch, grp in cm0.groupby("channel"):
        vals = grp["metric_value"].dropna()
        if len(vals) > 0:
            baselines[str(ch)] = float(vals.mean())
    return baselines


def _usable_baselines(baselines: Mapping[str, float]) -> dict[str, float]:
    """The baselines a ratio may divide by (strictly positive, ``has_positive_baseline``)."""
    return {ch: b for ch, b in baselines.items() if has_positive_baseline(b)}


def _divide_by_baselines(
    source_df: pd.DataFrame, eligible: Mapping[str, float]
) -> pd.DataFrame:
    """``source_df`` restricted to the channels with a baseline, ``metric_value``
    divided by it."""
    normed = source_df[source_df["channel"].astype(str).isin(eligible)].copy()
    for ch, baseline in eligible.items():
        mask = normed["channel"].astype(str) == ch
        normed.loc[mask, "metric_value"] = normed.loc[mask, "metric_value"] / baseline
    return normed


def sensitivity_level_columns(
    frame: pd.DataFrame,
    sensitivity_frame: pd.DataFrame,
    gates: tuple[float, float],
) -> tuple[pd.DataFrame | None, bool]:
    """The `SENSITIVITY_MIN_CELLS` sensitivity of the zero-dose-normalised
    summary, as COLUMNS keyed ``(channel, level_label)`` (user
    2026-11-05: "report the gain at 40 beside it"), and whether it differs from the
    stage's own numbers.

    Columns, not rows: this table is read by the warehouse and the notebooks,
    which count every row of a level, so a second set of rows would be counted
    twice. ``frame`` is the stage's frame at its own threshold (the one the
    normalised statistics are computed on); ``sensitivity_frame`` the same rows at
    the stricter gate. No test is recomputed. A channel with no usable baseline at
    the stage's threshold is not in the normalised view and not here; one that
    loses it at `SENSITIVITY_MIN_CELLS` has blank ``*_min_cells_40`` columns.
    ``None`` when nothing normalises.

    Args:
        frame: The stage's rows at its own cells-per-frame threshold.
        sensitivity_frame: The same rows at the stricter `SENSITIVITY_MIN_CELLS` gate.
        gates: `(stage threshold, sensitivity threshold)` in cells per frame, written on
            every row.
    """
    base = _usable_baselines(_level0_baselines(frame))
    if not base:
        return None, False
    base40 = _usable_baselines(_level0_baselines(sensitivity_frame))
    normed = _divide_by_baselines(frame, base)
    normed40 = _divide_by_baselines(sensitivity_frame, base40) if base40 else None
    by40: dict[tuple[str, str], tuple[float, int]] = {}
    if normed40 is not None and not normed40.empty:
        for (ch40, label40), grp in normed40.groupby(["channel", "level_label"]):  # ty: ignore[not-iterable]
            by40[(str(ch40), str(label40))] = (
                float(grp["metric_value"].mean()),
                int(len(grp)),
            )
    n20 = {
        (str(ch20), str(label20)): int(len(grp))
        for (ch20, label20), grp in normed.groupby(["channel", "level_label"])  # ty: ignore[not-iterable]
    }
    rows: list[dict[str, Any]] = []
    differs = False
    for (ch, label), n in n20.items():
        mean40, n40 = by40.get((ch, label), (float("nan"), 0))
        b40 = base40.get(ch, float("nan"))
        # NaN (a baseline lost at 40) is a difference too.
        differs = differs or n40 != n or b40 != base[ch]
        rows.append(
            {
                "channel": ch,
                "level_label": label,
                "min_cells_gate": float(gates[0]),
                "min_cells_gate_sensitivity": float(gates[1]),
                "baseline_level0": base[ch],
                "baseline_level0_min_cells_40": b40,
                "mean_min_cells_40": mean40,
                "n_min_cells_40": n40,
            }
        )
    return pd.DataFrame(rows), differs


# ---------------------------------------------------------------------------
# What a run computes from, per split ([INV-21], [INV-11])
# ---------------------------------------------------------------------------


class _ScopeRefused(Exception):
    """A scope that cannot be analysed; ``result`` is what `run` returns for it."""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.result = StageResult("growth_significance", 1, message, details or {})


class _LevelRows(NamedTuple):
    """One metric's rows of one split, as the tests take them."""

    frame: pd.DataFrame
    #: The same rows at `SENSITIVITY_MIN_CELLS`, None when that gate does not apply.
    sensitivity: pd.DataFrame | None
    #: The chambers the split's verdict took out, named on its figures.
    left_out: tuple[tuple[str, str], ...]


class _PerCellSource(NamedTuple):
    """Where the whole chamber's per-cell views read from."""

    entries: list[tuple[int, Path]]
    channels: tuple[str, ...]
    levels: dict[int, Any]
    dormant_threshold: float


class _ScopeInputs(NamedTuple):
    """What one scope's run computes from, resolved once for every split: for
    `run`, its preview and the verifier alike ([INV-11])."""

    source_dir: Path
    scope: str
    metrics: list[str]
    alpha: float
    expt_config: Any
    selection: PositionSelection
    axis: GroupAxis | None
    gate: ReplicateGate
    #: The splits analysed, ``[None]`` for an unsplit table.
    splits: list[str | None]
    #: split → metric → its rows; a metric that has none in the split is absent.
    rows: dict[str | None, dict[str, _LevelRows]]
    #: split → the fingerprint of its own rows of ``growth_data.csv``, as written.
    table_rows: dict[str | None, str]
    #: split → the (position, channel) pairs that entered its level statistics; no
    #: entry for a split with none, whose per-cell read is then unrestricted.
    eligible: dict[str | None, set[tuple[int, str]]]
    #: None where the per-cell family is not drawn.
    per_cell: _PerCellSource | None
    sparse_dropped: list[str]
    declared_dropped: list[str]
    coupled_dropped: list[str]
    notes: dict[str, str]
    #: The configured metrics whose column the table lacks: not read, so a split
    #: with no row in the others is not known to be empty.
    metrics_absent: list[str]

    def emptied_split(self, split: str | None) -> bool:
        """Is this an interface split whose every row the gates (or a missing rate)
        took out, under every metric, in a table read in full?

        Nothing is written for such a split, so a real run removes what an earlier
        one left in its folder. Never a split only part of whose rows was read: a
        ``positions.selected`` narrowing, or a metric column the table lacks.
        """
        return (
            split is not None
            and is_interface_scope(self.scope)
            and not self.rows[split]
            and not self.selection.narrowed
            and not self.metrics_absent
        )


class _SplitJob(NamedTuple):
    """One (scope, split): its directory and what its ``_job.json`` must match."""

    output_dir: Path
    inputs: list[Path]
    params: dict[str, Any]
    table_rows: str


def _rows_digest(frame: pd.DataFrame) -> str:
    """The fingerprint of a table's header and rows, in order."""
    text = frame.to_csv(index=False)  # atomic-exempt: hashed, never written
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def _table_rows(
    growth_csv: Path, splits: list[str | None], positions: Collection[int] | None
) -> dict[str | None, str]:
    """Each split's own rows of the growth table, fingerprinted by their TEXT.

    Never the file: it holds every split's rows, and growth_analysis rewrites it
    whole when one split changes. With ``positions`` only those positions' rows.
    """
    table = pd.read_csv(growth_csv, dtype=str, keep_default_na=False)
    if positions is not None:
        table = table[position_numbers(table["position"]).isin(list(positions))]
    return {
        split: _rows_digest(
            table if split is None else table[table["split_label"].str.strip() == split]
        )
        for split in splits
    }


def _scope_inputs(
    config: Mapping[str, Any],
    source_dir: Path,
    scope: str,
    *,
    test: bool,
    progress_callback: ProgressCallback | None = None,
    quiet: bool = False,
) -> _ScopeInputs:
    """Read one scope's growth table and resolve what its tests compute from.

    The gates are judged here on every run, so a split that is kept is reported
    with what they take from it now. ``quiet`` is the preview's and the
    verifier's: the run says what the gates left out, they do not repeat it.

    Raises `_ScopeRefused` where the run stops, before anything is written.
    """
    say: ProgressCallback | None = (
        (lambda _message: None) if quiet else progress_callback
    )
    sig_cfg = _section(config, "growth_significance")
    metrics = _resolve_metrics(sig_cfg.get("metric"))
    # `is None` (not `or`) so a configured alpha that happens to be falsy isn't
    # silently rewritten to the default.
    _alpha = sig_cfg.get("alpha")
    alpha = float(_alpha if _alpha is not None else _DEFAULTS["alpha"])
    expt_config = resolve_expt_config(config, source_dir, "growth_significance")

    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    growth_csv = growth_data_csv(analysis_dir, scope)
    cm_path = str(analysis_dir / "cm_concentrations.csv")
    _emit(say, f"Growth significance: metrics={metrics}, alpha={alpha}")

    # growth_analysis owns the combined growth_data.csv; this stage only reads it.
    # A split-only pre-scope tree (root growth_data_<split>.csv, no combined
    # table) is no longer combined here: it is re-analysed.
    if not growth_csv.exists():
        raise _ScopeRefused(
            f"growth_data.csv not found: {growth_csv}. Run growth_analysis first"
            + (
                " (a full run: --test reads the full run's table, because the one "
                "`growth_analysis --test` writes holds one position per level, which "
                "leaves ANOVA, Tukey and Dunnett no residual degrees of freedom)."
                if test
                else "."
            )
        )
    growth_path = str(growth_csv)
    # positions.selected (which --positions sets for one run) narrows the rows
    # read, as in the other analyses, by the one derivation verify shares
    # ([INV-11]). A selection naming no position of the table stops
    # here, before the swap, so the previous files stay.
    selection = table_position_selection(config, growth_csv)
    read_positions: list[int] | None = None
    if selection.narrowed:
        refusal = selection.refusal(growth_csv, noun="position of")
        if refusal:
            raise _ScopeRefused(refusal)
        read_positions = selection.numbers

    # The ONE resolver `verify_*` shares ([INV-11]).
    split_labels = _resolve_split_labels(analysis_dir, scope, selection)
    if split_labels:
        _emit(say, f"Splits detected — analysed separately: {', '.join(split_labels)}")
    splits: list[str | None] = list(split_labels) or [None]

    # Resolve the grouping axis once. A categorical axis is fine here, because these
    # tests compare named levels; the dose-response runner (growth_model) must refuse
    # one. `group_by: "none"` takes the same path, as one level over every position, on
    # which each per-level test skips with its own reason. An experiment with
    # no sheet falls back to the derived table (`_level_frame`), gated on the error's
    # reason, not its text.
    axis: GroupAxis | None = None
    try:
        held = pd.read_csv(growth_path, usecols=["position"])["position"].dropna()
        if read_positions is not None:
            held = held[position_numbers(held).isin(read_positions)]
        axis, _ = group_map_or_pooled(source_dir, dict(config), held.unique().tolist())
    except GroupingUnavailable as exc:
        if exc.reason != "no_sheet":
            raise _ScopeRefused(f"Cannot resolve the grouping axis: {exc}") from exc
        axis = (
            None  # derived-table-fallback: `_level_frame` reads cm_concentrations.csv
        )
    except (ValueError, OSError) as exc:
        raise _ScopeRefused(f"Cannot resolve the grouping axis: {exc}") from exc
    if axis is not None and axis.values and not axis.numeric:
        _emit(
            say,
            f"Grouping by '{axis.name}' ({len(set(axis.values.values()))} levels, "
            f"categorical)",
        )

    # The replicate gate: read once, applied inside the
    # loader so every test in this runner sees the same rows.
    gate = replicate_gate(config, quiet=quiet)
    # What each (position, channel) holds: a level statistic's group is
    # (channel, cell type), which splits a channel only on a plate mixing
    # orientations (`experiment_cell_groups`).
    identity, _source = member_cell_identity(source_dir, dict(config), analysis_dir)

    out = _ScopeInputs(
        source_dir=source_dir,
        scope=scope,
        metrics=metrics,
        alpha=alpha,
        expt_config=expt_config,
        selection=selection,
        axis=axis,
        gate=gate,
        splits=splits,
        rows={split: {} for split in splits},
        table_rows=_table_rows(growth_csv, splits, read_positions),
        eligible={},
        per_cell=_per_cell_source(config, source_dir, sig_cfg, scope, test=test),
        sparse_dropped=[],
        declared_dropped=[],
        coupled_dropped=[],
        notes={},
        metrics_absent=[],
    )
    # A metric whose column is absent from growth_data.csv (e.g. an older run) is
    # skipped with a warning rather than failing the whole stage; a table that
    # cannot be read at all is fatal.
    for metric in metrics:
        _emit(say, f"[{metric}] loading + merging growth + cm data")
        sens_frames: list[pd.DataFrame] = []
        verdicts: list[Any] = []
        try:
            table = read_growth_with_levels(
                growth_path,
                cm_path,
                metric,
                axis,
                gate=gate,
                positions=read_positions,
                verdict_out=verdicts,
                dropped_out=out.sparse_dropped,
                declared_out=out.declared_dropped,
                coupled_out=out.coupled_dropped,
                sensitivity_out=None if test else sens_frames,
                quiet=quiet,
            )
        except Exception as exc:
            if (
                isinstance(exc, ValueError)
                and "missing required columns" in str(exc).lower()
            ):
                if not quiet:
                    logger.warning("Skipping metric %s: %s", metric, exc)
                _emit(say, f"[{metric}] column absent — skipped")
                out.metrics_absent.append(metric)
                continue
            raise _ScopeRefused(
                f"Failed to load input data: {exc}{selection.note()}",
                selection.record(),
            ) from exc
        for split in splits:
            df, sens = table, (sens_frames[0] if sens_frames else None)
            if split:
                df = _rows_of(df, split)
                if df.empty:
                    if not quiet:
                        logger.info("No %s rows for split '%s'", metric, split)
                    continue
                sens = None if sens is None else _rows_of(sens, split)
            if verdicts:
                where = f"growth_significance ({scope}), {split_log_phrase(split)}"
                log = None if quiet else logger
                note_sparse(log, where, split or "root", verdicts[0], out.notes)
                note_coupling(log, where, split or "root", verdicts[0], out.notes)
            numbers = pd.to_numeric(df["position_norm"], errors="coerce")
            # The (position, channel) pairs that actually entered each split's level
            # statistics — i.e. after `drop_sparse_channels`. The per-cell views
            # read the lineage CSVs directly and used to describe a DIFFERENT population
            # from the ANOVA they sit beside; this is the one statement of
            # scope both share. Captured before the test-mode row reduction, which is a
            # speed cut rather than an eligibility decision.
            out.eligible.setdefault(split, set()).update(
                (int(p), str(c))
                for p, c in zip(numbers, df["channel"].astype(str), strict=True)
                if pd.notna(p)
            )
            out.rows[split][metric] = _LevelRows(
                experiment_cell_groups(df, identity),
                sens
                if sens is None or sens.empty
                else experiment_cell_groups(sens, identity),
                left_out_items(verdicts, gate, split=split or ""),
            )
    return out


def _rows_of(frame: pd.DataFrame, split: str) -> pd.DataFrame:
    """The rows of one split of a table holding several."""
    return frame[frame["split_label"].astype(str).str.strip() == split].copy()


def _per_cell_source(
    config: Mapping[str, Any],
    source_dir: Path,
    sig_cfg: Mapping[str, Any],
    scope: str,
    *,
    test: bool,
) -> _PerCellSource | None:
    """What the per-cell family reads, or None where it is not drawn.

    It reads the lineage tables directly, every window of every cell: a
    whole-chamber view. An interface scope has no per-cell selection here, so it
    is not drawn there, nor in test mode (heavy lineage I/O).
    """
    if test or scope != WHOLE_CHAMBER:
        return None
    _dorm = sig_cfg.get("dormant_threshold")
    # Shared resolver: the local pd.to_numeric copy this replaced came back
    # EMPTY on a categorical axis, so the single-cell views silently vanished.
    levels: dict[int, Any] = {}
    try:
        levels = build_group_map(source_dir, dict(config))
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Could not build the group map for single-cell views: %s", exc)
    if not levels:
        return None
    return _PerCellSource(
        entries=analysis_positions(config, _resolve_tracking_root(source_dir)).entries,
        # The strain channels from config, not the pair.
        channels=tuple(growth_channels(config)),
        levels=levels,
        dormant_threshold=float(
            _dorm if _dorm is not None else _DEFAULTS["dormant_threshold"]
        ),
    )


def _per_cell_handles(
    inputs: _ScopeInputs, split: str | None
) -> dict[tuple[int, str], SplitLineage]:
    """The rate tables the per-cell views of one split read, by (position, channel):
    of the pairs its level statistics hold, as `_single_cell_job` takes them."""
    if inputs.per_cell is None:
        return {}
    eligible = inputs.eligible.get(split)
    tables = split_rate_tables(
        inputs.per_cell.entries, inputs.per_cell.channels, split or ROOT_SPLIT_TOKEN
    )
    return {
        pair: lin
        for pair, lin in tables.items()
        if eligible is None or pair in eligible
    }


def _split_job(
    config: Mapping[str, Any],
    inputs: _ScopeInputs,
    split: str | None,
    *,
    test: bool,
) -> _SplitJob:
    """One split's directory and the record its outputs must match: the lineage
    tables its per-cell views read, its own growth rows, and what its levels,
    gates, looks and settings RESOLVE to.

    The resolved values, never the files they come from: the sample sheet, the
    config and ``growth_data.csv`` describe every split, and a change to another
    split's must not redo this one. No clock: the rates are read from the tables.
    """
    axis, gate, rows = inputs.axis, inputs.gate, inputs.rows[split]
    palette = channel_color_map(inputs.expt_config)
    handles = _per_cell_handles(inputs, split)
    per_cell = inputs.per_cell
    groups = {
        *(ch for _number, ch in handles),
        *(str(g) for held in rows.values() for g in held.frame["channel"].unique()),
    }
    params: dict[str, Any] = {
        "output_definition": _OUTPUT_DEFINITION,
        "scope": inputs.scope,
        "split": split or "",
        "test": test,
        "metrics": inputs.metrics,
        "alpha": inputs.alpha,
        **replicate_gate_record(gate),
        "shown_as": shown_names(
            gate, [*inputs.selection.numbers, *(gate.excluded or {})]
        ),
        "axis": [
            axis_slug(axis),
            axis_column(axis),
            axis_label(axis),
            axis_title_suffix(axis),
            axis is None or axis.numeric,
        ],
        "styles": channel_styles(palette, groups),
        # After the levels, the gates and the cell types: what the tests read.
        "tested": {
            metric: {
                "rows": _rows_digest(held.frame),
                "sensitivity_rows": None
                if held.sensitivity is None
                else _rows_digest(held.sensitivity),
                "left_out_reasons": [list(item) for item in held.left_out],
            }
            for metric, held in rows.items()
        },
        "per_cell": None
        if per_cell is None
        else {
            "dormant_threshold": per_cell.dormant_threshold,
            "refused": _stale_cuts(
                config, per_cell.entries, per_cell.channels, split or ROOT_SPLIT_TOKEN
            ),
            "read": {
                f"{position_name(number)}/{ch}": [
                    lin.split or "",
                    list(lin.window or ()),
                ]
                for (number, ch), lin in handles.items()
            },
            "levels": {
                position_name(number): level if isinstance(level, str) else float(level)
                for number in sorted({number for number, _ch in handles})
                if (level := per_cell.levels.get(number)) is not None
            },
        },
    }
    return _SplitJob(
        split_output_dir(
            _sig_dir(inputs.source_dir / ANALYSIS_DIR_NAME, inputs.scope, test=test),
            split,
        ),
        [lin.updated_csv for lin in handles.values()],
        params,
        inputs.table_rows[split],
    )


def _current(
    job: _SplitJob, *, force: bool = False, unmade_key: str | None = None
) -> ResumeDecision:
    """Is the split's record the one a run would write now? `run` and
    `preview_resume` ask it through `_split_decision`, the verifier directly."""
    if not force:
        record = read_job_manifest(job.output_dir)
        if record is not None and record.get(_ROWS) != job.table_rows:
            return ResumeDecision(False, "its rows of growth_data.csv changed")
    return split_record_decision(
        job.output_dir, job.inputs, job.params, force=force, unmade_key=unmade_key
    )


def _split_decision(job: _SplitJob, *, force: bool) -> ResumeDecision:
    """May this split be skipped? The one decision `run` and `preview_resume`
    take. A split some part of which raised is redone even so: the failure may
    have been the machine's."""
    return _current(job, force=force, unmade_key=_NOT_WRITTEN)


# --- the growth violins over every split ---------------------------

#: What these figures MEAN, recorded in `_VIOLIN_RECORD`; bump it with any change to
#: what they hold or show. Apart from `_OUTPUT_DEFINITION`, which is a split's.
_VIOLIN_DEFINITION = "growth-violins-v1"

#: The record of one scope's violins, beside them in its ``significance/``.
_VIOLIN_RECORD = "_violins_job.json"

#: Bin of the rates, in h⁻¹: `growth_analysis` writes them to two decimals.
VIOLIN_RATE_BIN = 0.01

#: The whole chamber's colour beside, or in place of, a cell type's.
_WHOLE_CHAMBER_GREY = "#8a8a8a"

#: How strongly the farthest interface distance takes its cell type's colour; the
#: nearest takes all of it.
_FARTHEST_TINT = 0.35

_Pair = tuple[int, str]
#: ``{split: {(position, channel): its rates}}`` of one selection of cells.
_SplitCounts = dict[str | None, dict[_Pair, BinnedValues]]


class _ViolinPlan(NamedTuple):
    """What the violins of every scope are drawn from, resolved once.

    A selection is named by the scope that defines it: the whole chamber, or an
    ``interface_both_<R>um`` (its cells, of either strain). ``interface_<R>um``
    defines none: it shows one strain from each."""

    whole: _ScopeInputs
    per_cell: _PerCellSource
    #: The splits in the order of the movie, with the names the config gives them.
    splits: dict[str | None, str]
    #: selection → split → the pairs its level statistics hold.
    pairs: dict[str, dict[str | None, frozenset[_Pair]]]
    #: selection → split → the chambers its gates took out.
    left_out: dict[str, dict[str | None, tuple[tuple[str, str], ...]]]
    #: interface selection → (distance in µm, partner-fraction cut), farthest first.
    cuts: dict[str, tuple[float, float]]
    #: ``interface_<R>um`` → the channel each position keeps whole there.
    kept_whole: dict[str, str | dict[int, str] | None]
    #: (position, channel) → the group it is counted in (`experiment_cell_group`).
    groups: dict[_Pair, str]
    tables: dict[tuple[int, str, str | None], SplitLineage]
    #: The x label of each split's panel.
    xlabels: dict[str | None, str]
    #: Splits left out: their cut of the movie is out of date.
    refused: list[str]


class _ViolinResult(NamedTuple):
    """What `_run_violins` reports; the same when the figures were kept."""

    outputs: dict[str, list[str]]
    notes: list[str]
    failed: list[str]
    redrawn: bool


def _violin_splits(
    config: Mapping[str, Any], splits: list[str | None]
) -> dict[str | None, str]:
    """The splits in the order of the movie, not of the alphabet, each with the name
    the config gives it; one the config does not declare goes last, as its token."""
    declared = {
        split_file_suffix(name).removeprefix("_"): (start, name)
        for name, start, _end in _resolve_split_ranges(config, refuse_collisions=False)
    }
    last = (math.inf, "")
    order = sorted(splits, key=lambda s: (declared.get(s or "", last)[0], s or ""))
    return {s: declared[s][1] if s in declared else s or "" for s in order}


def _violin_xlabels(
    config: Mapping[str, Any], inputs: _ScopeInputs, splits: Collection[str | None]
) -> dict[str | None, str]:
    """The x label of each of *splits*, in the movie's order: before the last split that
    applies the dose, a split without it shows the dose its chambers get later, and
    the label says so."""
    label = axis_label(inputs.axis)
    doses = dose_splits(config)
    dose = dose_axis(inputs.source_dir, dict(config), quiet=True) if doses else None
    by_dose = dose is not None and axis_slug(dose) == axis_slug(inputs.axis)
    order = list(splits)
    last = max((n for n, split in enumerate(order) if split in doses), default=-1)
    return {
        split: f"later {label}"
        if by_dose and n < last and split not in doses
        else label
        for n, split in enumerate(order)
    }


def _violin_plan(
    config: Mapping[str, Any], source_dir: Path, *, quiet: bool
) -> _ViolinPlan | None:
    """Resolve what every scope's violins read, or None where the per-cell family is
    not drawn at all (no levels, no tracked position).

    The whole chamber's cells are chosen by the whole chamber's gates and an
    interface's by that scope's, in every figure, so one violin is the same wherever
    it is drawn. Raises `_ScopeRefused` where the whole chamber cannot be analysed.
    """
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    scopes = scopes_available(analysis_dir)
    whole = _scope_inputs(config, source_dir, WHOLE_CHAMBER, test=False, quiet=True)
    if whole.per_cell is None or not whole.per_cell.entries:
        return None
    selections = {WHOLE_CHAMBER: whole}
    distances = {
        scope: parsed.distance_um
        for scope in scopes
        if (parsed := parse_scope(scope)) is not None
        and parsed.family == FAMILY_INTERFACE_BOTH
        and parsed.distance_um is not None
    }
    cuts: dict[str, tuple[float, float]] = {}
    thresholds = interface_thresholds(config, sorted(distances.values()))
    for scope, distance in sorted(distances.items(), key=lambda kv: -kv[1]):
        try:
            selections[scope] = _scope_inputs(
                config, source_dir, scope, test=False, quiet=True
            )
        except _ScopeRefused as exc:  # its own run reported it
            if not quiet:
                logger.info("Growth violins: %s is not drawn: %s", scope, exc)
            continue
        cuts[scope] = (distance, thresholds[distance])

    splits = _violin_splits(config, whole.splits)
    identity, _source = member_cell_identity(source_dir, dict(config), analysis_dir)
    entries = whole.per_cell.entries
    channels = whole.per_cell.channels
    refused: list[str] = []
    tables: dict[tuple[int, str, str | None], SplitLineage] = {}
    for split in splits:
        token = split or ROOT_SPLIT_TOKEN
        if stale := _stale_cuts(config, entries, channels, token):
            refused.append(f"{split_log_phrase(split)}: {stale}")
            continue
        for (number, ch), lin in split_rate_tables(entries, channels, token).items():
            if (number, ch) in whole.eligible.get(split, ()):
                tables[number, ch, split] = lin
    return _ViolinPlan(
        whole=whole,
        per_cell=whole.per_cell,
        splits=splits,
        pairs={
            scope: {split: frozenset(held.eligible.get(split, ())) for split in splits}
            for scope, held in selections.items()
        },
        left_out={
            scope: {
                split: next(
                    (
                        rows.left_out
                        for rows in reversed(held.rows.get(split, {}).values())
                    ),
                    (),
                )
                for split in splits
            }
            for scope, held in selections.items()
        },
        cuts=cuts,
        kept_whole={
            scope: unselected_by_position(analysis_dir, scope)
            for scope in scopes
            if (parsed := parse_scope(scope)) is not None
            and parsed.family == FAMILY_INTERFACE
            and parsed.distance_um is not None
            and interface_scope(parsed.distance_um, both=True) in cuts
        },
        groups={
            (number, ch): experiment_cell_group(identity, number, ch)
            for number, ch, _split in tables
        },
        tables=tables,
        xlabels=_violin_xlabels(config, whole, splits),
        refused=refused,
    )


def _violin_params(plan: _ViolinPlan, scope: str) -> dict[str, Any]:
    """Everything but the lineage and proximity tables that a scope's violins
    depend on, resolved. One scope's y range holds every scope's violins, so each
    record names all of it."""
    axis, gate = plan.whole.axis, plan.whole.gate
    return {
        "output_definition": _VIOLIN_DEFINITION,
        "scope": scope,
        "splits": [
            [split or "", name, plan.xlabels[split]]
            for split, name in plan.splits.items()
        ],
        "axis": [axis_slug(axis), axis_column(axis), axis is None or axis.numeric],
        **replicate_gate_record(gate),
        "shown_as": shown_names(
            gate, [*plan.whole.selection.numbers, *(gate.excluded or {})]
        ),
        "pairs": {
            selection: {
                split or "": sorted(f"{position_name(p)}/{ch}" for p, ch in held)
                for split, held in by_split.items()
            }
            for selection, by_split in plan.pairs.items()
        },
        "left_out": {
            selection: {
                split or "": [list(i) for i in items]
                for split, items in by_split.items()
            }
            for selection, by_split in plan.left_out.items()
        },
        "cuts": {selection: list(cut) for selection, cut in plan.cuts.items()},
        "kept_whole": {
            name: {str(k): v for k, v in kept.items()}
            if isinstance(kept, dict)
            else kept
            for name, kept in plan.kept_whole.items()
        },
        "groups": {f"{position_name(p)}/{ch}": g for (p, ch), g in plan.groups.items()},
        "styles": channel_styles(
            channel_color_map(plan.whole.expt_config), plan.groups.values()
        ),
        "levels": {
            position_name(p): level if isinstance(level, str) else float(level)
            for p in sorted({p for p, _ch in plan.groups})
            if (level := plan.per_cell.levels.get(p)) is not None
        },
        "read": {
            f"{position_name(p)}/{ch}/{split or ''}": [
                lin.split or "",
                list(lin.window or ()),
            ]
            for (p, ch, split), lin in plan.tables.items()
        },
        "refused": plan.refused,
    }


def _violin_decision(
    config: Mapping[str, Any],
    plan: _ViolinPlan,
    scope: str,
    *,
    force: bool = False,
    ask_unmade: bool = True,
) -> ResumeDecision:
    """Are a scope's violins the ones a run would draw now? The one decision `run`,
    its preview and the verifier take ([INV-11]); ``ask_unmade`` also redraws what
    could not be read last time."""
    out = _sig_dir(plan.whole.source_dir / ANALYSIS_DIR_NAME, scope, test=False)
    decision = job_is_complete(
        out,
        inputs=_violin_inputs(plan),
        params=_violin_params(plan, scope),
        check_inputs=True,
        owns_dir=False,
        name=_VIOLIN_RECORD,
        # Never the config's own --force: the verifier asks this too, after a forced
        # run, and that run's violins are current.
        force=force,
        require_params=True,
    )
    if decision.complete and ask_unmade:
        unmade = (read_job_manifest(out, _VIOLIN_RECORD) or {}).get(_NOT_WRITTEN)
        if unmade:
            return ResumeDecision(False, f"not read last time: {', '.join(unmade)}")
    return decision


def _violin_inputs(plan: _ViolinPlan) -> list[Path]:
    """The tables the violins read: every rate table, and with an interface scope
    the proximity table beside it."""
    return [
        path
        for lin in plan.tables.values()
        for path in (lin.updated_csv, *([lin.proximity_csv] if plan.cuts else []))
    ]


def _violin_job(
    job: tuple[int, list[tuple[str, str | None, SplitLineage]]],
    *,
    pairs: Mapping[str, Mapping[str | None, frozenset[_Pair]]],
    cuts: Mapping[str, tuple[float, float]],
) -> tuple[list[tuple[str, str | None, _Pair, BinnedValues]], list[str], list[str]]:
    """Module-level (picklable) worker: one position's rates, counted per selection,
    with what it had no proximity measurement for and what it could not read.

    The counts and not the rows: five million windows are an ordinary experiment.
    """
    number, tables = job
    counted: list[tuple[str, str | None, _Pair, BinnedValues]] = []
    unmeasured: list[str] = []
    unread: list[str] = []
    for ch, split, lin in tables:
        pair = (number, ch)
        wanted = [s for s, by_split in pairs.items() if pair in by_split.get(split, ())]
        if not wanted:
            continue
        where = f"{position_name(number)}/{ch}" + (f"/{split}" if split else "")
        try:
            table = pd.read_csv(
                lin.updated_csv,
                usecols=lambda c: c in (_SINGLE_CELL_COL, "trackID", "frame"),
            )
            if _SINGLE_CELL_COL not in table.columns:
                continue
            rates = pd.to_numeric(table[_SINGLE_CELL_COL], errors="coerce")
            table = table[rates.notna()]
            values = rates[rates.notna()].to_numpy(dtype=float)
            chosen = {WHOLE_CHAMBER: np.ones(len(values), dtype=bool)}
            near = [s for s in wanted if s in cuts]
            if near and {"trackID", "frame"} <= set(table.columns):
                verdicts = (
                    interface_verdicts(
                        lin, [cuts[s][0] for s in near], dict(cuts[s] for s in near)
                    )
                    or {}
                )
                keys = list(
                    zip(
                        table["trackID"].astype(int).tolist(),
                        table["frame"].astype(int).tolist(),
                        strict=True,
                    )
                )
                for s in near:
                    if cuts[s][0] not in verdicts:
                        continue
                    at = rekey_by_source_track(verdicts[cuts[s][0]], lin.updated_csv)
                    chosen[s] = np.fromiter(
                        (bool(at.get(key, False)) for key in keys), bool, len(keys)
                    )
        except (OSError, ValueError) as exc:
            unread.append(f"{where} ({exc})")
            continue
        for s in wanted:
            if s not in chosen:
                unmeasured.append(f"{where} at {cuts[s][0]:g} µm")
            elif (held := bin_values(values[chosen[s]], VIOLIN_RATE_BIN)) is not None:
                counted.append((s, split, pair, held))
    return counted, unmeasured, unread


def _count_violins(
    config: Mapping[str, Any],
    plan: _ViolinPlan,
    progress_callback: ProgressCallback | None,
) -> tuple[dict[str, _SplitCounts], list[str], list[str]]:
    """Every selection's rates, with the notes of the run and what could not be read."""
    by_position: dict[int, list[tuple[str, str | None, SplitLineage]]] = {}
    for (number, ch, split), lin in plan.tables.items():
        by_position.setdefault(number, []).append((ch, split, lin))
    results, failures = run_jobs_parallel(
        sorted(by_position.items(), key=lambda kv: kv[0]),
        partial(_violin_job, pairs=plan.pairs, cuts=plan.cuts),
        config=config,
        ram_per_job_bytes=_SINGLE_CELL_RAM_PER_JOB_BYTES,
        progress_callback=progress_callback,
        dashboard_title="growth_significance · violins",
    )
    counts: dict[str, _SplitCounts] = {s: {} for s in plan.pairs}
    unmeasured: list[str] = []
    failed = [f"{position_name(job[0])} ({exc})" for job, exc in failures]
    for counted, missing, unread in results:
        for selection, split, pair, held in counted:
            counts[selection].setdefault(split, {})[pair] = held
        unmeasured += missing
        failed += unread
    notes = [f"Growth violins leave out {reason}" for reason in plan.refused]
    if unmeasured:
        notes.append(
            f"Growth violins: no {PROXIMITY_CSV_NAME} measurement for "
            f"{', '.join(sorted(unmeasured))}; run proximity."
        )
    thin = sorted(
        {
            f"{position_name(number)}/{ch}"
            + (f"/{split}" if split else "")
            + f" ({selection})"
            for selection, by_split in counts.items()
            for split, held in by_split.items()
            for (number, ch), values in held.items()
            if values.n < VIOLIN_MIN_OBSERVATIONS
        }
    )
    if thin:
        notes.append(
            f"Growth violins leave out {len(thin)} chamber(s) with fewer than "
            f"{VIOLIN_MIN_OBSERVATIONS} windows: {', '.join(thin)}."
        )
    return counts, notes, failed + plan.refused


def _violin_scope_groups(
    plan: _ViolinPlan, scope: str, group: str
) -> tuple[str, list[str]]:
    """What a scope's figure of one group shows: its name in the title, and the
    selections drawn; none when the group is not in the scope."""
    parsed = parse_scope(scope)
    if parsed is None:
        return "", []
    if scope == WHOLE_CHAMBER:
        if plan.cuts:
            return "whole chamber and interface", [WHOLE_CHAMBER, *plan.cuts]
        return "whole chamber", [WHOLE_CHAMBER]
    if scope in plan.cuts:
        return f"interface {plan.cuts[scope][0]:g} µm", [scope]
    if parsed.distance_um is None or scope not in plan.kept_whole:
        return "", []
    both = interface_scope(parsed.distance_um, both=True)
    # A group is one cell type, so every position keeps it whole or none does.
    shown = {
        WHOLE_CHAMBER if kept == ch else both
        for (number, ch), name in plan.groups.items()
        if name == group
        and (kept := resolve_unselected(plan.kept_whole[scope], number)) != NOT_IN_SCOPE
    }
    if shown == {WHOLE_CHAMBER}:
        return "whole chamber", [WHOLE_CHAMBER]
    return (
        (f"interface {parsed.distance_um:g} µm", [both])
        if shown == {both}
        else ("", [])
    )


def _draw_scope_violins(
    plan: _ViolinPlan, counts: Mapping[str, _SplitCounts], scope: str, out: Path
) -> list[str]:
    """One scope's figures, a file per group; the names written."""
    palette = channel_color_map(plan.whole.expt_config)
    levels = plan.per_cell.levels
    near = list(plan.cuts)
    strength = dict(
        zip(
            near,
            np.linspace(_FARTHEST_TINT, 1.0, len(near)) if len(near) > 1 else [1.0],
            strict=False,
        )
    )
    written: list[str] = []
    for group in sorted(set(plan.groups.values())):
        what, selections = _violin_scope_groups(plan, scope, group)
        kept = plan.kept_whole.get(scope)
        members = {
            pair
            for pair, name in plan.groups.items()
            if name == group
            and pd.notna(levels.get(pair[0], float("nan")))
            and (
                scope not in plan.kept_whole
                or resolve_unselected(kept, pair[0]) != NOT_IN_SCOPE
            )
        }
        if not selections or not members:
            continue
        order = sorted({levels[number] for number, _ch in members})

        def cells(
            selection: str, split: str | None, level: Any, members=members
        ) -> dict[int, BinnedValues]:
            held = counts[selection].get(split, {})
            return {
                pair[0]: held[pair]
                for pair in members
                if pair in held and levels[pair[0]] == level
            }

        panels: list[ViolinPanel] = []
        for split in plan.splits:
            # One range per group and split in every scope's figure.
            everything = [
                violin
                for selection in counts
                for level in order
                if (
                    violin := chamber_violin(
                        {
                            p: v
                            for (p, ch), v in counts[selection].get(split, {}).items()
                            if plan.groups.get((p, ch)) == group
                            and levels.get(p) == level
                        },
                        VIOLIN_RATE_BIN,
                    )
                )
                is not None
            ]
            drawn = [[cells(s, split, level) for s in selections] for level in order]
            if everything and any(
                chamber_violin(c, VIOLIN_RATE_BIN) is not None
                for row in drawn
                for c in row
            ):
                panels.append(
                    ViolinPanel(
                        plan.splits[split],
                        plan.xlabels[split],
                        [wrap_level(level_group_label(level)) for level in order],
                        drawn,
                        violin_limits(everything),
                    )
                )
        if not panels:
            continue
        colour = channel_colour(palette, group)
        left_out = _violin_left_out(plan, selections[-1])
        name = f"{_VIOLIN_PREFIX}{group}{scope_file_suffix(scope)}.png"
        with active_exclusions(plan.whole.gate, left_out):
            draw_violins(
                out / name,
                title=f"{channel_legend(palette, group)} · {what}",
                ylabel="Growth rate (h⁻¹)",
                groups=[
                    ("whole chamber", _WHOLE_CHAMBER_GREY)
                    if s == WHOLE_CHAMBER
                    else (
                        f"interface {plan.cuts[s][0]:g} µm",
                        tint(colour, strength[s]),
                    )
                    for s in selections
                ],
                panels=panels,
                width=VIOLIN_RATE_BIN,
                join_levels=plan.whole.axis is None or plan.whole.axis.numeric,
            )
        written.append(name)
    return written


def _violin_left_out(plan: _ViolinPlan, selection: str) -> tuple[tuple[str, str], ...]:
    """The chambers the gates took out, over every split: each reason names its
    splits unless it holds in all of them."""
    where: dict[tuple[str, str], list[str]] = {}
    for split in plan.splits:
        for label, reason in plan.left_out[selection][split]:
            where.setdefault((label, reason), []).append(plan.splits[split])
    return tuple(
        (
            label,
            reason
            if len(named) == len(plan.splits)
            else f"{reason} ({', '.join(named)} only)",
        )
        for (label, reason), named in where.items()
    )


def _write_violin_tables(
    plan: _ViolinPlan, counts: Mapping[str, _SplitCounts], out: Path
) -> list[str]:
    """What the violins are drawn from, for a reader: each chamber's count, median and
    mean, and its windows per rate bin. ``cells`` is the selection: a scope's name."""
    chambers: list[dict[str, Any]] = []
    bins: list[pd.DataFrame] = []
    for selection, by_split in counts.items():
        for split in plan.splits:
            for (number, ch), held in sorted(by_split.get(split, {}).items()):
                key = {
                    "channel": plan.groups[number, ch],
                    "split_label": split or "",
                    "cells": selection,
                    "position": position_name(number),
                    "level": plan.per_cell.levels.get(number, float("nan")),
                }
                chambers.append(
                    {
                        **key,
                        "n_windows": held.n,
                        "median": held.median,
                        "mean": held.mean,
                        "drawn": held.n >= VIOLIN_MIN_OBSERVATIONS,
                    }
                )
                filled = np.flatnonzero(held.counts)
                bins.append(
                    pd.DataFrame(
                        {
                            **key,
                            "growth_rate": np.round(
                                (held.first + filled) * VIOLIN_RATE_BIN, 6
                            ),
                            "n_windows": held.counts[filled],
                        }
                    )
                )
    if not chambers:
        return []
    tables = {"chambers": pd.DataFrame(chambers), "bins": pd.concat(bins)}
    names = []
    for what, table in tables.items():
        name = f"{_VIOLIN_PREFIX}{what}{scope_file_suffix(WHOLE_CHAMBER)}.csv"
        save_csv_atomic(
            out / name, name_axis_columns(table, plan.whole.axis), index=False
        )
        names.append(name)
    return names


def _run_violins(
    config: Mapping[str, Any],
    source_dir: Path,
    scopes: Collection[str],
    progress_callback: ProgressCallback | None,
) -> _ViolinResult:
    """Draw the growth violins of *scopes*: the per-window rates of every split.

    After the scopes' own runs and apart from them, because one read of the lineage
    tables serves every scope and one y range holds every scope's violins; so they
    are kept or redrawn together. Part of the advisory per-cell family: what raises
    is reported and never fails the stage.
    """
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    outputs: dict[str, list[str]] = {}
    directories = {scope: _sig_dir(analysis_dir, scope, test=False) for scope in scopes}

    def clear(scope: str, names: Collection[str]) -> None:
        _clear_stale_outputs(
            directories[scope],
            (f"{_VIOLIN_PREFIX}*.png", f"{_VIOLIN_PREFIX}*.csv"),
            keep=lambda path: path.name in names,
        )

    try:
        plan = _violin_plan(config, source_dir, quiet=False)
        if plan is None or not plan.tables:
            # Nothing is drawn; only an earlier run's files taken away is a change.
            earlier = any(
                job_manifest_path(directories[scope], _VIOLIN_RECORD).is_file()
                or any(directories[scope].glob(f"{_VIOLIN_PREFIX}*"))
                for scope in scopes
            )
            for scope in scopes:
                clear(scope, ())
                job_manifest_path(directories[scope], _VIOLIN_RECORD).unlink(
                    missing_ok=True
                )
            notes = (
                [f"Growth violins leave out {r}" for r in plan.refused] if plan else []
            )
            for note in notes:
                logger.warning("%s", note)
            return _ViolinResult({}, notes, plan.refused if plan else [], earlier)
        set_active_axis(plan.whole.axis)
        decisions = {
            scope: _violin_decision(config, plan, scope, force=force_recompute(config))
            for scope in scopes
        }
        first = next((d for d in decisions.values() if not d.complete), None)
        log_resume_decision("growth violins", first or next(iter(decisions.values())))
        if first is None:
            records = {
                scope: read_job_manifest(directories[scope], _VIOLIN_RECORD) or {}
                for scope in scopes
            }
            notes = list(records[WHOLE_CHAMBER].get(_WARNINGS, ()))
            for note in notes:
                logger.warning("%s", note)
            return _ViolinResult(
                {s: list(r.get("outputs", ())) for s, r in records.items()},
                notes,
                [],
                False,
            )
        _emit(progress_callback, "Growth violins: reading every split's lineage tables")
        # Their identity is taken before the read: a table rewritten meanwhile is a change.
        read_from = fingerprint_inputs(_violin_inputs(plan))
        counts, notes, failed = _count_violins(config, plan, progress_callback)
        for note in notes:
            logger.warning("%s", note)
        for reason in failed:
            logger.warning("Growth violins: not read: %s", reason)
        for scope in scopes:
            job_manifest_path(directories[scope], _VIOLIN_RECORD).unlink(
                missing_ok=True
            )
            names = _draw_scope_violins(plan, counts, scope, directories[scope])
            if scope == WHOLE_CHAMBER:
                names += _write_violin_tables(plan, counts, directories[scope])
            clear(scope, names)
            outputs[scope] = sorted(names)
        for scope, names in outputs.items():
            write_job_manifest(
                directories[scope],
                stage="growth_significance",
                job=f"{scope}/violins",
                outputs=[directories[scope] / n for n in names],
                params=_violin_params(plan, scope),
                name=_VIOLIN_RECORD,
                stamp_code=True,
                extra={
                    "inputs_fingerprint": read_from,
                    _WARNINGS: notes,
                    _NOT_WRITTEN: failed,
                },
            )
        _emit(
            progress_callback,
            f"Growth violins: {sum(map(len, outputs.values()))} file(s)",
        )
        return _ViolinResult(outputs, notes, failed, True)
    except Exception as exc:
        logger.warning("Growth violins failed: %s", exc, exc_info=True)
        return _ViolinResult(outputs, [], [str(exc)], True)


def _violin_changes(
    config: Mapping[str, Any], source_dir: Path, *, recorded: bool
) -> list[str]:
    """Why a scope's violins are not the ones a run would draw now. ``recorded`` asks
    only the scopes whose ``significance/`` holds a record of them, for the verifier:
    a tree from before them has none."""
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    scopes = [
        scope
        for scope in scopes_available(analysis_dir)
        if not recorded
        or job_manifest_path(
            _sig_dir(analysis_dir, scope, test=False), _VIOLIN_RECORD
        ).is_file()
    ]
    if not scopes:
        return []
    try:
        plan = _violin_plan(config, source_dir, quiet=True)
    except (_ScopeRefused, DeclaredExclusionError):
        return []  # run() stops on it, and says so, before any violin
    if plan is None or not plan.tables:
        return []
    return [
        f"{scope}: the growth violins: {decision.reason}"
        for scope in scopes
        if not (
            decision := _violin_decision(
                config, plan, scope, force=False, ask_unmade=not recorded
            )
        ).complete
    ]


def _kept_by_the_clear(path: Path, metrics: Sequence[str]) -> bool:
    """True when *path* is a metric-tagged file a run of *metrics* is not producing,
    which the clear of a split's folder leaves.

    "Did not produce this run" is NOT "stale": for anything outside the run's
    scope the correct answer is *unknown — leave it alone*. Otherwise a
    position-scoped `growth_radius_movies` run deleted every other position's
    movies (a P0 bug). Here the narrowable dimension is
    `growth_significance.metric`: with `metric: "growth_rate"` the previous
    `…_all_windows…` files are a valid earlier result, not a superseded name.

    Written as "keep unless a token says it is ours" rather than as a list of
    known other metrics, so a file from a CUSTOM metric column is kept too.
    """
    # Every metric token the run may write — current spelling, the metric-first
    # legacy spelling, and the `normalized/` re-run's `<metric>_normalised` (not
    # in METRIC_TOKENS, so its token IS that literal string).
    in_scope_tokens = {t for t in (metric_token(m) for m in metrics) if t}
    in_scope_tokens |= set(metrics) | {f"{m}_normalised" for m in metrics}
    in_scope_ids = set(metrics) | {f"{m}_normalised" for m in metrics}
    name = path.name
    if name.startswith(_VIOLIN_PREFIX):
        return True  # of every split: `_run_violins` clears its own
    if name.startswith(_METRIC_FREE_PREFIXES):
        return False  # percell_/singlecell_: metric-independent, always ours
    owner = metric_owner(name, metrics)
    if owner is None:
        # No known metric tag: ours only if a custom in-scope token names it.
        return not any(t in name for t in in_scope_tokens)
    return owner not in in_scope_ids


def _emptied_split_decision(
    inputs: _ScopeInputs, split: str | None, out_dir: Path, *, force: bool
) -> ResumeDecision | None:
    """The decision `run` and `preview_resume` share on a split with no row left
    to test (`_ScopeInputs.emptied_split`); None for any other split.

    Nothing is written for such a split, so it is kept when a run would change
    nothing in its folder: the last run found it empty too, and the folder holds
    no record and no file the clear would remove. Counted as redone, it made every
    run report its outputs changed.

    Args:
        inputs: The scope's inputs, resolved once.
        split: The split's label as the table gives it.
        out_dir: The scope's final ``significance/`` directory.
        force: A forced run, which keeps nothing.
    """
    if split is None or not inputs.emptied_split(split):
        return None
    if force:
        return ResumeDecision(False, "a forced run redoes every split")
    last = read_job_manifest(out_dir, RUN_RECORD_NAME) or {}
    if split not in (last.get(_EMPTIED) or ()):
        return ResumeDecision(False, "no row left to test, where the last run had some")
    split_dir = split_output_dir(out_dir, split)
    left = job_manifest_path(split_dir).is_file() or any(
        not _kept_by_the_clear(path, inputs.metrics)
        for folder in (split_dir, split_dir / "normalized")
        if folder.is_dir()
        for declared in _OUTPUT_GLOBS
        for pattern in _stale_patterns(declared)
        for path in folder.glob(pattern)
    )
    if left:
        return ResumeDecision(False, "no row left to test; its earlier files go")
    return ResumeDecision(True, "no row left to test, as at the last run")


def _scope_jobs(
    config: Mapping[str, Any], source_dir: Path
) -> Iterator[tuple[str, _ScopeInputs, Path]]:
    """Every scope's inputs and final ``significance/`` directory, as a full run
    resolves them, for the preview."""
    for scope in scopes_available(source_dir / ANALYSIS_DIR_NAME):
        yield (
            scope,
            _scope_inputs(config, source_dir, scope, test=False, quiet=True),
            _sig_dir(source_dir / ANALYSIS_DIR_NAME, scope, test=False),
        )


def preview_resume(config: Mapping[str, Any], *, test: bool = False) -> ResumePreview:
    """How many splits a re-run would KEEP, and how many it would redo, for
    ``friendchip plan``: the decision `run` takes on each split of each analysis
    scope.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Preview the test-mode run, which never resumes: the answer is a note that
            every split is recomputed, not a count.
    """
    stage = "growth_significance"
    if test or force_recompute(config):
        return ResumePreview(
            stage, note="test/force runs recompute by construction, never resuming"
        )
    try:
        src_str = source_directory(config)
        if not src_str:
            return ResumePreview(stage, note="source_directory not set in config")
        decisions: list[tuple[str, ResumeDecision]] = []
        for scope, inputs, out_dir in _scope_jobs(config, Path(src_str)):
            for split in inputs.splits:
                # The run's two decisions, in its order. Not `or`: a decision
                # to redo is falsy.
                decision = _emptied_split_decision(inputs, split, out_dir, force=False)
                if decision is None:
                    decision = _split_decision(
                        _split_job(config, inputs, split, test=False), force=False
                    )
                name = ("" if scope == WHOLE_CHAMBER else f"{scope}, ") + (
                    split_log_phrase(split)
                )
                decisions.append((name, decision))
        redraw = _violin_changes(config, Path(src_str), recorded=False)
    except _ScopeRefused as exc:
        return ResumePreview(stage, note=str(exc))
    except Exception as exc:  # noqa: BLE001 - besteffort: plan must not raise
        return ResumePreview(stage, note=f"cannot be previewed: {exc}")
    preview = splits_preview(stage, decisions)
    # Not a split, so not in the count: they span the splits.
    return (
        replace(
            preview, caveats=(f"the growth violins would be drawn again ({redraw[0]})",)
        )
        if redraw
        else preview
    )


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """ANOVA + Tukey significance per analysis scope.

    Reads each scope's ``growth_data.csv`` — the scopes growth_analysis wrote
    (``scopes_available``: ``whole_chamber`` and each ``interface_<R>um``) — and
    writes ``Growth_rates_analysis/<scope>/significance/[<split>/]`` with the scope
    token in every name. Scopes are never pooled. The whole chamber decides the
    stage's success; an interface scope that cannot be analysed is reported. The normalised summary also
    carries its baseline counted at `SENSITIVITY_MIN_CELLS`.

    A split whose record matches what it would be computed from now is skipped and its
    files stay untouched; `details["scopes"][<scope>]["splits_reused"]`
    names it, and every other entry of `details` covers it as if it had run.
    ``--force`` and test mode skip nothing.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory`, the `growth_significance` section (metric, alpha,
            experiment type) and the replicate gate are read.
        test: Test mode (`--test`): the first `_TEST_MAX_CHANNELS` channels and
            `_TEST_ROWS_PER_GROUP` rows per group of the real `growth_data.csv`, under
            `Growth_rates_analysis/Verifications/<scope>/significance/`.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult(
            "growth_significance", 1, "source_directory not set in config"
        )
    analysis_dir = Path(src_str) / ANALYSIS_DIR_NAME
    try:
        replicate_gate(config)  # fail fast on an unreadable declaration
    except DeclaredExclusionError as exc:
        return StageResult("growth_significance", 1, str(exc))
    # The tables are pooled from lineage tables rebuilt since: another
    # tracking's rows, refused before anything is written.
    if refusal := pooled_table_refusal(analysis_dir, Path(src_str)):
        return StageResult(
            "growth_significance", 1, refusal, {"outputs_changed": False}
        )
    results: dict[str, StageResult] = {}

    def legend(channel: str) -> str:
        # The legends' palette, resolved only when a scope keeps a channel whole.
        return channel_legend(
            channel_color_map(
                resolve_expt_config(config, Path(src_str), "growth_significance")
            ),
            channel,
        )

    for scope in scopes_available(analysis_dir):
        # Every figure saved for an interface scope says so on its face, naming
        # the channel kept whole as the legends do.
        # Every figure here is per level, so each names what it
        # leaves out, inside `_run_scope`, per split.
        with active_scope(scope, record_dir=analysis_dir, legend=legend):
            results[scope] = _run_scope(
                config,
                analysis_scope=scope,
                test=test,
                progress_callback=progress_callback,
            )
    whole = results[WHOLE_CHAMBER]
    # Every scope publishes on its own, so what an interface scope removed is said
    # even where the whole chamber's own analysis failed.
    cleared_outputs = {
        f"{s}/{split}": names
        for s, r in results.items()
        for split, names in (r.details.get("cleared_split_outputs") or {}).items()
    }
    cleared_note = ""
    if cleared_outputs:
        cleared_note = (
            " Interface split(s) with no row left to test, their earlier outputs "
            "removed: "
            + "; ".join(
                f"{s}, {split_log_phrase(split)} ({len(names)} file(s))"
                for s, r in results.items()
                for split, names in (
                    r.details.get("cleared_split_outputs") or {}
                ).items()
            )
            + "."
        )
    if whole.return_code != 0:
        return replace(
            whole,
            message=whole.message + cleared_note,
            details={**whole.details, "cleared_split_outputs": cleared_outputs},
        )
    others = {s: r for s, r in results.items() if s != WHOLE_CHAMBER}
    msg = whole.message
    failed = {s: r.message for s, r in others.items() if r.return_code != 0}
    if others:
        msg += f" Interface scopes: {len(others) - len(failed)}/{len(others)} analysed."
    if failed:
        msg += " Not analysed: " + "; ".join(f"{s}: {m}" for s, m in failed.items())
    # A scope's refusal is that scope's own (an interface table can hold a
    # negative level-0 mean the whole chamber does not): carried per scope and
    # named in the message, not left to the log. The list names
    # channels refused for at least one metric; the metric is in the log.
    refused_by_scope = {
        s: list(r.details.get("normalisation_refused_channels") or [])
        for s, r in results.items()
    }
    named = [
        f"{s}: {ch}"
        for s, chs in refused_by_scope.items()
        if s != WHOLE_CHAMBER
        for ch in chs
    ]
    if named:
        msg += (
            " No usable (strictly positive) level-0 baseline, excluded from the "
            "normalised analysis of that scope (raw unaffected): "
            + "; ".join(named)
            + "."
        )
    kept = sum(len(r.details.get("splits_reused") or ()) for r in results.values())
    total = sum(int(r.details.get("n_splits") or 0) for r in results.values())
    if kept:
        msg += (
            f" {kept} of {total} split(s) unchanged since the last run"
            + (f" over {len(results)} scopes" if others else "")
            + ", outputs kept."
        )
    msg += cleared_note
    details = dict(whole.details)
    # {"<scope>/<split>": names}, always present.
    details["cleared_split_outputs"] = cleared_outputs
    violins = (
        _ViolinResult({}, [], [], False)
        if test
        else _run_violins(
            config,
            Path(src_str),
            [scope for scope, r in results.items() if r.return_code == 0],
            progress_callback,
        )
    )
    details["violin_outputs"] = violins.outputs
    details["violin_notes"] = violins.notes
    details["violin_failures"] = violins.failed
    details["key_plots"] = [
        *details["key_plots"],
        *(
            str(Path(details["out_dir"]) / name)
            for name in violins.outputs.get(WHOLE_CHAMBER, ())
            if name.endswith(".png")
        ),
    ]
    if violins.failed:
        msg += (
            " The advisory growth violins miss "
            + "; ".join(violins.failed)
            + ". The level statistics are unaffected."
        )
    details["outputs_changed"] = bool(failed) or kept < total or violins.redrawn
    details["scopes"] = {
        s: {
            "return_code": r.return_code,
            "splits_reused": r.details.get("splits_reused") or [],
            "out_dir": r.details.get("out_dir"),
            "normalisation_refused_channels": refused_by_scope[s],
        }
        for s, r in results.items()
    }
    details["verification"] = verify_growth_significance_outputs(config, test=test)
    return StageResult("growth_significance", 0, msg, details)


#: What a deferred clear spares in one final directory: ``(directory, keep)``.
_PendingClear = tuple[Path, Callable[[Path], bool]]


def _publish_staged(stage: Path, final: Path, clears: list[_PendingClear]) -> None:
    """Move what a run wrote under *stage* to the same place under *final*, then clear.

    The swap of a staged run: every file is moved in with ``os.replace``
    (same filesystem: the staging directory is a sibling of *final*), and only then
    are the run's deferred clears applied, sparing every file just moved in. A
    failure part-way through the moves therefore leaves the previous files beside
    the new ones, never fewer. Directories are created under *final*, never renamed
    into place, so nothing there inherits the staging directory's name or mode.
    """
    published: set[Path] = set()
    for staged in sorted(stage.rglob("*")):
        target = final / staged.relative_to(stage)
        if staged.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif staged.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            # A byte-identical file is not replaced, so its mtime stays, as
            # `save_csv_atomic` does for a direct write: resume records stat
            # (name, size, mtime).
            if not (target.is_file() and filecmp.cmp(staged, target, shallow=False)):
                os.replace(staged, target)
            published.add(target)
    for directory, keep in clears:
        if directory.is_dir():
            _clear_stale_outputs(
                directory,
                _OUTPUT_GLOBS,
                keep=lambda path, keep=keep: path in published or keep(path),
            )


def _split_files(split_dir: Path) -> set[str]:
    """The files of a split's folder and of its ``normalized/``, by relative name."""
    return {
        str(path.relative_to(split_dir))
        for folder in (split_dir, split_dir / "normalized")
        if folder.is_dir()
        for path in folder.iterdir()
        if path.is_file()
    }


def _finish_emptied_split(split_dir: Path, before: set[str]) -> list[str]:
    """After the swap cleared an emptied split's files: drop its record, then each
    folder left empty; returns the names gone since *before*. A file the clear
    spared (another metric's, or not this stage's) stays, and its folder with it."""
    if not split_dir.is_dir():
        return []
    with contextlib.suppress(OSError):
        job_manifest_path(split_dir).unlink(missing_ok=True)
    gone = sorted(before - _split_files(split_dir))
    for folder in (split_dir / "normalized", split_dir):
        with contextlib.suppress(OSError):
            folder.rmdir()  # only if now empty
    return gone


def _run_scope(
    config: Mapping[str, Any],
    *,
    analysis_scope: str,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """ANOVA + Tukey significance over ONE scope's growth_data.csv, as one transaction.

    The analysis writes into a staging directory beside ``significance/`` and its
    files replace the previous run's only once every analysis of the scope has
    finished. Any failure, returned or raised, removes the staging
    directory and leaves the previous results exactly as they were: the analysis
    computes and writes interleaved, so a clear before it could not be undone.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult(
            "growth_significance", 1, "source_directory not set in config"
        )
    final = _sig_dir(Path(src_str) / ANALYSIS_DIR_NAME, analysis_scope, test=test)
    # The directories this call creates only to hold the staging directory, removed
    # again if the run leaves them empty (a scope with no table writes nothing).
    created = [d for d in (final.parent, *final.parent.parents) if not d.exists()]
    final.parent.mkdir(parents=True, exist_ok=True)
    # A non-dot name: on the CIFS share a dot-prefixed entry keeps DOS HIDDEN.
    stage = Path(
        friendchip_tempdir(
            SIGNIFICANCE_DIR_NAME,
            dir=final.parent,
            suffix=TEMP_SUFFIX,
        )
    )
    try:
        return _run_scope_staged(
            config,
            analysis_scope=analysis_scope,
            test=test,
            progress_callback=progress_callback,
            stage=stage,
            final=final,
        )
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        for d in created:
            with contextlib.suppress(OSError):
                d.rmdir()


def _run_scope_staged(
    config: Mapping[str, Any],
    *,
    analysis_scope: str,
    test: bool,
    progress_callback: ProgressCallback | None,
    stage: Path,
    final: Path,
) -> StageResult:
    """The body of `_run_scope`: writes under *stage*, publishes to *final* on success."""
    src_str = source_directory(config)
    if not src_str:
        return StageResult(
            "growth_significance", 1, "source_directory not set in config"
        )
    source_dir = Path(src_str)
    try:
        inputs = _scope_inputs(
            config,
            source_dir,
            analysis_scope,
            test=test,
            progress_callback=progress_callback,
        )
    except _ScopeRefused as exc:
        return exc.result
    metrics, alpha, expt_config = inputs.metrics, inputs.alpha, inputs.expt_config
    axis, gate, selection = inputs.axis, inputs.gate, inputs.selection
    set_active_axis(axis)  # [INV-22] figures must not name another factor
    declared_excluded = log_declared_exclusions(
        gate, f"growth_significance ({analysis_scope})"
    )
    growth_csv = growth_data_csv(source_dir / ANALYSIS_DIR_NAME, analysis_scope)
    # Every write goes to the staging directory; `_publish_staged` moves it to
    # `final` once the whole scope has been analysed.
    out_dir = str(stage)
    scope_suffix = scope_file_suffix(analysis_scope)

    normalisation_refused: list[str] = []
    #: `<split>:<metric>` pairs whose level-0 baseline is gone this run, so the
    #: normalised view does not apply and any previous one was removed.
    normalisation_inapplicable: list[str] = []

    def _normalise_to_cm0(source_df: pd.DataFrame) -> pd.DataFrame | None:
        """Divide metric_value by each channel's level-0 mean; return None if none has one.

        A channel with no level-0 rows (a sparse channel filtered out, say) or a
        baseline that is not strictly positive is REMOVED from the normalised frame rather than copied
        through it. Passing it through put absolute growth for one channel beside
        relative growth for another inside `normalized/`, with no flag saying
        which was which — a refusal that looks exactly like a
        result. The channel's RAW analysis is untouched; only the normalised view
        drops it, and the refusal is named in the log and in ``details``.

        A NEGATIVE baseline is refused too: the signed rate can be negative, and
        dividing by it reverses the order (a rise reads as a reduction, as growth_model). Same door
        (`has_positive_baseline`).
        """
        baselines = _level0_baselines(source_df)
        if not baselines:
            return None
        eligible = _usable_baselines(baselines)
        for ch, b in sorted(baselines.items()):
            if ch not in eligible:
                logger.warning(
                    "Channel %s: the level-0 baseline is %.4g, not strictly "
                    "positive, so there is no ratio to normalise against.",
                    ch,
                    b,
                )
        channels_present = set(source_df["channel"].astype(str).unique())
        refused = sorted(channels_present - set(eligible))
        if refused:
            logger.warning(
                "No usable (strictly positive) level-0 baseline for channel(s) %s — excluded from the "
                "normalised analysis (their raw analysis is unaffected)",
                ", ".join(refused),
            )
            normalisation_refused.extend(refused)
        if not eligible:
            return None
        return _divide_by_baselines(source_df, eligible)

    # Clear each output directory ONCE. Once per directory and not once per
    # (split, metric): the patterns wildcard the metric token, so a per-metric
    # clear would delete the metric analysed just before it. Every clear is
    # DEFERRED: recorded here against the final directory and applied by
    # `_publish_staged` after the new files are in, so a run that fails part-way
    # deletes nothing.
    cleared: set[str] = set()
    pending_clears: list[_PendingClear] = []

    def _final(staged_dir: str | Path) -> Path:
        """The final directory a staged one is published to."""
        return final / Path(staged_dir).relative_to(stage)

    def _belongs_to_another_metric(path: Path) -> bool:
        return _kept_by_the_clear(path, metrics)

    def _clear_metric_only(scope_dir: str | Path, owner: str) -> None:
        """Clear ONLY *owner*'s files from *scope_dir* at the swap — the other metric stays.

        `_clear_once` is memoised per directory and wildcards the metric token,
        for a directory this run writes into. This is for the opposite case: a metric
        that produced NOTHING this run and must not leave the previous run's
        result standing there as current. Metric-free files
        (`percell_`/`singlecell_`) are kept: they may still belong to the other
        metric's normalisation.
        """

        def _keep(path: Path) -> bool:
            if path.name.startswith(_METRIC_FREE_PREFIXES):
                return True
            return metric_owner(path.name, metrics) != owner

        target = _final(scope_dir)
        if target.is_dir():
            pending_clears.append((target, _keep))

    def _clear_once(scope_dir: str | Path) -> None:
        """Clear *scope_dir*'s stale outputs the first time this run writes there."""
        target = _final(scope_dir)
        if str(target) in cleared:
            return
        cleared.add(str(target))
        pending_clears.append((target, _belongs_to_another_metric))

    # Carry both growth trajectories through (positive-only + signed). Each
    # metric's outputs are {metric}_-tokened so they coexist. An analysis error is
    # fatal. A split whose record matches what it would be computed from now keeps
    # its files untouched.
    produced: list[str] = []
    n_channels = 0
    splits_reused: list[str] = []
    #: Single-cell distributions (Phase 2): per-dose violins of signed per-window
    #: growth + dormant-fraction-vs-Cm, surfacing the heterogeneity the per-
    #: position means hide. Metric-independent (always the signed sliding window),
    #: so produced once per split. Best-effort.
    single_cell_files: list[str] = []
    # Reasons the ADVISORY per-cell family produced nothing for a scope.
    # Reported, never swallowed.
    single_cell_failures: list[str] = []
    #: The splits analysed this run and what each one's record will hold.
    to_record: list[tuple[str | None, _SplitJob, dict[str, Any]]] = []
    split_suffix = scope_suffix

    def _analyse_metric(
        scope_out: str,
        metric: str,
        held: _LevelRows,
        df: pd.DataFrame,
        normed_df: pd.DataFrame | None,
        channels_filter: list[str] | None,
        failed: list[str],
    ) -> None:
        """One metric's raw and zero-dose-normalised analysis of one split; raises
        `_ScopeRefused` when the raw one fails."""
        _emit(
            progress_callback,
            f"[{metric}] analysing {df['channel'].nunique()} channel(s)",
        )
        # `analyse_levels` computes and writes interleaved, so the clear is only
        # recorded here; it runs at the swap, after every analysis of the scope has
        # finished.
        Path(scope_out).mkdir(parents=True, exist_ok=True)
        _clear_once(scope_out)
        try:
            with active_exclusions(gate, held.left_out):
                analyse_levels(
                    df,
                    scope_out,
                    metric,
                    alpha,
                    expt_config,
                    channels=channels_filter,
                    axis=axis,
                    split_suffix=split_suffix,
                    failed=failed,
                )
        except Exception as exc:
            logger.error("Analysis failed for %s: %s", metric, exc, exc_info=True)
            raise _ScopeRefused(f"Analysis failed for {metric}: {exc}") from exc

        norm_metric = f"{metric}_normalised"
        if normed_df is None:
            # A baseline this run does NOT have cannot leave the one a previous
            # run had standing beside the current raw statistics: a metadata edit
            # or a sparse-channel exclusion removes the level-0 group, the
            # normalisation is skipped, and the old `normalized/` tables and plots
            # read as current with nothing saying they are inapplicable.
            # Only THIS metric's normalised files go.
            _clear_metric_only(Path(scope_out) / "normalized", norm_metric)
            return
        normed_out = str(Path(scope_out) / "normalized")
        _emit(progress_callback, f"[{metric}] zero-dose-normalised analysis")
        Path(normed_out).mkdir(parents=True, exist_ok=True)
        _clear_once(normed_out)
        # The SENSITIVITY_MIN_CELLS sensitivity: columns beside the
        # summary's means, the footnote only where it moves a number. A categorical
        # axis never reaches here (no level 0, `_normalise_to_cm0` is None).
        sens_cols, sens_differs = (
            sensitivity_level_columns(
                df, held.sensitivity, (float(gate.min_cells), SENSITIVITY_MIN_CELLS)
            )
            if held.sensitivity is not None
            else (None, False)
        )
        try:
            with (
                active_footnote(_SENSITIVITY_FOOTNOTE if sens_differs else None),
                active_exclusions(gate, held.left_out),
            ):
                analyse_levels(
                    normed_df,
                    normed_out,
                    norm_metric,
                    alpha,
                    expt_config,
                    channels=channels_filter,
                    axis=axis,
                    split_suffix=split_suffix,
                    sensitivity=sens_cols,
                    failed=failed,
                )
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("Normalised analysis failed for %s: %s", metric, exc)
            failed.append(f"normalised analysis ({metric})")

    def _analyse_per_cell(
        split: str | None,
        scope_out: str,
        source: _PerCellSource,
        failed: list[str],
    ) -> list[str]:
        """One split's per-cell family; the names written, [] when it has no data.

        The per-cell family OWNS its failures. `run` and the wiki both
        document it as best-effort, and the helpers catch selected fit
        and violin errors — but `save_csv_atomic`, `_save_figure_atomic`,
        the scatter/errorbar construction and the final overlay saves can
        all still raise, and nothing here stood between them and the
        caller. A filesystem or plotting failure in this OPTIONAL family
        therefore escaped `run` AFTER the raw and normalised statistics
        had already been written, losing a completed analysis to an
        advisory extra. The boundary is per split, so one
        split's failure does not cost the others, and it is reported —
        never swallowed: the reasons reach the message and `details`.
        """
        written: list[str] = []
        try:
            # The same split-specific eligibility the level statistics used.
            # A split that contributed no growth rows has no entry, and `None` means
            # "unrestricted" — said out loud by `_load_single_cell_growth` rather
            # than left to be inferred.
            eligible = inputs.eligible.get(split)
            sc_df = _load_single_cell_growth(
                source_dir,
                source.levels,
                source.channels,
                config,
                progress_callback,
                split_token=(split or ROOT_SPLIT_TOKEN),
                eligible=frozenset(eligible) if eligible is not None else None,
                failed=failed,
            )
            if sc_df.empty:
                return written
            colour_map = channel_color_map(expt_config)
            # Usually a no-op — the metrics above cleared this directory — but a
            # split with no rows for any metric still reaches here.
            _clear_once(scope_out)
            left_out = next(
                (held.left_out for held in reversed(inputs.rows[split].values())), ()
            )
            with active_exclusions(gate, left_out):
                written += _plot_single_cell_distributions(
                    axis,
                    sc_df,
                    scope_out,
                    source.dormant_threshold,
                    colour_map,
                    split_suffix,
                    failed=failed,
                )
                # Hierarchical dose-response (§1.4): the full single-cell data
                # under a random-intercept-per-position model — the complement
                # to the per-position-mean ANOVA above. Best-effort,
                # metric-independent.
                written += _fit_mixed_effects(
                    axis,
                    sc_df,
                    scope_out,
                    colour_map,
                    split_suffix,
                    failed=failed,
                )
            return written
        except Exception as exc:  # noqa: BLE001 - boundary: an advisory family
            where = split or "(unsplit)"
            logger.warning("Single-cell distributions failed for %s: %s", where, exc)
            single_cell_failures.append(f"{where}: {exc}")
            failed.append("per-cell distributions")
            return []

    if not any(inputs.rows.values()):
        return StageResult(
            "growth_significance",
            1,
            "No configured metric column was present in growth_data.csv "
            f"(tried {metrics}). Re-run growth_analysis." + selection.note(),
            selection.record(),
        )
    if inputs.per_cell is not None:
        _emit(progress_callback, "Single-cell distributions: reading lineage CSVs")
    #: The splits with no row left to test, and the files each one's folder holds.
    emptied: dict[str, set[str]] = {}
    for split_label in inputs.splits:
        if split_label and not test and inputs.emptied_split(split_label):
            # Unchanged when the last run found it empty and left nothing in its
            # folder: kept, as `preview_resume` counts it.
            emptied_decision = _emptied_split_decision(
                inputs, split_label, final, force=force_recompute(config)
            )
            if emptied_decision is not None and emptied_decision.complete:
                splits_reused.append(split_label)
            # Its earlier files describe rows this table no longer gives: cleared at
            # the swap like every other, so a run that fails deletes nothing.
            staged = split_output_dir(Path(out_dir), split_label)
            emptied[split_label] = _split_files(_final(staged))
            _clear_once(staged)
            _clear_once(staged / "normalized")
            logger.info(
                "Growth significance (%s), %s: no row left to test under any metric; "
                "nothing written.",
                analysis_scope,
                split_log_phrase(split_label),
            )
            continue
        # `split_output_dir` is the ONE door to a split output directory; this
        # was a hand-rolled copy, which is why a search for the helper could not
        # see that this runner writes per-split at all.
        scope_out = str(split_output_dir(Path(out_dir), split_label))
        split_suffix = scope_suffix + split_file_suffix(split_label)
        split_where = split_log_phrase(split_label)
        # Read whether the split is kept or redone: the refused and the missing
        # baselines are reported either way.
        ready: dict[
            str, tuple[pd.DataFrame, pd.DataFrame | None, list[str] | None]
        ] = {}
        for metric, held in inputs.rows[split_label].items():
            df = held.frame
            # Test mode: restrict to the first channels and rows per group
            channels_filter: list[str] | None = None
            if test:
                channels_filter = sorted(df["channel"].unique().tolist())[
                    :_TEST_MAX_CHANNELS
                ]
                if channels_filter:
                    df = df[df["channel"].isin(channels_filter)].copy()
                # Limit the rows per (channel, level) group
                df = df.groupby(["channel", "level_label"], group_keys=False).head(
                    _TEST_ROWS_PER_GROUP
                )
                _emit(
                    progress_callback,
                    f"Test mode: restricted to channels {channels_filter}, "
                    f"{_TEST_ROWS_PER_GROUP} rows/group",
                )
            # Cm=0-normalized variant
            normed_df = _normalise_to_cm0(df)
            if normed_df is None:
                normalisation_inapplicable.append(f"{split_label or 'root'}:{metric}")
                logger.info(
                    "No level-0 group; skipping the normalised analysis for %s "
                    "(and removing any previous one, which described a different "
                    "baseline)",
                    metric,
                )
            ready[metric] = (df, normed_df, channels_filter)
            if metric not in produced:
                produced.append(metric)
            n_channels = max(n_channels, int(df["channel"].nunique()))

        job = _split_job(config, inputs, split_label, test=test)
        decision = _split_decision(job, force=test or force_recompute(config))
        log_resume_decision(
            f"growth significance ({analysis_scope}), {split_where}", decision
        )
        prefix = f"{split_label}/" if split_label else ""
        if decision.complete:
            record = read_job_manifest(job.output_dir) or {}
            for line in record.get(_WARNINGS, ()):
                logger.warning("%s", line)
            single_cell_files += [
                prefix + str(f) for f in record.get(_PERCELL_FILES, ())
            ]
            splits_reused.append(split_label or ROOT_SPLIT_TOKEN)
            continue
        failed: list[str] = []
        percell: list[str] = []
        try:
            with kept_warnings(logger) as warned:
                for metric, (df, normed_df, channels_filter) in ready.items():
                    _analyse_metric(
                        scope_out,
                        metric,
                        inputs.rows[split_label][metric],
                        df,
                        normed_df,
                        channels_filter,
                        failed,
                    )
                if inputs.per_cell is not None:
                    percell = _analyse_per_cell(
                        split_label, scope_out, inputs.per_cell, failed
                    )
        except _ScopeRefused as exc:
            return exc.result
        single_cell_files += [prefix + f for f in percell]
        to_record.append(
            (
                split_label,
                job,
                {
                    _ROWS: job.table_rows,
                    _WARNINGS: warned,
                    _PERCELL_FILES: percell,
                    _NOT_WRITTEN: failed,
                },
            )
        )

    if inputs.per_cell is not None:
        _emit(
            progress_callback,
            f"Single-cell distributions: {len(single_cell_files)} file(s)"
            if single_cell_files
            else "No single-cell sliding-window data found; skipping distributions",
        )

    # What each redone split wrote, and no record of it until it is in place: a
    # run killed during the swap leaves a split the next run redoes.
    outputs = {
        split: sorted(
            str(f.relative_to(staged)) for f in staged.rglob("*") if f.is_file()
        )
        for split, _job, _extra in to_record
        for staged in (split_output_dir(stage, split),)
    }
    for _split, job, _extra in to_record:
        job_manifest_path(job.output_dir).unlink(missing_ok=True)

    # The swap: only now, with every analysis of the scope finished, do
    # the new files replace the previous run's.
    try:
        _publish_staged(stage, final, pending_clears)
    except OSError as exc:
        return StageResult(
            "growth_significance",
            1,
            f"Could not move the results into {final}: {exc}. The previous files "
            "are still there, possibly beside some of the new ones.",
        )
    out_dir = str(final)
    cleared_outputs: dict[str, list[str]] = {}
    for split_label, before in emptied.items():
        names = _finish_emptied_split(split_output_dir(final, split_label), before)
        if names:
            cleared_outputs[split_label] = names
            logger.info(
                "Growth significance (%s), %s: removed its %d earlier file(s).",
                analysis_scope,
                split_log_phrase(split_label),
                len(names),
            )
    # Written after the swap, so a run that fails leaves the previous records with
    # the previous files they describe.
    try:
        for split_label, job, extra in to_record:
            names = outputs[split_label]
            if not names:
                continue  # nothing to keep: the split is read again every time
            write_job_manifest(
                job.output_dir,
                stage="growth_significance",
                job=f"{analysis_scope}/{split_label or ROOT_SPLIT_TOKEN}",
                stamp_code=True,
                inputs=job.inputs,
                params=job.params,
                # Relative names: `normalized/` is the split's too.
                extra={"outputs": names, "n_outputs": len(names), **extra},
            )
        run_record = {
            "stage": "growth_significance",
            "scope": analysis_scope,
            "metrics": list(produced),
            "inputs_fingerprint": fingerprint_inputs([growth_csv]),
            **selection.record(),
            # No row of theirs left to test, so nothing of theirs is expected.
            **({_EMPTIED: sorted(emptied)} if emptied else {}),
        }
        if read_job_manifest(final, RUN_RECORD_NAME) != run_record:
            save_json_atomic(final / RUN_RECORD_NAME, run_record)
    except OSError as exc:
        logger.warning("Could not write the records in %s: %s", final, exc)

    msg = (
        f"Growth significance complete ({analysis_scope}): {n_channels} channel(s) "
        f"analysed for metric(s) {produced}."
    )
    # A narrowed run says so, and a position asked for that the table does not
    # hold is named, as in the other analyses.
    msg += selection.note()
    positions_missing = report_positions_without_data(
        selection.requested(test=test, analysed=selection.numbers),
        selection.numbers,
        callback=progress_callback,
        config=config,
    )
    if positions_missing:
        msg += (
            f" {len(positions_missing)} position(s) produced no data: "
            + display_position_list(config, positions_missing)
            + "."
        )
    if declared_excluded:
        msg += (
            " Declared excluded from every level statistic: "
            + "; ".join(f"{p} ({r})" for p, r in declared_excluded.items())
            + "."
        )
    if inputs.sparse_dropped:
        excluded = sorted(set(inputs.sparse_dropped))
        msg += (
            f" Excluded {len(excluded)} sparse position/channel(s) from every level "
            f"statistic: {', '.join(excluded)}."
        )
    if inputs.coupled_dropped:
        gone = sorted(set(inputs.coupled_dropped))
        msg += (
            f" Excluded {len(gone)} position/channel(s) from every level statistic "
            f"because the partner is below the gate: {', '.join(gone)}."
        )
    if normalisation_refused:
        refused = sorted(set(normalisation_refused))
        msg += (
            f" No usable (strictly positive) level-0 baseline for "
            f"{', '.join(refused)} — excluded from the normalised analysis "
            "(raw unaffected)."
        )
    if normalisation_inapplicable:
        # ``<split>:<metric>`` in the details, ``root`` for an unsplit run; here
        # the split is named as every line names it.
        gone = ", ".join(
            f"{name} ({split_log_phrase(None if key == 'root' else key)})"
            for key, _, name in (
                entry.rpartition(":")
                for entry in sorted(set(normalisation_inapplicable))
            )
        )
        msg += (
            f" No level-0 group at all for {gone} — the normalised view "
            "does not apply and any previous one was removed."
        )
    if single_cell_failures:
        msg += (
            f" The advisory single-cell family failed for "
            f"{len(single_cell_failures)} scope(s): "
            + "; ".join(single_cell_failures)
            + ". The level statistics above are unaffected."
        )
    _emit(progress_callback, msg)

    sig_dir = final
    key_plots: list[str] = []
    # Recursive: outputs live in per-split subfolders on a multi-split experiment
    # and directly under sig_dir on an unsplit one.
    for metric in produced:
        for pattern in (
            f"*{metric_token(metric)}*.png",  # current spelling
            f"{name_with_metric('effect_sizes_eta2', metric)}{split_suffix}.png",
            f"{name_with_metric(f'strain_overlay_vs_{axis_slug(axis)}', metric)}{split_suffix}.png",
        ):
            key_plots.extend(
                str(p) for p in sorted(sig_dir.glob(f"**/{pattern}")) if p.exists()
            )
    key_plots.extend(
        str(sig_dir / f) for f in single_cell_files if (sig_dir / f).suffix == ".png"
    )

    return StageResult(
        "growth_significance",
        0,
        msg,
        {
            "metrics": produced,
            "alpha": alpha,
            # Report the losses, not just the survivors: a position excluded from
            # every level statistic must be visible in the run record.
            "excluded_sparse_channels": sorted(set(inputs.sparse_dropped)),
            # What the partner's count left out: always present, so a
            # report from before the coupled gate is recognisable by its absence.
            "coupled_excluded": sorted(set(inputs.coupled_dropped)),
            # Per split, the sparse gate's "could not run" reason and the coupled
            # gate's "not applied" note, the key every gating
            # stage reports them under.
            "sparse_gate_notes": inputs.notes,
            # The user's declared exclusions, with their reasons,
            # and the rows of each that the tests actually left out.
            "declared_excluded": declared_excluded,
            "declared_excluded_rows": sorted(set(inputs.declared_dropped)),
            # A channel with no usable level-0 baseline is absent from
            # `normalized/` rather than sitting there in absolute units
            # — name the refusal, never leave it silent.
            "normalisation_refused_channels": sorted(set(normalisation_refused)),
            # A (split, metric) whose baseline is GONE this run: the normalised view is
            # inapplicable, not merely unchanged, and the previous run's normalised
            # tables were removed rather than left reading as current.
            "normalisation_inapplicable": sorted(set(normalisation_inapplicable)),
            "expt_config": expt_config,
            # The positions read, when positions.selected narrowed the run, and
            # those asked for that the table does not hold.
            **selection.record(),
            "positions_without_data": positions_missing,
            "n_channels": n_channels,
            "out_dir": out_dir,
            # The splits whose outputs were current and stayed as they were.
            "splits_reused": splits_reused,
            "n_splits": len(inputs.splits),
            # {split: names}: the files removed from the folder of each split with
            # no row left to test.
            "cleared_split_outputs": cleared_outputs,
            "percell_outputs": single_cell_files,
            # The advisory family's own failures, per scope. It is documented as
            # best-effort, so it does not fail the stage — but "best-effort" is not
            # "silent", and it used to be neither: an unguarded raise took the whole run
            # down after the level statistics had been written.
            "percell_failures": sorted(set(single_cell_failures)),
            # Key plots (what a notification carries) are the whole chamber's.
            "key_plots": key_plots if analysis_scope == WHOLE_CHAMBER else [],
            "notify_params": [
                ["metrics", ", ".join(produced)],
                ["alpha", str(alpha)],
                ["channels", str(n_channels)],
            ],
            "notify_paths": [["Significance", out_dir]],
        },
    )


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def verify_growth_significance_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
) -> dict[str, Any]:
    """Every scope run() analysed has its significance tree ([INV-11]: the same
    ``scopes_available`` loop, the same per-scope directory and filenames).

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Check what a `test=True` run writes (under
            `Growth_rates_analysis/Verifications/<scope>/significance/`) instead of the
            full run's outputs; the scope is `run()`'s own ([INV-11]).
    """
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}
    source_dir = Path(src_str)
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    # [INV-11] what run() refuses.
    if refusal := pooled_table_refusal(analysis_dir, source_dir):
        return {"ok": False, "error": refusal}
    found: list[str] = []
    missing: list[str] = []
    stale: list[str] = []
    expected: list[str] = []
    for scope in scopes_available(analysis_dir):
        result = _verify_scope(config, source_dir, scope, test=test)
        found += result["found"]
        missing += result["missing"]
        stale += [f"{scope}: {s}" for s in result.get("stale") or []]
        if scope == WHOLE_CHAMBER:
            expected = result["metrics"]
    if not test:
        stale += _violin_changes(config, source_dir, recorded=True)
    out: dict[str, Any] = {
        "ok": not missing and not stale,
        "found": found,
        "missing": missing,
        "metrics": expected,
    }
    if stale:
        out["stale"] = stale
    return out


def _record_contradiction(
    record_path: Path,
    growth_csv: Path,
    selection: PositionSelection,
    *,
    table: bool,
) -> str | None:
    """Why the run record says the tree is not from this selection and, with
    ``table``, this growth table, else None; an absent or unreadable record says
    nothing."""
    if not record_path.is_file():
        return None
    try:
        rec = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if table and not inputs_fingerprint_matches(
        str(rec.get("inputs_fingerprint") or ""), [growth_csv]
    ):
        return f"{record_path.name}: written from a different {growth_csv.name}"
    moved = selection.moved_from(rec)
    return f"{record_path.name}: {moved}" if moved else None


def _split_contradictions(
    config: Mapping[str, Any],
    source_dir: Path,
    analysis_scope: str,
    *,
    test: bool,
    emptied: Collection[str] = (),
) -> tuple[list[str], bool]:
    """Why each split's own record is not the one run() would write now, and
    whether every split with files holds a record (one that does not is left to
    the run's record of the whole table). A split of *emptied*, which the run
    found no row to test in, holds none: it is asked whether it has any now."""
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    out_dir = _sig_dir(analysis_dir, analysis_scope, test=test)
    growth_csv = growth_data_csv(analysis_dir, analysis_scope)
    splits: list[str | None] = list(
        _resolve_split_labels(
            analysis_dir, analysis_scope, table_position_selection(config, growth_csv)
        )
    ) or [None]
    written = [
        sp
        for sp in splits
        if sp not in emptied and split_output_dir(out_dir, sp).is_dir()
    ]
    recorded = [
        sp
        for sp in written
        if read_job_manifest(split_output_dir(out_dir, sp)) is not None
    ]
    if not recorded and not emptied:
        return [], False
    try:
        inputs = _scope_inputs(
            config, source_dir, analysis_scope, test=test, quiet=True
        )
    except (_ScopeRefused, DeclaredExclusionError) as exc:  # run() refuses it too
        return [str(exc)], True
    reasons = [
        f"{split_log_phrase(sp, capital=True)}: {decision.reason}"
        for sp in recorded
        if not (
            decision := _current(_split_job(config, inputs, sp, test=test))
        ).complete
    ]
    reasons += [
        f"{split_log_phrase(sp, capital=True)}: the last run found no row to test in "
        "it, and it has some now"
        for sp in splits
        if sp in emptied and inputs.rows[sp]
    ]
    return reasons, bool(recorded) and len(recorded) == len(written)


def _verify_scope(
    config: Mapping[str, Any],
    source_dir: Path,
    analysis_scope: str,
    *,
    test: bool,
) -> dict[str, Any]:
    """One scope's significance tree."""
    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    out_dir = _sig_dir(analysis_dir, analysis_scope, test=test)
    scope_suffix = scope_file_suffix(analysis_scope)

    if not out_dir.is_dir():
        return {"ok": False, "missing": [str(out_dir)], "found": [], "metrics": []}

    # The records run() wrote: a tree from another table or another
    # positions.selected is not this config's, and each split's own
    # says whether IT is current, from the builder run() decides by.
    # The table as a whole is asked only for a split without one, whose files are
    # from before it. A tree with no record at all is read as before.
    growth_csv = growth_data_csv(analysis_dir, analysis_scope)
    selection = table_position_selection(config, growth_csv)
    # The splits the last run found no row to test in, and cleared: nothing of the
    # stage's is expected there.
    emptied = {
        str(sp)
        for sp in (read_job_manifest(out_dir, RUN_RECORD_NAME) or {}).get(_EMPTIED)
        or ()
    }
    split_stale, every_split = _split_contradictions(
        config, source_dir, analysis_scope, test=test, emptied=emptied
    )
    whole = _record_contradiction(
        out_dir / RUN_RECORD_NAME, growth_csv, selection, table=not every_split
    )
    stale = [*([whole] if whole else []), *split_stale]
    if stale:
        return {"ok": False, "stale": stale, "found": [], "missing": [], "metrics": []}

    sig_cfg = _section(config, "growth_significance")
    metrics = _resolve_metrics(sig_cfg.get("metric"))

    # [INV-11] Mirror run()'s actual scope: run() skips a metric whose column is
    # absent from growth_data.csv, so only require outputs for metrics whose
    # column is present. Read the CSV header to learn which those are.
    present_cols: set[str] = set()
    if growth_csv.exists():
        try:
            present_cols = set(pd.read_csv(growth_csv, nrows=0).columns)
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.debug("Could not read growth_data.csv header: %s", exc)
    expected_metrics = [
        m for m in metrics if not present_cols or m in present_cols
    ] or metrics

    found: list[str] = []
    missing: list[str] = []

    # [INV-11] run() writes one subfolder per split (flat when unsplit), so check
    # the scopes that actually exist rather than re-deriving the split list — a
    # split with no rows for a metric is skipped by run() and must not be
    # reported missing here.
    # Through the shared resolver: the scope's growth_data.csv names its splits
    # in a column (a split-only pre-scope tree is refused by run()).
    split_labels = _resolve_split_labels(analysis_dir, analysis_scope, selection)
    # Through the doors run() writes by: the table's label joined as it stands
    # missed a split whose label is not its own token, and its files went
    # unchecked.
    scope_dirs = [
        (split_output_dir(out_dir, sp), split_file_suffix(sp))
        for sp in split_labels
        if sp not in emptied and split_output_dir(out_dir, sp).is_dir()
    ] or [(out_dir, "")]

    for scope, split_suffix in scope_dirs:
        # [INV-11] mirror the FILENAME too: inside a split subfolder run() writes
        # `<name>_<split>.ext`.
        v_suffix = scope_suffix + split_suffix
        for metric in expected_metrics:
            summary = (
                scope
                / f"{name_with_metric('significance_summary', metric)}{v_suffix}.csv"
            )
            key = str(summary.relative_to(source_dir))
            if summary.exists() and summary.stat().st_size > 0:
                found.append(key)
            else:
                missing.append(key)

            # At least one per-metric plot.
            plots = list(scope.glob(f"*{metric_token(metric)}*.png"))
            if plots:
                found.extend(str(p.relative_to(source_dir)) for p in plots)
            else:
                # Name what is actually required — ANY plot for this metric.
                # The check above is axis-agnostic; only this message named a
                # `_vs_cm` file, so on a categorical axis it reported a filename
                # that was never expected and sent the reader looking for it.
                missing.append(
                    f"{scope.relative_to(source_dir)}/*{metric_token(metric)}*.png"
                )

    return {
        "ok": not missing,
        "found": found,
        "missing": missing,
        "metrics": expected_metrics,
    }
