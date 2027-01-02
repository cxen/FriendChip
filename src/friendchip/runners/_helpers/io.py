"""Atomic on-disk I/O for runner outputs: JSON (re-exported from config.store),
HDF5 (temp-file + os.replace, ESTALE-retried for network filesystems), TIFF and
CSV. One door per artifact kind — a bare `imwrite`/`to_csv` in a runner is a
lint error (a rule in the maintainers' test suite)."""

from __future__ import annotations

import filecmp
import hashlib
import itertools
import json
import os
import shutil
import tempfile
import time
from collections.abc import Collection, Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from friendchip.config.store import (
    save_json_atomic,
    save_text_atomic,  # noqa: F401 - re-exported
)
from friendchip.config.store import utc_now_iso as _now_utc
from friendchip.io.names import position_name
from friendchip.io.splits import LINEAGE_MANIFEST_NAME
from friendchip.io.tempnames import TEMP_SUFFIX, temp_path, temp_prefix

from .lineage_outputs import SplitLineage, lineage_files, window_planes
from .scope import (
    ConfigRefusedError,
    chamber_aliases,
    expression_columns,
    expression_value_column,
    frame_interval_min,
    kept_split_tokens,
    logger,
    member_tiff_root,
    name_list,
    reporter_columns,
    splits_were_removed,
)

# save_json_atomic / _now_utc are re-exported from config.store so runners keep a
# single import site (friendchip.runners._helpers); listed in __all__ so the
# re-export is intentional (and not pruned as an unused import).
__all__ = [
    "_now_utc",
    "load_h5_dataset",
    "save_csv_atomic",
    "save_h5_atomic",
    "save_json_atomic",
    "save_npy_atomic",
]

# Disable HDF5 file locking for the networked/parallel filesystems FriendChip
# experiments live on. HDF5 reads this env var only when its native library
# initialises (on the first ``import h5py``), so it must be set at import time —
# setting it inside save_h5_atomic/load_h5_dataset at call time is a no-op once
# h5py is already imported.
os.environ.setdefault("HDF5_USE_FILE_LOCKING", "FALSE")


def save_tiff_atomic(path: Path | str, image: np.ndarray, **kwargs: Any) -> None:
    """Write a TIFF that an interrupted run cannot leave half-written.

    `tifffile.imwrite` streams into the destination, so a killed export leaves a
    TRUNCATED file at the real path — which is worse than a missing one:
    bio2tiff's verifier checks for missing and zero-byte outputs only, so a
    half-written frame passes verification and reaches segmentation as corrupt
    data. Measured 2026-08-07: a Ctrl-C'd export left 80–88 partial frames per
    position.

    The temp file lives in the SAME directory, because `os.replace` is only
    atomic within one filesystem — across a boundary it degrades to a copy, which
    reintroduces exactly the torn write this exists to prevent. Its name is
    `<name>.partial` (`tempnames.temp_path`): not dot-prefixed (a file created
    under a dot name keeps DOS HIDDEN on CIFS) and not ending in
    `.tif`, so neither a concurrent `*.tif` glob nor bio2tiff's already-exported
    skip check can mistake it for output.

    Args:
        path: Destination `.tif` file; its parent directory is created if missing.
        image: The array to write.
        **kwargs: Passed unchanged to `tifffile.imwrite` (compression, metadata, and so
            on).
    """
    import tifffile

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = temp_path(path)
    try:
        tifffile.imwrite(str(tmp), image, **kwargs)  # atomic-exempt: writes the temp
        os.replace(tmp, path)
    except BaseException:
        # BaseException, not Exception: KeyboardInterrupt is the case this
        # function exists for, and it does not inherit from Exception.
        tmp.unlink(missing_ok=True)
        raise


def save_npy_atomic(path: Path | str, array: np.ndarray) -> None:
    """`np.save` that an interrupted run cannot leave half-written.

    Same shape as `save_csv_atomic`: a `<name>.<random>.partial` temp in the same directory
    (not dot-prefixed; not ending in ``.npy``, so no glob or output
    count sees it), then
    `os.replace`. Written through a file handle, because `np.save` appends
    ``.npy`` to a PATH that lacks it.

    Args:
        path: Destination file, written under exactly this name (no `.npy` is appended);
            its parent directory is created if missing.
        array: The array `np.save` writes.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=temp_prefix(path), suffix=TEMP_SUFFIX, dir=str(path.parent)
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            np.save(fh, array)  # atomic-exempt: writes the temp
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _same_bytes(new: Path, old: Path) -> bool:
    """Whether ``old`` exists and holds exactly ``new``'s bytes (size first)."""
    try:
        if not old.is_file() or new.stat().st_size != old.stat().st_size:
            return False
        return filecmp.cmp(new, old, shallow=False)
    except OSError:
        # Unreadable old file: replace it, as before this check existed.
        return False


