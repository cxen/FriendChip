"""Radius-interface growth movies runner.

Renders one movie per (position × distance condition) in which only "interface"
cells are colour-coded by growth rate; others carry a faint channel tint (grey with a
hint of the channel colour), so identity stays legible. An interface cell with no
growth rate at that frame draws as unmeasured (`GHOST_UNMEASURED`), never as
non-interface.

"Interface" is the one definition every scope uses: the
``proximity`` stage's ``partner_fraction_<R>um`` ≥ the cut at R (``interface_thresholds``), read
through ``_helpers.interface_verdicts`` from the SAME lineage directories the label
stack is loaded from. The condition's radius R comes from its ``manifest.json``
(``distance/manual_<R>um/``, one R for every channel and level). Until 2026-10 the
classification read growth_radius_analysis's raw partner-fraction table instead,
snapped to the nearest swept radius; that table only holds cell-frames with a growth
rate, so a rate-less interface cell drew as non-interface.

Reads from:
  <source_dir>/Growth_rates_analysis/whole_chamber/radius_analysis/[<split>/]distance/<condition>/manifest.json
  <source_dir>/Tracking/PosNN/<Channel>/[<split>/]lineage/proximity_strack.csv
  <source_dir>/Tracking/PosNN/<Channel>/[<split>/]lineage/tracking_strack.h5
  <source_dir>/Tracking/PosNN/<Channel>/[<split>/]lineage/track_output_strack_updated.csv

Writes to:
  <source_dir>/Growth_rates_analysis/interface_both_<R>um/movies/[<split>/]<pos>_partner_movie_interface_both_<R>um[_<split>].mp4
  (+ ``_movies_manifest.json`` beside them; each movie spans only its own split's
  frame range). A movie is a SELECTION of cells — both strains' interface cells
  at R, the ``interface_both_<R>um`` definition — so it lives in that scope, not
  under the whole chamber's ``radius_analysis/``, which holds distance as a
  covariate over every cell. The
  condition directory stays the source of R. Removing a distance from
  ``distances_microns`` makes ``growth_analysis`` delete that scope directory,
  and its movies with it: the condition is gone too.
  Under ``--test`` the whole subpath is mirrored beneath
  ``Growth_rates_analysis/Verifications/`` and the real tree is never written to.
  The per-condition interface tables and figures it used to draw are retired; a run clears what an earlier one left (``PLOT_GLOBS``).
"""
from __future__ import annotations

import contextlib
import enum
import gc
import itertools
import json
import logging
import shutil
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import matplotlib

matplotlib.use("Agg")
import numpy as np

from friendchip.config.adapters import source_directory
from friendchip.io.scopes import (
    NOT_IN_SCOPE,
    WHOLE_CHAMBER,
    interface_scope,
    resolve_unselected,
    scope_file_suffix,
    scope_output_dir,
    scopes_available,
    unselected_by_position,
)
from friendchip.io.splits import (
    VERIFICATIONS_DIR_NAME,
    normalize_selected_splits,
    sanitize_split_label,
    selected_split_dirs,
    split_file_suffix,
    split_output_dir,
    stale_split_note,
    stale_split_output_dirs,
    tracking_channel_names,
)
from friendchip.runners._helpers import (
    ANALYSIS_DIR_NAME,
    DISTANCE_DIR,
    RADIUS_ANALYSIS_DIR,
    RENDERER_SLOTS,
    TRACKING_DIR_NAME,
    ProgressCallback,
    SplitLineage,
    _clear_stale_outputs,
    _discover_positions,
    _emit,
    _encode_frames_to_mp4,
    _gpu_encode_setting,
    _n_workers,
    _parse_position_index,
    _resolve_positions,
    _resolve_positions_int,
    _resolve_split_ranges,
    _resolve_tracking_root,
    _section,
    channel_display_order,
    channel_lineages,
    channel_pair,
    config_choice,
    config_switch,
    experiment_fluor_channels,
    force_recompute,
    friendchip_tempdir,
    interface_thresholds,
    interface_verdicts,
    item_fingerprint,
    item_is_complete,
    job_progress,
    level_key,
    load_manifest_items,
    log_resume_decision,
    make_dashboard,
    position_lineages,
    position_styles,
    report_job_progress,
    resolve_expt_config,
    run_jobs_parallel,
    save_json_atomic,
    skipped_cell_props_refusal,
    slot_style,
    stale_cut_refusal,
    with_figure_colours,
)
from friendchip.runners.growth_movies import (
    ChannelStack,
    _align_channel_stacks,
    _brightness_scale_setting,
    _brightness_window,
    _load_stitched_lineage,
    _log_alignment,
    _stitched_identity,
    _stitched_segment_breaks,
    _stitched_split_starts,
    absolute_window_note,
    render_growth_frame,
    smooth_channel_rates,
)
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.growth_radius_movies")

# Upper bound on frame chunks per movie. Concurrency itself comes from
# `_n_workers` (cores, allocation-aware [INV-20]); this only stops a short
# movie from being split into more chunks than it has frames worth.
_MAX_FRAME_CHUNKS = 64

# Frames a `--test` render keeps, PER MOVIE. Applied to each variant's own frame
# span rather than to the head of the stitched stack: every split is stitched onto
# one timeline, so a global head-truncation lands entirely inside whichever split
# sorts first and every later split's conditions render nothing at all. Measured
# 2026-08-16 on the 2026-08-04 experiment: 8 variants submitted, 4 files written, and the
# run logged "Finished" eight times.
_TEST_FRAMES_PER_MOVIE = 10

# Per-renderer RAM for probe→size→cap admission (`_RENDER_*` below): the FIXED
# matplotlib + interpreter footprint dominates; an unadmitted dispatch livelocked.
#: Per-condition render manifest, co-located with the movies so it is deleted with
#: them and cannot outlive what it describes ([INV-21]).
MOVIES_MANIFEST_NAME = "_movies_manifest.json"
#: The movies' directory inside their scope, as ``whole_chamber/movies/`` is
#: growth_movies'.
MOVIES_SUBDIR = "movies"
#: Every movie this runner writes, either view:
#: ``<pos>_partner_movie_interface[_both]_<R>um[_<split>].mp4``.
MOVIE_GLOB = "*_partner_movie_interface_*.mp4"

#: The two views of the interface at R, one per interface scope family.
#: ``VIEW_BOTH`` colours both strains' interface cells
#: (``interface_both_<R>um``); ``VIEW_DEFAULT`` colours every cell of the channel
#: the scope keeps whole — the prototroph — and the other strain's interface cells
#: (``interface_<R>um``, the Applet's per-distance movie with the proximity
#: selection in place of its own-density filter). The default view
#: exists where ``growth_analysis`` wrote its scope: a prototroph/auxotroph pair.
VIEW_BOTH = "interface_both"
VIEW_DEFAULT = "interface"
VIEWS: tuple[str, ...] = (VIEW_BOTH, VIEW_DEFAULT)
#: back-compat: an older tree holds the movies in the condition directory
#: (`whole_chamber/radius_analysis/[<split>/]distance/<condition>/`) as
#: ``<pos>_partner_movie_whole_chamber[_<split>].mp4``, the split-less spelling
#: being the older still, with their ``_movies_manifest.json``. Kept only so a
#: run clears what an unmigrated tree still holds there;
#: the maintainers' one-off migration moves them instead of re-rendering.
LEGACY_MOVIE_PREFIX = f"_partner_movie{scope_file_suffix(WHOLE_CHAMBER)}"
LEGACY_MOVIE_GLOB = f"*{LEGACY_MOVIE_PREFIX}*.mp4"


def movie_scope(radius_um: float, view: str = VIEW_BOTH) -> str:
    """The scope an interface movie at ``radius_um`` belongs to: ``interface_both_<R>um``
    for the both-strains view, ``interface_<R>um`` for the default one.

    Args:
        radius_um: The interface distance, in µm.
        view: `VIEW_BOTH` (default, both strains at the interface) or `VIEW_DEFAULT`
            (the prototroph whole, the other strain at the interface).
    """
    return interface_scope(radius_um, both=view == VIEW_BOTH)


def partner_movie_name(
    pos: str, split: str | None, radius_um: float, view: str = VIEW_BOTH
) -> str:
    """``<pos>_partner_movie_<scope>[_<split>].mp4`` — the one spelling.

    Scope then split, like every scoped output.

    Args:
        pos: The position name, e.g. `Pos03`.
        split: The sanitised split token; `None` (an unsplit experiment) adds no split
            suffix.
        radius_um: The interface distance, in µm.
        view: `VIEW_BOTH` (default) or `VIEW_DEFAULT`; picks the scope in the name.
    """
    return (
        f"{pos}_partner_movie{scope_file_suffix(movie_scope(radius_um, view))}"
        f"{split_file_suffix(split)}.mp4"
    )


def movie_dir(
    analysis_dir: Path, radius_um: float, split: str | None, view: str = VIEW_BOTH
) -> Path:
    """``<analysis_dir>/<scope>/movies/[<split>/]`` — written and read.

    Args:
        analysis_dir: The experiment's `Growth_rates_analysis/` directory.
        radius_um: The interface distance, in µm.
        split: The sanitised split token; `None` (an unsplit experiment) adds no split
            subdirectory.
        view: `VIEW_BOTH` (default) or `VIEW_DEFAULT`; picks the scope directory.
    """
    return split_output_dir(
        scope_output_dir(analysis_dir, movie_scope(radius_um, view)) / MOVIES_SUBDIR,
        split,
    )


def _radius_root(analysis_dir: Path) -> Path:
    """``<analysis_dir>/whole_chamber/radius_analysis/`` — read and written."""
    return scope_output_dir(analysis_dir, WHOLE_CHAMBER) / RADIUS_ANALYSIS_DIR

#: The `plots/` family this stage USED to redraw per condition, now
#: retired: growth_movies draws it per scope. The names are kept
#: only so `PLOT_GLOBS` can clear what an earlier run left. Two variants:
#:   ``interface``                 — both channels restricted to interface cells
#:   ``chamber_<proto>_interface_<aux>`` — whole-chamber prototroph against interface
#:                                   auxotroph; which channel is which came from
#:                                   the sheet, so it is
#:                                   ``chamber_GFP_interface_mCherry`` on the usual pairing.
#: growth_movies' per-scope successor of that variant is retired too: the default
#: ``interface_<R>um`` scope IS that comparison.
INTERFACE_VARIANT = "interface"
CHAMBER_GFP_VARIANT = "chamber_GFP_interface_mCherry"
#: The chamber variant names the PROTOTROPH channel first; under an mCherry
#: prototroph (preset ``AuxProt``) it is the second spelling.
CHAMBER_VARIANTS: tuple[str, ...] = (CHAMBER_GFP_VARIANT, "chamber_mCherry_interface_GFP")


#: This runner's plot/table names inside a condition directory. Scoped like
#: MOVIE_GLOB: `distance/<condition>/` is shared with growth_radius_analysis's
#: own tables, so a directory-wide clear would delete the other stage's work.
#: The first cut (2026-09-03, one day on main) spelled the token
#: `chamber_gfp_interface_mch`, which the maintainers' output-tree audit flags as
#: a lower-case channel token — 576 contract problems over the 20260827 pair. Kept
#: here ONLY so the clear removes those files; nothing writes it.
_LEGACY_PLOT_TOKENS: tuple[str, ...] = ("chamber_gfp_interface_mch",)
#: One table per split, in `radius_analysis/[<split>/]`, joining every condition:
#: one row per (channel, level, condition, scope) with the mean/SD over positions.
#: This is the self-serve answer to "how do the rates move across no interface /
#: 5 / 10 / 15 µm / auto" — before it that comparison was a one-off script over
#: five files (the user, 2026-09-03). Ingested by growth_database.
INTERFACE_SUMMARY_NAME = "interface_growth_summary"
#: The chamber variant's token was built from the sheet's channel names, so it cannot be
#: enumerated here — an experiment whose strains are labelled anything else writes a
#: token this module never names, and a precise declaration would leave its files behind
#: on a narrower re-run. `chamber_*_interface_*` is the one widened
#: entry; every glob stays prefixed by this runner's own file families, so the clear
#: still cannot reach `growth_radius_analysis`'s tables in the same directory.
_CHAMBER_TOKEN_GLOB = "chamber_*_interface_*"
PLOT_GLOBS: tuple[str, ...] = tuple(
    g
    for v in (
        INTERFACE_VARIANT, *CHAMBER_VARIANTS, _CHAMBER_TOKEN_GLOB,
        *_LEGACY_PLOT_TOKENS,
    )
    for g in (
        f"growth_rates_{v}_*.png",
        f"*_sliding_window_distribution_{v}*.png",
        f"growth_data_{v}*.csv",
    )
)

_RENDER_BASE_BYTES = 900 * 2**20
_RENDER_FRAME_MULTIPLIER = 4  # figure + RGB buffer + encode staging per frame

_DEFAULTS: dict[str, Any] = {
    "skip_movies": False,
    "movie_smoothing_window": 3,
    "movie_smoothing_min_obs": 1,
}


#: One door for level→dict-key normalisation (`_helpers.factors.level_key`).
#: The local copy this replaces returned `float | None`, so every categorical
#: level keyed to None and collapsed into one bucket: with a six-entry manifest
#: on the 2026-07-01 experiment the lookup served ONE radius for all of them, silently.
_cm_key = level_key



#: Does a re-run of this stage SKIP work that is already complete? Read by
#: ``friendchip plan``. Declared, not inferred by symbol grep — that mis-classified
#: ``tracking`` and ``data_quality``. Kept honest by a
#: rule in the maintainers' test suite.
RESUMES_WORK = True

#: How many redo reasons ``preview_resume`` returns — a summary line, not a log.
_PREVIEW_REASON_SAMPLE = 3

# It cost 233 s on `20260820` while it read the raw partner-fraction table.
#: The preview reads condition manifests and stats files, never a data table: the
#: radius comes from the manifest, and the raw partner-fraction table is not an
#: input. Reading that table cost minutes on one experiment.
PREVIEW_IS_EXPENSIVE = False


def _movie_output_dir(mdir: Path, analysis_dir: Path, *, test: bool) -> Path:
    """Where a condition's movies are WRITTEN — reads always use ``mdir`` (`movie_dir`).

    Test mode renders 10 frames per movie of one position, so its movies must
    never land on top of a real render: they are the right filename holding a
    truncated movie, and because test mode also skips the resume record
    ([INV-21]) nothing on disk says so. Measured 2026-08-16 on the 2026-08-04 experiment:
    one ``--test --positions Pos06`` replaced four real ~2.5 MB movies with
    ~1.4 MB 10-frame renders, and the module's own comment claimed it had
    written to ``Verifications/``. Every sibling runner redirects (tracking,
    movies, lineage_selection, interaction_model, denoising); this one did not.

    The whole ``interface_both_<R>um/movies/`` subpath is mirrored under
    ``Verifications/``, so the split layout and the distance survive and two test
    runs of different conditions stay distinguishable. ``mdir`` is under
    ``analysis_dir`` by construction (`movie_dir`); a ``ValueError`` here is a real
    bug and must surface rather than fall through to the production tree.
    """
    if not test:
        return mdir
    return analysis_dir / VERIFICATIONS_DIR_NAME / mdir.relative_to(analysis_dir)


