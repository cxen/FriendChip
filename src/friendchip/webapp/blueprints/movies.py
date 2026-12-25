"""Movies side-tool endpoints: settings, run/test, status, LIF frame probe."""

from __future__ import annotations

from pathlib import Path

from flask import Blueprint, jsonify
from flask.typing import ResponseReturnValue

from friendchip.config.store import apply_config_patch
from friendchip.runners._helpers import parse_colour, with_chambers
from friendchip.webapp import server as srv
from friendchip.webapp.blueprints._base import current_state, json_object
from friendchip.webapp.settings_patches import _movies_settings_patch

bp = Blueprint("movies", __name__)


@bp.route("/api/movies/run-status")
def api_movies_run_status() -> ResponseReturnValue:
    """How the current or last render is going."""
    return jsonify(srv._movies_run_status_payload(current_state()))


@bp.route("/api/movies/settings", methods=["POST"])
def api_movies_settings() -> ResponseReturnValue:
    """Save the Movies page; the answer names each value the save changed."""
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    adjusted: list[str] = []
    patch, error = _movies_settings_patch(state.config, payload, adjusted=adjusted)
    if error or patch is None:
        return jsonify({"error": error}), 400
    saved_path, save_error = srv.save_config_patch(state, patch)
    if save_error:
        return jsonify({"error": save_error}), 400
    # A value the save clamped, cut or replaced, with what was typed and what
    # was stored: in the message, and as a list the tab shows
    # under its heading, as Pipeline Settings shows its own.
    message = f"Saved movies settings to {saved_path}"
    if adjusted:
        message += ". Changed on save: " + "; ".join(adjusted)
    return jsonify(
        {
            "message": message,
            "adjusted": adjusted,
            "config": state.config,
        }
    )


@bp.route("/api/movies/colours", methods=["POST"])
def api_movies_colours() -> ResponseReturnValue:
    """Which of the page's colours the movies can read: ``{"readable": {c: bool}}``.

    The renderer's own parser answers (`parse_colour`), so the tab's check is
    its vocabulary, not the browser's, which also reads `oklch(...)`,
    `color(...)` and `inherit`: a colour only the browser read was saved white. A value that is not a string is left out of the answer.
    """
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    asked = payload.get("colours")
    colours = (
        [c for c in asked if isinstance(c, str)] if isinstance(asked, list) else []
    )
    return jsonify({"readable": {c: parse_colour(c) is not None for c in colours}})


@bp.route("/api/movies/run", methods=["POST"])
def api_movies_run() -> ResponseReturnValue:
    """Start rendering the movies; refused while a render is running."""
    status, result = srv._start_movies_run(current_state(), test=False)
    return jsonify(result), status


@bp.route("/api/movies/test", methods=["POST"])
def api_movies_test() -> ResponseReturnValue:
    """Start a short test render."""
    status, result = srv._start_movies_run(current_state(), test=True)
    return jsonify(result), status


@bp.route("/api/movies/lif-frame-count")
def api_movies_lif_frame_count() -> ResponseReturnValue:
    """How many frames the raw file holds, or ``null`` when it cannot be read."""
    from friendchip.config.adapters import image_source_directory
    from friendchip.runners.movies import _find_lif_position

    state = current_state()
    # The RAW image root, not the output root. `_find_lif_position` reads the
    # .lif itself, and on a staged experiment `source_directory` is the local
    # working copy while the acquisition stays at `image_source_directory` — so
    # the probe found nothing, returned n_frames: null, and the Movies tab's
    # range inputs were silently left blank. The movie runner
    # itself, and `blueprints/fs.py`'s raw-image probing, already resolve it
    # through this adapter; this was the one caller that did not.
    src_dir = image_source_directory(state.config)
    if not src_dir:
        return jsonify({"n_frames": None})
    mv_cfg = state.config.get("movies") or {}
    pos_list = mv_cfg.get("positions") or []
    probe_pos = str(pos_list[0]) if pos_list else "Pos01"
    try:
        result = _find_lif_position(Path(src_dir), probe_pos)
        n_frames = result[3] if result else None
    except Exception:  # noqa: BLE001 - besteffort
        n_frames = None
    return jsonify({"n_frames": n_frames})


