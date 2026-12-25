"""Crop/stabilisation endpoints, including the [INV-06] overlap rejection."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

from flask import Blueprint, Response, jsonify
from flask.typing import ResponseReturnValue

from friendchip.config.roi_import import coerce_rect, rect_outside_frame
from friendchip.image.rotation import ROTATION_KEY, fit_columns, rotation_refusal
from friendchip.runners._helpers import (
    CHAMBER_NUMBER_BASE,
    MAX_CHAMBERS_PER_IMAGE,
    _parse_position_index,
    _rects_overlap,
    _rotation_from_config,
    chamber_name,
    chamber_source,
    chambered_images,
    display_position,
    restore_export_contrast,
    source_position,
)
from friendchip.webapp import server as srv
from friendchip.webapp.blueprints._base import current_state, json_object

bp = Blueprint("crop", __name__)


@bp.route("/api/crop/positions")
def api_crop_positions() -> ResponseReturnValue:
    """The positions to draw rectangles on, with those already saved."""
    return jsonify({"positions": srv._positions_for_crop(current_state().config)})


@bp.route("/api/crop/progress")
def api_crop_progress() -> ResponseReturnValue:
    """How many positions have their rectangles."""
    return jsonify(srv._crop_progress(current_state().config))


@bp.route("/api/crop/image/<pos_name>")
def api_crop_image(pos_name: str) -> ResponseReturnValue:
    """A sample image of one position, as a PNG; a chamber shows the image it is cut
    from.

    Args:
        pos_name: The position or chamber.
    """
    tiff_root = srv._tiff_root(current_state().config)
    if tiff_root is None:
        return "No sample image", 404
    # Lexical check avoids resolve() filesystem calls that can fail on network mounts.
    # Flask URL routing already prevents slashes; guard against traversal sequences too.
    if not pos_name or ".." in pos_name or "/" in pos_name or "\\" in pos_name:
        return "Forbidden", 403
    # A chamber shows its image.
    image = srv._find_sample_image_in_tiff_root(
        tiff_root, source_position(current_state().config, pos_name)
    )
    if image is None:
        return "No sample image", 404
    try:
        # The image's turn: the page draws on the frame the stages read.
        rotation = srv._shown_rotation(
            current_state().config, source_position(current_state().config, pos_name)
        )
        resp = Response(srv._normalize_for_png(image, rotation), mimetype="image/png")
        # The client URL carries a ?t= token that changes whenever the positions
        # list is reloaded (the only point the source TIFF can change in-app), so
        # the browser can safely cache the preview and reuse it across position
        # navigation instead of re-fetching over SMB on every revisit.
        resp.headers["Cache-Control"] = "private, max-age=300"
        return resp
    except Exception as exc:  # noqa: BLE001 - http500
        return str(exc), 500


@bp.route("/api/crop/detect", methods=["POST"])
def api_crop_detect() -> ResponseReturnValue:
    """Detect the stabilisation ROI (bright label) near a clicked point.

    Click-to-seed: the browser sends the position and the clicked image-pixel
    ``(x, y)``; the server returns the bright-blob bbox around it. Crop ROIs are
    placed client-side (a chamber-sized box), so this endpoint is stab-only.
    """
    payload, refused = json_object()
    if refused:
        return refused, 400
    name = payload.get("name")
    x = payload.get("x")
    y = payload.get("y")
    if (
        not isinstance(name, str)
        or not isinstance(x, (int, float))
        or not isinstance(y, (int, float))
    ):
        return "Expected name, x, y", 400
    if ".." in name or "/" in name or "\\" in name:
        return "Forbidden", 403
    tiff_root = srv._tiff_root(current_state().config)
    if tiff_root is None:
        return "No sample image", 404
    image = srv._find_sample_image_in_tiff_root(
        tiff_root, source_position(current_state().config, name)
    )
    if image is None:
        return "No sample image", 404
    try:
        rect = srv._detect_bright_rect(
            image,
            float(x),
            float(y),
            restore_contrast=restore_export_contrast(
                current_state().config, tiff_root, name, image.parent.name
            ),
            rotation_deg=srv._shown_rotation(current_state().config, name),
        )
    except Exception as exc:  # noqa: BLE001 - http500
        return str(exc), 500
    if rect is None:
        return jsonify(
            {"rect": None, "message": "No bright feature near the click"}
        ), 200
    return jsonify({"rect": rect}), 200


@bp.route("/api/crop/seed", methods=["POST"])
def api_crop_seed() -> ResponseReturnValue:
    """Seed the UNLABELLED positions' rects from the ones already drawn by hand.

    Twenty positions is twenty hand-draws of the same chip, and these rects are
    the one thing in an experiment nothing can regenerate. This builds a
    row-profile template from the positions that already carry both rects,
    locates the label band on each position that carries neither, and returns
    **proposals** — it saves nothing and patches no config.

    Review is the design, not a caveat: the measured error is 0.58 µm median over
    150 hand-labelled positions, but the obvious per-position confidence score
    does not predict the outliers (rho = +0.01, p = 0.91), so there is no
    threshold at which "seed everything and proceed" would be safe. See
    `friendchip.roi_template` for the method and its known failure mode.
    """
    from friendchip import roi_template

    state = current_state()
    tiff_root = srv._tiff_root(state.config)
    if tiff_root is None:
        return "No sample images", 404

    labelled: list[tuple[str, list[int], list[int]]] = []
    unlabelled: list[str] = []
    skipped: list[dict[str, str]] = []
    for entry in srv._positions_for_crop(state.config):
        name = entry.get("name")
        if not isinstance(name, str):
            continue
        # Key names are `_positions_for_crop`'s, camelCase for the browser.
        crop, stab = entry.get("croppingRect"), entry.get("stabilizationRect")
        # A chamber is neither a sample nor a target: the template
        # places ONE crop per image, so it would propose the same crop for every
        # chamber of an image, and a chamber's crop is not where the image's is.
        if entry.get("chamber") is not None:
            if not (crop and stab):
                skipped.append(
                    {
                        "name": name,
                        "reason": (
                            f"{entry.get('label') or name} is a chamber: draw it by hand"
                        ),
                    }
                )
            continue
        if crop and stab:
            labelled.append((name, list(stab), list(crop)))
        else:
            unlabelled.append(name)

    if len(labelled) < roi_template.MIN_LABELLED_POSITIONS:
        return jsonify(
            {
                "proposals": [],
                "skipped": skipped,
                "message": (
                    f"Draw at least {roi_template.MIN_LABELLED_POSITIONS} positions by "
                    f"hand first ({len(labelled)} so far). A template from fewer can be "
                    "less accurate than none."
                ),
            }
        ), 200
    if not unlabelled:
        return jsonify(
            {
                "proposals": [],
                "skipped": skipped,
                "message": "Every position already has both rectangles.",
            }
        ), 200

    try:
        return _seed_from(state.config, tiff_root, labelled, unlabelled, skipped)
    except ValueError as exc:
        # A config value its reader refuses (a quoted
        # acquisition.fluorescence_is_expression) or an export record mixing raw
        # and stretched frames: said, not a bare 500.
        return jsonify(
            {
                "proposals": [],
                "skipped": skipped,
                "message": f"Could not seed: {exc}",
            }
        ), 400


def _seed_from(
    config: Mapping[str, Any],
    tiff_root: Path,
    labelled: list[tuple[str, list[int], list[int]]],
    unlabelled: list[str],
    skipped: list[dict[str, str]],
) -> ResponseReturnValue:
    """`api_crop_seed` past its checks: the template, then the proposals.

    Args:
        config: The experiment's config.
        tiff_root: The experiment's TIFF root.
        labelled: Each hand-drawn position, with its stabilisation and crop.
        unlabelled: The positions to propose rectangles for.
        skipped: The skips so far, appended to.

    Raises:
        ValueError: A config value or export record the frames' contrast reader
            refuses (`restore_export_contrast`).
    """
    from friendchip import roi_template

    samples = []
    offset_rows = []
    for name, stab, crop in labelled:
        profile = srv._position_row_profile(tiff_root, name, config)
        if profile is None:
            skipped.append({"name": name, "reason": "no readable frame"})
            continue
        samples.append((profile, (stab[1] + stab[3]) / 2.0, len(profile)))
        offset_rows.append((stab, crop, len(profile)))

    template = roi_template.build_template(samples)
    offsets = roi_template.band_to_crop_offsets(offset_rows)
    if template is None or offsets is None:
        return jsonify(
            {
                "proposals": [],
                "skipped": skipped,
                "message": "Could not read enough labelled positions to build a template.",
            }
        ), 200

    proposals = []
    for name in unlabelled:
        profile = srv._position_row_profile(tiff_root, name, config)
        shape = srv._position_frame_shape(tiff_root, source_position(config, name))
        if profile is None or shape is None:
            skipped.append({"name": name, "reason": "no readable frame"})
            continue
        height, width = shape
        centre, flipped = roi_template.locate_band(template, profile, height)
        stab, crop = roi_template.propose_rects(
            centre, flipped, offsets, width=width, height=height
        )
        # On a turned image the strip is pulled in off the empty
        # corners, and a crop reaching one is not proposed.
        rotation = srv._shown_rotation(config, name)
        if rotation:
            fitted = fit_columns(stab, rotation, shape)
            if fitted is None or rect_outside_frame(crop, shape, rotation):
                skipped.append(
                    {
                        "name": name,
                        "reason": "proposed rectangles reach the corners the turn leaves empty",
                    }
                )
                continue
            stab = fitted
        # [INV-06]: never hand back a pair the save endpoint would refuse.
        if _rects_overlap(crop, stab):
            skipped.append({"name": name, "reason": "proposed rectangles overlap"})
            continue
        # `propose_rects` clamps into the frame, so a rect the chip geometry put
        # outside it arrives as a sliver against an edge and looks like an answer.
        # Say it did not fit instead: a 41-px "chamber" pinned to the bottom row
        # is what a wrong crop side looked like on 20260820/Pos20.
        if crop[3] - crop[1] < offsets[2] - 1 or stab[3] - stab[1] < offsets[0] - 1:
            skipped.append(
                {
                    "name": name,
                    "reason": "proposed rectangles fall outside the frame",
                }
            )
            continue
        proposals.append(
            {
                "name": name,
                "crop": crop,
                "stabilization": stab,
                "flipped": bool(flipped),
            }
        )

    return jsonify(
        {
            "proposals": proposals,
            "skipped": skipped,
            "n_labelled": template.n_samples,
            "message": (
                f"Seeded {len(proposals)} position(s) from {template.n_samples} "
                f"hand-drawn one(s). Check each before saving."
            ),
        }
    ), 200


@bp.route("/api/crop/save", methods=["POST"])
def api_crop_save() -> ResponseReturnValue:
    """Save one position's crop and stabilisation rectangles; refused when the two
    overlap.
    """
    state = current_state()
    payload, refused = json_object()
    if refused:
        return refused, 400
    name = payload.get("name")
    crop = payload.get("crop")
    stabilization = payload.get("stabilization")
    crop_rect = coerce_rect(crop)
    stab_rect = coerce_rect(stabilization)
    if not isinstance(name, str) or crop_rect is None or stab_rect is None:
        return "Expected name, crop, and stabilization", 400
    if _rects_overlap(crop_rect, stab_rect):
        return "Crop and stabilisation rectangles must not overlap", 400
    # The chamber checks read the config the save patches: one hold of the lock,
    # so an Add / Remove chamber cannot land between them.
    with state.config_lock:
        return _save_rects(state, payload, name, crop_rect, stab_rect)


def _save_rects(
    state: Any,
    payload: Mapping[str, Any],
    name: str,
    crop_rect: list[int],
    stab_rect: list[int],
) -> ResponseReturnValue:
    """`/api/crop/save` past its payload checks, under ``state.config_lock``."""
    tiff_root = srv._tiff_root(state.config)
    refusal = _chamber_save_refusal(state.config, tiff_root, name, crop_rect)
    if refusal:
        return refusal, 400
    # Only the frame's own size can bound a rect; with no exported frame to
    # measure, say so rather than guess or refuse. A chamber is
    # bounded by its image's frame.
    image_name = source_position(state.config, name)
    shape = (
        srv._position_frame_shape(tiff_root, image_name)
        if tiff_root is not None
        else None
    )
    try:
        rotation = _rotation_from_config(state.config, name)
    except ValueError as exc:
        return f"{exc}: set the rotation again before saving rectangles", 400
    if shape is not None:
        for label, rect in (("Crop", crop_rect), ("Stabilisation", stab_rect)):
            if rect_outside_frame(rect, shape, rotation):
                turned = (
                    f" turned by {rotation:g} degrees: it reaches a corner the turn "
                    "leaves empty"
                    if rotation
                    else ""
                )
                return (
                    f"{label} rectangle {rect} falls outside the {shape[1]}x{shape[0]} "
                    f"(width x height) frame of {display_position(state.config, name)}"
                    f"{turned}",
                    400,
                )
    entry = {"cropping_rect": crop_rect, "stabilization_rect": stab_rect}
    # The frame the rect was drawn on. The page sends the frame it
    # shows; an older client sends none, and the sample image the page would have
    # shown stands in. Imported / seeded proposals record no frame until saved.
    frame = payload.get("frame")
    if isinstance(frame, bool) or not isinstance(frame, int):
        sample = (
            srv._find_sample_image_in_tiff_root(tiff_root, image_name)
            if tiff_root is not None
            else None
        )
        frame = srv._frame_number_from_name(sample) if sample is not None else None
    # Always written: a re-save that cannot name its frame must not leave the
    # previous rect's frame standing beside the new rect (null = unrecorded).
    entry["cropping_rect_frame"] = frame if frame is not None and frame >= 0 else None
    # A deep merge ([INV-08]): a chamber's `source` stays as it was.
    patch = {"crop_stabilisation": {"positions": {name: entry}}}
    saved_path, error = srv.save_config_patch(state, patch)
    if error:
        return error, 400
    note = (
        ""
        if shape is not None
        else " (no exported frame to measure: rectangles not checked against the frame size)"
    )
    shown = display_position(state.config, name)
    # The saved config rides the answer, so the page's copy (Advanced JSON,
    # Pipeline Settings) follows the save without a reload. A
    # refusal above stays plain text.
    return jsonify(
        {
            "message": f"Saved rectangles for {shown} to {saved_path}{note}",
            "config": state.config,
        }
    ), 200


@bp.route("/api/crop/rotation", methods=["POST"])
def api_crop_rotation() -> ResponseReturnValue:
    """Turn an exported image (or, with ``all``, every one) by an angle.

    Payload ``{"image": "PosNN", "rotation_deg": float, "all": bool}``. Written to
    ``crop_stabilisation.image_rotation_deg`` under the IMAGE: its chambers turn
    with it. The rectangles already saved are kept (a small turn moves a chamber
    little) and the answer names any that now reach a corner the turn leaves
    empty, in ``outside``, so the page can say to redraw them; the stages refuse
    those at use ([INV-06]).
    """
    state = current_state()
    payload, refused = json_object()
    if refused:
        return refused, 400
    angle = payload.get("rotation_deg")
    refusal = rotation_refusal(angle)
    if refusal is not None or not isinstance(angle, (int, float)):
        return f"Not saved: {refusal}", 400
    every = payload.get("all") is True
    image = payload.get("image")
    with state.config_lock:
        tiff_root = srv._tiff_root(state.config)
        if every:
            images = sorted(
                d.name
                for d in (
                    tiff_root.iterdir() if tiff_root and tiff_root.is_dir() else []
                )
                if d.is_dir() and d.name.startswith("Pos")
            )
            if not images:
                return "No exported images to turn", 400
        else:
            if not isinstance(image, str) or not image:
                return "Expected image", 400
            if ".." in image or "/" in image or "\\" in image:
                return "Forbidden", 403
            if not _is_exported_image(tiff_root, image):
                return f"{image} is not an exported image", 400
            images = [image]
        value = float(angle)
        trimmed = _strips_fitted_to_turn(state.config, tiff_root, images, value)
        section: dict[str, Any] = {ROTATION_KEY: dict.fromkeys(images, value)}
        if trimmed:
            section["positions"] = {
                name: {"stabilization_rect": rect} for name, rect in trimmed.items()
            }
        patch = {"crop_stabilisation": section}
        saved_path, error = srv.save_config_patch(state, patch)
        if error:
            return error, 400
        outside = _rects_outside_after_turn(state.config, tiff_root, images)
    which = "every image" if every else images[0]
    note = (
        "; stabilisation rectangles pulled in off the empty corners: "
        + ", ".join(display_position(state.config, n) for n in trimmed)
        if trimmed
        else ""
    ) + (
        f"; now reaching a corner the turn leaves empty, redraw: {', '.join(outside)}"
        if outside
        else ""
    )
    return jsonify(
        {
            "message": f"Turned {which} by {value:g} degrees in {saved_path}{note}",
            "outside": outside,
            "config": state.config,
        }
    ), 200


def _strips_fitted_to_turn(
    config: Mapping[str, Any], tiff_root: Path | None, images: list[str], angle: float
) -> dict[str, list[int]]:
    """The saved full-width stabilisation strips of ``images``, re-fitted to ``angle``.

    A stabilisation rect drawn by the click (or Seed) is a strip as wide as the
    image reaches: the frame's full width unturned, `fit_columns` of it turned. Its
    band is what the registration reads; its length is the frame's, not the
    user's. So a turn re-fits such a strip FROM THE FULL WIDTH at the new angle,
    and turning back restores it exactly: a slider passing through several angles
    leaves no trace. Any other stabilisation rect, and every crop, is
    the user's and is never changed; one the turn pushes into a corner is named
    in ``outside``.

    Args:
        config: The config before the turn is saved.
        tiff_root: The experiment's TIFF root, or `None`.
        images: The exported images being turned.
        angle: The new turn in degrees.
    """
    if tiff_root is None:
        return {}
    chambers = chambered_images(config)
    entries = _crop_entries(config)
    out: dict[str, list[int]] = {}
    for image in images:
        shape = srv._position_frame_shape(tiff_root, image)
        if shape is None:
            continue
        before = srv._shown_rotation(config, image)
        for name in chambers.get(image, [image]):
            entry = entries.get(name)
            rect = (
                coerce_rect(entry.get("stabilization_rect"))
                if isinstance(entry, Mapping)
                else None
            )
            if rect is None:
                continue
            full = [0, rect[1], shape[1], rect[3]]
            if rect != (fit_columns(full, before, shape) if before else full):
                continue  # not the strip the page draws: the user's to redraw
            fitted = fit_columns(full, angle, shape) if angle else full
            if fitted is not None and fitted != rect:
                out[name] = fitted
    return out


def _rects_outside_after_turn(
    config: Mapping[str, Any], tiff_root: Path | None, images: list[str]
) -> list[str]:
    """The positions of ``images`` whose saved rects leave their turned frame.

    Args:
        config: The config as saved.
        tiff_root: The experiment's TIFF root, or `None`.
        images: The exported images just turned.
    """
    if tiff_root is None:
        return []
    chambers = chambered_images(config)
    entries = _crop_entries(config)
    out: list[str] = []
    for image in images:
        shape = srv._position_frame_shape(tiff_root, image)
        if shape is None:
            continue
        rotation = srv._shown_rotation(config, image)
        for name in chambers.get(image, [image]):
            entry = entries.get(name)
            if not isinstance(entry, Mapping):
                continue
            for key in ("cropping_rect", "stabilization_rect"):
                rect = coerce_rect(entry.get(key))
                if rect is not None and rect_outside_frame(rect, shape, rotation):
                    out.append(display_position(config, name))
                    break
    return out


def _crop_entries(config: Mapping[str, Any]) -> Mapping[str, Any]:
    """``crop_stabilisation.positions``, or an empty mapping."""
    section = config.get("crop_stabilisation")
    entries = section.get("positions") if isinstance(section, Mapping) else None
    return entries if isinstance(entries, Mapping) else {}


def _is_exported_image(tiff_root: Path | None, name: str) -> bool:
    """Whether ``name`` has its own ``Tiff/`` folder (an acquired position)."""
    return (
        tiff_root is not None
        and (  # chamber-source-exempt: asks whether the name IS an image
            tiff_root / name
        ).is_dir()
    )


def _chamber_save_refusal(
    config: Mapping[str, Any],
    tiff_root: Path | None,
    name: str,
    crop_rect: list[int],
) -> str:
    """Why rectangles for ``name`` may not be saved, or ``""``.

    An image cut into chambers has no rectangles of its own (a save for it, an
    autosave the page scheduled before the cut, would bring it back beside its
    chambers); a chamber number that names no chamber and no image is a typo;
    and a chamber's crop may not overlap a sibling chamber's crop on the same
    image, or the cells there would be counted in both. The stages refuse the
    last at use too (`crop_stab_geometry_refusal`).
    """
    chambers = chambered_images(config)
    if name in chambers:
        labels = ", ".join(display_position(config, c) for c in chambers[name])
        return (
            f"{name} is cut into chambers ({labels}): its rectangles are each "
            "chamber's, saved on the chamber"
        )
    source = chamber_source(config, name)
    if source is None:
        number = _parse_position_index(name)
        if (
            number is not None
            and number >= CHAMBER_NUMBER_BASE
            and not _is_exported_image(tiff_root, name)
        ):
            return (
                f"{name} is neither an exported position nor a chamber: add a "
                "chamber with Add chamber"
            )
        return ""
    entries = _crop_entries(config)
    for sibling in chambers.get(source, []):
        if sibling == name:
            continue
        entry = entries.get(sibling)
        other = (
            coerce_rect(entry.get("cropping_rect"))
            if isinstance(entry, Mapping)
            else None
        )
        if other is not None and _rects_overlap(crop_rect, other):
            return (
                f"The crop of {display_position(config, name)} overlaps the crop of "
                f"{display_position(config, sibling)} {other}, so cells "
                "would count twice"
            )
    return ""


@bp.route("/api/crop/chamber", methods=["POST"])
def api_crop_chamber_add() -> ResponseReturnValue:
    """Cut one more chamber out of an exported image.

    Chamber k of ``PosNN`` is the position `chamber_name` spells (``Pos02-02`` for
    Pos02's second), with its own rectangles and ``source: PosNN``. The first
    press on a plain image makes TWO: chamber 1 takes the image's rectangles
    (nothing drawn is lost) and chamber 2 its stabilisation rectangle, with a crop
    still to draw; the image's own entry goes, since an image with chambers is not
    itself analysed. A later press adds chamber max(k) + 1 with the same
    stabilisation rectangle. Chambers are never renumbered: their numbers name
    their output folders. An image named in a declared exclusion keeps its
    line, which excludes every selected chamber of it, the new ones included
    (user 2026-12-07); a new chamber is selected as its image was
    (`_selections_after_add`). On the first press a Movies grid
    slot naming the image goes to chamber 1 (`_movies_grid_after_first_add`).
    """
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    image = payload.get("image")
    if not isinstance(image, str) or not image:
        return jsonify({"error": "Expected image"}), 400
    if ".." in image or "/" in image or "\\" in image:
        return jsonify({"error": "Forbidden"}), 403
    with state.config_lock:
        config = state.config
        tiff_root = srv._tiff_root(config)
        if chamber_source(config, image) is not None:
            return jsonify(
                {
                    "error": f"{display_position(config, image)} is a chamber: add a "
                    f"chamber on its image, {chamber_source(config, image)}",
                }
            ), 400
        if not _is_exported_image(tiff_root, image):
            return jsonify({"error": f"{image} is not an exported image"}), 400
        existing = chambered_images(config).get(image, [])
        entries = _crop_entries(config)
        try:
            if existing:
                taken = [
                    (_parse_position_index(c) or 0) % CHAMBER_NUMBER_BASE
                    for c in existing
                ]
                new_numbers = [max(taken) + 1]
            else:
                new_numbers = [1, 2]
            if new_numbers[-1] > MAX_CHAMBERS_PER_IMAGE:
                raise ValueError(
                    f"{image} already has chamber {MAX_CHAMBERS_PER_IMAGE}, the last "
                    "an image can hold"
                )
            names = [chamber_name(image, k) for k in new_numbers]
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        for name in names:
            # A chamber's number must be free: not an exported image (an
            # acquisition with 100+ positions) and not another entry.
            if _is_exported_image(tiff_root, name) or name in entries:
                return jsonify(
                    {
                        "error": f"Cannot add {name}: an exported position or another "
                        "entry already has that name",
                    }
                ), 400
        base = deepcopy(dict(config))
        section = base.setdefault("crop_stabilisation", {})
        positions = section.setdefault("positions", {})
        added: dict[str, dict[str, Any]] = {}
        if existing:
            first = entries.get(existing[0])
            stab = (
                first.get("stabilization_rect") if isinstance(first, Mapping) else None
            )
            added[names[0]] = {"source": image}
            if stab is not None:
                added[names[0]]["stabilization_rect"] = deepcopy(stab)
        else:
            own = entries.get(image)
            own = deepcopy(dict(own)) if isinstance(own, Mapping) else {}
            positions.pop(image, None)
            added[names[0]] = {**own, "source": image}
            added[names[1]] = {"source": image}
            if own.get("stabilization_rect") is not None:
                added[names[1]]["stabilization_rect"] = deepcopy(
                    own["stabilization_rect"]
                )
        # A declared exclusion naming the image covers its new chambers as it
        # stands: nothing is copied.
        carried_notes = _selections_after_add(base, image, existing, names)
        if not existing:
            carried_notes += _movies_grid_after_first_add(base, image, names[0])
        saved_path, error = srv.save_config_patch(
            state, {"crop_stabilisation": {"positions": added}}, base=base
        )
        if error:
            return jsonify({"error": error}), 400
        labels = [display_position(state.config, n) for n in names]
        saved_config = state.config
    if existing:
        message = f"Added chamber {labels[0]}: draw its crop."
    else:
        message = f"{image} is now two chambers: "
        message += (
            f"{labels[0]} keeps the rectangles drawn on {image}; draw the crop "
            f"of {labels[1]}."
            if own.get("cropping_rect") is not None
            else "draw the crop of each."
        )
    if carried_notes:
        message += " " + " ".join(carried_notes)
    if not existing:
        message += (
            f" Nothing on disk is deleted: outputs already written under {image} "
            "stay on disk."
        )
    return jsonify(
        {
            "added": names,
            "current": names[-1],
            "message": f"{message} Saved to {saved_path}",
            # The page's copy follows the save, as after Remove chamber.
            "config": saved_config,
        }
    ), 200


@bp.route("/api/crop/chamber/remove", methods=["POST"])
def api_crop_chamber_remove() -> ResponseReturnValue:
    """Remove a chamber; an image left with one chamber is one position again.

    An image holds no chambers or at least two: removing the second
    last moves the remaining chamber's rectangles back onto the image (the
    inverse of the first Add chamber), and removing a lone chamber, which only a
    hand-edited config holds, moves its own back. The other chambers keep their
    numbers. Nothing on disk is deleted: outputs already written under a
    removed chamber's folder stay where they are. A chamber named in
    ``positions.selected`` follows in the same save (`_selection_after_remove`), and so does one named in a declared exclusion
    (`_exclusions_after_remove`), and one named on the Movies tab
    (`_movies_after_remove`).
    """
    state = current_state()
    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    name = payload.get("name")
    if not isinstance(name, str) or not name:
        return jsonify({"error": "Expected name"}), 400
    with state.config_lock:
        config = state.config
        source = chamber_source(config, name)
        if source is None:
            return jsonify({"error": f"{name} is not a chamber"}), 400
        label = display_position(config, name)
        remaining = [c for c in chambered_images(config).get(source, []) if c != name]
        entries = _crop_entries(config)
        base = deepcopy(dict(config))
        positions = base.setdefault("crop_stabilisation", {}).setdefault(
            "positions", {}
        )
        positions.pop(name, None)
        patch: dict[str, Any] = {}
        merged_from: str | None = None
        if len(remaining) <= 1:
            merged_from = remaining[0] if remaining else name
            kept = entries.get(merged_from)
            kept = deepcopy(dict(kept)) if isinstance(kept, Mapping) else {}
            kept.pop("source", None)
            positions.pop(merged_from, None)
            positions.pop(source, None)
            if kept:
                patch = {"crop_stabilisation": {"positions": {source: kept}}}
        merged_label = (
            display_position(config, merged_from) if merged_from is not None else ""
        )
        selection = base.get("positions")
        selection_notes: list[str] = []
        if isinstance(selection, dict) and isinstance(selection.get("selected"), list):
            kept_names, dropped, renamed = _selection_after_remove(
                selection["selected"], name, merged_from, source
            )
            if dropped:
                selection_notes.append(f"{label} is no longer in the Positions list.")
            if renamed:
                selection_notes.append(
                    f"The Positions list names {source} for {merged_label}."
                )
            if selection["selected"] and not kept_names:
                return jsonify(
                    {
                        "error": f"{label} is the only position the Positions list names: "
                        "select another position on Pipeline Settings first (an empty "
                        "selection is shown there as every position)",
                    }
                ), 400
            selection["selected"] = kept_names
        left = [source, *remaining] if merged_from is None else [source]
        selection_notes += _exclusions_after_remove(
            base,
            name,
            label,
            merged_from,
            merged_label,
            source,
            image_unselected=(
                _selects_any(config.get("positions"), [source, *remaining, name])
                and not _selects_any(base.get("positions"), left)
            ),
        )
        selection_notes += _movies_after_remove(
            base, name, label, merged_from, merged_label, source
        )
        saved_path, error = srv.save_config_patch(state, patch, base=base)
        if error:
            return jsonify({"error": error}), 400
        saved_config = state.config
    gone = [name] if merged_from in (None, name) else [name, merged_from]
    if merged_from is None:
        message = f"Removed chamber {label}."
    elif merged_from == name:
        message = (
            f"Removed chamber {label}: {source} is one position again, "
            "with its rectangles."
        )
    else:
        message = (
            f"Removed chamber {label}: {source} is one position again, "
            f"with the rectangles of {merged_label}."
        )
    if selection_notes:
        message = f"{message} {' '.join(selection_notes)}"
    return jsonify(
        {
            "removed": name,
            "current": source
            if merged_from is not None
            else (remaining[0] if remaining else source),
            "renamed": (
                {merged_from: source}
                if merged_from is not None and merged_from != name
                else {}
            ),
            "message": (
                f"{message} Nothing on disk is deleted: outputs already written under "
                f"{', '.join(gone)} stay on disk. Saved to {saved_path}"
            ),
            "config": saved_config,
        }
    ), 200


#: How a message names the Movies tab's two position lists: as the page does.
_MOVIES_LIST = "The Movies tab's Positions list"
_MOVIES_GRID = "The Multipanel grid"


def _selection_after_remove(
    selected: list[Any], name: str, merged_from: str | None, source: str
) -> tuple[list[Any], bool, bool]:
    """``positions.selected`` once chamber ``name`` is removed, and what changed.

    The removed chamber's name goes; the chamber whose rectangles went back to
    ``source`` (``merged_from``, which is ``name`` itself for a lone chamber) is
    named ``source`` in its place. Every other entry and the order are kept, and
    a name now listed twice is kept once. Image names are never expanded here:
    an image already selects its chambers (`with_chambers`). Returns the new
    list, whether ``name`` was dropped and whether ``merged_from`` was renamed.
    """
    out: list[Any] = []
    renamed = dropped = False
    for entry in selected:
        value = entry
        if merged_from is not None and entry == merged_from:
            value, renamed = source, True
        elif entry == name:
            dropped = True
            continue
        if value not in out:
            out.append(value)
    return out, dropped, renamed


def _selection_after_add(
    selected: list[Any], image: str, existing: list[str], added: list[str]
) -> tuple[list[Any], list[str]]:
    """A position selection once ``added`` are cut from ``image``, and what it gained.

    A new chamber is selected as its image was (user, 2026-11-30): an empty
    selection (every position) and one naming the image (which selects its
    chambers, `with_chambers`, a new one included) need nothing written; one
    naming every EXISTING chamber of the image by its own name selected the
    whole image, so the new names go in after the last of them; an image not
    selected, or only some of its chambers picked, leaves the new chamber out.
    The first Add chamber (``existing`` empty) changes nothing: no chamber was
    listed. A new name already in the list is not added twice. The mirror of
    `_selection_after_remove`; every other entry and the order are kept.
    Returns the new list and the names added.

    Args:
        selected: The selection as stored.
        image: The image the chambers are cut from.
        existing: The image's chambers before this Add chamber.
        added: The chambers this Add chamber makes, in order.
    """
    if not selected or image in selected or not existing:
        return list(selected), []
    if not all(name in selected for name in existing):
        return list(selected), []
    new = [name for name in added if name not in selected]
    at = max(selected.index(name) for name in existing) + 1
    return [*selected[:at], *new, *selected[at:]], new


def _selections_after_add(
    base: dict[str, Any], image: str, existing: list[str], added: list[str]
) -> list[str]:
    """Carry ``positions.selected`` and ``movies.positions`` in ``base`` through an add.

    Each list follows `_selection_after_add`, so a chamber added to an image a
    list selected whole is selected at once, and the message names it. ``movies.positions`` empty is the pipeline's selection, so it
    gains nothing either. Edits ``base`` in place; returns the notes.

    Args:
        base: The config the save writes, edited in place.
        image: The image the chambers are cut from.
        existing: The image's chambers before this Add chamber.
        added: The chambers this Add chamber makes, in order.
    """
    notes: list[str] = []
    for section_key, key, where, what in (
        ("positions", "selected", "The Positions list", "is selected"),
        ("movies", "positions", _MOVIES_LIST, "is in it"),
    ):
        section = base.get(section_key)
        selected = section.get(key) if isinstance(section, dict) else None
        if not isinstance(section, dict) or not isinstance(selected, list):
            continue
        kept, new = _selection_after_add(selected, image, existing, added)
        if new:
            section[key] = kept
            notes.append(
                f"{where} names {', '.join(new)}: every other chamber "
                f"of {image} {what}."
            )
    return notes


def _movies_grid_after_first_add(
    base: dict[str, Any], image: str, first: str
) -> list[str]:
    """Give a Movies grid slot naming ``image`` to its chamber 1, ``first``.

    An image cut into chambers is rendered as its chambers; a
    ``movies.multipanel_assignments`` slot still naming the image draws it uncut
    (before, blank). On the image's first Add chamber,
    chamber 1 keeps the image's rectangles, so the slot names it instead: the inverse of `_movies_after_remove`
    naming the image for the chamber folded back into it. Every other slot
    keeps its place. Edits ``base`` in place; returns the notes.

    Args:
        base: The config the save writes, edited in place.
        image: The image cut into chambers by this first Add chamber.
        first: Its chamber 1, which keeps the image's rectangles.
    """
    movies = base.get("movies")
    slots = movies.get("multipanel_assignments") if isinstance(movies, dict) else None
    if (
        not isinstance(movies, dict)
        or not isinstance(slots, list)
        or image not in slots
    ):
        return []
    movies["multipanel_assignments"] = [
        first if slot == image else slot for slot in slots
    ]
    return [f"{_MOVIES_GRID} names {first} for {image}."]


#: The declared position lists Add and Remove chamber carry along, as
#: (section, key): each a list of ``{"position", "reason"}``.
_EXCLUSION_LISTS = (
    ("growth_analysis", "excluded_positions", "The Excluded positions list"),
    (
        "acquisition",
        "reporter_excluded_positions",
        "The Reporter-only exclusions list",
    ),
)


def _selects_any(section: object, names: list[str]) -> bool:
    """Whether the ``positions`` section *section* selects any of *names*.

    By number (`_parse_position_index`), so any spelling of a name counts. An
    empty ``selected``, or none at all, selects every position.

    Args:
        section: The config's ``positions`` section, as stored.
        names: The position names asked about.
    """
    selected = section.get("selected") if isinstance(section, Mapping) else None
    if not isinstance(selected, list) or not selected:
        return True
    chosen = {n for n in map(_parse_position_index, selected) if n is not None}
    return any(_parse_position_index(n) in chosen for n in names)


def _exclusions_after_remove(
    base: dict[str, Any],
    name: str,
    label: str,
    merged_from: str | None,
    merged_label: str,
    source: str,
    *,
    image_unselected: bool = False,
) -> list[str]:
    """Carry the declared exclusions in ``base`` through removing chamber ``name``.

    Edits ``base`` in place and returns the notes, which give the reason of every entry
    that goes. Every other entry and the order stand, as in `_selection_after_remove`.

    * The removed chamber's entry goes: the next save would refuse a name in no
      selection.
    * The entry of the chamber folded back into ``source`` (``merged_from``, ``name``
      itself for a lone chamber) is renamed ``source``. It goes instead when the
      selection does not list ``source`` (user 2026-12-10).
    * An entry already naming ``source`` goes when the folded chamber has one, because a
      chamber's own line wins over its image's.
    * It also goes under ``image_unselected``, when ``name`` was the last selected
      chamber it covered (user 2026-12-09). Every stage refuses an image's
      line with none of its chambers selected.

    Args:
        base: The config the save writes, edited in place.
        name: The removed chamber.
        label: How ``name`` is shown.
        merged_from: The chamber whose rectangles went back to ``source``, or
            ``None`` when the image keeps two chambers or more.
        merged_label: How ``merged_from`` is shown.
        source: The image the chambers are cut from.
        image_unselected: Whether this removal leaves no selected position
            where ``source``'s line covered one before.
    """
    notes: list[str] = []
    # The folded chamber's line, named for an image the selection does not
    # list, is refused by every stage and the next save, as it was by the
    # chamber's name before: it goes, its reason said. An empty selection
    # selects every position (user 2026-12-10).
    source_unselected = merged_from is not None and not _selects_any(
        base.get("positions"), [source]
    )
    for section_key, key, where in _EXCLUSION_LISTS:
        section = base.get(section_key)
        if not isinstance(section, dict):
            continue
        entries = section.get(key)
        if not isinstance(entries, list):
            continue
        names = [e.get("position") for e in entries if isinstance(e, Mapping)]
        # The folded chamber's own line wins over its image's, as in the stages
        # and the save: the image's line, beside it, covered no
        # chamber left, so it goes, its reason said.
        folded = merged_from is not None and merged_from in names
        out: list[Any] = []
        for entry in entries:
            position = entry.get("position") if isinstance(entry, Mapping) else None
            if merged_from is not None and position == merged_from:
                image_reasons = [
                    e.get("reason") or ""
                    for e in entries
                    if isinstance(e, Mapping) and e.get("position") == source
                ]
                image_note = (
                    f"; its line for {source} goes (reason: {'; '.join(image_reasons)})"
                    if image_reasons
                    else ""
                )
                if source_unselected:
                    notes.append(
                        f"{where} no longer names {merged_label} "
                        f"(reason: {entry.get('reason') or ''}): {source}, one "
                        f"position again, is not selected{image_note}."
                    )
                    continue
                entry = {**entry, "position": source}
                notes.append(
                    f"{where} names {source} for {merged_label} "
                    f"(reason: {entry.get('reason') or ''}){image_note}."
                )
            elif folded and position == source:
                continue
            elif image_unselected and position == source:
                notes.append(
                    f"{where} no longer names {source} "
                    f"(reason: {entry.get('reason') or ''}): {label} was the last "
                    "selected chamber it covered."
                )
                continue
            elif position == name:
                reason = entry.get("reason") or ""
                notes.append(f"{where} no longer names {label} (reason: {reason}).")
                continue
            out.append(entry)
        section[key] = out
    return notes


def _movies_after_remove(
    base: dict[str, Any],
    name: str,
    label: str,
    merged_from: str | None,
    merged_label: str,
    source: str,
) -> list[str]:
    """Carry the Movies tab's position lists in ``base`` through removing ``name``.

    ``movies.positions`` (the side tool's own selection) and
    ``movies.multipanel_assignments`` (its grid, one name per slot) kept a
    removed chamber's name, which the renderer read as a position with no crop
    entry. The selection follows `_selection_after_remove`: the
    removed chamber goes and the chamber folded back into ``source`` is named
    ``source``. An emptied selection is said, not refused, since empty there
    reads as the pipeline's own selection. A grid slot holding the removed
    chamber is emptied, so every other slot keeps its place; a grid left with
    no slot filled is no assignment (``None``), as its save stores it. Edits
    ``base`` in place; returns the notes.

    Args:
        base: The config the save writes, edited in place.
        name: The removed chamber.
        label: How ``name`` is shown.
        merged_from: The chamber whose rectangles went back to ``source``, or
            ``None`` when the image keeps two chambers or more.
        merged_label: How ``merged_from`` is shown.
        source: The image the chambers are cut from.
    """
    movies = base.get("movies")
    if not isinstance(movies, dict):
        return []
    notes: list[str] = []
    selected = movies.get("positions")
    if isinstance(selected, list):
        kept, dropped, renamed = _selection_after_remove(
            selected, name, merged_from, source
        )
        if dropped:
            notes.append(f"{label} is no longer in the Movies tab's Positions list.")
        if renamed:
            notes.append(f"{_MOVIES_LIST} names {source} for {merged_label}.")
        if selected and not kept:
            notes.append(
                f"{_MOVIES_LIST} is now empty: the tab renders the "
                "positions Pipeline Settings selects."
            )
        if dropped or renamed:
            movies["positions"] = kept
    slots = movies.get("multipanel_assignments")
    if isinstance(slots, list):
        where = _MOVIES_GRID
        out: list[Any] = []
        dropped = renamed = False
        for slot in slots:
            if merged_from is not None and slot == merged_from:
                slot, renamed = source, True
            elif slot == name:
                slot, dropped = "", True
            out.append(slot)
        if dropped:
            notes.append(f"{where} no longer names {label}: its slot is empty.")
        if renamed:
            notes.append(f"{where} names {source} for {merged_label}.")
        if dropped or renamed:
            movies["multipanel_assignments"] = out if any(out) else None
    return notes


@bp.route("/api/crop/import", methods=["POST"])
def api_crop_import() -> ResponseReturnValue:
    """Propose rects read from a file another tool wrote (see `config.roi_import`).

    Same contract as `/api/crop/seed`: it returns **proposals** and saves
    nothing. An imported rect is a measurement, not a guess, but it was drawn
    on a frame the user has not looked at in this app — a different export,
    possibly a different tool's idea of which frame is first — so it lands as
    an unsaved rectangle and is saved by stepping through the positions, which
    is the review the campaign procedure asks for anyway.

    The file may live anywhere the server can read (the old pipeline kept its
    configs under a sibling tree, never inside the experiment), so the
    source-directory guard the image endpoints use does not apply; only JSON is
    opened, and only rectangles are read out of it.
    """
    from friendchip.config.roi_import import read_roi_file

    payload, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    raw_path = payload.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return jsonify({"error": "Expected path"}), 400
    try:
        imported = read_roi_file(raw_path.strip())
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    state = current_state()
    on_disk = {entry.get("name") for entry in srv._positions_for_crop(state.config)}
    tiff_root = srv._tiff_root(state.config)
    chambers = chambered_images(state.config)
    proposals = []
    skipped = list(imported.skipped)
    for name, rects in imported.rects.items():
        crop, stab = rects["cropping_rect"], rects["stabilization_rect"]
        if name in chambers:
            # The file's rectangles are the whole image's.
            skipped.append(
                {
                    "name": name,
                    "reason": "cut into chambers here: draw each chamber's crop",
                }
            )
            continue
        if name not in on_disk:
            skipped.append({"name": name, "reason": "position not exported"})
            continue
        # The file's rects are in ITS turned frame: under another turn
        # they would land on other pixels, so they are not proposed.
        theirs, ours = (
            imported.rotation_of(name),
            srv._shown_rotation(state.config, name),
        )
        if theirs != ours:
            skipped.append(
                {
                    "name": name,
                    "reason": (
                        f"the file turns this image by {theirs:g} degrees and this "
                        f"experiment by {ours:g}: set the rotation to {theirs:g} first"
                    ),
                }
            )
            continue
        # [INV-06]: never hand back a pair the save endpoint would refuse.
        if _rects_overlap(crop, stab):
            skipped.append({"name": name, "reason": "rectangles overlap"})
            continue
        # Unknown frame size (no readable export) is not a refusal: the rect
        # stays a proposal and the Crop tab's own preview shows where it falls.
        shape = (
            srv._position_frame_shape(tiff_root, source_position(state.config, name))
            if tiff_root is not None
            else None
        )
        rotation = srv._shown_rotation(state.config, name)
        if shape is not None and (
            rect_outside_frame(crop, shape, rotation)
            or rect_outside_frame(stab, shape, rotation)
        ):
            skipped.append(
                {
                    "name": name,
                    "reason": (
                        f"rectangles fall outside the {shape[1]}x{shape[0]} "
                        "(width x height) frame"
                    ),
                }
            )
            continue
        proposals.append({"name": name, "crop": crop, "stabilization": stab})
    missing = sorted(
        n for n in on_disk if isinstance(n, str) and n not in imported.rects
    )
    for name in missing:
        skipped.append({"name": name, "reason": "not in file"})

    return jsonify(
        {
            "proposals": proposals,
            "skipped": skipped,
            "format": imported.format,
            "file": str(imported.source),
            "message": (
                f"Imported {len(proposals)} position(s) from {imported.source.name} "
                f"({imported.format}). Check each before saving."
                if proposals
                else f"No usable rectangles for the exported positions in {imported.source.name}."
            ),
        }
    ), 200
