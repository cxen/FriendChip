"""Per-frame image utilities: TIFF reading, shift-and-crop, ECC stabilisation
shift computation, and the denoising method dispatch (CPU only)."""

from __future__ import annotations

import functools
import hashlib
import itertools
import json
import math
import os
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, overload

import numpy as np

from friendchip.image.channels import is_phase_channel
from friendchip.io.discovery import is_real_data_file
from friendchip.io.names import name_list

from .io import save_json_atomic
from .resume import fingerprint_params, job_manifest_path, read_job_manifest
from .scope import (
    DENOISED_DIR_NAME,
    _crop_roi_from_config,
    _first_listed_frame,
    _frame_number_from_name,
    _list_tiff_files,
    _resolve_channels,
    _resolve_choice,
    _rotation_from_config,
    _rotation_record,
    _section,
    _stab_rect_from_config,
    _warned_choices,
    logger,
    restore_export_contrast,
    source_position,
)

_MAX_SHIFT = 50

# ECC termination criteria for translation-only (2 DOF) stabilisation. EPS must
# stay above float32 precision (~1e-7): a 1e-10 target never fires, so every frame
# ran the full iteration count. 100 @ 1e-6 gives the same sub-pixel shift; the
# template-match fallback catches frames ECC cannot solve.
_ECC_MAX_ITERS = 100
_ECC_EPS = 1e-6
# The Gaussian blur OpenCV applies to both images before ECC. Passed explicitly so the
# value never rides on an OpenCV default; 5 was kept by measurement: on 7,885
# starvedDrug frames, 5 vs 1 differ by a median 0.04 px (p95 0.16 px, max 1.2 px).
_ECC_GAUSS_FILT_SIZE = 5


def _find_phase_channel_dir(pos_dir: Path) -> Path | None:
    """The position's phase channel directory (``is_phase_channel``).

    With none, the first channel directory — the long-standing fallback, so a
    stabilisation rect over a fluorescence-only export still registers — but it
    is now SAID: ECC on a fluorescence channel is a different registration.
    """
    from friendchip.image.channels import is_phase_channel

    dirs = sorted(
        d
        for d in pos_dir.iterdir()
        if d.is_dir() and d.name != "meta" and not d.name.startswith(".")
    )
    for d in dirs:
        if is_phase_channel(d.name):
            return d
    if dirs:
        logger.warning(
            "%s: no phase channel directory (%s) — using %s for stabilisation",
            pos_dir.name,
            ", ".join(d.name for d in dirs),
            dirs[0].name,
        )
        return dirs[0]
    return None


def _phase_first_frame(pos_dir: Path) -> int:
    """First frame of the position's phase listing (`_first_listed_frame`), or 0."""
    phase_dir = _find_phase_channel_dir(pos_dir) if pos_dir.is_dir() else None
    return _first_listed_frame(phase_dir) if phase_dir is not None else 0


def _read_stab_frame(
    path: Path, *, restore_contrast: bool = False
) -> np.ndarray | None:
    """A Phase frame for ECC, read exactly as the frames it registers are.

    Through `_load_image` (tifffile, native dtype, the one gray rule), not a
    second decoder: ECC used to read Phase through PIL while the shifts were
    applied to tifffile reads, and the two gray rules differed on an alpha
    channel. On a raw export the export's contrast is applied
    first (`_as_exported`), so the shifts are the stretched tree's
    (gamma is not affine). The channel is the path's directory.
    """
    return _as_exported(
        _load_image(path, mode="gray"),
        path.parent.name,
        restore_contrast=restore_contrast,
    )


def _to_gray(img: np.ndarray) -> np.ndarray:
    """THE gray rule: 2-D passes through; colour is the mean of R, G, B.

    The colour axis is cut to three channels so an alpha plane is never
    averaged into the intensity.
    """
    return img if img.ndim == 2 else img[..., :3].mean(axis=2).astype(img.dtype)


def rotate_frame(
    image: np.ndarray, rotation_deg: float, *, fill: str = "reflect"
) -> np.ndarray:
    """*image* turned by *rotation_deg* about its centre, on a canvas of its size.

    `friendchip.image.rotation.rotation_matrix`, bilinear, as
    `_apply_shift_and_crop` turns a frame. At 0 the image is returned as it is.
    ``fill`` is what the empty corners get: ``"reflect"`` (the stages' border,
    as a shift's) or ``"zero"`` (the Crop / Stab page's picture, so a user sees
    where no pixel was imaged). A rect the bounds test accepts never reaches them.

    Args:
        image: The frame, as read.
        rotation_deg: The image's turn in degrees (`_rotation_from_config`).
        fill: ``"reflect"`` or ``"zero"``.
    """
    if not rotation_deg:
        return image
    import cv2

    from friendchip.image.rotation import rotation_matrix

    h, w = image.shape[:2]
    border = cv2.BORDER_CONSTANT if fill == "zero" else cv2.BORDER_REFLECT
    return cv2.warpAffine(
        image,
        rotation_matrix(rotation_deg, image.shape).astype(np.float32),
        (w, h),
        flags=cv2.INTER_LINEAR,
        borderMode=border,
        borderValue=0,
    )


def _apply_shift_and_crop(
    image: np.ndarray,
    tx: float,
    ty: float,
    roi: tuple[int, int, int, int] | None,
    *,
    rotation_deg: float,
) -> np.ndarray:
    """Turn *image* by *rotation_deg*, translate by (tx, ty), crop to *roi* (x, y, w, h).

    ``rotation_deg`` is required, never defaulted: every caller resolves it
    (`_rotation_from_config`), so a site that forgot it fails loudly instead of
    reading an unturned frame through a turned crop. At 0 the path
    is the one that existed before rotation, byte for byte. Otherwise the turn
    and the shift are ONE warp (one interpolation), written straight into the
    crop's window; the border reflects, as a shift's always has.
    """
    import cv2

    if rotation_deg:
        from friendchip.image.rotation import rotation_matrix

        matrix = rotation_matrix(rotation_deg, image.shape)
        matrix[:, 2] += (tx, ty)
        if roi is not None:
            x, y, w, h = roi
            matrix[:, 2] -= (x, y)
        else:
            h, w = image.shape[:2]
        return cv2.warpAffine(
            image,
            matrix.astype(np.float32),
            (int(w), int(h)),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REFLECT,
        )
    if tx != 0.0 or ty != 0.0:
        h, w = image.shape[:2]
        matrix = np.array([[1, 0, tx], [0, 1, ty]], dtype=np.float32)
        image = cv2.warpAffine(
            image,
            matrix,
            (w, h),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REFLECT,
        )
    if roi is not None:
        x, y, w, h = roi
        image = image[y : y + h, x : x + w]
    return image


class StabShifts(list):
    """Per-frame ``(tx, ty)`` shifts that know which Phase frame each belongs to.

    A plain ``list`` so every caller that measures, iterates or serialises the
    shifts is unchanged; ``frames`` holds the ABSOLUTE frame number of the Phase
    TIFF each entry was computed from. Positional arithmetic
    (``frame_number - first_frame_number``) is only right for a contiguous
    listing whose start the target channel shares: Phase files 1, 3, 4 gave
    frame 3 the shift of frame 4, and a fluorescence channel starting at 2 took
    Phase frame 1's shift for its frame 2.
    """

    def __init__(
        self,
        shifts: Iterable[tuple[float, float]],
        frames: Iterable[int],
    ) -> None:
        super().__init__(tuple(s) for s in shifts)
        self.frames = tuple(int(f) for f in frames)
        if len(self.frames) != len(self):
            raise ValueError(
                f"{len(self)} stabilisation shift(s) for {len(self.frames)} frame(s)"
            )
        self._by_frame = dict(zip(self.frames, self, strict=True))


def _stab_shifts_with_frames(
    shifts: list[tuple[float, float]], frames: list[int]
) -> list[tuple[float, float]]:
    """Attach *frames* to *shifts*, or leave them positional when they cannot key.

    An unnumbered filename parses to ``-1`` and two files can parse to one
    number; neither is an identity, so those listings keep the positional form.
    That form is NOT right for them, and the loss is logged rather than hidden:
    every caller looks a frame up by its parsed number, so on an unnumbered
    listing every frame resolves to index 0 — ``shifts[0]``, the reference's
    zero shift — and the position is effectively unstabilised; two files sharing
    a number share one shift. FriendChip's own exports are
    always numbered, so this is a hand-made tree.
    """
    if (
        len(frames) != len(shifts)
        or any(f < 0 for f in frames)
        or len(set(frames)) != len(frames)
    ):
        logger.warning(
            "Stabilisation shifts cannot be keyed by frame number (%d shift(s), "
            "%d unnumbered, %d duplicated frame number(s)) — frames looked up by "
            "number get the reference's zero shift: effectively unstabilised",
            len(shifts),
            sum(1 for f in frames if f < 0),
            len(frames) - len(set(frames)),
        )
        return list(shifts)
    return StabShifts(shifts, frames)


