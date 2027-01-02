from __future__ import annotations

import gc
import logging
from collections.abc import Mapping
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from friendchip.config.adapters import source_directory
from friendchip.runners._helpers import (
    _MASK_SUFFIX_MAP,
    ACCESSORY_MANIFEST_NAME,
    ACCESSORY_OUTLINE_FILE_SCOPE,
    SEGMENTATION_DIR_NAME,
    ProgressCallback,
    _emit,
    _filter_by_frame_range,
    _frame_number_from_name,  # noqa: F401 — re-exported for tests
    _resolve_channels,
    _resolve_frame_range_for_position,
    _resolve_positions,
    _test_reduce_positions,
    accessory_masks_not_needed,
    label_outlines,
    manifest_contradicts_disk,
    read_job_manifest,
    reporter_channels,
    run_jobs_parallel,
    save_tiff_atomic,
    write_job_manifest,
)
from friendchip.stages.base import StageResult, disabled_result

logger = logging.getLogger("friendchip.accessory_masks")

# This stage writes IN PLACE, beside `segmentation`'s masks, so the `_job.json`
# already in that directory is segmentation's. A record of our own under the same
# name would overwrite it and un-resume an hour of GPU work — hence a second,
# differently-named one. It co-locates just as well: `rm -rf` the channel
# directory and both records go with the files they describe ([INV-21]). The
# name is `_helpers.ACCESSORY_MANIFEST_NAME`, which `friendchip cleanup` reads too.

# The scope marker a record carries so a later run can tell WHICH inputs its
# fingerprint covered. Records written before 2026-09-19 hashed the
# `_cp_masks.tif` alone; they carry no marker and are compared against that
# narrower set (see `verify_accessory_masks_outputs`), so widening the contract
# to include the outline does not report every already-processed experiment as
# stale — the same discipline as an absent fingerprint being optional.
#
# Records written until 2027-01-01 carry `LEGACY_FILE_SCOPE`: the shadow was the
# binary minus an outline FILE, the legacy `_outlines.jpeg` or segmentation's
# `_cp_outlines.tif`, and both were inputs. Segmentation writes no outline file
# any more and the outline is computed from the mask, so the inputs
# are the masks and a legacy `_outlines.jpeg` where one exists. A record of the
# older scope is compared against the files it hashed, so a tree processed
# before the change verifies as it did while those files are untouched.
INPUTS_SCOPE = "masks+legacy_outlines"
LEGACY_FILE_SCOPE = ACCESSORY_OUTLINE_FILE_SCOPE

# back-compat: 2027-01-01 records written while the shadow came from this file.
# The outline file segmentation wrote beside every mask until 2027-01-01. Never
# read for a shadow now; named only to compare a `LEGACY_FILE_SCOPE` record.
_RETIRED_OUTLINE_SUFFIX = "_cp_outlines.tif"

# Per-position RAM budget for the adaptive-concurrency paradigm (probe→size→cap),
# passed to run_jobs_parallel(ram_per_job_bytes=…). A worker holds ONE frame at a
# time (a label image plus its binary, shadow and outline — a few MB), so this is
# a deliberate over-estimate: it under-admits, never OOMs.
_DEFAULT_RAM_PER_JOB_BYTES = 1536 * 2**20


def _mask_stem(mask_path: Path) -> str:
    """*mask_path*'s name minus its `_cp_masks.tif` suffix.

    Cut by length, not by spelling: ``_collect_mask_files`` matches the suffix
    case-insensitively, and a `replace` would also strip a `_cp_masks` inside
    the stem.
    """
    return mask_path.name[: -len(_MASK_SUFFIX_MAP["cp_masks"])]


def _derived_path(mask_path: Path, kind: str) -> Path:
    """The file of *kind* (a `_MASK_SUFFIX_MAP` key) that sits beside *mask_path*.

    One spelling of every suffix this stage reads or writes, shared with the
    consumers (optical_flow, growth_of) that select by the same map.
    """
    return mask_path.parent / f"{_mask_stem(mask_path)}{_MASK_SUFFIX_MAP[kind]}"


def _seg_root(source_dir: Path) -> Path:
    return source_dir / SEGMENTATION_DIR_NAME


