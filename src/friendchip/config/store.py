from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import shlex
import tempfile
from collections.abc import Mapping
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from friendchip import __version__
from friendchip.config.adapters import source_directory
from friendchip.io.install import pixi_run_flags, shared_prefix
from friendchip.io.tempnames import TEMP_SUFFIX, temp_prefix

DEFAULT_CONFIG_FILENAME = "friendchip_config.json"
PIPELINE_SCRIPT_NAME = "run_pipeline.sh"
# Sentinel for `order_like_schema`: `None` is a legitimate schema value (a key
# whose default is null), so it cannot double as "no schema given".
_UNSET = object()
# Everything below this line is the generated body the digest covers; the header
# above it holds the volatile timestamp + the digest itself.
_SCRIPT_BODY_MARKER = "# ── generated stage commands ─────────────────────────────────────────────\n"
# DECIDED: never bumps on a key addition — `missing_keys` (structural diff against
# `default_config()`) is the staleness signal, and nothing reads this number for it.
# Bump only for a change the diff CANNOT see (rename, move, changed meaning), and
# only together with the migration branch in `migrate_config`.
SCHEMA_VERSION = 12
# v3: `analysis.factors.group_by`/`.dose` `""` -> "auto" (`LEGACY_ROLE_VALUES`).
# v4: `compute.backend` "ray" -> "native" (`LEGACY_SCALAR_VALUES`).
# v5: `segmentation.gfp_derivation.ratio_threshold` REMOVED without carry-over —
#   its meaning changed (raw ratio -> calibrated ratio), so the stored 0.5 must
#   not become the new `calibrated_ratio_threshold`; its default does (0.85 then, 0.75
#   since the re-evaluation on random experiments) (`REMOVED_NESTED_KEYS`).
#   Same release: overlap_threshold / intensity_verify / ratio_verify / mcherry_percentile_threshold
#   collapse into `identity_rule` ("validated" | "mask_only", via `_legacy_identity_rule`).
# v6: MEANING changes the diff cannot see — `growth_radius_analysis.radius_range`
#   / `radius_step` were PIXELS and become `radius_range_um` / `radius_step_um`, converted with
#   the config's own pixel size; `configs` (px radii) is unioned into `distances_microns`;
#   `growth_radius_movies.partner_fraction_threshold` moves to
#   `growth_radius_analysis.interface_threshold` (`CONVERTED_KEYS`). The Applet density filter
#   and the time-series proximity keys are REMOVED_KEYS (the filter is retired).
# v7: `growth_radius_analysis.interface_threshold` becomes one cut PER
#   DISTANCE. A stored scalar equal to the uncalibrated 0.1 is the old default, not a
#   choice, and is rewritten to the calibrated per-distance default for the config's
#   own distances (`legacy_interface_threshold`); any other scalar stays (uniform).
# v8: `movies.colour_preset` is spelled as the renderer spells it — the
#   Movies tab's own "P+A" / "A+A" / "custom" become "ProtAux" / "AuxAux" / "default"
#   (`LEGACY_SCALAR_VALUES`; "custom" meant per-channel colours, which the table under
#   them never affects). Same presets, one vocabulary (user, 2026-10-15).
# v9: `movies.tiff_source` "lif_crop_stab_denoised" -> "lif". A movie
#   reads the exported Tiff/ or the raw LIF/ND2 with nothing applied but crop/stab;
#   denoising is a TIFF-only, explicit mode, and `raw` no longer reads a denoised set
#   (user, 2026-10-18; `LEGACY_SCALAR_VALUES`).
# v10: `movies.lif_splits` -> `movies.timelapse_labels` (`SUPERSEDED_KEYS`);
#   the runner's fallback reader is gone, the value is carried on load. A null
#   successor counts as absent here, because the default back-fill writes one.
# v11: `growth_radius_analysis.min_peak_correlation` 0.0 -> 0.05. Since
#   the signed-peak fix the key gates a SIGNED peak (before that it was read
#   by nothing), and every real config held an explicit 0.0 only because the back-fill
#   wrote the old default. Only an exact zero in a config older than schema 11 is
#   rewritten (`legacy_min_peak_correlation`); any other value is a choice.
# v12: `growth_analysis.pixel_size_um` is ONE µm/px, never a per-channel map.
#   The map was keyed by the raw acquisition names Detect wrote, under the default's
#   DIA/FITC/TRITC placeholders; no runner asks for those names, so every run read the
#   FIRST value. A map becomes that value (`legacy_pixel_size_um`) — what every run
#   already used, so nothing on disk changes numerically. Same release:
#   `acquisition.channel_names` is the user's declaration of each raw channel's name;
#   a config exported before it gets its current mapping written there from the
#   raw keys of that same map (`legacy_channel_declarations`, in carry_legacy_values).
# `LEGACY_SCALAR_VALUES` is ALSO read by `_resolve_backend` (runners/_helpers/parallel.py)
# to tell a migrated spelling (silent) from a typo (warned). A row here
# forgives.

# THE definition of the jump-gate ceiling, derived never typed: the historic per-FRAME
# constant (0.2·ln2) per HOUR at the reference 5-minute interval. Nothing else restates
# the number; a rule in the maintainers' test suite holds that.
DEFAULT_MAX_STEP_GROWTH_RATE_PER_HOUR = 0.2 * math.log(2) * 60.0 / 5.0

# Keys superseded by a RENAME — the staleness class `missing_keys` cannot see (the key
# is obsolete, not missing). ``(section, old) -> new``. Runners read the new name
# first, so an edited stale copy silently does nothing. From the λ split:
# λ = growth rate, ℓ_s = screening length, ξ = correlation length.
SUPERSEDED_KEYS: dict[tuple[str, str], str] = {
    ("interaction_model", "lambda_min_microns"): "screening_length_min_um",
    ("interaction_model", "lambda_max_microns"): "screening_length_max_um",
    # The LIF-only spelling of the display condition timeline.
    ("movies", "lif_splits"): "timelapse_labels",
}

# Keys superseded by a REMOVAL — no replacement, so not expressible as a rename; same
# staleness class as SUPERSEDED_KEYS. `fallback_radius_microns` fed the last rung of
# the auto radius ladder, which now REFUSES instead of inventing a constant.
REMOVED_KEYS: frozenset[tuple[str, str]] = frozenset({
    ("growth_radius_analysis", "fallback_radius_microns"),
    # Both were parsed and never used. `mixing_radius_microns` was
    # read into the settings object and no line ever asked for it (the retired
    # mixing index took the MEAN of the two channels' radii at that position). `exclude_self` here is the radius runner's
    # own copy of the growth_analysis key: it was plumbed down to the
    # measurement and explicitly ignored (every measurement is cross-channel, so
    # a focal cell is never among its own candidates) while sitting in the
    # resume fingerprint, so toggling it forced an expensive re-measurement for
    # no change. `growth_analysis.exclude_self` is REAL and is untouched.
    ("growth_radius_analysis", "mixing_radius_microns"),
    ("growth_radius_analysis", "exclude_self"),
    # The Applet own<=0.7 proximity filter and its geometry (decision 5):
    # the headline is the whole chamber, the near-partner cells are the
    # interface_<R>um scopes, and nothing reads these any more.
    ("growth_analysis", "use_pixel_density"),
    ("growth_analysis", "circle_radius"),
    ("growth_analysis", "gfp_density_threshold"),
    ("growth_analysis", "gfp_density_max_threshold"),
    ("growth_analysis", "mch_density_threshold"),
    ("growth_analysis", "mch_density_max_threshold"),
    ("growth_analysis", "exclude_self"),
    # The time series' own `_prox30` filter, replaced by the interface scopes.
    ("growth_time_analysis", "proximity_threshold"),
    ("growth_time_analysis", "skip_proximity"),
    # The radius movies read the proximity table, not the radius sweep's raw table
    #: no table to find by prefix, no swept radius to snap to.
    ("growth_radius_movies", "radius_analysis_prefix"),
    ("growth_radius_movies", "radius_tolerance_microns"),
    # growth_movies draws movies only: the summary figures it switched off are
    # growth_analysis's, always drawn. No schema bump (user).
    ("growth_movies", "skip_plots"),
    # accessory_masks' own split / frame-range overrides: read by the runner but
    # never in default_config, the webapp or the wiki, and set by none of the 57
    # configs on the share. A mask's binary/shadow depends on that frame alone, so
    # narrowing the scope only left masks without them (user,
    # 2026-10-15: delete). The experiment's frame range still applies.
    ("accessory_masks", "selected_splits"),
    ("accessory_masks", "frame_range"),
    # The quantile bin count of the radius stage's dose x proximity figure, the
    # key's only reader; the analysis is retired (user,
    # 2026-11-22). No schema bump, as for every other removal here.
    ("growth_radius_analysis", "interaction_partner_bins"),
    # The R² gate of the exponential correlation length ξ, its only reader; the ξ
    # fit is retired (user, 2026-11-22). Its pre-split spelling
    # `lambda_min_r2` was a rename into it and goes with it, so nothing is carried
    # into a removed key. No schema bump, as for every other removal here.
    ("growth_radius_analysis", "correlation_length_min_r2"),
    ("growth_radius_analysis", "lambda_min_r2"),
    # The frame stride of the strain-mixing index and, beside it, of the other
    # centroid analyses; the mixing index is retired (user, 2026-11-22)
    # and the rest sample at the runner's constant, the key's default. No schema
    # bump, as for every other removal here.
    ("growth_radius_analysis", "mixing_frame_stride"),
    # Every per-stage frame narrowing (user, 2026-10-17: "I want
    # everything unified" / "we don't need per-stage narrowings"). Frames are
    # the experiment's export window up to tracking, then splits.split_ranges.
    # denoising/segmentation's never applied (a group range took precedence);
    # tracking's ignored the group range; none was set in the 57 share configs.
    ("denoising", "frame_range"),
    ("segmentation", "frame_range"),
    ("tracking", "frame_range"),
    ("optical_flow", "frame_range"),
    # tracking's own split narrowing and its diagnostic PNGs (user,
    # 2026-11-02). Tracking runs every split the experiment declares, like every
    # other stage; the split choice for the analyses is growth_analysis /
    # growth_radius_analysis.selected_splits. The high-momentum figures were a
    # diagnostic nothing read, in no default, webapp control or wiki page, and
    # outside the resume hash. No schema bump: a removal the diff can see.
    ("tracking", "selected_splits"),
    ("tracking", "save_high_momentum_visuals"),
    ("tracking", "high_momentum_threshold"),
    ("tracking", "high_momentum_max_cells"),
    ("growth_time_analysis", "frame_range"),
    ("growth_radius_analysis", "frame_range"),
    # A one-line echo of the splits as typed (`name:start-end,...`) that the webapp's
    # splits patch wrote beside `split_ranges` and nothing read: `split_ranges` is
    # what every stage uses. No schema bump: a removal the diff can see.
    ("splits", "split_spec"),
    # A hand-written {PosNN: preset} map that replaced the sample sheet's colours
    # for EVERY position once it held one entry: in no default, webapp control or
    # help entry, and a later correction to the sheet never reached the movie. The
    # sheet is the one source of a position's colours (user,
    # 2026-11-22). No schema bump: a removal the diff can see.
    ("movies", "treatment_by_position"),
    # The Tracking channel folders the interface movies read. The movies draw the
    # two strains together and match the folders to them by name, so since a list
    # leaving a strain out stopped being applied no list changed what
    # was drawn (user, 2026-11-23: retire it and its webapp control). No
    # schema bump: a removal the diff can see.
    ("growth_radius_movies", "channels"),
})


#: µm/px when a config names none: the 100× oil objective (user's calibration).
#: Every stage's fallback names this constant, never the number.
DEFAULT_PIXEL_SIZE_UM = 0.13
#: Minutes between frames when neither the config nor ``Tiff/_frame_times.json``
#: times them: the default ``time_between_images_min`` of every stage that reads
#: one, and their shared fallback.
DEFAULT_TIME_BETWEEN_IMAGES_MIN = 5.0
#: h⁻¹: a window growing slower than this in magnitude is dormant
#: (``growth_significance.dormant_threshold``), and single_cell_analysis takes the
#: same bar for "growing" (its lag and its no-growth blanks), so the two stages
#: agree on which cells are not growing.
DEFAULT_DORMANT_THRESHOLD_PER_HOUR = 0.02
#: ``compute.max_gpu_jobs`` as shipped: the ceiling on jobs per GPU, and what the
#: planner reads when the key is missing, ``null`` or ``0``. 6 from the
#: 12-position sweep, 1 -> 6 = 2.78x.
DEFAULT_MAX_GPU_JOBS = 6


def _pixel_size_value(raw: Any) -> float | None:
    """A positive float from one stored pixel-size value, else None (bools refused)."""
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _config_pixel_size_um(config: Mapping[str, Any]) -> float:
    """The config's own µm/px: the scalar, or a legacy map's first usable value.

    The first value is what every run read from a map (no runner asked for the
    raw channel names it was keyed by), so a converted map keeps its number.
    """
    raw = (config.get("growth_analysis") or {}).get("pixel_size_um")
    if isinstance(raw, Mapping):
        raw = next(
            (v for v in raw.values() if _pixel_size_value(v) is not None), None
        )
    value = _pixel_size_value(raw)
    return value if value is not None else DEFAULT_PIXEL_SIZE_UM


def legacy_pixel_size_um(config: Mapping[str, Any]) -> float | None:
    """The one µm/px a pre-schema-12 per-channel map stood for — None for a scalar.

    The ONE rule: the schema-12 migration rewrites the file with it,
    ``load_stage_config`` and the resolver apply it to a config not yet migrated,
    so a run and a migrated file agree.

    Args:
        config: An experiment config; only ``growth_analysis.pixel_size_um`` is
            read, and a scalar there gives ``None``.
    """
    ga = config.get("growth_analysis")
    raw = ga.get("pixel_size_um") if isinstance(ga, Mapping) else None
    if not isinstance(raw, Mapping):
        return None
    return _config_pixel_size_um(config)


def legacy_pixel_size_disagreement(config: Mapping[str, Any]) -> list[float]:
    """The other values a legacy map held beside the one it converts to (sorted).

    Empty for a scalar or a map whose values agree. On the corpus these are the
    one microscope's files' own calibration (0.1296 / 0.1301) under raw channel names, which
    no run ever read; the conversion keeps the value the data were made with.

    Args:
        config: An experiment config; only ``growth_analysis.pixel_size_um`` is
            read.
    """
    ga = config.get("growth_analysis")
    raw = ga.get("pixel_size_um") if isinstance(ga, Mapping) else None
    if not isinstance(raw, Mapping):
        return []
    kept = _config_pixel_size_um(config)
    values = {_pixel_size_value(v) for v in raw.values()}
    return sorted(v for v in values if v is not None and v != kept)


def _px_to_um(value: Any, pixel_um: float) -> Any:
    if isinstance(value, (list, tuple)):
        return [round(float(v) * pixel_um, 4) for v in value]
    return round(float(value) * pixel_um, 4)