def _shift_for_frame(
    shifts: list[tuple[float, float]] | None,
    frame_number: int,
    first_frame_number: int,
    *,
    warn_context: str | None = None,
) -> tuple[float, float]:
    """The (tx, ty) stabilisation shift for one frame.

    A :class:`StabShifts` (what ``_load_stab_shifts`` returns for a numbered Phase
    listing) is looked up by absolute frame number, and ``first_frame_number`` is
    ignored. A gap in the Phase listing, or a channel that starts on another frame,
    therefore does not move the lookup.

    A plain list is positional, indexed by ``frame_number - first_frame_number``. Take
    ``first_frame_number`` from the unfiltered sorted listing, so that index 0 lines up
    with ``shifts[0]``.

    Returns ``(0.0, 0.0)`` when there is no shift list or the frame has no entry. The
    frame is then written unstabilised. With ``warn_context``, a frame missing from a
    list is warned about; an absent or empty list is not. A caller whose coverage is
    meant to be partial passes ``warn_context=None``.
    """
    if not shifts:
        return 0.0, 0.0
    by_frame = getattr(shifts, "_by_frame", None)
    if by_frame is not None:
        found = by_frame.get(frame_number)
        if found is not None:
            return found
    else:
        idx = frame_number - first_frame_number
        if 0 <= idx < len(shifts):
            return shifts[idx]
    if warn_context is not None:
        logger.warning(
            "%s: frame number %d has no stabilisation shift (of %d) — "
            "writing unstabilised",
            warn_context,
            frame_number,
            len(shifts),
        )
    return 0.0, 0.0


def _prepare_ecc_input(region: np.ndarray) -> np.ndarray | None:
    if region.size == 0:
        return None
    arr = np.asarray(region, dtype=np.float32)
    if not arr.flags["C_CONTIGUOUS"]:
        arr = np.ascontiguousarray(arr)
    std = float(arr.std())
    if std < 1e-6:
        return None
    return (arr - float(arr.mean())) / (std + 1e-6)


def _to_uint8_norm(a: np.ndarray) -> np.ndarray:
    a = a.astype(np.float32) - a.min()
    rng = float(a.max())
    if rng <= 1e-6:
        return np.zeros_like(a, dtype=np.uint8)
    return np.clip((a / rng) * 255.0, 0, 255).astype(np.uint8)


def _compute_shift_ecc(
    ref_prepared: np.ndarray | None,
    target_region: np.ndarray,
) -> tuple[float, float] | None:
    import cv2

    if ref_prepared is None:
        return None
    target = _prepare_ecc_input(target_region)
    if target is None or target.shape != ref_prepared.shape:
        return None
    warp = np.eye(2, 3, dtype=np.float32)
    criteria = (
        cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT,
        _ECC_MAX_ITERS,
        _ECC_EPS,
    )
    try:
        # getattr: the cv2 stubs omit gaussFiltSize, which is how an earlier edit came
        # to drop the argument (68def1e1) and leave the value to the default.
        find_ecc = getattr(cv2, "findTransformECC")
        _, warp_matrix = find_ecc(
            ref_prepared,
            target,
            warp,
            cv2.MOTION_TRANSLATION,
            criteria,
            None,
            _ECC_GAUSS_FILT_SIZE,
        )
        return -float(warp_matrix[0, 2]), -float(warp_matrix[1, 2])
    except (cv2.error, ValueError):
        return None


def _compute_shift_template(
    ref_u8: np.ndarray,
    gray: np.ndarray,
    sx0: int,
    sy0: int,
    sx1: int,
    sy1: int,
    max_shift: int,
) -> tuple[float, float]:
    import cv2

    h, w = gray.shape[:2]
    gx0, gy0 = max(0, sx0 - max_shift), max(0, sy0 - max_shift)
    gx1, gy1 = min(w, sx1 + max_shift), min(h, sy1 + max_shift)
    if gx1 <= gx0 or gy1 <= gy0:
        return 0.0, 0.0
    search = gray[gy0:gy1, gx0:gx1]
    if search.size == 0 or ref_u8.size == 0:
        return 0.0, 0.0
    try:
        res = cv2.matchTemplate(_to_uint8_norm(search), ref_u8, cv2.TM_CCOEFF_NORMED)
        _, _, _, max_loc = cv2.minMaxLoc(res)
        tx = float(max(-max_shift, min(max_shift, sx0 - (gx0 + int(max_loc[0])))))
        ty = float(max(-max_shift, min(max_shift, sy0 - (gy0 + int(max_loc[1])))))
        return tx, ty
    except (cv2.error, ValueError) as exc:
        logger.warning("Template-match shift failed: %s", exc)
        return 0.0, 0.0


def _stab_shifts_from_config(
    config: Mapping[str, Any],
    pos_name: str,
    tiff_root: Path,
    *,
    unreadable: list[Path] | None = None,
    only_frame: int | None = None,
) -> list[tuple[float, float]] | None:
    """Compute per-frame (tx, ty) stabilisation shifts from config, or None.

    Reads stabilization_rect from config, runs ECC on the Phase channel.
    Returns None when no stabilization_rect is configured for this position.

    A frame that cannot be read gets ``(0, 0)`` — this run cannot do better —
    and is appended to *unreadable* when the caller passes a list, so a caller
    that caches can decline to persist a failure as a value.

    ``only_frame`` measures that frame's shift alone, for a preview of it. Each shift
    is taken against the first frame and no other, so it is the shift a full pass gives.
    """
    stab_rect = _stab_rect_from_config(config, pos_name)
    if stab_rect is None:
        return None

    # A chamber's frames are its source image's.
    pos_dir = tiff_root / source_position(config, pos_name)
    if not pos_dir.is_dir():
        logger.error(
            "Stabilisation configured for %s but TIFF dir not found: %s",
            pos_name,
            pos_dir,
        )
        return None

    phase_dir = _find_phase_channel_dir(pos_dir)
    if phase_dir is None:
        logger.error(
            "Stabilisation configured for %s but no Phase channel dir found under %s",
            pos_name,
            pos_dir,
        )
        return None

    frame_paths = _list_tiff_files(phase_dir)
    if not frame_paths:
        logger.error(
            "Stabilisation configured for %s but no TIFF files found in %s",
            pos_name,
            phase_dir,
        )
        return None

    if only_frame is not None:
        frame_paths = [
            path
            for i, path in enumerate(frame_paths)
            if i == 0 or _frame_number_from_name(path) == only_frame
        ]

    # Phase's own record entry decides, never the config.
    restore = restore_export_contrast(config, tiff_root, pos_name, phase_dir.name)
    # The stabilisation rect is drawn on the TURNED frame, so ECC registers turned
    # frames; at 0 `rotate_frame` hands the frame back untouched.
    rotation = _rotation_from_config(config, pos_name)

    def read(path: Path) -> np.ndarray | None:
        frame = _read_stab_frame(path, restore_contrast=restore)
        return None if frame is None else rotate_frame(frame, rotation)

    ref_arr = read(frame_paths[0])
    if ref_arr is None:
        logger.error(
            "Stabilisation configured for %s but its reference frame %s is "
            "unreadable — the position is NOT stabilised",
            pos_name,
            frame_paths[0],
        )
        return None

    h0, w0 = ref_arr.shape[:2]
    sx0, sy0, sx1, sy1 = stab_rect
    sx0, sx1 = max(0, min(sx0, w0)), max(0, min(sx1, w0))
    sy0, sy1 = max(0, min(sy0, h0)), max(0, min(sy1, h0))
    if sx1 <= sx0 or sy1 <= sy0:
        return None

    ref_gray = _to_gray(ref_arr)
    ref_stab = ref_gray[sy0:sy1, sx0:sx1]
    ref_ecc = _prepare_ecc_input(ref_stab)
    ref_u8 = _to_uint8_norm(ref_stab)

    shifts: list[tuple[float, float]] = [(0.0, 0.0)]
    failed: list[Path] = []
    for path in frame_paths[1:]:
        frame = read(path)
        if frame is None:
            shifts.append((0.0, 0.0))
            failed.append(path)
            continue
        gray = _to_gray(frame)
        roi = gray[sy0:sy1, sx0:sx1]
        shift = _compute_shift_ecc(ref_ecc, roi)
        if shift is None:
            shift = _compute_shift_template(
                ref_u8, gray, sx0, sy0, sx1, sy1, _MAX_SHIFT
            )
        shifts.append(shift)

    if failed:
        logger.warning(
            "%s: %d Phase frame(s) unreadable during stabilisation — written "
            "unstabilised this run: %s",
            pos_name,
            len(failed),
            ", ".join(p.name for p in failed[:5]) + (" …" if len(failed) > 5 else ""),
        )
        if unreadable is not None:
            unreadable.extend(failed)
    return _stab_shifts_with_frames(
        shifts, [_frame_number_from_name(p) for p in frame_paths]
    )


# Why a cached sidecar could not be used, in the words the log line and
# data_quality's verdict both carry. Each names a distinct FACT about the record
# — "there is none" and "there is one and it describes other inputs" are
# different answers, and a reader that collapses them cannot say whether a run
# has ever been stabilised.
_STAB_NOT_CONFIGURED = "no stabilisation configured for this position"
_STAB_MISS_ABSENT = "no cached shifts (sidecar absent)"
_STAB_MISS_UNREADABLE = "sidecar unreadable"
_STAB_MISS_MALFORMED = "sidecar malformed"
_STAB_MISS_RECT = "stabilization_rect changed since the sidecar was written"
_STAB_MISS_ROTATION = "the image's rotation changed since the sidecar was written"
_STAB_MISS_INPUTS = "Phase TIFFs changed since the sidecar was written"
_STAB_MISS_UNLISTABLE = "Phase TIFFs could not be listed"
_STAB_MISS_LEGACY = (
    "sidecar predates frame numbers and no longer matches the Phase listing"
)
_STAB_MISS_CONTRAST = (
    "sidecar was computed without the export's contrast restored on read"
)


