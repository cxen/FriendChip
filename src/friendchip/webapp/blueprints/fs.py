"""Filesystem browsing and microscopy-file inspection endpoints."""

from __future__ import annotations

from pathlib import Path

from flask import Blueprint, jsonify, request
from flask.typing import ResponseReturnValue

from friendchip.inspect import (
    detected_pixel_size_um,
    inspect_file,
    read_physical_pixel_sizes_per_channel,
)
from friendchip.runners._helpers import _resolve_choice
from friendchip.webapp import server as srv
from friendchip.webapp.blueprints._base import current_state

bp = Blueprint("fs", __name__)


def _validate_file_in_source(state: srv.ServerState, raw_file: str) -> str:
    """Return error string if raw_file resolves outside the experiment's directories.

    Plural, because "Work locally" staging gives an experiment two roots: the
    working directory it writes to, and the origin the raw acquisition never
    left. Checking only the former rejected the experiment's OWN image the
    moment it was staged, breaking /api/inspect and /api/pixel-size. Both roots
    are still an explicit allow-list — this widens the boundary by exactly one
    directory the config itself names, not to the filesystem.
    """
    from friendchip.config.adapters import origin_directory

    source_dir = srv._source_dir_from_config(state.config)
    origin_raw = origin_directory(state.config)
    origin = Path(origin_raw).expanduser().resolve() if origin_raw else None
    if source_dir is None:
        # No experiment configured yet — only allow known microscopy file types so
        # that arbitrary filesystem paths cannot be read via /api/inspect or /api/pixel-size.
        from friendchip.io.discovery import MICROSCOPY_EXTENSIONS

        if not any(raw_file.lower().endswith(ext) for ext in MICROSCOPY_EXTENSIONS):
            return "File type not permitted before an experiment source directory is configured"
        return ""
    try:
        resolved = Path(raw_file).expanduser().resolve()
        roots = [source_dir.resolve()] + ([origin] if origin else [])
        if not any(resolved.is_relative_to(root) for root in roots):
            return "File is outside the experiment source directory"
    except (ValueError, OSError):
        return "Invalid file path"
    return ""


@bp.route("/api/filesystem")
def api_filesystem() -> ResponseReturnValue:
    """The folders inside ``path``, for the directory picker; over SSH, only inside the
    home folder.
    """
    state = current_state()
    raw_path = request.args.get("path", "")
    return jsonify(
        srv._directory_listing(
            raw_path or None, restrict_to_home=state.restrict_filesystem
        )
    )


@bp.route("/api/inspect")
def api_inspect() -> ResponseReturnValue:
    """The metadata of one raw file, read without exporting it."""
    state = current_state()
    raw_file = request.args.get("file", "")
    if not raw_file:
        return jsonify({"error": "Missing required query parameter: file"}), 400
    err = _validate_file_in_source(state, raw_file)
    if err:
        return jsonify({"error": err}), 403
    raw_position = request.args.get("position", "")
    position: int | None = None
    if raw_position:
        try:
            position = int(raw_position)
        except ValueError:
            return jsonify({"error": "position must be an integer"}), 400
    full_xml = request.args.get("full_xml", "0") in ("1", "true", "yes")
    engine = _resolve_choice(
        request.args.get("engine", "auto"),
        ("auto", "bioio", "nd2"),
        "auto",
        setting="inspect engine",
    )
    result = inspect_file(raw_file, position=position, full_xml=full_xml, engine=engine)
    return jsonify(result)


@bp.route("/api/pixel-size")
def api_pixel_size() -> ResponseReturnValue:
    """The pixel size a raw file states; with no ``file``, the experiment's first one."""
    state = current_state()
    raw_file = request.args.get("file", "")
    if not raw_file:
        from friendchip.config.adapters import image_source_directory
        from friendchip.io.discovery import list_microscopy_input_files

        # The raw image, so the IMAGE directory (the origin when staged).
        raw_dir = image_source_directory(state.config)
        image_dir = Path(raw_dir).expanduser() if raw_dir else None
        files = list_microscopy_input_files(image_dir) if image_dir else []
        if files:
            raw_file = files[0]["path"]
        else:
            return jsonify(
                {"channels": {}, "error": "No microscopy file in source directory"}
            ), 404
    err = _validate_file_in_source(state, raw_file)
    if err:
        return jsonify({"error": err}), 403
    result = read_physical_pixel_sizes_per_channel(raw_file)
    # The one value the config stores (schema 12), chosen here so the
    # webapp and `configure` agree; the per-channel reading stays for display.
    size, note = detected_pixel_size_um(result)
    return jsonify({**result, "pixel_size_um": size, "note": note})
