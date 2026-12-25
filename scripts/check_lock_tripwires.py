#!/usr/bin/env python
"""Fail when a KNOWN future incompatibility becomes real in ``pixi.lock``.

Why this exists
---------------
Some breakages are known long before they can happen: a library already calls an
argument its dependency has deprecated, upstream has already fixed it on master,
and the only thing standing between here and a hard failure is a release that has
not been cut. The correct action is usually *wait*, because the pin that would
prevent it costs a three-environment lock re-solve — and a re-solve is exactly the
operation that can silently DOWNGRADE a pypi package.

The problem is what "wait" is implemented as. It is a sentence in an issue saying
"before any update that could cross X, check whether Y has shipped a fix" — that
is, a check that depends on somebody remembering, at the one moment they are busy
doing something else. This repo keeps engineering that failure mode away
everywhere else; this script does it here.

Each tripwire names the two packages, the version at which the incompatibility
becomes REAL, and the version at which it is time to ACT (normally one minor
release earlier, so the ceiling can be added before the update that would cross
it). It reads the lock, so it answers about what is actually installed rather than
what anyone believes.

The same script holds the lock to the DRIVER FLOOR. A conda package can ask
for a minimum CUDA level (``__cuda >=13``), and pixi then refuses the whole environment on
any older NVIDIA driver. A solve takes such a build unasked, and the machine that solved
it, with its new driver, never shows it: six releases promised a driver they refused.
``CUDA_FLOOR`` is the CUDA level of the oldest driver the install page promises.

WHERE THE CEILING GOES, when one is finally needed: on the **conda** side, in the
matching ``[feature.<env>.dependencies]`` block. Constraining the pypi side turns
a silent downgrade into a hard solve error, because conda resolves first and
hands pypi fixed versions.

Usage
-----
    python scripts/check_lock_tripwires.py            # ./pixi.lock
    python scripts/check_lock_tripwires.py --lock p   # an explicit lock

Exit status is 1 if any tripwire has FIRED (the breakage is real in this lock) or a
linux-64 package refuses a driver at the floor, 0 otherwise — a tripwire that is merely ARMED (time to act) warns and passes, because
it is a decision to make, not a broken tree.
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_lock_downgrades import (
    _ENV_NAME,
    _PLATFORM,
    LockUnreadable,
    _key,
    _norm,
    parse_lock_or_refuse,
)

#: The CUDA level of the oldest NVIDIA driver FriendChip supports on Linux: 12.2 is driver
#: 535, the number wiki/Getting-Started.md gives (a test ties the two). No locked linux-64
#: package may ask for more. What holds it there is ffmpeg: see pixi.toml.
CUDA_FLOOR = "12.2"

#: The platform the floor applies to: the only one with NVIDIA drivers.
CUDA_PLATFORM = "linux-64"


@dataclass(frozen=True)
class Tripwire:
    """One known-future incompatibility, expressed against the lock.

    ``holder`` is the package carrying the defect; it is safe once it reaches
    ``fixed_in``. ``trigger`` is the dependency whose release makes the defect
    bite: ``breaks_at`` is where it becomes a hard failure, ``act_at`` where the
    ceiling should go in (normally the preceding minor, so there is a release of
    warning rather than a broken tree).
    """

    holder: str
    fixed_in: str
    trigger: str
    act_at: str
    breaks_at: str
    what: str
    reference: str


TRIPWIRES: tuple[Tripwire, ...] = (
    Tripwire(
        holder="seaborn",
        fixed_in="0.14",
        trigger="matplotlib-base",
        act_at="3.12",
        breaks_at="3.13",
        what=(
            "seaborn's boxplot passes `vert=` to `ax.bxp`, deprecated in matplotlib "
            "3.11 and REMOVED in 3.13, where the call raises rather than warns. "
            "`sns.boxplot` is how this repo draws every grouped growth-rate figure, "
            "so crossing 3.13 does not degrade one plot — it takes out the box-plot "
            "family across growth_significance, growth_model, single_cell_analysis "
            "and the sibling growth_* runners at once. The fix is already on seaborn "
            "master (it branches on the matplotlib version and passes `orientation` "
            "from 3.10 on); only a RELEASE is missing, which is why the action here "
            "is to watch rather than to pin."
        ),
        reference="seaborn box plots on matplotlib 3.13",
    ),
)


def _at_least(version: str, threshold: str) -> bool:
    try:
        return _key(version) >= _key(threshold)
    except TypeError:
        return False  # incomparable — do not guess a breakage into existence


def _below(version: str, threshold: str) -> bool:
    try:
        return _key(version) < _key(threshold)
    except TypeError:
        return False


def _lookup(pkgs: dict[str, str], name: str) -> str | None:
    """Version of *name*, tolerating conda's ``-base`` split.

    conda-forge ships several projects as a metapackage plus a ``<name>-base``
    carrying the actual code (``seaborn``/``seaborn-base``,
    ``matplotlib``/``matplotlib-base``). Which of the two appears in a given lock
    is a packaging detail, not a fact about the environment, so a tripwire that
    matched only one spelling would answer correctly today and go silent the moment
    the other one is what got solved — the worst failure mode for a guard whose
    whole job is to speak up once, years later.
    """
    for candidate in (name, f"{name}-base", name.removesuffix("-base")):
        version = pkgs.get(candidate)
        if version is not None:
            return version
    return None


def check(lock_text: str, label: str = "pixi.lock") -> tuple[list[str], list[str]]:
    """Return (fired, armed) message lists for the lock's environments.

    Raises :class:`LockUnreadable` when the lock yields no packages: a lock that could
    not be read must not report "No tripwires armed". A READABLE lock
    missing a wire's packages is different, and stays silent.
    """
    index = parse_lock_or_refuse(lock_text, label)
    fired: list[str] = []
    armed: list[str] = []
    for wire in TRIPWIRES:
        holder, trigger = _norm(wire.holder), _norm(wire.trigger)
        for (env, platform), pkgs in sorted(index.items()):
            hv, tv = _lookup(pkgs, holder), _lookup(pkgs, trigger)
            if hv is None or tv is None:
                continue  # not both present here — nothing this wire can say
            if not _below(hv, wire.fixed_in):
                continue  # the holder shipped its fix; this wire is spent
            where = f"{env}/{platform}"
            if _at_least(tv, wire.breaks_at):
                fired.append(
                    f"FIRED  {where}: {wire.holder} {hv} with {wire.trigger} {tv} "
                    f"(>= {wire.breaks_at}) — {wire.what} [{wire.reference}]"
                )
            elif _at_least(tv, wire.act_at):
                armed.append(
                    f"ARMED  {where}: {wire.holder} {hv} with {wire.trigger} {tv} "
                    f"(>= {wire.act_at}; breaks at {wire.breaks_at}). Add the ceiling "
                    f"`{wire.trigger} <{wire.breaks_at}` on the CONDA side now, unless "
                    f"{wire.holder} >= {wire.fixed_in} can be taken instead. "
                    f"[{wire.reference}]"
                )
    return fired, armed


def _cuda_specs(lock_text: str) -> dict[str, list[str]]:
    """URL -> its ``__cuda`` version specs ("" for a bare one), for every conda package.

    From the lock's top-level ``packages:`` list, the only place the requirements are
    written. A limit under ``constrains`` counts as much as one under ``depends``: it
    applies on every machine that has a driver.
    """
    specs: dict[str, list[str]] = {}
    url: str | None = None
    for line in lock_text.splitlines():
        if line.startswith("- "):
            url = line.removeprefix("- conda:").strip() if line.startswith("- conda:") else None
            if url is not None:
                specs[url] = []
        elif url is not None:
            m = re.match(r"^  - ['\"]?__cuda(?![\w-])(?P<spec>[^'\"]*)", line)
            if m:
                specs[url].append(m.group("spec").strip())
    return specs


def _conda_urls(lock_text: str, platform: str) -> dict[str, set[str]]:
    """URL -> the environments that install it on *platform*."""
    held: dict[str, set[str]] = {}
    env = where = None
    for line in lock_text.splitlines():
        if line and not line[0].isspace():
            env = where = None
        elif m := _ENV_NAME.match(line):
            env, where = m.group("name").strip(), None
        elif m := _PLATFORM.match(line):
            where = m.group("name").strip()
        elif env and where == platform and line.startswith("      - conda:"):
            held.setdefault(line.partition("- conda:")[2].strip(), set()).add(env)
    return held


def _admits(spec: str, version: str) -> bool:
    """Whether a conda version spec accepts *version*; False for one it cannot read."""

    def clause(text: str) -> bool:
        m = re.fullmatch(r"(>=|<=|==|!=|>|<|=)?\s*(\d+(?:\.\d+)*)(\.?\*)?", text.strip())
        if m is None:
            return False
        op, bound, star = m.groups()
        have, want = _key(version), _key(bound)
        if star or op == "=":
            prefix = f"{version}.".startswith(f"{bound}.")
            if op in (None, "=", "=="):
                return prefix
            if op == "!=":
                return not prefix
        return {
            ">=": have >= want,
            "<=": have <= want,
            ">": have > want,
            "<": have < want,
            "!=": have != want,
        }.get(op or "==", have == want)

    if spec in ("", "*"):
        return True
    return any(all(clause(c) for c in either.split(",")) for either in spec.split("|"))


def check_cuda_floor(lock_text: str, label: str = "pixi.lock", floor: str = CUDA_FLOOR) -> list[str]:
    """One message per locked linux-64 package that refuses a driver offering CUDA *floor*.

    Raises :class:`LockUnreadable` when an installed package has no record in the lock's
    ``packages:`` list: its requirement was not read, which is not "it has none".
    """
    parse_lock_or_refuse(lock_text, label)
    specs = _cuda_specs(lock_text)
    refused = []
    for url, envs in sorted(_conda_urls(lock_text, CUDA_PLATFORM).items()):
        name = url.rsplit("/", 1)[-1]
        if url not in specs:
            raise LockUnreadable(
                f"{label} installs {name} but holds no record of it, so its CUDA "
                "requirement is unknown — is it truncated, or has the lock format changed?"
            )
        for spec in specs[url]:
            if not _admits(spec, floor):
                refused.append(
                    f"DRIVER  {', '.join(sorted(envs))}/{CUDA_PLATFORM}: {name} needs "
                    f"`__cuda {spec}`, above the supported floor of {floor}: pixi refuses "
                    "to start on the oldest driver the install page promises. Hold it "
                    "back on the CONDA side in pixi.toml."
                )
    return refused


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--lock", type=Path, default=Path("pixi.lock"))
    args = ap.parse_args(argv)

    if not args.lock.exists():
        print(f"error: {args.lock} not found", file=sys.stderr)
        return 2

    try:
        text = args.lock.read_text(encoding="utf-8")
        fired, armed = check(text, str(args.lock))
        refused = check_cuda_floor(text, str(args.lock))
    except LockUnreadable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for line in [*fired, *refused]:
        print(line, file=sys.stderr)
    for line in armed:
        print(line)
    if fired:
        print(f"\n{len(fired)} tripwire(s) FIRED — this lock is broken.", file=sys.stderr)
    if refused:
        print(
            f"\n{len(refused)} package(s) need a newer NVIDIA driver than documented.",
            file=sys.stderr,
        )
    if fired or refused:
        return 1
    print(f"Every {CUDA_PLATFORM} package accepts a driver at CUDA {CUDA_FLOOR}.")
    if armed:
        print(f"\n{len(armed)} tripwire(s) armed — act before the next update crosses it.")
        return 0
    print(f"No tripwires armed ({len(TRIPWIRES)} watched).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