def _union_px_configs(config: Mapping[str, Any], configs: Any, pixel_um: float) -> list[float]:
    """`distances_microns` with the legacy px `configs` radii merged in — exactly the
    union `growth_radius_analysis` applied at run time, by whole-micron name, the
    µm distance winning a collision."""
    sec = config.get("growth_radius_analysis") or {}
    current = sec.get("distances_microns")
    distances = [float(v) for v in (current if isinstance(current, list) else [5.0, 10.0, 15.0])]
    names = {int(round(d)) for d in distances}
    for entry in configs or []:
        try:
            um = round(max(1, int(entry["circle_radius"])) * pixel_um, 4)
        except (TypeError, ValueError, KeyError):
            continue
        if int(round(um)) not in names:
            distances.append(um)
            names.add(int(round(um)))
    return sorted(distances)


#: Keys whose VALUE is converted into a successor, possibly in another section
#: (schema v6). ``(section, old) -> (section, new, convert(config, old_value))``.
#: Carried by `carry_legacy_values` only when the successor is absent, before the
#: default back-fill, then pruned like a rename.
CONVERTED_KEYS: dict[tuple[str, str], tuple[str, str, Any]] = {
    ("growth_radius_analysis", "radius_range"): (
        "growth_radius_analysis", "radius_range_um",
        lambda cfg, v: _px_to_um(v, _config_pixel_size_um(cfg)),
    ),
    ("growth_radius_analysis", "radius_step"): (
        "growth_radius_analysis", "radius_step_um",
        lambda cfg, v: _px_to_um(v, _config_pixel_size_um(cfg)),
    ),
    ("growth_radius_analysis", "configs"): (
        "growth_radius_analysis", "distances_microns",
        lambda cfg, v: _union_px_configs(cfg, v, _config_pixel_size_um(cfg)),
    ),
    ("growth_radius_movies", "partner_fraction_threshold"): (
        "growth_radius_analysis", "interface_threshold",
        lambda _cfg, v: float(v),
    ),
}

# Nested keys removed because their MEANING changed under the same name, so the stored
# value must NOT carry over to the successor (the successor takes its default from
# `default_config()` through the ordinary missing-key back-fill). ``(section, sub, key)``.
# `gfp_derivation.ratio_threshold` was a RAW mCherry/(mCherry+GFP) bar (0.5); the rule is
# now a CALIBRATED ratio (`calibrated_ratio_threshold`; 0.85 then, 0.75 since the
# re-evaluation on random experiments). Every campaign config
# carried the explicit 0.5, and honouring it mislabelled 27 of the user's 231 labelled
# cells — a renamed value that keeps its number is exactly the wrong migration here.
REMOVED_NESTED_KEYS: frozenset[tuple[str, str, str]] = frozenset({
    ("segmentation", "gfp_derivation", "ratio_threshold"),
    # The four derivation toggles collapsed into `identity_rule` (2026-09-03): the
    # numbers became constants, and two independent booleans described four rules of
    # which one was validated. `_legacy_identity_rule` reads them BEFORE they go, so a
    # deliberate both-off (mask coverage alone) survives as "mask_only".
    ("segmentation", "gfp_derivation", "overlap_threshold"),
    ("segmentation", "gfp_derivation", "intensity_verify"),
    ("segmentation", "gfp_derivation", "ratio_verify"),
    ("segmentation", "gfp_derivation", "mcherry_percentile_threshold"),
    # Reserved for two-way designs / display order, and read by nothing (
    # user, 2026-11-03). No schema bump: the default diff sees a removal, and no
    # successor takes the value. Listing them here also stops `template_patch`
    # carrying an older template's copy into a new experiment.
    ("analysis", "factors", "group_by_2"),
    ("analysis", "factors", "order"),
})


def _legacy_identity_rule(config: dict) -> str | None:
    """The `identity_rule` a pre-2026-09-03 config MEANT, or None when it says so itself.

    Both verify toggles explicitly off = mask coverage alone = "mask_only"; anything
    else (either on, or absent) ran the validated rule.
    """
    seg = config.get("segmentation")
    deriv = seg.get("gfp_derivation") if isinstance(seg, dict) else None
    if not isinstance(deriv, dict) or "identity_rule" in deriv:
        return None
    if "intensity_verify" not in deriv and "ratio_verify" not in deriv:
        return None
    both_off = deriv.get("intensity_verify") is False and deriv.get("ratio_verify") is False
    return "mask_only" if both_off else "validated"


# The quarter was calibrated on four experiments: one co-culture pairing on one
# microscope on three dates (2025-06-12, 2025-09-11, 2025-10-30) and a co-culture with
# a resistant auxotroph on the other, 2026-08-27.
#: The share of a cell's disk the partner must cover for the cell to be AT the interface
#: at each distance (µm), absent any config. CHOSEN by the user 2026-10-01:
#: roughly the closest QUARTER of cells at every distance, each value the partner
#: fraction that keeps that quarter, rounded. One cut for every distance would not do:
#: a wider disk holds more of the cell's own colony, so a uniform cut admits cells ever
#: deeper in it as the distance grows, and the interface population would change with
#: the distance it is drawn at.
DEFAULT_INTERFACE_THRESHOLDS: dict[float, float] = {5.0: 0.1, 10.0: 0.2, 15.0: 0.3}

#: The uniform cut every interface scope used before the per-distance calibration
#: — a movie colouring default (2026-06-08), never calibrated. A config
#: still holding exactly this scalar is converted to the per-distance default (schema
#: 7).
PRE_CALIBRATION_INTERFACE_THRESHOLD = 0.1


#: The schema whose ``interface_threshold`` is per distance (above).
INTERFACE_THRESHOLD_PER_DISTANCE_SCHEMA = 7


#: The peak-correlation noise floor: the smallest mean annulus correlation
#: reported as a peak. A profile of pure noise still has a positive maximum somewhere,
#: so "must be positive" alone would report a peak in groups with nothing to report;
#: the floor sits above what noise alone typically produces (some noise peaks still
#: clear it). A floor only: a kept peak says only that the correlation cleared it;
#: compare a level's peak with the same strain's peak at dose 0 within the same split.
DEFAULT_MIN_PEAK_CORRELATION = 0.05

#: The schema whose ``min_peak_correlation`` default is the noise floor (above).
MIN_PEAK_CORRELATION_FLOOR_SCHEMA = 11