def _stab_restores_contrast(
    config: Mapping[str, Any], tiff_root: Path, pos_name: str
) -> bool:
    """`restore_export_contrast` for the position's ECC reference channel: whether
    its shifts are computed on the stretched bytes of a raw export."""
    pos_dir = tiff_root / source_position(config, pos_name)
    phase_dir = _find_phase_channel_dir(pos_dir) if pos_dir.is_dir() else None
    return phase_dir is not None and restore_export_contrast(
        config, tiff_root, pos_name, phase_dir.name
    )


class _PhaseListing(NamedTuple):
    """What one scan of a position's Phase channel says about its TIFFs."""

    frames: list[int]
    fingerprint: str


class StabCacheRead(NamedTuple):
    """The result of reading the stabilisation sidecar WITHOUT computing anything.

    ``shifts`` is None exactly when ``reason`` is set. ``restamp`` marks a record
    this read had to complete in memory — a legacy sidecar it numbered from the
    listing, or one with no input fingerprint: the shifts are usable as they
    stand, and a caller that is ALLOWED to write may persist the missing keys so
    the next read is cheap. A read-only caller ignores it, which is the whole
    point of splitting this out of ``_load_stab_shifts``.
    """

    shifts: list[tuple[float, float]] | None
    reason: str | None
    restamp: bool = False
    listing: _PhaseListing | None = None


def _stab_sidecar_path(
    tiff_root: Path, pos_name: str, config: Mapping[str, Any] | None = None
) -> Path:
    """Where ``pos_name``'s stabilisation shifts are cached.

    ``Tiff/<PosNN>/meta/stabilisation_shifts.json``; a chamber's sits
    in its source image's ``meta/`` under its own name, since two chambers of one
    image have their own stab rects and would overwrite one shared file.
    """
    source = source_position(config, pos_name) if config is not None else pos_name
    if source != pos_name:
        # chamber-source-exempt: `source` is the resolved source image
        return tiff_root / source / "meta" / f"stabilisation_shifts_{pos_name}.json"
    # chamber-source-exempt: a plain position is its own source
    return tiff_root / pos_name / "meta" / "stabilisation_shifts.json"


def _phase_listing(pos_dir: Path) -> _PhaseListing | None:
    """Frame numbers + an input fingerprint for *pos_dir*'s Phase TIFFs.

    ONE ``scandir``: the frame numbers come from the names, the fingerprint from
    ``(name, size)`` per file. Deliberately NOT ``fingerprint_inputs``
    (``_helpers/resume.py``), which also folds in ``st_mtime_ns`` — the ``Tiff/``
    tree is COPIED routinely here ("work locally" staging moves it between the
    share and local disk), and a copy that preserves every byte does not
    reliably preserve a nanosecond mtime across filesystems, so an mtime-keyed
    sidecar would recompute ECC (~90 ms/frame) for every position after every
    copy-back. A size survives that copy and still moves on a re-export at a
    different frame range, ROI or bit depth; the residual it cannot see is a
    rewrite that keeps both the name and the byte count, which for a
    deterministic export of the same plane is also a no-op for stabilisation.
    """
    try:
        phase_dir = _find_phase_channel_dir(pos_dir)
        if phase_dir is None:
            return None
        sized: list[tuple[str, int]] = []
        with os.scandir(phase_dir) as entries:
            for entry in entries:
                if not entry.is_file() or entry.name.startswith("."):
                    continue
                if (
                    os.path.splitext(entry.name)[1].lower()
                    not in {
                        ".tif",
                        ".tiff",
                    }  # listing-exempt: one scandir gives names AND sizes (CIFS); dot-files skipped above
                ):
                    continue
                sized.append((entry.name, entry.stat().st_size))
    except OSError:
        return None
    sized.sort()
    digest = hashlib.sha256()
    for name, size in sized:
        digest.update(f"{name}|{size}".encode())
    return _PhaseListing(
        sorted(_frame_number_from_name(Path(name)) for name, _ in sized),
        "sha256:" + digest.hexdigest(),
    )


def phase_frame_numbers(pos_dir: Path) -> list[int]:
    """The absolute frame numbers of *pos_dir*'s Phase listing (``[]`` if none).

    What `scope.crop_stab_geometry_refusal` is handed lazily, to say a crop
    rectangle was drawn on a frame the export no longer holds.

    Args:
        pos_dir: One position's export directory, ``Tiff/PosNN/``; its Phase
            channel's TIFF names give the numbers.
    """
    listing = _phase_listing(pos_dir)
    return list(listing.frames) if listing is not None else []


# The Phase frame a position's rectangles are drawn on and bounded by. Lives here
# (not in the webapp) so a stage can ask the frame's size where it applies a rect
# (`scope.crop_stab_geometry_refusal`); the webapp re-imports these.
def _find_sample_image_in_tiff_root(tiff_root: Path, pos_name: str) -> Path | None:
    # Key the path-scan cache by the position directory's mtime so a bio2tiff
    # (re-)export busts a stale result, including a previously cached
    # "no image yet". `pos_name` is an ACQUIRED position: a chamber's caller
    # passes `source_position(...)`.
    pos_dir = tiff_root / pos_name  # chamber-source-exempt: given the source
    try:
        # The CHANNEL directories too, not just the position. The search descends
        # into them and caches both a found path and a None, but the key was the
        # POSITION's mtime — which does not change when the first TIFF appears
        # inside an existing `Pos01/Phase`, or when the selected file is replaced
        # or deleted. So the preview kept reporting no image after the images
        # arrived, or kept naming a file that is gone.
        stamp: tuple[int, ...] = (pos_dir.stat().st_mtime_ns,) + tuple(
            sorted(
                child.stat().st_mtime_ns
                for child in pos_dir.iterdir()
                if child.is_dir()
            )
        )
    except OSError:
        return None
    return _find_sample_image_cached(tiff_root, pos_name, stamp)


def _frame_order(path: Path) -> tuple[int, str]:
    """Numeric frame order, so ``Phase_1000`` follows ``Phase_999``."""
    return (_frame_number_from_name(path), path.name)


@functools.lru_cache(maxsize=256)
def _find_sample_image_cached(
    tiff_root: Path, pos_name: str, _dir_stamp: tuple[int, ...]
) -> Path | None:
    pos_dir = tiff_root / pos_name  # chamber-source-exempt: given the source
    if not pos_dir.exists():
        return None

    def first_image(folder: Path) -> Path | None:
        # `is_real_data_file` filters AppleDouble sidecars, which SORT FIRST and
        # are not readable images — so the preview picked one and showed
        # nothing.
        for suffix in ("*.tif", "*.tiff", "*.png", "*.jpg", "*.jpeg"):
            direct = sorted(
                (p for p in folder.glob(suffix) if is_real_data_file(p)),
                key=_frame_order,
            )
            if direct:
                return direct[0]
            deep = sorted(
                (p for p in folder.rglob(suffix) if is_real_data_file(p)),
                key=_frame_order,
            )
            if deep:
                return deep[0]
        return None

    subdirs = sorted(path for path in pos_dir.iterdir() if path.is_dir())
    phase_dirs = [path for path in subdirs if is_phase_channel(path.name)]
    for channel_dir in phase_dirs:
        sample = first_image(channel_dir)
        if sample is not None:
            return sample

    root_phase = sorted(
        (
            path
            for path in pos_dir.glob("*.tif*")
            if is_real_data_file(path) and is_phase_channel(path.stem)
        ),
        key=_frame_order,
    )
    if root_phase:
        return root_phase[0]

    for channel_dir in subdirs:
        if channel_dir in phase_dirs:
            continue
        phase_files = sorted(
            (
                path
                for path in channel_dir.rglob("*.tif*")
                if is_real_data_file(path) and is_phase_channel(path.stem)
            ),
            key=_frame_order,
        )
        if phase_files:
            return phase_files[0]

    sample = first_image(pos_dir)
    if sample is not None:
        return sample
    return None


def crop_mask_shape_refusal(
    frame_shape: Sequence[int], mask_shape: Sequence[int]
) -> str | None:
    """Why a position's crop no longer fits its masks, or ``None``.

    Segmentation cut its masks from the crop rectangle as it was then; when the
    rectangle has been redrawn since, the cropped frames differ in size from the
    masks and nothing measured on them lines up.

    Args:
        frame_shape: ``(height, width)`` of a raw frame through today's crop.
        mask_shape: ``(height, width)`` of the position's segmentation masks.
    """
    frame = tuple(int(v) for v in frame_shape)
    mask = tuple(int(v) for v in mask_shape)
    if frame == mask:
        return None
    return (
        f"the crop rectangle gives {frame[1]}x{frame[0]} px frames but the masks are "
        f"{mask[1]}x{mask[0]} px: the crop was redrawn after segmentation. Re-run "
        "segmentation and tracking for this position, or restore its crop"
    )


