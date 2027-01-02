"""Omnipose trained further on the frames corrected by hand.

Training starts from the built-in network of a role, ``bact_phase_omni`` for Phase or
``bact_fluor_omni`` for fluorescence, and continues on the saved corrections
(`training_pairs`). Some corrections are held out: the network never sees them, and
afterwards both networks segment them through the segmentation stage's own code. That
comparison is saved beside the model, for the user to judge.

A trained model changes nothing by itself. It is used once its path is in the
``segmentation.omnipose`` setting of its role, and the stage then segments again,
because its record holds the content of a model file.

`train_model` runs in the sidecar (the ``omnipose`` environment). `ModelTraining` is the
webapp's end: it starts one training, follows it and stops it.
"""

# What Omnipose 1.1.4 gets wrong in training, handled here and never in Omnipose itself
# (user decision; the measurements are on the tracker):
# - its loss passes the boundary output, which is any real number, to a cross-entropy that
#   takes only 0..1, so every network with a boundary output fails at the first step. It
#   then drops the term, so that output would not be trained either (`_boundary_loss`);
# - it re-estimates the batch normalisation from a few crops of the user's frames, which
#   alone, at a learning rate of zero, loses a fifth of the cells (`_hold_normalisation`);
# - a network trained on the stage's masks rates the thin gaps between cells higher than the
#   built-in one does, so at the same threshold its cells touch and merge (`_calibrate`);
# - trained on crowded frames alone, it finds cells in the pre-smoothed noise of a frame
#   that has none, so such frames are trained on too (`empty_frames`);
# - after `train` without a folder the network object cannot segment, and with one it
#   writes ten copies: the weights are saved here, once, and read back by the stage's
#   own loader for the comparison.
# Its data loader would `fork` ([INV-15], [INV-25]), so `dataloader` stays off.

from __future__ import annotations

import contextlib
import datetime as dt
import json
import logging
import math
import os
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from friendchip import __version__
from friendchip.config.adapters import source_directory
from friendchip.webapp.training_pairs import (
    TRAINING_DIR_NAME,
    Links,
    TrainingPair,
    image_digest,
    list_pairs,
    read_pair,
)

if TYPE_CHECKING:
    from friendchip.webapp.segmentation_sidecar import SegmentationSidecar

logger = logging.getLogger("friendchip.webapp.model_training")

#: The folder of the trained models, inside the folder of the corrections.
MODELS_DIR_NAME = "models"
#: What a model can be trained for: the role, its setting and the network it starts from.
ROLES: dict[str, tuple[str, str]] = {
    "phase": ("model_phase", "bact_phase_omni"),
    "fluorescence": ("model_fluorescence", "bact_fluor_omni"),
}
#: The fewest corrections to train on: one to learn from and one held out.
MIN_CORRECTIONS = 2
#: The share of the corrections held out, rounded up, never all of them.
HELD_OUT_SHARE = 0.2
#: Steps of the training, one batch of crops each (`_epochs` says how nearly).
TRAINING_STEPS = 250
#: The highest learning rate: it rises to this over ``WARM_UP_STEPS``, then falls to zero.
LEARNING_RATE = 0.02
WARM_UP_STEPS = 10
#: For this many corrections, one frame of nothing but noise is trained on as well.
CORRECTIONS_PER_EMPTY_FRAME = 4
#: Their kinds: the blur of the noise in pixels, from a camera's to a pre-smoothed one,
#: and how strong an uneven field is beside it. Coarser noise is left out: it looks like
#: cells to the built-in network too.
EMPTY_FRAMES = ((1.0, 0.0), (0.7, 0.0), (0.7, 1.0), (0.0, 0.0))
#: The thresholds tried when a trained network's distance output is set right, and the
#: most frames they are tried on.
CALIBRATED_OVER = tuple(step / 2 for step in range(-4, 6))
CALIBRATED_ON = 4
#: Crops in a batch when the memory allows it, and the fewest a step is taken with.
BATCH_CROPS = 8
MIN_BATCH_CROPS = 2
#: GPU memory of a training: a fixed part, and one part for each crop of the batch.
TRAINING_GPU_BASE_BYTES = 512 * 2**20
TRAINING_GPU_BYTES_PER_CROP = 1200 * 2**20
#: The overlaps (IoU) at which a cell counts as found.
FOUND_AT = (0.5, 0.75, 0.9)
#: Consecutive frames, around a held-out one, on which the two networks are followed.
FOLLOWED_FRAMES = 9
#: The side, in pixels of the frame, of the piece of a held-out frame that is kept as a
#: picture beside the model, and the side it is drawn at.
PICTURE_SIDE = 200
PICTURE_DRAWN_SIDE = 600
#: The gap between the three pieces of that picture, in drawn pixels.
PICTURE_GAP = 36
#: A cell whose area changes by more than this share between two frames has jumped.
AREA_JUMP = 0.25
#: A cell that fills less than this share of its convex hull has a ragged outline.
RAGGED_SOLIDITY = 0.85