def save_csv_atomic(path: Path | str, frame: Any, **kwargs: Any) -> None:
    """Write a CSV that an interrupted run cannot leave half-written.

    A truncated table looks like a small one, so a stage that read it would compute on
    fewer cells without a warning.

    The table goes to a temporary file in the same directory and is then renamed with
    `os.replace`, which is atomic only within one filesystem. The temporary name,
    `<name>.<random>.partial` (`tempnames.temp_prefix`), matches neither a `*.csv` glob
    nor the resume count of outputs, and is unique per writer.

    A table byte-identical to the one at ``path`` is not written, so the file keeps its
    modification time. `fingerprint_inputs` reads that time, and a rewrite of unchanged
    tables would make every later stage recompute.

    For a table written part by part, use `stream_csv_atomic`.

    Args:
        path: Destination CSV; its parent directory is created if missing, and it is
            left untouched when the new table is byte-identical to it.
        frame: The table to write: anything with a pandas-style `to_csv` method.
        **kwargs: Passed unchanged to `frame.to_csv` (for example `index=False`).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=temp_prefix(path), suffix=TEMP_SUFFIX, dir=str(path.parent)
    )
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        frame.to_csv(str(tmp), **kwargs)  # atomic-exempt: writes the temp
        if _same_bytes(tmp, path):
            tmp.unlink()
            return
        os.replace(tmp, path)
    except BaseException:
        # BaseException, not Exception: KeyboardInterrupt is the case this
        # function exists for, and it does not inherit from Exception.
        tmp.unlink(missing_ok=True)
        raise


@contextmanager
def stream_csv_atomic(path: Path | str) -> Generator[Path]:
    """A temp path to stream a CSV into part by part; it replaces ``path`` once.

    For a table too large to hold, written as appended parts
    (`growth_radius_analysis`'s multi-GB ``raw.csv``). Every part goes
    to ONE temp file beside ``path`` (same naming as `save_csv_atomic`, so no
    ``*.csv`` glob sees it) and ``os.replace`` runs once after the last part: the
    same peak disk as appending in place, and a killed run leaves the previous
    table, never a truncated one. The resume manifest written after the stream
    no longer has to be the only guard.

    Nothing written (an empty temp) leaves ``path`` as it was, as the in-place
    stream did when it had no part. A byte-identical result keeps ``path``'s
    mtime, as in `save_csv_atomic`.

    Args:
        path: The CSV the finished stream replaces; its parent directory is created if
            missing. The context yields the temp path the caller appends every part to.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=temp_prefix(path), suffix=TEMP_SUFFIX, dir=str(path.parent)
    )
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        yield tmp
        if tmp.stat().st_size == 0 or _same_bytes(tmp, path):
            tmp.unlink()
            return
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _frame_chunks(shape: tuple[int, ...]) -> tuple[int, ...] | bool:
    """The chunk layout of a compressed stack: one frame per chunk, else h5py's own.

    h5py's automatic chunks of a label stack are tens of frames deep, so a reader
    of one plane inflates them all: a 12-frame sample of a lineage stack read
    161 MB where 6.5 MB held its planes. Only a 3-D dataset with no
    empty axis is a stack of frames; anything else keeps the automatic layout.
    """
    if len(shape) == 3 and all(int(n) > 0 for n in shape):
        return (1, int(shape[1]), int(shape[2]))
    return True


def save_h5_atomic(
    path: Path,
    datasets: dict[str, np.ndarray],
    *,
    compression: str | None = "gzip",
    shuffle: bool = False,
    uncompressed: Collection[str] = (),
) -> None:
    """Write an HDF5 file atomically with ESTALE retry for network filesystems.

    Single writer for runner HDF5 outputs. Disables HDF5 file locking (safe on
    networked/parallel filesystems) and writes through a temp file + os.replace.

    ``compression`` defaults to gzip level 4, which is right for LABEL stacks
    (mostly zeros; `tracking_strack.h5`). Pass ``None`` for float32 fields:
    measured on a 120x351x437 optical-flow stack, gzip-4 saved 7 % of the bytes
    for a 100x slower write (1 617 vs 16 ms) and a 20x slower read, and lzf
    saved nothing at all. Readers are codec-agnostic. A gzipped 3-D
    dataset is chunked one frame per chunk (`_frame_chunks`), so a reader of a
    few planes inflates only those; an uncompressed one stays contiguous.

    Args:
        path: Destination HDF5 file; its parent directory is created if missing.
        datasets: Dataset name to array; each entry becomes one dataset of the file.
        compression: `"gzip"` (the default) writes gzip level 4; any other value, `None`
            (uncompressed) included, is passed to h5py's `create_dataset` as is.
        shuffle: Group the bytes of like significance before gzip. Half the time and 9 %
            fewer bytes on float32 images.
        uncompressed: Names of ``datasets`` written without compression whatever
            ``compression`` says, contiguous: for float32 images beside a label
            stack.
    """
    # Why `uncompressed`: gzip took 7.2 s of a 600-frame stack's write and 1.5 s of
    # each read to save a third of the float32 images' bytes.
    import h5py  # type: ignore[import-untyped]

    path.parent.mkdir(parents=True, exist_ok=True)

    # Pre-flight free space: an HDF5 write that fails PART WAY through a dataset
    # does not raise, it segfaults in H5D_close and takes the worker with it, so
    # the only place to stop it is before the file opens. Compares against the
    # UNCOMPRESSED size (gzip ratio unknowable) — may refuse a write that would just fit.
    needed = sum(int(np.asarray(d).nbytes) for d in datasets.values())
    try:
        free = shutil.disk_usage(path.parent).free
    except OSError:
        free = None
    if free is not None and free < needed:
        raise OSError(
            f"Refusing to write {path.name}: needs up to {needed / 2**20:.0f} MiB "
            f"uncompressed, but only {free / 2**20:.0f} MiB are free on "
            f"{path.parent}. Free some space and re-run."
        )

    # Per-call unique temp file in the target dir (like save_json_atomic /
    # _save_figure_atomic) so two writers targeting the same path can't race on a
    # shared fixed temp name.
    # `<name>.<random>.partial`, not `tmpXXXX.tmp.h5`: an orphan must not match
    # `*.h5`. h5py reads no format from the name.
    fd, tmp_name = tempfile.mkstemp(
        prefix=temp_prefix(path), suffix=TEMP_SUFFIX, dir=str(path.parent)
    )
    os.close(fd)
    tmp = Path(tmp_name)
    # One outer guard: a sibling ``except`` does not catch what a handler raises
    # (Ctrl-C in the retry sleep orphaned the temp).
    try:
        for attempt in range(5):
            try:
                with h5py.File(tmp, "w") as fh:
                    for name, data in datasets.items():
                        if name in uncompressed:
                            fh.create_dataset(name, data=data)
                        elif compression == "gzip":
                            fh.create_dataset(
                                name,
                                data=data,
                                compression="gzip",
                                compression_opts=4,
                                shuffle=shuffle,
                                chunks=_frame_chunks(np.shape(data)),
                            )
                        else:
                            fh.create_dataset(name, data=data, compression=compression)
                os.replace(tmp, path)
                return
            except OSError as exc:
                if attempt < 4 and (
                    "ESTALE" in str(exc) or "stale" in str(exc).lower()
                ):
                    time.sleep(0.5 * 2**attempt)
                    continue
                raise
    except BaseException:
        # Any failure (a bad dataset, Ctrl-C, a retry sleep): no temp stays behind.
        tmp.unlink(missing_ok=True)
        raise