def raw_tiffs_refusal(
    config: Mapping[str, Any], pos_name: str, tiff_root: Path, channels: Iterable[str]
) -> str | None:
    """Why ``pos_name``'s raw TIFFs cannot be read as one image per frame, or ``None``.

    Two files of a channel whose names end in one frame number are one frame to
    every stage: drift correction switched itself off for the position, or a
    strain got no masks, at rc=0. A file holding a stack was read
    as one image, which gave empty masks at rc=0. An export never
    writes either; TIFFs made elsewhere can. Asked beside
    `crop_stab_geometry_refusal` by every stage that reads the raw frames; the
    caller fails THAT position with the message. ``Phase`` is always asked: the
    drift correction of every channel is measured on it. Only a channel's first
    file is opened; a stack further on is an unreadable frame (`_load_image`).

    Args:
        config: The experiment config; it names a chamber's source image.
        pos_name: The position or chamber to ask about.
        tiff_root: The raw ``Tiff/`` root.
        channels: The channels the stage reads; one with no folder is skipped.
    """
    pos_dir = tiff_root / source_position(config, pos_name)
    if not pos_dir.is_dir():
        return None
    dirs = {pos_dir / str(ch) for ch in channels}
    phase_dir = _find_phase_channel_dir(pos_dir)
    if phase_dir is not None:
        dirs.add(phase_dir)
    for ch_dir in sorted(dirs):
        files = _list_tiff_files(ch_dir) if ch_dir.is_dir() else []
        named: dict[int, Path] = {}
        for path in files:
            frame = _frame_number_from_name(path)
            if frame < 0:
                continue
            if frame in named:
                return (
                    f"{pos_name}: {ch_dir.name} has two files for frame {frame} "
                    f"({named[frame].name}, {path.name}); the frame number is the "
                    "last number in the file name, so rename the files to end in it"
                )
            named[frame] = path
        n_images = _images_in_tiff(files[0]) if files else 1
        if n_images > 1:
            return (
                f"{pos_name}: {ch_dir.name}/{files[0].name} holds {n_images} images; "
                "save one image per file, its name ending in the frame number"
            )
    return None


def _images_in_tiff(path: Path) -> int:
    """How many 2-D images ``path`` holds, from its header; 1 when unreadable
    (`_load_image` answers for such a frame). Colour samples are one image."""
    try:
        import tifffile

        with tifffile.TiffFile(str(path)) as handle:
            series = handle.series[0]
            return math.prod(
                n
                for axis, n in zip(series.axes, series.shape, strict=True)
                if axis not in "YXS"
            )
    except Exception:  # noqa: BLE001 - probe
        logger.debug("could not read the header of %s", path, exc_info=True)
        return 1


def _position_frame_shape(tiff_root: Path, pos_name: str) -> tuple[int, int] | None:
    """``(height, width)`` of one position's Phase frame, or ``None``.

    Read from the image rather than assumed constant: the hand-labelled set that
    validated the seeder spans frame heights of 1024 and 2048 (two
    magnifications), so a shape borrowed from another position would place the
    rect at the wrong scale.
    """
    image = _find_sample_image_in_tiff_root(tiff_root, pos_name)
    if image is None:
        return None
    try:
        from PIL import Image

        with Image.open(image) as handle:
            width, height = handle.size
    except Exception:  # noqa: BLE001 - besteffort
        logger.debug("[crop] could not size a frame for %s", pos_name, exc_info=True)
        return None
    return (int(height), int(width))


def _read_stab_shifts_cached(
    config: Mapping[str, Any],
    pos_name: str,
    tiff_root: Path,
) -> StabCacheRead:
    """Read the stabilisation sidecar. Never runs ECC, never writes.

    Sidecar: ``tiff_root / pos_name / "meta" / "stabilisation_shifts.json"``. It is
    accepted only while it still describes the inputs it was computed from: the
    configured ``stabilization_rect``, the Phase frame numbers and the Phase input
    fingerprint (``_phase_listing``). A re-export of other frames leaves the sidecar in
    place, so the rectangle alone is not enough.

    A sidecar written before the last two were recorded is kept, because a new ECC pass
    takes long. It is accepted while the Phase listing still has the same length, and
    returned with ``restamp=True``, so a caller that can compute records the missing
    keys. Until then, a replaced listing of the same length goes unnoticed.

    Returns ``(None, reason)`` when the cache cannot be used, also when the position has
    no ``stabilization_rect``.
    """
    import json

    rect = _stab_rect_from_config(config, pos_name)
    if rect is None:
        return StabCacheRead(None, _STAB_NOT_CONFIGURED)

    sidecar_path = _stab_sidecar_path(tiff_root, pos_name, config)
    if not sidecar_path.is_file():
        return StabCacheRead(None, _STAB_MISS_ABSENT)
    try:
        with open(sidecar_path) as fh:
            cached = json.load(fh)
    except (OSError, ValueError):
        return StabCacheRead(None, _STAB_MISS_UNREADABLE)

    if not isinstance(cached, dict) or not isinstance(cached.get("shifts"), list):
        return StabCacheRead(None, _STAB_MISS_MALFORMED)
    if cached.get("rect") != rect:
        return StabCacheRead(None, _STAB_MISS_RECT)
    # Written only when turned, so a sidecar from before rotation reads as 0. An
    # unreadable angle is not a cache question: the stage refuses it.
    try:
        rotation = _rotation_from_config(config, pos_name)
    except ValueError:
        return StabCacheRead(None, _STAB_MISS_ROTATION)
    try:
        cached_rotation = float(cached.get("rotation_deg") or 0.0)
    except (TypeError, ValueError):
        return StabCacheRead(None, _STAB_MISS_MALFORMED)
    if cached_rotation != rotation:
        return StabCacheRead(None, _STAB_MISS_ROTATION)
    cached_shifts: list[tuple[float, float]] = []
    for entry in cached["shifts"]:
        if not isinstance(entry, list | tuple) or len(entry) != 2:
            return StabCacheRead(None, _STAB_MISS_MALFORMED)
        try:
            cached_shifts.append((float(entry[0]), float(entry[1])))
        except (TypeError, ValueError):
            return StabCacheRead(None, _STAB_MISS_MALFORMED)

    listing = _phase_listing(tiff_root / source_position(config, pos_name))
    if listing is None:
        return StabCacheRead(None, _STAB_MISS_UNLISTABLE)
    # Shifts computed on a raw export WITHOUT the stretch restored (by code from
    # before the door) are not this code's shifts; present only when restoring, so
    # a stretched tree's sidecar is read as before.
    if bool(cached.get("restores_contrast")) != _stab_restores_contrast(
        config, tiff_root, pos_name
    ):
        return StabCacheRead(None, _STAB_MISS_CONTRAST)

    frames = cached.get("frames")
    if isinstance(frames, list):
        try:
            frame_numbers = [int(f) for f in frames]
        except (TypeError, ValueError):
            return StabCacheRead(None, _STAB_MISS_MALFORMED)
        if frame_numbers != listing.frames:
            return StabCacheRead(None, _STAB_MISS_INPUTS)
        fingerprint = cached.get("phase_inputs")
        if isinstance(fingerprint, str) and fingerprint != listing.fingerprint:
            return StabCacheRead(None, _STAB_MISS_INPUTS)
        return StabCacheRead(
            _stab_shifts_with_frames(cached_shifts, frame_numbers),
            None,
            restamp=not isinstance(fingerprint, str),
            listing=listing,
        )

    if len(listing.frames) != len(cached_shifts):
        return StabCacheRead(None, _STAB_MISS_LEGACY)
    return StabCacheRead(
        _stab_shifts_with_frames(cached_shifts, listing.frames),
        None,
        restamp=True,
        listing=listing,
    )


def _load_stab_shifts(
    config: Mapping[str, Any],
    pos_name: str,
    tiff_root: Path,
) -> list[tuple[float, float]] | None:
    """Return per-frame stabilisation shifts, computing them when the cache misses.

    The compute-capable door. What counts as a valid cache lives in
    ``_read_stab_shifts_cached``, which the read-only callers share, so the two
    cannot drift into disagreeing about it; this one adds the halves a read-only
    QC stage must not have — the ECC recompute and the sidecar write.
    """
    rect = _stab_rect_from_config(config, pos_name)
    if rect is None:
        return None

    sidecar_path = _stab_sidecar_path(tiff_root, pos_name, config)
    cached = _read_stab_shifts_cached(config, pos_name, tiff_root)
    if cached.shifts is not None:
        if cached.restamp:
            _write_stab_sidecar(
                sidecar_path,
                rect,
                cached.shifts,
                phase_inputs=cached.listing.fingerprint if cached.listing else None,
                restores_contrast=_stab_restores_contrast(config, tiff_root, pos_name),
                rotation_deg=_rotation_from_config(config, pos_name),
            )
        return cached.shifts
    if cached.reason != _STAB_MISS_ABSENT:
        logger.info(
            "Stabilisation cache for %s not usable (%s) — recomputing",
            pos_name,
            cached.reason,
        )

    unreadable: list[Path] = []
    shifts = _stab_shifts_from_config(
        config, pos_name, tiff_root, unreadable=unreadable
    )
    if shifts is not None and unreadable:
        # A read failure is not a shift. Cached, its zero would answer every later
        # stage permanently — the fingerprint is (name, size), so a transient CIFS
        # hiccup never invalidates it. This stage uses the shifts in hand; the next
        # caller retries the read.
        logger.warning(
            "Stabilisation sidecar for %s NOT written: %d frame(s) were unreadable",
            pos_name,
            len(unreadable),
        )
    elif shifts is not None:
        logger.info(
            "Computed stabilisation shifts for %s (%d frames)", pos_name, len(shifts)
        )
        listing = _phase_listing(tiff_root / source_position(config, pos_name))
        _write_stab_sidecar(
            sidecar_path,
            rect,
            shifts,
            phase_inputs=listing.fingerprint if listing else None,
            restores_contrast=_stab_restores_contrast(config, tiff_root, pos_name),
            rotation_deg=_rotation_from_config(config, pos_name),
        )

    return shifts


