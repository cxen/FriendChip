"""Config-write endpoints: save, source-dir, validate, and the per-section
settings-patch handlers (config-key-lifecycle step 2).

Every handler here funnels through :func:`server.save_config_patch`, the one door
for a config write: it holds ``state.config_lock`` across patch-and-persist, so
two autosaves for disjoint sections cannot drop one another, it
publishes the patched config only once the write succeeded, and it reaches
``_save_active_config``, which enforces the [INV-02]/[INV-03]
config-write-location guard. Do not patch ``state.config`` and save it by hand.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from flask import Blueprint, jsonify
from flask.typing import ResponseReturnValue

from friendchip.config.store import default_config
from friendchip.io.splits import non_list_split_selections
from friendchip.webapp import server as srv
from friendchip.webapp.blueprints._base import current_state, json_object
from friendchip.webapp.settings_patches import (
    _acquisition_patch,
    _experiment_info_patch,
    _growth_of_settings_patch,
    _notifications_settings_patch,
    _optical_flow_settings_patch,
    _pipeline_settings_notes,
    _pipeline_settings_patch,
    _splits_patch_with_notes,
)

bp = Blueprint("settings", __name__)


@bp.route("/api/factors", methods=["GET"])
def api_factors() -> ResponseReturnValue:
    """Candidate grouping factors for this experiment.

    Feeds the Grouping/Dose dropdowns so the user picks a real column instead of
    typing a name, and so a CONSTANT factor is visibly flagged — binding one
    collapses every grouped analysis into a single group, which is the failure
    this whole feature exists to make impossible to hit silently.

    Read-only, and best-effort: an experiment with no metadata yet simply
    returns an empty factor set rather than an error.
    """
    from friendchip.config.adapters import source_directory
    from friendchip.runners._helpers import load_factors

    config = current_state().config
    src = source_directory(config)
    if not src:
        return jsonify({"factors": {}, "roles": {}, "warnings": []})
    try:
        table = load_factors(Path(src), dict(config))
    except Exception as exc:  # noqa: BLE001 - http500
        srv.logger.warning("factor discovery failed: %s", exc)
        return jsonify({"factors": {}, "roles": {}, "warnings": [str(exc)]})
    return jsonify(table.profile())


@bp.route("/api/save", methods=["POST"])
def api_save() -> ResponseReturnValue:
    """Save the whole config from the raw JSON editor."""
    state = current_state()
    payload, refused = json_object()
    if refused:
        return refused, 400
    config = payload.get("config")
    if not isinstance(config, Mapping):
        return "Payload must include a config object", 400
    # The raw editor is the one save that can hold a `selected_splits` that is
    # not a list: a run reads such a value as every split, so it is refused here,
    # before anything is patched or written.
    not_lists = non_list_split_selections(config)
    if not_lists:
        named = "; ".join(f"{key} is {value!r}" for key, value in not_lists)
        return (
            f"Not saved: {named}. A split selection is a JSON list of split "
            'names, for example ["a", "b"], or null for every split.',
            400,
        )
    saved_path, error = srv.save_config_patch(state, config, base=default_config())
    if error:
        return error, 400
    return f"Saved {saved_path}", 200


@bp.route("/api/source-dir", methods=["POST"])
def api_source_dir() -> ResponseReturnValue:
    """Open another experiment folder."""
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    raw_path = payload.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return jsonify({"error": "Expected source directory path"}), 400
    result = srv._set_source_directory(current_state(), raw_path)
    status = 400 if result.get("error") else 200
    return jsonify(result), status


@bp.route("/api/validate", methods=["POST"])
def api_validate() -> ResponseReturnValue:
    """What stops each stage from running, for the config sent or, with none, the open
    one.
    """
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    config = payload.get("config")
    if not isinstance(config, Mapping):
        config = state.config
    return jsonify({"issues": srv._issues(config)})


@bp.route("/api/pipeline-settings", methods=["POST"])
def api_pipeline_settings() -> ResponseReturnValue:
    """Save the Pipeline Settings page; the answer names each value the save changed."""
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    adjusted: list[str] = []
    patch, error = _pipeline_settings_patch(state.config, payload, adjusted=adjusted)
    if error or patch is None:
        return jsonify({"error": error}), 400
    saved_path, save_error = srv.save_config_patch(state, patch)
    if save_error:
        return jsonify({"error": save_error}), 400
    # What the saved settings will do that the user may not expect:
    # in the message, and as a list the page shows beside the distances.
    notes = _pipeline_settings_notes(state.config)
    message = f"Saved pipeline settings to {saved_path}"
    if notes:
        message += ". " + " ".join(notes)
    # A number the save clamped into its box's range, with what was typed and
    # what was stored: in the message, and as a list the page
    # shows under the section's heading.
    if adjusted:
        message += ". Changed on save: " + "; ".join(adjusted)
    return jsonify(
        {
            "message": message,
            "notes": notes,
            "adjusted": adjusted,
            "config": state.config,
        }
    )


@bp.route("/api/optical-flow/settings", methods=["POST"])
def api_optical_flow_settings() -> ResponseReturnValue:
    """Save the optical-flow settings."""
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    patch, error = _optical_flow_settings_patch(payload, state.config)
    if error:
        return jsonify({"error": error}), 400
    saved_path, save_error = srv.save_config_patch(state, patch)
    if save_error:
        return jsonify({"error": save_error}), 400
    return jsonify(
        {
            "message": f"Saved optical flow settings to {saved_path}",
            "config": state.config,
        }
    )


@bp.route("/api/growth-of/settings", methods=["POST"])
def api_growth_of_settings() -> ResponseReturnValue:
    """Save the settings of the optical-flow growth rates."""
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    patch, error = _growth_of_settings_patch(payload, state.config)
    if error:
        return jsonify({"error": error}), 400
    saved_path, save_error = srv.save_config_patch(state, patch)
    if save_error:
        return jsonify({"error": save_error}), 400
    return jsonify(
        {
            "message": f"Saved OF growth rate settings to {saved_path}",
            "config": state.config,
        }
    )


@bp.route("/api/experiment", methods=["POST"])
def api_experiment() -> ResponseReturnValue:
    """Save the experiment's name and notes."""
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    patch = _experiment_info_patch(payload)
    saved_path, save_error = srv.save_config_patch(state, patch)
    if save_error:
        return jsonify({"error": save_error}), 400
    return jsonify(
        {"message": f"Saved experiment info to {saved_path}", "config": state.config}
    )


