"""Build one DuckDB file from many experiments (``growth-database``).

It reads each experiment's ``Growth_rates_analysis/`` outputs, with their origin, so
that questions across dates can be asked in SQL: dose-response and IC50 reproducibility,
the interaction length, the depth gradient.

It is a command of its own, like ``aggregate``, and not part of ``reanalyse``.

Each source file is read with all its columns and given keys that name its experiment.
An output that an experiment lacks gives no rows, so a skipped stage does not stop
the build. Only the views name specific columns. One whose columns are absent is
skipped with a warning::

    pixi run -e bioio friendchip growth-database \\
        --roots '/data/*/Growth_rates_analysis' --out study.duckdb
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from friendchip import __version__ as _friendchip_version
from friendchip.config.adapters import origin_directory
from friendchip.io.frame_times import FRAME_TIMES_NAME
from friendchip.io.scopes import (
    SCOPE_COLUMN,
    SCOPE_RECORD_NAME,
    data_quality_verdict,
    growth_data_csv,
    growth_data_split_csvs,
    scope_file_suffix,
    scoped_glob,
    scopes_available,
)
from friendchip.runners._helpers import (
    ANALYSIS_DIR_NAME,
    CELL_IDENTITY_RECORD,
    DECLARED_FLAG_COLUMN,
    DECLARED_REASON_COLUMN,
    IDENTITY_COLUMNS,
    MIN_CELLS_PER_FRAME,
    SAMPLE_SHEET_NAMES,
    SHARED_DISTURBANCE_SHARE_COLUMN,
    SPARSE_CHANNEL_COLUMN,
    WITHOUT_SHARED_DISTURBANCE,
    DeclaredExclusionError,
    ProgressCallback,
    _emit,
    _resolve_pixel_size_um,
    count_only_gate,
    current_time_files,
    declared_exclusions,
    dose_splits,
    drop_sparse_channels,
    expand_roots,
    format_position,
    growth_time_clock,
    growth_time_tags,
    identity_rows,
    member_cell_identity,
    member_config,
    member_figure_colours,
    member_tiff_root,
    min_cells_per_frame,
    pair_gate,
    pooled_table_refusal,
    position_numbers,
    read_csv_keeping_text,
    roles_of_identity_rows,
    slug_for_factor_name,
    stamp_declared_exclusions,
    undeclared_split_rows,
)
from friendchip.runners._helpers import experiment_group as _experiment_group
from friendchip.stages.reports import producing_checkout
from friendchip.study import microscope_of

logger = logging.getLogger("friendchip.growth_database")

DEFAULT_DB_NAME = "growth_database.duckdb"

#: The sparse-channel gate, carried as a COLUMN of `growth_data`:
#: TRUE where the row's `cells_per_frame_median` is below its OWN experiment's
#: `growth_analysis.min_cells_per_frame` (`experiments.min_cells_per_frame`),
#: FALSE where it is not or that experiment turned the gate off (0), NULL where
#: the count is NULL or absent (the gate could not judge it). Rows are never
#: dropped: the warehouse keeps what each member wrote, and a reader that takes a
#: LEVEL statistic filters `below_min_cells IS NOT TRUE` — the rows the runners'
#: `drop_sparse_channels` keeps. Every rate view carries it through `g.*`.
SPARSE_FLAG_COLUMN = "below_min_cells"

#: Beside it: TRUE where the row's own count is fine but
#: its prototroph / auxotroph PARTNER at the same position and split is below the
#: gate, in a split its experiment declared a dose split (the coupled replicate
#: gate): a LEVEL statistic filters `partner_below_min_cells IS NOT TRUE` too.
#: THE MEANING: TRUE only when the coupled gate took the row out; NULL when the
#: pair was judged but the partner's count is unknown (and where the count column
#: is absent); FALSE otherwise - which INCLUDES "not judged" (no dose split
#: declared, a split outside the declaration, no pair), as well as "judged and
#: fine". The views read `IS NOT TRUE`, so no statistic depends on the
#: difference; read the experiment's `dose_splits` to tell them apart. The roles come from
#: the member's identity rows and the dose splits from its config, both stored
#: with the experiment (`experiments.dose_splits`), so the flag is reproducible.
PARTNER_FLAG_COLUMN = "partner_below_min_cells"

#: Beside it, the USER's call: `declared_excluded` (BOOLEAN) and
#: `declared_exclusion_reason` on every growth_data row, from each experiment's
#: OWN current `growth_analysis.excluded_positions` (the same door the runners
#: read, `declared_exclusions`), never from the flag the member's table was
#: analysed under. Rows stay; a level statistic also filters
#: `declared_excluded IS NOT TRUE`. Two columns, not one, because the two reasons
#: are different facts: a count, and a decision with its reason.
DECLARED_FLAG_COLUMNS = (DECLARED_FLAG_COLUMN, DECLARED_REASON_COLUMN)

#: The `lineage_selection` table's division verdict per (channel, level): the
#: status (`ok` / `refused` / `unassessed` / `unvalidated`) and its reason, as
#: the stage's summary writes them; a refused level has its statistics blank
#: (the division refusal). Both are text and present on every build,
#: since a member whose every level passed writes an empty reason, which DuckDB
#: typed DOUBLE, and a summary from before the verdict has neither column (NULL
#: here).
DIVISION_VERDICT_COLUMNS = ("division_metrics_status", "division_status_reason")

# Config sections that describe *analysis parameters* (not volatile fields like
# last_updated or absolute paths). Two roots with the same data but different
# values here are different experiment_ids, so a query never pools incompatible
# parameterisations. See GROWTH_DATABASE_PLAN.md §5.
_PARAMS_SECTIONS = (
    "growth_analysis",
    "growth_time_analysis",
    "growth_radius_analysis",
    "growth_depth_analysis",
    "chamber",
    "growth_significance",
    "single_cell_analysis",
    "interaction_model",
    "lineage_selection",
)


# ---------------------------------------------------------------------------
# Ingest specs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceSpec:
    """One measure table sourced from a glob under ``Growth_rates_analysis/``.

    ``rel`` is a glob relative to the analysis root; every match is read and the
    matches are concatenated (outer-join on columns, so heterogeneous per-view
    summaries union cleanly). ``tag_col``/``tag_from`` capture a discriminator
    that is only in the path, not the file body (e.g. the metric token in a
    ``significance/<metric>_significance_summary.csv`` filename).
    """

    table: str
    rel: str
    kind: str = "csv"  # "csv" | "parquet"
    tag_col: str | None = None
    tag_from: str | None = None  # "parent" | "stem_prefix" | "stem_view"
    #: A SECOND discriminator, for a file whose identity needs two. The
    #: interface tables are the case: `radius_analysis/<split>/distance/
    #: <condition>/growth_data_<variant>_<split>.csv` is one row per position,
    #: and both the radius condition and the variant (which channels were
    #: restricted) change what the rows MEAN — tagging only one silently pools
    #: the other. `dir_name` reads the file's own parent directory; the existing
    #: "parent" mode reads `sub`, which is `distance` here, not the condition.
    tag2_col: str | None = None
    tag2_from: str | None = None  # "dir_name" | "stem_after_prefix:<prefix>"
    #: The split is a COLUMN of the file, not a directory: one table spans every
    #: split (`partner_effect`, written at the `radius_analysis/` root). The path
    #: carries no split there, so tagging from it would blank the column; the
    #: body's label is normalised to the split token every other table carries.
    split_in_body: bool = False
    #: The scope is a COLUMN of the file too (``cells``): one table holds the
    #: whole chamber's rows and each interface scope's. Tagged by its folder,
    #: every interface row would read `whole_chamber`.
    scope_in_body: bool = False


# Every pattern is `<analysis_dir>/**/<file>`: `**` matches zero directories as well as
# one, so ONE pattern reads an unsplit experiment and a split one. Flat patterns matched
# NOTHING on a split experiment (0 rows from 6 tables, present-but-empty). `radius_analysis`
# files also carry a `_<split>` stem suffix, hence the `*` there.
SOURCE_SPECS: tuple[SourceSpec, ...] = (
    SourceSpec("depth_correlations", "depth_analysis/**/depth_correlations*.csv"),
    SourceSpec("depth_profiles", "depth_analysis/**/depth_profiles*.csv"),
    SourceSpec(
        "radius_interaction_index",
        "radius_analysis/**/interaction_index*.parquet",
        kind="parquet",
    ),
    # `*_correlations*` only: `*correlation*` also swallowed the mark-correlation
    # table, a different measurement with different columns, into this one; that
    # table had its own warehouse table until the analysis was retired, and an
    # older member's file is no longer read.
    SourceSpec("radius_correlations", "radius_analysis/**/*_correlations*.csv"),
    SourceSpec(
        "interaction_model_fits",
        "interaction_model/**/interaction_model_summary*.csv",
    ),
    # The JOINT across-level fit: one donor-emission scale E_c per level against
    # the reference level. Kept in its own table rather than joined onto
    # interaction_model_fits — that table is one row per (channel, level) from
    # INDEPENDENT per-level fits, whereas every row here shares one fit's ℓ_s, A
    # and K_m, so merging them would put two different fits' parameters in one
    # row under the same names.
    SourceSpec(
        "interaction_model_emission",
        "interaction_model/**/interaction_model_emission_scaling*.csv",
    ),
    SourceSpec(
        "lineage_selection",
        "lineage_selection/**/lineage_selection_summary*.csv",
    ),
    # Match both producer spellings: the current `significance_summary_<metric>`, and
    # the metric-FIRST form written before 2026-08-03. `_stem_token` reads
    # the metric from either. One file matches one spec once, so the wide glob
    # cannot double-ingest.
    SourceSpec(
        "significance_summary",
        "significance/**/*significance_summary*.csv",
        tag_col="metric",
        tag_from="stem_prefix",
    ),
    SourceSpec(
        "single_cell_summary",
        "single_cell/**/singlecell_*_summary*.csv",
        tag_col="view",
        tag_from="stem_view",
    ),
    # Cell length per (channel, position, frame), every position with the gate's
    # flags: what a study pools by cell type over time, on
    # `hours_since_split_start` / `hours_since_switch` (frame numbers differ
    # between acquisitions). Its own table: the name has no `_summary`, so the
    # wide per-view table above never reads it.
    SourceSpec(
        "single_cell_size_time",
        "single_cell/**/singlecell_size_over_time_positions*.csv",
    ),
    # The mean growth rate per (position, frame), one row per frame a position
    # has windows in, from `growth_time_analysis`: what a study draws
    # over time, splits side by side. The cell group and metric are in the
    # filename (`all_positions_<group>_<metric>_<scope>_<split>.csv`) and become
    # `cell_group` / `channel` / `metric`; `hours` comes from the member's
    # `Tiff/_frame_times.json` at ingest (`growth_time_clock`), so a rebuild
    # gives the clock without re-running the stage.
    SourceSpec("growth_time", "time_analysis/**/all_positions_*.csv"),
    # Anchored at the start: the current `greulich_model_results_<metric>`. The
    # metric-first spelling is not read any more (0 on disk).
    SourceSpec(
        "growth_model_fits",
        "growth_model/**/*greulich_model_results*.csv",
        tag_col="model_metric",
        tag_from="parent",
    ),
    # Growth per FIXED partner-fraction bin at each condition's radius, one row
    # per (position, channel, level, bin) — the readable form of the per-cell
    # raw table (gigabytes per split, never ingested). Fixed edges are what
    # make it poolable across replicates; the condition is the directory.
    SourceSpec(
        "partner_fraction_bins",
        "radius_analysis/**/distance/*/*partner_fraction_bins*.csv",
        tag2_col="distance_condition",
        tag2_from="dir_name",
    ),
    # The joint OLS growth ~ partner + own + depth per (split, channel, level,
    # distance): the density/depth-adjusted partner effect, comparable across
    # replicates only once it is in the warehouse. One file per
    # distance, every split inside it (`distance_um` is a column too).
    SourceSpec(
        "partner_effect",
        "radius_analysis/**/partner_effect_*um*.csv",
        split_in_body=True,
    ),
    # What the growth violins are drawn from: per chamber, split and
    # selection of cells, the windows counted, their median and mean and whether
    # there were enough to draw (`_chambers`), and the count at each rate
    # (`_bins`). Both, since a reader of the counts must not re-derive the
    # median or the verdict. One file each for every split AND every scope
    # (`_distribution_rows`), at the whole chamber's `significance/` root.
    SourceSpec(
        "growth_distribution_chambers",
        "significance/**/percell_growth_violins_chambers*.csv",
        split_in_body=True,
        scope_in_body=True,
    ),
    SourceSpec(
        "growth_distribution_bins",
        "significance/**/percell_growth_violins_bins*.csv",
        split_in_body=True,
        scope_in_body=True,
    ),
)


# ---------------------------------------------------------------------------
# Per-experiment identity / provenance
# ---------------------------------------------------------------------------


@dataclass
class ExperimentMeta:
    """One row of the database's ``experiments`` table: what identifies an experiment,
    the settings it was analysed with, and its data-quality verdict.
    """

    experiment_id: str
    date: str
    strain_condition: str
    analysis_root: str
    physical_analysis_root: str
    params_sha256: str
    friendchip_version: str
    pixel_size_um: float
    dq_trustworthy: bool | None
    dq_verdict_json: str | None
    n_positions: int
    content_sha256: str
    ingested_at: str
    # Which factor this experiment binds to each analysis role (`analysis.factors`).
    # Recorded so a cross-experiment query knows WHICH column is the axis: one
    # experiment's axis is `Medium`, another's is `Species`, a third's is `Cm`.
    group_by_factor: str = ""
    dose_factor: str = ""
    # The instrument — a BLOCKING factor the share's layout used to encode only in
    # the path (`Microscope <name>/…`). Recorded so a cross-microscope study can
    # block on it, and so a query can tell one microscope's date from another's.
    microscope: str = ""
    # The bound factor's QUANTITY slug — `Antibiotic_uM` with unit `uM` is written
    # to a table as `antibiotic` (the `axis_slug` discipline strips the unit), so
    # the level lookup needs the unit-stripped name as well as the full one.
    group_by_quantity: str = ""
    # The NAMED group the experiment belongs to — the level ABOVE the strain pair
    # a corpus reader compares at ("Prototroph + Auxotroph", "Reproducibility
    # crisis"). One door: `_helpers.experiment_group`. "" = unknown.
    experiment_group: str = ""
    # The code that produced the numbers: the full sha and dirty flag of the
    # checkout that ran `growth_analysis`, from that stage report's `process`
    # block. None where the report is absent or predates the field.
    friendchip_commit: str | None = None
    friendchip_commit_dirty: bool | None = None
    # `{channel: (strain label, trophic role)}` as the SHEET declares it. The
    # standalone reader cannot import FriendChip, so without this it parsed the
    # pairing folder's `<GFP>+<mCherry>` name and assigned by position — an order
    # no folder promises, and the same hardcoded role<->fluorophore assumption that
    # reading roles from the sheet retired. Empty when the sheet
    # does not say, which the reader renders as "unknown" rather than filling in.
    #: Values: ``(strain, role, culture, cell type label, colour)`` from the
    #: member's identity record.
    channel_organisms: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: The record's per-(position, channel) rows (`identity_rows`), for the
    #: `cell_identity` table — what a role-keyed reader joins on.
    cell_identity_rows: list[dict[str, Any]] = field(default_factory=list)
    #: `growth_analysis.min_cells_per_frame` through its one resolver — the
    #: threshold `below_min_cells` was judged against for this experiment's rows.
    min_cells_per_frame: float = MIN_CELLS_PER_FRAME
    #: `analysis.factors.dose_splits` through its one resolver (sanitised tokens;
    #: empty = unknown): the splits `partner_below_min_cells` couples within.
    dose_splits: tuple[str, ...] = ()
    #: `_analysis_params_sha256`: the narrower digest a reader compares ACROSS
    #: replicates. A warehouse column only; never in `experiment_id` or a study hash.
    analysis_params_sha256: str = ""
    #: `_ingest_params_sha256`: recorded in the study manifest only, never a
    #: warehouse column and no part of `experiment_id`.
    ingest_params_sha256: str = ""
    #: `growth_analysis.excluded_positions` through its one resolver —
    #: ``{position number: reason}``, what `declared_excluded` is stamped from.
    excluded_positions: dict[int, str] = field(default_factory=dict)
    #: The directories (relative to the analysis root) whose outputs the ingest
    #: left out as an earlier run's: flat files of an unsplit run, or a split the
    #: config no longer declares (`_spec_files`), and each body table
    #: whose rows of such a split were left out, as ``<table> (rows of split
    #: <label>)`` (`_rows_left_out`).
    stale_split_outputs: list[str] = field(default_factory=list)
    #: The colours the member's figures draw its channels in, as JSON text
    #: (`member_figure_colours`). Appearance: a column only, in no hash and not
    #: listed by `_candidate_files`.
    figure_colours: str = ""
    #: {time-course folder: reason}: curves of another tracking, not ingested.
    refused_time_courses: dict[str, str] = field(default_factory=dict)
    source_files: list[str] = field(default_factory=list)


#: Config values the INGEST consumes that live outside `_PARAMS_SECTIONS`, as dotted
#: paths. `splits.split_ranges` is read by `_known_split_tokens` (it reconciles the
#: declared splits with the observed `growth_data_<split>.csv` markers, and the
#: result decides every row's `split` tag); `analysis.factors.group_by`/`.dose` are
#: `_bound_factor`'s fallback when an experiment has no resolved role profile, and
#: they set `experiments.group_by_factor` and every `factors.is_group_by` flag.
#: Changing either changed the ingested ATTRIBUTION with no digest moving at
#: all.
_PARAMS_PATHS = (
    "splits.split_ranges",
    "analysis.factors.group_by",
    "analysis.factors.dose",
)


def _config_at(config: Mapping[str, Any], dotted: str) -> Any:
    """The value at a dotted config path, or None when any level is absent."""
    node: Any = config
    for key in dotted.split("."):
        if not isinstance(node, Mapping):
            return None
        node = node.get(key)
    return node


#: Keys whose EMPTY value is the same analysis as the key being absent, so a back-fill
#: of `default_config()` must not mint a new experiment identity (the two
#: `selected_splits`; null / [] always meant "every split"). A non-empty value hashes.
_PARAMS_UNSET_WHEN_EMPTY = (
    ("growth_analysis", "selected_splits"),
    ("growth_radius_analysis", "selected_splits"),
)


def _params_section(config: Mapping[str, Any], name: str) -> Any:
    """One `_PARAMS_SECTIONS` section as hashed: unset-when-empty keys left out."""
    section = config[name]
    if not isinstance(section, Mapping):
        return section
    drop = {key for sec, key in _PARAMS_UNSET_WHEN_EMPTY if sec == name}
    return {k: v for k, v in section.items() if not (k in drop and v in (None, []))}


def _params_sha256(config: dict[str, Any]) -> str:
    """Hash the analysis-relevant config subset (stable, sorted, str-coerced).

    Whole sections for the analyses, plus the individual `_PARAMS_PATHS` values
    the ingest itself reads. The paths are named one by one rather than by
    pulling in all of `analysis`: this digest is part of the experiment's
    IDENTITY, so widening it to a whole section would make unrelated edits mint a
    new experiment.
    """
    subset: dict[str, Any] = {
        k: _params_section(config, k) for k in _PARAMS_SECTIONS if k in config
    }
    consumed = {
        dotted: _config_at(config, dotted)
        for dotted in _PARAMS_PATHS
        if _config_at(config, dotted) is not None
    }
    if consumed:
        subset["_consumed"] = consumed
    blob = json.dumps(subset, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


#: Keys left out of `_analysis_params_sha256`, as ``section.key``. Each describes
#: ONE acquisition, not an analysis choice (measured 2026-11-03 on the
#: six registered studies: with these out every study's members share one digest):
#:   - `growth_analysis.excluded_positions`: the lab-book list of failed chambers
#:     (a lane failure on one date). Already surfaced on its own, per position,
#:     with its reason (`declared_excluded`).
#:   - `growth_analysis.pixel_size_um`: the file's calibration, re-derived by Detect
#:     (0.13 vs 0.130062 across two dates of one study); `EXPERIMENT_SPECIFIC_PATHS`.
#:   - `lineage_selection.analysis_end_frame`: an absolute frame cut for one
#:     acquisition; also `EXPERIMENT_SPECIFIC_PATHS`.
#: And `expt_config` in EVERY section: the declared experiment type (null = detected
#: from the sheet, "ProtAux" = declared) names the design, not a parameter.
_ANALYSIS_PARAMS_LEFT_OUT = frozenset(
    {
        "growth_analysis.excluded_positions",
        "growth_analysis.pixel_size_um",
        "lineage_selection.analysis_end_frame",
    }
)
_ANALYSIS_PARAMS_LEFT_OUT_EVERYWHERE = frozenset({"expt_config"})


def _analysis_params_sha256(config: dict[str, Any]) -> str:
    """The ANALYSIS-choice digest: what two pooled replicates should agree on.

    `params_sha256` is an experiment's identity and must not move, but it differs
    on every experiment of a study (it carries `splits.split_ranges`, the lab-book
    timeline, and the declared exclusions), so it cannot say whether replicates
    were analysed alike. This one hashes the same `_PARAMS_SECTIONS`
    (through `_params_section`, so an empty `selected_splits` is still the key
    absent) and leaves out, by design:

    - everything in `_PARAMS_PATHS`: `splits.split_ranges` (the timeline),
      `analysis.factors.group_by` / `.dose` (the factor binding, which differs
      legitimately between a medium study and a dose study and is already a column);
    - `_ANALYSIS_PARAMS_LEFT_OUT` and `expt_config` anywhere: per-acquisition
      descriptors (see the constants above for each reason).

    Anything else that differs is an analysis difference, and is meant to fire.
    Stored beside `params_sha256` as `experiments.analysis_params_sha256`; it is not
    part of `experiment_id`.
    """
    subset: dict[str, Any] = {}
    for name in _PARAMS_SECTIONS:
        if name not in config:
            continue
        section = _params_section(config, name)
        if isinstance(section, Mapping):
            section = {
                k: v
                for k, v in section.items()
                if k not in _ANALYSIS_PARAMS_LEFT_OUT_EVERYWHERE
                and f"{name}.{k}" not in _ANALYSIS_PARAMS_LEFT_OUT
            }
        subset[name] = section
    blob = json.dumps(subset, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


#: Config values the ingest consumes that are NO part of an experiment's identity,
#: as dotted paths: `analysis.factors.dose_splits` becomes `experiments.dose_splits`
#: and decides `growth_data.partner_below_min_cells`. In `_PARAMS_PATHS` it would
#: move `params_sha256`, and with it the `experiment_id` of every experiment that
#: declares a dose split, so it is fingerprinted apart.
_INGEST_PATHS = ("analysis.factors.dose_splits",)


def _ingest_params_sha256(config: Mapping[str, Any]) -> str:
    """Hash the config values the ingest reads outside the experiment's identity.

    The third per-member digest a study manifest records for a warehouse, beside
    the content hash and `params_sha256`, and never a part of `experiment_id`. It
    hashes the RESOLVED dose splits (the tokens `experiments.dose_splits` stores),
    so a respelling that resolves to the same tokens is the same build.

    Args:
        config: The member experiment's config.
    """
    consumed = {_INGEST_PATHS[0]: list(dose_splits(config))}
    blob = json.dumps(consumed, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _content_sha256(files: list[Path], *, root: Path) -> str:
    """Hash the bytes of every ingested source file (cheap change-detection).

    Ingested files are the small summary CSVs/parquet/JSON (KB-scale) — the heavy
    h5/TIFF stacks are never read here — so full-bytes hashing is affordable and
    is immune to the Samba stale-mtime gotcha (an mtime-only hash would miss a
    re-export that preserved the modified time).

    The identity is the ROOT-RELATIVE path, not the basename, because the
    directory components are semantic: `_path_tags` reads the split and the
    metric out of them and `_second_tag` the distance condition. Hashing the name
    alone meant an otherwise-unchanged summary MOVED between `rich/` and `poor/`
    hashed the same while the rebuilt rows carried a different `split` and
    `source_file` — the database read CURRENT and was wrong.
    Relative, never absolute: an absolute path would make the digest
    host-dependent, and `study status` runs on whichever machine is asking.
    """
    h = hashlib.sha256()
    for f in sorted(files):
        try:
            try:
                key = f.relative_to(root).as_posix()
            except ValueError:
                key = f.name
            h.update(key.encode("utf-8"))
            h.update(f.read_bytes())
        except OSError as exc:
            logger.warning("content hash: could not read %s: %s", f, exc)
    return h.hexdigest()


def _resolve_analysis_root(path: Path) -> Path | None:
    """Normalise a passed root to its ``Growth_rates_analysis`` directory.

    Accepts either the experiment directory (``.../<date>/``) or the analysis
    directory itself (``.../<date>/Growth_rates_analysis/``). Returns ``None`` if
    neither shape holds (no analysis dir → nothing to ingest).
    """
    path = path.expanduser()
    if path.name == ANALYSIS_DIR_NAME and path.is_dir():
        return path
    candidate = path / ANALYSIS_DIR_NAME
    if candidate.is_dir():
        return candidate
    return None


def _load_config(exp_dir: Path) -> dict[str, Any]:
    """The member's config through the one reader (``{}`` when absent or
    unreadable: provenance is best-effort)."""
    return member_config(exp_dir) or {}


def _read_verdict(analysis_root: Path) -> tuple[bool | None, str | None]:
    p = data_quality_verdict(analysis_root)
    if not p.exists():
        return None, None
    try:
        text = p.read_text()
        blob = json.loads(text)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not read verdict at %s: %s", p, exc)
        return None, None
    trustworthy = blob.get("trustworthy")
    return (bool(trustworthy) if trustworthy is not None else None), text


# ---------------------------------------------------------------------------
# File reading
# ---------------------------------------------------------------------------


def _read_frame(path: Path, spec: SourceSpec, levels: Sequence[str] = ()) -> Any:
    """Read one source file into a DataFrame (or ``None`` on failure/empty).

    ``levels`` names the columns that may hold a grouping level: a CSV's are read
    as the text written where pandas' inference would lose it (a level named
    ``NA``, ``None`` or ``TRUE``).
    """
    import pandas as pd

    try:
        if spec.kind == "parquet":
            df = pd.read_parquet(path)
        elif levels:
            df = read_csv_keeping_text(path, levels)
        else:
            df = pd.read_csv(path)
    except Exception as exc:  # noqa: BLE001 - besteffort: skip an unreadable source
        logger.warning("Skipping unreadable source %s: %s", path, exc)
        return None
    if df is None or df.empty:
        return None
    return df


def _path_tags(
    path: Path, analysis_root: Path, split_tokens: frozenset[str]
) -> tuple[str | None, str | None]:
    """``(split, sub)`` read off the directories between the analysis root and the file.

    ``split`` is the last directory component that names a known split (so a
    per-split output is never silently pooled with its siblings); ``sub`` is the
    first component below the analysis directory that is NOT the split — the
    metric folder in ``growth_model/<metric>/<split>/``.

    Reading ``path.parent.name`` for the metric, as before, returned the SPLIT on
    a split experiment: `growth_model/growth_rate/starveddrug/…` recorded
    ``model_metric = "starveddrug"``.
    """
    try:
        parts = path.relative_to(analysis_root).parts[:-1]
    except ValueError:
        return None, None
    inner = parts[1:]  # drop the analysis directory itself
    split = next((p for p in reversed(inner) if p in split_tokens), None)
    sub = next((p for p in inner if p != split), None)
    return split, sub


def _undecorated_stem(path: Path, split: str | None, scope: str | None) -> str:
    """The stem without its ``_<scope>_<split>`` decoration.

    Strip the split first, then the scope token before it: a scoped output is
    ``<name>_<metric>_<scope>_<split>``, and a tag parsed with the scope left on
    reads ``positive_only_whole_chamber`` — a metric no view knows. Removing an
    absent suffix is a no-op.
    """
    stem = path.stem
    if split:
        stem = stem.removesuffix(f"_{split}")
    if scope:
        stem = stem.removesuffix(scope_file_suffix(scope))
    return stem


def _second_tag(
    path: Path, spec: SourceSpec, split: str | None = None, scope: str | None = None
) -> str | None:
    """The spec's SECOND discriminator (`tag2_from`), read off the path.

    Deliberately simpler than `_stem_token`: it takes the directory or the stem
    literally rather than unwinding the naming history, because the only files
    that need two tags are the interface tables, which postdate every rename.
    The split suffix is still stripped — the stem is decorated the same way.
    """
    mode = spec.tag2_from or ""
    if mode == "dir_name":
        return path.parent.name or None
    if mode.startswith("stem_after_prefix:"):
        prefix = mode.split(":", 1)[1]
        stem = _undecorated_stem(path, split, scope)
        return stem.removeprefix(prefix) or None if stem.startswith(prefix) else None
    return None


def _stem_token(
    path: Path,
    spec: SourceSpec,
    sub: str | None = None,
    split: str | None = None,
    scope: str | None = None,
) -> str | None:
    """The discriminator a spec asks for, read off the path.

    The stem is DECORATED, not canonical: an analysis writes
    `<name>_<split>.csv` inside `<analysis>/<split>/`. The split is already known
    exactly — it came from the directory, which is where the database gets its
    own `split` column — so strip it before parsing rather than trying to guess
    which trailing token is a split. Without this,
    `singlecell_shape_summary_poor.csv` tags as view `shape_summary_poor` and
    `growth_rate_significance_summary_poor.csv` as metric `growth_rate_poor`:
    the rows still land, silently, under a tag nothing else uses.
    """
    stem = _undecorated_stem(path, split, scope)
    if spec.tag_from == "parent":
        # growth_model's metric is in the filename, after the descriptor
        # (`greulich_model_results_positive_only`), so read the stem first. A tree
        # written before 2026-08-03 has it as a DIRECTORY level, the fallback below.
        # That parent can also be the SPLIT, which is no metric and is rejected. A
        # metric missed here leaves `model_metric` NULL, and any query then pools the
        # positive-only and signed fits silently.
        marker = "greulich_model_results"
        if stem.startswith(f"{marker}_"):
            token = stem.removeprefix(f"{marker}_")
            if token:
                return token
        parent = sub if sub is not None else path.parent.name
        if parent in ("growth_model", ANALYSIS_DIR_NAME) or parent == split:
            return None
        return parent
    if spec.tag_from == "stem_prefix":
        # Current: "significance_summary_<token>" -> "<token>"; the metric
        # qualifier FOLLOWS the descriptor (2026-08-03 naming sweep).
        # Legacy: "<metric>_significance_summary" -> "<metric>" — every
        # experiment analysed before the sweep still has that spelling, so both
        # are read. Order matters: check the suffix form first, or a legacy stem
        # would fall through to returning the whole thing.
        marker = "_significance_summary"
        if stem.startswith(f"{marker.lstrip('_')}_"):
            # The warehouse names the DATA COLUMN, not the filename token: the
            # `metric` value must stay `growth_rate` / `growth_rate_all_windows`
            # so existing DBs and every query keep working across the rename.
            from friendchip.runners._helpers import METRIC_TOKENS

            token = stem.removeprefix(f"{marker.lstrip('_')}_")
            reverse = {v: k for k, v in METRIC_TOKENS.items()}
            return reverse.get(token, token) or None
        return stem.replace(marker, "") or None
    if spec.tag_from == "stem_view":
        # "singlecell_<view>_summary" -> "<view>"
        return stem.removeprefix("singlecell_").removesuffix("_summary") or None
    return None


#: Role SELECTORS, not factor names. `auto` asks the resolver to choose and
#: `none` asks it to pool deliberately; neither is a column in anyone's sample
#: sheet, so neither may be stored as the bound factor or compared to one.
_ROLE_SELECTORS = frozenset({"auto", "none", ""})


def _profile_roles(analysis_root: Path) -> dict[str, str] | None:
    """``factors.json``'s ``roles`` map verbatim, or ``None`` when there is none.

    ``None`` and ``{}`` are DIFFERENT answers, and keeping them apart is the
    whole reason this exists: no profile at all is SILENCE (the config is the
    only statement there is), while a profile that carries a role key is a
    STATEMENT about what the analysis used — including the statement that the
    role was unbound, which ``_helpers/factors._resolve_roles`` writes as JSON
    null for a deliberately-pooled analysis.

    A null flattens to ``""`` because both mean *unbound*; the distinction that
    matters here is present-versus-absent, not which falsy value it was.
    """
    profile = analysis_root / "factors.json"
    if not profile.is_file():
        return None
    try:
        blob = json.loads(profile.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("factors.json unreadable at %s: %s", profile, exc)
        return None
    roles = blob.get("roles") if isinstance(blob, Mapping) else None
    if not isinstance(roles, Mapping):
        return {}
    return {
        str(role): ("" if name is None else str(name).strip())
        for role, name in roles.items()
    }


def _bound_quantity(analysis_root: Path, factor: str) -> str:
    """The factor's name without its unit suffix, lower-cased — `Antibiotic_uM` → `antibiotic`.

    Runners name the emitted level column by `axis_slug`, which drops the unit; the
    profile's `factors[<name>].unit` says whether there is one to drop. Empty when the
    profile cannot say, and then only the full name is tried.
    """
    if not factor:
        return ""
    profile = analysis_root / "factors.json"
    try:
        entry = (
            json.loads(profile.read_text(encoding="utf-8")).get("factors") or {}
        ).get(factor) or {}
    except (OSError, ValueError):
        return ""
    unit = entry.get("unit") if isinstance(entry, dict) else None
    if unit and "_" in factor:
        # The quantity's token through the one door.
        return slug_for_factor_name(factor[: factor.rindex("_")])
    return ""


def _bound_factor(analysis_root: Path, role: str, config_value: Any) -> str:
    """The factor bound to ``role``: resolved profile first, config second.

    The profile records what the analysis ACTUALLY used; a config edited afterwards
    describes a different run. A role the profile NAMES is answered by the profile,
    bound or not. ``_resolve_roles`` writes JSON null for a role it pooled, so reading
    the config there would file a POOLED analysis under a factor named later. The config is read only when there is no readable profile, or when
    the profile predates the role.

    An unbound role gives a blank string. A selector (`auto`/`none`/blank) is never a
    factor name, so it gives blank too. ``_factors_long`` compares each factor NAME with
    this value, and a selector there would make ``is_group_by`` False on every row.
    """
    roles = _profile_roles(analysis_root)
    if roles is not None and role in roles:
        recorded = roles[role]
        return "" if recorded.lower() in _ROLE_SELECTORS else recorded
    literal = str(config_value or "").strip()
    return "" if literal.lower() in _ROLE_SELECTORS else literal


def _bound_dose_factor(
    analysis_root: Path, config: Mapping[str, Any] | None = None
) -> str | None:
    """The factor bound to the ``dose`` role, by the SAME precedence as
    ``_bound_factor``.

    It used to read the profile alone while ``experiments.dose_factor`` went
    through ``_bound_factor``, so the dose MERGE and the persisted metadata could
    name different factors for one experiment. One door now; the
    caller in ``_ingest_root`` hands it the already-resolved name so the two
    cannot drift at all.
    """
    section = (config or {}).get("analysis") if config else None
    section = section.get("factors") if isinstance(section, Mapping) else None
    literal = section.get("dose") if isinstance(section, Mapping) else None
    return _bound_factor(analysis_root, "dose", literal) or None


def _merge_cm(df: Any, analysis_root: Path, dose_factor: str | None = None) -> Any:
    """Merge the per-position DOSE level as ``cm``, plus every other factor.

    ``dose_factor`` is the binding ``_build_meta`` stored in
    ``experiments.dose_factor``. Pass it, so that the merge and the stored metadata
    agree BY CONSTRUCTION; ``None`` re-resolves through the same door.

    ``v_growth_by_dose`` groups by ``cm``, so whatever lands there is read as a drug
    dose. It is filled from the ``factors.csv`` column of the bound dose factor. With no
    bound dose there is no ``cm`` column: ``_try`` skips the dose view, and
    ``v_growth_by_factor`` answers the question on any axis. The other factors keep
    their own names, except one named ``cm``, which is reserved.

    ``cm_concentrations.csv`` is the fallback for a root with no readable
    ``factors.csv``. Never prefer it: on a current sample sheet its ``Cm`` column can
    hold another factor.
    """
    import pandas as pd

    if "position" not in df.columns:
        return df
    merged = df.drop(columns=[c for c in ("cm",) if c in df.columns], errors="ignore")

    factors_csv = analysis_root / "factors.csv"
    fac = None
    dose = None
    if factors_csv.exists():
        dose = (dose_factor or "").strip() or None
        if dose is None and dose_factor is None:
            dose = _bound_dose_factor(analysis_root, _load_config(analysis_root.parent))
        try:
            # Every factor column is a level, kept as the text written,
            # except the dose: `cm` stays the number every dose view computes on.
            fac = read_csv_keeping_text(
                factors_csv, exclude=("Pos", "position", *([dose] if dose else []))
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("factors.csv unreadable at %s: %s", factors_csv, exc)
            fac = None
        else:
            fac = fac.rename(columns={"Pos": "position"})
            if "position" not in fac.columns:
                fac = None

    if fac is None:
        # Pre-F2 root: the derived table is the only statement of the axis there
        # is. Read it rather than gate on it.
        cm_csv = analysis_root / "cm_concentrations.csv"
        # derived-table-fallback: a pre-F2 root carries no factors.csv/json.
        if not cm_csv.exists():
            return merged
        try:
            cm = pd.read_csv(cm_csv)
        except Exception as exc:  # noqa: BLE001 - besteffort
            logger.warning("cm_concentrations.csv unreadable at %s: %s", cm_csv, exc)
            return merged
        cm = cm.rename(columns={"Pos": "position", "Cm": "cm"})
        if "position" not in cm.columns or "cm" not in cm.columns:
            return merged
        return merged.merge(cm[["position", "cm"]], on="position", how="left")

    if dose and dose in fac.columns:
        merged = merged.merge(
            fac[["position", dose]].rename(columns={dose: "cm"}),
            on="position",
            how="left",
        )
    elif dose:
        logger.warning(
            "factors.json binds dose=%r but factors.csv at %s has no such column; "
            "leaving `cm` unset",
            dose,
            factors_csv,
        )
    else:
        logger.info(
            "No dose factor bound at %s — `cm` left unset (query the `factors` "
            "table / v_growth_by_factor for this experiment's own axis)",
            analysis_root,
        )

    # Every other factor the experiment carries, so a query can group by Medium /
    # Species / Replicate and not only by dose. A bare `cm`-named column is held
    # back: `cm` is the reserved dose column, populated above or not at all.
    have = {str(c).lower() for c in merged.columns} | {"cm"}
    keep = [c for c in fac.columns if c != "position" and str(c).lower() not in have]
    if not keep:
        return merged
    return merged.merge(fac[["position", *keep]], on="position", how="left")


def _normalise_cm(df: Any) -> Any:
    """Coerce the grouping-level column to ``cm``.

    ONLY for a genuine drug-dose axis. A factor-named column (``medium``,
    ``strain``, …) is left alone: renaming it to ``cm`` files a medium as a
    drug dose, which is the categorical-axis bug class landing in the
    warehouse rather than in a plot. Those axes are queried through the long
    ``factors`` table and ``v_growth_by_factor``, which is exactly why that table
    exists. Measured on the 2026-07-29 experiment, whose emitted tables carry ``medium``.
    """
    legacy = ("cm_concentration", "chloramphenicol_concentration")
    if "cm" in df.columns:
        return df.drop(columns=[c for c in legacy if c in df.columns], errors="ignore")
    for src in legacy:
        if src in df.columns:
            return df.rename(columns={src: "cm"}).drop(
                columns=[c for c in legacy if c != src and c in df.columns],
                errors="ignore",
            )
    return df


#: The factor-neutral name every measure table carries its grouping level under,
#: matching `factors.level` and `_helpers/factors.LEVEL_COLUMN`. This is the one
#: column a cross-experiment view may name, because it is the only one whose
#: spelling does not depend on which factor the experiment happens to vary.
LEVEL_OUT_COLUMN = "level"

#: The reserved dose column and the legacy spellings `_normalise_cm` folds into it.
_DOSE_COLUMNS = frozenset(
    {"cm", "cm_conc", "cm_concentration", "chloramphenicol_concentration"}
)

#: Pre-split length column names → the one name the warehouse stores.
#: λ used to name three different quantities; the two LENGTHS were both written
#: as ``lambda_microns`` by different runners, so a mixed-vintage DB would carry
#: one column holding a screening length for some experiments and a correlation
#: length for others. Normalise at ingest, the same discipline as ``cm``.
_LENGTH_ALIASES = {
    "interaction_model": {
        "lambda_microns": "screening_length_um",
        "lambda_se": "screening_length_se",
        "lambda_weighted": "screening_length_weighted",
    },
}

#: The `radius_interaction_index` metrics of the radius stage's retired analyses:
#: the correlation length xi and its fit R², the strain-mixing index, and (below)
#: the interaction matrix and time lag. A member not re-analysed
#: since still holds them in its index; they are not ingested, so the warehouse
#: carries the current analyses only.
RETIRED_INDEX_METRICS: frozenset[str] = frozenset(
    {
        "correlation_length_um",
        "fit_r_squared",
        "assortment_index",
    }
)
#: Their metric families named by prefix: the interaction matrix's
#: `a3_spearman_neighbour_<channel>` and the time lag's `a5_spearman_lag<L>`.
RETIRED_INDEX_METRIC_PREFIXES: tuple[str, ...] = (
    "a3_spearman_neighbour_",
    "a5_spearman_lag",
)


def _without_retired_index_metrics(df: Any) -> Any:
    """``df`` without the rows of a retired analysis' interaction-index metric.

    Args:
        df: One member's ``interaction_index`` table, long format with a
            ``metric`` column; a table without one is returned unchanged.
    """
    if "metric" not in getattr(df, "columns", ()):
        return df
    metric = df["metric"].astype("string")
    retired = metric.isin(RETIRED_INDEX_METRICS) | metric.str.startswith(
        RETIRED_INDEX_METRIC_PREFIXES
    ).fillna(False)
    return df[~retired.astype(bool)]


def _normalise_lengths(df: Any, kind: str) -> Any:
    """Rename a table's legacy ``lambda_*`` length columns to their real names.

    ``kind`` decides WHICH length the old column held — the name alone cannot
    say, which is the whole reason for the rename.
    """
    aliases = _LENGTH_ALIASES.get(kind, {})
    renames = {
        old: new
        for old, new in aliases.items()
        if old in getattr(df, "columns", ()) and new not in df.columns
    }
    return df.rename(columns=renames) if renames else df


def _level_candidates(meta: ExperimentMeta) -> tuple[str, ...]:
    """Names the grouping level may be written under, most specific first.

    The emitted column is named after the experiment's OWN bound factor
    (`species`, `medium`, …) — `_helpers/factors.axis_column`'s discipline — so
    no fixed name can find it. `experiments.group_by_factor` records the binding,
    which is what makes this resolvable at all. `cm` comes last because
    `_normalise_cm` has already folded the legacy spellings into it, so by the
    time we look it is the Cm axis's canonical name.
    """
    from friendchip.runners._helpers.factors import (
        LEGACY_LEVEL_COLUMNS,
        LEVEL_COLUMN,
    )

    axis = (meta.group_by_factor or "").strip()
    # The raw lower-cased name (the wide merged `factors.csv` column) and the factor's
    # token through the one door, which also drops a unit suffix (a
    # hand-rolled slugifier here disagreed with `axis_column` on any name with
    # punctuation).
    slug = axis.lower()
    token = slug_for_factor_name(axis) if axis else ""
    # `quantity` is the unit-stripped slug (`antibiotic` for `Antibiotic_uM`): the
    # per-position tables (`depth_profiles`, `depth_correlations`) write it, and
    # `cm_conc` is the interface tables' spelling. Without these two, every
    # Cm-axis experiment's rows in those tables carried a NULL level — 73 057 of
    # 79 228 depth-profile rows and every interface row on the corpus, found
    # 2026-09-13 when the study explorer filtered on level and drew nothing.
    return tuple(
        dict.fromkeys(
            n
            for n in (
                slug,
                token,
                meta.group_by_quantity,
                LEVEL_COLUMN,
                "cm",
                "cm_conc",
                *LEGACY_LEVEL_COLUMNS,
            )
            if n
        )
    )


def _normalise_level(df: Any, meta: ExperimentMeta) -> Any:
    """Add the canonical, factor-neutral ``level`` column (TEXT) to a table.

    Per-(channel, level) tables carry no ``position`` to join ``factors`` on, but do
    carry the level under the bound factor's slug; one name lets views group by the
    axis without knowing what it is called. Kept beside the source column and ``cm``,
    stored as text (coercing levels is the documented bug class); all NULL when ungrouped.

    """
    import pandas as pd

    if LEVEL_OUT_COLUMN in df.columns:
        return df
    lower = {str(c).lower(): c for c in df.columns}
    for name in _level_candidates(meta):
        src = lower.get(name)
        if src is not None:
            df[LEVEL_OUT_COLUMN] = df[src].astype("string")
            return df
    df[LEVEL_OUT_COLUMN] = pd.Series([pd.NA] * len(df), dtype="string")
    return df


def _division_verdict_as_text(df: Any) -> Any:
    """``df`` with `DIVISION_VERDICT_COLUMNS` as text, added empty where absent."""
    import pandas as pd

    out = df.copy()
    for column in DIVISION_VERDICT_COLUMNS:
        if column not in out.columns:
            out[column] = pd.Series(pd.NA, index=out.index, dtype="string")
            continue
        out[column] = (
            out[column]
            .map(lambda v: pd.NA if pd.isna(v) or str(v) == "" else str(v))
            .astype("string")
        )
    return out


def _augment(df: Any, meta: ExperimentMeta) -> Any:
    """Prepend provenance keys and normalise the Cm and level columns."""
    df = _normalise_level(_normalise_cm(df.copy()), meta)
    # A per-experiment output should never already carry these — drop if it does.
    df = df.drop(
        columns=[
            c for c in ("experiment_id", "date", "strain_condition") if c in df.columns
        ],
        errors="ignore",
    )
    df.insert(0, "strain_condition", meta.strain_condition)
    df.insert(0, "date", meta.date)
    df.insert(0, "experiment_id", meta.experiment_id)
    return df


def _factors_long(analysis_root: Path, meta: ExperimentMeta) -> Any:
    """``factors.csv`` as LONG rows: (experiment_id, position, factor, level).

    The wide merge in ``_merge_cm`` puts each factor in its own column, which is
    only queryable if you already know the column name — and the name is
    per-experiment (`Medium` here, `Species` there, `Cm` elsewhere). A
    cross-experiment view cannot reference any of them.

    Long form fixes that: one shape for every experiment, so `WHERE factor =
    'Medium'` or a join on the experiment's own bound axis works uniformly. Kept
    ALONGSIDE the wide columns rather than replacing them — within a single
    experiment the wide form is the convenient one.
    """
    path = analysis_root / "factors.csv"
    if not path.exists():
        return None
    try:
        # Every factor column is a level: kept as the text written.
        fac = read_csv_keeping_text(path, exclude=("Pos", "position"))
    except Exception as exc:  # noqa: BLE001 - besteffort: never abort a build
        logger.warning("factors.csv unreadable at %s: %s", path, exc)
        return None
    fac = fac.rename(columns={"Pos": "position"})
    if "position" not in fac.columns:
        return None
    value_cols = [c for c in fac.columns if c != "position"]
    if not value_cols:
        return None
    long = fac.melt(
        id_vars=["position"],
        value_vars=value_cols,
        var_name="factor",
        value_name="level",
    )
    # Levels stay STRINGS on purpose: an axis may be categorical, and coercing is
    # the categorical-axis bug class. A numeric axis can be cast at query
    # time (TRY_CAST(level AS DOUBLE)); the reverse is not recoverable.
    # Missing is decided BEFORE the cast: a level spelt ``NA``, ``None`` or ``nan``
    # is a level, and only a blank cell is not one.
    long = long[long["level"].notna()]
    long["level"] = long["level"].astype(str)
    long = long[long["level"].str.strip().ne("")]
    long.insert(0, "experiment_id", meta.experiment_id)
    long["date"] = meta.date
    long["strain_condition"] = meta.strain_condition
    long["is_group_by"] = long["factor"] == meta.group_by_factor
    long["is_dose"] = long["factor"] == meta.dose_factor
    return long.reset_index(drop=True)


def _known_split_tokens(analysis_root: Path) -> frozenset[str]:
    """Sanitised split labels this experiment DECLARES or produced — both.

    Observed: the per-split ``growth_data_<split>.csv`` files ``growth_analysis``
    writes. Declared: ``splits.split_ranges`` in the experiment's own config.

    The two are RECONCILED, not tried in turn. The config used to be consulted
    only when NO marker existed at all, so a partial or mixed-vintage output set
    — `rich` exported, `poor` not yet — presented a non-empty marker set as
    complete. `_path_tags` then failed to recognise `depth_analysis/poor/`, and
    `_ingest_root` overwrote those rows' `split` with NULL: the very bucket a
    genuinely UNSPLIT experiment lands in, so the medium identity of available
    downstream rows was lost silently.
    """
    from friendchip.io.splits import sanitize_split_label

    observed = {
        sanitize_split_label(p.stem.removeprefix("growth_data_"))
        for p in growth_data_split_csvs(analysis_root)
    }
    from friendchip.runners._helpers import _resolve_split_ranges

    cfg = _load_config(analysis_root.parent)
    # An entry without a valid range is no split to any runner.
    declared = {
        sanitize_split_label(n)
        for n, _s, _e in _resolve_split_ranges(cfg, refuse_collisions=False)
    }
    observed = {t for t in observed if t}
    declared = {t for t in declared if t}
    unproduced = sorted(declared - observed)
    if observed and unproduced:
        # Not a failure — a split may simply not have been analysed yet. It is
        # named so a reader can tell "declared but not produced" from "not a
        # split", which is exactly what the NULL bucket could not say.
        logger.info(
            "%s: split(s) %s are declared in the config but have no "
            "growth_data_<split>.csv; their downstream outputs are still "
            "attributed to them",
            analysis_root,
            ", ".join(unproduced),
        )
    return frozenset(observed | declared)


def _distribution_rows(df: Any, scopes: Sequence[str], channels: set[str]) -> Any:
    """One growth-violin table under the warehouse's own column names.

    ``cells`` becomes ``scope`` and ``split_label`` ``split``; a row of a scope
    ``growth_analysis`` no longer records goes, as every other table's folder of
    such a scope is not read. ``position`` becomes its number, which is what the
    other tables join on. ``channel`` holds the violin's group, ``<channel>-<cell
    type>`` on a plate mixing orientations: it is kept as ``cell_group`` beside
    the channel itself, as `growth_time` has it.
    """
    df = df.rename(columns={"cells": SCOPE_COLUMN, "split_label": "split"})
    df = df[df[SCOPE_COLUMN].isin(scopes)].copy()
    df["position"] = position_numbers(df["position"]).astype("Int64")
    groups = df["channel"].astype(str)
    by_length = sorted(channels, key=len, reverse=True)
    of = {
        g: next((c for c in by_length if g == c or g.startswith(f"{c}-")), g)
        for g in groups.unique()
    }
    df["cell_group"] = groups
    df["channel"] = groups.map(of)
    return df


#: The config section whose `selected_splits` names folders an analysis directory
#: is written under beside the declared splits, as `growth_time_files` reads
#: `growth_time_analysis`'s for the aggregate. `significance/` and
#: `growth_model/` take their splits from the growth table's `split_label`
#: column, which follows `growth_analysis.selected_splits`. The other per-split
#: analyses (single_cell, interaction_model, lineage_selection) ask
#: `analysis_split_run_order` with no selection: they write the declared splits only.
_SPLIT_SELECTION_SECTIONS = {
    # The scope table holds every split in its body (`undeclared_split_rows`).
    "growth_data.csv": "growth_analysis",
    "time_analysis": "growth_time_analysis",
    "depth_analysis": "growth_analysis",
    "significance": "growth_analysis",
    "growth_model": "growth_analysis",
    "radius_analysis": "growth_radius_analysis",
}


def _kept_split_tokens(
    config: Mapping[str, Any], analysis: str
) -> frozenset[str] | None:
    """The tokens of the split folders one analysis directory is read from,
    never its root (an unsplit run's flat files), a selection naming the root
    included; ``None`` when ``splits.split_ranges`` declares no
    split, so every file is read.

    The one rule, `kept_split_tokens`, the aggregate's time course
    (`growth_time_files`) also reads, on the section whose
    ``selected_splits`` the analysis follows (`_SPLIT_SELECTION_SECTIONS`).
    """
    from friendchip.runners._helpers import kept_split_tokens

    return kept_split_tokens(config, _SPLIT_SELECTION_SECTIONS.get(analysis, ""))


def _rows_left_out(table: Path, analysis_root: Path, splits: list[str]) -> set[str]:
    """How `experiments.stale_split_outputs` names the rows of each undeclared
    split one body table had left out: ``<table> (rows of split <label>)``,
    relative to the analysis root."""
    rel = table.relative_to(analysis_root).as_posix()
    return {f"{rel} (rows of split {label})" for label in splits}


def _in_split_folder(path: Path, base: Path) -> bool:
    """Whether *path* is in a split's folder of its analysis: the first folder below
    the analysis directory, whose name every file of a split ends in."""
    inner = path.relative_to(base).parts[1:-1]
    return bool(inner) and path.stem.endswith(f"_{inner[0]}")


def _spec_files(
    analysis_root: Path, spec: SourceSpec, scope: str, config: Mapping[str, Any]
) -> tuple[Path, list[Path], set[str]]:
    """``(base, files, stale)``: one spec's files under one scope, less an earlier
    run's.

    ``stale`` names the directories of the files left out, relative to the analysis root. `**/` in a source pattern also matches the analysis directory's own
    root, and the folder of a split the config no longer declares. While splits are
    declared, a file is therefore read only when a directory between the analysis
    directory and it is a kept split (`_kept_split_tokens`). A structural directory
    below the split (`<split>/distance/<condition>/`) needs no special case. With no
    split declared every file is read, unless the unsplit run's own files stand beside
    split folders: the splits were removed, and those are an earlier run's.

    A table holding every split in its body (`split_in_body`) sits at the root by
    contract and is always read.

    This is the one door for `_candidate_files` and `_ingest_root`, so the freshness
    fingerprint names exactly what the build reads.
    """
    from friendchip.io.splits import sanitize_split_label

    base, files = scoped_glob(analysis_root, spec.rel, scope)
    tokens = (
        None
        if spec.split_in_body
        else _kept_split_tokens(config, spec.rel.split("/", 1)[0])
    )
    if tokens is None:
        from friendchip.runners._helpers import splits_were_removed

        old = [f for f in files if _in_split_folder(f, base)]
        if (
            spec.split_in_body
            or not old
            or len(old) == len(files)
            or not splits_were_removed(config)
        ):
            return base, files, set()
        gone = {f.parent.relative_to(analysis_root).as_posix() for f in old}
        return base, [f for f in files if f not in set(old)], gone
    kept: list[Path] = []
    stale: set[str] = set()
    for f in files:
        inner = f.relative_to(base).parts[1:-1]  # below the analysis directory
        if any(sanitize_split_label(p) in tokens for p in inner):
            kept.append(f)
        else:
            stale.add(f.parent.relative_to(analysis_root).as_posix())
    return base, kept, stale


def _current_courses(
    analysis_root: Path, files: list[Path]
) -> tuple[list[Path], dict[str, str]]:
    """The time-course files still of the tracking on disk, and why each other
    folder is left out (`current_time_files`)."""
    kept, refused = current_time_files(analysis_root.parent, [(None, f) for f in files])
    return [f for _split, f in kept], refused


def _candidate_files(analysis_root: Path, *, as_built: bool = False) -> list[Path]:
    """Every file `_ingest_root` would read under one analysis root.

    With ``as_built`` (the build's own record) the time courses it leaves out as
    another tracking's are not listed; `study status` lists them, so a database
    built without them reads stale until they are drawn again.

    Listed WITHOUT reading, so `friendchip study status` can fingerprint a
    member exactly as the build did — the content hash covers this list on both
    sides, or a status check and a build could disagree about the same bytes.
    """
    files: list[Path] = []
    # List every file the build CONSUMES, not only the ones it turns into
    # rows. `factors.json` binds the roles (`_profile_roles`),
    # `cm_concentrations.csv` is the legacy dose fallback (`_merge_cm`), and the
    # data-quality verdict sets `experiments.dq_trustworthy`, which the growth views
    # FILTER on. A file left out here can change while the database still reads CURRENT,
    # and the params digest covers only the config. `study.database_fingerprint` calls
    # this same function, so both sides agree.
    for scope in scopes_available(analysis_root):
        # The warehouse ingests rows verbatim and carries the gate as the
        # `below_min_cells` column (`_sparse_flag`, through drop_sparse_channels);
        # the views it averages hold fit outputs, not rates.
        gd = growth_data_csv(analysis_root, scope)
        if gd.exists():
            files.append(gd)
    files.append(analysis_root / SCOPE_RECORD_NAME)
    # `CELL_IDENTITY_RECORD` is what `member_cell_identity` reads first (the
    # sheet only when it is absent): it sets `channel_organisms`, `cell_identity`
    # and the roles behind `partner_below_min_cells`. Unlisted, a record that
    # changed alone left the database CURRENT.
    for name in (
        "factors.csv",
        "factors.json",
        "cm_concentrations.csv",
        CELL_IDENTITY_RECORD,
    ):
        f = analysis_root / name
        if f.exists():
            files.append(f)
    # The QC verdict through the same door `_read_verdict` uses, so the
    # fingerprint follows it into `whole_chamber/`.
    verdict = data_quality_verdict(analysis_root)
    if verdict.exists():
        files.append(verdict)
    # `_known_split_tokens` reads these FILENAMES (not their contents) to decide
    # which split every ingested row is tagged with, so adding or renaming one
    # changes the attribution. They were consumed and unlisted, which is the same
    # freshness gap closed for factors.json.
    files.extend(growth_data_split_csvs(analysis_root))
    config = _load_config(analysis_root.parent)
    for spec in SOURCE_SPECS:
        # The same door `_ingest_root` reads through, so the fingerprint names
        # exactly the files the build consumes (every scope since the warehouse's
        # scope column), an earlier run's split
        # outputs left out as the build leaves them.
        for scope in scopes_available(analysis_root):
            found = _spec_files(analysis_root, spec, scope, config)[1]
            if as_built and spec.table == "growth_time":
                found, _refused = _current_courses(analysis_root, found)
            files.extend(found)
    # The SAMPLE SHEET, which lives one level up. It is consumed — it is the only
    # statement of which strain is on which channel (`channel_organisms`) and it
    # feeds `experiment_group` — so an edit to it changes what the build writes.
    # The same freshness gap was closed for `factors.json` and for the
    # split markers: a consumed-but-unlisted input means the fingerprint
    # cannot see it move, and the database stays CURRENT describing a sheet that has
    # changed.
    for name in SAMPLE_SHEET_NAMES:
        sheet = analysis_root.parent / name
        if sheet.exists():
            files.append(sheet)
    # The acquisition clock `growth_time.hours` is read from: a
    # re-export that re-times the frames changes what the build writes. Under
    # the member's own TIFF root, as `growth_time_clock` reads it.
    frame_times = member_tiff_root(analysis_root.parent) / FRAME_TIMES_NAME
    if frame_times.exists():
        files.append(frame_times)
    return files


def _sparse_flag(df: Any, min_cells: float) -> Any:
    """`below_min_cells` for each row of one experiment's growth table.

    Decided by `drop_sparse_channels` — the runners' one door — so the flag and
    the rows the runners leave out cannot disagree: TRUE for a row it drops,
    FALSE for one it keeps, NULL where the count is missing (it keeps those as
    unmeasured, and a flag must not claim a judgement it did not make). A table
    without the column gets NULL throughout: the gate could not run. Measured on
    a co-culture experiment of 2026-08-27, drug split: Pos02 mCherry at 2
    cells/frame moved its pairing's mCherry Cm-0 mean over four acquisitions 0.057 →
    0.077 h⁻¹ in every view that kept it.
    """
    import pandas as pd

    flag = pd.Series(pd.NA, index=df.index, dtype="boolean")
    if SPARSE_CHANNEL_COLUMN not in df.columns:
        return flag
    counts = pd.to_numeric(df[SPARSE_CHANNEL_COLUMN], errors="coerce")
    measured = counts.notna()
    flag[measured] = False
    # The COUNT alone: a declared position is its own column (`declared_excluded`),
    # so it must not also read as sparse here.
    verdict = drop_sparse_channels(
        df.assign(**{SPARSE_CHANNEL_COLUMN: counts}), count_only_gate(min_cells)
    )
    if verdict.dropped:
        flag[~df.index.isin(verdict.kept.index)] = True
    return flag


def _partner_flag(df: Any, meta: ExperimentMeta) -> Any:
    """`partner_below_min_cells` for each row of one experiment's growth table: the coupled gate's verdict, through the same door the runners
    use (`drop_sparse_channels` on a `pair_gate`), reporting the rows it took out
    ONLY because their partner is below the gate. TRUE there; NULL where the pair
    was judged but the partner's count is unknown; FALSE otherwise, which includes
    "not judged" (no dose split declared, a split outside the declaration, no
    pair) as well as "judged and fine". A DECLARED chamber is FALSE here too: the
    declaration wins, as in the runners, and it has its own column
    (`declared_excluded`). The count itself is the other column (`_sparse_flag`)."""
    import pandas as pd

    flag = pd.Series(pd.NA, index=df.index, dtype="boolean")
    if SPARSE_CHANNEL_COLUMN not in df.columns:
        return flag
    flag[:] = False
    counts = pd.to_numeric(df[SPARSE_CHANNEL_COLUMN], errors="coerce")
    gate = pair_gate(
        meta.min_cells_per_frame,
        roles_of_identity_rows(meta.cell_identity_rows),
        meta.dose_splits,
        meta.excluded_positions,
    )
    verdict = drop_sparse_channels(df.assign(**{SPARSE_CHANNEL_COLUMN: counts}), gate)
    # NULL where the partner's count is unknown (NaN, or the partner has no row)
    # inside a dose split: the gate could not judge, and a flag must not claim a
    # judgement it did not make - `_sparse_flag` is NULL on a missing count too.
    # The views read `IS NOT TRUE`, so NULL and FALSE keep the same rows.
    if verdict.partner_unjudged_rows is not None:
        flag[df.index.isin(verdict.partner_unjudged_rows)] = pd.NA
    if verdict.coupled_rows is not None:
        flag[df.index.isin(verdict.coupled_rows)] = True
    return flag


def _ingest_root(analysis_root: Path, meta: ExperimentMeta) -> dict[str, Any]:
    """Read every known output under one analysis root → {table: DataFrame}."""
    import pandas as pd

    tables: dict[str, Any] = {}
    seen_files: list[Path] = []
    # The columns a level may sit in, read as text where pandas would re-type it;
    # the reserved dose names stay numbers, as every dose view computes on them.
    level_columns = tuple(
        c
        for c in (*_level_candidates(meta), "reference_level")
        if c not in _DOSE_COLUMNS
    )

    # Every scope growth_analysis wrote, one row set each under
    # `scope` — never pooled: every view groups or filters by it.
    config = _load_config(analysis_root.parent)
    stale: set[str] = set()
    gd_frames = []
    for scope in scopes_available(analysis_root):
        gd = growth_data_csv(analysis_root, scope)
        if not gd.exists():
            continue
        df = _read_frame(
            gd, SourceSpec("growth_data", "growth_data.csv"), level_columns
        )
        if df is None:
            continue
        df, left_out = undeclared_split_rows(
            df, config, _SPLIT_SELECTION_SECTIONS["growth_data.csv"], "split_label"
        )
        stale |= _rows_left_out(gd, analysis_root, left_out)
        df[SCOPE_COLUMN] = scope
        gd_frames.append(df)
        seen_files.append(gd)
    if gd_frames:
        df = pd.concat(gd_frames, ignore_index=True)
        df = _merge_cm(df, analysis_root, meta.dose_factor)
        df[SPARSE_FLAG_COLUMN] = _sparse_flag(df, meta.min_cells_per_frame)
        df[PARTNER_FLAG_COLUMN] = _partner_flag(df, meta)
        # The member's CURRENT declaration, re-stamped over whatever its table
        # was analysed under.
        df = stamp_declared_exclusions(df, meta.excluded_positions)
        df[DECLARED_FLAG_COLUMN] = df[DECLARED_FLAG_COLUMN].astype("boolean")
        tables["growth_data"] = _augment(df, meta)

    fac_long = _factors_long(analysis_root, meta)
    if fac_long is not None and not fac_long.empty:
        tables["factors"] = fac_long
        seen_files.append(analysis_root / "factors.csv")

    split_tokens = _known_split_tokens(analysis_root)
    growth_channels = (
        {str(c) for c in tables["growth_data"]["channel"].dropna().unique()}
        if "growth_data" in tables and "channel" in tables["growth_data"].columns
        else set()
    )
    for spec in SOURCE_SPECS:
        frames: list[Any] = []
        kind = "interaction_model" if spec.table == "interaction_model_fits" else ""
        # Every scope's outputs (`<scope>/<analysis>/…`), tagged `scope`;
        # a pre-scope root copy is never read, nor, while splits
        # are declared, an earlier run's flat or undeclared-split files.
        matched = []
        # A folder only the analysis' selection names is a split as well, so it
        # is tagged with its token, never NULL (`_path_tags`).
        kept = _kept_split_tokens(config, spec.rel.split("/", 1)[0])
        tag_tokens = split_tokens | kept if kept is not None else split_tokens
        for scope in scopes_available(analysis_root):
            base, files, left_out = _spec_files(analysis_root, spec, scope, config)
            if spec.table == "growth_time":
                files, refused = _current_courses(analysis_root, files)
                meta.refused_time_courses.update(refused)
            matched += [(scope, base, f) for f in files]
            stale |= left_out
        for scope, base, f in matched:
            fr = _read_frame(f, spec, level_columns)
            if fr is not None and spec.table == "radius_interaction_index":
                fr = _without_retired_index_metrics(fr)
            if fr is None or fr.empty:
                continue
            fr = fr.copy()
            if spec.scope_in_body:
                fr = _distribution_rows(
                    fr, scopes_available(analysis_root), growth_channels
                )
            fr["source_file"] = str(f)
            # The split MUST travel with the rows. Recursing into per-split
            # subdirectories without it would concatenate three sequential media
            # into one table with no way to tell them apart — quietly worse than
            # the flat patterns that ingested nothing.
            split, sub = _path_tags(f, base, tag_tokens)
            if spec.split_in_body and "split" in fr.columns:
                from friendchip.io.splits import split_label_or_none

                fr["split"] = [
                    None if pd.isna(s) else split_label_or_none(str(s))
                    for s in fr["split"]
                ]
                fr, left_out = undeclared_split_rows(
                    fr,
                    config,
                    _SPLIT_SELECTION_SECTIONS.get(spec.rel.split("/", 1)[0], ""),
                    "split",
                )
                stale |= _rows_left_out(f, analysis_root, left_out)
            else:
                fr["split"] = split
            if spec.tag_col is not None:
                fr[spec.tag_col] = _stem_token(f, spec, sub, split, scope)
            if spec.tag2_col is not None:
                fr[spec.tag2_col] = _second_tag(f, spec, split, scope)
            if spec.table == "growth_time":
                fr = growth_time_tags(fr, f, split, scope, growth_channels)
                if fr is None:
                    continue
            # The legacy radius-movie interface tables (whole chamber only) carry
            # their OWN `scope` column (chamber / interface); left as it is until
            # study_explore's interface rework retires them.
            if SCOPE_COLUMN not in fr.columns:
                fr[SCOPE_COLUMN] = scope
            # NORMALISE EACH SOURCE BEFORE THE UNION, never after it. The normalisers
            # ask whether the canonical column already exists. After `pd.concat` one
            # current file would answer for the WHOLE family, and the legacy files'
            # length and level columns would stay unread, NULL in the
            # warehouse. Inside ONE file the canonical column wins and the
            # alias is preserved untouched.
            fr = _normalise_lengths(_normalise_level(_normalise_cm(fr), meta), kind)
            frames.append(fr)
            seen_files.append(f)
        if frames:
            combined = pd.concat(frames, ignore_index=True)
            if spec.table == "growth_time":
                # The table carries no level: the position's, through the same
                # merge `growth_data` gets it from, then the member's clock. The
                # per-file normalisation above found no level and wrote an
                # all-NULL one, which `_augment` would keep: drop it first.
                if (
                    LEVEL_OUT_COLUMN in combined
                    and combined[LEVEL_OUT_COLUMN].isna().all()
                ):
                    combined = combined.drop(columns=[LEVEL_OUT_COLUMN])
                combined = growth_time_clock(
                    _merge_cm(combined, analysis_root, meta.dose_factor),
                    analysis_root.parent,
                    _load_config(analysis_root.parent),
                )
            if spec.table == "lineage_selection":
                combined = _division_verdict_as_text(combined)
            tables[spec.table] = _augment(combined, meta)

    meta.source_files = [str(f) for f in seen_files]
    meta.stale_split_outputs = sorted(stale)
    # Hash the CANDIDATE list, not what happened to parse: an unreadable file is
    # still content, and `study status` hashes the same list.
    meta.content_sha256 = _content_sha256(
        _candidate_files(analysis_root, as_built=True), root=analysis_root
    )
    return tables


def _build_meta(exp_dir: Path, analysis_root: Path) -> ExperimentMeta:
    config = _load_config(exp_dir)
    params = _params_sha256(config)
    # Identity comes from the path, so under "Work locally" staging it must come from
    # the ORIGIN, or a staged and a copied-back ingest hash to two experiments and never
    # dedup. Keyed on `origin_directory` being SET: an unstaged experiment reads its
    # ACTUAL location, not the `source_directory` its config records (stale on move).
    staged_origin = origin_directory(config)
    identity = Path(staged_origin) if staged_origin else exp_dir
    date = identity.name
    strain_condition = identity.parent.name
    # THE INSTRUMENT IS PART OF THE IDENTITY. The same pair imaged on one
    # date on both microscopes is supported input, and without the instrument
    # both hash to ONE experiment_id. `_create_table` adds no primary key, so both rows
    # would enter `experiments` and every join would give each growth value to BOTH
    # microscopes. Read it from `identity`, not the physical path, so a staged
    # experiment keeps its origin's instrument, as date and pair do.
    microscope = microscope_of(identity, config)
    experiment_id = hashlib.sha1(
        f"{microscope}/{strain_condition}/{date}/{params}".encode()
    ).hexdigest()
    dq_trustworthy, dq_verdict = _read_verdict(analysis_root)
    report_version, commit, commit_dirty = producing_checkout(
        exp_dir, "growth_analysis", config
    )
    version = report_version or str(
        config.get("friendchip_version") or _friendchip_version
    )
    fac_cfg = config.get("analysis")
    fac_cfg = fac_cfg.get("factors") if isinstance(fac_cfg, dict) else None
    fac_cfg = fac_cfg if isinstance(fac_cfg, dict) else {}
    # Resolved once; two fields read it.
    group_by_factor = _bound_factor(analysis_root, "group_by", fac_cfg.get("group_by"))
    # The member's identity: the record its analyses wrote, else its sheet now.
    _identity, _ = member_cell_identity(exp_dir, dict(config), analysis_root)
    _identity_rows = identity_rows(_identity)
    return ExperimentMeta(
        experiment_id=experiment_id,
        date=date,
        strain_condition=strain_condition,
        analysis_root=str(analysis_root),
        physical_analysis_root=os.path.realpath(analysis_root),
        params_sha256=params,
        friendchip_version=version,
        pixel_size_um=_resolve_pixel_size_um(config),
        dq_trustworthy=dq_trustworthy,
        dq_verdict_json=dq_verdict,
        n_positions=0,  # filled from growth_data below
        content_sha256="",  # filled by _ingest_root
        ingested_at=datetime.now(UTC).isoformat(),
        group_by_factor=group_by_factor,
        dose_factor=_bound_factor(analysis_root, "dose", fac_cfg.get("dose")),
        microscope=microscope,
        group_by_quantity=_bound_quantity(analysis_root, group_by_factor),
        # The sheet lives where the data is (`exp_dir`, the staged copy under
        # "Work locally"); the folder name is the ORIGIN's, like the rest of the
        # identity.
        experiment_group=_experiment_group(exp_dir, config, strain_condition),
        channel_organisms=_channel_organisms(_identity_rows),
        cell_identity_rows=_identity_rows,
        min_cells_per_frame=min_cells_per_frame(config),
        dose_splits=dose_splits(config),
        analysis_params_sha256=_analysis_params_sha256(config),
        ingest_params_sha256=_ingest_params_sha256(config),
        excluded_positions=_declared_or_refuse(config, exp_dir),
        figure_colours=member_figure_colours(config, analysis_root),
        friendchip_commit=commit,
        friendchip_commit_dirty=commit_dirty,
    )


def _declared_or_refuse(config: Mapping[str, Any], exp_dir: Path) -> dict[int, str]:
    """The member's declared exclusions, or a ValueError naming the member: a
    declaration the build cannot read is refused, never treated as none."""
    try:
        return declared_exclusions(config)
    except DeclaredExclusionError as exc:
        raise ValueError(f"{exp_dir}: {exc}") from exc


def _channel_organisms(rows: list[dict[str, Any]]) -> dict[str, tuple[str, ...]]:
    """``{channel: (strain, role, culture, label, colour)}`` for the whole experiment,
    from the member's identity rows (`identity_rows`).

    Per POSITION on disk — one study's experiments mix cultures
    within one acquisition — but the warehouse's grain is the acquisition, so a
    channel whose identity is NOT the same at every position that declares it
    is dropped rather than resolved to the majority. A reader is then told
    "unknown" for that channel, which is true, instead of one position's strain
    standing in for another's; the per-position answer is in `cell_identity`.
    """
    by_channel: dict[str, set[tuple[str, ...]]] = {}
    for row in rows:
        by_channel.setdefault(row["channel"], set()).add(
            tuple(
                row[c]
                for c in (
                    "identity_strain",
                    "identity_role",
                    "identity_culture",
                    "identity_label",
                    "identity_colour",
                )
            )
        )
    return {
        channel: next(iter(values))
        for channel, values in by_channel.items()
        if len(values) == 1
    }


# ---------------------------------------------------------------------------
# DuckDB assembly
# ---------------------------------------------------------------------------


def _table_columns(con: Any, table: str) -> set[str]:
    rows = con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = ?",
        [table],
    ).fetchall()
    return {r[0] for r in rows}


def _text_where_mixed(df: Any) -> Any:
    """``df`` with every object column that mixes text and non-text values as text.

    A pooled column can hold numbers from most experiments and text from one: a
    categorical grouping factor puts its level names where a dose axis puts doses
    (``single_cell_summary.reference_level``). DuckDB types a pandas object column
    from an evenly strided sample of rows, so the table's type depended on whether
    a text value happened to sit on a sampled row: when none did it chose DOUBLE
    and the build failed on the first text level, and which rows are sampled moves
    with every experiment added. Such a column is made text explicitly;
    a column with no text, or only text, is left to DuckDB as before. Missing
    values stay missing. Returns a copy when anything changes, else ``df`` itself.
    """
    import pandas as pd

    mixed = []
    for column in df.columns:
        values = df[column]
        if values.dtype != object:
            continue
        present = values[values.notna()]
        is_text = present.map(lambda v: isinstance(v, str))
        if is_text.any() and not is_text.all():
            mixed.append(column)
    if not mixed:
        return df
    out = df.copy()
    for column in mixed:
        out[column] = out[column].map(lambda v: None if pd.isna(v) else str(v))
    return out


def _create_table(con: Any, name: str, df: Any) -> None:
    df = _text_where_mixed(df)
    con.register("_stage_df", df)
    try:
        con.execute(f'CREATE OR REPLACE TABLE "{name}" AS SELECT * FROM _stage_df')
    finally:
        con.unregister("_stage_df")


# Columns each view REQUIRES of its base table — a declaration the SQL cannot drift
# from. A view naming a missing column is not degraded but ABSENT (`_try` swallows the
# binder error to a warning); `needed` turns that into a legible skip. OPTIONAL columns
# go through `_opt`/`_opt_group`. Cover: test_growth_database.py::ViewRequirementsCoverTheirSqlTests.
VIEW_REQUIREMENTS: dict[str, tuple[str, frozenset[str]]] = {
    "v_growth_by_dose": ("growth_data", frozenset({"growth_rate", "cm"})),
    "v_growth_by_factor": (
        "factors",
        frozenset({"factor", "level", "position", "is_group_by", "is_dose"}),
    ),
    "v_ic50_across_dates": (
        "growth_model_fits",
        frozenset({"IC50", "channel", "split", "mic_model", "model_metric"}),
    ),
    "v_screening_length_across_dates": (
        "interaction_model_fits",
        frozenset({"screening_length_um", "channel", "split"}),
    ),
    "v_emission_across_dates": (
        "interaction_model_emission",
        frozenset(
            {
                "emission_scale",
                "channel",
                "joint_status",
                "split",
                "emission_confounded_by_amplitude",
                "is_reference",
                "emission_scale_pinned",
                "delta_r_squared",
            }
        ),
    ),
    "v_depth_gradient": (
        "depth_correlations",
        frozenset(
            {
                "correlation",
                "correlation_method",
                "correlation_p",
                "position",
                "channel",
                "chamber_opening_side",
                # Splits are sequential MEDIA SWITCHES, so a depth gradient
                # measured in one split and one measured in another are different
                # measurements. `_ingest_root` writes it onto every row; the
                # view dropped it, leaving repeated identical keys with no way
                # to choose the relevant medium.
                "split",
            }
        ),
    ),
    "v_unified_growth_data": (
        "growth_data",
        frozenset({"growth_rate", "position", "channel"}),
    ),
}

# Columns `_augment` (and the per-spec split tagging) put on every ingested
# measure table, so a view may rely on them without declaring them.
INGEST_COLUMNS: frozenset[str] = frozenset(
    {"experiment_id", "date", "strain_condition", "level"}
)


def _unbound_cell_type_sql(con: Any, table: str, column: str) -> str:
    """The SQL for the cell type of a channel no sheet binds, as `cell_type_of`
    names it: one ``CASE`` arm per distinct channel *table* holds,
    each mapped by that door, so a label-free channel keeps its name and a
    fluorescence one reads ``<channel> (role not declared)``. A view is built
    once per database over the rows it then holds, so the arms cover every
    channel it can see; the ``ELSE`` keeps a NULL channel NULL.

    Args:
        con: The open DuckDB connection the views are built on.
        table: The table whose ``channel`` values are mapped; a table that is
            absent or has no ``channel`` column gives the bare column.
        column: The SQL expression naming the row's channel (``t.channel``).
    """
    import pandas as pd

    from friendchip.runners._helpers import cell_type_of

    as_text = f"CAST({column} AS VARCHAR)"
    if "channel" not in _table_columns(con, table):
        return as_text
    channels = [
        r[0]
        for r in con.execute(
            f"SELECT DISTINCT CAST(channel AS VARCHAR) FROM {table} "
            "WHERE channel IS NOT NULL ORDER BY 1"
        ).fetchall()
    ]
    if not channels:
        return as_text
    names = cell_type_of(
        pd.DataFrame({"channel": channels, "identity_label": [""] * len(channels)})
    )

    def _quote(text: str) -> str:
        return "'" + str(text).replace("'", "''") + "'"

    arms = " ".join(
        f"WHEN {_quote(ch)} THEN {_quote(name)}"
        for ch, name in zip(channels, names, strict=True)
    )
    return f"CASE {as_text} {arms} ELSE {as_text} END"


def _create_views(
    con: Any, warn: Any, outcome: dict[str, dict[str, str]] | None = None
) -> list[str]:
    """Create the use-case views defensively. Returns the created view names.

    When `outcome` is passed it is filled with `{"skipped": {...}, "failed": {...}}`
    — name → reason. The two are NOT the same event and must not be reported as
    one: a skip is a correct answer (a dose view on an experiment with no dose
    factor does not apply), while a failure is a defect in FriendChip that leaves
    the view absent from a database the build then calls a success. Reporting
    both as one "Views: …" list of survivors is the same shape as `"N position(s)
    OK"` — true, and unable to distinguish 5 of 7 from 7 of 7.
    """
    tables = {
        r[0]
        for r in con.execute(
            "SELECT table_name FROM information_schema.tables"
        ).fetchall()
    }
    created: list[str] = []
    skipped: dict[str, str] = {}
    failed: dict[str, str] = {}
    if outcome is not None:
        outcome["skipped"] = skipped
        outcome["failed"] = failed

    def _has(table: str, col: str) -> bool:
        return table in tables and col in _table_columns(con, table)

    def _opt(table: str, col: str, prefix: str = "", alias: str | None = None) -> str:
        """`prefix.col` if `table` really has `col`, else a NULL literal.

        A view that names a column its table lacks does not degrade — DuckDB
        raises a binder error and `_try` swallows it, so the view is simply
        absent. That is how naming `cm` cost the 2026-08-04 experiment four of its seven
        views. Optional columns go through here so a view loses a COLUMN on an
        experiment that has no such measurement, never the whole view.
        """
        name = alias or col
        return f"{prefix}{col} AS {name}" if _has(table, col) else f"NULL AS {name}"

    def _opt_group(table: str, col: str) -> str:
        """`, col` when it is real, so an optional column can join a GROUP BY.

        Grouping by `cm` as well as `level` rather than picking a representative
        value: on a Cm axis the two are the same column so the result is
        unchanged, while on a categorical axis that ALSO binds a dose the pair is
        the honest key — `any_value(cm)` there would silently report one dose for
        a group spanning several.
        """
        return f", {col}" if _has(table, col) else ""

    def _try(name: str, sql: str) -> None:
        table, needed = VIEW_REQUIREMENTS[name]
        if table not in tables:
            reason = f"table '{table}' has no rows"
            skipped[name] = reason
            warn(f"View {name} skipped: {reason}.")
            return
        have = _table_columns(con, table)
        missing = needed - have
        if missing:
            reason = f"{table} missing columns {sorted(missing)}"
            skipped[name] = reason
            warn(f"View {name} skipped: {reason}.")
            return
        try:
            con.execute(f"CREATE OR REPLACE VIEW {name} AS {sql}")
            created.append(name)
        except Exception as exc:  # noqa: BLE001 - besteffort: one bad view mustn't abort
            failed[name] = str(exc)
            warn(f"View {name} FAILED: {exc}")

    # 1. Dose-response, trustworthy-only, ready for growth ~ Cm + (1|date).
    # Sparse rows stay IN, flagged (`below_min_cells`): a level
    # statistic filters `below_min_cells IS NOT TRUE`, as the runners'
    # `drop_sparse_channels` does; a per-position look keeps them. A declared
    # exclusion likewise (`declared_excluded IS NOT TRUE`). Both views
    # below carry the flags through `g.*`.
    _try(
        "v_growth_by_dose",
        """
        SELECT g.* EXCLUDE (date, strain_condition),
               e.date, e.strain_condition, e.experiment_group, e.microscope,
               e.dq_trustworthy
        FROM growth_data g
        JOIN experiments e USING (experiment_id)
        WHERE e.dq_trustworthy IS NOT FALSE
        """,
    )

    # 1b. The SAME question on ANY axis: v_growth_by_dose can only answer it for `cm`.
    # Joining the long `factors` table lets one `GROUP BY factor, level` work across a
    # mixed database, and `is_group_by` narrows to each experiment's OWN bound axis.
    #
    # `g.level` is EXCLUDED and re-exposed as `group_by_level`. With two `level` columns
    # DuckDB keeps the FIRST, so a row for `factor = 'Cm'` would report the grouping
    # axis's level.
    _try(
        "v_growth_by_factor",
        """
        SELECT g.* EXCLUDE (date, strain_condition, level),
               g.level AS group_by_level,
               f.factor, f.level, f.is_group_by, f.is_dose,
               TRY_CAST(f.level AS DOUBLE) AS level_numeric,
               e.date, e.strain_condition, e.experiment_group, e.microscope,
               e.dq_trustworthy, e.group_by_factor, e.dose_factor
        FROM growth_data g
        JOIN factors f
          ON f.experiment_id = g.experiment_id AND f.position = g.position
        JOIN experiments e ON e.experiment_id = g.experiment_id
        WHERE e.dq_trustworthy IS NOT FALSE
        """,
    )

    # 2. IC50 / MIC reproducibility across dates. Grouped BY SPLIT (NULL when unsplit),
    #    because splits are sequential media switches and are never pooled. Grouped BY
    #    MODEL_METRIC, because `growth_model` fits two
    #    trajectories; an untagged fit is 'unknown'. The means
    #    take USABLE fits only, by the producer's `status` (`growth_model.fit_usability`); refused
    #    and unconstrained fits are counted, and `growth_model_fits` keeps every row.
    #    All three across-date views count an untrustworthy experiment only in
    #    `n_untrustworthy` (`_typed`), and all three average in two steps:
    #    each acquisition's rows to one value, then the acquisitions. The replicate is
    #    one date on one microscope, as in `growth_significance_multi` and
    #    `growth_model`, and `n_dates` counts those.
    from friendchip.runners._helpers import (
        FIT_STATUS_OK,
        FIT_STATUS_UNCONSTRAINED,
    )

    def _typed(table: str) -> str:
        """*table* with each row's CELL TYPE, what the across-date views pool by
        (user, 2026-10-25): an experiment imaged with the pair
        swapped is another date of its prototroph, not of its channel. From
        `channel_organisms` (the sheet's label per experiment and channel); a
        channel it does not bind is named as `cell_type_of` names it (a
        fluorescence channel `<channel> (role not declared)`, a label-free one
        its own name; `_unbound_cell_type_sql`). The rows keep their `channel`. Without the table (a partial
        build) every channel is undeclared.

        And each row's `trusted` flag: `experiments.dq_trustworthy IS NOT
        FALSE`, the rule `v_growth_by_dose` filters on (an experiment with no
        readable verdict stays in). Every across-date aggregate counts only
        trusted rows and `n_untrustworthy` counts the rest, as `n_refused`
        counts refused fits (user, 2026-11-22).

        And its `acquisition`, the replicate: the date, plus the microscope where one
        is recorded, as `growth_significance_multi.acquisition_identity` spells it. A
        blank or missing microscope leaves the date alone, never NULL, which a count
        would drop. Not `experiment_id`: that holds the analysis parameters too, so
        one acquisition analysed twice would be two replicates."""
        unbound = _unbound_cell_type_sql(con, table, "t.channel")
        scope = "e.microscope" if _has("experiments", "microscope") else "NULL"
        trusted = (
            "(e.dq_trustworthy IS NOT FALSE) AS trusted, "
            "CAST(t.date AS VARCHAR) || COALESCE("
            f"'_' || NULLIF(trim(CAST({scope} AS VARCHAR)), ''), '') AS acquisition"
        )
        judged_by_qc = """LEFT JOIN experiments e
              ON CAST(e.experiment_id AS VARCHAR) = CAST(t.experiment_id AS VARCHAR)"""
        if "channel_organisms" not in tables:
            return f"""(
            SELECT t.*, {unbound} AS cell_type, {trusted}
            FROM {table} t
            {judged_by_qc}
        )"""
        return f"""(
            SELECT t.*,
                   COALESCE(NULLIF(CAST(o.cell_type AS VARCHAR), ''), {unbound}) AS cell_type,
                   {trusted}
            FROM {table} t
            LEFT JOIN channel_organisms o
              ON CAST(o.experiment_id AS VARCHAR) = CAST(t.experiment_id AS VARCHAR)
             AND CAST(o.channel AS VARCHAR) = CAST(t.channel AS VARCHAR)
            {judged_by_qc}
        )"""

    # The half dose's own extrapolation flag is counted, not
    # averaged; IC50_extrapolated cannot stand in for it. Keyed by
    # the fit's grouping level too: an experiment grouped by a factor apart from
    # the dose has one fit per level.
    _try(
        "v_ic50_across_dates",
        f"""
        WITH judged AS (
            SELECT *,
                   {_opt("growth_model_fits", "status", alias="fit_status_text")},
                   {
            _opt("growth_model_fits", "half_inhibition_dose", alias="half_dose_value")
        },
                   {
            _opt(
                "growth_model_fits",
                "half_inhibition_dose_extrapolated",
                alias="half_dose_flag_raw",
            )
        },
                   {_opt("growth_model_fits", "level", alias="fit_level_raw")}
            FROM {_typed("growth_model_fits")}
        ), flagged AS (
            -- The runner's own flag for the half dose past the top dose.
            -- Read through VARCHAR: a mixed-vintage build
            -- holds it as whatever pandas made of True/False/blank.
            SELECT *, TRY_CAST(CAST(half_dose_flag_raw AS VARCHAR) AS BOOLEAN)
                          AS half_dose_flag,
                   CAST(fit_level_raw AS VARCHAR) AS fit_level
            FROM judged
        ), scored AS (
            SELECT *,
                   (trusted AND (fit_status_text IS NULL
                    OR fit_status_text = '{FIT_STATUS_OK}'))       AS usable,
                   (trusted AND fit_status_text LIKE '{FIT_STATUS_UNCONSTRAINED}%')
                                                                   AS provisional
            FROM flagged
        ), per_acquisition AS (
            SELECT strain_condition, split, cell_type,
                   {_opt("growth_model_fits", "scope")},
                   -- One fit per level of a grouping factor apart from the dose (a
                   -- medium beside the antibiotic): never averaged across levels.
                   -- NULL on a fit across the whole experiment.
                   {_opt("growth_model_fits", "axis_factor")},
                   fit_level AS level,
                   COALESCE(CAST(model_metric AS VARCHAR), 'unknown') AS model_metric,
                   acquisition,
                   count(*) FILTER (WHERE trusted)            AS fits,
                   count(*) FILTER (WHERE usable)             AS usable_fits,
                   count(*) FILTER (WHERE provisional)        AS unconstrained,
                   count(*) FILTER (WHERE trusted AND NOT usable
                                    AND NOT COALESCE(provisional, FALSE))
                                                              AS refused,
                   count(*) FILTER (WHERE NOT trusted)        AS untrustworthy,
                   avg(IC50) FILTER (WHERE usable)            AS ic50,
                   avg(TRY_CAST(mic_model AS DOUBLE)) FILTER (WHERE usable)
                                                              AS mic,
                   avg(TRY_CAST(half_dose_value AS DOUBLE)) FILTER (WHERE usable)
                                                              AS half_dose,
                   count(*) FILTER (WHERE usable AND half_dose_flag)
                                                              AS extrapolated,
                   count(*) FILTER (WHERE usable AND half_dose_flag IS NULL
                                    AND TRY_CAST(half_dose_value AS DOUBLE) IS NOT NULL)
                                                              AS unflagged
            FROM scored
            WHERE IC50 IS NOT NULL
            GROUP BY strain_condition, split, cell_type, fit_level, acquisition,
                     COALESCE(CAST(model_metric AS VARCHAR), 'unknown')\
{_opt_group("growth_model_fits", "scope")}\
{_opt_group("growth_model_fits", "axis_factor")}
        )
        SELECT strain_condition, split, cell_type, scope, axis_factor, level,
               model_metric,
               -- Acquisitions with a usable fit: one date on one microscope each.
               count(*) FILTER (WHERE usable_fits > 0)    AS n_dates,
               CAST(sum(fits) AS BIGINT)                  AS n_fits,
               CAST(sum(usable_fits) AS BIGINT)           AS n_usable,
               CAST(sum(unconstrained) AS BIGINT)         AS n_unconstrained,
               CAST(sum(refused) AS BIGINT)               AS n_refused,
               -- Fits of an experiment the QC judged untrustworthy: in no
               -- column above, counted here.
               CAST(sum(untrustworthy) AS BIGINT)         AS n_untrustworthy,
               avg(ic50)                                  AS ic50_mean,
               stddev_samp(ic50)                          AS ic50_sd,
               min(ic50)                                  AS ic50_min,
               max(ic50)                                  AS ic50_max,
               avg(mic)                                   AS mic_model_mean,
               -- IC50 above is Greulich's concentration scale IC50*; this is
               -- the dose that halves growth. NULL on fits from
               -- before the column existed.
               avg(half_dose)                             AS half_inhibition_dose_mean,
               stddev_samp(half_dose)                     AS half_inhibition_dose_sd,
               -- Of the usable fits averaged above: how many put the half
               -- dose past the top dose (an extrapolation of the curve, not a
               -- measured dose), and how many carry a half dose with no flag
               -- (fitted before the flag existed) — unknown, never "within".
               -- IC50_extrapolated tests the scale IC50*, which the half dose
               -- is never below, so it cannot stand in.
               CAST(sum(extrapolated) AS BIGINT)
                                                          AS n_half_inhibition_dose_extrapolated,
               CAST(sum(unflagged) AS BIGINT)
                                                          AS n_half_inhibition_dose_unflagged
        FROM per_acquisition
        GROUP BY ALL
        """,
    )

    # 3. Screening length ℓ_s (mechanistic fit) across dates. NOT λ, which in FriendChip
    #    is the Greulich growth rate (_LENGTH_ALIASES).
    #
    # The mean honours the PRODUCER's verdict. `interaction_model` keeps a finite
    # `screening_length_um` beside `identifiable = 0` as a diagnostic, so `IS NOT NULL`
    # is not enough. An ABSENT flag is unknown, not refused: those rows
    # keep counting, and `n_unknown` says how many there were.
    _try(
        "v_screening_length_across_dates",
        f"""
        WITH judged AS (
            SELECT *, {
            _opt("interaction_model_fits", "identifiable", alias="identifiable_flag")
        }
            FROM {_typed("interaction_model_fits")}
        ), kept AS (
            -- An untrustworthy experiment's rows are in no column but
            -- n_untrustworthy.
            SELECT *, (trusted AND COALESCE(identifiable_flag, 1) <> 0) AS counted
            FROM judged
        ), per_acquisition AS (
            SELECT strain_condition, split, cell_type,
                   {_opt("interaction_model_fits", "scope")},
                   level,
                   {_opt("interaction_model_fits", "cm")},
                   acquisition,
                   count(*) FILTER (WHERE counted)   AS counted_rows,
                   count(*) FILTER (WHERE trusted)   AS trusted_rows,
                   count(*) FILTER (WHERE trusted AND identifiable_flag = 1)
                                                     AS identifiable,
                   count(*) FILTER (WHERE trusted AND identifiable_flag = 0)
                                                     AS refused,
                   count(*) FILTER (WHERE trusted AND identifiable_flag IS NULL)
                                                     AS unknown,
                   count(*) FILTER (WHERE NOT trusted) AS untrustworthy,
                   avg(screening_length_um) FILTER (WHERE counted)
                                                     AS screening_length
            FROM kept
            WHERE screening_length_um IS NOT NULL
            GROUP BY strain_condition, split, cell_type, level, acquisition{
            _opt_group("interaction_model_fits", "cm")
        }{_opt_group("interaction_model_fits", "scope")}
        )
        SELECT strain_condition, split, cell_type, scope, level,
               TRY_CAST(level AS DOUBLE)         AS level_numeric,
               cm,
               count(*) FILTER (WHERE counted_rows > 0)
                                                 AS n_dates,
               CAST(sum(trusted_rows) AS BIGINT) AS n_rows,
               CAST(sum(identifiable) AS BIGINT) AS n_identifiable,
               CAST(sum(refused) AS BIGINT)      AS n_refused,
               CAST(sum(unknown) AS BIGINT)      AS n_unknown,
               CAST(sum(untrustworthy) AS BIGINT) AS n_untrustworthy,
               avg(screening_length)             AS screening_length_mean,
               stddev_samp(screening_length)     AS screening_length_sd
        FROM per_acquisition
        GROUP BY ALL
        """,
    )

    # 3b. Donor emission per level across dates — the JOINT across-level fit. Mean
    # over USABLE rows only (`joint_status='ok'`, rival not equal, not the pinned
    # reference, E_c not railed), with `n_usable`/`n_rows` saying what was withheld,
    # and `n_untrustworthy` the rows of a QC-untrustworthy experiment, which no
    # other column counts. Grouped BY SPLIT: splits are sequential media switches, never pooled.
    _try(
        "v_emission_across_dates",
        f"""
        WITH scored AS (
            SELECT *,
                   (trusted
                    AND joint_status = 'ok'
                    AND COALESCE(emission_confounded_by_amplitude, 1) = 0
                    AND COALESCE(is_reference, 0) = 0
                    AND COALESCE(emission_scale_pinned, 0) = 0) AS usable
            FROM {_typed("interaction_model_emission")}
        ), per_acquisition AS (
            SELECT strain_condition, split, cell_type,
                   {_opt("interaction_model_emission", "scope")},
                   level,
                   {_opt("interaction_model_emission", "cm")},
                   acquisition,
                   count(*) FILTER (WHERE trusted)           AS trusted_rows,
                   count(*) FILTER (WHERE usable)            AS usable_rows,
                   count(*) FILTER (WHERE NOT trusted)       AS untrustworthy,
                   avg(emission_scale) FILTER (WHERE usable) AS emission,
                   avg(delta_r_squared) FILTER (WHERE trusted) AS delta_r2
            FROM scored
            GROUP BY strain_condition, split, cell_type, level, acquisition\
{_opt_group("interaction_model_emission", "cm")}\
{_opt_group("interaction_model_emission", "scope")}
        )
        SELECT strain_condition, split, cell_type, scope, level,
               TRY_CAST(level AS DOUBLE)                     AS level_numeric,
               cm,
               count(*) FILTER (WHERE trusted_rows > 0)      AS n_dates,
               CAST(sum(trusted_rows) AS BIGINT)             AS n_rows,
               CAST(sum(usable_rows) AS BIGINT)              AS n_usable,
               CAST(sum(untrustworthy) AS BIGINT)            AS n_untrustworthy,
               avg(emission)                                 AS emission_scale_mean,
               stddev_samp(emission)                         AS emission_scale_sd,
               avg(delta_r2)                                 AS delta_r_squared_mean
        FROM per_acquisition
        GROUP BY ALL
        """,
    )

    # 4. Chamber-depth gradient reproducibility (Feature 1) across positions/dates.
    _try(
        "v_depth_gradient",
        f"""
        SELECT d.experiment_id, d.strain_condition, d.date, d.position, d.channel,
               d.split,
               {_opt("depth_correlations", "scope", "d.")},
               d.level,
               TRY_CAST(d.level AS DOUBLE) AS level_numeric,
               {_opt("depth_correlations", "cm", "d.")},
               d.correlation_method, d.correlation, d.correlation_p,
               {_opt("depth_correlations", "correlation_p_method", "d.")},
               {_opt("depth_correlations", "n_tracks", "d.")},
               d.chamber_opening_side, e.dq_trustworthy
        FROM depth_correlations d
        JOIN experiments e USING (experiment_id)
        """,
    )

    # v_unified_growth_data: the rates, flags, split and scope of growth_aggregate's
    # unified_growth_data.csv, not all its columns (the wiki page lists the rest). `chloramphenicol_concentration` is NULL on a non-Cm
    # experiment, never repointed at the axis; the real axis arrives as `level`.
    # `split_label`/`split_descriptor` travel with the rows, because one growth_data.csv
    # holds EVERY split and splits must never be pooled. A legacy table
    # without them gets NULL columns. Trustworthy-only, as `v_growth_by_dose` is (`IS
    # NOT FALSE`), and it carries `dq_trustworthy` as the CSV does (user,
    # 2026-11-22).
    gd_cols = _table_columns(con, "growth_data") if "growth_data" in tables else set()
    if {"growth_rate"} <= gd_cols:
        allw = (
            "g.growth_rate_all_windows"
            if "growth_rate_all_windows" in gd_cols
            else "NULL AS growth_rate_all_windows"
        )
        _try(
            "v_unified_growth_data",
            f"""
            SELECT experiment_id, g.strain_condition, g.date, g.position, g.channel,
                   g.growth_rate, {allw},
                   {_opt("growth_data", "growth_rate_biomass_weighted_positive_only", "g.")},
                   {_opt("growth_data", "growth_rate_biomass_weighted_all_windows", "g.")},
                   {_opt("growth_data", "growth_rate_cell_number_all_windows", "g.")},
                   {_opt("growth_data", "growth_rate_biomass_weighted_whole_channel", "g.")},
                   {_opt("growth_data", "mean_cell_area_log_slope", "g.")},
                   {_opt("growth_data", SHARED_DISTURBANCE_SHARE_COLUMN, "g.")},
                   {_opt("growth_data", WITHOUT_SHARED_DISTURBANCE["growth_rate"], "g.")},
                   {_opt("growth_data", WITHOUT_SHARED_DISTURBANCE["growth_rate_all_windows"], "g.")},
                   {_opt("growth_data", "cells_per_frame_median", "g.")},
                   {_opt("growth_data", SPARSE_FLAG_COLUMN, "g.")},
                   {_opt("growth_data", PARTNER_FLAG_COLUMN, "g.")},
                   {_opt("growth_data", DECLARED_FLAG_COLUMN, "g.")},
                   {_opt("growth_data", DECLARED_REASON_COLUMN, "g.")},
                   {_opt("growth_data", "split_label", "g.")},
                   {_opt("growth_data", "split_descriptor", "g.")},
                   {_opt("growth_data", "scope", "g.")},
                   g.level,
                   TRY_CAST(g.level AS DOUBLE) AS level_numeric,
                   {_opt("growth_data", "cm", "g.", alias="chloramphenicol_concentration")},
                   e.dq_trustworthy
            FROM growth_data g
            JOIN experiments e USING (experiment_id)
            WHERE e.dq_trustworthy IS NOT FALSE
            """,
        )
    return created


def _channel_organisms_frame(metas: list[ExperimentMeta]) -> Any:
    """One row per (experiment, channel): which organism the SHEET puts there.

    A dimension table, not a measure — the reader joins it on `experiment_id`
    and `channel`. An experiment whose sheet says nothing contributes no rows,
    and the reader must show "unknown" for those rather than guess from a folder
    name. ``culture`` is the sheet's word, ``cell_type`` the label
    and ``colour`` the colour its figures use.
    """
    import pandas as pd

    columns = [
        "experiment_id",
        "strain_condition",
        "channel",
        "organism",
        "role",
        "culture",
        "cell_type",
        "colour",
    ]
    return pd.DataFrame(
        [
            {
                "experiment_id": m.experiment_id,
                "strain_condition": m.strain_condition,
                "channel": channel,
                **dict(zip(columns[3:], values, strict=True)),
            }
            for m in metas
            for channel, values in sorted(m.channel_organisms.items())
        ],
        columns=columns,
    )


def _cell_identity_frame(metas: list[ExperimentMeta]) -> Any:
    """One row per (experiment, position, channel): the identity record's answer.

    `channel_organisms` drops a channel whose identity varies by position; this
    keeps every position, so a reader can key a statistic on the cell type even
    on a plate that mixes orientations."""
    import pandas as pd

    columns = ["experiment_id", "position", "channel", *IDENTITY_COLUMNS]
    return pd.DataFrame(
        [
            {"experiment_id": m.experiment_id, **row}
            for m in metas
            for row in m.cell_identity_rows
        ],
        columns=columns,
    )


def _experiments_frame(metas: list[ExperimentMeta]) -> Any:
    import pandas as pd

    frame = pd.DataFrame(
        [
            {
                "experiment_id": m.experiment_id,
                "date": m.date,
                "strain_condition": m.strain_condition,
                "analysis_root": m.analysis_root,
                "physical_analysis_root": m.physical_analysis_root,
                "params_sha256": m.params_sha256,
                "analysis_params_sha256": m.analysis_params_sha256,
                "friendchip_version": m.friendchip_version,
                "friendchip_commit": m.friendchip_commit,
                "friendchip_commit_dirty": m.friendchip_commit_dirty,
                "pixel_size_um": m.pixel_size_um,
                "dq_trustworthy": m.dq_trustworthy,
                "dq_verdict_json": m.dq_verdict_json,
                "n_positions": m.n_positions,
                "group_by_factor": m.group_by_factor,
                "dose_factor": m.dose_factor,
                "microscope": m.microscope,
                "experiment_group": m.experiment_group,
                "min_cells_per_frame": m.min_cells_per_frame,  # gate-record-exempt: a warehouse column
                "dose_splits": json.dumps(  # dose-splits-exempt: a warehouse column
                    list(m.dose_splits)
                ),
                # `{"Pos02": reason}` as JSON: what `declared_excluded` was
                # stamped from for this experiment's rows.
                "excluded_positions": json.dumps(
                    {
                        format_position(p): r
                        for p, r in sorted(m.excluded_positions.items())
                    }
                ),
                # The directories the ingest left out as an earlier run's
                # split outputs, as JSON.
                "stale_split_outputs": json.dumps(m.stale_split_outputs),
                "figure_colours": m.figure_colours,
                "content_sha256": m.content_sha256,
                "ingested_at": m.ingested_at,
            }
            for m in metas
        ]
    )
    # Typed, so a warehouse whose every experiment predates the field still gets
    # VARCHAR / BOOLEAN columns, not the INTEGER DuckDB gives an all-None column.
    if frame.empty:
        return frame
    return frame.astype(
        {"friendchip_commit": "string", "friendchip_commit_dirty": "boolean"}
    )


def build_database(
    roots: list[str] | None = None,
    out_path: Path | None = None,
    registry: Path | None = None,
    progress_callback: ProgressCallback | None = None,
    *,
    study_dir: Path | None = None,
) -> dict[str, Any]:
    """Build the cross-experiment DuckDB database.

    ``study_dir`` names a study (`friendchip_study.json`, see ``friendchip.study``):
    its include globs and exclusions become the roots, the database lands beside
    the registry, and `_study_manifest.json` records what it was built from so
    `friendchip study status` can say whether it is still current.

    Returns a stats dict: roots_found, experiments_ingested, duplicates_skipped,
    stale_split_outputs (per analysis root, the directories left out as an
    earlier run's split outputs and the tables whose rows of an undeclared split
    were), members_refused (experiment directory → why: re-tracked since its growth
    tables were written, so left out whole), time_course_refused (experiment
    directory → folder → why: curves of another tracking), tables (name→rows),
    views, output_path.

    Raises FileNotFoundError if no valid analysis root is found, ImportError if
    duckdb is unavailable.

    Args:
        roots: Experiment directories, or their `Growth_rates_analysis/` directories, or
            globs of either (`~` expanded, `**` allowed). Never defaults to the current
            directory; `None` adds none.
        out_path: The `.duckdb` file to write. `None` puts `growth_database.duckdb`
            beside the study registry, else in the directory that the experiments share.
        registry: A file listing more roots (a JSON array of paths, or one path per line
            with `#` comments); `None` for none.
        progress_callback: Called with each progress message (one string) and each
            warning; `None` sends them to the log at INFO instead.
        study_dir: A study directory holding `friendchip_study.json`; its include globs
            are added to `roots` and its exclusions dropped. `None` for no study.
    """
    import pandas as pd

    try:
        import duckdb  # ty: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - env guard
        raise ImportError(
            "duckdb is required for `friendchip growth-database`. It is a bioio "
            "dependency — run: pixi run -e bioio friendchip growth-database …"
        ) from exc

    warnings: list[str] = []
    #: {directory: reason} a study build left out of an include glob's matches.
    study_skipped: dict[str, str] = {}
    view_outcome: dict[str, dict[str, str]] = {"skipped": {}, "failed": {}}

    def _warn(msg: str) -> None:
        warnings.append(msg)
        _emit(progress_callback, f"Warning: {msg}")

    study = None
    if study_dir is not None:
        from friendchip.study import load_study, study_build_dirs, study_skip_notes

        study = load_study(study_dir)
        root_dirs = expand_roots(
            list(roots or []) + study.include, registry, exclude=study.exclude
        )
        # A study build reads what `study status` can call a member:
        # an `_old` copy or a growth table with no config, sample sheet or raw file
        # under an include glob is skipped, one the caller named is not.
        root_dirs, study_skipped = study_build_dirs(
            root_dirs, expand_roots(roots, registry)
        )
        for note in study_skip_notes(study_skipped):
            _emit(progress_callback, note)
        if out_path is None:
            out_path = Path(study_dir).expanduser().resolve() / DEFAULT_DB_NAME
    else:
        root_dirs = expand_roots(roots, registry)
    if not root_dirs:
        raise FileNotFoundError(
            "No experiment roots resolved. Pass --roots (globs allowed) and/or "
            "--registry; the cwd is never auto-globbed."
        )
    _emit(progress_callback, f"Resolved {len(root_dirs)} candidate root(s)")

    metas: list[ExperimentMeta] = []
    per_table: dict[str, list[Any]] = {}
    seen_physical: dict[str, str] = {}
    duplicates = 0
    skipped_no_analysis = 0
    #: {analysis root: directories left out as an earlier run's split outputs}.
    stale_split_outputs: dict[str, list[str]] = {}
    #: {experiment directory: reason}: members re-tracked since their growth tables.
    refused_members: dict[str, str] = {}
    #: {experiment directory: {folder: reason}}: curves of another tracking.
    refused_courses: dict[str, dict[str, str]] = {}

    for d in root_dirs:
        analysis_root = _resolve_analysis_root(d)
        if analysis_root is None:
            _warn(f"No {ANALYSIS_DIR_NAME}/ under {d} — skipped.")
            skipped_no_analysis += 1
            continue
        exp_dir = analysis_root.parent
        physical = os.path.realpath(analysis_root)
        if physical in seen_physical:
            _warn(
                f"Duplicate experiment (same physical path as "
                f"{seen_physical[physical]}): {analysis_root} — skipped."
            )
            duplicates += 1
            continue
        seen_physical[physical] = str(analysis_root)
        # Its growth tables are another tracking's, as its own stages say: the whole
        # member stays out, as `aggregate` leaves it.
        if refusal := pooled_table_refusal(analysis_root, exp_dir):
            _warn(f"{exp_dir} left out: {refusal} there.")
            refused_members[str(exp_dir)] = refusal
            continue

        meta = _build_meta(exp_dir, analysis_root)
        # The dimension must be unique BEFORE anything is written. Adding the
        # instrument to the id removes the collision this corpus can reach, but
        # identity still rests on (microscope, pair, date, params) — two roots
        # that agree on all four are indistinguishable to every join, and a
        # duplicate id silently cross-contaminates instead of failing. Refusing
        # here is the difference between a build that stops and a database whose
        # every instrument appears to carry every other instrument's data
        # (measured: 12x row multiplication, values fully mixed).
        prior = next((m for m in metas if m.experiment_id == meta.experiment_id), None)
        if prior is not None:
            raise ValueError(
                "Two experiments share one identity:\n  "
                f"{prior.analysis_root}\n  {meta.analysis_root}\n"
                "Identity is (microscope, strain_condition, "
                "date, analysis params) = "
                f"({meta.microscope or '<unknown>'}, {meta.strain_condition}, "
                f"{meta.date}, {meta.params_sha256[:12]}…). If both are real "
                "acquisitions, set `experiment.microscope` in one config or use "
                "distinct directories. If one is a copy, drop it from the roots."
            )
        tables = _ingest_root(analysis_root, meta)
        if meta.stale_split_outputs:
            stale_split_outputs[str(analysis_root)] = meta.stale_split_outputs
            _warn(
                f"{analysis_root}: not ingested: outputs of splits that "
                "splits.split_ranges does not declare, or of an unsplit run: "
                + ", ".join(meta.stale_split_outputs)
                + ". Delete those folders and files, or re-run the stage that wrote "
                "the table."
            )
        if meta.refused_time_courses:
            refused_courses[str(exp_dir)] = meta.refused_time_courses
        for folder, why in sorted(meta.refused_time_courses.items()):
            _warn(f"{exp_dir}: {folder} not ingested: {why} there.")
        if not tables:
            _warn(f"No known outputs under {analysis_root} — skipped.")
            continue
        gd = tables.get("growth_data")
        if gd is not None and "position" in gd.columns:
            meta.n_positions = int(gd["position"].nunique())
        metas.append(meta)
        for name, df in tables.items():
            per_table.setdefault(name, []).append(df)
        _emit(
            progress_callback,
            f"  Ingested {meta.strain_condition}/{meta.date} ({len(tables)} table(s))",
        )

    if not metas:
        raise FileNotFoundError(
            f"No experiment with a {ANALYSIS_DIR_NAME}/ produced any rows "
            f"(candidates: {len(root_dirs)})."
            + "".join(f" {d} left out: {why}." for d, why in refused_members.items())
        )

    out = (out_path or _default_out(metas)).expanduser().resolve()
    if out.suffix == "":
        out = out.with_suffix(".duckdb")
    out.parent.mkdir(parents=True, exist_ok=True)

    # Atomic: build into a temp DB beside the target, then os.replace.
    fd, tmp_name = tempfile.mkstemp(dir=out.parent, suffix=".duckdb.tmp")
    os.close(fd)
    os.unlink(tmp_name)  # duckdb wants to create it itself
    tmp = Path(tmp_name)
    table_rows: dict[str, int] = {}
    try:
        con = duckdb.connect(str(tmp))
        try:
            _create_table(con, "experiments", _experiments_frame(metas))
            table_rows["experiments"] = len(metas)
            _organisms = _channel_organisms_frame(metas)
            _create_table(con, "channel_organisms", _organisms)
            table_rows["channel_organisms"] = len(_organisms)
            _identity = _cell_identity_frame(metas)
            _create_table(con, "cell_identity", _identity)
            table_rows["cell_identity"] = len(_identity)
            for name, frames in per_table.items():
                combined = pd.concat(frames, ignore_index=True)
                _create_table(con, name, combined)
                table_rows[name] = len(combined)
            views = _create_views(con, _warn, view_outcome)
        finally:
            con.close()
        # A duckdb file may leave a sidecar .wal; checkpoint closed it above.
        os.replace(tmp, out)
    except BaseException:  # Ctrl-C too: remove the partial DB, then re-raise
        for leftover in (tmp, Path(str(tmp) + ".wal")):
            if leftover.exists():
                with contextlib.suppress(OSError):
                    leftover.unlink()
        raise

    _emit(
        progress_callback,
        f"Wrote {len(metas)} experiment(s), {len(table_rows)} table(s), "
        f"{len(views)} of {len(VIEW_REQUIREMENTS)} view(s) → {out}",
    )
    if study is not None and study_dir is not None:
        from friendchip.study import describe_member, record_output

        record_output(
            study_dir,
            out.name,
            [describe_member(Path(m.analysis_root).parent) for m in metas],
            fingerprints={
                str(Path(m.analysis_root).parent): {
                    "content_sha256": m.content_sha256,
                    "params_sha256": m.params_sha256,
                    "ingest_params_sha256": m.ingest_params_sha256,
                }
                for m in metas
            },
            # WHERE, not just what it was called: --out may name a custom file or
            # point outside the study, and the basename alone made the first
            # invisible to `study status` and let the second overwrite the
            # study's own entry.
            output_path=out,
        )
    return {
        "roots_found": len(root_dirs),
        "experiments_ingested": len(metas),
        "duplicates_skipped": duplicates,
        "skipped_no_analysis": skipped_no_analysis,
        "study_skipped": study_skipped,
        "stale_split_outputs": stale_split_outputs,
        "members_refused": refused_members,
        "time_course_refused": refused_courses,
        "tables": table_rows,
        "views": views,
        "views_declared": len(VIEW_REQUIREMENTS),
        "views_skipped": view_outcome["skipped"],
        "views_failed": view_outcome["failed"],
        "warnings": warnings,
        "output_path": str(out),
    }


def _default_out(metas: list[ExperimentMeta]) -> Path:
    """Default DB path = beside the roots' common parent (never the repo)."""
    exp_dirs = [str(Path(m.analysis_root).parent) for m in metas]
    try:
        common = Path(os.path.commonpath(exp_dirs))
    except ValueError:
        common = Path(exp_dirs[0]).parent
    if str(common) in ("/", ""):
        raise ValueError(
            "Could not derive a safe default output path (roots span the "
            "filesystem root). Pass --out explicitly."
        )
    # If the common path is an experiment dir itself, step up to its parent.
    if (common / ANALYSIS_DIR_NAME).is_dir():
        common = common.parent
    return common / DEFAULT_DB_NAME
