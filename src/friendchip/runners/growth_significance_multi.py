"""
Multi-replicate growth significance analysis.

Reads unified_growth_data.csv (output of ``friendchip aggregate``).
Each biological replicate is one ACQUISITION — the ``date``, plus the
``microscope`` where the aggregate records one.

Writes to <out_dir>/ per scope and split (default:
<base-dir>/<scope>/growth_significance_multi/<split>/; the CLI's --output-dir
replaces <base-dir>). A table with no ``scope`` column is one scope: the one its
directory names (an experiment's ``<analysis>/<scope>/growth_data.csv``), else the
whole chamber. ``<tok>`` is the metric token (``positive_only`` /
``all_windows``), ``<metric>`` the raw column name:
  raw_summary_<tok>.csv                — descriptive stats per cell type × replicate × level
  raw_one_way_anova_<tok>.csv          — one-way ANOVA per cell type (level factor)
  raw_tukey_<ch>_<tok>.csv             — Tukey HSD per cell type
  raw_dunnett_<ch>_<tok>.csv           — Dunnett: each dose against level 0 (raw view,
                                         numeric dose with a zero only)
  raw_two_way_anova_<ch>_<tok>.csv     — block ANOVA (level + biological_replicate)
  raw_effect_sizes_<tok>.csv           — η² and partial η² per factor/cell type
  raw_effect_sizes_<tok>.png           — partial-η² bar chart
  raw_vs_<axis>_<ch>_<tok>.png         — box+strip plot with CLD letters
                                         (`<axis>` = the bound factor's slug,
                                          `cm` on a Cm axis — see `axis_slug`)
  <metric>_raw_cell_type_means.csv     — per-level means and std, per cell type
  <metric>_raw_replicate_means.csv     — per-level means by biological replicate
  <metric>_raw_growth_rates.png        — replicate overlay + mean line (dose axis only)
  (``<ch>`` is the cell type's file token; every name ends ``_<scope>[_<split>]``)
  (the same set with ``norm`` for values normalised to each acquisition's own
  level 0 — dose axis only)

``metric`` defaults to ``"both"``: both the positive-only (``growth_rate``) and
signed (``growth_rate_all_windows``) trajectories are run side-by-side into one
output dir — the files are metric-tokened so they coexist (mirrors
``growth_significance``). A specific column restricts to that single trajectory.

**Replication granularity (the between-experiment contract).** This is the
cross-experiment *inferential* runner: the valid biological replicate is one
**acquisition**, while the chambers (positions) within it are media-coupled
*technical* replicates (shared Cm aliquot, shared diffusible metabolites).
Chamber rows are therefore collapsed to **one value per (cell type,
replicate, level)** (``_collapse_to_replicates``) before any test, so the
two-way ANOVA's residual is the Cm×replicate interaction (a randomized-block
design over replicates) — the correct between-experiment error term, not chamber
pseudoreplicates.

An acquisition is ``date`` alone until the aggregate carries a ``microscope``,
and ``date_microscope`` once it does. The same pair imaged on the same day on
two instruments is **two replicates, not one** (user, 2026-09-12): they are no
different from replicates on separate days. It used to be the bare date, on the
premise that a date is imaged on one instrument — false since cross-microscope
studies, and false on this corpus, where three (pair, date) keys were imaged on
both. The consequence was in the normalisation, which divided both instruments
by a MIXTURE of their two drug-free baselines, so neither one's own zero came
out at 1.0. Within-experiment/descriptive significance lives in the
separate ``growth_significance`` runner.

Not a pipeline stage — called from cli/main.py:run_growth_significance_multi_command()
with its own result handling rather than through the stage registry.

Builds on the ideas of the Image Analysis Applet (A. Vaidyanathan): a two-way ANOVA
of growth rate across the grouping level and the biological replicate, the level-0
normalisation, the per-channel level comparison and the level-means overlay. Written
for FriendChip from a behaviour specification; see THIRD_PARTY_NOTICES.
"""
from __future__ import annotations

import contextlib
import logging
import math
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, cast

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
import statsmodels.api as sm
import statsmodels.formula.api as smf
from scipy.stats import f_oneway
from scipy.stats import t as student_t
from statsmodels.stats.multicomp import pairwise_tukeyhsd

from friendchip.io.scopes import (
    SCOPE_COLUMN,
    WHOLE_CHAMBER,
    frames_by_scope,
    growth_data_csv,
    is_interface_scope,
    is_scope,
    scope_file_suffix,
    table_home,
    table_scope,
)
from friendchip.io.splits import (
    refuse_pooled_splits,
    require_within,
    sanitize_split_label,
    split_file_suffix,
    split_output_dir,
)
from friendchip.runners._helpers import (
    AXIS_FACTOR_COLUMN,
    CELL_NUMBER_METRIC,
    CELL_TYPE_COLOUR_COLUMN,
    CELL_TYPE_COLUMN,
    LEGACY_LEVEL_COLUMNS,
    LEVEL_COLUMN,
    MIN_CELLS_PER_FRAME,
    PLOT_DPI,
    SENSITIVITY_MIN_CELLS,
    GroupAxis,
    ProgressCallback,
    ScopedTableInAnalysisRoot,
    UnscopedTableInAnalysisRoot,
    _apply_plot_style,
    _clear_stale_outputs,
    _emit,
    _is_fluor_channel,
    _save_figure_atomic,
    active_exclusions,
    active_footnote,
    axis_label,
    axis_slug,
    axis_title_suffix,
    axis_vs_phrase,
    cell_type_of,
    cell_type_token,
    channel_color_map,
    channel_colour,
    channel_display_order,
    declared_positions,
    drop_sparse_channels,
    drop_untrustworthy_acquisitions,
    dunnett_against_level_zero,
    find_level_column,
    has_cell_identity,
    has_positive_baseline,
    left_out_items,
    level_group_label,
    levels_are_dose,
    metric_label,
    metric_owner,
    metric_token,
    name_with_metric,
    note_coupling_by_split,
    note_sparse_by_split,
    read_csv_keeping_text,
    resolve_growth_metrics,
    resolve_pooled_axis,
    save_csv_atomic,
    scoped_analysis_root,
    sensitivity_gate,
    study_replicate_gate,
    study_type_colours,
    unscoped_analysis_root,
)
from friendchip.runners.growth_significance import plot_levels_box_strip

logger = logging.getLogger("friendchip.growth_significance_multi")


def _with_cell_type(frame: pd.DataFrame) -> pd.DataFrame:
    """*frame* with `CELL_TYPE_COLUMN`, derived (`cell_type_of`) if absent."""
    if CELL_TYPE_COLUMN in frame.columns:
        return frame
    out = frame.copy()
    out[CELL_TYPE_COLUMN] = cell_type_of(out)
    return out


def _cell_type_colours(frame: pd.DataFrame, expt_config: str | None) -> dict[str, str]:
    """Cell type -> colour: the identity record's (`CELL_TYPE_COLOUR_COLUMN`,
    from ``identity_colour``) where the rows carry one, else the preset's colour
    for the type's channel. A type nothing colours is left to matplotlib.
    Several members' records are reconciled by `study_type_colours`.

    A type the record does not bind (``identity_label`` blank on every row: the
    ``<channel> (role not declared)`` type) on a fluorescence channel takes its
    fluorophore's colour, never the preset's: under a preset naming the roles
    an unbound GFP type was drawn in the prototroph's colour, which
    `growth_model` and `unified_explore.py` no longer do either."""
    by_channel = channel_color_map(expt_config)
    given: dict[str, list[str]] = {}
    channel_of: dict[str, str] = {}
    unbound: set[str] = set()
    for cell_type, rows in frame.groupby(CELL_TYPE_COLUMN):
        if "identity_label" in rows.columns and not (
            rows["identity_label"].fillna("").astype(str).str.strip().ne("").any()
        ):
            unbound.add(str(cell_type))
        given[str(cell_type)] = (
            [c for c in rows[CELL_TYPE_COLOUR_COLUMN].fillna("").astype(str) if c.strip()]
            if CELL_TYPE_COLOUR_COLUMN in rows.columns else []
        )
        channel_of[str(cell_type)] = (
            str(rows["channel"].iloc[0]) if "channel" in rows.columns else str(cell_type)
        )
    out = study_type_colours(given)
    for cell_type, channel in channel_of.items():
        if cell_type in out:
            continue
        colour = (
            channel_colour(None, channel)
            if cell_type in unbound and _is_fluor_channel(channel)
            else by_channel.get(channel)
        )
        if colour:
            out[cell_type] = colour
    return out


def _cell_type_order(cell_types: Any) -> list[str]:
    """Cell types in legend order: prototroph, then auxotrophs by number."""
    names = [str(c) for c in cell_types]
    return channel_display_order(names, labels={n: n for n in names})


OUTPUT_DIR_NAME = "growth_significance_multi"

# The DECLARATION of what this runner writes, canonical spelling, cleared once per
# output directory before the first write. Keep it PRECISE; `_stale_patterns`
# widens the axis slug and split suffix at the point of use.
_OUTPUT_GLOBS: tuple[str, ...] = (
    # `{analysis_label}` is raw/norm and the metric token trails the descriptor.
    "raw_summary_*.csv",
    "raw_one_way_anova_*.csv",  # audit-exempt: needs >= 2 levels
    "raw_two_way_anova_*.csv",  # audit-exempt: needs >= 2 dates
    "raw_tukey_*.csv",  # audit-exempt: needs >= 2 levels
    "raw_dunnett_*.csv",  # audit-exempt: needs a numeric dose with a zero
    "raw_effect_sizes_*.csv",  # audit-exempt: needs >= 2 levels
    "raw_effect_sizes_*.png",  # audit-exempt: needs >= 2 levels
    # audit-exempt: the whole `norm` family is dose-gated — normalising divides by
    # the level-0 mean, so a categorical axis skips it with a stated reason.
    "norm_summary_*.csv",
    "norm_one_way_anova_*.csv",
    "norm_two_way_anova_*.csv",
    "norm_tukey_*.csv",
    "norm_effect_sizes_*.csv",
    "norm_effect_sizes_*.png",
    # The axis token is the BOUND factor's slug, which a static declaration cannot
    # spell; `_stale_patterns` widens `vs_cm` to `vs_*` at the point of use and the
    # writer builds the real name with `axis_slug(axis)`.
    "raw_vs_cm_*.png",  # back-compat: [pre-2026-08-18 spelling] clear pattern; audit-exempt
    "norm_vs_cm_*.png",  # back-compat: clear pattern; audit-exempt
    # The mean-growth plot family, whose prefix is metric-FIRST (`{metric}_raw`).
    "growth_rate*_raw_cell_type_means*.csv",  # audit-exempt: metric-first prefix
    # back-compat: the per-group tables were channel-named before statistics grouped
    # by cell type (2026-10-25)
    "growth_rate*_raw_channel_means*.csv",  # audit-exempt: superseded name, cleared only
    "growth_rate*_raw_replicate_means*.csv",  # audit-exempt: needs >= 2 dates
    "growth_rate*_raw_growth_rates*.png",  # audit-exempt: dose-gated overlay
    "growth_rate*_norm_cell_type_means*.csv",  # audit-exempt: dose-gated
    "growth_rate*_norm_channel_means*.csv",  # back-compat: superseded name (2026-10-25); audit-exempt
    "growth_rate*_norm_replicate_means*.csv",  # audit-exempt: dose-gated
    "growth_rate*_norm_growth_rates*.png",  # audit-exempt: dose-gated
)
UNIFIED_CSV_NAME = "unified_growth_data.csv"


def _owned_by_another_metric(
    ours: Iterable[str], metrics: Iterable[str]
) -> Callable[[Path], bool]:
    """The ``keep`` guard of every clear here: True for a file another metric
    owns, by whole-token ownership. Out of scope is unknown, not
    stale; a file with no known metric tag is ours only when one of
    ``ours``' own spellings names it."""
    ids = set(ours)
    known = list(metrics)
    tokens = {t for t in (metric_token(m) for m in ids) if t} | ids

    def keep(path: Path) -> bool:
        owner = metric_owner(path.name, known)
        if owner is None:
            return not any(t in path.name for t in tokens)
        return owner not in ids

    return keep


