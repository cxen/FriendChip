"""The one output-path guard for the read-only measurement scripts.

A script that READS an experiment writes its results somewhere else, never into the
data it measures. `measure_jump_gate.py` enforced that and `measure_split_settling.py`
only promised it, overwriting three fixed CSV names in whatever --out named — the
experiment root included. Both now call this BEFORE creating anything.

Paths are compared after resolving symlinks, so an alias of the experiment (or of a
directory inside it) is refused the same as the real path; --out need not exist yet.
"""

from __future__ import annotations

from pathlib import Path


def out_inside_experiment(experiment: Path, out: Path) -> str | None:
    """Why ``out`` may not be used, or None when it is outside ``experiment``."""
    exp = Path(experiment).expanduser().resolve()
    dest = Path(out).expanduser().resolve()
    if dest == exp or exp in dest.parents:
        return (
            f"--out {out} is inside the experiment {experiment}; a measurement "
            "script writes nowhere under the tree it reads: point --out at a "
            "directory outside it"
        )
    return None