def _write_stab_sidecar(
    sidecar_path: Path,
    rect: Any,
    shifts: list[tuple[float, float]],
    *,
    phase_inputs: str | None = None,
    restores_contrast: bool = False,
    rotation_deg: float = 0.0,
) -> None:
    """Write the sidecar self-describing: the rect, the frame numbers the shifts
    belong to, the identity of the Phase TIFFs they were computed from, (only
    then) that a raw export's contrast was restored on read, and
    (only when turned) the image's rotation."""
    payload: dict[str, Any] = {"rect": rect, "shifts": [list(s) for s in shifts]}
    if rotation_deg:
        payload["rotation_deg"] = float(rotation_deg)
    frames = getattr(shifts, "frames", None)
    if frames is not None:
        payload["frames"] = list(frames)
    if phase_inputs:
        payload["phase_inputs"] = phase_inputs
    if restores_contrast:
        payload["restores_contrast"] = True
    try:
        sidecar_path.parent.mkdir(parents=True, exist_ok=True)
        save_json_atomic(sidecar_path, payload)
    except OSError as exc:
        # Not fatal (the shifts are in hand), but every later call recomputes
        # ECC (~90 ms/frame) until it can write, so say so.
        logger.warning("Stabilisation sidecar not written (%s): %s", sidecar_path, exc)


def label_outlines(labels: np.ndarray) -> np.ndarray:
    """``labels`` on each cell's outline and 0 elsewhere.

    The one outline of a label image: the shadow mask subtracts it and the
    segmentation preview draws it. Segmentation wrote it beside every mask as
    ``<stem>_cp_outlines.tif`` until 2027-01-01.

    Args:
        labels: A 2-D label image, 0 = background.
    """
    from skimage.segmentation import find_boundaries

    return np.where(find_boundaries(labels, mode="inner"), labels, np.uint16(0))


def _load_image(path: Path, *, mode: str = "keep") -> np.ndarray | None:
    """Read a TIFF via tifffile, preserving the native dtype.

    ``mode="keep"`` returns the array as stored (used by denoising and
    segmentation). ``mode="gray"`` collapses a 3-channel RGB image to 2D by
    averaging the colour axis (used by optical flow); 2-D inputs such as masks
    pass through unchanged. tifffile yields true RGB order for colour TIFFs, so
    no BGR↔RGB swap is needed. Returns None on an unreadable or empty file, and on
    one holding a stack of images, which is no frame.
    """
    try:
        import tifffile

        img = tifffile.imread(str(path))
        if img is None or getattr(img, "size", 0) == 0:
            return None
        img = np.asarray(img)
        if img.ndim > 2 and img.shape[-1] not in (3, 4):
            img = img.squeeze()  # an axis of length 1 is no stack
        if img.ndim > 3 or (img.ndim == 3 and img.shape[-1] not in (3, 4)):
            logger.warning(
                "%s holds a stack of shape %s, not one image.", path, img.shape
            )
            return None
        if mode == "gray":
            img = _to_gray(img)
        return img
    except Exception:  # noqa: BLE001 - besteffort
        # A single unreadable/corrupt frame must not crash the batch; callers
        # treat None as "skip this frame".
        return None


@overload
def _as_exported(
    img: np.ndarray, channel: str, *, restore_contrast: bool
) -> np.ndarray: ...
@overload
def _as_exported(
    img: np.ndarray | None, channel: str, *, restore_contrast: bool
) -> np.ndarray | None: ...
def _as_exported(
    img: np.ndarray | None, channel: str, *, restore_contrast: bool
) -> np.ndarray | None:
    """A channel TIFF frame as a stretched export would have written it.

    With ``restore_contrast`` (`restore_export_contrast`, resolved once per position
    and channel by the caller), the export's own `adjust_contrast` on the FULL frame
    as read: its percentiles come from the uncropped frame, so it must run before
    any shift or crop. Same function on the same uint16 frame, so the result is the
    stretched export's TIFF bit for bit. Otherwise (and for an unreadable frame,
    `None`) the frame is returned as it is.

    Args:
        img: The frame as `_load_image` returned it.
        channel: The channel directory name (`is_phase_channel` picks the form).
        restore_contrast: Whether this frame comes from a raw export that the
            reading stage must stretch itself.
    """
    if img is None or not restore_contrast:
        return img
    from friendchip.image.contrast import adjust_contrast

    return adjust_contrast(img, is_phase=is_phase_channel(channel))


#: The thresholding modes the wavelet method runs with: skimage's
#: ``denoise_wavelet`` modes, stated once. The stage resolves
#: ``denoising.params.wavelet_mode`` against it through `_resolve_choice` and the
#: webapp's save imports it, so a value saved is a value the stage can run; an
#: unknown one raised on every frame.
WAVELET_MODES: tuple[str, ...] = ("hard", "soft")

DENOISING_METHODS: dict[str, dict[str, Any]] = OrderedDict(
    [
        (
            "wavelet",
            {
                "label": "Wavelet (BayesShrink + CLAHE)",
                "params": {"strength": 5, "wavelet_mode": "hard"},
            },
        ),
        (
            "tv_chambolle",
            {
                "label": "Total variation (Chambolle)",
                "params": {"weight": 0.1, "eps": 2e-4},
            },
        ),
        (
            "bilateral",
            {
                "label": "Bilateral filter",
                "params": {"sigma_color": 0.05, "sigma_spatial": 3.0},
            },
        ),
        (
            "nl_means",
            {
                "label": "Non-local Means",
                "params": {
                    "h": 0.1,
                    "patch_size": 5,
                    "patch_distance": 6,
                    "fast_mode": True,
                },
            },
        ),
    ]
)

DEFAULT_DENOISING_METHOD = "wavelet"

#: Accepted spellings for a denoising method, mapped to the canonical key. THE
#: table: the denoising stage, the movies' LIF-direct path and the webapp's settings
#: save each once kept a copy, and the copies had drifted in what they accepted.
#: One table now, so a fourth copy cannot be made from one of them.
DENOISING_METHOD_ALIASES: dict[str, str] = {
    "speckle": "wavelet",
    "wavelet": "wavelet",
    "tv": "tv_chambolle",
    "tv_chambolle": "tv_chambolle",
    "tvchambolle": "tv_chambolle",
    "bilateral": "bilateral",
    "nl_means": "nl_means",
    "nlmeans": "nl_means",
    "nl-means": "nl_means",
}


def resolve_denoising_method(value: Any, *, setting: str = "denoising.method") -> str:
    """The one door for ``denoising.method`` -> a key of :data:`DENOISING_METHODS`.

    Wraps :func:`_resolve_choice` with this scalar's alias table and default, so
    every reader accepts the same spellings and an unrecognised one is REPORTED
    rather than silently substituted.

    Why this scalar earns a named door rather than a bare ``_resolve_choice`` call:
    it is read from four places (the denoising runner, ``movies``' LIF-direct mode,
    ``segmentation``'s denoised-root lookup, and the webapp's settings patch), and
    a wrong answer changes the PIXELS every downstream stage segments, tracks and
    measures. The knock-on is the part that is easy to miss — ``denoising.params``
    are per-method, so a value that falls back also carries the user's tuned
    parameters onto a method whose parameter names do not match, and they are
    dropped by the per-method filter without a word.

    Args:
        value: The configured method (any accepted spelling, case-insensitive);
            blank gives the default, ``"wavelet"``, silently, and an unknown
            value warns and gives the default.
        setting: The config key named in that warning.
    """
    return _resolve_choice(
        value,
        DENOISING_METHODS,
        DEFAULT_DENOISING_METHOD,
        setting=setting,
        aliases=DENOISING_METHOD_ALIASES,
    )


#: The wavelet mode a blank or unknown ``wavelet_mode`` runs with.
DEFAULT_WAVELET_MODE: str = DENOISING_METHODS["wavelet"]["params"]["wavelet_mode"]


def resolve_wavelet_mode(params: Mapping[str, Any]) -> str:
    """The wavelet mode ``params`` runs with, a member of `WAVELET_MODES`.

    Read through `_resolve_choice`: a case variant gives its
    canonical spelling, blank or absent gives `DEFAULT_WAVELET_MODE` in silence,
    and an unknown value warns once and gives the default.

    Args:
        params: The wavelet method's parameters (``denoising.params``).
    """
    return _resolve_choice(
        params.get("wavelet_mode"),
        WAVELET_MODES,
        DEFAULT_WAVELET_MODE,
        setting="denoising.params.wavelet_mode",
    )