def _load_condition_radii(
    manifest_path: Path,
) -> tuple[dict[tuple[str, Any], float], str]:
    """Read a condition manifest → ({(channel, Cm) → radius_µm}, condition_name).

    The interaction-distance restructure writes ``distance/<condition>/manifest.json``
    listing the resolved per-(channel, Cm) radius (auto λ-ladder or manual R). The
    movies render at exactly those radii — never the retired 16.5 µm constant.
    """
    try:
        data = json.loads(manifest_path.read_text())
    except (OSError, ValueError) as exc:
        logger.warning("Could not read condition manifest %s: %s", manifest_path, exc)
        return {}, manifest_path.parent.name
    lookup: dict[tuple[str, Any], float] = {}
    for row in data.get("radii", []):
        try:
            ch = str(row["channel"])
            r_um = float(row["radius_microns"])
        except (KeyError, TypeError, ValueError):
            continue
        lookup[(ch, _cm_key(row.get("level")))] = r_um
    return lookup, str(data.get("condition", manifest_path.parent.name))


def _condition_provenance(
    manifest_path: Path,
) -> tuple[bool, dict[tuple[str, Any], str]]:
    """``(is_auto, {(channel, level_key) -> radius_source})`` for one condition.

    Kept separate from :func:`_load_condition_radii` rather than widening its
    return: that function's two-tuple is unpacked in four places including the
    tests, and this is only needed for the caption and the log line.

    ``is_auto`` is the whole point. Under ``auto`` the radius is resolved PER
    (channel, level), so a single ``partner_fraction`` threshold selects a
    different-sized population per level and the interface sets are not
    comparable ACROSS levels; the ``manual_*`` conditions pin one radius for
    every level and are comparable by construction. The decision and its
    measurements are recorded with the issue.
    """
    try:
        data = json.loads(manifest_path.read_text())
    except (OSError, ValueError) as exc:
        logger.warning("Could not read condition manifest %s: %s", manifest_path, exc)
        return False, {}
    sources: dict[tuple[str, Any], str] = {}
    for row in data.get("radii", []):
        try:
            ch = str(row["channel"])
        except (KeyError, TypeError):
            continue
        sources[(ch, _cm_key(row.get("level")))] = str(row.get("radius_source", ""))
    # Trust the manifest's own flag; fall back to the naming only if it is absent
    # (a manifest written before the flag existed).
    is_auto = bool(data.get("is_auto", str(data.get("condition", "")) == "auto"))
    return is_auto, sources


def _interface_caption(
    cond_name: str,
    radius_for_channel: Mapping[str, float],
    sources: Mapping[str, str],
    is_auto: bool,
    *,
    pair: tuple[str, str],
    whole_channel: str | None = None,
) -> str:
    """The one-line provenance strip burned into every interface frame.

    ``whole_channel`` (the default view): that channel is drawn over the
    whole chamber and says so instead of naming a radius. Absent, the strip is the
    both-strains view's, character for character.

    A movie leaves its directory; the radius that produced it does not follow.
    Names the condition, each channel's radius and how it was resolved, and -
    for ``auto`` - that the interface population is a WITHIN-level quantity.

    The radius is the one the proximity table was MEASURED at — the condition's
    own, exactly — so there is no snapped radius to name beside it any more
    (the "-> measured" note that named a snapped radius retired with the raw
    table).
    """
    parts = [cond_name]
    for ch in pair:
        if ch == whole_channel:
            parts.append(f"{ch} whole chamber")
            continue
        r = radius_for_channel.get(ch)
        if r is None:
            continue
        src = sources.get(ch, "")
        shown = f"{ch} {r:.1f} um"
        parts.append(shown + (f" ({src})" if src else ""))
    parts.append(
        "per-level radius - within-level only" if is_auto else "fixed radius"
    )
    parts.append("faint = beyond radius")
    return "  |  ".join(parts)


def _condition_radius(radii_lookup: Mapping[tuple[str, Any], float]) -> float | None:
    """The ONE radius a condition renders at — None when its manifest names several.

    A ``manual_<R>um`` manifest assigns R to every (channel, level). Only the
    retired ``auto`` condition resolved a radius per (channel, level); a manifest
    still carrying one predates the removal of ``auto``, and
    re-running growth_radius_analysis removes it. A non-positive radius is a refusal.
    """
    radii = {round(float(r), 6) for r in radii_lookup.values()}
    if len(radii) != 1:
        return None
    (radius,) = radii
    return radius if radius > 0 else None


def _condition_sources(
    sources: Mapping[tuple[str, Any], str], pair: tuple[str, str]
) -> dict[str, str]:
    """Each pair channel's ``radius_source`` from the manifest (``manual`` today).

    One per channel because the radius is uniform across levels (`_condition_radius`).
    """
    out: dict[str, str] = {}
    for ch in pair:
        src = next(
            (s for (c, _lvl), s in sorted(sources.items(), key=str) if c == ch and s), ""
        )
        if src:
            out[ch] = src
    return out


def _split_lineage_dir(
    tracking_root: Path, pos: str, channel: str, split: str | None
) -> SplitLineage | None:
    """One position-channel's lineage outputs for *split* — None when it has none.

    Chosen AMONG `channel_lineages`, the directories the movie's label stack is
    stitched from, so the interface verdicts and the frames they colour cannot come
    from different places. *split* is the analysis token (``radius_analysis/<split>/``,
    sanitised); a tracking split directory keeps the sheet's spelling (``starvedDrug``), so
    both sides go through `sanitize_split_label`. ``None`` = an unsplit experiment.
    """
    want = sanitize_split_label(split) if split else None
    for lin in channel_lineages(tracking_root / pos, channel, cuts=True):
        token = None if lin.split is None else sanitize_split_label(lin.split)
        if token == want:
            return lin
    return None


def _interface_dicts(
    tracking_root: Path,
    pos: str,
    split: str | None,
    radius: float,
    threshold: float,
    frame_map: Mapping[int, int] | None,
    *,
    pair: tuple[str, str],
) -> tuple[tuple[dict[tuple[int, int], bool], dict[tuple[int, int], bool]] | None, str]:
    """One proximal dict PER PAIR MEMBER, keyed by (track_id, STACK INDEX) — or a reason.

    The verdicts are the ``proximity`` stage's (`interface_verdicts`), the one
    interface definition every scope uses. Their ids are the label stack's, which is
    what the renderer looks cells up by. ``frame_map`` converts absolute frame
    numbers to indices on the stitched stack; a frame it does not name is not on the
    stack and is dropped. An empty map means unnumbered legacy input, where the frame
    already is the index.

    A cell-frame the table holds is classified even when it has no growth rate: it
    then draws as unmeasured, not as non-interface. Measured on the 20250612 copy
    (2026-10-01): identical to the raw-table classification on all 3,505,962
    cell-frames that table held; 660,519 rate-less interface cell-frames gained.
    """
    dicts: list[dict[tuple[int, int], bool]] = []
    for ch in pair:
        lin: SplitLineage | None = _split_lineage_dir(tracking_root, pos, ch, split)
        if lin is None:
            return None, (
                f"{ch} has no lineage directory for split {split or '(unsplit)'}"
            )
        verdicts = interface_verdicts(lin, [radius], threshold)
        if verdicts is None:
            return None, (
                f"no proximity table in {lin.lineage_dir} — run the proximity stage "
                "first"
            )
        at_radius = verdicts.get(float(radius))
        if at_radius is None:
            return None, (
                f"the proximity table in {lin.lineage_dir} has no {radius:g} µm "
                "column — re-run proximity with this distance in "
                "growth_radius_analysis.distances_microns"
            )
        out: dict[tuple[int, int], bool] = {}
        # A split cut out of a whole movie shares the movie's proximity table:
        # only its own frames are its verdicts.
        window = lin.window
        for (track_id, frame), selected in at_radius.items():
            if window is not None and not window[0] <= frame <= window[1]:
                continue
            if frame_map:
                idx = frame_map.get(frame)
                if idx is None:
                    continue
            else:
                idx = frame
            out[(track_id, idx)] = selected
        dicts.append(out)
    return (dicts[0], dicts[1]), ""


def _condition_manifests(base_dir: Path) -> list[Path]:
    """A ``radius_analysis/[<split>/]`` directory's condition manifests, ``manual_*``
    first. Two conditions at one radius would write one movie directory
    (`movie_dir` is keyed by R and split), so the first at each radius
    owns it and a later one is a named skip (`_duplicate_radius_reason`); the
    fixed-radius condition growth_radius_analysis writes sorts first."""
    return sorted(
        base_dir.glob(f"{DISTANCE_DIR}/*/manifest.json"),
        key=lambda m: (not m.parent.name.startswith("manual_"), m.parent.name),
    )


def _duplicate_radius_reason(owner: Path, radius: float) -> str:
    return (
        f"same radius ({radius:g} µm) as {owner.name}, whose movies own "
        f"{movie_scope(radius)}/{MOVIES_SUBDIR}/ — skipped"
    )


def _radius_base_dirs(
    config: Mapping[str, Any], radius_root: Path
) -> tuple[list[Path], list[str]]:
    """The `radius_analysis/[<split>/]` directories holding condition manifests that
    growth_radius_analysis's split selection covers, sorted, and the stale split
    folders left alone.

    The one door for run, preview and verify: a base directory is wherever
    growth_radius_analysis wrote `distance/<condition>/manifest.json`, kept only
    when its split is one that stage sweeps (`growth_radius_analysis.selected_splits`,
    through `selected_split_dirs`, the resolver its run asks). A restricted run
    leaves an earlier run's bundles for the other splits on disk; they are not
    rendered, and their movies are neither demanded nor removed. Nor
    are the bundles of a split ``splits.split_ranges`` no longer declares (or the
    pre-split flat one), which that stage leaves alone; those tracking folders are
    returned beside the directories, as `analysis_split_run_order` names them, for
    the stage message and ``details["stale_split_folders"]``.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        radius_root: growth_radius_analysis's output root
            (`whole_chamber/radius_analysis/`).
    """
    selected = _section(config, "growth_radius_analysis").get("selected_splits")
    left_out, stale = _stale_bundle_dirs(config, radius_root, selected)
    if not radius_root.is_dir():
        return [], stale
    in_scope = selected_split_dirs(radius_root, selected)
    return sorted(
        base
        for base in {
            m.parent.parent.parent
            for m in radius_root.glob(f"**/{DISTANCE_DIR}/*/manifest.json")
        }
        if (in_scope is None or base in in_scope) and base not in left_out
    ), stale


def _stale_bundle_dirs(
    config: Mapping[str, Any], radius_root: Path, selected: object
) -> tuple[set[Path], list[str]]:
    """The radius base directories only stale split folders feed, and those folders.

    Asked of growth_radius_analysis's own split door, so the movies render the
    splits that stage swept and name the folders it names. Empty
    without a Tracking tree, or on a split declaration two folders would share
    (that stage refuses it by name).
    """
    from friendchip.runners.growth_radius_analysis import _split_order

    tracking_root = _resolve_tracking_root(Path(source_directory(config) or "."))
    if tracking_root is None:
        return set(), []
    try:
        order, stale = _split_order(
            config, tracking_root,
            selected_splits=normalize_selected_splits(
                selected, key="growth_radius_analysis.selected_splits"
            ) or None,
            positions=_resolve_positions_int(config),
        )
    except ValueError:
        return set(), []
    return stale_split_output_dirs(radius_root, order, stale), list(stale)


def _split_token_of(base_dir: Path, radius_root: Path) -> str | None:
    """The split a `radius_analysis/[<split>/]` base directory belongs to (None = unsplit)."""
    try:
        rel = base_dir.relative_to(radius_root)
    except ValueError:
        return None
    return rel.parts[0] if rel.parts else None


def _interface_chunk_job(
    job: tuple[int, list[tuple[int, np.ndarray, np.ndarray]]],
    **kwargs: Any,
) -> None:
    """Render a contiguous run of frames serially inside one warm worker.

    The unit of parallelism is the chunk, so matplotlib is imported and the
    process acquired once per chunk instead of once per frame. Per-frame errors
    are logged and skipped rather than failing the whole chunk — one bad frame
    should not cost the other ~20 in the slice.
    """
    _start, frames = job
    variants = kwargs.pop("variants")
    for done, frame in enumerate(frames, start=1):
        # Every variant is drawn from THIS frame while it is in hand. All of a
        # position's condition-movies span the same stack and differ only in
        # which cells are greyed, so rendering them in separate passes shipped
        # the same frame arrays to workers once per movie — 12x on a 3-split,
        # 4-radius experiment, and that shipping (not the drawing) is what the
        # measured 118 s/movie was mostly spent on.
        for (
            temp_dir, chan_a_proximal, chan_b_proximal, lo, hi, caption, window,
        ) in variants:
            # Only this variant's own split range. A condition folder belongs to
            # ONE split, but every variant used to be rendered over the whole
            # stitched stack: measured on the 2025-05-29 experiment, radius_analysis_rich's
            # Pos01_partner_movie.mp4 held 526 frames of which 21 (frames 3–23)
            # carried any interface colour — 96% of a 32 MB movie was an
            # information-free grey preamble of other splits' frames.
            if not (lo <= frame[0] <= hi):
                continue
            try:
                _interface_frame_job(
                    frame,
                    temp_dir=temp_dir,
                    chan_a_proximal=chan_a_proximal,
                    chan_b_proximal=chan_b_proximal,
                    caption=caption,
                    # This variant's own split's brightness window.
                    chan_a_min=window[0],
                    chan_a_max=window[1],
                    chan_b_min=window[2],
                    chan_b_max=window[3],
                    **kwargs,
                )
            except Exception as exc:  # noqa: BLE001 - besteffort
                logger.warning("Frame %d render error: %s", frame[0], exc)
        report_job_progress(done, len(frames))


def _interface_frame_job(
    job: tuple[int, np.ndarray, np.ndarray],
    *,
    expt_config: str | None,
    temp_dir: str,
    chan_a_min: float,
    chan_a_max: float,
    chan_b_min: float,
    chan_b_max: float,
    chan_a_sw: dict,
    chan_b_sw: dict,
    chan_a_proximal: dict,
    chan_b_proximal: dict,
    caption: str | None = None,
) -> None:
    """Single-arg adapter for run_jobs_parallel (interface movie; the rest tinted)."""
    frame_idx, chan_a_frame, chan_b_frame = job
    render_growth_frame(
        frame_idx,
        chan_a_frame,
        chan_b_frame,
        expt_config,
        temp_dir,
        window_a=(chan_a_min, chan_a_max),
        window_b=(chan_b_min, chan_b_max),
        rates_a=chan_a_sw,
        rates_b=chan_b_sw,
        proximity_a=chan_a_proximal,
        proximity_b=chan_b_proximal,
        tint_far_cells=True,
        caption=caption,
    )


#: The interface cells a brightness ramp spans: ``(chan_a keys, chan_b keys)``.
_ScaleKeys = tuple[Collection[tuple[int, int]], Collection[tuple[int, int]]]


class MovieOutcome(enum.Enum):
    """What became of one submitted interface movie.

    The line between a SKIP and a FAILURE is the rule: a skip is a named,
    legitimate loss (rc=0 while another movie was written); a failure fails the
    position (rc=1), as it does in `growth_movies`.
    """

    #: This call encoded the movie.
    ENCODED = "encoded"
    #: SKIP: the condition's span held no renderable frame, so nothing was owed.
    EMPTY_SPAN = "empty_span"
    #: FAILURE: a frame the movie was owed did not render (not encoded).
    FRAME_FAILED = "frame_failed"
    #: FAILURE: the frames drew and the encoder did not write the movie.
    ENCODE_FAILED = "encode_failed"


