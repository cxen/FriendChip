"""Hand-corrected masks, saved as training pairs for Omnipose.

A pair is one frame: its image, its corrected labels, and the links between labels that
are parts of one cell. It is saved under ``Segmentation_training/<Position>/<Channel>/``
in the names Omnipose's own training loader looks for, with a small record beside them:

- ``<frame>.tif``, the image as the segmentation stage reads it for Omnipose;
- ``<frame>_masks.tif``, 16-bit labels numbered 1, 2, … without a gap;
- ``<frame>_links.txt``, one ``a,b`` line per linked pair of labels;
- ``<frame>_pair.json``, what the pair was made from.

No stage reads this directory. Nothing here writes a mask, a config or a stage's record.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import datetime as dt
import hashlib
import json
import threading
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from friendchip import __version__
from friendchip.config.adapters import source_directory
from friendchip.config.store import apply_config_patch

if TYPE_CHECKING:
    from friendchip.runners.segmentation import SegmentationFrame

#: The folder of the pairs, in the experiment folder.
TRAINING_DIR_NAME = "Segmentation_training"
#: A piece that came loose from its cell stays, as a cell of its own, from this many
#: pixels on: the smallest mask a run keeps at the default ``min_size``.
MIN_LOOSE_PIECE_PX = 30
#: The most labels a 16-bit image holds.
MAX_LABELS = 65535

_RECORD_SUFFIX = "_pair.json"
_RECORD_SCHEMA = 1
#: What a correction can start from.
STARTS = ("saved", "preview")

Links = set[tuple[int, int]]

# One writer at a time: the look for an existing pair and the write are one step.
_WRITE_LOCK = threading.Lock()


class CorrectionRefused(ValueError):
    """Why a correction was not opened, saved or deleted, in words for the page."""


class PairExists(CorrectionRefused):
    """A save that would replace a pair the page has not opened.

    Args:
        pair: The pair that is there.
    """

    def __init__(self, pair: TrainingPair) -> None:
        super().__init__(
            f"{pair.position} {pair.channel}, frame {pair.frame}, already has a saved "
            "correction."
        )
        self.saved = pair.saved


# ---------------------------------------------------------------------------
# Labels between the page and the server
# ---------------------------------------------------------------------------


def encode_labels(labels: np.ndarray) -> str:
    """``labels`` as text: their 16-bit values, low byte first, in base64.

    Not an image file: a browser reads one back in 8 bits, which merges labels.

    Args:
        labels: Two axes of 16-bit labels.
    """
    return base64.b64encode(labels.astype("<u2", casting="safe").tobytes()).decode()


def decode_labels(text: Any, shape: tuple[int, int]) -> np.ndarray:
    """The labels `encode_labels` wrote; `CorrectionRefused` when they are not.

    Args:
        text: The encoded labels, as the page sent them.
        shape: The height and width of the frame.
    """
    try:
        raw = base64.b64decode(text, validate=True)
    except (TypeError, ValueError, binascii.Error) as exc:
        raise CorrectionRefused("The labels could not be read.") from exc
    if len(raw) != 2 * shape[0] * shape[1]:
        raise CorrectionRefused(
            "The labels do not have the size of the frame "
            f"({shape[1]} x {shape[0]} pixels)."
        )
    return np.frombuffer(raw, "<u2").reshape(shape).astype(np.uint16)


def image_digest(image: np.ndarray) -> str:
    """A hash of the pixels, their type and the image's shape.

    Args:
        image: The image or the labels.
    """
    h = hashlib.sha256(f"{image.dtype.str}{image.shape}".encode())
    h.update(np.ascontiguousarray(image).tobytes())
    return h.hexdigest()


# ---------------------------------------------------------------------------
# The rule for loose pieces
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CleanLabels:
    """Labels ready for training, and what `clean_labels` changed to get there."""

    labels: np.ndarray
    links: Links
    cells: int
    pieces_kept: int
    pieces_dropped: int
    links_dropped: int


def clean_labels(labels: np.ndarray, links: Collection[tuple[int, int]]) -> CleanLabels:
    """One label for each connected piece, numbered 1, 2, … without a gap.

    The rule: the largest piece of a label stays, whatever its size. A loose piece, one
    that touches the rest of its label nowhere, corners included, becomes a cell of its
    own from ``MIN_LOOSE_PIECE_PX`` pixels on, and background below that. The cells keep
    their order; loose pieces come after them.

    A link holds between two labels where they touch, as Omnipose reads it, so one
    between labels that do not touch is dropped.

    Args:
        labels: The labels as edited.
        links: Pairs of labels that are parts of one cell.
    """
    from skimage.measure import label as connected_pieces

    pieces = connected_pieces(labels, background=0, connectivity=2)
    size = np.bincount(pieces.ravel())
    owner = np.zeros(size.size, np.int64)
    owner[pieces.ravel()] = labels.ravel()

    by_label = 1 + np.lexsort((-size[1:], owner[1:]))
    largest = np.ones(by_label.size, bool)
    largest[1:] = owner[by_label[1:]] != owner[by_label[:-1]]
    loose = by_label[~largest]
    kept_loose = loose[size[loose] >= MIN_LOOSE_PIECE_PX]
    kept = np.concatenate([by_label[largest], kept_loose])
    if kept.size > MAX_LABELS:
        raise CorrectionRefused(f"More than {MAX_LABELS} cells do not fit in a mask.")
    number = np.zeros(size.size, np.uint16)
    number[kept] = np.arange(1, kept.size + 1)
    cleaned = number[pieces]

    was = np.concatenate([[0], owner[kept]])
    wanted = {(min(a, b), max(a, b)) for a, b in links if a != b}
    held: Links = set()
    clean_links: Links = set()
    for a, b in _touching(cleaned):
        link = (min(int(was[a]), int(was[b])), max(int(was[a]), int(was[b])))
        if link in wanted:
            held.add(link)
            clean_links.add((a, b))
    return CleanLabels(
        labels=cleaned,
        links=clean_links,
        cells=int(kept.size),
        pieces_kept=int(kept_loose.size),
        pieces_dropped=int(loose.size - kept_loose.size),
        links_dropped=len(wanted - held),
    )


def _touching(labels: np.ndarray) -> Links:
    """Every pair of labels with neighbouring pixels, corners included, low one first."""
    neighbours = (
        (labels[:, :-1], labels[:, 1:]),
        (labels[:-1], labels[1:]),
        (labels[:-1, :-1], labels[1:, 1:]),
        (labels[:-1, 1:], labels[1:, :-1]),
    )
    found: Links = set()
    for a, b in neighbours:
        differ = (a != b) & (a > 0) & (b > 0)
        pairs = np.stack([a[differ], b[differ]], axis=1)
        for low, high in np.unique(np.sort(pairs, axis=1), axis=0):
            found.add((int(low), int(high)))
    return found


# ---------------------------------------------------------------------------
# The pairs on disk
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TrainingPair:
    """A saved pair: where it is and what its record says."""

    directory: Path
    stem: str
    record: Mapping[str, Any]

    @property
    def position(self) -> str:
        """The position, as its folder is named."""
        return self.directory.parent.name

    @property
    def channel(self) -> str:
        """The channel, as its folder is named."""
        return self.directory.name

    @property
    def frame(self) -> int:
        """The frame number."""
        return self.record["frame"]

    @property
    def saved(self) -> str:
        """When it was saved, which also tells one save of it from the next."""
        return self.record["saved_utc"]

    def files(self) -> tuple[Path, Path, Path, Path]:
        """The image, the labels, the links and the record."""
        return (
            self.directory / f"{self.stem}.tif",
            self.directory / f"{self.stem}_masks.tif",
            self.directory / f"{self.stem}_links.txt",
            self.directory / f"{self.stem}{_RECORD_SUFFIX}",
        )

    def summary(self) -> dict[str, Any]:
        """What the page lists of it."""
        return {
            "position": self.position,
            "channel": self.channel,
            "frame": self.frame,
            "cells": self.record["cells"],
            "saved": self.saved,
        }


def list_pairs(root: Path) -> tuple[list[TrainingPair], list[str]]:
    """The saved pairs of an experiment, and the records that could not be read.

    Args:
        root: The experiment folder.
    """
    pairs: list[TrainingPair] = []
    unreadable: list[str] = []
    for path in sorted((root / TRAINING_DIR_NAME).glob(f"*/*/*{_RECORD_SUFFIX}")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            good = (
                type(record["frame"]) is int
                and type(record["cells"]) is int
                and isinstance(record["saved_utc"], str)
            )
        except (OSError, ValueError, KeyError, TypeError):
            good = False
        if good:
            stem = path.name.removesuffix(_RECORD_SUFFIX)
            pairs.append(TrainingPair(path.parent, stem, record))
        else:
            unreadable.append(path.relative_to(root).as_posix())
    pairs.sort(key=lambda p: (p.position, p.channel, p.frame))
    return pairs, unreadable


def _find(root: Path, position: str, channel: str, frame: int) -> TrainingPair | None:
    """The pair of this frame, looked up among those on disk: a name in a request is
    compared, never made into a path."""
    for pair in list_pairs(root)[0]:
        if (pair.position, pair.channel, pair.frame) == (position, channel, frame):
            return pair
    return None


def _refuse_a_link(root: Path, directory: Path) -> None:
    """Refuse a folder reached through a symbolic link: it can be a stage's own."""
    from friendchip.runners._helpers.cleanup import reached_through_link

    why = reached_through_link(root / TRAINING_DIR_NAME, directory)
    if why is not None:
        raise CorrectionRefused(f"{directory} is {why}.")


