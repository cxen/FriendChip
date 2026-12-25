"""Omnipose kept warm beside the webapp, for the segmentation preview.

The webapp runs in the ``bioio`` environment and Omnipose in ``omnipose``, so a second
process, the sidecar, makes the previews. It loads the network once and then answers in
about a second. This file is both ends: `SegmentationSidecar` is the webapp's, and
``python -m friendchip.webapp.segmentation_sidecar`` is the process.

The machine can have other users. The sidecar listens on this computer only, and every
request carries a random token. The experiment is fixed when it starts: a request holds
a position, a channel, a frame and the segmentation settings, never a folder.

It exits when the webapp ends, a killed one included, and after ``SIDECAR_IDLE_S``
without a request, which gives the GPU memory back.
"""

# The webapp writes the token into the sidecar's standard input, so it is in no command
# line, no environment and no log. It then holds that pipe open: the system closes it when
# the webapp ends, however it ends, and the sidecar takes the end of its input as its own.
#
# It runs one preview at a time and starts no workers, so it is no second door of the
# execution layer ([INV-25]). Its GPU memory and CPU threads are capped as those of one
# segmentation worker are ([INV-14], [INV-16], [INV-17], [INV-19], [INV-20]).

from __future__ import annotations

import base64
import contextlib
import hmac
import http.client
import json
import logging
import os
import secrets
import select
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

from friendchip.config.adapters import source_directory
from friendchip.io.install import checkout_root, pixi_run_argv

if TYPE_CHECKING:
    import numpy as np
    from flask import Flask

#: Seconds without a request after which the sidecar exits.
SIDECAR_IDLE_S = 600
#: Seconds between two looks at the idle clock. The webapp's end is noticed at once.
SIDECAR_POLL_S = 2
#: Seconds the webapp waits for a new sidecar to say which port it listens on.
SIDECAR_START_S = 60
#: Seconds the webapp waits for one preview. The first also loads Omnipose.
SIDECAR_ANSWER_S = 300
#: Seconds a sidecar told to stop has before it is killed.
SIDECAR_STOP_S = 5
#: The largest request the sidecar reads, in bytes.
SIDECAR_MAX_REQUEST = 1024 * 1024

#: The pixi environment that has Omnipose.
_ENVIRONMENT = "omnipose"
#: The outline colour, blue-green-red: amber, legible on a grey image.
_OUTLINE_BGR = (0, 200, 255)
#: A small image is enlarged by a whole factor up to this many pixels a side.
_DRAWN_SIDE = 1600


class SidecarError(RuntimeError):
    """Why the sidecar gave no answer, in words for the page."""


# ---------------------------------------------------------------------------
# The webapp's end
# ---------------------------------------------------------------------------


