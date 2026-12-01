from __future__ import annotations

import contextlib
import gc
import itertools
import logging
import os
import time
from collections.abc import Mapping
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from friendchip.config.adapters import source_directory
from friendchip.io.splits import VERIFICATIONS_DIR_NAME
from friendchip.runners._helpers import (
    DENOISED_DIR_NAME,
    DENOISED_NOT_QUANTITATIVE,
    DENOISING_METHODS,
    ProgressCallback,
    _apply_shift_and_crop,
    _apply_wavelet,  # noqa: F401
    _as_exported,
    _crop_roi_from_config,
    _denoise_image,
    _emit,
    _filter_by_frame_range,
    _frame_number_from_name,  # re-exported for tests
    _list_tiff_files,
    _load_image,
    _load_stab_shifts,
    _normalize99,  # noqa: F401
    _normalize_for_denoise,  # noqa: F401
    _parse_frame_range,  # noqa: F401 — re-exported for tests
    _position_frame_shape,
    _resolve_channels,
    _resolve_frame_range_for_position,
    _resolve_positions,
    _section,
    _shift_for_frame,
    _stab_rect_from_config,
    _test_reduce_positions,
    _tiff_root,
    crop_stab_geometry_refusal,
    denoised_fluorescence_channels,
    denoising_param_refusal,
    denoising_params,
    fingerprint_params,
    job_manifest_path,
    manifest_contradicts_disk,
    method_directory_name,
    phase_frame_numbers,
    read_job_manifest,
    report_job_progress,
    resolve_denoise_channels,
    resolve_denoising_method,
    restore_export_contrast,
    run_jobs_parallel,
    save_tiff_atomic,
    source_position,
    write_job_manifest,
)
from friendchip.stages.base import StageResult

logger = logging.getLogger("friendchip.denoising")

# Conservative per-position RAM budget for the adaptive-concurrency paradigm
# (probe→size→cap): a worker loads the position's TIFF stack plus the denoised
# copy and per-method working buffers. Passed to run_jobs_parallel(
# ram_per_job_bytes=…), which sizes concurrency to available RAM × headroom ÷ this.
_DEFAULT_RAM_PER_JOB_BYTES = 2048 * 2**20

# How many frames of each channel a --test run denoises, from the start of the
# position's listing.
_TEST_MAX_FRAMES = 3


#: `method_directory_name` lives in `_helpers.imaging` beside `DENOISED_DIR_NAME`, so the
#: readers build the name this writer does; re-exported here.
# ---------------------------------------------------------------------------
# Frame loading and transformation
# ---------------------------------------------------------------------------


# The scope marker a record carries so a later run can tell WHICH parameter set
# its hash covered. Records written before 2026-09-19 hashed the denoising method
# alone; they carry no marker and are read as legacy (see `_manifest_params`).
PARAMS_SCOPE = "denoise+geometry"


def _geometry_params(
    config: Mapping[str, Any] | None, pos_name: str
) -> dict[str, Any]:
    """The crop/stabilisation identity the outputs were produced under.

    Denoising APPLIES the crop ROI and the stabilisation shifts to every frame it
    writes, so the geometry is as much a content-affecting parameter as the
    wavelet level — but the record used to carry the method alone.
    Halving `cropping_rect` and not re-running left every path, count and
    fingerprint check passing over images in the old coordinate system, and
    `segmentation` consumes a denoised channel as ALREADY transformed
    (`apply_transform=False`), so the next stage cannot repair it.

    Both values are read from the config, never computed: the verifier must not
    call `_load_stab_shifts`, which is the compute-capable door and would run an
    ECC recompute from a read-only check. The stabilisation RECT is what a user
    edits, and the shifts are derived from it, so it is the identity that answers
    "was this produced under the current geometry?" without forcing the
    per-frame input fingerprint on as a side effect.
    """
    if config is None:
        return {"crop": None, "stab_rect": None}
    roi = _crop_roi_from_config(config, pos_name)
    return {
        "crop": list(roi) if roi is not None else None,
        "stab_rect": _stab_rect_from_config(config, pos_name),
    }