def load_h5_dataset(path: Path, key: str) -> np.ndarray | None:
    """Load one dataset from an HDF5 file as float32, or ``None`` on any failure.

    Falls back to the first dataset if ``key`` is absent. Returns ``None`` when the
    file is missing (silently) or unreadable (logging a warning) — callers treat
    absence as "no data" rather than an error.

    Args:
        path: The HDF5 file; a missing file gives `None` without a warning.
        key: Name of the dataset to read; when the file has no such dataset, its first
            dataset is read instead.
    """
    try:
        import h5py  # type: ignore[import-untyped]

        if not path.exists():
            return None
        with h5py.File(str(path), "r") as fh:
            if key in fh:
                return np.asarray(fh[key], dtype=np.float32)
            # Try first dataset as fallback
            keys = list(fh.keys())
            if keys:
                return np.asarray(fh[keys[0]], dtype=np.float32)
        return None
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Could not load %s[%s]: %s", path, key, exc)
        return None


class H5Frames:
    """Frame-indexed view of one HDF5 dataset: ``frames[i]`` reads ONE plane.

    Drop-in for the ``np.ndarray`` `load_h5_dataset` returned where a consumer only
    samples a few frames: same ``shape``/``ndim``/``len``/``[i]`` surface, same
    float32 planes, without materialising the stack (2 x N planes over SMB to use
    <= 18 was the data_quality cost).
    """

    def __init__(
        self, path: Path, key: str, shape: tuple[int, ...], dtype: Any = np.float32
    ) -> None:
        self.path = path
        self.key = key
        self.shape = shape
        # float32 by default (the image planes every caller but one reads). A LABEL
        # stack is read as an integer type instead: labels are identities, and a
        # caller comparing them against a lineage table's `labelID` must not have to
        # reason about float precision.
        self.dtype = dtype

    @property
    def ndim(self) -> int:
        return len(self.shape)

    def __len__(self) -> int:
        return int(self.shape[0]) if self.shape else 0

    def __getitem__(self, index: Any) -> np.ndarray:
        import h5py  # type: ignore[import-untyped]

        with h5py.File(str(self.path), "r") as fh:
            return np.asarray(fh[self.key][index], dtype=self.dtype)

    def read_many(self, indices: Sequence[int]) -> np.ndarray:
        """The planes at *indices* (any order, repeats allowed) in ONE file open.

        ``frames[i]`` per sampled index is an open per plane — 24 opens per
        data_quality job for 12 sampled frames. h5py's fancy index
        wants strictly increasing unique indices, so the request is sorted and
        de-duplicated here and the result put back in the caller's order. Same
        float32 planes as ``[i]``.
        """
        import h5py  # type: ignore[import-untyped]

        idx = np.asarray(list(indices), dtype=np.int64)
        if idx.size == 0:
            return np.empty((0, *self.shape[1:]), dtype=self.dtype)
        uniq, inverse = np.unique(idx, return_inverse=True)
        with h5py.File(str(self.path), "r") as fh:
            planes = np.asarray(fh[self.key][uniq.tolist()], dtype=self.dtype)
        return planes[inverse]


def open_h5_frames(path: Path, key: str, *, dtype: Any = np.float32) -> H5Frames | None:
    """`load_h5_dataset`'s lazy counterpart: same key fallback, same ``None`` on failure.

    Args:
        path: The HDF5 file; a missing file gives `None`.
        key: Name of the dataset to view; when absent, the file's first dataset is used.
        dtype: What the planes come back as (float32 unless a caller asks for another,
            e.g. `np.int32` for a label stack).
    """
    try:
        import h5py  # type: ignore[import-untyped]

        if not path.exists():
            return None
        with h5py.File(str(path), "r") as fh:
            if key not in fh:
                keys = list(fh.keys())
                if not keys:
                    return None
                key = keys[0]
            return H5Frames(
                path, key, tuple(int(s) for s in fh[key].shape), dtype=dtype
            )
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Could not open %s[%s]: %s", path, key, exc)
        return None


@dataclass(frozen=True)
class FrameIndex:
    """Absolute-frame ↔ stack-index mapping for one lineage output.

    Lineage writes its per-split stacks 0-based positionally, so a cell's recorded
    ``frame`` is its index in *that split's* stack, not its number in the
    timelapse. That has already produced two silent, expensive bugs (the stab
    mis-index and the second-split collapse; the absolute-frame-numbering plan). This type is the single place that
    knows which convention a given lineage directory uses.

    ``frames`` holds the absolute (1-based) frame number of each stack index when
    the producer recorded it. When it is absent — every output written before the
    format change — ``is_absolute`` is False and the mapping is the identity, so a
    caller written against this API is correct on old and new data alike.
    """

    frames: np.ndarray | None = None

    @property
    def is_absolute(self) -> bool:
        """True when the producer recorded real frame numbers."""
        return self.frames is not None and self.frames.size > 0

    def to_index(self, frame: int) -> int:
        """Stack index for an absolute frame number (identity on legacy data).

        A ``searchsorted``, not ``frame - first``: a frame-range export can have
        gaps, where subtraction silently lands on the wrong slice — the very
        failure mode this type exists to remove. Returns -1 for a frame the stack
        does not contain, so callers fail a bounds check rather than wrap around
        to the end via a negative index.
        """
        if not self.is_absolute:
            return int(frame)
        assert self.frames is not None
        i = int(np.searchsorted(self.frames, frame))
        if i >= self.frames.size or int(self.frames[i]) != int(frame):
            return -1
        return i

    def to_frame(self, index: int) -> int:
        """Absolute frame number for a stack index (identity on legacy data)."""
        if not self.is_absolute:
            return int(index)
        assert self.frames is not None
        if index < 0 or index >= self.frames.size:
            return -1
        return int(self.frames[index])


