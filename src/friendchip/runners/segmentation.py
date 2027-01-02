from __future__ import annotations

import functools
import gc
import hashlib
import json
import logging
import os
import re
import time
import warnings
from collections import Counter, deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

from friendchip.absent_channels import OMNIPOSE_DIR_SUFFIX
from friendchip.config.adapters import source_directory
from friendchip.config.store import (
    DEFAULT_CONFIG_FILENAME,
    DEFAULT_PIXEL_SIZE_UM,
    anchor_path,
)
from friendchip.image.channels import (
    DERIVATION_SOURCE_FAMILY,
    DERIVATION_TARGET_FAMILY,
    NONFLUOR_CHANNEL,
    DerivationChannels,
    derivation_channels,
    fluorophore_words,
    image_folder,
    is_nonfluor_channel,
    is_phase_channel,
)
from friendchip.image.channels import channel_has_no_strain as _channel_has_no_strain
from friendchip.image.channels import declared_for_position as _declared_for_position
from friendchip.image.channels import position_pair as _position_pair
from friendchip.io.discovery import is_real_data_file
from friendchip.io.model_store import (
    ZENODO_MODELS,
    ModelUnavailable,
    cached_model,
    fetch_latest,
)
from friendchip.io.splits import VERIFICATIONS_DIR_NAME
from friendchip.runners._helpers import (
    CONFIG_CHOICES,
    DENOISED_NOT_QUANTITATIVE,
    LEGACY_CROPPED_TIFF_DIR,
    MIN_CORROBORATED_CELLS,
    SEGMENTATION_BUDGET,
    SEGMENTATION_DIR_NAME,
    ConfigRefusedError,
    DenoisedSourceMissing,
    GpuExecutionPlan,
    ProgressCallback,
    ResumeDecision,
    _apply_shift_and_crop,
    _apply_worker_caps,
    _as_exported,
    _crop_roi_from_config,
    _effective_cpu_count,
    _emit,
    _filter_by_frame_range,
    _frame_number_from_name,  # re-exported for tests
    _give_torch_the_cores,
    _list_tiff_files,
    _load_image,
    _load_stab_shifts,
    _parse_frame_range,  # noqa: F401 — re-exported for tests
    _parse_position_index,
    _plan_gpu_execution,
    _position_frame_shape,
    _read_stab_shifts_cached,
    _resolve_backend,
    _resolve_channels,
    _resolve_choice,
    _resolve_frame_range_for_position,
    _resolve_pixel_size_um,
    _resolve_positions,
    _rotation_from_config,
    _rotation_record,
    _section,
    _shift_for_frame,
    _stab_rect_from_config,
    _stab_shifts_from_config,
    _test_reduce_positions,
    _tiff_root,
    config_switch,
    crop_stab_geometry_refusal,
    denoised_fluorescence_channels,
    denoised_geometry_refusal,
    find_denoised_root,
    fluorescence_is_expression,
    force_recompute,
    frame_runs,
    job_is_complete,
    job_manifest_path,
    log_resume_decision,
    manifest_contradicts_disk,
    name_list,
    nonfluorescent_strain,
    nonfluorescent_strain_refusal,
    not_acquired_frames,
    phase_frame_numbers,
    presence_window,
    quoted_false_sets_read,
    raw_tiffs_refusal,
    report_job_progress,
    reporter_channels,
    restore_export_contrast,
    run_jobs_parallel,
    save_tiff_atomic,
    sheet_channel_declaration,
    source_position,
    strains_without_channel,
    uses_legacy_cropped_tree,
    without_position_prefix,
    write_job_manifest,
)
from friendchip.stages.base import ResumePreview, StageResult

logger = logging.getLogger("friendchip.segmentation")

# Compute budget (GPU/RAM per-job constants) lives in _helpers.SEGMENTATION_BUDGET —
# the single calibration table shared with tracking; _plan_gpu_execution consumes it.


_NOISY_OMNIPOSE_PATTERNS = (
    "normalizing each tile separately",
    "no cell pixels found",
)

_original_getLogger = logging.getLogger


#: Does a re-run of this stage SKIP work that is already complete? Read by
#: ``friendchip plan``; declared, not inferred by symbol grep. Kept honest
#: by a rule in the maintainers' test suite.
RESUMES_WORK = True

#: How many redo reasons ``preview_resume`` returns — a summary line, not a log.
_PREVIEW_REASON_SAMPLE = 3


class _SuppressMessagesFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage().lower()
        except Exception:  # noqa: BLE001 - besteffort
            message = str(record.msg).lower()
        return not any(p in message for p in _NOISY_OMNIPOSE_PATTERNS)


_omnipose_filter: _SuppressMessagesFilter | None = None


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------


def _resolve_seg_config(config: Mapping[str, Any]) -> tuple[bool, bool]:
    """Return (derive_gfp_from_phase, use_denoised).

    Both through `config_switch`: a quoted ``"false"`` raises
    `ValueError` naming the key, which `_segmentation_switch_refusal` turns into
    the stage's refusal before anything is read.
    """
    derive_gfp = config_switch(
        config, "segmentation.derive_gfp_from_phase", default=False
    ) and not fluorescence_is_expression(config)
    use_denoised = config_switch(config, "segmentation.use_denoised", default=False)
    # A strain with no colour has masks only through the derivation.
    return derive_gfp or nonfluorescent_strain(config), use_denoised


def _segmentation_switch_refusal(config: Mapping[str, Any]) -> str | None:
    """Why the stage's true/false keys refuse the run, or `None`.

    Every switch this stage reads, resolved once up front by `_resolve_source_mode`,
    the door run, the preview and verify share, so none of them reads a quoted
    ``"false"`` as on and the later reads cannot raise. The Omnipose models and
    numbers are held to their rule here too (`omnipose_setting_refusal`).
    """
    try:
        _resolve_seg_config(config)
        config_switch(config, "segmentation.derive_mcherry_from_phase", default=True)
        refusal = nonfluorescent_strain_refusal(config)
    except ValueError as exc:
        return str(exc)
    return refusal or omnipose_setting_refusal(config)


def _reporters_only_refusal(config: Mapping[str, Any]) -> str | None:
    """Why a ``channels.selected`` of reporters only refuses the run, or `None`.

    Under ``acquisition.fluorescence_is_expression`` `_resolve_channels` drops every
    reporter. The empty list that leaves reads as no selection at all in the folder
    listings here, which take every channel folder, so a reporter was segmented as a
    strain. Asked by `_resolve_source_mode`, before any listing.
    """
    if _resolve_channels(config):
        return None
    reporters = reporter_channels(config)
    if not reporters:
        return None
    return (
        "channels.selected holds only reporters under "
        f"acquisition.fluorescence_is_expression ({', '.join(reporters)}), which are "
        "measured and never segmented: no channel is left to segment. Add Phase to "
        "channels.selected."
    )


def _derive_mcherry_enabled(config: Mapping[str, Any]) -> bool:
    """``segmentation.derive_mcherry_from_phase`` — both channels from the Phase geometry.

    Only meaningful together with ``derive_gfp_from_phase``: the assignment is one
    decision per Phase cell, so a run that segments GFP directly keeps Omnipose's
    mCherry masks too.
    """
    derive_gfp, _ = _resolve_seg_config(config)
    # One marker decides both strains' cells, so both take the Phase outlines.
    return derive_gfp and (
        nonfluorescent_strain(config)
        or config_switch(config, "segmentation.derive_mcherry_from_phase", default=True)
    )


def _derives_gfp(config: Mapping[str, Any]) -> bool:
    """Whether the GFP-family channel is derived from Phase (``derive_gfp_from_phase``):
    the only mode in which Omnipose's red masks are evidence for anything."""
    return _resolve_seg_config(config)[0]


def _gfp_evidence_enabled(config: Mapping[str, Any]) -> bool:
    """Whether the derivation target (green family) is ALSO segmented by Omnipose, into
    ``<channel>_omnipose``, as evidence for the identity rule. Only the
    ``validated`` rule reads it; ``mask_only`` and ``plane`` are left as they were."""
    return (
        _derives_gfp(config)
        and _resolve_gfp_derivation_config(config)["identity_rule"] == "validated"
    )


def _gfp_evidence_here(
    config: Mapping[str, Any],
    declared: Mapping[int, tuple[str, ...]],
    pos: str,
    pair: DerivationChannels,
) -> bool:
    """`_gfp_evidence_enabled` at THIS position: the pair is complete and the red
    partner is not declared absent here (with no partner every Phase cell is
    the one strain and nothing is decided, so no evidence is segmented). The one
    question `_process_position`, `_derivation_call`, `preview_resume` and the
    verifier ask ([INV-11])."""
    return (
        _gfp_evidence_enabled(config)
        and pair.complete
        and not _channel_has_no_strain(declared, pos, pair.source or "")
    )


def _evidence_twin(
    channel: str, config: Mapping[str, Any], pair: DerivationChannels
) -> bool:
    """The derivation's source channel when the red channel is NOT derived itself
    (``derive_mcherry_from_phase`` false): Omnipose's masks are tracked AND the
    derivation's evidence, and the two need different cleaning.

    The evidence is ``<channel>_omnipose``, uncleaned; the tracked ``<channel>`` is a
    cleaned copy written beside it. Every other channel, and the default mode, has one
    directory per channel as before.
    """
    return (
        pair.complete
        and channel == pair.source
        and _derives_gfp(config)
        and not _derive_mcherry_enabled(config)
    )


def _derivation_candidates(
    config: Mapping[str, Any], at_hand: Iterable[str]
) -> list[str]:
    """The channel set the derivation's pair is resolved over: ``channels.selected``,
    or the channels at hand when nothing is selected."""
    return _resolve_channels(config) or list(at_hand)


def _derivation_pair(
    config: Mapping[str, Any], at_hand: Iterable[str]
) -> DerivationChannels:
    """The derivation's target (green-family) and source (red-family) channels.

    Keyed on the spectral family, never on the word a user chose (a run
    declaring FITC as "Green" and mCherry as "Red" segmented both directly, rc=0,
    no warning). Resolved over ``channels.selected``; with nothing selected, over
    the channel directories at hand — the set run, preview and verify iterate
    ([INV-11]). One door: `image.channels.derivation_channels`.
    """
    return derivation_channels(config, _derivation_candidates(config, at_hand))


def _omnipose_dir_name(
    channel: str, config: Mapping[str, Any], pair: DerivationChannels
) -> str:
    """Directory Omnipose's masks for ``channel`` live in: the channel's own, unless
    it is the derivation's source and GFP is derived — then ``<channel>_omnipose``,
    the evidence the derivation reads (uncleaned). When the red channel is
    derived too the channel's own directory holds the derived masks; when it is not,
    it holds a cleaned copy of Omnipose's (`_evidence_twin`). Only when
    the pair is complete: with no target nothing is derived, and the channel's own
    directory would be left empty.

    The derivation TARGET's Omnipose masks are evidence too when the validated rule
    reads GFP evidence (`_gfp_evidence_enabled`): ``<target>_omnipose``,
    uncleaned, never tracked; the target's own directory holds the derived masks."""
    if (
        pair.complete
        and _derives_gfp(config)
        and (
            channel == pair.source
            or (channel == pair.target and _gfp_evidence_enabled(config))
        )
    ):
        return f"{channel}{OMNIPOSE_DIR_SUFFIX}"
    return channel


def _is_evidence_dir(
    channel: str, config: Mapping[str, Any], pair: DerivationChannels
) -> bool:
    """Whether Omnipose's masks for ``channel`` are the derivation's evidence only
    (``<channel>_omnipose``), never tracked. Those keep the cells touching the frame
    edge: the derivation asks "is this Phase cell red?" of them, and a fluorescence
    mask is fatter than its Phase cell, so boundary cleaning deleted a red cell's
    mask while its Phase cell survived, and the rule called that cell GFP.
    """
    return _omnipose_dir_name(channel, config, pair) != channel


def _migratable_omnipose_dir(
    output_root: Path,
    pos: str,
    channel: str,
    config: Mapping[str, Any],
    pair: DerivationChannels,
) -> Path | None:
    """The directory ``_migrate_omnipose_dir`` would rename, or ``None`` for nothing.

    Read-only, and the one door for the question, because ``preview_resume`` has to
    ASK it without answering it: ``run()`` migrates and then resumes from the moved
    manifest, so a preview that looked only at ``<channel>_omnipose`` reported
    "redo" for a channel the run never re-segments.
    """
    omni = _omnipose_dir_name(channel, config, pair)
    if omni == channel or channel != pair.source:
        # The target's own directory holds DERIVED masks, never Omnipose's to move
        # (its GFP evidence is new with the reconciled identity rule; there is
        # nothing older to carry over).
        return None
    if _evidence_twin(channel, config, pair):
        # Its <channel>/ holds CLEANED masks that tracking reads: moving it would hand
        # the derivation cleaned evidence and take tracking's input away. A directory
        # written before the uncleaned-evidence fix stays put and reads as
        # redo (no evidence yet).
        return None
    old_dir = output_root / pos / channel
    new_dir = output_root / pos / omni
    if new_dir.exists() or not old_dir.is_dir():
        return None
    return old_dir if _manifest_names_channel(old_dir, channel) else None


def _manifest_names_channel(directory: Path, channel: str) -> bool:
    """Whether ``directory`` holds a segmentation ``_job.json`` recorded for ``channel``.

    The one reading of that record for "is this Omnipose's output for this channel":
    the migration (`_migratable_omnipose_dir`) and the orphan cleanup
    (`_remove_orphaned_evidence_dir`) both ask it. No record, or an unreadable one,
    is False."""
    manifest = job_manifest_path(directory)
    if not manifest.exists():
        return False
    try:
        rec = json.loads(manifest.read_text())
    except (OSError, ValueError):
        return False
    extra_channel = (rec.get("extra") or {}).get("channel")
    return extra_channel == channel or str(rec.get("job", "")).endswith(f"/{channel}")


def _omnipose_resume_dir(
    output_root: Path,
    pos: str,
    channel: str,
    config: Mapping[str, Any],
    pair: DerivationChannels,
) -> Path:
    """The directory whose ``_job.json`` decides this channel's resume.

    After ``run()``'s migration that is always ``<channel>_omnipose``; BEFORE it,
    for a channel not yet moved, it is the old channel directory the rename will
    carry over. Preview must read the same record run will.
    """
    old_dir = _migratable_omnipose_dir(output_root, pos, channel, config, pair)
    if old_dir is not None:
        return old_dir
    return output_root / pos / _omnipose_dir_name(channel, config, pair)


def _mask_job_dirs(
    output_root: Path,
    pos: str,
    channel: str,
    config: Mapping[str, Any],
    pair: DerivationChannels,
) -> list[tuple[Path, bool]]:
    """``(directory, evidence)`` for every directory this channel's segmentation job
    writes and records: one, or for `_evidence_twin` two, the evidence first. The ONE
    list run, plan and verify iterate ([INV-11])."""
    if _evidence_twin(channel, config, pair):
        return [
            (output_root / pos / _omnipose_dir_name(channel, config, pair), True),
            (output_root / pos / channel, False),
        ]
    return [
        (
            _omnipose_resume_dir(output_root, pos, channel, config, pair),
            _is_evidence_dir(channel, config, pair),
        )
    ]


def _segmentation_resume_decision(
    output_root: Path,
    pos: str,
    channel: str,
    config: Mapping[str, Any],
    pair: DerivationChannels,
    *,
    files: list[Path],
    apply_transform: bool,
    force: bool,
) -> ResumeDecision:
    """May this channel be skipped? Every directory it writes must hold a complete
    record of ITS OWN params ([INV-21]); run and `preview_resume` share this."""
    dirs = _mask_job_dirs(output_root, pos, channel, config, pair)
    decision = ResumeDecision(True, "no directory")
    for directory, evidence in dirs:
        decision = job_is_complete(
            directory,
            inputs=files,
            params=_segmentation_job_params(
                config, pos, channel, apply_transform=apply_transform, evidence=evidence
            ),
            check_inputs=True,
            owns_dir=False,
            force=force,
        )
        if not decision.complete:
            reason = (
                decision.reason
                if len(dirs) == 1
                else f"{directory.name}/: {decision.reason}"
            )
            return ResumeDecision(False, reason)
    return decision


def _migrate_omnipose_dir(
    output_root: Path,
    pos: str,
    channel: str,
    config: Mapping[str, Any],
    pair: DerivationChannels,
) -> None:
    """Move an mCherry directory holding Omnipose's masks (its ``_job.json`` names the
    channel) to ``<channel>_omnipose`` the first time the derived mode runs, so the
    already-segmented positions of an experiment resume instead of re-segmenting."""
    old_dir = _migratable_omnipose_dir(output_root, pos, channel, config, pair)
    if old_dir is None:
        return
    omni = _omnipose_dir_name(channel, config, pair)
    old_dir.rename(output_root / pos / omni)
    logger.info(
        "%s/%s: Omnipose masks moved to %s/ (mCherry is derived from Phase)",
        pos,
        channel,
        omni,
    )


def _resolve_gfp_derivation_config(config: Mapping[str, Any]) -> dict[str, Any]:
    seg = _section(config, "segmentation")
    raw = seg.get("gfp_derivation", {})
    if not isinstance(raw, Mapping):
        raw = {}
    # One switch. "validated" runs the mask-majority call and the calibrated-dominance
    # ratio pass with the GFP evidence, and no restore pass any more; its
    # score is in the config default's comment. "mask_only" is mask coverage alone
    # (not the Applet's rule), kept for the comparison. The retired toggles (`intensity_verify`,
    # `ratio_verify`, `overlap_threshold`, `mcherry_percentile_threshold`) and
    # `ratio_threshold` (raw bar, 0.5) are REMOVED keys: never read here, or a
    # config written before the change silently reinstates an unvalidated rule.
    # `friendchip migrate` prunes them (a deliberate both-off becomes "mask_only").
    rule = _resolve_choice(
        raw.get("identity_rule"),
        IDENTITY_RULES,
        "validated",
        setting="segmentation.gfp_derivation.identity_rule",
    )
    if nonfluorescent_strain(config):
        # Every configurable rule compares two colours; there is one.
        rule = SINGLE_MARKER_RULE
    validated = rule == "validated"
    floor = raw.get("plane_floor")
    corroborated = raw.get("min_corroborated_cells")
    return {
        "identity_rule": rule,
        "overlap_threshold": OVERLAP_CONFIRMED,
        # The restore pass (A1) is gone: `validated` reads the mCherry image
        # through its ratio pass alone. False here moves every validated record once,
        # with the GFP evidence that moves it anyway. True makes the derivation read
        # the marker's image, which the one-marker rule asks beside its mask.
        "intensity_verify": rule == SINGLE_MARKER_RULE,
        "mcherry_percentile": MCHERRY_RESTORE_PERCENTILE,
        "ratio_verify": validated,
        "ratio_threshold": float(raw.get("calibrated_ratio_threshold", 0.75)),
        # plane only; `is not None` because 0 is a legitimate (if unwise) floor
        "plane_floor": float(floor) if floor is not None else PLANE_FLOOR,
        "min_corroborated_cells": (
            int(corroborated) if corroborated is not None else MIN_CORROBORATED_CELLS
        ),
    }


def _find_denoised_root(config: Mapping[str, Any], source_dir: Path) -> Path | None:
    """The denoised TIFF root ``use_denoised`` reads, or None for the raw frames.

    `_helpers.find_denoised_root`, strict: the CONFIGURED method's set or nothing,
    raising `DenoisedSourceMissing` rather than reading a different method's frames. One door with movies and optical_flow.
    """
    return find_denoised_root(config, source_dir, strict=True)


# ---------------------------------------------------------------------------
# Image loading and transformation
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# GPU detection and Omnipose segmentation (all heavy imports lazy)
# ---------------------------------------------------------------------------


#: The built-in networks `segmentation.omnipose.model_phase` and
#: ``model_fluorescence`` accept by name: Omnipose's two-channel 2D
#: networks with a boundary output, its ``C2_BD_MODELS``, the shape this stage's
#: evaluation was written for. Its other names are Cellpose networks, a 3D plant
#: network and an affinity network. Listed here because the page and `verify` read
#: the key in an environment without Omnipose, and because Omnipose turns a name it
#: does not know into ``cyto`` without an error.
OMNIPOSE_BUILTIN_MODELS: tuple[str, ...] = (
    "bact_phase_omni",
    "bact_fluor_omni",
    "worm_omni",
    "worm_bact_omni",
    "worm_high_res_omni",
    "cyto2_omni",
)


#: Models of other authors, offered by name and downloaded from Zenodo in their latest
#: version (`io.model_store`).
OMNIPOSE_DOWNLOADED_MODELS: tuple[str, ...] = tuple(ZENODO_MODELS)


def _resolve_model_name(channel: str) -> str:
    """The network a channel's role runs with when no model key names another."""
    return "bact_phase_omni" if is_phase_channel(channel) else "bact_fluor_omni"


#: The `segmentation.omnipose` keys that name a network, for Phase and for
#: fluorescence.
OMNIPOSE_MODEL_KEYS = ("model_phase", "model_fluorescence")


def _omnipose_block(config: Mapping[str, Any]) -> Mapping[str, Any]:
    raw = _section(config, "segmentation").get("omnipose")
    return raw if isinstance(raw, Mapping) else {}


def _omnipose_model_setting(config: Mapping[str, Any], key: str) -> str:
    """``segmentation.omnipose.<key>`` as a built-in name or an absolute file path.

    ``""`` when unset. A relative path is read from the config file's own folder
    ([INV-02]: the source directory), never the cwd. Raises `ConfigRefusedError` for
    anything that names neither a built-in network nor a readable file.
    """
    value = _omnipose_block(config).get(key)
    if value is None:
        return ""
    setting = f"segmentation.omnipose.{key}"
    if not isinstance(value, str):
        raise ConfigRefusedError(
            f"{setting} = {value!r} is not a model name or a path to a model file."
        )
    name = value.strip()
    if not name or name in (*OMNIPOSE_BUILTIN_MODELS, *OMNIPOSE_DOWNLOADED_MODELS):
        return name
    config_dir = Path(source_directory(config) or "/")
    path = anchor_path(name, config_dir / DEFAULT_CONFIG_FILENAME)
    if not (os.path.isfile(path) and os.access(path, os.R_OK)):
        raise ConfigRefusedError(
            f"{setting} = {value!r} is neither a built-in Omnipose model "
            f"({', '.join((*OMNIPOSE_BUILTIN_MODELS, *OMNIPOSE_DOWNLOADED_MODELS))}) "
            "nor a model file that can be "
            f"read (looked for {path}; a relative path starts at the folder "
            "holding friendchip_config.json)."
        )
    return str(path)


def _omnipose_model(config: Mapping[str, Any], channel: str) -> str:
    """The network ``channel`` runs with: a built-in name, or a model file's path.

    The role's key, for a channel `segmentation.omnipose.channels` covers; the role's
    built-in for any other channel and for an unset key.
    """
    built_in = _resolve_model_name(channel)
    if not _omnipose_applies_to(config, channel):
        return built_in
    key = "model_phase" if is_phase_channel(channel) else "model_fluorescence"
    return _omnipose_model_setting(config, key) or built_in


def _unused_omnipose_models(config: Mapping[str, Any]) -> str | None:
    """A note naming each model key that reaches no channel, or `None`.

    ``segmentation.omnipose.channels`` scopes the model keys as it scopes the others
    and names Phase alone by default, so a ``model_fluorescence`` set on its own
    changes nothing. Said, because the masks look the same either way.
    """
    covered = _omnipose_channels(config)
    reached = {
        "model_phase": any(is_phase_channel(c) for c in covered),
        "model_fluorescence": any(not is_phase_channel(c) for c in covered),
    }
    unused = [
        f"segmentation.omnipose.{key}"
        for key, in_use in reached.items()
        if not in_use and _omnipose_model_setting(config, key)
    ]
    if not unused:
        return None
    return (
        f"{' and '.join(unused)} is set but changes nothing: "
        f"segmentation.omnipose.channels covers only {', '.join(covered)}. Add the "
        "channel the model is for."
    )


def _model_files_in_use(config: Mapping[str, Any]) -> str | None:
    """A line naming each model file that a channel is segmented with, or `None`.

    The counterpart of `_unused_omnipose_models`: a model of the user's own changes
    every mask, so the run says that it is in use.
    """
    covered = _omnipose_channels(config)
    used = []
    for key, phase in (("model_phase", True), ("model_fluorescence", False)):
        model = _omnipose_model_setting(config, key)
        channels = [c for c in covered if is_phase_channel(c) == phase]
        if not channels or not model or model in OMNIPOSE_BUILTIN_MODELS:
            continue
        if model in OMNIPOSE_DOWNLOADED_MODELS:
            # Fetched here, on the driver, so that every worker loads one file.
            said = f"with the model {model}. {fetch_latest(model)[1]}"
        else:
            said = f"with the model file {model}."
        used.append(f"Omnipose segments {', '.join(channels)} {said}")
    return " ".join(used) or None


@functools.lru_cache(maxsize=16)
def _file_digest(path: str, _stamp: tuple[int, int]) -> str:
    """sha256 of the file at ``path``; its size and time only key the cache."""
    with open(path, "rb") as handle:
        return "sha256:" + hashlib.file_digest(handle, "sha256").hexdigest()


def _omnipose_model_record(model: str) -> str:
    """What the resume record says of ``model``: a built-in's name, a file's content.

    Never a file's path, so a retrained file at the same path segments again and an
    unchanged one that moved with its experiment does not.
    """
    if model in OMNIPOSE_BUILTIN_MODELS:
        return model
    if model in OMNIPOSE_DOWNLOADED_MODELS:
        # By its content too: a newer version on Zenodo segments again.
        here = cached_model(model)
        if here is None:
            return model
        model = str(here)
    stat = os.stat(model)
    return _file_digest(model, (stat.st_size, stat.st_mtime_ns))


def _load_omnipose_model(model: str, *, use_gpu: bool) -> Any:
    """Omnipose's network for ``model``, a built-in name or a model file's path.

    Omnipose sizes a built-in from its name. For a file it must be told the number of
    input channels and output classes, and neither is in the file but as the shape of
    the first and last layers, so they are read there.
    """
    from cellpose_omni import models  # ty: ignore[import-not-found]

    if model in OMNIPOSE_BUILTIN_MODELS:
        return models.CellposeModel(gpu=use_gpu, model_type=model)
    if model in OMNIPOSE_DOWNLOADED_MODELS:
        # The run fetched the latest before its workers started; a preview fetches here.
        model = str(cached_model(model) or fetch_latest(model)[0])
    import torch  # ty: ignore[import-not-found]

    try:
        state = torch.load(model, map_location="cpu", weights_only=True)
        n_inputs = int(
            state["downsample.down.res_down_0.conv.conv_0.0.weight"].shape[0]
        )
        output = state["output.2.weight"]
        if output.ndim != 4:
            raise ValueError("it is not a 2D network")
        return models.CellposeModel(
            gpu=use_gpu,
            pretrained_model=model,
            net_avg=False,
            nchan=n_inputs,
            # Omnipose adds one for the second flow component.
            nclasses=int(output.shape[0]) - 1,
        )
    except Exception as exc:
        raise RuntimeError(
            f"the model file {model} could not be loaded as an Omnipose network "
            f"({type(exc).__name__}: {exc})"
        ) from exc


def _detect_gpu() -> bool:
    try:
        from omnipose.gpu import use_gpu  # ty: ignore[import-not-found]

        result = use_gpu()
        return bool(result[1]) if isinstance(result, tuple) else bool(result)
    except (ImportError, RuntimeError, AttributeError):
        pass
    try:
        import torch  # ty: ignore[import-not-found]

        if torch.cuda.is_available():
            return True
        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return True
    except (ImportError, AttributeError):
        pass
    return False


#: Omnipose's smallest object, an AREA in pixels (its ``min_size``): an object under
#: it is dropped. A pixel value tuned on images at 0.13 um per pixel; no stage scales
#: it by the pixel size. The default of
#: `segmentation.omnipose.min_size`.
OMNIPOSE_MIN_SIZE_PX = 30

#: `segmentation.omnipose` — the eval knobs that shape the Phase masks, and the values
#: every run used before they were keys (2026-09-07). The resume record folds
#: them in ONLY when they differ from these, so every manifest written before the key
#: existed stays valid; see `_segmentation_job_params`.
#:
#: ``presmooth_sigma`` (2026-09-25) is a Gaussian blur in pixels applied to
#: the Omnipose INPUT only, before ``normalize99``. 0 = no filter call at all, the
#: historic behaviour. It is recorded only when non-zero, so a config that already
#: set the other two keys (an experiment of 2026-09-03: -4 / untiled) keeps its
#: manifests.
#:
#: ``min_size`` and ``flow_threshold`` are Omnipose's own two settings of those names,
#: fixed at these values until they became keys; recorded, like the blur,
#: only away from them.
OMNIPOSE_DEFAULTS: dict[str, Any] = {
    "mask_threshold": -2.0,
    "tile": True,
    "presmooth_sigma": 0.0,
    "min_size": OMNIPOSE_MIN_SIZE_PX,
    "flow_threshold": 0.0,
}

#: The two a record that names any of them always holds, at their defaults too, as it
#: did when they were the only ones.
_OMNIPOSE_ALWAYS_RECORDED = ("mask_threshold", "tile")

#: Bounds for `presmooth_sigma`. Above ~1 px one microscope's masks already degrade (merges
#: +21% at 1.0), so 3 is a sanity ceiling, not a recommendation.
PRESMOOTH_SIGMA_MAX = 3.0

# The whole-field label below: 20260903 Pos05/Pos11.
#: `segmentation.omnipose.channels` — the channels the pair above is applied to; every
#: other channel Omnipose segments runs at `OMNIPOSE_DEFAULTS`. Phase only, because that
#: is the only model the dropout sweep evaluated: applied to `bact_fluor_omni`
#: as well, -4 / untiled made the mCherry pass emit ONE label covering the whole field
#: on an empty mCherry frame, and the mask-majority rule then called every Phase cell
#: mCherry on that frame (two positions of one experiment, 398 frames).
OMNIPOSE_DEFAULT_CHANNELS: tuple[str, ...] = ("Phase",)

#: A label covering more than this fraction of the field is not a cell, whatever
#: Omnipose says — it is the fluorescence model masking an empty frame or
#: the Phase model masking an empty chamber (`mask_threshold` -5). Dropped
#: before the masks are saved AND when the derivation reads them back, so masks
#: already on disk are covered without re-running Omnipose. A confluent chamber
#: is ~1000 cells of ~150 px each in a ~200k px field: one label at a quarter of
#: the field is ~300 merged cells, which nothing legitimate produces.
FIELD_LABEL_MAX_FRACTION = 0.25

#: The border Omnipose's edge cleaning reads, a LENGTH in pixels (its
#: ``boundary_thickness``): a tracked mask with any pixel inside it is removed. A
#: pixel value tuned on images at 0.13 um per pixel; no stage scales it by the pixel
#: size.
BOUNDARY_THICKNESS_PX = 3


def _small_unsigned(mask: Any) -> bool:
    """Whether ``mask`` is an unsigned label image of 16 bits or fewer: the masks the
    stage saves, and the only ones the lookup tables below serve."""
    return (
        isinstance(mask, np.ndarray)
        and mask.dtype.kind == "u"
        and mask.dtype.itemsize <= 2
    )


def _in_labels(mask: np.ndarray, labels: Any) -> np.ndarray:
    """``np.isin(mask, labels)``, by one lookup table where ``mask`` is
    `_small_unsigned` and the labels are integers; numpy's own call otherwise."""
    wanted = np.asarray(labels)
    if not _small_unsigned(mask) or wanted.dtype.kind not in "ui":
        return np.isin(mask, labels)
    top = int(np.iinfo(mask.dtype).max)
    table = np.zeros(top + 1, dtype=bool)
    # A label the mask's type cannot hold is in no pixel.
    table[wanted[(wanted >= 0) & (wanted <= top)]] = True
    return table[mask]


class _LabelCounts:
    """One label image's pixels per label, counted once and shared by the reads of
    a frame: which labels are present, a per-label mean, a per-label area.

    Each answer is the array ``np.unique`` / ``scipy.ndimage.mean`` / ``np.bincount``
    gave, bit for bit: the mean is scipy's own two counts and its division, without
    its repeated passes over the labels. A mask that is not `_small_unsigned`, or
    is empty, is handed to those calls as before. The mask must not be
    written to while this is in use.
    """

    __slots__ = ("counts", "flat", "mask")

    def __init__(self, mask: np.ndarray) -> None:
        self.mask = mask
        self.flat: np.ndarray | None = None
        self.counts: np.ndarray | None = None
        if _small_unsigned(mask) and mask.size:
            self.flat = mask.ravel().astype(np.intp, copy=False)
            self.counts = np.bincount(self.flat)

    def present(self) -> np.ndarray:
        """``np.unique(mask)``: every value the mask holds, ascending, in its dtype."""
        if self.counts is None:
            return np.unique(self.mask)
        return np.flatnonzero(self.counts).astype(self.mask.dtype)

    def areas(self, index: np.ndarray) -> np.ndarray:
        """``np.bincount(mask.ravel())[index]``: the pixels of each label."""
        if self.counts is None:
            return np.bincount(self.mask.ravel())[index]
        return self.counts[index]

    def mean(self, values: np.ndarray, index: Any) -> Any:
        """``scipy.ndimage.mean(values, labels=mask, index=index)``."""
        if (
            self.counts is not None
            and self.flat is not None
            and isinstance(values, np.ndarray)
            and values.shape == self.mask.shape
            and values.dtype.kind in "buif"
            and not np.isscalar(index)
            and index is not None
        ):
            idx = np.asanyarray(index, np.int_)
            if idx.ndim and bool(((idx >= 0) & (idx < self.counts.size)).all()):
                sums = np.bincount(self.flat, weights=values.ravel())
                return sums[idx] / self.counts[idx].astype(np.float64)
        from scipy import ndimage as ndi

        return ndi.mean(values, labels=self.mask, index=index)