def _reporters_only_refusal(config: Mapping[str, Any]) -> str | None:
    """Why a ``channels.selected`` of reporters only refuses the run, or `None`.

    Under ``acquisition.fluorescence_is_expression`` `_resolve_channels` drops every
    reporter. The empty list that leaves reads as no selection at all in the folder
    listings here, which take every channel folder, so a reporter's masks got
    accessory masks. Refused by run and verify alike ([INV-11]), as
    segmentation and optical flow refuse it; an empty ``channels.selected`` still
    reads every folder.
    """
    if _resolve_channels(config):
        return None
    reporters = reporter_channels(config)
    if not reporters:
        return None
    return (
        "channels.selected holds only reporters under "
        f"acquisition.fluorescence_is_expression ({', '.join(reporters)}), which are "
        "measured, never segmented or read by optical flow: no channel is left for "
        "accessory masks. Add Phase to channels.selected."
    )


def config_refusal(config: Mapping[str, Any]) -> str | None:
    """Why the stage would refuse this config, or ``None``.

    The stage has no ``preview_resume``, so ``friendchip plan`` reads this
    instead and shows the refusal `run()` makes. It asks what
    `run()` asks, in its order: a stage optical flow does not need is switched
    off, never refused; a bad ``optical_flow.enabled`` is refused; then a
    ``channels.selected`` of reporters only (`_reporters_only_refusal`).

    Args:
        config: The experiment config; `optical_flow`, `acquisition.fluorescence_is_expression`
            and `channels.selected` are read.
    """
    try:
        if accessory_masks_not_needed(config) is not None:
            return None
    except ValueError as exc:  # run() refuses it too
        return str(exc)
    return _reporters_only_refusal(config)


class _AccJob(NamedTuple):
    pos_name: str
    frame_range: tuple[int, int] | None
    max_frames: int | None
    # A test run writes its masks in place but no record (see the marker below).
    test: bool


def _resolve_jobs(
    config: Mapping[str, Any], *, test: bool
) -> tuple[Path, list[str], list[_AccJob]]:
    """Single source of run/verify scope — [INV-11].

    Returns ``(seg_dir, selected_channels, jobs)``. Both ``run()`` and
    ``verify_accessory_masks_outputs`` consume this so they cannot drift on which
    positions, frame range or test-mode reduction are in scope. Callers
    validate ``source_directory``/``seg_dir`` existence before calling.

    Every split subdirectory is in scope, and the frame range is the experiment's
    (per group, else top level): the stage's own ``selected_splits`` /
    ``frame_range`` overrides were never in ``default_config``, the webapp or the
    wiki, no config on the share set them, and they are retired (``REMOVED_KEYS``). A mask is fully determined by its own frame, so a narrower
    scope only ever left masks without their derived files.
    """
    source_dir = Path(source_directory(config))
    seg_dir = _seg_root(source_dir)
    selected_channels = _resolve_channels(config)

    pos_names = _test_reduce_positions(_resolve_positions(config), test=test)
    # test-output-exempt: this stage writes its derived masks IN PLACE beside the
    # `_cp_masks.tif` they come from — that is the output contract ([INV-24]).
    # Safe on the production tree: `_process_mask` has no parameters and no
    # cross-frame state, so a test frame is byte-identical to a full run's.
    # The RECORD is not: it would describe one frame, so a test run writes none and
    # leaves the full run's in place.
    max_frames: int | None = 1 if test else None

    jobs = [
        _AccJob(
            pos_name=pos_name,
            frame_range=(
                None if test else _resolve_frame_range_for_position(config, pos_name)
            ),
            max_frames=max_frames,
            test=test,
        )
        for pos_name in pos_names
    ]
    return seg_dir, selected_channels, jobs


def _collect_mask_files(
    channel_dir: Path,
    *,
    frame_range: tuple[int, int] | None = None,
    max_files: int | None = None,
) -> list[Path]:
    """Find _cp_masks.tif files in channel_dir and every split subdirectory."""
    suffix = _MASK_SUFFIX_MAP["cp_masks"]

    def _masks_in(directory: Path) -> list[Path]:
        return [
            p
            for p in sorted(directory.iterdir())
            if p.is_file() and p.name.lower().endswith(suffix)
        ]

    files = _masks_in(channel_dir)
    for subdir in sorted(d for d in channel_dir.iterdir() if d.is_dir()):
        files.extend(_masks_in(subdir))

    if frame_range is not None:
        files = _filter_by_frame_range(files, frame_range)

    if max_files is not None:
        files = files[:max_files]

    return files