#: Each parameter's floor below which the denoising stage cannot use it, with why,
#: as ``(method, parameter) -> (floor, inclusive, reason)``.
#: An inclusive floor admits the floor itself ("at least 1"); an exclusive one
#: does not ("above 0").
_DENOISING_PARAM_FLOORS: dict[tuple[str, str], tuple[float, bool, str]] = {
    # 0 is usable: the filter then leaves the frame alone and the contrast steps
    # after it still run.
    ("wavelet", "strength"): (
        0.0,
        True,
        "wavelet strength must be at least 0; the filter squares it, so a negative "
        "one denoises as its positive value does, in a folder named for the "
        "negative one.",
    ),
    ("tv_chambolle", "weight"): (
        0.0,
        False,
        "TV-Chambolle weight must be above 0; at 0 or below the denoising stage "
        "fails every frame.",
    ),
    ("bilateral", "sigma_spatial"): (
        0.0,
        False,
        "bilateral sigma spatial must be above 0; at 0 the denoising stage writes "
        "NaN pixels into every frame, and a negative one is not a distance.",
    ),
    ("nl_means", "patch_size"): (
        1.0,
        True,
        "NL-means patch size must be at least 1; a patch of no pixels compares "
        "nothing.",
    ),
    ("nl_means", "patch_distance"): (
        1.0,
        True,
        "NL-means patch distance must be at least 1; at 0 the filter leaves every "
        "frame unchanged, and below 0 the denoising stage writes NaN frames.",
    ),
}


def denoising_param_refusal(method: str, params: Mapping[str, Any]) -> str | None:
    """Why the denoising stage cannot use ``params`` for ``method``, or ``None``.

    The stage, `_denoise_image` and the webapp's save all use this rule, so a value
    edited into the config by hand is held to what the page accepts.
    Refused:

    * a value that does not read as a number, or is NaN or infinite;
    * a value under its floor in `_DENOISING_PARAM_FLOORS`;
    * a fraction where a whole number is needed (the wavelet ``strength``, NL-means'
      patch size and distance): 5.7 is refused, 5.0 is 5;
    * anything but a JSON ``true`` or ``false`` for a switch, such as NL-means'
      ``fast_mode``.

    A missing parameter takes its default. A key that the method does not use is not
    checked.

    Args:
        method: A key of `DENOISING_METHODS`; an unknown one has no parameters
            and gives ``None``.
        params: The parameters the method would run with
            (``denoising.params``).

    Returns:
        One sentence naming ``denoising.params.<name>``, the value as given and
        why the stage cannot use it; ``None`` when every parameter is usable.
    """
    defaults = DENOISING_METHODS.get(method, {}).get("params", {})
    for key, default in defaults.items():
        if isinstance(default, bool):
            given = params.get(key, default)
            if not isinstance(given, bool):
                return (
                    f"denoising.params.{key} = {given!r} must be true or false "
                    "(unquoted); the denoising stage cannot use it."
                )
            continue
        if not isinstance(default, int | float):
            continue
        given = params.get(key, default)
        named = f"denoising.params.{key} = {given!r}"
        whole = isinstance(default, int)
        try:
            # A whole number spelt as a string must spell one ("7", never "7.5");
            # a number is read as it is and its fraction looked at below.
            value = (
                float(int(given)) if whole and isinstance(given, str) else float(given)
            )
        except (TypeError, ValueError, OverflowError):  # int(inf) overflows
            kind = "a whole number" if whole else "a number"
            return f"{named} is not {kind}; the denoising stage cannot use it."
        if not math.isfinite(value):
            return (
                f"{named} must be a finite number; the denoising stage cannot use it."
            )
        if whole and not value.is_integer():
            # `int()` truncated 5.7 to 5, run in a directory named for 5.7 (
            # user 2026-11-26: refused, never truncated).
            return f"{named} is not a whole number; the denoising stage cannot use it."
        floor = _DENOISING_PARAM_FLOORS.get((method, key))
        if floor is not None:
            bound, inclusive, reason = floor
            if value < bound or (value == bound and not inclusive):
                return f"{named}: {reason}"
    return None


def method_directory_name(method: str, params: Mapping[str, Any]) -> str:
    """The directory one denoising method + its parameters writes under.

    Moved from `runners/denoising.py` (re-exported there) so every READER of the
    denoised tree builds the same name the writer does.

    Args:
        method: A canonical key of `DENOISING_METHODS`; an unknown one gives the
            bare method name.
        params: The method's parameters; only the method's own parameter names
            appear in the name, in their declared order, a missing one at its
            default.
    """
    spec = DENOISING_METHODS.get(method, {})
    defaults = spec.get("params", {})
    parts = [method]
    for name, default in defaults.items():
        value = params.get(name, default)
        if isinstance(value, float):
            formatted = f"{value:g}".replace(".", "p")
        elif isinstance(value, bool):
            formatted = "true" if value else "false"
        else:
            formatted = str(value)
        parts.append(f"{name}_{formatted}")
    return "_".join(parts)


def denoising_params(config: Mapping[str, Any], method: str) -> dict[str, Any]:
    """The parameters ``method`` runs with: ``denoising.params`` for the configured
    method, else that method's defaults — never another method's tuned values.

    Args:
        config: The experiment config (the loaded ``friendchip_config.json``);
            only the ``denoising`` section is read.
        method: The canonical method key asked about; an unknown one gives
            ``{}``.
    """
    denoising = _section(config, "denoising")
    raw = denoising.get("params")
    configured = resolve_denoising_method(denoising.get("method"))
    if not (isinstance(raw, Mapping) and method == configured):
        return dict(DENOISING_METHODS.get(method, {}).get("params", {}))
    params = dict(raw)
    # The mode as it runs, so the directory the stage writes and the one a reader
    # looks for are named by it; a canonical value is left as it is.
    if method == "wavelet" and "wavelet_mode" in params:
        params["wavelet_mode"] = resolve_wavelet_mode(params)
    return params


#: Denoised frames are for SEGMENTATION, never for measuring fluorescence (
#: user 2026-11-14). Said by the denoising stage when it denoises a fluorescence
#: channel, by segmentation when ``use_denoised`` reads one, and on the webapp.
DENOISED_NOT_QUANTITATIVE = (
    "Denoised fluorescence is not quantitative: each frame is stretched on its own, "
    "so frames cannot be compared. Use it for segmentation only. With "
    "segmentation.use_denoised on, strain calls and assignment_confidence are no "
    "longer fluorescence measurements."
)


def resolve_denoise_channels(config: Mapping[str, Any]) -> list[str] | str:
    """The one door for ``denoising.channels``: ``"*"`` or a list of channel names.

    ``"*"``, absent, ``None`` or a blank string mean every selected channel,
    silently; a list (or tuple) is read through ``name_list``, so ``[]`` stays
    empty (the stage's off switch); a bare channel name such as ``"GFP"`` is a
    one-item list. Any other value (a number, a mapping, a boolean) still means
    every channel, but WARNS once, naming the value, as an unknown
    ``denoising.method`` does. The runner, its verifier and
    ``denoised_fluorescence_channels`` all read it here, so the channels the
    stage denoises and the channels the quantification warning names agree.

    Args:
        config: The experiment config; only ``denoising.channels`` is read.
    """
    raw = _section(config, "denoising").get("channels", "*")
    if raw is None:
        return "*"
    if isinstance(raw, (list, tuple)):
        return name_list(raw)
    if isinstance(raw, str):
        name = raw.strip()
        return "*" if name in ("", "*") else [name]
    key = ("denoising.channels", repr(raw))
    if key not in _warned_choices:
        _warned_choices.add(key)
        logger.warning(
            "[config] unknown denoising.channels %r - using '*' (every selected "
            "channel) instead. Valid values: '*', a channel name, a list of "
            "channel names.",
            raw,
        )
    return "*"


def denoised_fluorescence_channels(config: Mapping[str, Any]) -> list[str]:
    """The selected non-Phase channels ``denoising.channels`` denoises (``"*"`` or
    absent = every selected channel). An untargeted channel is only mirrored
    (cropped, unremapped), so it is not listed.

    Args:
        config: The experiment config; ``denoising.channels`` (read through
            ``resolve_denoise_channels``) and the selected channels are read,
            the reporter channels left out when
            ``acquisition.fluorescence_is_expression`` is on.
    """
    wanted = resolve_denoise_channels(config)
    selected = _resolve_channels(config)
    targets = selected if wanted == "*" else [c for c in selected if c in wanted]
    return [c for c in targets if not is_phase_channel(c)]


def configured_denoised_dir(
    config: Mapping[str, Any], source_dir: Path, *, method: Any = None
) -> Path:
    """Where the configured denoising writes (``method`` default ``denoising.method``,
    with `denoising_params`). A path only — no I/O, so a per-redraw preview can key
    on it; whether it exists is `find_denoised_root`'s question.

    Args:
        config: The experiment config (the loaded ``friendchip_config.json``);
            only the ``denoising`` section is read.
        source_dir: The experiment's source directory; the path is under its
            ``Denoised_images/``.
        method: A method to ask about instead of the configured one; ``None``
            or ``""`` uses ``denoising.method``.
    """
    resolved = resolve_denoising_method(
        method
        if method not in (None, "")
        else _section(config, "denoising").get("method")
    )
    return (
        Path(source_dir)
        / DENOISED_DIR_NAME
        / method_directory_name(resolved, denoising_params(config, resolved))
    )


class DenoisedSourceMissing(ValueError):
    """A configured denoising's output is not there, but another method's is."""