def _drop_field_labels(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """Zero every label covering > `FIELD_LABEL_MAX_FRACTION` of ``mask``.

    Returns the (possibly new) mask and how many labels were dropped; the input is
    returned untouched when nothing is dropped, so the common path costs one
    bincount.
    """
    if mask.size == 0:
        return mask, 0
    counts = np.bincount(mask.ravel().astype(np.int64, copy=False))
    limit = FIELD_LABEL_MAX_FRACTION * mask.size
    big = np.flatnonzero(counts > limit)
    big = big[big != 0]
    if big.size == 0:
        return mask, 0
    out = mask.copy()
    out[_in_labels(out, big)] = 0
    return out, int(big.size)


# The blob below: a co-culture experiment, 2026-10-22, Pos13; its twin is the same
# pairing on the other microscope.
#: An evidence label that is the majority cover of this many Phase cells or more is a
#: blob, not a red cell, and the derivation does not read it. A red cell's
#: fluorescence mask covers its own Phase cell (a filament is still ONE Phase cell),
#: two at a division or a touching pair, rarely three. Since the evidence is saved
#: uncleaned, blobs touching the frame edge survive too: one 25,470 px
#: label (the frame's median red mask is 256 px) called 152 Phase cells mCherry on
#: one position of a swapped-orientation experiment, every one of them in the
#: ambiguous colour band. Measured on four experiments: labels calling
#: >= 4 cells are 302 on that experiment, 14 on its twin acquired on another
#: microscope and 2 on each usual-orientation experiment. The
#: cells under a dropped label are called by their own calibrated ratio, as any cell
#: the evidence does not cover.
EVIDENCE_BLOB_MIN_CELLS = 4

#: Under a dropped blob, a cell the calibrated ratio leaves GFP but whose own colour
#: still leans red (calibrated ratio above this) goes to the sheet's PROTOTROPH
#: channel when that channel is the red one (user 2026-11-07). The blob is a
#: dense red region and the calibration was fitted with mCherry =
#: auxotroph, so in a swapped pairing the ratio understates a red
#: prototroph: set IX labelled all 14 confident swapped cells of this kind red. In the
#: usual pairing the prototroph is green, so the rule changes nothing there (9 of 10
#: usual cells of this kind were labelled green). Designed on set IX; tested on set X.
BLOB_ROLE_RATIO = 0.5


def _drop_blob_labels(
    mask: np.ndarray, phase_mask: np.ndarray
) -> tuple[np.ndarray, int]:
    """Zero every label of ``mask`` that is the majority cover (>= half its pixels)
    of `EVIDENCE_BLOB_MIN_CELLS` or more Phase cells of ``phase_mask``.

    Returns the (possibly new) mask and how many labels were dropped; the input is
    returned untouched when nothing is dropped.
    """
    if mask.size == 0 or mask.shape != phase_mask.shape:
        return mask, 0
    ph = phase_mask.ravel().astype(np.int64, copy=False)
    ev = mask.ravel().astype(np.int64, copy=False)
    both = (ph > 0) & (ev > 0)
    if not both.any():
        return mask, 0
    cell_area = np.bincount(ph)
    base = int(np.max(ev)) + 1
    pair = ph[both] * base + ev[both]
    keys, counts = np.unique(pair, return_counts=True)
    cells = keys // base
    labels = keys % base
    majority = counts * 2 >= cell_area[cells]
    called = np.bincount(labels[majority], minlength=base)
    blobs = np.flatnonzero(called >= EVIDENCE_BLOB_MIN_CELLS)
    blobs = blobs[blobs != 0]
    if blobs.size == 0:
        return mask, 0
    out = mask.copy()
    out[_in_labels(out, blobs)] = 0
    return out, int(blobs.size)


def _omnipose_channels(config: Mapping[str, Any]) -> list[str]:
    """The channel names `segmentation.omnipose` applies to (absent/blank = Phase)."""
    names = _omnipose_block(config).get("channels")
    if isinstance(names, str):
        names = [names]
    if not isinstance(names, list | tuple):
        return list(OMNIPOSE_DEFAULT_CHANNELS)
    cleaned = name_list(names)
    return cleaned or list(OMNIPOSE_DEFAULT_CHANNELS)


def _omnipose_applies_to(config: Mapping[str, Any], channel: str) -> bool:
    """Whether ``channel`` is one the configured pair applies to.

    Phase-family names match by `is_phase_channel` (a channel called "BF" is Phase), every
    other name case-insensitively.
    """
    for name in _omnipose_channels(config):
        if is_phase_channel(name) and is_phase_channel(channel):
            return True
        if name.strip().lower() == channel.strip().lower():
            return True
    return False


def _omnipose_number(config: Mapping[str, Any], key: str, *, whole: bool) -> float:
    """``segmentation.omnipose.<key>``, a number of 0 or more, or a refusal.

    Absent or null is the default; 0 is a value. Anything that is not a JSON number,
    a number below 0 and, under ``whole``, a fraction raise `ConfigRefusedError`:
    read as the default they would change what a run segments without a word.
    """
    value = _omnipose_block(config).get(key)
    if value is None:
        return OMNIPOSE_DEFAULTS[key]
    setting = f"segmentation.omnipose.{key} = {value!r}"
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not np.isfinite(value)
    ):
        raise ConfigRefusedError(
            f"{setting} is not a number: write one, without quotes, in "
            "friendchip_config.json."
        )
    if value < 0:
        raise ConfigRefusedError(f"{setting} is below 0; 0 turns this filter off.")
    if not whole:
        return float(value)
    if value != int(value):
        raise ConfigRefusedError(
            f"{setting} is not a whole number: it is an area counted in pixels."
        )
    return int(value)


def _omnipose_real(config: Mapping[str, Any], key: str) -> float:
    """``segmentation.omnipose.<key>``, any finite number, or a refusal.

    For ``mask_threshold`` and ``presmooth_sigma``. A number in quotes reads as that
    number, as it always has; a value that is none raises `ConfigRefusedError`.
    """
    value = _omnipose_block(config).get(key)
    if value is None:
        return OMNIPOSE_DEFAULTS[key]
    try:
        number = np.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError, OverflowError):
        number = np.nan
    if not np.isfinite(number):
        raise ConfigRefusedError(
            f"segmentation.omnipose.{key} = {value!r} is not a number: write one in "
            "friendchip_config.json."
        )
    return number


def omnipose_setting_refusal(config: Mapping[str, Any]) -> str | None:
    """Why the segmentation stage cannot use ``segmentation.omnipose``, or ``None``.

    The one rule for the Omnipose settings that are refused rather than read as their
    default: a run, its preview and its verification ask it before any
    frame is read, and the webapp's save asks it before it writes. Refused: a model
    that is neither one of `OMNIPOSE_BUILTIN_MODELS` nor a file that can be read, a
    ``min_size`` or ``flow_threshold`` that is not a number of 0 or more, a
    ``min_size`` with a fraction, a ``mask_threshold`` or ``presmooth_sigma`` that is
    not a number, and a ``tile`` that is not ``true`` or ``false``.
    A key `segmentation.omnipose.channels` keeps from every channel is held to it too.

    Args:
        config: The experiment config; the ``segmentation.omnipose`` block is read,
            and the source directory, where a relative model path starts.

    Returns:
        One sentence naming the key, the value as given and why it cannot be used;
        ``None`` when every setting is usable.
    """
    try:
        _omnipose_eval_settings(config)
    except ValueError as exc:
        return str(exc)
    return next(iter(omnipose_model_refusals(config).values()), None)


def omnipose_model_refusals(config: Mapping[str, Any]) -> dict[str, str]:
    """``{key: why}`` for each ``segmentation.omnipose`` model this machine cannot use.

    The model half of `omnipose_setting_refusal`. The answer is about this machine: a
    path that cannot be read here may be readable where the stage runs.

    Args:
        config: The experiment config, read as `omnipose_setting_refusal` reads it.
    """
    refused = {}
    for key in OMNIPOSE_MODEL_KEYS:
        try:
            _omnipose_model_setting(config, key)
        except ValueError as exc:
            refused[key] = str(exc)
    return refused


def _omnipose_eval_settings(
    config: Mapping[str, Any], channel: str | None = None
) -> dict[str, Any]:
    """`OMNIPOSE_DEFAULTS`' keys, each as ``segmentation.omnipose`` sets it.

    An absent block or key falls back to `OMNIPOSE_DEFAULTS` (a config written before
    2026-09-07 has no block and must segment exactly as it did). A value that is no
    number is refused (`_omnipose_real`, `_omnipose_number`). ``0`` is a legitimate
    value, so the fallback is ``is None``, not ``or``.

    With ``channel`` given, the pair is returned only for a channel in
    `_omnipose_channels`; any other channel gets `OMNIPOSE_DEFAULTS`. Without it the
    raw pair is returned (the webapp round-trip, the record of what was set).
    """
    if channel is not None and not _omnipose_applies_to(config, channel):
        return dict(OMNIPOSE_DEFAULTS)
    tile = config_switch(
        config, "segmentation.omnipose.tile", default=OMNIPOSE_DEFAULTS["tile"]
    )
    sigma = _omnipose_real(config, "presmooth_sigma")
    return {
        "mask_threshold": _omnipose_real(config, "mask_threshold"),
        "tile": tile,
        "presmooth_sigma": min(max(sigma, 0.0), PRESMOOTH_SIGMA_MAX),
        "min_size": _omnipose_number(config, "min_size", whole=True),
        "flow_threshold": _omnipose_number(config, "flow_threshold", whole=False),
    }


def _suppress_omnipose_logging() -> None:
    global _omnipose_filter
    if _omnipose_filter is None:
        _omnipose_filter = _SuppressMessagesFilter()

    root = _original_getLogger()
    if _omnipose_filter not in root.filters:
        root.addFilter(_omnipose_filter)
    for handler in root.handlers:
        if _omnipose_filter not in handler.filters:
            handler.addFilter(_omnipose_filter)

    for name in ("cellpose_omni", "omnipose"):
        dep_log = _original_getLogger(name)
        if dep_log.level < logging.WARNING:
            dep_log.setLevel(logging.WARNING)
        if _omnipose_filter not in dep_log.filters:
            dep_log.addFilter(_omnipose_filter)

    tile_log = _original_getLogger("Tile")
    tile_log.disabled = True
    tile_log.propagate = False

    for name, obj in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(obj, logging.Logger):
            lower = name.lower()
            if any(tok in lower for tok in ("omnipose", "cellpose", "tile")):
                if _omnipose_filter not in obj.filters:
                    obj.addFilter(_omnipose_filter)
                if "tile" in lower:
                    obj.disabled = True
                    obj.propagate = False

    # omnipose calls remove_small_holes with the deprecated area_threshold kwarg
    warnings.filterwarnings(
        "ignore",
        message="Parameter `area_threshold` is deprecated",
        category=FutureWarning,
        module="omnipose",
    )


