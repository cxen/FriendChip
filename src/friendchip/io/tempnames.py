"""The one spelling of an atomic writer's temp name.

Invariant: **a temp name never starts with a dot AND never ends in the
destination's suffix.**

- No leading dot: on the CIFS share a file CREATED under a dot-prefixed name keeps
  DOS HIDDEN (``user.cifs.dosattrib`` first byte 0x02) after the rename. The next
  open-with-truncate then raises EACCES, and ``rclone copy --update`` over the
  file exits 1 (permission denied). A rename from a non-dot temp measured 0x80
  (plain archive) even over a hidden target.
- Not the destination's suffix: every ``*.csv`` / ``*.tif`` glob and every
  suffix-filtered output count relies on a half-written temp not matching.

``<name>.<random>.partial`` satisfies both. A temp is now visible clutter if a
run is killed (a shell ``ls`` now shows it); readers that list a
directory without a suffix filter skip it through :func:`is_temp_name`.

Stdlib-only and import-free of the rest of the package on purpose:
``config.store`` is pinned stdlib-only (by the maintainers' test suite) and
``io.frame_times`` sits below ``runners``.
"""

from __future__ import annotations

import re
from pathlib import Path

#: The suffix of every ``save_*_atomic`` / ``stream_csv_atomic`` temp.
TEMP_SUFFIX = ".partial"


def temp_prefix(path: Path | str) -> str:
    """``mkstemp(prefix=…, suffix=TEMP_SUFFIX)`` argument for a temp beside ``path``.

    Args:
        path: The destination file; only its name is used (``<name>.``).
    """
    return f"{Path(path).name}."


def temp_path(path: Path | str) -> Path:
    """The fixed-name temp beside ``path``: ``<name>.partial``.

    Args:
        path: The destination file; the temp sits in the same directory.
    """
    p = Path(path)
    return p.with_name(f"{p.name}{TEMP_SUFFIX}")


def is_temp_name(name: str) -> bool:
    """Whether ``name`` is an atomic writer's temp (never an output).

    Args:
        name: A bare file name (not a path); case-sensitive suffix test.
    """
    return name.endswith(TEMP_SUFFIX)


#: The other temp shapes still written by name: ``tempfile.mkstemp(
#: suffix=".tmp")`` for a manifest or a config (``tmpXXXX.tmp``,
#: ``tmpXXXX.duckdb.tmp``), and the streamed movie ``<stem>.tmp.mp4``
#: (``_helpers/video.py``: ffmpeg/cv2 pick the container from the name, so it must
#: end in ``.mp4``).
LEGACY_TEMP_SUFFIXES = (".tmp", ".tmp.mp4")

#: ``mkstemp``'s default prefix. Every ``mkstemp(suffix=".tmp")`` writer in ``src/``
#: and ``scripts/`` leaves it at the default, so a ``.tmp`` file that does not start
#: with it (a user's ``notes.tmp``, an instrument's scratch file) is not ours.
MKSTEMP_PREFIX = "tmp"

#: A name carrying one of these as a dot-separated part may be someone's RAW
#: acquisition (``run.lif.a1b2.partial`` is what rclone leaves of an interrupted
#: copy). Never swept. ``tif`` is NOT here: our own TIFF temp is
#: ``frame.tif.<random>.partial``.
RAW_NAME_PARTS = frozenset({"lif", "nd2"})


def is_writer_temp_name(name: str) -> bool:
    """Whether ``name`` MAY be a half-written file, so never counts as an output.

    As broad as the readers need: ``.partial``, any ``.tmp``, ``.tmp.mp4``. A reader
    that errs here errs towards not counting a file, which is harmless; a deleter must
    use :func:`is_sweepable_temp_name`.

    Args:
        name: A bare file name, compared case-insensitively. A name that is only
            a suffix (``".partial"``) is not a temp.
    """
    low = name.lower()
    suffixes = (TEMP_SUFFIX, *LEGACY_TEMP_SUFFIXES)
    return low.endswith(suffixes) and low not in suffixes


def is_sweepable_temp_name(name: str) -> bool:
    """Whether ``name`` is a temp FriendChip's own writers produce and ``cleanup`` may
    delete: a strict subset of :func:`is_writer_temp_name` (pinned by a test).

    ``<name>[.<random>].partial``, ``tmp*.tmp`` (the ``mkstemp`` default prefix; a bare
    ``notes.tmp`` is someone else's) and ``<stem>.tmp.mp4`` (a killed encode). A name
    with a ``lif`` or ``nd2`` part is refused. No raw or output suffix needs its own
    test: a name has to END in a temp suffix, which none of ``.lif`` ``.nd2``
    ``.tif`` ``.tiff`` is.

    Args:
        name: A bare file name, compared case-insensitively.
    """
    if not is_writer_temp_name(name):
        return False
    low = name.lower()
    if RAW_NAME_PARTS.intersection(low.split(".")):
        return False
    if low.endswith(".tmp") and not low.endswith(".tmp.mp4"):
        return low.startswith(MKSTEMP_PREFIX)
    return True


#: The owner marker `_helpers.cleanup.friendchip_tempdir` puts in a scratch
#: directory's name, ``<kind>_fcpid<pid>_<random>``: one spelling, here, because the
#: staging-directory predicate below reads it too.
PID_MARKER = "_fcpid"

#: A staging DIRECTORY a runner writes into beside its output and swaps in on
#: success, made by ``friendchip_tempdir(kind, dir=..., suffix=TEMP_SUFFIX)``:
#: ``growth_significance`` stages each scope in
#: ``significance_fcpid<pid>_<random>.partial``. The random part is
#: ``tempfile``'s alphabet (lower-case letters, digits, ``_``).
_STAGING_DIR_RE = re.compile(
    rf"^[A-Za-z][A-Za-z0-9_]*?{PID_MARKER}([0-9]+)_[a-z0-9_]+{re.escape(TEMP_SUFFIX)}$"
)


def staging_dir_owner(name: str) -> int | None:
    """The creating PID of a run's staging directory, or None when ``name`` is not one.

    A name qualifies only if :func:`is_sweepable_temp_name` accepts it (so a ``lif``
    or ``nd2`` part is refused here too) AND it has the whole
    ``<kind>_fcpid<pid>_<random>.partial`` shape. The PID is in the name so that a
    sweep can ask whether the run that made the directory still exists.

    Args:
        name: A bare directory name (not a path), compared case-sensitively.
    """
    if not is_sweepable_temp_name(name):
        return None
    match = _STAGING_DIR_RE.fullmatch(name)
    return int(match.group(1)) if match else None