def _clear_metric_outputs(
    out_dir: Path, metrics: Iterable[str], *, drawn: Iterable[str | None] | None = None
) -> list[Path]:
    """Remove ``metrics``' declared outputs (``_OUTPUT_GLOBS``) from ``out_dir``
    and, unless ``drawn`` is None, from every split slot under it that this run
    does not write; return what went.

    ``drawn=None`` clears ``out_dir`` itself only (one split's directory). With
    ``drawn`` the slots are the root (``None``) and each subdirectory, named by
    the split token: a whole-table verdict passes ``()``, a run on fewer splits
    passes the ones it writes (each clears its own). Another metric's files stay
    (`_owned_by_another_metric`); a subdirectory left empty is removed.
    """
    root = Path(out_dir)
    if not root.is_dir():
        return []
    metrics = list(metrics)
    if drawn is None:
        slots = [root]
    else:
        keep = {sanitize_split_label(t) if t else None for t in drawn}
        slots = [] if None in keep else [root]
        slots += sorted(
            d for d in root.iterdir()
            if d.is_dir() and not d.is_symlink() and d.name not in keep
        )
    before = {p for d in slots for p in d.iterdir() if p.is_file()}
    for folder in slots:
        require_within(folder, root)
        _clear_stale_outputs(
            folder, _OUTPUT_GLOBS, keep=_owned_by_another_metric(metrics, metrics)
        )
        if folder != root:
            with contextlib.suppress(OSError):
                folder.rmdir()  # only when nothing else is left in it
    return sorted(p for p in before if not p.exists())


def _report_cleared(
    removed: list[Path], reason: str, progress_callback: ProgressCallback | None
) -> None:
    """Say which earlier outputs a run removed and why."""
    if not removed:
        return
    logger.info("Removed %d earlier growth_significance_multi output(s) (%s): %s",
                len(removed), reason, ", ".join(str(p) for p in removed))
    _emit(progress_callback,
          f"  Removed {len(removed)} earlier output(s) ({reason})")


def _removed_note(removed: list[Path]) -> str:
    """The sentence a refusal ends with when it removed earlier results."""
    if not removed:
        return ""
    return (f" The {len(removed)} earlier result file(s) for these metrics here "
            "were removed: they no longer describe the data.")


# ---------------------------------------------------------------------------
# Data preparation
# ---------------------------------------------------------------------------

# `resolve_axis` / `axis_is_dose` moved to `_helpers/factors.py` as
# `resolve_pooled_axis` / `levels_are_dose` when growth_model became the SECOND
# runner to need them: a utility two runners share lives in _helpers. The
# two names below keep this module's call sites and its tests unchanged.
resolve_axis = resolve_pooled_axis


def acquisition_identity(df: pd.DataFrame) -> pd.Series:
    """The ACQUISITION each row came from: ``date``, plus ``microscope`` where one
    is recorded.

    The ONE door for replicate identity in this module. ``_prepare_df`` writes it
    into ``biological_replicate`` — which ``_collapse_to_replicates``,
    ``normalise_to_level_zero``, the ANOVA block term and ``n_replicates`` all read
    — and ``run_from_paths`` validates split schemes with it.

    It was re-derived there as a bare ``groupby("date")``, so two instruments
    imaged on ONE day collapsed into a single scheme entry and the mismatch guard
    could never fire: a study where instrument A ran rich+poor and instrument B
    ran poor alone passed validation, and the run then compared ``rich`` with one
    acquisition against ``poor`` with two — exactly the mismatched-scheme
    comparison the guard exists to refuse.

    Args:
        df: A study growth table; `date` (and `microscope` when present) are read, a
            frame without `date` gives `"unknown"` for every row.
    """
    date = (
        df["date"].astype(str)
        if "date" in df.columns
        else pd.Series(["unknown"] * len(df), index=df.index, dtype=object)
    )
    if "microscope" not in df.columns:
        # No instrument recorded (a plain --base-dir aggregate): the date is the
        # best identity available and behaviour is unchanged.
        return date
    scope = df["microscope"].fillna("").astype(str).str.strip()
    return date.where(scope == "", date + "_" + scope)


def _prepare_df(
    df: pd.DataFrame,
    metric: str,
    axis: GroupAxis | None = None,
    level_col: str | None = None,
) -> pd.DataFrame:
    """The aggregated rows ready for one metric's tests, with the analysis columns.

    Adds (or overwrites in place) ``date`` as text (``"unknown"`` when absent),
    ``level``, ``level_label`` (``level_group_label``), ``biological_replicate``
    (``acquisition_identity``) and ``metric_value``; rows whose metric is missing
    or not a number are left out with one warning. ``axis`` is accepted for the
    caller's convenience and changes nothing: the level column is ``level_col``,
    or ``find_level_column(df)`` asked without an axis hint.

    The level column is parsed with ``pd.to_numeric``: all rows numeric → the
    parsed numbers; none numeric → a categorical axis, kept as given. A blank
    level, or a column only partly numeric (a dose axis with stray text), is a
    metadata error and raises ``ValueError`` — the blank check first. Returns an
    empty, column-less frame when there is nothing to prepare (no rows, no metric
    column, no level column). The input is never modified.

    Builds on the ideas of the Image Analysis Applet (A. Vaidyanathan); rewritten
    from a behaviour spec.
    """
    column = level_col if level_col is not None else find_level_column(df)
    if (
        len(df) == 0
        or metric not in df.columns
        or not column
        or column not in df.columns
    ):
        return pd.DataFrame()

    out = df.copy()
    if "date" in out.columns:
        out["date"] = out["date"].astype(str)
    else:
        out["date"] = pd.Series("unknown", index=out.index).astype(str)

    given = out[column]
    as_number = pd.to_numeric(given, errors="coerce")
    unset = given.isna() | (given.astype(str).str.strip() == "")
    n_unset = int(unset.sum())
    if n_unset:
        raise ValueError(
            f"The grouping level column {column!r} is empty on {n_unset} row(s) "
            "of the aggregated data. Every row has to say which level it belongs "
            "to: fill in or remove those rows in the aggregated CSV, then run "
            "again."
        )
    unparsed = as_number.isna()
    n_unparsed = int(unparsed.sum())
    if 0 < n_unparsed < len(out):
        examples = sorted({str(v) for v in given[unparsed]})[:5]
        raise ValueError(
            f"Mixed grouping levels in column {column!r}: {n_unparsed} of "
            f"{len(out)} rows do not read as numbers ({', '.join(examples)}). "
            "A dose axis with stray text in it is contaminated, not categorical; "
            "correct those entries in the aggregated CSV."
        )
    out[LEVEL_COLUMN] = as_number if n_unparsed == 0 else given
    out["level_label"] = out[LEVEL_COLUMN].map(level_group_label)
    out["biological_replicate"] = acquisition_identity(out)

    # What a study pools by: the cell type, not the channel.
    out[CELL_TYPE_COLUMN] = cell_type_of(out)
    out[CELL_TYPE_COLOUR_COLUMN] = (
        out["identity_colour"].fillna("").astype(str)
        if "identity_colour" in out.columns else ""
    )

    out["metric_value"] = pd.to_numeric(out[metric], errors="coerce")
    absent = out["metric_value"].isna()
    n_absent = int(absent.sum())
    if n_absent:
        logger.warning(
            "%d row(s) carry no usable %s value (missing, or not a number) and "
            "are left out of the significance tests",
            n_absent,
            metric,
        )
        out = out.loc[~absent]
    return out


def _collapse_to_replicates(prepared: pd.DataFrame) -> pd.DataFrame:
    """Collapse chamber (position) rows → one value per (cell type, date, Cm).

    ``growth_significance_multi`` is the cross-experiment inferential runner: its
    valid biological replicate is the experiment/``date``, while the chambers
    within one (date, Cm) are media-coupled *technical* replicates.
    Feeding per-chamber rows into the two-way ANOVA builds the error term from
    those pseudoreplicates → anticonservative, confounded p-values. Averaging
    chambers to one value per (cell type, date, Cm) makes the replication unit the
    date, so the residual is the Cm×date interaction (correct between-experiment
    error term).

    ponytail: mean of chamber-means, equal per-chamber weight — the conventional
    technical→biological replicate collapse; cell-count weighting is the upgrade
    if chamber sizes ever diverge materially.
    """
    if prepared.empty:
        return prepared
    # The group is the CELL TYPE (user 2026-10-25), so a swapped
    # member's mCherry prototroph is a replicate of the prototroph; the channel
    # is gone after this, and the type's colour rides along.
    prepared = _with_cell_type(prepared)
    # `biological_replicate` is the ACQUISITION (date + instrument where one is
    # recorded — see `_prepare_df`), so `date` and `microscope` are both nested
    # inside it and add no group here. They are kept as columns so the collapsed
    # table still says which date and which instrument each replicate came from.
    #
    # The previous comment claimed the nesting ran the other way — that a date is
    # imaged on one instrument, so microscope was nested in date. That was the
    # premise behind the pooled baseline in the level-0 normaliser, and it is
    # false on this corpus.
    keys = [CELL_TYPE_COLUMN, "biological_replicate", "date",
            "level", "level_label"]
    if "microscope" in prepared.columns:
        prepared = prepared.copy()
        prepared["microscope"] = prepared["microscope"].fillna("").astype(str)
        keys.append("microscope")
    grouped = prepared.groupby(keys, as_index=False)
    if CELL_TYPE_COLOUR_COLUMN not in prepared.columns:
        return grouped["metric_value"].mean()
    return grouped.agg(
        metric_value=("metric_value", "mean"),
        **{CELL_TYPE_COLOUR_COLUMN: (CELL_TYPE_COLOUR_COLUMN, "first")},
    )


def axis_is_dose(prepared: pd.DataFrame) -> bool:
    """Is this prepared frame's level an ordered numeric DOSE with a zero?

    Frame-shaped wrapper over ``levels_are_dose``; the predicate itself is
    shared, because growth_model gates its Greulich fit on the same question.

    Args:
        prepared: A prepared frame with the level column; an empty one, or one without
            it, is not a dose.
    """
    if prepared.empty or LEVEL_COLUMN not in prepared.columns:
        return False
    return levels_are_dose(prepared[LEVEL_COLUMN])


#: The foot caption of every `norm_vs_<axis>_*` figure.
_REFERENCE_FOOTNOTE = "Level 0 is the reference: tests compare the dosed levels."

#: Said on the face of a normalised figure whose numbers move at 40 cells per frame:
#: the figure is drawn at the stage's own threshold, the table's ``*_min_cells_40``
#: columns say what 40 gives.
_SENSITIVITY_FOOTNOTE = (
    "Counted at 40 cells per frame too: see the *_min_cells_40 columns of norm_summary."
)

#: The columns the 40-cell sensitivity adds to the normalised summary's per-level
#: ``ALL`` rows: COLUMNS, not rows, because the file holds one row per
#: level and its readers count every row of a level.
SENSITIVITY_COLUMNS: tuple[str, ...] = (
    "mean_min_cells_40", "n_min_cells_40", "ratio_test_n_min_cells_40",
    "ratio_test_t_min_cells_40", "ratio_test_p_min_cells_40",
    "ratio_test_p_holm_min_cells_40",
)

#: The ratio column `normalise_to_level_zero` adds. It is the response of the
#: normalised block ANOVA's formula, so it must stay a valid patsy identifier.
NORMALISED_COLUMN = "normalized_value"

#: Temporary per-row baseline column; dropped before the frame is returned.
_LEVEL_ZERO_MEAN = "__level_zero_mean"