def _omnipose_ladder(params: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The eval settings tried in order; rung 0 is the configured one."""
    return [
        dict(params),
        dict(params, tile=False),
        dict(params, tile=False, resample=False),
        # Sparse-frame rungs: the three above keep `cluster=True`, and tiling /
        # resampling do not change the point count, so a near-empty frame fails
        # identically on n_neighbors and falls through to a BLANK mask — which
        # breaks every lineage across that frame. Flow-following alone handles it.
        dict(params, cluster=False),
        dict(params, cluster=False, tile=False, resample=False),
    ]


def _describe_rung(params: Mapping[str, Any], rung: int) -> str:
    """What differs from the configured settings at ``rung`` (for the log and manifest)."""
    variant = _omnipose_ladder(params)[rung]
    return ", ".join(f"{k}={variant[k]}" for k in variant if variant[k] != params[k])


def _omnipose_input(image: np.ndarray, presmooth_sigma: float) -> np.ndarray:
    """``image`` as Omnipose is given it: one plane, pre-smoothed, then `normalize99`.

    The one preparation: the stage and the preview segment with it, and a model is
    trained on it (`webapp.model_training`), so a trained model sees what it learned.
    """
    from cellpose_omni import transforms  # ty: ignore[import-not-found]
    from omnipose.utils import normalize99  # ty: ignore[import-not-found]

    img = transforms.move_min_dim(image)
    if len(img.shape) > 2:
        image = np.mean(img, axis=-1)
    if presmooth_sigma > 0:
        from scipy.ndimage import gaussian_filter

        image = gaussian_filter(
            np.asarray(image, dtype=np.float32), float(presmooth_sigma)
        )
    return normalize99(image)


def _segment_channel(
    images: list[np.ndarray],
    channel: str,
    *,
    use_gpu: bool,
    mask_threshold: float = OMNIPOSE_DEFAULTS["mask_threshold"],
    tile: bool = OMNIPOSE_DEFAULTS["tile"],
    presmooth_sigma: float = OMNIPOSE_DEFAULTS["presmooth_sigma"],
    min_size: int = OMNIPOSE_DEFAULTS["min_size"],
    flow_threshold: float = OMNIPOSE_DEFAULTS["flow_threshold"],
    model_name: str | None = None,
    off_settings: dict[int, str] | None = None,
    load_model: Callable[..., Any] | None = None,
    keep_flows: bool = False,
) -> tuple[list[np.ndarray], list[Any]]:
    """Run Omnipose on a list of pre-normalised images. Returns (masks, flows).

    Omnipose is given `EVAL_CHUNK_FRAMES` frames a call, and ``flows`` is empty unless
    ``keep_flows``: Omnipose returns eight arrays a frame beside its mask, which the
    stage never reads, and they held most of a worker's memory. The masks
    are those of one call over the whole list, since Omnipose works through a list
    one image at a time; a fallback rung still applies to every frame of the list.

    ``model_name`` is a built-in network's name or a model file's path
    (`_omnipose_model`); `None` is the built-in of the channel's role. Every fallback
    rung keeps it, ``min_size`` and ``flow_threshold``: a frame retried alone differs
    from its neighbours only in what `_omnipose_ladder` changes.

    ``off_settings``, when given, is filled with ``{frame index: what it ran with}``
    for every frame that did NOT run at the configured settings (a fallback rung, or
    a blank mask), so the caller can record them.

    ``load_model`` replaces `_load_omnipose_model` (same arguments) for a caller that
    keeps the network between calls; `None` loads it for this call.

    ``presmooth_sigma`` > 0 blurs each image (Gaussian, in pixels) before
    ``normalize99``. It reaches Omnipose's input only: the callers keep their own
    arrays for the GFP/mCherry derivation, which reads raw intensities.
    """
    _suppress_omnipose_logging()

    for k, _ in enumerate(images):
        images[k] = _omnipose_input(images[k], presmooth_sigma)

    model = (load_model or _load_omnipose_model)(
        model_name or _resolve_model_name(channel), use_gpu=use_gpu
    )

    params: dict[str, Any] = {
        # Omnipose's own networks take two channels, the second empty; a network of
        # one channel takes the image as it is.
        "channels": None if getattr(model, "nchan", 2) == 1 else [0, 0],
        "rescale": None,
        "mask_threshold": float(mask_threshold),
        "flow_threshold": float(flow_threshold),
        "transparency": True,
        "omni": True,
        "cluster": True,
        "resample": True,
        "verbose": False,
        "tile": bool(tile),
        "niter": None,
        "augment": False,
        "affinity_seg": False,
        "min_size": int(min_size),
    }

    _gradient_token = "Shape of array too small to calculate a numerical gradient"
    # Omnipose's `cluster=True` path runs sklearn NearestNeighbors with a fixed
    # n_neighbors=5, so ANY frame offering fewer than 5 candidate points raises.
    _sparse_token = "Expected n_neighbors <= n_samples_fit"
    _recoverable = (_sparse_token, _gradient_token)

    def _eval_chunks(
        m: Any, imgs: list[np.ndarray], variant: Mapping[str, Any]
    ) -> tuple[list[np.ndarray], list[Any]]:
        """``m.eval`` over ``imgs`` at one rung, `EVAL_CHUNK_FRAMES` frames a call.

        A chunk that raises ends the whole list at this rung, as one call over it
        did: the caller then moves every frame to the next rung or to the per-frame
        loop, never one chunk alone. Each chunk's flows and styles are dropped before
        the next chunk runs.
        """
        chunk_masks: list[np.ndarray] = []
        chunk_flows: list[Any] = []
        for start in range(0, len(imgs), EVAL_CHUNK_FRAMES):
            masks_arr, flows_arr, _ = m.eval(
                imgs[start : start + EVAL_CHUNK_FRAMES], **variant
            )
            chunk_masks.extend(masks_arr)
            if keep_flows:
                chunk_flows.extend(flows_arr)
            del masks_arr, flows_arr, _
        return chunk_masks, chunk_flows

    def _eval_variants(
        m: Any, imgs: list[np.ndarray], context: str, rung_used: list[int] | None = None
    ) -> tuple[list[np.ndarray], list[Any]]:
        variants = _omnipose_ladder(params)
        last_exc: Exception | None = None
        for idx, variant in enumerate(variants):
            try:
                masks_arr, flows_arr = _eval_chunks(m, imgs, variant)
                if rung_used is not None:
                    rung_used.append(idx)
                return masks_arr, flows_arr
            except ValueError as exc:
                # One sparse frame fails the whole batch call, and the cluster=False
                # rungs below would then run EVERY frame of it off the configured
                # settings (since f61b6ca7). Hand a multi-frame batch to
                # the per-frame loop instead: each frame walks the ladder alone.
                if _sparse_token in str(exc) and len(imgs) > 1:
                    raise
                # Advance on EITHER recoverable cause. Previously only the
                # gradient token advanced, so a sparse frame raised out of the
                # ladder on variant 0 and never reached a rung that could help.
                if any(t in str(exc) for t in _recoverable) and idx < len(variants) - 1:
                    last_exc = exc
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"Segmentation failed for {context}")

    try:
        batch_rung: list[int] = []
        masks, flows = _eval_variants(model, images, f"{channel} batch", batch_rung)
        if batch_rung and batch_rung[0] > 0:
            what = _describe_rung(params, batch_rung[0])
            logger.warning(
                "All %d frame(s) of %s ran off the configured Omnipose settings "
                "(rung %d: %s) after the batch failed at the configured ones.",
                len(images),
                channel,
                batch_rung[0],
                what,
            )
            if off_settings is not None:
                off_settings.update(
                    dict.fromkeys(range(len(images)), f"rung {batch_rung[0]}: {what}")
                )
    except ValueError as exc:
        if not any(t in str(exc) for t in _recoverable):
            raise
        masks = []
        flows = []
        for idx, image in enumerate(images):
            used: list[int] = []
            try:
                sm, sf = _eval_variants(
                    model, [image], f"{channel} frame {idx + 1}", used
                )
                masks.append(sm[0])
                if keep_flows:
                    flows.append(sf[0])
                if used and used[0] > 0:
                    what = _describe_rung(params, used[0])
                    logger.warning(
                        "Frame %d/%d of %s ran off the configured Omnipose settings "
                        "(rung %d: %s) — too sparse or too small for them.",
                        idx + 1,
                        len(images),
                        channel,
                        used[0],
                        what,
                    )
                    if off_settings is not None:
                        off_settings[idx] = f"rung {used[0]}: {what}"
            except ValueError as inner:
                if not any(t in str(inner) for t in _recoverable):
                    raise
                logger.error(
                    "Frame %d/%d: every Omnipose fallback failed (%s). A blank mask "
                    "is written: this frame has no cells, and tracking loses every "
                    "cell across it.",
                    idx + 1,
                    len(images),
                    inner,
                )
                if off_settings is not None:
                    off_settings[idx] = "blank mask (every Omnipose rung failed)"
                blank = np.zeros(image.shape[-2:], dtype=np.uint16)
                h, w = blank.shape
                masks.append(blank)
                if keep_flows:
                    flows.append(np.zeros((2, h, w), dtype=np.float32))

    del model
    return masks, flows


#: Frames given to Omnipose in one call. It works through a list one image at a
#: time, so the size changes no mask; it bounds the flows a worker holds at once,
#: which the RAM budget counts (`SEGMENTATION_BUDGET`).
EVAL_CHUNK_FRAMES = SEGMENTATION_BUDGET.ram_chunk_frames

#: Set once the missing-Omnipose warning has been given (said once per process).
_CLEAN_BOUNDARY_WARNED = False


def _clean_boundary(mask: np.ndarray) -> np.ndarray:
    """Omnipose's edge cleaning, the ONE call every mask goes through (Omnipose's own
    and both derived channels), with one error policy.

    Only a missing Omnipose is tolerated (the derivation runs in envs without it), and
    it is said once per process. It used to be three copies with two policies: the
    Omnipose path swallowed ANY exception silently, so a signature change in an upgrade
    would have shipped boundary-uncleaned masks — more edge fragments, a different
    tracking — with no word.
    """
    global _CLEAN_BOUNDARY_WARNED
    try:
        from omnipose.utils import clean_boundary  # ty: ignore[import-not-found]
    except ImportError:
        if not _CLEAN_BOUNDARY_WARNED:
            logger.warning(
                "omnipose is not importable here: masks are saved WITHOUT its "
                "boundary cleaning"
            )
            _CLEAN_BOUNDARY_WARNED = True
        return mask
    return clean_boundary(
        mask, boundary_thickness=BOUNDARY_THICKNESS_PX, area_thresh=np.inf, cutoff=0
    )


def _finish_masks(
    masks: list[np.ndarray], *, evidence: bool
) -> tuple[list[np.ndarray], int]:
    """Omnipose's masks as the stage saves them, and how many labels were dropped.

    Edge-cleaned unless they are the derivation's ``evidence`` (`_is_evidence_dir`),
    then without any label covering the field, which is never a cell: dropped
    before the save, so neither tracking nor the derivation can read it as one.
    """
    finished = []
    n_dropped = 0
    for mask in masks:
        mask, dropped = _drop_field_labels(mask if evidence else _clean_boundary(mask))
        finished.append(mask)
        n_dropped += dropped
    return finished, n_dropped


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def _split_from_path(path: Path, channel_name: str) -> str | None:
    """Return the split subdirectory name, or None when not in a split."""
    parent = path.parent.name
    if parent.lower() == channel_name.lower():
        return None
    if path.parent.parent.name.lower() == channel_name.lower():
        return parent
    return None


def _saved_labels(mask: np.ndarray) -> np.ndarray:
    """``mask`` as the mask file holds it: two axes of 16-bit labels."""
    if mask.ndim > 2:
        mask = mask[..., 0]
    return mask.astype(np.uint16, copy=False)


def _in_order(fn: Callable[[Any], Any], items: Sequence[Any]) -> list[Any]:
    """``fn`` of each item, in the items' order, the calls overlapped on threads.

    For a job's own file reads and writes on a network share, which answers
    concurrent requests (`DERIVE_IO_THREADS`): only the waiting overlaps, and the
    results come back as a serial loop gives them. The first failure, in the items'
    order, is raised once the calls already started have ended; none is started
    after it.
    """
    if len(items) < 2:
        return [fn(item) for item in items]
    # raw-pool-exempt: one job's own share reads/writes, in order, 8 measured
    pool = ThreadPoolExecutor(
        max_workers=min(DERIVE_IO_THREADS, len(items)), thread_name_prefix="segment-io"
    )
    try:
        return list(pool.map(fn, items))
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def _save_mask(job: tuple[Path, np.ndarray]) -> None:
    """Write one mask file, atomically; the 16-bit copy lives only for the write."""
    path, mask = job
    save_tiff_atomic(path, _saved_labels(mask))


def _save_channel_masks(
    output_dir: Path,
    masks: list[np.ndarray],
    source_files: list[Path],
) -> int:
    """Save masks as <stem>_cp_masks.tif into output_dir.

    The writes overlap (`_in_order`); every one has ended when this returns, and one
    that failed is raised, so no record is written over a missing mask.
    """

    output_dir.mkdir(parents=True, exist_ok=True)
    written = _in_order(
        _save_mask,
        [
            (output_dir / f"{src_path.stem}_cp_masks.tif", masks[idx])
            for idx, src_path in enumerate(source_files)
        ],
    )
    return len(written)


# ---------------------------------------------------------------------------
# GFP derivation helpers
# ---------------------------------------------------------------------------


def _load_intensity_for_verification(
    src_path: Path,
    crop_roi: tuple[int, int, int, int] | None,
    shift: tuple[float, float] = (0.0, 0.0),
    *,
    restore_contrast: bool = False,
    rotation_deg: float,
) -> np.ndarray | None:
    """Load a source TIFF for per-cell mean intensities, registered to the masks.

    The masks were segmented on the frame after the position's stabilisation shift and
    crop (``_apply_shift_and_crop``). The intensities must be read through the same
    transform, or a cell's mean is sampled from its neighbour, which can be the other
    strain.

    The caller decides whether a source needs the transform.
    ``_derive_gfp_masks._registration`` answers per channel, and passes no shift and no
    crop for a denoised source, which is already registered and cropped. A crop that does not fit inside the frame is not applied.

    ``restore_contrast`` (`_derivation_call`'s ``source_restores_contrast``) first
    applies a raw export's contrast to the full frame, so that the identity rule reads
    the stretched export's bytes. The channel is the name of the TIFF's
    folder. Returns ``None`` when the file cannot be read.
    """
    loaded = _as_exported(
        _load_image(src_path),
        src_path.parent.name,
        restore_contrast=restore_contrast,
    )
    if loaded is None:
        return None
    img = loaded.astype(np.float32, copy=False)
    if img.ndim != 2:
        return img
    tx, ty = float(shift[0]), float(shift[1])
    roi = None
    if crop_roi is not None:
        x, y, w, h = crop_roi
        if img.shape[0] >= y + h and img.shape[1] >= x + w:
            roi = (x, y, w, h)
    if tx != 0.0 or ty != 0.0 or roi is not None or rotation_deg:
        img = _apply_shift_and_crop(img, tx, ty, roi, rotation_deg=rotation_deg)
    return img


# ---------------------------------------------------------------------------
# GFP derivation from Phase / mCherry masks
# ---------------------------------------------------------------------------


# Calibration of the ratio pass for cells NO mCherry-mask pixel covers (corrected
# 2026-09-02 after the twin experiment on the other microscope showed a raw bar cannot
# transfer between microscopes — see TestUnmaskedRatioFlipIsCalibrated). Fewer confirmed mCherry cells than this in a
# frame → no reference → no unmasked flip.
MIN_REFERENCE_CELLS = 5
# Dark floor of the cropped frame, per channel (the derivation never sees the region
# outside the chamber, and the gaps between packed cells carry bleed).
BACKGROUND_PERCENTILE = 5.0
# Unmasked cells below this RAW ratio are safe to use as the GFP brightness reference.
GFP_REFERENCE_MAX_RAW_RATIO = 0.3
# A frame with fewer than MIN_REFERENCE_CELLS such cells takes the GFP reference of the
# position's last frame that had them. The every-cell median it used before
# assumed GFP is the majority: on 20261022 (an mCherry prototroph) it became the
# prototroph's GFP bleed once the GFP auxotroph washed out (Pos13 f550: 419 against
# 42,000-55,000 with GFP cells present), every cell read GFP-bright and the unmasked
# prototrophs stayed GFP (448 cells in 12 of 41 sampled starvedDrug frames). The every-cell
# median remains only for a position with no such frame yet.
GFP_REFERENCE_FALLBACK = "carry_forward"
# A cell the mCherry mask covers by at least this fraction is mCherry on the mask's
# evidence alone. The Applet's 0.8 is too strict on one microscope: nine of the user's
# labelled auxotrophs there had 0.71-0.79 coverage (2026-09-02, 231 labels, 0 errors
# with 0.5 and a 0.85 calibrated bar; see the CHANGELOG entry).
MASK_MAJORITY_OVERLAP = 0.5
# Two roles, by rule. (1) The purity bar for the CALIBRATION REFERENCE population:
# cells the mCherry mask covers this well set the frame's mCherry brightness scale.
# (2) The pass-1 mask call (a cell covered above it is mCherry): the whole call under
# `mask_only`. Under `validated` the ratio pass's MASK_MAJORITY_OVERLAP rule calls
# every such cell anyway, so this bar is the call only on a frame that pass cannot
# read (no raw mCherry or GFP image). Was the config key
# `overlap_threshold`; a constant since 2026-09-03 because lowering it silently
# degrades the calibration rather than the call.
OVERLAP_CONFIRMED = 0.8
# Wash-out guard for the calibrated flip (A3) (chosen by the user
# 2026-10-14). Once fewer than A3_WASHOUT_FRAME_SHARE of a frame's Phase cells carry a
# majority mCherry mask (MASK_MAJORITY_OVERLAP, never A3's own flips), the frame's dark
# floor lands inside the dimmest prototrophs. Their calibrated GFP clips to 0, and a
# trace of mCherry alone gives a ratio near 1. A cell whose calibrated mCherry + GFP is
# below A3_DARK_SIGNAL therefore keeps its mask call there. Constants, not keys: human
# labels fixed them, not an experiment.
A3_DARK_SIGNAL = 0.04
A3_WASHOUT_FRAME_SHARE = 0.10
# Small objects. An object below A3_MIN_AREA_UM2 is unassigned, in
# neither channel, when neither evidence mask covers it and it is not under a dropped
# blob. On the labelled sets most such objects were debris. A frame with no GFP evidence
# (`gfp_evidence` false in the frame record) runs the earlier rule: only the small
# objects that the calibrated flip (A3) would call red are unassigned.
A3_MIN_AREA_UM2 = 1.1
# GFP evidence (user 2026-11-14): Omnipose's raw-GFP masks, uncleaned, in
# `<GFP>_omnipose/`. The calibrated ratio does not flip a Phase cell red when GFP
# evidence covers at least GFP_EVIDENCE_COVER of it. Under both evidence masks a cell is
# red unless GFP evidence covers at least GFP_EVIDENCE_FULL of it. That cut sits high
# because the raw-GFP mask spills partly onto real red cells. Constants, not keys: human
# labels fixed them, not an experiment.
GFP_EVIDENCE_COVER = 0.5
GFP_EVIDENCE_FULL = 0.95
# Objects under no evidence in the colour band (user 2026-11-14).
# An object that neither evidence mask covers and that is not under a dropped blob is
# unassigned, whatever its size, when its calibrated red share lies in NO_EVIDENCE_BAND
# (above the low end, up to and including the high end). On held-out labels most such
# objects were debris. The 0.5-0.75 half is scored only in the swapped pairing; the user
# chose one symmetric band. The wash-out guard's dark cells keep their call. Constants,
# not keys: human labels fixed them.
NO_EVIDENCE_BAND = (0.5, 0.9)
# The restore pass (A1) is DELETED (2026-11-14). It moved a mask-called cell
# whose registered mCherry sat below this frame percentile back to GFP, and it was inert
# under `validated`: A3 called every such cell red again. It was kept only
# because removing it changed the derivation record, which the GFP evidence changes
# anyway. The number stays in the record's params (`mcherry_percentile`) so a record's
# shape does not move; nothing reads it.
MCHERRY_RESTORE_PERCENTILE = 75.0
IDENTITY_RULES = CONFIG_CHOICES["segmentation.gfp_derivation.identity_rule"]
#: The rule of a co-culture whose other strain has no fluorescence
#: (``acquisition.nonfluorescent_strain``), never a value of ``identity_rule``: a Phase
#: cell is the labelled strain's when the marker's Omnipose mask covers
#: `MASK_MAJORITY_OVERLAP` of it, or its marker signal is above
#: `SINGLE_MARKER_SIGNAL` of a confirmed cell's; every other cell is the non-fluorescent
#: strain's. Signal: the cell's mean above the frame's `SINGLE_MARKER_FLOOR_PCT`
#: percentile. Confirmed: the mask covers it above `OVERLAP_CONFIRMED`; below
#: `SINGLE_MARKER_MIN_CONFIRMED` of them the frame is called by the masks alone.
#: The blob guard is off: it drops a mask fused over several cells, which only a
#: second colour could then call.
SINGLE_MARKER_RULE = "single_marker"
SINGLE_MARKER_SIGNAL = 0.6
SINGLE_MARKER_FLOOR_PCT = 1.0
SINGLE_MARKER_MIN_CONFIRMED = 5
# identity_rule "plane", identity assignment v2: a cell
# carries a colour when its background-subtracted signal in that channel clears this
# fraction of the position's bright-cell reference. The number is what the dim-cell
# set decides; 0.35 is the pre-registered starting point, not a result.
PLANE_FLOOR = 0.35
# A frame holds a channel only when at least this many Phase cells are called that
# colour — the corroboration an Omnipose hallucination cannot fake. Below it the
# channel is EMPTY in that frame: no orphan is admitted and the few cells below the
# bar are unassigned rather than a phantom population.
GFP_CLASS, MCH_CLASS, UNASSIGNED_CLASS = 0, 1, 2
#: Per-frame identity record + presence window, written beside the derived masks for
#: EVERY identity rule since 2026-09-06: {frame, phase, gfp, mcherry,
#: unassigned, gfp_present, mcherry_present} per frame, and per channel the first and
#: last corroborated frame. Was `identity_plane.json`, plane-only.
IDENTITY_SIDECAR_NAME = "identity_frames.json"
#: The derivation's own resume/verification record. A SECOND record name in these
#: mask directories on purpose: `_job.json` is Omnipose's — segmentation writes it
#: for the channel it segments — and a derivation record under that name would
#: overwrite it (the two-writers-one-directory rule in _helpers/resume.py).
DERIVED_MANIFEST_NAME = "_derived_job.json"
#: The retired GFP confidence sidecar, `{stem: {label: 1 - raw mCherry share}}`. No
#: longer written or read; a derivation deletes one an
#: earlier version left. `identity_confidence.json` carries the same raw share.
LEGACY_GFP_CONFIDENCE_SIDECAR_NAME = "gfp_assignment_confidence.json"
#: Per-label identity confidence beside EACH derived channel's masks:
#: the raw share of the called colour (`share`, the mirror of the GFP sidecar's
#: number) and the same share in the CALIBRATED two-channel signal (`calibrated`),
#: with the per-frame references the validated rule builds. Lineage merges
#: `calibrated` into both channels' `assignment_confidence` (`share` is
#: recorded, not merged). A label or frame that could not be measured
#: is absent, and the reason is written — never a default number.
IDENTITY_CONFIDENCE_NAME = "identity_confidence.json"
IDENTITY_CONFIDENCE_SCHEMA = 1
# An Omnipose mCherry object whose pixels overlap Phase cells by less than this
# fraction touches no Phase cell: kept in the derived mCherry mask as a cell Phase
# missed. Anything above it is either the Phase cell itself (already decided) or
# mask bleed onto a neighbour.
ORPHAN_MAX_PHASE_TOUCH = 0.2
# `segmentation.*` keys that cannot change an Omnipose mask, so they must not enter
# the resume fingerprint (`_segmentation_job_params`): the derivation block and
# its two switches decide what is DERIVED from the masks, and the GPU ceiling is
# concurrency. Everything else in the section (model choice via the channel,
# `use_denoised`, the crop/stab rects) does change the masks and stays hashed.
#: Threads used to overlap the derivation's per-frame file I/O. Derivation is
#: I/O-bound, not compute-bound: measured 2026-09-04, the same frames derive in
#: 23 ms each from local disk and ~740 ms each over the CIFS share, so ~97% of it is
#: waiting on the network. The share answers concurrent requests — 44 -> 20 ms per read
#: and 66 -> 32 ms per write going from 1 to 8 threads, plateauing there.
#: Eight is that plateau; more buys nothing and costs memory, because every in-flight
#: frame holds four arrays.
DERIVE_IO_THREADS = 8

RESUME_INERT_SEGMENTATION_KEYS = (
    "gfp_derivation",
    "derive_gfp_from_phase",
    "derive_mcherry_from_phase",
    "max_gpu_jobs",
)


def _derived_stem(phase_stem: str, phase_channel: str, target_channel: str) -> str:
    """The stem a derived frame lands under: the Phase stem with the channel token
    swapped. Case-insensitive — the stem carries the acquisition's spelling and the
    config carries the user's."""
    return re.sub(
        re.escape(phase_channel), target_channel, phase_stem, flags=re.IGNORECASE
    )


def _derived_frame_targets(
    phase_source_files: Iterable[Path],
    mcherry_source_files: Iterable[Path],
    *,
    phase_channel: str,
    mcherry_channel: str,
    target_channel: str,
    mcherry_absent: bool = False,
    carry_frames: Iterable[int] = (),
) -> dict[tuple[str, int], str]:
    """``(split, frame)`` -> output stem, for exactly the frames a derivation writes.

    ``_derive_gfp_masks`` and ``verify_segmentation_outputs`` both take the expected
    masks from here ([INV-11]). A verifier that accepts any mask in the derived channel
    would pass on files an older run left.

    The key holds the split because a multi-split experiment repeats its frame numbers
    under each split. A frame is a target when both Phase and mCherry have a source file
    for it, with two exceptions:

    * ``mcherry_absent``: the sheet declares the partner absent, and every
      Phase frame is a target.
    * ``carry_frames``: the frames the export recorded as not acquired in the mCherry
      channel (`not_acquired_frames`). Those Phase frames are targets too,
      and `_carry_identity` carries their identity along the Phase links. A frame that
      only lacks its TIFF is not one of them.
    """
    phase_keys: dict[tuple[str, int], str] = {}
    for src in phase_source_files:
        fn = _frame_number_from_name(src)
        if fn >= 0:
            split_key = _split_from_path(src, phase_channel) or ""
            phase_keys[(split_key, fn)] = _derived_stem(
                src.stem, phase_channel, target_channel
            )
    if mcherry_absent:
        return dict(sorted(phase_keys.items()))
    mch_keys = {
        (_split_from_path(src, mcherry_channel) or "", _frame_number_from_name(src))
        for src in mcherry_source_files
        if _frame_number_from_name(src) >= 0
    }
    carry = set(carry_frames)
    return {
        k: v for k, v in sorted(phase_keys.items()) if k in mch_keys or k[1] in carry
    }


#: The derivation record's input schema (the rule for a widened fingerprint).
#: A record WITHOUT ``input_schema`` was written while the derivation never resumed:
#: its inputs were the masks alone, which cannot vouch for the fluorescence the rule
#: also reads, so it re-derives once — what every run did before.
#: 2 = the masks + the fluorescence the rule read; params include the registration.
DERIVED_INPUT_SCHEMA = 2


def _single_marker_call(
    overlap: np.ndarray,
    phase_mask: np.ndarray,
    phase_labels: np.ndarray,
    marker_image: np.ndarray | None,
    *,
    counts: _LabelCounts | None = None,
) -> tuple[np.ndarray, int, int]:
    """``(is the labelled strain's, confirmed cells, cells the signal added)`` of one
    frame, by `SINGLE_MARKER_RULE`.

    ``overlap`` is each label's share under the marker's masks, in ``phase_labels``'
    order. With no marker image, or too few confirmed cells to say what a labelled cell
    looks like, the masks decide alone. ``counts`` is ``phase_mask``'s, when the
    caller already holds it.
    """
    masked = overlap >= MASK_MAJORITY_OVERLAP
    confirmed = overlap > OVERLAP_CONFIRMED
    n_confirmed = int(confirmed.sum())
    if marker_image is None or n_confirmed < SINGLE_MARKER_MIN_CONFIRMED:
        return masked, n_confirmed, 0
    counts = counts if counts is not None else _LabelCounts(phase_mask)
    means = np.atleast_1d(counts.mean(marker_image, phase_labels))
    signal = np.clip(
        means - np.percentile(marker_image, SINGLE_MARKER_FLOOR_PCT), 0.0, None
    )
    # At least one count: a dark reference would call every cell labelled.
    reference = max(float(np.median(signal[confirmed])), 1.0)
    bright = signal / reference > SINGLE_MARKER_SIGNAL
    return masked | bright, n_confirmed, int((bright & ~masked).sum())


def _derived_mask_input(
    output_root: Path,
    pos: str,
    src: Path,
    channel: str,
    *,
    mcherry_channel: str,
    mcherry_mask_dir_name: str | None,
) -> Path:
    """The Omnipose mask a derivation reads for one source frame of ``channel``."""
    split = _split_from_path(src, channel)
    dir_name = (
        mcherry_mask_dir_name
        if (channel == mcherry_channel and mcherry_mask_dir_name)
        else channel
    )
    out_dir = (
        output_root / pos / dir_name / split if split else output_root / pos / dir_name
    )
    return out_dir / f"{src.stem}_cp_masks.tif"


def _gfp_evidence_mask_path(
    output_root: Path, pos: str, src: Path, gfp_channel: str, dir_name: str
) -> Path:
    """The GFP evidence mask (``<GFP>_omnipose``) for one GFP source frame:
    named and split exactly as Omnipose's masks of any channel are."""
    split = _split_from_path(src, gfp_channel)
    out_dir = (
        output_root / pos / dir_name / split if split else output_root / pos / dir_name
    )
    return out_dir / f"{src.stem}_cp_masks.tif"


def _source_transform_need(
    source_needs_transform: Mapping[str, bool] | None, channel: str
) -> bool | None:
    """Whether ``channel``'s source still needs the crop and stabilisation.

    No mapping at all is the caller-wide transform (``True``). A channel the mapping
    does not name has no source (``None``): the derivation record leaves it out and
    the derivation refuses to read it, so the two ask one rule.
    """
    if source_needs_transform is None:
        return True
    if channel not in source_needs_transform:
        return None
    return bool(source_needs_transform[channel])


def _derivation_record_key(
    output_root: Path,
    pos: str,
    *,
    gfp_channel: str,
    phase_channel: str,
    mcherry_channel: str,
    phase_source_files: list[Path],
    mcherry_source_files: list[Path],
    gfp_source_files: list[Path] | None = None,
    overlap_threshold: float = OVERLAP_CONFIRMED,
    intensity_verify: bool = False,
    mcherry_percentile: float = MCHERRY_RESTORE_PERCENTILE,
    ratio_verify: bool = False,
    ratio_threshold: float = 0.75,
    crop_roi: tuple[int, int, int, int] | None = None,
    stab_rect: Any = None,
    rotation_deg: float = 0.0,
    first_frame_number: int = 1,
    source_needs_transform: Mapping[str, bool] | None = None,
    source_restores_contrast: Mapping[str, bool] | None = None,
    mcherry_mask_dir_name: str | None = None,
    derive_mcherry: bool = False,
    mcherry_absent: bool = False,
    identity_rule: str = "validated",
    plane_floor: float = PLANE_FLOOR,
    min_corroborated_cells: int = MIN_CORROBORATED_CELLS,
    pixel_size_um: float = DEFAULT_PIXEL_SIZE_UM,
    red_is_prototroph: bool = False,
    gfp_mask_dir_name: str | None = None,
    carry_frames: Iterable[int] = (),
    legacy_unread_transform: bool = False,
) -> tuple[list[Path], dict[str, Any], list[Path]]:
    """Return ``(inputs, params, directories)`` for one derivation's record.

    The record's writer (``_derive_gfp_masks``), the run's resume decision and
    ``preview_resume`` must all ask this function, so that they agree on what
    "unchanged" means ([INV-11], [INV-21]).

    * ``inputs``: every file the rule reads. These are the Phase and Omnipose mCherry
      masks, the mCherry and GFP frames when the rule reads fluorescence, and the GFP
      evidence masks when it uses them.
    * ``params``: the rule as it ran (``plane`` turns both fluorescence passes on) and
      the registration. The stabilisation rect stands for the cached shifts, as in
      ``_segmentation_job_params``, and needs no ECC.
    * ``directories``: the output directories in scope, one per split and channel.

    A channel that ``source_needs_transform`` leaves out has no source and is left out
    of ``needs_transform`` too. Older records counted it as needing the transform:
    ``legacy_unread_transform`` returns their key, for `_derivation_resume_decision` to
    accept.
    """
    plane = identity_rule == "plane"
    if plane:
        intensity_verify = ratio_verify = True
    if mcherry_absent:
        derive_mcherry = False
    targets = _derived_frame_targets(
        phase_source_files,
        mcherry_source_files,
        phase_channel=phase_channel,
        mcherry_channel=mcherry_channel,
        target_channel=gfp_channel,
        mcherry_absent=mcherry_absent,
        carry_frames=() if mcherry_absent else carry_frames,
    )

    def _by_key(files: Iterable[Path], channel: str) -> dict[tuple[str, int], Path]:
        out: dict[tuple[str, int], Path] = {}
        for src in files:
            fn = _frame_number_from_name(src)
            if fn >= 0:
                out[(_split_from_path(src, channel) or "", fn)] = src
        return out

    phase_src = _by_key(phase_source_files, phase_channel)
    mch_src = _by_key(mcherry_source_files, mcherry_channel)
    gfp_src = _by_key(gfp_source_files or [], gfp_channel)

    def _mask(src: Path, channel: str) -> Path:
        return _derived_mask_input(
            output_root,
            pos,
            src,
            channel,
            mcherry_channel=mcherry_channel,
            mcherry_mask_dir_name=mcherry_mask_dir_name,
        )

    inputs = [_mask(phase_src[k], phase_channel) for k in targets]
    if not mcherry_absent:
        inputs += [_mask(mch_src[k], mcherry_channel) for k in targets if k in mch_src]
    read_channels = [phase_channel]
    if intensity_verify or ratio_verify:
        inputs += [mch_src[k] for k in targets if k in mch_src]
        read_channels.append(mcherry_channel)
    if ratio_verify and gfp_source_files:
        inputs += [gfp_src[k] for k in targets if k in gfp_src]
        read_channels.append(gfp_channel)
    if gfp_mask_dir_name and not plane and not mcherry_absent:
        # The GFP evidence masks: a re-segmented GFP channel re-derives.
        inputs += [
            _gfp_evidence_mask_path(
                output_root, pos, gfp_src[k], gfp_channel, gfp_mask_dir_name
            )
            for k in targets
            if k in gfp_src
        ]
    params: dict[str, Any] = {
        "overlap_threshold": overlap_threshold,
        "intensity_verify": bool(intensity_verify),
        "mcherry_percentile": mcherry_percentile,
        "ratio_verify": bool(ratio_verify),
        "ratio_threshold": ratio_threshold,
        # The wash-out guard's two numbers: a record without them was
        # derived before the guard existed.
        "a3_dark_signal": A3_DARK_SIGNAL,
        "a3_washout_frame_share": A3_WASHOUT_FRAME_SHARE,
        # The debris rule and the pixel size its area is read in.
        "a3_min_area_um2": A3_MIN_AREA_UM2,
        "pixel_size_um": pixel_size_um,
        # Where a frame without its own GFP reference takes one.
        "gfp_reference_fallback": GFP_REFERENCE_FALLBACK,
        # The evidence blob guard: a record without it read blob labels.
        "evidence_blob_min_cells": EVIDENCE_BLOB_MIN_CELLS,
        # The role rule under a dropped blob: the sheet's binding it read.
        "blob_role_rule": {
            "ratio": BLOB_ROLE_RATIO,
            "red_is_prototroph": bool(red_is_prototroph),
        },
        "identity_rule": identity_rule,
        "plane_floor": plane_floor,
        "min_corroborated_cells": min_corroborated_cells,
        # Present only when the rule reads GFP evidence, so a mask_only or
        # plane record does not move.
        **(
            {
                "gfp_evidence": {
                    "dir": gfp_mask_dir_name,
                    "veto_cover": GFP_EVIDENCE_COVER,
                    "full_cover": GFP_EVIDENCE_FULL,
                    "small_area_um2": A3_MIN_AREA_UM2,
                    "no_evidence_band": list(NO_EVIDENCE_BAND),
                }
            }
            if gfp_mask_dir_name and not plane and not mcherry_absent
            else {}
        ),
        # Present only under the one-marker rule, so no two-colour record moves.
        **(
            {
                "single_marker": {
                    "mask_cover": MASK_MAJORITY_OVERLAP,
                    "confirmed_cover": OVERLAP_CONFIRMED,
                    "signal": SINGLE_MARKER_SIGNAL,
                    "floor_percentile": SINGLE_MARKER_FLOOR_PCT,
                    "min_confirmed": SINGLE_MARKER_MIN_CONFIRMED,
                }
            }
            if identity_rule == SINGLE_MARKER_RULE
            else {}
        ),
        "derive_mcherry": bool(derive_mcherry),
        "mcherry_absent": bool(mcherry_absent),
        # Carried identity: present only when a frame in scope is carried,
        # so a 1:1 experiment's record does not move.
        **(
            {
                "carry": {
                    "frames": frame_runs(carried),
                    "link_iou": CARRY_LINK_IOU,
                    "link_cover": CARRY_LINK_COVER,
                }
            }
            if (
                carried := sorted(
                    k[1] for k in targets if k not in mch_src and not mcherry_absent
                )
            )
            else {}
        ),
        "registration": {
            "crop_roi": list(crop_roi) if crop_roi is not None else None,
            "stab_rect": list(stab_rect) if stab_rect is not None else None,
            # Only when turned, so an older record does not move.
            **({"rotation_deg": float(rotation_deg)} if rotation_deg else {}),
            "first_frame_number": int(first_frame_number),
            # A channel with no source is left out; an older record keyed it True.
            "needs_transform": {
                ch: True if need is None else need
                for ch, need in (
                    (c, _source_transform_need(source_needs_transform, c))
                    for c in sorted(set(read_channels[1:]))
                )
                if need is not None or legacy_unread_transform
            },
            # A raw export's contrast applied on read: present only
            # then, so a stretched experiment's record does not move.
            **(
                {"restores_contrast": sorted(restored)}
                if (
                    restored := [
                        ch
                        for ch in sorted(set(read_channels[1:]))
                        if (source_restores_contrast or {}).get(ch)
                    ]
                )
                else {}
            ),
        },
    }
    gfp_dir = output_root / pos / gfp_channel
    mch_dir = output_root / pos / mcherry_channel
    directories: list[Path] = []
    for split in sorted({k[0] for k in targets}):
        directories.append(gfp_dir / split if split else gfp_dir)
        if derive_mcherry:
            directories.append(mch_dir / split if split else mch_dir)
    return inputs, params, directories


def _derivation_resume_decision(
    output_root: Path, pos: str, call: Mapping[str, Any], *, force: bool
) -> ResumeDecision:
    """May this derivation be skipped? Every directory in scope must hold a record of
    the CURRENT input schema, complete against the key above, with no frame skipped
    for an unreadable mask (a missing one is the fingerprint's to notice).

    The derivation was never resumed, so every segmentation re-run re-derived
    (a median 10.5 min/position over the share) and rewrote each derived
    mask, and the new mtimes invalidated tracking for every derived channel on an
    unchanged tree — measured on 20250529 Pos01+Pos16, tracking went from 18 skip
    to 12 redo after a no-change re-run.
    """
    inputs, params, directories = _derivation_record_key(output_root, pos, **call)
    if not directories:
        return ResumeDecision(False, "nothing in scope")
    # A record written while an unread red channel was keyed as needing the
    # transform still stands: the derivation it records is the same one, and
    # re-deriving every such monoculture position for a record's wording buys
    # nothing. back-compat: 2026-12-15 the key's needs_transform.
    _i, legacy_params, _d = _derivation_record_key(
        output_root, pos, **call, legacy_unread_transform=True
    )
    holes = 0
    for d in directories:
        decision = job_is_complete(
            d,
            inputs=inputs,
            params=params,
            check_inputs=True,
            owns_dir=False,
            name=DERIVED_MANIFEST_NAME,
            force=force,
        )
        if not decision.complete and not force and legacy_params != params:
            legacy = job_is_complete(
                d,
                inputs=inputs,
                params=legacy_params,
                check_inputs=True,
                owns_dir=False,
                name=DERIVED_MANIFEST_NAME,
                force=force,
            )
            if legacy.complete:
                decision = legacy
        rec_path = job_manifest_path(d, DERIVED_MANIFEST_NAME)
        if not force and rec_path.is_file():
            try:
                rec = json.loads(rec_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                return ResumeDecision(False, f"{d.name}/: unreadable record ({exc})")
            # Named before the generic mismatch it also produces: this record's
            # params and inputs were never this key's, so "parameters changed"
            # would point at a setting nobody changed (name the cause).
            if rec.get("input_schema") != DERIVED_INPUT_SCHEMA:
                return ResumeDecision(
                    False,
                    f"{d.name}/: record predates the derivation's resume (its inputs "
                    "were the masks alone) — derived once more",
                )
        else:
            rec = {}
        if not decision.complete:
            return ResumeDecision(False, f"{d.name}/: {decision.reason}")
        # A frame skipped for an UNREADABLE mask is retried — a share error passes.
        # One skipped for a missing mask or a shape mismatch is not: the inputs
        # fingerprint already moves when that mask appears or changes, and re-deriving
        # an unchanged hole on every run would cost the derivation #1 exists to save.
        if rec.get("n_skipped_unreadable"):
            return ResumeDecision(
                False,
                f"{d.name}/: {rec['n_skipped_unreadable']} frame(s) had an unreadable "
                "mask last time — retried",
            )
        if rec.get("n_skipped") and d.is_relative_to(
            output_root / pos / call["gfp_channel"]
        ):
            holes += int(rec["n_skipped"])  # frames, counted once (the GFP side)
    if holes:
        return ResumeDecision(
            True,
            f"complete ({holes} frame(s) in scope have no derivable mask, unchanged since)",
        )
    return ResumeDecision(True, "complete")


def _calibration_references(
    mc_means: np.ndarray,
    gfp_means: np.ndarray,
    overlap_arr: np.ndarray,
    raw_mc_img: np.ndarray,
    raw_gfp_img: np.ndarray,
    overlap_threshold: float,
    *,
    carried_gfp_ref: float | None = None,
) -> tuple[float, float, float, float] | None:
    """``(bg_mc, bg_gfp, mc_ref, gfp_ref)`` for one frame, or None when it cannot calibrate.

    The one door for the validated rule's per-frame calibration: the
    ratio pass decides on it and the identity confidence reports it, so
    the two can never be computed two ways. ``mc_means`` / ``gfp_means`` are the raw
    per-Phase-cell means, ``overlap_arr`` each cell's Omnipose mCherry coverage. The
    mCherry reference is the median of cells the mask covers above
    ``overlap_threshold`` — fewer than ``MIN_REFERENCE_CELLS`` of them and there is no
    reference. The GFP reference is the median of unmasked low-raw-ratio cells
    (``_gfp_reference_pool``); with too few of those it is ``carried_gfp_ref``, the
    position's last frame-made reference (GFP_REFERENCE_FALLBACK), and only without
    one the median of every cell.
    """
    confirmed = overlap_arr > overlap_threshold
    if int(confirmed.sum()) < MIN_REFERENCE_CELLS:
        return None
    bg_mc = float(np.percentile(raw_mc_img, BACKGROUND_PERCENTILE))
    bg_gfp = float(np.percentile(raw_gfp_img, BACKGROUND_PERCENTILE))
    mc_ref = max(float(np.median(mc_means[confirmed] - bg_mc)), 1.0)
    gfp_pool = _gfp_reference_pool(mc_means, gfp_means, overlap_arr)
    if int(gfp_pool.sum()) >= MIN_REFERENCE_CELLS:
        gfp_ref = max(float(np.median(gfp_means[gfp_pool] - bg_gfp)), 1.0)
    elif carried_gfp_ref is not None:
        gfp_ref = carried_gfp_ref
    else:
        gfp_ref = max(float(np.median(gfp_means - bg_gfp)), 1.0)
    return bg_mc, bg_gfp, mc_ref, gfp_ref


def _gfp_reference_pool(
    mc_means: np.ndarray,
    gfp_means: np.ndarray,
    overlap_arr: np.ndarray,
) -> np.ndarray:
    """The cells a frame's GFP reference may be read from: no mCherry-mask pixel and a
    raw ratio below GFP_REFERENCE_MAX_RAW_RATIO. One definition for the reference and
    for the derivation's question "did this frame make its own?"."""
    raw_ratio = mc_means / (mc_means + gfp_means + 1e-6)
    return (overlap_arr <= 0.0) & (raw_ratio < GFP_REFERENCE_MAX_RAW_RATIO)


def _label_confidences(
    mask: np.ndarray,
    raw_mc_img: np.ndarray,
    raw_gfp_img: np.ndarray,
    refs: tuple[float, float, float, float] | None,
    *,
    own: str,
) -> tuple[dict[str, float], dict[str, float]]:
    """``(share, calibrated)`` per label of a DERIVED mask, for the colour it was called.

    ``share`` is the raw share of the called colour, ``own / (mc + gfp)`` over the
    label's pixels — for GFP exactly ``1 -`` the ratio the retired
    ``gfp_assignment_confidence.json`` held, for mCherry exactly that ratio.
    ``calibrated`` is the same share after each channel is expressed above the
    frame's dark floor as a fraction of the frame's reference cell
    (``_calibration_references``); for a Phase cell called mCherry it is the very
    number the validated rule compares with ``calibrated_ratio_threshold``. A label
    with no signal above background in either channel scores 0 — nothing supports
    its call. Absent (not a default) when ``refs`` is None.
    """
    share: dict[str, float] = {}
    calibrated: dict[str, float] = {}
    counts = _LabelCounts(mask)
    labels = counts.present()
    labels = labels[labels != 0]
    if not labels.size:
        return share, calibrated
    mc_means = np.atleast_1d(counts.mean(raw_mc_img, labels))
    gfp_means = np.atleast_1d(counts.mean(raw_gfp_img, labels))
    ratio = mc_means / (mc_means + gfp_means + 1e-6)
    own_share = (
        ratio
        if own == "mcherry"  # acquisition-level: role keying
        else 1.0 - ratio
    )
    cal = None
    if refs is not None:
        bg_mc, bg_gfp, mc_ref, gfp_ref = refs
        mc_cal = np.clip(mc_means - bg_mc, 0.0, None) / mc_ref
        gfp_cal = np.clip(gfp_means - bg_gfp, 0.0, None) / gfp_ref
        own_cal = (
            mc_cal
            if own == "mcherry"  # acquisition-level: role keying
            else gfp_cal
        )
        cal = own_cal / (mc_cal + gfp_cal + 1e-6)
    for i, lab in enumerate(labels.tolist()):
        share[str(lab)] = round(max(0.0, min(1.0, float(own_share[i]))), 4)
        if cal is not None:
            calibrated[str(lab)] = round(max(0.0, min(1.0, float(cal[i]))), 4)
    return share, calibrated


def _frame_signals(
    phase_mask: np.ndarray,
    phase_labels: np.ndarray,
    raw_mc_img: np.ndarray,
    raw_gfp_img: np.ndarray,
    *,
    counts: _LabelCounts | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Per-cell mean above the frame's own dark floor, both channels, one C pass each;
    ``counts`` is ``phase_mask``'s, when the caller already holds it."""
    counts = counts if counts is not None else _LabelCounts(phase_mask)
    bg_mc = float(np.percentile(raw_mc_img, BACKGROUND_PERCENTILE))
    bg_gfp = float(np.percentile(raw_gfp_img, BACKGROUND_PERCENTILE))
    mc = np.atleast_1d(counts.mean(raw_mc_img, phase_labels)) - bg_mc
    gfp = np.atleast_1d(counts.mean(raw_gfp_img, phase_labels)) - bg_gfp
    return np.clip(mc, 0.0, None), np.clip(gfp, 0.0, None)


def _plane_reference_from_frame(
    overlap_arr: np.ndarray, mc_sig: np.ndarray, gfp_sig: np.ndarray
) -> tuple[float | None, float | None]:
    """What a bright cell of each colour shows in THIS frame, or None when the frame
    cannot say. mCherry: the median of cells the Omnipose mask confirms
    (>= OVERLAP_CONFIRMED). GFP: the median of unmasked cells whose raw ratio is
    low. Either needs MIN_REFERENCE_CELLS — the same evidence v1's calibration uses,
    so a frame with no confirmed mCherry cell sets no mCherry scale, and on an empty
    channel nobody ever clears a floor that was never set."""
    confirmed = overlap_arr >= OVERLAP_CONFIRMED
    mc_ref = (
        float(np.median(mc_sig[confirmed]))
        if int(confirmed.sum()) >= MIN_REFERENCE_CELLS
        else None
    )
    raw_ratio = mc_sig / (mc_sig + gfp_sig + 1e-6)
    pool = (overlap_arr <= 0.0) & (raw_ratio < GFP_REFERENCE_MAX_RAW_RATIO)
    gfp_ref = (
        float(np.median(gfp_sig[pool]))
        if int(pool.sum()) >= MIN_REFERENCE_CELLS
        else None
    )
    if mc_ref is not None and mc_ref < 1.0:
        mc_ref = None
    if gfp_ref is not None and gfp_ref < 1.0:
        gfp_ref = None
    return mc_ref, gfp_ref


def _plane_call(
    overlap_arr: np.ndarray,
    mc_sig: np.ndarray,
    gfp_sig: np.ndarray,
    *,
    mc_ref: float | None,
    gfp_ref: float | None,
    floor: float = PLANE_FLOOR,
    ratio_threshold: float = 0.75,
) -> np.ndarray:
    """One class per cell — GFP_CLASS, MCH_CLASS or UNASSIGNED_CLASS — from both signals
    in absolute terms. Symmetric by construction: swap the channels and nothing changes.

    A cell clearing ONE floor is that colour. Clearing NEITHER is unassigned — never a
    default channel, which is the v1 leak under an mCherry prototroph. Clearing BOTH is
    the one place a ratio is sound, because both magnitudes are real: mCherry-dominant
    (> ratio_threshold) is mCherry, GFP-dominant (< 1 - ratio_threshold) is GFP, and in
    between the Omnipose mask decides on majority or the cell is unassigned. A channel
    with no reference (mc_ref / gfp_ref None) has no floor anyone can clear.

    Dimness therefore lowers a cell's CLASS CONFIDENCE — it may fall to unassigned —
    but can never flip its colour, which is the defect the ratio alone had on a deep,
    starved GFP cell.
    """
    n = overlap_arr.size
    cls = np.full(n, UNASSIGNED_CLASS, dtype=np.int8)
    if n == 0:
        return cls
    mc_cal = mc_sig / mc_ref if mc_ref else np.zeros(n)
    gfp_cal = gfp_sig / gfp_ref if gfp_ref else np.zeros(n)
    above_m = mc_cal >= floor
    above_g = gfp_cal >= floor
    cls[above_m & ~above_g] = MCH_CLASS
    cls[above_g & ~above_m] = GFP_CLASS
    both = above_m & above_g
    if np.any(both):
        ratio = mc_cal / (mc_cal + gfp_cal + 1e-6)
        cls[both & (ratio > ratio_threshold)] = MCH_CLASS
        cls[both & (ratio < 1.0 - ratio_threshold)] = GFP_CLASS
        band = both & (ratio <= ratio_threshold) & (ratio >= 1.0 - ratio_threshold)
        # In the band the segmenter decides: an Omnipose mCherry majority is mCherry.
        # Without one the cell goes to the channel that has NO segmenter whose silence
        # could count against it — GFP, today, because only mCherry is Omnipose-
        # segmented in the derived mode; a bright GFP cell beside a bright auxotroph
        # carries that neighbour's bleed and no mask, and measured on 20260804 Pos17
        # the earlier "no mask -> unassigned" dropped 16-33 real prototrophs a frame.
        # Symmetric at the level of EVIDENCE: segment GFP with Omnipose too and this
        # branch becomes mask-vs-mask (plan §2.2).
        cls[band & (overlap_arr >= MASK_MAJORITY_OVERLAP)] = MCH_CLASS
        cls[band & (overlap_arr < MASK_MAJORITY_OVERLAP)] = GFP_CLASS
    return cls


#: Carried identity: a Phase cell on a frame with no fluorescence is
#: linked to the previous frame's cell by one-to-one mutual-best IoU at least
#: CARRY_LINK_IOU, and a cell that leaves unmatched (a daughter, a reshaped outline)
#: to the previous cell covering at least CARRY_LINK_COVER of its own area. Measured
#: on six 61-frame windows of two real 1:1 experiments (one per microscope) with the
#: calls hidden on 2 of every 3 frames: 0.5 / 0.3 left 4-10% of bulk cell-frames
#: unassigned, 0.3 / 0.2 left 0.3-0.7% with no rise in wrong calls (bulk 0.00-0.02%,
#: interface 0.07-1.2%, about the real calls' own frame-to-frame flip rate there;
#: 6.9% on one 262-cell interface where that flip rate was 9%). Checked on five
#: windows of five other experiments the thresholds never saw: bulk wrong
#: 0.00-0.09%, interface wrong 0.03-1.3% and unassigned 0.5-3.3%. The per-window
#: numbers are on the tracker.
CARRY_LINK_IOU = 0.2
CARRY_LINK_COVER = 0.3
#: Carry states that are not a class: no call reached the cell yet, or two did and
#: they disagree.
_CARRY_PENDING, _CARRY_CONFLICT = -1, -2


def _link_to_previous(cur: np.ndarray, prev: np.ndarray) -> dict[int, int]:
    """``{label in cur: label in prev}``: each Phase cell's cell on the frame before.

    One-to-one first (mutual best IoU >= `CARRY_LINK_IOU`); a cell that leaves
    unmatched takes the previous cell covering >= `CARRY_LINK_COVER` of its area, so
    both daughters of a division link to their mother. Unlinked cells are absent.
    """
    both = (cur > 0) & (prev > 0)
    if not both.any():
        return {}
    width = int(prev.max()) + 1
    pair_keys, counts = np.unique(
        cur[both].astype(np.int64) * width + prev[both].astype(np.int64),
        return_counts=True,
    )
    cur_l, prev_l = pair_keys // width, pair_keys % width
    area_cur = np.bincount(cur.ravel())
    area_prev = np.bincount(prev.ravel())
    iou = counts / (area_cur[cur_l] + area_prev[prev_l] - counts)
    best_cur: dict[int, tuple[int, float]] = {}
    best_prev: dict[int, tuple[int, float]] = {}
    best_cover: dict[int, tuple[int, int]] = {}
    for a, b, v, n in zip(
        cur_l.tolist(), prev_l.tolist(), iou.tolist(), counts.tolist(), strict=True
    ):
        if a not in best_cur or v > best_cur[a][1]:
            best_cur[a] = (b, v)
        if b not in best_prev or v > best_prev[b][1]:
            best_prev[b] = (a, v)
        if a not in best_cover or n > best_cover[a][1]:
            best_cover[a] = (b, n)
    links = {
        a: b for a, (b, n) in best_cover.items() if n / area_cur[a] >= CARRY_LINK_COVER
    }
    links.update(
        {
            a: b
            for a, (b, v) in best_cur.items()
            if v >= CARRY_LINK_IOU and best_prev[b][0] == a
        }
    )
    return links


def _carry_identity(
    order: Sequence[tuple],
    called: Mapping[tuple, Mapping[int, int]],
    labels: Mapping[tuple, Sequence[int]],
    links: Mapping[tuple, tuple[tuple, Mapping[int, int]]],
) -> dict[tuple, dict[int, tuple[int, str]]]:
    """Each carried frame's cells: ``{key: {label: (class, how)}}``.

    ``order`` is the frames in time order; ``called`` holds each fluorescence
    frame's own calls (never overridden), ``labels`` each carried frame's Phase
    labels, and ``links[key] = (previous key, {label: previous label})`` the Phase
    links (`_link_to_previous`), absent where the chain breaks. A cell carries the
    latest call before it along its links (``carried``; a daughter its mother's);
    one with none takes the next call after it (``back_filled``); one whose forward
    and backward calls disagree, or whose descendants' calls disagree, is
    unassigned (``conflict``): the link swapped strains somewhere, and the frame
    cannot say where, so no vote is taken. A cell neither call reaches is
    unassigned (``unresolved``). An UNASSIGNED call carries no information either
    way.
    """

    def _known(v: int) -> bool:
        return v in (GFP_CLASS, MCH_CLASS)

    fwd: dict[tuple, dict[int, int]] = {}
    for key in order:
        if key in called:
            fwd[key] = dict(called[key])
            continue
        prev_key, lk = links.get(key, (None, {}))
        before = fwd.get(prev_key, {}) if prev_key is not None else {}
        fwd[key] = {
            lab: before.get(lk[lab], _CARRY_PENDING) if lab in lk else _CARRY_PENDING
            for lab in labels.get(key, ())
        }
    # Backward: what the next frame's cells linked to each cell were called.
    children: dict[tuple, dict[int, set[int]]] = {}
    bwd: dict[tuple, dict[int, int]] = {}
    for key in reversed(order):
        if key in called:
            bwd[key] = dict(called[key])
        else:
            mine = children.get(key, {})
            bwd[key] = {}
            for lab in labels.get(key, ()):
                vals = mine.get(lab, set())
                bwd[key][lab] = (
                    _CARRY_CONFLICT
                    if _CARRY_CONFLICT in vals or len(vals) > 1
                    else next(iter(vals))
                    if vals
                    else _CARRY_PENDING
                )
        if key in links:
            prev_key, lk = links[key]
            sink = children.setdefault(prev_key, {})
            for lab, prev_lab in lk.items():
                v = bwd[key].get(lab, _CARRY_PENDING)
                if _known(v) or v == _CARRY_CONFLICT:
                    sink.setdefault(prev_lab, set()).add(v)
    out: dict[tuple, dict[int, tuple[int, str]]] = {}
    for key in order:
        if key in called:
            continue
        res: dict[int, tuple[int, str]] = {}
        for lab in labels.get(key, ()):
            f, b = fwd[key][lab], bwd[key][lab]
            if _known(f):
                if b == _CARRY_CONFLICT or (_known(b) and b != f):
                    res[lab] = (UNASSIGNED_CLASS, "conflict")
                else:
                    res[lab] = (f, "carried")
            elif b == _CARRY_CONFLICT:
                res[lab] = (UNASSIGNED_CLASS, "conflict")
            elif _known(b):
                res[lab] = (b, "back_filled")
            else:
                res[lab] = (UNASSIGNED_CLASS, "unresolved")
        out[key] = res
    return out


def _derive_gfp_masks(
    output_root: Path,
    pos: str,
    *,
    gfp_channel: str,
    phase_channel: str,
    mcherry_channel: str,
    phase_source_files: list[Path],
    mcherry_source_files: list[Path],
    gfp_source_files: list[Path] | None = None,
    overlap_threshold: float = OVERLAP_CONFIRMED,
    intensity_verify: bool = False,
    mcherry_percentile: float = MCHERRY_RESTORE_PERCENTILE,
    ratio_verify: bool = False,
    ratio_threshold: float = 0.75,
    crop_roi: tuple[int, int, int, int] | None = None,
    stab_shifts: list[tuple[float, float]] | None = None,
    stab_rect: Any = None,
    rotation_deg: float = 0.0,
    first_frame_number: int = 1,
    source_needs_transform: Mapping[str, bool] | None = None,
    source_restores_contrast: Mapping[str, bool] | None = None,
    mcherry_mask_dir_name: str | None = None,
    derive_mcherry: bool = False,
    mcherry_absent: bool = False,
    identity_rule: str = "validated",
    plane_floor: float = PLANE_FLOOR,
    min_corroborated_cells: int = MIN_CORROBORATED_CELLS,
    pixel_size_um: float = DEFAULT_PIXEL_SIZE_UM,  # run() passes the config's own
    red_is_prototroph: bool = False,
    gfp_mask_dir_name: str | None = None,
    carry_frames: Iterable[int] = (),
) -> int:
    """Derive the GFP masks, and optionally the mCherry masks, from the Phase geometry.

    Each Phase cell lands in at most one channel (an unassigned cell in neither). With
    ``derive_mcherry``, `_emit_masks` can also keep an Omnipose mCherry object that
    touches no Phase cell. ``mcherry_mask_dir_name`` is the folder Omnipose's mCherry
    masks are read from. Returns the number of frames derived.

    ``source_needs_transform`` says, per fluorescence channel, whether its frames still
    need the crop and stabilisation. Phase's answer does not hold for the others,
    because ``_resolve_channel_source`` picks denoised or raw per channel.
    Without a mapping every source takes ``crop_roi`` and ``stab_shifts``. A channel a
    mapping does not name has no source, as the record says
    (`_source_transform_need`): handed its frames to read, the derivation raises
    `ValueError` naming it before any mask is written.

    ``stab_rect``, the rect behind ``stab_shifts``, is only recorded
    (``_derivation_record_key``). ``_derivation_resume_decision`` decides whether to
    call this function.

    ``carry_frames`` were not acquired in the mCherry channel. Their cells
    take the nearest called frame's identity along the Phase links (`_link_to_previous`,
    `_carry_identity`). A frame with fluorescence is never overridden.
    """
    # The record's key, from the arguments as passed (before the plane/absent
    # overrides below, which the key applies itself).
    record_inputs, record_params, record_dirs = _derivation_record_key(
        output_root,
        pos,
        gfp_channel=gfp_channel,
        phase_channel=phase_channel,
        mcherry_channel=mcherry_channel,
        phase_source_files=phase_source_files,
        mcherry_source_files=mcherry_source_files,
        gfp_source_files=gfp_source_files,
        overlap_threshold=overlap_threshold,
        intensity_verify=intensity_verify,
        mcherry_percentile=mcherry_percentile,
        ratio_verify=ratio_verify,
        ratio_threshold=ratio_threshold,
        crop_roi=crop_roi,
        stab_rect=stab_rect,
        rotation_deg=rotation_deg,
        first_frame_number=first_frame_number,
        source_needs_transform=source_needs_transform,
        source_restores_contrast=source_restores_contrast,
        mcherry_mask_dir_name=mcherry_mask_dir_name,
        derive_mcherry=derive_mcherry,
        mcherry_absent=mcherry_absent,
        identity_rule=identity_rule,
        plane_floor=plane_floor,
        min_corroborated_cells=min_corroborated_cells,
        pixel_size_um=pixel_size_um,
        red_is_prototroph=red_is_prototroph,
        gfp_mask_dir_name=gfp_mask_dir_name,
        carry_frames=carry_frames,
    )
    from skimage.measure import label as label_make

    from friendchip.runners._helpers import save_json_atomic

    def _mask_path(src: Path, channel: str) -> Path:
        return _derived_mask_input(
            output_root,
            pos,
            src,
            channel,
            mcherry_channel=mcherry_channel,
            mcherry_mask_dir_name=mcherry_mask_dir_name,
        )

    # Key by (split, frame) to correctly handle multi-split experiments where
    # different splits share the same frame numbers.
    phase_map: dict[tuple[str, int], tuple[Path, Path]] = {}
    for src in phase_source_files:
        fn = _frame_number_from_name(src)
        if fn >= 0:
            split_key = _split_from_path(src, phase_channel) or ""
            phase_map[(split_key, fn)] = (src, _mask_path(src, phase_channel))

    mcherry_map: dict[tuple[str, int], Path] = {}
    mcherry_src_map: dict[tuple[str, int], Path] = {}
    for src in mcherry_source_files:
        fn = _frame_number_from_name(src)
        if fn >= 0:
            split_key = _split_from_path(src, mcherry_channel) or ""
            mcherry_map[(split_key, fn)] = _mask_path(src, mcherry_channel)
            mcherry_src_map[(split_key, fn)] = src

    single_marker = identity_rule == SINGLE_MARKER_RULE
    plane = identity_rule == "plane"
    if plane:
        # The plane needs both magnitudes on every frame; v1's toggles are the
        # loader's switches, so turn them on here rather than teach it a third mode.
        intensity_verify = True
        ratio_verify = True
    # What the DECLARED rule needs off the disk on every frame: `mask_only` needs
    # nothing, `validated`'s ratio pass needs both images, `plane` is defined in the
    # two-channel plane and needs both. With no partner channel the rule is neither of
    # those but the declared-monoculture rule — every Phase cell is the one
    # strain that IS here — and it needs no fluorescence at all.
    needs_mc_signal = bool(intensity_verify or ratio_verify) and not mcherry_absent
    needs_gfp_signal = bool(ratio_verify) and not mcherry_absent
    # The identity confidence is measured whenever the rule reads fluorescence;
    # `mask_only` reads none, so its sidecar says so instead of carrying a number.
    # One marker has no second colour to take a share of.
    measure_confidence = bool(intensity_verify or ratio_verify) and not single_marker
    gfp_src_map: dict[tuple[str, int], Path] | None = None
    if ratio_verify and gfp_source_files:
        gfp_src_map = {}
        for src in gfp_source_files:
            fn = _frame_number_from_name(src)
            if fn >= 0:
                split_key = _split_from_path(src, gfp_channel) or ""
                gfp_src_map[(split_key, fn)] = src
    # A source read below that the mapping leaves out is one the record says no
    # source reads: refused here, so the record and the reads cannot disagree on
    # its transform.
    read_sources = [
        *(
            [mcherry_channel]
            if (intensity_verify or ratio_verify) and mcherry_src_map
            else []
        ),
        *([gfp_channel] if gfp_src_map else []),
    ]
    unnamed = [
        ch
        for ch in read_sources
        if _source_transform_need(source_needs_transform, ch) is None
    ]
    if unnamed:
        raise ValueError(
            f"{pos}: {', '.join(unnamed)} frames are read, but source_needs_transform "
            "does not say whether they still need the crop and stabilisation"
        )
    # The GFP evidence masks, by the same frame key. Only the validated rule
    # reads them; a frame without one falls back to the rule as it was before.
    gfp_evidence_on = bool(gfp_mask_dir_name) and not plane and not mcherry_absent
    gfp_ev_map: dict[tuple[str, int], Path] = {}
    if gfp_evidence_on and gfp_src_map is not None:
        assert gfp_mask_dir_name is not None
        gfp_ev_map = {
            k: _gfp_evidence_mask_path(
                output_root, pos, src, gfp_channel, gfp_mask_dir_name
            )
            for k, src in gfp_src_map.items()
        }

    # With no mCherry strain at this position there are no Omnipose mCherry masks
    # to intersect with, and the plain intersection returned 0 — which reads as
    # "derivation produced nothing" and took the position down with it. Every Phase
    # cell is the one strain that IS there, so derive against an empty partner.
    # One door with the verifier ([INV-11]): which frames this
    # derivation writes, and the stem each one lands under.
    gfp_targets = _derived_frame_targets(
        phase_source_files,
        mcherry_source_files,
        phase_channel=phase_channel,
        mcherry_channel=mcherry_channel,
        target_channel=gfp_channel,
        mcherry_absent=mcherry_absent,
        carry_frames=() if mcherry_absent else carry_frames,
    )
    if mcherry_absent:
        derive_mcherry = False
    common = sorted(gfp_targets)
    # The frames whose identity is carried: targets with no mCherry
    # source frame, which `_derived_frame_targets` admits only from `carry_frames`.
    carry_keys = (
        frozenset()
        if mcherry_absent
        else frozenset(k for k in common if k not in mcherry_map)
    )
    # A Phase frame with no mCherry frame that the export did NOT record as skipped
    # gets no derived mask: say so, never a silent coarser cadence.
    uncovered = sorted(k[1] for k in phase_map if k not in gfp_targets)
    if uncovered and not mcherry_absent:
        logger.warning(
            "%s: %d Phase frame(s) have no %s frame and no record that it was not "
            "acquired (first: %s), so they get no derived mask and the tracks skip "
            "them. If the microscope took %s less often than Phase, re-run "
            "bio2tiff",
            pos,
            len(uncovered),
            mcherry_channel,
            uncovered[0],
            mcherry_channel,
        )
    gfp_output_dir = output_root / pos / gfp_channel
    mcherry_output_dir = output_root / pos / mcherry_channel
    # A previous derivation's record must not survive this attempt: if this one is
    # killed part-way, or writes fewer frames than it did, that record would vouch
    # for a directory that is now a mixture of two runs. Dropped
    # BEFORE the first write, not rewritten after the last — and before the
    # empty-scope return too, which used to leave it standing.
    for claim_root in (gfp_output_dir, mcherry_output_dir if derive_mcherry else None):
        if claim_root is None or not claim_root.is_dir():
            continue
        for stale_claim in claim_root.rglob(DERIVED_MANIFEST_NAME):
            stale_claim.unlink(missing_ok=True)
    # Derived masks replace the off mode's cleaned copy under the same names, and its
    # record would vouch for them if the mode is flipped back.
    if derive_mcherry and mcherry_output_dir.is_dir():
        job_manifest_path(mcherry_output_dir).unlink(missing_ok=True)
    if not common:
        return 0

    gfp_output_dir.mkdir(parents=True, exist_ok=True)
    if derive_mcherry:
        mcherry_output_dir.mkdir(parents=True, exist_ok=True)

    derived = 0
    # Frames the declared rule could not be applied to (a fluorescence image
    # missing, unreadable or the wrong shape) — warned about once at the end.
    rule_unavailable = 0
    # The position's last frame-made GFP reference, carried into a frame too short of
    # GFP cells to make its own (GFP_REFERENCE_FALLBACK). Frames are
    # processed in order, one at a time, so this is the latest such frame read.
    last_gfp_ref: float | None = None

    def _frame_calibration(
        mc_means: np.ndarray,
        gfp_means: np.ndarray,
        overlap_arr: np.ndarray,
        raw_mc_img: np.ndarray,
        raw_gfp_img: np.ndarray,
    ) -> tuple[tuple[float, float, float, float] | None, str | None]:
        """This frame's references and where its GFP reference came from: ``frame``,
        ``carried`` or ``every_cell`` (None when it cannot calibrate)."""
        nonlocal last_gfp_ref
        carried = last_gfp_ref
        refs = _calibration_references(
            mc_means,
            gfp_means,
            overlap_arr,
            raw_mc_img,
            raw_gfp_img,
            overlap_threshold,
            carried_gfp_ref=carried,
        )
        if refs is None:
            return None, None
        pool = _gfp_reference_pool(mc_means, gfp_means, overlap_arr)
        if int(pool.sum()) >= MIN_REFERENCE_CELLS:
            last_gfp_ref = refs[3]
            return refs, "frame"
        return refs, ("carried" if carried is not None else "every_cell")

    # Plane mode: {out_dir: {gfp_stem: per-frame record}} — counts per class and
    # whether each channel is corroborated; the presence window is derived from it.
    plane_frames: dict[Path, dict[str, dict[str, Any]]] = {}
    plane_refs: tuple[float | None, float | None] = (None, None)
    # {out_dir: {"channel": "gfp"|"mcherry", "frames": {stem: entry}}} — the
    # identity-confidence sidecar per derived directory (IDENTITY_CONFIDENCE_NAME).
    confidence_data: dict[Path, dict[str, Any]] = {}
    #: Per fluorescence channel: apply a raw export's contrast on read.
    restores = dict(source_restores_contrast or {})

    def _registration(
        channel: str, frame: int
    ) -> tuple[tuple[float, float], tuple[int, int, int, int] | None, float]:
        """The transform THIS channel's source still needs to reach the mask space.

        The shift is keyed to ``first_frame_number`` — the Phase listing's first
        frame — for every channel, because the shifts are Phase's; a ``StabShifts``
        ignores it and looks the absolute frame number up. What is per-channel is
        WHETHER the transform applies at all: a denoised source is already
        registered and cropped, a raw one is not.
        """
        # Never None here: a read channel the mapping leaves out was refused above.
        if _source_transform_need(source_needs_transform, channel) is False:
            return (0.0, 0.0), None, 0.0
        shift = (
            _shift_for_frame(stab_shifts, frame, first_frame_number)
            if stab_shifts
            else (0.0, 0.0)
        )
        return shift, crop_roi, rotation_deg

    #: Frames whose masks exist but could not be read (set from the read-ahead
    #: threads; one add per distinct key).
    unreadable_keys: set[tuple] = set()
    #: Evidence labels dropped as blobs per frame key, set from the
    #: read-ahead threads (one assignment per distinct key).
    blobs_dropped: dict[tuple, int] = {}
    #: The pixels of those dropped labels, per frame key; popped when the frame is used.
    blob_pixels: dict[tuple, np.ndarray] = {}

    def _read_frame(key: tuple) -> tuple | None:
        """Everything one frame needs off the disk, in one place so it can be read
        AHEAD of the loop. Returns None for a frame the loop would have skipped, so
        the skip conditions stay exactly where they were — this changes WHEN the
        bytes are fetched, never which frames are derived or what is computed."""
        _phase_src, phase_mask_path = phase_map[key]
        if not phase_mask_path.exists():
            return None
        if key in carry_keys:
            # No fluorescence on this frame: only its Phase cells, to be linked.
            carry_mask = _load_image(phase_mask_path)
            if carry_mask is None:
                unreadable_keys.add(key)
                return None
            return ("carry", carry_mask)
        mcherry_mask_path = None if mcherry_absent else mcherry_map.get(key)
        if not mcherry_absent and (
            mcherry_mask_path is None or not mcherry_mask_path.exists()
        ):
            return None
        phase_mask = _load_image(phase_mask_path)
        mcherry_mask = (
            None
            if phase_mask is None
            else np.zeros_like(phase_mask)
            if mcherry_mask_path is None
            else _load_image(mcherry_mask_path)
        )
        if phase_mask is None or mcherry_mask is None:
            # Present but unreadable: the one skip a retry can fix (a transient
            # share error), so the record counts it apart.
            unreadable_keys.add(key)
            return None
        if phase_mask.shape != mcherry_mask.shape:
            return None
        # Masks written before the whole-field guard existed can still
        # carry a label covering the frame; as majority evidence it would call
        # every Phase cell mCherry, so it is dropped at read time too.
        mcherry_mask, _ = _drop_field_labels(mcherry_mask)
        # A label calling several Phase cells is a blob, not a red cell.
        unguarded = mcherry_mask
        # With one marker the second colour that could call those cells is missing.
        n_blobs = 0
        if not single_marker:
            mcherry_mask, n_blobs = _drop_blob_labels(mcherry_mask, phase_mask)
        if n_blobs:
            blobs_dropped[key] = n_blobs
            blob_pixels[key] = (unguarded > 0) & ~(mcherry_mask > 0)
        raw_mc_img = None
        if (intensity_verify or ratio_verify) and key in mcherry_src_map:
            mc_shift, mc_roi, mc_rot = _registration(mcherry_channel, key[1])
            raw_mc_img = _load_intensity_for_verification(
                mcherry_src_map[key],
                mc_roi,
                mc_shift,
                restore_contrast=restores.get(mcherry_channel, False),
                rotation_deg=mc_rot,
            )
            if raw_mc_img is not None and raw_mc_img.shape != phase_mask.shape:
                raw_mc_img = None
        raw_gfp_img = None
        if ratio_verify and gfp_src_map is not None and key in gfp_src_map:
            gfp_shift, gfp_roi, gfp_rot = _registration(gfp_channel, key[1])
            raw_gfp_img = _load_intensity_for_verification(
                gfp_src_map[key],
                gfp_roi,
                gfp_shift,
                restore_contrast=restores.get(gfp_channel, False),
                rotation_deg=gfp_rot,
            )
            if raw_gfp_img is not None and raw_gfp_img.shape != phase_mask.shape:
                raw_gfp_img = None
        # The GFP evidence: None when this frame has none (missing,
        # unreadable or the wrong shape), and the frame then runs the rule as it was.
        gfp_evidence = None
        ev_path = gfp_ev_map.get(key)
        if ev_path is not None and ev_path.exists():
            gfp_evidence = _load_image(ev_path)
            if gfp_evidence is not None and gfp_evidence.shape != phase_mask.shape:
                gfp_evidence = None
        return phase_mask, mcherry_mask, raw_mc_img, raw_gfp_img, gfp_evidence

    # Read ahead and write behind on a small thread pool: the work per frame is 8
    # round-trips to the share against 23 ms of arithmetic (see DERIVE_IO_THREADS).
    # Frames are still PROCESSED in order and one at a time; only the fetching and
    # the storing overlap — a read-ahead window, not a job loop, so it stays a raw
    # pool (RawThreadPoolsAreDocumentedTests). In-flight frames are bounded by the window,
    # so memory does not scale with the split length.
    if plane:
        plane_refs = _plane_position_reference(
            [k for k in common if k not in carry_keys],
            _read_frame,
        )
        logger.info(
            "%s: plane references mCherry=%s GFP=%s (floor %.2f, corroboration >= %d)",
            pos,
            "none" if plane_refs[0] is None else f"{plane_refs[0]:.0f}",
            "none" if plane_refs[1] is None else f"{plane_refs[1]:.0f}",
            plane_floor,
            min_corroborated_cells,
        )
    # raw-pool-exempt: read-ahead/write-behind window inside one job, 8 measured
    io_pool = ThreadPoolExecutor(
        max_workers=DERIVE_IO_THREADS, thread_name_prefix="derive-io"
    )
    pending_writes: deque = deque()
    #: {output dir: [file names written]} — the derivation's own manifest is built
    #: from what it ACTUALLY wrote, never from what it meant to write.
    written: dict[Path, list[str]] = {}
    #: {output dir: frames in scope that could not be derived} — see the skip branch.
    skipped: Counter[Path] = Counter()
    #: ...of which the masks were present but unreadable: a resume retries those.
    skipped_unreadable: Counter[Path] = Counter()

    def _submit_write(path: Path, array: np.ndarray) -> None:
        """Queue an atomic write, and keep the queue from growing without bound.

        Draining the oldest when the window is full also means a write failure
        surfaces here — inside the loop, on the frame that caused it — rather than
        being swallowed at the end.
        """
        written.setdefault(path.parent, []).append(path.name)
        pending_writes.append(io_pool.submit(save_tiff_atomic, path, array))
        while len(pending_writes) > 4 * DERIVE_IO_THREADS:
            pending_writes.popleft().result()

    # Carried identity's state: the frames in time order, each called
    # frame's own calls, each carried frame's Phase labels, and the Phase links.
    carry_order: list[tuple] = []
    carry_called: dict[tuple, dict[int, int]] = {}
    carry_labels: dict[tuple, list[int]] = {}
    carry_links: dict[tuple, tuple[tuple, dict[int, int]]] = {}
    prev_phase: np.ndarray | None = None
    prev_key: tuple | None = None

    def _emit_masks(
        key: tuple,
        phase_mask: np.ndarray,
        classification: Mapping[int, int],
        mcherry_mask: np.ndarray | None,
        mch_present: bool,
    ) -> tuple[Path, str, np.ndarray, Path | None, str | None, np.ndarray | None, int]:
        """Write one frame's derived masks from its final classification: the GFP
        channel (every Phase cell called GFP, relabelled, boundary-cleaned) and, with
        ``derive_mcherry``, the mCherry channel (every cell called mCherry plus the
        Omnipose objects ``mcherry_mask`` holds that touch no Phase cell, when the
        frame has a corroborated mCherry population). A carried frame passes no
        ``mcherry_mask``: it has no Omnipose objects to admit. With carried frames in
        scope no frame admits them: a cell only fluorescence finds would
        be present on every Nth frame, flickering in tracking and in every partner
        count; they are still counted. Returns the count found."""
        phase_src = phase_map[key][0]
        gfp_mask = phase_mask.copy()
        mcherry_labels = [
            lab for lab, cls in classification.items() if cls == MCH_CLASS
        ]
        not_gfp = [lab for lab, cls in classification.items() if cls != GFP_CLASS]
        if not_gfp:
            gfp_mask[_in_labels(phase_mask, not_gfp)] = 0
        relabeled = label_make(gfp_mask, background=0).astype(np.uint16, copy=False)
        if np.any(relabeled):
            relabeled = _clean_boundary(relabeled).astype(np.uint16, copy=False)
        split = _split_from_path(phase_src, phase_channel)
        out_dir = gfp_output_dir / split if split else gfp_output_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        gfp_stem = gfp_targets[key]
        # No outline file beside it: accessory_masks computes the outline from
        # the mask (`label_outlines`).
        _submit_write(out_dir / f"{gfp_stem}_cp_masks.tif", relabeled)
        if not derive_mcherry:
            return out_dir, gfp_stem, relabeled, None, None, None, 0
        # The mCherry channel from the same geometry: every Phase cell the
        # rule called mCherry, plus Omnipose objects that touch no Phase cell
        # (a cell the Phase segmentation missed; measured 0-1 per frame on
        # 20260827). An Omnipose object sitting on a cell the rule called
        # GFP is mask bleed and is dropped. Relabelled and boundary-cleaned
        # like the GFP side so the two channels are built identically.
        mch_mask = phase_mask.copy()
        if mcherry_labels:
            mch_mask[~_in_labels(phase_mask, mcherry_labels)] = 0
        else:
            mch_mask[:] = 0
        n_orphans = 0
        if mcherry_mask is not None:
            omni_counts = _LabelCounts(mcherry_mask)
            omni_labels = omni_counts.present()
            omni_labels = omni_labels[omni_labels != 0]
            if not mch_present:
                # No corroborated mCherry population in this frame: an Omnipose
                # object touching no Phase cell is noise, not a cell Phase missed.
                # Every rule, since 2026-09-06; measured beforehand on
                # three experiments the gate changed nothing there, which is the
                # point — it is the guard for the frame that has not happened yet.
                omni_labels = omni_labels[:0]
            if omni_labels.size:
                touch = np.atleast_1d(
                    omni_counts.mean((phase_mask > 0).astype(np.float64), omni_labels)
                )
                orphan = omni_labels[touch < ORPHAN_MAX_PHASE_TOUCH]
                n_orphans = int(orphan.size)
                if orphan.size and not carry_keys:
                    extra = _in_labels(mcherry_mask, orphan) & (phase_mask == 0)
                    mch_mask[extra] = mcherry_mask[extra] + np.uint16(phase_mask.max())
        mch_relabeled = label_make(mch_mask, background=0).astype(np.uint16, copy=False)
        if np.any(mch_relabeled):
            mch_relabeled = _clean_boundary(mch_relabeled).astype(np.uint16, copy=False)
        mch_dir = mcherry_output_dir / split if split else mcherry_output_dir
        mch_dir.mkdir(parents=True, exist_ok=True)
        mch_stem = _derived_stem(phase_src.stem, phase_channel, mcherry_channel)
        _submit_write(mch_dir / f"{mch_stem}_cp_masks.tif", mch_relabeled)
        return out_dir, gfp_stem, relabeled, mch_dir, mch_stem, mch_relabeled, n_orphans

    #: Totals over the carried frames, for the record and the log.
    carry_totals: Counter[str] = Counter()

    def _write_carried_frames() -> None:
        """Resolve every carried frame's cells (`_carry_identity`) and write its
        masks, identity record and confidence entry. The Phase masks
        are read again, a window ahead, as the called frames were."""
        nonlocal derived
        resolved = _carry_identity(carry_order, carry_called, carry_labels, carry_links)
        order = [k for k in carry_order if k in resolved]
        called_before = [k for k in carry_order if k in carry_called]
        reads: deque = deque()
        for k in order[:DERIVE_IO_THREADS]:
            reads.append((k, io_pool.submit(_load_image, phase_map[k][1])))
        nxt = DERIVE_IO_THREADS
        while reads:
            key, fut = reads.popleft()
            if nxt < len(order):
                reads.append(
                    (order[nxt], io_pool.submit(_load_image, phase_map[order[nxt]][1]))
                )
                nxt += 1
            phase_mask = fut.result()
            calls = resolved[key]
            if phase_mask is None:
                # Read once already; lost since. Counted like any other skip.
                for skip_dir in (
                    gfp_output_dir / key[0] if key[0] else gfp_output_dir,
                    *(
                        [mcherry_output_dir / key[0] if key[0] else mcherry_output_dir]
                        if derive_mcherry
                        else []
                    ),
                ):
                    skipped[skip_dir] += 1
                    skipped_unreadable[skip_dir] += 1
                continue
            classification = {lab: cls for lab, (cls, _how) in calls.items()}
            how = Counter(h for _cls, h in calls.values())
            n_gfp = sum(1 for c in classification.values() if c == GFP_CLASS)
            n_mch = sum(1 for c in classification.values() if c == MCH_CLASS)
            out_dir, gfp_stem, relabeled, mch_dir, mch_stem, mch_relabeled, _ = (
                _emit_masks(key, phase_mask, classification, None, False)
            )
            derived += 1
            anchor = max(
                (k for k in called_before if k[0] == key[0] and k[1] < key[1]),
                default=None,
                key=lambda k: k[1],
            )
            for name in ("carried", "back_filled", "conflict", "unresolved"):
                carry_totals[name] += how.get(name, 0)
            carry_totals["frames"] += 1
            plane_frames.setdefault(out_dir, {})[gfp_stem] = {
                "frame": int(key[1]),
                "phase": len(calls),
                "gfp": n_gfp,
                "mcherry": n_mch,
                "unassigned": len(calls) - n_gfp - n_mch,
                "gfp_present": n_gfp >= min_corroborated_cells,
                "mcherry_present": n_mch >= min_corroborated_cells,
                "orphans": 0,
                "gfp_reference": None,
                # No fluorescence was acquired here: each cell's identity
                # came along its Phase link from a called frame. How, per cell:
                "identity": "carried",
                "carried": int(how.get("carried", 0)),
                "back_filled": int(how.get("back_filled", 0)),
                # Unassigned, in neither channel: the calls before and after
                # disagree (a link swapped strains), or no call reaches the cell.
                "carry_conflict": int(how.get("conflict", 0)),
                "carry_unresolved": int(how.get("unresolved", 0)),
                "frames_since_called": (
                    None if anchor is None else int(key[1] - anchor[1])
                ),
            }
            derived_here = [("gfp", out_dir, gfp_stem)]
            if derive_mcherry and mch_dir is not None and mch_stem is not None:
                derived_here.append(("mcherry", mch_dir, mch_stem))
            for own, conf_dir, conf_stem in derived_here:
                conf_rec = confidence_data.setdefault(
                    conf_dir, {"channel": own, "frames": {}}
                )
                if not measure_confidence:
                    continue
                conf_rec["frames"][conf_stem] = {
                    "reference": None,
                    "share": {},
                    "calibrated": {},
                    "unmeasured": (
                        "no fluorescence acquired on this frame: identity carried "
                        "along the Phase links from the nearest called frame"
                    ),
                }

    try:
        window: deque = deque()
        keys = list(common)
        for k in keys[:DERIVE_IO_THREADS]:
            window.append((k, io_pool.submit(_read_frame, k)))
        next_read = DERIVE_IO_THREADS

        while window:
            key, fut = window.popleft()
            if next_read < len(keys):
                window.append(
                    (keys[next_read], io_pool.submit(_read_frame, keys[next_read]))
                )
                next_read += 1
            loaded = fut.result()
            if loaded is None:
                # A prerequisite mask missing, unreadable or the wrong shape. The frame
                # is skipped, as it always was — but it is COUNTED, per output
                # directory, so the record beside the masks accounts for every frame in
                # scope and the verifier can tell a skip from a lost write.
                skip_split = key[0]
                skip_dirs = [
                    gfp_output_dir / skip_split if skip_split else gfp_output_dir
                ]
                if derive_mcherry:
                    skip_dirs.append(
                        mcherry_output_dir / skip_split
                        if skip_split
                        else mcherry_output_dir
                    )
                for skip_dir in skip_dirs:
                    skipped[skip_dir] += 1
                    if key in unreadable_keys:
                        skipped_unreadable[skip_dir] += 1
                prev_phase = prev_key = None  # a lost frame breaks every Phase link
                continue
            if carry_keys:
                # The Phase link to the frame before, when it is the frame before
                # in the same split and either side is carried.
                this_phase = loaded[1] if key in carry_keys else loaded[0]
                if (
                    prev_key is not None
                    and prev_phase is not None
                    and prev_key[0] == key[0]
                    and prev_key[1] == key[1] - 1
                    and (key in carry_keys or prev_key in carry_keys)
                    and prev_phase.shape == this_phase.shape
                ):
                    carry_links[key] = (
                        prev_key,
                        _link_to_previous(this_phase, prev_phase),
                    )
                prev_phase, prev_key = this_phase, key
                carry_order.append(key)
                if key in carry_keys:
                    labs = _LabelCounts(this_phase).present()
                    carry_labels[key] = labs[labs != 0].tolist()
                    continue
            phase_mask, mcherry_mask, raw_mc_img, raw_gfp_img, gfp_evidence = loaded
            phase_src, phase_mask_path = phase_map[key]

            # Pass 1 — overlap-based classification (label → 0 GFP, 1 mCherry).
            # ndi.mean of the binary mCherry mask over each phase label is exactly
            # that label's overlap fraction (overlap pixels / label area), computed
            # for all cells in one C pass rather than a per-region Python loop.
            phase_counts = _LabelCounts(phase_mask)
            phase_labels = phase_counts.present()
            phase_labels = phase_labels[phase_labels != 0]
            classification: dict[int, int] = dict.fromkeys(phase_labels.tolist(), 0)
            overlap_by_label: dict[int, float] = {}
            if phase_labels.size:
                overlap_frac = np.atleast_1d(
                    phase_counts.mean(
                        (mcherry_mask > 0).astype(np.float64), phase_labels
                    )
                )
                for lab, frac in zip(
                    phase_labels.tolist(), overlap_frac.tolist(), strict=True
                ):
                    classification[lab] = 1 if frac > overlap_threshold else 0
                    overlap_by_label[lab] = frac

            marker_counts: dict[str, int] = {}
            if single_marker and phase_labels.size and not mcherry_absent:
                labels_list = phase_labels.tolist()
                labelled, n_confirmed, n_signal = _single_marker_call(
                    np.array([overlap_by_label[lab] for lab in labels_list]),
                    phase_mask,
                    phase_labels,
                    raw_mc_img,
                    counts=phase_counts,
                )
                classification = {
                    lab: MCH_CLASS if is_marked else GFP_CLASS
                    for lab, is_marked in zip(
                        labels_list, labelled.tolist(), strict=True
                    )
                }
                marker_counts = {
                    "marker_confirmed": n_confirmed,
                    "marker_by_signal": n_signal,
                }

            plane_cls: np.ndarray | None = None
            # This frame's calibration (`_calibration_references`), set by the ratio
            # pass when it runs and otherwise computed for the identity confidence.
            frame_refs: tuple[float, float, float, float] | None = None
            gfp_ref_source: str | None = None  # see _frame_calibration
            refs_computed = False
            n_dark_kept = 0  # calibrated flips the wash-out guard refused
            n_debris = 0  # calibrated flips unassigned as debris (A3_MIN_AREA_UM2)
            n_blob_role = 0  # cells under a dropped blob sent to a red prototroph
            n_gfp_veto = 0  # calibrated flips GFP evidence refused
            n_both_to_gfp = 0  # cells under both evidence masks called GFP
            n_small_unassigned = 0  # small objects under no evidence, unassigned
            n_band_unassigned = 0  # no-evidence objects in NO_EVIDENCE_BAND, unassigned
            gfp_evidence_used = False  # did THIS frame's rule read GFP evidence
            blob_px = blob_pixels.pop(key, None)
            mch_present = gfp_present = True
            # Did the DECLARED rule have its inputs on THIS frame? Recorded for
            # every rule, and enforced below for `plane`.
            rule_applied = (raw_mc_img is not None or not needs_mc_signal) and (
                raw_gfp_img is not None or not needs_gfp_signal
            )
            if not rule_applied:
                rule_unavailable += 1
            if plane and not rule_applied:
                # Policy: a frame the declared rule cannot be applied to is RECORDED
                # as such and its cells are left unassigned — in neither channel,
                # which is exactly what `plane` already does with a cell it cannot
                # call. It is never handed to the overlap/intensity rules: that would
                # be a different classifier under the `plane` label, selected by a
                # missing file rather than by the user, on just those frames and
                # without a word in the record.
                classification = dict.fromkeys(phase_labels.tolist(), UNASSIGNED_CLASS)
            elif (
                plane
                and phase_labels.size
                and raw_mc_img is not None
                and raw_gfp_img is not None
            ):
                labels_list = phase_labels.tolist()
                overlap_arr = np.array(
                    [overlap_by_label.get(lab, 0.0) for lab in labels_list]
                )
                mc_sig, gfp_sig = _frame_signals(
                    phase_mask,
                    phase_labels,
                    raw_mc_img,
                    raw_gfp_img,
                    counts=phase_counts,
                )
                plane_cls = _plane_call(
                    overlap_arr,
                    mc_sig,
                    gfp_sig,
                    mc_ref=plane_refs[0],
                    gfp_ref=plane_refs[1],
                    floor=plane_floor,
                    ratio_threshold=ratio_threshold,
                )
                # Corroboration: a channel is present in this frame only when
                # enough Phase cells are called that colour. Fewer than that is not a
                # population — it is noise, or the last one or two cells of a washout,
                # and either way no Omnipose orphan is admitted on its evidence.
                mch_present = (
                    int((plane_cls == MCH_CLASS).sum()) >= min_corroborated_cells
                )
                gfp_present = (
                    int((plane_cls == GFP_CLASS).sum()) >= min_corroborated_cells
                )
                if not mch_present:
                    plane_cls[plane_cls == MCH_CLASS] = UNASSIGNED_CLASS
                if not gfp_present:
                    plane_cls[plane_cls == GFP_CLASS] = UNASSIGNED_CLASS
                classification = dict(zip(labels_list, plane_cls.tolist(), strict=True))

            # Pass 2 (A1, the restore pass) and A2 are gone: A2 since
            # 2026-09-01 (a whole-frame percentile cleared the bleed halo and
            # flipped a band of GFP interface cells), A1 since the identity rule was
            # reconciled (inert under `validated`, see
            # MCHERRY_RESTORE_PERCENTILE). Missed mCherry is the ratio pass's job.

            # Pass 3 (A3) — ratio-based reclassification using mCherry/(mCherry+GFP)
            if (
                not plane
                and ratio_verify
                and raw_mc_img is not None
                and raw_gfp_img is not None
                and phase_labels.size
            ):
                mc_means = np.atleast_1d(phase_counts.mean(raw_mc_img, phase_labels))
                gfp_means = np.atleast_1d(phase_counts.mean(raw_gfp_img, phase_labels))
                # A cell the mCherry mask covers by less than MASK_MAJORITY_OVERLAP is
                # decided on a calibrated ratio. No raw-ratio bar fits both
                # microscopes, because a raw ratio has no background term and no channel
                # scale. Each channel is read above the crop's dark floor, as a fraction
                # of what confirmed cells show (`_frame_calibration`). Without enough
                # confirmed mCherry cells there is no reference and no flip. A wrong
                # flip is the costlier error: with `derive_mcherry` off it deletes an
                # unmasked cell from both channels.
                labels_list = phase_labels.tolist()
                overlap_arr = np.array(
                    [overlap_by_label.get(lab, 0.0) for lab in labels_list]
                )
                raw_ratio = mc_means / (mc_means + gfp_means + 1e-6)
                frame_refs, gfp_ref_source = _frame_calibration(
                    mc_means,
                    gfp_means,
                    overlap_arr,
                    raw_mc_img,
                    raw_gfp_img,
                )
                refs_computed = True
                can_calibrate = frame_refs is not None
                cal_ratio = np.zeros_like(raw_ratio)
                mc_cal = gfp_cal = np.zeros_like(raw_ratio)
                if frame_refs is not None:
                    bg_mc, bg_gfp, mc_ref, gfp_ref = frame_refs
                    mc_cal = np.clip(mc_means - bg_mc, 0.0, None) / mc_ref
                    gfp_cal = np.clip(gfp_means - bg_gfp, 0.0, None) / gfp_ref
                    cal_ratio = mc_cal / (mc_cal + gfp_cal + 1e-6)
                # A cell is mCherry when the mCherry mask covers at least
                # MASK_MAJORITY_OVERLAP of it, or when its calibrated ratio exceeds
                # `ratio_threshold`. Neither test is enough alone: some
                # auxotrophs have no mask, and bleed can lift a GFP cell's ratio as high
                # as a partly masked auxotroph's.
                #
                # `washed_out` is the wash-out guard (A3_DARK_SIGNAL): the
                # frame's share of mask-majority mCherry cells, over every Phase cell.
                washed_out = (
                    float(np.mean(overlap_arr >= MASK_MAJORITY_OVERLAP))
                    < A3_WASHOUT_FRAME_SHARE
                )
                # The small-object rule (A3_MIN_AREA_UM2) reads each cell's area.
                area_um2 = phase_counts.areas(phase_labels) * pixel_size_um**2
                # The GFP evidence cover per cell; None on a frame without
                # evidence, which then runs the rule as it was before the evidence.
                gfp_cov: np.ndarray | None = None
                if gfp_evidence is not None:
                    gfp_cov = np.atleast_1d(
                        phase_counts.mean(
                            (gfp_evidence > 0).astype(np.float64), phase_labels
                        )
                    )
                    gfp_evidence_used = True
                # Share of each cell under a dropped evidence blob.
                under = (
                    np.atleast_1d(
                        phase_counts.mean(blob_px.astype(np.float32), phase_labels)
                    )
                    if blob_px is not None
                    else np.zeros(len(labels_list))
                )
                for i, lab in enumerate(labels_list):
                    if classification[lab] == 1:
                        continue
                    if overlap_arr[i] >= MASK_MAJORITY_OVERLAP:
                        classification[lab] = 1  # A3: majority mask coverage
                    elif can_calibrate and cal_ratio[i] > ratio_threshold:
                        if gfp_cov is not None and gfp_cov[i] >= GFP_EVIDENCE_COVER:
                            n_gfp_veto += 1  # GFP evidence covers it: no flip
                        elif washed_out and mc_cal[i] + gfp_cal[i] < A3_DARK_SIGNAL:
                            n_dark_kept += 1  # a ratio of two clipped zeros: no flip
                        elif gfp_cov is None and area_um2[i] < A3_MIN_AREA_UM2:
                            # No GFP evidence on this frame: the earlier debris rule.
                            classification[lab] = UNASSIGNED_CLASS  # debris: neither
                            n_debris += 1
                        else:
                            classification[lab] = 1  # A3: calibrated mCherry dominance
                if gfp_cov is not None:
                    for i, lab in enumerate(labels_list):
                        # Under BOTH evidence masks: GFP when its evidence covers the
                        # cell almost entirely (GFP_EVIDENCE_FULL).
                        if (
                            classification[lab] == MCH_CLASS
                            and overlap_arr[i] >= MASK_MAJORITY_OVERLAP
                            and gfp_cov[i] >= GFP_EVIDENCE_FULL
                        ):
                            classification[lab] = GFP_CLASS
                            n_both_to_gfp += 1
                # The role rule under a dropped blob (BLOB_ROLE_RATIO): a cell
                # still GFP whose own colour leans red goes to the sheet's prototroph
                # when that is the red strain. Only a swapped pairing is touched.
                if red_is_prototroph and blob_px is not None:
                    for i, lab in enumerate(labels_list):
                        if classification[lab] != GFP_CLASS or under[i] < 0.5:
                            continue
                        if can_calibrate and cal_ratio[i] <= BLOB_ROLE_RATIO:
                            continue
                        if area_um2[i] < A3_MIN_AREA_UM2:
                            continue
                        classification[lab] = MCH_CLASS
                        n_blob_role += 1
                if gfp_cov is not None:
                    band_lo, band_hi = NO_EVIDENCE_BAND
                    for i, lab in enumerate(labels_list):
                        # An object under NO evidence (no red, no GFP, no dropped blob)
                        # is no cell of either colour when it is small
                        # (A3_MIN_AREA_UM2) or when its colour sits in
                        # NO_EVIDENCE_BAND.
                        if (
                            classification[lab] == UNASSIGNED_CLASS
                            or overlap_arr[i] >= MASK_MAJORITY_OVERLAP
                            or under[i] >= 0.5
                            or gfp_cov[i] >= GFP_EVIDENCE_COVER
                        ):
                            continue
                        if area_um2[i] < A3_MIN_AREA_UM2:
                            classification[lab] = UNASSIGNED_CLASS
                            n_small_unassigned += 1
                        elif (
                            can_calibrate
                            and band_lo < cal_ratio[i] <= band_hi
                            and not (
                                washed_out and mc_cal[i] + gfp_cal[i] < A3_DARK_SIGNAL
                            )
                        ):
                            classification[lab] = UNASSIGNED_CLASS
                            n_band_unassigned += 1

            # The identity confidence reports the SAME calibration the
            # ratio pass decides on. Under `plane` that pass does not run, so the
            # frame's references are built here through the same door; the call is
            # already made and nothing below reads them but the confidence.
            if (
                not refs_computed
                and measure_confidence
                and phase_labels.size
                and raw_mc_img is not None
                and raw_gfp_img is not None
            ):
                cell_mc = phase_counts.mean(raw_mc_img, phase_labels)
                cell_gfp = phase_counts.mean(raw_gfp_img, phase_labels)
                cell_overlap = [
                    overlap_by_label.get(lab, 0.0) for lab in phase_labels.tolist()
                ]
                frame_refs, gfp_ref_source = _frame_calibration(
                    np.atleast_1d(cell_mc),
                    np.atleast_1d(cell_gfp),
                    np.array(cell_overlap),
                    raw_mc_img,
                    raw_gfp_img,
                )

            # Build the derived masks from the final classification (drop mCherry
            # cells — and, in plane mode, the unassigned ones: neither channel,
            # stated, not a default).
            n_called_gfp = sum(1 for cls in classification.values() if cls == GFP_CLASS)
            n_called_mch = sum(1 for cls in classification.values() if cls == MCH_CLASS)
            n_unassigned = len(classification) - n_called_gfp - n_called_mch
            if plane_cls is None:
                # Corroboration under the ratio rules too: a channel is
                # PRESENT in this frame only when enough Phase cells were called that
                # colour. The called cells keep their call (the only unassigned cells
                # here are A3's debris); what the count gates is the orphan
                # admission below, and what it records is the presence window.
                mch_present = n_called_mch >= min_corroborated_cells
                gfp_present = n_called_gfp >= min_corroborated_cells
            if carry_keys:
                carry_called[key] = dict(classification)
            (
                out_dir,
                gfp_stem,
                relabeled,
                mch_dir,
                mch_stem,
                mch_relabeled,
                n_orphans,
            ) = _emit_masks(key, phase_mask, classification, mcherry_mask, mch_present)
            derived += 1

            frame_record: dict[str, Any] = {
                "frame": int(key[1]),
                "phase": int(phase_labels.size),
                "gfp": int(n_called_gfp),
                "mcherry": int(n_called_mch),
                "unassigned": int(n_unassigned),
                "gfp_present": bool(gfp_present),
                "mcherry_present": bool(mch_present),
                # Omnipose objects admitted into mCherry on no Phase evidence. A frame
                # where these outnumber the called cells is a Phase segmentation that
                # failed, not a set of missed cells; data_quality reads it.
                "orphans": int(n_orphans),
                # Did the declared rule have its inputs here? False means a
                # fluorescence image was missing, unreadable or the wrong shape —
                # under `plane` these cells are unassigned, under `validated` the
                # frame fell back to mask overlap alone. Either way the record says
                # so rather than advertising a rule that did not run.
                "rule_applied": bool(rule_applied),
                # Cells the calibrated ratio would have flipped to mCherry but the
                # wash-out guard kept (A3_DARK_SIGNAL); 0 where A3 did
                # not run. The count the re-derivation audit checks.
                "a3_dark_kept": int(n_dark_kept),
                # Cells the calibrated ratio would have flipped to mCherry that were
                # unassigned as debris instead (A3_MIN_AREA_UM2); they are
                # in neither derived channel. Part of `unassigned`.
                "a3_debris_unassigned": int(n_debris),
                # Evidence labels not read because each called >= EVIDENCE_BLOB_MIN_CELLS
                # Phase cells; their cells were called by their own ratio.
                "evidence_blobs_dropped": int(blobs_dropped.get(key, 0)),
                # Cells under those labels the role rule sent to a red prototroph.
                "blob_role_to_prototroph": int(n_blob_role),
                # GFP evidence, present when the rule reads it: whether THIS
                # frame had evidence (false: the frame ran the earlier rule, its small
                # flips counted in `a3_debris_unassigned`), the calibrated flips it
                # refused, the both-mask cells it called GFP and the small objects
                # under no evidence it unassigned (part of `unassigned`).
                **(
                    {
                        "gfp_evidence": bool(gfp_evidence_used),
                        "gfp_evidence_veto": int(n_gfp_veto),
                        "both_masks_to_gfp": int(n_both_to_gfp),
                        "no_evidence_small_unassigned": int(n_small_unassigned),
                        "no_evidence_band_unassigned": int(n_band_unassigned),
                    }
                    if gfp_evidence_on
                    else {}
                ),
                # Where this frame's GFP calibration reference came from: "frame",
                # "carried" (too few GFP-reference cells), "every_cell"
                # (none yet to carry) or None (no calibration on this frame).
                "gfp_reference": gfp_ref_source,
                # Only beside carried frames: this one was called, and
                # its `orphans` were counted but not admitted (see `_emit_masks`).
                **(
                    {"identity": "called", "orphans_admitted": False}
                    if carry_keys
                    else {}
                ),
            }
            # One marker: `mcherry` counts the labelled strain, `gfp` the
            # non-fluorescent one. Cells the masks confirm, and cells the signal alone
            # called; below SINGLE_MARKER_MIN_CONFIRMED confirmed, the signal is not
            # read.
            frame_record.update(marker_counts)
            if not rule_applied:
                frame_record["missing_signal"] = [
                    name
                    for name, img, needed in (
                        ("mcherry", raw_mc_img, needs_mc_signal),
                        ("gfp", raw_gfp_img, needs_gfp_signal),
                    )
                    if needed and img is None
                ]
            plane_frames.setdefault(out_dir, {})[gfp_stem] = frame_record
            # Identity confidence for BOTH derived channels. Always an
            # entry per derived frame, so a missing label is explained, not guessed.
            derived_here = [("gfp", out_dir, gfp_stem, relabeled)]
            if derive_mcherry:
                assert mch_dir is not None and mch_stem is not None
                assert mch_relabeled is not None
                derived_here.append(("mcherry", mch_dir, mch_stem, mch_relabeled))
            for own, conf_dir, conf_stem, conf_mask in derived_here:
                conf_rec = confidence_data.setdefault(
                    conf_dir, {"channel": own, "frames": {}}
                )
                if not measure_confidence:
                    continue  # the sidecar's top-level reason covers every frame
                entry: dict[str, Any] = {
                    "reference": None,
                    "share": {},
                    "calibrated": {},
                }
                missing = [
                    name
                    for name, img in (("mcherry", raw_mc_img), ("gfp", raw_gfp_img))
                    if img is None
                ]
                if missing:
                    entry["unmeasured"] = (
                        "no mCherry channel at this position (declared monoculture)"
                        if mcherry_absent and missing == ["mcherry"]
                        else "fluorescence missing, unreadable or the wrong shape: "
                        + ", ".join(missing)
                    )
                else:
                    assert raw_mc_img is not None and raw_gfp_img is not None
                    entry["share"], entry["calibrated"] = _label_confidences(
                        conf_mask,
                        raw_mc_img,
                        raw_gfp_img,
                        frame_refs,
                        own=own,
                    )
                    if frame_refs is not None:
                        bg_mc_r, bg_gfp_r, mc_ref_r, gfp_ref_r = frame_refs
                        entry["reference"] = {
                            "mcherry": round(mc_ref_r, 3),
                            "gfp": round(gfp_ref_r, 3),
                            "background_mcherry": round(bg_mc_r, 3),
                            "background_gfp": round(bg_gfp_r, 3),
                        }
                    else:
                        entry["uncalibrated"] = (
                            "no calibration reference: fewer than "
                            f"{MIN_REFERENCE_CELLS} Phase cells the mCherry mask "
                            f"covers above {overlap_threshold:g}"
                        )
                conf_rec["frames"][conf_stem] = entry

        if carry_keys:
            _write_carried_frames()
    finally:
        # Every queued write must land before this function claims a count, and
        # before the sidecars that describe those files are written. `.result()`
        # re-raises, so a failed write fails the derivation instead of leaving a
        # mask missing behind a success.
        try:
            while pending_writes:
                pending_writes.popleft().result()
        finally:
            io_pool.shutdown(wait=True)

    # The legacy GFP sidecar is no longer written: one an earlier
    # version left beside these masks describes a previous derivation, so it goes.
    # Every caller has already moved to identity_confidence.json.
    for out_dir_written in written:
        stale = out_dir_written / LEGACY_GFP_CONFIDENCE_SIDECAR_NAME
        if stale.is_file():
            logger.info(
                "%s: removing %s left by an earlier version (superseded by %s)",
                out_dir_written,
                stale.name,
                IDENTITY_CONFIDENCE_NAME,
            )
            stale.unlink()
    for sidecar_dir, conf_rec in confidence_data.items():
        save_json_atomic(
            sidecar_dir / IDENTITY_CONFIDENCE_NAME,
            {
                "schema": IDENTITY_CONFIDENCE_SCHEMA,
                "channel": conf_rec["channel"],
                "identity_rule": identity_rule,
                "measured": measure_confidence,
                "reason": None
                if measure_confidence
                else "one marker: there is no second colour to take a share of; every "
                "label is unmeasured"
                if single_marker
                else (
                    f"identity_rule {identity_rule!r} reads no fluorescence, so there "
                    "is nothing to be confident about; every label is unmeasured"
                ),
                "definition": {
                    "share": "raw share of the called colour in the label's own "
                    "two-channel mean: own / (mCherry + GFP)",
                    "calibrated": "the same share after each channel is taken above "
                    "the frame's 5th-percentile floor and divided by the frame's "
                    "reference cell (mCherry: median of Phase cells the Omnipose mask "
                    "covers above the overlap bar; GFP: median of unmasked "
                    "low-raw-ratio cells) - the validated rule's calibrated ratio",
                },
                "frames": conf_rec["frames"],
            },
        )
        written.setdefault(sidecar_dir, []).append(IDENTITY_CONFIDENCE_NAME)
    if rule_unavailable:
        logger.warning(
            "%s: identity rule %r could not be applied on %d frame(s) — the "
            "fluorescence was missing, unreadable or the wrong shape; %s "
            "(see %s, `rule_applied`)",
            pos,
            identity_rule,
            rule_unavailable,
            "those cells are UNASSIGNED, in neither channel"
            if plane
            else "those frames were classified on mask overlap alone",
            IDENTITY_SIDECAR_NAME,
        )
    for sidecar_dir, frames_rec in plane_frames.items():
        record: dict[str, Any] = {
            "identity_rule": identity_rule,
            "min_corroborated_cells": min_corroborated_cells,
            # Derived from the per-frame flags beside it, never counted separately:
            # a summary that can disagree with its own frames is the status-record
            # lie [INV-21] exists for.
            "rule_unavailable_frames": sum(
                1 for r in frames_rec.values() if not r.get("rule_applied", True)
            ),
            "presence": _presence_windows(frames_rec, min_corroborated_cells),
            # The blob guard that ran; per-frame: `evidence_blobs_dropped`.
            "evidence_blob_guard": None
            if single_marker
            else {
                "min_phase_cells": EVIDENCE_BLOB_MIN_CELLS,
                "role_ratio": BLOB_ROLE_RATIO,
                "red_is_prototroph": bool(red_is_prototroph),
            },
            "frames": frames_rec,
        }
        if not plane and ratio_verify:
            # The wash-out guard that ran; a record without it was
            # derived before the guard existed. Per-frame counts: `a3_dark_kept`.
            record["a3_dark_guard"] = {
                "max_signal": A3_DARK_SIGNAL,
                "max_frame_share": A3_WASHOUT_FRAME_SHARE,
            }
            # The debris rule; per-frame counts: `a3_debris_unassigned`.
            record["a3_debris_guard"] = {
                "min_area_um2": A3_MIN_AREA_UM2,
                "pixel_size_um": pixel_size_um,
            }
            # The GFP-reference fallback; per-frame: `gfp_reference`.
            record["gfp_reference_guard"] = {
                "min_reference_cells": MIN_REFERENCE_CELLS,
                "fallback": GFP_REFERENCE_FALLBACK,
            }
            if gfp_evidence_on:
                # The GFP evidence that ran; per-frame counts beside each frame.
                record["gfp_evidence_guard"] = {
                    "dir": gfp_mask_dir_name,
                    "veto_cover": GFP_EVIDENCE_COVER,
                    "full_cover": GFP_EVIDENCE_FULL,
                    "small_area_um2": A3_MIN_AREA_UM2,
                    "no_evidence_band": list(NO_EVIDENCE_BAND),
                    "frames_without_evidence": sum(
                        1 for r in frames_rec.values() if r.get("gfp_evidence") is False
                    ),
                }
                if record["gfp_evidence_guard"]["frames_without_evidence"]:
                    logger.warning(
                        "%s: %d frame(s) in %s had no readable GFP evidence (%s) and ran "
                        "the identity rule without it (see %s, `gfp_evidence`)",
                        pos,
                        record["gfp_evidence_guard"]["frames_without_evidence"],
                        sidecar_dir.name,
                        gfp_mask_dir_name,
                        IDENTITY_SIDECAR_NAME,
                    )
        if plane:
            record["plane_floor"] = plane_floor
            record["reference"] = {"mcherry": plane_refs[0], "gfp": plane_refs[1]}
        if carry_keys:
            # Carried identity; per-frame: `identity` and its counts.
            carried_recs = [
                r for r in frames_rec.values() if r.get("identity") == "carried"
            ]
            record["carry"] = {
                "fluorescence_channel": mcherry_channel,
                # Omnipose-only mCherry objects are not admitted on any frame.
                "orphans_admitted": False,
                "link_iou": CARRY_LINK_IOU,
                "link_cover": CARRY_LINK_COVER,
                "frames_carried": len(carried_recs),
                **{
                    name: sum(int(r.get(name, 0)) for r in carried_recs)
                    for name in (
                        "carried",
                        "back_filled",
                        "carry_conflict",
                        "carry_unresolved",
                    )
                },
            }
        save_json_atomic(sidecar_dir / IDENTITY_SIDECAR_NAME, record)
        # Listed in the manifest like identity_confidence.json, so the record the
        # verifier checks vouches for it too: data_quality's orphan check, the
        # presence windows and the A3 audits read it.
        written.setdefault(sidecar_dir, []).append(IDENTITY_SIDECAR_NAME)

    # The derivation's claim, beside the masks it describes and written LAST
    # ([INV-21]), keyed through `_derivation_record_key` so the next run's resume
    # decision asks exactly what this wrote. Every directory in scope
    # gets THIS attempt's record, including one it could write nothing into (every frame
    # skipped): with no record the verifier falls back to "any mask present", which an
    # earlier derivation's masks satisfy. A record of zero frames makes
    # those masks "not written by the recorded derivation" instead.
    for d in record_dirs:
        d.mkdir(parents=True, exist_ok=True)
        written.setdefault(d, [])
    for out_dir_written, names in written.items():
        try:
            channel_written = out_dir_written.relative_to(output_root / pos).parts[0]
        except ValueError:  # pragma: no cover - out_dir is always under it
            channel_written = out_dir_written.name
        write_job_manifest(
            out_dir_written,
            stage="segmentation.derive",
            job=f"{pos}/{channel_written}",
            outputs=[out_dir_written / n for n in names],
            inputs=record_inputs,
            params=record_params,
            extra={
                "position": pos,
                "channel": channel_written,
                "input_schema": DERIVED_INPUT_SCHEMA,
                "n_frames": sum(
                    1
                    for n in names
                    if n.endswith(
                        "_cp_masks.tif"
                    )  # listing-exempt: the names this run wrote
                ),
                "n_skipped": int(skipped.get(out_dir_written, 0)),
                "n_skipped_unreadable": int(skipped_unreadable.get(out_dir_written, 0)),
            },
            name=DERIVED_MANIFEST_NAME,
        )
    if carry_totals["frames"]:
        n_cells = sum(
            carry_totals[k]
            for k in ("carried", "back_filled", "conflict", "unresolved")
        )
        logger.info(
            "%s: identity carried onto %d Phase frame(s) with no %s acquired: of %d "
            "cell-frames %d carried, %d back-filled, %d unassigned (%d where the calls "
            "before and after disagree, %d no call reaches)",
            pos,
            carry_totals["frames"],
            mcherry_channel,
            n_cells,
            carry_totals["carried"],
            carry_totals["back_filled"],
            carry_totals["conflict"] + carry_totals["unresolved"],
            carry_totals["conflict"],
            carry_totals["unresolved"],
        )
        if not derive_mcherry:
            logger.warning(
                "%s: derive_mcherry_from_phase is off, so %s keeps Omnipose's masks on "
                "its acquired frames only while %s has one on every Phase frame; the two "
                "channels are tracked at different cadences",
                pos,
                mcherry_channel,
                gfp_channel,
            )
    if skipped:
        logger.warning(
            "%s: derivation skipped %d frame(s) whose Phase or %s mask was missing, "
            "unreadable or the wrong shape — those frames have no derived mask",
            pos,
            sum(skipped.values()) // (2 if derive_mcherry else 1),
            mcherry_channel,
        )
    return derived


def _presence_windows(
    frames_rec: Mapping[str, Mapping[str, Any]], min_cells: int = MIN_CORROBORATED_CELLS
) -> dict[str, Any]:
    """First and last frame each channel's population is present, and how many frames
    between — the direct measurement of "the auxotroph lasted until frame N".
    Read off the rolling median of the per-frame called count (`presence_window`), so
    a frame or two of stragglers after a washout does not extend the window; the
    per-frame ``*_present`` flags in the record stay raw."""
    out: dict[str, Any] = {}
    for ch in (
        "gfp",
        "mcherry",
    ):  # acquisition-level: identity_frames.json fluorescence keys
        counts = {int(r["frame"]): float(r.get(ch, 0)) for r in frames_rec.values()}
        out[ch] = presence_window(counts, min_cells=min_cells, missing_is_zero=False)
    return out


def _plane_position_reference(
    keys: list[tuple],
    read_frame: Any,
) -> tuple[float | None, float | None]:
    """The position's bright-cell reference per channel: the median over a subsample
    of frames of each frame's own reference (`_plane_reference_from_frame`), so one
    dim or empty frame cannot set the scale for the rest. A channel that has a
    reference in NO sampled frame gets None — there was never evidence of a strain."""
    step = max(1, len(keys) // 20)
    mc_refs: list[float] = []
    gfp_refs: list[float] = []
    for key in keys[::step]:
        loaded = read_frame(key)
        if loaded is None:
            continue
        phase_mask, mcherry_mask, raw_mc_img, raw_gfp_img = loaded[:4]
        if raw_mc_img is None or raw_gfp_img is None:
            continue
        counts = _LabelCounts(phase_mask)
        labels = counts.present()
        labels = labels[labels != 0]
        if not labels.size:
            continue
        overlap = np.atleast_1d(
            counts.mean((mcherry_mask > 0).astype(np.float64), labels)
        )
        mc_sig, gfp_sig = _frame_signals(
            phase_mask, labels, raw_mc_img, raw_gfp_img, counts=counts
        )
        mc_ref, gfp_ref = _plane_reference_from_frame(overlap, mc_sig, gfp_sig)
        if mc_ref is not None:
            mc_refs.append(mc_ref)
        if gfp_ref is not None:
            gfp_refs.append(gfp_ref)
    return (
        float(np.median(mc_refs)) if mc_refs else None,
        float(np.median(gfp_refs)) if gfp_refs else None,
    )


# ---------------------------------------------------------------------------
# Per-position processing
# ---------------------------------------------------------------------------


def _segmentation_job_params(
    config: Mapping[str, Any],
    pos: str,
    channel: str,
    *,
    apply_transform: bool,
    evidence: bool = False,
) -> dict[str, Any]:
    """Return the stage inputs that are not files, hashed into the resume record.

    Every value here can change the masks, so a change to any of them must invalidate
    the record. The stabilisation rect is read from the config and stands for the cached
    shifts. Do not call ``_load_stab_shifts`` here: on a cache miss it recomputes ECC,
    which costs more than a resume saves.

    `RESUME_INERT_SEGMENTATION_KEYS` are left out. The derived channels resume through
    their own record (``_derivation_record_key``), so hashing the
    derivation settings here would re-run Omnipose whenever a threshold moved.
    ``max_gpu_jobs`` cannot change a mask.

    ``evidence`` (``_is_evidence_dir``): the masks are saved without boundary cleaning,
    and the record says so. Evidence that an earlier run cleaned then reads as stale and
    is segmented again once. The record of tracked masks gains nothing.
    """
    section = dict(_section(config, "segmentation"))
    for key in RESUME_INERT_SEGMENTATION_KEYS:
        section.pop(key, None)
    # `omnipose` shapes the masks, so it MUST invalidate them — but only when it
    # differs from what every pre-key run used, or adding the block to a config
    # (which the webapp does on startup) would re-segment every experiment on disk.
    section.pop("omnipose", None)
    params: dict[str, Any] = {
        "segmentation": section,
        "apply_transform": apply_transform,
        "model": _omnipose_model_record(_omnipose_model(config, channel)),
    }
    # Per CHANNEL: `omnipose.channels` scopes the pair, so a channel outside the
    # scope records nothing and a channel whose scope changed re-segments.
    omni = _omnipose_eval_settings(config, channel)
    if omni != OMNIPOSE_DEFAULTS:
        # `presmooth_sigma`, `min_size` and `flow_threshold`
        # arrived after the pair: each is left out at its default, so a record written
        # for -4 / untiled before it existed matches.
        params["omnipose"] = {
            k: v
            for k, v in omni.items()
            if k in _OMNIPOSE_ALWAYS_RECORDED or v != OMNIPOSE_DEFAULTS[k]
        }
    if apply_transform:
        # Only when they are actually applied. On the legacy Tiff_crop_stab
        # fallback the frames are already cropped and stabilised, so the config
        # rects reach nothing — folding them in would invalidate masks that a
        # change to them cannot affect, and merely READING them there breaks the
        # guard in SegmentationFixTests that the fallback never resolves a crop.
        params["crop_roi"] = _crop_roi_from_config(config, pos)
        params["stab_rect"] = _stab_rect_from_config(config, pos)
        params.update(_rotation_record(config, pos))
        # A raw export's stretch restored on read. Present only then,
        # so a stretched experiment's record does not move, and masks a run from
        # before the door made on the raw frames read as stale.
        if restore_export_contrast(
            config, _tiff_root(config, Path(source_directory(config))), pos, channel
        ):
            params["restores_contrast"] = True
    if evidence:
        params["boundary_cleaned"] = False
    return params


def _channel_declares_a_strain(
    declared: Mapping[int, tuple[str, ...]], pos: str, channel: str
) -> bool:
    """Does the sheet POSITIVELY name a strain in this channel at this position?

    NOT the negation of ``_channel_has_no_strain``: with no declaration at all both
    are False, which is what keeps an undeclared experiment behaving exactly as it
    did. Only this one may turn a missing prerequisite into a failure — the sheet
    has to assert the channel is there before its absence can be wrong.
    """
    if is_phase_channel(channel):
        return False
    declared_here = _declared_for_position(declared, pos)
    return declared_here is not None and channel in declared_here


def _frame_reading(path: Path) -> str:
    """The frame number a file's name reads as, said with the file."""
    number = _frame_number_from_name(path)
    if number < 0:
        return f"{path.name} has no number in its name to read as a frame"
    return f"{path.name} reads as frame {number}"


def _why_no_frames(src_dir: Path, frame_range: tuple[int, int] | None = None) -> str:
    """Why a channel read from ``src_dir`` has no frame in scope.

    When the folder holds frames, none in ``frame_range``, the reason names the
    range and the frame number read from the first and last file's name (the last
    number in it), or that a name holds none: a ``t001_Phase_ch00.tif`` reads as
    frame 0 and a stack named with no number reads as none.
    """
    if not src_dir.is_dir():
        return f"no folder {src_dir}"
    files = _list_tiff_files(src_dir)
    if files:
        span = f" {frame_range[0]}-{frame_range[1]}" if frame_range else ""
        shown = files if len(files) <= 2 else [files[0], files[-1]]
        readings = "; ".join(_frame_reading(f) for f in shown)
        if len(files) > 2:
            readings += f" (first and last of {len(files)} files)"
        return f"no frame of {src_dir} is in the frame range{span}: {readings}"
    return f"no TIFF files in {src_dir}"


def _derivation_gaps(
    config: Mapping[str, Any],
    declared: Mapping[int, tuple[str, ...]],
    pos: str,
    pair: DerivationChannels,
    *,
    phase_channel: str | None,
    files: Mapping[str, list[Path]],
    no_frames: Mapping[str, str],
) -> list[str]:
    """Each source the derivation needs at ``pos`` that gave no frame, as the
    position's failure: run and verify both ask here ([INV-11]).

    Phase is the geometry of every derived mask, so a selected Phase channel with
    no frame fails the position whenever the target is here: it has frames, or
    ``no_frames`` names it and the source has some. The source (red) fails it
    only where the sheet says its strain is in the chamber: an undeclared
    position may never have been imaged in it, and a declared absence leaves the
    target deriving from Phase alone. A channel whose segmentation raised is in
    neither mapping's gaps: its own error fails the position.

    ``files`` holds each channel's source frames and ``no_frames`` why a channel
    has none (`_why_no_frames`).
    """
    target, source = pair.target, pair.source
    if not _derives_gfp(config) or not target or not source:
        return []
    source_absent = _channel_has_no_strain(declared, pos, source)
    source_read = bool(files.get(source)) and source not in no_frames
    target_read = bool(files.get(target))
    gaps: list[str] = []
    if (
        phase_channel
        and phase_channel in no_frames
        and (target_read or (target in no_frames and source_read and not source_absent))
    ):
        derived = [target]
        if _derive_mcherry_enabled(config) and source_read and not source_absent:
            derived.append(source)
        gaps.append(
            f"{phase_channel}: {no_frames[phase_channel]}, so "
            f"{' and '.join(derived)} cannot be derived"
        )
    if (
        target_read
        and source in no_frames
        and _channel_declares_a_strain(declared, pos, source)
    ):
        gaps.append(
            f"{source}: the sheet declares a strain here but it was not "
            f"segmented, so {target} cannot be derived ({no_frames[source]})"
        )
    return gaps


def _derivation_call(
    config: Mapping[str, Any],
    pos: str,
    *,
    phase_ch: str,
    mcherry_ch: str,
    gfp_ch: str,
    gfp_pending: Iterable[str],
    phase_files: list[Path],
    mcherry_files: list[Path],
    gfp_files: list[Path],
    channel_transform: Mapping[str, tuple[bool, int]],
    force_skip_transform: bool,
    mch_absent: bool,
    tiff_root: Path | None = None,
) -> dict[str, Any]:
    """Every argument a derivation of ``gfp_ch`` at ``pos`` is called with, bar the
    stab shifts — the one assembly ``_process_position`` and ``preview_resume`` share,
    so the record a run writes and the record a preview checks are keyed alike
    ([INV-11]).

    Registration is asked of EACH source, never of Phase's alone:
    `_resolve_channel_source` chooses denoised-or-raw per channel, so with
    `use_denoised` on and only Phase denoised, the raw fluorescence was cropped but
    NOT shifted and every per-cell intensity was sampled beside its cell — the
    unregistered sampling on the supported mixed-source path. On
    the legacy Tiff_crop_stab tree no channel needs a transform at all.

    A source read from ``tiff_root`` itself (it needs the transform; a denoised one
    was restored by denoising) restores a raw export's contrast on read when
    `restore_export_contrast` says so.
    """
    gfp_deriv = _resolve_gfp_derivation_config(config)
    phase_first_fn = channel_transform.get(phase_ch, (False, 1))[1]
    # A channel with no source at all (a red channel never exported at a declared
    # monoculture) is read from nowhere, so it never asks for the turn, the stab
    # rect or the shifts: counted as needing them, a hand-edited angle that is no
    # angle failed a position where no source is turned. Left out
    # rather than recorded False, so a record that names it does not move; on the
    # legacy cropped tree it stays False, as before. An absent partner's exported
    # folder that holds no frames is read from nowhere too.
    unread = mcherry_ch if mch_absent and not mcherry_files else None
    source_needs_transform = {
        ch: channel_transform.get(ch, (False, 1))[0]
        for ch in (phase_ch, mcherry_ch, *gfp_pending)
        if ch and ((ch in channel_transform and ch != unread) or force_skip_transform)
    }
    reads_gfp = gfp_deriv["ratio_verify"] or gfp_deriv["identity_rule"] == "plane"
    return {
        "gfp_channel": gfp_ch,
        "phase_channel": phase_ch,
        "mcherry_channel": mcherry_ch,
        "phase_source_files": list(phase_files),
        "mcherry_source_files": list(mcherry_files),
        "gfp_source_files": list(gfp_files) if (reads_gfp and gfp_files) else None,
        "overlap_threshold": gfp_deriv["overlap_threshold"],
        "intensity_verify": gfp_deriv["intensity_verify"],
        "mcherry_percentile": gfp_deriv["mcherry_percentile"],
        "ratio_verify": gfp_deriv["ratio_verify"],
        "ratio_threshold": gfp_deriv["ratio_threshold"],
        "crop_roi": None
        if force_skip_transform
        else _crop_roi_from_config(config, pos),
        "stab_rect": (
            _stab_rect_from_config(config, pos)
            if any(source_needs_transform.values())
            else None
        ),
        # The image's turn, where a source is transformed here at all.
        "rotation_deg": (
            0.0
            if force_skip_transform or not any(source_needs_transform.values())
            else _rotation_from_config(config, pos)
        ),
        "first_frame_number": max(phase_first_fn, 1),
        "source_needs_transform": source_needs_transform,
        "source_restores_contrast": {
            ch: bool(
                needs
                and tiff_root is not None
                and restore_export_contrast(config, tiff_root, pos, ch)
            )
            for ch, needs in source_needs_transform.items()
        },
        # The pair this derivation runs with: gfp_ch is its target, mcherry_ch its
        # source, so it is complete by construction.
        "mcherry_mask_dir_name": _omnipose_dir_name(
            mcherry_ch, config, DerivationChannels(gfp_ch, mcherry_ch, ())
        ),
        "derive_mcherry": _derive_mcherry_enabled(config) and not mch_absent,
        "mcherry_absent": mch_absent,
        # Where the GFP evidence is read from; None when this derivation
        # reads none. `_gfp_evidence_here`'s answer: the pair is complete by
        # construction, so what remains is the rule and the declared partner.
        "gfp_mask_dir_name": (
            f"{gfp_ch}{OMNIPOSE_DIR_SUFFIX}"
            if _gfp_evidence_enabled(config) and not mch_absent
            else None
        ),
        "identity_rule": gfp_deriv["identity_rule"],
        "plane_floor": gfp_deriv["plane_floor"],
        "min_corroborated_cells": gfp_deriv["min_corroborated_cells"],
        "pixel_size_um": _resolve_pixel_size_um(config, phase_ch),
        "red_is_prototroph": _red_is_prototroph(config, pos, mcherry_ch),
        "carry_frames": _carry_frames(config, pos, mcherry_ch, mch_absent),
    }


def _carry_frames(
    config: Mapping[str, Any], pos: str, mcherry_ch: str, mch_absent: bool
) -> list[int]:
    """The frames whose identity a derivation at ``pos`` carries: those
    the export recorded as not acquired in the derivation's red channel. Empty for a
    declared monoculture (it reads no fluorescence) and for a 1:1 experiment."""
    src = source_directory(config)
    if mch_absent or not mcherry_ch or not src:
        return []
    return sorted(
        not_acquired_frames(
            _tiff_root(config, Path(src)), source_position(config, pos), mcherry_ch
        )
    )


def _red_is_prototroph(config: Mapping[str, Any], pos: str, red_channel: str) -> bool:
    """Does the sheet declare the red (derivation-input) channel's strain the
    prototroph at ``pos``? Through `factors.channel_roles`, the sheet's binding and
    nothing else; an undeclared position is False (the rule then changes nothing)."""
    from friendchip.runners._helpers.factors import channel_roles

    src = source_directory(config)
    number = _parse_position_index(pos)
    if not src or number is None or not red_channel:
        return False
    roles = channel_roles(Path(src), dict(config)).get(number, {})
    return str(roles.get(red_channel, "")).lower().startswith("prototroph")


def _remove_absent_channel_masks(
    output_root: Path,
    pos: str,
    channel: str,
    *,
    test: bool = False,
    kept: list[dict[str, str]] | None = None,
) -> tuple[int, list[str]]:
    """Delete the mask folders of a channel with no strain at this position.

    Tracking reads these folders, so masks left in them would reach the growth analyses
    as a strain that is not in the chamber (user, 2026-09-04). Both
    ``<channel>`` and ``<channel>_omnipose`` go, because the derived mode splits the
    masks across the two. The exported TIFFs are not touched here:
    `friendchip cleanup --config` clears those.

    Call this only where the sheet declares that the channel holds no strain at this
    position.

    Never deletes under ``test=`` ([INV-24]), because test mode may point at the real
    tree. A folder reached through a symbolic link from ``output_root`` (itself
    included) down is kept (`reached_through_link`): a scratch copy may
    link into the real experiment. Each folder refused is appended to ``kept``, when
    given, as ``{"directory", "reason"}``, for the stage's details.

    Returns ``(files_removed, directory_names_removed)``.
    """
    import shutil

    from friendchip.runners._helpers.cleanup import reached_through_link

    pos_dir = output_root / pos
    removed_files = 0
    removed_dirs: list[str] = []
    for name in (channel, f"{channel}{OMNIPOSE_DIR_SUFFIX}"):
        d = pos_dir / name
        if not d.is_dir():
            continue
        linked = reached_through_link(output_root, d)
        # Paranoia, not ceremony: this is the one place the runner deletes a tree
        # someone else's data could live in, so refuse anything that is not a
        # direct child of this position's mask directory.
        why = (
            linked
            if linked is not None
            else (
                None
                if d.resolve().parent == pos_dir.resolve()
                else f"not a direct child of {pos_dir}"
            )
        )
        if why is not None:
            logger.warning("Refusing to remove %s — %s", d, why)
            if kept is not None:
                kept.append({"directory": str(d), "reason": why})
            continue
        n = sum(1 for _ in d.rglob("*") if _.is_file())
        if test:
            logger.info(
                "Test mode: would remove %s (%d file(s)) — no %s strain at %s",
                d,
                n,
                channel,
                pos,
            )
            continue
        try:
            shutil.rmtree(d)
        except OSError as exc:
            logger.warning("Could not remove %s: %s", d, exc)
            continue
        removed_files += n
        removed_dirs.append(name)
        logger.info(
            "Removed %s (%d file(s)) — the sheet declares no %s strain at %s",
            d,
            n,
            channel,
            pos,
        )
    return removed_files, removed_dirs


def _remove_orphaned_evidence_dir(
    output_root: Path,
    pos: str,
    channel: str,
    *,
    test: bool = False,
    kept: list[dict[str, str]] | None = None,
) -> tuple[int, str | None]:
    """Delete ``<channel>_omnipose`` at a red-only position.

    An older run wrote the folder as evidence for a derivation that never ran there. The
    channel is now segmented directly into its own folder, and nothing
    reads the old one. The caller decides that the position is red-only; this function
    decides only whether the folder may go. All of these must hold:

    * It is a direct child of the position's mask folder.
    * No symbolic link lies on the way from ``output_root`` (itself included) down to
      it, itself included (`reached_through_link`).
    * Its ``_job.json`` names this channel (`_manifest_names_channel`). Without that
      record the folder is someone else's.

    A folder kept for one of the first two reasons is appended to ``kept``, when given,
    as ``{"directory", "reason"}``, for the stage's details. Never deletes
    under ``test=`` ([INV-24]). Returns ``(files_removed, name or None)``.
    """
    import shutil

    from friendchip.runners._helpers.cleanup import reached_through_link

    pos_dir = output_root / pos
    name = f"{channel}{OMNIPOSE_DIR_SUFFIX}"
    d = pos_dir / name
    if not d.is_dir():
        return 0, None
    # A linked directory itself is one `reached_through_link` names below: kept.
    linked = reached_through_link(output_root, d)
    why = (
        linked
        if linked is not None
        else (
            None
            if d.resolve().parent == pos_dir.resolve()
            else f"not a direct child of {pos_dir}"
        )
    )
    if why is not None:
        logger.warning("Refusing to remove %s — %s", d, why)
        if kept is not None:
            kept.append({"directory": str(d), "reason": why})
        return 0, None
    if not _manifest_names_channel(d, channel):
        logger.info("Keeping %s — no segmentation record naming %s", d, channel)
        return 0, None
    n = sum(1 for _ in d.rglob("*") if _.is_file())
    if test:
        logger.info(
            "Test mode: would remove %s (%d file(s)) — %s is red-only at %s, its "
            "evidence is not used",
            d,
            n,
            channel,
            pos,
        )
        return 0, None
    try:
        shutil.rmtree(d)
    except OSError as exc:
        logger.warning("Could not remove %s: %s", d, exc)
        return 0, None
    logger.info(
        "Removed %s (%d file(s)) — %s is red-only at %s (masks are tracked directly)",
        d,
        n,
        channel,
        pos,
    )
    return n, name


def _load_channel_frame(
    path: Path,
    channel: str,
    *,
    restore_contrast: bool,
    roi: tuple[int, int, int, int] | None,
    shifts: list[tuple[float, float]] | None,
    rotation: float,
    first_frame_number: int,
) -> np.ndarray | None:
    """One frame as Omnipose is given it, or None when it cannot be read.

    The stage's loop and `preview_frame` both read a frame here. ``roi``, ``shifts``
    and ``rotation`` are empty for a source already cut (`_resolve_channel_source`).
    """
    img = _as_exported(_load_image(path), channel, restore_contrast=restore_contrast)
    if img is None:
        return None
    # warn_context=None: segmentation silently falls back to no shift for an
    # out-of-range frame (it does not flood a warning per frame).
    tx, ty = _shift_for_frame(shifts, _frame_number_from_name(path), first_frame_number)
    if tx != 0.0 or ty != 0.0 or roi is not None or rotation:
        img = _apply_shift_and_crop(img, tx, ty, roi, rotation_deg=rotation)
    return img


def _process_position(
    pos: str,
    tiff_root: Path,
    output_root: Path,
    selected_channels: list[str],
    config: Mapping[str, Any],
    use_gpu: bool,
    progress_callback: ProgressCallback | None,
    *,
    denoised_root: Path | None = None,
    force_skip_transform: bool = False,
    test: bool = False,
) -> dict[str, Any]:
    t0 = time.monotonic()
    derive_gfp, _ = _resolve_seg_config(config)
    # The sheet, read once for the position (it was re-read per question).
    declared = sheet_channel_declaration(config)
    dark_strains = strains_without_channel(config)

    pos_dir = tiff_root / source_position(config, pos)
    if not pos_dir.is_dir():
        return {
            "pos": pos,
            "ok": False,
            "error": f"TIFF directory not found: {pos_dir}",
        }
    # The range the listings are cut to (none under --test), named when a folder
    # holds frames and none in it.
    frame_range = None if test else _resolve_frame_range_for_position(config, pos)

    channel_dirs = _position_channel_dirs(pos_dir, selected_channels)
    if not channel_dirs:
        return {"pos": pos, "ok": False, "error": "no matching channel directories"}
    experiment_pair = _derivation_pair(config, (d.name for d in channel_dirs))
    pair = _position_pair(experiment_pair, declared, pos)
    # Red-only HERE: the experiment derives, this position's sheet declares the
    # target absent. Its old `<red>_omnipose` evidence is orphaned.
    red_only = experiment_pair.complete and derive_gfp and pair.target is None
    orphans_removed: list[str] = []
    #: Folders the two removers left because a link reaches them.
    absent_kept: list[dict[str, str]] = []
    orphans_kept: list[dict[str, str]] = []

    channels_ok = 0
    channels_skipped = 0
    resume_notes: list[str] = []
    masks_written = 0
    # Why each failed channel failed: the position's error, which the driver's message
    # gives. The progress lines below are dropped in a worker process.
    channel_failures: list[str] = []
    gfp_pending: list[str] = []
    absent_channels: set[str] = set()
    absent_files_removed = 0
    channel_source_files: dict[str, list[Path]] = {}
    # Per channel: (apply_transform, first frame number) — the derivation registers
    # the raw fluorescence the same way the Phase masks were made.
    channel_transform: dict[str, tuple[bool, int]] = {}
    #: {channel: source frames that could not be read} — named in the result.
    unreadable_sources: dict[str, list[str]] = {}
    #: {channel: why it had no frame to segment} — named in the result, except where
    #: the sheet declares the channel holds no strain here.
    without_frames: dict[str, str] = {}
    #: {channel: the same, for one whose frames are all unreadable} — those are
    #: named one by one in `unreadable_sources`.
    none_readable: dict[str, str] = {}

    # One door, shared with preview_resume and verify ([INV-11]): per channel the
    # source directory, whether the crop/stab has to be applied on the way in,
    # the file list, and the first frame number `shifts[0]` is keyed to. All
    # resolved first, so a refused position is refused before ANY channel of it
    # is segmented: asked inside the loop, a denoised channel sorted before a raw
    # one was segmented and then the position refused.
    resolved = {
        channel_dir.name: _resolve_channel_source(
            config,
            pos,
            channel_dir,
            force_skip_transform=force_skip_transform,
            denoised_root=denoised_root,
            test=test,
        )
        for channel_dir in channel_dirs
    }
    refusal = _position_source_refusal(
        config,
        pos,
        ((src, apply, files) for src, apply, files, _fn in resolved.values()),
        tiff_root=tiff_root,
        denoised_root=denoised_root,
        dark_strains=dark_strains,
    )
    if refusal is not None:
        return {"pos": pos, "ok": False, "error": refusal}

    # Channel granularity, not frame: a channel's whole frame list goes to one
    # `_segment_channel` call, so there is no per-frame loop to report from.
    for ch_idx, channel_dir in enumerate(channel_dirs):
        channel = channel_dir.name
        src_dir, apply_transform, files, first_fn_for_shifts = resolved[channel]
        channel_transform[channel] = (apply_transform, first_fn_for_shifts)
        # The sheet declares no strain in this channel at this position, so there is
        # nothing to segment. On a channel with no cells Omnipose can crash and fail the
        # position, or return objects found in background. Ask the sheet's declaration,
        # never what is on disk; an undeclared position is segmented as usual.
        # Ask before looking at the files, as the plan and verify do ([INV-11]): an
        # absent partner's empty folder would otherwise read as "never segmented", and
        # the position's GFP would not be derived.
        if _channel_has_no_strain(declared, pos, channel):
            _emit(
                progress_callback,
                f"  {pos}/{channel}: declared monoculture — {channel} does not apply",
            )
            resume_notes.append(
                f"{pos}/{channel}: skipped — declared monoculture, no {channel} strain"
            )
            channels_skipped += 1
            absent_channels.add(channel)
            n_removed, dirs_removed = _remove_absent_channel_masks(
                output_root, pos, channel, test=test, kept=absent_kept
            )
            if dirs_removed:
                absent_files_removed += n_removed
                note = (
                    f"{pos}/{channel}: removed {', '.join(dirs_removed)} "
                    f"({n_removed} file(s)) — masks for a strain that is not here"
                )
                resume_notes.append(note)
                _emit(progress_callback, f"  {note}")
            # Still record the file list: the derivation keys its frames off these,
            # and without them it cannot tell "no strain here" from "mCherry was
            # never segmented", which is the difference between deriving GFP from
            # Phase alone and refusing to derive at all.
            channel_source_files[channel] = files
            continue

        if not files:
            _emit(
                progress_callback, f"  {pos}/{channel}: no TIFF files found, skipping"
            )
            without_frames[channel] = _why_no_frames(src_dir, frame_range)
            continue

        if derive_gfp and channel == pair.target:
            gfp_pending.append(channel)
            channel_source_files[channel] = files
            # Its masks are DERIVED below; Omnipose segments it only as evidence for
            # the validated rule, into `<target>_omnipose`.
            if not _gfp_evidence_here(config, declared, pos, pair):
                continue

        if red_only and channel == pair.source:
            n_orphan, orphan = _remove_orphaned_evidence_dir(
                output_root, pos, channel, test=test, kept=orphans_kept
            )
            if orphan:
                orphans_removed.append(orphan)
                note = (
                    f"{pos}/{channel}: removed {orphan} ({n_orphan} file(s)) — "
                    f"red-only position, masks are tracked directly"
                )
                resume_notes.append(note)
                _emit(progress_callback, f"  {note}")

        # Resume ([INV-21]): a manifest INSIDE this channel's mask directory,
        # validated against disk, this stage's params and a source-TIFF fingerprint;
        # written last, so a mid-write kill re-runs. Placed BEFORE the roi/shifts
        # resolve so a skipped channel pays no ECC recompute.
        _migrate_omnipose_dir(output_root, pos, channel, config, pair)
        out_dir = output_root / pos / _omnipose_dir_name(channel, config, pair)
        evidence = _is_evidence_dir(channel, config, pair)
        job_params = _segmentation_job_params(
            config, pos, channel, apply_transform=apply_transform, evidence=evidence
        )
        # The red channel when it is not derived writes a cleaned copy to its own
        # directory beside the uncleaned evidence; both records must hold.
        twin = _evidence_twin(channel, config, pair)
        tracked_dir = output_root / pos / channel
        tracked_params = _segmentation_job_params(
            config, pos, channel, apply_transform=apply_transform, evidence=False
        )
        # owns_dir=False: `accessory_masks` writes `_binary.tif` / `_shadow.tif`
        # beside every mask here, so a whole-directory count reads 2-3x the manifest
        # and would re-segment a complete channel. Check that every recorded mask
        # is present instead (same shape as `lineage`); an outline file an older
        # record names is not asked for (`NO_LONGER_WRITTEN_SUFFIXES`).
        decision = _segmentation_resume_decision(
            output_root,
            pos,
            channel,
            config,
            pair,
            files=files,
            apply_transform=apply_transform,
            force=force_recompute(config),
        )
        log_resume_decision(f"{pos}/{channel}", decision)
        if decision.complete:
            channels_ok += 1
            channels_skipped += 1
            # The source list still has to be published: if this position's GFP
            # is DERIVED, derivation needs Phase/mCherry source paths to locate
            # the masks we just decided not to recompute. Publishing `files`
            # rather than the (unavailable) `loaded` subset is safe —
            # _derive_gfp_masks skips any frame whose mask is absent.
            channel_source_files[channel] = files
            resume_notes.append(f"{pos}/{channel}: skipped — {decision.reason}")
            _emit(progress_callback, f"  {pos}/{channel}: already segmented, skipping")
            report_job_progress(ch_idx + 1, len(channel_dirs))
            continue
        # A previous run's manifest must not survive this one: if THIS attempt is
        # killed part-way, the stale record would describe outputs that are now a
        # mixture of two runs, and the next run would skip them.
        resume_notes.append(f"{pos}/{channel}: segmenting — {decision.reason}")
        job_manifest_path(out_dir).unlink(missing_ok=True)
        if twin:
            job_manifest_path(tracked_dir).unlink(missing_ok=True)
            # A flip from the default mode: these describe derived masks, whose labels
            # are other cells than the cleaned copy about to replace them. Lineage would
            # merge the confidences onto it with no error.
            if tracked_dir.is_dir():
                for name in (DERIVED_MANIFEST_NAME, IDENTITY_CONFIDENCE_NAME):
                    for stale_claim in tracked_dir.rglob(name):
                        stale_claim.unlink(missing_ok=True)

        roi: tuple[int, int, int, int] | None = None
        shifts: list[tuple[float, float]] | None = None
        rotation = 0.0
        if apply_transform:
            roi = _crop_roi_from_config(config, pos)
            rotation = _rotation_from_config(config, pos)
            shifts = _load_stab_shifts(config, pos, tiff_root)

        images: list[np.ndarray] = []
        loaded: list[Path] = []
        unreadable: list[str] = []
        # A raw export's contrast, on the full frame before the crop/stab, so
        # Omnipose receives the stretched export's bytes. Only a
        # source read from the TIFF tree itself: `apply_transform` is False for a
        # denoised channel (denoising restored it) and the legacy cropped tree.
        restore = apply_transform and restore_export_contrast(
            config, tiff_root, pos, channel
        )
        # Read on a few threads, kept in the listing's order (`_in_order`).
        read_frames = _in_order(
            partial(
                _load_channel_frame,
                channel=channel,
                restore_contrast=restore,
                roi=roi,
                shifts=shifts,
                rotation=rotation,
                first_frame_number=first_fn_for_shifts,
            ),
            files,
        )
        for src_path, img in zip(files, read_frames, strict=True):
            if img is None:
                # Skipped, as always — but COUNTED and named: a
                # transient share error used to leave a hole no run would refill.
                unreadable.append(src_path.name)
                continue
            images.append(img)
            loaded.append(src_path)
        del read_frames

        if unreadable:
            unreadable_sources[channel] = unreadable
            note = (
                f"{pos}/{channel}: {len(unreadable)} unreadable source frame(s) skipped "
                f"({', '.join(unreadable[:3])}{', …' if len(unreadable) > 3 else ''}); "
                "no resume record is written, so the next run retries the channel"
            )
            resume_notes.append(note)
            _emit(progress_callback, f"  {note}")
        if not images:
            _emit(
                progress_callback,
                f"  {pos}/{channel}: no valid images loaded, skipping",
            )
            none_readable[channel] = f"no frame of {src_dir} could be read"
            continue

        omni = _omnipose_eval_settings(config, channel)
        model_name = _omnipose_model(config, channel)
        _emit(
            progress_callback,
            f"{pos}/{channel}: segmenting {len(images)} frame(s) with {model_name} "
            f"(mask_threshold={omni['mask_threshold']:g}, tile={'on' if omni['tile'] else 'off'}, "
            f"presmooth_sigma={omni['presmooth_sigma']:g}, min_size={omni['min_size']:g}, "
            f"flow_threshold={omni['flow_threshold']:g})",
        )
        tic = time.time()
        off_settings: dict[int, str] = {}
        try:
            masks, _ = _segment_channel(
                images,
                channel,
                use_gpu=use_gpu,
                off_settings=off_settings,
                model_name=model_name,
                **omni,
            )
        except Exception as exc:  # noqa: BLE001 - besteffort
            # A segmentation exception is a real failure (not a benign skip like
            # an unreadable source): record it so the position reports ok=False
            # and run/verify agree the masks are genuinely missing ([INV-11]).
            channel_failures.append(f"{channel}: segmentation failed: {exc}")
            _emit(progress_callback, f"  {pos}/{channel_failures[-1]}")
            continue
        _emit(progress_callback, f"  {pos}/{channel}: done in {time.time() - tic:.1f}s")
        # The normalised frames are read by nothing below.
        del images

        # The tracked copy of an evidence directory is cleaned from the uncleaned
        # masks BEFORE anything else touches them.
        tracked_masks: list[np.ndarray] | None = (
            _finish_masks([m.copy() for m in masks], evidence=False)[0]
            if twin
            else None
        )
        masks, field_dropped = _finish_masks(masks, evidence=evidence)
        if field_dropped:
            _emit(
                progress_callback,
                f"  {pos}/{channel}: dropped {field_dropped} whole-field label(s) "
                f"(> {FIELD_LABEL_MAX_FRACTION:.0%} of the frame) across "
                f"{sum(1 for m in masks if not m.any())} now-empty frame(s) — "
                "Omnipose masked the empty field, not a cell",
            )
        try:
            # The tracked copy first, the evidence (the record that decides the
            # channel is done) last; each directory records its own params.
            targets: list[tuple[Path, list[np.ndarray], dict[str, Any]]] = []
            if tracked_masks is not None:
                targets.append((tracked_dir, tracked_masks, tracked_params))
            targets.append((out_dir, masks, job_params))
            for target_dir, target_masks, target_params in targets:
                n = _save_channel_masks(target_dir, target_masks, loaded)
                # LAST, and atomically: the manifest is the claim that this channel
                # is done, so it may not exist until the masks it describes do — and
                # not at all over a frame that could not be read: its `inputs` name
                # every frame, so a record would skip the hole on every later run.
                if not unreadable:
                    write_job_manifest(
                        target_dir,
                        stage="segmentation",
                        job=f"{pos}/{channel}",
                        # The masks only: no outline file is written.
                        outputs=[
                            target_dir / f"{src.stem}_cp_masks.tif" for src in loaded
                        ],
                        inputs=files,
                        params=target_params,
                        # Additive, and outside the fingerprint: which frames ran off
                        # the configured settings.
                        extra={
                            "n_masks": n,
                            "channel": channel,
                            "position": pos,
                            **(
                                {
                                    "off_settings_frames": {
                                        loaded[i].name: why
                                        for i, why in sorted(off_settings.items())
                                    }
                                }
                                if off_settings
                                else {}
                            ),
                        },
                    )
            _emit(progress_callback, f"  {pos}/{channel}: saved {n} mask(s)")
            masks_written += n
            channels_ok += 1
            if channel not in gfp_pending:
                # The derivation target keeps its full listing (set above), as it did
                # when it was never segmented: the derivation keys frames off it.
                channel_source_files[channel] = loaded
        except Exception as exc:  # noqa: BLE001 - besteffort
            channel_failures.append(f"{channel}: failed to save masks: {exc}")
            _emit(progress_callback, f"  {pos}/{channel_failures[-1]}")

        del masks
        gc.collect()
        report_job_progress(ch_idx + 1, len(channel_dirs))

    # A channel Bio2TIFF never exported has no directory and so never reached the
    # loop above — and since 2026-09-08 the export itself is gated on the sheet, so
    # that is exactly what a declared monoculture looks like. Asking the
    # declaration of the CONFIGURED channel list too is what lets the derivation tell
    # "no mCherry strain here" (derive GFP from Phase alone) from "mCherry was never
    # segmented" (refuse): without it a declared monoculture got NO GFP masks at all
    # while run and verify both still reported ok.
    exported = {d.name for d in channel_dirs}
    for channel in selected_channels:
        if channel in exported:
            continue
        if not _channel_has_no_strain(declared, pos, channel):
            # Named as an empty folder is, where the sheet says the strain is here.
            # An undeclared position's missing channel may never have been imaged
            # there, so it stays unnamed.
            if _channel_declares_a_strain(declared, pos, channel):
                _emit(progress_callback, f"  {pos}/{channel}: never exported, skipping")
                without_frames[channel] = _why_no_frames(pos_dir / channel, frame_range)
            continue
        _emit(
            progress_callback,
            f"  {pos}/{channel}: declared monoculture — {channel} was never exported",
        )
        resume_notes.append(
            f"{pos}/{channel}: skipped — declared monoculture, no {channel} strain"
        )
        channels_skipped += 1
        absent_channels.add(channel)
        # The same targeted cleanup the in-loop branch does. It has to be driven from
        # the declaration rather than from the TIFF directory, or masks an earlier
        # run left become unreachable the moment the export gate removes that
        # directory — and tracking globs them as a phantom second strain.
        n_removed, dirs_removed = _remove_absent_channel_masks(
            output_root, pos, channel, test=test, kept=absent_kept
        )
        if dirs_removed:
            absent_files_removed += n_removed
            note = (
                f"{pos}/{channel}: removed {', '.join(dirs_removed)} "
                f"({n_removed} file(s)) — masks for a strain that is not here"
            )
            resume_notes.append(note)
            _emit(progress_callback, f"  {note}")

    phase_ch = next((c for c in selected_channels if is_phase_channel(c)), None)
    no_frames = {**without_frames, **none_readable}
    if phase_ch and phase_ch not in exported:
        no_frames[phase_ch] = _why_no_frames(pos_dir / phase_ch, frame_range)
    for gap in _derivation_gaps(
        config,
        declared,
        pos,
        pair,
        phase_channel=phase_ch,
        files=channel_source_files,
        no_frames=no_frames,
    ):
        channel_failures.append(gap)
        _emit(progress_callback, f"  {pos}/{gap}")

    if derive_gfp and gfp_pending:
        mcherry_ch = pair.source
        phase_files = channel_source_files.get(phase_ch or "") if phase_ch else []
        mcherry_files = channel_source_files.get(mcherry_ch or "") if mcherry_ch else []

        # A DECLARED-absent mCherry is not a missing prerequisite: every Phase cell
        # is the one strain that is there, so GFP still derives. Only a
        # channel that should have been segmented and was not blocks the derivation;
        # whether that fails the position is `_derivation_gaps`' answer, above.
        mch_absent = bool(mcherry_ch) and mcherry_ch in absent_channels
        if (
            not phase_files
            or not phase_ch
            or not mcherry_ch
            or (not mcherry_files and not mch_absent)
        ):
            _emit(
                progress_callback,
                f"  {pos}: cannot derive GFP — Phase or mCherry not segmented",
            )
        else:
            deriv_shifts = None
            for gfp_ch in gfp_pending:
                call = _derivation_call(
                    config,
                    pos,
                    phase_ch=phase_ch,
                    mcherry_ch=mcherry_ch,
                    gfp_ch=gfp_ch,
                    gfp_pending=gfp_pending,
                    phase_files=phase_files,
                    mcherry_files=mcherry_files or [],
                    gfp_files=channel_source_files.get(gfp_ch) or [],
                    channel_transform=channel_transform,
                    force_skip_transform=force_skip_transform,
                    mch_absent=mch_absent,
                    tiff_root=tiff_root,
                )
                # Resume ([INV-21]) through the record the derivation writes, asked
                # BEFORE the shifts are loaded so a skip costs no ECC.
                decision = _derivation_resume_decision(
                    output_root, pos, call, force=force_recompute(config)
                )
                log_resume_decision(f"{pos}/{gfp_ch} (derived)", decision)
                if decision.complete:
                    channels_ok += 1
                    channels_skipped += 1
                    resume_notes.append(
                        f"{pos}/{gfp_ch}: skipped (derived) — {decision.reason}"
                    )
                    _emit(
                        progress_callback,
                        f"  {pos}/{gfp_ch}: already derived, skipping",
                    )
                    continue
                resume_notes.append(f"{pos}/{gfp_ch}: deriving — {decision.reason}")
                if deriv_shifts is None and any(
                    call["source_needs_transform"].values()
                ):
                    deriv_shifts = _load_stab_shifts(config, pos, tiff_root)
                n = _derive_gfp_masks(
                    output_root, pos, **call, stab_shifts=deriv_shifts
                )
                derive_mch = call["derive_mcherry"]
                _emit(
                    progress_callback,
                    f"  {pos}/{gfp_ch}: derived {n} {gfp_ch} mask(s)"
                    + (
                        f" and {n} {mcherry_ch} mask(s) from Phase"
                        if derive_mch
                        else ""
                    ),
                )
                if n > 0:
                    masks_written += n
                    channels_ok += 1
                elif _derived_frame_targets(
                    list(phase_files),
                    list(mcherry_files or []),
                    phase_channel=phase_ch,
                    mcherry_channel=mcherry_ch,
                    target_channel=gfp_ch,
                    mcherry_absent=mch_absent,
                    carry_frames=call["carry_frames"],
                ):
                    # Frames in scope and not one derived: every one lacked a
                    # readable Phase or mCherry mask. Not ok on Phase alone — the
                    # position reported ok with no derived channel.
                    channel_failures.append(
                        f"{gfp_ch}: no frame could be derived, every Phase or "
                        f"{mcherry_ch} mask in scope being missing or unreadable"
                    )
                    _emit(progress_callback, f"  {pos}/{channel_failures[-1]}")

    elapsed = round(time.monotonic() - t0, 1)
    logger.info("%s done in %.1fs", pos, elapsed)
    return {
        "pos": pos,
        # A per-channel segmentation/save exception (channel_failures) is a real
        # failure, so the position can't report ok while masks are missing
        # ([INV-11]), and so is a source the derivation needed (`_derivation_gaps`).
        "ok": channels_ok > 0 and not channel_failures,
        **(
            {}
            if channels_ok > 0 and not channel_failures
            else {"error": "; ".join(channel_failures) or "no channel was segmented"}
        ),
        # Named, not merely counted: a channel that was never segmented has to be
        # visible in the report, or "N position(s) OK" quietly covers it.
        "channels_absent": sorted(absent_channels),
        "absent_files_removed": absent_files_removed,
        # Red-only position: orphaned `<red>_omnipose` directories removed.
        "orphaned_evidence_dirs_removed": orphans_removed,
        # Left because a symbolic link reaches them: named, not removed.
        "absent_channel_masks_kept": absent_kept,
        "orphaned_evidence_dirs_kept": orphans_kept,
        "channels": channels_ok,
        "channels_skipped": channels_skipped,
        # Carried back because the decision is made in a worker process: its log
        # records now reach the stage log (`run_jobs_parallel`'s relay), but the
        # progress callback exists only on the driver, where run() reports them.
        "resume_notes": resume_notes,
        "unreadable_sources": unreadable_sources,
        "channels_without_frames": without_frames,
        "masks": masks_written,
        "channel_failures": len(channel_failures),
        "elapsed_s": elapsed,
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _segmentation_plan(
    config: Mapping[str, Any], positions: list[str], *, gpu_detected: bool
) -> GpuExecutionPlan:
    """Device, concurrency and caps for ``positions``: `run`'s, and the preview's for one.

    Centralised probe->size->cap (`_plan_gpu_execution`, shared with tracking). GPU
    path: multi-process, concurrency = min(VRAM, cores, RAM) bounded by
    ``compute.max_gpu_jobs``, each worker capping real VRAM ([INV-14]). CPU fallback:
    in-process at half the ALLOCATED cores ([INV-20]), at most 4; a backend that stays
    in this process never takes the GPU. On a Mac the fallback also says how many
    threads the network gets (`_give_torch_the_cores`).
    """
    backend = _resolve_backend(None, _section(config, "compute"))
    plan = _plan_gpu_execution(
        config,
        on_gpu=gpu_detected and backend in ("native", "process"),
        n_jobs=len(positions),
        positions=positions,
        budget=SEGMENTATION_BUDGET,
        cpu_fallback_cap=max(1, min(_effective_cpu_count(config) // 2, 4)),
    )
    n_jobs = 1 if backend == "serial" else len(positions)
    return _give_torch_the_cores(plan, config, n_jobs=n_jobs)


def _segment_position_job(
    pos: str,
    *,
    tiff_root: Path,
    output_root: Path,
    selected_channels: list[str],
    config: Mapping[str, Any],
    use_gpu: bool,
    denoised_root: Path | None,
    force_skip_transform: bool,
    test: bool,
    plan: GpuExecutionPlan,
) -> dict[str, Any]:
    """Single-arg adapter so ``run_jobs_parallel`` can drive ``_process_position``.

    Module-level (picklable by reference) for the out-of-process backends. On the
    out-of-process GPU path each worker owns its own CUDA context: ``_apply_worker_caps``
    caps real VRAM ([INV-14] — nothing outside the worker enforces VRAM) and pins
    its CPU thread pools ([INV-17]) *before* the Omnipose model loads, so two
    co-scheduled positions can't both claim the whole device or oversubscribe the
    cores on mask reconstruction. ``progress_callback`` is ``None`` inside the worker
    (it can't cross a process boundary); ``run()`` reports per-position completion
    from the returned result via ``on_result``.
    """
    _apply_worker_caps(plan)
    return _process_position(
        pos,
        tiff_root,
        output_root,
        selected_channels,
        config,
        use_gpu,
        None,
        denoised_root=denoised_root,
        force_skip_transform=force_skip_transform,
        test=test,
    )


def _gfp_precondition_met(
    output_root: Path,
    pos_name: str,
    channel_dirs: list[Path],
    mcherry_dir_name: str | None = None,
    mcherry_absent: bool = False,
    *,
    mcherry_channel: str | None,
) -> bool:
    """True if GFP derivation could have run for this position.

    GFP masks are derived from Phase + mCherry masks; if either channel wasn't
    segmented (no output masks) the run produces no GFP, so verify must not
    expect it. Mirrors the precondition in ``_process_position``.

    ``mcherry_absent`` is the declared-monoculture case: there is no partner to
    intersect with and the run derives GFP from Phase alone, so Phase masks are the
    whole precondition. Without this the verifier stops expecting the GFP masks the
    run does write — a check that silently weakens exactly where a channel went
    missing.
    """
    phase_ch = next((d.name for d in channel_dirs if is_phase_channel(d.name)), None)
    # The derivation's source (`_derivation_pair`), if its directory is here.
    mch_ch = next((d.name for d in channel_dirs if d.name == mcherry_channel), None)
    if not phase_ch:
        return False
    if mcherry_absent:
        d = output_root / pos_name / phase_ch
        return d.is_dir() and _has_mask_files(d)
    if not mch_ch:
        return False

    def _has_masks(channel: str) -> bool:
        d = output_root / pos_name / channel
        return d.is_dir() and _has_mask_files(d)

    if not _has_masks(phase_ch):
        return False
    # Derived mCherry: Omnipose masks sit in <channel>_omnipose once the mode has
    # run, and still in the channel directory on an experiment segmented before it.
    return _has_masks(mcherry_dir_name or mch_ch) or _has_masks(mch_ch)


def _resolve_scope(
    config: Mapping[str, Any], *, test: bool
) -> tuple[Path, list[str], list[str]]:
    """Single source of run/verify position scope — [INV-11].

    Returns ``(output_root, selected_channels, pos_names)`` with the test-mode
    position reduction and the ``Verifications`` output subdir applied once, so
    ``run()`` and ``verify_segmentation_outputs`` cannot drift on which positions
    (or which output root) are in scope. Per-frame limits (``test`` → first frame,
    else ``frame_range``) stay in ``_process_position`` / the verifier, both keyed
    on the same ``test`` flag.
    """
    source_dir = Path(source_directory(config))
    output_root = source_dir / SEGMENTATION_DIR_NAME
    if test:
        output_root = output_root / VERIFICATIONS_DIR_NAME
    selected_channels = _resolve_channels(config)
    pos_names = _test_reduce_positions(_resolve_positions(config), test=test)
    return output_root, selected_channels, pos_names


def _resolve_source_mode(
    config: Mapping[str, Any],
) -> tuple[Path | None, bool, Path | None, str | None]:
    """Where this stage reads from, and whether it must transform on the fly.

    ``(tiff_root, force_skip_transform, denoised_root, error)`` — ``error`` set
    means the experiment has no readable TIFF tree and the caller should say so
    in its own idiom.

    Shared by ``run()`` and ``preview_resume`` ([INV-11]). It has to be, because
    ``apply_transform`` is an input to the resume fingerprint: a preview that
    guessed it would report "skip" where the run says "parameters changed", which
    is precisely the preview-disagrees-with-the-run failure that `friendchip plan`'s
    per-stage SKIP/REDO counts exist to avoid.
    ``verify_segmentation_outputs`` deliberately does NOT use it and says why — it
    checks the half that needs no re-derivation.
    """
    src_str = source_directory(config)
    if not src_str:
        return None, False, None, "source_directory not set in config"
    refusal = _segmentation_switch_refusal(config) or _reporters_only_refusal(config)
    if refusal is not None:
        return None, False, None, refusal
    source_dir = Path(src_str)
    tiff_root = _tiff_root(config, source_dir)
    force_skip_transform = False
    if not tiff_root.is_dir():
        # Tiff_crop_stab/ was the output of older legacy crop scripts — already
        # cropped/stabilised, so transforms must not be re-applied.
        if not uses_legacy_cropped_tree(config, source_dir):
            return None, False, None, f"TIFF directory not found: {tiff_root}"
        tiff_root = source_dir / LEGACY_CROPPED_TIFF_DIR
        force_skip_transform = True
    _, use_denoised = _resolve_seg_config(config)
    try:
        denoised_root = (
            _find_denoised_root(config, source_dir) if use_denoised else None
        )
    except DenoisedSourceMissing as exc:
        return None, False, None, str(exc)
    # Frames a quoted "false" denoised with the switch ON, in the folder a genuine
    # `false` names: proven by their records, refused, never read as the
    # configured set. Denoising's next real run removes them.
    mislabelled = (
        quoted_false_sets_read(config, denoised_root) if denoised_root else None
    )
    if mislabelled is not None:
        switch, sets = mislabelled
        return (
            None,
            False,
            None,
            (
                f"segmentation.use_denoised would read {denoised_root}, where an "
                f'earlier denoising run given {switch} as the quoted string "false" '
                f"denoised with it on ({', '.join(sets)}). Run denoising, which "
                "removes those sets, then segment."
            ),
        )
    return tiff_root, force_skip_transform, denoised_root, None


def _position_channel_dirs(pos_dir: Path, selected: Sequence[str]) -> list[Path]:
    """One position's channel folders in scope, for run, the preview and verify.

    The non-fluorescent strain's is named here though no export writes it: its images are
    Phase's (`_resolve_channel_source`), so every loop meets it as a channel whose
    masks are derived."""
    dirs = [
        d
        for d in pos_dir.iterdir()
        if d.is_dir()
        and d.name != "meta"
        and not is_nonfluor_channel(d.name)
        and (not selected or d.name in selected)
    ]
    if NONFLUOR_CHANNEL in selected:
        dirs.append(pos_dir / NONFLUOR_CHANNEL)
    return sorted(dirs)


def _resolve_channel_source(
    config: Mapping[str, Any],
    pos: str,
    channel_dir: Path,
    *,
    force_skip_transform: bool,
    denoised_root: Path | None,
    test: bool,
) -> tuple[Path, bool, list[Path], int]:
    """One channel's ``(src_dir, apply_transform, files, first_frame_number)``.

    The single door for "what does this channel actually segment, and does it
    need the crop/stab applied on the way in?" — used by ``_process_position``
    and by ``preview_resume``, so the preview cannot enumerate a different file
    list or a different ``apply_transform`` from the run it predicts ([INV-11]).

    ``first_frame_number`` is taken BEFORE any frame filtering, because
    ``shifts[0]`` is keyed to the first frame of the unfiltered listing (stab shifts
    are keyed by absolute frame number). Returning it from here rather than recomputing
    it at the call site is what keeps that true for every caller.
    """
    channel_dir = image_folder(channel_dir.parent, channel_dir.name)
    channel = channel_dir.name
    if force_skip_transform:
        src_dir, apply_transform = channel_dir, False
    elif denoised_root is not None:
        denoised_ch_dir = denoised_root / pos / channel
        if denoised_ch_dir.is_dir():
            src_dir, apply_transform = denoised_ch_dir, False
        else:
            src_dir, apply_transform = channel_dir, True
    else:
        src_dir, apply_transform = channel_dir, True

    files = _list_tiff_files(src_dir)
    if not files:
        # -1 is `_frame_number_from_name`'s own "could not parse" value, so the
        # sentinel is the module's existing one rather than a new spelling. Every
        # caller drops out on the empty file list before it could be used.
        return src_dir, apply_transform, [], -1
    first_fn_for_shifts = _frame_number_from_name(files[0])
    if test:
        files = files[:1]
    else:
        frame_range = _resolve_frame_range_for_position(config, pos)
        if frame_range is not None:
            files = _filter_by_frame_range(files, frame_range)
    return src_dir, apply_transform, files, first_fn_for_shifts


def _dark_strain_refusal(
    config: Mapping[str, Any], dark: Mapping[int, tuple[str, ...]], pos: str
) -> str | None:
    """Why ``pos`` is refused for a strain no selected channel shows, or None.

    ``dark`` is `strains_without_channel` of the config, read once by the caller. The
    non-fluorescent strain's cells were called the labelled strain's, or neither got
    masks, at rc=0. With the derivation off, a strain that names a
    fluorophore whose channel is not selected is left to the user's selection: the
    other strain is segmented from its own images.
    """
    number = _parse_position_index(pos)
    strains = dark.get(number, ()) if number is not None else ()
    if not _derives_gfp(config) and not nonfluorescent_strain(config):
        strains = tuple(s for s in strains if not fluorophore_words(s))
    if not strains:
        return None
    if nonfluorescent_strain(config):
        return (
            f"{pos}: the sample sheet names {len(strains)} strains with no selected "
            f"channel ({' and '.join(strains)}); acquisition.nonfluorescent_strain tells "
            "one non-fluorescent strain from a labelled one, not two from each other"
        )
    return (
        f"{pos}: the sample sheet names {' and '.join(strains)}, whose name spells no "
        "channel in channels.selected, so its cells cannot be told from the labelled "
        "strain's. Select its channel, write its fluorophore as the channel is named, "
        "or, if it has no fluorescence, turn on acquisition.nonfluorescent_strain."
    )


def _position_source_refusal(
    config: Mapping[str, Any],
    pos: str,
    sources: Iterable[tuple[Path, bool, list[Path]]],
    *,
    tiff_root: Path,
    denoised_root: Path | None,
    dark_strains: Mapping[int, tuple[str, ...]],
) -> str | None:
    """Why ``run()`` refuses ``pos`` before segmenting any channel of it, or None.

    One answer for run, verify and the preview ([INV-11]), asked over every
    channel's resolved ``(src_dir, apply_transform, files)`` before the first is
    segmented. [INV-06] at use: the crop/stab rectangles are checked when a
    channel with frames has them applied on the way in, the frame measured being
    the raw one they were drawn on. A denoised channel is already cut, under the
    geometry its denoising record carries: one cut under other rectangles than
    the config holds now is refused, so masks are never made in the old
    coordinates; segmentation's own resume record does not carry
    the geometry, so a set still current re-segments nothing. The legacy
    pre-cropped tree has no record to ask. A strain of the sheet that no selected
    channel shows is asked first (``dark_strains``, `_dark_strain_refusal`).
    """
    refusal = _dark_strain_refusal(config, dark_strains, pos)
    if refusal is not None:
        return refusal
    sources = [(src, apply, files) for src, apply, files in sources if files]
    if any(apply for _src, apply, _files in sources):
        pos_dir = tiff_root / source_position(config, pos)
        refusal = crop_stab_geometry_refusal(
            config,
            pos,
            listed_frames=lambda: phase_frame_numbers(pos_dir),
            frame_shape=lambda: _position_frame_shape(
                tiff_root, source_position(config, pos)
            ),
        )
        refusal = refusal or raw_tiffs_refusal(
            config,
            pos,
            tiff_root,
            [src.name for src, apply, _files in sources if apply],
        )
        if refusal is not None:
            return refusal
    if denoised_root is None:
        return None
    for src_dir, apply, _files in sources:
        if not apply and src_dir.is_relative_to(denoised_root):
            refusal = denoised_geometry_refusal(config, pos, src_dir)
            if refusal is not None:
                return refusal
    return None


def _derivation_pair_warning(config: Mapping[str, Any], tiff_root: Path) -> str | None:
    """Why the derivation cannot run as configured, or None.

    ``derive_gfp_from_phase`` derives the green-family channel from Phase using the
    red-family channel's Omnipose masks. When the experiment's channels do not
    resolve to exactly one of each — a channel whose name and declared raw name
    spell no known family, or two of one family — the run must SAY so: it used to
    segment such channels directly with no word, rc=0. A Phase-only experiment has
    nothing to derive and is not warned.
    """
    derive, _ = _resolve_seg_config(config)
    if not derive:
        return None
    at_hand = (
        sorted(
            {d.name for d in tiff_root.glob("*/*") if d.is_dir() and d.name != "meta"}
        )
        if tiff_root.is_dir()
        else []
    )
    candidates = _derivation_candidates(config, at_hand)
    if not any(not is_phase_channel(c) for c in candidates):
        return None
    pair = derivation_channels(config, candidates)
    if pair.complete:
        return None
    if pair.target is not None:
        outcome = (
            f"{pair.target} is not segmented and cannot be derived without a source "
            f"(it gets no masks); every other channel is segmented directly"
        )
    else:
        outcome = (
            "no channel is derived from Phase: every fluorescence channel is "
            "segmented directly with Omnipose"
        )
    return (
        "derive_gfp_from_phase is on but its channels do not resolve. The target "
        f"is the one {DERIVATION_TARGET_FAMILY}-family channel "
        f"({pair.target or 'none'}), the source the one "
        f"{DERIVATION_SOURCE_FAMILY}-family channel ({pair.source or 'none'}): "
        + "; ".join(pair.problems)
        + f". So {outcome}. Name each channel by its fluorophore, or map its raw "
        "name in acquisition.channel_names."
    )


def _warn_if_derive_unnecessary(
    config: Mapping[str, Any],
    tiff_root: Path,
    progress_callback: ProgressCallback | None = None,
) -> None:
    """Warn when the derivation is on and some position cannot be derived.

    Derivation reconstructs the target (green-family) channel from Phase using the
    source (red-family) channel's masks, so a position whose target was acquired but
    whose source was not, and whose sheet does not declare the source strain absent
    there, gets no target masks at all. This names those positions at stage start,
    which is also where a silently dropped source acquisition first becomes visible;
    left unsaid, it surfaced two stages later as a tracking failure.

    A position where both channels were acquired is the default two-colour run
    and is not warned: deriving the target there is the configured method, not a
    mistake (it used to warn on every such run). An incomplete pair is
    `_derivation_pair_warning`'s to report, so it is not repeated here.

    Args:
        config: The experiment config; `segmentation.derive_gfp_from_phase`,
            the channel selection and the sample sheet are read.
        tiff_root: The exported TIFF tree (`Tiff/`), one directory per position.
        progress_callback: Receives the warning, prefixed ``WARNING:``, beside
            the log; `None` sends it to the log only.
    """
    # Found on a mixed monoculture / co-culture experiment, 2026-07-01: five
    # monoculture positions got no target masks and nothing said so.
    derive, _ = _resolve_seg_config(config)
    if not derive or not tiff_root.is_dir():
        return
    at_hand = sorted(
        {d.name for d in tiff_root.glob("*/*") if d.is_dir() and d.name != "meta"}
    )
    pair = _derivation_pair(config, at_hand)
    if not pair.complete:
        return
    target, source = pair.target, pair.source
    assert target is not None and source is not None
    declared = sheet_channel_declaration(config)
    # A position whose sheet declares no source strain is NOT one where the target
    # cannot be derived — it derives from Phase alone — so it must not be
    # named here as if the derivation were impossible. The same
    # predicate as `_process_position`'s "cannot derive" branch.
    no_source = [
        d.parent.name
        for d in sorted(tiff_root.glob(f"*/{target}"))
        if d.is_dir()
        and any(d.iterdir())
        and not _channel_has_no_strain(declared, d.parent.name, target)
        and (not (d.parent / source).is_dir() or not any((d.parent / source).iterdir()))
        and not _channel_has_no_strain(declared, d.parent.name, source)
    ]
    if not no_source:
        return
    shown = ", ".join(no_source[:5]) + ("…" if len(no_source) > 5 else "")
    msg = (
        f"derive_gfp_from_phase is on but {len(no_source)} position(s) with {target} "
        f"images have no {source} ({shown}), so {target} gets no masks there. "
        f"Export {source} if its strain is in the chamber. If not, declare those "
        f"positions' strains in the sample sheet, or set "
        f"segmentation.derive_gfp_from_phase=false to segment {target} directly."
    )
    logger.warning(msg)
    _emit(progress_callback, f"WARNING: {msg}")


def _report_position(
    pos: str,
    result: dict[str, Any],
    *,
    progress_callback: ProgressCallback | None,
) -> None:
    """Report one position's outcome, including why each channel ran or didn't.

    Runs on the DRIVER (``run_jobs_parallel`` calls ``on_result`` on the main
    thread). The resume decision itself is made inside the worker, whose log records
    did not reach the stage log then — measured on the 2026-08-04 experiment, where
    a fully-resumed run could say how many channels it skipped but not why. They do
    now (the worker log relay); the notes still go through the progress callback,
    which only the driver has.
    """
    for note in result.get("resume_notes", ()):
        _emit(progress_callback, f"  {note}")
    _emit(progress_callback, f"{pos} — done")


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Run Omnipose segmentation for all configured positions.

    Reads positions/channels from config. Prefers denoised TIFFs when
    config["segmentation"]["use_denoised"] is true (off by default): the set the
    configured denoising names, refused when only another method's set is there
    (``_find_denoised_root``). With no denoised output it falls back to raw TIFFs and
    reads crop/stabilisation sidecar JSON to apply transforms.

    Output: Segmentation_masks/PosNN/<channel>/<stem>_cp_masks.tif

    Args:
        config: The experiment config: the source directory, the position and channel
            selections, frame ranges, the `segmentation` and denoising settings, the
            crop/stab rectangles and the sample sheet.
        test: Test mode (`--test`): the highest-numbered position, first frame per
            channel, under `Segmentation_masks/Verifications/`. Deletes no stale masks;
            it logs what it would remove.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    tiff_root, force_skip_transform, denoised_root, mode_error = _resolve_source_mode(
        config
    )
    if mode_error is not None or tiff_root is None:
        return StageResult("segmentation", 1, mode_error or "no TIFF source")

    _warn_if_derive_unnecessary(config, tiff_root, progress_callback)
    # Said at the start, in the log and in the result: a derivation that cannot
    # resolve its channels used to fall back to direct segmentation in silence.
    pair_warning = _derivation_pair_warning(config, tiff_root)
    if pair_warning:
        logger.warning(pair_warning)
        _emit(progress_callback, f"WARNING: {pair_warning}")
    # use_denoised hands the identity derivation remapped fluorescence:
    # said at the start, in the log and in the result, never refused.
    remapped = denoised_fluorescence_channels(config) if denoised_root else []
    denoised_warning = (
        f"segmentation.use_denoised reads denoised {', '.join(remapped)} "
        f"({denoised_root.name}). {DENOISED_NOT_QUANTITATIVE}"
        if remapped and denoised_root
        else None
    )
    if denoised_warning:
        logger.warning(denoised_warning)
        _emit(progress_callback, f"WARNING: {denoised_warning}")
    unused_models = _unused_omnipose_models(config)
    if unused_models:
        logger.warning(unused_models)
        _emit(progress_callback, f"WARNING: {unused_models}")
    try:
        own_models = _model_files_in_use(config)
    except ModelUnavailable as exc:
        return StageResult("segmentation", 1, str(exc))
    if own_models:
        logger.info(own_models)
        _emit(progress_callback, own_models)

    positions = _resolve_positions(config)
    if not positions:
        return StageResult(
            "segmentation", 1, "No positions configured (positions.selected is empty)"
        )

    gpu_detected = _detect_gpu()

    output_root, selected_channels, pos_names = _resolve_scope(config, test=test)
    output_root.mkdir(parents=True, exist_ok=True)

    compute_cfg = _section(config, "compute")
    requested_backend = _resolve_backend(None, compute_cfg)
    plan = _segmentation_plan(config, pos_names, gpu_detected=gpu_detected)
    # The device is the PLAN's, never the probe's: the fallback (a thread/serial
    # backend, or an allocation naming 0 GPUs) sizes and caps no VRAM, so a job may
    # touch the GPU only when the plan put it there.
    use_gpu = plan.on_gpu
    # The fallback's own pool is a thread pool; a resolved `serial` stays serial.
    backend = "serial" if requested_backend == "serial" else plan.backend
    fallback_note = (
        f" (a GPU is visible, but backend={requested_backend} / the allocation "
        f"plans the CPU fallback)"
        if gpu_detected and not use_gpu
        else ""
    )
    # Device + concurrency go to the stage log as well as the callback: a CLI
    # run passes a callback, and the log is how a finished run says where it
    # ran.
    for line in (
        f"GPU={'yes' if use_gpu else 'no (CPU)'}{fallback_note}; "
        f"{f'denoised ({denoised_root.name})' if denoised_root else 'raw'} TIFFs",
        f"{len(pos_names)} position(s), "
        f"backend={backend or 'native'}, "
        f"{f'GPU×{plan.cap}' if use_gpu else f'{plan.cap} worker(s)'}",
    ):
        logger.info(line)
        if progress_callback:
            progress_callback(line)

    results: list[dict[str, Any]] = []
    failures: list[str] = []
    try:
        result_list, exec_failures = run_jobs_parallel(
            pos_names,
            partial(
                _segment_position_job,
                tiff_root=tiff_root,
                output_root=output_root,
                selected_channels=selected_channels,
                config=config,
                use_gpu=plan.on_gpu,
                denoised_root=denoised_root,
                force_skip_transform=force_skip_transform,
                test=test,
                plan=plan,
            ),
            config=config,
            backend=backend,
            num_gpus=plan.num_gpus,
            cap=plan.cap,
            ram_per_job_bytes=plan.ram_per_job_bytes,
            on_result=(
                partial(_report_position, progress_callback=progress_callback)
                if progress_callback
                else None
            ),
            progress_callback=progress_callback,
        )
        results.extend(result_list)
        for pos, exc in exec_failures:
            logger.error(
                "Segmentation failed for %s: %s",
                pos,
                without_position_prefix(str(exc), pos),
            )
            results.append({"pos": pos, "ok": False, "error": str(exc)})
        for result in results:
            if not result.get("ok"):
                # A refusal names its position itself (the geometry door's
                # "<pos>: ...", a denoised set's "<pos>/<channel>: ..."): the
                # line names it once.
                failed = result["pos"]
                error = without_position_prefix(
                    str(result.get("error", "unknown")), failed
                )
                failures.append(f"{failed}: {error}")
    finally:
        gc.collect()
        try:
            import torch  # ty: ignore[import-not-found]

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:  # noqa: BLE001 - cleanup
            pass

    positions_ok = sum(1 for r in results if r.get("ok"))
    total_masks = sum(r.get("masks", 0) for r in results if r.get("ok"))
    total_resumed = sum(r.get("channels_skipped", 0) for r in results)
    # Said out loud, because a fully-resumed run legitimately writes 0 masks and
    # "0 mask(s) written" with no explanation reads as a stage that did nothing.
    resumed_note = (
        f" ({total_resumed} channel(s) already complete, skipped)"
        if total_resumed
        else ""
    )
    # A deletion is never reported as a side note: it is the one thing this stage
    # does that cannot be undone by re-running it.
    total_absent_removed = sum(r.get("absent_files_removed", 0) for r in results)
    absent_note = (
        f" Removed {total_absent_removed} mask file(s) for channel(s) the sheet "
        f"declares hold no strain."
        if total_absent_removed
        else ""
    )
    orphaned_removed = sorted(
        f"{r['pos']}/{name}"
        for r in results
        for name in r.get("orphaned_evidence_dirs_removed", [])
    )
    # Folders the removers left because a symbolic link reaches them: named in the
    # details only, never removed and never an output this run changed.
    absent_kept = sorted(
        (k for r in results for k in r.get("absent_channel_masks_kept", [])),
        key=lambda k: k["directory"],
    )
    orphaned_kept = sorted(
        (k for r in results for k in r.get("orphaned_evidence_dirs_kept", [])),
        key=lambda k: k["directory"],
    )
    if orphaned_removed:
        absent_note += (
            f" Removed {len(orphaned_removed)} orphaned evidence dir(s) at red-only "
            f"position(s): {', '.join(orphaned_removed)}."
        )
    # Unreadable source frames are skipped by design and REPORTED, as denoising
    # does.
    unreadable_sources = {
        f"{r['pos']}/{channel}": names
        for r in results
        for channel, names in (r.get("unreadable_sources") or {}).items()
    }
    unreadable_note = (
        f" {sum(len(v) for v in unreadable_sources.values())} unreadable source "
        f"frame(s) skipped in {', '.join(sorted(unreadable_sources))} (no resume "
        "record written there; a re-run retries them)."
        if unreadable_sources
        else ""
    )
    # A channel with no frame to segment passed on a progress line the worker
    # drops: reported now, never a failure by itself, and said beside a
    # failure too, being often its cause.
    without_frames = {
        f"{r['pos']}/{channel}": why
        for r in results
        for channel, why in (r.get("channels_without_frames") or {}).items()
    }
    for job, why in sorted(without_frames.items()):
        logger.warning("%s: no frames to segment: %s", job, why)
    without_frames_note = (
        f" No frames to segment in {', '.join(sorted(without_frames))}: no masks "
        "were made there."
        if without_frames
        else ""
    )

    if failures:
        msg = (
            f"Segmentation finished with {len(failures)} failure(s): "
            + "; ".join(failures)
            + (f".{without_frames_note}" if without_frames_note else "")
        )
        rc = 1
    else:
        msg = (
            f"Segmentation complete: {positions_ok} position(s), "
            f"{total_masks} mask(s) written to {output_root}{resumed_note}."
            + absent_note
            + unreadable_note
            + without_frames_note
            + (f" WARNING: {pair_warning}" if pair_warning else "")
        )
        rc = 0

    verification = verify_segmentation_outputs(config, test=test)

    _emit(progress_callback, f"{msg}")
    return StageResult(
        "segmentation",
        rc,
        msg,
        {
            "gpu": use_gpu,
            "gpu_detected": gpu_detected,
            "backend": backend or "native",
            **({"denoised_root": str(denoised_root)} if denoised_root else {}),
            "output_root": str(output_root),
            "positions_ok": positions_ok,
            "positions_failed": len(results) - positions_ok,
            "total_masks": total_masks,
            "channels_resumed": total_resumed,
            # Reporting only ([INV-21]): nothing written or removed means a consumer
            # is not stale against this run.
            "outputs_changed": bool(
                sum(r.get("masks", 0) for r in results)
                or total_absent_removed
                or orphaned_removed
                or failures
            ),
            "absent_channel_files_removed": total_absent_removed,
            "orphaned_evidence_dirs_removed": orphaned_removed,
            "absent_channel_masks_kept": absent_kept,
            "orphaned_evidence_dirs_kept": orphaned_kept,
            "unreadable_sources": unreadable_sources,
            "channels_without_frames": without_frames,
            **({"derivation_warning": pair_warning} if pair_warning else {}),
            **(
                {"quantification_warning": denoised_warning} if denoised_warning else {}
            ),
            **({"unused_models": unused_models} if unused_models else {}),
            "results": results,
            "verification": verification,
        },
    )


@dataclass(frozen=True)
class SegmentationFrame:
    """One frame as the stage reads it for Omnipose, and the mask last saved for it.

    ``saved`` is ``mask_path`` as it is now, None when that is no mask of this frame's
    size. ``evidence`` says that Omnipose's masks of the channel only help to colour the
    cells.
    """

    number: int
    path: Path
    image: np.ndarray
    mask_path: Path
    saved: np.ndarray | None
    evidence: bool
    notes: tuple[str, ...]
    #: The first and the last frame a run reads of this channel here.
    span: tuple[int, int] = (0, 0)


@dataclass(frozen=True)
class SegmentationPreview:
    """One frame segmented as the stage would, and the mask the stage last saved for it.

    ``labels`` equals the mask file a run with the same config writes for the frame;
    ``saved`` is that file as it is now, None when there is none to compare.
    ``at_edge`` holds the cells that Omnipose found and the run leaves out because they
    touch the rim of the frame, ``rim`` pixels wide; where masks are not edge-cleaned
    it is empty and ``rim`` is 0.
    """

    frame_number: int
    image: np.ndarray
    labels: np.ndarray
    at_edge: np.ndarray
    rim: int
    saved: np.ndarray | None
    notes: tuple[str, ...]


def _recorded_off_settings(mask_dir: Path) -> dict[str, str]:
    """``{frame file: what it ran with}`` for the frames a run could not segment at its
    own settings, from the record beside the masks; empty without one."""
    try:
        record = json.loads(job_manifest_path(mask_dir).read_text())
    except (OSError, ValueError):
        return {}
    return record.get("off_settings_frames") or {}


def read_segmentation_frame(
    config: Mapping[str, Any],
    pos_name: str,
    channel: str,
    frame_number: int | None = None,
) -> SegmentationFrame:
    """One frame of one channel as a run reads it for Omnipose; saves nothing.

    The scope, the refusals and the reading are the stage's own. The one difference is
    the stabilisation. A run measures and stores the shifts of the whole position; this
    reads that store when it is current, else it measures this frame's shift and keeps
    it to itself.

    Raises `ValueError`, with the reason, when a run would not segment this channel
    with Omnipose at this position.

    Args:
        config: The experiment config.
        pos_name: The position, one of the selected ones.
        channel: The channel, one of the selected ones.
        frame_number: The frame; one with no image becomes the nearest, with a note.
            `None` takes the middle one.
    """
    tiff_root, force_skip_transform, denoised_root, refusal = _resolve_source_mode(
        config
    )
    if refusal is not None or tiff_root is None:
        raise ValueError(refusal or "no TIFF source")
    output_root, selected, positions = _resolve_scope(config, test=False)
    if pos_name not in positions:
        raise ValueError(f"{pos_name} is not one of the selected positions.")
    pos_dir = tiff_root / source_position(config, pos_name)
    channel_dirs = _position_channel_dirs(pos_dir, selected) if pos_dir.is_dir() else []
    names = [d.name for d in channel_dirs]
    if channel not in names:
        raise ValueError(f"{pos_name}: {channel} has no exported images.")

    declared = sheet_channel_declaration(config)
    if _channel_has_no_strain(declared, pos_name, channel):
        raise ValueError(
            f"{pos_name}: the sample sheet declares no {channel} strain here, so a "
            "run segments nothing in it."
        )
    pair = _position_pair(_derivation_pair(config, names), declared, pos_name)
    if (
        _derives_gfp(config)
        and channel == pair.target
        and not _gfp_evidence_here(config, declared, pos_name, pair)
    ):
        raise ValueError(
            f"{pos_name}: the {channel} masks are derived from Phase, and Omnipose "
            "never runs on this channel. Preview Phase."
        )

    sources = {
        d.name: _resolve_channel_source(
            config,
            pos_name,
            d,
            force_skip_transform=force_skip_transform,
            denoised_root=denoised_root,
            test=False,
        )
        for d in channel_dirs
    }
    refusal = _position_source_refusal(
        config,
        pos_name,
        ((src, apply, files) for src, apply, files, _fn in sources.values()),
        tiff_root=tiff_root,
        denoised_root=denoised_root,
        dark_strains=strains_without_channel(config),
    )
    if refusal is not None:
        raise ValueError(refusal)
    src_dir, apply_transform, files, first_frame_number = sources[channel]
    if not files:
        why = _why_no_frames(
            src_dir, _resolve_frame_range_for_position(config, pos_name)
        )
        raise ValueError(f"{pos_name}/{channel}: {why}")

    notes: list[str] = []
    path = files[len(files) // 2]
    if frame_number is not None:
        path = min(files, key=lambda p: abs(_frame_number_from_name(p) - frame_number))
        if _frame_number_from_name(path) != frame_number:
            notes.append(f"Frame {frame_number} has no image: this is the nearest.")
    shown = _frame_number_from_name(path)

    shifts = None
    if apply_transform:
        shifts = _read_stab_shifts_cached(config, pos_name, tiff_root).shifts
        if shifts is None:
            shifts = _stab_shifts_from_config(
                config, pos_name, tiff_root, only_frame=shown
            )
    image = _load_channel_frame(
        path,
        channel,
        restore_contrast=apply_transform
        and restore_export_contrast(config, tiff_root, pos_name, channel),
        roi=_crop_roi_from_config(config, pos_name) if apply_transform else None,
        shifts=shifts,
        rotation=_rotation_from_config(config, pos_name) if apply_transform else 0.0,
        first_frame_number=first_frame_number,
    )
    if image is None:
        raise ValueError(f"{pos_name}/{channel}: {path.name} could not be read.")

    # The directory that is tracked when the channel has two.
    mask_dir, evidence = _mask_job_dirs(output_root, pos_name, channel, config, pair)[
        -1
    ]
    saved_path = mask_dir / f"{path.stem}_cp_masks.tif"
    saved = _load_image(saved_path) if saved_path.is_file() else None
    if saved is not None and saved.shape != image.shape[:2]:
        saved = None
        notes.append("The saved mask has another frame size, so it is not shown.")
    if saved is not None:
        # A run evaluates a whole channel at once, and one frame can move them all.
        why = _recorded_off_settings(mask_dir).get(path.name)
        if why:
            notes.append(
                f"The run that saved the mask could not use its settings: {why}."
            )
    span = (_frame_number_from_name(files[0]), _frame_number_from_name(files[-1]))
    return SegmentationFrame(
        shown, path, image, saved_path, saved, evidence, tuple(notes), span
    )


def preview_frame(
    config: Mapping[str, Any],
    pos_name: str,
    channel: str,
    *,
    use_gpu: bool,
    frame_number: int | None = None,
    load_model: Callable[..., Any] | None = None,
) -> SegmentationPreview:
    """Segment one frame of one channel exactly as a run would, and save nothing.

    Every step is the stage's own: its scope, its refusals, the frame as it reads it
    (`read_segmentation_frame`), its Omnipose call and its cleaning.

    Where Omnipose's masks of a channel are only evidence for the cell colours, those
    are what is previewed; the masks derived from Phase are not.

    Raises `ValueError`, with the reason, when a run would not segment this channel
    with Omnipose at this position.

    Args:
        config: The experiment config, with the segmentation settings to try.
        pos_name: The position, one of the selected ones.
        channel: The channel, one of the selected ones.
        use_gpu: Whether Omnipose runs on the GPU.
        frame_number: The frame; one with no image becomes the nearest, with a note.
            `None` takes the middle one.
        load_model: Loads the network in place of `_load_omnipose_model`, for a caller
            that keeps it between previews.
    """
    frame = read_segmentation_frame(config, pos_name, channel, frame_number)
    off_settings: dict[int, str] = {}
    masks, _flows = _segment_channel(
        [frame.image.copy()],
        channel,
        use_gpu=use_gpu,
        off_settings=off_settings,
        model_name=_omnipose_model(config, channel),
        load_model=load_model,
        **_omnipose_eval_settings(config, channel),
    )
    found = _saved_labels(masks[0]).copy()
    masks, field_dropped = _finish_masks(masks, evidence=frame.evidence)
    at_edge = np.zeros_like(found)
    if not frame.evidence:
        at_edge = np.where(_clean_boundary(found.copy()) == 0, found, 0)

    notes = list(frame.notes)
    if not _omnipose_applies_to(config, channel):
        notes.append(
            f"The Omnipose settings apply to {', '.join(_omnipose_channels(config))} "
            f"only, so {channel} ran at the defaults."
        )
    if frame.evidence:
        notes.append(
            f"These masks only help to colour the cells: the tracked {channel} masks "
            "are derived from Phase."
        )
    if off_settings:
        notes.append(f"Omnipose could not run as set and used {off_settings[0]}.")
    if field_dropped:
        notes.append("A label covering the whole field was dropped.")
    return SegmentationPreview(
        frame.number,
        frame.image,
        _saved_labels(masks[0]),
        at_edge.astype(np.uint16),
        0 if frame.evidence else BOUNDARY_THICKNESS_PX,
        frame.saved,
        tuple(notes),
    )


def preview_resume(config: Mapping[str, Any], *, test: bool = False) -> ResumePreview:
    """How many (position, channel) jobs a re-run would skip, and how many it would
    redo.

    ``friendchip plan`` reads it. It decides with the functions that
    ``run()`` uses, so the count cannot disagree with the run: ``_resolve_scope``,
    ``_resolve_source_mode``, ``_resolve_channel_source``, ``_segmentation_job_params``
    and ``job_is_complete`` with ``owns_dir=False``.

    A derived GFP channel follows ``_derivation_resume_decision``. It is redone whenever
    its Phase or mCherry is segmented again first. It is ``unknown`` only where
    ``run()`` could not derive it either.

    A channel that the sheet says holds no strain counts as a skip.

    This reads the status of every source TIFF, which is slow on a network share. Do not
    call it per job.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the same
            keys `run()` reads.
        test: Preview the test-mode run (the highest-numbered position, one frame per
            channel, under `Segmentation_masks/Verifications/`) instead of the full one.
    """
    tiff_root, force_skip_transform, denoised_root, mode_error = _resolve_source_mode(
        config
    )
    if mode_error is not None or tiff_root is None:
        return ResumePreview("segmentation", note=mode_error or "no TIFF source")

    output_root, selected_channels, pos_names = _resolve_scope(config, test=test)
    derive_gfp, _ = _resolve_seg_config(config)
    declared = sheet_channel_declaration(config)
    dark_strains = strains_without_channel(config)

    skip = redo = unknown = 0
    reasons: list[str] = []
    for pos in pos_names:
        pos_dir = tiff_root / source_position(config, pos)
        if not pos_dir.is_dir():
            unknown += 1
            continue
        channel_dirs = _position_channel_dirs(pos_dir, selected_channels)
        pair = _position_pair(  # as run() resolves it ([INV-11])
            _derivation_pair(config, (d.name for d in channel_dirs)), declared, pos
        )
        # Resolved for EVERY channel first, as run() records them (an absent channel
        # included): the derivation is keyed on all of them.
        resolved: dict[str, tuple[bool, list[Path], int]] = {}
        src_dirs: dict[str, Path] = {}
        for channel_dir in channel_dirs:
            src, apply_transform, files, first_fn = _resolve_channel_source(
                config,
                pos,
                channel_dir,
                force_skip_transform=force_skip_transform,
                denoised_root=denoised_root,
                test=test,
            )
            resolved[channel_dir.name] = (apply_transform, files, first_fn)
            src_dirs[channel_dir.name] = src
        # The run refuses it before its resume check: never a skip.
        refusal = _position_source_refusal(
            config,
            pos,
            (
                (src_dirs[ch], apply, files)
                for ch, (apply, files, _fn) in resolved.items()
            ),
            tiff_root=tiff_root,
            denoised_root=denoised_root,
            dark_strains=dark_strains,
        )
        if refusal is not None:
            # A redo per channel run would segment, as any refused job is; one the
            # sheet declares holds no strain here is a skip, as it is at a position
            # run does not refuse: it never segments it.
            absent = sum(
                _channel_has_no_strain(declared, pos, d.name) for d in channel_dirs
            )
            skip += absent
            redo += len(channel_dirs) - absent
            if len(reasons) < _PREVIEW_REASON_SAMPLE:
                # The door names the position; the line names it once.
                reasons.append(
                    f"{pos}: refused: {without_position_prefix(refusal, pos)}"
                )
            continue
        derived: list[str] = []
        redone: set[str] = set()
        for channel_dir in channel_dirs:
            channel = channel_dir.name
            if derive_gfp and channel == pair.target:
                if not resolved[channel][1]:
                    # run() skips a target with no frames before it is queued for
                    # the derivation ("no TIFF files found"): nothing derived, no
                    # record, so never a redo.
                    unknown += 1
                    continue
                derived.append(channel)
                # Segmented too, as evidence, where run() does; its record
                # is checked below like any channel's.
                if not _gfp_evidence_here(config, declared, pos, pair):
                    continue
            # Mirrors `_process_position`: a positively declared-absent channel is
            # never segmented, so a re-run does no model work for it.
            if _channel_has_no_strain(declared, pos, channel):
                skip += 1
                continue
            apply_transform, files, _first = resolved[channel]
            if not files:
                unknown += 1
                continue
            # The record(s) run() will read: for a directory segmented before the
            # derived mode, the old one `run()` renames; for the
            # evidence twin, both directories. Read-only.
            # (The same directory list and params as `_segmentation_resume_decision`,
            # which run() asks; spelled out so this stays a visible door.)
            decision = ResumeDecision(True, "no directory")
            for job_dir, job_is_evidence in _mask_job_dirs(
                output_root, pos, channel, config, pair
            ):
                decision = job_is_complete(
                    job_dir,
                    inputs=files,
                    params=_segmentation_job_params(
                        config,
                        pos,
                        channel,
                        apply_transform=apply_transform,
                        evidence=job_is_evidence,
                    ),
                    check_inputs=True,
                    owns_dir=False,
                    force=force_recompute(config),
                )
                if not decision.complete:
                    break
            if decision.complete:
                skip += 1
                continue
            redo += 1
            redone.add(channel)
            if len(reasons) < _PREVIEW_REASON_SAMPLE:
                reasons.append(f"{pos}/{channel}: {decision.reason}")

        # The derived channel: the decision run() makes, through the same call
        # builder and record key — no longer `unknown`.
        phase_ch = next((c for c in selected_channels if is_phase_channel(c)), None)
        mcherry_ch = pair.source
        mch_absent = bool(mcherry_ch) and _channel_has_no_strain(
            declared, pos, mcherry_ch or ""
        )
        phase_files = resolved.get(phase_ch or "", (True, [], 1))[1]
        mcherry_files = resolved.get(mcherry_ch or "", (True, [], 1))[1]
        for gfp_ch in derived:
            if (
                not phase_files
                or not phase_ch
                or not mcherry_ch
                or (not mcherry_files and not mch_absent)
            ):
                unknown += 1  # run() cannot derive here either
                continue
            if redone & {phase_ch, mcherry_ch, gfp_ch}:
                # Its masks (or its GFP evidence) are re-segmented first, so their
                # fingerprint will move.
                redo += 1
                if len(reasons) < _PREVIEW_REASON_SAMPLE:
                    reasons.append(
                        f"{pos}/{gfp_ch}: its Phase/mCherry masks or GFP evidence "
                        "are re-segmented first"
                    )
                continue
            # A hand-edited angle that is no angle never reaches this: every source
            # the derivation turns has frames, and the position check above asked
            # the angle of those.
            call = _derivation_call(
                config,
                pos,
                phase_ch=phase_ch,
                mcherry_ch=mcherry_ch,
                gfp_ch=gfp_ch,
                gfp_pending=derived,
                phase_files=phase_files,
                mcherry_files=mcherry_files,
                gfp_files=resolved.get(gfp_ch, (True, [], 1))[1],
                channel_transform={ch: (t, fn) for ch, (t, _f, fn) in resolved.items()},
                force_skip_transform=force_skip_transform,
                mch_absent=mch_absent,
                tiff_root=tiff_root,
            )
            decision = _derivation_resume_decision(
                output_root, pos, call, force=force_recompute(config)
            )
            if decision.complete:
                skip += 1
                continue
            redo += 1
            if len(reasons) < _PREVIEW_REASON_SAMPLE:
                reasons.append(f"{pos}/{gfp_ch}: {decision.reason}")

    return ResumePreview(
        "segmentation", skip=skip, redo=redo, unknown=unknown, reasons=tuple(reasons)
    )


def _has_mask_files(d: Path, *, recursive: bool = True) -> bool:
    """Whether *d* holds an Omnipose mask, ``._`` forks not counted: a fork beside
    no real mask made a failed channel look segmented."""
    paths = d.rglob(_MASK_GLOB) if recursive else d.glob(_MASK_GLOB)
    return any(is_real_data_file(p) for p in paths)


_MASK_GLOB = "*_cp_masks.tif"


def _unrecorded_masks(out_dir: Path) -> str | None:
    """Omnipose masks with no ``_job.json`` beside them: an attempt that did not finish.

    ``run()`` deletes a channel's record BEFORE segmenting and writes it last, and
    writes none over an unreadable source frame, so masks without
    a record are an earlier attempt's — Omnipose raised, the save failed, or a frame
    could not be read. ``manifest_contradicts_disk`` treats an absent record as no
    contradiction, which let those masks verify the failed run.
    Safe as a rule because every Omnipose mask directory on the share carries a
    record (scanned 2026-10-17; the derived directories keep their own fallback).
    """
    if job_manifest_path(out_dir).is_file() or not out_dir.is_dir():
        return None
    if not _has_mask_files(out_dir):
        return None
    return (
        "masks with no resume record — the last attempt did not finish (Omnipose "
        "failed, a save failed or a source frame was unreadable); re-run segmentation"
    )


def _verify_derived_channel(
    channel_out: Path,
    targets: Mapping[tuple[str, int], str],
    label: str,
) -> tuple[int, list[str], list[str], list[str], list[str]]:
    """Check a DERIVED channel against the record the derivation wrote beside it.

    Returns ``(expected, missing, empty, stale, partial)``.

    The old check was "does any ``*_cp_masks.tif`` exist anywhere under the derived
    channel", which gets strictly more permissive with time: it passed on a
    two-frame derivation where only the first frame wrote, against a second frame an
    earlier identity rule had left there, and it passed after deleting every derived
    mask but one. What is checked now is the exact frame set
    ``_derived_frame_targets`` gives BOTH sides, the record's own accounting of the
    frames it could not derive, and file size — a zero-byte mask is not a mask.

    An ABSENT record falls back to the old presence test, deliberately: every
    position derived before this stage recorded one has none, and failing all of
    them would be a reporting regression, not a finding ([INV-21]).
    """
    expected = 0
    missing: list[str] = []
    empty: list[str] = []
    stale: list[str] = []
    partial: list[str] = []
    if not targets:
        # The caller could not enumerate the scope — Phase is outside
        # `channels.selected`, say. Falling silent there would make the check weaker
        # than the presence test it replaces, so keep that one.
        if not (channel_out.is_dir() and _has_mask_files(channel_out)):
            missing.append(f"{channel_out} ({label} masks)")
        return 1, missing, empty, stale, partial
    by_split: dict[str, list[str]] = {}
    for (split, _fn), stem in targets.items():
        by_split.setdefault(split, []).append(stem)
    for split, stems in sorted(by_split.items()):
        out_dir = channel_out / split if split else channel_out
        rec_path = job_manifest_path(out_dir, DERIVED_MANIFEST_NAME)
        if not rec_path.is_file():
            expected += 1
            if not (out_dir.is_dir() and _has_mask_files(out_dir, recursive=False)):
                missing.append(f"{out_dir} ({label} masks)")
            continue
        expected += len(stems)
        # owns_dir=False: `accessory_masks` drops a `_binary.tif`/`_shadow.tif`
        # beside every mask here, and Omnipose's own `_job.json` may sit in the
        # same directory on a legacy tree.
        contradiction = manifest_contradicts_disk(
            out_dir, owns_dir=False, name=DERIVED_MANIFEST_NAME
        )
        if contradiction:
            stale.append(f"{out_dir}: {contradiction}")
        try:
            rec = json.loads(rec_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            stale.append(f"{rec_path}: unreadable record ({exc})")
            continue
        recorded = {n for n in (rec.get("outputs") or []) if isinstance(n, str)}
        n_skipped = rec.get("n_skipped")
        n_skipped = int(n_skipped) if isinstance(n_skipped, int) else 0
        n_masks = sum(
            1
            for n in recorded
            if n.endswith("_cp_masks.tif")  # listing-exempt: the record's names
        )
        if n_masks + n_skipped < len(stems):
            missing.append(
                f"{out_dir}: the derivation covered {n_masks + n_skipped} of "
                f"{len(stems)} frame(s) in scope"
            )
        for stem in sorted(stems):
            name = f"{stem}_cp_masks.tif"
            path = out_dir / name
            if name not in recorded:
                continue  # accounted for by n_skipped, or by the shortfall above
            if not path.is_file():
                missing.append(str(path))
            elif path.stat().st_size == 0:
                empty.append(str(path))
        # A mask the CURRENT record does not claim is an earlier derivation's, still
        # sitting where tracking will read it as this one's.
        # A `._` fork is not an earlier derivation's mask.
        on_disk = {
            p.name for p in out_dir.glob("*_cp_masks.tif") if is_real_data_file(p)
        }
        for name in sorted(on_disk - recorded):
            stale.append(f"{out_dir / name}: not written by the recorded derivation")
        if n_skipped:
            partial.append(
                f"{out_dir}: {n_skipped} frame(s) in scope could not be derived"
            )
    return expected, missing, empty, stale, partial


def verify_segmentation_outputs(
    config: Mapping[str, Any], *, test: bool = False
) -> dict[str, Any]:
    """Check that the expected mask files exist, are not empty, and are this run's.

    The expected files come from the current source frames. Masks of an earlier run
    would pass that check, so each channel's `_job.json` ([INV-21]) is checked too, the
    stage parameters included.

    The source comes from the functions `run()` uses, `_resolve_source_mode` and
    `_resolve_channel_source`. The check therefore also holds for a legacy
    `Tiff_crop_stab` tree and under `use_denoised`.

    A requested position with no source directory is named. An empty expected scope is a
    failure, because nothing was checked.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the same
            keys `run()` reads.
        test: Check what a `test=True` run writes (under
            `Segmentation_masks/Verifications/`) instead of the full run's outputs. The
            scope is `run()`'s own ([INV-11]).
    """
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}

    tiff_root, force_skip_transform, denoised_root, mode_error = _resolve_source_mode(
        config
    )
    if mode_error is not None or tiff_root is None:
        return {"ok": False, "error": mode_error or "no TIFF source"}
    output_root, selected_channels, check_positions = _resolve_scope(config, test=test)
    derive_gfp, _ = _resolve_seg_config(config)
    declared = sheet_channel_declaration(config)
    dark_strains = strains_without_channel(config)

    # With no output tree nothing is checked beyond what run() refuses, which is
    # still named: a run that refused every position wrote no tree.
    output_missing = not output_root.is_dir()

    # [INV-11] Position scope + output root come from the same _resolve_scope
    # run() uses. Per-frame limits (test → first frame, else frame_range) mirror
    # _process_position, both keyed on the same test flag.
    expected = 0
    missing: list[str] = []
    empty: list[str] = []
    stale_jobs: list[str] = []
    partial_derivations: list[str] = []
    positions_without_data: list[str] = []
    unreadable_sources: list[str] = []
    refused: list[str] = []

    for pos_name in check_positions:
        pos_dir = tiff_root / source_position(config, pos_name)
        if not pos_dir.is_dir():
            # run() fails this position outright ("TIFF directory not found"), so a
            # verifier that skips it silently disagrees with the run it checks.
            positions_without_data.append(
                f"{pos_name} (no {tiff_root.name}/{pos_name})"
            )
            continue
        # run()'s own range, named in a no-frames reason ([INV-11]).
        frame_range = (
            None if test else _resolve_frame_range_for_position(config, pos_name)
        )
        expected_before_pos = expected
        channel_dirs = _position_channel_dirs(pos_dir, selected_channels)
        # One resolve per channel, through run()'s own door: which directory this
        # channel is actually read from (raw, denoised or the legacy tree), the file
        # list after the frame-range/test reduction, and whether the crop/stab is
        # applied — the last of which is an input to the resume fingerprint.
        sources: dict[str, list[Path]] = {}
        transforms: dict[str, bool] = {}
        src_dirs: dict[str, Path] = {}
        for d in channel_dirs:
            src_dirs[d.name], ch_transform, ch_files, _first = _resolve_channel_source(
                config,
                pos_name,
                d,
                force_skip_transform=force_skip_transform,
                denoised_root=denoised_root,
                test=test,
            )
            sources[d.name] = ch_files
            transforms[d.name] = ch_transform
        # A position run() refuses before segmenting it ([INV-06] at use): whatever an
        # earlier run left in its mask directories is not this run's (as
        # lineage's verify names them).
        refusal = _position_source_refusal(
            config,
            pos_name,
            (
                (src_dirs[name], transforms[name], files)
                for name, files in sources.items()
            ),
            tiff_root=tiff_root,
            denoised_root=denoised_root,
            dark_strains=dark_strains,
        )
        if refusal is not None:
            refused.append(refusal)
            continue
        if output_missing:
            continue
        phase_ch_name = next(
            (d.name for d in channel_dirs if is_phase_channel(d.name)), None
        )
        # Resolved over the configured channel list, as run() does: the source may
        # have no TIFF directory AT ALL — bio2tiff does not export one the sheet
        # declares empty — and naming it from the configuration is what
        # lets `mch_absent` be read from the DECLARATION rather than from what
        # happens to be on disk. Keyed on the family.
        pair = _position_pair(
            _derivation_pair(config, (d.name for d in channel_dirs)), declared, pos_name
        )
        mch_ch_name = pair.source
        omni_name = (
            _omnipose_dir_name(mch_ch_name, config, pair) if mch_ch_name else None
        )
        # [INV-11] verify mirrors run: run() skips a channel the sheet says holds no
        # strain here and deletes its masks, so the verifier must not expect them.
        mch_absent = bool(mch_ch_name) and _channel_has_no_strain(
            declared, pos_name, mch_ch_name or ""
        )
        # A source the derivation needed and did not get fails the position in
        # run(): the same question, so the same answer.
        phase_selected = next(
            (c for c in selected_channels if is_phase_channel(c)), None
        )
        no_frames = {
            name: _why_no_frames(src_dirs[name], frame_range)
            for name, files in sources.items()
            if not files
        }
        for name in selected_channels:
            if name not in sources and (
                name == phase_selected
                or _channel_declares_a_strain(declared, pos_name, name)
            ):
                no_frames[name] = _why_no_frames(pos_dir / name, frame_range)
        for name in (phase_selected, mch_ch_name):
            # Every frame unreadable, which run() finds by loading them. Asked only
            # where there is no mask, and one readable frame settles it.
            if (
                name
                and sources.get(name)
                and not any(
                    _has_mask_files(output_root / pos_name / d)
                    for d in {name, _omnipose_dir_name(name, config, pair)}
                )
                and all(_load_image(f) is None for f in sources[name])
            ):
                no_frames[name] = f"no frame of {src_dirs[name]} could be read"
        for gap in _derivation_gaps(
            config,
            declared,
            pos_name,
            pair,
            phase_channel=phase_selected,
            files=sources,
            no_frames=no_frames,
        ):
            expected += 1
            missing.append(f"{pos_name}: {gap}")
        for ch_dir in channel_dirs:
            if _channel_has_no_strain(declared, pos_name, ch_dir.name):
                continue
            if derive_gfp and ch_dir.name == pair.target:
                if not sources.get(ch_dir.name):
                    # run() skips a target with no frames ("no TIFF files found")
                    # before it segments or derives anything.
                    continue
                # GFP masks are *derived* from the Phase∩mCherry mask intersection
                # and named after the Phase stems — not 1:1 with GFP source
                # frames. Model the derivation precondition instead of enumerating
                # per-frame: when Phase/mCherry weren't both segmented the run
                # can't produce GFP (not a failure here, so don't expect it);
                # when they were, require the derived GFP masks to be present.
                # ([INV-11] — mirrors _process_position's GFP-derivation guard.)
                if _gfp_evidence_here(config, declared, pos_name, pair):
                    # The target's Omnipose masks, the GFP evidence: checked
                    # like the red evidence, against run()'s own params and sources.
                    gfp_omni = (
                        output_root
                        / pos_name
                        / _omnipose_dir_name(ch_dir.name, config, pair)
                    )
                    if gfp_omni.is_dir():
                        stale = manifest_contradicts_disk(
                            gfp_omni,
                            inputs=sources.get(ch_dir.name, []),
                            params=_segmentation_job_params(
                                config,
                                pos_name,
                                ch_dir.name,
                                apply_transform=transforms.get(ch_dir.name, True),
                                evidence=True,
                            ),
                            check_inputs=True,
                            owns_dir=False,
                        ) or _unrecorded_masks(gfp_omni)
                        if stale:
                            stale_jobs.append(f"{pos_name}/{gfp_omni.name}: {stale}")
                    else:
                        expected += 1
                        missing.append(
                            f"{gfp_omni} (the GFP evidence the validated rule reads; "
                            "masks written by an older version have none, re-run "
                            "segmentation)"
                        )
                if not _gfp_precondition_met(
                    output_root,
                    pos_name,
                    channel_dirs,
                    omni_name,
                    mcherry_absent=mch_absent,
                    mcherry_channel=mch_ch_name,
                ):
                    continue
                n_exp, n_miss, n_empty, n_stale, n_partial = _verify_derived_channel(
                    output_root / pos_name / ch_dir.name,
                    _derived_frame_targets(
                        sources.get(phase_ch_name or "", []),
                        sources.get(mch_ch_name or "", []),
                        phase_channel=phase_ch_name or "",
                        mcherry_channel=mch_ch_name or "",
                        target_channel=ch_dir.name,
                        mcherry_absent=mch_absent,
                        carry_frames=_carry_frames(
                            config, pos_name, mch_ch_name or "", mch_absent
                        ),
                    ),
                    "derived GFP",
                )
                expected += n_exp
                missing += n_miss
                empty += n_empty
                stale_jobs += n_stale
                partial_derivations += n_partial
                continue
            twin = _evidence_twin(ch_dir.name, config, pair)
            if (
                omni_name
                and omni_name != ch_dir.name
                and ch_dir.name == mch_ch_name
                and not twin
            ):
                # mCherry is DERIVED too: Omnipose's masks live in <channel>_omnipose
                # (their manifest is checked below) and the channel directory must
                # hold the derived masks, one per Phase frame, like GFP.
                omni_dir = output_root / pos_name / omni_name
                mch_out = output_root / pos_name / ch_dir.name
                if not _gfp_precondition_met(
                    output_root,
                    pos_name,
                    channel_dirs,
                    omni_name,
                    mcherry_channel=mch_ch_name,
                ):
                    continue
                if omni_dir.is_dir():
                    stale = manifest_contradicts_disk(
                        omni_dir,
                        inputs=sources.get(mch_ch_name or "", []),
                        params=_segmentation_job_params(
                            config,
                            pos_name,
                            mch_ch_name or ch_dir.name,
                            apply_transform=transforms.get(
                                mch_ch_name or ch_dir.name, True
                            ),
                            evidence=True,
                        ),
                        check_inputs=True,
                        owns_dir=False,
                    ) or _unrecorded_masks(omni_dir)
                    if stale:
                        stale_jobs.append(f"{pos_name}/{omni_name}: {stale}")
                    if (
                        pair.target
                        and not sources.get(pair.target)
                        and (
                            pair.target in sources
                            or _channel_declares_a_strain(
                                declared, pos_name, pair.target
                            )
                        )
                    ):
                        # run() skips a target with no frames, and both strains'
                        # masks come from that one derivation: red has only its
                        # evidence here, checked above. run() names
                        # the target, with no folder only where the sheet declares
                        # it; unnamed, the red masks stay expected,
                        # the one sign of the loss.
                        continue
                    n_exp, n_miss, n_empty, n_stale, n_partial = (
                        _verify_derived_channel(
                            mch_out,
                            _derived_frame_targets(
                                sources.get(phase_ch_name or "", []),
                                sources.get(mch_ch_name or "", []),
                                phase_channel=phase_ch_name or "",
                                mcherry_channel=mch_ch_name or "",
                                target_channel=ch_dir.name,
                                carry_frames=_carry_frames(
                                    config, pos_name, mch_ch_name or "", False
                                ),
                            ),
                            "derived mCherry",
                        )
                    )
                    expected += n_exp
                    missing += n_miss
                    empty += n_empty
                    stale_jobs += n_stale
                    partial_derivations += n_partial
                else:
                    expected += 1
                    # Segmented before the derived mode: the channel directory still
                    # holds Omnipose masks, so the derived ones do not exist yet.
                    stale = manifest_contradicts_disk(mch_out, owns_dir=False)
                    if stale:
                        stale_jobs.append(f"{pos_name}/{ch_dir.name}: {stale}")
                    missing.append(
                        f"{mch_out} (derived mCherry masks; {ch_dir.name}/ still holds Omnipose masks)"
                    )
                continue

            if twin:
                # Omnipose's red masks are tracked from <channel>/ (checked
                # below like any directly segmented channel) AND kept uncleaned in
                # <channel>_omnipose/ as the derivation's evidence.
                omni_dir = output_root / pos_name / (omni_name or "")
                if omni_dir.is_dir():
                    stale = manifest_contradicts_disk(
                        omni_dir,
                        inputs=sources.get(ch_dir.name, []),
                        params=_segmentation_job_params(
                            config,
                            pos_name,
                            ch_dir.name,
                            apply_transform=transforms.get(ch_dir.name, True),
                            evidence=True,
                        ),
                        check_inputs=True,
                        owns_dir=False,
                    ) or _unrecorded_masks(omni_dir)
                    if stale:
                        stale_jobs.append(f"{pos_name}/{omni_dir.name}: {stale}")
                else:
                    expected += 1
                    missing.append(
                        f"{omni_dir} (the derivation's uncleaned evidence; masks written by "
                        f"an older version have none, re-run segmentation)"
                    )

            # owns_dir=False for the same reason run() uses it: `accessory_masks`
            # adds a binary/shadow pair beside each mask in this directory.
            # `params`/`inputs` are run()'s own, resolved through the same doors, so
            # a mask set that no longer matches the settings or the sources it was
            # made from is a contradiction here as it is a redo there.
            files = sources.get(ch_dir.name, [])
            stale = manifest_contradicts_disk(
                output_root / pos_name / ch_dir.name,
                inputs=files,
                params=_segmentation_job_params(
                    config,
                    pos_name,
                    ch_dir.name,
                    apply_transform=transforms.get(ch_dir.name, True),
                    evidence=False,
                ),
                check_inputs=True,
                owns_dir=False,
            ) or _unrecorded_masks(output_root / pos_name / ch_dir.name)
            if stale:
                stale_jobs.append(f"{pos_name}/{ch_dir.name}: {stale}")

            for src in files:
                split = _split_from_path(src, ch_dir.name)
                out_dir = (
                    output_root / pos_name / ch_dir.name / split
                    if split
                    else output_root / pos_name / ch_dir.name
                )
                out_path = out_dir / f"{src.stem}_cp_masks.tif"
                if not out_path.exists():
                    # Mirror run: an unreadable/corrupt source frame is skipped
                    # (no mask), not a failure — but named, as run() names it.
                    # Re-read only the suspicious sources (missing output) so the
                    # check stays cheap.
                    if _load_image(src) is None:
                        unreadable_sources.append(str(src))
                        continue
                    expected += 1
                    missing.append(str(out_path))
                else:
                    expected += 1
                    if out_path.stat().st_size == 0:
                        empty.append(str(out_path))

        if expected == expected_before_pos:
            positions_without_data.append(pos_name)

    # "N file(s) OK" over an empty scope is a vacuous success:
    # on the legacy tree this returned ok with expected_files=0 against a
    # Segmentation_masks/ whose every mask had been removed.
    if output_missing:
        error = f"Output directory not found: {output_root}"
        if refused:
            error = (
                f"{len(refused)} position(s) refused at use ([INV-06]), first: "
                f"{refused[0]}; {error}"
            )
        return {"ok": False, "error": error, "refused": refused}
    scope_error = None
    if refused:
        # Said as the verdict's error, so the failure message names the refusal
        # rather than the bare "no missing file, stale record, refusal or error"
        # fallback.
        scope_error = (
            f"{len(refused)} position(s) refused at use ([INV-06]), first: {refused[0]}"
        )
    elif check_positions and expected == 0:
        scope_error = (
            f"no segmentation output expected for any of the "
            f"{len(check_positions)} requested position(s)"
        )
    return {
        "ok": not missing and not empty and not stale_jobs and scope_error is None,
        "expected_files": expected,
        "verified_files": expected - len(missing) - len(empty),
        "missing_files": missing,
        "empty_files": empty,
        "stale_jobs": stale_jobs,
        # Named, not merely absent from the count: a position that produced nothing
        # is a data loss wearing a success message (the per-item-counters rule).
        "positions_without_data": positions_without_data,
        # Advisory: run() treats an underivable frame as a benign skip, so verify
        # mirrors it ([INV-11]) — but the record now says how many, and so does this.
        "partial_derivations": partial_derivations,
        # Advisory, like the partial derivations: run() skips an unreadable source
        # frame, so it is not expected here — but it is named.
        "unreadable_sources": unreadable_sources,
        # Positions run() refuses before segmenting them, each with why ([INV-11]).
        "refused": refused,
        **({"error": scope_error} if scope_error else {}),
    }
