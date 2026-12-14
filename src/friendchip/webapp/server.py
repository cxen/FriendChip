from __future__ import annotations

import contextlib
import functools
import json
import logging
import queue
import secrets
import threading
from collections.abc import Generator, Mapping
from copy import deepcopy
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

from flask import (
    Flask,
    jsonify,
    request,
)
from flask.typing import ResponseReturnValue
from werkzeug.serving import make_server

from friendchip.config.adapters import source_dir_path, source_directory
from friendchip.config.store import (
    DEFAULT_CONFIG_FILENAME,
    PIPELINE_SCRIPT_NAME,
    apply_config_patch,
    carry_legacy_values,
    config_health,
    config_json_text,
    default_config,
    generate_pipeline_script,
    legacy_interface_threshold,
    legacy_min_peak_correlation,
    legacy_pixel_size_um,
    load_config,
    reconcile_config,
    save_config,
    unreadable_config_refusal,
    with_file_spellings,
)
from friendchip.io.discovery import is_real_data_file
from friendchip.io.names import position_name
from friendchip.runners._helpers import (
    CHAMBER_NUMBER_BASE,
    _as_exported,
    _find_sample_image_in_tiff_root,
    _frame_number_from_name,
    _parse_position_index,
    _position_frame_shape,  # noqa: F401 - re-exported: the crop blueprint calls srv._position_frame_shape
    _rotation_from_config,
    active_snapshot,
    chambered_images,
    display_position,
    enable_headless_progress,
    name_list,
    restore_export_contrast,
    rotate_frame,
    source_position,
)
from friendchip.runners._helpers import (
    _tiff_root as _resolve_tiff_root,
)
from friendchip.stages.base import config_patch_to_save
from friendchip.stages.registry import STAGES, run_stage, validate_stage
from friendchip.stages.reports import existing_stage_report_path
from friendchip.ui.console import (
    close_file_log,
    log_error,
    log_info,
    log_success,
    log_warning,
    open_file_log,
    print_info,
    print_success,
    print_warning,
)
from friendchip.webapp._ssh import is_ssh_session, ssh_server_host
from friendchip.webapp.busy import webapp_busy
from friendchip.webapp.settings_patches import (
    _acquisition_patch,
    _selected_position_names,
)

logger = logging.getLogger("friendchip.webapp")

_STATIC_DIR = Path(__file__).parent / "static"
_TEMPLATES_DIR = Path(__file__).parent / "templates"
_MAX_SSE_CLIENTS = 20


def _safe_load_config(path: Path | None, source_dir: Path | None = None) -> dict[str, Any]:
    """The stored config with every current default back-filled underneath it.

    `carry_legacy_values` runs FIRST, because this back-fill is itself a
    provenance-destroying write: startup persists its result, so by the time
    anyone migrates, each successor key already holds a default and the migration
    can no longer tell that from a value the user set under the old name. The conversion only fills an ABSENT successor and deletes
    nothing, so the old key survives, `config_health` still reports it, and the
    staleness banner still offers the real migration.
    """
    if path is not None and path.exists():
        data = load_config(path)
        if data:
            converted = deepcopy(dict(data))
            carry_legacy_values(converted)
            # The uncalibrated interface 0.1 is not a choice to preserve for the
            # migration banner: it means the per-distance default, which is what
            # every run already resolves it to. Shown as such, so the
            # control states the cuts a run will use.
            per_distance = legacy_interface_threshold(converted)
            if per_distance is not None:
                converted["growth_radius_analysis"]["interface_threshold"] = per_distance
            # Likewise the back-filled 0.0 a pre-schema-11 config holds means the
            # noise floor every run now applies.
            floor = legacy_min_peak_correlation(converted)
            if floor is not None:
                converted["growth_radius_analysis"]["min_peak_correlation"] = floor
            # And the one µm/px a per-channel map stood for: the
            # control shows a single value.
            pixel = legacy_pixel_size_um(converted)
            if pixel is not None:
                converted["growth_analysis"]["pixel_size_um"] = pixel
            return apply_config_patch(default_config(source_dir), converted)
    return default_config(source_dir)


def _utc_timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")




# Re-export the canonical adapter under the long-standing local name (D-04).
_source_dir_from_config = source_dir_path


def _experiment_config_path(source_dir: Path) -> Path:
    return source_dir.expanduser().resolve() / DEFAULT_CONFIG_FILENAME


def _directory_listing(raw_path: str | None = None, *, restrict_to_home: bool = False) -> dict[str, Any]:
    path = Path(raw_path).expanduser().resolve() if raw_path else Path.home().resolve()
    # When the server is bound to 0.0.0.0 (SSH sessions), restrict browsing to
    # the user's home directory to avoid unintended system-path disclosure.
    if raw_path and restrict_to_home:
        home = Path.home().resolve()
        try:
            path.relative_to(home)
        except ValueError:
            return {
                "path": str(path),
                "parent": str(path.parent),
                "directories": [],
                "error": "Path browsing is restricted to the home directory in SSH sessions.",
            }
    if not path.exists() or not path.is_dir():
        return {
            "path": str(path),
            "parent": str(path.parent),
            "directories": [],
            "error": f"Directory does not exist: {path}",
        }
    directories: list[dict[str, str]] = []
    try:
        entries = sorted(
            (entry for entry in path.iterdir() if entry.is_dir()),
            key=lambda entry: entry.name.lower(),
        )
    except OSError as exc:
        return {
            "path": str(path),
            "parent": str(path.parent),
            "directories": [],
            "error": str(exc),
        }
    for entry in entries:
        if entry.name.startswith("."):
            continue
        directories.append({"name": entry.name, "path": str(entry)})
    return {
        "path": str(path),
        "parent": str(path.parent),
        "directories": directories,
        "error": "",
    }


def _config_file_stamp(path: Path) -> str | None:
    """The `last_updated` recorded in the config file, or None if unreadable.

    `save_config` stamps this on every write ([INV-01]), so it identifies a
    particular version of the file without needing mtime — which a network share
    reports at its own granularity.
    """
    try:
        data = load_config(path)
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    stamp = data.get("last_updated") if isinstance(data, Mapping) else None
    return str(stamp) if isinstance(stamp, str) else None


def _reconcile_external_config_edit(state: ServerState, path: Path) -> bool:
    """Fold an edit made to the config FILE into ``state.config``. True if one was found.

    The webapp loads the config once and auto-saves its whole in-memory copy, so a
    stale snapshot would overwrite a file edited elsewhere (hand-restored ROIs, for
    one). Merges rather than refuses — but as a THREE-WAY merge against
    ``state.config_baseline``, the config as this server last read or wrote it, so
    only keys this session actually changed win. Merging the whole in-memory copy
    over the file, which is what this did until the three-way merge,
    cannot tell an edit from a stale value: every key already present won, so an
    externally restored ROI or a threshold changed on disk was silently written
    back to its old value by the next save of an unrelated field.
    """
    if state.config_path is None:
        return False
    merged, stamp = _with_external_config_edit(state, path, state.config)
    if merged is None:
        return False
    state.config = merged
    logger.warning(
        "config at %s changed outside the webapp (%s -> %s); replayed this "
        "session's own edits on top of the on-disk version rather than "
        "overwriting it",
        path, state.config_file_stamp, stamp,
    )
    return True