@bp.route("/api/movies/preview", methods=["POST"])
def api_movies_preview() -> ResponseReturnValue:
    """One composited preview frame for the Movies tab, at the LIVE settings.

    POST, not GET, and it previews the posted settings rather than the saved
    config: the tab autosaves 600 ms after the last edit, so a preview of what is
    on disk would lag every drag by a beat and show the previous colour. The
    payload is exactly what `getMoviesSettings()` builds, run through
    `_movies_settings_patch` — the same validation door the save uses, so the
    preview cannot accept a value the save would reject — and applied to a COPY.
    Nothing here writes the config.
    """
    import base64

    from friendchip.runners.movies import PREVIEW_MAX_SIDE, preview_frame

    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    pos_name = str(payload.get("position") or "").strip()
    if not pos_name or ".." in pos_name or "/" in pos_name or "\\" in pos_name:
        return jsonify({"error": "Expected a position name"}), 400

    config = state.config
    settings = payload.get("settings")
    if isinstance(settings, dict):
        patch, error = _movies_settings_patch(config, settings)
        if error or patch is None:
            return jsonify({"error": error or "Invalid movies settings"}), 400
        config = apply_config_patch(config, patch)

    max_side = payload.get("maxSide")
    side = PREVIEW_MAX_SIDE
    if isinstance(max_side, (int, float)):
        side = max(128, min(1024, int(max_side)))

    try:
        # No frame is chosen here: `preview_frame` takes the middle of the range
        # the selected channels share. The panel asks what the COLOURS look like,
        # and a frame picker is a control someone has to operate before it answers.
        preview = preview_frame(config, pos_name, max_side=side)
    except ValueError as exc:
        # A refusal with a stated reason, never a blank panel: "no preview" is
        # information, and which channel is missing is the information.
        return jsonify({"error": str(exc)}), 409
    except Exception as exc:  # noqa: BLE001 - http500
        return jsonify({"error": str(exc)}), 500

    try:
        import cv2

        # JPEG, not PNG: 4.6 ms against 57.4 ms and a tenth of the bytes at 1024 px
        # (measured 2026-09-18 for the live preview). A preview has no reason
        # to be lossless; the crop tab's PNG is right for ITS job, which is drawing
        # rects.
        ok, buf = cv2.imencode(
            ".jpg", preview.image_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 88]
        )
        if not ok:
            return jsonify({"error": "Could not encode the preview"}), 500
        data = base64.b64encode(buf.tobytes()).decode("ascii")
    except Exception as exc:  # noqa: BLE001 - http500
        return jsonify({"error": str(exc)}), 500

    return jsonify(
        {
            "image": f"data:image/jpeg;base64,{data}",
            # Which frame it is, as provenance — not as a control.
            "frame": preview.frame_number,
            # What `_resolve_active_channels` actually decided, effective colours and
            # all — so the panel can show the phase-off default and the metadata
            # preset instead of the user having to render a movie to discover them.
            "channels": [
                {
                    "name": ch,
                    "colour": paint.colour,
                    "natural": paint.natural,
                    "paint": paint.mode,
                }
                for ch, paint in preview.channels
            ],
            "notes": list(preview.notes),
            # This frame's raw counts per fluorescence channel (after the channel's
            # blur), so a display range can be typed in the units it is set in. For a
            # channel painted per cell, its cells' readings above `background` instead,
            # and how many cells have none.
            "counts": [
                {
                    "name": c.channel,
                    "p1": round(c.p1, 1),
                    "median": round(c.median, 1),
                    "p99_9": round(c.p99_9, 1),
                    "background": c.background,
                    "unread": c.unread,
                }
                for c in preview.counts
            ],
            # Each fluorescence channel with a range: the experiment-wide readings the
            # movie's range is set against, as a histogram (`edges` log-spaced over the
            # positive readings, `bins` the count in each; `nonpositive` the readings at
            # or below 0), and the counts the range maps (`min`, `max`; for a range in
            # percentiles what they resolved to, null with a `reason` when they did not).
            # The same resolution the run makes.
            "ranges": [
                {
                    "name": r.channel,
                    "unit": r.unit,
                    "paint": r.mode,
                    "background": r.background,
                    "percentiles": list(r.percentiles) if r.percentiles else None,
                    "min": r.counts[0] if r.counts else None,
                    "max": r.counts[1] if r.counts else None,
                    "readings": r.readings,
                    "nonpositive": r.nonpositive,
                    "sampled": r.sampled,
                    "reason": r.reason,
                    "edges": list(r.edges),
                    "bins": list(r.bins),
                    # the reading at every 0.1 %: a dragged line's percentile
                    "quantiles": list(r.quantiles),
                }
                for r in preview.ranges
            ],
        }
    )


@bp.route("/api/movies/preview-positions")
def api_movies_preview_positions() -> ResponseReturnValue:
    """Position NAMES the preview can draw — the movie's own selection, else all.

    Names, not records: `_positions_for_crop` returns the crop tab's per-position
    dicts (rects, image URL, …), and returning those made the <option> values read
    `[object Object]`, which the server then dutifully reported as a position with
    no images. Whatever this returns is put straight into an option value, so it
    has to be the string the runner resolves.
    """
    state = current_state()
    mv_cfg = state.config.get("movies") or {}
    chosen = [str(p).strip() for p in (mv_cfg.get("positions") or []) if str(p).strip()]
    entries = [
        entry
        for entry in srv._positions_for_crop(state.config)
        if isinstance(entry, dict) and entry.get("name")
    ]
    available = [str(entry["name"]) for entry in entries]
    # A chamber's option shows its label (Pos04-01); its value stays the name the
    # runner reads. The movie's own list expands an image into its
    # chambers, as the run does.
    labels = {str(e["name"]): str(e.get("label") or e["name"]) for e in entries}
    chosen = with_chambers(state.config, chosen) if chosen else []
    return jsonify(
        {"positions": chosen or available, "all": available, "labels": labels}
    )