_MODEL_SCHEMA = 1

Say = Callable[[dict[str, Any]], None]


class TrainingRefused(ValueError):
    """Why no training was started, in words for the page."""


# ---------------------------------------------------------------------------
# What is trained on and what is held out
# ---------------------------------------------------------------------------


def role_of(channel: str) -> str:
    """The role a channel's corrections train: ``"phase"`` or ``"fluorescence"``.

    Args:
        channel: The channel's name.
    """
    from friendchip.image.channels import is_phase_channel

    return "phase" if is_phase_channel(channel) else "fluorescence"


def hold_out(
    pairs: Sequence[TrainingPair],
) -> tuple[list[TrainingPair], list[TrainingPair], bool]:
    """The pairs to train on, those held out, and whether they share a position.

    Two frames of one position show largely the same cells, so whole positions are held
    out, those with the fewest corrections first, until ``HELD_OUT_SHARE`` is reached.
    With one position, its last frames are held out, and the result is then the
    better for it.

    Args:
        pairs: The corrections of one role, at least ``MIN_CORRECTIONS``.
    """
    wanted = max(1, math.ceil(HELD_OUT_SHARE * len(pairs)))
    by_position: dict[str, list[TrainingPair]] = {}
    for pair in pairs:
        by_position.setdefault(pair.position, []).append(pair)
    if len(by_position) == 1:
        in_time = sorted(pairs, key=lambda p: (p.frame, p.channel))
        return in_time[:-wanted], in_time[-wanted:], True
    held: list[TrainingPair] = []
    order = sorted(by_position, key=lambda name: (len(by_position[name]), name))
    # The position with the most corrections always stays, to train on.
    for name in order[:-1]:
        if len(held) >= wanted:
            break
        held += by_position[name]
    kept = [pair for pair in pairs if pair not in held]
    return kept, held, False


# ---------------------------------------------------------------------------
# Measuring masks
# ---------------------------------------------------------------------------


def _joined(labels: np.ndarray, links: Links) -> np.ndarray:
    """``labels`` with the linked parts of a cell under one number."""
    lead = np.arange(int(labels.max()) + 1)
    for _ in links:
        before = lead.copy()
        for a, b in links:
            lead[a] = lead[b] = min(lead[a], lead[b])
        if np.array_equal(before, lead):
            break
    return lead[labels]


@dataclass(frozen=True)
class Found:
    """How many cells of the corrected masks a network found."""

    corrected: int
    segmented: int
    #: For each of ``FOUND_AT``, the cells found at that overlap.
    found: tuple[int, ...]

    def scores(self) -> list[float | None]:
        """Found cells over found, missed and extra ones together; None without any."""
        return [
            n / total if (total := self.corrected + self.segmented - n) else None
            for n in self.found
        ]

    def __add__(self, other: Found) -> Found:
        return Found(
            self.corrected + other.corrected,
            self.segmented + other.segmented,
            tuple(a + b for a, b in zip(self.found, other.found, strict=True)),
        )


def cells_found(corrected: np.ndarray, segmented: np.ndarray) -> Found:
    """Pair the cells of two masks of one frame by their overlap.

    Above an overlap of a half the partner is unique, so no assignment is needed.

    Args:
        corrected: The labels corrected by hand.
        segmented: The labels a network gave.
    """
    both = (corrected > 0) & (segmented > 0)
    width = int(segmented.max()) + 1
    keys, shared = np.unique(
        corrected[both].astype(np.int64) * width + segmented[both].astype(np.int64),
        return_counts=True,
    )
    area_c, area_s = np.bincount(corrected.ravel()), np.bincount(segmented.ravel())
    a, b = keys // width, keys % width
    overlap = shared / (area_c[a] + area_s[b] - shared)
    return Found(
        int(np.count_nonzero(area_c[1:])),
        int(np.count_nonzero(area_s[1:])),
        tuple(int(np.count_nonzero(overlap > at)) for at in FOUND_AT),
    )