def read_pair(pair: TrainingPair) -> tuple[np.ndarray, np.ndarray, Links]:
    """The image, the labels and the links of ``pair``, as they are on disk.

    Args:
        pair: The pair, from `list_pairs`.
    """
    import tifffile

    image_path, labels_path, links_path, _record = pair.files()
    try:
        image, labels = tifffile.imread(image_path), tifffile.imread(labels_path)
        lines = links_path.read_text(encoding="utf-8").splitlines()
        links = {(int(a), int(b)) for a, b in (row.split(",") for row in lines if row)}
    except (OSError, ValueError) as exc:
        raise CorrectionRefused(f"The saved correction cannot be read: {exc}") from exc
    if labels.dtype != np.uint16 or image.ndim != 2 or labels.shape != image.shape:
        raise CorrectionRefused(
            f"{labels_path.name} is not a 16-bit mask of the size of its image."
        )
    return image, labels, links


def _write_pair(
    pair: TrainingPair, image: np.ndarray, labels: np.ndarray, links: Links
) -> None:
    """The four files, each whole or not there, the record last: a pair without one is
    not listed, and the page still holds the edits then."""
    from friendchip.runners._helpers import (
        save_json_atomic,
        save_text_atomic,
        save_tiff_atomic,
    )

    image_path, labels_path, links_path, record_path = pair.files()
    save_tiff_atomic(image_path, image)
    save_tiff_atomic(labels_path, labels)
    save_text_atomic(links_path, "".join(f"{a},{b}\n" for a, b in sorted(links)))
    save_json_atomic(record_path, dict(pair.record))


