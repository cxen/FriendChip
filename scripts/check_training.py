#!/usr/bin/env python
"""Train Omnipose for a few steps and hold the result to what training must not do.

Why this exists
---------------
The webapp trains a built-in Omnipose network on masks corrected by hand
(``friendchip.webapp.model_training``). Omnipose 1.1.4 cannot do that by itself: its loss
fails on every built-in network, and its batch normalisation drifts until cells merge.
FriendChip corrects both from the outside, so a new Omnipose or torch can undo that without
an error.

Run it in the ``omnipose`` environment after any change to that environment::

    pixi run -e omnipose check-training

What it checks
--------------
The stored Phase frames of ``check-masks`` are segmented by the built-in network, and
those masks are saved as the corrections. There is then nothing new to learn, so:

1. a training at a learning rate of zero gives a model whose masks are the built-in
   network's, cell for cell: only a drifting normalisation can change them;
2. a short training at the real rate runs through, changes the weights and keeps the cells.

It cannot be a unit test: the suite runs in the ``bioio`` environment, which has no
Omnipose. It says nothing about how good a model trained on real corrections is; the page
shows that for each one.

Exit status: 0 both hold, 1 one does not, 2 the check could not run.
"""

from __future__ import annotations

import logging
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import tifffile
from check_masks import FRAMES, POSITION, CannotCheck, _config

#: Steps of each of the two trainings.
STEPS = 12
#: The least share of cells still found (IoU over 0.75) after the training at the real
#: rate. A run without `_hold_normalisation` is far below it.
MIN_STILL_FOUND = 0.9


def _experiment(directory: Path) -> dict[str, Any]:
    """An experiment whose corrections are the built-in network's own masks."""
    from friendchip.config.store import DEFAULT_CONFIG_FILENAME, save_config
    from friendchip.runners import segmentation as stage
    from friendchip.runners._helpers import _tiff_root
    from friendchip.webapp.training_pairs import (
        encode_labels,
        image_digest,
        save_correction,
    )

    config = _config(directory, {})
    config["channels"]["selected"] = ["Phase"]
    save_config(directory / DEFAULT_CONFIG_FILENAME, config)
    folder = _tiff_root(config, directory) / POSITION / "Phase"
    folder.mkdir(parents=True)
    numbers = []
    with np.load(FRAMES) as frames:
        for key in sorted(frames.files):
            channel, frame = key.split("/")
            if channel == "Phase":
                tifffile.imwrite(folder / f"demo_{POSITION}_{frame}.tif", frames[key])
                numbers.append(int(frame))
    for number in numbers:
        shown = stage.preview_frame(
            config, POSITION, "Phase", use_gpu=stage._detect_gpu(), frame_number=number
        )
        save_correction(
            config, {}, POSITION, "Phase", number,
            labels=encode_labels(shown.labels), links=[], start="preview",
            digest=image_digest(shown.image), replaces=None,
        )
    return config


def _trained(config: dict[str, Any], rate: float) -> tuple[list[float], str]:
    """The trained model's scores against the built-in masks, and its hash."""
    from friendchip.runners.segmentation import _omnipose_model_record
    from friendchip.webapp import model_training as training

    training.TRAINING_STEPS, training.LEARNING_RATE = STEPS, rate
    model = training.train_model(config, "phase", lambda _said: None)
    scores = model["comparison"]["held_out"]["trained"]["scores"]
    path = Path(config["paths"]["source_directory"]) / model["path"]
    return scores, _omnipose_model_record(str(path))


def main() -> int:
    """Train twice and report; see the module docstring for the exit status."""
    try:
        import cellpose_omni  # noqa: F401  # ty: ignore[import-not-found]
    except ImportError as exc:
        print(f"cannot check the training: {exc}: run it with pixi run -e omnipose "
              "check-training", file=sys.stderr)
        return 2
    logging.disable(logging.WARNING)
    with tempfile.TemporaryDirectory(prefix="fc-check-training-") as tmp:
        try:
            config = _experiment(Path(tmp))
            still, held_hash = _trained(config, 0.0)
            moved, moved_hash = _trained(config, 0.02)
        except (CannotCheck, ValueError) as exc:
            print(f"cannot check the training: {exc}", file=sys.stderr)
            return 2
        except RuntimeError as exc:
            print(f"FAIL {exc}", file=sys.stderr)
            return 1
    checks = [
        ("at a rate of zero every cell stays as it was", still == [1.0] * len(still), still),
        ("at the real rate the cells are kept", moved[1] >= MIN_STILL_FOUND, moved),
        ("and the weights changed", held_hash != moved_hash, ""),
    ]
    for what, good, seen in checks:
        print(f"  {'ok  ' if good else 'FAIL'} {what} {seen}")
    return 0 if all(good for _what, good, _seen in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