def _with_external_config_edit(
    state: ServerState, path: Path, local: Mapping[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    """``local`` merged over the config FILE, or ``(None, stamp)`` if the file has not moved.

    The three-way merge of `_reconcile_external_config_edit`, on any copy: a key
    ``local`` changed since ``state.config_baseline`` keeps ``local``'s value, every
    other key takes the file's. Reads ``state``, changes nothing in it, writes
    nothing; the caller holds ``state.config_lock`` so the baseline and the
    recorded stamp belong to the config ``local`` was built from.
    """
    stamp = _config_file_stamp(path)
    if stamp is None or stamp == state.config_file_stamp:
        return None, stamp
    on_disk = _safe_load_config(path, state.source_dir)
    return reconcile_config(state.config_baseline, local, on_disk), stamp


def _save_active_config(state: ServerState) -> tuple[Path | None, str]:
    source_dir = _source_dir_from_config(state.config)
    if source_dir is None:
        return None, "Select an experiment source directory before saving."
    source_dir = source_dir.expanduser().resolve()
    if not source_dir.exists() or not source_dir.is_dir():
        return None, f"Experiment source directory does not exist: {source_dir}"
    expected_path = _experiment_config_path(source_dir)
    if state.config_path is not None and state.config_path.resolve() != expected_path:
        return (
            None,
            "Refusing to write experiment config outside the experiment directory. "
            f"Expected config path: {expected_path}",
        )
    state.source_dir = source_dir
    state.config_path = expected_path
    # Before overwriting the file, check whether it moved under us.
    _reconcile_external_config_edit(state, expected_path)
    refusal = _owed_backup_refusal(state, expected_path, state.config)
    if refusal:
        return None, refusal
    save_config(expected_path, state.config)
    state.mark_config_read(expected_path)
    return expected_path, ""


def save_config_patch(
    state: ServerState,
    patch: Mapping[str, Any] | None = None,
    *,
    base: Mapping[str, Any] | None = None,
) -> tuple[Path | None, str]:
    """Bind ``patch`` into the active config and persist it. THE one door for a write.

    Every settings endpoint used to do this itself — read ``state.config``, merge,
    publish, save — with no lock, and the server is ``threaded=True``. Two autosaves
    for DISJOINT sections could therefore both read C0, build C1 and C2, and
    whichever assigned last dropped the other's accepted edit; the client schedules
    its sections independently, so one browser is enough. The whole
    transaction now runs under ``state.config_lock``, and the patched config is
    published only once the write has succeeded — a refusal leaves memory exactly
    as it found it, which only ``/api/save`` used to do.

    ``base`` replaces ``state.config`` as the thing patched, for the handler that
    must clear a section before applying (Bio2TIFF's group state). The lock is an
    RLock, so a caller that already holds it may call this.

    Args:
        state: The webapp's server state; its ``config`` is replaced by the
            patched config only once the save succeeds.
        patch: The keys to deep-merge in (only the keys given change); None or
            empty saves the base unchanged.
        base: The config to patch in place of ``state.config``; None patches the
            active config.
    """
    with state.config_lock:
        previous = state.config
        previous_paths = (state.source_dir, state.config_path)
        start = state.config if base is None else base
        state.config = apply_config_patch(start, patch or {})
        try:
            saved_path, error = _save_active_config(state)
        except BaseException:
            # A save that RAISES (an OSError writing the file, the [INV-02] guard)
            # is a refusal too: the patch never reached the file, so it must not
            # stay in memory for the next autosave to write.
            state.config = previous
            state.source_dir, state.config_path = previous_paths
            raise
        if error:
            state.config = previous
            return None, error
        return saved_path, ""


def _unreadable_config_text(exc: ValueError) -> str:
    """What an open refused for a config file that cannot be read says."""
    return unreadable_config_refusal(
        exc, outcome="Not opened", retry="select the folder again"
    )


# What `_set_source_directory` and the save after it change in the server state.
_OPEN_FIELDS = (
    "source_dir", "config_path", "config", "config_baseline", "config_file_stamp",
    "startup_migration", "backup_owed",
)


def _held_open(state: ServerState) -> dict[str, Any]:
    """The state an open is about to change, to put back if it is refused.

    Args:
        state: The webapp's server state; read, not changed.
    """
    return {name: deepcopy(getattr(state, name)) for name in _OPEN_FIELDS}


def _restore_open(state: ServerState, held: Mapping[str, Any]) -> None:
    """Put back the state `_held_open` took, so a refused re-point moved nothing.

    Args:
        state: The webapp's server state.
        held: What `_held_open` returned before the re-point.
    """
    for name, value in held.items():
        setattr(state, name, value)


def _set_source_directory(state: ServerState, raw_path: str) -> dict[str, Any]:
    source_dir = Path(raw_path).expanduser().resolve()
    if not source_dir.exists() or not source_dir.is_dir():
        return {"error": f"Experiment source directory does not exist: {source_dir}"}

    config_path = _experiment_config_path(source_dir)
    with state.config_lock:
        # A config that cannot be read is left alone and named, never opened on
        # the defaults (which the open would write over it): the user fixes it
        # by hand.
        try:
            config = _safe_load_config(config_path, source_dir)
        except ValueError as exc:
            return {"error": _unreadable_config_text(exc)}
        config = apply_config_patch(
            config,
            {
                "paths": {"source_directory": str(source_dir)},
                "experiment": {"source_directory": str(source_dir)},
            },
        )
        key = _owed_key(config_path)
        # Picking the folder already open while its copy is owed opens nothing
        # new: it is only a write to that file, refused without the copy, so a
        # run's results held in the session are not dropped.
        reopening_owed = key in state.backup_owed and (
            state.config_path is not None and _owed_key(state.config_path) == key
        )
        # Opening a folder rewrites its config as startup does: the copy is
        # kept first, or the file is left as it is and the copy owed.
        try:
            record = _rewrite_on_open(config_path, config)
        except ValueError as exc:
            return {"error": _unreadable_config_text(exc)}
        skipped = record.get("rewrite_skipped")
        if skipped:
            state.backup_owed[key] = skipped
            if reopening_owed:
                state.startup_migration["rewrite_skipped"] = skipped
                return {"error": _owed_refusal_text(config_path, skipped)}
        else:
            state.backup_owed.pop(key, None)
        state.source_dir = source_dir
        state.config_path = config_path
        state.config = config
        # What the banner reports is the open of the folder now shown.
        state.startup_migration = record
        # This path re-reads the file itself, so the snapshot is fresh by
        # construction — record it, or the next save would report a false
        # conflict.
        state.mark_config_read(config_path)
    return {
        "sourceDirectory": str(source_dir),
        "configPath": str(config_path),
        "config": config,
        # Why the file was left as it is (its copy could not be written), else "".
        "rewriteSkipped": skipped or "",
        "error": "",
    }


def _as_positive_int(value: Any, name: str) -> tuple[int | None, str]:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None, f"{name} must be a number."
    if parsed < 1:
        return None, f"{name} must be 1 or higher."
    return parsed, ""


def _clear_bio2tiff_group_state(config: Mapping[str, Any]) -> dict[str, Any]:
    """Strip per-group position data so the incoming patch can fully replace it.

    apply_config_patch deep-merges, which causes stale group entries from a
    previous save to accumulate in mark_and_find_groups_selection /
    mark_and_find_groups_detected.  The bio2tiff selection patch always provides
    fresh authoritative values for these keys, so clearing them first is safe.
    """
    out = dict(config)
    positions = out.get("positions")
    if isinstance(positions, Mapping):
        p = dict(positions)
        p.pop("mark_and_find_groups_selection", None)
        p.pop("mark_and_find_groups_detected", None)
        out["positions"] = p
    bio2tiff = out.get("bio2tiff")
    if isinstance(bio2tiff, Mapping):
        b = dict(bio2tiff)
        b.pop("detected_position_groups", None)
        out["bio2tiff"] = b
    return out


def _bio2tiff_selection_patch(
    config: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str]:
    groups_payload = payload.get("groups")
    if isinstance(groups_payload, Mapping) and groups_payload:
        return _bio2tiff_group_selection_patch(config, groups_payload, payload)

    pos_start, error = _as_positive_int(payload.get("positionStart"), "Position start")
    if error:
        return None, error
    pos_end, error = _as_positive_int(payload.get("positionEnd"), "Position end")
    if error:
        return None, error
    frame_start, error = _as_positive_int(payload.get("frameStart"), "Frame start")
    if error:
        return None, error
    frame_end, error = _as_positive_int(payload.get("frameEnd"), "Frame end")
    if error:
        return None, error
    assert pos_start is not None
    assert pos_end is not None
    assert frame_start is not None
    assert frame_end is not None

    if pos_start > pos_end:
        return None, "Position start must be less than or equal to position end."
    if frame_start > frame_end:
        return None, "Frame start must be less than or equal to frame end."

    bio2tiff = config.get("bio2tiff")
    bio2tiff_section = bio2tiff if isinstance(bio2tiff, Mapping) else {}
    detected_scene_count = bio2tiff_section.get("detected_scene_count") or payload.get("detectedSceneCount")
    detected_frame_count = bio2tiff_section.get("detected_frame_count") or payload.get("detectedFrameCount")
    if isinstance(detected_scene_count, str) and detected_scene_count.isdigit():
        detected_scene_count = int(detected_scene_count)
    if isinstance(detected_frame_count, str) and detected_frame_count.isdigit():
        detected_frame_count = int(detected_frame_count)
    if isinstance(detected_scene_count, int) and pos_end > detected_scene_count:
        return None, f"Position end cannot exceed detected count {detected_scene_count}."
    if isinstance(detected_frame_count, int) and frame_end > detected_frame_count:
        return None, f"Frame end cannot exceed detected count {detected_frame_count}."

    raw_channels = payload.get("channels")
    if isinstance(raw_channels, list):
        channels = name_list(raw_channels)
    elif isinstance(raw_channels, str):
        channels = [part.strip() for part in raw_channels.split(",") if part.strip()]
    else:
        channels = []
    if not channels:
        channels_section = config.get("channels")
        if isinstance(channels_section, Mapping):
            selected = channels_section.get("selected")
            if isinstance(selected, list):
                channels = name_list(selected)
    if not channels:
        detected_channels = bio2tiff_section.get("detected_channels")
        if isinstance(detected_channels, list):
            channels = name_list(detected_channels)

    raw_group = payload.get("groupId")
    group_id = str(raw_group).strip() if raw_group else ""
    if not group_id:
        selected_groups = bio2tiff_section.get("selected_groups")
        if isinstance(selected_groups, list) and selected_groups:
            group_id = str(selected_groups[0])
    if not group_id:
        detected_groups = config.get("positions")
        detected = (
            detected_groups.get("mark_and_find_groups_detected")
            if isinstance(detected_groups, Mapping)
            else {}
        )
        if isinstance(detected, Mapping) and detected:
            group_id = str(next(iter(detected)))
    if not group_id:
        group_id = "Positions"

    positions = list(range(pos_start, pos_end + 1))
    detected_positions = (
        list(range(1, int(detected_scene_count) + 1))
        if isinstance(detected_scene_count, int)
        else positions
    )
    bio2tiff_data: dict[str, Any] = {
        "selected_groups": [group_id],
        "selected_position_range": [pos_start, pos_end],
        "selected_frame_range": [frame_start, frame_end],
    }
    patch: dict[str, Any] = {
        "positions": {
            "selected": [position_name(position) for position in positions],
            "mark_and_find_groups_detected": {group_id: detected_positions},
            "mark_and_find_groups_selection": {
                group_id: {
                    "position_range": [pos_start, pos_end],
                    "frame_range": [frame_start, frame_end],
                }
            },
        },
        "bio2tiff": bio2tiff_data,
    }
    if isinstance(detected_scene_count, int):
        patch["bio2tiff"]["detected_scene_count"] = detected_scene_count
    if isinstance(detected_frame_count, int):
        patch["bio2tiff"]["detected_frame_count"] = detected_frame_count
    reference_name = payload.get("referenceFile")
    if isinstance(reference_name, str) and reference_name:
        patch["bio2tiff"]["reference_file"] = reference_name
    if channels:
        patch["channels"] = {"selected": channels}
        patch["bio2tiff"]["detected_channels"] = channels
    return patch, ""


def _bio2tiff_group_selection_patch(
    config: Mapping[str, Any],
    groups_payload: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str]:
    positions_section = config.get("positions")
    detected_raw = (
        positions_section.get("mark_and_find_groups_detected")
        if isinstance(positions_section, Mapping)
        else {}
    )
    detected: dict[str, list[int]] = {}
    if isinstance(detected_raw, Mapping):
        for raw_group_id, raw_positions in detected_raw.items():
            if isinstance(raw_positions, list):
                detected[str(raw_group_id)] = [int(position) for position in raw_positions]
    bio2tiff = config.get("bio2tiff")
    bio2tiff_section = bio2tiff if isinstance(bio2tiff, Mapping) else {}
    frame_counts = {
        str(entry.get("group_id")): entry.get("frame_count")
        for entry in bio2tiff_section.get("detected_position_groups", [])
        if isinstance(entry, Mapping) and entry.get("group_id")
    }
    payload_detected_groups = payload.get("detectedPositionGroups")
    if isinstance(payload_detected_groups, list):
        for raw_entry in payload_detected_groups:
            if not isinstance(raw_entry, Mapping):
                continue
            raw_group_id = raw_entry.get("groupId") or raw_entry.get("group_id")
            group_id = str(raw_group_id).strip() if raw_group_id else ""
            raw_positions = raw_entry.get("positions")
            if not group_id or not isinstance(raw_positions, list):
                continue
            positions = [int(position) for position in raw_positions]
            if positions:
                detected[group_id] = positions
            raw_frame_count = raw_entry.get("frameCount") or raw_entry.get("frame_count")
            if raw_frame_count:
                frame_counts[group_id] = int(raw_frame_count)

    selection: dict[str, dict[str, list[int]]] = {}
    detected_out: dict[str, list[int]] = {}
    selected_positions: list[int] = []
    selected_groups: list[str] = []
    for raw_group_id, raw_meta in groups_payload.items():
        group_id = str(raw_group_id)
        if not isinstance(raw_meta, Mapping):
            return None, f"Invalid Bio2TIFF settings for {group_id}."
        pos_start, error = _as_positive_int(
            raw_meta.get("positionStart"),
            f"{group_id} position start",
        )
        if error:
            return None, error
        pos_end, error = _as_positive_int(
            raw_meta.get("positionEnd"),
            f"{group_id} position end",
        )
        if error:
            return None, error
        frame_start, error = _as_positive_int(
            raw_meta.get("frameStart"),
            f"{group_id} frame start",
        )
        if error:
            return None, error
        frame_end, error = _as_positive_int(
            raw_meta.get("frameEnd"),
            f"{group_id} frame end",
        )
        if error:
            return None, error
        assert pos_start is not None
        assert pos_end is not None
        assert frame_start is not None
        assert frame_end is not None
        if pos_start > pos_end:
            return None, f"{group_id}: position start must be <= position end."
        if frame_start > frame_end:
            return None, f"{group_id}: frame start must be <= frame end."

        detected_positions_raw = detected.get(group_id)
        if isinstance(detected_positions_raw, list) and detected_positions_raw:
            detected_positions = [int(position) for position in detected_positions_raw]
        else:
            detected_positions = list(range(pos_start, pos_end + 1))
        if pos_start < min(detected_positions) or pos_end > max(detected_positions):
            return None, f"{group_id}: selected positions exceed detected group bounds."
        frame_count = frame_counts.get(group_id)
        if isinstance(frame_count, int) and frame_end > frame_count:
            return None, f"{group_id}: frame end cannot exceed detected count {frame_count}."

        selected = [
            position
            for position in detected_positions
            if pos_start <= position <= pos_end
        ]
        if not selected:
            return None, f"{group_id}: no positions selected."
        detected_out[group_id] = detected_positions
        selection[group_id] = {
            "position_range": [pos_start, pos_end],
            "frame_range": [frame_start, frame_end],
        }
        selected_positions.extend(selected)
        selected_groups.append(group_id)

    raw_channels = payload.get("channels")
    if isinstance(raw_channels, list):
        channels = name_list(raw_channels)
    elif isinstance(raw_channels, str):
        channels = [part.strip() for part in raw_channels.split(",") if part.strip()]
    else:
        channels = []

    bio2tiff_section_out: dict[str, Any] = {"selected_groups": selected_groups}
    patch: dict[str, Any] = {
        "positions": {
            "selected": [
                position_name(position) for position in sorted(set(selected_positions))
            ],
            "mark_and_find_groups_detected": detected_out,
            "mark_and_find_groups_selection": selection,
        },
        "bio2tiff": bio2tiff_section_out,
    }
    patch["bio2tiff"]["detected_position_groups"] = [
        {
            "group_id": group_id,
            "positions": detected_out[group_id],
            "frame_count": int(frame_counts.get(group_id) or selection[group_id]["frame_range"][1]),
        }
        for group_id in selected_groups
    ]
    detected_scene_count = payload.get("detectedSceneCount")
    detected_frame_count = payload.get("detectedFrameCount")
    if isinstance(detected_scene_count, str) and detected_scene_count.isdigit():
        detected_scene_count = int(detected_scene_count)
    if isinstance(detected_frame_count, str) and detected_frame_count.isdigit():
        detected_frame_count = int(detected_frame_count)
    if isinstance(detected_scene_count, int):
        patch["bio2tiff"]["detected_scene_count"] = detected_scene_count
    if isinstance(detected_frame_count, int):
        patch["bio2tiff"]["detected_frame_count"] = detected_frame_count
    reference_name = payload.get("referenceFile")
    if isinstance(reference_name, str) and reference_name:
        patch["bio2tiff"]["reference_file"] = reference_name
    detected_scene_names = payload.get("detectedSceneNames")
    if isinstance(detected_scene_names, list):
        patch["bio2tiff"]["detected_scene_names"] = [
            str(name) for name in detected_scene_names
        ]
    if channels:
        patch["channels"] = {"selected": channels}
        patch["bio2tiff"]["detected_channels"] = channels
    return patch, ""




def _selected_channel_names(config: Mapping[str, Any]) -> list[str]:
    channels_section = config.get("channels")
    selected = (
        channels_section.get("selected")
        if isinstance(channels_section, Mapping)
        else []
    )
    if isinstance(selected, list) and selected:
        return name_list(selected)

    bio2tiff = config.get("bio2tiff")
    detected = (
        bio2tiff.get("detected_channels")
        if isinstance(bio2tiff, Mapping)
        else []
    )
    if isinstance(detected, list):
        return name_list(detected)
    return []


def _selected_position_frame_counts(
    config: Mapping[str, Any],
    selected_positions: list[str],
) -> dict[str, int]:
    ranges = _selected_position_frame_ranges(config, selected_positions)
    return {
        position: max(1, hi - lo + 1) for position, (lo, hi) in ranges.items()
    }


def _selected_position_frame_ranges(
    config: Mapping[str, Any],
    selected_positions: list[str],
) -> dict[str, tuple[int, int]]:
    """The absolute frame range each selected position is configured for.

    One resolver, because two readers need the same answer for different
    questions: the progress estimate wants the COUNT (how many TIFFs to expect)
    and readiness wants the RANGE (is the export on disk for the frames currently
    asked for). A position with no group metadata falls back to ``(1, 1)`` — the
    same "assume one frame" the count has always used, and a range that constrains
    nothing rather than one that invents an upper bound.
    """
    position_set = set(selected_positions)
    frame_ranges = {position: (1, 1) for position in selected_positions}
    positions_section = config.get("positions")
    selection = (
        positions_section.get("mark_and_find_groups_selection")
        if isinstance(positions_section, Mapping)
        else {}
    )
    detected = (
        positions_section.get("mark_and_find_groups_detected")
        if isinstance(positions_section, Mapping)
        else {}
    )
    if not isinstance(selection, Mapping):
        return frame_ranges

    for group_id, raw_meta in selection.items():
        if not isinstance(raw_meta, Mapping):
            continue
        raw_position_range = raw_meta.get("position_range")
        raw_frame_range = raw_meta.get("frame_range")
        if (
            not isinstance(raw_position_range, list)
            or len(raw_position_range) != 2
            or not isinstance(raw_frame_range, list)
            or len(raw_frame_range) != 2
        ):
            continue
        try:
            pos_start, pos_end = int(raw_position_range[0]), int(raw_position_range[1])
            frame_start, frame_end = int(raw_frame_range[0]), int(raw_frame_range[1])
        except (TypeError, ValueError):
            continue
        if pos_start > pos_end or frame_start > frame_end:
            continue

        raw_detected = detected.get(group_id) if isinstance(detected, Mapping) else []
        if isinstance(raw_detected, list) and raw_detected:
            indices = []
            for position in raw_detected:
                try:
                    index = int(position)
                except (TypeError, ValueError):
                    continue
                if pos_start <= index <= pos_end:
                    indices.append(index)
        else:
            indices = list(range(pos_start, pos_end + 1))
        for index in indices:
            name = position_name(index)
            if name in position_set:
                frame_ranges[name] = (frame_start, frame_end)
    return frame_ranges


def _tiff_root(config: Mapping[str, Any]) -> Path | None:
    """The experiment's TIFF root through the runners' door, or None with no source."""
    source_dir = _source_dir_from_config(config)
    if source_dir is None:
        return None
    return _resolve_tiff_root(config, source_dir)


def _not_acquired_counts(tiff_root: Path) -> dict[tuple[str, str], int]:
    """``{(position, channel): frames not acquired}`` from the export record: the
    frames a mixed-cadence export left out on purpose, which the TIFF
    count must not expect."""
    from friendchip.runners._helpers import not_acquired_by_dir

    return {key: len(frames) for key, frames in not_acquired_by_dir(tiff_root).items()}


def _tiff_file_count(tiff_root: Path, position_name: str, channels: list[str]) -> int:
    position_dir = tiff_root / position_name  # chamber-source-exempt: acquired names
    if not position_dir.exists() or not position_dir.is_dir():
        return 0
    if channels:
        count = 0
        for channel in channels:
            channel_dir = position_dir / channel
            if channel_dir.exists():
                count += sum(
                    1 for path in channel_dir.glob("*.tif*")
                    if is_real_data_file(path)
                )
        return count
    return sum(1 for path in position_dir.rglob("*.tif*") if is_real_data_file(path))


def _exported_channels(
    tiff_root: Path, position_name: str, channels: list[str]
) -> list[str]:
    """Which of the selected channels this position actually holds TIFFs for.

    A co-culture experiment can contain monoculture positions: on the 2026-08-04 experiment,
    Pos01-05 are the prototroph alone and carry no mCherry TIFFs, while Pos06-20
    are co-cultures. The progress estimate built a full positions × channels
    cross product, so it demanded mCherry frames that were never acquired there
    and the bar stuck at 91% — which locks the Crop, Pipeline Settings and Movies
    tabs, because `updateTabLocks` gates them on `ready`.

    Disk is the ground truth, the same rule `_helpers.position_has_channel`
    already applies for the same reason: no TIFFs for a channel at a position ⇒
    not acquired ⇒ not applicable. The caller keeps the full channel set for a
    position that has exported *nothing* yet, so a run that has not started is
    still 0% rather than trivially complete. Mid-run is safe too: the export
    loop writes every selected channel within its first frame block, so a
    position that has begun already has all of its channel directories.
    """
    position_dir = tiff_root / position_name  # chamber-source-exempt: acquired names
    present: list[str] = []
    for channel in channels:
        channel_dir = position_dir / channel
        try:
            if channel_dir.is_dir() and any(
                is_real_data_file(path) for path in channel_dir.glob("*.tif*")
            ):
                present.append(channel)
        except OSError:
            continue
    return present


def _not_exported_note(channels_not_exported: Mapping[str, list[str]]) -> str:
    """Name the positions a selected channel is absent from.

    Treating an absent channel as "not acquired" is what unsticks the bar, but a
    channel whose export genuinely failed everywhere looks identical on disk. So
    say so rather than reaching 100% in silence — "report the losses, not just
    the survivors".
    """
    if not channels_not_exported:
        return ""
    by_channel: dict[str, list[str]] = {}
    for position, missing_channels in sorted(channels_not_exported.items()):
        for channel in missing_channels:
            by_channel.setdefault(channel, []).append(position)
    parts = []
    for channel, positions in sorted(by_channel.items()):
        listed = ", ".join(positions[:6])
        if len(positions) > 6:
            listed += f", +{len(positions) - 6} more"
        parts.append(f"{channel} at {len(positions)} position(s) ({listed})")
    return " No TIFFs for " + "; ".join(parts) + " — treated as not acquired there."


def _verified_report_exists(config: Mapping[str, Any]) -> bool:
    """Did the last bio2tiff run verify its own outputs?

    Necessary and not sufficient: the report says the export that wrote it was
    complete, and says nothing about the scope selected now. The caller pairs it
    with the co-located export record, which does.
    """
    path = existing_stage_report_path(config, "bio2tiff")
    if path is None or not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return False
    return isinstance(data, Mapping) and data.get("checkpoint") == "verified"


def _export_record_frames(
    tiff_root: Path,
) -> dict[str, dict[str, tuple[int, int]]] | None:
    """``{position: {channel: (first frame, last frame)}}`` from the export record.

    A channel's frames the microscope did not acquire (``not_acquired``, a loop a
    mixed-cadence file skipped) count as covered: the export left
    them out on purpose, so a range ending on one is still the range exported.

    ``None`` when there is no readable record under this TIFF root — which is the
    answer for a changed or missing output directory, and for every tree exported
    before the runner wrote one.
    """
    try:
        from friendchip.runners.bio2tiff import read_export_record
    except ImportError:
        return None
    record = read_export_record(tiff_root)
    if not record:
        return None
    frames: dict[str, dict[str, tuple[int, int]]] = {}

    def _note(rel_dir: str, lo: int, hi: int) -> None:
        parts = [part for part in rel_dir.split("/") if part]
        if len(parts) < 2:
            return
        position, channel = parts[0], parts[1]
        have = frames.setdefault(position, {}).get(channel)
        frames[position][channel] = (
            (min(have[0], lo), max(have[1], hi)) if have else (lo, hi)
        )

    for entry in record.get("files") or []:
        if not isinstance(entry, Mapping):
            continue
        for span in [*(entry.get("frames") or []), *(entry.get("not_acquired") or [])]:
            try:
                lo, hi = int(span[0]), int(span[1])
            except (TypeError, ValueError, IndexError):
                continue
            _note(str(entry.get("dir") or ""), lo, hi)
    for rel in record.get("literal") or []:
        rel_str = str(rel)
        parts = rel_str.rsplit("/", 1)
        if len(parts) == 2:
            # A filename the runner could not fold into a numbered span: it is
            # evidence the directory was exported, with no frame claim.
            _note(parts[0], 1, 1)
    return frames or None


def _export_record_covers_selection(
    tiff_root: Path,
    selected_positions: list[str],
    channels: list[str],
    config: Mapping[str, Any],
) -> dict[str, list[str]] | None:
    """The record's own ``channelsNotExported``, or ``None`` if it does not cover.

    "Covers" means every currently selected position appears in the record with at
    least one channel, and every recorded selected channel spans the frame range
    that position is configured for now. A selected channel a position holds
    nothing for is NOT a gap — a co-culture experiment contains monoculture
    positions, the same reason `_exported_channels` exists — but it is reported,
    so the fast path cannot be quieter about a tree than the scan it replaces.
    """
    recorded = _export_record_frames(tiff_root)
    if recorded is None:
        return None
    wanted = _selected_position_frame_ranges(config, selected_positions)
    not_exported: dict[str, list[str]] = {}
    for position in selected_positions:
        have = recorded.get(position)
        if not have:
            return None
        lo, hi = wanted.get(position, (1, 1))
        present = [channel for channel in channels if channel in have]
        if channels and not present:
            return None
        for channel in present:
            span_lo, span_hi = have[channel]
            if span_lo > lo or span_hi < hi:
                return None
        absent = [channel for channel in channels if channel not in have]
        if absent:
            not_exported[position] = absent
    return not_exported


def _percent_done(done: int, total: int) -> int:
    """Whole-number progress that says 100 only when everything is there.

    Plain rounding read 100% at 239 of 240 TIFFs, beside a nav button still locked
    for the missing one.
    """
    if not total:
        return 0
    percent = int(round(done / total * 100))
    return percent if done >= total else min(percent, 99)


def _bio2tiff_progress(config: Mapping[str, Any]) -> dict[str, Any]:
    tiff_root = _tiff_root(config)
    # Export progress counts ACQUIRED positions: a chamber's export is its source
    # image's, once.
    selected_positions = list(dict.fromkeys(
        source_position(config, p) for p in _selected_position_names(config)
    ))
    if tiff_root is None:
        return {
            "ready": False,
            "percent": 0,
            "expected": 0,
            "completed": 0,
            "missing": [],
            "message": "Select an experiment source directory first.",
        }
    if not selected_positions:
        return {
            "ready": False,
            "percent": 0,
            "expected": 0,
            "completed": 0,
            "missing": [],
            "message": "Save Bio2TIFF settings before checking TIFF outputs.",
        }
    channels = _selected_channel_names(config)

    # Fast path: skip the per-file TIFF scan when the last export both VERIFIED and
    # covers the scope currently selected. Counting TIFFs on a network share for 20+
    # positions is very slow, so the scan is worth avoiding — but the report alone
    # cannot authorise it. A report carries no export scope and is explicitly not
    # work authority ([INV-21]); it stays where `source_directory` says while the
    # selection and `paths.tiff_directory` move under it, so after a verified Pos01
    # export, adding an unexported Pos02 or pointing the TIFF output at an absent
    # directory still answered 100% with `missing: []` — and `updateTabLocks` opens
    # Crop and Movies on that answer.
    #
    # What makes the scope question cheap is the export's own co-located record
    # (`_bio2tiff_export.json`), which the runner already writes beside the TIFFs and
    # `friendchip verify bio2tiff` already reads: one file naming which positions,
    # which channels and which FRAMES that export was for. It lives under the CURRENT
    # tiff root, so a changed or absent output path has no record at all.
    if _verified_report_exists(config):
        covered = _export_record_covers_selection(
            tiff_root, selected_positions, channels, config
        )
        if covered is not None:
            n = len(selected_positions)
            return {
                "ready": True,
                "percent": 100,
                "expected": n,
                "completed": n,
                "expectedPositions": n,
                "completedPositions": n,
                "missing": [],
                # Derived from the record, not asserted empty: a monoculture
                # position genuinely holds no partner channel, and the slow path
                # says so — the fast path must not be quieter about the same tree.
                "channelsNotExported": covered,
                "tiffDirectory": str(tiff_root),
                "message": (
                    "TIFF extraction complete." + _not_exported_note(covered)
                ),
            }

    frame_counts = _selected_position_frame_counts(config, selected_positions)
    try:
        from friendchip.config.adapters import image_source_directory
        from friendchip.io.discovery import list_microscopy_input_files
        # Counts the RAW files to size the expected TIFF output, so it reads the
        # image directory: under staging the working directory holds none, and a
        # count of 0 silently collapsed the expected-output estimate to one file.
        raw_dir = image_source_directory(config)
        image_dir = Path(raw_dir).expanduser() if raw_dir else None
        source_file_count = (
            len(list_microscopy_input_files(image_dir))
            if image_dir is not None and image_dir.exists()
            else 0
        )
    except OSError:
        source_file_count = 0
    source_multiplier = max(1, source_file_count)
    # Per position, not one global multiplier: a channel absent from a position
    # was never acquired there, and demanding it stuck the bar below 100% on a
    # co-culture experiment holding monoculture positions. See _exported_channels.
    expected_by_position: dict[str, int] = {}
    channels_not_exported: dict[str, list[str]] = {}
    not_acquired = _not_acquired_counts(tiff_root)
    for position in selected_positions:
        applicable = _exported_channels(tiff_root, position, channels)
        if channels and not applicable:
            # Nothing exported here yet — the position still owes every channel.
            applicable = list(channels)
        elif channels and len(applicable) < len(channels):
            channels_not_exported[position] = [
                channel for channel in channels if channel not in applicable
            ]
        channel_multiplier = max(1, len(applicable))
        # Only for the channels this position is counted for: a skipped frame of
        # a channel with nothing on disk must not stand in for a missing Phase TIFF.
        skipped = sum(
            n for (pos, ch), n in not_acquired.items()
            if pos == position and (ch in applicable if channels else True)
        )
        expected_by_position[position] = max(
            1,
            frame_counts.get(position, 1) * channel_multiplier * source_multiplier
            - skipped,
        )
    completed_by_position = {
        position: min(
            _tiff_file_count(tiff_root, position, channels),
            expected_by_position[position],
        )
        for position in selected_positions
    }
    expected_images = sum(expected_by_position.values())
    completed_images = sum(completed_by_position.values())
    missing = [
        position
        for position in selected_positions
        if completed_by_position[position] < expected_by_position[position]
    ]
    percent = _percent_done(completed_images, expected_images)
    ready = expected_images > 0 and completed_images >= expected_images
    return {
        "ready": ready,
        "percent": percent,
        "expected": expected_images,
        "completed": completed_images,
        "expectedPositions": len(selected_positions),
        "completedPositions": len(selected_positions) - len(missing),
        "missing": missing,
        "channelsNotExported": channels_not_exported,
        "tiffDirectory": str(tiff_root),
        "message": (
            ("TIFF extraction complete." + _not_exported_note(channels_not_exported))
            if ready
            else (
                f"{completed_images} of {expected_images} expected TIFF image(s) found "
                f"across {len(selected_positions)} selected position(s)."
                + _not_exported_note(channels_not_exported)
            )
        ),
    }


def _stage_is_running(status: dict[str, Any]) -> bool:
    """Return True if a run-status dict reports an in-progress run."""
    return status.get("state") == "running"


_PROGRESS_TICK_S = 1.0


@contextlib.contextmanager
def _live_job_progress(state: ServerState, stage: str) -> Generator[None, None, None]:
    """Stream the running stage's job progress to the browser as ``<stage>-progress``.

    The stage runs in a sibling thread of this same process, so its dashboard is
    readable via ``active_snapshot()`` — no IPC needed. A ticker samples it (rather
    than pushing from the runner) because intra-job counters advance continuously
    with no event to hook, and it keeps the runners free of webapp knowledge.
    Purely cosmetic: it never raises into the stage.

    This runs in the stage's own thread, so its ident identifies the stage's
    dashboard. Scoping the sample to it keeps two concurrent stages apart — a
    movies render started during a bio2tiff export would otherwise drive both
    browser bars from whichever dashboard started last.
    """
    stop = threading.Event()
    owner = threading.get_ident()

    def _tick() -> None:
        last: dict[str, Any] | None = None
        while True:
            snap = active_snapshot(owner)
            if snap is not None and snap != last:
                last = snap
                _publish_job_progress(state, stage, snap)
            if stop.wait(_PROGRESS_TICK_S):
                break

    ticker = threading.Thread(target=_tick, name=f"{stage}-progress", daemon=True)
    ticker.start()
    try:
        yield
    finally:
        stop.set()
        ticker.join(timeout=2 * _PROGRESS_TICK_S)
        # Final frame: the dispatch is over, so active_snapshot() is already None.
        # Clear the bar's job detail and let the terminal state drive the display.
        _publish_job_progress(state, stage, None)


def _publish_job_progress(
    state: ServerState, stage: str, snapshot: dict[str, Any] | None
) -> None:
    """Store the snapshot on the run status and broadcast it. Never raises."""
    lock = state.bio2tiff_run_lock if stage == "bio2tiff" else state.movies_run_lock
    status = (
        state.bio2tiff_run_status if stage == "bio2tiff" else state.movies_run_status
    )
    try:
        with lock:
            status["jobProgress"] = snapshot
        state.broadcast_event(f"{stage}-progress", json.dumps(snapshot))
    except Exception:  # progress is cosmetic
        logger.debug("[%s] progress broadcast failed", stage, exc_info=True)


def _initial_bio2tiff_run_status() -> dict[str, Any]:
    return {
        "state": "idle",
        "mode": "",
        "test": False,
        "startedAt": None,
        "finishedAt": None,
        "returnCode": None,
        "message": "Bio2TIFF extraction has not been started from this webapp session.",
        "details": {},
        "log": [],
        "jobProgress": None,
    }


def _append_bio2tiff_run_log(
    state: ServerState,
    message: str,
    *,
    style: str = "info",
) -> None:
    line = f"{_utc_timestamp()} {message}"
    with state.bio2tiff_run_lock:
        log = state.bio2tiff_run_status.setdefault("log", [])
        if not isinstance(log, list):
            log = []
            state.bio2tiff_run_status["log"] = log
        log.append(line)
        del log[:-500]
    state.broadcast_event("bio2tiff-log", json.dumps({"line": line, "style": style}))
    if style == "success":
        log_success("bio2tiff", message)
    elif style == "warning":
        log_warning("bio2tiff", message)
    elif style == "error":
        log_error("bio2tiff", message)
    else:
        log_info("bio2tiff", message)


def _bio2tiff_run_status_payload(state: ServerState) -> dict[str, Any]:
    with state.bio2tiff_run_lock:
        status = deepcopy(state.bio2tiff_run_status)
    status["progress"] = _bio2tiff_progress(state.config)
    return status


def _fail_bio2tiff_run_start(
    state: ServerState,
    message: str,
) -> tuple[int, dict[str, Any]]:
    """Answer a Bio2TIFF start that was refused before a run began.

    With no run live the status becomes `failed` with the reason (HTTP 400).
    While a run is live its status, log and progress are left alone and the
    answer is the one a second start always gets: HTTP 409 with the live run's
    status, so neither the server nor the page loses sight of that run.

    Args:
        state: The webapp's server state, whose Bio2TIFF run status is checked
            and written under its lock in one step.
        message: Why the start was refused.
    """
    status = {
        "state": "failed",
        "mode": "",
        "test": False,
        "startedAt": None,
        "finishedAt": _utc_timestamp(),
        "returnCode": 1,
        "message": message,
        "details": {},
        "log": [f"{_utc_timestamp()} {message}"],
    }
    with state.bio2tiff_run_lock:
        live = _stage_is_running(state.bio2tiff_run_status)
        if not live:
            state.bio2tiff_run_status = status
    if live:
        log_warning(
            "bio2tiff",
            f"Bio2TIFF extraction is already running; a second start was refused: {message}",
        )
        return 409, _bio2tiff_run_status_payload(state)
    log_error("bio2tiff", message)
    return 400, _bio2tiff_run_status_payload(state)


def _apply_patch_to_owner(
    state: ServerState, owner_path: Path, owner_dir: Path, patch: Mapping[str, Any]
) -> None:
    """Merge a background run's ``patch`` into the config of the experiment it ran on.

    If the webapp still shows that experiment, the live config is patched and
    saved, as before. If the user has moved on, the owner's file is patched on
    disk and the active experiment is left untouched.
    """
    with state.config_lock:
        if state.config_path is not None and Path(state.config_path).resolve() == owner_path.resolve():
            state.config = apply_config_patch(state.config, patch)
            # A file startup left alone is not written without its copy: the
            # patch stays in memory and reaches the file with the next save
            # that can keep one.
            refusal = _owed_backup_refusal(state, owner_path, state.config)
            if refusal:
                logger.warning("Run results not written to %s. %s", owner_path, refusal)
                return
            save_config(owner_path, state.config)
            state.mark_config_read(owner_path)
            return
        config = apply_config_patch(_safe_load_config(owner_path, owner_dir), patch)
        refusal = _owed_backup_refusal(state, owner_path, config)
        if refusal:
            logger.warning("Run results not written to %s. %s", owner_path, refusal)
            return
    save_config(owner_path, config)


def _bio2tiff_worker(
    state: ServerState,
    config: Mapping[str, Any],
    *,
    test: bool,
) -> None:
    # The experiment this run BELONGS to, fixed now: the user may select another
    # directory while it runs, and the detected-config patch must land in this
    # one's config, not whichever is active at the end.
    owner_dir = Path(str(source_directory(config) or state.source_dir)).expanduser().resolve()
    owner_path = _experiment_config_path(owner_dir)
    _fh = (
        open_file_log(state.source_dir, "bio2tiff")
        if isinstance(state.source_dir, Path) and state.source_dir.is_dir()
        else None
    )
    try:
        with webapp_busy("bio2tiff"), _live_job_progress(state, "bio2tiff"):
            result = run_stage(
                config,
                "bio2tiff",
                test=test,
                progress_callback=lambda m: _append_bio2tiff_run_log(state, m),
            )
        run_state = "succeeded" if result.return_code == 0 else "failed"
        if result.message:
            _append_bio2tiff_run_log(
                state,
                result.message,
                style="success" if result.return_code == 0 else "error",
            )
        # Nothing from a test run: it leaves the config as it was.
        patch = config_patch_to_save(result, test=test)
        if patch:
            try:
                _apply_patch_to_owner(state, owner_path, owner_dir, patch)
            except Exception as exc:  # noqa: BLE001 - besteffort
                _append_bio2tiff_run_log(
                    state,
                    f"Detected configuration could not be saved to {owner_path}: {exc}",
                    style="warning",
                )
        update = {
            "state": run_state,
            "mode": "test" if test else "full",
            "test": test,
            "finishedAt": _utc_timestamp(),
            "returnCode": result.return_code,
            "message": result.message,
            "details": result.details,
        }
    except Exception as exc:  # noqa: BLE001 - boundary  # pragma: no cover
        message = f"Bio2TIFF extraction failed unexpectedly: {exc}"
        _append_bio2tiff_run_log(state, message, style="error")
        update = {
            "state": "failed",
            "mode": "test" if test else "full",
            "test": test,
            "finishedAt": _utc_timestamp(),
            "returnCode": 1,
            "message": message,
            "details": {},
        }
    finally:
        if _fh:
            close_file_log(_fh)

    with state.bio2tiff_run_lock:
        state.bio2tiff_run_status.update(update)
    state.broadcast_event("bio2tiff-state", json.dumps({"state": update.get("state", "idle")}))


def _bio2tiff_test_config(
    state: ServerState, page: Mapping[str, Any]
) -> tuple[dict[str, Any] | None, str]:
    """The config a Bio2TIFF test run reads, or `None` and why the page was refused.

    The active config with the page's not yet saved edits on top, in the order a
    full run saves them (channel rows, acquisition, ranges), through the same
    patch builders. It is handed to the run and nothing else: never published as
    the active config, never written, so a test run leaves the config file and
    its `last_updated` alone. An edit made to the config file outside
    the webapp is merged in as a save would merge it, the page's edits applied
    first so they win where both changed a key; only this copy takes it, so the
    next save still finds and merges the edit.

    Args:
        state: The webapp's server state; its `config` is read, never replaced.
        page: The Test request's body. `channels` is the channel table's pending
            row edits, `acquisition` the acquisition card's body, `selection` the
            ranges body; each is optional and, when absent, the saved value holds.
    """
    from friendchip.webapp.channel_table import channel_edit_patch

    # Held throughout: the merge below needs the baseline and file stamp that
    # belong to the config the page's edits are applied to.
    with state.config_lock:
        config = state.config
        edits = page.get("channels")
        if edits:
            patch, error = channel_edit_patch(config, edits)
            if error or patch is None:
                return None, error
            config = apply_config_patch(config, patch)
        acquisition = page.get("acquisition")
        if isinstance(acquisition, Mapping):
            patch, error = _acquisition_patch(acquisition)
            if error or patch is None:
                return None, error
            config = apply_config_patch(config, patch)
        selection = page.get("selection")
        if isinstance(selection, Mapping):
            patch, error = _bio2tiff_selection_patch(config, selection)
            if error or patch is None:
                return None, error
            config = apply_config_patch(_clear_bio2tiff_group_state(config), patch)
        # The save's order: the page's edits first, then the file merged under them.
        if state.config_path is not None:
            merged, stamp = _with_external_config_edit(state, state.config_path, config)
            if merged is not None:
                config = merged
                logger.warning(
                    "config at %s changed outside the webapp (%s -> %s); the "
                    "Bio2TIFF test run reads the on-disk version under the page's "
                    "edits, and nothing is written",
                    state.config_path, state.config_file_stamp, stamp,
                )
        return deepcopy(dict(config)), ""


def _start_bio2tiff_run(
    state: ServerState,
    *,
    test: bool,
    page: Mapping[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    saved_path: Path | None = None
    if test:
        # A test run writes no config: the page's pending edits ride the request.
        run_config, error = _bio2tiff_test_config(state, page or {})
    else:
        # Through the door with an empty patch: this persists rather than edits,
        # but its reconcile-then-write must still be atomic against a section
        # autosave arriving in the same moment.
        saved_path, error = save_config_patch(state)
        run_config = deepcopy(state.config)
    if error or run_config is None:
        return _fail_bio2tiff_run_start(state, error)

    issues = validate_stage(run_config, "bio2tiff")
    if issues:
        message = "\n".join(issue.message for issue in issues)
        return _fail_bio2tiff_run_start(state, message)

    with state.bio2tiff_run_lock:
        if _stage_is_running(state.bio2tiff_run_status):
            already_running = True
        else:
            already_running = False
            state.bio2tiff_run_status = {
                "state": "running",
                "mode": "test" if test else "full",
                "test": test,
                "startedAt": _utc_timestamp(),
                "finishedAt": None,
                "returnCode": None,
                "message": (
                    "Running Bio2TIFF test extraction."
                    if test
                    else f"Running Bio2TIFF extraction from {saved_path}."
                ),
                "details": {},
                "log": [
                    (
                        f"{_utc_timestamp()} "
                        + (
                            "Running Bio2TIFF test extraction."
                            if test
                            else "Running Bio2TIFF extraction."
                        )
                    )
                ],
            }
    if already_running:
        log_warning("bio2tiff", "Bio2TIFF extraction is already running.")
        return 409, _bio2tiff_run_status_payload(state)

    log_info(
        "bio2tiff",
        "Running Bio2TIFF test extraction." if test else "Running Bio2TIFF extraction.",
    )
    thread = threading.Thread(
        target=_bio2tiff_worker,
        args=(state, run_config),
        kwargs={"test": test},
        daemon=True,
    )
    thread.start()
    return 202, _bio2tiff_run_status_payload(state)


def _initial_movies_run_status() -> dict[str, Any]:
    return {
        "state": "idle",
        "test": False,
        "startedAt": None,
        "finishedAt": None,
        "returnCode": None,
        "message": "Movies have not been generated from this webapp session.",
        "details": {},
        "log": [],
        "jobProgress": None,
    }


def _append_movies_run_log(
    state: ServerState,
    message: str,
    *,
    style: str = "info",
) -> None:
    line = f"{_utc_timestamp()} {message}"
    with state.movies_run_lock:
        log = state.movies_run_status.setdefault("log", [])
        if not isinstance(log, list):
            log = []
            state.movies_run_status["log"] = log
        log.append(line)
        del log[:-500]
    state.broadcast_event("movies-log", json.dumps({"line": line, "style": style}))
    if style == "success":
        log_success("movies", message)
    elif style == "warning":
        log_warning("movies", message)
    elif style == "error":
        log_error("movies", message)
    else:
        log_info("movies", message)


def _movies_run_status_payload(state: ServerState) -> dict[str, Any]:
    with state.movies_run_lock:
        return deepcopy(state.movies_run_status)


def _movies_worker(
    state: ServerState,
    config: Mapping[str, Any],
    *,
    test: bool,
) -> None:
    import importlib

    _fh = (
        open_file_log(state.source_dir, "movies")
        if isinstance(state.source_dir, Path) and state.source_dir.is_dir()
        else None
    )
    try:
        module = importlib.import_module("friendchip.runners.movies")
        runner = getattr(module, "run")
        from friendchip.stages.base import StageResult

        with webapp_busy("movies"), _live_job_progress(state, "movies"):
            result = runner(
                config,
                test=test,
                progress_callback=lambda m: _append_movies_run_log(state, m),
            )
        if not isinstance(result, StageResult):
            result = StageResult("movies", int(result))
        from friendchip.notify import notify_stage_result, outbox
        notify_stage_result(config, result)
        # The movies are QUEUED for Telegram, not sent: say so, and
        # how they go out, or the queue is a silent drop.
        _queued = outbox.pending_count(config)
        if _queued:
            _append_movies_run_log(
                state,
                f"{_queued} movie(s) queued for Telegram. Send them with "
                "`friendchip notify send --config <experiment>/friendchip_config.json`.",
            )
        run_state = "succeeded" if result.return_code == 0 else "failed"
        if result.message:
            _append_movies_run_log(
                state,
                result.message,
                style="success" if result.return_code == 0 else "error",
            )
        update = {
            "state": run_state,
            "test": test,
            "finishedAt": _utc_timestamp(),
            "returnCode": result.return_code,
            "message": result.message,
            "details": result.details,
        }
    except Exception as exc:  # noqa: BLE001 - boundary  # pragma: no cover
        message = f"Movies run failed unexpectedly: {exc}"
        _append_movies_run_log(state, message, style="error")
        update = {
            "state": "failed",
            "test": test,
            "finishedAt": _utc_timestamp(),
            "returnCode": 1,
            "message": message,
            "details": {},
        }
    finally:
        if _fh:
            close_file_log(_fh)

    with state.movies_run_lock:
        state.movies_run_status.update(update)
    # The browser has always registered a "movies-state" listener but nothing ever
    # broadcast one, so a finished run was only noticed by the 5 s poll. bio2tiff
    # has done this since forever; movies now matches.
    state.broadcast_event(
        "movies-state", json.dumps({"state": update.get("state", "idle")})
    )


def _start_movies_run(
    state: ServerState,
    *,
    test: bool,
) -> tuple[int, dict[str, Any]]:
    source_dir = _source_dir_from_config(state.config)
    if not source_dir or not source_dir.exists():
        msg = "source_directory is not set or does not exist."
        # The check and the write share one hold of the run lock: while a run
        # is live its status, log and progress are left alone and the answer
        # is the 409 every second start gets, with the live status.
        with state.movies_run_lock:
            live = _stage_is_running(state.movies_run_status)
            if not live:
                state.movies_run_status = {
                    **_initial_movies_run_status(),
                    "state": "failed",
                    "message": msg,
                    "finishedAt": _utc_timestamp(),
                    "returnCode": 1,
                }
        if live:
            log_warning(
                "movies",
                f"Movies run is already in progress; a second start was refused: {msg}",
            )
            return 409, _movies_run_status_payload(state)
        return 400, _movies_run_status_payload(state)

    already_running = False
    with state.movies_run_lock:
        if _stage_is_running(state.movies_run_status):
            already_running = True
        else:
            state.movies_run_status = {
                "state": "running",
                "test": test,
                "startedAt": _utc_timestamp(),
                "finishedAt": None,
                "returnCode": None,
                "message": "Running movies (test)." if test else "Running movies.",
                "details": {},
                "log": [f"{_utc_timestamp()} " + ("Running movies (test)." if test else "Running movies.")],
            }

    if already_running:
        log_warning("movies", "Movies run is already in progress.")
        return 409, _movies_run_status_payload(state)

    log_info("movies", "Running movies (test)." if test else "Running movies.")
    config_snapshot = deepcopy(state.config)
    thread = threading.Thread(
        target=_movies_worker,
        args=(state, config_snapshot),
        kwargs={"test": test},
        daemon=True,
    )
    thread.start()
    return 202, _movies_run_status_payload(state)


def _crop_progress(config: Mapping[str, Any]) -> dict[str, Any]:
    positions = _positions_for_crop(config)
    total = len(positions)
    complete = [
        position
        for position in positions
        if position.get("croppingRect") and position.get("stabilizationRect")
    ]
    percent = _percent_done(len(complete), total)
    return {
        "ready": total > 0 and len(complete) == total,
        "percent": percent,
        "expected": total,
        "completed": len(complete),
        "missing": [
            position["name"]
            for position in positions
            if not (position.get("croppingRect") and position.get("stabilizationRect"))
        ],
        "message": (
            "Crop/stabilisation settings complete."
            if total > 0 and len(complete) == total
            else f"{len(complete)} of {total} positions have crop/stabilisation rectangles."
        ),
    }




def _detect_bright_rect(
    path: Path,
    cx: float,
    cy: float,
    *,
    frac: float = 0.5,
    drop_frac: float = 0.30,
    max_half_h: int = 120,
    y_pad: int = 20,
    restore_contrast: bool = False,
    rotation_deg: float = 0.0,
) -> list[int] | None:
    """Full-width stabilisation strip keyed to the bright label row near the click.

    Click-to-seed stabilisation ROI. The position label (e.g. "13T007") sits in a
    horizontal band across the frame that spans the full image width, so the
    returned rect spans the full width in x and only its y-extent is detected.

    The method is a **row-brightness profile**, not a windowed threshold: a chip
    packs the label row close to the bright cell band / feed channel, and a fixed
    window bleeds from one into the other. Instead we count bright pixels per row
    (bright = ``>= frac × max``, robust to the saturation these exports show — the
    letters, packed chambers and feed bands all clip to the sensor max, so a
    *percentile* threshold degenerates), snap the click to the nearest strong
    bright row, then walk up/down only while a row stays above ``drop_frac × the
    click row`` — stopping at the dark gap that separates the label row from the
    neighbouring band. ``y_pad`` adds a small buffer; ``max_half_h`` caps the band
    so it can't run away when there is no gap. ECC is translation-only, so a
    full-width strip over the landmark row registers better than a tight box on one
    label. Validated on hand-picked ground truth (20 positions, mean IoU ~0.89).

    ``cx`` is accepted for API symmetry but unused (the strip is full-width). Reads
    raw intensities (not the colormapped preview PNG). Returns ``None`` when no
    bright row lies within ``max_half_h`` of the click. The four knobs are exposed
    because label brightness / chip layout vary by scope. ``restore_contrast``
    (`restore_export_contrast`): the frame is a raw export, stretched here as the
    export would have written it, which the thresholds were validated on. ``rotation_deg``: the image's turn (`_rotation_from_config`);
    the page shows the turned frame, so the click and the strip are in it.
    """
    import numpy as np
    from PIL import Image
    from scipy.ndimage import uniform_filter1d

    with Image.open(path) as image:
        arr = np.asarray(image)
    if arr.ndim > 2:
        arr = np.squeeze(arr)
    if arr.ndim > 2:
        arr = arr[..., 0]
    arr = _as_exported(arr, path.parent.name, restore_contrast=restore_contrast)
    arr = rotate_frame(np.asarray(arr, dtype=np.float32), rotation_deg, fill="zero")
    height, width = arr.shape
    peak = float(np.max(arr))
    if peak <= 0:
        return None
    cyi = max(0, min(height - 1, int(round(cy))))
    # Bright-pixel count per row (across the full width), lightly smoothed.
    row = uniform_filter1d((arr >= frac * peak).sum(axis=1).astype(np.float64), 5)
    # Snap the click to the nearest strong bright row within the search band.
    lo, hi = max(0, cyi - max_half_h), min(height, cyi + max_half_h)
    band_peak = float(row[lo:hi].max()) if hi > lo else 0.0
    if band_peak <= 0:
        return None
    if row[cyi] < 0.2 * band_peak:
        cyi = lo + int(np.argmax(row[lo:hi]))
    seed = row[cyi]
    if seed <= 0:
        return None
    thresh = seed * drop_frac
    top = cyi
    while top > 0 and row[top - 1] >= thresh and (cyi - top) < max_half_h:
        top -= 1
    bottom = cyi
    while bottom < height - 1 and row[bottom + 1] >= thresh and (bottom - cyi) < max_half_h:
        bottom += 1
    top = max(0, top - y_pad)
    bottom = min(height, bottom + y_pad)
    if bottom <= top:
        return None
    if rotation_deg:
        # The strip's ends would reach the corners the turn leaves empty.
        from friendchip.image.rotation import fit_columns

        return fit_columns([0, top, width, bottom], rotation_deg, (height, width))
    return [0, top, width, bottom]


def _position_row_profile(
    tiff_root: Path, pos_name: str, config: Mapping[str, Any] | None = None
):
    """z-scored row-mean profile of one position's Phase frame, or ``None``.

    The read boundary for ROI seeding: one frame per position, raw intensities
    (not the colormapped preview PNG), and every failure is a ``None`` the caller
    reports as a skip — a position whose frame will not open must not take the
    whole seeding pass down with it. With ``config``, a raw export's frame is
    stretched as the export would have written it (`restore_export_contrast`): the template was measured on stretched frames.

    Raises:
        ValueError: A frame that opens but whose contrast cannot be decided: the
            config's expression switch is not true or false, or the export
            record mixes raw and stretched frames. Not a skip, since it holds for
            every position; the seed endpoint says it.
    """
    from friendchip import roi_template

    # A chamber's frame is its image's.
    image = _find_sample_image_in_tiff_root(tiff_root, source_position(config, pos_name))
    if image is None:
        return None
    try:
        import numpy as np
        from PIL import Image

        with Image.open(image) as handle:
            arr = np.asarray(handle)
    except Exception:
        logger.debug("[crop] could not read a frame for %s", pos_name, exc_info=True)
        return None
    if arr.ndim < 2 or min(arr.shape[:2]) < 2:
        return None
    restore = config is not None and restore_export_contrast(
        config, tiff_root, pos_name, image.parent.name
    )
    # The rects it is compared with are in the image's turned frame.
    rotation = _rotation_from_config(config, pos_name)
    return roi_template.row_profile(
        rotate_frame(
            _as_exported(arr, image.parent.name, restore_contrast=restore),
            rotation, fill="zero",
        )
    )


def _positions_for_crop(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One entry per position the Crop/Stab page draws, in image order.

    An exported image (``Tiff/PosNN``) is one entry; an image cut into chambers is one entry per chamber instead, in chamber order, each naming
    its image as ``source`` and showing that image (``imageUrl``, ``imageFrame``)
    with its own rectangles. ``label`` is what the page shows (``PosNN-kk`` for a
    chamber, `display_position`); ``name`` is what a save sends.
    """
    tiff_root = _tiff_root(config)
    source_dir = _source_dir_from_config(config)
    if tiff_root is None or source_dir is None or not tiff_root.exists():
        return []
    crop_section = config.get("crop_stabilisation")
    crop_positions = (
        crop_section.get("positions")
        if isinstance(crop_section, Mapping)
        else {}
    )
    if not isinstance(crop_positions, Mapping):
        crop_positions = {}
    chambers = chambered_images(config)
    out: list[dict[str, Any]] = []
    for pos_dir in sorted(tiff_root.iterdir()):
        if not pos_dir.is_dir() or not pos_dir.name.startswith("Pos"):
            continue
        image = _find_sample_image_in_tiff_root(tiff_root, pos_dir.name)
        for name in chambers.get(pos_dir.name, [pos_dir.name]):
            entry = crop_positions.get(name)
            crop_rect = entry.get("cropping_rect") if isinstance(entry, Mapping) else None
            stab_rect = (
                entry.get("stabilization_rect") if isinstance(entry, Mapping) else None
            )
            is_chamber = name != pos_dir.name
            out.append(
                {
                    "name": name,
                    "source": pos_dir.name,
                    "label": display_position(config, name),
                    "chamber": (
                        (_parse_position_index(name) or 0) % CHAMBER_NUMBER_BASE
                        if is_chamber
                        else None
                    ),
                    "hasImage": image is not None,
                    "imageName": image.name if image is not None else "",
                    # The absolute frame the page shows, sent back with a save so the
                    # rect records the frame it was drawn on. A chamber
                    # is drawn on its image's frame.
                    "imageFrame": (
                        _frame_number_from_name(image) if image is not None else None
                    ),
                    "imageUrl": f"/api/crop/image/{pos_dir.name}",
                    # The image's turn, shared by its chambers; an
                    # unreadable hand-edited value shows as 0 and the stages say why.
                    "rotationDeg": _shown_rotation(config, pos_dir.name),
                    "croppingRect": crop_rect,
                    "stabilizationRect": stab_rect,
                    "savedCrop": crop_rect,
                    "savedStab": stab_rect,
                }
            )
    return out


def _shown_rotation(config: Mapping[str, Any], image: str) -> float:
    """An image's turn for the Crop / Stab page: `_rotation_from_config`, or 0
    when a hand-edited value is unreadable (the stages refuse it by name)."""
    try:
        return _rotation_from_config(config, image)
    except ValueError:
        return 0.0


def _normalize_for_png(path: Path, rotation_deg: float = 0.0) -> bytes:
    """The Crop / Stab page's picture of a frame, turned by ``rotation_deg``.

    Turned by `rotate_frame`, the stages' own turn, so a rect drawn on the
    picture lands on the pixels the stages read; the corners the turn leaves
    empty are black and left out of the colour scale.
    """
    # Key the rendered-PNG cache by the file mtime so a re-exported TIFF at the
    # same path (e.g. a fresh bio2tiff run) is re-read instead of served stale.
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        mtime = 0
    return _normalize_for_png_cached(path, mtime, float(rotation_deg))


@functools.lru_cache(maxsize=64)
def _normalize_for_png_cached(path: Path, _mtime: int, rotation_deg: float = 0.0) -> bytes:
    try:
        import numpy as np
        from PIL import Image
    except Exception as exc:  # pragma: no cover - optional image path
        raise RuntimeError(f"Pillow/numpy are required for image previews: {exc}") from exc

    with Image.open(path) as image:
        arr = np.asarray(image)
    if arr.ndim > 2:
        arr = np.squeeze(arr)
    if arr.ndim > 2:
        arr = arr[..., 0]
    arr = np.asarray(arr, dtype=np.float32)
    if rotation_deg:
        imaged = rotate_frame(
            np.ones(arr.shape, dtype=np.float32), rotation_deg, fill="zero"
        )
        arr = rotate_frame(arr, rotation_deg, fill="zero")
        arr[imaged < 1.0 - 1e-6] = np.nan
    finite = np.isfinite(arr)
    if finite.any():
        low, high = np.percentile(arr[finite], [1, 99])
        if high <= low:
            low = float(arr[finite].min())
            high = float(arr[finite].max())
        if high > low:
            arr = (np.clip(arr, low, high) - low) * (255.0 / (high - low))
        else:
            arr = np.zeros(arr.shape, dtype=np.float32)
    arr[~finite] = 0
    gray = arr.astype("uint8")
    viridis = np.array(
        [
            [68, 1, 84],
            [72, 35, 116],
            [64, 67, 135],
            [52, 94, 141],
            [41, 120, 142],
            [32, 144, 140],
            [34, 167, 132],
            [68, 190, 112],
            [121, 209, 81],
            [189, 223, 38],
            [253, 231, 37],
        ],
        dtype=np.float32,
    )
    scaled = gray.astype(np.float32) * ((len(viridis) - 1) / 255.0)
    lower = np.floor(scaled).astype(np.int16)
    upper = np.clip(lower + 1, 0, len(viridis) - 1)
    frac = (scaled - lower)[..., None]
    rgb = (viridis[lower] * (1.0 - frac) + viridis[upper] * frac).astype("uint8")
    image = Image.fromarray(rgb)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _get_tracking_state(state: ServerState, *, rescan: bool = False) -> Any:
    """Return (or lazily create) the ViewerSession for the current source dir.

    ``rescan=True`` discards the cached scan and walks ``Tracking/`` again. The
    viewer's **Scan** button reached this function, which returned the existing
    state whenever the source directory matched — so once ANY dataset existed, a
    position tracked afterwards (or a deleted one) stayed invisible for the life
    of the server, and the only control that claims to look again did not. Every other caller keeps the cache: the walk is per-position
    over SMB and the other endpoints are called per frame.
    """
    source_dir = _source_dir_from_config(state.config)
    if source_dir is None:
        return None
    source_dir = source_dir.expanduser().resolve()
    with state.tracking_lock:
        existing = state.tracking_state
        if (
            not rescan
            and existing is not None
            and getattr(existing, "source_dir", None) == source_dir
        ):
            return existing
        try:
            from friendchip.webapp.tracking_view import (
                ViewerSession,
                discover_viewer_datasets,
            )
            datasets = discover_viewer_datasets(source_dir)
            state.tracking_state = ViewerSession(datasets, source_dir=source_dir) if datasets else None
        except Exception:  # noqa: BLE001 - besteffort
            state.tracking_state = None
    return state.tracking_state


def _issues(config: Mapping[str, Any]) -> dict[str, list[str]]:
    return {
        name: [issue.message for issue in validate_stage(config, name)]
        for name in STAGES
    }


def _checkpoint_statuses(config: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name in STAGES:
        path = existing_stage_report_path(config, name)
        if path is None or not path.exists():
            result[name] = None
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            result[name] = {
                "checkpoint": data.get("checkpoint"),
                "return_code": data.get("return_code"),
                "message": data.get("message", ""),
                "updated_at": data.get("updated_at"),
            }
        except Exception:  # noqa: BLE001 - besteffort
            result[name] = None
    return result


# ---------------------------------------------------------------------------
# ServerState — holds all mutable server state shared between routes and workers
# ---------------------------------------------------------------------------

class ServerState:
    def __init__(
        self,
        *,
        config: dict[str, Any],
        config_path: Path | None,
        source_dir: Path | None,
        token: str,
    ) -> None:
        self.config = config
        self.config_path = config_path
        self.source_dir = source_dir
        # `last_updated` of the config file as this server last saw it. The basis
        # of the stale-write check in `_save_active_config`: the server reads the
        # file once at startup and writes its whole in-memory copy back, so
        # without this an edit made to the file while the webapp is open is
        # silently overwritten by a snapshot from whenever it was opened.
        self.config_file_stamp: str | None = None
        # The config as the file last had it, from the same read that set the
        # stamp. `_reconcile_external_config_edit` diffs the live config against
        # this to tell an edit made in this session from a value that is merely
        # stale — without it the two are indistinguishable and the stale half
        # wins.
        self.config_baseline: dict[str, Any] = deepcopy(config)
        self.token = token
        self.finished = threading.Event()
        # Re-entrant: `save_config_patch` is the one door for a config write and
        # takes this lock, and several of its callers already hold it.
        self.config_lock = threading.RLock()
        self.bio2tiff_run_lock = threading.Lock()
        self.bio2tiff_run_status: dict[str, Any] = _initial_bio2tiff_run_status()
        self.movies_run_lock = threading.Lock()
        self.movies_run_status: dict[str, Any] = _initial_movies_run_status()
        # What the config file looked like BEFORE startup rewrote it (see
        # start_config_server). Opening the webapp back-fills every current
        # default into the file, so by the time any request arrives the config
        # always looks healthy — this snapshot is the only remaining record that
        # it was not, and it is what the staleness banner reports.
        self.startup_migration: dict[str, Any] = {"added_keys": [], "written_version": None}
        # The config files an open (startup, the folder picker) left alone
        # because their `.json.old` copy could not be written: resolved path ->
        # why. No write to a file listed here goes ahead without its copy
        # (`_owed_backup_refusal`; one entry per file).
        self.backup_owed: dict[str, str] = {}
        self.tracking_state: Any = None
        self.tracking_lock = threading.Lock()
        self.sse_clients: list[queue.Queue[str]] = []
        self.sse_lock = threading.Lock()
        self.flask_app: Flask | None = None  # set by create_flask_app
        self._wsgi_server: Any = None  # set by start_config_server
        self.restrict_filesystem = False  # set to True when binding to 0.0.0.0 (SSH mode)

    def mark_config_read(self, path: Path) -> None:
        """Record the file version AND content the server now holds.

        One door, so the stamp and the baseline cannot drift apart — a baseline
        that lags its stamp reports this session's own saved edits as unsaved
        local changes and replays them over a later external one.
        """
        self.config_file_stamp = _config_file_stamp(path)
        self.config_baseline = deepcopy(self.config)

    # -- backward-compat properties so existing callers can treat ServerState
    #    like the old ConfigHTTPServer without changes --

    @property
    def server_address(self) -> tuple[str, int]:
        if self._wsgi_server is None:
            raise RuntimeError("No WSGI server attached to this ServerState")
        return self._wsgi_server.server_address  # type: ignore[return-value]

    def shutdown(self) -> None:
        if self._wsgi_server is not None:
            self._wsgi_server.shutdown()

    def server_close(self) -> None:
        pass  # Werkzeug handles cleanup; no-op for API compatibility

    # -- SSE helpers --

    def register_sse_client(self) -> queue.Queue[str] | None:
        with self.sse_lock:
            if len(self.sse_clients) >= _MAX_SSE_CLIENTS:
                return None
            q: queue.Queue[str] = queue.Queue(maxsize=500)
            self.sse_clients.append(q)
            return q

    def unregister_sse_client(self, q: queue.Queue[str]) -> None:
        with self.sse_lock, contextlib.suppress(ValueError):
            self.sse_clients.remove(q)

    def broadcast_event(self, event_type: str, data: str) -> None:
        msg = f"event: {event_type}\ndata: {data}\n\n"
        with self.sse_lock:
            for q in list(self.sse_clients):
                with contextlib.suppress(queue.Full):
                    q.put_nowait(msg)


# ---------------------------------------------------------------------------
# Flask app factory
# ---------------------------------------------------------------------------

def create_flask_app(state: ServerState) -> Flask:
    from friendchip.webapp.blueprints import (
        PUBLIC_ENDPOINTS,
        QUERY_TOKEN_ENDPOINTS,
        register_blueprints,
    )
    from friendchip.webapp.blueprints._base import STATE_KEY

    app = Flask(
        __name__,
        static_folder=str(_STATIC_DIR),
        static_url_path="/static",
        template_folder=str(_TEMPLATES_DIR),
    )
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB
    app.extensions[STATE_KEY] = state

    @app.before_request
    def _auth() -> ResponseReturnValue | None:
        if request.endpoint in PUBLIC_ENDPOINTS:
            return None
        # These endpoints are loaded by the browser in contexts that cannot send custom
        # headers (EventSource, img.src) — accept the token as a query parameter. This is
        # an *additional* path; a valid Bearer header (below) is still accepted too.
        if request.endpoint in QUERY_TOKEN_ENDPOINTS:
            tok = request.args.get("token", "")
            if secrets.compare_digest(tok, state.token):
                return None
        # All other endpoints (and query-token endpoints lacking a ?token=) authenticate
        # via Authorization: Bearer <token>.
        auth = request.headers.get("Authorization", "")
        tok = auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
        # Constant-time compare to avoid a token timing side-channel.
        if not secrets.compare_digest(tok, state.token):
            return jsonify({"error": "forbidden"}), 403
        return None

    register_blueprints(app)
    state.flask_app = app
    # Ask GitHub, at most once a day per user and from a daemon thread, whether a
    # newer release exists; the page reads the answer from /api/update. Off under
    # FRIENDCHIP_NO_UPDATE_CHECK / DO_NOT_TRACK / SLURM.
    from friendchip import update_check

    update_check.start_background_check()
    return app


# ---------------------------------------------------------------------------
# Server startup / shutdown
# ---------------------------------------------------------------------------

def _webapp_url(port: int, token: str) -> str:
    """Build the webapp URL. In SSH sessions use the server's network address."""
    host = ssh_server_host() if is_ssh_session() else "127.0.0.1"
    return f"http://{host}:{port}/?token={token}"


def _preload_native_extensions() -> None:
    """Load pandas/pyarrow on the MAIN thread, before any request thread exists.

    Not a warm-up optimisation — it is the fix for a hard SIGSEGV that killed the
    whole ``friendchip configure`` process the first time anyone opened the
    Tracking or Lineage viewer.

    Every pandas import in the read path is deliberately lazy (``import pandas``
    inside a function, all through ``webapp/tracking_view.py``), so on a freshly started
    server neither pandas nor pyarrow is loaded — measured: both are still absent
    when ``start_config_server`` returns. The first pandas-touching request
    therefore ``dlopen``s ``libarrow.so`` **from a werkzeug worker thread**, while
    the browser's ``EventSource`` request thread and the serve thread are already
    running. Arrow bundles mimalloc, whose per-thread heap lives in thread-local
    storage; a thread that comes along after that load dereferences a near-null
    TLS slot inside ``mi_thread_init`` and the process dies with no Python
    traceback.

    The user's kernel log named it exactly::

        Thread-81 (proc[650932]: segfault at 18 ... in libarrow.so.2500.0.0

    Reproduced against this server (``pandas/core/arrays/string_arrow.py``
    ``_from_sequence``, in a request thread) and closed by this call: 500
    requests clean where the lazy load died within two.

    Best-effort by construction: pandas is not a hard webapp dependency and a
    failed preload must never stop the server starting — it only means the
    process is back to the behaviour this fixes.
    """
    try:
        import pandas
        # Materialise an Arrow-backed string array as well as importing: it is
        # the string dtype, not the import, that reaches into libarrow, and
        # pandas 3 builds one for every text column it reads.
        pandas.array(["preload"])
    except Exception:
        logger.debug("pandas/pyarrow preload skipped", exc_info=True)


# Stamps `save_config` renews on every write: not a value the user holds.
_STARTUP_STAMP_KEYS = ("last_updated", "friendchip_version")


def _startup_changes_a_value(
    on_disk: Mapping[str, Any], config: Mapping[str, Any]
) -> bool:
    """Whether the startup rewrite would change anything a user could miss.

    Key order and the write stamps do not count, and neither does another
    spelling of the same source directory, so reopening a current config is
    never a change (and never replaces the copy an earlier open kept).

    Args:
        on_disk: The config as the file holds it.
        config: The config startup is about to save.
    """

    def values(cfg: Mapping[str, Any]) -> dict[str, Any]:
        out = deepcopy(dict(cfg))
        for key in _STARTUP_STAMP_KEYS:
            out.pop(key, None)
        root = source_dir_path(cfg)
        for section in ("paths", "experiment"):
            block = out.get(section)
            if isinstance(block, dict):
                block.pop("source_directory", None)
        out["source root"] = root.resolve() if root else None
        return out

    return values(on_disk) != values(config)


def _keep_startup_backup(
    path: Path, on_disk: Mapping[str, Any], config: Mapping[str, Any]
) -> str | None:
    """Keep the `.json.old` copy the startup rewrite owes; say why it could not.

    The rewrite is unasked-for and touches hand-picked crop/stab ROIs, so it
    keeps the same copy `migrate_config` keeps, on the same terms: no copy, no
    rewrite. `migrate` refuses; startup skips, because it must still start.

    Args:
        path: The experiment's config file.
        on_disk: The config as the file holds it (empty when there is none).
        config: The config startup is about to save.

    Returns:
        None when the rewrite may go ahead (the copy was written, or nothing a
        copy could restore changes); otherwise the reason the copy failed.
    """
    if not on_disk or not _startup_changes_a_value(on_disk, config):
        return None
    try:
        path.with_name(path.name + ".old").write_text(
            config_json_text(with_file_spellings(path, on_disk)),
            encoding="utf-8",
        )
    except OSError as exc:
        return str(exc)
    return None


def _owed_key(path: Path) -> str:
    """The key of ``path`` in `ServerState.backup_owed`."""
    return str(Path(path).resolve())


def _owed_refusal_text(path: Path, reason: str) -> str:
    """What a write refused for want of the owed `.json.old` copy says."""
    return (
        "Not saved: the config file is still as it was when the webapp opened "
        f"it, and its copy {path.name}.old could not be written ({reason}). "
        f"Make {path.parent} writable, then save again."
    )


def _open_record(path: Path | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """The config file as it is before an open rewrites it, and what it lacks.

    Args:
        path: The experiment's config file, or None when there is none.

    Returns:
        The file's config (empty when absent) and the open's record: the keys
        a rewrite would add and the version that wrote it.

    Raises:
        ValueError: The file exists but cannot be read. It is not an absent
            file: an open that took it for one wrote the defaults over it with
            no copy, so the read error reaches the caller instead.
    """
    on_disk: dict[str, Any] = {}
    record: dict[str, Any] = {"added_keys": [], "written_version": None}
    if path is not None and path.exists():
        on_disk = dict(load_config(path) or {})
        if on_disk:
            with contextlib.suppress(OSError, ValueError):
                pre = config_health(on_disk, path)
                record = {
                    "added_keys": pre["missing_keys"],
                    "written_version": pre["written_version"],
                }
    return on_disk, record


def _rewrite_on_open(path: Path, config: Mapping[str, Any]) -> dict[str, Any]:
    """Write the back-filled config an open read from ``path``, copy first.

    THE one door for an open that rewrites a config file: startup, the folder
    picker and staging's re-points. The `.json.old` copy is kept whenever the
    rewrite changes a value or adds a key (`_keep_startup_backup`); when it
    cannot be written the file is left as it is and the caller owes the copy. `run_pipeline.sh` is written either way: it is not
    the config and reads no value from it.

    Args:
        path: The experiment's config file.
        config: The back-filled config the open is about to save there.

    Returns:
        The open's record, as `ServerState.startup_migration` holds it: the
        keys added and the version that wrote the file, plus
        ``rewrite_skipped`` (why) when the file was left as it was.

    Raises:
        ValueError: The file cannot be read; it is left as it is, nothing
            written.
    """
    on_disk, record = _open_record(path)
    skipped = _keep_startup_backup(path, on_disk, config)
    if skipped is None:
        save_config(path, config)
        generate_pipeline_script(path)
        return record
    logger.warning(
        "Config %s left as it is: its backup copy could not be written (%s)",
        path, skipped,
    )
    # Startup never stops on the script either.
    with contextlib.suppress(OSError):
        generate_pipeline_script(path)
    # Nothing was added to the file, so the record must not say so.
    return {
        "added_keys": [],
        "written_version": record["written_version"],
        "rewrite_skipped": skipped,
    }


def _owed_backup_refusal(
    state: ServerState, path: Path, config: Mapping[str, Any]
) -> str:
    """Keep the copy an open could not, before the first write to that file.

    After a skipped rewrite on open the session holds the back-filled config
    and the file still holds the user's original. The first write retries the
    `.json.old` copy; while it cannot be written the write is refused, so the
    original is never overwritten without a copy. Each file's copy
    is owed on its own.

    Args:
        state: The webapp's server state; ``path`` leaves its `backup_owed`
            once the copy is kept, and its `startup_migration` is brought up to
            date when ``path`` is the config open in the page.
        path: The config file about to be written.
        config: The config about to be written to it.

    Returns:
        An empty string when the write may go ahead, otherwise the refusal to
        show the user.
    """
    key = _owed_key(path)
    if key not in state.backup_owed:
        return ""
    shown = state.config_path is not None and _owed_key(state.config_path) == key
    on_disk: dict[str, Any] = {}
    reason: str | None = None
    if path.exists():
        try:
            on_disk = dict(load_config(path) or {})
        except (OSError, ValueError) as exc:
            reason = f"the config file could not be read: {exc}"
    if reason is None:
        reason = _keep_startup_backup(path, on_disk, config)
    if reason is not None:
        state.backup_owed[key] = reason
        if shown:
            state.startup_migration["rewrite_skipped"] = reason
        return _owed_refusal_text(path, reason)
    del state.backup_owed[key]
    if not shown:
        return ""
    added: list[str] = []
    version = state.startup_migration.get("written_version")
    if on_disk:
        pre = config_health(on_disk, path)
        added, version = pre["missing_keys"], pre["written_version"]
    state.startup_migration = {
        "added_keys": added,
        "written_version": version,
        "added_on": "save",
    }
    return ""


def start_config_server(
    config_path: str | Path | None = None,
    *,
    source_dir: str | Path | None = None,
) -> tuple[ServerState, threading.Thread, str]:
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    path = Path(config_path).expanduser().resolve() if config_path else None
    source_path = Path(source_dir).expanduser().resolve() if source_dir else None
    if source_path is None and path is not None and path.exists():
        loaded_source = _source_dir_from_config(load_config(path))
        source_path = loaded_source.resolve() if loaded_source else None
    if source_path is not None:
        path = _experiment_config_path(source_path)
    # `_rewrite_on_open` records what the file looked like BEFORE it rewrites
    # it. Startup writes the default-back-filled config back to disk, so every
    # later read (including the health endpoint) sees a config that already has
    # every current key. That record is the only surviving evidence that the
    # user's file was behind.
    config = _safe_load_config(path, source_path)
    backup_owed: dict[str, str] = {}
    if source_path is None or path is None:
        # With no source directory startup writes nothing, so it added nothing:
        # the health check's live read of the file reports the keys as missing.
        _, startup_migration = _open_record(path)
        startup_migration["added_keys"] = []
    else:
        config = apply_config_patch(
            config,
            {
                "paths": {"source_directory": str(source_path)},
                "experiment": {"source_directory": str(source_path)},
            },
        )
        startup_migration = _rewrite_on_open(path, config)
        if startup_migration.get("rewrite_skipped"):
            backup_owed[_owed_key(path)] = startup_migration["rewrite_skipped"]
    token = secrets.token_urlsafe(24)
    is_ssh = is_ssh_session()
    bind_host = "0.0.0.0" if is_ssh else "127.0.0.1"
    state = ServerState(
        config_path=path,
        config=config,
        source_dir=source_path,
        token=token,
    )
    state.restrict_filesystem = is_ssh
    state.startup_migration = startup_migration
    state.backup_owed = backup_owed
    # Startup has already back-filled defaults and written the file, so this is
    # the version the server is holding. Without it the FIRST save of every
    # session would see a stamp mismatch and report a phantom external edit.
    if path is not None:
        state.mark_config_read(path)
    flask_app = create_flask_app(state)
    # MUST precede make_server/serve_forever: the point is that libarrow is
    # loaded while this is still the only thread. See _preload_native_extensions.
    _preload_native_extensions()
    wsgi_server = make_server(bind_host, 0, flask_app, threaded=True)
    setattr(wsgi_server, "daemon_threads", True)  # ThreadingMixIn attr; stub omits it
    wsgi_server.timeout = 1
    state._wsgi_server = wsgi_server
    port = wsgi_server.server_address[1]
    url = _webapp_url(port, token)
    thread = threading.Thread(target=wsgi_server.serve_forever, daemon=True)
    thread.start()
    return state, thread, url


def _log_url(url: str) -> None:
    print_success(f"Open the friendchip config webapp: {url}")
    if is_ssh_session():
        print_info("SSH session detected — click the link above, no port forwarding needed.")


def _print_finish_paths(state: ServerState) -> None:
    from friendchip.slurm import ARRAY_SUBMIT_NAME, STAGE_SCRIPT_NAME

    if state.config_path is None:
        return
    config_path = state.config_path.resolve()
    print_success(f"Config:   {config_path}")
    pipeline_path = config_path.parent / PIPELINE_SCRIPT_NAME
    if pipeline_path.exists():
        print_success(f"Pipeline: {pipeline_path}")
    source_dir = state.source_dir or _source_dir_from_config(state.config)
    if source_dir is not None:
        for name in (ARRAY_SUBMIT_NAME, STAGE_SCRIPT_NAME):
            p = source_dir / name
            if p.exists():
                print_success(f"SLURM:    {p}")


def run_config_webapp(
    config_path: str | Path | None = None,
    *,
    source_dir: str | Path | None = None,
) -> None:
    # Stages run in threads of this process, so their job dashboards are readable
    # here; opt in so they keep tracking even when no terminal is attached (the
    # numbers feed the browser's progress bars over SSE).
    enable_headless_progress()
    state, thread, url = start_config_server(config_path, source_dir=source_dir)
    _log_url(url)
    try:
        state.finished.wait()
    except KeyboardInterrupt:
        print_warning("Interrupted; closing config webapp.")
    else:
        _print_finish_paths(state)
    finally:
        state.shutdown()
        thread.join(timeout=2)