def find_denoised_root(
    config: Mapping[str, Any],
    source_dir: Path,
    *,
    method: Any = None,
    strict: bool = True,
) -> Path | None:
    """THE answer to "which denoised tree do I read?".

    The tree the CONFIGURED denoising writes — ``method`` (default
    ``denoising.method``) with `denoising_params` — or nothing in its place. With
    that directory absent and another denoising present, ``strict`` raises
    `DenoisedSourceMissing` (segmentation: never segment a different method's
    frames) and otherwise warns and returns None (movies, a side
    tool, falls back to raw). Three readers used to give three answers: segmentation
    the newest directory, movies the alphabetically first, optical_flow the bare
    method name, which matches nothing the writer names. No ``Denoised_images/``,
    or nothing in it, is None (the raw frames) — said when ``strict`` (the caller
    asked for denoised frames), silent otherwise (a preference, not a request).

    Args:
        config: The experiment config (the loaded ``friendchip_config.json``);
            only the ``denoising`` section is read.
        source_dir: The experiment's source directory, holding
            ``Denoised_images/``.
        method: A method to look for instead of the configured one; ``None`` or
            ``""`` uses ``denoising.method``.
        strict: ``True`` (default) raises `DenoisedSourceMissing` when the
            configured set is absent but another exists; ``False`` warns and
            returns ``None``.
    """
    base = Path(source_dir) / DENOISED_DIR_NAME
    present = (
        sorted(d.name for d in base.iterdir() if d.is_dir()) if base.is_dir() else []
    )
    if not present:
        if strict:
            logger.warning("no denoised set under %s: reading the raw TIFFs", base)
        return None
    candidate = configured_denoised_dir(config, source_dir, method=method)
    if candidate.is_dir():
        return candidate
    message = (
        f"the configured denoising wrote {candidate.name}, which is not in "
        f"{base} (found: {', '.join(present)}). Run denoising with these settings, set "
        "denoising.method/params to the set you mean, or read the raw TIFFs"
    )
    if strict:
        raise DenoisedSourceMissing(
            message + " — a different method's frames are never read."
        )
    logger.warning("%s; reading the raw TIFFs.", message)
    return None


# The scope marker a denoising record carries so a later run can tell WHICH
# parameter set its hash covered. Records written before 2026-09-19 hashed the
# denoising method alone; they carry no marker and are read as legacy (see
# `_denoise_record_params`). Here, beside the geometry it scopes, so the
# stages reading a denoised set ask `denoised_geometry_refusal` from the helpers,
# never from the denoising runner.
PARAMS_SCOPE = "denoise+geometry"


def _geometry_params(config: Mapping[str, Any] | None, pos_name: str) -> dict[str, Any]:
    """The crop and stabilisation the outputs were produced under, for their record.

    Denoising applies the crop and the stabilisation shifts to every frame it writes,
    and `segmentation` reads a denoised channel as already transformed
    (`apply_transform=False`). A moved crop therefore has to make the denoised images
    out of date, as another wavelet level does.

    Both values are read from the config and never computed. A verifier calls this, and
    `_load_stab_shifts` could start an ECC pass from a check that must only read. The
    shifts are derived from the stabilisation rectangle, so the rectangle identifies
    them.
    """
    if config is None:
        return {"crop": None, "stab_rect": None}
    roi = _crop_roi_from_config(config, pos_name)
    return {
        "crop": list(roi) if roi is not None else None,
        "stab_rect": _stab_rect_from_config(config, pos_name),
        **_rotation_record(config, pos_name),
    }


def denoised_geometry_refusal(
    config: Mapping[str, Any], pos_name: str, ch_dir: Path
) -> str | None:
    """Why a denoised channel set was cut under other geometry than now, or None.

    Denoising applies the crop, the stabilisation and the image's turn to every
    frame it writes and records them (`_geometry_params`), and a reader such as
    `segmentation.use_denoised` takes the frames as already cut, so rectangles
    edited since gave masks in the old coordinates until denoising was rerun. The comparison is against the record the set's own run wrote,
    so a reader asks it without moving its own resume record. Silent on no
    record, a record from before the geometry joined the contract (no
    `PARAMS_SCOPE` marker) or one carrying no geometry.

    Args:
        config: The experiment config.
        pos_name: The position or chamber the set belongs to.
        ch_dir: The channel's denoised directory, which holds the record.
    """
    record = read_job_manifest(ch_dir)
    if not record or record.get("params_scope") != PARAMS_SCOPE:
        return None
    recorded = record.get("geometry")
    if not isinstance(recorded, dict):
        return None
    # As the record holds it: JSON, so a tuple reads as a list.
    current = json.loads(json.dumps(_geometry_params(config, pos_name)))
    if recorded == current:
        return None
    moved = "; ".join(
        f"{key} {recorded.get(key)} then, {current.get(key)} now"
        for key in sorted(recorded.keys() | current.keys())
        if recorded.get(key) != current.get(key)
    )
    return (
        f"{pos_name}/{ch_dir.name}: the denoised frames in {ch_dir} were cut under "
        f"other crop/stabilisation geometry than the config holds now ({moved}); "
        "run denoising again"
    )


def _denoise_record_params(
    *,
    method: str,
    params: dict[str, Any],
    denoise: bool,
    geometry: dict[str, Any],
    legacy: bool = False,
    restores_contrast: bool = False,
) -> dict[str, Any]:
    """The parameter set a record's hash covers — one door for writer and reader.

    ``legacy=True`` reproduces the pre-`PARAMS_SCOPE` set, which is what an
    existing record hashed. Migration policy: a record with no scope marker is
    compared against that narrower set, so every experiment denoised before the
    geometry joined the contract keeps verifying as it did, and only records
    written from now on are held to the wider one. There is no re-denoise and no
    silent flip of the optional input-fingerprint check.

    ``restores_contrast`` (a raw export stretched on read) is recorded
    only when true, so a stretched experiment's record does not move and frames
    denoised from a raw export by code from before the door read as stale.
    """
    base: dict[str, Any] = {"method": method, "params": params, "denoise": denoise}
    if legacy:
        return base
    wider = {**base, "geometry": geometry, "params_scope": PARAMS_SCOPE}
    return {**wider, "restores_contrast": True} if restores_contrast else wider


def _denoise_record_hashes(
    record: Mapping[str, Any], method: str, params: list[dict[str, Any]]
) -> set[str]:
    """Every hash a record of ``method`` run with any of ``params`` could carry.

    The denoise flag (a mirrored channel hashes ``False``) and whether the run
    stretched a raw export are not in the record, so both are tried; the
    contract (legacy or wider) and the geometry are the record's own.
    """
    legacy = record.get("params_scope") != PARAMS_SCOPE
    geometry = record.get("geometry")
    return {
        fingerprint_params(
            _denoise_record_params(
                method=method,
                params=spelling,
                denoise=denoise,
                geometry=geometry if isinstance(geometry, dict) else {},
                legacy=legacy,
                restores_contrast=restores,
            )
        )
        for spelling in params
        for denoise in (True, False)
        for restores in (False, True)
    }


def _switch_spellings(
    method: str, params: dict[str, Any], switch: str, value: object
) -> list[dict[str, Any]]:
    """``params`` with ``switch`` set to ``value``, as a config could have held it.

    The record hashed ``denoising.params`` as the config spelt it then, and a
    key at its default, or one the method does not use, names the same folder
    whether it was written out or not: so every spelling that leaves out some
    of those keys is tried. Keys away from their default are in the folder's
    name and so are kept.
    """
    defaults = DENOISING_METHODS.get(method, {}).get("params", {})
    full = {**defaults, **params, switch: value}
    optional = [
        k for k in full if k != switch and (k not in defaults or full[k] == defaults[k])
    ]
    return [
        {k: v for k, v in full.items() if k not in left_out}
        for n in range(len(optional) + 1)
        for left_out in itertools.combinations(optional, n)
    ]


def _quoted_false_folders(
    source_dir: Path, method: str, params: dict[str, Any]
) -> list[tuple[str, Path]]:
    """``[(switch, folder)]`` on disk that a switch quoted as ``"false"`` named.

    A switch given as the string ``"false"`` ran as ON (``bool("false")`` is true)
    before the stage refused it, in the folder a genuine ``false``
    names, since `method_directory_name` spells both alike. The folder is looked
    for whichever way the switch is set now: with it off it is this run's own
    folder, with it on a sibling.
    """
    defaults = DENOISING_METHODS.get(method, {}).get("params", {})
    found = []
    for key, default in defaults.items():
        if not isinstance(default, bool):
            continue
        quoted = {**params, key: "false"}
        folder = source_dir / DENOISED_DIR_NAME / method_directory_name(method, quoted)
        if folder.is_dir() and not folder.is_symlink():
            found.append((key, folder))
    return found


def _denoised_set_verdicts(
    folder: Path, method: str, params: dict[str, Any], switch: str
) -> Iterator[tuple[str, Path, dict[str, Any] | None, str]]:
    """``(rel, channel dir, record, verdict)`` for each channel set in ``folder``.

    The verdict is ``"genuine"`` (its record hashed ``switch`` as ``false``),
    ``"quoted"`` (as the string ``"false"``) or ``"undetermined"`` (no denoising
    record, or one matching neither). Every directory holding a frame or a
    record is a set, `Verifications/` included; a symlinked directory is not
    walked into. Read only: the one proof the removal and segmentation's
    refusal share.
    """
    quoted = _switch_spellings(method, params, switch, "false")
    meant = _switch_spellings(method, params, switch, False)
    channel_dirs = sorted(
        d
        for d in (Path(root) for root, _dirs, _files in os.walk(folder))
        if job_manifest_path(d).is_file() or _list_tiff_files(d)
    )
    for ch_dir in channel_dirs:
        rel = ch_dir.relative_to(folder).as_posix()
        record = read_job_manifest(ch_dir)
        if record is None or record.get("stage") != "denoising":
            yield rel, ch_dir, record, "undetermined"
            continue
        recorded = record.get("params_sha256")
        if recorded in _denoise_record_hashes(record, method, meant):
            yield rel, ch_dir, record, "genuine"
        elif recorded in _denoise_record_hashes(record, method, quoted):
            yield rel, ch_dir, record, "quoted"
        else:
            yield rel, ch_dir, record, "undetermined"