def _legacy_outline_for_mask(mask_path: Path) -> Path | None:
    """The legacy ``_outlines.jpeg`` beside this mask, or None.

    ONE resolver, because the shadow's identity depends on this choice: the
    worker derives the shadow from what this returns and ``_job_inputs_by_dir``
    records the same file, so replacing, adding or deleting one moves the input
    fingerprint the verifier reads.

    Precedence: a legacy ``_outlines.jpeg`` (written by the legacy
    Segmentation.py) where one exists, else the outline computed from the mask
    (`label_outlines`). A ``_cp_outlines.tif`` an older segmentation left is
    never read: it may be older than the mask beside it.
    """
    # back-compat: (2026-10-17) the legacy Segmentation.py outline, not a
    # FriendChip output, so not in `_MASK_SUFFIX_MAP`; needed while a pre-FriendChip
    # tree exists.
    legacy = mask_path.parent / f"{_mask_stem(mask_path)}_outlines.jpeg"
    return legacy if legacy.exists() else None


def _file_outline_for_mask(mask_path: Path) -> Path | None:
    """The outline FILE a `LEGACY_FILE_SCOPE` record hashed for this mask, or None.

    The legacy ``_outlines.jpeg``, then the ``_cp_outlines.tif`` segmentation
    wrote until 2027-01-01. For comparing such a record only; no shadow is
    derived from the second.
    """
    legacy = _legacy_outline_for_mask(mask_path)
    if legacy is not None:
        return legacy
    retired = mask_path.parent / f"{_mask_stem(mask_path)}{_RETIRED_OUTLINE_SUFFIX}"
    return retired if retired.exists() else None


def _process_mask(mask_path: Path) -> tuple[dict[str, str], list[str]]:
    """Generate the binary and the shadow mask from a cp_masks TIFF.

    Binary mask: labels > 0 → uint8 255, background → 0.
    Shadow mask: binary minus each cell's outline pixels (written alongside input).
    The outline is computed from the mask (`label_outlines`), so every mask has a
    shadow; a legacy ``_outlines.jpeg`` beside the mask is read instead.

    Returns (outputs, errors) where outputs maps mask type to written path.
    """
    from skimage import io as skio

    results: dict[str, str] = {}
    errors: list[str] = []

    try:
        cp_mask = skio.imread(str(mask_path))
        binary_arr = (cp_mask > 0).astype(np.uint8) * 255

        bin_path = _derived_path(mask_path, "binary")
        save_tiff_atomic(bin_path, binary_arr)
        results["binary"] = str(bin_path)

        # Shadow mask: subtract the outline pixels. Legacy Segmentation.py wrote
        # _outlines.jpeg (bright uint8 pixels); otherwise the outline is what
        # segmentation used to write as _cp_outlines.tif, computed here from the
        # same labels by the same function, so the shadow is the one the file
        # gave.
        legacy_path = _legacy_outline_for_mask(mask_path)
        shad_path = _derived_path(mask_path, "shadow")
        try:
            if legacy_path is None:
                # any non-zero pixel is a boundary pixel
                outline_mask = label_outlines(cp_mask).astype(bool)
            else:
                outline_img = skio.imread(str(legacy_path))
                if outline_img.ndim >= 3:
                    outline_img = outline_img[:, :, 0]
                # JPEG: pixels brighter than 240 (in uint8) are outlines
                from skimage.util import img_as_ubyte

                outline_mask = img_as_ubyte(outline_img) > 240

            shadow = binary_arr.copy()
            shadow[outline_mask] = 0

            save_tiff_atomic(shad_path, shadow)
            results["shadow"] = str(shad_path)
        except Exception as exc:  # noqa: BLE001 - besteffort
            errors.append(f"shadow {mask_path.name}: {exc}")

    except Exception as exc:  # noqa: BLE001 - besteffort
        errors.append(f"binary {mask_path.name}: {exc}")

    return results, errors