def _frames_from_manifest(lineage_dir: Path) -> np.ndarray | None:
    """Absolute frame numbers from ``lineage_manifest.json``, or None.

    The backfill path records the
    mapping here rather than rewriting the h5.
    """
    manifest = lineage_dir / LINEAGE_MANIFEST_NAME
    if not manifest.is_file():
        return None
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Could not read %s: %s", manifest, exc)
        return None
    if data.get("frame_numbering") != "absolute_1based":
        return None
    frames = data.get("frames")
    if isinstance(frames, list) and frames:
        return np.asarray(frames, dtype=np.int64)
    # Contiguous shorthand: first_frame + n_frames.
    first, n = data.get("first_frame"), data.get("n_frames")
    if isinstance(first, int) and isinstance(n, int) and n > 0:
        return np.arange(first, first + n, dtype=np.int64)
    return None


def window_stack(
    files: SplitLineage | Path, frame_index: FrameIndex
) -> tuple[FrameIndex, slice]:
    """The planes of a stack a reader of this handle keeps, and their frame index.

    On a split cut out of a whole-movie stack, the planes inside
    its window: slice the stack with the returned slice, and look frames up in
    the returned index. Anything else keeps every plane (``slice(None)``) and the
    index as given.

    Args:
        files: The handle (or lineage directory) whose stack is read.
        frame_index: The stack's frame index (`load_frame_index`).

    Raises:
        ValueError: a cut whose window is unrecorded, or whose stack records no
            absolute frames (a whole-movie stack always does).
    """
    lin = lineage_files(files)
    if not lin.is_cut:
        return frame_index, slice(None)
    if not frame_index.is_absolute or frame_index.frames is None:
        raise ValueError(
            f"{lin.tracks_h5}: no absolute frames to cut a split's planes by"
        )
    planes = window_planes(lin, frame_index.frames.tolist())
    if not planes:
        return FrameIndex(frames=frame_index.frames[0:0]), slice(0, 0)
    cut = slice(planes[0], planes[-1] + 1)
    return FrameIndex(frames=frame_index.frames[cut]), cut


def frame_index_inputs(h5_path: Path) -> list[Path]:
    """Every file :func:`load_frame_index` may read for one ``h5_path``.

    The ONE door for "what does the absolute-frame mapping depend on", because
    the mapping has TWO sources: the h5's own ``frames`` dataset, and — for a
    backfilled output that has none — ``lineage_manifest.json`` beside it. Three
    resume fingerprints recorded only the h5 (``data_quality``,
    ``growth_radius_analysis``, ``growth_movies``), so editing, adding or
    removing that sidecar changed WHICH mask plane belongs to a CSV row while
    every cache still reported complete.

    The sidecar is returned whether or not it exists: `fingerprint_inputs`
    records an absent path as ``missing``, so absence → presence moves the
    fingerprint, which is exactly the backfill case.

    Args:
        h5_path: The lineage HDF5 stack the mapping is read from (e.g.
            `tracking_strack.h5` in a channel's `lineage/` directory).
    """
    return [h5_path, h5_path.parent / LINEAGE_MANIFEST_NAME]


def load_frame_index(h5_path: Path) -> FrameIndex:
    """Read the absolute-frame mapping beside a lineage ``labels`` stack.

    Best-effort by design: a missing file, a missing ``frames`` dataset, or an
    unreadable one all yield the identity mapping, which is exactly the legacy
    behaviour. Never raises — a caller must not have to care which format it got.

    Args:
        h5_path: The lineage HDF5 stack (e.g. `tracking_strack.h5`) whose `frames`
            dataset is read; when it has none, `lineage_manifest.json` in the same
            directory is read instead.
    """
    try:
        import h5py  # type: ignore[import-untyped]

        if not h5_path.exists():
            return FrameIndex()
        with h5py.File(str(h5_path), "r") as fh:
            if "frames" in fh:
                frames = np.asarray(fh["frames"], dtype=np.int64).ravel()
            else:
                # Backfilled outputs carry the mapping in the sidecar manifest
                # instead: adding a dataset to an existing multi-hundred-MB h5
                # over a network share is far more expensive, and riskier, than
                # writing a few hundred ints beside it. The h5 wins when both
                # exist (a fresh lineage run wrote it).
                frames = _frames_from_manifest(h5_path.parent)
                if frames is None:
                    return FrameIndex()
        if frames.size == 0:
            return FrameIndex()
        # Sorted is a precondition of the searchsorted in to_index; a producer
        # that ever emitted them unsorted would silently mis-map, so check.
        if not bool(np.all(np.diff(frames) > 0)):
            logger.warning(
                "%s: 'frames' is not strictly increasing — ignoring it and "
                "falling back to positional indexing",
                h5_path,
            )
            return FrameIndex()
        return FrameIndex(frames=frames)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Could not read frame index from %s: %s", h5_path, exc)
        return FrameIndex()


def restore_track_identity(df: Any, *, pre_jump_only: bool = True) -> Any:
    """Re-key an ``_updated.csv`` frame by the original lineage ``trackID``.

    The jump gate renumbers ``trackID`` per segment but ``trackID_mother``/``_d1``/``_d2``
    keep pre-split ids, so genealogy keys on ``source_trackID`` (a frame predating these
    columns is returned unchanged). ``pre_jump_only`` (default) drops post-jump, possibly
    merged-mask, segments; a forest builder passes ``False`` and blanks phenotype itself.

    Args:
        df: A lineage per-cell table read from `track_output_strack_updated.csv` (a
            pandas DataFrame); never modified. A table without `source_trackID` is
            returned itself, otherwise a re-keyed copy.
        pre_jump_only: True (default) keeps only each track's first segment
            (`segment_index` 0 or blank). False keeps all; blank the post-jump phenotype
            before this call.
    """
    if "source_trackID" not in df.columns:
        return df
    out = df
    if pre_jump_only and "segment_index" in out.columns:
        out = out[out["segment_index"].fillna(0) == 0]
    out = out.copy()
    out["trackID"] = out["source_trackID"]
    return out.drop(
        columns=[c for c in ("source_trackID", "segment_index") if c in out.columns]
    )


