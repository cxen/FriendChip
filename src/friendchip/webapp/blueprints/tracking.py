"""Tracking-viewer read endpoints (datasets, frames, tracks, cells, frame PNG)."""

from __future__ import annotations

from flask import Blueprint, Response, jsonify, request
from flask.typing import ResponseReturnValue

from friendchip.webapp import server as srv
from friendchip.webapp.blueprints._base import current_state

bp = Blueprint("tracking", __name__)


@bp.route("/api/tracking/state")
def api_tracking_state() -> ResponseReturnValue:
    """The tracked series found on disk; ``rescan=1`` looks again."""
    state = current_state()
    # `?rescan=1` is what the viewer's Scan button sends. Without it this
    # endpoint returned the cached walk, so Scan could not discover a position
    # tracked since the server started.
    rescan = str(request.args.get("rescan") or "").strip() not in ("", "0", "false")
    ts = srv._get_tracking_state(state, rescan=rescan)
    if ts is None:
        src = srv._source_dir_from_config(state.config)
        msg = (
            "No tracking data found in Tracking/ directory."
            if src
            else "Select an experiment source directory first."
        )
        return jsonify({"datasets": [], "message": msg})
    return jsonify(ts.datasets_payload())


@bp.route("/api/tracking/select")
def api_tracking_select() -> ResponseReturnValue:
    """Load one tracked series, so its frames answer at once."""
    dataset_id = request.args.get("dataset_id", "")
    ts = srv._get_tracking_state(current_state())
    if ts is None:
        return jsonify({"error": "No tracking data available."}), 404
    try:
        return jsonify(ts.preload_dataset(dataset_id))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:  # noqa: BLE001 - http500
        return jsonify({"error": str(exc)}), 500


@bp.route("/api/tracking/frame_rows")
def api_tracking_frame_rows() -> ResponseReturnValue:
    """The lineage-table rows of one frame."""
    dataset_id = request.args.get("dataset_id", "")
    frame = int(request.args.get("frame", "0") or 0)
    ts = srv._get_tracking_state(current_state())
    if ts is None:
        return jsonify({"error": "No tracking data."}), 404
    try:
        return jsonify(ts.plane_rows_payload(dataset_id, frame))
    except Exception as exc:  # noqa: BLE001 - http500
        return jsonify({"error": str(exc)}), 500


@bp.route("/api/tracking/track")
def api_tracking_track() -> ResponseReturnValue:
    """The details of one track."""
    dataset_id = request.args.get("dataset_id", "")
    raw_tid = request.args.get("track_id", "0") or "0"
    track_id = int(float(raw_tid))
    channel = request.args.get("channel", "")
    ts = srv._get_tracking_state(current_state())
    if ts is None:
        return jsonify({"error": "No tracking data."}), 404
    try:
        return jsonify(ts.track_detail_payload(dataset_id, track_id, channel))
    except Exception as exc:  # noqa: BLE001 - http500
        return jsonify({"error": str(exc)}), 500


@bp.route("/api/tracking/cell")
def api_tracking_cell() -> ResponseReturnValue:
    """The cell under one pixel of a frame."""
    dataset_id = request.args.get("dataset_id", "")
    frame = int(request.args.get("frame", "0") or 0)
    x = int(request.args.get("x", "0") or 0)
    y = int(request.args.get("y", "0") or 0)
    ts = srv._get_tracking_state(current_state())
    if ts is None:
        return jsonify({"error": "No tracking data."}), 404
    try:
        return jsonify(ts.pixel_payload(dataset_id, frame, x, y))
    except Exception as exc:  # noqa: BLE001 - http500
        return jsonify({"error": str(exc)}), 500


@bp.route("/api/tracking/lineage_tree")
def api_tracking_lineage_tree() -> ResponseReturnValue:
    """The family tree of one track or, with none named, of the whole series."""
    dataset_id = request.args.get("dataset_id", "")
    raw_tid = request.args.get("track_id", "")
    track_id = int(float(raw_tid)) if raw_tid else None
    ts = srv._get_tracking_state(current_state())
    if ts is None:
        return jsonify({"error": "No tracking data."}), 404
    try:
        return jsonify(ts.lineage_tree(dataset_id, track_id))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:  # noqa: BLE001 - http500
        return jsonify({"error": str(exc)}), 500


@bp.route("/api/tracking/frame.png")
def api_tracking_frame_png() -> ResponseReturnValue:
    """One frame of a tracked series, drawn as a PNG."""
    from friendchip.webapp.tracking_view import (
        _bounded_int,
        _query_flag,
        render_viewer_png,
    )

    dataset_id = request.args.get("dataset_id", "")
    ts = srv._get_tracking_state(current_state())
    if ts is None:
        return "No tracking data.", 404
    try:
        dataset = ts.dataset(dataset_id)
        frame = _bounded_int(request.args.get("frame", "0"), 0, dataset.frames - 1)
        raw_tid = request.args.get("track_id", "")
        track_id = int(float(raw_tid)) if raw_tid else None
        png = render_viewer_png(
            ts,
            dataset_id,
            frame,
            track_id=track_id,
            fill_mode=request.args.get("fill_mode", "growth"),
            show_image=_query_flag(request.args.get("show_image", "1")),
            mask_fill=_query_flag(request.args.get("mask_fill", "1")),
            mask_borders=_query_flag(request.args.get("mask_borders", "1")),
            daughter_tracks=_query_flag(request.args.get("daughter_tracks", "1")),
            lineage_tracks=_query_flag(request.args.get("lineage_tracks", "0")),
            alpha=float(request.args.get("alpha", "0.35") or "0.35"),
            selected_channel=request.args.get("selected_channel", ""),
            show_centroids=_query_flag(request.args.get("show_centroids", "0")),
        )
        return Response(png, mimetype="image/png")
    except ValueError as exc:
        return str(exc), 404
    except Exception as exc:  # noqa: BLE001 - http500
        return str(exc), 500