def _masks_by_dir(mask_files: list[Path]) -> dict[Path, list[Path]]:
    """Group in-scope ``_cp_masks.tif`` inputs by the directory they live in.

    Outputs land beside their input, so a channel's masks can span the channel
    root and any number of split subdirectories. Both ``run()`` and
    ``verify_accessory_masks_outputs`` group the same way, so a record is always
    read against the input set it was written from.
    """
    by_dir: dict[Path, list[Path]] = {}
    for mask_path in mask_files:
        by_dir.setdefault(mask_path.parent, []).append(mask_path)
    return by_dir


def _job_inputs_by_dir(
    mask_files: list[Path], *, scope: str | None = INPUTS_SCOPE
) -> dict[Path, list[Path]]:
    """Every input a directory's outputs were derived from, grouped by directory.

    The binary mask comes from the ``_cp_masks.tif`` alone, and so does the
    shadow, unless a legacy ``_outlines.jpeg`` sits beside the mask: then the
    shadow is the binary MINUS that file, which is an input too, and a
    conditional one. An absent one contributes nothing, so its
    APPEARANCE moves the fingerprint exactly as its replacement does.

    ``scope`` is the record's ``inputs_scope``: `LEGACY_FILE_SCOPE` gives the
    set such a record hashed (its outline file of either kind), no marker
    (``None``) the masks alone.
    """
    by_dir: dict[Path, list[Path]] = {}
    for mask_path in mask_files:
        inputs = by_dir.setdefault(mask_path.parent, [])
        inputs.append(mask_path)
        if scope == INPUTS_SCOPE:
            outline = _legacy_outline_for_mask(mask_path)
        elif scope == LEGACY_FILE_SCOPE:
            outline = _file_outline_for_mask(mask_path)
        else:
            outline = None
        if outline is not None:
            inputs.append(outline)
    return by_dir


def _write_dir_manifests(
    pos_name: str,
    channel: str,
    mask_files: list[Path],
    written_by_dir: dict[Path, list[Path]],
    *,
    test: bool,
) -> None:
    """Record, in each output directory, what THIS run put there ([INV-21]).

    Written LAST and atomically, under this stage's own manifest name so it
    cannot clobber `segmentation`'s record in the same directory.

    ``params`` is deliberately empty: this stage has no content-affecting
    setting — its outputs are fully determined by their inputs, and the config
    keys it reads (positions, channels, frame range) only choose *which*
    masks to process. So the staleness worth catching is the one the input
    fingerprint sees: masks re-segmented (or a legacy outline re-drawn) underneath
    outputs derived from the previous ones, which existence alone can never
    distinguish. ``inputs`` is therefore the masks AND any legacy outline
    (``_job_inputs_by_dir``), not the masks alone.

    Nothing under ``test``: a test run's record would name one frame as the
    inputs and replace the full run's, so the next full verify read every other
    mask as "inputs changed".
    """
    if test:
        return
    for out_dir, inputs in _job_inputs_by_dir(mask_files).items():
        write_job_manifest(
            out_dir,
            stage="accessory_masks",
            job=f"{pos_name}/{channel}"
            + ("" if out_dir.name == channel else f"/{out_dir.name}"),
            # What was WRITTEN, not what was asked for: a per-mask failure is
            # reported through the position's ok flag, and recording an output
            # that does not exist would make a later verify report a *different*
            # defect than the one that happened.
            outputs=written_by_dir.get(out_dir, []),
            inputs=inputs,
            extra={
                "channel": channel,
                "position": pos_name,
                "inputs_scope": INPUTS_SCOPE,
            },
            name=ACCESSORY_MANIFEST_NAME,
        )


