"""Bio2TIFF endpoints: file discovery, progress, and the [INV-10] single-run guard."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from flask import Blueprint, jsonify
from flask.typing import ResponseReturnValue

from friendchip.config.store import apply_config_patch
from friendchip.webapp import server as srv
from friendchip.webapp.blueprints._base import current_state, json_object
from friendchip.webapp.channel_table import (
    channel_edit_patch,
    channel_rows,
    channel_scan_patch,
)
from friendchip.webapp.tiff_import import preview_tiff_import, run_tiff_import

bp = Blueprint("bio2tiff", __name__)


@bp.route("/api/bio2tiff/files")
def api_bio2tiff_files() -> ResponseReturnValue:
    """The raw files in the image folder."""
    from friendchip.config.adapters import image_source_directory
    from friendchip.io.discovery import list_microscopy_input_files

    state = current_state()
    # The raw images, so the IMAGE directory — under "Work locally" staging they
    # stay at the origin and this listed the (empty) working directory instead,
    # reporting "0 source file(s)" for an experiment that has one.
    raw = image_source_directory(state.config)
    image_dir = Path(raw).expanduser() if raw else None
    files = list_microscopy_input_files(image_dir) if image_dir else []
    return jsonify({"files": files})


@bp.route("/api/bio2tiff/progress")
def api_bio2tiff_progress() -> ResponseReturnValue:
    """How much of the selected export is on disk."""
    return jsonify(srv._bio2tiff_progress(current_state().config))


@bp.route("/api/bio2tiff/run-status")
def api_bio2tiff_run_status() -> ResponseReturnValue:
    """How the current or last export is going."""
    return jsonify(srv._bio2tiff_run_status_payload(current_state()))


@bp.route("/api/bio2tiff/discover", methods=["POST"])
def api_bio2tiff_discover() -> ResponseReturnValue:
    """Scan the raw files and answer with what they hold; nothing is saved."""
    from friendchip.runners.bio2tiff import discover_bio2tiff_inputs

    return jsonify(discover_bio2tiff_inputs(current_state().config))


@bp.route("/api/bio2tiff/selection", methods=["POST"])
def api_bio2tiff_selection() -> ResponseReturnValue:
    """Save the positions and frames to export and, after a scan, the channels it found."""
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    patch, error = srv._bio2tiff_selection_patch(state.config, payload)
    if error or patch is None:
        return jsonify({"error": error}), 400
    # A scan's save: the channel table's rows and what the scan selects.
    scanned = payload.get("scannedRawChannels")
    if isinstance(scanned, list):
        patch = apply_config_patch(patch, channel_scan_patch(state.config, scanned))
    saved_path, save_error = srv.save_config_patch(
        state, patch, base=srv._clear_bio2tiff_group_state(state.config)
    )
    if save_error:
        return jsonify({"error": save_error}), 400
    return jsonify(
        {
            "message": f"Saved Bio2TIFF ranges to {saved_path}",
            "config": state.config,
        }
    )


@bp.route("/api/bio2tiff/channels", methods=["GET"])
def api_bio2tiff_channels() -> ResponseReturnValue:
    """The rows of the channel table: each raw channel, its name and whether it is
    exported.
    """
    return jsonify(channel_rows(current_state().config))


@bp.route("/api/bio2tiff/channels", methods=["POST"])
def api_bio2tiff_channels_edit() -> ResponseReturnValue:
    """Save the edited rows of the channel table."""
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    patch, error = channel_edit_patch(state.config, payload.get("edits"))
    if error or patch is None:
        return jsonify({"error": error}), 400
    saved_path, save_error = srv.save_config_patch(state, patch)
    if save_error:
        return jsonify({"error": save_error}), 400
    return jsonify(
        {
            "message": f"Saved channels to {saved_path}",
            "config": state.config,
            "channels": channel_rows(state.config),
        }
    )


@bp.route("/api/bio2tiff/test", methods=["POST"])
def api_bio2tiff_test() -> ResponseReturnValue:
    """Start a test export with the page's unsaved edits; nothing is saved."""
    # The page's pending edits arrive in the body: a test run saves nothing.
    page, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    status, result = srv._start_bio2tiff_run(current_state(), test=True, page=page)
    return jsonify(result), status


@bp.route("/api/bio2tiff/run", methods=["POST"])
def api_bio2tiff_run() -> ResponseReturnValue:
    """Start the export; refused while one is running."""
    status, result = srv._start_bio2tiff_run(current_state(), test=False)
    return jsonify(result), status


@bp.route("/api/bio2tiff/import/preview", methods=["POST"])
def api_bio2tiff_import_preview() -> ResponseReturnValue:
    """Map the form's folder of TIFFs and answer the mapping; nothing is written."""
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    status, result = preview_tiff_import(current_state(), payload)
    return jsonify(result), status


@bp.route("/api/bio2tiff/import", methods=["POST"])
def api_bio2tiff_import() -> ResponseReturnValue:
    """Import the mapping that was previewed and start the export."""
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    status, result = run_tiff_import(current_state(), payload)
    return jsonify(result), status


@bp.route("/api/bio2tiff/apply-defaults", methods=["POST"])
def api_bio2tiff_apply_defaults() -> ResponseReturnValue:
    """Scan the raw files and save a selection of everything found."""
    from friendchip.runners.bio2tiff import discover_bio2tiff_inputs

    state = current_state()
    discovery = discover_bio2tiff_inputs(state.config)
    patch = discovery.get("patch")
    if not isinstance(patch, Mapping):
        return jsonify(discovery), 400
    saved_path, error = srv.save_config_patch(state, patch)
    if error:
        return jsonify({"error": error, "discovery": discovery}), 400
    return jsonify(
        {
            "message": f"Saved Bio2TIFF defaults to {saved_path}",
            "discovery": discovery,
            "config": state.config,
        }
    )