def _make_interface_movies(
    chan_a_frames: np.ndarray,
    chan_b_frames: np.ndarray,
    variants: list[
        tuple[
            str,
            dict[tuple[int, int], bool] | None,
            dict[tuple[int, int], bool] | None,
            str,
        ]
    ],
    expt_config: str | None,
    chan_a_sliding_window_dict: dict[tuple[int, int], float],
    chan_b_sliding_window_dict: dict[tuple[int, int], float],
    *,
    pair: tuple[str, str],
    config: Mapping[str, Any] | None = None,
    frame_limit: int | None = None,
    scale_keys: _ScaleKeys | Mapping[str | None, _ScaleKeys] | None = None,
    variant_splits: Sequence[str | None] | None = None,
) -> list[MovieOutcome]:
    """Render EVERY condition-movie for one position in a single pass over frames.

    Returns one `MovieOutcome` per variant; only ``ENCODED`` means THIS call
    wrote that movie. The fix for "Finished" logged over a movie never written closed the half an existence check can detect (an empty span
    writes no file); the other half it cannot is a re-render that
    FAILS over a movie already on disk, because `encode_pngs_to_mp4` preserves
    the good previous file on purpose. The caller also checks the file. An empty
    span is a skip (``EMPTY_SPAN``); a lost frame or a failed encode is a
    failure, and the caller fails the position for it.

    ``variants`` is ``[(out_file, proximal_a, proximal_b, caption), …]`` — one
    entry per condition. They all span the same label stack and differ only in which cells
    are greyed, so one pass draws them all while each frame is in hand. A proximal
    dict of ``None`` colours every cell of that slot (the default view's whole-chamber
    prototroph); the span then comes from the other slot's keys.

    Two costs collapse. The frame arrays are shipped to workers ONCE instead of
    once per movie (12x on a 3-split, 4-radius experiment, and that shipping is
    what the measured 118 s/movie was mostly spent on), and the per-chunk process
    dispatch is likewise paid once. Peak memory is unchanged: the parent still
    holds one stack and each worker still receives only its own slice.

    ``frame_limit`` (test mode) caps each variant at the first N frames of ITS OWN
    span and ships only the union of those, so a ``--test`` run exercises every
    split instead of only the one that sorts first — see `_TEST_FRAMES_PER_MOVIE`.

    ``scale_keys`` is the interface population the brightness ramp spans, which is
    NOT the same set as ``variants`` on a partial re-render: the caller passes every
    condition this position is compared across, including the ones resume left
    alone. Deriving it from ``variants`` meant a single deleted movie came back on
    its own condition's distribution while its siblings kept the previous union —
    a colour change with every scientific input unmoved. Absent, it
    falls back to the variants' own union, which IS the whole population on a clean
    run.

    The window is per (position, split): ``scale_keys`` may be a
    mapping ``{split: (chan_a_keys, chan_b_keys)}`` and ``variant_splits`` names
    each variant's split. Splits are sequential media switches with very
    different rates, so one window over the position rendered the slow split
    dark; the conditions of ONE split still share a window, so they stay
    comparable. A bare pair (the shape from before the per-split window) is one population for every
    variant. A split the mapping does not name falls back to its own variants'
    union.
    """
    if not variants:
        return []
    num_frames = chan_a_frames.shape[0]

    # Window statistics come from the INTERFACE cells' own growth distribution
    # (the union across this position's conditions OF ONE SPLIT), not the whole
    # population - the movie colours only interface cells, so the ramp should span
    # what it actually draws. One window per (position, split) keeps that split's
    # condition movies comparable with each other and lets a slow split use its
    # own range, as `growth_movies` windows per split. Falls back to
    # the full distribution when no cell is classified (the all-grey degenerate
    # case).
    splits_of = (
        list(variant_splits) if variant_splits is not None
        else [None] * len(variants)
    )
    if len(splits_of) != len(variants):
        raise ValueError("variant_splits must name one split per variant")
    windows: dict[str | None, tuple[float, float, float, float]] = {}
    for split in dict.fromkeys(splits_of):
        keys = (
            scale_keys.get(split) if isinstance(scale_keys, Mapping) else scale_keys
        )
        if keys is not None:
            chan_a_iface_keys = set(keys[0])
            chan_b_iface_keys = set(keys[1])
        else:
            mine = [v for v, sp in zip(variants, splits_of, strict=True) if sp == split]
            chan_a_iface_keys = {
                k for _, gp, _, _ in mine for k, v in (gp or {}).items() if v
            }
            chan_b_iface_keys = {
                k for _, _, mp, _ in mine for k, v in (mp or {}).items() if v
            }
        chan_a_vals = [
            v for k, v in chan_a_sliding_window_dict.items() if k in chan_a_iface_keys
        ] or list(chan_a_sliding_window_dict.values())
        chan_b_vals = [
            v for k, v in chan_b_sliding_window_dict.items() if k in chan_b_iface_keys
        ] or list(chan_b_sliding_window_dict.values())
        a_min, a_max = _brightness_window(chan_a_vals, config)
        b_min, b_max = _brightness_window(chan_b_vals, config)
        windows[split] = (a_min, a_max, b_min, b_max)
        logger.info(
            "interface movie brightness windows (h^-1), split %s: "
            "%s [%.3f, %.3f], %s [%.3f, %.3f]",
            split or "(unsplit)", pair[0], a_min, a_max, pair[1], b_min, b_max,
        )

    # Each condition's frame range, read off its own interface data — the proximal
    # dicts are keyed by (track_id, stacked frame index) and a split's partner CSV
    # only covers that split's frames, so no split plumbing is needed here. A
    # variant with no data at all keeps the full span (nothing to narrow to).
    # Only indices ON the stack count: the caller builds these from a frame map
    # of the same stack, so an index past it is a caller defect — it used to be
    # shipped as `chan_a_frames[i]` and raise under --test.
    def _frame_span(gp: dict | None, mp: dict | None) -> tuple[int, int]:
        idx = [k[1] for k in (*(gp or {}), *(mp or {})) if 0 <= k[1] < num_frames]
        return (min(idx), max(idx)) if idx else (0, num_frames - 1)

    off_stack = sum(
        1 for _o, gp, mp, _c in variants for k in (*(gp or {}), *(mp or {}))
        if not 0 <= k[1] < num_frames
    )
    if off_stack:
        logger.warning(
            "%s: %d interface key(s) point outside the %d-frame stack — ignored",
            Path(variants[0][0]).stem, off_stack, num_frames,
        )

    spans = [_frame_span(gp, mp) for _out, gp, mp, _cap in variants]
    if frame_limit is not None:
        spans = [(lo, min(hi, lo + frame_limit - 1)) for lo, hi in spans]
    # The frames actually shipped to workers: the union of the (possibly narrowed)
    # variant spans, not the whole stack. Chunk jobs carry explicit indices and
    # `_interface_chunk_job` gates each variant on its own `lo <= f <= hi`, so a
    # non-contiguous set is drawn correctly; PNGs are encoded in numeric order.
    render_indices = (
        np.arange(num_frames) if frame_limit is None
        else np.array(sorted({i for lo, hi in spans for i in range(lo, hi + 1)}),
                      dtype=int)
    )

    temp_dirs = [friendchip_tempdir("frames_radius") for _ in variants]
    # Short if the encode loop is cut off by a raise; the caller zips on
    # `variants` and treats a missing outcome as "not encoded".
    encoded: list[MovieOutcome] = []
    try:
        # Thread pool: render_growth_frame is numpy + cv2 (no pyplot), so a chunk's
        # label arrays are shared, not pickled into a worker process.
        # Jobs are CHUNKS of frames — one task per frame made every frame pay a
        # process dispatch and a matplotlib figure setup. Concurrency comes from
        # `_n_workers` (cores, allocation-aware [INV-20]), never a fixed count.
        n_chunks = max(1, _n_workers(len(render_indices), cap=_MAX_FRAME_CHUNKS))
        bounds = np.array_split(render_indices, n_chunks)
        chunks = [
            (int(b[0]), [(int(i), chan_a_frames[i], chan_b_frames[i]) for i in b])
            for b in bounds if len(b)
        ]
        # Data-derived per-job budget, so concurrency sizes to the box instead of
        # to the core count (see _RENDER_BASE_BYTES).
        per_frame_bytes = 0
        for arr in (chan_a_frames[0] if len(chan_a_frames) else None,
                    chan_b_frames[0] if len(chan_b_frames) else None):
            per_frame_bytes += int(getattr(arr, "nbytes", 0) or 0)
        longest_chunk = max((len(b) for b in bounds if len(b)), default=1)
        ram_per_job = _RENDER_BASE_BYTES + (
            per_frame_bytes * longest_chunk * _RENDER_FRAME_MULTIPLIER
        )
        logger.info(
            "Interface render: %d chunk(s), longest %d frame(s), ~%.0f MiB/worker",
            len(chunks), longest_chunk, ram_per_job / 2**20,
        )
        _rep = itertools.count(1)
        _, failures = run_jobs_parallel(
            chunks,
            partial(
                _interface_chunk_job,
                variants=[
                    (td, gp, mp, lo, hi, cap, windows[sp])
                    for td, (_out, gp, mp, cap), (lo, hi), sp in zip(
                        temp_dirs, variants, spans, splits_of, strict=True
                    )
                ],
                expt_config=expt_config,
                chan_a_sw=chan_a_sliding_window_dict,
                chan_b_sw=chan_b_sliding_window_dict,
            ),
            config=config,
            backend="thread",
            ram_per_job_bytes=ram_per_job,
            # Main-thread callback, so this lands in whatever counter the caller
            # bound with job_progress() — the enclosing position's dashboard row.
            on_result=lambda *_: report_job_progress(next(_rep), len(chunks)),
            dashboard_title=f"{Path(variants[0][0]).stem} — frame chunks",
            # Results are discarded (progress rides on on_result); do not retain
            # them on the driver.
            accumulate_results=False,
        )
        for job, exc in failures:
            logger.warning("Frame chunk starting at %d failed: %s", job[0], exc)

        for temp_dir, (out_file, _gp, _mp, _cap), (lo, hi) in zip(
            temp_dirs, variants, spans, strict=True
        ):
            # A frame that failed (its own error, or its whole chunk's) must fail THIS
            # movie: encoding what was drawn is a silently shorter movie.
            # Measured against the frames the variant was owed.
            owed = {int(i) for i in render_indices if lo <= int(i) <= hi}
            drawn = {
                int(p.stem.split("_")[-1])
                for p in Path(temp_dir).glob("frame_*.png")
                if p.stem.split("_")[-1].isdigit()
            }
            lost = sorted(owed - drawn)
            if not owed:
                # Nothing was owed: the span held no renderable frame. A skip.
                logger.warning(
                    "%s: the condition's span holds no renderable frame — "
                    "not encoded", Path(out_file).name,
                )
                encoded.append(MovieOutcome.EMPTY_SPAN)
                continue
            if lost:
                logger.warning(
                    "%s: %d of %d frame(s) failed to render (first: frame %d) — "
                    "not encoded",
                    Path(out_file).name, len(lost), len(owed), lost[0],
                )
                encoded.append(MovieOutcome.FRAME_FAILED)
                continue
            encoded.append(
                MovieOutcome.ENCODED
                if _encode_frames_to_mp4(
                    temp_dir, out_file, label="radius-interface",
                    gpu_encode=_gpu_encode_setting(config),
                )
                else MovieOutcome.ENCODE_FAILED
            )
    finally:
        for temp_dir in temp_dirs:
            shutil.rmtree(temp_dir, ignore_errors=True)
    return encoded


def _clear_stale_movies(
    mdir: Path, keep: Collection[str], in_scope: Collection[str]
) -> list[str]:
    """Remove this runner's movies in *mdir* that this run did not produce.

    A position rendered last time but not this time keeps a superseded movie. Only
    ``MOVIE_GLOB`` is considered; a condition that rendered nothing is left alone;
    and *in_scope* limits deletion to the positions asked for, not the rest.

    """
    removed: list[str] = []
    for stale in sorted(mdir.glob(MOVIE_GLOB)):
        if stale.name in keep or stale.name not in in_scope:
            continue
        with contextlib.suppress(OSError):
            stale.unlink()
            removed.append(stale.name)
    return removed


def _clear_legacy_condition_movies(cond_dir: Path, positions: Collection[str]) -> list[str]:
    """back-compat: remove what an older run left in the CONDITION directory.

    Before the movies moved to their scope, they were written there.

    Bounded by *positions* like `_clear_stale_movies`: a ``--positions``
    run removes only its own positions' old movies. The old ``_movies_manifest.json``
    goes once no old movie is left, so the maintainers' one-off migration can still
    move the rest on a tree a narrowed run touched first. Only ``LEGACY_MOVIE_GLOB``
    and that manifest are matched: the directory is growth_radius_analysis's.
    """
    removed: list[str] = []
    for stale in sorted(cond_dir.glob(LEGACY_MOVIE_GLOB)):
        if stale.name.split(LEGACY_MOVIE_PREFIX, 1)[0] not in positions:
            continue
        with contextlib.suppress(OSError):
            stale.unlink()
            removed.append(stale.name)
    legacy_manifest = cond_dir / MOVIES_MANIFEST_NAME
    if legacy_manifest.is_file() and not any(cond_dir.glob(LEGACY_MOVIE_GLOB)):
        with contextlib.suppress(OSError):
            legacy_manifest.unlink()
            removed.append(legacy_manifest.name)
    return removed


#: Schema of an interface movie's resume PARAMS. ``1`` is every record written
#: before 2026-09-19; ``2`` adds ``scale_population``; ``3`` is the
#: proximity-table classification: ``radius_tolerance`` leaves
#: and ``interface_source`` arrives, so every earlier record compares stale and
#: re-renders once — the frames genuinely changed. Carried in
#: the condition manifest's ``schema_version`` rather than in the per-item
#: fingerprint, which holds two hashes and no room for a marker — and every item
#: in a manifest is rewritten in one pass, so they always share a schema.
_MOVIE_PARAMS_SCHEMA = 3

#: The first manifest ``schema_version`` whose ``items`` were hashed at params
#: schema 2. Below it the record was written over the narrower params and must be
#: compared against those — a hash computed over a DIFFERENT key set is absence
#: of evidence, not evidence of staleness, and calling it "parameters changed"
#: re-renders every interface movie in the corpus at ~118 s each.
_MANIFEST_SCHEMA_WITH_SCALE = 5
#: The first manifest ``schema_version`` whose items were hashed at params schema 3.
_MANIFEST_SCHEMA_WITH_PROXIMITY = 6