def _process_position(
    pos_name: str,
    seg_dir: Path,
    selected_channels: list[str],
    frame_range: tuple[int, int] | None,
    max_frames: int | None,
    progress_callback: ProgressCallback | None,
    *,
    test: bool = False,
) -> dict[str, Any]:
    pos_dir = seg_dir / pos_name
    if not pos_dir.is_dir():
        return {
            "pos": pos_name,
            "ok": False,
            "error": f"directory not found: {pos_dir}",
        }

    candidate_dirs = sorted(
        d for d in pos_dir.iterdir() if d.is_dir() and d.name != "meta"
    )
    # An empty selection is no selection and reads every folder; one reporter mode
    # emptied never gets here (`_reporters_only_refusal`).
    if selected_channels:
        channel_dirs = [d for d in candidate_dirs if d.name in selected_channels]
    else:
        channel_dirs = candidate_dirs

    if not channel_dirs:
        return {
            "pos": pos_name,
            "ok": False,
            "error": "no matching channel directories",
        }

    masks_processed = 0
    binary_written = 0
    shadow_written = 0
    all_errors: list[str] = []
    # A requested scope that supplies no input is not completed work: the loop
    # below used to `continue` past it and the position still reported ok with
    # "0 binary + 0 shadow". Name it instead: a channel directory
    # that holds no in-scope mask.
    channels_without_masks: list[str] = []

    for channel_dir in channel_dirs:
        mask_files = _collect_mask_files(
            channel_dir,
            frame_range=frame_range,
            max_files=max_frames,
        )
        if not mask_files:
            channels_without_masks.append(channel_dir.name)
            continue

        # One record per directory that actually receives outputs — the channel
        # root and each split subdirectory are separate jobs as far as the record
        # is concerned, because that is the granularity at which `rm -rf` and a
        # re-segmentation happen.
        written_by_dir: dict[Path, list[Path]] = {}
        for mask_path in mask_files:
            outputs, errors = _process_mask(mask_path)
            masks_processed += 1
            if "binary" in outputs:
                binary_written += 1
            if "shadow" in outputs:
                shadow_written += 1
            written_by_dir.setdefault(mask_path.parent, []).extend(
                Path(pth) for pth in outputs.values()
            )
            all_errors.extend(errors)

        _write_dir_manifests(
            pos_name, channel_dir.name, mask_files, written_by_dir, test=test
        )

        gc.collect()

    msg = (
        f"{pos_name}: {masks_processed} mask(s), {binary_written} binary, "
        f"{shadow_written} shadow"
    )
    if channels_without_masks:
        msg += f" (no in-scope mask under {', '.join(channels_without_masks)})"
    _emit(progress_callback, msg)
    # Every processed mask must write a _binary.tif (the always-expected output
    # verify checks). A per-mask binary failure therefore drops position ok so it
    # feeds rc, instead of leaving rc=0 while verification reports ok=False. A
    # missing shadow is reported in `errors` and doesn't fail the position.
    return {
        "pos": pos_name,
        "ok": binary_written == masks_processed,
        "masks_processed": masks_processed,
        "binary_written": binary_written,
        "shadow_written": shadow_written,
        "channels_without_masks": channels_without_masks,
        "errors": all_errors,
    }


def _process_position_job(
    job: _AccJob,
    seg_dir: Path,
    selected_channels: list[str],
) -> dict[str, Any]:
    """Single-arg adapter so ``run_jobs_parallel`` can drive ``_process_position``.

    Module-level (picklable by reference) so the multi-process backends can ship it
    to a worker. ``progress_callback`` is ``None`` inside the worker (it can't
    cross a process boundary); ``_emit`` falls back to logging and ``run()``
    reports per-position completion from the returned result list.
    """
    return _process_position(
        job.pos_name,
        seg_dir,
        selected_channels,
        job.frame_range,
        job.max_frames,
        None,
        test=job.test,
    )


