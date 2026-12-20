"""Microscopy metadata inspection for LIF and ND2 files.

Public API
----------
inspect_file(path, *, position=None, full_xml=False, engine="auto",
             nd2_search_window=100, nd2_retries=2, tail_bytes=4096) -> dict

    Return a JSON-serialisable metadata dict for a ``.lif`` or ``.nd2`` file.
    Never raises — errors are embedded in the returned dict under the ``"error"``
    key so callers can forward the result as JSON directly.

read_physical_pixel_sizes_per_channel(path) -> dict

    Return {"channels": {name: {"x_um", "y_um"}}, "error"} per channel.
    ND2: reads per-channel axesCalibration (respects per-channel binning).
    LIF and others: replicates the single series calibration across all channels.
    Never raises.

Ported from ``Python scripts/lif_metadata_inspect.py`` (CLI removed; pure
function interface only).
"""

from __future__ import annotations

import binascii
import contextlib
import datetime as dt
import importlib.metadata
import math
import numbers
import struct
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from friendchip.config.store import utc_now_iso
from friendchip.io.discovery import TIFF_SET_SUFFIX


def _package_versions() -> dict[str, str | None]:
    versions: dict[str, str | None] = {}
    for pkg in [
        "bioio",
        "bioio-base",
        "bioio-lif",
        "liffile",
        "bioio-nd2",
        "nd2",
        "numpy",
    ]:
        try:
            versions[pkg] = importlib.metadata.version(pkg)
        except Exception:  # noqa: BLE001 - diagnostic
            versions[pkg] = None
    return versions


def _safe(obj: object) -> object:
    """Convert an arbitrary object to something JSON-serialisable (best-effort)."""
    try:
        if isinstance(obj, (int, float, str, bool)) or obj is None:
            return obj
        if isinstance(obj, (list, tuple)):
            return [_safe(x) for x in obj]
        if isinstance(obj, dict):
            return {str(k): _safe(v) for k, v in obj.items()}
        s = repr(obj)
        return s if len(s) < 500 else s[:500] + "...<truncated>"
    except Exception:  # noqa: BLE001 - diagnostic
        return "<unserialisable>"


def _bytes_preview(data: bytes, *, max_bytes: int = 64) -> dict[str, object]:
    head = data[:max_bytes]
    try:
        ascii_preview: str | None = "".join(
            chr(b) if 32 <= b < 127 else "." for b in head
        )
    except Exception:  # noqa: BLE001 - diagnostic
        ascii_preview = None
    return {
        "len": len(data),
        "head_hex": binascii.hexlify(head).decode("ascii"),
        "head_ascii": ascii_preview,
    }


def _nd2_footer_diagnostics(
    nd2_path: Path, *, tail_bytes: int = 4096
) -> dict[str, object]:
    """Inspect the end-of-file chunkmap footer expected by the ``nd2`` library.

    The nd2 reader expects the last 40 bytes to contain:

    * 32-byte signature == ND2_CHUNKMAP_SIGNATURE
    * 8-byte little-endian location of the chunkmap

    If the signature is all zeros the file is usually truncated/corrupt.
    """
    out: dict[str, object] = {"tail_bytes_requested": int(tail_bytes)}
    try:
        size = nd2_path.stat().st_size
        out["size_bytes"] = size
        if size < 64:
            out["error"] = "File too small to be a valid ND2"
            return out
        with nd2_path.open("rb") as fh:
            fh.seek(0)
            out["file_header_first64"] = _bytes_preview(fh.read(64), max_bytes=64)

            read_tail = min(int(tail_bytes), size)
            fh.seek(-read_tail, 2)
            tail = fh.read(read_tail)
            out["file_tail"] = _bytes_preview(tail, max_bytes=64)

            fh.seek(-40, 2)
            footer = fh.read(40)
            out["chunkmap_footer_last40"] = _bytes_preview(footer, max_bytes=40)
            sig = footer[:32]
            loc_bytes = footer[32:40]
            out["chunkmap_footer_signature_hex"] = binascii.hexlify(sig).decode("ascii")
            out["chunkmap_footer_location_le"] = struct.unpack("<Q", loc_bytes)[0]
            out["chunkmap_footer_signature_all_zeros"] = sig == (b"\x00" * 32)
    except Exception as exc:  # noqa: BLE001 - diagnostic
        out["error"] = str(exc)

    try:
        import nd2._parse._chunk_decode as cd  # type: ignore[import-untyped]

        expected_sig = getattr(cd, "ND2_CHUNKMAP_SIGNATURE", None)
        expected_map_sig = getattr(cd, "ND2_FILEMAP_SIGNATURE", None)
        out["nd2_expected_chunkmap_signature"] = (
            expected_sig.decode("ascii", "replace")
            if isinstance(expected_sig, (bytes, bytearray))
            else _safe(expected_sig)
        )
        out["nd2_expected_filemap_signature"] = (
            expected_map_sig.decode("ascii", "replace")
            if isinstance(expected_map_sig, (bytes, bytearray))
            else _safe(expected_map_sig)
        )
    except Exception:  # noqa: BLE001 - diagnostic
        pass

    return out