def quoted_false_sets_read(
    config: Mapping[str, Any], denoised_root: Path
) -> tuple[str, list[str]] | None:
    """``(switch, channel sets)`` a quoted ``"false"`` wrote where a reader looks.

    ``denoised_root`` is the folder `find_denoised_root` gave a reader of the
    configured denoising. When it is also the folder a switch given as the
    string ``"false"`` names, the channel sets whose records prove that string
    (fast mode ran ON there) are returned, those under `Verifications/` left
    out, as no reader of the real tree reads them; ``None`` when there are none.
    Read only: the next real denoising run removes them.

    Args:
        config: The experiment config; `paths.source_directory` and the
            `denoising` section are read.
        denoised_root: The denoised folder the reader would read.
    """
    from friendchip.config.adapters import source_directory
    from friendchip.io.splits import VERIFICATIONS_DIR_NAME

    src_str = source_directory(config)
    if not src_str:
        return None
    # The method and parameters the denoising stage reads, without its channel
    # read, whose warnings are denoising's to give.
    method = resolve_denoising_method(_section(config, "denoising").get("method"))
    params = denoising_params(config, method)
    for switch, folder in _quoted_false_folders(Path(src_str), method, params):
        if folder != Path(denoised_root):
            continue
        proved = [
            rel
            for rel, _dir, _record, verdict in _denoised_set_verdicts(
                folder, method, params, switch
            )
            if verdict == "quoted" and rel.split("/", 1)[0] != VERIFICATIONS_DIR_NAME
        ]
        if proved:
            return switch, proved
    return None


def _normalize99(img: np.ndarray) -> np.ndarray:
    x = img.astype("float32", copy=False)
    if x.size == 0:
        return x
    nz = x[x != 0]
    if nz.size == 0:
        return np.zeros_like(x)
    p1 = float(np.percentile(nz, 1))
    p99 = float(np.percentile(nz, 99))
    if p99 <= p1:
        return np.zeros_like(x)
    x = np.clip(x, p1, p99)
    return (x - p1) / (p99 - p1 + 1e-7)


def _normalize_for_denoise(image: np.ndarray) -> np.ndarray:
    # _normalize99 clips to the 1st–99th percentile and rescales to [0, 1], which
    # is scale-invariant — so a pre-divisor (the old /65535 vs /255 vs passthrough
    # bit-depth branch keyed off image.max()) cancels out and was a no-op. Dropped
    # it: it read as load-bearing dynamic-range handling but wasn't, and the .max()
    # heuristic would have mis-keyed a low-signal 16-bit frame.
    return _normalize99(image.astype(np.float32))


def _apply_wavelet(normalized: np.ndarray, *, strength: int, mode: str) -> np.ndarray:
    import cv2
    from skimage.restoration import denoise_wavelet

    sigma = strength / 10.0
    denoised = denoise_wavelet(
        normalized,
        sigma=sigma,
        mode=mode,
        wavelet="db8",
        method="BayesShrink",
        rescale_sigma=True,
        channel_axis=None,
    )
    den_scaled = (denoised * 230).clip(0, 230).astype(np.uint8)
    bright = (den_scaled > 200).astype(np.uint8)
    bright = cv2.dilate(bright, np.ones((5, 5), np.uint8))
    bright_mask = cv2.GaussianBlur(bright.astype(np.float32), (11, 11), 0)
    clahe_norm = cv2.createCLAHE(clipLimit=1.2, tileGridSize=(8, 8)).apply(den_scaled)
    bright_version = (den_scaled * 0.75).clip(0, 255).astype(np.uint8)
    bright_version = cv2.createCLAHE(clipLimit=0.8, tileGridSize=(8, 8)).apply(
        bright_version
    )
    out = (
        clahe_norm.astype(np.float32) * (1 - bright_mask)
        + bright_version.astype(np.float32) * bright_mask
    )
    out = np.clip(out, 0, 220).astype(np.uint8)
    blur = cv2.GaussianBlur(out, (0, 0), 1.0)
    sharpened = cv2.addWeighted(out, 1.4, blur, -0.4, 0)
    return sharpened.astype(np.float32) / 255.0


def _denoise_image(
    image: np.ndarray, *, method: str, params: Mapping[str, Any]
) -> np.ndarray:
    # The one rule the stage and the webapp's save also refuse by.
    refusal = denoising_param_refusal(method, params)
    if refusal is not None:
        raise ValueError(refusal)
    normalized = _normalize_for_denoise(image)

    if method == "wavelet":
        strength = int(params.get("strength", 5))
        mode = resolve_wavelet_mode(params)
        result = _apply_wavelet(normalized, strength=strength, mode=mode)

    elif method == "tv_chambolle":
        from skimage.restoration import denoise_tv_chambolle

        weight = float(params.get("weight", 0.1))
        eps = float(params.get("eps", 2e-4))
        result = denoise_tv_chambolle(
            normalized.astype(np.float32), weight=weight, eps=eps, channel_axis=None
        )

    elif method == "bilateral":
        from skimage.restoration import denoise_bilateral

        sc = float(params.get("sigma_color", 0.05))
        ss = float(params.get("sigma_spatial", 3.0))
        result = denoise_bilateral(
            normalized.astype(np.float32),
            sigma_color=sc,
            sigma_spatial=ss,
            channel_axis=None,
        )

    elif method == "nl_means":
        from skimage.restoration import denoise_nl_means, estimate_sigma

        h = float(params.get("h", 0.1))
        ps = int(params.get("patch_size", 5))
        pd = int(params.get("patch_distance", 6))
        fm = params.get("fast_mode", True)  # a bool: the refusal above holds it
        sigma = float(
            np.mean(estimate_sigma(normalized.astype(np.float32), channel_axis=None))
        )
        result = denoise_nl_means(
            normalized.astype(np.float32),
            h=h,
            sigma=sigma,
            fast_mode=fm,
            patch_size=ps,
            patch_distance=pd,
            channel_axis=None,
        )

    else:
        result = normalized

    result = np.asarray(result, dtype=np.float32)
    # A NaN pixel became a black one in the stage's cast to the image's integer
    # type, written without a word. skimage's bilateral filter writes NaN wherever
    # no neighbour is close enough in both space and brightness to average: at a
    # small sigma spatial with a small sigma colour, on some frames and not
    # others, so no floor on either parameter rules it out and the frame is
    # refused instead. Checked before the clip, which keeps a NaN.
    not_finite = ~np.isfinite(result)
    if not_finite.any():
        used = ", ".join(
            f"denoising.params.{key}={params.get(key, default)!r}"
            for key, default in DENOISING_METHODS.get(method, {})
            .get("params", {})
            .items()
        )
        raise ValueError(
            f"{method} turned {int(not_finite.sum())} of {not_finite.size} pixels "
            f"NaN or infinite with {used}; the frame is refused, not written. "
            + (
                "A larger sigma_spatial or sigma_color gives every pixel neighbours "
                "to average."
                if method == "bilateral"
                else ""
            )
        )
    return np.clip(result, 0.0, 1.0)


# Denoising is CPU-only by design: conda-forge opencv ships no CUDA backend
# (cv2.cuda device count == 0), so a GPU path never engaged; cuCIM is not a bioio
# dependency.


def paint_labels(
    labels: np.ndarray,
    value_of: Callable[[int], Any],
    *,
    depth: int | None = None,
    dtype: Any = float,
) -> np.ndarray:
    """An image of ``labels`` with every label id (0 included) replaced by its value.

    One lookup table and one gather: ``value_of`` is asked once per distinct id,
    never per pixel, where a boolean mask per label cost O(cells x H x W) per
    frame. A label stack with a negative id falls back to the per-label masks.
    The one door for painting a mask by a per-cell value: the growth-rate movies
    paint RGB colours, the movie renderer a reporter reading.

    Args:
        labels: A 2-D integer label image.
        value_of: The value for one label id (an ``int``); for ``depth`` set, a
            sequence of that many numbers (an RGB triple).
        depth: The length of each value; `None` (the default) paints scalars, so the
            result has the shape of ``labels``, else ``labels.shape + (depth,)``.
        dtype: The result's dtype (default ``float``).
    """
    tail = () if depth is None else (depth,)
    ids = np.unique(labels)
    if ids.size and int(ids.min()) >= 0:
        lut = np.zeros((int(ids.max()) + 1, *tail), dtype=dtype)
        for cell_id in ids:
            lut[int(cell_id)] = value_of(int(cell_id))
        return lut[labels]
    out = np.zeros((*labels.shape, *tail), dtype=dtype)
    for cell_id in ids:
        out[labels == cell_id] = value_of(int(cell_id))
    return out