def label_stack_ids(df: Any) -> Any:
    """The id each row of a post-gate table carries IN THE LABEL STACK's namespace.

    ``source_trackID`` where the jump gate renumbered the row, its own ``trackID``
    otherwise (``fillna``, never a plain swap: a row whose provenance is blank keeps
    the id it has). A frame predating those columns comes back unchanged.

    The door for a reader that holds a MASK LABEL and needs the measurement for it —
    the movie renderers, and the radius raw table they read. Its two neighbours answer
    different questions: :func:`restore_track_identity` is the genealogy restoration and
    DROPS post-jump segments by default, which would delete finite rates here; and
    :func:`source_track_ids` / :func:`rekey_by_source_track` translate the other way,
    re-keying a map measured BEFORE the gate onto the segment ids. Every segment is kept
    here — segments partition a track's frames, so one (original id, frame) names exactly
    one segment and two segments never colour the same frame.

    Args:
        df: A lineage per-cell table (a pandas DataFrame) with a `trackID` column and,
            after the jump gate, `source_trackID`.
    """
    if "source_trackID" in getattr(df, "columns", ()):
        return df["source_trackID"].fillna(df["trackID"])
    return df["trackID"]


_RATE_COLUMN = "growth_rate_sliding_window"
_RATE_TABLE_COLUMNS = frozenset({"trackID", "source_trackID", "frame", _RATE_COLUMN})


def updated_or_raw_csv(midap_dir: Path) -> Path:
    """The cleaned per-cell table, falling back to the raw one when it is absent
    or a fit of an earlier lineage table (`SplitLineage.updated_or_raw`).

    Args:
        midap_dir: A channel's lineage directory
            (`Tracking/PosNN/<Channel>/[<split>/]lineage/`), which holds
            `track_output_strack_updated.csv` and/or `track_output_strack.csv`.
    """
    return lineage_files(midap_dir).updated_or_raw()


def read_stack_growth_rates(
    csv_path: Path, frame_index: FrameIndex | None = None
) -> dict[tuple[int, int], float]:
    """``{(label id, stack index): growth rate}`` from a lineage per-cell table.

    The id is the one the label stack carries (`label_stack_ids`: the original
    track id of a jump-gate segment), and the index is the row's position in the
    stack — ``frame_index.to_index`` of its absolute frame, the raw ``frame``
    value without an index; a frame not in the stack is skipped. Rows with no
    rate or no id are dropped, so no NaN enters the map; a later row wins a
    duplicate key. A missing file or a table without the rate column gives an
    empty map. Never raises: a failure mid-read is logged and what was gathered
    so far is returned.

    Args:
        csv_path: The lineage per-cell table to read (usually the one
            `updated_or_raw_csv` picks); a missing file gives an empty map.
        frame_index: The stack's frame mapping (`load_frame_index`); `None` uses each
            row's raw `frame` value as its stack index.
    """
    import pandas as pd

    rates: dict[tuple[int, int], float] = {}
    if not csv_path.exists():
        return rates
    try:
        table = pd.read_csv(csv_path, usecols=lambda c: c in _RATE_TABLE_COLUMNS)
        if _RATE_COLUMN not in table.columns:
            logger.debug("%s has no %s column", csv_path, _RATE_COLUMN)
            return rates
        _key_by_stack(table, table[_RATE_COLUMN], frame_index, rates)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Could not read growth rates from %s: %s", csv_path, exc)
    return rates


def _key_by_stack(
    table: Any,
    values: Any,
    frame_index: FrameIndex | None,
    out: dict[tuple[int, int], float],
) -> None:
    """Fill ``out`` with ``{(label id, stack index): value}`` for ``table``'s rows.

    The keying both stack readers share: the id the label stack carries
    (`label_stack_ids`), the row's stack index (``frame_index.to_index`` of its
    frame, the raw ``frame`` without an index). A row with no value, no id or a
    frame not in the stack is skipped; a later row wins a duplicate key.
    """
    ids = label_stack_ids(table)
    keep = ids.notna() & values.notna()
    for label, frame, value in zip(
        ids[keep], table["frame"][keep], values[keep], strict=True
    ):
        index = int(frame) if frame_index is None else frame_index.to_index(int(frame))
        if index < 0:
            continue
        out[(int(label), index)] = float(value)


def read_stack_expression(
    csv_path: Path,
    channel: str,
    background: str,
    frame_index: FrameIndex | None = None,
) -> dict[tuple[int, int], float]:
    """``{(label id, stack index): reporter mean minus background}`` from a lineage table.

    The reporter reading lineage took on each tracked cell (`reporter_columns`),
    minus one of its backgrounds (`expression_columns`), keyed exactly as
    `read_stack_growth_rates` keys a rate, so a renderer holding a mask label of
    `tracking_strack.h5` finds its cell's value. A cell-frame whose mean or
    background is NaN (a frame the reporter was not taken on) is left out, never
    zero. A missing file, or a table without the reporter's columns, gives an
    empty map. Never raises: a failure is logged and what was gathered is returned.

    Args:
        csv_path: The lineage per-cell table to read (usually the one
            `updated_or_raw_csv` picks); a missing file gives an empty map.
        channel: The reporter channel whose columns are read (e.g. `GFP`).
        background: The background subtracted, one of `REPORTER_BACKGROUNDS`.
        frame_index: The stack's frame mapping (`load_frame_index`); `None` uses each
            row's raw `frame` value as its stack index.
    """
    import pandas as pd

    values: dict[tuple[int, int], float] = {}
    if not csv_path.exists():
        return values
    wanted = {"trackID", "source_trackID", "frame", *reporter_columns(channel)}
    try:
        table = pd.read_csv(csv_path, usecols=lambda c: c in wanted)
        if not set(reporter_columns(channel)) <= set(table.columns):
            logger.debug("%s has no reporter columns for %s", csv_path, channel)
            return values
        expression = expression_columns(table, channel)[
            expression_value_column(background)
        ]
        _key_by_stack(table, expression, frame_index, values)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning(
            "Could not read %s expression from %s: %s", channel, csv_path, exc
        )
    return values