class SegmentationSidecar:
    """The webapp's handle on its sidecar: started by the first preview, one at a time."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._errors: IO[bytes] | None = None
        self._root: Path | None = None
        self._port = 0
        self._token = ""

    def preview(
        self, config: Mapping[str, Any], request: Mapping[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        """The sidecar's answer to ``request``: an HTTP status and its JSON.

        A sidecar that failed, or that belongs to another experiment, is replaced.
        Raises `SidecarError` when there is none to ask or it ended.

        Args:
            config: The open config: its source directory, and the CPU limit.
            request: ``position``, ``channel``, ``frame`` and ``segmentation``.
        """
        root = Path(source_directory(config)).resolve()
        with self._lock:
            running = self._process is not None and self._process.poll() is None
            if not running or self._root != root:
                self.stop()
                self._start(root, config)
            # No proxy is asked, whatever the environment names: the token goes to
            # this computer only.
            connection = http.client.HTTPConnection(
                "127.0.0.1", self._port, timeout=SIDECAR_ANSWER_S
            )
            try:
                connection.request(
                    "POST",
                    "/preview",
                    body=json.dumps(request),
                    headers={
                        "Authorization": f"Bearer {self._token}",
                        "Content-Type": "application/json",
                    },
                )
                response = connection.getresponse()
                status, answer = response.status, json.loads(response.read())
            except (OSError, http.client.HTTPException, ValueError) as exc:
                raise SidecarError(self._ended("ended before it answered")) from exc
            finally:
                connection.close()
            if status >= 500:
                # Start clean next time: a failure can leave GPU memory taken.
                self.stop()
            return status, answer

    def stop(self) -> None:
        """End the sidecar, if one is running, and wait for it."""
        process, self._process = self._process, None
        if process is not None:
            for pipe in (process.stdin, process.stdout):
                if pipe is not None:
                    with contextlib.suppress(OSError):
                        pipe.close()
            try:
                process.wait(SIDECAR_STOP_S)
            except subprocess.TimeoutExpired:
                # Its own session, so the group is pixi and the sidecar alone.
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        errors, self._errors = self._errors, None
        if errors is not None:
            errors.close()

    def _start(self, root: Path, config: Mapping[str, Any]) -> None:
        from friendchip.runners._helpers import _child_thread_env, _effective_cpu_count

        checkout = checkout_root()
        if not (checkout / ".pixi" / "envs" / _ENVIRONMENT).is_dir():
            raise SidecarError(
                f"The preview needs the {_ENVIRONMENT} environment, which is not "
                f"installed in {checkout}. Install it there with: "
                f"pixi install -e {_ENVIRONMENT}"
            )
        # Open as long as the sidecar runs; `stop` closes it.
        self._errors = tempfile.TemporaryFile()  # noqa: SIM115
        try:
            # A library reads its thread limit when it loads, so it is set before that.
            with _child_thread_env(_effective_cpu_count(config)):
                process = subprocess.Popen(
                    pixi_run_argv(
                        checkout / "pixi.toml",
                        _ENVIRONMENT,
                        "python",
                        "-m",
                        "friendchip.webapp.segmentation_sidecar",
                        as_is=True,
                    ),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=self._errors,
                    bufsize=0,
                    cwd=checkout,
                    start_new_session=True,
                )
        except OSError as exc:
            self.stop()
            raise SidecarError(f"pixi could not be started: {exc}") from exc
        self._process, self._root = process, root
        self._token = secrets.token_urlsafe(32)
        assert process.stdin is not None and process.stdout is not None
        try:
            launch = {"token": self._token, "root": str(root)}
            process.stdin.write(json.dumps(launch).encode() + b"\n")
            ready, _, _ = select.select([process.stdout], [], [], SIDECAR_START_S)
            self._port = int(json.loads(process.stdout.readline() if ready else b""))
        except (OSError, ValueError) as exc:
            raise SidecarError(self._ended("did not start")) from exc

    def _ended(self, what: str) -> str:
        """Stop the sidecar; ``what`` happened, with the last line it wrote."""
        errors, self._errors = self._errors, None
        self.stop()
        last = ""
        if errors is not None:
            errors.seek(0)
            lines = errors.read().decode(errors="replace").strip().splitlines()
            last = f": {lines[-1].strip()}" if lines else ""
            errors.close()
        return f"Omnipose {what}{last}"


# ---------------------------------------------------------------------------
# The sidecar's end (the omnipose environment)
# ---------------------------------------------------------------------------


class _Previewer:
    """Segments the frames asked for, keeping one network between them."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._lock = threading.Lock()
        self._network: Any = None
        self._network_key: tuple[str, bool] | None = None
        self._last_used = time.monotonic()

    def idle_for(self) -> float:
        """Seconds since the last preview ended; 0 while one runs."""
        return 0.0 if self._lock.locked() else time.monotonic() - self._last_used

    def answer(self, request: Mapping[str, Any]) -> dict[str, Any]:
        """The preview ``request`` asks for, as the page draws it."""
        from friendchip.runners.segmentation import preview_frame
        from friendchip.webapp.training_pairs import encode_labels, image_digest

        with self._lock:
            try:
                config = self._config(request)
                position = str(request.get("position"))
                shown = preview_frame(
                    config,
                    position,
                    str(request.get("channel")),
                    use_gpu=_capped_device(config, position),
                    frame_number=request.get("frame"),
                    load_model=self._load,
                )
                return {
                    "frame": shown.frame_number,
                    "cells": _n_cells(shown.labels),
                    "image": _outlined(shown.image, shown.labels),
                    "savedCells": None
                    if shown.saved is None
                    else _n_cells(shown.saved),
                    "savedImage": None
                    if shown.saved is None
                    else _outlined(shown.image, shown.saved),
                    "identical": shown.saved is not None
                    and bool((shown.saved == shown.labels).all()),
                    "notes": list(shown.notes),
                    # What the page needs to correct these labels.
                    "labels": encode_labels(shown.labels),
                    "digest": image_digest(shown.image),
                }
            finally:
                _release_gpu_cache()
                self._last_used = time.monotonic()

    def _config(self, request: Mapping[str, Any]) -> dict[str, Any]:
        """The experiment's saved config with the request's segmentation settings."""
        from friendchip.config.store import (
            DEFAULT_CONFIG_FILENAME,
            apply_config_patch,
            load_stage_config,
        )
        from friendchip.runners.segmentation import (
            OMNIPOSE_MODEL_KEYS,
            _omnipose_model_setting,
        )

        saved = load_stage_config(self._root / DEFAULT_CONFIG_FILENAME)
        source = source_directory(saved)
        if not source or Path(source).resolve() != self._root:
            raise ValueError(f"The config in {self._root} is of another folder.")
        config = apply_config_patch(saved, {"segmentation": request["segmentation"]})
        for key in OMNIPOSE_MODEL_KEYS:
            model = _omnipose_model_setting(config, key)
            if (
                os.path.isabs(model)
                and not Path(model).resolve().is_relative_to(self._root)
                and model != _omnipose_model_setting(saved, key)
            ):
                raise ValueError(
                    f"segmentation.omnipose.{key} is a file outside the experiment "
                    "folder. Save the settings first, then preview."
                )
        return config

    def _load(self, model: str, *, use_gpu: bool) -> Any:
        from friendchip.runners.segmentation import (
            _load_omnipose_model,
            _omnipose_model_record,
        )

        # A file by its content: one trained again at the same path loads again.
        key = (_omnipose_model_record(model), use_gpu)
        if self._network_key != key:
            self._network = self._network_key = None
            self._network = _load_omnipose_model(model, use_gpu=use_gpu)
            self._network_key = key
        return self._network