# ---------------------------------------------------------------------------
# What the page asks for
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OpenCorrection:
    """A frame to correct: its image, the labels to start from and their links."""

    image: np.ndarray
    labels: np.ndarray | None
    links: Links
    digest: str
    saved: str | None
    #: The width of the frame's rim: a run leaves out every cell that touches it.
    rim: int = 0


def _read_frame(
    config: Mapping[str, Any],
    segmentation: Mapping[str, Any],
    position: str,
    channel: str,
    frame: int,
) -> tuple[dict[str, Any], SegmentationFrame]:
    """The config with the page's settings, and exactly this frame as a run reads it."""
    from friendchip.runners.segmentation import read_segmentation_frame

    tried = apply_config_patch(dict(config), {"segmentation": dict(segmentation)})
    try:
        read = read_segmentation_frame(tried, position, channel, frame)
    except ValueError as exc:
        raise CorrectionRefused(str(exc)) from exc
    if read.number != frame:
        raise CorrectionRefused(f"{position} {channel} has no image of frame {frame}.")
    if read.image.ndim != 2:
        raise CorrectionRefused(f"{read.path.name} is not an image of one plane.")
    return tried, read


def open_correction(
    config: Mapping[str, Any],
    segmentation: Mapping[str, Any],
    position: str,
    channel: str,
    frame: int,
    *,
    start: str,
    digest: str | None = None,
) -> OpenCorrection:
    """A frame to correct, from its saved mask or for the preview the page shows.

    Args:
        config: The open config.
        segmentation: The page's segmentation settings.
        position: The position.
        channel: The channel.
        frame: The frame; one with no image is refused.
        start: ``"saved"`` for the saved mask, ``"preview"`` for the labels that the
            page already holds, which are not sent again.
        digest: The preview's `image_digest`. Labels of another image are refused.
    """
    _tried, read = _read_frame(config, segmentation, position, channel, frame)
    now = image_digest(read.image)
    if start == "preview":
        if digest != now:
            raise CorrectionRefused(
                "The frame is no longer the one previewed. Press Preview again."
            )
        return OpenCorrection(read.image, None, set(), now, None, _rim(read.evidence))
    if read.saved is None:
        raise CorrectionRefused("There is no saved mask of this frame.")
    labels = read.saved.astype(np.uint16)
    if not np.array_equal(labels, read.saved):
        raise CorrectionRefused("The saved mask does not hold 16-bit labels.")
    return OpenCorrection(read.image, labels, set(), now, None, _rim(read.evidence))