def read_stack_segment_breaks(
    csv_path: Path, frame_index: FrameIndex | None = None
) -> dict[int, tuple[int, ...]]:
    """``{label id: stack indices where a new jump-gate segment of it begins}``.

    The jump gate splits a track at a real area jump into segments with new
    ``trackID``s, and `read_stack_growth_rates` keys them all under the ORIGINAL id
    (the label stack's), so one label's series runs across the step. This names the
    steps: over the same rows that function keeps (a rate and an id, a frame in the
    stack), a label's index is a break where the segment (``trackID``) differs from
    the previous rated row's. Empty for a table without the gate's columns, an
    ungated one, or one where no track jumped. Never raises (a failure is logged).

    Args:
        csv_path: The lineage per-cell table to read (usually the one
            `updated_or_raw_csv` picks); a missing file gives an empty map.
        frame_index: The stack's frame mapping (`load_frame_index`); `None` uses each
            row's raw `frame` value as its stack index.
    """
    import pandas as pd

    breaks: dict[int, list[int]] = {}
    if not csv_path.exists():
        return {}
    try:
        table = pd.read_csv(csv_path, usecols=lambda c: c in _RATE_TABLE_COLUMNS)
        if _RATE_COLUMN not in table.columns or "source_trackID" not in table.columns:
            return {}
        table = table[table[_RATE_COLUMN].notna()]
        ids = label_stack_ids(table)
        keep = ids.notna()
        rows: dict[int, list[tuple[int, int]]] = {}
        for label, frame, seg in zip(
            ids[keep], table["frame"][keep], table["trackID"][keep], strict=True
        ):
            index = (
                int(frame) if frame_index is None else frame_index.to_index(int(frame))
            )
            if index >= 0:
                rows.setdefault(int(label), []).append((index, int(seg)))
        for label, entries in rows.items():
            entries.sort()
            for (_i, prev), (index, seg) in itertools.pairwise(entries):
                if seg != prev:
                    breaks.setdefault(label, []).append(index)
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.warning("Could not read segment breaks from %s: %s", csv_path, exc)
    return {label: tuple(v) for label, v in breaks.items()}


def source_track_ids(csv_path: str | Path) -> dict[tuple[int, int], int]:
    """``(segment trackID, frame) -> original trackID``, for every RENUMBERED row.

    The jump gate's split policy hands each kept segment a NEW ``trackID`` and
    records the pre-split one in ``source_trackID``. Anything measured BEFORE the
    gate is keyed in the ORIGINAL namespace — the proximity/density maps read
    ``track_output_strack.csv``, which the gate never touched — so looking one up
    with a segment id misses every split track silently.

    Only rows whose id actually changed are listed, so the map is empty for a
    pre-gate table, for the ``truncate`` policy (which renumbers nothing), and for
    any split where no track jumped. Use :func:`rekey_by_source_track` to translate
    a whole mapping; use this when only a few ids need resolving.

    Args:
        csv_path: The post-gate lineage table (`track_output_strack_updated.csv`); an
            unreadable file is logged and gives an empty map.
    """
    import pandas as pd

    try:
        header = set(pd.read_csv(csv_path, nrows=0).columns)
    except (OSError, ValueError, pd.errors.EmptyDataError) as exc:
        logger.warning("Could not read header of %s: %s", csv_path, exc)
        return {}
    if not {"trackID", "frame", "source_trackID"}.issubset(header):
        return {}
    try:
        df = pd.read_csv(csv_path, usecols=["trackID", "frame", "source_trackID"])
    except (OSError, ValueError, pd.errors.EmptyDataError) as exc:
        logger.warning("Could not read %s: %s", csv_path, exc)
        return {}
    for col in ("trackID", "frame", "source_trackID"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["trackID", "frame", "source_trackID"])
    renamed = df[df["trackID"].astype(int) != df["source_trackID"].astype(int)]
    return {
        (int(tid), int(frame)): int(src)
        for tid, frame, src in zip(
            renamed["trackID"],
            renamed["frame"],
            renamed["source_trackID"],
            strict=True,
        )
    }


def rekey_by_source_track(
    mapping: dict[tuple[int, int], Any], csv_path: str | Path
) -> dict[tuple[int, int], Any]:
    """Re-key a ``(original trackID, frame)`` mapping onto the segment ids of *csv_path*.

    The one door for "this table was measured before the jump gate renumbered the
    tracks". The returned mapping keeps every original key (the gate's new ids start
    above the old maximum, so the two namespaces cannot collide) and ADDS the segment
    key wherever the source key carried a value — an entry that was never measured
    stays absent, so a caller's ``.get(key, default)`` still tells "not proximal" from
    "not measured".

    It translates for LOOKUP only; the segments keep their distinct ids, because a
    window/lifetime statistic must not merge two segments into one cell.

    Args:
        mapping: Values keyed by (original trackID, frame), as measured before the gate;
            never modified. Returned itself when no row was renumbered, else as an
            extended copy.
        csv_path: The post-gate lineage table whose renumbered rows (see
            `source_track_ids`) supply the segment keys.
    """
    lookup = source_track_ids(csv_path)
    if not lookup:
        return mapping
    out = dict(mapping)
    for (tid, frame), src in lookup.items():
        try:
            out[(tid, frame)] = mapping[(src, frame)]
        except KeyError:
            continue
    return out


def has_track_rows(csv_path: str | Path) -> bool:
    """True if a track table holds at least one data row.

    The interface scopes need BOTH strains' tracked cells: a channel whose table is
    empty has no partner to be near, so there is no interface to select. Callers ask
    this before building an interface scope and, when it is False, skip the scope
    (and say so) instead of selecting against a channel that measured nothing.
    The whole-chamber rows never depend on it.

    Shared by ``growth_analysis`` and ``growth_time_analysis``, which both gate their
    interface scopes the same way.

    Args:
        csv_path: A track table (e.g. a channel's `track_output_strack.csv`); a missing
            or empty file gives False.
    """
    import pandas as pd

    try:
        df = pd.read_csv(csv_path, usecols=["trackID"])
    except ValueError:  # no trackID column — fall back to a full read
        try:
            df = pd.read_csv(csv_path)
        except pd.errors.EmptyDataError:
            return False
    except (pd.errors.EmptyDataError, FileNotFoundError):
        return False
    return not df.dropna(how="all").empty