def _recorded_params_schema(mdir: Path) -> int:
    """The params schema this condition's manifest items were hashed under.

    ``0`` when there is no manifest: no record and an OLD record are different
    facts, the first fingerprinted at the current schema because there is nothing
    to stay compatible with. Same discipline as lineage's ``_recorded_input_schema``.
    """
    try:
        data = json.loads((mdir / MOVIES_MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
        return 0
    try:
        version = int(data.get("schema_version", 1))
    except (TypeError, ValueError):
        version = 1
    if version >= _MANIFEST_SCHEMA_WITH_PROXIMITY:
        return _MOVIE_PARAMS_SCHEMA
    return 2 if version >= _MANIFEST_SCHEMA_WITH_SCALE else 1


def _compare_params_schema(mdir: Path) -> int:
    """Which params schema THIS condition's record must be compared against.

    An OLD record is compared under the schema it was written at; an ABSENT one
    is fingerprinted at the current schema, because there is nothing to stay
    compatible with. Both ``run`` and ``preview_resume`` ask here, so the preview
    cannot disagree with the run about what is current ([INV-11]).
    """
    recorded = _recorded_params_schema(mdir)
    return recorded if recorded > 0 else _MOVIE_PARAMS_SCHEMA


_ALL_SPLITS: Any = object()


def _scale_population(
    base_specs: Sequence[_BaseSpec],
    analysis_dir: Path,
    pair: tuple[str, str],
    split: Any = _ALL_SPLITS,
) -> list[list[Any]]:
    """The comparison population one (position, split)'s interface movies share a ramp over.

    ``split`` limits it to the conditions of that split: the ramp is
    per split, so a sibling in ANOTHER split does not move this split's colours and
    must not stale its record. Omitted = every condition (the scope from before
    the per-split window).

    Every condition the position will be rendered at, with the radius each channel
    is classified at — the two things that decide which cells are "interface" and
    therefore which growth values the shared brightness window spans. Identity
    only; it is hashed, never read back. The same for every position since the
    radius stopped depending on the position's level.

    Recorded so that ADDING or re-resolving a sibling condition re-renders the
    whole set rather than leaving one movie on a ramp its siblings do not share. Keyed by the condition's path RELATIVE to the analysis
    directory, because the same experiment lives at a different absolute path on
    every machine.
    """
    out: list[list[Any]] = []
    for spec in base_specs:
        if split is not _ALL_SPLITS and spec.split != split:
            continue
        for cond_dir, radius, _cond_name in spec.conditions:
            out.append(
                [
                    _condition_key(cond_dir, analysis_dir),
                    {ch: round(float(radius), 6) for ch in sorted(pair)},
                ]
            )
    return sorted(out, key=lambda entry: str(entry[0]))


def _split_populations(
    base_specs: Sequence[_BaseSpec], analysis_dir: Path, pair: tuple[str, str]
) -> dict[str | None, list[list[Any]]]:
    """``{split: that split's scale population}``: the ONE ramp scope.

    Shared by `run` and `preview_resume` ([INV-11]). The brightness window is per
    (position, split), so the record of what it spans is too.
    """
    return {
        spec.split: _scale_population(base_specs, analysis_dir, pair, spec.split)
        for spec in base_specs
    }


def _view_scale_population(
    population: list[list[Any]], whole_channel: str | None
) -> list[list[Any]]:
    """The population a view's ramp is recorded over. The both-strains view's is
    ``population`` unchanged (its records stay current); the default view keeps its
    whole-chamber channel's every cell in its ramp, so its record says which."""
    if whole_channel is None:
        return population
    return [["whole_channel", whole_channel], *population]


def _condition_key(cond_dir: Path, analysis_dir: Path) -> str:
    """A condition's identity across machines — its path under the analysis dir."""
    try:
        return cond_dir.resolve().relative_to(analysis_dir.resolve()).as_posix()
    except (OSError, ValueError):
        return cond_dir.name


def _movie_resume_params(
    radius_for_channel: Mapping[str, float],
    threshold: float,
    smoothing_window: int,
    smoothing_method: str,
    smoothing_min_obs: int,
    *,
    is_auto: bool = False,
    radius_sources: Mapping[str, str] | None = None,
    config: Mapping[str, Any] | None = None,
    scale_population: Sequence[Any] | None = None,
    params_schema: int = _MOVIE_PARAMS_SCHEMA,
    whole_channel: str | None = None,
) -> dict[str, Any]:
    """Everything that changes a movie's CONTENT without changing its filename.

    ``whole_channel`` is the default view's: the channel drawn over the
    whole chamber. Recorded only when set, so a both-strains movie's params — and
    the 6,330 records on disk — hash exactly as before.

    The radius is the one that matters and the one existence cannot see: the same
    `<pos>_partner_movie.mp4` is written at whatever radius the ladder resolved
    that run, which is exactly how a directory of movies from two runs at
    different radii became distinguishable only by mtime.

    ``cross_level_comparable`` is recorded here rather than only logged because
    it is a property OF THIS MOVIE that a reader needs months later,
    and because it rides the burned-in caption - which is frame content, so a
    movie rendered before the caption existed is genuinely stale and SHOULD
    re-render rather than be resumed as current.

    ``radius_sources`` rides the caption for the same reason, and it is the half
    the inputs cannot see: the sources live in the condition's ``manifest.json``,
    which is not among ``_movie_resume_inputs``, so a ladder that re-resolved the
    SAME radius by a different rung changed the burned-in provenance and nothing
    re-rendered. ``interface_source`` names which table classified
    the cells: the proximity table since params schema 3.

    ``scale_population`` is the SIBLINGS' half, and it is the only entry here that
    is not a property of this movie alone: the brightness ramp is shared across a
    position's conditions, so adding or re-resolving a sibling moves THIS movie's
    colours without touching any of its own inputs. Omitted at
    params schema 1 so a record written before 2026-09-19 reproduces its hash
    exactly — see ``_recorded_params_schema``.
    """
    params: dict[str, Any] = {
        "cross_level_comparable": not bool(is_auto),
        "radius_microns": {k: round(float(v), 6) for k, v in
                           sorted(radius_for_channel.items())},
        "radius_sources": dict(sorted((radius_sources or {}).items())),
        "partner_fraction_threshold": float(threshold),
        "smoothing_window": int(smoothing_window),
        "smoothing_method": str(smoothing_method),
        "smoothing_min_obs": int(smoothing_min_obs),
        "brightness_scale": _brightness_scale_setting(config),
        # Frame content: non-interface cells carry a faint channel tint instead of
        # one grey. Recorded so a movie rendered before it re-renders.
        "noninterface_tint": True,
    }
    if params_schema > 1:
        params["params_schema"] = int(params_schema)
        params["scale_population"] = list(scale_population or [])
    if params_schema > 2:
        params["interface_source"] = "proximity_table"
    if whole_channel is not None:
        params["view"] = VIEW_DEFAULT
        params["whole_channel"] = str(whole_channel)
    return params


class _PendingMovie(NamedTuple):
    """One (position × condition) the resume pre-pass decided must be rendered.

    Everything the render path needs is resolved ONCE in the pre-pass and
    carried here — the radii and each channel's ``radius_source`` — so the
    caption, the resume record and `_movies_manifest.json` cannot each derive it
    a little differently.
    """

    cond_dir: Path
    base_dir: Path
    split: str | None
    radii: dict[str, float]
    sources: dict[str, str]
    cond_name: str
    #: Where its movie and record live, which view, and the channel the default
    #: view keeps whole (None for the both-strains view).
    mdir: Path | None = None
    view: str = VIEW_BOTH
    whole: str | None = None


def _movie_resume_inputs(
    tracking_root: Path,
    pos: str,
    cache: dict[str, list[Path]] | None = None,
) -> list[Path]:
    """What a position's interface movies are actually derived from.

    The lineage tables carry the labels and the growth rates; the proximity
    tables carry the partner fractions the classification reads
    (the raw radius table is no longer an input). Identity
    only — ``fingerprint_inputs`` stats these, it does not open them. The
    condition's radius is in the params, not here.

    Cached per position because the answer does not depend on the CONDITION
    while the caller asks once per condition: listing every channel's lineage
    folders through the door and checking which files exist is not free over SMB,
    where these experiments normally live.

    Every channel's lineage outputs, through the door (`position_lineages`) the
    render reads them by, never a walk of the position's tree: that walk also
    found a lineage ``--test`` run's ``Verifications/lineage/`` and re-rendered
    the position next run. Each group stays in path order and
    names only files that exist, as the walk did, so a record written before
    this still matches.
    """
    if cache is not None and pos in cache:
        return cache[pos]
    out: list[Path] = []
    lineages = position_lineages(tracking_root / pos, cuts=True)
    for path_of in (
        lambda lin: lin.updated_csv,
        lambda lin: lin.tracks_h5,
        lambda lin: lin.proximity_csv,
    ):
        out.extend(sorted(p for p in map(path_of, lineages) if p.is_file()))
    if cache is not None:
        cache[pos] = out
    return out


class _BaseSpec(NamedTuple):
    """One ``radius_analysis/[<split>/]`` directory and the conditions under it."""

    base_dir: Path
    #: The analysis split token (``None`` = unsplit) — which lineage directory
    #: each condition's verdicts are read from (`_split_lineage_dir`).
    split: str | None
    #: ``(condition dir, radius µm, condition name)`` per ``distance/<condition>/``.
    conditions: list[tuple[Path, float, str]]


class _Target(NamedTuple):
    """One movie directory: a condition rendered in one view."""

    cond_dir: Path
    mdir: Path
    view: str
    radius: float
    split: str | None
    base_dir: Path
    cond_name: str


@dataclass(frozen=True)
class _MovieScope:
    """Everything the resume decision needs, before a single frame is drawn.

    ``run()`` and :func:`preview_resume` both take their scope from
    :func:`_resolve_movie_scope`, so the pre-pass that decides "is this movie
    current?" and the preview that reports the same answer cannot enumerate
    different conditions or fingerprint different parameters ([INV-11]).

    ``error`` set means the scope could not be built; ``skip`` distinguishes the
    two reasons, and the distinction is load-bearing. `growth_radius_analysis`
    SKIPS at rc=0 on a declared monoculture — partner proximity needs a partner —
    so its consumer finding no tree is "does not apply", not "failed". Reading
    that as a failure aborted `reanalyse` on the last stage of an otherwise clean
    single-channel run (measured on the 2026-07-22 experiment).
    """

    source_dir: Path | None = None
    tracking_root: Path | None = None
    #: The root every condition path is made relative to, so a resume record
    #: reads the same on a machine that mounts the experiment elsewhere.
    analysis_dir: Path | None = None
    positions: list[str] = dataclass_field(default_factory=list)
    base_specs: list[_BaseSpec] = dataclass_field(default_factory=list)
    condition_provenance: dict[Path, tuple[bool, dict[tuple[str, Any], str]]] = (
        dataclass_field(default_factory=dict)
    )
    #: ``{condition radius µm: interface cut}`` (`interface_thresholds`).
    threshold: dict[float, float] = dataclass_field(default_factory=dict)
    smoothing_window: int = 1
    smoothing_method: str = ""
    smoothing_min_obs: int = 1
    error: str = ""
    skip: bool = False
    #: The tracking folders of splits ``splits.split_ranges`` no longer declares
    #: (the pre-split root as ``(root)``), whose radius bundles are not rendered
    #: (`_radius_base_dirs`). Set on an error too, so the
    #: stage names them whatever it returns.
    stale_split_folders: list[str] = dataclass_field(default_factory=list)
    #: ``{interface_<R>um: unselected_by_position}`` for each default-view scope
    #: growth_analysis wrote (`scopes_available`): the channel kept whole there,
    #: per position. Absent scope = no default-view movie at R.
    default_whole: dict[str, Any] = dataclass_field(default_factory=dict)

    @property
    def targets(self) -> list[_Target]:
        """Every movie directory, both views: the both-strains one for each
        condition, the default one where its scope was written."""
        assert self.analysis_dir is not None
        out: list[_Target] = []
        for spec in self.base_specs:
            for cd, r, name in spec.conditions:
                for view in VIEWS:
                    if view == VIEW_DEFAULT and movie_scope(r, view) not in self.default_whole:
                        continue
                    out.append(_Target(
                        cd, movie_dir(self.analysis_dir, r, spec.split, view), view,
                        r, spec.split, spec.base_dir, name,
                    ))
        return out

    def whole_channel(self, target: _Target, pos: str) -> str | None:
        """The channel the default view keeps whole at ``pos``; None for the
        both-strains view, or :data:`NOT_IN_SCOPE` where the position has no pair."""
        if target.view != VIEW_DEFAULT:
            return None
        value = resolve_unselected(
            self.default_whole.get(movie_scope(target.radius, target.view)),
            _parse_position_index(pos) or -1,
        )
        return value if value else NOT_IN_SCOPE


def _cell_props_refusal(
    config: Mapping[str, Any], tracking_root: Path, positions: Sequence[str]
) -> str | None:
    """The refusal of a lineage table built without its cell properties, over the
    tables a run stitches its stacks from; shared by `run` and its
    verifier.

    Every lineage directory (`channel_lineages`) of the pair's two channels
    (`channel_pair`) at *positions*, as `run` loads them. Such a table has no growth
    rate (the rate is fitted from each cell's area), so a movie drawn beside it
    would colour its interface cells by an earlier run's table, or by none.
    """
    pair = {c.lower() for c in channel_pair(config)}
    declared = [entry[0] for entry in _resolve_split_ranges(config)]
    lineages: list[SplitLineage] = []
    for pos in positions:
        pos_tracking = tracking_root / pos
        if not pos_tracking.is_dir():
            continue
        for channel in tracking_channel_names(pos_tracking):
            if channel.lower() in pair:
                # A split cut out of date, or not cut yet, is listed, to be
                # named.
                lineages.extend(channel_lineages(
                    tracking_root / pos, channel, cuts=True, unfinished=True,
                    declared=declared,
                ))
    return skipped_cell_props_refusal(
        lin.lineage_dir for lin in lineages
    ) or stale_cut_refusal(config, lineages)


def _resolve_movie_scope(
    config: Mapping[str, Any], *, test: bool = False
) -> _MovieScope:
    """Resolve positions, condition manifests and raw rows — no rendering."""
    src_str = source_directory(config)
    if not src_str:
        return _MovieScope(error="source_directory not set in config")
    source_dir = Path(src_str)

    grm_cfg = _section(config, "growth_radius_movies")
    smoothing_window = max(
        1, int(grm_cfg.get("movie_smoothing_window", _DEFAULTS["movie_smoothing_window"]))
    )
    smoothing_method = config_choice(config, "growth_radius_movies.movie_smoothing_method")
    smoothing_min_obs = max(
        1, int(grm_cfg.get("movie_smoothing_min_obs", _DEFAULTS["movie_smoothing_min_obs"]))
    )
    # The one resolver growth_analysis's interface scopes also read.

    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    radius_root = _radius_root(analysis_dir)
    # A base directory is wherever growth_radius_analysis wrote condition
    # manifests, within its split selection (`_radius_base_dirs`).
    base_dirs, stale_folders = _radius_base_dirs(config, radius_root)
    if not base_dirs:
        declared_fluor = experiment_fluor_channels(
            Path(source_directory(config)), dict(config)
        )
        if 0 < len(declared_fluor) < 2:
            return _MovieScope(
                stale_split_folders=stale_folders,
                skip=True,
                error=(
                    "Skipped: interface movies need two fluorescence channels, "
                    f"this experiment declares {sorted(declared_fluor)}"
                ),
            )
        selected = normalize_selected_splits(
            _section(config, "growth_radius_analysis").get("selected_splits"),
            key="growth_radius_analysis.selected_splits",
        )
        if selected and radius_root.is_dir():
            return _MovieScope(
                stale_split_folders=stale_folders,
                error=(
                    f"No condition manifests under {radius_root} for the splits "
                    f"growth_radius_analysis.selected_splits names ({', '.join(selected)})."
                    " Run growth_radius_analysis first."
                )
            )
        if stale_folders and radius_root.is_dir():
            # Only bundles of undeclared splits: the tree is there, the declared
            # splits' are not (run() appends the note naming the stale ones).
            return _MovieScope(
                stale_split_folders=stale_folders,
                error=(
                    f"No condition manifests under {radius_root} for the splits "
                    "splits.split_ranges declares. Run growth_radius_analysis first."
                ),
            )
        legacy = sorted(
            d.name for d in analysis_dir.glob("*") if d.is_dir() and "_r1" in d.name
        ) if analysis_dir.is_dir() else []
        hint = (
            f" Found pre-restructure radius dirs ({', '.join(legacy)}); re-run "
            "growth_radius_analysis to produce the radius_analysis/ tree."
            if legacy else " Run growth_radius_analysis first."
        )
        return _MovieScope(
            stale_split_folders=stale_folders,
            error=f"No '{RADIUS_ANALYSIS_DIR}/' tree under {radius_root.parent}.{hint}"
        )

    base_specs: list[_BaseSpec] = []
    condition_provenance: dict[Path, tuple[bool, dict[tuple[str, Any], str]]] = {}
    threshold: dict[float, float] = {}
    for base_dir in base_dirs:
        conditions: list[tuple[Path, float, str]] = []
        owner_at: dict[float, Path] = {}
        for manifest in _condition_manifests(base_dir):
            radii_lookup, cond_name = _load_condition_radii(manifest)
            radius = _condition_radius(radii_lookup)
            if radius is not None and radius in owner_at:
                logger.warning(
                    "%s: %s %s", base_dir.name, manifest.parent.name,
                    _duplicate_radius_reason(owner_at[radius], radius),
                )
                continue
            if radius is not None and radius not in threshold:
                try:
                    threshold.update(interface_thresholds(config, [radius]))
                except ValueError as exc:
                    # A condition at a distance the config names no cut for: a
                    # named skip, never another distance's cut.
                    logger.warning("%s: %s skipped — %s", base_dir.name,
                                   manifest.parent.name, exc)
                    continue
            if radius is None:
                # A per-(channel, level) radius is the retired `auto` condition;
                # a re-run of growth_radius_analysis removes it.
                logger.warning(
                    "%s: %s does not name one radius for every channel and level "
                    "(%d distinct) — skipped; re-run growth_radius_analysis",
                    base_dir.name, manifest.parent.name,
                    len({round(float(r), 6) for r in radii_lookup.values()}),
                )
                continue
            conditions.append((manifest.parent, radius, cond_name))
            owner_at[radius] = manifest.parent
            condition_provenance[manifest.parent] = _condition_provenance(manifest)
        if conditions:
            base_specs.append(
                _BaseSpec(base_dir, _split_token_of(base_dir, radius_root), conditions)
            )

    if not base_specs:
        return _MovieScope(
            stale_split_folders=stale_folders,
            error=(
                f"No condition manifests found under {analysis_dir}/"
                f"{RADIUS_ANALYSIS_DIR}/**/{DISTANCE_DIR}/. "
                "Re-run growth_radius_analysis."
            )
        )

    default_whole = _default_view_scopes(
        analysis_dir, {r for spec in base_specs for _cd, r, _n in spec.conditions}
    )

    tracking_root = source_dir / TRACKING_DIR_NAME
    if not tracking_root.is_dir():
        # A MOVIE input. A `skip_movies` run renders nothing and only clears what
        # an earlier run left, so it must not be refused for want of the Tracking
        # tree; a run that wants movies still refuses.
        if not _effective_movie_mode(config, test=test).skip_movies:
            return _MovieScope(
                stale_split_folders=stale_folders,
                error=(
                    f"Tracking directory not found: {tracking_root}. "
                    "Run tracking + lineage first."
                )
            )
        logger.info(
            "No Tracking tree at %s — nothing to render (skip_movies is set).",
            tracking_root,
        )
        positions = sorted(
            _resolve_positions(config), key=lambda n: _parse_position_index(n) or 0
        )
    else:
        positions = _discover_positions(tracking_root, _resolve_positions(config), config=config)
    if test:
        positions = positions[:1]

    return _MovieScope(
        stale_split_folders=stale_folders,
        source_dir=source_dir,
        tracking_root=tracking_root,
        analysis_dir=analysis_dir,
        positions=positions,
        base_specs=base_specs,
        condition_provenance=condition_provenance,
        threshold=threshold,
        smoothing_window=smoothing_window,
        smoothing_method=smoothing_method,
        smoothing_min_obs=smoothing_min_obs,
        default_whole=default_whole,
    )


def _default_view_scopes(
    analysis_dir: Path, radii: Collection[float]
) -> dict[str, Any]:
    """``{interface_<R>um: unselected_by_position}`` for each radius whose default
    scope growth_analysis wrote (a prototroph/auxotroph pair), read from its record
    like every scoped stage. One door for run, preview and verify ([INV-11])."""
    available = set(scopes_available(analysis_dir))
    out: dict[str, Any] = {}
    for radius in sorted(radii):
        name = movie_scope(radius, VIEW_DEFAULT)
        if name not in available:
            continue
        try:
            out[name] = unselected_by_position(analysis_dir, name)
        except ValueError as exc:
            logger.warning("%s: no default-view movies — %s", name, exc)
    return out


class _MovieMode(NamedTuple):
    """The execution mode ``run()`` will actually be in — one decision, two readers.

    ``run()`` and ``preview_resume()`` share ``_resolve_movie_scope`` ([INV-11]), but
    the mode was decided twice and the two spellings disagreed: the preview forced
    only on ``--force`` while ``run()`` forces on ``test`` as well (test renders land
    in ``Verifications/`` and may never satisfy a real record), and the preview did
    not read ``skip_movies`` at all. So ``preview_resume(test=True)`` promised SKIP
    for movies the run always re-renders, and counted movie REDOs for a plot-only
    invocation that renders none. Sharing the scope resolver does not
    prove these branches agree — only sharing the decision does.
    """

    #: Every movie re-renders regardless of its record.
    no_resume: bool
    #: ``growth_radius_movies.skip_movies``: no movie is rendered, whatever resume
    #: says; the run only clears the retired outputs an earlier run left.
    skip_movies: bool


def _effective_movie_mode(
    config: Mapping[str, Any], *, test: bool = False
) -> _MovieMode:
    """How ``run(config, test=test)`` will behave. The one door for both readers.

    ``skip_movies`` goes through `config_switch`: `bool()` read a
    quoted ``"false"`` as on and rendered nothing. Raises `ValueError` naming the
    key, which run, the preview and verify each answer first, as a refusal.
    """
    return _MovieMode(
        no_resume=bool(test or force_recompute(config)),
        skip_movies=config_switch(
            config, "growth_radius_movies.skip_movies",
            default=bool(_DEFAULTS["skip_movies"]),
        ),
    )


def _draw_pair(config: Mapping[str, Any], expt_config: str | None) -> tuple[str, str]:
    """`channel_pair` in the renderer's draw order: slot A is drawn over slot B
    where masks overlap, and `growth_movies` fills the slots by cell type
    (`renderer_slots`, prototroph first). Filling them in config order instead
    drew an AuxProt experiment's auxotroph on top here and its prototroph on top
    there. Only the ORDER changes; the two channels are the pair's.
    """
    pair = channel_pair(config)
    first, second = channel_display_order(list(pair), expt_config)
    return (first, second)


def preview_resume(
    config: Mapping[str, Any], *, test: bool = False
) -> ResumePreview:
    """How many interface movies a re-run would SKIP, and how many re-render.

    Read by ``friendchip plan``. The unit is one movie —
    (position × condition) — which is exactly the unit ``run()``'s own resume
    pre-pass works in, and it asks the same ``item_is_complete`` against the same
    ``_movie_resume_params`` / ``_movie_resume_inputs``, from the scope
    ``_resolve_movie_scope`` builds for both.

    Building that scope reads the condition manifests and stats the inputs —
    no data table since the raw radius table stopped being one.

    A skip reason from the producer (a declared monoculture has no partner, so
    there is nothing to render) is a NOTE, not zero movies: those are different
    facts. So are the two modes in which ``run()`` renders regardless of any
    record — ``--test``/``--force`` and render-nothing ``skip_movies`` — which come from
    the shared `_effective_movie_mode`, because deciding them twice is how the
    preview came to promise SKIP for work the run always redoes.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Preview the test-mode run, which never resumes: the answer is a note that
            every movie re-renders into `Verifications/`, not a count.
    """
    try:
        mode = _effective_movie_mode(config, test=test)
    except ValueError as exc:
        return ResumePreview(
            "growth_radius_movies", note=f"growth_radius_movies would refuse to run: {exc}"
        )
    # Both of these are properties of the RUN, decided before anything is read —
    # and each is reported the way its sibling `growth_movies` reports it, as a
    # note rather than a count, because "0 to skip" reads as "nothing already
    # done".
    if mode.skip_movies:
        return ResumePreview(
            "growth_radius_movies",
            note=(
                "growth_radius_movies.skip_movies is set — no movie renders; the "
                "stage only clears retired outputs"
            ),
        )
    if mode.no_resume:
        return ResumePreview(
            "growth_radius_movies",
            note=(
                "--test / --force recompute by construction: every movie re-renders"
                + (f" into {VERIFICATIONS_DIR_NAME}/" if test else "")
            ),
        )
    scope = _resolve_movie_scope(config, test=test)
    if scope.error:
        return ResumePreview("growth_radius_movies", note=scope.error)
    if not scope.positions:
        return ResumePreview("growth_radius_movies", note="no positions to render")

    targets = scope.targets
    previous_items = {
        str(t.mdir): load_manifest_items(t.mdir / MOVIES_MANIFEST_NAME) for t in targets
    }
    previous_schema = {str(t.mdir): _compare_params_schema(t.mdir) for t in targets}
    _inputs_cache: dict[str, list[Path]] = {}

    skip = redo = 0
    reasons: list[str] = []
    # [INV-11]: the preview and the run must resolve the SAME pair, or the
    # records they compare are keyed differently.
    pair = _draw_pair(
        config,
        resolve_expt_config(config, scope.source_dir, "growth_radius_movies")
        if scope.source_dir is not None
        else None,
    )
    for pos in scope.positions:
        if scope.tracking_root is None or not (scope.tracking_root / pos).is_dir():
            continue
        # One population per (position, SPLIT), shared by every condition of that
        # split it renders - the ramp is, so the record of it must be ([INV-11]:
        # run builds the identical value from the identical scope).
        split_populations = _split_populations(
            scope.base_specs, scope.analysis_dir or Path(), pair
        )
        for target in targets:
            whole = scope.whole_channel(target, pos)
            if whole == NOT_IN_SCOPE:
                continue  # no pair at this position: no default-view movie
            radius = target.radius
            is_auto, cond_sources = scope.condition_provenance.get(
                target.cond_dir, (False, {})
            )
            decision = item_is_complete(
                target.mdir,
                partner_movie_name(pos, target.split, radius, target.view),
                previous_items.get(str(target.mdir)),
                inputs=_movie_resume_inputs(scope.tracking_root, pos, _inputs_cache),
                params=_movie_resume_params(
                    {ch: radius for ch in pair}, scope.threshold[radius],
                    scope.smoothing_window, scope.smoothing_method,
                    scope.smoothing_min_obs,
                    is_auto=is_auto,
                    radius_sources=_condition_sources(cond_sources, pair),
                    config=config,
                    scale_population=_view_scale_population(
                        split_populations[target.split], whole
                    ),
                    params_schema=previous_schema[str(target.mdir)],
                    whole_channel=whole,
                ),
                force=mode.no_resume,
            )
            if decision.complete:
                skip += 1
                continue
            redo += 1
            if len(reasons) < _PREVIEW_REASON_SAMPLE:
                reasons.append(
                    f"{movie_scope(radius, target.view)}/{pos}: {decision.reason}"
                )

    return ResumePreview(
        "growth_radius_movies", skip=skip, redo=redo, reasons=tuple(reasons)
    )


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Render interface-only growth movies driven by partner-fraction radius data.

    Cells above partner_fraction_threshold at radius_microns are colour-coded by
    growth rate; all other cells carry a faint tint of their channel's colour
    (`growth_movies.noninterface_tint()`, always on and not a setting), so which
    strain a far cell is stays legible.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: Test mode (`--test`): only the first (lowest-numbered) position, each
            movie cut to `_TEST_FRAMES_PER_MOVIE` (10) frames inside its own split;
            movies go under `Growth_rates_analysis/Verifications/`, in the real tree's
            layout (`interface[_both]_<R>um/movies/[<split>/]`), instead of the real
            tree, and no resume record is read or written.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    # [INV-11] one scope resolver, shared with preview_resume: the pre-pass that
    # decides "is this movie current?" and the preview that reports the same
    # answer must enumerate the same conditions and fingerprint the same
    # parameters, or the preview lies about the run it predicts.
    try:
        _effective_movie_mode(config, test=test)
    except ValueError as exc:
        return StageResult("growth_radius_movies", 1, str(exc))
    scope = _resolve_movie_scope(config, test=test)
    # Folders of splits the config no longer declares (a renamed split, the
    # pre-split root): their radius bundles are not rendered, and they are named
    # on every return, as every split-reading stage names them.
    stale_folders = list(scope.stale_split_folders)
    stale_note = stale_split_note(stale_folders, verb="Not rendered")
    if stale_note:
        _emit(progress_callback, stale_note.strip())

    def _naming_stale(msg: str) -> str:
        # One sentence per message: the note follows a full stop.
        return msg.rstrip(".") + "." + stale_note if stale_note else msg

    if scope.error:
        _emit(progress_callback, scope.error) if scope.skip else None
        return StageResult(
            "growth_radius_movies", 0 if scope.skip else 1,
            _naming_stale(scope.error), {"stale_split_folders": stale_folders},
        )
    assert scope.source_dir is not None and scope.tracking_root is not None
    source_dir = scope.source_dir
    tracking_root = scope.tracking_root
    positions = scope.positions
    base_specs = scope.base_specs
    condition_provenance = scope.condition_provenance
    threshold = scope.threshold
    smoothing_window = scope.smoothing_window
    smoothing_method = scope.smoothing_method
    smoothing_min_obs = scope.smoothing_min_obs

    expt_config: str | None = resolve_expt_config(
        config, source_dir, "growth_radius_movies"
    )
    # The two strain channels this stage is ABOUT, resolved once. Everything
    # below — the stacks, the proximal dicts, the two panels, the caption — is
    # positional in it; nothing spells a fluorophore. Which of
    # the two is the donor stays a fact about the SHEET (`prototroph_channel`),
    # never about the order two directories were listed in.
    pair = _draw_pair(config, expt_config)
    # Each position's own colours (its sheet row), with pair[0] in slot A: the
    # renderer colours a slot by the cells of the channel in it.
    # A preset the config declares overrides the sheet for every position.
    pos_styles = (
        {
            pos: with_figure_colours(style, expt_config)
            for pos, style in position_styles(source_dir, dict(config)).items()
        }
        if getattr(expt_config, "table", None) else {}
    )
    pair_slots = dict(zip(RENDERER_SLOTS, pair, strict=True))
    # [INV-11] one mode decision, shared with preview_resume — see `_MovieMode`.
    mode = _effective_movie_mode(config, test=test)
    skip_movies = mode.skip_movies
    # A lineage table built without its cell properties has no growth rate to
    # colour a cell by: refused by name, before anything is cleared or written.
    # A skip_movies run reads no table, so it is not refused.
    if not skip_movies:
        refusal = _cell_props_refusal(config, tracking_root, positions)
        if refusal:
            return StageResult(
                "growth_radius_movies", 1, _naming_stale(refusal),
                {"stale_split_folders": stale_folders},
            )
    # The brightness scale is the growth movies' key: say when its absolute
    # window was not the configured range.
    window_note = None if skip_movies else absolute_window_note(config)
    if window_note:
        logger.warning(window_note)

    analysis_dir = source_dir / ANALYSIS_DIR_NAME

    # Split frame ranges from the config metadata map each split's local frame
    # numbering back onto one global timeline (see _load_stitched_lineage).
    split_ranges = _resolve_split_ranges(config)

    # The movies this run was ASKED for - the bound on stale-clearing.
    # Derived from the resolved position list, so a --positions run and a
    # narrowed positions.selected are both covered.
    targets = scope.targets
    _in_scope_movie_names = {
        partner_movie_name(p, t.split, t.radius, t.view)
        for p in positions for t in targets
    }

    n_conditions = sum(len(spec.conditions) for spec in base_specs)
    # Every movie directory in scope (`targets`: each condition in each view that
    # applies), whether or not it ends up with a movie — one that rendered
    # nothing still needs a manifest saying so. Keyed by the directory.
    _emit(
        progress_callback,
        f"Radius movies: {len(positions)} position(s) × {n_conditions} condition(s), "
        f"threshold={threshold}, skip={skip_movies}",
    )
    # State the comparability constraint rather than leaving it to be inferred
    # from a directory name. Under `auto` the radius is resolved per
    # (channel, level), so a single partner_fraction threshold selects a
    # different-sized population per level: measured 10.8%–77.6% of cells called
    # "interface" across three levels of ONE experiment, set by the radius and
    # not by the biology. Those sets are readable within a level and not across
    # levels; the manual_* conditions pin one radius for every level and are.
    _auto_conds = sorted(
        {n for cd, _l, n in
         (c for spec in base_specs for c in spec.conditions)
         if condition_provenance.get(cd, (False, {}))[0]}
    )
    if _auto_conds:
        logger.info(
            "Per-level radius in condition(s) %s — interface counts there are a "
            "WITHIN-level quantity; compare across levels using the fixed-radius "
            "manual_* conditions instead. Each frame carries its own radius.",
            ", ".join(_auto_conds),
        )

    # The interface tables and figures this stage used to draw per condition
    # are RETIRED: the interface scopes carry the
    # same rows (equal to the last digit on the 20250612 copy) and growth_movies
    # draws the family per scope, the chamber-vs-interface comparison included.
    # Clear what an earlier run left, in this stage's own name families only —
    # `distance/<condition>/` is shared with growth_radius_analysis's tables.
    if not test:
        for spec in base_specs:
            for cond_dir, _radius, _name in spec.conditions:
                _clear_stale_outputs(cond_dir, PLOT_GLOBS)
            _clear_stale_outputs(spec.base_dir, (f"{INTERFACE_SUMMARY_NAME}*.csv",))

    # Test mode writes into Verifications/ (`_movie_output_dir`) and renders 10
    # frames, so its outputs must never satisfy a real run's resume check (nor be
    # recorded as if they could); --force is the user's explicit "redo it".
    no_resume = mode.no_resume
    movies_written: list[str] = []
    # Which POSITIONS contributed at least one movie. A skip is recorded per
    # (condition, position) and is routinely legitimate — the `auto` ladder
    # refuses a radius more often than it resolves one — so the per-condition
    # skip lists cannot answer "did this position produce anything?".
    positions_with_movie: set[str] = set()
    #: Test-mode renders, which land in the Verifications/ mirror and are
    #: deliberately excluded from every real-run record.
    test_rendered: list[str] = []
    failures: list[str] = []
    # Report the losses, not just the survivors. Both of these used to be logged
    # only (and the label skip logged from inside the position loop), so a run
    # that skipped EVERY position still reported rc=0 with nothing to say why —
    # measured on the 2026-08-04 experiment, where the stage message read "Wrote 0 interface
    # movie(s)" and the checkpoint read `verified`.
    # Keyed by the condition DIRECTORY, never by `cond_dir.name`.
    # A standard split tree repeats every condition name — `rich/distance/auto`
    # and `poor/distance/auto` are two directories called "auto" — so a name-keyed
    # entry was written into the manifest of every same-named sibling. One
    # position missing interface data under `poor/…/auto` was published as a loss
    # under `rich/…/auto` as well, where its movie had rendered, and the verifier
    # surfaced that false claim. The experiment-wide position unions below are
    # deliberately unaffected: they answer "which positions produced nothing
    # ANYWHERE", a question the directory does not enter.
    skipped: list[tuple[str, str, str]] = []          # (cond_key, position, reason)
    # Submitted for render whose span held no frame to draw (a SKIP).
    # A frame or encode FAILURE is not here: it goes to `failures` and fails the
    # position. Kept apart from `skipped`, whose detail key names ONE cause ("no
    # interface data"); this one is a different cause and calling it that would be
    # the same status-record lie the rest of this runner has already been fixed
    # for. Both reach the manifest, which carries a per-entry reason.
    empty_spans: list[tuple[str, str, str]] = []       # (cond_key, position, reason)
    #: FAILURES: a frame did not render or the encoder wrote nothing.
    movies_lost: list[str] = []
    positions_without_labels: list[str] = []
    # {condition_dir: [movie filename, …]} — the per-condition render manifest,
    # written beside the movies so verification reads a record co-located with
    # the artifacts it describes ([INV-21]).
    rendered_by_condition: dict[str, list[str]] = {}
    # {condition_dir: {movie filename}} - movies this run OWED and did not
    # deliver: a frame or the encode failed, or the whole render raised. Their
    # older file stays on disk (it is the last good movie, and the next run
    # re-renders it); the manifest still does not name them, so verify calls
    # them stale. Filled at submission, emptied on success or on
    # an empty span (a skip owes nothing), so an exception leaves them in.
    owed_by_condition: dict[str, set[str]] = {}
    # {condition_dir: {movie filename: {channel: radius_µm}}} — the radius each
    # movie was actually rendered AT. The condition's own manifest.json carries
    # radii too, but growth_radius_analysis rewrites it every run, so it names
    # the CURRENT radii, not the ones these frames were classified with. Without
    # this a directory holding movies from two runs at different radii is
    # distinguishable only by mtime.
    radii_by_movie: dict[str, dict[str, dict[str, float]]] = {}
    # {condition_dir: {movie filename: {inputs_fingerprint, params_sha256}}} — the
    # resume record, carried in the SAME manifest so a directory has one record
    # rather than a verification one and a resume one that can disagree. Seeded
    # from the previous run's manifest and rewritten whole, so a movie this run
    # skipped stays recorded — without that `_clear_stale_movies` below would
    # delete exactly the movies resume just decided were still good.
    items_by_condition: dict[str, dict[str, dict[str, str]]] = {}
    # Every per-movie-directory map below is keyed by the directory, one per
    # (condition, view) since the default view got its own movie.
    previous_items = {
        str(t.mdir): load_manifest_items(t.mdir / MOVIES_MANIFEST_NAME) for t in targets
    }
    # Which params contract each existing record was written under. A record from
    # before `scale_population` existed is compared against the params it ACTUALLY
    # covered — see `_compare_params_schema`.
    previous_schema = {str(t.mdir): _compare_params_schema(t.mdir) for t in targets}
    resumed: list[str] = []
    # Movies accepted against a record written under the narrower params contract.
    # They are resumed, and what that CANNOT prove is that their brightness ramp spans
    # the current comparison population — so the run says so rather than resuming
    # quietly, and the record it leaves behind is at the full contract, so the next run
    # checks properly.
    legacy_records: list[str] = []
    # Movies that were due (no current record) but not rendered because
    # `skip_movies` is set. Counted so the report can say what it did NOT
    # certify: a skip run once read "Wrote 90" over 90 movies that were all
    # resumed from an earlier run while 90 others were never rendered.
    not_rendered_skip: int = 0
    # Per-run cache for the input listing: the same position's answer is asked
    # for once per condition. See `_movie_resume_inputs`.
    _inputs_cache: dict[str, list[Path]] = {}

    # Stage-level dashboard over POSITIONS. Like growth_movies, this stage's
    # parallel fan-out is per frame-chunk inside one position's movie set, so
    # the dashboard run_jobs_parallel builds counts chunks and restarts once
    # per position. make_dashboard's one-at-a-time guard stands the inner one
    # down; the chunk fan-out reports into this position's row instead.
    _dash = make_dashboard(
        positions, title=f"growth_radius_movies · {len(positions)} position(s)"
    )
    _dash_paths = _dash.progress_paths() if _dash is not None else {}
    with _dash if _dash is not None else contextlib.nullcontext():
        for pos in positions:
            _failures_before = len(failures)
            pos_tracking = tracking_root / pos
            if not pos_tracking.is_dir():
                continue
            # Absolute frame -> index on the channels' COMMON timeline, set once
            # both channels are loaded and aligned.
            frame_map: dict[int, int] = {}

            # Every channel folder on disk; the role match below keeps the pair's
            # two (`growth_radius_movies.channels` is retired).
            channel_list = tracking_channel_names(pos_tracking)

            # Resume pre-pass BEFORE the lineage load: the radius comes from the
            # condition manifest, so a current position costs a few stats, not a
            # stack read plus 4-8 renders.
            pending: list[_PendingMovie] = []
            # The conditions resume decided are CURRENT. They are not re-rendered, but
            # their interface cells are still part of the population the shared
            # brightness ramp spans, so they are carried to the render path.
            # Without them a partial re-render derived the ramp from the pending
            # conditions alone and the replacement movie came out on a different scale
            # from the siblings it is meant to be compared with — a colour change with
            # every scientific input unmoved.
            scale_only: list[_PendingMovie] = []
            # One population per (position, split): the ramp is shared across that
            # split's conditions, so the record of what it spans must be too.
            split_populations = _split_populations(base_specs, analysis_dir, pair)
            for target in targets:
                whole = scope.whole_channel(target, pos)
                if whole == NOT_IN_SCOPE:
                    # No prototroph/auxotroph pair at this position: growth_analysis
                    # left it out of interface_<R>um, so there is no default view.
                    continue
                cond_dir, radius, cond_name = target.cond_dir, target.radius, target.cond_name
                key = str(target.mdir)
                radius_for_channel = {ch: radius for ch in pair}
                movie_name = partner_movie_name(pos, target.split, radius, target.view)
                label = f"{movie_scope(radius, target.view)}/{pos}"
                # Same is_auto as the render path below. The pre-pass and
                # the writer must build this record identically or every
                # movie reads stale forever — computing it two ways is how a
                # resume record comes to disagree with itself.
                is_auto, cond_sources = condition_provenance.get(cond_dir, (False, {}))
                # Resolved ONCE here and carried in `pending` to the caption
                # and the manifest.
                src_for_channel = _condition_sources(cond_sources, pair)
                view_population = _view_scale_population(
                    split_populations[target.split], whole
                )
                # Two params dicts, and the difference is load-bearing. The
                # first is what this directory's EXISTING record was written
                # over, which is what it may be compared against; the second
                # is the full current contract, which is what replaces it.
                # Writing the comparison one back would make the narrower
                # check permanent — a sibling change would then never
                # invalidate anything. Same rule as lineage's record_params.
                compare_schema = previous_schema.get(key, _MOVIE_PARAMS_SCHEMA)
                record_params = _movie_resume_params(
                    radius_for_channel, threshold[radius],
                    smoothing_window, smoothing_method, smoothing_min_obs,
                    is_auto=is_auto,
                    radius_sources=src_for_channel,
                    config=config,
                    scale_population=view_population,
                    params_schema=_MOVIE_PARAMS_SCHEMA,
                    whole_channel=whole,
                )
                params = record_params if compare_schema >= _MOVIE_PARAMS_SCHEMA \
                    else _movie_resume_params(
                        radius_for_channel, threshold[radius],
                        smoothing_window, smoothing_method,
                        smoothing_min_obs,
                        is_auto=is_auto,
                        radius_sources=src_for_channel,
                        config=config,
                        params_schema=compare_schema,
                        whole_channel=whole,
                    )
                inputs = _movie_resume_inputs(tracking_root, pos, _inputs_cache)
                decision = item_is_complete(
                    target.mdir, movie_name, previous_items.get(key),
                    inputs=inputs, params=params,
                    force=no_resume,
                )
                log_resume_decision(label, decision)
                item = _PendingMovie(
                    cond_dir, target.base_dir, target.split,
                    radius_for_channel, src_for_channel, cond_name,
                    target.mdir, target.view, whole,
                )
                if decision.complete:
                    # Carry it forward into THIS run's manifest. Without this
                    # `_clear_stale_movies` deletes the very movies resume
                    # just decided were good, and the "wrote nothing is not a
                    # success" guard fails a fully-resumed run.
                    rendered_by_condition.setdefault(key, []).append(movie_name)
                    radii_by_movie.setdefault(key, {})[movie_name] = dict(
                        radius_for_channel
                    )
                    items_by_condition.setdefault(key, {})[movie_name] = (
                        item_fingerprint(inputs=inputs, params=record_params)
                    )
                    if params is not record_params:
                        legacy_records.append(label)
                    movies_written.append(str(target.mdir / movie_name))
                    positions_with_movie.add(pos)
                    resumed.append(label)
                    scale_only.append(item)
                    continue
                pending.append(item)

            if not pending:
                logger.info("%s: every condition already current — skipping", pos)
                if _dash is not None:
                    _dash.on_result(pos)
                gc.collect()
                continue

            if skip_movies:
                # Decided BEFORE the stacks are read: a run that renders nothing must
                # not pay a label-stack load per channel per position.
                not_rendered_skip += len(pending)
                logger.info(
                    "%s: skip_movies is set; %d movie(s) due and not rendered",
                    pos, len(pending),
                )
                if _dash is not None:
                    _dash.on_result(pos)
                gc.collect()
                continue

            # Each channel keeps its OWN frame identity until the two are aligned.
            # One shared map, overwritten by whichever channel loaded last, was
            # applied to both channels' interface keys.
            per_channel: dict[str, ChannelStack] = {}
            loader_mapped: dict[str, bool] = {}
            omitted_splits: list[str] = []

            for channel in channel_list:
                midap_dirs = channel_lineages(tracking_root / pos, channel, cuts=True)
                if not midap_dirs:
                    continue
                # Every split stitched into one timeline — see _load_stitched_lineage.
                # Taking [0] rendered whichever split sorted first while the condition
                # loop below correctly iterated per-split conditions, so the structure
                # looked right while every condition got one split's growth data.
                loaded = _load_stitched_lineage(midap_dirs, split_ranges)
                labels, sw, fmap = loaded
                frames, omitted = _stitched_identity(loaded)
                omitted_splits.extend(o for o in omitted if o not in omitted_splits)

                # No test-mode truncation HERE. Truncating the head of the
                # stitched stack put all 10 frames inside whichever split sorted
                # first, so every later split's conditions rendered nothing at
                # all. The reduction now happens per variant, inside
                # `_make_interface_movies(frame_limit=...)`, against each
                # condition's own frame span.

                # Which member of the resolved pair this directory IS — by
                # name, not by fluorophore. Spelling it meant a two-channel
                # experiment labelled anything else loaded neither stack and
                # skipped every position as "missing labels".
                role = next((c for c in pair if c.lower() == channel.lower()), None)
                if role is None:
                    continue
                if labels is None:
                    per_channel.pop(role, None)
                    loader_mapped.pop(role, None)
                    continue
                per_channel[role] = ChannelStack(
                    labels, sw, frames, _stitched_split_starts(loaded),
                    _stitched_segment_breaks(loaded),
                )
                loader_mapped[role] = bool(fmap)

            if any(c not in per_channel for c in pair):
                logger.info(
                    "%s: skipping (missing %s labels)", pos, " or ".join(pair)
                )
                positions_without_labels.append(pos)
                gc.collect()
                continue

            if omitted_splits:
                logger.warning(
                    "%s: split(s) left out of the stitched stack: %s",
                    pos, ", ".join(omitted_splits),
                )
            alignment = _align_channel_stacks(per_channel)
            refused = alignment.refused
            if refused is None and not alignment.frame_map and any(
                loader_mapped.values()
            ):
                # Unnumbered as a STACK, yet some split recorded frame numbers
                # (a mix of old and new outputs, or overlapping splits): the CSV
                # frames are absolute for part of it and no index can be named.
                refused = (
                    "frame numbering is incomplete across this position's splits "
                    "— re-run lineage so every split records frame numbers"
                )
            if refused is not None:
                # A requested movie set that cannot be paired is a named failure,
                # never a positional guess.
                msg = f"{pos}: interface movies not rendered — {refused}"
                logger.error(msg)
                failures.append(msg)
                if _dash is not None:
                    _dash.on_error(pos)
                gc.collect()
                continue
            _log_alignment(pos, alignment)
            frame_map = alignment.frame_map
            chan_a_st = alignment.stacks[pair[0]]
            chan_b_st = alignment.stacks[pair[1]]
            chan_a_labels, chan_b_labels = chan_a_st.labels, chan_b_st.labels

            # Per split and per jump-gate segment.
            chan_a_sw_render = smooth_channel_rates(
                chan_a_st, smoothing_window, smoothing_method, smoothing_min_obs
            )
            chan_b_sw_render = smooth_channel_rates(
                chan_b_st, smoothing_window, smoothing_method, smoothing_min_obs
            )

            # Each condition's interface verdicts, read once and shared by both
            # views: the default view colours the same auxotroph cells as the
            # both-strains one, and keeps the prototroph whole.
            iface_cache: dict[Path, tuple[Any, str]] = {}

            # One render pass PER VIEW. The two views ramp over different
            # populations (the default view's prototroph is every cell), and the
            # both-strains movies must keep exactly the ramp their records were
            # hashed with, so they are never drawn in the same pass.
            n_variants = 0
            for view in VIEWS:
                view_pending = [m for m in pending if m.view == view]
                if not view_pending:
                    continue
                view_scale = [m for m in scale_only if m.view == view]
                # Resolve every condition's interface cells FIRST, then render them
                # all in one pass. Each condition-movie spans the same label stack
                # and differs only in which cells are greyed, so a pass per
                # condition re-shipped the same frames to workers once per movie.
                variants: list[tuple[str, Any, Any, str]] = []
                names: list[str] = []
                # Parallel to `names`, which stays the DISPLAY name for the log
                # line. This one is the identity a manifest entry is filed under:
                # the movie directory.
                variant_keys: list[str] = []
                variant_splits: list[str | None] = []
                variant_radii: list[dict[str, float]] = []
                variant_inputs: list[list[Path]] = []
                variant_params: list[dict[str, Any]] = []
                # The population the view's brightness ramp spans: every condition
                # this position is compared across, not only the ones being
                # rendered now. Accumulated from the SAME dicts the
                # variants are built from, so the two cannot diverge. A slot drawn
                # whole spans its every cell.
                #
                # PER SPLIT: a split's window spans that split's
                # conditions only, whether a condition is rendered now or resumed,
                # so a partial re-render of one movie draws on the window its
                # siblings in the same split kept. Never derived from `variants`.
                scale_a_keys: dict[str | None, set[tuple[int, int]]] = {}
                scale_b_keys: dict[str | None, set[tuple[int, int]]] = {}
                # The stack indices a split occupies (its proximity table's
                # cell-frames, selected or not) and the slots drawn whole in it:
                # a whole slot spans every rate of ITS split, not of the stack.
                split_span: dict[str | None, list[int]] = {}
                whole_slots: dict[str | None, set[str]] = {}
                for _idx, item in enumerate((*view_pending, *view_scale)):
                    render_this = _idx < len(view_pending)
                    cond_dir, radius_for_channel = item.cond_dir, item.radii
                    cond_name = item.cond_name
                    assert item.mdir is not None
                    key = str(item.mdir)
                    # One radius per condition (`_condition_radius`), so either
                    # channel's entry names it.
                    cond_radius = next(iter(radius_for_channel.values()))
                    if cond_dir not in iface_cache:
                        iface_cache[cond_dir] = _interface_dicts(
                            tracking_root, pos, item.split,
                            cond_radius, threshold[cond_radius],
                            frame_map, pair=pair,
                        )
                    dicts, missing = iface_cache[cond_dir]
                    if dicts is None:
                        if render_this:
                            logger.warning(
                                "%s/%s: skipping — %s", cond_name, pos, missing
                            )
                            skipped.append((key, pos, missing))
                        continue
                    chan_a_proximal, chan_b_proximal = dicts
                    sp = item.split
                    scale_a_keys.setdefault(sp, set())
                    scale_b_keys.setdefault(sp, set())
                    idx_seen = [
                        k[1] for d in dicts for k in d if 0 <= k[1] < len(chan_a_labels)
                    ]
                    if idx_seen:
                        span = split_span.setdefault(sp, [min(idx_seen), max(idx_seen)])
                        span[0] = min(span[0], min(idx_seen))
                        span[1] = max(span[1], max(idx_seen))
                    # The slot whose cells this view selects: both, or only the
                    # one the default view does not keep whole.
                    selected = [
                        prox for ch, prox in zip(pair, dicts, strict=True)
                        if ch != item.whole
                    ]
                    if item.whole == pair[0]:
                        chan_a_proximal = None
                        whole_slots.setdefault(sp, set()).add("a")
                    else:
                        scale_a_keys[sp].update(
                            k for k, v in chan_a_proximal.items() if v
                        )
                    if item.whole == pair[1]:
                        chan_b_proximal = None
                        whole_slots.setdefault(sp, set()).add("b")
                    else:
                        scale_b_keys[sp].update(
                            k for k, v in chan_b_proximal.items() if v
                        )
                    if not render_this:
                        # A current movie: it contributed its cells to the ramp
                        # above and that is all it is here for. It is NOT a
                        # `skipped` entry even when it classifies nothing — it
                        # rendered, and resume says it is still good.
                        continue
                    if not any(selected):
                        # Rendering anyway wrote a normal-looking movie in which
                        # NOTHING was classified — every cell grey, indistinguishable
                        # from a real "no interface here" result. Measured on
                        # an experiment of 2026-08-04: the five positions of one
                        # auxotroph in `poor` were
                        # blank at 0.00% coloured cells while every other position
                        # ran 0.80–12.65%. A movie that cannot answer the question
                        # is a loss to report, not an output to write.
                        reason = (
                            "the proximity table holds no cell of this split on the "
                            f"stack at {radius_for_channel}"
                        )
                        if omitted_splits:
                            # Its data may be in a split that is not on the stack.
                            reason += (
                                "; split(s) left out of the stitched stack: "
                                + ", ".join(omitted_splits)
                            )
                        logger.warning("%s/%s: skipping — %s", cond_name, pos, reason)
                        skipped.append((key, pos, reason))
                        continue
                    # Read from `item.mdir`, write to `out_dir` — the same
                    # directory on a real run, a Verifications/ mirror under --test.
                    out_dir = _movie_output_dir(item.mdir, analysis_dir, test=test)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    is_auto = condition_provenance.get(cond_dir, (False, {}))[0]
                    # Resolved once in the pre-pass.
                    per_channel_source = item.sources
                    variants.append(
                        (
                            str(out_dir / partner_movie_name(
                                pos, item.split, cond_radius, item.view
                            )),
                            chan_a_proximal,
                            chan_b_proximal,
                            _interface_caption(
                                cond_name, radius_for_channel, per_channel_source,
                                is_auto, pair=pair, whole_channel=item.whole,
                            ),
                        )
                    )
                    names.append(f"{movie_scope(cond_radius, item.view)}")
                    variant_keys.append(key)
                    variant_splits.append(item.split)
                    variant_radii.append(dict(radius_for_channel))
                    variant_inputs.append(
                        _movie_resume_inputs(tracking_root, pos, _inputs_cache)
                    )
                    variant_params.append(
                        _movie_resume_params(
                            radius_for_channel, threshold[cond_radius],
                            smoothing_window, smoothing_method, smoothing_min_obs,
                            is_auto=is_auto, radius_sources=per_channel_source,
                            config=config,
                            scale_population=_view_scale_population(
                                split_populations[item.split], item.whole
                            ),
                            # A movie being WRITTEN is recorded at the current
                            # schema; only the comparison above reads an old
                            # record's contract.
                            params_schema=_MOVIE_PARAMS_SCHEMA,
                            whole_channel=item.whole,
                        )
                    )

                # A slot drawn whole spans every rate of the split it is drawn in.
                for sp, slots in whole_slots.items():
                    lo_hi = split_span.get(sp)
                    in_split = (
                        (lambda k, lo_hi=lo_hi: lo_hi[0] <= k[1] <= lo_hi[1])
                        if lo_hi is not None else (lambda _k: True)
                    )
                    if "a" in slots:
                        scale_a_keys[sp].update(k for k in chan_a_sw_render if in_split(k))
                    if "b" in slots:
                        scale_b_keys[sp].update(k for k in chan_b_sw_render if in_split(k))
                if not variants:
                    continue
                n_variants += len(variants)
                for (out, _g, _m, _c), key_v in zip(
                    variants, variant_keys, strict=True
                ):
                    owed_by_condition.setdefault(key_v, set()).add(Path(out).name)
                _emit(
                    progress_callback,
                    f"{pos}: rendering {len(variants)} {view} movie(s) in one pass",
                )
                try:
                    with job_progress(_dash_paths.get(pos)):
                        encoded = _make_interface_movies(
                            chan_a_labels,
                            chan_b_labels,
                            variants,
                            slot_style(
                                pos_styles.get(_parse_position_index(pos) or -1)
                                or expt_config,
                                pair_slots,
                            ),
                            chan_a_sw_render,
                            chan_b_sw_render,
                            pair=pair,
                            config=config,
                            frame_limit=_TEST_FRAMES_PER_MOVIE if test else None,
                            scale_keys={
                                sp: (scale_a_keys[sp], scale_b_keys[sp])
                                for sp in scale_a_keys
                            },
                            variant_splits=variant_splits,
                        )
                    # What THIS call put on disk, per variant. Two independent
                    # facts, and neither implies the other. A variant whose span
                    # holds no renderable frame leaves an EMPTY temp dir and the
                    # encoder logs and returns rather than raising, so a submission
                    # is not an output - measured 2026-08-16 on the 2026-08-04 experiment: 8
                    # "Finished interface movie" lines over 4 files, rc=0, no
                    # warning. And a re-render that FAILS leaves the
                    # PREVIOUS movie in place by design, so existence alone would
                    # record this run's fingerprint against last run's file - the
                    # half of that defect an existence check structurally cannot
                    # see (same shape in `single_track_movie`).
                    #
                    # THE ONE RULE: a SKIP (the span held nothing to
                    # draw) is a named loss at rc=0; a FAILURE (a frame did not
                    # render, the encoder wrote nothing) fails the position, rc=1,
                    # as in `growth_movies`. Neither leaves a record.
                    outcomes = [
                        encoded[i] if i < len(encoded)
                        else MovieOutcome.ENCODE_FAILED
                        for i in range(len(variants))
                    ]
                    produced = [
                        o is MovieOutcome.ENCODED and Path(out).is_file()
                        for o, (out, _g, _m, _c) in zip(outcomes, variants, strict=True)
                    ]
                    lost_movies: list[str] = []
                    for (out, _g, _m, _c), name_v, key_v, outcome, ok in zip(
                        variants, names, variant_keys, outcomes, produced, strict=True
                    ):
                        if ok or outcome is MovieOutcome.EMPTY_SPAN:
                            owed_by_condition[key_v].discard(Path(out).name)
                        if ok:
                            logger.info(
                                "Finished interface movie for %s/%s", name_v, pos
                            )
                            continue
                        on_disk = (
                            f"; {Path(out).name} on disk is from an earlier run and "
                            "was not replaced"
                            if Path(out).is_file() else ""
                        )
                        if outcome is MovieOutcome.EMPTY_SPAN:
                            reason = (
                                "render produced no frames in this condition's span "
                                f"({Path(out).name} was not written)"
                            )
                            logger.warning(
                                "%s/%s: no movie written - %s", name_v, pos, reason
                            )
                            empty_spans.append((key_v, pos, reason))
                            continue
                        what = (
                            "a frame did not render"
                            if outcome is MovieOutcome.FRAME_FAILED
                            else "the encoder wrote no movie"
                        )
                        logger.error(
                            "%s/%s: movie lost - %s%s", name_v, pos, what, on_disk
                        )
                        lost_movies.append(f"{Path(out).name} ({what})")
                    if lost_movies:
                        movies_lost.extend(f"{pos}/{m}" for m in lost_movies)
                        failures.append(
                            f"{pos}: {view} movie(s) lost: {'; '.join(lost_movies)}"
                        )
                    if test:
                        # Kept apart from `movies_written` (resume/verification
                        # bookkeeping a test run stays out of). Read from DISK
                        # (`produced`), not `variants`: a submission count outruns
                        # its artifacts.
                        test_rendered.extend(
                            out for (out, _g, _m, _c), ok in zip(
                                variants, produced, strict=True
                            ) if ok
                        )
                    else:
                        for (out, _g, _m, _c), key_v, radii, ins, prms, ok in zip(
                            variants, variant_keys, variant_radii,
                            variant_inputs, variant_params, produced, strict=True,
                        ):
                            if not ok:
                                # Recording it would put a name in the manifest
                                # that verification then reports MISSING — a
                                # confusing verify failure over a log that said
                                # everything finished. It is a named loss instead.
                                continue
                            movies_written.append(out)
                            positions_with_movie.add(pos)
                            rendered_by_condition.setdefault(key_v, []).append(
                                Path(out).name
                            )
                            radii_by_movie.setdefault(key_v, {})[Path(out).name] = (
                                dict(radii)
                            )
                            # Written only on the success path, so a render that
                            # raised leaves no record and is redone next run.
                            items_by_condition.setdefault(key_v, {})[
                                Path(out).name
                            ] = item_fingerprint(inputs=ins, params=prms)
                except Exception as exc:
                    msg = f"{pos}: {view} movies failed: {exc}"
                    logger.error(msg, exc_info=True)
                    failures.append(msg)

            if not n_variants:
                logger.info("%s: nothing to render at any condition radius", pos)

            if _dash is not None:
                if len(failures) > _failures_before:
                    _dash.on_error(pos)
                else:
                    _dash.on_result(pos)

            gc.collect()

    # A render manifest per condition, written BESIDE the movies it describes
    # ([INV-21]). Verification reads this instead of globbing for "any mp4",
    # which the previous run's leftovers satisfied — that is how a run that
    # wrote 0 movies came to be recorded `verified` on the 2026-08-04 experiment.
    stale_removed: list[str] = []
    if not skip_movies and not test:
        for target in targets:
            cond_dir, mdir = target.cond_dir, target.mdir
            key = str(mdir)
            mdir.mkdir(parents=True, exist_ok=True)
            rendered = sorted(rendered_by_condition.get(key, []))
            if rendered:
                # A movie this run owed and failed keeps its old file: it is unnamed by
                # the manifest (stale to verify) and not cleared. Anything
                # else in scope and unnamed goes.
                for name in _clear_stale_movies(
                    mdir,
                    set(rendered) | owed_by_condition.get(key, set()),
                    _in_scope_movie_names,
                ):
                    stale_removed.append(f"{mdir.relative_to(analysis_dir)}/{name}")
            save_json_atomic(
                mdir / MOVIES_MANIFEST_NAME,
                {
                    # 3: `items` carries the per-movie resume fingerprints. A
                    # reader that does not know the key is unaffected; a manifest
                    # written before it simply resumes nothing.
                    # 4: `radii_measured_microns` — `radii_microns` is the radius
                    # the condition ASKED for, which the sweep then snaps to the
                    # nearest measured one, so the two are routinely different
                    # and only one of them was ever recorded.
                    # 5: these `items` were hashed at params schema 2, which
                    # carries `scale_population`. The version is
                    # what tells a reader which contract an item's hash covers,
                    # so a record from before it is compared against the narrower
                    # params instead of being called stale.
                    # 6: params schema 3 — the proximity table classifies, and
                    # `radii_measured_microns` is gone: the radius classified at
                    # IS the condition's.
                    "schema_version": _MANIFEST_SCHEMA_WITH_PROXIMITY,
                    "stage": "growth_radius_movies",
                    "condition": cond_dir.name,
                    # The radius_analysis condition these movies were rendered
                    # from (the source of R), relative to Growth_rates_analysis/;
                    # the movies themselves live in their scope.
                    "condition_dir": _condition_key(cond_dir, analysis_dir),
                    # Which view: both strains at the interface, or
                    # the default one, whose prototroph is the whole chamber —
                    # the channel(s) it keeps whole, per position where they differ.
                    "view": target.view,
                    **(
                        {"whole_channel": scope.default_whole.get(
                            movie_scope(target.radius, target.view)
                        )}
                        if target.view == VIEW_DEFAULT else {}
                    ),
                    "movies": rendered,
                    "radii_microns": radii_by_movie.get(key, {}),
                    "interface_source": "proximity_table",
                    "items": items_by_condition.get(key, {}),
                    # Both loss causes, each carrying its own reason: "no
                    # interface data at the resolved radius" and "submitted but
                    # produced no file". The verifier surfaces these instead of
                    # demanding a movie that was never rendered.
                    "skipped": [
                        {"position": p, "reason": r}
                        for c, p, r in (skipped + empty_spans) if c == key
                    ],
                    "positions_without_labels": positions_without_labels,
                    # This condition's cut (one per distance).
                    "partner_fraction_threshold": threshold.get(target.radius),
                },
            )
            # back-compat: the copies an older run left in the condition directory,
            # from before the movies moved to their scope (2026-10-26),
            # once per condition.
            if target.view == VIEW_BOTH:
                for name in _clear_legacy_condition_movies(cond_dir, positions):
                    stale_removed.append(f"{cond_dir.relative_to(analysis_dir)}/{name}")
    if stale_removed:
        logger.info(
            "Removed %d superseded movie(s) no longer produced at the current "
            "radii: %s", len(stale_removed), ", ".join(stale_removed[:6]),
        )

    if failures:
        return StageResult(
            "growth_radius_movies",
            1,
            _naming_stale(
                f"{len(failures)} position(s) failed: {'; '.join(failures[:3])}"
            ),
            {
                "movies_written": len(movies_written),
                "positions_failed": len(failures),
                "movies_lost": sorted(movies_lost),
                "positions_skipped_no_interface_data": sorted({p for _c, p, _r in skipped}),
                "positions_no_movie_produced": sorted({p for _c, p, _r in empty_spans}),
                "positions_without_labels": positions_without_labels,
                "stale_movies_removed": stale_removed,
                "stale_split_folders": stale_folders,
            },
        )

    written_count = len(movies_written)
    # "Produced none" must mean none — subtract the positions that DID render.
    # This union used to stand on its own, so a position skipped under one
    # condition and rendered under the other eleven was reported as a loss.
    # Measured 2026-09-12 over the 39-experiment rerun: 35 of them reported
    # "N position(s) produced none" (N = every position, in most) while
    # `positions_no_movie_produced` was empty in every single one — the `auto`
    # ladder refusing a radius is the normal case, not a loss. The per-condition
    # lists stay in `details` unchanged; it is the SENTENCE that was wrong.
    lost = sorted(
        (
            {p for _c, p, _r in skipped}
            | {p for _c, p, _r in empty_spans}
            | set(positions_without_labels)
        )
        - positions_with_movie
    )
    if legacy_records:
        logger.info(
            "%d movie(s) resumed against a record written before the shared "
            "brightness population was tracked; their ramp is unverified and the "
            "record left behind now carries it: %s",
            len(legacy_records), ", ".join(sorted(legacy_records)[:6]),
        )
    details = {
        # `movies_written` counts what is PRESENT and current, resumed included,
        # so "wrote 0" keeps meaning "this stage has nothing to say about the
        # experiment" rather than "everything was already up to date".
        "movies_written": written_count,
        "movies_resumed": len(resumed),
        # Rendered by THIS run: present minus resumed.
        "movies_rendered": written_count - len(resumed),
        # Due and not rendered because `skip_movies` is set; 0 otherwise.
        "movies_not_rendered_skip_movies": not_rendered_skip,
        # Resumed against a record from before `scale_population` was tracked, so
        # its brightness ramp is unverified rather than verified.
        # Named, not counted away: it is a gap in what this run can claim.
        "movies_resumed_on_a_legacy_record": sorted(legacy_records),
        "conditions": n_conditions,
        # Movie directories: each condition in each view that applies.
        "movie_directories": len(targets),
        "positions_skipped_no_interface_data": sorted({p for _c, p, _r in skipped}),
        # Submitted for render and produced no file - counted apart from the
        # skips, which never reached the renderer at all.
        "positions_no_movie_produced": sorted({p for _c, p, _r in empty_spans}),
        "positions_without_labels": positions_without_labels,
        # The positions the message names: asked for, contributed no movie under
        # ANY condition. Distinct from the three per-condition lists above, each
        # of which records one cause and none of which answers this question.
        "positions_without_any_movie": lost,
        "stale_movies_removed": stale_removed,
        "stale_split_folders": stale_folders,
    }
    # "Wrote 0" is not a success. The stage has nothing to say about the
    # experiment and must not leave a green checkpoint standing over the
    # previous run's movies.
    # `not test` as well: test mode renders but deliberately does not COUNT
    # (`movies_written` is only extended when not test), so without this a
    # test-mode run reported rc=1 having rendered fine.
    if written_count == 0 and not skip_movies and not test:
        msg = (
            "Wrote 0 interface movie(s) — nothing could be rendered"
            + (f" ({len(lost)} position(s) had no interface data: {', '.join(lost[:6])})"
               if lost else "")
        )
        msg = _naming_stale(msg)
        _emit(progress_callback, msg)
        return StageResult("growth_radius_movies", 1, msg, details)

    if test:
        # Report the Verifications/ tree, not the production one. `written_count`
        # is 0 by construction here (test renders are not counted as output), so
        # reusing the message below would read "Wrote 0" after a clean render.
        msg = (
            f"Test mode: rendered {len(test_rendered)} "
            f"{_TEST_FRAMES_PER_MOVIE}-frame interface movie(s) "
            f"under {analysis_dir / VERIFICATIONS_DIR_NAME}/interface_both_<R>um/"
            f"{MOVIES_SUBDIR}/ — the real tree is untouched"
        )
        msg = _naming_stale(msg)
        _emit(progress_callback, msg)
        return StageResult(
            "growth_radius_movies", 0, msg,
            details | {"test_movies_rendered": len(test_rendered)},
        )

    # Rendered and reused are counted apart: `written_count` is what is present and
    # current, so a run that rendered nothing and resumed 90 read "Wrote 90".
    # Both interface views are named; the default one (`interface_<R>um`) has been
    # written since it got its own movie.
    rendered = written_count - len(resumed)
    msg = (
        f"Rendered {rendered} interface movie(s), reused {len(resumed)} "
        f"up-to-date ({written_count} present) under "
        f"{analysis_dir}/interface[_both]_<R>um/{MOVIES_SUBDIR}/"
    )
    if skip_movies:
        msg += (
            f"; skip_movies is set: {not_rendered_skip} due movie(s) not rendered"
            " (this report certifies no render)"
            if not_rendered_skip
            else "; skip_movies is set, and no movie was due"
        )
    if lost:
        msg += (
            f"; {len(lost)} position(s) produced none: {', '.join(lost[:6])}"
            + (" …" if len(lost) > 6 else "")
        )
    msg = _naming_stale(msg)
    _emit(
        progress_callback,
        f"Radius movies done: {rendered} rendered, {len(resumed)} reused",
    )
    return StageResult("growth_radius_movies", 0, msg, details)


def verify_growth_radius_movies_outputs(
    config: Mapping[str, Any],
    *,
    test: bool = False,
) -> dict[str, Any]:
    """Verify the radius_movies output against THIS run's own render manifest.

    The previous implementation globbed for any
    ``radius_analysis/**/distance/<condition>/*_partner_movie.mp4`` and passed if
    one existed anywhere. Movies are not cleared between runs, so leftovers from
    an earlier render satisfied it: measured on one experiment, a run whose own
    message read *"Wrote 0 interface movie(s)"* was recorded ``verified`` against
    28 movies rendered nine hours earlier at different radii. A verifier that a
    previous run's artifacts can satisfy is not a verifier.

    So the check is now scoped to what ``run()`` produced, via the
    ``_movies_manifest.json`` it writes beside each condition's movies
    (`movie_dir`, [INV-21]): every condition in scope must carry a manifest, every
    movie the manifest names must exist, and a manifest naming no movies at all is
    a failure — the run had nothing to say. Positions the run deliberately skipped
    (no interface data, missing labels) are reported, not demanded.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`).
        test: When `True` nothing is checked: a test run writes no manifest, so the
            result is `ok` with a note saying the movies were not verified.
    """
    # The stale-movie verification was measured on the 2026-08-04 experiment.
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}
    source_dir = Path(src_str)

    try:
        skip_movies = _effective_movie_mode(config).skip_movies
    except ValueError as exc:  # run() refuses it too
        return {"ok": False, "error": str(exc), "found": [], "missing": []}
    if skip_movies:
        return {"ok": True, "found": ["skip_movies set — no movie output expected"], "missing": []}
    # What run() would refuse is not verified on an earlier run's movies, in a
    # test run too: the tables of run()'s own scope ([INV-11]).
    scope = _resolve_movie_scope(config, test=test)
    if not scope.error and scope.tracking_root is not None:
        refusal = _cell_props_refusal(config, scope.tracking_root, scope.positions)
        if refusal:
            return {"ok": False, "error": refusal, "found": [], "missing": []}
    if test:
        return {"ok": True, "found": ["test mode — movie output not verified"], "missing": []}

    analysis_dir = source_dir / ANALYSIS_DIR_NAME
    radius_root = _radius_root(analysis_dir)
    # Scope comes from the producer's own condition manifests, exactly as run()
    # resolves it — not re-derived from a different glob.
    base_dirs, _stale = _radius_base_dirs(config, radius_root)
    # Per base directory in run()'s order, so a second condition at one radius is
    # the same named skip there as here (`_condition_manifests`).
    cond_dirs = [m.parent for b in base_dirs for m in _condition_manifests(b)]
    if not cond_dirs:
        declared_fluor = experiment_fluor_channels(
            Path(source_directory(config)), dict(config)
        )
        if 0 < len(declared_fluor) < 2:
            return {
                "ok": True,
                "found": ["declared monoculture — interface movies do not apply"],
                "missing": [],
            }
        return {
            "ok": False,
            "found": [],
            "missing": [f"{RADIUS_ANALYSIS_DIR}/**/{DISTANCE_DIR}/*/manifest.json"],
        }

    found: list[str] = []
    missing: list[str] = []
    skipped: list[str] = []
    stale: list[str] = []
    n_movies = 0
    owner_at: dict[tuple[Path, float], Path] = {}
    for cond_dir in cond_dirs:
        rel = cond_dir.relative_to(source_dir)
        # The same rule run() applies (`_condition_radius`, [INV-11]): a manifest
        # naming more than one radius is the retired `auto` condition, which run()
        # skips — surfaced, never demanded.
        radius = _condition_radius(_load_condition_radii(cond_dir / "manifest.json")[0])
        if radius is None:
            skipped.append(
                f"{rel}: not one radius for every channel and level — "
                "re-run growth_radius_analysis"
            )
            continue
        owner = owner_at.get((cond_dir.parent, radius))
        if owner is not None:
            skipped.append(f"{rel}: {_duplicate_radius_reason(owner, radius)}")
            continue
        try:
            interface_thresholds(config, [radius])
        except ValueError as exc:  # run() skips it too
            skipped.append(f"{rel}: {exc}")
            continue
        owner_at[(cond_dir.parent, radius)] = cond_dir
        split = _split_token_of(cond_dir.parent.parent, radius_root)
        default_scopes = _default_view_scopes(analysis_dir, [radius])
        # Where run() put this condition's movies, each view that applies — the
        # same doors ([INV-11]): the default view where growth_analysis wrote
        # its scope.
        for view in VIEWS:
            if view == VIEW_DEFAULT and movie_scope(radius, view) not in default_scopes:
                continue
            mdir = movie_dir(analysis_dir, radius, split, view)
            rel = mdir.relative_to(source_dir)
            record = mdir / MOVIES_MANIFEST_NAME
            if not record.is_file():
                missing.append(f"{rel}/{MOVIES_MANIFEST_NAME}")
                continue
            try:
                data = json.loads(record.read_text())
            except (OSError, ValueError) as exc:
                missing.append(f"{rel}/{MOVIES_MANIFEST_NAME} (unreadable: {exc})")
                continue
            names = list(data.get("movies") or [])
            if not names:
                missing.append(f"{rel}/{MOVIE_GLOB} (manifest names none)")
            for name in names:
                if (mdir / name).is_file():
                    n_movies += 1
                else:
                    missing.append(f"{rel}/{name}")
            # A manifest from before this stage became rendering-only
            # may still name interface
            # plots/summary under `plots`/`summary`; those outputs are retired and
            # cleared, so they are not demanded.
            for entry in data.get("skipped") or []:
                skipped.append(
                    f"{rel}: {entry.get('position')} — {entry.get('reason')}"
                )
            found.append(f"{rel} ({len(names)} movie(s) in manifest)")
            # A file the record does not name is last run's, kept on disk because
            # its re-render failed: reported, never an output and
            # never demanded, as growth_movies' verify does.
            for f in sorted(mdir.glob(MOVIE_GLOB)):
                if f.name not in names:
                    stale.append(f"{rel}/{f.name} (not in {MOVIES_MANIFEST_NAME})")

    out: dict[str, Any] = {
        "ok": not missing,
        "found": found + [
            f"{n_movies} movie file(s) present",
        ],
        "missing": missing,
    }
    if stale:
        out["stale"] = stale
    if skipped:
        # Surfaced, never demanded: a position with no partner data at the
        # resolved radius is a result, not a missing output.
        out["skipped"] = skipped
    return out