def open_pair(
    config: Mapping[str, Any], position: str, channel: str, frame: int
) -> OpenCorrection:
    """A saved pair to correct further, with its own image and not the frame's of today.

    Args:
        config: The open config.
        position: The position.
        channel: The channel.
        frame: The frame.
    """
    pair = _existing(config, position, channel, frame)
    image, labels, links = read_pair(pair)
    rim = _rim(not pair.record.get("edge_cleaned", True))
    return OpenCorrection(image, labels, links, image_digest(image), pair.saved, rim)


def _rim(evidence: bool) -> int:
    """The rim of a frame whose masks are edge-cleaned; 0 for evidence masks."""
    from friendchip.runners.segmentation import BOUNDARY_THICKNESS_PX

    return 0 if evidence else BOUNDARY_THICKNESS_PX


def _existing(
    config: Mapping[str, Any], position: str, channel: str, frame: int
) -> TrainingPair:
    root = Path(source_directory(config)).resolve()
    pair = _find(root, position, channel, frame)
    if pair is None:
        raise CorrectionRefused(
            f"{position} {channel}, frame {frame}, has no saved correction."
        )
    _refuse_a_link(root, pair.directory)
    return pair


def save_correction(
    config: Mapping[str, Any],
    segmentation: Mapping[str, Any],
    position: str,
    channel: str,
    frame: int,
    *,
    labels: Any,
    links: Collection[tuple[int, int]],
    start: str,
    digest: str,
    replaces: str | None,
) -> tuple[TrainingPair, CleanLabels]:
    """Save corrected labels with their image as the training pair of the frame.

    Raises `PairExists` when the frame has a pair other than the one ``replaces``
    names, and `CorrectionRefused` when the image is no longer the one corrected.

    Args:
        config: The open config.
        segmentation: The page's segmentation settings.
        position: The position.
        channel: The channel.
        frame: The frame.
        labels: The corrected labels, as `encode_labels` writes them.
        links: Pairs of labels that are parts of one cell.
        start: What the correction started from, one of ``STARTS``.
        digest: The `image_digest` that opening the frame gave.
        replaces: When the pair that this save replaces was saved; None for a new one.
    """
    root = Path(source_directory(config)).resolve()
    with _WRITE_LOCK:
        pair = _find(root, position, channel, frame)
        if pair is not None and pair.saved != replaces:
            raise PairExists(pair)
        image = record = None
        if pair is not None:
            _refuse_a_link(root, pair.directory)
            # One that cannot be read is made again from the frame.
            with contextlib.suppress(CorrectionRefused):
                stored = read_pair(pair)[0]
                if image_digest(stored) == digest:
                    image, record = stored, dict(pair.record)
        if image is None or record is None:
            tried, read = _read_frame(config, segmentation, position, channel, frame)
            if image_digest(read.image) != digest:
                raise CorrectionRefused(
                    "The frame is no longer cut or read as when you opened it, so the "
                    "labels do not fit it. Nothing was saved."
                )
            image, record = read.image, _record(tried, read, root, channel, start)
            directory = root / TRAINING_DIR_NAME / position / channel
            _refuse_a_link(root, directory)
            pair = TrainingPair(directory, read.path.stem, record)
        assert pair is not None
        clean = clean_labels(decode_labels(labels, image.shape), links)
        if not clean.cells:
            raise CorrectionRefused("There is no cell to save.")
        record.update(
            cells=clean.cells,
            links=len(clean.links),
            image_sha256=digest,
            labels_sha256=image_digest(clean.labels),
            saved_utc=dt.datetime.now(dt.UTC).isoformat(),
            friendchip_version=__version__,
        )
        pair = TrainingPair(pair.directory, pair.stem, record)
        _write_pair(pair, image, clean.labels, clean.links)
    return pair, clean