def read_csv_keeping_text(
    path: str | Path, text_columns: Any = None, *, exclude: Sequence[str] = ()
) -> Any:
    """A CSV read with pandas' defaults, except where they would lose a text level.

    The sample sheet keeps a level named ``NA``, ``None`` or ``TRUE`` as text,
    but pandas' default read turns the first two into NaN and a column of only
    true/false words into bools, so the level is gone (or respelt) by the time a
    reader groups by it. Each named column is read again as the text
    written whenever the default read lost something: a non-blank cell came back
    missing, the column came back bool, or it is not numeric at all. A numeric
    column that lost nothing keeps its numbers, so a dose axis keeps its type and
    its spelling. A blank cell stays missing.

    Args:
        path: The CSV to read.
        text_columns: The column names (matched case-insensitively) that hold a
            level; None means every column.
        exclude: Names (case-insensitive) never re-read as text, such as the
            position key a level table is joined on.
    """
    import pandas as pd
    from pandas.api.types import is_bool_dtype, is_numeric_dtype

    df = pd.read_csv(path)
    skip = {str(c).lower() for c in exclude}
    wanted = None if text_columns is None else {str(c).lower() for c in text_columns}
    columns = [
        c
        for c in df.columns
        if str(c).lower() not in skip and (wanted is None or str(c).lower() in wanted)
    ]
    if not columns:
        return df
    written = pd.read_csv(path, usecols=columns, dtype=str, keep_default_na=False)
    for column in columns:
        text = written[column]
        blank = text.str.strip().eq("")
        parsed = df[column]
        kept_numbers = is_numeric_dtype(parsed) and not is_bool_dtype(parsed)
        if kept_numbers and not (parsed.isna() & ~blank).any():
            continue
        df[column] = text.mask(blank, None)
    return df


