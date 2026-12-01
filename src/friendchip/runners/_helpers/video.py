"""One door for writing MP4s: NVENC on the GPU, with a graceful CPU fallback.

Fallback chain, best first: ``h264_nvenc`` (GPU) -> ``libx264`` (CPU, ffmpeg) ->
``mp4v`` (CPU, cv2). Every step degrades rather than fails, so a box with no card,
driver, free encoder session or ffmpeg still gets a movie; ``mp4v`` is a floor, not
a choice. cv2's CUDA VideoWriter is not used: conda-forge opencv ships no CUDA
backend, so cv2 only ever encodes on CPU.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from .scope import config_choice

logger = logging.getLogger("friendchip.video")

# Conservative concurrent-NVENC-session ceiling. Older consumer GeForce drivers
# limited simultaneous encode sessions to 3 (lifted on recent drivers, but not
# probeable portably), and each ffmpeg subprocess opens one session — so a caller's
# position pool is capped with this as the "cap" half of probe→size→cap.
MAX_NVENC_SESSIONS = 3

# NVENC H.264 encoder token (Ampere+ also has hevc_nvenc/av1_nvenc; H.264 is the
# broadest-compatibility default for the MP4 outputs downstream tools expect).
NVENC_CODEC = "h264_nvenc"

# The CPU encoder used when NVENC is unavailable. Vastly better than mp4v on both
# size and playback compatibility, and available in any normal ffmpeg build.
CPU_CODEC = "libx264"

# NVENC rejects frames below a minimum dimension (~145 px/side; measured: 144²
# fails, 160² encodes on an Ampere/driver-595 RTX 3060). The failure is asynchronous
# (ffmpeg dies after receiving frames), so it cannot be caught at open and fallen
# back from — guard on size up front instead and route small frames to the CPU.
NVENC_MIN_DIM = 160


def _staging_path(output_path: Path) -> Path:
    """Where a streamed movie is written before it is published: ``<stem>.tmp.mp4``.

    Same directory (so ``os.replace`` is atomic) and the same suffix (ffmpeg and cv2
    both pick the container from it).
    """
    output_path = Path(output_path)
    return output_path.with_name(f"{output_path.stem}.tmp{output_path.suffix}")  # temp-suffix-exempt: ffmpeg/cv2 take the container from the name; *.mp4 readers skip .tmp.mp4


def _publish(staged: Path, output_path: Path) -> None:
    """Move a finished movie onto its final name, or raise if nothing was written.

    The one place an MP4 reaches its final name. A missing or empty
    staged file is an encode that produced nothing; raising here (rather than leaving
    whatever an earlier run wrote at ``output_path``) is what lets a caller treat
    "release() returned" as "THIS attempt wrote the movie" (the trap where a failed
    single-track encode reported success over an earlier movie).
    """
    try:
        size = staged.stat().st_size
    except OSError:
        size = 0
    if size == 0:
        staged.unlink(missing_ok=True)
        raise RuntimeError(f"encoder wrote nothing for {output_path.name}")
    os.replace(staged, output_path)


def ffmpeg_bin() -> str:
    """Absolute path to the ffmpeg binary (falls back to bare name for PATH lookup)."""
    return shutil.which("ffmpeg") or "ffmpeg"


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


@lru_cache(maxsize=1)
def nvenc_available() -> bool:
    """True iff the ffmpeg binary can actually encode with NVENC on this machine.

    Cached per process (each worker process probes once). "Listed in
    -encoders" is not enough — a missing driver / exhausted sessions / unsupported
    card all fail only at encode time — so run a tiny real encode and check the
    return code. Any failure ⇒ CPU fallback (never a hard error).
    """
    ffmpeg = ffmpeg_bin()
    try:
        # stdin=DEVNULL is LOAD-BEARING: `capture_output` leaves stdin on the
        # controlling terminal, ffmpeg reads it for interactive keys, and a read
        # from a BACKGROUND process group gets SIGTTIN — stopping ffmpeg AND the
        # worker that spawned it, so `timeout=` cannot fire. `open_video_writer` uses stdin=PIPE.
        listed = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=20, check=False,
            stdin=subprocess.DEVNULL,
        )
        if NVENC_CODEC not in listed.stdout:
            return False
        # 256x256: NVENC rejects frames below its minimum dimension, so a tiny probe
        # frame would give a false negative.
        probe = subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "testsrc=size=256x256:rate=5:duration=1",
             "-c:v", NVENC_CODEC, "-f", "null", "-"],
            capture_output=True, text=True, timeout=30, check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def resolve_gpu_encode(mode: str) -> bool:
    """Resolve a ``gpu_encode`` config value to an effective GPU/CPU decision.

    ``auto`` → GPU when NVENC is usable, else CPU. ``gpu`` → GPU if usable, else warn
    and fall back to CPU (degrade, never hard-fail). ``cpu`` → force software.

    Args:
        mode: ``movies.gpu_encode``: ``"auto"``, ``"gpu"`` or ``"cpu"``
            (case-insensitive); blank is ``"auto"``, and any other value acts
            as ``"auto"``. Read it with `_gpu_encode_setting`, which reports an
            unrecognised value before it reaches here.
    """
    mode = (mode or "auto").lower()
    if mode == "cpu":
        return False
    if nvenc_available():
        return True
    if mode == "gpu":
        logger.warning(
            "gpu_encode=gpu requested but NVENC is unavailable; falling back to CPU."
        )
    return False


def quality_to_cq(quality: int) -> int:
    """Map the 0–100 quality knob to a constant-quality value (lower = better).

    Args:
        quality: The movie quality knob, clamped to 0-100; 100 maps to 18 and 0
            to 51.
    """
    q = max(0, min(100, int(quality)))
    # 100 → 18 (visually near-lossless), 0 → 51 (ffmpeg's max).
    return int(round(51 - (q / 100.0) * (51 - 18)))


class FfmpegVideoWriter:
    """cv2.VideoWriter-compatible writer that pipes BGR frames to ffmpeg.

    Exposes the same ``write(frame_bgr)`` / ``release()`` / ``abort()`` surface as the
    cv2 writer so callers are encoder-agnostic. yuv420p needs even dimensions, so odd
    width/height are padded up by one black pixel.

    ATOMIC: ffmpeg writes ``<stem>.tmp.mp4``; ``release()`` publishes it onto
    ``output_path`` and ``abort()`` discards it, so a killed or failed render never
    leaves a truncated movie at the final name.
    """

    def __init__(
        self,
        output_path: Path,
        fps: int,
        width: int,
        height: int,
        quality: int,
        *,
        codec: str = NVENC_CODEC,
    ) -> None:
        self._final = Path(output_path)
        self._staged = _staging_path(self._final)
        self.codec = codec
        self._out_w = width + (width & 1)
        self._out_h = height + (height & 1)
        self._stderr = tempfile.TemporaryFile()  # noqa: SIM115 - closed in release()
        cq = str(quality_to_cq(quality))
        if codec == NVENC_CODEC:
            enc = ["-c:v", codec, "-preset", "p4", "-rc", "vbr", "-cq", cq]
        else:
            enc = ["-c:v", codec, "-preset", "slow", "-crf", cq, "-profile:v", "high"]
        cmd = [
            ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{self._out_w}x{self._out_h}", "-r", str(int(fps)),
            "-i", "pipe:0", "-an", *enc,
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(self._staged),
        ]
        self._proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._stderr,
        )

    def write(self, frame_bgr: np.ndarray) -> None:
        h, w = frame_bgr.shape[:2]
        if h != self._out_h or w != self._out_w:
            frame_bgr = np.pad(
                frame_bgr,
                ((0, self._out_h - h), (0, self._out_w - w), (0, 0)),
                mode="constant",
            )
        if not frame_bgr.flags["C_CONTIGUOUS"] or frame_bgr.dtype != np.uint8:
            frame_bgr = np.ascontiguousarray(frame_bgr, dtype=np.uint8)
        assert self._proc.stdin is not None
        self._proc.stdin.write(frame_bgr.tobytes())

    def release(self) -> None:
        """Finish the encode and PUBLISH the movie; raises if either failed."""
        if self._proc.stdin is not None:
            with contextlib.suppress(OSError):
                self._proc.stdin.close()
        rc = self._proc.wait()
        if rc != 0:
            self._stderr.seek(0)
            tail = self._stderr.read().decode("utf-8", "replace")[-500:]
            self._stderr.close()
            self._staged.unlink(missing_ok=True)
            raise RuntimeError(f"ffmpeg encode failed (rc={rc}): {tail}")
        self._stderr.close()
        _publish(self._staged, self._final)

    def abort(self) -> None:
        """Stop the encode and discard what it wrote; the final name is untouched."""
        if self._proc.stdin is not None:
            with contextlib.suppress(OSError):
                self._proc.stdin.close()
        with contextlib.suppress(OSError):
            self._proc.kill()
        self._proc.wait()
        self._stderr.close()
        self._staged.unlink(missing_ok=True)


class _Cv2VideoWriter:
    """The cv2 ``mp4v`` floor behind the same atomic surface as ``FfmpegVideoWriter``."""

    def __init__(self, output_path: Path, fps: int, width: int, height: int, quality: int):
        import cv2  # lazy

        self._final = Path(output_path)
        self._staged = _staging_path(self._final)
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")  # ty: ignore[missing-attribute]
        self._writer = cv2.VideoWriter(
            str(self._staged), fourcc, float(fps), (width, height), True
        )
        if not self._writer.isOpened():
            raise RuntimeError(f"Failed to open video writer for {output_path}")
        self._writer.set(cv2.VIDEOWRITER_PROP_QUALITY, float(quality))

    def isOpened(self) -> bool:
        return bool(self._writer.isOpened())

    def write(self, frame_bgr: np.ndarray) -> None:
        self._writer.write(frame_bgr)

    def release(self) -> None:
        self._writer.release()
        _publish(self._staged, self._final)

    def abort(self) -> None:
        self._writer.release()
        self._staged.unlink(missing_ok=True)


def open_video_writer(
    output_path: Path, fps: int, width: int, height: int, quality: int,
    *, gpu_encode: str = "auto",
) -> Any:
    """Open a writer: NVENC → libx264 → cv2 mp4v, first one that opens.

    All three share the ``write``/``release``/``abort`` surface, so callers never
    branch on which one they got. Every one is atomic: ``release()`` publishes the
    finished movie at ``output_path`` (and raises if there is none), ``abort()``
    discards it — call ``abort()`` on a render that failed, never ``release()``.

    Args:
        output_path: Where the finished ``.mp4`` is published on ``release()``.
        fps: Frames per second of the movie.
        width: Frame width in pixels.
        height: Frame height in pixels; a frame under 160 px on either side
            never uses NVENC.
        quality: The 0-100 quality knob (`quality_to_cq`).
        gpu_encode: ``"auto"``, ``"gpu"`` or ``"cpu"``, as for
            `resolve_gpu_encode`.
    """
    if resolve_gpu_encode(gpu_encode):
        if min(width, height) < NVENC_MIN_DIM:
            logger.debug(
                "frame %dx%d below NVENC minimum (%d); using CPU encoder.",
                width, height, NVENC_MIN_DIM,
            )
        else:
            try:
                return FfmpegVideoWriter(
                    output_path, fps, width, height, quality, codec=NVENC_CODEC
                )
            except (OSError, subprocess.SubprocessError) as exc:
                logger.warning("NVENC writer open failed (%s); using CPU encoder.", exc)

    if ffmpeg_available():
        try:
            return FfmpegVideoWriter(
                output_path, fps, width, height, quality, codec=CPU_CODEC
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("%s writer open failed (%s); using cv2.", CPU_CODEC, exc)

    return _Cv2VideoWriter(output_path, fps, width, height, quality)


def encode_pngs_to_mp4(
    png_paths: list[Path],
    output_path: Path,
    *,
    fps: int = 5,
    quality: int = 100,
    gpu_encode: str = "auto",
) -> bool:
    """Encode an ordered list of PNGs to an MP4 through :func:`open_video_writer`.

    The PNG-sequence counterpart to the streaming writer, for the runners that render
    frames to disk first. The writer is atomic, so a killed encode cannot leave a
    half-written movie that later looks complete.

    A failure after an NVENC writer was chosen (``write`` or ``release`` raised: an
    NVENC session lost mid-encode) is retried ONCE on the CPU encoder, here in the
    one door, so no caller needs its own fallback. A CPU encode that
    fails is not retried and returns False.

    Args:
        png_paths: The frames in movie order. The first sets the movie's size
            (an unreadable first frame, or an empty list, gives False); a later
            frame of another size is resized, and an unreadable later frame
            fails the encode (False, nothing published, no CPU retry): a movie
            that lost a frame is not written.
        output_path: The ``.mp4`` to publish; its directory is created.
        fps: Frames per second.
        quality: The 0-100 quality knob (`quality_to_cq`).
        gpu_encode: ``"auto"``, ``"gpu"`` or ``"cpu"``, as for
            `resolve_gpu_encode`.
    """
    ok, used_nvenc = _encode_pngs_once(
        png_paths, output_path, fps=fps, quality=quality, gpu_encode=gpu_encode
    )
    if ok or not used_nvenc:
        return ok
    logger.warning(
        "encode_pngs_to_mp4: NVENC encode failed for %s; retrying once on the CPU "
        "encoder", output_path,
    )
    return _encode_pngs_once(
        png_paths, output_path, fps=fps, quality=quality, gpu_encode="cpu"
    )[0]


def _encode_pngs_once(
    png_paths: list[Path],
    output_path: Path,
    *,
    fps: int,
    quality: int,
    gpu_encode: str,
) -> tuple[bool, bool]:
    """One encode attempt: ``(published, an NVENC writer was in play)``."""
    if not png_paths:
        return False, False
    import cv2  # lazy

    first = cv2.imread(str(png_paths[0]))
    if first is None:
        logger.warning("encode_pngs_to_mp4: could not read first frame %s", png_paths[0])
        return False, False
    h, w = first.shape[:2]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        writer = open_video_writer(output_path, fps, w, h, quality, gpu_encode=gpu_encode)
    except (RuntimeError, OSError) as exc:
        logger.warning("encode_pngs_to_mp4: no writer for %s (%s)", output_path, exc)
        return False, False
    used_nvenc = getattr(writer, "codec", None) == NVENC_CODEC
    try:
        for p in png_paths:
            frame = cv2.imread(str(p))
            if frame is None:
                # A movie that lost a frame is not written: skipping it
                # published a shorter movie with no word said. Not the encoder's
                # fault, so (False, False): a CPU retry would read the same file.
                logger.warning(
                    "encode_pngs_to_mp4: could not read frame %s; %s not written",
                    p, output_path.name,
                )
                writer.abort()
                return False, False
            if frame.shape[:2] != (h, w):
                frame = cv2.resize(frame, (w, h))
            writer.write(frame)
    except (RuntimeError, OSError) as exc:
        logger.warning("encode_pngs_to_mp4 failed for %s: %s", output_path, exc)
        writer.abort()
        return False, used_nvenc
    try:
        writer.release()  # publishes, or raises: an encode that wrote nothing included
    except (RuntimeError, OSError) as exc:
        logger.warning("encode_pngs_to_mp4 failed for %s: %s", output_path, exc)
        return False, used_nvenc
    return True, used_nvenc


def _gpu_encode_setting(config: Mapping[str, Any] | None) -> str:
    """``movies.gpu_encode`` for this config, defaulting to ``auto``.

    One reader, shared by every runner that encodes a movie, rather than several
    spellings of the same lookup — which is how `optical_flow` came to read it and
    its siblings did not. Resolved through `config_choice`, so a hand-edited typo
    warns once and encodes as ``auto``.

    Args:
        config: The experiment config, or `None` (``auto``).
    """
    return config_choice(config, "movies.gpu_encode")


def _encode_frames_to_mp4(
    temp_dir: str, out_file: str, label: str = "", *, gpu_encode: str = "auto"
) -> bool:
    """Encode PNG frames in temp_dir to an MP4 via the shared encoder.

    **Returns whether THIS attempt wrote the file**, which is not the same
    question as whether a file is there afterwards. `encode_pngs_to_mp4` writes
    atomically and so deliberately leaves a good previous movie in place when it
    fails — correct for the artifact, and a trap for the caller that then asks
    `out.is_file()`, because a failed re-encode of a movie that already existed
    answers yes. The wrapper used to return `None` on BOTH paths, so no caller
    could tell the two apart: `single_track_movie` reported "Wrote single-track
    movie" at rc=0 over last week's file, and
    `growth_radius_movies` recorded the new fingerprint against the old movie —
    the half of a stale-movie defect that an existence check structurally cannot
    detect. Callers gate their success message and their resume record
    on this, never on existence alone.

    Was a pair of hand-built ffmpeg command lines (NVENC, then libx264) — the same
    job `movies` and `optical_flow` each solved differently. `_helpers/video.py` is
    now the one door: NVENC -> libx264 -> mp4v, each step degrading rather than
    failing. Frames are ordered by their numeric suffix here rather than handed to
    ffmpeg's image2 demuxer, which defaults to start_number 0 and stops at the first
    gap — a movie covering a mid-stack frame range used to come out empty.

    **``gpu_encode`` must be threaded through, not defaulted.** Reaching the one
    door is not the same as using it: this function called it without the
    argument, so `movies.gpu_encode` reached nothing and three runners encoded on
    CPU whatever the config said — this one, plus `growth_radius_movies` and
    `single_track_movie`, which both import it. The parameter default stays
    ``auto`` so the helper's own degradation ladder still applies, which is
    exactly why the omission was invisible: the movies came out, just slowly.
    """
    frames = sorted(
        (p for p in Path(temp_dir).glob("frame_*.png")
         if p.stem.split("_")[-1].isdigit()),
        key=lambda p: int(p.stem.split("_")[-1]),
    )
    if not frames:
        logger.error("No frames to encode for %s", out_file)
        return False
    tag = f"{label} -> {out_file}" if label else str(out_file)
    if encode_pngs_to_mp4(
        frames, Path(out_file), fps=5, quality=100, gpu_encode=gpu_encode
    ):
        logger.info("Saved movie to %s", out_file)
        return True
    logger.error("Encoding failed for %s", tag)
    return False


# ---------------------------------------------------------------------------
# For the notification sender: a still per movie, a shrunk copy
# ---------------------------------------------------------------------------

#: Threads one shrink may use. The sender runs beside pipeline stages on a shared
#: box, so the re-encode is held to a corner of it (and the sender is niced).
SHRINK_THREADS = 2


def still_frame(movie: Path, out_jpg: Path, *, max_side: int = 1280) -> bool:
    """Write the middle frame of *movie* as a JPEG; True when one was written.

    The album placeholder the notification sender posts before the movie itself
    is uploaded. The middle frame, because a movie's first frame is often the
    emptiest one. Shrunk to *max_side* so it stays far under Telegram's 10 MB
    photo limit. Written atomically (encoded in memory, then renamed).

    Args:
        movie: The MP4 to read.
        out_jpg: Where the JPEG goes; its directory is created.
        max_side: The longest side of the still, in pixels.
    """
    import cv2  # lazy

    cap = cv2.VideoCapture(str(movie))
    try:
        if not cap.isOpened():
            return False
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if n > 1:
            cap.set(cv2.CAP_PROP_POS_FRAMES, n // 2)
        ok, frame = cap.read()
        if not ok or frame is None:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
        if not ok or frame is None:
            return False
    finally:
        cap.release()
    h, w = frame.shape[:2]
    scale = min(1.0, max_side / max(h, w, 1))
    if scale < 1.0:
        frame = cv2.resize(frame, (max(1, int(w * scale)), max(1, int(h * scale))))
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        return False
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    staged = _staging_path(out_jpg)
    staged.write_bytes(buf.tobytes())
    os.replace(staged, out_jpg)
    return True


def video_geometry(movie: Path) -> tuple[float, int, int] | None:
    """The duration in seconds, width and height of *movie*; None if unreadable.

    What an MTProto upload must declare itself: without ``hachoir`` Telethon
    labels an MP4 as a 1x1 video of 0 s, which a phone shows as a broken tile.

    Args:
        movie: The MP4 to read.
    """
    import cv2  # lazy

    cap = cv2.VideoCapture(str(movie))
    try:
        if not cap.isOpened():
            return None
        n = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    finally:
        cap.release()
    if w <= 0 or h <= 0:
        return None
    return (n / fps if n > 0 and fps > 0 else 0.0), w, h


def _duration_s(movie: Path) -> float:
    import cv2  # lazy

    cap = cv2.VideoCapture(str(movie))
    try:
        n = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
    finally:
        cap.release()
    return n / fps if n > 0 and fps > 0 else 0.0


def shrink_mp4(src: Path, dst: Path, *, max_bytes: int) -> bool:
    """Re-encode *src* into *dst* so it fits *max_bytes*; True when it does.

    For a movie over the Bot API's upload limit: the shrunk copy is what goes to
    the phone, the full file stays on disk. libx264 at a bitrate computed from the
    duration (no audio track to budget), width capped at 1280, always on the CPU
    with ``SHRINK_THREADS`` threads: never NVENC, whose few sessions belong to the
    pipeline's renders. A copy that still does not fit is deleted and False
    returned, as is a box without ffmpeg; the caller then sends the path instead.

    Args:
        src: The movie to shrink; never modified.
        dst: Where the shrunk copy goes (written atomically).
        max_bytes: The size the copy must not exceed.
    """
    if not ffmpeg_available():
        return False
    duration = _duration_s(src)
    if duration <= 0:
        return False
    # 8 % headroom for the container and the rate control's overshoot.
    kbps = int(max_bytes * 8 * 0.92 / duration / 1000)
    if kbps < 100:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    staged = _staging_path(dst)
    cmd = [
        ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-i", str(src), "-an",
        "-vf", "scale='min(1280,iw)':-2",
        "-c:v", CPU_CODEC, "-preset", "medium",
        "-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{2 * kbps}k",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-threads", str(SHRINK_THREADS),
        str(staged),
    ]
    try:
        proc = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, capture_output=True, check=False
        )
    except OSError as exc:
        logger.warning("shrink_mp4: ffmpeg did not start for %s: %s", src.name, exc)
        staged.unlink(missing_ok=True)
        return False
    if proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", "replace")[-300:]
        logger.warning("shrink_mp4: ffmpeg failed for %s: %s", src.name, tail)
        staged.unlink(missing_ok=True)
        return False
    try:
        _publish(staged, dst)
    except RuntimeError as exc:
        logger.warning("shrink_mp4: %s", exc)
        return False
    if dst.stat().st_size > max_bytes:
        logger.warning(
            "shrink_mp4: %s is still %.1f MB after the re-encode; sending the path",
            src.name, dst.stat().st_size / 1e6,
        )
        dst.unlink(missing_ok=True)
        return False
    return True