def legacy_min_peak_correlation(config: Mapping[str, Any]) -> float | None:
    """The floor a pre-schema-11 config MEANT by an explicit zero — None otherwise.

    Every real config carried ``min_peak_correlation: 0.0`` because the default
    back-fill wrote it while nothing read the key, so no user chose it.
    Only an exact zero (int or float, never a bool) in a config older than schema
    11 maps to :data:`DEFAULT_MIN_PEAK_CORRELATION`. The ONE rule: the schema-11
    migration rewrites the file with it, ``load_stage_config`` and the runner apply it
    to a config not yet migrated, so a CLI stage and a migrated file agree.

    Args:
        config: An experiment config; ``schema_version`` (absent or unreadable =
            0) and ``growth_radius_analysis.min_peak_correlation`` are read.
    """
    try:
        version = int(config.get("schema_version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version >= MIN_PEAK_CORRELATION_FLOOR_SCHEMA:
        return None
    gra = config.get("growth_radius_analysis")
    raw = gra.get("min_peak_correlation") if isinstance(gra, Mapping) else None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw != 0:
        return None
    return DEFAULT_MIN_PEAK_CORRELATION


def legacy_interface_threshold(config: Mapping[str, Any]) -> dict[str, float] | None:
    """The per-distance cut a pre-schema-7 config MEANT — None when it says so itself.

    Only the exact uncalibrated scalar (0.1) in a config older than schema 7, and only
    when every configured distance has a calibrated default; a scalar the user chose,
    or distances the default does not cover, are left as written (uniform). The ONE
    rule: the schema-7 migration rewrites the file with it and the resolver applies it
    to a config not yet migrated, so a CLI stage and a migrated file agree.

    Args:
        config: An experiment config; ``schema_version`` (absent or unreadable =
            0), ``growth_radius_analysis.interface_threshold`` (else the older
            ``growth_radius_movies.partner_fraction_threshold``) and
            ``growth_radius_analysis.distances_microns`` (µm) are read. The
            returned map is keyed by the distance spelled with ``:g``.
    """
    try:
        version = int(config.get("schema_version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version >= INTERFACE_THRESHOLD_PER_DISTANCE_SCHEMA:
        return None
    gra = config.get("growth_radius_analysis")
    gra = gra if isinstance(gra, Mapping) else {}
    raw = gra.get("interface_threshold")
    if raw is None:
        # A pre-schema-6 config still names it under the movies section, which is
        # where the uncalibrated 0.1 was born — every share config written before
        # 2026-10 looks like this (found by the end-to-end run on 20250612).
        grm = config.get("growth_radius_movies")
        raw = grm.get("partner_fraction_threshold") if isinstance(grm, Mapping) else None
    if raw is None or isinstance(raw, Mapping):
        return None
    try:
        if abs(float(raw) - PRE_CALIBRATION_INTERFACE_THRESHOLD) > 1e-12:
            return None
    except (TypeError, ValueError):
        return None
    distances = gra.get("distances_microns")
    if not isinstance(distances, (list, tuple)):
        distances = list(DEFAULT_INTERFACE_THRESHOLDS)
    out: dict[str, float] = {}
    for d in distances:
        try:
            um = float(d)
        except (TypeError, ValueError):
            continue
        key = next((k for k in DEFAULT_INTERFACE_THRESHOLDS if abs(k - um) < 1e-6), None)
        if key is None:
            return None
        out[f"{um:g}"] = DEFAULT_INTERFACE_THRESHOLDS[key]
    return out or None


# Role VALUES superseded by a MEANING change (schema v3). ``section.key -> new``
# for a value that still works but no longer says what it does. A third staleness
# class: the key is neither missing nor obsolete — it is *mute*, and a mute value
# in front of a control that renders it blank is how a binding gets lost.
LEGACY_ROLE_VALUES: dict[tuple[str, str, str], str] = {
    ("analysis", "factors", "group_by"): "auto",
    ("analysis", "factors", "dose"): "auto",
}

# Two-level keys whose stored value NAMES something that no longer exists:
# ``(section, key) -> {old (lower-case): new}``. `compute.backend: "ray"` (schema v4):
# the value still works (`_resolve_backend` reads it as "native"), so no diff can see
# it; the rewrite makes the file state what actually runs. `movies.colour_preset`
# (schema v8): the Movies tab's spellings of the renderer's presets.
# `movies.tiff_source` (schema v9): the retired LIF + denoising mode, which the
# renderer reads as LIF + crop/stab (`movies._tiff_source`).
LEGACY_SCALAR_VALUES: dict[tuple[str, str], dict[str, str]] = {
    ("compute", "backend"): {"ray": "native"},
    ("movies", "colour_preset"): {"p+a": "ProtAux", "a+a": "AuxAux", "custom": "default"},
    ("movies", "tiff_source"): {"lif_crop_stab_denoised": "lif"},
}


def legacy_value_paths(config: Mapping[str, Any]) -> list[str]:
    """Every stored value that still works but no longer says what it does.

    Two shapes: a role spelled ``""`` (``analysis.factors.*``) and a scalar naming
    something removed (``compute.backend: "ray"``).

    Args:
        config: An experiment config; nothing is changed. Also reports the
            schema-7, -11 and -12 values the ``legacy_*`` helpers reinterpret.
    """
    found = []
    for (section, sub_key, key) in LEGACY_ROLE_VALUES:
        block = config.get(section)
        block = block.get(sub_key) if isinstance(block, Mapping) else None
        if isinstance(block, Mapping) and isinstance(block.get(key), str) \
                and not block[key].strip():
            found.append(f"{section}.{sub_key}.{key}")
    for (section, key), renames in LEGACY_SCALAR_VALUES.items():
        block = config.get(section)
        if isinstance(block, Mapping) and isinstance(block.get(key), str) \
                and block[key].strip().lower() in renames:
            found.append(f"{section}.{key}")
    if legacy_interface_threshold(config) is not None:
        found.append("growth_radius_analysis.interface_threshold")
    if legacy_min_peak_correlation(config) is not None:
        found.append("growth_radius_analysis.min_peak_correlation")
    if legacy_pixel_size_um(config) is not None:
        found.append("growth_analysis.pixel_size_um")
    return sorted(found)


def rewrite_legacy_values(config: dict[str, Any]) -> list[str]:
    """Spell every mute value out loud, in place; return the paths rewritten.

    Behaviour-preserving by construction — the resolvers already read the old and
    new spellings identically, so this changes what the file SAYS and never what
    the run does. Only the exact legacy value is touched: a real factor name, an
    explicit ``"none"``, and a deliberate ``"serial"`` are all statements the user
    made.

    Args:
        config: An experiment config, MUTATED in place: every path
            :func:`legacy_value_paths` would report is rewritten. Unlike the
            role and scalar rows, the interface-threshold and peak-correlation
            rewrites change what the stored value means (the resolvers already
            apply the same rule to an unmigrated config).
    """
    rewritten: list[str] = []
    for (section, sub_key, key), value in LEGACY_ROLE_VALUES.items():
        block = config.get(section)
        block = block.get(sub_key) if isinstance(block, dict) else None
        if not isinstance(block, dict):
            continue
        current = block.get(key)
        if isinstance(current, str) and not current.strip():
            block[key] = value
            rewritten.append(f"{section}.{sub_key}.{key}")
    for (section, key), renames in LEGACY_SCALAR_VALUES.items():
        block = config.get(section)
        if not isinstance(block, dict):
            continue
        current = block.get(key)
        if isinstance(current, str) and current.strip().lower() in renames:
            block[key] = renames[current.strip().lower()]
            rewritten.append(f"{section}.{key}")
    per_distance = legacy_interface_threshold(config)
    if per_distance is not None:
        # NOT behaviour-preserving, unlike the rows above: schema 7 changed what the
        # stored 0.1 means. The resolver applies the same rule to an
        # unmigrated config, so the run and the file agree either way.
        # setdefault: the legacy value may be the movies key alone, on a config with
        # no growth_radius_analysis section at all.
        config.setdefault("growth_radius_analysis", {})["interface_threshold"] = (
            per_distance
        )
        rewritten.append("growth_radius_analysis.interface_threshold")
    floor = legacy_min_peak_correlation(config)
    if floor is not None:
        # NOT behaviour-preserving either: schema 11 changed the default the stored
        # back-filled 0.0 stood for; the runner applies the same rule.
        config["growth_radius_analysis"]["min_peak_correlation"] = floor
        rewritten.append("growth_radius_analysis.min_peak_correlation")
    pixel = legacy_pixel_size_um(config)
    if pixel is not None:
        # Behaviour-preserving: the value every run read from the map (schema 12).
        config["growth_analysis"]["pixel_size_um"] = pixel
        rewritten.append("growth_analysis.pixel_size_um")
    return sorted(rewritten)


def superseded_key_paths(config: Mapping[str, Any]) -> list[str]:
    """``["section.old_key", ...]`` for every renamed or removed key still present.

    Args:
        config: An experiment config, as stored; nothing is changed. A renamed key
            whose value is ``null`` is not reported.
    """
    found = [
        f"{section}.{old}"
        for (section, old) in (*SUPERSEDED_KEYS, *REMOVED_KEYS, *CONVERTED_KEYS)
        if isinstance(config.get(section), Mapping) and old in config[section]
        # A null legacy value says nothing to carry — the Movies tab saved
        # `lif_splits: null` into every config it touched.
        and not (
            (section, old) in SUPERSEDED_KEYS and config[section][old] is None
        )
    ]
    for (section, sub_key, old) in REMOVED_NESTED_KEYS:
        block = config.get(section)
        block = block.get(sub_key) if isinstance(block, Mapping) else None
        if isinstance(block, Mapping) and old in block:
            found.append(f"{section}.{sub_key}.{old}")
    return sorted(found)


def carry_legacy_values(config: dict[str, Any]) -> list[str]:
    """Fill each successor key from its legacy spelling, in place, WITHOUT deleting.

    The carrying half of :func:`prune_superseded_keys`, split out because it must
    run **before** ``default_config()`` is merged underneath a stored config while
    the deleting half must not. Both halves ask "is the successor absent?", and a
    back-fill answers that question with a default -- so a legacy-only value
    (``interaction_model.lambda_min_microns: 7`` with no
    ``screening_length_min_um``; both derivation toggles off with no
    ``identity_rule``) read as "the user already set the new key", and the old one
    was then dropped as redundant. Converting first is what keeps the user's
    intent distinguishable from a default.

    Non-destructive on purpose: the legacy key stays, so ``superseded_key_paths``
    still reports it and the webapp's staleness banner still offers a migration.
    Returns the successor paths written.

    Args:
        config: An experiment config as stored, MUTATED in place: successor keys
            are filled, ``acquisition.channel_names`` and ``channels.selected``
            may be completed (with ``bio2tiff.unnamed_raw_channels`` /
            ``detected_channels`` updated), and a legacy ``configs`` list is
            emptied once merged. A renamed key's successor is written when absent
            or ``null``; a converted key's successor, and ``identity_rule``, only
            when the key is absent altogether. A legacy ``configs`` list merges
            into an existing distances list.
    """
    carried: list[str] = []
    for (section, old_key), new_key in SUPERSEDED_KEYS.items():
        sec = config.get(section)
        # A null successor is absent: the default back-fill writes one, and a
        # legacy value must still reach it (the 20260507 archive holds
        # `lif_splits` beside `timelapse_labels: null`).
        if (
            not isinstance(sec, dict) or sec.get(old_key) is None
            or sec.get(new_key) is not None
        ):
            continue
        sec[new_key] = deepcopy(sec[old_key])
        carried.append(f"{section}.{new_key}")
    for (section, old_key), (new_section, new_key, convert) in CONVERTED_KEYS.items():
        sec = config.get(section)
        if not isinstance(sec, dict) or old_key not in sec:
            continue
        target = config.setdefault(new_section, {})
        if not isinstance(target, dict):
            continue
        # `configs` MERGES into a distances list that may already exist; the others
        # carry only into an absent successor, like a rename.
        if new_key in target and old_key != "configs":
            continue
        if old_key == "configs" and not sec[old_key]:
            continue
        try:
            target[new_key] = convert(config, deepcopy(sec[old_key]))
        except (TypeError, ValueError):
            continue
        if old_key == "configs":
            # Merged ONCE: emptied (still present, so still reported superseded and
            # then pruned) so a second carry — after the default back-fill, whose
            # pixel-size dict may lead with another channel — cannot add it again.
            sec[old_key] = []
        carried.append(f"{new_section}.{new_key}")
    # The channel names stood for by an export from before channels kept their own
    # names, recovered from the raw keys of the per-channel pixel map
    # BEFORE schema 12 collapses it.
    from friendchip.image.channels import legacy_channel_declarations

    declared = legacy_channel_declarations(config)
    if declared is not None and isinstance(config.get("acquisition", {}), dict):
        config.setdefault("acquisition", {})["channel_names"] = declared
        carried.append("acquisition.channel_names")
    # A channel declared after the scan that could not name it is selected:
    # AFTER the legacy declaration above, which it may complete.
    from friendchip.image.channels import select_declared_channels

    if select_declared_channels(config):
        carried.append("channels.selected")
    legacy_rule = _legacy_identity_rule(config)
    if legacy_rule is not None:
        config["segmentation"]["gfp_derivation"]["identity_rule"] = legacy_rule
        carried.append("segmentation.gfp_derivation.identity_rule")
    return sorted(carried)


def prune_superseded_keys(config: dict[str, Any]) -> list[str]:
    """Drop renamed keys in place; return the paths removed.

    The value is carried over to the new name (:func:`carry_legacy_values`)
    **only when the new key is absent**. That is deliberate and matches what the
    runners already do: they read the new name first, so when both exist the new
    one is what takes effect and deleting the old changes nothing. Carrying over
    in that case would silently *alter* behaviour during a cleanup, which is the
    opposite of what a migration is for. A config predating the new key entirely
    still keeps the user's intent.

    Args:
        config: An experiment config, MUTATED in place: :func:`carry_legacy_values`
            runs first, then every renamed, converted and removed key is deleted.
    """
    carry_legacy_values(config)
    removed: list[str] = []
    for (section, old) in SUPERSEDED_KEYS:
        sec = config.get(section)
        if not isinstance(sec, dict) or old not in sec:
            continue
        sec.pop(old)
        removed.append(f"{section}.{old}")
    for (section, old) in CONVERTED_KEYS:
        sec = config.get(section)
        if not isinstance(sec, dict) or old not in sec:
            continue
        # Carried (converted) above; the old spelling goes.
        sec.pop(old)
        removed.append(f"{section}.{old}")
    for section, old in REMOVED_KEYS:
        sec = config.get(section)
        if not isinstance(sec, dict) or old not in sec:
            continue
        # No carry-over: the key names a behaviour that no longer exists.
        sec.pop(old)
        removed.append(f"{section}.{old}")
    for (section, sub_key, old) in REMOVED_NESTED_KEYS:
        sec = config.get(section)
        block = sec.get(sub_key) if isinstance(sec, dict) else None
        if not isinstance(block, dict) or old not in block:
            continue
        # No carry-over: the number meant something else under this name.
        block.pop(old)
        removed.append(f"{section}.{sub_key}.{old}")
    return sorted(removed)

# Analysis stages in dependency order — THE single source of truth for the analysis
# half of the pipeline: `run_pipeline.sh` (PIPELINE_STAGE_ORDER) and `friendchip
# reanalyse` (cli.main.GROWTH_ANALYSIS_STAGES) both derive from it. Two hand-kept
# lists once drifted by five stages; add a stage here and nowhere else.
GROWTH_ANALYSIS_STAGE_ORDER: tuple[tuple[str, str], ...] = (
    # Partner proximity per cell-frame, measured from masks + tracks only, FIRST:
    # it needs no growth rate, and the scoped analyses select cells by it.
    ("bioio", "proximity"),
    ("bioio", "growth_analysis"),
    # Ground-truth QC, THIRD — the verdict still lands before the ten stats
    # that rest on it, and it has to follow growth_analysis because its L3
    # tracking QC and L4 montage read `track_output_strack_updated.csv`, which
    # growth_analysis WRITES. Running first, it validated whatever the previous
    # generation left there — or, on a first run, fell back to the raw STRACK
    # table, which over-reports faults (every division flagged bad-mass), so
    # neither order of that read was right. Measured 2026-09-14 on
    # the 2026-09-10 experiment: the verdict written at 18:51 disagreed with a re-run over
    # the same tables in every one of 20 positions (rich suspect tracks
    # 1908 -> 823, n_suspect_tracks 1779 -> 810, mass_conservation_median
    # 1.102 -> 1.092) because growth_analysis rewrote the table at 18:53 and no
    # data_quality code had changed in between.
    ("bioio", "data_quality"),
    ("bioio", "growth_time_analysis"),
    ("bioio", "growth_radius_analysis"),
    # Chamber-depth growth profile (growth vs distance from the chamber
    # opening). Reads the lineage tables + crop/stab orientation.
    ("bioio", "growth_depth_analysis"),
    ("bioio", "growth_significance"),
    # Per-cell dose-response views (filamentation, division, heritability).
    ("bioio", "single_cell_analysis"),
    # Mechanistic screened-diffusion cross-feeding fit (interaction length ℓ_s;
    # λ is the growth rate).
    # Intrinsically two-channel but single-channel-SAFE: rc=0 + no output when
    # fewer than two channels are present.
    ("bioio", "interaction_model"),
    # Nozoe–Kussell–Wakamoto lineage selection. Per-channel-safe.
    ("bioio", "lineage_selection"),
    ("bioio", "growth_movies"),
    # Interface-only movies; reads each condition's manifest.json, which
    # growth_radius_analysis writes, so it must follow it (the interface cells
    # come from the proximity table).
    ("bioio", "growth_radius_movies"),
    # The Greulich dose-response fit. Last because it reads the growth_data.csv
    # growth_analysis writes, and it is the one stage that can legitimately skip
    # itself (rc=0) when the bound axis has no numeric dose.
    ("bioio", "growth_model"),
)

# The automated stage sequence run_pipeline.sh runs, in order, as (env, stage).
# Single source of truth: the script template renders from this and config_health
# checks an on-disk script against it, so the two cannot drift — a stage added
# here reaches both the generator and the staleness check.
# The optical-flow stages, LAST so the growth results land first and a flow
# failure under `set -e` costs none of them. Each returns at once (rc=0, no
# notification) unless the config turns it on: `optical_flow.enabled`,
# `growth_of.enabled`, and for accessory_masks an enabled optical flow whose
# `mask_types` reads its masks. They were commented lines a user had
# to uncomment, so enabling optical flow in the config ran nothing. Not in
# `reanalyse`: they do not read the lineage tables.
PIPELINE_FLOW_STAGE_ORDER: tuple[tuple[str, str], ...] = (
    ("omnipose", "accessory_masks"),
    ("bioio", "optical_flow"),
    ("bioio", "growth_of"),
)

PIPELINE_STAGE_ORDER: tuple[tuple[str, str], ...] = (
    ("omnipose", "segmentation"),
    ("tracking", "tracking"),
    ("tracking", "lineage"),
    *GROWTH_ANALYSIS_STAGE_ORDER,
    *PIPELINE_FLOW_STAGE_ORDER,
)


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def default_config(source_dir: str | Path | None = None) -> dict[str, Any]:
    source_value = str(Path(source_dir).expanduser()) if source_dir else ""
    return {
        "schema_version": SCHEMA_VERSION,
        "last_updated": utc_now_iso(),
        # Declared here only so it orders with the other identity keys instead of
        # trailing the ~30 runner sections as an unknown key. `save_config` stamps
        # the real value on every write; this default is never what lands on disk.
        "friendchip_version": __version__,
        "general": {
            "experiment_type": None,
            # A NAME for the group this experiment belongs to in cross-experiment
            # views ("Replication study"). None = derived: a strain-pairing
            # folder takes its sheet's culture composition ("Prototroph +
            # Auxotroph"), any other folder name is the group itself. One door:
            # `_helpers.experiment_group`.
            "experiment_group": None,
        },
        "experiment": {
            "name": "",
            "source_directory": source_value,
            "notes": "",
            # The instrument, e.g. "Scope A" / "Scope B Mark 2". Filled by
            # `configure --template` from the path / raw file (friendchip.study.
            # microscope_of); a cross-microscope study records it per member as a
            # blocking factor. Step 1 only of the config-key lifecycle: it is
            # provenance the file itself states, not a processing parameter, so
            # it has no webapp control — edit the JSON if the detection is wrong.
            "microscope": "",
        },
        "paths": {
            "source_directory": source_value,
            # "Work locally" staging: when set, `source_directory` is the LOCAL working
            # copy and this is the ORIGIN (raw .lif/.nd2, copy-back target). Read
            # where the raw image is needed (`image_source_directory`) or the
            # experiment's name (`experiment_identity_directory`), and by the SLURM
            # path and the webapp's file allow-list; every output path still
            # derives from `source_directory` ([INV-02]). Empty = no staging.
            "origin_directory": "",
            # The mirror breadcrumb, written into the ORIGIN's config by
            # `staging.prepare`. Exactly one of the two is ever set; cleared by
            # "Finish working locally".
            "working_directory": "",
            "tiff_directory": "Tiff",  # tiff-root-exempt: the key default
        },
        "acquisition": {
            "digitizer_bits": "16",
            # Off: the TIFFs keep the camera's counts. Every stage that computes on
            # the pixels stretches them itself on read, so segmentation is the same
            # either way (`restore_export_contrast`). A config holding
            # an explicit `true` keeps it.
            "contrast_adjustment": False,
            # One strain whose every cell carries the fluorescent reporters, so
            # fluorescence is a measurement, not a strain label. Phase is the one
            # segmented and tracked channel; every other selected channel is
            # exported unstretched and read per cell by lineage
            # (`intensity_mean_<channel>` and two `background_*_<channel>`). Overrides
            # contrast_adjustment and both segmentation.derive_* keys.
            "fluorescence_is_expression": False,
            # [{"position": "Pos10", "reason": "<why>"}]: positions whose REPORTER
            # readout (each reporter minus either background, and its promoter
            # activity) is left out of every pooled reporter statistic, level
            # summary and per-level reporter figure, named there with the reason;
            # their growth, tracks and every non-reporter output stay, and their
            # per-position reporter rows stay, flagged `reporter_excluded`. For a
            # fluorescence-only defect (a glow over one field) that leaves Phase,
            # and so growth, fine. Read only with
            # fluorescence_is_expression on; a blank reason, a position named
            # twice or one not selected is refused either way. A list for the
            # same reason as growth_analysis.excluded_positions.
            "reporter_excluded_positions": [],
            # The name each raw microscope channel is stored under, declared by
            # the user: [{"raw": "<file's channel name>", "name": "<fluorophore>"}].
            # A list, because the settings patch deep-merges maps. Empty = name
            # each fluorescence channel from the sample sheet's fluorophore of
            # its spectral family (image/channels.name_channels).
            "channel_names": [],
        },
        # Physical chamber geometry (µm). Nominal, user-declared dimensions.
        # `chamber_depth_microns` is NOT presentational: besides setting the
        # depth-axis extent of growth_depth_analysis' profile plots, it is the
        # closed-end ANCHOR — `depth_offset_um = chamber_depth − crop_height`
        # shifts every datum and every bin edge, which is what makes depths
        # comparable across positions with different crops. (The correlations are
        # shift-invariant and so are unaffected; the profiles and the per-datum
        # depths are not.) This comment used to claim the section never touched a
        # datum, bin edge or statistic, which had not been true since the
        # anchoring landed. Kept as its own section so future
        # spatial analyses can reuse the chamber dimensions. Square 60×60 today;
        # width/depth are kept separate so a non-square chamber works.
        "chamber": {
            "chamber_width_microns": 60.0,
            "chamber_depth_microns": 60.0,
        },
        "positions": {
            "selected": [],
            "mark_and_find_groups_selection": {},
            # Written by the scan (configure / the webapp's Scan, through bio2tiff's
            # config patch): the raw file's Mark-and-Find groups and their positions.
            # Read by bio2tiff and as the `Group` factor. Runner-internal: no control
            # or PARAM_HELP of its own (the groups panel edits the selection above).
            "mark_and_find_groups_detected": {},
        },
        "channels": {
            "selected": [],
        },
        "splits": {
            "selected": [],
            "split_ranges": [],
            # The splits whose End the webapp's table left blank, by name, written
            # by the table's save beside `split_ranges` so the table can draw those
            # Ends blank again. No stage reads it: a split's frames are
            # its `range`. Empty or absent = every End is shown as typed; so is a
            # listed split whose stored End is not the frame before the next
            # split's start (a `range` edited by hand). Beside
            # the entries, not inside them: the warehouse digests `split_ranges`.
            "auto_ends": [],
            # Free text per split name (e.g. why a settling cut sits where it does).
            # Read by nothing for scope; `growth_analysis` copies it to
            # `Growth_rates_analysis/split_provenance.json`. Lifecycle steps 2-4 omitted:
            # the splits panel rebuilds `split_ranges` wholesale, hence a name-keyed map.
            "rationales": {},
        },
        "bio2tiff": {
            # Written by the scan (configure / the webapp's Scan), never by hand: the
            # raw channels it could not name and so never offered for selection. A
            # later acquisition.channel_names declaration selects them
            # (`image.channels.select_declared_channels`). Runner-internal:
            # no settings patch or control.
            "unnamed_raw_channels": [],
            # The file's own channel names, in its order, from the last scan: what
            # the webapp's channel table has a row for without re-opening the raw
            # file. Runner-internal: written by a scan, no settings patch or control.
            "detected_raw_channels": [],
        },
        "crop_stabilisation": {
            # Per position: cropping_rect, stabilization_rect, and
            # `cropping_rect_frame`, the absolute frame the crop page showed when the
            # rect was drawn. Runner-internal: written by /api/crop/save,
            # read by `crop_stab_geometry_refusal` to warn when a re-export no longer
            # holds that frame. No default, settings patch, control or PARAM_HELP.
            # A chamber's entry also holds `source`, the exported image
            # it is cut from ("PosNN"); its name is chamber_name(source, k). Written
            # and removed only by the Crop/Stab page's Add / Remove chamber
            # (/api/crop/chamber, help "crop-chamber"); no default or settings patch.
            "positions": {},
            # Per exported IMAGE ("PosNN" -> degrees, at most 10 either way): the
            # turn every stage applies to its frames before the crop, the rects
            # being drawn on the turned frame. Keyed by image, so a
            # chamber turns with its image. Written by /api/crop/rotation (the
            # Crop / Stab page's Rotation control, help "crop-rotation"), not by a
            # settings patch; read only through `_helpers._rotation_from_config`.
            "image_rotation_deg": {},
        },
        "movies": {
            "fps": 30,
            "quality": 100,
            "boost_factor": 1.4,
            "layout": "single",
            # Per-channel render settings, keyed by channel name:
            #   {"<Channel>": {"enabled": bool, "colour": str, "opacity": float,
            #                   "natural": bool, "display_min": float | None,
            #                   "display_max": float | None, "smooth_px": float,
            #                   "paint": "image" | "cell",
            #                   "paint_background": "gap" | "outside" | "local" | "band",
            #                   "range_unit": "counts" | "percentile"}}
            # `colour` is any CSS form the shared parser reads (`_helpers/colour.py`)
            # — 3/4/6/8-digit hex, rgb()/rgba(), hsl()/hsla(), hwb(), a colour name —
            # and `opacity` (0.0-1.0, default 1.0 = the behaviour before it existed)
            # multiplies whatever alpha the colour itself carries. The two together
            # are the only PER-CHANNEL intensity control; `boost_factor` is global and
            # moves every channel at once, which is why a natural, unboosted Phase-only
            # movie was previously impossible. `natural` (default false) drops
            # the tint AND the global boost for that channel, leaving its own greyscale
            # at `opacity` — which `colour`+`opacity` cannot express, because cancelling
            # a global boost by hand goes stale the moment the boost changes.
            # `display_min` / `display_max` (raw counts, both null by default = each
            # frame stretched on its own percentiles) fix one display range for a
            # fluorescence channel across every frame and position, and `smooth_px`
            # (default 0) blurs it first; phase ignores both. `paint`
            # ("image" default; "cell" fills each tracked cell with its reporter mean
            # minus the `paint_background`, "gap" default, "outside", "local" or "band", from the
            # lineage table, through the display range in counts above that
            # background; expression mode only, refused with a reason otherwise)
            # and `paint_background` are enumerated in `CONFIG_CHOICES` under
            # `movies.channels.*`. `range_unit` ("counts" when absent;
            # "percentile") says what `display_min` / `display_max` are in: with
            # "percentile" they are percentiles (0-100) of the experiment's readings
            # (every cell reading for a cell paint, a sample of the crop's pixels for
            # an image paint), resolved to counts once per run. Name-keyed, so like
            # `splits.rationales` it has no static default to declare here; the Movies
            # tab rebuilds the whole map on save.
            "channels": {},
            "colour_preset": "default",
            # Video encoder: "auto" (GPU NVENC when usable, else CPU), "gpu", or "cpu".
            "gpu_encode": "auto",
            "frame_range": None,
            "use_split_ranges": True,
            # The band around the image that carries the header and the frame
            # number: black with light text, or (False) white with dark text for
            # print. The image itself is drawn the same either way.
            "dark_background": True,
            "tiff_source": "raw",
            "positions": [],
            "lif_frame_range": None,
            # The DISPLAY condition timeline: what medium the cells are in at frame
            # f, contiguous over the whole acquisition. Deliberately separate from
            # splits.split_ranges (the ANALYSIS window, which may be inset past a
            # post-switch transient; the split refactor plan).
            # Its superseded spelling `lif_splits` is carried on load (schema 10).
            "timelapse_labels": None,
            "multipanel_rows": None,
            "multipanel_cols": None,
            "multipanel_assignments": None,
        },
        "denoising": {
            "method": "wavelet",
            "channels": "*",
            "params": None,
        },
        "segmentation": {
            "derive_gfp_from_phase": True,
            # Both channels from the Phase geometry (2026-09-02): the source
            # channel's masks — the red-family channel, whatever it is called
            # — are the Phase cells the assignment calls that colour (plus Omnipose
            # objects touching no Phase cell); Omnipose's own masks for it move to
            # <source channel>_omnipose/ as evidence (mCherry_omnipose/ on a GFP/mCherry
            # experiment). Needs derive_gfp_from_phase. Off: that channel keeps
            # Omnipose's masks, cleaned, in <source channel>/ and an uncleaned copy
            # still goes to <source channel>_omnipose/ for the derivation.
            "derive_mcherry_from_phase": True,
            "use_denoised": False,
            # Per-stage GPU concurrency ceiling; 0 = inherit compute.max_gpu_jobs. One
            # global ceiling cannot serve both GPU stages: measured
            # 2026-07-25, segmentation is FLAT past ×6 — 6.5% for 3× the
            # seats, +2.8 GB VRAM — while tracking still gains at ×12 and beyond
            # (2026-08-22, a real 60-job run; it ships 12). Raising the global
            # knob for tracking's sake would make segmentation grab 6.7 GB VRAM for
            # nothing. 0 keeps today's behaviour exactly.
            "max_gpu_jobs": 0,
            "omnipose": {
                # The two Omnipose eval knobs that shape the Phase masks. Both are the
                # values FriendChip always ran with; they became keys on 2026-09-07
                # because on an experiment of 2026-09-03, Pos16, this pair dropped a whole patch
                # of ~200 cells for single frames (f449/455/457, masked area -16%, every
                # track through it broken) while -4 / no tiling removed every such frame
                # at +3-5% mask area and +0.3-0.5% merged labels on four other
                # positions. Set PER EXPERIMENT: the aim is good masks, not identical
                # settings, and a constant area scale cancels in a log-area growth
                # slope. mask_threshold: lower admits more of the distance field as
                # cell; -5 masks the empty chamber, too far. tile: on, Omnipose
                # normalises each tile separately; off runs the whole frame as one.
                # channels: the pair applies ONLY to these; every other channel Omnipose
                # segments (the mCherry pass behind the identity rule) runs at the
                # defaults. Phase-only because that is what the sweep evaluated — on
                # `bact_fluor_omni` -4 / untiled masks the whole field on an empty
                # mCherry frame and flips every Phase cell to mCherry (20260903
                # Pos05/Pos11). presmooth_sigma (2026-09-25): a
                # Gaussian blur in pixels on the Omnipose input only (derivation reads
                # raw intensities). 0 = off, the historic behaviour. Measured with the
                # runner's own code: on an experiment of 2025-09-11, Pos29, the defaults collapse 7 of
                # 17 frames (218-234) to 5k-72k px against ~138k, on frames that are
                # dimmer and grainier than their neighbours; 0.7 holds every frame at
                # 137-141k, with good frames unchanged (683 vs 677 labels, merges 60.8
                # vs 62.9, slivers 3.5 vs 7.2). It also closes the dropped-patch hole
                # on the 2026-09-03 experiment's Pos16 (f449 169.9k vs neighbours 170.1k) where -4 /
                # untiled still leaves -2.5%. 1.0 is too far there (merges +21%, labels
                # -4%). Per experiment, like the pair; changing it re-segments.
                # model_phase / model_fluorescence: the network each
                # kind of image runs with, "" = Omnipose's bacterial one for it
                # (bact_phase_omni, bact_fluor_omni); a built-in's name or the path
                # of a trained model file, a relative one from this file's folder.
                # min_size (px, an area) and flow_threshold are Omnipose's own, at
                # the values every run used before they were keys; 0 turns either
                # off. All four follow `channels` too. flow_threshold 0.4 was measured
                # on 12 frames: no gain, 80% slower.
                "mask_threshold": -2.0,
                "tile": True,
                "presmooth_sigma": 0.0,
                "min_size": 30,
                "flow_threshold": 0.0,
                "model_phase": "",
                "model_fluorescence": "",
                "channels": ["Phase"],
            },
            "gfp_derivation": {
                # ONE switch for the identity rule. "validated" = mask majority (>= 0.5
                # coverage) OR calibrated mCherry dominance, refined by the raw-GFP
                # evidence masks (a veto on the ratio flip, a both-mask cut, a small
                # unevidenced object unassigned) and the no-evidence band; there is no
                # restore pass any more. Scored 16 wrong of 498 human-labelled
                # cells on 2026-11-14, when the GFP evidence was added; the
                # no-evidence band was scored on held-out sets.
                # "mask_only" = mask coverage alone (not the Applet's rule, which has its
                # own coverage threshold and details): kept so the
                # comparison stays reproducible, never for production. The old four
                # toggles (overlap_threshold, intensity_verify, ratio_verify,
                # mcherry_percentile_threshold) described sixteen rules, one validated;
                # their numbers are constants in runners/segmentation.py now.
                # "plane" = identity assignment v2: both channels in
                # absolute terms against per-channel floors, an UNASSIGNED class instead
                # of a default channel, symmetric, with a per-frame "is this channel
                # present" corroboration. Selectable so the test protocol can
                # score it beside "validated"; not the default until that decides.
                "identity_rule": "validated",
                # Plane only. A cell carries a colour when its background-subtracted
                # signal clears this fraction of the position's bright-cell reference
                # in that channel. Pre-registered starting point; the v2 test protocol
                # picks it.
                "plane_floor": 0.35,
                # Every rule. A frame holds a channel only when at least this many Phase
                # cells are called that colour; below it no Omnipose orphan is admitted
                # (under "plane" the stragglers are unassigned too; under the other
                # rules they keep their call).
                "min_corroborated_cells": 3,
                # Calibrated mCherry/(mCherry+GFP) above which a Phase cell the mCherry
                # mask does not cover by half is called mCherry. Shipped at 0.85, the
                # zero-error gap on 231 interface labels (2026-09-02); moved to 0.75 on
                # 2026-09-06 after the dim-cell control set (124 cells from two
                # random co-cultures on one microscope, late starvedDrug): 0.85 left 16 of 19 unmasked
                # auxotrophs at calibrated 0.75-0.85 in GFP, 0.75 misses 3 bright-in-both
                # cells, and neither flips a dim deep prototroph (0 of 48).
                # Replaces `ratio_threshold` (a RAW-ratio bar, 0.5) under a new name so
                # the old number cannot be inherited.
                "calibrated_ratio_threshold": 0.75,
            },
        },
        "tracking": {
            # Empty = the strain channels of `channels.selected`: Phase is left out
            # unless it is the only channel (label-free, reporter experiments; user
            # 2026-11-14, `_resolve_channels`). Tracking runs PER CHANNEL and no
            # analysis reads Phase tracks on a co-culture, while Phase must stay
            # globally selected (stabilisation reference, segmentation source).
            # Measured on the 2026-08-13 experiment: 60 of 180 tracking jobs were Phase, and
            # again in lineage. List Phase here to track it too.
            "channels": [],
            "max_distance": 50,
            "max_angle": 30,
            # Request, ANDed with detection: false forces the CPU path on a GPU box
            # (a reproducibility check; the paths differ only on exact orientation
            # ties).
            "use_gpu": True,
            "use_momentum": True,
            "momentum_weight": 0.5,
            # A mother's second daughter completes a division only when the two
            # daughters' areas sum to [lo, hi] x the mother's. null = the angle
            # rule alone (STRACK as shipped in the Applet). Measured 2026-09-03 on
            # a co-culture experiment of 2026-08-27 (8 positions, 401 frames, both channels) — with the
            # angle rule alone 43% of the prototroph's "daughters" were >0.8 of the
            # mother's area, i.e. a neighbour, and every such call ended the
            # mother's track: [0.7, 1.3] took link recall 87.7 -> 91.6%, births
            # per frame 19 -> 10%, median track 3 -> 9 frames, cell-frames on a
            # windowable (>=5-frame) track 75 -> 92%, at -1.7 points precision;
            # max_angle and momentum moved nothing. Re-run through the whole
            # pipeline on the 20260827 pair: per-level growth within 1%, ANOVA and
            # ordering unchanged. DEFAULT ON since 2026-09-04
            # (user decision): the Applet's rule is a departure with a
            # measurement. In the resume fingerprint, so an experiment tracked under the
            # old rule re-tracks.
            "division_area_band": [0.7, 1.3],
            # Per-stage GPU ceiling; 0 inherits compute.max_gpu_jobs. 12 from the
            # 60-job sweep: 1.36x the shipped 6; x16 is faster still
            # but makes FriendChip the bad tenant on a shared box. VRAM binds, not cores.
            # A CEILING: _plan_gpu_execution still clamps to min(VRAM, cores, RAM).
            "max_gpu_jobs": 12,
        },
        "optical_flow": {
            "enabled": False,
            "mask_types": ["binary"],
            "pairing_mode": "paired",
            "denoised_method": None,
            "save_visualizations": True,
        },
        "accessory_masks": {},
        # Which per-position factor each analysis role is bound to. `group_by` is the
        # comparison axis; `dose` must be NUMERIC and gates the dose-response analyses
        # (the experiment-factors plan).
        "analysis": {
            "factors": {
                # "auto", a factor name, or "none" to pool deliberately. The
                # default is "auto" and NOT "": an empty default is what made an
                # experiment carrying a real four-level dose axis run pooled at rc=0,
                # because nothing could tell "never set" from "meant it".
                # "auto" binds the single varying TREATMENT factor, ignoring blocking
                # columns like Replicate, and refuses — naming the candidates — when two
                # treatments vary.
                "group_by": "auto",
                "dose": "auto",       # numeric factor name, or "none" to disable
                # Splits the DOSE is actually applied in (splits are sequential media
                # switches; the label in `rich`/`poor` is not a dose). EMPTY MEANS
                # UNKNOWN, not "none". Never inferred from the split name — asked for.
                "dose_splits": [],
            },
        },
        "growth_analysis": {
            "calculate_growth": True,
            # True = keep only the prefix before the first area jump (the Applet's
            # policy). False = split at each jump and keep every segment of at least
            # min_image_number frames. Flipped False->True 2026-08-31 for Applet
            # parity, and back to False 2026-09-04: the Applet's author
            # confirmed truncation existed only because the Applet's split path
            # broke ITS movies, not for any biology, and the measurement on the
            # 20260827 pair says split keeps +27-39% of the prototroph's growth rows
            # (with tracking.division_area_band on) at <1% movement in the per-level
            # means and no change in ordering or ANOVA; the auxotroph's post-jump
            # segments read a few % high on 3-5% of its rows, which identity-bound
            # consumers avoid via segment_index == 0. Existing configs keep their
            # stored value; only NEW experiments change.
            "truncate_at_jump": False,
            # Ceiling on one frame-to-frame apparent growth rate, in h^-1, above which
            # a step is treated as a segmentation artefact. Per HOUR, not per frame, so
            # the filter means the same thing at any acquisition interval; the default
            # equals the historic per-frame constant at 5-minute frames.
            "max_step_growth_rate_per_hour": DEFAULT_MAX_STEP_GROWTH_RATE_PER_HOUR,
            "rsquared_threshold": 0.0,
            "min_image_number": 5,
            # A position × channel whose median cells-per-frame is below this does
            # not enter a level mean, an ANOVA or a dose curve — a chamber holding
            # a handful of cells of one strain is not a replicate of the co-culture
            # condition. Measured on a co-culture experiment, 2026-08-27:
            # one such chamber (2 mCherry cells/frame, against 114-700 in the other
            # 19 positions) moved its Cm-0 level mean to 0.126 /h, against 0.057 /h
            # without it. The row stays in growth_data.csv with its
            # `cells_per_frame_median`; only the level aggregations exclude it, and
            # they NAME what they excluded. 0 = off.
            "min_cells_per_frame": 20.0,
            # Positions the USER excludes, each with its reason:
            # [{"position": "Pos02", "reason": "<why>"}]. Such a position leaves
            # exactly what a sparse chamber leaves — every pooled / per-level
            # statistic, fit and summary figure, both strains — and NOTHING else:
            # its upstream stages, its growth_data.csv rows (flagged
            # `declared_excluded` + the reason) and its per-position tables,
            # figures and movies stay, as the proof of the reason. Named with the
            # reason in every stage's details and log, on each per-level figure,
            # in the aggregate, the warehouse and `friendchip status`. A list,
            # not a {position: reason} map: the settings patch deep-merges maps,
            # so a map could never lose an entry from the UI. A blank reason or a
            # position the experiment does not select is refused.
            "excluded_positions": [],
            "time_between_images_min": DEFAULT_TIME_BETWEEN_IMAGES_MIN,
            # ONE µm/px for every channel (schema 12); `configure`
            # writes the raw file's calibration here.
            "pixel_size_um": DEFAULT_PIXEL_SIZE_UM,
            # Restrict the growth tables, and the stages that read this list
            # (proximity, growth_depth_analysis), to these split tokens.
            # growth_time_analysis and growth_radius_analysis each have their own
            # selected_splits. null / [] = every split, which is what an
            # absent key always meant; wired into the webapp after being read by
            # the runners for months with no default.
            "selected_splits": None,
        },
        "growth_time_analysis": {
            "selected_splits": None,
            "min_frames": 3,
        },
        "growth_radius_analysis": {
            # Split tokens to analyse; null / [] = every split.
            "selected_splits": None,
            "output_prefix": "partner_fraction_radius",
            # The correlation-vs-radius sweep, in MICRONS (it was px
            # labelled µm in the webapp). The configured distances below are always
            # added to it exactly.
            "radius_range_um": [1.3, 26.0],
            "radius_step_um": 2.6,
            "density_radius_tolerance": 1.0,
            # THE partner distances (µm): the proximity stage's table, the
            # `interface_<R>um` growth scopes and the `manual_<R>um/` radius bundles
            # all answer at these R.
            "distances_microns": [5.0, 10.0, 15.0],
            # A cell-frame is AT the interface at R when the partner covers at least
            # this share of its disk — the one interface definition (
            # decision 6). Calibrated per distance before the rerun.
            # One cut per distance (µm): DEFAULT_INTERFACE_THRESHOLDS.
            "interface_threshold": {
                f"{d:g}": c for d, c in DEFAULT_INTERFACE_THRESHOLDS.items()
            },
            # Peak annulus correlation a group must EXCEED for its peak radius to count.
            # The peak is the most positive mean annulus correlation (radii with >= 2
            # positions) and must exceed this, or the group has no peak. Picked on
            # |corr| it once turned a wholly anti-correlated profile into a
            # "dose-dependent range" that was only the sweep window's centre of mass
            # drifting; that rule was back until the signed-peak fix. 0.05
            # is a NOISE FLOOR (`DEFAULT_MIN_PEAK_CORRELATION`): a kept peak
            # says only that the correlation cleared it. 0 = "must be positive".
            "min_peak_correlation": DEFAULT_MIN_PEAK_CORRELATION,
        },
        "lineage": {
            # Empty = the strain channels, as for `tracking.channels`: lineage also
            # runs per channel and reads tracking's output.
            "channels": [],
            "skip_cell_props": False,
        },
        "growth_movies": {
            "expt_config": None,
            "skip_movies": False,
            "channels": [],
            "unfiltered_movies": True,
            "movie_smoothing_window": 3,
            "movie_smoothing_method": "moving_average",
            "movie_smoothing_min_obs": 1,
            # How growth maps to cell brightness (growth_radius_movies reads the
            # same key). "hybrid" (default): `range` percentiles of each channel's
            # own growth distribution, clamped into `clamp` (h⁻¹); "percentile":
            # the same window unclamped; "absolute": `range` read as a fixed
            # [lo, hi] h⁻¹ window, comparable across movies (the shipped [5, 95]
            # percentiles are not an h⁻¹ window: while `range` still holds them
            # the runner draws with growth_movies.ABSOLUTE_DEFAULT_WINDOW and
            # says so); "legacy": pre-2026-09-01 mean/sd scheme
            # (its 1.0 ceiling was calibrated for log2 units and rendered ln-unit
            # movies ~1.44x too dark).
            "brightness_scale": {
                "mode": "hybrid",
                "range": [5.0, 95.0],
                "clamp": [0.0, 0.7],
            },
        },
        "growth_radius_movies": {
            "expt_config": None,
            "skip_movies": False,
            "movie_smoothing_window": 3,
            "movie_smoothing_method": "moving_average",
            "movie_smoothing_min_obs": 1,
            # The interaction radius is not a movie knob — it is read per condition
            # from each radius_analysis distance/<condition>/manifest.json. The
            # interface threshold moved to growth_radius_analysis, and
            # the cells come from the proximity table.
        },
        "growth_significance": {
            "expt_config": None,
            # "both" runs the positive-only (growth_rate) and signed
            # (growth_rate_all_windows) trajectories side-by-side; a specific
            # column name restricts to one.
            "metric": "both",
            "alpha": 0.05,
            # |growth| below this (h⁻¹) counts a cell-window as dormant/arrested
            # in the single-cell distribution views.
            "dormant_threshold": DEFAULT_DORMANT_THRESHOLD_PER_HOUR,
        },
        "single_cell_analysis": {
            "expt_config": None,
            # A cell counts as "filamented" when its long-axis length exceeds
            # this percentile of the Cm=0 length distribution (per channel).
            "filament_percentile": 95.0,
            # The filamentation section's ABSOLUTE long-cell threshold (µm): the
            # 95th percentile at Cm 0 of a drug-sensitive prototroph over the
            # corpus. Unlike the
            # percentile above it does not normalise a strain's baseline away and
            # needs no level 0, so it works on monocultures and Aux+Aux pairs.
            # Sensitivity rows at 2x/3x the 2.68 µm reference median ride along.
            "long_cell_threshold_um": 4.08,
            # Fluorescence-intensity physiology views (intensity vs Cm,
            # intensity↔growth). Off by default: for a constitutive reporter
            # intensity is an activity/size proxy (confounded + redundant with
            # growth), not a quantitative expression readout. Enable only when the
            # marker's level is biologically meaningful. Overridden by
            # acquisition.fluorescence_is_expression: the tracked channel's brightness
            # is then Phase, so the reporters are drawn instead.
            "intensity_analysis": False,
        },
        "growth_depth_analysis": {
            # Optional experiment_type override for channel colours (else
            # general.experiment_type → metadata).
            "expt_config": None,
            # Depth bin width (µm) for the growth-vs-depth profile. Correlations
            # are computed on the raw µm depth; this only sets the profile bins.
            "depth_bin_microns": 2.0,
        },
        "interaction_model": {
            # Optional experiment_type override for channel colours (else
            # general.experiment_type → metadata).
            "expt_config": None,
            # Sample every Nth frame when pairing donor↔receiver cells — bounds
            # the per-frame neighbour-query cost (the binding resource). 1 = all.
            "frame_stride": 10,
            # Screened-diffusion length ℓ_s = sqrt(D/k) (µm) grid-scan window. The
            # fitted interaction length is searched here, then joint-refined.
            # NOT λ (the Greulich growth rate) and NOT ξ (the empirical
            # correlation length in growth_radius_analysis).
            "screening_length_min_um": 1.0,
            "screening_length_max_um": 50.0,
            # The remaining model knobs (ℓ_s grid resolution, min cells per fit,
            # neighbour-distance factor, donor/cell caps, distance floor) are
            # runner-internal numerical guards in runners/interaction_model.py —
            # step-1-only by design; users should not need to set them, so they
            # are intentionally not exposed in server.py / the webapp.
        },
        "data_quality": {
            # Optional experiment_type override for channel colours (else
            # general.experiment_type → metadata).
            "expt_config": None,
            # How many positions to QC. **0 = every position, and that is the
            # default**: a verdict over everything is the strong claim, and once
            # L3's quadratic went away (2026-08-06) the full sweep stopped being
            # an overnight job. Set a small number to sample instead — the faults
            # this stage hunts are pipeline-wide, so 3 positions detect them as
            # well as 20, which is worth having for a routine re-run of data
            # whose registration you have already validated.
            "qc_positions": 0,
            # Seed for that sample. Fixed so run() and verify_* agree ([INV-11])
            # and a verdict is reproducible; change it to rotate onto a
            # different subset of positions.
            "qc_position_seed": 0,
            # L2 parity: how many evenly-spaced frames per (pos, channel) to
            # recompute regionprops over and compare to the CSV.
            "parity_sample_frames": 12,
            # L2 parity: max relative diff (CSV vs recomputed) counted a pass.
            "parity_rel_tol": 0.001,
            # L4 montage: how many tracks (stratified) to render frame-strips for.
            "montage_n_tracks": 8,
            # L3: tracks shorter than this count toward the fragmentation rate.
            "min_track_frames": 5,
            # L3 ID-switch proxy: a consecutive-frame centroid jump beyond this
            # multiple of the median cell radius is flagged.
            "id_switch_jump_factor": 3.0,
            # L3 ID-switch proxy: a consecutive-frame area ratio outside
            # [1/x, x] is flagged.
            "area_ratio_max": 4.0,
        },
        "lineage_selection": {
            # Optional experiment_type override for channel colours (else
            # general.experiment_type → metadata).
            "expt_config": None,
            # Histogram resolution for the chronological/retrospective phenotype
            # distributions + the fitness landscape.
            "n_phenotype_bins": 20,
            # Below this many in-window tracks a (channel, Cm) group is skipped.
            "min_tracks_per_group": 50,
            # Minutes between frames for the Malthusian Λ when Tiff/_frame_times.json
            # does not time the window's ends. Read before
            # growth_analysis.time_between_images_min, which is used only when this
            # key is None — so with the shipped 5.0 that fallback never fires.
            "time_between_images_min": DEFAULT_TIME_BETWEEN_IMAGES_MIN,
            # Decision 1D — boundary windowing: a cell within this distance (µm) of
            # a frame edge counts as "at the boundary"; the analysis end-frame T* is
            # the last frame before the colony reaches it. At or below 0 the boundary
            # cannot be tested and every colony is reported not applicable.
            "boundary_margin_um": 5.0,
            # Explicit T* override (absolute frame number); None → auto-detect (1D).
            "analysis_end_frame": None,
            # Compute selection on the fluorescence-intensity phenotype too. Off by
            # default: for a constitutive reporter intensity is an activity/size proxy,
            # not a meaningful heritable phenotype under selection. Growth is always
            # analysed. Overridden by acquisition.fluorescence_is_expression: the
            # phenotypes are then growth and each reporter minus each
            # background, whatever this says.
            "intensity_phenotype": False,
            # The KL smoothing floor, stray-cell tolerance, min-positions and
            # founder sentinels are runner-internal numerical guards in
            # runners/lineage_selection.py — step-1-only by design, so they are
            # intentionally not exposed in server.py / the webapp.
        },
        "growth_of": {
            "enabled": False,
            # "multi" reports the whole chamber AND slices of it. Since both paths
            # share one measurement loop the extra cost is ~1 s on 104 jobs, and the
            # whole-chamber number is identical either way — the slices come free.
            "analysis_type": "multi",
            "roi": None,
            # Legacy NAMING kept so configs load: `h_slices` = vertical COLUMNS across
            # the chamber WIDTH, `v_slices` = horizontal BANDS along depth; artifacts
            # say "col"/"band". Columns default to 1 (off): a column spans the full
            # depth, so its boundary carries the opening's flux (per-slice CV up to 2.25).
            "h_slices": 1,
            # 5 bands reproduce growth_depth_analysis's profile at r = +0.65 per
            # position (3 bands: +0.47, 8 bands: +0.52) once the band nearest the
            # opening is discarded as the border-attenuation zone.
            "v_slices": 5,
            "margin": 30,
            # Where to draw the flux line, as a fraction of the analysed ROI's height
            # (the field inset by `margin` on each side, or `roi`) in from the
            # opening; not of the chamber's true depth, since the crop leaves out
            # the entrance. The control volume is the biomass this line encloses.
            # 0 keeps the legacy ROI-edge form. Measured on the 2026-08-04 experiment over 8 positions
            # (both orientations, mono + co-culture): 0.25-0.30 recovers 0.86-0.88 of
            # the biomass-weighted segmentation rate with sd 0.07-0.08, against 0.52
            # (sd 0.23) at 0.10, where the frame border attenuates the flow.
            "flux_line_depth_frac": 0.30,
            "frame_interval_seconds": None,
        },
        "notifications": {
            # Backend NAME ("telegram" | "discord" | "email" | "none") or a LIST; every
            # listed+enabled backend sends (`resolve_backends` reads both, no migration).
            # Default telegram keeps existing configs unchanged; each backend keeps its
            # own *_enabled flag. "none" anywhere in a list means off.
            "backend": "telegram",
            "telegram_enabled": True,
            # Resolved from the telegram_chat_id_env var at send time (notify._resolve_chat_id);
            # kept out of the default so no personal chat id ships in the package.
            "telegram_chat_id": None,
            "telegram_chat_id_env": "FRIENDCHIP_TELEGRAM_CHAT_ID",
            "telegram_bot_token_env": "FRIENDCHIP_TELEGRAM_TOKEN",
            # NAMES of the env vars holding the user's own api_id / api_hash
            # (my.telegram.org), which turn on full-size movies over MTProto for
            # `friendchip notify send`. The values are per user and
            # never written to config; unset = the Bot API's shrunk copies.
            "telegram_api_id_env": "FRIENDCHIP_TELEGRAM_API_ID",
            "telegram_api_hash_env": "FRIENDCHIP_TELEGRAM_API_HASH",
            "telegram_topics": True,
            "discord_enabled": False,
            # A webhook URL is a BEARER CREDENTIAL — anyone holding it can post
            # into the channel — so unlike telegram_chat_id (which is not a
            # secret) this defaults to None and the env var is the intended
            # route. The webapp says so where the field is offered.
            "discord_webhook_url": None,
            "discord_webhook_url_env": "FRIENDCHIP_DISCORD_WEBHOOK",
            # Per-experiment forum posts. Requires the webhook to live on a FORUM
            # or MEDIA channel: webhooks cannot create threads on a plain text
            # channel, and FriendChip degrades to the channel root when they do.
            "discord_threads": True,
            "email_enabled": False,
            # SMTP. The reason this backend exists is CONFIDENTIALITY — an
            # institutional relay is the only sink where the payload never
            # leaves the institution — not reachability: outbound HTTPS from a compute
            # node on the lab's cluster was measured working on 2026-08-24, so the
            # chat backends do reach out from SLURM jobs.
            "email_to": None,
            # Must be an address the relay is willing to ORIGINATE. Anything
            # else is an SPF/DMARC failure, which does not bounce — it is
            # quietly filed as spam at the receiving end, invisible from here.
            "email_from": None,
            # How the message reaches the MTA: "smtp" (a socket to smtp_host) or
            # "sendmail" (pipe to the local binary). The second is not a
            # convenience — measured on the lab's cluster 2026-08-24, the
            # frontend Postfix answers 454 Relay access denied to a SOCKET client
            # for every envelope sender, so SMTP cannot deliver there at all,
            # while local pipe submission (which is how slurmctld mails) is
            # delivered and preserves the From: header.
            "email_transport": "smtp",
            "sendmail_path": "/usr/sbin/sendmail",
            "smtp_host": None,
            "smtp_port": 587,
            # Port 465 is implicit TLS by IANA assignment and ignores this flag.
            "smtp_starttls": True,
            # Env-only, following the telegram_bot_token_env precedent and not
            # the telegram_chat_id one: no SMTP password ever reaches a config
            # file, so a copied experiment directory cannot carry it. A relay
            # that accepts unauthenticated internal submission needs neither.
            "smtp_user_env": "FRIENDCHIP_SMTP_USER",
            "smtp_password_env": "FRIENDCHIP_SMTP_PASSWORD",
            # PEM bundle of trust roots for the relay's certificate; blank = the
            # system store. TLS always VERIFIES the relay (certificate and
            # hostname) — smtplib's own default does neither, which encrypted the
            # session without authenticating the peer. An
            # institutional relay with a private CA names its bundle here; there
            # is deliberately no switch to skip the check.
            "smtp_ca_bundle": None,
            # RFC 5322 threading: one root Message-ID per experiment, cached
            # beside it, referenced by every later stage mail.
            "email_threads": True,
            # Relays cap the WHOLE message, often at 10-25 MB — tighter than
            # Telegram's 50 MB per file — and exceeding it rejects the mail
            # along with its stage summary. What does not fit is named in the
            # body instead.
            "email_max_attachment_mb": 20.0,
        },
        "outputs": {},
        "slurm": {
            # Where the experiment lives AS THE CLUSTER SEES IT. Usually left
            # blank: when the share roots below are set it is DERIVED per
            # experiment by `slurm.resolve_hpc_experiment_path`. An explicit
            # value always wins.
            "hpc_experiment_path": "",
            # The directory that CONTAINS the FriendChip checkout, not the
            # checkout itself: the script builds `$HPC_REPO_DIR/FriendChip/pixi.toml`.
            "hpc_repo_dir": "",
            # The same network share, mounted at a different root on each
            # machine (e.g. ~/share here, /cluster/storage on the cluster); swapping the prefix turns a local experiment path into
            # its cluster path, so a batch of submissions needs no per-experiment
            # editing (these were written but had no default here).
            "share_root_local": "",
            "share_root_hpc": "",
            # The SLURM account to charge (the allocation/group, not a username).
            # Blank submits without `--account`, so SLURM charges the user's
            # default account; set it where that is not the right one.
            "account": "",
            "email": "",
            "cpu_partition": "cpu",
            "gpu_partition": "gpu",
            "gpu_gres": "gpu:1",
            "array_concurrency": 2,
            # Positions per array TASK. 1 = the widest array (one task each).
            # Raise it where array width cannot help — on a cluster whose QoS
            # allows the group one GPU, a wide array pends on QOSGrpGRES while
            # a fat task lets the stage's own planner pack the card.
            "array_positions_per_task": 1,
            "cuda_module": "",
        },
        "compute": {
            # Parallel backend for per-job stage loops. "native" (default): spawned
            # workers, one job in flight each, so a death is charged to ONE job and a
            # -9 exit names the OOM killer; "ray" is read as "native". "thread"/"process"
            # = stdlib pools; "serial" = no pool. Env FRIENDCHIP_PARALLEL_BACKEND overrides.
            "backend": "native",
            # Max concurrent GPU jobs per device — a CEILING, not a count: auto-sizing
            # clamps to min(VRAM, cores, RAM). Per-job fraction snaps to {0.5, 0.33,
            # 0.25, 0.2}; workers cap real VRAM via _cap_worker_vram ([INV-14]).
            "max_gpu_jobs": DEFAULT_MAX_GPU_JOBS,
            # Per-position VRAM budget (MB) used to auto-size GPU concurrency:
            # actual concurrency = min(max_gpu_jobs, free_VRAM / budget), so the
            # same config runs more positions on a larger card. 0 = use the
            # runner's conservative built-in estimate (tracking ~1.5 GB,
            # segmentation ~2.5 GB). The auto-sized count never exceeds
            # max_gpu_jobs and each worker is still hard-capped by _cap_worker_vram.
            "gpu_mem_per_job_mb": 0,
            # Fraction of a GPU job's nominal share held back as VRAM headroom.
            "gpu_mem_headroom": 0.15,
            # Fraction of psutil-available RAM the admission estimator may commit
            # across concurrent jobs, after the reserve below. Applies to the GPU
            # path too ([INV-18]): GPU concurrency is min(VRAM, cores, RAM). The
            # rest is margin for what starts after the probe, which is read once per
            # stage. 0.40 until 2026-12-14: once segmentation's RAM budget grew with
            # the movie length it seated two workers on an 841-frame movie
            # with 55 GiB free.
            # 0 = one job at a time (the sizing floor); read by _ram_admission.
            "ram_headroom_frac": 0.75,
            # Absolute host-RAM floor (GiB) left for other tenants / the OS, subtracted
            # before the headroom fraction ([INV-18]). 0 = no reserve. Sizing floors at
            # 1 job, so a small box still works.
            "ram_reserve_gb": 8.0,
            # Job retries after a worker OOM/crash before recording failure.
            "max_retries": 1,
            # Seconds to back off before a requeued job's retry.
            "retry_backoff_s": 5,
            # bio2tiff is I/O-bound (reads the source .lif/.nd2, writes many TIFFs),
            # so its binding resource is source/sink I/O, not RAM. Over a network
            # share, RAM-sizing alone would spin up one reader per position and
            # thrash the link. 0 = auto-detect the storage type at runtime (network
            # share → few concurrent readers, local SSD → more); a positive value
            # is an explicit override ceiling on concurrent position readers.
            "bio2tiff_max_positions": 0,
            # Frames read per channel in a single lazy get_image_dask_data().compute()
            # block. Batching amortises per-frame network round-trips (the dominant
            # cost over SMB) while keeping memory bounded (one channel's block, not
            # the whole scene). 1 = one read per frame (legacy lazy behaviour).
            "bio2tiff_read_batch": 8,
            # Allocation ceilings (SLURM/HPC): manual overrides layered on auto-detection
            # (SLURM env + cgroup + CPU affinity, runners/_helpers/allocation.py). 0 = auto.
            # Set when detection is wrong or absent; max_cpus clamps CPU workers and
            # max_ram_gb RAM admission ([INV-20]). max_gpus limits nothing today: 0 is
            # auto and a positive value is never read as a limit.
            "max_cpus": 0,
            # The RAM-derived concurrency binds unconditionally (it tightens `cap`, the
            # worker count). Still set it on a SHARED box, where "use whatever is free"
            # sized a run into another user's job; on a single-user machine 0 is right.
            "max_ram_gb": 0.0,
            "max_gpus": 0,
        },
    }


#: The directory-valued keys a config FILE may spell relative to ITSELF.
#: A relative value here names a directory relative to the file's own
#: directory, never to the process cwd: that is what lets the shipped demo config
#: (``examples/friendchip_config.json``, ``"."``) work wherever the repository is
#: cloned. ``paths.tiff_directory`` is deliberately absent: it is relative to the
#: EXPERIMENT, and every reader already joins it to ``source_directory``.
FILE_RELATIVE_PATH_KEYS: tuple[tuple[str, str], ...] = (
    ("paths", "source_directory"),
    ("experiment", "source_directory"),
    ("paths", "origin_directory"),
    ("paths", "working_directory"),
)


def _file_relative_values(data: Mapping[str, Any]):
    """``(section, key, value)`` for each :data:`FILE_RELATIVE_PATH_KEYS` entry
    holding a non-blank string."""
    for section, key in FILE_RELATIVE_PATH_KEYS:
        block = data.get(section)
        if not isinstance(block, Mapping):
            continue
        value = block.get(key)
        if isinstance(value, os.PathLike):
            value = os.fspath(value)
        if isinstance(value, str) and value.strip():
            yield section, key, value.strip()


def anchor_path(raw: str | Path, config_path: str | Path) -> Path:
    """``raw`` as an absolute, resolved path, a relative value read against the
    directory holding ``config_path`` (``~`` expands first, so it is never relative).

    THE rule for a relative directory in a config, shared by
    :func:`load_config` (which anchors in memory), the [INV-02] write guard and
    :func:`save_config`'s spelling check, so the three cannot disagree.

    Args:
        raw: A directory value as a config spells it (absolute, ``~``-prefixed or
            relative such as ``"."``).
        config_path: The config FILE the value was read from (or will be written
            to); a relative ``raw`` is joined to this file's directory, never to
            the cwd.
    """
    value = Path(raw).expanduser()
    if not value.is_absolute():
        value = Path(config_path).expanduser().absolute().parent / value
    return value.resolve()


def _anchor_relative_paths(data: dict[str, Any], config_path: Path) -> None:
    """Rewrite each relative :data:`FILE_RELATIVE_PATH_KEYS` value in ``data`` (in
    memory) to the absolute directory it names relative to ``config_path``.
    Absolute and ``~`` values are left exactly as written."""
    for section, key, value in list(_file_relative_values(data)):
        if not Path(value).expanduser().is_absolute():
            data[section][key] = str(anchor_path(value, config_path))


def with_file_spellings(path: str | Path, config: Mapping[str, Any]) -> dict[str, Any]:
    """``config`` with the relative spellings the file at ``path`` already holds.

    A copy of ``config`` in which every :data:`FILE_RELATIVE_PATH_KEYS` value that
    the file on disk spells RELATIVE (``"."``) gets that spelling back, as long as
    the in-memory value names the same directory. :func:`load_config` anchors
    ``"."`` to an absolute path in memory (every runner builds output paths from
    it); without this, the first save after any load would write that absolute
    path, so a tracked config run in place (``examples/``) would name one
    machine's home directory and a copy of the directory would refuse to run. A
    value that names another directory, or a file with no relative spelling,
    leaves ``config`` as it is. Reads the file; never writes it.

    Args:
        path: The config file about to be written (the experiment's
            ``<source_directory>/friendchip_config.json``); a missing or unreadable
            file means no spelling is kept.
        config: The in-memory config to be saved; not mutated (a deep copy is
            returned).
    """
    out = deepcopy(dict(config))
    target = Path(path).expanduser()
    try:
        with target.open("r", encoding="utf-8") as handle:
            on_disk = json.load(handle)
    except (OSError, ValueError):
        return out
    if not isinstance(on_disk, Mapping):
        return out
    current = {(s, k): v for s, k, v in _file_relative_values(out)}
    for section, key, spelling in _file_relative_values(on_disk):
        if Path(spelling).expanduser().is_absolute():
            continue
        value = current.get((section, key))
        if value is None:
            continue
        if anchor_path(value, target) == anchor_path(spelling, target):
            out[section] = dict(out[section])
            out[section][key] = spelling
    return out


class UnreadableConfigError(ValueError):
    """A config file that exists but cannot be read as a JSON object.

    Raised by :func:`load_config`. A ``ValueError``, so every caller that already
    refuses a bad config keeps doing so; the CLI catches this one type at its
    entry point and names the file in one line instead of a traceback.
    """


def unreadable_config_refusal(exc: ValueError, *, outcome: str, retry: str) -> str:
    """The one sentence that refuses a config file which cannot be read.

    Args:
        exc: The read error; its text names the file and what is wrong with it.
        outcome: What did not happen, e.g. ``"Not opened"`` or ``"Stopped"``.
        retry: What to do once the file is fixed, e.g. ``"run the command again"``.
    """
    return (
        f"{outcome}: {exc}. The file is left as it is; fix it by hand, then "
        f"{retry}."
    )


def load_config(path: str | Path, *, create_default: bool = False) -> dict[str, Any]:
    """The config at ``path`` as a dict; ``{}`` (or the defaults) when absent.

    A relative :data:`FILE_RELATIVE_PATH_KEYS` value is anchored at the FILE's
    directory here, in memory only (the file is untouched), so no reader ever
    resolves it against the process cwd (see :func:`anchor_path`).

    Args:
        path: The config file to read (``~`` expanded), normally
            ``<source_directory>/friendchip_config.json``. A file that cannot be
            read, is not JSON, or is not a JSON object raises
            :class:`UnreadableConfigError` (a ``ValueError``).
        create_default: When the file is absent, return ``default_config`` for its
            directory instead of ``{}``. Nothing is written either way.
    """
    config_path = Path(path).expanduser().absolute()
    if not config_path.exists():
        return default_config(config_path.parent) if create_default else {}
    try:
        with config_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception as exc:
        raise UnreadableConfigError(
            f"Failed to read config {config_path}: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise UnreadableConfigError(f"Config {config_path} is not a JSON object")
    _anchor_relative_paths(data, config_path)
    return data


def load_stage_config(path: str | Path) -> dict[str, Any]:
    """A config as a STAGE reads it: ``load_config`` + ``carry_legacy_values``.

    The one door for legacy config KEYS. ``load_config``
    returns the raw JSON and only ``migrate`` / webapp startup carried an old
    key's value into its successor, so every runner kept its own fallback read
    (``lambda_min_microns``, px ``radius_range``, ...) — eight copies of the
    store's own table. Carrying here, in memory and never saved, lets a runner
    read only the current key: an unmigrated config still runs with its values.

    Args:
        path: The experiment's ``friendchip_config.json``, read through
            :func:`load_config` (so a relative directory is anchored at the file).
            The file is never rewritten; the legacy carry, the schema-11 peak
            correlation floor and the schema-12 pixel size are applied in memory.
    """
    data = load_config(path)
    if isinstance(data, dict):
        carry_legacy_values(data)
        # A value, not a key: the schema-11 floor an unmigrated explicit
        # 0.0 meant. Applied here so a CLI / batch run agrees with a migrated file.
        floor = legacy_min_peak_correlation(data)
        if floor is not None:
            data["growth_radius_analysis"]["min_peak_correlation"] = floor
        # Likewise the one µm/px an unmigrated per-channel map stood for.
        pixel = legacy_pixel_size_um(data)
        if pixel is not None:
            data["growth_analysis"]["pixel_size_um"] = pixel
    return data


def order_like_schema(data: Any, schema: Any = _UNSET) -> Any:
    """Return ``data`` with its keys in ``default_config()`` order.

    ``default_config()`` already returns a deliberate, meaningful order — identity
    (``schema_version`` / ``experiment``), then acquisition, then every stage in the
    order it RUNS, then infrastructure. ``json.dumps(..., sort_keys=True)`` threw that
    away, so a saved config came back with 35 alphabetised top-level sections and the
    four or five keys a human actually reads scattered among ~30 runner blocks — the
    user's "top level information gets lost after other runners add their parts".

    Keys absent from the schema are appended **sorted**, not in insertion order. That
    matters: ``sort_keys`` was there to make the on-disk bytes a FUNCTION of the
    content, so a diff shows only real changes. Schema order keeps that property (it
    is a fixed order, just a better one); insertion order would not, since it varies
    by code path. Free-form maps (``splits.split_ranges``, position tables,
    ``notifications.telegram_topics``) have no schema counterpart and so keep exactly
    today's alphabetical order.

    Args:
        data: The config (or any sub-value) to reorder; lists keep their order and
            only their elements are recursed into. Not mutated.
        schema: The template whose key order to follow at this level; omitted =
            ``default_config()``. ``None`` or a non-mapping orders every key
            alphabetically (used for list elements and free-form maps).
    """
    if isinstance(data, list):
        # List ORDER is data, never key order — only recurse into the elements.
        return [order_like_schema(item, None) for item in data]
    if not isinstance(data, Mapping):
        return data
    if schema is _UNSET:
        schema = default_config()
    schema_map: Mapping[str, Any] = schema if isinstance(schema, Mapping) else {}
    known = [key for key in schema_map if key in data]
    unknown = sorted(str(key) for key in data if key not in schema_map)
    return {
        key: order_like_schema(data[key], schema_map.get(key))
        for key in (*known, *unknown)
    }


def config_json_text(config: Mapping[str, Any]) -> str:
    """Serialise an experiment config in schema order, with a trailing newline.

    The one door for config JSON text: the live file (via ``save_config``) and the
    ``.json.old`` backups both migration paths keep. A backup written in a different
    key order would turn the after-vs-before diff into a whole-file reshuffle, which
    is the one moment a user actually reads it.

    Args:
        config: The experiment config to serialise (indent 2); not mutated. Keys
            are written as given, so a caller that wants the file's relative
            spellings passes it through :func:`with_file_spellings` first.
    """
    return json.dumps(order_like_schema(config), indent=2) + "\n"


def save_json_atomic(
    path: str | Path, data: Mapping[str, Any], *, sort_keys: bool = True
) -> None:
    config_path = Path(path).expanduser()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=config_path.parent, suffix=".tmp")
    try:
        os.close(fd)
        Path(tmp).write_text(
            json.dumps(data, indent=2, sort_keys=sort_keys) + "\n", encoding="utf-8"
        )
        os.replace(tmp, config_path)
    except BaseException:  # Ctrl-C too: the temp file must not outlive it
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def save_text_atomic(path: str | Path, text: str, *, mode: int | None = None) -> None:
    """Write *text* to *path* atomically: a temp file in the same directory, then
    ``os.replace``; removed on every exit, Ctrl-C included. ``mode`` (e.g.
    ``0o755`` for a script) is applied after the replace, best-effort.

    The one atomic text writer: ``_helpers.io`` re-exports it,
    and the two script writers (``run_pipeline.sh`` here, the SLURM scripts in
    ``slurm.py``) had their own copies. Stdlib-only on purpose: ``slurm.py`` must
    import without numpy (the maintainers' test suite pins the CLI's import cost).

    Args:
        path: The destination file (``~`` expanded); its parent directory is
            created if missing.
        text: The full file content, written as UTF-8 with no newline
            translation.
        mode: Permission bits to set after the replace (``0o755`` for a script);
            ``None`` leaves the default. A failed chmod is ignored.
    """
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=temp_prefix(path), suffix=TEMP_SUFFIX, dir=str(path.parent)
    )
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:  # Ctrl-C too: the temp file must not outlive it
        tmp.unlink(missing_ok=True)
        raise
    if mode is not None:
        with contextlib.suppress(OSError):
            path.chmod(mode)


def _assert_config_write_location(path: Path, config: Mapping[str, Any]) -> None:
    """[INV-02] Hard guard at the write primitive: an experiment config may only
    land at ``<source_directory>/friendchip_config.json``.

    The CLI (``_validate_config_write_location``) and webapp (``_save_active_config``)
    already guard their own call sites, but ``save_config`` is reachable from
    ad-hoc scripts, notebooks, and tests that bypass both. Enforcing here means a
    stray ``save_config(Path.cwd() / "friendchip_config.json", ...)`` cannot
    silently clobber another experiment's config or drop one in the repo root.
    Raises ``RuntimeError`` rather than returning an error string — there is no
    legitimate caller this should ever fire for.
    """
    if path.name != DEFAULT_CONFIG_FILENAME:
        raise RuntimeError(
            f"Refusing to save experiment config as {path.name!r}; the filename "
            f"must be {DEFAULT_CONFIG_FILENAME!r}. See [INV-02]."
        )
    # One door: resolve the experiment root exactly as the pipeline does — a local
    # re-derivation with the opposite precedence validated against one directory
    # while the pipeline used the other ([INV-02]).
    source = source_directory(config)
    if source:
        # A relative value names a directory relative to THIS file, exactly as
        # `load_config` reads it back: "." passes beside its own file
        # from any cwd, "sub" or "../other" is refused like a mismatched absolute.
        expected = config_path_for_source(anchor_path(source, path)).resolve()
        if path.resolve() != expected:
            raise RuntimeError(
                "Refusing to save experiment config outside its source directory. "
                f"Expected {expected}, got {path.resolve()}. Fix source_directory "
                "rather than the path. See [INV-02]."
            )


#: Keys that exist only for the lifetime of one command and must never reach the
#: file. `--force` sets `_force_recompute` on the in-memory config, and
#: `run_stage_command` then deep-merges bio2tiff's returned patch into THAT
#: config and saves it — so one `bio2tiff --force` wrote the flag into
#: `friendchip_config.json`, and every later ordinary segmentation/tracking run
#: read it back and redid all completed jobs without being asked.
#: Stripped at the write primitive, so no call path can reintroduce it.
#: `--positions` sets `_file_positions_selected`, the file's own selection, for
#: the run it narrows.
RUNTIME_ONLY_KEYS: tuple[str, ...] = ("_force_recompute", "_file_positions_selected")


def save_config(path: str | Path, config: Mapping[str, Any]) -> None:
    payload = deepcopy(dict(config))
    for _runtime_key in RUNTIME_ONLY_KEYS:
        payload.pop(_runtime_key, None)
    payload["schema_version"] = int(payload.get("schema_version") or SCHEMA_VERSION)
    payload["last_updated"] = utc_now_iso()
    # Record which FriendChip wrote this, so `validate` / a stage start can say how
    # far behind a config is instead of only that it differs from the defaults. A
    # config with no stamp predates this and is reported as "unknown (pre-0.12.1)".
    payload["friendchip_version"] = __version__
    # A relative spelling the file already holds stays, while it still names the
    # same directory: checked by the guard below in its written form.
    payload = with_file_spellings(path, payload)
    _assert_config_write_location(Path(path).expanduser(), payload)
    # Schema order, not alphabetical — see `order_like_schema`. `sort_keys` is off
    # because the ordering has already been applied; determinism is preserved by the
    # ordering itself (fixed schema order, then unknown keys sorted).
    save_json_atomic(path, order_like_schema(payload), sort_keys=False)


def apply_config_patch(
    config: Mapping[str, Any],
    patch: Mapping[str, Any],
) -> dict[str, Any]:
    """Deep-merge a config patch without dropping unrelated sections.

    The result also gets ``schema_version`` when it has none, and a fresh
    ``last_updated``.

    Args:
        config: The config to start from; not mutated.
        patch: The keys to set; a nested mapping merges key by key, any other value
            (a list included) replaces the old one whole. Not mutated.
    """

    def merge(left: Any, right: Any) -> Any:
        if isinstance(left, Mapping) and isinstance(right, Mapping):
            out = deepcopy(dict(left))
            for key, value in right.items():
                out[str(key)] = merge(out.get(str(key)), value)
            return out
        return deepcopy(right)

    merged = merge(config, patch)
    if not isinstance(merged, dict):
        merged = {}
    merged.setdefault("schema_version", SCHEMA_VERSION)
    merged["last_updated"] = utc_now_iso()
    return merged


# Bookkeeping that every write restamps, so a difference in it is never a user edit.
_MERGE_IGNORED_KEYS = frozenset({"last_updated", "friendchip_version"})


def reconcile_config(
    base: Mapping[str, Any],
    local: Mapping[str, Any],
    remote: Mapping[str, Any],
) -> dict[str, Any]:
    """Three-way merge: replay ``base -> local`` on top of ``remote``.

    ``base`` is the config as it was last read from or written to the file,
    ``local`` the in-memory copy that has drifted from it, ``remote`` what the
    file says now. A key ``local`` did not touch takes ``remote``'s value; a key
    it did takes ``local``'s, and a key it DELETED stays deleted.

    A plain deep-merge of ``local`` over ``remote`` cannot do this, and that was
    the bug: every already-present in-memory value won, whether it
    had been edited or was merely stale, so an externally restored ROI or a
    key deleted outside the webapp was silently resurrected by the next save of
    an unrelated field. A merge also cannot express a deletion at all -- it only
    ever adds -- which is why this is a merge function and not a patch.

    Args:
        base: The config as last read from or written to the file.
        local: The in-memory copy that may have been edited since ``base``.
        remote: What the file says now. None of the three is mutated;
            ``last_updated`` and ``friendchip_version`` are left out of the merge
            (``last_updated`` is set fresh).
    """
    def walk(was: Any, mine: Any, theirs: Any) -> Any:
        if isinstance(was, Mapping) and isinstance(mine, Mapping) and isinstance(theirs, Mapping):
            out: dict[str, Any] = {}
            for raw_key in (*theirs, *(k for k in mine if k not in theirs)):
                key = str(raw_key)
                in_base, in_local, in_remote = key in was, key in mine, key in theirs
                if in_base and not in_local:
                    continue  # deleted locally; a merge must not put it back
                if not in_local:
                    out[key] = deepcopy(theirs[key])
                elif not in_base:
                    out[key] = deepcopy(mine[key])  # added locally
                elif not in_remote:
                    # Deleted remotely. Keep it only if it was edited locally.
                    if was[key] != mine[key]:
                        out[key] = deepcopy(mine[key])
                else:
                    out[key] = walk(was[key], mine[key], theirs[key])
            return out
        return deepcopy(theirs if was == mine else mine)

    merged = walk(
        {k: v for k, v in base.items() if k not in _MERGE_IGNORED_KEYS},
        {k: v for k, v in local.items() if k not in _MERGE_IGNORED_KEYS},
        {k: v for k, v in remote.items() if k not in _MERGE_IGNORED_KEYS},
    )
    if not isinstance(merged, dict):
        merged = {}
    merged.setdefault("schema_version", SCHEMA_VERSION)
    merged["last_updated"] = utc_now_iso()
    return merged


def _missing_key_paths(
    have: Mapping[str, Any], want: Mapping[str, Any], prefix: str = ""
) -> list[str]:
    """Dotted paths present in ``want`` but absent from ``have`` (recursive)."""
    missing: list[str] = []
    for key, value in want.items():
        path = f"{prefix}{key}"
        if key not in have:
            missing.append(path)
        elif isinstance(value, Mapping) and isinstance(have.get(key), Mapping):
            missing += _missing_key_paths(have[key], value, prefix=f"{path}.")
    return missing


def config_health(
    config: Mapping[str, Any], config_path: str | Path | None = None
) -> dict[str, Any]:
    """Report how far an experiment's config + pipeline script are behind.

    Pure and cheap (a dict walk over ``default_config()`` plus at most one small
    file read), so it is safe to call at stage start on every run. Advisory only:
    missing keys are *not* breakage — runners fall back to their own defaults —
    so nothing here should ever fail a stage.

    ``script`` is one of ``current`` / ``stale`` / ``user_owned`` / ``missing`` /
    ``unknown`` (no config_path given, so it wasn't checked).

    Args:
        config: The experiment config as stored (not default-merged, or nothing
            would be missing); its ``source_directory`` seeds the defaults compared
            against.
        config_path: The config file whose sibling ``run_pipeline.sh`` is checked;
            ``None`` skips the script check (``script`` stays ``unknown``).
    """
    source = source_directory(config) or None
    defaults = default_config(source)
    written = config.get("friendchip_version")
    health: dict[str, Any] = {
        "written_version": str(written) if written else None,
        "installed_version": __version__,
        "missing_keys": _missing_key_paths(config, defaults),
        # Renamed keys still on disk. Not breakage — the runners ignore them — but
        # they are the one thing `missing_keys` structurally cannot report, since
        # an obsolete key is present rather than absent.
        "superseded_keys": superseded_key_paths(config),
        # Role values that still work but no longer say what they do (schema v3).
        # Neither missing nor obsolete, so neither diff above can see them.
        "legacy_values": legacy_value_paths(config),
        "script": "unknown",
        "script_missing_stages": [],
    }
    if config_path is None:
        return health
    script_path = Path(config_path).expanduser().resolve().parent / PIPELINE_SCRIPT_NAME
    if not script_path.exists():
        health["script"] = "missing"
        return health
    try:
        text = script_path.read_text(encoding="utf-8")
    except OSError:
        return health
    recorded = re.search(r"^# Body-SHA256: ([0-9a-f]{64})$", text, re.M)
    if not recorded or recorded.group(1) != _script_body_digest(text):
        health["script"] = "user_owned"
    else:
        health["script"] = "current"
    # Whatever its provenance, name the automated stages it would not run — that is
    # the question the user actually has ("will this run the current pipeline?").
    active = [
        ln for ln in text.splitlines()
        if ln.strip().startswith("pixi run") and "friendchip" in ln
    ]
    # Lazy: the registry imports stages.reports, which imports this module.
    from friendchip.stages.registry import stage_switched_off

    # A switched-off optical-flow stage is not missing: the script would run it
    # to an rc=0 no-op. Every script written before they joined the pipeline
    # lacks the three, and only an experiment that enables optical flow needs a
    # new one.
    health["script_missing_stages"] = [
        stage for _env, stage in PIPELINE_STAGE_ORDER
        if not any(f"friendchip {stage} " in ln or ln.rstrip().endswith(
            f"friendchip {stage}") for ln in active)
        and not stage_switched_off(config, stage)
    ]
    if health["script"] == "current" and health["script_missing_stages"]:
        health["script"] = "stale"
    return health


def migrate_config(
    config_path: str | Path,
) -> tuple[list[str], list[str], list[str], Path | None, str]:
    """Bring an older experiment's config + pipeline script up to date.

    A config written by an older FriendChip simply lacks the keys added since —
    ``load_config`` returns the raw JSON, so runners fall back to their own inline
    defaults, which can drift from ``default_config()`` and which the webapp cannot
    show a control for. This fills every missing key with its current default while
    preserving *every* existing value (defaults are merged *underneath* the config,
    so a user's setting always wins), then refreshes ``run_pipeline.sh``.

    Returns ``(added_key_paths, removed_key_paths, rewritten_value_paths,
    script_path_written_or_None, prior_script_state)``, where the last is the
    ``config_health`` ``script`` value from *before* the migration, so a caller can
    say whether the script was created, refreshed, or replaced-with-a-backup.
    Adding nothing and returning None means the experiment was already current.

    Removals are keys superseded by a RENAME, which the ``missing_keys`` diff cannot
    see because an obsolete key is present, not absent; rewrites are role VALUES
    superseded by a meaning change (schema v3), which neither diff can see because
    the key is neither missing nor obsolete. All three are reported separately
    because calling a deletion an "added key" — or a rewrite a deletion — is exactly
    the sort of status record this repo keeps banning.

    Args:
        config_path: The experiment's ``friendchip_config.json``; the migrated
            config is saved back to that same file (so the [INV-02] location rule
            applies), the previous one kept as ``friendchip_config.json.old`` when
            any key or value changes, and ``run_pipeline.sh`` is regenerated beside
            it. An empty or absent config raises ``ValueError``.
    """
    config_path = Path(config_path).expanduser().resolve()
    existing = load_config(config_path)
    if not existing:
        raise ValueError(f"No config to migrate at {config_path}")
    prior_script = config_health(existing, config_path)["script"]
    defaults = default_config(config_path.parent)
    added = _missing_key_paths(existing, defaults)
    superseded = superseded_key_paths(existing)
    # Reported apart from `superseded` for the same reason removals are reported
    # apart from additions: a value that was REWRITTEN was not deleted, and a
    # status record that blurs the two is the class this repo keeps banning.
    rewritten = legacy_value_paths(existing)
    if added or superseded or rewritten:
        # The merge cannot lose a value (defaults go *underneath*: base=defaults,
        # patch=existing, so a user's setting always wins) — but a config holds
        # hand-picked crop/stab ROIs, so keep a copy anyway. Written directly, not
        # via save_config: a `.old` filename would trip the [INV-02] guard.
        # The backup is a PROMISE, so its failure has to reach the caller. This
        # used to `suppress(OSError)` and migrate anyway — and the documented
        # guarantee ("keep a copy", "diff the previous version") was then
        # best-effort with no warning, in exactly the case that matters: an
        # existing `.old` that is not writable, or is a directory, while the
        # config itself is writable. Refusing is the safe direction:
        # the migration is always re-runnable, an overwritten config is not.
        backup = config_path.with_name(config_path.name + ".old")
        try:
            # The file's own spelling of a relative directory, not load_config's
            # absolute reading of it, or the diff would show a change nobody made.
            backup.write_text(
                config_json_text(with_file_spellings(config_path, existing)),
                encoding="utf-8",
            )
        except OSError as exc:
            raise RuntimeError(
                f"Refusing to migrate {config_path}: its backup {backup.name} "
                f"could not be written ({exc}). Fix or remove that file and try "
                f"again — the migration is re-runnable, the config is not."
            ) from exc
        # BEFORE the merge: the back-fill would otherwise materialise every
        # successor key from `default_config()`, and both carry-over branches only
        # fire when the successor is ABSENT — so a legacy-only value was read as a
        # deliberate new one and then deleted with its old name.
        converted = deepcopy(existing)
        carry_legacy_values(converted)
        merged = apply_config_patch(defaults, converted)
        # After the merge, so an old key reintroduced by `existing` is still caught.
        # The carry inside it is a no-op now; what is left to do is the deletion.
        prune_superseded_keys(merged)
        # After the merge for the same reason: `existing` carries the mute value
        # forward over the default, so rewriting before it would be undone.
        rewrite_legacy_values(merged)
        merged["schema_version"] = SCHEMA_VERSION
        save_config(config_path, merged)
    elif json.dumps(existing, indent=2) + "\n" != config_json_text(existing):
        # Nothing is missing or superseded, but the file is still in the old
        # ALPHABETICAL key order — every config written before the
        # schema-order fix is, and nothing else would ever rewrite it unless the
        # user happened to open the webapp. Re-save it in order. No `.json.old`
        # here, deliberately: this branch changes key order only, so there is no
        # value a backup could restore. It reports no added/removed keys because
        # that is the truth — the content did not change.
        save_config(config_path, existing)
    script = generate_pipeline_script(config_path, replace_edited=True)
    return added, superseded, rewritten, script, prior_script


def config_path_for_source(source_dir: str | Path) -> Path:
    return Path(source_dir).expanduser() / DEFAULT_CONFIG_FILENAME


def _find_pixi_manifest() -> Path | None:
    """Return the pixi.toml path for this FriendChip installation.

    Checks PIXI_PROJECT_MANIFEST first (set by pixi at runtime), then walks
    up from this file's location to find the nearest pixi.toml.
    """
    env_manifest = os.environ.get("PIXI_PROJECT_MANIFEST")
    if env_manifest:
        candidate = Path(env_manifest)
        if candidate.exists():
            return candidate
    here = Path(__file__).resolve().parent
    for parent in [here, *here.parents]:
        candidate = parent / "pixi.toml"
        if candidate.exists():
            return candidate
    return None


def _automated_block(run_flags: str = "") -> str:
    """Render the automated stage lines from PIPELINE_STAGE_ORDER.

    Args:
        run_flags: Extra ``pixi run`` flags, with a trailing space; "" for none.
    """
    env_w = max(len(env) for env, _ in PIPELINE_STAGE_ORDER)
    stage_w = max(len(stage) for _, stage in PIPELINE_STAGE_ORDER)
    lines: list[str] = []
    for env, stage in PIPELINE_STAGE_ORDER:
        if stage == "data_quality":
            lines += [
                "# Ground-truth QC of the lineage output — read "
                "data_quality_verdict.json before",
                "# trusting the growth numbers below. A REVIEW NEEDED verdict "
                "exits 0 (reported,",
                "# not fatal), so it never blocks the rest of the run; a missing "
                "input exits 1.",
            ]
        if (env, stage) == PIPELINE_FLOW_STAGE_ORDER[0]:
            lines += [
                "# Optical flow. Each exits 0 at once unless the config turns it "
                "on: set",
                "# optical_flow.enabled (and growth_of.enabled) in the webapp's "
                "Optical Flow page.",
            ]
        lines.append(
            f'pixi run {run_flags}--manifest-path "$MANIFEST" -e {env:<{env_w}} '
            f'friendchip {stage:<{stage_w}} --config "$CONFIG"'
        )
    return "\n".join(lines) + "\n"


def _script_body_digest(text: str) -> str:
    """SHA-256 over a pipeline script's body — everything after the header block.

    The header carries the generation timestamp (and the digest itself), both of
    which change on every write, so only the body below it is hashed.
    """
    _, _, body = text.partition(_SCRIPT_BODY_MARKER)
    return hashlib.sha256((body or text).encode("utf-8")).hexdigest()


def generate_pipeline_script(
    config_path: str | Path,
    *,
    pixi_manifest: Path | None = None,
    replace_edited: bool = False,
) -> Path | None:
    """Write run_pipeline.sh next to the config, refreshing a stale one in place.

    The script contains all pipeline stage commands prefilled with the config
    path and pixi manifest, ready to run once configuration is complete.

    An existing script is *regenerated* when FriendChip itself wrote it (its
    recorded body digest still matches what's on disk) and the current template
    would produce something different — otherwise adding a stage to the pipeline
    would never reach experiments configured before the change, which is how
    ``data_quality`` came to be missing from every pre-2026-07-25 experiment.

    A script that has been hand-edited (digest mismatch), or generated before
    digests existed (no digest at all), is treated as user-owned:

    * ``replace_edited=False`` (the default, used on the automatic path when the
      webapp opens an experiment) leaves it completely alone and returns None.
      A user edits the script (its manual steps are commented commands to run
      by hand), so silently replacing an edited one during a routine open would
      discard those edits without the user having requested anything.
    * ``replace_edited=True`` (``friendchip migrate``, i.e. the user explicitly
      asked) moves it aside to ``run_pipeline.sh.old`` and writes the current
      version at the canonical name, so ``./run_pipeline.sh`` keeps working
      unchanged and the previous version stays available to diff against.

    Returns the path written, or None when nothing was written.

    Args:
        config_path: The experiment's ``friendchip_config.json``; the script is
            written into the same directory and names this path in its commands.
        pixi_manifest: The ``pixi.toml`` the commands pass to ``--manifest-path``;
            ``None`` looks it up (``PIXI_PROJECT_MANIFEST``, else the nearest one
            above this package) and writes a placeholder if none is found.
        replace_edited: Replace a hand-edited or undigested script, keeping it as
            ``run_pipeline.sh.old`` (see above); ``False`` leaves such a script
            alone.
    """
    config_path = Path(config_path).expanduser().resolve()
    script_path = config_path.parent / PIPELINE_SCRIPT_NAME
    existing_text: str | None = None
    if script_path.exists():
        try:
            existing_text = script_path.read_text(encoding="utf-8")
        except OSError:
            return None  # unreadable (permissions / dead mount) — leave it alone

    if pixi_manifest is None:
        pixi_manifest = _find_pixi_manifest()
    manifest_str = str(pixi_manifest) if pixi_manifest else "/path/to/FriendChip/pixi.toml"
    config_str = str(config_path)
    source_dir = str(config_path.parent)
    timestamp = utc_now_iso()

    config_q = shlex.quote(config_str)
    manifest_q = shlex.quote(manifest_str)
    # An install this account cannot write (a shared one) is run as it is, with the
    # pixi it ships: the account may have none of its own. On any other
    # install both are empty and the script is what it always was.
    run_flags = "".join(f"{flag} " for flag in pixi_run_flags(pixi_manifest))
    prefix = shared_prefix(pixi_manifest.parent) if pixi_manifest and run_flags else None
    shared_path = (
        "\n# A shared FriendChip install: use the pixi it ships.\n"
        f'PATH={shlex.quote(str(prefix / "bin"))}:"$PATH"\n' if prefix else ""
    )
    script_path_q = shlex.quote(str(script_path))

    body = f"""\
#
# HOW TO RUN
# ----------
# 1. Complete the manual steps below in order (they require the webapp
#    or visual inspection before the automated job can proceed).
#
# 2. Run the automated job (takes hours — keep it alive across a disconnect).
#    This script is generated with executable permissions, so just run it:
#      {script_path_q}
#
#    If you get "Permission denied" (the executable bit can be dropped on some
#    network/SMB mounts), use either of these instead:
#      bash {script_path_q}
#      chmod +x {script_path_q}   # then run it as above
#
#    Prefer tmux or screen: you can reattach to watch the live progress bars
#    and intervene. nohup also works — the whole process tree (pixi → python →
#    worker processes) survives a hangup — but it loses the live view (output goes
#    to a log file as escape-sequence noise) and you cannot reattach:
#      nohup {script_path_q} > pipeline.log 2>&1 &
#    On a cluster/box with systemd `KillUserProcesses=yes`, logout kills the
#    job regardless of tmux/nohup — run `loginctl enable-linger $USER` once.
# ─────────────────────────────────────────────────────────────────────────────

set -euo pipefail

CONFIG={config_q}
MANIFEST={manifest_q}
{shared_path}
# ── Manual steps — run these before submitting the automated job ──────────────
# These require webapp configuration or visual inspection; they cannot run
# unattended.  Work through them in order, then run this script.
#
# 1. Export TIFFs (configure position/frame selection in webapp first):
#    pixi run {run_flags}--manifest-path "$MANIFEST" -e bioio friendchip bio2tiff  --config "$CONFIG"
#
# 2. Set crop and stabilisation rectangles in the webapp (Crop/Stabilisation tab).
#    Crop/stabilisation is applied on-the-fly from the config — no separate step needed.
#
# 3. Denoise:
#    pixi run {run_flags}--manifest-path "$MANIFEST" -e bioio friendchip denoising --config "$CONFIG"
#
# 4. Generate preview movies and inspect the result before continuing:
#    pixi run {run_flags}--manifest-path "$MANIFEST" -e bioio friendchip movies    --config "$CONFIG"

# ── Automated job ────────────────────────────────────────────────────────
{_automated_block(run_flags)}"""

    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    script = (
        "#!/usr/bin/env bash\n"
        f"# {'─' * 77}\n"
        f"# FriendChip pipeline  ·  {PIPELINE_SCRIPT_NAME}\n"
        f"# Generated : {timestamp}\n"
        f"# Experiment: {source_dir}\n"
        f"# Config    : {config_str}\n"
        f"# Body-SHA256: {digest}\n"
        f"# {'─' * 77}\n"
        f"{_SCRIPT_BODY_MARKER}"
        f"{body}"
    )

    if existing_text is not None:
        recorded = re.search(r"^# Body-SHA256: ([0-9a-f]{64})$", existing_text, re.M)
        on_disk = _script_body_digest(existing_text)
        if recorded and recorded.group(1) == on_disk:
            if on_disk == digest:
                return None  # ours, untouched, already current
            # Ours, untouched, and out of date → refresh in place.
        elif not replace_edited:
            return None  # user-owned; only an explicit migrate may replace it
        else:
            # Explicitly asked to replace: keep the previous version next to it so
            # `diff run_pipeline.sh.old run_pipeline.sh` shows what changed.
            # Same promise, same refusal: this branch exists only
            # because the user asked to REPLACE a script they had edited by hand,
            # and the copy beside it is the whole reason that is acceptable.
            backup = script_path.with_name(script_path.name + ".old")
            try:
                backup.write_text(existing_text, encoding="utf-8")
            except OSError as exc:
                raise RuntimeError(
                    f"Refusing to replace {script_path.name}: its backup "
                    f"{backup.name} could not be written ({exc}). Your edited "
                    f"script is untouched."
                ) from exc

    save_text_atomic(script_path, script, mode=0o755)
    return script_path