def _record(
    config: Mapping[str, Any],
    read: SegmentationFrame,
    root: Path,
    channel: str,
    start: str,
) -> dict[str, Any]:
    """What a new pair is made from. The settings are those a run would use now; with a
    start from the saved mask, the run that made it can have had others."""
    from friendchip.runners._helpers import fingerprint_inputs
    from friendchip.runners.segmentation import (
        _omnipose_eval_settings,
        _omnipose_model,
        _omnipose_model_record,
    )

    source = read.path.resolve()
    inside = source.is_relative_to(root)
    return {
        "schema": _RECORD_SCHEMA,
        "frame": read.number,
        "source_image": (
            source.relative_to(root).as_posix() if inside else str(source)
        ),
        "source_fingerprint": fingerprint_inputs([read.path]),
        "started_from": start,
        "edge_cleaned": not read.evidence,
        # As the mask is now, at the save.
        **(
            {"mask_fingerprint": fingerprint_inputs([read.mask_path])}
            if start == "saved"
            else {}
        ),
        "omnipose": {
            "model": _omnipose_model_record(_omnipose_model(config, channel)),
            **_omnipose_eval_settings(config, channel),
        },
    }


def delete_pair(
    config: Mapping[str, Any], position: str, channel: str, frame: int
) -> None:
    """Delete the pair of a frame, and the folders this leaves empty.

    Args:
        config: The open config.
        position: The position.
        channel: The channel.
        frame: The frame.
    """
    with _WRITE_LOCK:
        pair = _existing(config, position, channel, frame)
        # The record last: a pair deleted in part is still listed, to delete again.
        for path in pair.files():
            path.unlink(missing_ok=True)
        folder = pair.directory
        for _level in (channel, position, TRAINING_DIR_NAME):
            try:
                folder.rmdir()
            except OSError:  # it holds something else
                break
            folder = folder.parent