def _capped_device(config: Mapping[str, Any], position: str) -> bool:
    """Whether to use the GPU, this process capped as one segmentation worker.

    Asked for every preview: the memory that is free changes with other people's runs.
    """
    from friendchip.runners._helpers import _apply_worker_caps
    from friendchip.runners.segmentation import _detect_gpu, _segmentation_plan

    plan = _segmentation_plan(config, [position], gpu_detected=_detect_gpu())
    _apply_worker_caps(plan)
    return plan.on_gpu


def _release_gpu_cache() -> None:
    """Give back the GPU memory torch holds beyond the network, for other processes."""
    try:
        import torch  # ty: ignore[import-not-found]

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001 - cleanup
        pass


def _n_cells(labels: np.ndarray) -> int:
    import numpy as np

    return int(np.count_nonzero(np.unique(labels)))


def grey_picture(image: np.ndarray) -> np.ndarray:
    """``image`` stretched to 8-bit grey, as the page shows a frame.

    Args:
        image: One frame.
    """
    import numpy as np

    grey = image.astype(np.float32)
    if grey.ndim > 2:
        grey = grey.mean(axis=-1)
    low, high = np.percentile(grey, (1, 99.5))
    grey = np.clip((grey - low) / max(float(high - low), 1e-6), 0, 1) * 255
    return grey.astype(np.uint8)


def png_url(picture: np.ndarray) -> str:
    """``picture`` as a PNG data URL.

    Args:
        picture: An 8-bit image, grey or blue-green-red.
    """
    import cv2

    ok, png = cv2.imencode(".png", picture)
    if not ok:
        raise RuntimeError("the preview could not be drawn")
    return "data:image/png;base64," + base64.b64encode(png.tobytes()).decode()


def _outlined(image: np.ndarray, labels: np.ndarray) -> str:
    """``image`` in grey with each cell of ``labels`` outlined, as a PNG data URL."""
    import numpy as np

    from friendchip.runners.segmentation import _label_outlines

    grey = grey_picture(image)
    # Enlarged before the outlines are found, so a line is thin beside a cell.
    factor = max(1, _DRAWN_SIDE // max(grey.shape))
    block = np.ones((factor, factor), np.uint16)
    drawn = np.repeat(np.kron(grey, block)[..., None], 3, axis=-1)
    drawn = drawn.astype(np.uint8)
    drawn[_label_outlines(np.kron(labels, block)) > 0] = _OUTLINE_BGR
    return png_url(drawn)


def _sidecar_app(previewer: _Previewer, token: str) -> Flask:
    """The sidecar's one route, behind the token check."""
    from flask import Flask, jsonify, request
    from flask.typing import ResponseReturnValue

    app = Flask("friendchip-segmentation-sidecar", static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = SIDECAR_MAX_REQUEST

    @app.before_request
    def _auth() -> ResponseReturnValue | None:
        sent = request.headers.get("Authorization", "")
        if hmac.compare_digest(sent.encode(), f"Bearer {token}".encode()):
            return None
        return jsonify({"error": "forbidden"}), 403

    @app.route("/preview", methods=["POST"])
    def _preview() -> ResponseReturnValue:
        try:
            return jsonify(previewer.answer(request.get_json()))
        except ValueError as exc:  # a refusal, with its reason
            return jsonify({"error": str(exc)}), 409
        except Exception as exc:
            logging.getLogger("friendchip.segmentation").exception("preview failed")
            return jsonify({"error": f"{type(exc).__name__}: {exc}"}), 500

    return app


def main() -> None:
    """Serve previews until the webapp ends or asks for none for ``SIDECAR_IDLE_S``."""
    from werkzeug.serving import make_server

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    webapp = os.fdopen(0, "rb", buffering=0)
    launch = json.loads(webapp.readline())
    previewer = _Previewer(Path(launch["root"]))
    app = _sidecar_app(previewer, launch["token"])
    server = make_server("127.0.0.1", 0, app, threaded=True)
    os.write(1, f"{server.server_address[1]}\n".encode())
    os.dup2(2, 1)  # nothing a library prints reaches the webapp's pipe
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # The webapp writes no second line: input that can be read is its end.
    while previewer.idle_for() < SIDECAR_IDLE_S:
        if select.select([webapp], [], [], SIDECAR_POLL_S)[0]:
            break
    # Not a return: a preview still running would hold the interpreter's exit.
    os._exit(0)


if __name__ == "__main__":
    main()