def normalise_to_level_zero(
    frame: pd.DataFrame,
    value_column: str,
    refused: list[str] | None = None,
) -> pd.DataFrame:
    """Each row's value divided by its own acquisition's drug-free mean.

    The baseline of a (cell type, ``biological_replicate``) pair is the mean of its
    rows at level 0 (``numpy.isclose`` default tolerances); a baseline that is not strictly
    positive is no baseline (``has_positive_baseline``: a negative one reverses
    the order) and the pair's ``"<cell type> / <replicate>"`` is
    appended to ``refused`` when given. Every row is
    left-merged onto its pair's baseline, so the input's row order is kept and
    the index becomes 0..n-1. A row whose pair has no usable baseline, a row
    whose baseline is zero or negative, and a row whose value is NaN are dropped;
    only the first kind is counted in the warning. The ratio lands in
    ``NORMALISED_COLUMN``, after every input column. The input is not modified.

    Needs a numeric level: the caller gates on ``axis_is_dose``.

    Args:
        frame: Collapsed rows with the level column, `biological_replicate` and
            `value_column` (a cell type is derived when absent); not modified.
        value_column: The column divided by its baseline.
        refused: Appended to with each `"<cell type> / <replicate>"` without a usable
            baseline, when given.
    """
    derived = CELL_TYPE_COLUMN not in frame.columns
    frame = _with_cell_type(frame)
    keys = [CELL_TYPE_COLUMN, "biological_replicate"]
    at_zero = np.isclose(frame[LEVEL_COLUMN], 0.0)
    reference = (
        frame.loc[at_zero]
        .groupby(keys)[value_column]
        .mean()
        .rename(_LEVEL_ZERO_MEAN)
        .reset_index()
    )
    out = frame.merge(reference, on=keys, how="left")
    unreferenced = int(out[_LEVEL_ZERO_MEAN].isna().sum())
    if unreferenced:
        logger.warning(
            "%d row(s) lack a level-0 baseline for normalisation; dropping",
            unreferenced,
        )
    for _, row in reference[
        ~has_positive_baseline(reference[_LEVEL_ZERO_MEAN])
    ].iterrows():
        label = f"{row[CELL_TYPE_COLUMN]} / {row['biological_replicate']}"
        logger.warning(
            "%s: the level-0 baseline is %.4g, not strictly positive, so there is "
            "no ratio to normalise against; left out of the normalised view "
            "(the raw analysis is unaffected)", label, float(row[_LEVEL_ZERO_MEAN]),
        )
        if refused is not None:
            refused.append(label)
    divisor = out[_LEVEL_ZERO_MEAN]
    out[NORMALISED_COLUMN] = (out[value_column] / divisor).where(
        has_positive_baseline(divisor)
    )
    out = out.dropna(subset=[NORMALISED_COLUMN])
    return out.drop(columns=[_LEVEL_ZERO_MEAN, *([CELL_TYPE_COLUMN] if derived else [])])


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------


def two_way_block_anova(replicates: pd.DataFrame, value_col: str) -> pd.DataFrame:
    """Type-II ANOVA of a randomized-block design: level + replicate, additive.

    ``replicates`` holds one value per (acquisition, level) — the collapsed rows —
    in ``value_col``, with the factors in ``level_label`` and
    ``biological_replicate``. There is deliberately NO interaction term: with
    one value per cell of the design the level × replicate interaction IS the
    residual. Those two column names become the table's row labels
    (``C(level_label)``, ``C(biological_replicate)``, ``Residual``), which are
    written verbatim, so they are data format. Unguarded: a factor with a single
    level raises, and the caller gates and guards the call.

    Args:
        replicates: One value per (acquisition, level), with `level_label` and
            `biological_replicate`.
        value_col: The column analysed (the formula's response).
    """
    formula = f"{value_col} ~ C(level_label) + C(biological_replicate)"
    fit = smf.ols(formula, data=replicates).fit()
    return sm.stats.anova_lm(fit, typ=2)


def block_effect_sizes(table: pd.DataFrame) -> pd.DataFrame:
    """η² and partial η² for every term of a ``two_way_block_anova`` table.

    η² divides a term's sum of squares by the whole ``sum_sq`` column, Residual
    included; partial η² divides it by itself plus the Residual's. A ratio whose
    denominator is not positive is NaN. One row per non-Residual term, in table
    order, columns ``factor, sum_sq, df, F, p_value, eta_sq, partial_eta_sq``.
    A table with no ``sum_sq``, no Residual row or no other term gives an empty
    frame with no columns.

    Args:
        table: A `two_way_block_anova` table (`sum_sq`, `df`, `F`, `PR(>F)` by term).
    """
    if table.empty or "sum_sq" not in table.columns or "Residual" not in table.index:
        return pd.DataFrame()
    columns = set(table.columns)
    ss_all = float(table["sum_sq"].sum())
    ss_residual = float(table.loc["Residual", "sum_sq"])
    records: list[dict[str, Any]] = []
    for term, row in table.iterrows():
        if term == "Residual":
            continue
        ss = float(row["sum_sq"])
        own_and_residual = ss + ss_residual
        records.append(
            {
                "factor": term,
                "sum_sq": ss,
                "df": float(row["df"]) if "df" in columns else 0.0,
                "F": float(row["F"]) if "F" in columns else 0.0,
                "p_value": float(row["PR(>F)"])
                if "PR(>F)" in columns
                else float("nan"),
                "eta_sq": ss / ss_all if ss_all > 0 else float("nan"),
                "partial_eta_sq": (
                    ss / own_and_residual if own_and_residual > 0 else float("nan")
                ),
            }
        )
    return pd.DataFrame(records)


def _describe_values(values: np.ndarray) -> dict[str, Any]:
    """n, mean, sd, sem and the 95% t interval of one group's (NaN-free) values.

    ``numpy.std(ddof=1)`` on purpose — pandas' ``std`` can differ in the last bit,
    and the summary table has always carried numpy's. One value has no spread:
    sd and sem are 0 and the interval collapses onto the mean.
    """
    n = int(values.size)
    centre = float(np.mean(values))
    if n < 2:
        return {
            "n": n,
            "mean": centre,
            "sd": 0.0,
            "sem": 0.0,
            "ci95_low": centre,
            "ci95_high": centre,
        }
    sd = float(np.std(values, ddof=1))
    sem = sd / math.sqrt(n)
    reach = float(student_t.ppf(0.975, n - 1)) * sem
    return {
        "n": n,
        "mean": centre,
        "sd": sd,
        "sem": sem,
        "ci95_low": centre - reach,
        "ci95_high": centre + reach,
    }


