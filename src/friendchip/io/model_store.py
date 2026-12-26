"""Segmentation models that are downloaded from Zenodo, always in their latest version.

Omnipose downloads its own networks the first time each is used. A model that someone
else published is fetched here in the same way, into the same folder, and by its
record's latest version: a newer one replaces the file at the next segmentation run.

Imports only the standard library: the webapp and the stages both read the names.
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from friendchip.io.tempnames import temp_path

#: Seconds to wait for Zenodo to answer, and to send a file.
ZENODO_TIMEOUT_S = 30
_ZENODO = "https://zenodo.org/api/records"
_AGENT = {"User-Agent": "friendchip"}


@dataclass(frozen=True)
class ZenodoModel:
    """A model on Zenodo: any version's record, what it is, and its terms."""

    record: int
    what: str
    licence: str
    cite: str


#: The models offered by name, beside Omnipose's own. The brightfield model is a
#: one-channel network without a boundary output (Lo et al. 2024).
ZENODO_MODELS: dict[str, ZenodoModel] = {
    "bact_bf_omni": ZenodoModel(
        record=14225612,
        what="brightfield bacteria",
        licence="CC BY-NC 4.0",
        cite="Lo et al. 2024, doi:10.1101/2024.11.25.625259; doi:10.5281/zenodo.14225611",
    )
}


class ModelUnavailable(RuntimeError):
    """Why a model is not on this computer, in words for the log and the page."""


def models_dir() -> Path:
    """The folder Omnipose keeps its networks in, where these are kept too."""
    return Path(
        os.environ.get("CELLPOSE_LOCAL_MODELS_PATH")
        or Path.home() / ".cellpose" / "models"
    )


def cached_model(name: str) -> Path | None:
    """The file of ``name`` on this computer, or None when it was never fetched.

    Args:
        name: One of ``ZENODO_MODELS``.
    """
    path = models_dir() / f"{name}_zenodo"
    return path if path.is_file() else None


def _md5(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "md5").hexdigest()


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers=_AGENT)
    with urllib.request.urlopen(request, timeout=ZENODO_TIMEOUT_S) as answer:
        return answer.read()


def fetch_latest(name: str) -> tuple[Path, str]:
    """The file of ``name`` in its record's latest version, and what was done.

    Asks Zenodo for the latest version and downloads it when the file here is another
    one or none. Without an answer the file here is used as it is. Raises
    `ModelUnavailable` when there is neither an answer nor a file.

    Args:
        name: One of ``ZENODO_MODELS``.

    Returns:
        The file's path, and a sentence: which version it is, and whether it was
        downloaded, already here, or could not be checked.
    """
    model = ZENODO_MODELS[name]
    here = cached_model(name)
    try:
        latest = json.loads(_get(f"{_ZENODO}/{model.record}/versions/latest"))
        (entry,) = latest["files"]
        version = f"version {latest['metadata'].get('version') or latest['id']}"
        checksum = entry["checksum"].removeprefix("md5:")
        if here is not None and _md5(here) == checksum:
            return (
                here,
                f"{name} is the latest ({version}, Zenodo record {latest['id']}).",
            )
        path = models_dir() / f"{name}_zenodo"
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = temp_path(path)
        try:
            partial.write_bytes(_get(entry["links"]["self"]))
            if _md5(partial) != checksum:
                raise ValueError("the downloaded file is not the one Zenodo lists")
            os.replace(partial, path)
        finally:
            partial.unlink(missing_ok=True)
        did = "replaced by a newer version" if here is not None else "downloaded"
        return path, (
            f"{name} was {did} ({version}, Zenodo record {latest['id']}; "
            f"{model.licence}; {model.cite})."
        )
    except (OSError, ValueError, KeyError, urllib.error.URLError) as exc:
        if here is not None:
            return here, (
                f"{name}: Zenodo could not be asked for a newer version ({exc}); "
                "the file on this computer is used."
            )
        raise ModelUnavailable(
            f"The model {name} is not on this computer and could not be downloaded "
            f"({exc}). With internet access it is fetched by itself; without, put the "
            f"file of https://zenodo.org/records/{model.record} at "
            f"{models_dir() / f'{name}_zenodo'}."
        ) from exc
