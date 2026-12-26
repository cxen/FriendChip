"""The segmentation preview, the correction of masks by hand, and the training on them.

The preview segments one frame through Omnipose at the page's settings and saves
nothing. A correction is saved as a training pair (`training_pairs`), and a training
makes a model of them (`model_training`), in a folder that no stage reads. A model is
used only once the user puts its path in the settings.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from flask import Blueprint, jsonify, request
from flask.typing import ResponseReturnValue

from friendchip.config.adapters import source_directory
from friendchip.webapp.blueprints._base import current_state, json_object
from friendchip.webapp.busy import webapp_busy
from friendchip.webapp.segmentation_sidecar import SidecarError, grey_picture, png_url
from friendchip.webapp.settings_patches import _pipeline_settings_patch

if TYPE_CHECKING:
    from friendchip.webapp.server import ServerState

bp = Blueprint("segmentation", __name__)

_NO_EXPERIMENT = "Open an experiment folder first."
_TRAINING = "A model is being trained. Wait for it to end, or stop it."


def _has_experiment(state: ServerState) -> bool:
    return state.config_path is not None and state.config_path.is_file()


@dataclass(frozen=True)
class _Asked:
    """The frame a request names, and the page's segmentation settings."""

    position: str
    channel: str
    frame: int | None
    segmentation: Mapping[str, Any]


def _asked(
    state: ServerState, payload: Mapping[str, Any], *, with_settings: bool = True
) -> tuple[_Asked | None, str, int]:
    """What ``payload`` asks for, or None with the reason and its HTTP status.

    The settings go through the save's own check, and only the segmentation ones are
    used: the rest is read from the saved config.
    """
    position, channel = payload.get("position"), payload.get("channel")
    if not (isinstance(position, str) and position):
        return None, "Pick a position to preview.", 400
    if not (isinstance(channel, str) and channel):
        return None, "Pick a channel to preview.", 400
    frame = payload.get("frame")
    if frame is not None and type(frame) is not int:
        return None, f"Frame {frame} is not a whole number.", 400
    settings = payload.get("settings") if with_settings else {}
    if not isinstance(settings, dict):
        return None, "The page sent no settings.", 400
    if not _has_experiment(state):
        return None, _NO_EXPERIMENT, 409
    if not with_settings:
        return _Asked(position, channel, frame, {}), "", 200
    patch, error = _pipeline_settings_patch(state.config, settings)
    if error or patch is None:
        return None, error or "The settings could not be read.", 400
    return _Asked(position, channel, frame, patch["segmentation"]), "", 200


@bp.route("/api/segmentation/preview", methods=["POST"])
def api_segmentation_preview() -> ResponseReturnValue:
    """One frame segmented at the page's settings, beside the saved mask.

    Nothing is written.
    """
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    asked, error, status = _asked(state, payload)
    if asked is None:
        return jsonify({"error": error}), status
    if state.model_training.running:
        return jsonify({"error": _TRAINING}), 409
    try:
        # A live run to the run guard while it works; an idle sidecar is none.
        with webapp_busy("segmentation preview"):
            status, answer = state.segmentation_sidecar.preview(
                state.config,
                {
                    "position": asked.position,
                    "channel": asked.channel,
                    "frame": asked.frame,
                    "segmentation": asked.segmentation,
                },
            )
    except SidecarError as exc:
        return jsonify({"error": str(exc)}), 503
    return jsonify(answer), status


@bp.route("/api/segmentation/frames", methods=["POST"])
def api_segmentation_frames() -> ResponseReturnValue:
    """The first and the last frame that a run reads of a channel at a position."""
    from friendchip.runners.segmentation import read_segmentation_frame

    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    asked, error, status = _asked(state, payload, with_settings=False)
    if asked is None:
        return jsonify({"error": error}), status
    try:
        read = read_segmentation_frame(state.config, asked.position, asked.channel)
    except ValueError as exc:  # a refusal, with its reason
        return jsonify({"error": str(exc)}), 409
    return jsonify({"first": read.span[0], "last": read.span[1]})


@bp.route("/api/segmentation/corrections")
def api_segmentation_corrections() -> ResponseReturnValue:
    """The saved corrections of the open experiment."""
    from friendchip.webapp.model_training import MIN_CORRECTIONS, role_of
    from friendchip.webapp.training_pairs import list_pairs

    state = current_state()
    if not _has_experiment(state):
        return jsonify(
            {"corrections": [], "unreadable": [], "minCorrections": MIN_CORRECTIONS}
        )
    root = Path(source_directory(state.config)).resolve()
    pairs, unreadable = list_pairs(root)
    return jsonify(
        {
            "corrections": [{**p.summary(), "role": role_of(p.channel)} for p in pairs],
            "unreadable": unreadable,
            "minCorrections": MIN_CORRECTIONS,
        }
    )


@bp.route("/api/segmentation/correction/open", methods=["POST"])
def api_segmentation_correction_open() -> ResponseReturnValue:
    """A frame to correct: from its saved mask, the preview, or a saved correction.

    Nothing is written.
    """
    from friendchip.webapp.training_pairs import (
        MIN_LOOSE_PIECE_PX,
        STARTS,
        encode_labels,
        open_correction,
        open_pair,
    )

    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    start = payload.get("start")
    if start not in (*STARTS, "correction"):
        return jsonify({"error": "The page did not say what to start from."}), 400
    asked, error, status = _asked(state, payload, with_settings=start != "correction")
    if asked is None:
        return jsonify({"error": error}), status
    if asked.frame is None:
        return jsonify({"error": "Pick a frame to correct."}), 400
    frame = (asked.position, asked.channel, asked.frame)
    try:
        if start == "correction":
            opened = open_pair(state.config, *frame)
        else:
            opened = open_correction(
                state.config,
                asked.segmentation,
                *frame,
                start=start,
                digest=payload.get("digest"),
            )
    except ValueError as exc:  # a refusal, with its reason
        return jsonify({"error": str(exc)}), 409
    height, width = opened.image.shape
    return jsonify(
        {
            "height": height,
            "width": width,
            "image": png_url(grey_picture(opened.image)),
            "labels": None if opened.labels is None else encode_labels(opened.labels),
            "links": sorted(opened.links),
            "digest": opened.digest,
            "saved": opened.saved,
            "minPiece": MIN_LOOSE_PIECE_PX,
            "rim": opened.rim,
        }
    )