def run(
    config: Mapping[str, Any],
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Generate binary and shadow accessory masks from segmentation _cp_masks.tif files.

    Reads positions and channels from config. For each mask file, writes:
      <stem>_binary.tif — binary (0/255) from cellpose label mask
      <stem>_shadow.tif — binary minus each cell's outline, computed from the mask

    Outputs are written alongside the input mask files inside Segmentation_masks/.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory`, the position and channel selections and each
            position's frame range are read.
        test: Test mode (`--test`): the highest-numbered position, first mask per
            channel. Written in place beside segmentation's masks, not under
            `Verifications/`, and without a job record.
        progress_callback: Called with each progress message (one string) on the driver;
            `None` sends them to the log at INFO instead.
    """
    try:
        reason = accessory_masks_not_needed(config)
    except ValueError as exc:
        return StageResult("accessory_masks", 1, str(exc))
    if reason is not None:
        return disabled_result("accessory_masks", reason)
    refusal = _reporters_only_refusal(config)
    if refusal is not None:
        return StageResult("accessory_masks", 1, refusal)

    src_str = source_directory(config)
    if not src_str:
        return StageResult("accessory_masks", 1, "source_directory not set in config")

    source_dir = Path(src_str)
    seg_dir = _seg_root(source_dir)
    if not seg_dir.is_dir():
        return StageResult(
            "accessory_masks", 1, f"Segmentation directory not found: {seg_dir}"
        )

    positions = _resolve_positions(config)
    if not positions:
        return StageResult(
            "accessory_masks",
            1,
            "No positions configured (positions.selected is empty)",
        )

    seg_dir, selected_channels, jobs = _resolve_jobs(config, test=test)

    _emit(
        progress_callback,
        f"Starting accessory mask generation for {len(jobs)} position(s)...",
    )

    # Positions are independent and the worker (_process_position) is pure (no
    # shared state, returns a dict) and pyplot-free, so the default native backend
    # gives true multi-process speedup with crash isolation.
    results: list[dict[str, Any]] = []
    result_list, exec_failures = run_jobs_parallel(
        jobs,
        partial(
            _process_position_job,
            seg_dir=seg_dir,
            selected_channels=selected_channels,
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
    total_masks = sum(r.get("masks_processed", 0) for r in results if r.get("ok"))
    total_binary = sum(r.get("binary_written", 0) for r in results if r.get("ok"))
    total_shadow = sum(r.get("shadow_written", 0) for r in results if r.get("ok"))

    # Report the losses, not just the survivors: a position whose channels held no
    # in-scope mask contributed nothing and used to be counted among the
    # "N position(s)" the message claims.
    positions_without_data = [
        str(r["pos"]) for r in results if r.get("ok") and not r.get("masks_processed")
    ]
    if positions_without_data:
        logger.warning(
            "No in-scope _cp_masks.tif for %s — those position(s) contribute "
            "nothing to this stage. Run `friendchip segmentation` for them first.",
            ", ".join(positions_without_data),
        )

    if failures:
        msg = (
            f"Accessory masks finished with {positions_failed} failure(s): "
            + "; ".join(failures)
        )
        rc = 1
    elif not total_masks:
        # Every requested position was readable and none supplied a single mask:
        # nothing was derived, so "complete" would be a success message over an
        # empty scope. Name what was asked for so the reason is on the record.
        scope = f"{len(jobs)} position(s)"
        if selected_channels:
            scope += f" x channel(s) {', '.join(selected_channels)}"
        msg = (
            f"No accessory masks to generate: no _cp_masks.tif in scope under "
            f"{seg_dir} for {scope}"
        )
        logger.error(msg)
        rc = 1
    else:
        msg = (
            f"Accessory masks complete: {positions_ok} position(s), "
            f"{total_binary} binary + {total_shadow} shadow mask(s) written."
        )
        if positions_without_data:
            msg += (
                f" {len(positions_without_data)} requested position(s) held no "
                f"mask in scope ({', '.join(positions_without_data)})."
            )
        rc = 0

    verification = verify_accessory_masks_outputs(config, test=test)

    _emit(progress_callback, msg)
    return StageResult(
        "accessory_masks",
        rc,
        msg,
        {
            "positions_ok": positions_ok,
            "positions_failed": positions_failed,
            "total_masks_processed": total_masks,
            "total_binary_written": total_binary,
            "total_shadow_written": total_shadow,
            "positions_without_data": positions_without_data,
            "results": results,
            "verification": verification,
        },
    )


def verify_accessory_masks_outputs(
    config: Mapping[str, Any], *, test: bool = False
) -> dict[str, Any]:
    """Check that the expected binary mask files exist beside each input mask.

    Nothing here clears an earlier run's masks, so a check for files alone would also
    pass masks whose inputs were segmented again since. Each folder's record
    (`_accessory_masks_job.json`, not `segmentation`'s `_job.json` beside it) is
    therefore compared with the disk and with a fingerprint of the masks it was built
    from ([INV-21]). A folder without a record is older than the records and is not
    reported.

    The scope is ``run()``'s own, through ``_resolve_jobs`` ([INV-11]): the same
    positions, test mode included, and the same ``frame_range`` per position.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory` and the position, channel and frame-range
            selections are read.
        test: Check what a `test=True` run writes instead of the full run's outputs. No
            record is compared, since a test run writes none.
    """
    try:
        reason = accessory_masks_not_needed(config)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if reason is not None:
        return {"ok": True, "complete": True, "note": reason}
    refusal = _reporters_only_refusal(config)
    if refusal is not None:  # run() refuses it too
        return {"ok": False, "error": refusal}

    src_str = source_directory(config)
    if not src_str:
        return {"ok": False, "error": "source_directory not set"}

    source_dir = Path(src_str)
    seg_dir = _seg_root(source_dir)
    if not seg_dir.is_dir():
        return {"ok": False, "error": f"Segmentation directory not found: {seg_dir}"}

    _, selected_channels, jobs = _resolve_jobs(config, test=test)

    expected = 0
    missing: list[str] = []
    empty: list[str] = []
    stale_jobs: list[str] = []
    # A requested position that is not on disk, and one whose channels hold no
    # in-scope mask, both used to leave the loop with nothing recorded — so a
    # verifier over an empty scope returned ok with zero evidence.
    missing_positions: list[str] = []
    positions_without_data: list[str] = []

    for job in jobs:
        pos_dir = seg_dir / job.pos_name
        if not pos_dir.is_dir():
            missing_positions.append(job.pos_name)
            continue
        masks_in_position = 0
        channel_dirs = [
            d
            for d in sorted(pos_dir.iterdir())
            if d.is_dir()
            and d.name != "meta"
            and (not selected_channels or d.name in selected_channels)
        ]
        for channel_dir in channel_dirs:
            mask_files = _collect_mask_files(
                channel_dir,
                frame_range=job.frame_range,
                max_files=job.max_frames,
            )
            # owns_dir=False: these directories are segmentation's, and hold its
            # masks beside our binary/shadow pair — a whole-directory
            # file count means nothing here. The exact check it was ever a proxy
            # for is the one that applies: every recorded output still present.
            masks_in_position += len(mask_files)
            # Which inputs did the record on disk hash? One written before the
            # outline joined the contract covers the masks alone, and one written
            # while the shadow came from an outline file covers that file too.
            # Holding either to another set would report every experiment
            # processed before the change as "inputs changed", so each is
            # compared against the set it hashed.
            # Under test the record on disk (if any) is the FULL run's, over a
            # scope this check does not cover; a test run writes none (A2).
            for out_dir in {} if job.test else _masks_by_dir(mask_files):
                record = read_job_manifest(out_dir, ACCESSORY_MANIFEST_NAME)
                scope = INPUTS_SCOPE if record is None else record.get("inputs_scope")
                inputs = _job_inputs_by_dir(mask_files, scope=scope).get(out_dir, [])
                reason = manifest_contradicts_disk(
                    out_dir,
                    inputs=inputs,
                    check_inputs=True,
                    owns_dir=False,
                    name=ACCESSORY_MANIFEST_NAME,
                )
                if reason:
                    rel = f"{job.pos_name}/{channel_dir.name}"
                    if out_dir.name != channel_dir.name:
                        rel += f"/{out_dir.name}"
                    stale_jobs.append(f"{rel}: {reason}")
            for mask_path in mask_files:
                bin_path = _derived_path(mask_path, "binary")
                expected += 1
                if not bin_path.exists():
                    missing.append(str(bin_path))
                elif bin_path.stat().st_size == 0:
                    empty.append(str(bin_path))

        if not masks_in_position:
            positions_without_data.append(job.pos_name)

    result: dict[str, Any] = {
        "ok": (
            not missing
            and not empty
            and not stale_jobs
            and not missing_positions
            and expected > 0
        ),
        "expected_binary_masks": expected,
        "verified_binary_masks": expected - len(missing) - len(empty),
        # The key the verify command's pass message counts, as segmentation's and
        # denoising's verifiers name it: the binary masks checked on disk (the
        # shadows are optional and are held by the folder's record instead).
        "verified_files": expected - len(missing) - len(empty),
        "missing_binary_masks": missing,
        "empty_binary_masks": empty,
        "stale_jobs": stale_jobs,
        "missing_positions": missing_positions,
        "positions_without_data": positions_without_data,
    }
    if missing_positions:
        result["error"] = (
            f"{len(missing_positions)} requested position(s) have no "
            f"segmentation directory: {', '.join(missing_positions)}"
        )
    elif not expected:
        # Nothing to check is not the same as everything checked out. Without
        # this the verifier answered ok=True over an empty or vanished scope,
        # which is the most permissive answer it could possibly give.
        result["error"] = (
            f"No _cp_masks.tif in scope under {seg_dir} for "
            f"{len(jobs)} requested position(s) — nothing to verify"
        )
    return result
