"""Find the folders of a channel that the sample sheet says holds no strain.

``friendchip cleanup --config`` calls `sweep_absent_channel_masks`. A cluster login
node may have a processor older than numpy's baseline, and the command must run
there, so this module and everything it imports load without numpy: neither
module-level nor call-time imports here reach it. Segmentation, which
needs numpy, imports `OMNIPOSE_DIR_SUFFIX` from here.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from friendchip.config.adapters import source_directory
from friendchip.image.channels import channel_has_no_strain
from friendchip.runners._helpers import (
    DENOISED_DIR_NAME,
    SEGMENTATION_DIR_NAME,
    _is_fluor_channel,
    _tiff_root,
    sheet_channel_declaration,
)

logger = logging.getLogger("friendchip.segmentation")

# Suffix of the directory Omnipose's own mCherry segmentation is kept in when the
# mCherry channel is DERIVED from Phase (2026-09-02): the derived masks
# take the channel's own directory so every downstream stage reads them unchanged,
# and Omnipose's masks stay beside them as the evidence the derivation needs on
# every run. Same resume manifest, same file names — a directory rename.
OMNIPOSE_DIR_SUFFIX = "_omnipose"


@dataclass
class AbsentChannelReport:
    """What `sweep_absent_channel_masks` found, and once applied what became of it.

    ``found`` is the candidate list, ``(directory, file count)``: what a dry run
    would remove. ``removed`` and ``failures`` are the outcome, confirmed against
    disk, the same shape as `MacosJunkReport` and `OrphanTempReport`: a directory
    still on disk after its removal is a failure ``(directory, reason)``, never a
    warning left out of the count. ``skipped`` is ``(directory,
    reason)`` for a directory that would be found but is reached through a
    symbolic link: listed as left, never removed.
    """

    applied: bool = False
    found: list[tuple[Path, int]] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    removed: list[tuple[Path, int]] = field(default_factory=list)
    failures: list[tuple[Path, str]] = field(default_factory=list)


def sweep_absent_channel_masks(
    config: Mapping[str, Any], *, apply: bool = False
) -> AbsentChannelReport:
    """Folders on disk for a channel that the sample sheet says holds no strain.

    Covers masks, exported TIFFs (``Tiff/PosNN/<channel>``) and denoised copies. The
    stages no longer write them, and this finds the ones an earlier run left.
    It reads the same declaration as segmentation's per-position run.

    ``found`` lists ``(directory, file count)``. It deletes real masks, so it is a dry
    run unless ``apply``: read the list first. Once applied, a folder that is still on
    disk is in ``failures``, with the error.

    A folder reached through a symbolic link is in ``skipped`` with the reason and is
    never removed (`reached_through_link`), because a scratch copy may link
    into the real experiment. The check starts at the first folder below the experiment,
    or at each position folder when the Tiff root is the experiment folder itself. Folders above those are what the config names, and are not checked.

    Args:
        config: The experiment config (the loaded `friendchip_config.json`);
            `paths.source_directory`, the TIFF root and the sample sheet's per-position
            channel declaration are read.
        apply: When true, delete each directory found and record it in ``removed`` or
            ``failures``; when false (the default), delete nothing.
    """
    from friendchip.runners._helpers.cleanup import reached_through_link

    src = Path(source_directory(config))

    # The mask tree, the exported TIFFs and every denoised copy. bio2tiff writes no
    # channel the sheet declares absent, so a folder found here is from an older export.
    # `_top` gives the folder the link check starts from: the first component below the
    # experiment, or the root itself when it lies outside the experiment.
    # When the root is the experiment (``tiff_directory`` ``"."``), the check starts at
    # each position folder; starting higher would skip every Tiff channel folder of an
    # experiment reached through a link.
    def _top(root: Path) -> Path | None:
        try:
            parts = root.relative_to(src).parts
        except ValueError:
            return root
        if not parts:
            return None
        return root if ".." in parts else src / parts[0]

    roots = [src / SEGMENTATION_DIR_NAME, _tiff_root(config, src)]
    denoised = src / DENOISED_DIR_NAME
    if denoised.is_dir():
        roots += sorted(d for d in denoised.iterdir() if d.is_dir())
    report = AbsentChannelReport(applied=apply)
    found = report.found
    declared = sheet_channel_declaration(config)
    for root in roots:
        top = _top(root)
        if not root.is_dir():
            continue
        for pos_dir in sorted(root.iterdir()):
            if not pos_dir.is_dir() or not pos_dir.name.startswith("Pos"):
                continue
            pos = pos_dir.name
            for d in sorted(pos_dir.iterdir()):
                if not d.is_dir():
                    continue
                # `<channel>_omnipose` holds the same channel's Omnipose masks, so the
                # question is asked of the channel, not of the directory name.
                channel = d.name
                if channel.endswith(OMNIPOSE_DIR_SUFFIX):
                    channel = channel[: -len(OMNIPOSE_DIR_SUFFIX)]
                # Only a fluorescence CHANNEL directory can be "absent": Tiff/PosNN
                # also holds `meta/` (the stabilisation sidecars), which the first
                # dry run on 20260715 listed for deletion.
                if not _is_fluor_channel(channel):
                    continue
                if not channel_has_no_strain(declared, pos, channel):
                    continue
                # Read-only enumeration may pass a link, to name what it leaves;
                # nothing reached through one is ever removed.
                linked = reached_through_link(top or pos_dir, d)
                if linked is not None:
                    report.skipped.append((d, linked))
                    continue
                n = sum(1 for f in d.rglob("*") if f.is_file())
                found.append((d, n))
    if not apply:
        return report
    import shutil

    for d, n in found:
        error: str | None = None
        try:
            shutil.rmtree(d)
        except OSError as exc:
            error = str(exc)
        # Disk decides, not the call.
        if d.exists():
            reason = error or "still present after removal"
            report.failures.append((d, reason))
            logger.warning("Could not remove %s: %s", d, reason)
            continue
        logger.info(
            "Removed %s (%d file(s)) — no strain declared in this channel", d, n
        )
        report.removed.append((d, n))
    return report
