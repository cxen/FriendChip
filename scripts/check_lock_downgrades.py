#!/usr/bin/env python
"""Report packages whose version moved BACKWARDS in pixi.lock.

Why this exists
---------------
``pixi update`` can silently downgrade a package and print nothing that looks wrong.
Measured 2026-07-30: marimo went **0.23.15 -> 0.23.4**, eleven releases backwards, from an
unconstrained ``marimo = "*"``. The mechanism is general to any environment mixing conda and
pypi sources of one dependency tree: pixi resolves **conda first** and hands the pypi solver
those versions as fixed facts, so a conda-side bump (here ``python-lsp-server`` -> ``jedi
0.20.0``) can make a pypi package's constraint unsatisfiable, and the solver answers by
choosing an *older* release of that package rather than reporting a conflict.

Neither ``pixi list`` nor the update summary flags a downgrade as unusual — both just show the
new number — so the regression is invisible unless you diff the two versions of the lock.

Why it compares per (environment, platform, name)
-------------------------------------------------
This script used to pool every environment and platform under one package name and compare the
**maximum** version on each side. That is blind to the common shape here, because the three
environments are deliberately different: a package can move backwards in ONE of them while
another still holds the higher version, leaving the maximum unchanged.

Measured 2026-08-22: a real ``pixi update`` moved ``hdf5`` 2.2.0 -> 1.14.6 on
``tracking``/``osx-arm64`` — dragging h5py to the matching build — while ``omnipose``,
``default`` and ``tracking``/``linux-64`` stayed on 2.2.0. The maximum was 2.2.0 before and
after, so this script reported "No downgrades" and it took a hand-written per-(env, platform)
diff to see it at all. The marimo case above was only ever caught because marimo existed in
exactly one environment, so the pooled maximum happened to move with it.

So the lock's ``environments:`` block is parsed with its structure intact, and each downgrade is
reported with the environment and platform it happened in — "hdf5 downgraded" and "hdf5
downgraded on macOS only" call for different decisions. The trailing top-level ``packages:``
block is metadata for the union of all environments and is deliberately NOT scanned; it cannot
say which environment holds what.

Usage
-----
    python scripts/check_lock_downgrades.py                 # working tree vs git HEAD
    python scripts/check_lock_downgrades.py --base <rev>    # vs another revision
    python scripts/check_lock_downgrades.py --old a.lock --new b.lock

Exit status is 1 if any downgrade is found, so it can gate a commit. Version comparison is
PEP 440 where the strings parse and a numeric-tuple fallback otherwise, so pre-release and
epoch suffixes are handled rather than string-compared.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# One lock entry looks like `- conda: https://.../jedi-0.19.2-pyhd8ed1ab_1.conda` or
# `- pypi: https://.../marimo-0.23.15-py3-none-any.whl`. Capture name and version from the
# filename, which is the only place the lock states them for every entry.
_CONDA = re.compile(r"/(?P<name>[A-Za-z0-9_.\-]+?)-(?P<ver>[0-9][^-/]*)-[^-/]*\.(?:conda|tar\.bz2)")
_WHEEL = re.compile(r"/(?P<name>[A-Za-z0-9_.\-]+?)-(?P<ver>[0-9][^-/]*?)(?:-[^-/]*){2,4}\.whl")
_SDIST = re.compile(r"/(?P<name>[A-Za-z0-9_.\-]+?)-(?P<ver>[0-9][^-/]*?)\.tar\.gz")

# Structure of the block we care about, by indentation:
#
#     environments:
#       bioio:                  <- 2 spaces: environment name
#         packages:             <- 4 spaces
#           linux-64:           <- 6 spaces: platform
#           - conda: https://…  <- 6 spaces: entry
#     packages:                 <- column 0 again: the global metadata list, NOT scanned
_ENV_NAME = re.compile(r"^  (?P<name>[^\s:][^:]*):\s*$")
_SUBKEY = re.compile(r"^    (?P<name>[^\s:][^:]*):\s*$")
_PLATFORM = re.compile(r"^      (?P<name>[^\s:][^:]*):\s*$")

# (environment, platform) -> {package name: version}
LockIndex = dict[tuple[str, str], dict[str, str]]


def _norm(name: str) -> str:
    """PyPI/conda spell the same project both ways (bioio_base vs bioio-base)."""
    return name.lower().replace("_", "-")


def _entry(line: str) -> tuple[str, str] | None:
    """(name, version) for a `- conda:`/`- pypi:` entry, or None if it is not one."""
    stripped = line.strip()
    if not (stripped.startswith("- conda:") or stripped.startswith("- pypi:")):
        return None
    for pattern in (_CONDA, _WHEEL, _SDIST):
        m = pattern.search(stripped)
        if m:
            return _norm(m.group("name")), m.group("ver")
    return None  # e.g. `- pypi: ./` — the editable local package has no version in the lock


def parse_lock(text: str) -> LockIndex:
    """(environment, platform) -> {name: version}, from the lock's ``environments:`` block.

    Keeping the environment and platform is the whole point — see the module docstring. A name
    appearing twice within one (env, platform) keeps the higher version, which should not happen
    but must not silently pick by file order if it ever does.
    """
    found: LockIndex = {}
    in_environments = False
    env: str | None = None
    in_packages = False
    platform: str | None = None

    for raw in text.splitlines():
        if raw and not raw[0].isspace():  # a top-level key ends the environments block
            in_environments = raw.startswith("environments:")
            env = platform = None
            in_packages = False
            continue
        if not in_environments:
            continue

        m = _ENV_NAME.match(raw)
        if m:
            env, platform, in_packages = m.group("name").strip(), None, False
            continue

        m = _SUBKEY.match(raw)
        if m:  # channels: / indexes: / options: / packages:
            in_packages = m.group("name").strip() == "packages"
            platform = None
            continue

        if not in_packages or env is None:
            continue

        m = _PLATFORM.match(raw)
        if m:
            platform = m.group("name").strip()
            continue

        if platform is None:
            continue
        parsed = _entry(raw)
        if parsed is None:
            continue
        name, version = parsed
        bucket = found.setdefault((env, platform), {})
        current = bucket.get(name)
        if current is None or _key(version) > _key(current):
            bucket[name] = version
    return found


def _key(version: str):
    """Sortable key: PEP 440 when available, else a numeric tuple."""
    try:
        from packaging.version import Version

        return (0, Version(version))
    except Exception:  # noqa: BLE001 - besteffort: fall back to a numeric tuple
        parts = re.findall(r"\d+", version)
        return (1, tuple(int(p) for p in parts[:6]))


#: Environments whose moves are never a finding, with the reason. Nothing runs in the
#: feature-less `default` environment — every task lives under a feature — and its python
#: is unpinned BY DESIGN: python is pinned per feature (3.11 for omnipose, 3.14 elsewhere),
#: and a pin in the default feature would combine with those and fail the solve. So the
#: solver may pick any interpreter there, and did (3.14t -> 3.12 on 2026-09-13).
SKIPPED_ENVIRONMENTS: dict[str, str] = {
    "default": "feature-less environment: nothing runs in it and its python is unpinned "
    "by design (per-feature pins would conflict), so the solver may pick any interpreter",
}

#: A backwards move someone has LOOKED AT and accepted, keyed on the exact new version:
#: (environment, platform, name, new_version) -> (reason, topic), the topic naming the
#: decision with its tracker id in a parenthetical. The key includes the
#: version so the next move re-opens the question, and an entry the lock no longer matches
#: is reported as STALE and fails the check — an acceptance cannot rot into a blanket one.
ACCEPTED_DOWNGRADES: dict[tuple[str, str, str, str], tuple[str, str]] = {
    ("omnipose", "linux-64", "libcurand", "10.3.0.86"): (
        "CUDA 11.8's own copy; the newer one belonged to CUDA 13 and needed its driver",
        "the NVIDIA driver floor",
    ),
    ("omnipose", "linux-64", "libcufile", "1.4.0.31"): (
        "CUDA 11.8's own copy; the newer one belonged to CUDA 13 and needed its driver",
        "the NVIDIA driver floor",
    ),
}


def triage(
    downgrades: list[tuple[str, str, str, str, str]], new: LockIndex
) -> tuple[list[tuple[str, str, str, str, str]], list[tuple[str, str, str, str, str, str]], list[str]]:
    """Split findings into (open, accepted, stale-acceptances).

    An accepted entry matches only its exact (env, platform, name, new_version); one whose
    version is no longer what the lock holds is STALE, and stale is a failure — the
    situation it described has changed and someone must look again.
    """
    open_, accepted = [], []
    for env, platform, name, o, n in downgrades:
        if env in SKIPPED_ENVIRONMENTS:
            continue
        reason = ACCEPTED_DOWNGRADES.get((env, platform, name, n))
        if reason:
            accepted.append((env, platform, name, o, n, reason[0]))
        else:
            open_.append((env, platform, name, o, n))
    stale = []
    for (env, platform, name, version), (_, topic) in ACCEPTED_DOWNGRADES.items():
        held = new.get((env, platform), {}).get(name)
        if held != version:
            stale.append(
                f"{env}/{platform} {name}: accepted at {version} for {topic}, but the lock holds "
                f"{held or 'nothing'} — update or remove the entry"
            )
    return open_, accepted, stale


def compare(old: LockIndex, new: LockIndex) -> list[tuple[str, str, str, str, str]]:
    """Return (environment, platform, name, old_version, new_version) for every backwards move.

    A package that disappears from an (env, platform) — or a whole environment that does — is
    not a downgrade, and is often intentional.
    """
    downgrades = []
    for scope, old_pkgs in old.items():
        new_pkgs = new.get(scope)
        if not new_pkgs:
            continue
        for name, o in old_pkgs.items():
            n = new_pkgs.get(name)
            if n is None or o == n:
                continue
            try:
                if _key(n) < _key(o):
                    downgrades.append((scope[0], scope[1], name, o, n))
            except TypeError:
                continue  # incomparable keys (mixed fallback/PEP440) — don't guess
    return sorted(downgrades)


def _describe(index: LockIndex) -> str:
    entries = sum(len(pkgs) for pkgs in index.values())
    names = len({name for pkgs in index.values() for name in pkgs})
    return f"{entries} entries / {names} distinct packages across {len(index)} env-platform pairs"


class LockUnreadable(ValueError):
    """The lock parsed to no packages: evidence unavailable, not "nothing to report"."""


def parse_lock_or_refuse(text: str, label: str = "pixi.lock") -> LockIndex:
    """`parse_lock`, refusing an empty result.

    An empty, truncated or re-formatted lock parses to ``{}``, and every check built on
    that index then finds nothing — which prints exactly like a clean lock. Both checkers
    go through here so that "I could not read it" is an error in both.
    """
    index = parse_lock(text)
    if not index or not any(index.values()):
        raise LockUnreadable(
            f"parsed no packages from {label} — is it empty, truncated, or has the "
            "lock format changed?"
        )
    return index


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="HEAD", help="git revision to compare against (default: HEAD)")
    ap.add_argument("--old", type=Path, help="explicit old lock file (skips git)")
    ap.add_argument("--new", type=Path, help="explicit new lock file (default: ./pixi.lock)")
    args = ap.parse_args()

    new_path = args.new or Path("pixi.lock")
    if not new_path.exists():
        print(f"error: {new_path} not found", file=sys.stderr)
        return 2
    new_text = new_path.read_text(encoding="utf-8")

    if args.old:
        old_text = args.old.read_text(encoding="utf-8")
        label = str(args.old)
    else:
        try:
            old_text = subprocess.check_output(
                ["git", "show", f"{args.base}:pixi.lock"], text=True, stderr=subprocess.DEVNULL
            )
        except subprocess.CalledProcessError:
            print(f"error: could not read pixi.lock at {args.base}", file=sys.stderr)
            return 2
        label = args.base

    try:
        old = parse_lock_or_refuse(old_text, label)
        new = parse_lock_or_refuse(new_text, str(new_path))
    except LockUnreadable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    downgrades, accepted, stale = triage(compare(old, new), new)
    print(f"Compared {label} ({_describe(old)})")
    print(f"     against {new_path} ({_describe(new)}).")
    if SKIPPED_ENVIRONMENTS:
        print("Skipped environment(s): " + ", ".join(sorted(SKIPPED_ENVIRONMENTS)))
    for env, platform, name, o, n, reason in accepted:
        print(f"Accepted: {env}/{platform} {name} {o} -> {n} — {reason}")
    for line in stale:
        print(f"STALE acceptance: {line}")
    if not downgrades:
        print("No downgrades." if not stale else "No open downgrades, but a stale acceptance.")
        return 1 if stale else 0

    width = max(len(name) for _, _, name, _, _ in downgrades)
    print(f"\n{len(downgrades)} package(s) moved BACKWARDS:\n")
    scope = None
    for env, platform, name, o, n in downgrades:
        if (env, platform) != scope:
            scope = (env, platform)
            print(f"  {env} / {platform}")
        print(f"    {name:<{width}}  {o}  ->  {n}")
    print(
        "\nA downgrade is usually a constraint conflict resolved silently, not an intent.\n"
        "If it is a pypi package, check whether a CONDA dependency pinned something it caps —\n"
        "pixi resolves conda first, so the fix belongs on the conda side.\n"
        "If it moved in ONE environment or platform only, the constraint is local to that\n"
        "environment's own dependencies — diff its solve rather than the whole lock."
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
