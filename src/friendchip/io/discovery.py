from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from friendchip.io.tempnames import is_temp_name

#: What `friendchip import-tiffs` writes: a JSON list of which TIFF is which position,
#: channel and frame, read as a raw recording (`io.tiff_set.open_raw_image`).
TIFF_SET_SUFFIX = ".tiffset"
MICROSCOPY_EXTENSIONS = (".lif", ".nd2", TIFF_SET_SUFFIX)


def no_raw_files_message(image_dir: object) -> str:
    """What every reader of the raw files says when there is none.

    Args:
        image_dir: The folder that was searched.
    """
    return (
        f"No .lif or .nd2 files found in {image_dir}. If TIFFs are all you have, bring "
        "them in with friendchip import-tiffs"
    )


def is_real_data_file(path: Path) -> bool:
    """Is this a real data file rather than a sidecar or a directory?

    The one door for image/TIFF discovery. macOS and SMB drop AppleDouble
    ``._<name>`` resource forks beside real files; they carry the same extension,
    are not readable images, and **sort first**. Every consequence is silent or
    misattributed: `bio2tiff --test` took the first entry and so never touched
    the real acquisition; a full export opened the fork, failed, processed the
    real file and still returned rc=1; verification collected ``._*.tif`` and
    reported them corrupt; the webapp's crop preview picked one and showed
    nothing; and the progress and completion counters counted them as work.

    It exists as a shared predicate because this was fixed TWICE before at one
    call site each — `_helpers/scope._list_tiff_files` and
    the maintainers' output-tree audit — and both times the other sites kept the bug.
    Dot-files generally, not `._` specifically: no discovery path here has any
    business with a hidden file.

    Also rejects an atomic writer's temp (``frame.tif.<random>.partial``,
    `tempnames.is_temp_name`). Temps are no longer dot-first, so the
    dot test alone would let a half-written file through any trailing-star glob
    such as ``*.tif*`` (a frame count, a preview pick).

    Args:
        path: The candidate path. It must exist as a regular file, its name must
            not start with a dot and must not be an atomic writer's temp.
    """
    return (
        path.is_file()
        and not path.name.startswith(".")
        and not is_temp_name(path.name)
    )


def iter_microscopy_files(image_dir: str | Path) -> Iterator[Path]:
    """Yield supported microscopy container files from a directory, sorted.

    The parameter is `image_dir`, not `source_dir`: under "Work locally" staging
    the raw acquisition stays at the origin while `source_directory` moves to a
    local working directory, and a parameter named `source_dir` is an invitation
    to pass the wrong one — which is exactly what four call sites did. Resolve
    the argument with `config.adapters.image_source_directory`.

    Args:
        image_dir: The directory holding the raw acquisition (``~`` expanded). Only
            its top level is searched, for ``.lif`` / ``.nd2`` / ``.tiffset`` all lower or all
            upper case (``.LIF``; a mixed ``.Lif`` is not found);
            sidecars and temps are skipped (`is_real_data_file`).
    """

    root = Path(image_dir).expanduser()
    matches: set[Path] = set()
    for ext in MICROSCOPY_EXTENSIONS:
        matches.update(root.glob(f"*{ext}"))
        matches.update(root.glob(f"*{ext.upper()}"))
    yield from sorted(p for p in matches if is_real_data_file(p))


def list_microscopy_input_files(image_dir: str | Path) -> list[dict[str, Any]]:
    """As `iter_microscopy_files`, with sizes — same `image_dir` contract.

    Args:
        image_dir: The raw-acquisition directory, as for `iter_microscopy_files`.
            Each entry is ``{"name", "path", "sizeBytes"}``; ``sizeBytes`` is
            ``None`` when the file cannot be stat-ed.
    """
    files: list[dict[str, Any]] = []
    for path in iter_microscopy_files(image_dir):
        try:
            size_bytes = path.stat().st_size
        except OSError:
            size_bytes = None
        files.append(
            {
                "name": path.name,
                "path": str(path),
                "sizeBytes": size_bytes,
            }
        )
    return files