def _manifest_params(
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


# ---------------------------------------------------------------------------
# A folder a quoted "false" wrote
# ---------------------------------------------------------------------------


def _record_hashes(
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
            _manifest_params(
                method=method, params=spelling, denoise=denoise,
                geometry=geometry if isinstance(geometry, dict) else {},
                legacy=legacy, restores_contrast=restores,
            )
        )
        for spelling in params
        for denoise in (True, False)
        for restores in (False, True)
    }


def _spellings(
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
        k for k in full
        if k != switch and (k not in defaults or full[k] == defaults[k])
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


def _remove_listed_outputs(ch_dir: Path, record: Mapping[str, Any]) -> None:
    """Unlink the TIFFs ``record`` lists in ``ch_dir``, then the record itself.

    A listed name is a frame in this directory, never a path out of it, and only
    a TIFF is unlinked. An `OSError` propagates.
    """
    listed = record.get("outputs")
    for name in listed if isinstance(listed, list) else []:
        frame = ch_dir / str(name)
        if (
            frame.parent == ch_dir
            and frame.suffix.lower() in (".tif", ".tiff")  # listing-exempt: a name its record lists
            and frame.is_file()
            and not frame.is_symlink()
        ):
            frame.unlink()
    job_manifest_path(ch_dir).unlink()


def _remove_quoted_false_outputs(
    source_dir: Path, method: str, params: dict[str, Any]
) -> dict[str, Any] | None:
    """Remove what a run given a quoted ``"false"`` switch wrote, or ``None``.

    The folder's name cannot tell such a run from a genuine ``false`` one; each
    channel's record can, as it hashed the parameters as given and JSON spells
    the string and the switch apart (user 2026-11-30: the folder is removed). So a channel directory goes only when its record carries the
    quoted hash: the TIFFs it lists and the record are unlinked, and the
    directories above it removed while empty, up to the folder. A file the
    record does not list stays and is named; a channel whose record is missing
    or matches neither is kept and named as undetermined; a genuine one is left
    alone. ``None`` when there is nothing to remove or name. An unlink that
    fails stops the removal and is reported as ``error``, beside what was
    removed before it, for the run to refuse.
    """
    for switch, folder in _quoted_false_folders(source_dir, method, params):
        quoted = _spellings(method, params, switch, "false")
        meant = _spellings(method, params, switch, False)
        removed: list[str] = []
        undetermined: list[str] = []
        files_left: list[str] = []
        error: str | None = None
        # Every directory holding a frame or a record, `Verifications/` included;
        # a symlinked directory is not walked into.
        channel_dirs = sorted(
            d for d in (Path(root) for root, _dirs, _files in os.walk(folder))
            if job_manifest_path(d).is_file() or _list_tiff_files(d)
        )
        for ch_dir in channel_dirs:
            rel = ch_dir.relative_to(folder).as_posix()
            record = read_job_manifest(ch_dir)
            if record is None or record.get("stage") != "denoising":
                undetermined.append(rel)
                continue
            recorded = record.get("params_sha256")
            if recorded in _record_hashes(record, method, meant):
                continue  # a genuine `false` run's: its frames are what it says
            if recorded not in _record_hashes(record, method, quoted):
                undetermined.append(rel)
                continue
            try:
                _remove_listed_outputs(ch_dir, record)
            except OSError as exc:
                error = f"{rel}: {exc}"
                break
            removed.append(rel)
            files_left.extend(f"{rel}/{p.name}" for p in sorted(ch_dir.iterdir()))
            for parent in (ch_dir, *ch_dir.parents):
                if parent == folder.parent or any(parent.iterdir()):
                    break
                try:
                    parent.rmdir()
                except OSError:
                    break  # an empty directory left behind holds no frame
        if not (removed or undetermined or error):
            continue
        report: dict[str, Any] = {
            "folder": str(folder),
            "switch": switch,
            "removed": removed,
            "undetermined": undetermined,
            "files_left": files_left,
            "folder_removed": not folder.exists(),
        }
        if removed:
            logger.warning(
                "Removed %d channel set(s) of %s: an earlier run given %s as the "
                'quoted string "false" ran it on there, as its records show (%s).',
                len(removed), folder, switch, ", ".join(removed),
            )
        if files_left:
            logger.warning(
                "Left in %s, not listed by the record that proved it: %s",
                folder, ", ".join(files_left),
            )
        if undetermined:
            logger.warning(
                'Kept in %s, the folder a quoted "false" %s also names: no record '
                "says how these were denoised (%s).",
                folder, switch, ", ".join(undetermined),
            )
        if error is not None:
            report["error"] = error
            logger.error("Could not finish removing from %s: %s", folder, error)
        # A method has one switch at most (NL-means' fast_mode), so one folder.
        return report
    return None


# ---------------------------------------------------------------------------
# Per-position worker (runs in thread pool)
# ---------------------------------------------------------------------------


def _process_position(
    pos_name: str,
    tiff_root: Path,
    out_base: Path,
    selected_channels: list[str],
    denoise_channels: list[str] | str,
    method: str,
    params: dict[str, Any],
    max_frames: int | None,
    progress_callback: ProgressCallback | None,
    frame_range: tuple[int, int] | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:

    t0 = time.monotonic()
    pos_dir = tiff_root / source_position(config, pos_name)
    if not pos_dir.is_dir():
        return {"pos": pos_name, "ok": False, "error": f"directory not found: {pos_dir}"}

    # [INV-06] at use: this stage applies the rects to every frame it writes.
    refusal = (
        crop_stab_geometry_refusal(
            config, pos_name,
            listed_frames=lambda: phase_frame_numbers(pos_dir),
            frame_shape=lambda: _position_frame_shape(
                tiff_root, source_position(config, pos_name)
            ),
        )
        if config is not None
        else None
    )
    if refusal is not None:
        return {"pos": pos_name, "ok": False, "error": refusal}

    # Listings resolved up front so the progress bar's total spans every frame of
    # the position: a per-channel total would restart the bar at each channel.
    # A requested channel that holds no TIFF supplies no input: it used to
    # `continue` and the position still reported ok with 0 frames.
    channel_work, channels_without_frames = _channel_work(
        pos_dir, selected_channels, max_frames=max_frames, frame_range=frame_range
    )
    if not channel_work and not channels_without_frames:
        return {"pos": pos_name, "ok": False, "error": "no matching channel directories"}

    roi = _crop_roi_from_config(config, pos_name) if config is not None else None
    shifts = _load_stab_shifts(config, pos_name, tiff_root) if config is not None else None
    geometry = _geometry_params(config, pos_name)

    frames_written = 0
    channels_ok = 0
    denoise_failures = 0
    first_failure: str | None = None
    unreadable: dict[str, list[str]] = {}

    total_frames = sum(len(f) for _d, f, _n in channel_work)
    frames_done = 0

    for channel_dir, files, first_fn_for_shifts in channel_work:
        channel = channel_dir.name

        if isinstance(denoise_channels, list):
            do_denoise = channel in denoise_channels
        else:
            do_denoise = True  # "*"

        out_dir = out_base / pos_name / channel
        out_dir.mkdir(parents=True, exist_ok=True)
        written_paths: list[Path] = []
        # On a raw export, the stretched export's bytes: segmentation
        # reads these outputs as already transformed.
        restore = config is not None and restore_export_contrast(
            config, tiff_root, pos_name, channel
        )

        for _frame_idx, src_path in enumerate(files):
            frames_done += 1
            report_job_progress(frames_done, total_frames)
            img = _as_exported(
                _load_image(src_path), channel, restore_contrast=restore
            )
            if img is None:
                # Skipped by design, and REPORTED: a downstream
                # `segmentation.use_denoised` run would otherwise silently lack it.
                unreadable.setdefault(channel, []).append(src_path.name)
                continue

            tx, ty = _shift_for_frame(
                shifts,
                _frame_number_from_name(src_path),
                first_fn_for_shifts,
                warn_context=f"{pos_name}/{channel}/{src_path.name}",
            )
            if tx != 0.0 or ty != 0.0 or roi is not None:
                img = _apply_shift_and_crop(img, tx, ty, roi)

            out_path = out_dir / src_path.name
            if do_denoise:
                try:
                    result = _denoise_image(img, method=method, params=params)
                    if np.issubdtype(img.dtype, np.integer):
                        info = np.iinfo(img.dtype)
                        out_arr = np.clip(result * info.max, 0, info.max).astype(img.dtype)
                    else:
                        out_arr = result.astype(img.dtype)
                    save_tiff_atomic(out_path, out_arr)
                except Exception as exc:  # noqa: BLE001 - besteffort
                    # A denoise failure is a real error (not a benign skip like an
                    # unreadable source): record it so the position reports
                    # ok=False and run/verify agree the output is genuinely
                    # missing ([INV-11]).
                    denoise_failures += 1
                    if first_failure is None:
                        first_failure = f"{channel}/{src_path.name}: {exc}"
                    _emit(progress_callback, f"  Warning: {pos_name}/{channel}/{src_path.name}: {exc}")
                    continue
            else:
                save_tiff_atomic(out_path, img)

            frames_written += 1
            written_paths.append(out_path)

        if unreadable.get(channel):
            names = unreadable[channel]
            _emit(
                progress_callback,
                f"  Warning: {pos_name}/{channel}: {len(names)} unreadable source "
                f"frame(s) skipped: {', '.join(names[:5])}"
                + (" …" if len(names) > 5 else ""),
            )
        # Frames an earlier, WIDER run left here are not this run's:
        # they carry the old method parameters, segmentation's
        # `use_denoised` would read them beside the new ones, and the record
        # below (which owns the directory) would contradict the disk forever.
        # Cleared before the record, so record and disk agree.
        written_names = {p.name for p in written_paths}
        for stale in sorted(
            p for suffix in ("*.tif", "*.tiff") for p in out_dir.glob(suffix)
        ):
            if stale.name not in written_names:
                with contextlib.suppress(OSError):
                    stale.unlink()

        # The record THIS run wrote, last and inside the directory it fills. The
        # verifier otherwise asks only "is there a file per source frame?", which
        # a previous run answers just as well — and the case that matters is
        # invisible to it: the METHOD is in the output path, but the method's
        # PARAMETERS (wavelet level, TV weight) are not, so re-running with a
        # different weight and failing would leave the old images passing.
        write_job_manifest(
            out_dir,
            stage="denoising",
            job=f"{pos_name}/{channel}",
            # What was WRITTEN, not what was asked for: an unreadable source
            # frame is skipped by design, so recording the source list would make
            # the manifest claim a file that must not exist — and the count check
            # would then report a correct run as stale. Caught by the existing
            # corrupt-frame regression test, which is exactly its job.
            outputs=written_paths,
            inputs=files,
            params=_manifest_params(
                method=method, params=params, denoise=do_denoise, geometry=geometry,
                restores_contrast=restore,
            ),
            # The marker is in `extra` as well as in the hash: the hash can only
            # say "different", and a reader needs to know WHICH contract this
            # record was written under before it can read the difference.
            extra={
                "channel": channel,
                "position": pos_name,
                "params_scope": PARAMS_SCOPE,
                "geometry": geometry,
            },
        )

        channels_ok += 1
        gc.collect()

    elapsed = round(time.monotonic() - t0, 1)
    _emit(
        progress_callback,
        f"{pos_name}: {channels_ok} channel(s), {frames_written} frame(s) written [{elapsed}s]",
    )
    logger.info("%s done in %.1fs", pos_name, elapsed)
    # The position's failure names why, not only that: the run's
    # message is built from it, and a frame refusal names the parameters.
    failure = (
        {"error": f"{denoise_failures} frame(s) not denoised; first {first_failure}"}
        if denoise_failures
        else {}
    )
    return {
        "pos": pos_name,
        "ok": denoise_failures == 0,
        **failure,
        "channels": channels_ok,
        "channels_without_frames": channels_without_frames,
        "frames": frames_written,
        "denoise_failures": denoise_failures,
        "unreadable_sources": unreadable,
        "elapsed_s": elapsed,
    }


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------




def _channel_work(
    pos_dir: Path,
    selected_channels: Any,
    *,
    max_frames: int | None,
    frame_range: tuple[int, int] | None,
) -> tuple[list[tuple[Path, list[Path], int]], list[str]]:
    """``([(channel_dir, frames, first_fn)], channels_without_frames)`` for one
    position — the ONE listing ``_process_position`` and the verifier share
    ([INV-11]). Dot-directories and ``meta`` are not channels.

    ``first_fn`` is the first frame of the UNFILTERED listing: stab shifts are
    keyed by absolute frame number from there (``_shift_for_frame``), and a
    frame-range filter must not move it.
    """
    candidate_dirs = sorted(
        d for d in pos_dir.iterdir()
        if d.is_dir() and d.name != "meta" and not d.name.startswith(".")
    )
    if selected_channels:
        candidate_dirs = [d for d in candidate_dirs if d.name in selected_channels]
    work: list[tuple[Path, list[Path], int]] = []
    without: list[str] = []
    for channel_dir in candidate_dirs:
        files = _list_tiff_files(channel_dir)
        if not files:
            without.append(channel_dir.name)
            continue
        first_fn = _frame_number_from_name(files[0])
        if max_frames is not None:
            files = files[:max_frames]
        elif frame_range is not None:
            files = _filter_by_frame_range(files, frame_range)
        work.append((channel_dir, files, first_fn))
    return work, without


def _resolve_denoise_config(config: Mapping[str, Any]) -> tuple[str, dict[str, Any], list[str] | str]:
    """Return (method, params, denoise_channels) from config."""
    method = resolve_denoising_method(_section(config, "denoising").get("method"))
    # `denoising_params`, the reader segmentation's lookup uses too, so the two
    # name one directory (a resolved wavelet mode included).
    return method, denoising_params(config, method), resolve_denoise_channels(config)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


class _DenoiseJob(NamedTuple):
    pos_name: str
    frame_range: tuple[int, int] | None
    max_frames: int | None


def _resolve_jobs(
    config: Mapping[str, Any], *, test: bool
) -> tuple[Path, Path, list[str], list[_DenoiseJob]]:
    """Single source of run/verify scope — [INV-11].

    Returns ``(tiff_root, out_base, selected_channels, jobs)``. Both ``run()`` and
    ``verify_denoising_outputs`` consume this so they cannot drift on positions,
    frame range, the test-mode reduction (single position + `_TEST_MAX_FRAMES`
    cap), or the ``Verifications`` output subdir. Callers validate
    ``source_directory`` / ``tiff_root`` existence and ``run()`` creates
    ``out_base``.
    """
    source_dir = Path(source_directory(config))
    tiff_root = _tiff_root(config, source_dir)
    selected_channels = _resolve_channels(config)
    method, params, _ = _resolve_denoise_config(config)
    out_base = source_dir / DENOISED_DIR_NAME / method_directory_name(method, params)
    if test:
        out_base = out_base / VERIFICATIONS_DIR_NAME

    pos_names = _test_reduce_positions(_resolve_positions(config), test=test)
    max_frames: int | None = _TEST_MAX_FRAMES if test else None
    jobs = [
        _DenoiseJob(
            pos_name=pos_name,
            frame_range=(
                None if test else _resolve_frame_range_for_position(config, pos_name)
            ),
            max_frames=max_frames,
        )
        for pos_name in pos_names
    ]
    return tiff_root, out_base, selected_channels, jobs


def _process_position_job(
    job: _DenoiseJob,
    *,
    tiff_root: Path,
    out_base: Path,
    selected_channels: list[str],
    denoise_channels: list[str] | str,
    method: str,
    params: dict[str, Any],
    config: Mapping[str, Any],
) -> dict[str, Any]:
    """Single-arg adapter so ``run_jobs_parallel`` can drive ``_process_position``.

    Module-level (picklable by reference) for the multi-process backends.
    ``progress_callback`` is ``None`` inside the worker (it can't cross a
    process boundary); ``_emit`` falls back to logging and ``run()`` reports
    per-position completion from the returned result list.
    """
    return _process_position(
        job.pos_name,
        tiff_root,
        out_base,
        selected_channels,
        denoise_channels,
        method,
        params,
        job.max_frames,
        None,
        job.frame_range,
        config,
    )


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Denoise TIFF images, applying crop/stabilisation from sidecar JSON.

    Reads positions from config["positions"]["selected"] and channels from
    config["channels"]["selected"]. Denoising method and parameters come from
    config["denoising"]. Crop ROI and per-frame stabilisation shifts are read
    from the sidecar JSON files in ``Tiff/PosNN/meta/`` (crop/stab is applied on
    the fly) — no intermediate image stacks are written.

    Output: Denoised_images/<method>_<params>/PosNN/<Channel>/ (the method and every
    one of its parameters, e.g. ``wavelet_strength_5_wavelet_mode_hard``)

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory`, the TIFF root, the position and channel
            selections, each position's frame range, the `denoising` section and the
            crop/stab rectangles are read.
        test: Test mode (`--test`): only the highest-numbered position and the first 3
            frames of each channel there, whatever the frame range; writes under
            `Denoised_images/<method>_<params>/Verifications/PosNN/<Channel>/`
            instead of the real tree.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    src_str = source_directory(config)
    if not src_str:
        return StageResult("denoising", 1, "source_directory not set in config")

    source_dir = Path(src_str)
    tiff_root = _tiff_root(config, source_dir)
    if not tiff_root.is_dir():
        return StageResult("denoising", 1, f"TIFF directory not found: {tiff_root}")

    positions = _resolve_positions(config)
    if not positions:
        return StageResult("denoising", 1, "No positions configured (positions.selected is empty)")

    method, params, denoise_channels = _resolve_denoise_config(config)

    # An EMPTY channel list denoises nothing: skip outright (no reads, no writes,
    # rc=0) — otherwise the stage mirrors every raw TIFF into Denoised_images/ for
    # nothing. A PARTIAL list still mirrors the untargeted channels, deliberately,
    # so Denoised_images/ carries a complete set for `segmentation.use_denoised`.
    if isinstance(denoise_channels, list) and not denoise_channels:
        msg = (
            "denoising.channels is empty — nothing to denoise, skipping the stage "
            "(no Denoised_images/ written). Set it to \"*\" or list the channels."
        )
        _emit(progress_callback, msg)
        return StageResult("denoising", 0, msg, {"skipped": True, "reason": "no_channels"})

    # A hand-edited parameter the webapp's save would have refused:
    # refused here, by name and value, before a frame is read or a directory made.
    refusal = denoising_param_refusal(method, params)
    if refusal is not None:
        msg = f"Denoising refused, nothing written: {refusal}"
        logger.error(msg)
        _emit(progress_callback, msg)
        return StageResult(
            "denoising", 1, msg, {"method": method, "parameter_refusal": refusal}
        )

    tiff_root, out_base, selected_channels, jobs = _resolve_jobs(config, test=test)

    # Before anything is written: frames a quoted "false" switch ran ON in the
    # folder a genuine `false` names are never resumed from, read or written
    # beside (user 2026-11-30). A real run only; `--test` writes
    # under `Verifications/` and removes nothing.
    mislabelled = None if test else _remove_quoted_false_outputs(
        source_dir, method, params
    )
    mislabelled_note = (
        f" Removed {len(mislabelled['removed'])} channel set(s) "
        f"({', '.join(mislabelled['removed'])}) of "
        f"{mislabelled['folder']} that an earlier run, given "
        f"{mislabelled['switch']} as the quoted string \"false\", denoised with it on."
        if mislabelled and mislabelled["removed"]
        else ""
    )
    if mislabelled and "error" in mislabelled:
        msg = (
            "Denoising refused, nothing written: could not remove the frames an "
            f"earlier run given {mislabelled['switch']} as the quoted string "
            f"\"false\" wrote ({mislabelled['error']}).{mislabelled_note}"
        )
        logger.error(msg)
        _emit(progress_callback, msg)
        return StageResult(
            "denoising", 1, msg, {"method": method, "mislabelled_folder": mislabelled}
        )
    if mislabelled_note:
        _emit(progress_callback, mislabelled_note.strip())

    out_base.mkdir(parents=True, exist_ok=True)

    # Denoising is CPU-only: all four methods (wavelet, tv_chambolle, bilateral,
    # nl_means) run on skimage/CPU. There is no GPU path — conda-forge opencv ships
    # no CUDA backend (so the former cv2.cuda bilateral never engaged), and cuCIM is
    # not a bioio-env dependency. Denoising is CPU-bound
    # and memory-heavy → default native backend for true multi-process speedup with
    # crash isolation. The worker (_process_position) is pure and pyplot-free.
    # The device reaches the stage log as well as the callback.
    start_line = (
        f"Denoising {len(jobs)} position(s) with method '{method}' on CPU → {out_base}"
    )
    logger.info(start_line)
    if progress_callback:
        progress_callback(start_line)
    # Denoised fluorescence is for segmentation only: said whenever this
    # run remaps a fluorescence channel, in the log, the callback and the result.
    remapped = denoised_fluorescence_channels(config)
    quantification_warning = (
        f"{', '.join(remapped)} denoised. {DENOISED_NOT_QUANTITATIVE}" if remapped else None
    )
    if quantification_warning:
        logger.warning(quantification_warning)
        _emit(progress_callback, f"WARNING: {quantification_warning}")

    results: list[dict[str, Any]] = []
    result_list, exec_failures = run_jobs_parallel(
        jobs,
        partial(
            _process_position_job,
            tiff_root=tiff_root,
            out_base=out_base,
            selected_channels=selected_channels,
            denoise_channels=denoise_channels,
            method=method,
            params=params,
            config=config,
        ),
        config=config,
        ram_per_job_bytes=_DEFAULT_RAM_PER_JOB_BYTES,
        progress_callback=progress_callback,
    )
    results.extend(result_list)
    for job, exc in exec_failures:
        results.append({"pos": job.pos_name, "ok": False, "error": str(exc)})

    failures = [
        f"{r['pos']}: {r.get('error', 'unknown error')}"
        for r in results
        if not r.get("ok")
    ]

    positions_ok = sum(1 for r in results if r.get("ok"))
    positions_failed = len(results) - positions_ok
    total_frames = sum(r.get("frames", 0) for r in results if r.get("ok"))

    # Report the losses, not just the survivors: a position whose channels held no
    # TIFF wrote nothing and was still counted among the "N position(s)" the
    # success message claims.
    positions_without_data = [
        str(r["pos"]) for r in results if r.get("ok") and not r.get("frames")
    ]
    if positions_without_data:
        logger.warning(
            "No source TIFF in scope for %s — those position(s) contribute "
            "nothing to this stage. Run `friendchip bio2tiff` for them first.",
            ", ".join(positions_without_data),
        )

    # Unreadable source frames are skipped by design and REPORTED.
    unreadable_sources = {
        f"{r['pos']}/{channel}": names
        for r in results
        for channel, names in (r.get("unreadable_sources") or {}).items()
    }

    if failures:
        msg = (
            f"Denoising finished with {positions_failed} failure(s): "
            + "; ".join(failures)
        )
        rc = 1
    elif not total_frames:
        # Every requested position was readable and none supplied a frame: an
        # empty scope, not a stage that finished. Name what was asked for.
        scope = f"{len(jobs)} position(s)"
        if selected_channels:
            scope += f" x channel(s) {', '.join(selected_channels)}"
        msg = (
            f"No frames to denoise: no TIFF in scope under {tiff_root} for {scope}"
        )
        logger.error(msg)
        rc = 1
    else:
        msg = (
            f"Denoising complete: {positions_ok} position(s), "
            f"{total_frames} frame(s) written to {out_base}."
        )
        if positions_without_data:
            msg += (
                f" {len(positions_without_data)} requested position(s) held no "
                f"frame in scope ({', '.join(positions_without_data)})."
            )
        if unreadable_sources:
            n = sum(len(v) for v in unreadable_sources.values())
            msg += (
                f" {n} unreadable source frame(s) skipped in "
                f"{', '.join(sorted(unreadable_sources))}."
            )
        rc = 0

    msg += mislabelled_note
    verification = verify_denoising_outputs(config, test=test)

    _emit(progress_callback, msg)
    return StageResult(
        "denoising",
        rc,
        msg,
        {
            "method": method,
            "method_dir": str(out_base),
            "positions_ok": positions_ok,
            "positions_failed": positions_failed,
            "total_frames_written": total_frames,
            "positions_without_data": positions_without_data,
            "unreadable_sources": unreadable_sources,
            "results": results,
            "verification": verification,
            **({"quantification_warning": quantification_warning} if quantification_warning else {}),
            **({"mislabelled_folder": mislabelled} if mislabelled else {}),
        },
    )


def verify_denoising_outputs(config: Mapping[str, Any], *, test: bool = False) -> dict[str, Any]:
    """Check the denoised TIFFs exist, are non-empty, and are THIS run's.

    Existence is derived from the current SOURCE frames, which a previous run's
    output satisfies exactly as well — and the denoising METHOD is part of the
    output path while its parameters are not, so images produced with a different
    wavelet level or TV weight sit at the very same paths. Each channel's
    `_job.json` ([INV-21]) carries that parameter fingerprint, so it is the only
    thing here that can tell the two apart. A channel with no manifest predates
    the record and is not reported.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`); the same
            keys `run()` reads.
        test: Check what a `test=True` run writes (the highest-numbered position, 3
            frames per channel, under
            `Denoised_images/<method>_<params>/Verifications/`) instead of the full
            run's outputs; the scope is `run()`'s own ([INV-11]).
    """
    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}

    # Mirror run()'s empty-channel skip ([INV-11]): it writes nothing by design, so
    # a missing output dir is the correct outcome, not a failure.
    _method, _params, denoise_channels = _resolve_denoise_config(config)
    if isinstance(denoise_channels, list) and not denoise_channels:
        return {"ok": True, "skipped": True, "reason": "no_channels", "expected": 0}

    tiff_root, out_base, selected_channels, jobs = _resolve_jobs(config, test=test)

    if not out_base.is_dir():
        return {"ok": False, "error": f"Output directory not found: {out_base}"}

    # [INV-11] Scope (positions, frame range, test-mode reduction + 3-frame cap)
    # comes from the same _resolve_jobs run() uses, so a successful run can't be
    # flagged ok=False with spurious missing files.
    expected = 0
    missing: list[str] = []
    empty: list[str] = []
    stale_jobs: list[str] = []
    # A requested position that is not on disk, and one whose channels hold no
    # source frame, both left the loop with nothing recorded — so the verifier
    # answered ok over an empty scope with no evidence at all.
    missing_positions: list[str] = []
    positions_without_data: list[str] = []

    for job in jobs:
        pos_dir = tiff_root / source_position(config, job.pos_name)
        if not pos_dir.is_dir():
            missing_positions.append(job.pos_name)
            continue
        frames_in_position = 0
        channel_work, _without = _channel_work(
            pos_dir, selected_channels,
            max_frames=job.max_frames, frame_range=job.frame_range,
        )
        geometry = _geometry_params(config, job.pos_name)
        for channel_dir, src_files, _first_fn in channel_work:
            out_dir = out_base / job.pos_name / channel_dir.name
            # Which contract did the record on disk hash? One written before the
            # geometry joined the parameter set covers the method alone, and
            # holding it to the wider set would report every experiment denoised
            # before 2026-09-19 as "stage parameters changed".
            record = read_job_manifest(out_dir)
            legacy = bool(record) and record.get("params_scope") != PARAMS_SCOPE
            reason = manifest_contradicts_disk(
                out_dir,
                params=_manifest_params(
                    method=_method,
                    params=_params,
                    denoise=(
                        channel_dir.name in denoise_channels
                        if isinstance(denoise_channels, list) else True
                    ),
                    geometry=geometry,
                    legacy=legacy,
                    restores_contrast=restore_export_contrast(
                        config, tiff_root, job.pos_name, channel_dir.name
                    ),
                ),
                suffixes=(".tif", ".tiff"),
            )
            if reason:
                stale_jobs.append(f"{job.pos_name}/{channel_dir.name}: {reason}")
            frames_in_position += len(src_files)
            for src in src_files:
                out_path = out_dir / src.name
                if not out_path.exists():
                    # Mirror run: an unreadable/corrupt source frame is skipped
                    # (no output written), not a failure. Re-read only the
                    # suspicious sources (those whose output is missing) so the
                    # check stays cheap, and don't count an unreadable one as
                    # missing ([INV-11]).
                    if _load_image(src) is None:
                        continue
                    expected += 1
                    missing.append(str(out_path))
                else:
                    expected += 1
                    if out_path.stat().st_size == 0:
                        empty.append(str(out_path))

        if not frames_in_position:
            positions_without_data.append(job.pos_name)

    result: dict[str, Any] = {
        "ok": (
            not missing
            and not empty
            and not stale_jobs
            and not missing_positions
            and expected > 0
        ),
        "expected_files": expected,
        "verified_files": expected - len(missing) - len(empty),
        "missing_files": missing,
        "empty_files": empty,
        "stale_jobs": stale_jobs,
        "missing_positions": missing_positions,
        "positions_without_data": positions_without_data,
    }
    if missing_positions:
        result["error"] = (
            f"{len(missing_positions)} requested position(s) have no TIFF "
            f"directory: {', '.join(missing_positions)}"
        )
    elif not expected:
        # Nothing to check is not the same as everything checked out.
        result["error"] = (
            f"No source TIFF in scope under {tiff_root} for "
            f"{len(jobs)} requested position(s) — nothing to verify"
        )
    return result
