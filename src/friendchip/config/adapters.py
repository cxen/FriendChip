from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger("friendchip.config")


def source_directory(config: Mapping[str, Any]) -> str:
    """The experiment root: THE one resolver, for execution and validation alike.

    Precedence, and what counts as unset — stated once because five copies of
    this function once disagreed on both:

    1. ``paths.source_directory``, then 2. ``experiment.source_directory``.
       ``paths`` wins because it is the key staging rewrites: a staged working
       config keeps ``experiment.source_directory`` pointing at the ORIGIN, so a
       resolver that asked ``experiment`` first put every notification sidecar
       beside the origin while the run wrote to the working dir.
    3. A value counts only if it is a non-blank string (or a path object); it is
       returned stripped. A blank ``paths`` value falls through to
       ``experiment`` rather than masking it, and anything else — an int, a
       dict, a legacy top-level ``source_directory`` — is not a source root.

    Returns ``""`` when nothing qualifies. :func:`source_dir_path` is the
    expanded, resolved form.

    Args:
        config: A FriendChip config mapping; only ``paths.source_directory`` and
            ``experiment.source_directory`` are read. A value loaded from a file is
            already anchored at the file's directory by ``load_config``.
    """
    for section in ("paths", "experiment"):
        block = config.get(section)
        if not isinstance(block, Mapping):
            continue
        raw = block.get("source_directory")
        if isinstance(raw, os.PathLike):
            raw = os.fspath(raw)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


def origin_directory(config: Mapping[str, Any]) -> str:
    """Where the experiment came from, when "Work locally" staging is in use.

    Empty unless the user staged the experiment onto a local disk. See
    ``paths.origin_directory`` in ``config/store.py``.

    Args:
        config: A FriendChip config mapping; only ``paths.origin_directory`` is
            read, and a non-string value counts as unset.
    """
    paths = config.get("paths")
    if isinstance(paths, Mapping) and isinstance(paths.get("origin_directory"), str):
        return str(paths["origin_directory"])
    return ""


def working_directory(config: Mapping[str, Any]) -> str:
    """Where this experiment's work is being done, when it is staged elsewhere.

    The mirror of :func:`origin_directory`, and set on the OTHER config: staging
    writes it into the origin's own config so that opening the origin can say
    "the work is over there" instead of presenting a shell of an experiment with
    no ``Tiff/``, no crop rectangles and no stage reports. Empty when the
    experiment is not staged, and cleared by "Finish working locally".

    Args:
        config: A FriendChip config mapping; only ``paths.working_directory`` is
            read, and a non-string value counts as unset.
    """
    paths = config.get("paths")
    if isinstance(paths, Mapping) and isinstance(paths.get("working_directory"), str):
        return str(paths["working_directory"])
    return ""


def image_source_directory(config: Mapping[str, Any]) -> str:
    """Directory holding the raw ``.lif``/``.nd2`` — bio2tiff's INPUT.

    This is the ONE place staging diverges from `source_directory`. Under "Work
    locally" the raw acquisition stays on the share (101 GiB on the measured
    experiment; copying it locally would not fit beside the derived trees and
    would save nothing, since bio2tiff already streams it at line rate), while
    every *output* keeps deriving from `source_directory`.

    Falls back to `source_directory` when no origin is set, so an unstaged
    experiment behaves exactly as before.

    Args:
        config: A FriendChip config mapping; ``paths.origin_directory`` is read,
            then the ``source_directory`` keys.
    """
    return origin_directory(config) or source_directory(config)


def experiment_identity_directory(config: Mapping[str, Any]) -> str:
    """The directory whose NAME identifies the experiment.

    A second question from :func:`image_source_directory`, resolving to the same
    place for the same reason: a working directory is a scratch location
    (`/scratch/friendchip/run1`), so anything that reads identity out of the path
    — the date and strain condition `growth_database` keys an experiment by, the
    name burned into a movie overlay — must read the ORIGIN, not the staging
    destination. Kept separate from `image_source_directory` because the two
    would not necessarily move together: one is "where the pixels are", this is
    "what this experiment is called".

    Falls back to `source_directory` when no origin is set, so an unstaged
    experiment behaves exactly as before.

    Args:
        config: A FriendChip config mapping; ``paths.origin_directory`` is read,
            then the ``source_directory`` keys.
    """
    return origin_directory(config) or source_directory(config)


def source_dir_path(config: Mapping[str, Any]) -> Path | None:
    """Resolved experiment source directory, or ``None`` if unset.

    Single home for what the CLI and webapp each used to define locally as
    ``_source_dir_from_config``. Resolves eagerly (the CLI relied on this; the
    webapp re-resolves at its call sites, so the extra ``resolve()`` is a no-op
    there).

    A relative value in a config FILE is already absolute here: ``load_config``
    anchors it at the file's directory. One still relative in memory
    came from no file, so it resolves against the cwd.

    Args:
        config: A FriendChip config mapping, resolved through
            :func:`source_directory` (``~`` is expanded).
    """
    raw = source_directory(config)
    if not raw:
        return None
    return Path(raw).expanduser().resolve()