def follow(masks: Sequence[np.ndarray]) -> dict[str, float | None]:
    """How steadily cells carry on over consecutive masks, as shares in percent.

    Tracking links cells by the same overlap between frames. No correction is needed:
    bacteria do not merge, vanish or change size by a quarter in one frame, so fewer of
    each is better. Cells that leave through the opening count as lost for any network.

    Args:
        masks: The labels of consecutive frames, in order.
    """
    from skimage.measure import regionprops

    from friendchip.runners.segmentation import _link_to_previous

    cells = lost = merged = carried = jumped = new = later = 0
    for before, after in zip(masks, masks[1:], strict=False):
        area_b, area_a = np.bincount(before.ravel()), np.bincount(after.ravel())
        n_before, n_after = (int(np.count_nonzero(x[1:])) for x in (area_b, area_a))
        onward = _link_to_previous(before, after)  # each earlier cell's later one
        back = _link_to_previous(after, before)
        targets = np.array(list(onward.values()), dtype=np.int64)
        cells += n_before
        later += n_after
        lost += n_before - len(onward)
        new += n_after - len(back)
        merged += int(targets.size - np.unique(targets).size)
        for a, b in back.items():
            if onward.get(b) == a:
                carried += 1
                jumped += abs(area_a[a] / area_b[b] - 1) > AREA_JUMP
    solid = [p.solidity for mask in masks for p in regionprops(mask)]

    def percent(part: float, whole: int) -> float | None:
        return round(100 * float(part) / whole, 2) if whole else None

    return {
        "lost": percent(lost, cells),
        "new": percent(new, later),
        "merged": percent(merged, cells),
        "jumped": percent(jumped, carried),
        "ragged": percent(sum(s < RAGGED_SOLIDITY for s in solid), len(solid)),
    }


# ---------------------------------------------------------------------------
# The training (the omnipose environment)
# ---------------------------------------------------------------------------


@dataclass
class _Example:
    """One correction as the network is given it."""

    pair: TrainingPair
    image: np.ndarray
    labels: np.ndarray
    links: Links


def _segment(
    images: Sequence[np.ndarray], settings: Mapping[str, Any], network: Any
) -> list[np.ndarray]:
    """Uncleaned masks of ``images`` by ``network``, as the stage makes them."""
    return [_run(image, settings, network)[0] for image in images]


def _distances(
    image: np.ndarray, settings: Mapping[str, Any], network: Any
) -> np.ndarray:
    """The distance output of ``network`` for ``image``, which the threshold cuts."""
    # Omnipose's flows: a picture, the flow, the distance, and more.
    return np.asarray(_run(image, settings, network)[1][2])


def _run(
    image: np.ndarray, settings: Mapping[str, Any], network: Any
) -> tuple[np.ndarray, Any]:
    """One image at a time: a frame that needs other settings then needs them alone."""
    from friendchip.runners.segmentation import _segment_channel

    masks, flows = _segment_channel(
        [image.copy()],
        "a correction",
        use_gpu=False,  # the network is loaded: its device is its own
        model_name="loaded",
        load_model=lambda *_a, **_k: network,
        keep_flows=True,  # the caller reads the cell-probability map
        **settings,
    )
    return masks[0], flows[0]


def _with_edge_cells(labels: np.ndarray, raw: np.ndarray) -> np.ndarray:
    """``labels`` and the cells of ``raw`` that the edge cleaning takes away.

    A saved mask has no cell that touches the frame's edge. Learned from as it is, it
    would teach the network that such cells are background. Those that the starting
    network finds, and that touch no corrected cell, are put back.
    """
    from friendchip.runners.segmentation import _clean_boundary

    cut = np.where(_clean_boundary(raw.copy()) == 0, raw, 0)
    cut[np.isin(cut, np.unique(cut[labels > 0]))] = 0
    _names, numbered = np.unique(cut, return_inverse=True)
    numbered = numbered.reshape(cut.shape)
    return np.where(numbered > 0, numbered + int(labels.max()), labels).astype(np.int32)


def empty_frames(shape: tuple[int, int], count: int, seed: int) -> list[np.ndarray]:
    """Frames without a cell: noise, some of it over a field that varies slowly.

    Args:
        shape: The height and width.
        count: How many.
        seed: Another one gives other noise, to test on than to train on.
    """
    from scipy.ndimage import gaussian_filter

    drawn = np.random.default_rng(seed)

    def noise(blur: float) -> np.ndarray:
        smooth = gaussian_filter(drawn.normal(size=shape), blur)
        return smooth / smooth.std()

    frames = []
    for n in range(count):
        blur, field = EMPTY_FRAMES[n % len(EMPTY_FRAMES)]
        frames.append((noise(blur) + field * noise(40.0)).astype(np.float32))
    return frames


def _boundary_loss(network: Any) -> None:
    """Give ``network`` a loss that trains its boundary output, and does not fail on it.

    Omnipose's own loss is kept; only its boundary term is taken over. Raises
    `RuntimeError` when Omnipose no longer has the defect this is for.
    """
    import omnipose  # ty: ignore[import-not-found]
    import torch  # ty: ignore[import-not-found]

    network._set_criterion()
    if type(getattr(network.BCELoss, "bce", None)) is not torch.nn.BCELoss:
        raise RuntimeError(
            "this version of Omnipose computes its boundary loss in another way than "
            "the one FriendChip's training was written for"
        )
    cross_entropy = torch.nn.BCEWithLogitsLoss()

    def loss_fn(labels: Any, output: Any, ext_loss: Any = 0) -> Any:
        # Outputs: two of flow, distance, boundary. Labels: 2 is the boundary.
        boundary = cross_entropy(output[:, 3], labels[:, 2])
        network.BCELoss = lambda *_: boundary.detach()  # its own term, which it drops
        return omnipose.core.loss(
            network, labels, output, ext_loss=[ext_loss, boundary]
        )

    network.loss_fn = loss_fn