@bp.route("/api/acquisition", methods=["POST"])
def api_acquisition() -> ResponseReturnValue:
    """Save the acquisition settings."""
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    patch, error = _acquisition_patch(payload, state.config)
    if error or patch is None:
        return jsonify({"error": error}), 400
    saved_path, save_error = srv.save_config_patch(state, patch)
    if save_error:
        return jsonify({"error": save_error}), 400
    return jsonify(
        {
            "message": f"Saved acquisition settings to {saved_path}",
            "config": state.config,
        }
    )


@bp.route("/api/splits", methods=["POST"])
def api_splits() -> ResponseReturnValue:
    """Save the timelapse splits; the answer says what the save left out or changed."""
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    patch, error, notes = _splits_patch_with_notes(state.config, payload)
    if error or patch is None:
        return jsonify({"error": error}), 400
    saved_path, save_error = srv.save_config_patch(state, patch)
    if save_error:
        return jsonify({"error": save_error}), 400
    # What the save left out, pulled back or found overlapping: in the
    # message, and as a list the page shows beside the table.
    message = f"Saved timelapse splits to {saved_path}"
    if notes:
        message += ". " + "; ".join(notes) + "."
    return jsonify({"message": message, "notes": notes, "config": state.config})


@bp.route("/api/notifications/settings", methods=["POST"])
def api_notifications_settings() -> ResponseReturnValue:
    """Save the notification settings."""
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    patch, error = _notifications_settings_patch(payload, state.config)
    if error or patch is None:
        return jsonify({"error": error}), 400
    saved_path, save_error = srv.save_config_patch(state, patch)
    if save_error:
        return jsonify({"error": save_error}), 400
    return jsonify(
        {
            "message": f"Saved notification settings to {saved_path}",
            "config": state.config,
        }
    )


@bp.route("/api/generate-slurm", methods=["POST"])
def api_generate_slurm() -> ResponseReturnValue:
    """Save the cluster settings and write the SLURM scripts."""
    from friendchip.config.adapters import source_directory as get_source_dir
    from friendchip.slurm import write_slurm_scripts

    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    slurm_patch = payload.get("slurm")
    if slurm_patch is None:
        slurm_patch = {}
    elif not isinstance(slurm_patch, dict):
        # `dict.update` raised on a list, a 500 with no word.
        return jsonify(
            {
                "error": f"slurm is a {type(slurm_patch).__name__}, not a JSON "
                "object: nothing was done.",
            }
        ), 400
    # What the user sent is what is stored; the derived path below goes only into
    # the scripts and the message. Stored, it would count as typed from then on
    # (an explicit path always wins), and a later change of the share roots or
    # the origin would no longer re-derive it.
    to_save = dict(state.config.get("slurm") or {})
    to_save.update(slurm_patch)
    merged_cfg = dict(to_save)
    # Derive the cluster path from the share roots when it was left blank, and
    # report WHICH route produced it — a path that appears from nowhere is the
    # kind of unexplained status record this repo keeps banning.
    from friendchip.slurm import hpc_repo_dir_warning, resolve_hpc_experiment_path

    resolved, how = resolve_hpc_experiment_path(state.config, merged_cfg)
    if resolved:
        merged_cfg["hpc_experiment_path"] = resolved
    if not merged_cfg.get("hpc_experiment_path"):
        return jsonify(
            {
                "error": (
                    "HPC experiment path is required — set it, or set both share "
                    f"roots so it can be derived ({how})"
                )
            }
        ), 400
    if not merged_cfg.get("hpc_repo_dir"):
        return jsonify({"error": "HPC repo parent dir is required"}), 400
    src = get_source_dir(state.config)
    if not src:
        return jsonify({"error": "source_directory not set in config"}), 400
    warnings = [w for w in (hpc_repo_dir_warning(merged_cfg["hpc_repo_dir"]),) if w]
    try:
        written = write_slurm_scripts(Path(src), state.config, merged_cfg)
        _saved_path, save_error = srv.save_config_patch(state, {"slurm": to_save})
    except Exception as exc:  # noqa: BLE001 - http500
        return jsonify({"error": str(exc)}), 500
    if save_error:
        # The scripts are on disk but the settings are not in the config: say
        # both, since the page shows only the error on a failure.
        return jsonify(
            {
                "error": (
                    f"Generated {len(written)} SLURM script(s) in {src}, but the "
                    f"settings were not saved: {save_error}"
                ),
                "scripts": [{"name": n, "path": str(p)} for n, p in written.items()],
                "warnings": warnings,
            }
        ), 400
    lines = [
        f"Generated {len(written)} SLURM script(s) in {src}",
        f"HPC experiment path ({how}): {merged_cfg['hpc_experiment_path']}",
        *(f"Warning: {w}" for w in warnings),
    ]
    return jsonify(
        {
            "message": "\n".join(lines),
            "scripts": [{"name": n, "path": str(p)} for n, p in written.items()],
            "warnings": warnings,
        }
    )