def _written_level(value: Any) -> Any:
    """A group's level as the summary writes it: numeric when it converts, else
    the level verbatim (a categorical level, such as a medium name, stays text)."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


def replicate_level_summary(
    rows: pd.DataFrame, value_column: str, metric: str
) -> list[dict[str, Any]]:
    """Descriptive statistics of one cell type's rows per (replicate, level), then
    per level over every replicate (``biological_replicate`` = ``"ALL"``).

    Groups follow pandas' sorted groupby order (level labels compare as text);
    a group with no non-NaN value is skipped. Each record carries
    ``biological_replicate, level, level_label, n, mean, sd, sem, ci95_low,
    ci95_high, metric`` in that order. Nothing is written.

    Args:
        rows: One cell type's rows with `biological_replicate`, `level` and
            `level_label`.
        value_column: The column summarised.
        metric: The metric name written on every record.
    """
    out: list[dict[str, Any]] = []

    def _record(replicate: Any, label: Any, group: pd.DataFrame) -> None:
        values = group[value_column].dropna().to_numpy(dtype=float)
        if values.size == 0:
            return
        out.append(
            {
                "biological_replicate": replicate,
                "level": _written_level(group[LEVEL_COLUMN].iloc[0]),
                "level_label": label,
                **_describe_values(values),
                "metric": metric,
            }
        )

    for key, group in rows.groupby(["biological_replicate", "level_label"]):
        replicate, label = cast(tuple[Any, Any], key)  # a two-key groupby's key
        _record(replicate, label, group)
    for label, group in rows.groupby("level_label"):
        _record("ALL", label, group)
    return out


# ---------------------------------------------------------------------------
# Plots
# ---------------------------------------------------------------------------


def write_level_means(
    frame: pd.DataFrame,
    value_column: str,
    out_dir: Path,
    file_stem: str,
    expt_config: str | None,
    y_axis_text: str,
    title: str,
    axis: GroupAxis | None = None,
    *,
    name_suffix: str = "",
) -> list[str]:
    """Write the per-level and per-replicate mean tables, then (dose axis only)
    the replicate-overlay figure. Returns the written file names.

    ``<stem>_cell_type_means.csv`` holds pandas' mean and std per (cell type,
    level) and is written BEFORE the figure's NaN-to-0 fill, so a one-row cell
    keeps an empty ``std_value``. ``<stem>_replicate_means.csv`` holds the mean
    per (cell type, replicate, level). The group is the cell type. ``<stem>_growth_rates.png`` draws each
    replicate as a faint dotted line under the per-level mean ± std; it needs a
    numeric dose with a zero and is skipped, with a stated reason, otherwise.

    Args:
        frame: One split's prepared rows (a cell type is derived when absent); empty
            writes nothing.
        value_column: The column averaged.
        out_dir: The directory the tables and figure are written to.
        file_stem: The stem every file name starts with (the metric and view, e.g.
            `<metric>_raw`).
        expt_config: The experiment type whose preset colours a cell type the rows
            carry no identity colour for (the identity record's colour wins); `None`
            gives the role-not-declared colours.
        y_axis_text: The figure's y-axis label.
        title: The figure's title.
        axis: The bound grouping factor, for the x label; `None` uses the default dose
            wording.
        name_suffix: Appended to every file stem (the scope and split suffixes).
    """
    if frame.empty:
        return []
    out_dir = Path(out_dir)
    written: list[str] = []
    frame = _with_cell_type(frame)
    colours = _cell_type_colours(frame, expt_config)

    per_level = frame.groupby([CELL_TYPE_COLUMN, "level"], as_index=False).agg(
        mean_value=(value_column, "mean"), std_value=(value_column, "std")
    )
    name = f"{file_stem}_cell_type_means{name_suffix}.csv"
    save_csv_atomic(out_dir / name, per_level, index=False)
    written.append(name)

    per_replicate = frame.groupby(
        [CELL_TYPE_COLUMN, "biological_replicate", "level"], as_index=False
    ).agg(mean_value=(value_column, "mean"))
    if not per_replicate.empty:
        name = f"{file_stem}_replicate_means{name_suffix}.csv"
        save_csv_atomic(out_dir / name, per_replicate, index=False)
        written.append(name)

    if not axis_is_dose(frame):
        logger.info(
            "Grouping axis is not a numeric dose with a zero — skipping %s's "
            "replicate-overlay figure (the mean tables are written).",
            file_stem,
        )
        return written

    level_rows = per_level.sort_values([CELL_TYPE_COLUMN, "level"]).copy()
    level_rows["std_value"] = level_rows["std_value"].fillna(0.0)
    replicate_rows = per_replicate.sort_values(
        [CELL_TYPE_COLUMN, "biological_replicate", "level"]
    )

    fig, ax = plt.subplots(figsize=(7, 5))
    for cell_type in _cell_type_order(level_rows[CELL_TYPE_COLUMN].unique()):
        colour = colours.get(cell_type)  # None -> matplotlib's next cycle colour
        for _replicate, trace in replicate_rows[
            replicate_rows[CELL_TYPE_COLUMN] == cell_type
        ].groupby("biological_replicate"):
            trace = trace.sort_values("level")
            ax.plot(
                pd.to_numeric(trace["level"], errors="coerce"),
                trace["mean_value"],
                linestyle=":",
                linewidth=1.0,
                color=colour,
                alpha=0.5,
            )
        own = level_rows[level_rows[CELL_TYPE_COLUMN] == cell_type]
        if not own.empty:
            ax.errorbar(
                pd.to_numeric(own["level"], errors="coerce"),
                own["mean_value"],
                yerr=own["std_value"],
                fmt="o-",
                capsize=3,
                linewidth=2.4,
                markersize=6,
                label=cell_type,
                color=colour,
                ecolor="black",
                elinewidth=1.2,
            )
    _apply_plot_style(ax, xlabel=axis_label(axis), ylabel=y_axis_text, title=title)
    ax.legend(fontsize=9)
    fig.tight_layout()
    name = f"{file_stem}_growth_rates{name_suffix}.png"
    _save_figure_atomic(fig, out_dir / name, dpi=PLOT_DPI, bbox_inches="tight")
    plt.close(fig)
    written.append(name)
    return written


def _plot_partial_eta_sq(rows: pd.DataFrame, path: Path, analysis: str) -> None:
    """Bar chart of partial η² per cell type, one bar per block-ANOVA term.

    Best-effort: a failure is logged and swallowed, and the caller records the
    file name regardless.
    """
    try:
        fig, ax = plt.subplots(figsize=(5.5, 4))
        bars = (
            rows.groupby([CELL_TYPE_COLUMN, "factor"])["partial_eta_sq"]
            .mean()
            .reset_index()
        )
        sns.barplot(
            data=bars,
            x=CELL_TYPE_COLUMN,
            order=_cell_type_order(bars[CELL_TYPE_COLUMN].unique()),
            y="partial_eta_sq",
            hue="factor",
            ax=ax,
            palette="deep",
        )
        ax.set_ylim(0, max(0.3, 1.2 * bars["partial_eta_sq"].max()))
        _apply_plot_style(
            ax,
            xlabel="Cell type",
            ylabel="Partial η²",
            title=f"Partial η² by cell type ({analysis})",
        )
        ax.legend(title="Factor", fontsize=9)
        fig.tight_layout()
        _save_figure_atomic(fig, path, dpi=PLOT_DPI, bbox_inches="tight")
        plt.close(fig)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Partial η² figure failed (%s): %s", analysis, exc)


# ---------------------------------------------------------------------------
# Core analysis loop
# ---------------------------------------------------------------------------


def _reference_mask(rows: pd.DataFrame) -> pd.Series:
    """Rows at the numeric level 0 - the reference of a normalised view."""
    level = pd.to_numeric(rows[LEVEL_COLUMN], errors="coerce")
    return pd.Series(np.isclose(level.to_numpy(dtype=float), 0.0), index=rows.index)


#: Columns :func:`reference_ratio_tests` adds to the normalised summary's rows
#: (the ``ALL`` row of each dosed level); every other row leaves them blank.
RATIO_TEST_COLUMNS: tuple[str, ...] = (
    "ratio_test", "ratio_test_n", "ratio_test_df", "ratio_test_t",
    "ratio_test_estimate", "ratio_test_p", "ratio_test_p_holm",
)


def reference_ratio_tests(
    rows: pd.DataFrame, value_column: str, *, cell_type: Any
) -> list[dict[str, Any]]:
    """Per dosed level, a one-sample test that the ratio to the acquisition's own
    level 0 differs from the reference.

    ``rows`` is one cell type's collapsed, normalised rows (one ratio per
    acquisition and level). Level 0 is the reference and is not tested. Per dose
    the replicate ratios go through a one-sample t test of ``ln(ratio)`` against 0
    (the geometric mean ratio against 1; ``ratio_test_estimate`` is that mean),
    ``df = n - 1``. When ANY dosed ratio of the cell type is not positive it
    cannot be logged, so the whole family is tested on the raw ratio against 1
    instead (``ratio_test_estimate`` is then the arithmetic mean) - one test per
    family, so the Holm correction ranks like with like. The p values of a cell
    type's tested doses are Holm-adjusted together (``ratio_test_p_holm``).
    A dose with fewer than 2 replicates, or ratios identical to each other,
    is not tested and says so in ``ratio_test``.

    Returns summary-shaped records (``biological_replicate`` = ``"ALL"``) that
    :func:`compare_levels_per_channel` appends, one per dosed level.

    Args:
        rows: One cell type's collapsed, normalised rows (one ratio per acquisition and
            level).
        value_column: The ratio column tested.
        cell_type: The cell type, written on every record.
    """
    from scipy.stats import ttest_1samp  # only the normalised view
    from statsmodels.stats.multitest import multipletests

    dosed = rows[~_reference_mask(rows)].dropna(subset=[value_column])
    if dosed.empty:
        return []
    use_log = bool((dosed[value_column] > 0).all())
    name = (
        "one-sample t test of ln(ratio) against 0"
        if use_log else
        "one-sample t test of the ratio against 1 (a non-positive ratio cannot "
        "be logged)"
    )
    records: list[dict[str, Any]] = []
    for label, group in dosed.groupby("level_label"):
        values = group[value_column].to_numpy(dtype=float)
        n = int(values.size)
        record: dict[str, Any] = {
            CELL_TYPE_COLUMN: cell_type,
            "biological_replicate": "ALL",
            "level": _written_level(group[LEVEL_COLUMN].iloc[0]),
            "level_label": label,
            "ratio_test": name,
            "ratio_test_n": n,
            "ratio_test_df": n - 1,
            "ratio_test_t": float("nan"),
            "ratio_test_estimate": float(
                np.exp(np.log(values).mean()) if use_log else values.mean()
            ),
            "ratio_test_p": float("nan"),
            "ratio_test_p_holm": float("nan"),
        }
        centred = np.log(values) if use_log else values - 1.0
        if n < 2:
            record["ratio_test"] = "not tested: fewer than 2 replicates"
        elif float(np.ptp(values)) == 0.0:
            record["ratio_test"] = "not tested: identical ratios"
        else:
            result = ttest_1samp(centred, 0.0)
            record["ratio_test_t"] = float(result.statistic)
            record["ratio_test_p"] = float(result.pvalue)
        records.append(record)
    tested = [i for i, r in enumerate(records) if r["ratio_test_p"] == r["ratio_test_p"]]
    if tested:
        adjusted = multipletests(
            [records[i]["ratio_test_p"] for i in tested], method="holm"
        )[1]
        for i, p_adj in zip(tested, adjusted, strict=True):
            records[i]["ratio_test_p_holm"] = float(p_adj)
    return records


def _add_sensitivity_columns(
    summary_rows: list[dict[str, Any]],
    cell_type: Any,
    ratio_at_stage: dict[Any, dict[str, Any]],
    sens_rows: pd.DataFrame | None,
    empty: pd.DataFrame,
    value_column: str,
    metric: str,
) -> bool:
    """Add :data:`SENSITIVITY_COLUMNS` to ``cell_type``'s ``ALL`` summary records and say whether any number moves at the stricter gate.

    ``sens_rows`` are the cell type's normalised rows at that gate (``None`` or
    empty: nothing survives it, so the columns are blank and n is 0).
    ``ratio_at_stage`` holds the stage's tested doses: a level absent from it is the
    reference and stays blank. The Holm family is the cell type's doses tested at
    the stricter gate, computed apart from the stage's own.
    """
    nan = float("nan")
    if sens_rows is not None:
        sens_rows = sens_rows.dropna(subset=[value_column])
    if sens_rows is None or sens_rows.empty:
        sens_rows = empty
    ratio = {
        r["level_label"]: r
        for r in reference_ratio_tests(sens_rows, value_column, cell_type=cell_type)
    }
    summary = {
        r["level_label"]: r
        for r in replicate_level_summary(sens_rows, value_column, metric)
        if r["biological_replicate"] == "ALL"
    }
    differs = False
    for record in summary_rows:
        if record[CELL_TYPE_COLUMN] != cell_type or record["biological_replicate"] != "ALL":
            continue
        label = record["level_label"]
        at40 = summary.get(label)
        test40 = ratio.get(label)
        tested_here = label in ratio_at_stage
        record["mean_min_cells_40"] = float(at40["mean"]) if at40 else nan
        record["n_min_cells_40"] = int(at40["n"]) if at40 else 0
        record["ratio_test_n_min_cells_40"] = (
            (int(test40["ratio_test_n"]) if test40 else 0) if tested_here else nan
        )
        for column in ("t", "p", "p_holm"):
            record[f"ratio_test_{column}_min_cells_40"] = (
                float(test40[f"ratio_test_{column}"]) if test40 else nan
            )
        mean40 = record["mean_min_cells_40"]
        # NaN (nothing at 40) compares unequal, which is a difference too.
        differs = differs or record["n_min_cells_40"] != record["n"] or (
            mean40 != record["mean"]
        )
    return differs


def _write_dunnett(
    tested: pd.DataFrame,
    value_column: str,
    alpha: float,
    out_dir: Path,
    name: str,
    *,
    label: str,
) -> str | None:
    """Dunnett's test of each dose against level 0, one cell type.

    The RAW view only, on the collapsed replicate values the Tukey table reads.
    The normalised view's level 0 is exactly 1 in every acquisition, a reference
    with no spread rather than a sample, and its per-dose ratio tests already
    compare each dose with it. Only on a numeric dose with a zero;
    any other skip is logged with its reason. Returns the name written, or None.
    """
    if not axis_is_dose(tested):
        logger.info("    %s: Dunnett skipped (not a numeric dose with a zero)", label)
        return None
    by_label = {
        str(lab): group for lab, group in tested.groupby("level_label")
    }
    samples = {lab: g[value_column].to_numpy(dtype=float) for lab, g in by_label.items()}
    levels = {lab: g[LEVEL_COLUMN].iloc[0] for lab, g in by_label.items()}
    try:
        table = dunnett_against_level_zero(samples, levels, alpha=alpha)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Dunnett failed for %s: %s", label, exc)
        return None
    if isinstance(table, str):
        logger.info("    %s: Dunnett skipped (%s)", label, table)
        return None
    save_csv_atomic(out_dir / name, table, index=False)
    return name


def compare_levels_per_channel(
    frame: pd.DataFrame,
    metric: str,
    alpha: float,
    out_dir: Path,
    expt_config: str | None,
    value_column: str,
    analysis: str,
    y_axis_text: str,
    axis: GroupAxis | None = None,
    *,
    name_suffix: str = "",
    reference_excluded: bool = False,
    sensitivity_frame: pd.DataFrame | None = None,
    gates: tuple[float, float] | None = None,
) -> list[str]:
    """Compare the levels of each cell type in ``frame`` (one split, one metric).

    ``reference_excluded`` is the NORMALISED view's setting: level 0
    is each acquisition's own baseline, so every ratio there is exactly 1.0 and
    the group has no variance. It stays in the summary, the means and the
    figures, but it is a REFERENCE, not a sample: the one-way ANOVA, Tukey HSD
    and the block ANOVA run on the dosed levels only (a single dosed level makes
    them impossible and they are skipped with the reason logged), and the
    summary gains a per-dose one-sample test of the ratio against the reference
    (:func:`reference_ratio_tests`). The raw view never sets it.

    ``sensitivity_frame`` (normalised view only, user 2026-11-05):
    the same rows with the replicate gate at ``SENSITIVITY_MIN_CELLS`` (the same
    door, so the partner coupling comes with it). The summary's per-level ``ALL``
    rows gain COLUMNS (:data:`SENSITIVITY_COLUMNS`): the normalised mean at that
    gate, its n and the per-dose ratio test there (t, p, Holm over the cell type's
    doses tested at 40, computed apart from the 20 column; ``gates`` = the stage's
    threshold and the sensitivity one, also written on every row). Blank, n 0,
    where nothing survives the stricter gate; blank on the reference level, which
    is not tested. No rows are added, and nothing else reads it: no chamber
    leaves any test, figure or other table because of it. The file has no
    baseline column (each acquisition's own is 1 by construction), so there is no
    ``baseline_level0_min_cells_40`` here.

    The group is the CELL TYPE (`CELL_TYPE_COLUMN`) and each file
    names it (`cell_type_token`: ``raw_tukey_Prototroph``). Per cell type, on
    its non-NaN rows: the replicate × level summary; with two or
    more levels a one-way ANOVA row, a Tukey HSD table and, on a numeric dose
    in the raw view, a Dunnett table against level 0; with two or more
    replicates as well, the two-way block ANOVA and its effect sizes; and always
    the box + strip figure. Then the summary, one-way and effect-size tables,
    each one file over every cell type, and the partial-η² figure. The
    statistics are best-effort, each in its own guard. ``analysis`` (``raw`` /
    ``norm``) leads every file name.

    Returns the written names in this order: per cell type (Tukey, Dunnett,
    two-way, box figure), then summary, one-way, effect sizes and the effect figure — the
    last is listed even if its best-effort drawing failed.

    Args:
        frame: One split's prepared rows for one metric (a cell type is derived when
            absent).
        metric: The metric the values are of; it tokens every file name.
        alpha: The significance level for Tukey and Dunnett.
        out_dir: The directory every table and figure is written to (created if needed).
        expt_config: The experiment type whose preset colours a cell type the rows
            carry no identity colour for (the identity record's colour wins); `None`
            gives the role-not-declared colours.
        value_column: The column compared (the raw value, or the ratio in the normalised
            view).
        analysis: `raw` or `norm`, which leads every file name.
        y_axis_text: The box figures' y-axis label.
        axis: The bound grouping factor, for labels and the `vs_<axis>` file names;
            `None` uses the default dose wording.
        name_suffix: Appended to every file stem (the scope and split suffixes).
        reference_excluded: `True` in the normalised view: level 0 is a reference, not a
            sample.
        sensitivity_frame: The same rows at the 40-cell gate (normalised view only).
            The sensitivity columns are added whenever `reference_excluded` and `gates`
            are set; `None` or an empty frame then writes them blank, n 0.
        gates: `(stage threshold, sensitivity threshold)` in cells per frame; `None`
            adds no sensitivity columns.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    frame = _with_cell_type(frame)
    colours = _cell_type_colours(frame, expt_config)
    written: list[str] = []
    summary_rows: list[dict[str, Any]] = []
    anova_rows: list[dict[str, Any]] = []
    term_rows: list[dict[str, Any]] = []

    groups = dict(tuple(frame.groupby(CELL_TYPE_COLUMN)))
    sens_on = reference_excluded and gates is not None
    sens_groups = (
        dict(tuple(_with_cell_type(sensitivity_frame).groupby(CELL_TYPE_COLUMN)))
        if sens_on and sensitivity_frame is not None and not sensitivity_frame.empty
        else {}
    )
    for channel in _cell_type_order(groups):
        sens_differs = False
        # `channel` names the CELL TYPE here: the group these statistics pool.
        rows = groups[channel].dropna(subset=[value_column])
        if rows.empty:
            continue
        token = cell_type_token(channel)
        n_replicates = rows["biological_replicate"].nunique()
        n_levels = rows["level_label"].nunique()
        _emit(
            None,
            f"    {channel}: {len(rows)} rows, {n_levels} "
            f"{axis_title_suffix(axis)} group(s), {n_replicates} replicates "
            f"[{analysis}]",
        )
        summary_rows.extend(
            {CELL_TYPE_COLUMN: channel, **record}
            for record in replicate_level_summary(rows, value_column, metric)
        )

        # The rows the level-comparison tests are run on: all of them, or - in
        # the normalised view - the dosed levels only.
        tested = rows
        if reference_excluded:
            tested = rows[~_reference_mask(rows)]
            by_level = {
                r["level_label"]: r
                for r in reference_ratio_tests(rows, value_column, cell_type=channel)
            }
            for record in summary_rows:
                if (
                    record[CELL_TYPE_COLUMN] == channel
                    and record["biological_replicate"] == "ALL"
                    and record["level_label"] in by_level
                ):
                    record.update(
                        {c: by_level[record["level_label"]][c] for c in RATIO_TEST_COLUMNS}
                    )
            if sens_on:
                sens_differs = _add_sensitivity_columns(
                    summary_rows, channel, by_level,
                    sens_groups.get(channel), rows.iloc[0:0], value_column, metric,
                )
            n_replicates = tested["biological_replicate"].nunique()
            n_levels = tested["level_label"].nunique()
            if n_levels < 2:
                logger.info(
                    "    %s [%s]: level comparisons skipped (the reference level "
                    "is not a sample, and %d dosed level(s) are left; the "
                    "per-dose ratio tests are in the summary)",
                    channel, analysis, n_levels,
                )

        samples = [
            group[value_column].dropna().to_numpy(dtype=float)
            for _label, group in tested.groupby("level_label")
        ]
        samples = [s for s in samples if s.size]
        comparisons: pd.DataFrame | None = None
        if len(samples) >= 2:
            try:
                result = f_oneway(*samples)
                n_all = sum(int(s.size) for s in samples)
                anova_rows.append(
                    {
                        CELL_TYPE_COLUMN: channel,
                        "metric": metric,
                        "analysis": analysis,
                        "F": float(result.statistic),
                        "p": float(result.pvalue),
                        "df_between": len(samples) - 1,
                        "df_resid": n_all - len(samples),
                        "k_groups": len(samples),
                        "n_total": n_all,
                        **(
                            {"reference_level_excluded": True}
                            if reference_excluded else {}
                        ),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - besteffort
                logger.warning(
                    "One-way ANOVA failed for %s [%s]: %s", channel, analysis, exc
                )
            try:
                tukey = pairwise_tukeyhsd(
                    endog=tested[value_column].to_numpy(),
                    groups=tested["level_label"].to_numpy(),
                    alpha=alpha,
                ).summary()
                comparisons = pd.DataFrame(data=tukey.data[1:], columns=tukey.data[0])
                name = name_with_metric(f"{analysis}_tukey_{token}", metric) + name_suffix + ".csv"
                save_csv_atomic(out_dir / name, comparisons, index=False)
                written.append(name)
            except Exception as exc:  # noqa: BLE001 - besteffort
                logger.warning(
                    "Tukey HSD failed for %s [%s]: %s", channel, analysis, exc
                )
            if not reference_excluded:
                name = _write_dunnett(
                    tested, value_column, alpha, out_dir,
                    name_with_metric(f"{analysis}_dunnett_{token}", metric)
                    + name_suffix + ".csv",
                    label=f"{channel} [{analysis}]",
                )
                if name:
                    written.append(name)

        if n_replicates >= 2 and n_levels >= 2:
            try:
                table = two_way_block_anova(tested, value_column)
                name = (
                    name_with_metric(f"{analysis}_two_way_anova_{token}", metric)
                    + name_suffix + ".csv"
                )
                save_csv_atomic(out_dir / name, table.reset_index(), index=False)
                written.append(name)
                sizes = block_effect_sizes(table)
                if not sizes.empty:
                    term_rows.extend(
                        {
                            CELL_TYPE_COLUMN: channel,
                            "metric": metric,
                            "analysis": analysis,
                            **record,
                            **(
                                {"reference_level_excluded": True}
                                if reference_excluded else {}
                            ),
                        }
                        for record in sizes.to_dict("records")
                    )
            except Exception as exc:  # noqa: BLE001 - besteffort
                logger.warning(
                    "Two-way block ANOVA failed for %s [%s]: %s", channel, analysis, exc
                )
        else:
            logger.info(
                "    %s [%s]: two-way ANOVA skipped (needs >= 2 replicates and "
                ">= 2 %s groups)",
                channel,
                analysis,
                axis_title_suffix(axis),
            )

        name = (
            name_with_metric(f"{analysis}_vs_{axis_slug(axis)}_{token}", metric)
            + name_suffix + ".png"
        )
        # The normalised view's level 0 is a point at 1 with no spread: say it is
        # the reference, not a group that was tested. Reachable only
        # on a numeric dose with a zero (a categorical axis never normalises).
        note = _REFERENCE_FOOTNOTE if reference_excluded else None
        if note and sens_differs:
            # One caption text (the door joins its lines), so the reference line
            # stays whole and the sensitivity sentence is a line of its own.
            note += "\n" + _SENSITIVITY_FOOTNOTE
        with active_footnote(note):
            plot_levels_box_strip(
                rows,
                str(channel),
                metric,
                str(out_dir / name),
                value_column,
                comparisons,
                colours,
                axis=axis,
                y_label=y_axis_text,
            )
        written.append(name)

    if summary_rows:
        if sens_on and gates is not None:
            for record in summary_rows:
                record["min_cells_gate"] = float(gates[0])
                record["min_cells_gate_sensitivity"] = float(gates[1])
        name = name_with_metric(f"{analysis}_summary", metric) + name_suffix + ".csv"
        save_csv_atomic(out_dir / name, pd.DataFrame(summary_rows), index=False)
        written.append(name)
    if anova_rows:
        name = name_with_metric(f"{analysis}_one_way_anova", metric) + name_suffix + ".csv"
        save_csv_atomic(out_dir / name, pd.DataFrame(anova_rows), index=False)
        written.append(name)
    if term_rows:
        sizes_all = pd.DataFrame(term_rows)
        name = name_with_metric(f"{analysis}_effect_sizes", metric) + name_suffix + ".csv"
        save_csv_atomic(out_dir / name, sizes_all, index=False)
        written.append(name)
        name = name_with_metric(f"{analysis}_effect_sizes", metric) + name_suffix + ".png"
        _plot_partial_eta_sq(sizes_all, out_dir / name, analysis)
        written.append(name)
    return written


# ---------------------------------------------------------------------------
# Main entry points
# ---------------------------------------------------------------------------


def _run_one_metric(
    prepared: pd.DataFrame,
    out_dir: Path,
    *,
    metric: str,
    alpha: float,
    expt_config: str | None,
    progress_callback: ProgressCallback | None,
    axis: GroupAxis | None = None,
    name_suffix: str = "",
    refused: list[str] | None = None,
    sensitivity: pd.DataFrame | None = None,
    gates: tuple[float, float] | None = None,
) -> list[str]:
    """Run raw + normalised significance analysis for a single growth metric.

    ``prepared`` is the output of ``_prepare_df`` (already non-empty). All output
    files are ``{metric}_``-tokened, so several metrics coexist in one ``out_dir``
    without collision, and end in ``name_suffix`` — ``_<scope>`` then
    ``_<split>`` (``""`` for each the caller has none of) — so a file names its
    scope and split once it leaves the directory.
    Returns the written file names. ``refused`` collects the (cell type,
    replicate) pairs left out of the normalised view for want of a positive
    level-0 baseline, as ``"<metric>: <cell type> / <replicate>"``.

    ``sensitivity`` is ``prepared`` as the stricter gate (``SENSITIVITY_MIN_CELLS``,
    through the same door) leaves it, already collapsed; ``gates`` the
    ``(stage threshold, sensitivity threshold)`` pair. Its normalised summary rows
    are appended to ``norm_summary_*.csv`` and nothing else uses it.
    """
    y_label_raw = metric_label(metric)
    y_label_norm = f"Normalised {metric_label(metric, units=False, lower=True)}"

    # --- Raw values ---
    _emit(progress_callback, f"  [{metric}] running analysis on raw growth rates")
    written = compare_levels_per_channel(
        prepared, metric, alpha, out_dir, expt_config,
        value_column="metric_value", analysis="raw",
        y_axis_text=y_label_raw, axis=axis, name_suffix=name_suffix,
    )

    written += write_level_means(
        prepared, "metric_value", out_dir, f"{metric}_raw",
        expt_config, y_label_raw,
        f"{metric_label(metric, units=False)}{axis_vs_phrase(axis)}",
        axis=axis, name_suffix=name_suffix,
    )

    # --- Normalised values ---
    # Normalising divides by each replicate's level-0 mean, so it needs an ordered
    # numeric axis WITH a zero. A categorical axis has neither; skip with a stated
    # reason rather than coerce — the raw analysis above is the complete result
    # there, not a degraded one.
    if not axis_is_dose(prepared):
        logger.info(
            "Categorical grouping axis — skipping the normalised analysis for %s "
            "(it divides by the level-0 mean, which needs a numeric dose with a "
            "zero). The raw analysis above is unaffected.",
            metric,
        )
        _emit(progress_callback, f"  [{metric}] categorical axis — normalised analysis skipped")
        return written

    try:
        metric_refused: list[str] = []
        norm_df = normalise_to_level_zero(prepared, "metric_value", metric_refused)
        if refused is not None:
            refused.extend(f"{metric}: {r}" for r in metric_refused)
        # The baseline is the stricter gate's own: a chamber the 40 gate drops
        # leaves its acquisition's level-0 mean too. A pair with no usable
        # baseline there is simply absent from the sensitivity rows.
        norm_sens = (
            normalise_to_level_zero(sensitivity, "metric_value")
            if sensitivity is not None and not sensitivity.empty
            and axis_is_dose(sensitivity) else None
        )
        if not norm_df.empty:
            _emit(progress_callback, f"  [{metric}] running analysis on normalised growth rates")
            written += compare_levels_per_channel(
                norm_df, metric, alpha, out_dir, expt_config,
                value_column=NORMALISED_COLUMN, analysis="norm",
                y_axis_text=y_label_norm, axis=axis, name_suffix=name_suffix,
                reference_excluded=True, sensitivity_frame=norm_sens, gates=gates,
            )
            written += write_level_means(
                norm_df, NORMALISED_COLUMN, out_dir, f"{metric}_norm",
                expt_config, y_label_norm,
                f"Normalised {metric_label(metric, units=False, lower=True)}{axis_vs_phrase(axis)}",
                axis=axis, name_suffix=name_suffix,
            )
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Normalised analysis failed for %s: %s", metric, exc)

    return written


def metric_scope_skip_reason(metric: str, scope: str) -> str | None:
    """Why ``metric`` is not run on ``scope``, or None when it applies.

    The cell-number rate (``growth_rate_cell_number_all_windows``, an opt-in
    metric: ``--metric`` names it, ``both`` never includes it) is d ln N/dt over
    the WHOLE channel - the mean cell area it is built on needs every cell - so
    ``growth_analysis`` never writes it for an interface scope, whose rows are a
    partner-rich subset (an aggregate back-fills the column as NaN there).
    Testing it on those rows would test nothing, so the metric is skipped with
    this reason instead.

    Args:
        metric: The metric column requested.
        scope: The analysis scope its rows belong to.
    """
    if metric == CELL_NUMBER_METRIC and is_interface_scope(scope):
        return (
            f"{metric} is a whole-channel quantity (the mean cell area it is "
            f"built on needs every cell); the interface scope '{scope}' carries "
            "no such column, so it is not tested there"
        )
    return None


def run_significance_multi(
    df: pd.DataFrame,
    out_dir: Path,
    *,
    expt_config: str | None = None,
    metric: str = "both",
    alpha: float = 0.05,
    progress_callback: ProgressCallback | None = None,
    min_cells: float = MIN_CELLS_PER_FRAME,
    name_suffix: str = "",
    scope: str = WHOLE_CHAMBER,
) -> dict[str, Any]:
    """
    Run multi-replicate significance analysis on a unified growth DataFrame.

    An acquisition whose data_quality verdict is False (the aggregate's
    ``dq_trustworthy``; True and None - the stage never ran - stay, as in the
    warehouse's views) is left out FIRST and named in ``dq_untrustworthy_excluded``. In the normalised view level 0 is the reference, not a sample: see :func:`compare_levels_per_channel`. ``scope`` names the
    analysis scope the rows belong to, which only decides whether an opt-in
    metric applies (:func:`metric_scope_skip_reason`).

    Rows a member DECLARED excluded (each row's ``declared_excluded`` +
    reason, stamped by ``friendchip aggregate`` from the member's config) and rows below ``min_cells`` cells per frame
    (``cells_per_frame_median``) are left out FIRST, through the same door growth_significance and growth_model
    use: a near-empty chamber is not a replicate, and
    here it would carry a whole chamber's weight in `_collapse_to_replicates`
    and, at level 0, set the baseline every normalised value is divided by.
    An aggregate has no single experiment's config, so the default applies
    (no corpus config overrides it); ``0`` turns the gate off.

    df must contain: position, channel, <metric>, date, and a grouping level —
    either `level` + `axis_factor` (what `friendchip aggregate` writes since
    2026-08-18) or the legacy `chloramphenicol_concentration`. The axis may be
    CATEGORICAL: grouping, ANOVA, Tukey, CLD and the box plots work on named
    levels, while the two dose-only views (normalisation to level 0, and the
    replicate-overlay line plot) skip with a stated reason.

    ``metric`` defaults to ``"both"`` — both the positive-only (``growth_rate``)
    and signed (``growth_rate_all_windows``) trajectories are run side-by-side
    (the data-science review's headline correction; mirrors ``growth_significance``).
    All output files are ``{metric}_``-tokened so the two coexist in one ``out_dir``.
    A specific column name restricts to that single trajectory. A requested metric
    whose column is absent from the unified data is skipped with a warning rather
    than failing the whole run; the run fails only if *no* metric produces output.

    The frame must hold **at most one split**. Splits are sequential media
    switches and are dispatched by :func:`run_from_paths`; this entry point
    REFUSES a multi-split frame rather than pooling one (see below).

    Returns: {written, n_replicates, n_levels, metrics, axis}. ``axis`` names
    the factor the ``n_levels`` groups are levels OF, so a caller can say
    "4 Medium group(s)" instead of asserting Cm (was ``n_cm_groups``).
    A frame whose every acquisition is judged untrustworthy, or whose every row
    is a sparse channel or declared excluded, is not an error: the requested
    metrics' earlier files in ``out_dir`` are removed and the result carries
    ``skipped: True`` with ``skipped_reason``.

    Args:
        df: One scope's study growth table holding at most one split, with the columns
            listed above.
        out_dir: The output directory; this run's earlier files for its metrics are
            cleared first.
        expt_config: The experiment type whose preset colours a cell type the rows
            carry no identity colour for (the identity record's colour wins); `None`
            gives the role-not-declared colours.
        metric: `both`, or one metric column to run alone.
        alpha: The significance level for the post-hoc tests.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
        min_cells: The sparse-channel threshold in median cells per frame; `0` turns the
            gate off.
        name_suffix: Appended to every file stem (the scope and split suffixes).
        scope: The analysis scope the rows belong to.
    """
    out_dir = Path(out_dir)
    metrics = resolve_growth_metrics(metric)

    # This is a documented public entry point, and it did not look at
    # `split_label` at all: `_collapse_to_replicates` groups by
    # (channel, replicate, level) and averaged split identity away, so the SAME
    # two-split frame gave a pooled flat analysis here and one analysis per split
    # through `run_from_paths`. Refuse, never pool silently.
    refuse_pooled_splits(df)

    # The sparse-channel gate, once per frame (one split of one scope), before
    # anything is prepared: it reads cells, not a rate, so every metric sees
    # the same rows and the exclusion is named once.
    # The declaration is each ROW's own (`declared_excluded` + reason), which
    # `friendchip aggregate` stamps from every member's current config: a study
    # has no single experiment's settings.
    def _skip(reason: str, **left_out: Any) -> dict[str, Any]:
        # A verdict on the data, not a bad request: a stated skip, so the caller
        # goes on to the next split or scope. The earlier results here
        # compared these rows, so they go.
        removed = _clear_metric_outputs(out_dir, metrics)
        _report_cleared(removed, reason, progress_callback)
        logger.warning(
            "growth_significance_multi [%s%s]: not analysed, %s",
            scope, name_suffix, reason,
        )
        _emit(progress_callback, f"growth_significance_multi skipped: {reason}")
        return {
            "written": [], "n_replicates": 0, "n_levels": 0, "axis": "",
            "metrics": [], "metrics_skipped": {},
            "sparse_excluded": [], "coupled_excluded": [], "declared_excluded": {},
            "sparse_gate_notes": {}, "normalisation_refused_channels": [],
            "dq_untrustworthy_excluded": list(dq.dropped), **left_out,
            "skipped": True, "skipped_reason": reason,
            "removed_outputs": [str(p) for p in removed],
        }

    dq = drop_untrustworthy_acquisitions(df)
    if dq.dropped:
        logger.warning(
            "growth_significance_multi: left out by data_quality (verdict "
            "'not trustworthy'): %s", ", ".join(dq.dropped),
        )
        _emit(
            progress_callback,
            "growth_significance_multi: acquisition(s) judged untrustworthy by "
            f"data_quality left out: {', '.join(dq.dropped)}",
        )
        df = dq.kept
        if df.empty:
            return _skip(
                "every acquisition is judged untrustworthy by data_quality "
                f"({', '.join(dq.dropped)})"
            )
    gate = study_replicate_gate(min_cells)
    pre_gate_df = df
    declared = declared_positions(df, gate)
    sparse = drop_sparse_channels(df, gate)
    if sparse.declared:
        logger.warning(
            "growth_significance_multi: left out by declaration: %s",
            ", ".join(sparse.declared),
        )
        _emit(
            progress_callback,
            "growth_significance_multi: declared exclusion(s) left out: "
            f"{', '.join(sparse.declared)}",
        )
    if sparse.dropped:
        logger.warning(
            "growth_significance_multi: excluded %s (%s)",
            ", ".join(sparse.dropped), sparse.reason,
        )
        _emit(
            progress_callback,
            f"growth_significance_multi: excluded sparse channel(s) "
            f"{', '.join(sparse.dropped)}",
        )
    if sparse.coupled:
        logger.warning(
            "growth_significance_multi: excluded with a sparse partner "
            "(prototroph / auxotroph pair, the partner is below the gate): %s",
            ", ".join(sparse.coupled),
        )
        _emit(
            progress_callback,
            "growth_significance_multi: excluded with a sparse partner: "
            f"{', '.join(sparse.coupled)}",
        )
    # Per split, the sparse gate's own "could not run" reason and the
    # coupled gate's "not applied" note: this frame is one split's (or
    # the unsplit table), so each is said once per split.
    sparse_notes: dict[str, str] = {}
    note_sparse_by_split(logger, "growth_significance_multi", df, sparse, sparse_notes)
    note_coupling_by_split(logger, "growth_significance_multi", df, sparse, sparse_notes)
    # The SENSITIVITY columns (user 2026-11-05): the same rows at the
    # stricter gate, through the same door so the partner coupling comes with it.
    # They only feed COLUMNS of `norm_summary_*.csv`; no chamber leaves any test,
    # figure or other table for them. Nothing when the count could not run, or the
    # stage's own gate is off or already at least as strict.
    sens_df = (
        drop_sparse_channels(pre_gate_df, sensitivity_gate(gate)).kept
        if sparse.applied and 0 < float(min_cells) < SENSITIVITY_MIN_CELLS else None
    )
    gates = (float(min_cells), SENSITIVITY_MIN_CELLS) if sens_df is not None else None
    df = sparse.kept
    if df.empty and (sparse.dropped or sparse.coupled or sparse.declared):
        # Every row left by the gate.
        return _skip(
            "every row is a sparse channel or declared excluded "
            f"({sparse.reason or 'growth_analysis.excluded_positions'})",
            sparse_excluded=list(sparse.dropped),
            coupled_excluded=list(sparse.coupled),
            declared_excluded=declared, sparse_gate_notes=sparse_notes,
        )

    if not has_cell_identity(df):
        # An aggregate built before the identity columns were added
        # carries no cell identity, so its groups can only be channels: say so
        # rather than present them as types.
        logger.warning(
            "growth_significance_multi: the aggregated data carries no cell "
            "identity (built by an older version), so groups are channels, not "
            "cell types; rebuild it with `friendchip aggregate` to pool by cell type"
        )

    # Resolve the grouping axis ONCE for the whole frame — it is a property of
    # the aggregated inputs, not of a metric. Raises when the pooled roots
    # disagree about what they varied (see `resolve_axis`).
    axis, level_col = resolve_axis(df)
    if level_col is None:
        raise ValueError(
            "The aggregated data carries no grouping level column, so there is "
            "nothing to compare across dates. Re-run `friendchip aggregate` "
            "(it records the bound factor), or check that each experiment binds "
            "`analysis.factors.group_by`."
        )
    logger.info(
        "Grouping axis: %s (column %r)",
        axis.name or "Cm", level_col,  # lab-term-exempt: an unnamed axis is the legacy Cm one
    )

    # VALIDATE EVERYTHING FIRST, then clear, then write. The clear
    # used to run before the metric/row checks, so a request that could not
    # produce a replacement (metric absent, all-NaN, bad level metadata) deleted
    # the previous good result and then raised.
    ready: list[tuple[str, Any]] = []
    metrics_skipped: dict[str, str] = {}
    for m in metrics:
        reason = metric_scope_skip_reason(m, scope)
        if reason is not None:
            logger.info("Skipping metric %s: %s", m, reason)
            _emit(progress_callback, f"[{m}] not applicable - {reason}")
            metrics_skipped[m] = reason
            continue
        if m not in df.columns:
            logger.warning("Skipping metric %s: column absent from unified data", m)
            _emit(progress_callback, f"[{m}] column absent — skipped")
            continue
        # _prepare_df raises on partial Cm (a genuine, metric-independent data
        # error) — let that propagate; an empty result means no usable rows for
        # this metric, so skip it rather than aborting the other trajectory.
        prepared = _prepare_df(df, m, axis=axis, level_col=level_col)
        if prepared.empty:
            logger.warning("Skipping metric %s: no valid rows after preparation", m)
            _emit(progress_callback, f"[{m}] no valid rows — skipped")
            continue
        ready.append((m, prepared))

    if not ready and metrics_skipped and len(metrics_skipped) == len(metrics):
        # Every requested metric DOES NOT APPLY here: a stated skip, not a failure.
        # Their earlier files here are not current.
        removed = _clear_metric_outputs(out_dir, metrics_skipped)
        _report_cleared(removed, "the metric does not apply here", progress_callback)
        return {
            "written": [], "n_replicates": 0, "n_levels": 0, "axis": "",
            "metrics": [], "metrics_skipped": metrics_skipped,
            "sparse_excluded": [], "coupled_excluded": [], "declared_excluded": {},
            "sparse_gate_notes": sparse_notes,
            "normalisation_refused_channels": [],
            "dq_untrustworthy_excluded": list(dq.dropped),
            "skipped": True, "skipped_reason": "; ".join(metrics_skipped.values()),
        }
    if not ready:
        raise ValueError(
            "No valid rows after preparing data for any metric. "
            f"Check the metric column and the grouping level ({level_col!r}). "
            "Previous results were left in place."
        )

    # Clear prior outputs once, after the axis resolved and the work is known to
    # exist; each split clears its own. `keep` guards out-of-scope metrics
    # by whole-token ownership: another metric's files
    # are a valid earlier result, not a superseded name. A metric that does not
    # apply here is cleared too; one whose column is absent is not:
    # that may be a request error, and a request error leaves the earlier result.
    in_scope_ids = {m for m, _p in ready} | set(metrics_skipped)
    _clear_stale_outputs(
        out_dir, _OUTPUT_GLOBS, keep=_owned_by_another_metric(in_scope_ids, metrics)
    )

    written: list[str] = []
    produced: list[str] = []
    norm_refused: list[str] = []
    n_reps = 0
    n_cm = 0
    for m, prepared in ready:
        # Collapse media-coupled chambers → one value per (channel, date, Cm) so
        # every test's error term is the biological replicate (date), not chamber
        # pseudoreplicates: the module's between-experiment contract.
        prepared = _collapse_to_replicates(prepared)
        sens_prepared = None
        if sens_df is not None and m in sens_df.columns:
            try:
                sens_prepared = _prepare_df(sens_df, m, axis=axis, level_col=level_col)
                sens_prepared = (
                    _collapse_to_replicates(sens_prepared) if not sens_prepared.empty
                    else None
                )
            except ValueError as exc:
                logger.info("No sensitivity rows for %s: %s", m, exc)

        m_reps = prepared["biological_replicate"].nunique()
        m_cm = prepared["level_label"].nunique()
        n_reps = max(n_reps, m_reps)
        n_cm = max(n_cm, m_cm)
        _emit(
            progress_callback,
            f"growth_significance_multi [{m}]: {m_reps} replicate(s), "
            f"{m_cm} {axis_title_suffix(axis)} group(s)",
        )
        # Every figure here is per level: each names what it leaves out.
        with active_exclusions(declared, left_out_items(sparse, gate)):
            written += _run_one_metric(
                prepared, out_dir,
                metric=m, alpha=alpha, expt_config=expt_config,
                progress_callback=progress_callback, axis=axis,
                name_suffix=name_suffix, refused=norm_refused,
                sensitivity=sens_prepared, gates=gates,
            )
        produced.append(m)

    _emit(progress_callback, f"  Done — {len(written)} output(s) in {out_dir}")
    return {
        "written": written,
        "n_replicates": n_reps,
        "n_levels": n_cm,
        "axis": axis.name or "Cm",
        "metrics": produced,
        "sparse_excluded": list(sparse.dropped),
        # What the partner's count left out.
        "coupled_excluded": list(sparse.coupled),
        # What the gate could not do, per split.
        "sparse_gate_notes": sparse_notes,
        "declared_excluded": declared,
        "normalisation_refused_channels": norm_refused,
        "metrics_skipped": metrics_skipped,
        "dq_untrustworthy_excluded": list(dq.dropped),
        "norm_reference_excluded": True,
    }


def unscoped_table_refusal(
    data_path: Path, out_root: Path | None = None, *, has_scope_column: bool
) -> str | None:
    """Why a growth table given by path is refused, or ``None`` when it is not.

    A table with no scope (no ``scope`` column, and a directory that is not a
    scope directory) is analysed as the whole chamber, into
    ``whole_chamber/growth_significance_multi/`` under ``_whole_chamber``
    names. In an experiment's analysis directory those are the results of the
    whole chamber's own table given by path, which it would replace, so a run
    that would write there, or anywhere below it, is refused
    before anything is written or removed, as growth-model refuses one. A table sitting there and run into another directory
    is not.

    Args:
        data_path: The growth table given by path.
        out_root: The directory each scope's ``growth_significance_multi/`` would
            go under; ``None`` is the table's own directory.
        has_scope_column: Whether the table carries a ``scope`` column; a table
            that does is analysed per scope and is never refused here.
    """
    data_path = Path(data_path)
    root = unscoped_analysis_root(
        data_path, out_root, has_scope_column=has_scope_column
    )
    if root is None:
        return None
    return (
        f"{data_path.name} carries no scope (no '{SCOPE_COLUMN}' column, and "
        f"{data_path.parent.name}/ is not a scope directory), and the output "
        f"would go into {root}, an experiment's analysis directory, where "
        f"{WHOLE_CHAMBER}/{OUTPUT_DIR_NAME}/ "
        "holds the results of the whole chamber's own table: a scope-less table "
        "is analysed as the whole chamber, under the same names, and would "
        "replace them. Nothing was written or removed. Give a scope's own table "
        f"(--growth-data {growth_data_csv(root, WHOLE_CHAMBER)}), or give "
        "--output-dir a directory outside the experiment's analysis directory."
    )


def scoped_table_refusal(
    data_path: Path, out_root: Path | None = None, *, has_scope_column: bool
) -> str | None:
    """Why a table with a ``scope`` column given by path is refused, or
    ``None`` when it is not.

    Such a table (an aggregate) is analysed per scope into
    ``<root>/<scope>/growth_significance_multi/``, and each scope it does not
    carry has this metric's earlier results removed there. When ``<root>`` is an
    experiment's analysis directory those are the results of the experiment's
    own scope tables given by path, under the same names, so the run is refused
    before anything is written or removed, as growth-model refuses one; so is a ``<root>`` anywhere below one.

    Args:
        data_path: The growth table given by path.
        out_root: The directory each scope's ``growth_significance_multi/``
            would go under; ``None`` is the table's analysis root.
        has_scope_column: Whether the table carries a ``scope`` column; a table
            that does not is never refused here.
    """
    data_path = Path(data_path)
    root = scoped_analysis_root(
        data_path, out_root, has_scope_column=has_scope_column
    )
    if root is None:
        return None
    return (
        f"{data_path.name} carries a '{SCOPE_COLUMN}' column, so each scope is "
        f"analysed into <dir>/<scope>/{OUTPUT_DIR_NAME}/, and the output would "
        f"go into {root}, an experiment's analysis directory, where "
        f"<scope>/{OUTPUT_DIR_NAME}/ holds "
        "the results of that scope's own table: this would replace them under "
        "the same names, and remove them for a scope the table does not carry. "
        "Nothing was written or removed. Give --output-dir a directory outside "
        "the experiment's analysis directory."
    )


def run_from_paths(
    data_path: Path,
    out_dir: Path | None = None,
    *,
    expt_config: str | None = None,
    metric: str = "both",
    alpha: float = 0.05,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Load unified_growth_data.csv from disk and run run_significance_multi.

    ``metric`` defaults to ``"both"`` (both growth trajectories); see
    ``run_significance_multi``.

    When a data verdict (every acquisition untrustworthy, every row sparse or
    declared excluded) leaves no scope or split with anything to compare, that is
    not an error: every scope's earlier files are removed and the result carries
    ``skipped: True``, a ``skipped_reason`` naming each scope and split, every
    removed file in ``removed_outputs`` and the per-scope ``scopes``.

    Args:
        data_path: The study's `unified_growth_data.csv`; a missing file raises
            `FileNotFoundError`, one with no rows `ValueError`.
        out_dir: The output directory; each scope gains its own level above its last
            part (`<parent>/<scope>/<name>/`). `None` writes to
            `<scope>/growth_significance_multi/` in the table's home: beside the
            table, or above it for a table inside a scope directory. A table with no
            `scope` column takes the scope its directory names
            (`<analysis>/<scope>/growth_data.csv`), so one experiment's interface
            table is filed and named as that scope; a table outside a scope
            directory is the whole chamber. Such a table written under an
            experiment's analysis directory (by default, one sitting in it)
            raises `UnscopedTableInAnalysisRoot`, nothing written or removed
            (`unscoped_table_refusal`); a table with a `scope` column whose
            scope directories would be an experiment's (by default, one sitting
            in its analysis directory) raises `ScopedTableInAnalysisRoot`
            (`scoped_table_refusal`).
        expt_config: The experiment type whose preset colours a cell type the rows
            carry no identity colour for (the identity record's colour wins); `None`
            gives the role-not-declared colours.
        metric: `both`, or one metric column to run alone.
        alpha: The significance level for the post-hoc tests.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    data_path = Path(data_path).expanduser().resolve()
    if not data_path.exists():
        raise FileNotFoundError(f"Data file not found: {data_path}")

    # The level columns are read as the text written: a level spelt NA or None
    # is not a blank, and one spelt TRUE is not a bool.
    df = read_csv_keeping_text(
        data_path, (LEVEL_COLUMN, AXIS_FACTOR_COLUMN, *LEGACY_LEVEL_COLUMNS)
    )

    # Never pooled across analysis scopes: one analysis per
    # scope of the aggregate, into `<study>/<scope>/significance_multi/`. The whole chamber's result is the headline; each
    # scope's is under `scopes`.
    results: dict[str, dict[str, Any]] = {}
    # `<root>/<scope>/<analysis>/`, the experiment tree's shape — an explicit
    # out_dir names the analysis directory, and gains the scope level above it,
    # as growth_model's study path does.
    # The default root is the table's home: a table inside a scope directory has
    # the analysis directory above that scope as its home, never the scope itself.
    scope_root = Path(out_dir).parent if out_dir is not None else table_home(data_path)
    analysis_name = Path(out_dir).name if out_dir is not None else OUTPUT_DIR_NAME
    # One experiment's scope table (`<analysis>/<scope>/growth_data.csv`) has no
    # `scope` column; its directory names the scope. Read as the whole chamber, an
    # interface table was filed and named as the whole chamber and replaced a
    # whole-chamber run by path (as growth-model).
    dir_scope = None if SCOPE_COLUMN in df.columns else table_scope(data_path)
    # No scope anywhere: read as the whole chamber, in an experiment's analysis
    # directory it would replace the whole chamber's own results.
    refusal = unscoped_table_refusal(
        data_path, scope_root, has_scope_column=SCOPE_COLUMN in df.columns
    )
    if refusal:
        raise UnscopedTableInAnalysisRoot(refusal)
    # A scope column: an experiment's `<scope>/growth_significance_multi/` holds
    # its scope tables' own results, which the run and the clear below would
    # replace and remove.
    refusal = scoped_table_refusal(
        data_path, scope_root, has_scope_column=SCOPE_COLUMN in df.columns
    )
    if refusal:
        raise ScopedTableInAnalysisRoot(refusal)
    frames = [(dir_scope, df)] if dir_scope is not None else frames_by_scope(df)
    if SCOPE_COLUMN in df.columns and scope_root.is_dir():
        # A scope the table no longer carries gets no analysis below, so its
        # earlier files of these metrics would look current. Only on a
        # table that carries the column: without it, "absent" is not known.
        in_table = {name for name, _sub in frames_by_scope(df)}
        for gone in sorted(scope_root.iterdir()):
            if gone.name in in_table or not is_scope(gone.name):
                continue
            removed = _clear_metric_outputs(
                gone / analysis_name, resolve_growth_metrics(metric), drawn=()
            )
            _report_cleared(
                removed, f"scope '{gone.name}' is not in the table any more",
                progress_callback,
            )
    for scope, sub in frames:
        if sub.empty:
            continue
        _emit(progress_callback, f"══ multi-experiment scope '{scope}' ══")
        target = scope_root / scope / analysis_name
        results[scope] = _run_frame(
            sub, target, expt_config=expt_config, metric=metric, alpha=alpha,
            progress_callback=progress_callback, scope=scope,
        )
    if not results:
        raise ValueError(f"{data_path} holds no rows")
    # A scope or split whose every row a data verdict left out is a stated skip
    # beside the ones that ran. When none ran, there is nothing to
    # compare at all: still a stated skip, not an error, as growth_model's is,
    # returned once every scope has cleared its own earlier results.
    verdicts = {
        f"{s}/{lab}" if lab else s: why
        for s, r in results.items()
        for lab, why in (
            (r.get("splits_skipped") or {}).items()
            or ([("", r.get("skipped_reason") or "")]
                if r.get("skipped") and not r.get("metrics_skipped") else [])
        )
    }
    nothing_ran = bool(verdicts) and not any(r.get("written") for r in results.values())
    ran = [s for s, r in results.items() if not r.get("skipped")]
    head = dict(
        results.get(WHOLE_CHAMBER if WHOLE_CHAMBER in ran or not ran else ran[0])
        or next(iter(results.values()))
    )
    if ran:
        head.pop("skipped", None)
        head.pop("skipped_reason", None)
    head["scopes"] = {
        s: {
            "written": len(r.get("written") or []),
            "skipped": bool(r.get("skipped")),
            **(
                {"skipped_reason": str(r["skipped_reason"])}
                if r.get("skipped") and r.get("skipped_reason") else {}
            ),
            "splits_skipped": dict(r.get("splits_skipped") or {}),
            "sparse_excluded": list(r.get("sparse_excluded") or []),
            "coupled_excluded": list(r.get("coupled_excluded") or []),
            "sparse_gate_notes": dict(r.get("sparse_gate_notes") or {}),
            "declared_excluded": dict(r.get("declared_excluded") or {}),
            "normalisation_refused_channels": list(
                r.get("normalisation_refused_channels") or []
            ),
            "dq_untrustworthy_excluded": list(r.get("dq_untrustworthy_excluded") or []),
            "metrics_skipped": dict(r.get("metrics_skipped") or {}),
        }
        for s, r in results.items()
    }
    if nothing_ran:
        # Every scope's reason, and every scope's removed files: the headline
        # alone names one scope's.
        removed = [p for r in results.values() for p in r.get("removed_outputs") or []]
        reason = (
            "nothing to compare in any scope or split: "
            + "; ".join(f"{k}: {v}" for k, v in verdicts.items())
            + f".{_removed_note([Path(p) for p in removed])}"
        )
        logger.warning("growth_significance_multi: not analysed, %s", reason)
        head["skipped"] = True
        head["skipped_reason"] = reason
        head["removed_outputs"] = removed
    return head


def _run_frame(
    df: Any,
    resolved_out: Path,
    *,
    expt_config: str | None,
    metric: str,
    alpha: float,
    progress_callback: ProgressCallback | None,
    scope: str = WHOLE_CHAMBER,
) -> dict[str, Any]:
    """One scope's rows: per split, or flat when unsplit. Every name carries
    ``_<scope>`` (``scope_file_suffix``), then the split's suffix."""
    scope_sfx = scope_file_suffix(scope)
    # An acquisition data_quality judged untrustworthy leaves the whole scope
    # here, named once (not once per split); `run_significance_multi` repeats the
    # gate for a direct caller and finds nothing left to drop.
    dq = drop_untrustworthy_acquisitions(df)
    if dq.dropped:
        logger.warning(
            "growth_significance_multi [%s]: left out by data_quality (verdict "
            "'not trustworthy'): %s", scope, ", ".join(dq.dropped),
        )
        _emit(
            progress_callback,
            f"growth_significance_multi [{scope}]: acquisition(s) judged "
            f"untrustworthy by data_quality left out: {', '.join(dq.dropped)}",
        )
        df = dq.kept
        if df.empty:
            # A verdict on the data: the earlier results of this scope, in every
            # split, compared these acquisitions, so they go.
            removed = _clear_metric_outputs(
                resolved_out, resolve_growth_metrics(metric), drawn=()
            )
            reason = (
                "every acquisition is judged untrustworthy by data_quality "
                f"({', '.join(dq.dropped)})"
            )
            _report_cleared(removed, reason, progress_callback)
            # A stated skip of this scope; the next scope still runs.
            logger.warning(
                "growth_significance_multi [%s]: not analysed, %s", scope, reason
            )
            _emit(progress_callback,
                  f"growth_significance_multi [{scope}] skipped: {reason}")
            return {
                "written": [], "n_replicates": 0, "n_levels": 0, "axis": "",
                "metrics": [], "metrics_skipped": {},
                "sparse_excluded": [], "coupled_excluded": [],
                "declared_excluded": {}, "sparse_gate_notes": {},
                "normalisation_refused_channels": [],
                "dq_untrustworthy_excluded": list(dq.dropped),
                "skipped": True, "skipped_reason": reason,
                "removed_outputs": [str(p) for p in removed],
            }
    # Splits are sequential MEDIA SWITCHES, so a cross-date comparison is only
    # meaningful *within* a split — starvedDrug on date A against starvedDrug on date B,
    # never starvedDrug against baseline. Pooling them would put the media change into the
    # residual, which is exactly the error term this stage exists to get right.
    # An unsplit dataset has no `split_label` and stays flat.
    labels: list[str] = []
    if "split_label" in df.columns:
        labels = sorted({
            str(v).strip() for v in df["split_label"].dropna().unique()
            if str(v).strip()
        })

    # Validated below for a split table; the clear waits for that.
    def _clear_absent_splits() -> None:
        # A split the table no longer holds (or the root, once the table is split,
        # or the split folders, once it is not) gets no analysis below, so its
        # earlier files of these metrics would look current.
        removed = _clear_metric_outputs(
            resolved_out, resolve_growth_metrics(metric), drawn=labels or [None]
        )
        _report_cleared(removed, "a split the table no longer holds",
                        progress_callback)

    if not labels:
        _clear_absent_splits()
        stats = run_significance_multi(
            df, resolved_out,
            expt_config=expt_config, metric=metric, alpha=alpha,
            progress_callback=progress_callback, name_suffix=scope_sfx,
            scope=scope,
        )
        stats["dq_untrustworthy_excluded"] = list(dq.dropped)
        return stats

    # Each split is analysed with the acquisitions that have it: a split some
    # lack is fewer replicates in that split, never pooled with another, and is
    # NAMED with its count (user decision 2026-11-22; the aggregate
    # keeps such a split too). Acquisitions sharing NO split are still refused:
    # an unsplit one pools the media the others separate, and disjoint schemes
    # have no window in common. Keyed on the ACQUISITION, not the bare date: two
    # instruments on one day are two replicates, and merging them made their
    # union of splits look like one scheme.
    split_acquisitions: dict[str, list[str]] = {}
    splits_partial: dict[str, list[str]] = {}
    if "date" in df.columns:
        by_acq = {
            str(a): frozenset(
                str(v).strip()
                for v in g["split_label"].dropna().unique()
                if str(v).strip()
            )
            for a, g in df.groupby(acquisition_identity(df).rename("acquisition"))
        }
        if len({frozenset(v) for v in by_acq.values()}) > 1:
            detail = "; ".join(
                f"{a}: {', '.join(sorted(s)) if s else '(unsplit)'}"
                for a, s in sorted(by_acq.items())
            )
            if not frozenset.intersection(*by_acq.values()):
                raise ValueError(
                    "Acquisitions share no split of their split scheme, so they "
                    f"cannot be compared across experiments — {detail}. Splits "
                    "are media switches; comparing mismatched ones would compare "
                    "different media. (An acquisition is one date on one "
                    "microscope.)"
                )
            for label in labels:
                lacking = sorted(a for a, s in by_acq.items() if label not in s)
                if lacking:
                    splits_partial[label] = lacking
            text = "; ".join(
                f"{label}: {len(by_acq) - len(lacking)} of {len(by_acq)} "
                f"acquisitions (absent from {', '.join(lacking)})"
                for label, lacking in splits_partial.items()
            )
            logger.warning(
                "growth_significance_multi: split schemes differ (%s); each split "
                "is analysed with the acquisitions that have it: %s", detail, text,
            )
            _emit(progress_callback,
                  "Split schemes differ; each split analysed with the acquisitions "
                  f"that have it: {text}")
        split_acquisitions = {
            label: sorted(a for a, s in by_acq.items() if label in s)
            for label in labels
        }

    _clear_absent_splits()

    # `axis` is carried through the per-split merge, not just returned by
    # `run_significance_multi`: the CLI names the groups with it, and a merged
    # dict without it silently falls back to "Cm" — which is what the split path
    # did, so a real Antibiotic_uM run still printed "4 Cm group(s)" while every
    # file it wrote was correctly named `_vs_antibiotic_`. Invisible to a test
    # that calls `run_significance_multi` directly; found by running the CLI.
    merged: dict[str, Any] = {
        "written": [], "n_replicates": 0, "n_levels": 0,
        "metrics": [], "splits": labels, "axis": "Cm", "sparse_excluded": [], "coupled_excluded": [],
        "sparse_gate_notes": {},
        "declared_excluded": {}, "normalisation_refused_channels": [],
        "metrics_skipped": {}, "dq_untrustworthy_excluded": list(dq.dropped),
        "norm_reference_excluded": True,
        # A split left unanalysed by a verdict on its data, with the reason;
        # the other splits are analysed.
        "splits_skipped": {}, "removed_outputs": [],
        # Which acquisitions each split rests on, and the splits some lack.
        "split_acquisitions": split_acquisitions, "splits_partial": splits_partial,
    }
    for label in labels:
        sub = df[df["split_label"].astype(str).str.strip() == label]
        if sub.empty:
            continue
        _emit(progress_callback, f"── multi-experiment split '{label}' ──")
        # The one split output layout: `<analysis>/<split>/` AND a
        # `_<split>` suffix on every name, both from io.splits.
        split_dir = split_output_dir(resolved_out, label)
        stats = run_significance_multi(
            sub, split_dir,
            expt_config=expt_config, metric=metric, alpha=alpha,
            progress_callback=progress_callback,
            name_suffix=scope_sfx + split_file_suffix(label),
            scope=scope,
        )
        merged["metrics_skipped"].update(stats.get("metrics_skipped") or {})
        if stats.get("skipped") and not stats.get("metrics_skipped"):
            merged["splits_skipped"][label] = str(stats.get("skipped_reason") or "")
            logger.warning(
                "growth_significance_multi: scope '%s', split '%s' skipped: %s",
                scope, label, merged["splits_skipped"][label],
            )
        merged["removed_outputs"].extend(stats.get("removed_outputs") or [])
        merged["written"].extend(
            f"{split_dir.name}/{w}" for w in stats.get("written", []) or []
        )
        merged["n_replicates"] = max(
            merged["n_replicates"], int(stats.get("n_replicates", 0) or 0)
        )
        if stats.get("axis"):
            merged["axis"] = stats["axis"]
        merged["n_levels"] = max(
            merged["n_levels"], int(stats.get("n_levels", 0) or 0)
        )
        for m in stats.get("metrics", []) or []:
            if m not in merged["metrics"]:
                merged["metrics"].append(m)
        merged["sparse_excluded"].extend(stats.get("sparse_excluded") or [])
        merged["coupled_excluded"].extend(stats.get("coupled_excluded") or [])
        merged["sparse_gate_notes"].update(stats.get("sparse_gate_notes") or {})
        merged["declared_excluded"].update(stats.get("declared_excluded") or {})
        merged["normalisation_refused_channels"].extend(
            f"{label}: {r}" for r in stats.get("normalisation_refused_channels") or []
        )
    if (
        not merged["written"]
        and (merged["metrics_skipped"] or merged["splits_skipped"])
        and not merged["metrics"]
    ):
        merged["skipped"] = True
        merged["skipped_reason"] = "; ".join(sorted({
            *merged["metrics_skipped"].values(),
            *(f"{lab}: {why}" for lab, why in merged["splits_skipped"].items()),
        }))
    return merged