def _hold_normalisation(network: Any) -> None:
    """Keep the batch normalisation at the statistics the built-in network came with."""
    network.net.eval()
    network.net.train = lambda mode=True: network.net


def batch_for(free_bytes: int | None, headroom: float) -> tuple[int, int]:
    """The crops in a batch, and the GPU memory a training with them may take.

    Raises `TrainingRefused` when the free memory does not hold the smallest batch.

    Args:
        free_bytes: The free GPU memory; None when it cannot be asked.
        headroom: The share of it to leave free.
    """

    def need(crops: int) -> int:
        return TRAINING_GPU_BASE_BYTES + crops * TRAINING_GPU_BYTES_PER_CROP

    if free_bytes is None:
        return MIN_BATCH_CROPS, need(MIN_BATCH_CROPS)
    usable = int(free_bytes * (1 - headroom))
    crops = min(
        BATCH_CROPS, (usable - TRAINING_GPU_BASE_BYTES) // TRAINING_GPU_BYTES_PER_CROP
    )
    if crops < MIN_BATCH_CROPS:
        raise TrainingRefused(
            f"Training needs {need(MIN_BATCH_CROPS) / 2**30:.1f} GB of free GPU memory "
            f"and {usable / 2**30:.1f} GB can be used now. Try again when other work "
            "on the GPU has ended."
        )
    return crops, need(crops)


def _capped_batch(config: Mapping[str, Any], *, on_gpu: bool) -> int:
    """The batch for the memory free now, this process capped to what it needs."""
    from friendchip.runners._helpers import (
        _cap_worker_vram,
        _compute_number,
        _gpu_free_bytes,
        _section,
    )

    if not on_gpu:
        return BATCH_CROPS
    memory = _gpu_free_bytes()
    compute = _section(config, "compute")
    headroom = min(max(_compute_number(compute, "gpu_mem_headroom", 0.15), 0.0), 0.9)
    crops, need = batch_for(memory[0] if memory else None, headroom)
    if memory:
        _cap_worker_vram(need / memory[1])
    return crops


def _epochs(images: int, batch: int) -> tuple[int, int]:
    """Omnipose's epochs for ``TRAINING_STEPS`` steps, and the steps that they make.

    An epoch reads every image at least once, in as many batches as that takes, so it is
    one step only while the images fit in a batch.
    """
    per_epoch = math.ceil(max(images, batch) / batch)
    epochs = math.ceil(TRAINING_STEPS / per_epoch)
    return epochs, epochs * per_epoch


def learning_rate(step: int, steps: int) -> float:
    """The learning rate of a step: a short rise, then half a cosine down to zero.

    Args:
        step: The step, from 0.
        steps: How many steps there are.
    """
    if step < WARM_UP_STEPS:
        return LEARNING_RATE * (step + 1) / WARM_UP_STEPS
    along = (step - WARM_UP_STEPS) / max(1, steps - WARM_UP_STEPS)
    return LEARNING_RATE * (1 + math.cos(math.pi * along)) / 2


def _fit(
    network: Any, examples: Sequence[_Example], sigma: float, batch: int, say: Say
) -> int:
    """Train ``network`` in place, saying each step; returns how many there were."""
    from friendchip.runners.segmentation import _omnipose_input

    _boundary_loss(network)
    # `train` sets the criterion again; the loss above has to outlast that.
    network._set_criterion = lambda: None
    _hold_normalisation(network)
    empty = empty_frames(
        (512, 512), math.ceil(len(examples) / CORRECTIONS_PER_EMPTY_FRAME), seed=1
    )
    network.allow_blank_masks = True  # else a crop without a cell is drawn again
    epochs, steps = _epochs(len(examples) + len(empty), batch)
    one_step, done = network._train_step, 0

    def step(*args: Any, **kwargs: Any) -> Any:
        nonlocal done
        # Omnipose has set its own for the step; it takes no list on this SciPy.
        network._set_learning_rate(learning_rate(done, steps))
        loss = one_step(*args, **kwargs)
        if not math.isfinite(float(loss)):
            raise RuntimeError("the training diverged: its loss is no longer a number")
        done += 1
        say({"phase": "train", "done": done, "of": steps})
        return loss

    network._train_step = step
    network.train(
        [_omnipose_input(i, sigma) for i in [*(e.image for e in examples), *empty]],
        [
            *(e.labels.copy() for e in examples),
            *(np.zeros(i.shape, int) for i in empty),
        ],
        train_links=[*(e.links for e in examples), *(set() for _ in empty)],
        channels=[0, 0],
        learning_rate=LEARNING_RATE,
        n_epochs=epochs,
        nimg_per_epoch=batch,
        batch_size=batch,
        # The stage segments at the image's own scale.
        rescale=False,
        min_train_masks=0,
        dataloader=False,
        num_workers=0,
    )
    return done