def _links(value: Any) -> set[tuple[int, int]] | None:
    """The links a request holds, or None when they are not pairs of labels."""
    if not isinstance(value, list):
        return None
    links = set()
    for link in value:
        if not (isinstance(link, list) and [type(n) for n in link] == [int, int]):
            return None
        links.add((link[0], link[1]))
    return links


@bp.route("/api/segmentation/correction/save", methods=["POST"])
def api_segmentation_correction_save() -> ResponseReturnValue:
    """Save corrected labels as a training pair. No mask, setting or record of a stage
    is touched."""
    from friendchip.webapp.training_pairs import (
        STARTS,
        PairExists,
        encode_labels,
        save_correction,
    )

    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    asked, error, status = _asked(state, payload)
    if asked is None:
        return jsonify({"error": error}), status
    links = _links(payload.get("links"))
    digest, replaces = payload.get("digest"), payload.get("replaces")
    if (
        asked.frame is None
        or links is None
        or not isinstance(digest, str)
        or not (replaces is None or isinstance(replaces, str))
        or payload.get("start") not in (*STARTS, "correction")
    ):
        return jsonify({"error": "The page did not send a whole correction."}), 400
    try:
        pair, clean = save_correction(
            state.config,
            asked.segmentation,
            asked.position,
            asked.channel,
            asked.frame,
            labels=payload.get("labels"),
            links=links,
            start=payload["start"],
            digest=digest,
            replaces=replaces,
        )
    except PairExists as exc:
        return jsonify({"error": str(exc), "exists": exc.saved}), 409
    except ValueError as exc:  # a refusal, with its reason
        return jsonify({"error": str(exc)}), 409
    except OSError as exc:
        return jsonify({"error": f"The correction could not be saved: {exc}"}), 500
    return jsonify(
        {
            **pair.summary(),
            "folder": pair.directory.as_posix(),
            "labels": encode_labels(clean.labels),
            "links": sorted(clean.links),
            "piecesKept": clean.pieces_kept,
            "piecesDropped": clean.pieces_dropped,
            "linksDropped": clean.links_dropped,
        }
    )


@bp.route("/api/segmentation/correction/delete", methods=["POST"])
def api_segmentation_correction_delete() -> ResponseReturnValue:
    """Delete one saved correction; the page has asked."""
    from friendchip.webapp.training_pairs import delete_pair

    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    asked, error, status = _asked(state, payload, with_settings=False)
    if asked is None:
        return jsonify({"error": error}), status
    if asked.frame is None:
        return jsonify({"error": "Pick a correction to delete."}), 400
    try:
        delete_pair(state.config, asked.position, asked.channel, asked.frame)
    except ValueError as exc:  # a refusal, with its reason
        return jsonify({"error": str(exc)}), 409
    except OSError as exc:
        return jsonify({"error": f"The correction could not be deleted: {exc}"}), 500
    return jsonify({"deleted": True})


@bp.route("/api/segmentation/training")
def api_segmentation_training() -> ResponseReturnValue:
    """How far the training is, and the models trained in the open experiment."""
    from friendchip.webapp.model_training import list_models

    state = current_state()
    if not _has_experiment(state):
        return jsonify({"training": {"state": "idle"}, "models": []})
    root = Path(source_directory(state.config)).resolve()
    # The status first: a training that ends in between then shows with its model.
    training = state.model_training.status(root)
    return jsonify({"training": training, "models": list_models(root)})


@bp.route("/api/segmentation/training/picture")
def api_segmentation_training_picture() -> ResponseReturnValue:
    """A held-out frame of a model: corrected, by the built-in network, by the model."""
    from friendchip.webapp.model_training import model_picture

    state = current_state()
    if not _has_experiment(state):
        return jsonify({"error": _NO_EXPERIMENT}), 409
    root = Path(source_directory(state.config)).resolve()
    picture = model_picture(root, request.args.get("model", ""))
    if picture is None:
        return jsonify({"error": "This model has no picture."}), 404
    return jsonify({"picture": picture})


@bp.route("/api/segmentation/training/start", methods=["POST"])
def api_segmentation_training_start() -> ResponseReturnValue:
    """Train a model on the saved corrections of a role; refused while one trains."""
    from friendchip.webapp.model_training import ROLES

    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    role, settings = payload.get("role"), payload.get("settings")
    if role not in ROLES or not isinstance(settings, dict):
        return jsonify({"error": "The page did not say what to train."}), 400
    if not _has_experiment(state):
        return jsonify({"error": _NO_EXPERIMENT}), 409
    patch, error = _pipeline_settings_patch(state.config, settings)
    if error or patch is None:
        return jsonify({"error": error or "The settings could not be read."}), 400
    if not state.model_training.start(state.config, role, patch["segmentation"]):
        return jsonify({"error": _TRAINING}), 409
    return jsonify({"started": True})


@bp.route("/api/segmentation/training/stop", methods=["POST"])
def api_segmentation_training_stop() -> ResponseReturnValue:
    """Stop the training. Nothing of it is saved."""
    current_state().model_training.stop()
    return jsonify({"stopped": True})