def save_parquet_atomic(path: Path | str, frame: Any) -> None:
    """Write a parquet table through a same-directory temp file and one rename.

    For a table too large to read comfortably as CSV (the per-frame growth time
    course of a study, `growth_aggregate`). The temp name follows
    `save_csv_atomic`'s (`<name>.<random>.partial`), so no `*.parquet` glob can
    see a half-written file.

    Args:
        path: Destination; its parent directory is created if missing.
        frame: A pandas DataFrame; written without its index.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=temp_prefix(path), suffix=TEMP_SUFFIX, dir=str(path.parent)
    )
    os.close(fd)
    try:
        frame.to_parquet(tmp_name, index=False)
        os.replace(tmp_name, path)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise


#: `growth_time_analysis`'s filename metric token -> the `growth_data` COLUMN a
#: reader names the metric by, so every growth table is keyed on one spelling.
TIME_METRIC_COLUMNS: dict[str, str] = {
    "all_windows": "growth_rate_all_windows",
    "positive_only": "growth_rate",
    "cell_number": "growth_rate_cell_number_all_windows",
}


def growth_time_tags(
    frame: Any,
    path: Path,
    split: str | None,
    scope: str | None,
    channels: set[str],
) -> Any:
    """``frame`` (one ``all_positions_*.csv`` of `growth_time_analysis`) tagged
    with ``cell_group``, ``channel`` and ``metric`` from its filename, or
    ``None`` for a name carrying no known metric.

    The name is ``all_positions_<group>_<metric>[_<scope>][_<split>]``. The
    group is `experiment_cell_group`'s: the channel, or ``<channel>-<cell
    type>`` on a plate mixing orientations; the channel is the known channel
    the group starts with (``channels``), so a channel holding a ``-`` is never
    cut short, and the metric token is stripped from the END, never split on
    ``_``.

    Args:
        frame: The table read from ``path``; tagged in place and returned.
        path: The file it was read from.
        split: The split token the file's directory names, or ``None`` unsplit.
        scope: The scope the file belongs to, or ``None`` for an unscoped tree.
        channels: The member's channel names (from its growth table).
    """
    from friendchip.io.scopes import scope_file_suffix

    stem = path.stem
    if split:
        stem = stem.removesuffix(f"_{split}")
    if scope:
        stem = stem.removesuffix(scope_file_suffix(scope))
    stem = stem.removeprefix("all_positions_")
    token = next((t for t in TIME_METRIC_COLUMNS if stem.endswith(f"_{t}")), None)
    if token is None:
        logger.warning("growth time course: no metric token in %s; not read", path.name)
        return None
    group = stem.removesuffix(f"_{token}")
    frame["cell_group"] = group
    frame["channel"] = next(
        (
            c
            for c in sorted(channels, key=len, reverse=True)
            if group == c or group.startswith(f"{c}-")
        ),
        group.split("-", 1)[0],
    )
    frame["metric"] = TIME_METRIC_COLUMNS[token]
    return frame


def growth_time_clock(frame: Any, exp_dir: Path, config: Any) -> Any:
    """``frame`` with ``hours`` and ``time_source`` per row.

    Hours are the experiment's own clock, since the imaging SESSION's first
    frame (``Tiff/_frame_times.json``: each position's minutes through the door
    every stage uses, `frame_hours`, plus `session_offset_minutes`), so an
    analysed acquisition started after a LAS X restart sits where it was
    imaged, not at 0 h. Recorded when the record times EVERY frame of the
    position, else ``frame x growth_analysis.time_between_images_min`` with no
    offset (``constant``), all or nothing per position so one trace never
    mixes the two. The clock spans every split, which is what lets a reader
    place the splits side by side.

    Args:
        frame: A table with ``position`` and ``frame`` columns; returned with
            the two columns added.
        exp_dir: The experiment directory (holding its TIFF root,
            ``paths.tiff_directory``, default ``Tiff/``).
        config: The member's config. Its ``growth_analysis.time_between_images_min`` is
            the fallback interval; a position that needs an unusable one gets no hours,
            and the log says so.
    """
    import pandas as pd

    from friendchip.io.frame_times import (
        frame_hours,
        load_frame_minutes,
        read_frame_times,
        session_offset_minutes,
    )

    try:
        nominal, refusal = frame_interval_min(config or {}), None
    except ConfigRefusedError as exc:
        nominal, refusal = float("nan"), str(exc)
    # The member's own TIFF root (`paths.tiff_directory`), the one the study
    # and warehouse fingerprints hash.
    tiff_root = member_tiff_root(Path(exp_dir), config)
    # A chamber keeps its source image's clock.
    aliases = chamber_aliases(config)
    minutes = load_frame_minutes(tiff_root, aliases)
    offsets = session_offset_minutes(read_frame_times(tiff_root), aliases)
    hours = pd.Series(float("nan"), index=frame.index, dtype="float64")
    source = pd.Series(pd.NA, index=frame.index, dtype="string")
    positions = pd.to_numeric(frame["position"], errors="coerce")
    frames = pd.to_numeric(frame["frame"], errors="coerce")
    untimed: list[int] = []
    for pos in positions.dropna().unique():
        rows = (positions == pos) & frames.notna()
        if not rows.any():
            continue
        values, src = frame_hours(
            frames[rows].astype(int).tolist(), minutes.get(int(pos)), nominal
        )
        if src == "constant" and refusal:
            untimed.append(int(pos))
            continue
        if src == "acquisition":
            values = [h + offsets.get(int(pos), 0.0) / 60.0 for h in values]
        hours[rows] = values
        source[rows] = src
    if untimed:
        logger.warning(
            "%s: no hours for %s, which hold no recorded frame times: %s",
            exp_dir,
            name_list([position_name(p) for p in sorted(untimed)]),
            refusal,
        )
    frame["hours"] = hours
    frame["time_source"] = source
    return frame


#: The key of the clock in a stage's parameter record (`clock_record`).
CLOCK_PARAM = "clock"


def clock_record(
    source_dir: Path,
    config: Mapping[str, Any],
    positions: Iterable[Any],
) -> dict[str, Any]:
    """The clock a stage's timed outputs were read on, by CONTENT, for its record.

    What a timed stage reads (`growth_time_clock`, `frame_hours`): each
    position's recorded acquisition minutes and its session offset from
    ``Tiff/_frame_times.json``, else the nominal
    ``growth_analysis.time_between_images_min``. The record enters as a hash of
    the given positions' minutes and offsets, never as the file's mtime:
    bio2tiff rewrites the file on every export, so an identical clock must not
    read stale. No record, or none timing a given position, hashes as ``None``.
    Shared by the stages whose record carries it, so a re-timed export reads
    stale in each.

    Args:
        source_dir: The experiment directory (its TIFF root,
            ``paths.tiff_directory``, holds the record).
        config: The experiment config; ``growth_analysis.time_between_images_min``
            is the nominal interval (its default when unset).
        positions: The position numbers the stage reads; only their timing
            enters the hash.

    Returns:
        ``{"time_between_images_min": float, "frame_times_sha256": str | None}``,
        recorded under `CLOCK_PARAM`.
    """
    from friendchip.io.frame_times import (
        frame_minutes_by_position,
        read_frame_times,
        session_offset_minutes,
    )

    nominal = frame_interval_min(config)
    record = read_frame_times(member_tiff_root(Path(source_dir), config))
    aliases = chamber_aliases(config)
    minutes = frame_minutes_by_position(record, aliases)
    offsets = session_offset_minutes(record, aliases)
    timed = {
        str(number): {
            "minutes": sorted((int(f), float(m)) for f, m in minutes[number].items()),
            "offset_min": offsets.get(number),
        }
        for number in sorted({int(p) for p in positions})
        if number in minutes
    }
    digest = (
        "sha256:"
        + hashlib.sha256(json.dumps(timed, sort_keys=True).encode()).hexdigest()
        if timed
        else None
    )
    return {"time_between_images_min": nominal, "frame_times_sha256": digest}


def growth_time_files(
    analysis_root: Path, scope: str, config: Any
) -> tuple[list[tuple[str | None, Path]], list[str]]:
    """``(files, stale)``: one scope's time-course tables, and the folders left out.

    ``files`` holds ``(split token or None, path)`` for every ``all_positions_*.csv``
    under ``<scope>/time_analysis/[<split>/]`` whose split the member's config still
    declares.

    The split is the file's directory, judged by name against the config. The tracking
    tree is not read, because a study member may have none. With splits declared, these
    are stale:

    * a folder that no declared split and no ``growth_time_analysis.selected_splits``
      entry names;
    * the flat files of an unsplit run (`STALE_ROOT_FOLDER_LABEL`), even when the
      selection names the root.

    With none declared, every folder is read, unless the config says there are
    no splits and flat files stand beside them (`splits_were_removed`). Two declared names that share a
    folder are not refused here. The warehouse uses the same rule (`kept_split_tokens`).

    Args:
        analysis_root: The member's ``Growth_rates_analysis`` directory.
        scope: The scope directory name (``whole_chamber``, ``interface_<R>um``).
        config: The member's config (a mapping; ``None`` or ``{}`` when it has
            none, which declares nothing).
    """
    from friendchip.io.splits import STALE_ROOT_FOLDER_LABEL, sanitize_split_label

    base = Path(analysis_root) / scope / "time_analysis"
    if not base.is_dir():
        return [], []
    kept = kept_split_tokens(config, "growth_time_analysis")
    files: list[tuple[str | None, Path]] = []
    stale: list[str] = []
    flat = sorted(base.glob("all_positions_*.csv"))
    if flat and kept is not None:
        stale.append(STALE_ROOT_FOLDER_LABEL)
    else:
        files += [(None, p) for p in flat]
    for sub in sorted(p for p in base.iterdir() if p.is_dir()):
        found = sorted(sub.glob("all_positions_*.csv"))
        if not found:
            continue
        if (flat and splits_were_removed(config)) or (
            kept is not None and sanitize_split_label(sub.name) not in kept
        ):
            stale.append(sub.name)
        else:
            files += [(sub.name, p) for p in found]
    return files, stale