def _calibrate(
    network: Any, examples: Sequence[_Example], settings: Mapping[str, Any], say: Say
) -> float:
    """Rescale the distance output of ``network`` so that its masks at the page's
    threshold are the corrected ones as nearly as a threshold can make them.

    The output at the best threshold becomes the page's, and the mean over the cells
    stays, because Omnipose also reads the width of a cell from it. Only frames that the
    network learned from are used: those held out judge the result.

    Returns:
        The best threshold of the network as it was trained.
    """
    import torch  # ty: ignore[import-not-found]

    from friendchip.runners.segmentation import _clean_boundary, _finish_masks

    used = examples[:: max(1, math.ceil(len(examples) / CALIBRATED_ON))]
    truth = [_clean_boundary(_joined(e.labels, e.links)) for e in used]
    wanted = settings["mask_threshold"]
    inside = [_distances(e.image, settings, network)[e.labels > 0] for e in used]
    mean = float(np.concatenate(inside).mean())
    # Outputs: two of flow, distance, boundary.
    parameters = dict(getattr(network.net, "module", network.net).named_parameters())
    weight, bias = parameters["output.2.weight"], parameters["output.2.bias"]
    trained = weight[2].detach().clone(), bias[2].detach().clone()

    def read_as_wanted(threshold: float) -> None:
        scale = (mean - wanted) / (mean - threshold)
        with torch.no_grad():
            weight[2] = trained[0] * scale
            bias[2] = trained[1] * scale + mean * (1 - scale)

    tried = [wanted]
    if wanted < mean:
        tried += [at for at in CALIBRATED_OVER if at != wanted and at < mean]
    scores = []
    for n, threshold in enumerate(tried):
        if threshold != wanted:
            read_as_wanted(threshold)
        pooled = Found(0, 0, (0,) * len(FOUND_AT))
        for example, corrected in zip(used, truth, strict=True):
            masks = _segment([example.image], settings, network)
            pooled += cells_found(corrected, _finish_masks(masks, evidence=False)[0][0])
        scores.append(sum(s or 0.0 for s in pooled.scores()))
        say({"phase": "calibrate", "done": n + 1, "of": len(tried)})
    best = tried[int(np.argmax(scores))]  # the first of equals: the page's own
    if len(tried) > 1:
        read_as_wanted(best)
    return best