#: Attributes `_collect_scene_deep` must not evaluate.
#:
#: The first four are reported separately above it. The rest are EAGER IMAGE
#: PAYLOADS: measured against the installed bioio 3.5.0, `BioImage.data` returns
#: `xarray_data.data`, and `xarray_data` reads the whole scene (reconstructing
#: mosaics where there are any). So `/api/inspect?position=N` — advertised as
#: deep metadata plus first-frame statistics — materialised every timepoint,
#: channel and z-plane before reaching its own bounded first-frame loop, which
#: on a large acquisition is a long blocking read inside the webapp process and
#: can exhaust its memory. Truncating the `repr` afterwards bounds the OUTPUT
#: and nothing about the allocation.
#:
#: A denylist rather than an allowlist because the loop exists to surface
#: attributes nobody anticipated; what has to be enumerated is the small set
#: that is expensive to TOUCH, not the open set that is cheap.
_SKIP_ATTRS = frozenset(
    {
        "dims",
        "channel_names",
        "scenes",
        "metadata",
        "data",
        "xarray_data",
        "dask_data",
        "xarray_dask_data",
    }
)


def _collect_scene_deep(
    img: Any, scene_index_0: int, full_xml: bool
) -> dict[str, object]:
    out: dict[str, object] = {"scene_index_1_based": scene_index_0 + 1}

    try:
        img.set_scene(scene_index_0)
    except Exception as exc:  # noqa: BLE001 - diagnostic
        out["error"] = f"Failed to set scene: {exc}"
        return out

    # Dimensions
    try:
        dims = img.dims
        out["dims"] = {k: getattr(dims, k, None) for k in ["T", "Z", "C", "Y", "X"]}
    except Exception as exc:  # noqa: BLE001 - diagnostic
        out["dims_error"] = str(exc)

    # Channel names
    try:
        out["channel_names"] = list(getattr(img, "channel_names", []))
    except Exception:  # noqa: BLE001 - diagnostic
        out["channel_names"] = []

    # Public metadata attributes
    public_attrs: dict[str, object] = {}
    for attr in dir(img):
        if attr.startswith("_") or attr in _SKIP_ATTRS:
            continue
        try:
            value = getattr(img, attr)
            if callable(value):
                continue
            public_attrs[attr] = _safe(value)
        except Exception:  # noqa: BLE001 - diagnostic
            continue
    out["public_attrs"] = public_attrs

    # Underlying reader metadata keys
    try:
        reader = getattr(img, "_reader", None)
        if reader is not None:
            raw_meta = getattr(reader, "metadata", None)
            if raw_meta is not None:
                out["reader_metadata_keys"] = (
                    list(raw_meta.keys()) if hasattr(raw_meta, "keys") else None
                )
    except Exception as exc:  # noqa: BLE001 - diagnostic
        out["reader_metadata_error"] = str(exc)

    # OME-XML
    try:
        ome_xml = getattr(img, "ome_xml", None)
        if ome_xml:
            if not full_xml and isinstance(ome_xml, str) and len(ome_xml) > 2000:
                out["ome_xml_preview"] = ome_xml[:2000] + "...<truncated>"
            else:
                out["ome_xml"] = ome_xml
    except Exception:  # noqa: BLE001 - diagnostic
        pass

    # Per-channel first-frame stats (T=0)
    channel_stats: list[dict[str, object]] = []
    try:
        dims = img.dims
        n_c = int(getattr(dims, "C", 0) or 0)
        t_avail = int(getattr(dims, "T", 1) or 1)
        t_index = 0 if t_avail > 0 else None
        for c in range(n_c):
            try:
                arr = (
                    img.get_image_data("YX", C=c)
                    if t_index is None
                    else img.get_image_data("YX", T=t_index, C=c)
                )
                channel_stats.append(
                    {
                        "channel": c,
                        "dtype": str(getattr(arr, "dtype", "?")),
                        "shape": list(getattr(arr, "shape", [])),
                        "min": float(arr.min()) if hasattr(arr, "min") else None,
                        "max": float(arr.max()) if hasattr(arr, "max") else None,
                        "mean": float(arr.mean()) if hasattr(arr, "mean") else None,
                    }
                )
            except Exception as exc:  # noqa: BLE001 - diagnostic
                channel_stats.append({"channel": c, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001 - diagnostic
        out["channel_stats_error"] = str(exc)
    if channel_stats:
        out["channel_first_frame_stats"] = channel_stats

    return out


def _nd2_open_attempts(
    nd2_path: Path, *, search_window: int, retries: int
) -> tuple[Any | None, list[dict[str, object]]]:
    """Try opening an ND2 with the ``nd2`` library, optionally widening search_window."""
    try:
        import nd2  # type: ignore[import-untyped]
    except Exception as exc:  # noqa: BLE001 - diagnostic
        return None, [
            {"search_window": search_window, "error": f"nd2 import failed: {exc}"}
        ]

    attempts: list[dict[str, object]] = []
    candidate_windows = [
        int(search_window),
        int(search_window) * 10,
        int(search_window) * 100,
    ][: max(1, int(retries) + 1)]

    last_exc: Exception | None = None
    for window in candidate_windows:
        try:
            f = nd2.ND2File(str(nd2_path), validate_frames=False, search_window=window)
            try:
                _ = getattr(f, "sizes")
            except Exception as exc:  # noqa: BLE001 - diagnostic
                with contextlib.suppress(Exception):
                    f.close()
                last_exc = exc
                attempts.append(
                    {"search_window": window, "ok": False, "error": str(exc)}
                )
                continue
            attempts.append({"search_window": window, "ok": True})
            return f, attempts
        except Exception as exc:  # noqa: BLE001 - diagnostic
            last_exc = exc
            attempts.append({"search_window": window, "ok": False, "error": str(exc)})

    _ = last_exc  # consumed in attempts log
    return None, attempts


def _collect_nd2_metadata(
    nd2_path: Path, *, search_window: int, retries: int
) -> dict[str, object]:
    out: dict[str, object] = {
        "engine": "nd2",
        "search_window": int(search_window),
        "retries": int(retries),
    }
    nd2file, attempts = _nd2_open_attempts(
        nd2_path, search_window=search_window, retries=retries
    )
    out["open_attempts"] = attempts
    if nd2file is None:
        out["error"] = "Failed to open via nd2"
        return out

    try:
        out["sizes"] = _safe(getattr(nd2file, "sizes", None))
        out["axes"] = _safe(getattr(nd2file, "axes", None))
        out["dtype"] = _safe(getattr(nd2file, "dtype", None))
        out["shape"] = _safe(getattr(nd2file, "shape", None))
        out["metadata"] = _safe(getattr(nd2file, "metadata", None))
        out["experiment"] = _safe(getattr(nd2file, "experiment", None))

        public_attrs: dict[str, object] = {}
        for attr in dir(nd2file):
            if attr.startswith("_") or attr in {
                "metadata",
                "experiment",
                "sizes",
                "axes",
                "dtype",
                "shape",
            }:
                continue
            try:
                value = getattr(nd2file, attr)
                if callable(value):
                    continue
                public_attrs[attr] = _safe(value)
            except Exception:  # noqa: BLE001 - diagnostic
                continue
        out["public_attrs"] = public_attrs
    except Exception as exc:  # noqa: BLE001 - diagnostic
        out["error"] = str(exc)
    finally:
        with contextlib.suppress(Exception):
            nd2file.close()

    return out


def inspect_file(
    path: str | Path,
    *,
    position: int | None = None,
    full_xml: bool = False,
    engine: str = "auto",
    nd2_search_window: int = 100,
    nd2_retries: int = 2,
    tail_bytes: int = 4096,
) -> dict[str, object]:
    """Inspect a ``.lif`` or ``.nd2`` microscopy file and return a metadata dict.

    Args:
        path: Absolute path to the microscopy file.
        position: 1-based scene/position index for a deep metadata dump. When
            ``None`` only the summary (all scenes) is returned.
        full_xml: Include the full OME-XML string rather than a 2 000-character
            preview.
        engine: ``"auto"`` reads ND2 files with the nd2 library and bioio, other files
            with bioio. ``"bioio"`` or ``"nd2"`` forces one; ``"nd2"`` cannot
            deep-inspect positions.
        nd2_search_window: Initial ``search_window`` for ``nd2.ND2File``.
        nd2_retries: How often to retry with a wider ``search_window`` (x10, then x100).
            At most 2 take effect; 0 still makes one attempt.
        tail_bytes: Bytes read from the end of file for ND2 footer diagnostics.

    Returns:
        JSON-serialisable metadata dict.  Never raises — errors are returned
        inside the dict under the ``"error"`` key.
    """
    img_path = Path(path).expanduser()
    if not img_path.exists():
        return {"error": f"File not found: {img_path}"}

    is_nd2 = img_path.suffix.lower() == ".nd2"

    out: dict[str, object] = {
        "file": str(img_path),
        "size_bytes": img_path.stat().st_size,
        "generated_at_utc": utc_now_iso(),
        "package_versions": _package_versions(),
    }

    # ND2-specific: footer diagnostics + nd2-library backend
    if is_nd2:
        out["file_diagnostics"] = _nd2_footer_diagnostics(
            img_path, tail_bytes=tail_bytes
        )
        if engine in {"nd2", "auto"}:
            out["nd2_backend"] = _collect_nd2_metadata(
                img_path,
                search_window=nd2_search_window,
                retries=nd2_retries,
            )
        if engine == "nd2":
            if position is not None:
                out["warning"] = "--position is only supported with engine=bioio"
            return out

    # bioio path (LIF, or ND2 with engine=auto/bioio)
    from friendchip.io.tiff_set import open_raw_image

    try:
        img = open_raw_image(img_path)
    except Exception as exc:  # noqa: BLE001 - diagnostic
        out["bioio_error"] = str(exc)
        return out

    try:
        scenes = img.scenes
        n_scenes = len(scenes) if isinstance(scenes, (list, tuple)) else int(scenes)
    except Exception:  # noqa: BLE001 - diagnostic
        n_scenes = 1
    out["n_positions"] = n_scenes

    try:
        img.set_scene(0)
        out["channel_names_raw"] = list(getattr(img, "channel_names", []))
    except Exception:  # noqa: BLE001 - diagnostic
        out["channel_names_raw"] = []

    scene_details: list[dict[str, object]] = []
    for i in range(n_scenes):
        try:
            img.set_scene(i)
            dims = img.dims
            scene_details.append(
                {
                    "position_index": i + 1,
                    "frames_T": getattr(dims, "T", 1),
                    "height_Y": getattr(dims, "Y", None),
                    "width_X": getattr(dims, "X", None),
                    "planes_Z": getattr(dims, "Z", None),
                    "channels_C": getattr(dims, "C", None),
                    "channel_names": list(getattr(img, "channel_names", [])),
                }
            )
        except Exception as exc:  # noqa: BLE001 - diagnostic
            scene_details.append({"position_index": i + 1, "error": str(exc)})
    out["scenes"] = scene_details

    if position is not None:
        if not (1 <= position <= n_scenes):
            out["deep_position_error"] = (
                f"Position {position} out of range 1–{n_scenes}"
            )
        else:
            out["deep_position_metadata"] = _collect_scene_deep(
                img, position - 1, full_xml
            )

    return out


def read_physical_pixel_sizes_per_channel(
    path: str | Path,
) -> dict[str, object]:
    """Return per-channel physical pixel sizes in µm/px.

    For ND2 files each channel's ``volume.axesCalibration`` is read directly,
    so channels acquired at different binning settings report different values.
    For LIF and other formats a single calibration from bioio is replicated
    across all channels (the LIF XML stores one calibration per series).

    Returns::

        {
            "channels": {channel_name: {"x_um": float, "y_um": float}, ...},
            "error": str | None,
        }

    Never raises.

    Args:
        path: The raw image file (``.nd2``, ``.lif`` or any format bioio reads;
            ``~`` is expanded). A missing file comes back as an ``error``.
    """
    img_path = Path(path).expanduser()
    if not img_path.exists():
        return {"channels": {}, "error": f"File not found: {img_path}"}

    suffix = img_path.suffix.lower()
    if suffix == ".nd2":
        return _read_pixel_sizes_nd2(img_path)
    return _read_pixel_sizes_bioio(img_path)


def detected_pixel_size_um(
    result: Mapping[str, object],
) -> tuple[float | None, str | None]:
    """ONE µm/px from :func:`read_physical_pixel_sizes_per_channel`'s reading.

    The config holds one calibration for every channel (schema 12).
    The first channel's x (else y) is it; a note names any channel that
    disagrees, so a binned channel is never dropped silently. ``(None, None)``
    when the file reports none.

    Args:
        result: The dict ``read_physical_pixel_sizes_per_channel`` returned; only
            its ``channels`` map is read, and a non-positive size is ignored.
    """
    channels = result.get("channels")
    sizes: dict[str, float] = {}
    if isinstance(channels, Mapping):
        for ch, sz in channels.items():
            if not isinstance(sz, Mapping):
                continue
            value = sz.get("x_um") or sz.get("y_um")
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and value > 0
            ):
                sizes[str(ch)] = float(value)
    if not sizes:
        return None, None
    first_channel, value = next(iter(sizes.items()))
    others = {ch: v for ch, v in sizes.items() if abs(v - value) > 1e-9}
    note = None
    if others:
        note = (
            f"channels disagree; using {first_channel}'s {value:g} µm/px, not "
            + ", ".join(f"{ch} {v:g}" for ch, v in others.items())
        )
    return value, note


#: The kinds `nd2` uses for `Volume.axesInterpretation`. It is NOT a set of axis
#: NAMES: `AxisInterpretation = Literal["distance", "time"]` (nd2 0.11.3,
#: `_sdk_types.py`). The reader here used to search those strings for "x"/"y",
#: which neither kind contains, so the per-channel override never fired once and
#: every channel silently took the FIRST channel's `voxel_size()` with
#: `error=None`. `axesCalibration` is the ordered XYZ triple; the
#: axis INDEX is the name, and the kind only says whether that number is a
#: length at all.
_ND2_DISTANCE_KIND = "distance"


def _nd2_axis_calibration(vol: object, index: int) -> float | None:
    """One axis's µm-per-pixel from an nd2 ``Volume``, or None if unusable.

    Reads the documented ordered XYZ tuples by INDEX (0 = X, 1 = Y), and takes
    the value only when the file says the axis is calibrated, its kind is a
    distance rather than a time, and the number is finite and positive.
    Anything else falls back to the caller's ``voxel_size()`` value, which is
    the pre-existing behaviour.
    """
    calib = getattr(vol, "axesCalibration", None)
    if not calib or index >= len(calib):
        return None
    interp = getattr(vol, "axesInterpretation", None)
    if (
        interp is not None
        and index < len(interp)
        and str(interp[index]).lower() != _ND2_DISTANCE_KIND
    ):
        return None
    flags = getattr(vol, "axesCalibrated", None)
    if flags is not None and index < len(flags) and not bool(flags[index]):
        return None
    try:
        value = float(calib[index])
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0.0:
        return None
    return round(value, 6)


def _read_pixel_sizes_nd2(path: Path) -> dict[str, object]:
    """Per-channel pixel sizes from an ND2 file via the nd2 library."""
    try:
        import nd2  # type: ignore[import-untyped]
    except ImportError:
        return _read_pixel_sizes_bioio(path)

    try:
        with nd2.ND2File(str(path)) as f:
            meta = f.metadata
            fallback_vs = f.voxel_size()
            fallback_x = round(float(fallback_vs.x), 6)
            fallback_y = round(float(fallback_vs.y), 6)

            if meta is None or not meta.channels:
                return {
                    "channels": {"unknown": {"x_um": fallback_x, "y_um": fallback_y}},
                    "error": None,
                }

            channels: dict[str, dict[str, float]] = {}
            for ch in meta.channels:
                name: str = (
                    ch.channel.name if ch.channel else None
                ) or f"ch{len(channels)}"
                x_um, y_um = fallback_x, fallback_y

                vol = getattr(ch, "volume", None)
                if vol is not None:
                    cal_x = _nd2_axis_calibration(vol, 0)
                    cal_y = _nd2_axis_calibration(vol, 1)
                    if cal_x is not None:
                        x_um = cal_x
                    if cal_y is not None:
                        y_um = cal_y

                channels[name] = {"x_um": x_um, "y_um": y_um}

            return {"channels": channels, "error": None}
    except Exception as exc:  # noqa: BLE001 - diagnostic
        return {"channels": {}, "error": str(exc)}


def _read_pixel_sizes_bioio(path: Path) -> dict[str, object]:
    """Per-channel pixel sizes from any bioio-supported file.

    LIF stores a single calibration per series — the same value is returned
    for every channel.
    """
    import contextlib
    import io

    try:
        from friendchip.io.tiff_set import open_raw_image

        with contextlib.redirect_stderr(io.StringIO()):
            img = open_raw_image(path)
            sizes = img.physical_pixel_sizes
            channel_names: list[str] = list(img.channel_names or [])

        x_um = round(float(sizes.X), 6) if sizes.X is not None else None
        y_um = round(float(sizes.Y), 6) if sizes.Y is not None else None

        if not channel_names:
            channel_names = ["unknown"]

        channels = {name: {"x_um": x_um, "y_um": y_um} for name in channel_names}
        return {"channels": channels, "error": None}
    except Exception as exc:  # noqa: BLE001 - diagnostic
        return {"channels": {}, "error": str(exc)}


# ── Frame timestamps ──────────────────────────────────────────────────────────
# `growth_analysis` times its windows from each frame's recorded acquisition time
# (`Tiff/_frame_times.json`); `growth_analysis.time_between_images_min` is only the
# nominal unit and the fallback, so a wrong one scales the rates of a table with an
# untimed frame alone. Two of the 39 campaign experiments (2026-08-30) were not at
# the nominal 5 min — 8.1 min after a LAS X pause, 5.95 min after fluorescence
# stopped — and nothing but a hand probe would have said so. This reads what the
# file itself recorded.


def lif_frame_times(image: Any) -> list[Any]:
    """One acquisition time per frame of a ``liffile`` image (``datetime64[ms]``,
    UTC), ``[]`` when it recorded none.

    ``LifImage.timestamps`` holds one entry per plane, T × C, so every C-th entry
    is a frame's. Each image carries its own list, which is what keeps
    ``001_Rich/Position002`` and ``002_Poor/Position002`` apart: keyed by the
    leaf name, the earlier group once took the later group's times.

    Args:
        image: One ``liffile`` image (a ``LifImage``); its ``timestamps`` and
            ``sizes`` (``T``, ``C``) are read.
    """
    stamps = image.timestamps
    if stamps is None or not len(stamps):
        return []
    sizes = image.sizes
    return list(stamps[:: max(1, int(sizes.get("C", 1)))][: int(sizes.get("T", 1))])


def _read_timestamps_tiff_set(path: Path) -> dict[str, Any]:
    """The times the TIFFs' own metadata recorded (OME-TIFF timelapses). A position
    without them is listed untimed, which is no fault: the constant interval is used."""
    from friendchip.io.tiff_set import read_tiff_set

    return {
        "positions": [
            {
                "index": int(p["number"]),
                "scene": p["token"],
                "n_frames": int(p["last_frame"]),
                "times": list(p.get("times") or []),
            }
            for p in read_tiff_set(path)["positions"]
        ],
        "error": None,
    }


def _read_timestamps_lif(path: Path) -> dict[str, Any]:
    import numpy as np
    from liffile import LifFile

    # The same image list, in the same order, that bioio-lif names its scenes
    # from (`LifImage.path`), so `index` and `scene` match the export's.
    with LifFile(path) as lif:
        positions = [
            {
                "index": index,
                "scene": image.path,
                "n_frames": int(image.sizes.get("T", 1)),
                "times": [
                    str(np.datetime_as_string(t, unit="ms"))
                    for t in lif_frame_times(image)
                ],
            }
            for index, image in enumerate(lif.images, 1)
        ]
    return {"positions": positions, "error": None}


def _read_timestamps_nd2(path: Path) -> dict[str, Any]:
    import nd2  # type: ignore[import-untyped]

    with nd2.ND2File(str(path)) as f:
        sizes = f.sizes
        n_t, n_p = int(sizes.get("T", 1)), int(sizes.get("P", 1))
        names: list[str | None] = [None] * n_p
        for loop in f.experiment:
            if getattr(loop, "type", None) == "XYPosLoop":
                points = getattr(loop.parameters, "points", None) or []
                for j, point in enumerate(points[:n_p]):
                    names[j] = getattr(point, "name", None)
        seconds: list[list[float | None]] = [[None] * n_t for _ in range(n_p)]
        # A SINGLE-position acquisition has no XYPosLoop, so `nd2` emits no
        # "P Index" key at all (`_util.loop_indices` builds only the acquisition
        # loop axes). Requiring one therefore dropped EVERY event of an ordinary
        # single-position timelapse: the reader returned n_frames > 1, times=[]
        # and error=None, and `config/template.py` fell back to the template
        # interval without a warning. Absent + one position means
        # position 0; absent in a genuinely multi-position file is a malformed
        # record and is still dropped.
        single_position = "P" not in sizes
        for event in f.events():
            if "T Index" not in event or "Time [s]" not in event:
                continue
            if "P Index" in event:
                p_idx = int(event["P Index"])
            elif single_position:
                p_idx = 0
            else:
                continue
            t_idx = int(event["T Index"])
            if 0 <= p_idx < n_p and 0 <= t_idx < n_t:
                seconds[p_idx][t_idx] = float(event["Time [s]"])
        try:
            first = getattr(f.frame_metadata(0), "channels", None) or []
            julian = getattr(
                getattr(first[0], "time", None), "absoluteJulianDayNumber", None
            )
        except (AttributeError, IndexError, TypeError):
            julian = None
    start = _nd2_start_date(julian)
    # Without a valid date the times are only relative to the acquisition's
    # start, laid on a placeholder day so every reader still parses them; the
    # result says so, and the frame-times record then claims no start date.
    # A bogus day (-0.9999) once overflowed the date and took every position's
    # times with it.
    base = start or dt.datetime(2000, 1, 1)
    positions = []
    for p in range(n_p):
        # `times` stays the compacted ISO list every consumer reads, but the
        # 1-based T index of each entry travels beside it: a sparse acquisition
        # used to compact away the frame identity, so a reported "frame after
        # the gap" counted entries rather than frames.
        timed = [(i, sec) for i, sec in enumerate(seconds[p]) if sec is not None]
        positions.append(
            {
                "index": p + 1,
                "scene": names[p] or f"P{p + 1}",
                "n_frames": n_t,
                "times": [
                    (base + dt.timedelta(seconds=sec)).isoformat(
                        timespec="milliseconds"
                    )
                    for _i, sec in timed
                ],
                "frame_numbers": [i + 1 for i, _sec in timed],
            }
        )
    result: dict[str, Any] = {"positions": positions, "error": None}
    if start is None:
        result["undated"] = (
            f"no valid absolute acquisition date (Julian day {julian!r})"
        )
    return result


def _nd2_start_date(julian: object) -> dt.datetime | None:
    """The acquisition start an ND2's Julian day names, or ``None`` when it names
    none: missing, not a finite positive number, or outside the dates Python
    can hold."""
    if isinstance(julian, bool) or not isinstance(julian, numbers.Real):
        return None
    day = float(julian)
    if not math.isfinite(day) or day <= 0:
        return None
    try:
        return dt.datetime(2000, 1, 1) + dt.timedelta(days=day - 2451544.5)
    except (OverflowError, ValueError):
        return None


def read_frame_timestamps(path: str | Path) -> dict[str, Any]:
    """Per-position acquisition times recorded in a `.lif` / `.nd2` file.

    Returns ``{"positions": [{"index", "scene", "n_frames", "times": [ISO, …]}],
    "error": str | None}``. Never raises; a file the readers cannot time comes
    back with empty ``times`` and the reason in ``error``. A file whose times
    are valid but whose absolute date is not (an ND2 with a bogus Julian day)
    adds ``"undated": <reason>``: its ``times`` count from the acquisition's
    start, laid on a placeholder day.

    Args:
        path: The raw ``.lif`` or ``.nd2`` file (``~`` is expanded); any other
            suffix comes back with an ``error``.
    """
    img_path = Path(path).expanduser()
    if not img_path.exists():
        return {"positions": [], "error": f"File not found: {img_path}"}
    try:
        if img_path.suffix.lower() == ".nd2":
            return _read_timestamps_nd2(img_path)
        if img_path.suffix.lower() == ".lif":
            return _read_timestamps_lif(img_path)
        if img_path.suffix.lower() == TIFF_SET_SUFFIX:
            return _read_timestamps_tiff_set(img_path)
        return {"positions": [], "error": f"No timestamp reader for {img_path.suffix}"}
    except Exception as exc:  # noqa: BLE001 - diagnostic
        return {"positions": [], "error": str(exc)}


def frame_interval_summary(
    timestamps: dict[str, Any], *, gap_factor: float = 2.0
) -> dict[str, Any]:
    """Reduce :func:`read_frame_timestamps` to one interval and the gaps in it.

    ``interval_min`` is the median over positions of each position's median
    frame-to-frame interval — robust to a single paused position and to the
    gaps themselves. A gap is an interval more than ``gap_factor`` × that
    position's median, reported as ``(position index, frame AFTER the gap,
    minutes)``. ``None`` when no position carries two timestamps.

    Args:
        timestamps: The dict ``read_frame_timestamps`` returned (its
            ``positions``, each with ISO ``times`` and optional
            ``frame_numbers``).
        gap_factor: How many times a position's median interval an interval must
            exceed to count as a gap (also passed to the interval-change check).
    """
    import datetime as dt
    import statistics

    medians: list[float] = []
    gaps: list[dict[str, Any]] = []
    for pos in timestamps.get("positions", []):
        times = [dt.datetime.fromisoformat(t) for t in pos.get("times", [])]
        deltas = [
            (b - a).total_seconds() / 60.0
            for a, b in zip(times, times[1:], strict=False)
        ]
        if not deltas:
            continue
        median = statistics.median(deltas)
        if median <= 0:
            continue
        medians.append(median)
        # The real frame number where the reader recorded one; the positional
        # count otherwise, which is what every dense file gives anyway.
        frame_nums = pos.get("frame_numbers") or list(range(1, len(times) + 1))
        for i, delta in enumerate(deltas):
            if delta > gap_factor * median:
                after = int(frame_nums[i + 1]) if i + 1 < len(frame_nums) else i + 2
                gaps.append(
                    {
                        "position": int(pos.get("index", 0)),
                        "frame_after_gap": after,
                        "minutes": round(delta, 1),
                    }
                )
    return {
        "interval_min": round(statistics.median(medians), 3) if medians else None,
        "n_positions_timed": len(medians),
        "gaps": gaps,
        "interval_change": _interval_step_change(timestamps, gap_factor=gap_factor),
    }


def _interval_step_change(
    timestamps: dict[str, Any], *, gap_factor: float, tolerance: float = 0.10
) -> dict[str, Any] | None:
    """A timelapse whose period CHANGED part-way (LAS X re-armed at a new interval).

    ``20250424``: 5.00 min for frames 1–230, 8.22 min from 231 (fluorescence
    was stopped and the loop restarted). Neither the median nor the mean is
    the interval of such a file, so a growth window straddling the step is
    mis-scaled wherever the nominal interval stands in for the recorded frame
    times. Compares the first and last quarter of the first timed
    position's intervals (gaps excluded) and names the frame the step lands on.
    """
    import datetime as dt
    import statistics

    for pos in timestamps.get("positions", []):
        times = [dt.datetime.fromisoformat(t) for t in pos.get("times", [])]
        deltas = [
            (b - a).total_seconds() / 60.0
            for a, b in zip(times, times[1:], strict=False)
        ]
        if len(deltas) < 8:
            continue
        median = statistics.median(deltas)
        if median <= 0:
            continue
        clean = [d for d in deltas if d <= gap_factor * median]
        quarter = max(2, len(clean) // 4)
        before, after = (
            statistics.median(clean[:quarter]),
            statistics.median(clean[-quarter:]),
        )
        if before <= 0 or abs(after - before) / before <= tolerance:
            return None
        midpoint = (before + after) / 2.0
        rising = after > before
        # The real frame number where the reader recorded one, as
        # `frame_interval_summary` does: `i + 2` counts entries,
        # which is a frame only on a dense file.
        frame_nums = pos.get("frame_numbers") or list(range(1, len(times) + 1))
        for i, delta in enumerate(deltas):
            # A pause is not the step: the same filter `clean` used, or a rising
            # step is named at the first gap before it.
            if delta > gap_factor * median:
                continue
            if (delta > midpoint) if rising else (delta < midpoint):
                return {
                    "before_min": round(before, 2),
                    "after_min": round(after, 2),
                    "frame": int(frame_nums[i + 1])
                    if i + 1 < len(frame_nums)
                    else i + 2,
                    "position": int(pos.get("index", 0)),
                }
        return None
    return None
