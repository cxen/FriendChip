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
    """Whether this is a real data file, not a sidecar, a temp or a directory.

    Every search for images goes through here. macOS and SMB put ``._<name>`` files
    beside real ones. They have the same extension, cannot be read as images and sort
    first, so a stage could open one in place of the recording, or report it as corrupt. Every name that starts with a dot is rejected, since no search here
    wants a hidden file.

    An atomic writer's temp (``frame.tif.<random>.partial``, `tempnames.is_temp_name`)
    is rejected too. It has no leading dot, and a glob such as ``*.tif*``
    would otherwise find a file that is half written.

    Args:
        path: The candidate path. It must exist as a regular file.
    """
    return (
        path.is_file() and not path.name.startswith(".") and not is_temp_name(path.name)
    )


def iter_microscopy_files(image_dir: str | Path) -> Iterator[Path]:
    """Yield supported microscopy container files from a directory, sorted.

    The parameter is `image_dir`, not `source_dir`: under "Work locally" staging
    the raw acquisition stays at the origin while `source_directory` moves to a
    local working directory, and a parameter named `source_dir` is an invitation
    to pass the wrong one — which is exactly what four call sites did. Resolve
    the argument with `config.adapters.image_source_directory`.

    Args:
        image_dir: The directory with the raw recordings (``~`` expanded), top level
            only. Extensions must be all lower or all upper case: ``.Lif`` is not found.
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