def _save_network(network: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    getattr(network.net, "module", network.net).save_model(str(path))


def _followed_images(
    config: Mapping[str, Any], pairs: Sequence[TrainingPair]
) -> tuple[list[np.ndarray], str]:
    """Consecutive frames around the first of ``pairs`` that a run would still read, or
    none with the reason."""
    from friendchip.runners.segmentation import read_segmentation_frame

    why = ""
    for pair in pairs:

        def frame(number: int, pair: TrainingPair = pair) -> np.ndarray | None:
            read = read_segmentation_frame(config, pair.position, pair.channel, number)
            return read.image if read.number == number else None

        try:
            images = {pair.frame: frame(pair.frame)}
            for step in (1, -1) * FOLLOWED_FRAMES:
                # The next frame on this side; a gap ends the side.
                edge = max(images) if step > 0 else min(images)
                if images[edge] is not None and len(images) < FOLLOWED_FRAMES + 2:
                    images[edge + step] = frame(edge + step)
        except ValueError as exc:
            why = str(exc)
            continue
        row = [images[n] for n in sorted(images)]
        there = [image for image in row if image is not None][:FOLLOWED_FRAMES]
        if images[pair.frame] is not None and len(there) > 1:
            return there, ""
        why = f"{pair.position} has no frames next to frame {pair.frame}."
    return [], why


def _compare(
    config: Mapping[str, Any],
    settings: Mapping[str, Any],
    held: Sequence[_Example],
    networks: Mapping[str, Callable[[], Any]],
    say: Say,
) -> tuple[dict[str, Any], np.ndarray]:
    """Both networks on the held-out corrections and on frames in a row, and a picture
    of the first held-out frame: corrected, by the first network, by the second."""
    from friendchip.runners.segmentation import _clean_boundary, _finish_masks

    followed, why_not = _followed_images(config, [e.pair for e in held])
    empty = empty_frames(held[0].image.shape, len(EMPTY_FRAMES), seed=2)
    total = len(networks) * (len(held) + len(followed) + len(empty))
    done = 0
    # The edge cleaning is applied to both sides, so a cell at the edge counts for none.
    truth = [_clean_boundary(_joined(e.labels, e.links)) for e in held]
    per_frame: list[dict[str, Any]] = [
        {"position": e.pair.position, "channel": e.pair.channel, "frame": e.pair.frame}
        for e in held
    ]
    found: dict[str, Any] = {}
    steady: dict[str, Any] = {}
    in_empty: dict[str, int] = {}
    first: list[np.ndarray] = [truth[0]]
    for name, load in networks.items():
        network = load()
        masks: list[np.ndarray] = []
        for image in [e.image for e in held] + empty + followed:
            finished, _dropped = _finish_masks(
                _segment([image], settings, network), evidence=False
            )
            masks.append(finished[0])
            done += 1
            say({"phase": "compare", "done": done, "of": total})
        del network
        first.append(masks[0])
        pooled = Found(0, 0, (0,) * len(FOUND_AT))
        for row, corrected, mask in zip(per_frame, truth, masks, strict=False):
            one = cells_found(corrected, mask)
            pooled += one
            row[name] = one.scores()
            row["cells"] = one.corrected
        found[name] = {
            "corrected": pooled.corrected,
            "segmented": pooled.segmented,
            "found": list(pooled.found),
            "scores": pooled.scores(),
        }
        rest = masks[len(held) :]
        in_empty[name] = sum(
            int(np.count_nonzero(np.unique(mask))) for mask in rest[: len(empty)]
        )
        if followed:
            steady[name] = follow(rest[len(empty) :])
    return {
        "found_at": list(FOUND_AT),
        "held_out": found,
        "per_frame": per_frame,
        "in_empty_frames": in_empty,
        "followed": steady,
        "followed_frames": len(followed),
        **({"not_followed": why_not} if why_not else {}),
    }, _picture(held[0].image, first)


def unmatched(corrected: np.ndarray, segmented: np.ndarray) -> np.ndarray:
    """The cells of ``segmented`` with no corrected cell that overlaps them by more than
    half, as labels; the rest is 0.

    Args:
        corrected: The labels corrected by hand.
        segmented: The labels a network gave.
    """
    both = (corrected > 0) & (segmented > 0)
    width = int(segmented.max()) + 1
    keys, shared = np.unique(
        corrected[both].astype(np.int64) * width + segmented[both].astype(np.int64),
        return_counts=True,
    )
    area_c, area_s = np.bincount(corrected.ravel()), np.bincount(segmented.ravel())
    a, b = keys // width, keys % width
    matched = b[shared / (area_c[a] + area_s[b] - shared) > FOUND_AT[0]]
    return np.where(np.isin(segmented, matched), 0, segmented)


def _picture(image: np.ndarray, masks: Sequence[np.ndarray]) -> np.ndarray:
    """One piece of a frame three times, side by side: as corrected, and by the two
    networks, with the cells that match no corrected cell in red.

    The piece is where the networks disagree most, with each other and with the
    correction: a whole frame of a thousand cells shows no single one at this size.
    """
    from scipy.ndimage import uniform_filter

    from friendchip.webapp.segmentation_sidecar import grey_picture, outlined

    truth, *made = masks
    wrong = [unmatched(truth, mask) for mask in made]
    height, width = image.shape
    side = min(PICTURE_SIDE, height, width)
    differ = ((made[0] > 0) != (made[1] > 0)) | (wrong[0] > 0) | (wrong[1] > 0)
    most = uniform_filter(differ.astype(np.float32), side, mode="constant")
    y, x = np.unravel_index(int(np.argmax(most)), most.shape)
    top = min(max(int(y) - side // 2, 0), height - side)
    left = min(max(int(x) - side // 2, 0), width - side)
    cut = (slice(top, top + side), slice(left, left + side))
    grey = grey_picture(image)[cut]
    panels = [outlined(grey, truth[cut], drawn_side=PICTURE_DRAWN_SIDE)] + [
        outlined(grey, mask[cut], marked=bad[cut], drawn_side=PICTURE_DRAWN_SIDE)
        for mask, bad in zip(made, wrong, strict=True)
    ]
    # A see-through gap between the three, whatever the page's colour.
    opaque = [np.dstack([p, np.full(p.shape[:2], 255, np.uint8)]) for p in panels]
    gap = np.zeros((opaque[0].shape[0], PICTURE_GAP, 4), np.uint8)
    return np.concatenate([opaque[0], gap, opaque[1], gap, opaque[2]], axis=1)


def train_model(config: Mapping[str, Any], role: str, say: Say) -> dict[str, Any]:
    """Train the built-in network of ``role`` further, compare the two and save it.

    Until the comparison is made the network is a draft, under the name of an unfinished
    file. ``say`` is told its path, for whoever ends the process to remove it.

    Raises `TrainingRefused` when there is nothing to train on, or no memory for it.

    Args:
        config: The experiment's config with the page's segmentation settings.
        role: One of ``ROLES``.
        say: Told what is going on: the phase, and how much of it is done.

    Returns:
        The record saved beside the model, with the model's path in the experiment.
    """
    from friendchip.io.tempnames import temp_path
    from friendchip.runners._helpers import save_json_atomic
    from friendchip.runners._helpers.cleanup import reached_through_link
    from friendchip.runners.segmentation import (
        _detect_gpu,
        _load_omnipose_model,
        _omnipose_eval_settings,
        _omnipose_model_record,
    )

    if role not in ROLES:
        raise TrainingRefused(f"{role!r} is nothing a model can be trained for.")
    root = Path(source_directory(config)).resolve()
    pairs = [p for p in list_pairs(root)[0] if role_of(p.channel) == role]
    if len(pairs) < MIN_CORRECTIONS:
        raise TrainingRefused(
            f"Training needs at least {MIN_CORRECTIONS} saved corrections of a "
            f"{role} channel, and there {'is' if len(pairs) == 1 else 'are'} "
            f"{len(pairs) or 'none'}. One is held out to test the model on."
        )
    folder = root / TRAINING_DIR_NAME / MODELS_DIR_NAME
    why = reached_through_link(root / TRAINING_DIR_NAME, folder)
    if why is not None:
        raise TrainingRefused(f"{folder} is {why}.")

    say({"phase": "read", "done": 0, "of": 0})
    learn, held, same_position = hold_out(pairs)
    examples = {}
    for pair in pairs:
        image, labels, links = read_pair(pair)
        examples[pair.directory, pair.stem] = _Example(
            pair, image, labels.astype(np.int32), links
        )
    learned_from = [examples[p.directory, p.stem] for p in learn]
    tested_on = [examples[p.directory, p.stem] for p in held]

    # As set on the page, whichever channels they apply to: a model is used only where
    # they apply. The stored images are from before the pre-smoothing for this reason.
    settings = _omnipose_eval_settings(config)
    sigma = settings["presmooth_sigma"]
    other_sigma = sum(
        p.record.get("omnipose", {}).get("presmooth_sigma", sigma) != sigma
        for p in pairs
    )
    start = ROLES[role][1]
    on_gpu = _detect_gpu()
    batch = _capped_batch(config, on_gpu=on_gpu)
    network = _load_omnipose_model(start, use_gpu=on_gpu)
    for n, example in enumerate(learned_from):
        raw = _segment([example.image], settings, network)[0]
        example.labels = _with_edge_cells(example.labels, raw)
        say({"phase": "read", "done": n + 1, "of": len(learned_from)})
    _release()
    steps = _fit(network, learned_from, sigma, batch, say)

    now = dt.datetime.now().astimezone()
    path = folder / f"{role}_omni_{now:%Y%m%d-%H%M%S}"
    draft = temp_path(path)
    say({"phase": "calibrate", "done": 0, "of": 0, "draft": str(draft)})
    try:
        _save_network(network, draft)
        del network
        _release()
        # Read back by the stage's loader: the network as trained cannot segment.
        network = _load_omnipose_model(str(draft), use_gpu=on_gpu)
        best = _calibrate(network, learned_from, settings, say)
        _save_network(network, draft)
        del network
        record = {
            "schema": _MODEL_SCHEMA,
            "role": role,
            "model": path.name,
            "model_sha256": _omnipose_model_record(str(draft)),
            "started_from": start,
            "saved_utc": now.astimezone(dt.UTC).isoformat(),
            "friendchip_version": __version__,
            "steps": steps,
            "learning_rate": LEARNING_RATE,
            "batch": batch,
            "best_threshold_as_trained": best,
            "on_gpu": on_gpu,
            "settings": settings,
            "trained_on": [_named(e) for e in learned_from],
            "held_out": [_named(e) for e in tested_on],
            "held_out_shares_position": same_position,
            "corrections_of_another_presmoothing": other_sigma,
        }
        record["comparison"], picture = _compare(
            config,
            settings,
            tested_on,
            {
                "built_in": lambda: _load_omnipose_model(start, use_gpu=on_gpu),
                "trained": lambda: _load_omnipose_model(str(draft), use_gpu=on_gpu),
            },
            say,
        )
        _save_picture(_picture_path(path), picture)
        # The model last: a record without one is not listed.
        save_json_atomic(_record_path(path), record)
        os.replace(draft, path)
    finally:
        draft.unlink(missing_ok=True)
        if not path.is_file():
            _picture_path(path).unlink(missing_ok=True)
    return _listed(root, path, record)


def _named(example: _Example) -> dict[str, Any]:
    pair = example.pair
    return {
        "position": pair.position,
        "channel": pair.channel,
        "frame": pair.frame,
        "saved_utc": pair.saved,
        "image_sha256": image_digest(example.image),
    }


def _release() -> None:
    from friendchip.webapp.segmentation_sidecar import _release_gpu_cache

    _release_gpu_cache()


# ---------------------------------------------------------------------------
# The trained models of an experiment
# ---------------------------------------------------------------------------


def _record_path(model: Path) -> Path:
    return model.with_name(f"{model.name}.json")


def _picture_path(model: Path) -> Path:
    return model.with_name(f"{model.name}.png")


def _save_picture(path: Path, picture: np.ndarray) -> None:
    import cv2

    from friendchip.io.tempnames import temp_path

    ok, png = cv2.imencode(".png", picture)
    if not ok:
        raise RuntimeError("the picture of the held-out frame could not be drawn")
    partial = temp_path(path)
    partial.write_bytes(png.tobytes())
    os.replace(partial, path)


def model_picture(root: Path, model: str) -> str | None:
    """The picture kept beside a model, as a PNG data URL; None without one.

    Args:
        root: The experiment folder.
        model: The model's path in the experiment, as `list_models` gives it. It is
            compared with those, never made into a path.
    """
    import base64

    for listed in list_models(root):
        if listed["path"] == model and listed["picture"]:
            png = _picture_path(root / listed["path"]).read_bytes()
            return "data:image/png;base64," + base64.b64encode(png).decode()
    return None


def _listed(root: Path, model: Path, record: Mapping[str, Any]) -> dict[str, Any]:
    """What the page shows of a model."""
    return {
        "path": model.relative_to(root).as_posix(),
        "role": record["role"],
        "startedFrom": record["started_from"],
        "saved": record["saved_utc"],
        "trainedOn": len(record["trained_on"]),
        "channels": sorted(
            {e["channel"] for e in (*record["trained_on"], *record["held_out"])}
        ),
        "picture": _picture_path(model).is_file(),
        "heldOut": [
            {k: e[k] for k in ("position", "channel", "frame")}
            for e in record["held_out"]
        ],
        "sharesPosition": record["held_out_shares_position"],
        "otherPresmoothing": record["corrections_of_another_presmoothing"],
        "comparison": record["comparison"],
    }


def list_models(root: Path) -> list[dict[str, Any]]:
    """The trained models of an experiment that have their record, the newest first.

    Args:
        root: The experiment folder.
    """
    models = []
    for path in (root / TRAINING_DIR_NAME / MODELS_DIR_NAME).glob("*.json"):
        model = path.with_suffix("")
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            record = json.loads(path.read_text(encoding="utf-8"))
            if model.is_file() and record["role"] in ROLES:
                models.append(_listed(root, model, record))
    return sorted(models, key=lambda m: m["saved"], reverse=True)


# ---------------------------------------------------------------------------
# The webapp's end
# ---------------------------------------------------------------------------


@dataclass
class ModelTraining:
    """The one training of a webapp: started, followed and stopped from the page."""

    sidecar: SegmentationSidecar
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _thread: threading.Thread | None = None
    _root: Path | None = None
    _status: dict[str, Any] = field(default_factory=lambda: {"state": "idle"})
    _stopping: bool = False

    @property
    def running(self) -> bool:
        """Whether a training runs, of this experiment or of one opened earlier."""
        return self._thread is not None and self._thread.is_alive()

    def status(self, root: Path) -> dict[str, Any]:
        """The state, what is being done and how far it is, for the page.

        Args:
            root: The open experiment. A finished training of another one is not
                shown; a running one is, as ``elsewhere``.
        """
        with self._lock:
            if self._root == root:
                return dict(self._status)
            if self.running:
                return {"state": "elsewhere", "folder": str(self._root)}
            return {"state": "idle"}

    def start(
        self, config: Mapping[str, Any], role: str, segmentation: Mapping[str, Any]
    ) -> bool:
        """Start a training; False when one is running.

        Args:
            config: The open config.
            role: One of ``ROLES``.
            segmentation: The page's segmentation settings.
        """
        with self._lock:
            if self.running:
                return False
            self._root = Path(source_directory(config)).resolve()
            self._stopping = False
            self._status = {
                "state": "running",
                "role": role,
                "phase": "start",
                "done": 0,
                "of": 0,
            }
            self._thread = threading.Thread(
                target=self._run,
                args=(dict(config), {"role": role, "segmentation": dict(segmentation)}),
                name="model-training",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self) -> None:
        """End a running training. Nothing of it is saved."""
        with self._lock:
            if not self.running:
                return
            self._stopping = True
        self.sidecar.stop()

    def _run(self, config: Mapping[str, Any], request: Mapping[str, Any]) -> None:
        from friendchip.webapp.busy import webapp_busy

        def follow_it(said: Mapping[str, Any]) -> None:
            if self._stopping:  # pressed before there was a sidecar to stop
                raise TrainingRefused("stopped")
            with self._lock:
                self._status.update(said)

        try:
            # A live run to the run guard for as long as it trains.
            with webapp_busy("segmentation model training"):
                model = self.sidecar.train(config, request, follow_it)
            ended = {"state": "done", "model": model}
        except Exception as exc:  # noqa: BLE001 - boundary
            if not self._stopping:
                logger.warning("the training ended without a model: %s", exc)
            ended = {"state": "failed", "error": str(exc)}
        with self._lock:
            self._status = {"state": "stopped"} if self._stopping else ended
