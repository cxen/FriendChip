"""Experiment factors — the generic per-position treatment axes.

Phase F1 of the experiment-factors plan. Every growth analysis groups
positions by one per-position quantity, and that quantity used to be hardwired
to be *numeric* and *named* ``Cm``::

    mapping[str(int(row.Pos))] = float(row.Cm)     # non-numeric → silently dropped

That collapses any experiment whose variable is not a dose of the drug into
a single degenerate group, without saying so. This module replaces the four
near-duplicate loaders with one resolver over a generic factor model:

    a position carries an arbitrary set of named FACTORS; an analysis asks for a
    ROLE (``group_by`` / ``dose``) and config binds a factor to
    it.

``Cm`` stops being special — it is one numeric factor that happens to be bound
to ``dose`` in most experiments.

**Resolving factors reads files and writes none**: the module's two writers,
`write_profile` and `write_cell_identity`, are called by a stage.

Inputs, in precedence order
---------------------------
``Metadata.txt``          the sample sheet; ``;`` or ``,`` delimited
``samples.csv``           accepted alias, same format, read only when
                          ``Metadata.txt`` is absent

There is no fallback to ``cm_concentrations.csv`` (decision 2026-08-01): it is
an output of this pipeline, so an experiment with no sample sheet gets a
warning, never factors read from that file.

``Metadata.txt`` carries **two schemas**, told apart by their header row
(``_looks_legacy``): the legacy one (``Position;Sample;Treatment;Carbon``, with
``Cm``/``Condition`` parsed out of ``Treatment``) and the current one
(``Position;Species;Culture;Medium;Carbon;Antibiotic;Antibiotic_uM;Replicate``,
every column a factor under its own name). They need separate readers, not just
separate names: a legacy ``Treatment`` reads ``"Prot + Aux | Cm 0 μM"``, which
the current parser would split on ``" + "`` into two bogus per-channel values.

plus ``strains.csv`` (strain properties, joined by opaque label) and the config's
``positions.mark_and_find_groups_detected`` (→ the ``Group`` factor).

Sheet conventions
-----------------
* one row per position, always — a ``(position, channel)`` fact is packed into a
  single row and expanded in memory, never onto extra rows
* packed values separate on ``" + "`` (space-plus-space), NOT bare ``+``:
  ``ICH-M9+2XGlu+2XTE+2XVit`` and ``StrainA+StrainB`` are real values here
* the chamber's shared environment (``SHARED_ENVIRONMENT_COLUMNS``: medium, carbon,
  drug and its dose, replicate, …) is never packed — ``" + "`` there is part of
  the name (``ICH [Difco]-M9 + 0.01XTE + 0.01XVit``)
* ``<Quantity>`` / ``<Quantity>_<unit>`` name a quantity and its magnitude;
  a bare-unit header takes its quantity from the preceding column
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import numbers
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, NamedTuple

from friendchip.config.store import save_text_atomic
from friendchip.io.names import parse_position_index, position_name

from .scope import (
    ANALYSIS_DIR_NAME,
    ConfigRefusedError,
    _parse_position_index,
    _section,
    _tiff_root,
    chamber_labels,
    chambered_images,
    display_position_list,
    logger,
    position_numbers,
    shown_chamber_refusal,
    source_position,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SAMPLE_SHEET_NAMES = ("Metadata.txt", "samples.csv")
STRAINS_FILENAME = "strains.csv"
FACTORS_PROFILE = "factors.json"
#: The identity record: what the sample
#: sheet says each (position, channel) IS — strain, Culture word, folded role,
#: and the colour/label the pipeline draws it with — written once beside
#: `factors.json` so readers that cannot import FriendChip (the notebooks, the
#: warehouse) read the door's answer instead of re-parsing the sheet.
CELL_IDENTITY_RECORD = "cell_identity.json"

#: Packed multi-channel values separate on this, and only this. A bare "+" is a
#: legitimate character inside medium and strain-pair names in this project.
PACK_SEP = " + "

#: Columns that describe the chamber, not a strain: both strains in one chamber
#: share its medium, carbon source, drug and replicate, so these are position-level
#: by construction and a ``" + "`` inside them is part of the value
#: (``ICH [Difco]-M9 + 0.01XTE + 0.01XVit``), never a pack. Matched on the factor
#: name's stem, so a dose column (``Antibiotic_uM``) follows its quantity. Any other
#: column keeps the packing rules.
SHARED_ENVIRONMENT_COLUMNS = frozenset({
    "medium", "carbon", "antibiotic", "inducer", "temperature", "replicate", "date",
})


def _is_shared_environment(name: str) -> bool:
    """Whether a factor names the chamber's shared environment (never packed)."""
    return name.strip().lower().split("_", 1)[0] in SHARED_ENVIRONMENT_COLUMNS


#: A header that is exactly one of these is a magnitude column; its quantity
#: name comes from the preceding column (§3.4). "u" normalises to "µ".
KNOWN_UNITS = {
    "um": "µM", "µm": "µM", "mm": "mM", "nm": "nM", "m": "M",
    "ug_ml": "µg/mL", "µg_ml": "µg/mL", "mg_ml": "mg/mL", "ng_ml": "ng/mL",
    "c": "°C", "k": "K", "min": "min", "h": "h", "s": "s", "percent": "%",
}

#: The legacy schema's own columns. Their presence is what tells the two
#: schemas apart — both live in ``Metadata.txt`` and are both ``;``-delimited,
#: so the header row is the only discriminator (§3.5).
_LEGACY_COLUMNS = {"sample", "treatment"}

#: ``group_by_2`` and ``order`` were retired: nothing read either. An
#: older ``factors.json`` still carries ``group_by_2: null`` under ``roles``; every
#: reader looks a role up by name, so the extra key is ignored.
ROLE_NAMES = ("group_by", "dose")

#: Role VALUES that are not factor names. `""`/absent means the same as `AUTO`:
#: the two used to be distinct only by accident, and while `""` meant BOTH "never
#: set" and "deliberately pooled" nothing could tell a defect from a choice —
#: which is how the 2025-05-29 experiment came to carry a real four-level dose axis its config
#: did not bind, and how a rerun would have replaced that comparison with a
#: single pooled group at rc=0. `POOLED` is the declaration that
#: says pooling is intended; only it silences the resolver.
AUTO = "auto"
POOLED = "none"

#: What setting a role to `POOLED` does, per role, worded for a user: on
#: `group_by` it pools every level into one group, on `dose` it pools nothing and
#: only switches the dose-response views off. The resolver's warnings
#: and the reanalyse pre-flight both read this, so the two cannot drift.
ROLE_NONE_MEANS = {
    "group_by": "to pool deliberately",
    "dose": "to turn dose-response off (the grouping is unaffected)",
}

#: Columns that describe the experiment's STRUCTURE rather than a treatment.
#: They rank below declared treatment columns as `auto` candidates — see
#: ``_varying_by_tier``. `Replicate` varies in every current-schema experiment in
#: this lab, so leaving it in the treatment tier made `len(varying) == 1` never
#: true and `auto` refuse as ambiguous on all seven of them. Demoted as a
#: CANDIDATE only: an explicit `group_by: Replicate` still binds, because
#: grouping by replicate is a legitimate reproducibility question.
BLOCKING_FACTOR_NAMES = {
    "replicate", "replicates", "rep", "biological_replicate", "technical_replicate",
}


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Factor:
    """One named experimental axis.

    ``values`` is keyed by position number. ``per_channel`` is populated only
    when the sheet packed a per-channel fact into one row; it is keyed by
    ``(position, channel)`` and takes precedence for a channel-aware consumer.
    """

    name: str
    values: dict[int, Any]
    numeric: bool = False
    unit: str | None = None
    per_channel: dict[tuple[int, str], Any] = field(default_factory=dict)
    source: str = "sheet"

    @property
    def levels(self) -> list[Any]:
        """Distinct values, ascending for numeric and alphabetical otherwise."""
        seen = [v for v in self.values.values() if not _is_missing(v)]
        uniq = list(dict.fromkeys(seen))
        try:
            return sorted(uniq)
        except TypeError:                      # mixed types — leave as first-seen
            return uniq

    @property
    def varies(self) -> bool:
        return len(self.levels) > 1

    @property
    def quantity(self) -> str:
        """The name without its unit suffix — ``Antibiotic_uM`` → ``Antibiotic``.

        Axis labels and filename slugs come from the quantity, never the unit
        (§3.4): labelling off the unit would give ``growth_rates_vs_um.png``.
        """
        pair = _unit_suffix(self.name)
        return pair[0] if pair else self.name

    @property
    def slug(self) -> str:
        """Filename token. ``Cm`` → ``cm`` keeps existing filenames identical."""
        return slug_for_factor_name(self.name)

    @property
    def label(self) -> str:
        return f"{self.quantity} ({self.unit})" if self.unit else self.quantity

    def get(self, position: int, channel: str | None = None) -> Any:
        if channel is not None:
            hit = self.per_channel.get((position, channel))
            if hit is not None:
                return hit
        return self.values.get(position)

    def profile(self) -> dict[str, Any]:
        return {
            "n_levels": len(self.levels),
            "numeric": self.numeric,
            "unit": self.unit,
            "varies": self.varies,
            "levels": self.levels[:50],
            "source": self.source,
            "per_channel": bool(self.per_channel),
        }


@dataclass(frozen=True)
class FactorTable:
    """Every factor an experiment carries, plus the role bindings."""

    factors: dict[str, Factor] = field(default_factory=dict)
    roles: dict[str, str | None] = field(default_factory=dict)
    positions: list[int] = field(default_factory=list)
    source: str = ""
    warnings: list[str] = field(default_factory=list)
    #: ``{role: reason}`` for a role that could not be resolved and was NOT
    #: deliberately pooled. Empty is the normal case, including for a genuinely
    #: ungrouped experiment. Gate on this, never on a warning's text.
    unresolved: dict[str, str] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.factors)

    def get(self, name: str) -> Factor | None:
        """Case-insensitive lookup — sheets vary on capitalisation."""
        key = _canonical_factor(self.factors, name)
        return self.factors[key] if key is not None else None

    def role(self, role: str) -> Factor | None:
        """The factor bound to a role, or None when the role is unbound."""
        name = self.roles.get(role)
        return self.get(name) if name else None

    def varying(self) -> list[Factor]:
        return [f for f in self.factors.values() if f.varies]

    def profile(self) -> dict[str, Any]:
        return {
            "factors": {n: f.profile() for n, f in self.factors.items()},
            "roles": dict(self.roles),
            "positions": list(self.positions),
            "source": self.source,
            "warnings": list(self.warnings),
            "unresolved": dict(self.unresolved),
        }


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _canonical_factor(factors: dict[str, Factor], name: str) -> str | None:
    """The key `name` names in `factors`, or None — case-insensitive, as sheets vary.

    Returns the CANONICAL spelling rather than a bool so an explicit binding is
    stored the way the sheet spells it: the name reaches filenames and axis
    labels, and `Medium` and `medium` must not produce two of each.
    """
    if name in factors:
        return name
    lowered = name.strip().lower()
    for key in factors:
        if key.lower() == lowered:
            return key
    return None


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and not value.strip()


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(fv) else fv


def _slugify(name: str) -> str:
    slug = re.sub(r"[^0-9a-zA-Z]+", "_", name.strip().lower()).strip("_")
    return slug or "factor"


def _split_packed(value: Any) -> list[str]:
    """Split a packed cell on ``" + "``. A non-string is a single part."""
    if not isinstance(value, str):
        return [value]
    return [p.strip() for p in value.split(PACK_SEP)] if PACK_SEP in value else [value.strip()]


def _normalise_unit(header: str) -> str | None:
    """Return the display unit when ``header`` is exactly a known unit."""
    return KNOWN_UNITS.get(header.strip().lower().replace("μ", "µ"))


def _unit_suffix(header: str) -> tuple[str, str] | None:
    """Split ``Antibiotic_uM`` into ``("Antibiotic", "µM")``."""
    if "_" not in header:
        return None
    stem, _, tail = header.rpartition("_")
    unit = _normalise_unit(tail)
    return (stem, unit) if stem and unit else None


def slug_for_factor_name(name: str) -> str:
    """The filename token for a factor, from its NAME alone.

    The one door for the token: it slugs the QUANTITY (the name minus its unit
    suffix, so ``Antibiotic_uM`` gives ``antibiotic``, not ``antibiotic_um``), and
    the audit script once slugged the raw name and reported present files missing. A name, not a ``Factor``, so a ``factors.json`` reader can ask too.

    Args:
        name: A factor name as the sheet spells it (``Antibiotic_uM``, ``Medium``); a
            recognised unit suffix is dropped before slugging.
    """
    pair = _unit_suffix(name)
    return _slugify(pair[0] if pair else name)


# ---------------------------------------------------------------------------
# Numeric detection (§4)
# ---------------------------------------------------------------------------

def _common_affixes(values: list[str]) -> tuple[str, str]:
    """Longest common prefix and suffix across a column's values."""
    if not values:
        return "", ""
    first = values[0]
    prefix = first
    for v in values[1:]:
        while prefix and not v.startswith(prefix):
            prefix = prefix[:-1]
    suffix = first
    for v in values[1:]:
        while suffix and not v.endswith(suffix):
            suffix = suffix[1:]
    # A single distinct value would otherwise report itself as both affixes.
    if len(set(values)) == 1:
        return "", ""
    if len(prefix) + len(suffix) >= len(first):
        suffix = ""
    return prefix, suffix


def _affixes_are_delimited(prefix: str, suffix: str) -> bool:
    """Guard against stripping the middle out of an ordinary identifier.

    ``["TA204", "TA194"]`` shares the prefix ``TA`` and the suffix ``4``, and
    stripping both leaves ``20``/``19`` — turning two strain names into a bogus
    numeric axis. Requiring the affixes to be *delimited* (a prefix ending on a
    non-alphanumeric, a suffix starting on one or being a known unit) admits
    ``"Cm 0 μM"`` and ``"Cm_12"`` while rejecting ``TA204``.
    """
    if prefix and prefix[-1].isalnum():
        return False
    return not (
        suffix and suffix[0].isalnum() and _normalise_unit(suffix.strip()) is None
    )


def detect_numeric(raw: list[Any]) -> tuple[bool, list[float] | None, str | None]:
    """Is this column numeric, and what unit does it carry?

    Values parse directly, or parse after stripping the column's longest common
    prefix and suffix — the latter turns ``["Cm 0 μM", "Cm 12 μM"]`` into
    ``[0, 12]`` with unit ``µM``, so a legacy sheet needs no hand edit. Stripping
    is deterministic (no hunting for a ``cm\\s*\\d+`` pattern in arbitrary text,
    which is what the old parser did and why renaming a column poisoned ``Cm``).

    Args:
        raw: One column's values, of any type. Missing ones (None, NaN, blank text) are
            ignored, and a column with nothing present is not numeric.
    """
    present = [v for v in raw if not _is_missing(v)]
    if not present:
        return False, None, None

    direct = [_as_float(v) for v in present]
    if all(v is not None for v in direct):
        return True, [v for v in direct if v is not None], None

    text = [str(v).strip() for v in present]
    prefix, suffix = _common_affixes(text)
    if not prefix and not suffix:
        return False, None, None
    if not _affixes_are_delimited(prefix, suffix):
        return False, None, None

    stripped: list[float] = []
    for t in text:
        core = t[len(prefix):len(t) - len(suffix)] if suffix else t[len(prefix):]
        fv = _as_float(core.strip())
        if fv is None:
            return False, None, None
        stripped.append(fv)
    unit = _normalise_unit(suffix.strip()) or (suffix.strip() or None)
    return True, stripped, unit


# ---------------------------------------------------------------------------
# Sheet reading
# ---------------------------------------------------------------------------

def _read_delimited(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Read a ``;``- or ``,``-delimited sheet. Header order is preserved."""
    text = path.read_text(encoding="utf-8-sig")
    sample = text.split("\n", 1)[0]
    delim = ";" if sample.count(";") >= sample.count(",") else ","
    reader = csv.DictReader(text.splitlines(), delimiter=delim)
    headers = [h.strip() for h in (reader.fieldnames or [])]
    rows = [
        {(k.strip() if k else ""): (v.strip() if isinstance(v, str) else v)
         for k, v in row.items()}
        for row in reader
    ]
    return headers, rows


def _position_of(row: dict[str, str]) -> int | None:
    """Position number from a row, accepting ``3``, ``"03"`` or ``"Pos03"``.

    A generated ``cm_concentrations.csv`` writes bare integers, but a hand-made
    one (and the runners' own fixtures) write ``PosNN`` — so parse trailing
    digits the way ``_resolve_positions_int`` does rather than ``int()`` the
    whole string, which silently dropped every ``PosNN`` row.
    """
    for key in ("position", "pos"):
        for actual, value in row.items():
            if actual.lower() != key:
                continue
            text = str(value).strip()
            if not text:
                return None
            try:
                return int(text)
            except (TypeError, ValueError):
                # The one name parser: a chamber's ``Pos04-02`` is 10402, never
                # its trailing 2.
                return parse_position_index(text)
    return None


def _resolve_headers(headers: list[str]) -> dict[str, tuple[str, str | None]]:
    """Map each header to its (factor name, unit).

    Handles both dose forms from §3.4: the paired ``Antibiotic_uM`` (name-based,
    order independent) and the bare-unit ``uM`` (takes its quantity from the
    preceding column).
    """
    resolved: dict[str, tuple[str, str | None]] = {}
    previous: str | None = None
    for header in headers:
        if not header or header.lower() in ("position", "pos"):
            previous = header
            continue
        bare = _normalise_unit(header)
        if bare and previous:
            # `…;Antibiotic;uM;…` — magnitude of the preceding named column.
            resolved[header] = (f"{previous}_{header}", bare)
        elif bare:
            resolved[header] = (header, bare)
        else:
            pair = _unit_suffix(header)
            # Keep the full header as the factor name: the stem is already a
            # column of its own (`Antibiotic`), and reusing it here would make
            # the dose silently overwrite the drug identity.
            resolved[header] = (header, pair[1]) if pair else (header, None)
        previous = header
    return resolved


def bind_strains_to_channels(
    strains: Sequence[str], acquired: Sequence[str]
) -> list[str] | None:
    """The channel each strain names, in the strains' order — or None.

    THE binding rule: a strain is bound to the ONE acquired channel
    its name spells (``E. coli ΔgenC-mCherry`` → mCherry). A part naming no
    acquired channel or two, or two parts on one channel, is unbindable and
    returns None — never a guess from the config's channel order, which bound a
    sheet listing the mCherry strain first to GFP. Shared by
    `cell_identity` and the packed-factor parser so the two cannot disagree.
    """
    chans: list[str] = []
    for part in strains:
        named = [c for c in acquired if c.lower() in str(part).lower()]
        if len(named) != 1:
            return None
        chans.append(named[0])
    return chans if len(set(chans)) == len(chans) else None


def _channels_from_pack(row: dict[str, str], channel_hint: list[str]) -> list[str] | None:
    """Channel order for a packed row: an explicit Channel column, else the
    channel each Species part names (`bind_strains_to_channels`), else the one
    acquired channel. ``[]`` = unbindable (packed columns stay unsplit), ``None``
    = no channels selected."""
    for key, value in row.items():
        if key.lower() in ("channel", "channels") and isinstance(value, str) and value.strip():
            parts = _split_packed(value) if PACK_SEP in value else [
                p.strip() for p in value.split("+")
            ]
            return [p for p in parts if p]
    if not channel_hint:
        return None
    species = next(
        (v for k, v in row.items() if k in _SPECIES_COLUMNS and isinstance(v, str)), ""
    )
    strains = [p.strip() for p in _split_packed(species) if str(p).strip()]
    if len(strains) >= 2:
        return bind_strains_to_channels(strains, channel_hint) or []
    if len(channel_hint) == 1:
        return list(channel_hint)
    # No packed species to bind by, several channels: config order is not a
    # binding.
    return []


# ---------------------------------------------------------------------------
# Strain registry (§3.3)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# The resolver
# ---------------------------------------------------------------------------

def load_strains(
    source_dir: Path, extra_path: Path | None = None, *, quiet: bool = False
) -> dict[str, dict[str, str]]:
    """Strain properties keyed by the sheet's value **verbatim**.

    The label is opaque on purpose: ``E. coli StrainA-GFP-resistant`` packs organism,
    strain, fluorophore and resistance marker, and splitting it would need
    vocabularies of known fluorophores and resistance markers plus a rule for the
    remainder. Whole-string matching cannot mis-parse and costs one registry row
    per variant.

    Args:
        source_dir: The experiment's source directory; ``strains.csv`` is looked for
            there, then under its ``Growth_rates_analysis/``.
        extra_path: A strain registry file tried before those two; ``None`` uses only
            the default locations. The first file that exists wins, and an unreadable
            one gives an empty registry.
        quiet: True logs neither the number of strains loaded nor that the file
            could not be read: for a secondary read, whose stage logs both through
            its own (`load_factors`).
    """
    for candidate in (extra_path, source_dir / STRAINS_FILENAME,
                      source_dir / ANALYSIS_DIR_NAME / STRAINS_FILENAME):
        if candidate and candidate.is_file():
            try:
                _, rows = _read_delimited(candidate)
            except (OSError, UnicodeDecodeError, csv.Error) as exc:
                if not quiet:
                    logger.warning("Could not read %s: %s", candidate, exc)
                return {}
            registry: dict[str, dict[str, str]] = {}
            for row in rows:
                label = next((v for k, v in row.items()
                              if k.lower() in ("label", "strain_label", "name")), "")
                if label:
                    registry[label.strip()] = {
                        k: v for k, v in row.items()
                        if k.lower() not in ("label", "strain_label", "name")
                    }
            if not quiet:
                logger.info("Loaded %d strain(s) from %s", len(registry), candidate)
            return registry
    return {}


def _factors_from_rows(
    headers: list[str],
    rows: list[dict[str, str]],
    channel_hint: list[str],
) -> tuple[dict[str, Factor], list[int], list[str]]:
    resolved = _resolve_headers(headers)
    positions: list[int] = []
    raw: dict[str, dict[int, Any]] = {}
    per_channel: dict[str, dict[tuple[int, str], Any]] = {}
    warnings: list[str] = []
    # Packed columns left unsplit because the config named no channels — one
    # experiment-level fact, reported once below rather than per position.
    unsplit_columns: set[str] = set()
    # Packed rows whose strains do not name their channels.
    unbound_positions: list[int] = []

    for row in rows:
        pos = _position_of(row)
        if pos is None:
            continue
        positions.append(pos)
        channels = _channels_from_pack(row, channel_hint)
        for header, (name, _unit) in resolved.items():
            value = row.get(header)
            if value is None:
                continue
            parts = _split_packed(value)
            # The POSITION-level value is the whole cell, even when packed: for
            # `Species = "TA204-GFP + ΔgenC-mCherry"` the position is
            # characterised by the PAIRING, not by its first member. Storing
            # parts[0] made every co-culture look like "TA204-GFP" and collapsed
            # a 4-level strain-pairing axis to 1. The split parts still land in
            # per_channel below for channel-aware consumers.
            raw.setdefault(name, {})[pos] = value
            if len(parts) == 1 or _is_shared_environment(name):
                continue
            # Packed: arity must match the channel count, or broadcast (§3.2).
            # NO channels declared = "does not apply", identical for every position,
            # so it is reported once (not per position x column); a MISMATCH is a
            # real error and stays per-position.
            if channels is None:
                unsplit_columns.add(header)
                continue
            if not channels:
                if pos not in unbound_positions:
                    unbound_positions.append(pos)
                continue
            if len(channels) != len(parts):
                warnings.append(
                    f"position {pos}: column {header!r} has {len(parts)} packed "
                    f"values but {len(channels)} channel(s)"
                )
                continue
            for ch, part in zip(channels, parts, strict=True):
                per_channel.setdefault(name, {})[(pos, ch)] = part

    factors: dict[str, Factor] = {}
    for name, values in raw.items():
        numeric, parsed, unit = detect_numeric(list(values.values()))
        if numeric and parsed is not None:
            ordered = [p for p in values if not _is_missing(values[p])]
            values = dict(zip(ordered, parsed, strict=True))
        # A paired header (Antibiotic_uM) declares its unit; trust it over any
        # unit inferred by affix stripping.
        declared = next((u for h, (n, u) in resolved.items() if n == name and u), None)
        factors[name] = Factor(
            name=name,
            values=values,
            numeric=numeric,
            unit=declared or unit,
            per_channel=per_channel.get(name, {}),
        )
    if unbound_positions:
        warnings.append(
            f"position(s) {', '.join(str(p) for p in unbound_positions)}: packed "
            "values left unsplit — the Species parts do not each name one acquired "
            "channel (and no Channel column says which is which). Position-level "
            "values are unaffected"
        )
    if unsplit_columns:
        warnings.append(
            f"packed column(s) {', '.join(sorted(unsplit_columns))} left unsplit — "
            "the config selects no channels, so a per-channel value cannot be "
            "assigned. Position-level values are unaffected; select the channels "
            "to get per-channel factors"
        )
    return factors, sorted(set(positions)), warnings


def _apply_strain_registry(
    factors: dict[str, Factor], registry: dict[str, dict[str, str]]
) -> list[str]:
    """Join strain properties in as derived per-channel factors."""
    if not registry:
        return []
    strain_factor = next(
        (f for n, f in factors.items() if n.lower() in ("species", "strain", "strains")),
        None,
    )
    if strain_factor is None:
        return []

    props = sorted({k for entry in registry.values() for k in entry})
    unknown: set[str] = set()
    derived: dict[str, dict[tuple[int, str], Any]] = {p: {} for p in props}
    pos_level: dict[str, dict[int, Any]] = {p: {} for p in props}
    joined: set[str] = set()

    # Per-channel: the sheet's own split of a packed cell, bound to its channels.
    for (pos, channel), label in strain_factor.per_channel.items():
        entry = registry.get(str(label).strip())
        if entry is None:
            unknown.add(str(label))
            continue
        for prop, value in entry.items():
            derived[prop][(pos, channel)] = value

    # Position-level: the PAIRING, as the sheet's own position-level value is the
    # whole cell (`_factors_from_rows`). Each part of the cell is looked up and
    # the answers joined in sheet order on `PACK_SEP`, equal parts kept
    # (`resistant + resistant` is a pair, not a monoculture). Taking the first
    # matched strain labelled a co-culture by one of its two strains.
    # A pairing that cannot be answered whole (a part unregistered, or blank for
    # the property) gets no value: a lone strain's value would be the same defect,
    # and a binding then meets it as partial coverage.
    for pos, cell in strain_factor.values.items():
        whole = str(cell).strip()
        parts = [whole] if whole in registry else [str(p) for p in _split_packed(cell)]
        entries = [registry.get(part) for part in parts]
        unknown.update(part for part, e in zip(parts, entries, strict=True) if e is None)
        for prop in props:
            if len(parts) == 1:
                if entries[0] is not None and prop in entries[0]:
                    pos_level[prop][pos] = entries[0][prop]
                continue
            answers = [e.get(prop) if e is not None else None for e in entries]
            if any(_is_missing(a) for a in answers):
                continue
            pos_level[prop][pos] = PACK_SEP.join(str(a).strip() for a in answers)
            joined.add(prop)

    for prop in props:
        if not derived[prop] and not pos_level[prop]:
            continue
        values = pos_level[prop]
        # A joined pairing is categorical: `detect_numeric` would read
        # `3 + 2` / `2 + 2` as numbers with the unit `+ 2`.
        numeric, parsed, unit = ((False, None, None) if prop in joined
                                 else detect_numeric(list(values.values())))
        if numeric and parsed is not None:
            # `detect_numeric` parses only the cells that are PRESENT, so the keys
            # have to be filtered the same way — the sheet reader already does this.
            # Zipping every key against the parsed values raised `ValueError` on any
            # registry whose numeric property was blank for one strain, and that
            # error escaped `load_factors` entirely: one optional annotation broke
            # grouping and factor discovery for the whole experiment.
            ordered = [k for k in values if not _is_missing(values[k])]
            values = dict(zip(ordered, parsed, strict=True))
        factors[prop] = Factor(
            name=prop, values=values, numeric=numeric, unit=unit,
            per_channel=derived[prop], source="strains.csv",
        )
    if unknown:
        return [f"strain label(s) not in {STRAINS_FILENAME}: {sorted(unknown)}"]
    return []


def _inherit_chamber_rows(
    factors: dict[str, Factor], positions: list[int], config: dict | None
) -> list[int]:
    """Give each chamber its source image's sheet values.

    A chamber (`chamber_source`) is cut from an acquired position, so it holds
    that position's medium, dose, strains and Mark-and-Find group, unless the
    sheet has a row for the chamber's own number, which then wins. Done once,
    here, so every reader of the sheet (`build_group_map`, the roles, the
    declared channels, the cell identity) sees the same rows. Returns the
    positions with the chambers added.
    """
    if not config:
        return positions
    added: set[int] = set()
    for source, chambers in chambered_images(config).items():
        src_n = _parse_position_index(source)
        for chamber in chambers:
            n = _parse_position_index(chamber)
            if src_n is None or n is None:
                continue
            for factor in factors.values():
                if n not in factor.values and src_n in factor.values:
                    factor.values[n] = factor.values[src_n]
                for (pos, ch), value in list(factor.per_channel.items()):
                    if pos == src_n and (n, ch) not in factor.per_channel:
                        factor.per_channel[(n, ch)] = value
            added.add(n)
    return sorted(set(positions) | added) if added else positions


def _group_factor_from_config(config: dict | None) -> Factor | None:
    """Mark-and-Find group names as a ``Group`` factor.

    This is what gives an experiment whose metadata is entirely constant a
    working axis with no metadata edit at all.
    """
    if not config:
        return None
    groups = (config.get("positions") or {}).get("mark_and_find_groups_detected") or {}
    values: dict[int, Any] = {}
    for name, members in groups.items():
        if not isinstance(members, list):
            continue
        for member in members:
            try:
                values[int(member)] = name
            except (TypeError, ValueError):
                continue
    return Factor(name="Group", values=values, source="mark_and_find") if values else None


def _looks_legacy(headers: list[str]) -> bool:
    """Tell the legacy ``Metadata.txt`` schema from the current one.

    Both are ``Metadata.txt`` and both are ``;``-delimited, so the header row is
    the only discriminator. ``Sample``/``Treatment`` are legacy-only; the current
    schema uses ``Species``/``Culture``/``Antibiotic``.

    Routing matters beyond naming: legacy ``Treatment`` values look like
    ``"Prot + Aux | Cm 0 μM"``, which the current parser would split on ``" + "``
    into two bogus per-channel values. The two schemas need separate readers.
    """
    lowered = {h.strip().lower() for h in headers}
    return bool(lowered & _LEGACY_COLUMNS)


# Provenance: the carbon source filed as a dose was on the 2026-08-04 experiment.
def sample_sheet_is_legacy(source_dir: Path) -> bool | None:
    """Is this experiment's sample sheet the LEGACY schema? ``None`` = no sheet.

    The public form of :func:`_looks_legacy`, for callers that must not apply a
    legacy-schema parser to a current-schema sheet. ``growth_analysis`` did
    exactly that when deriving ``cm_concentrations.csv``: with no ``Sample`` or
    ``Treatment`` column to read it fell through to ``Carbon``, so on one
    experiment the ``Cm`` column came out holding ``"Glucose"`` — a carbon
    source filed as a drug dose.

    Args:
        source_dir: The experiment's source directory, where ``Metadata.txt`` (else
            ``samples.csv``) is read; the first one present decides, and an unreadable
            one gives ``None``.
    """
    for name in SAMPLE_SHEET_NAMES:
        sheet = source_dir / name
        if not sheet.is_file():
            continue
        try:
            headers, _rows = _read_delimited(sheet)
        except (OSError, UnicodeDecodeError, csv.Error):
            return None
        return _looks_legacy(headers)
    return None


def _legacy_metadata_factors(
    headers: list[str], rows: list[dict[str, str]]
) -> tuple[dict[str, Factor], list[int]]:
    """Reproduce the pre-F1 ``Metadata.txt`` semantics exactly.

    ``Sample`` → ``Description``, ``Carbon`` → ``Medium``, and ``Treatment``
    yields both ``Condition`` (the head before ``|``) and ``Cm`` (a ``cm NN``
    match, falling back to ``Carbon`` and then to the raw text). This is what the
    four old loaders saw, so an un-migrated experiment resolves the factors it
    always had.
    """
    def _cm_val(text: str) -> float | None:
        m = re.search(r"cm\s*([0-9]+(?:\.[0-9]+)?)", text or "", re.IGNORECASE)
        return float(m.group(1)) if m else None

    def _col(row: dict[str, str], name: str) -> str:
        for key, value in row.items():
            if key.strip().lower() == name:
                return (value or "").strip()
        return ""

    positions: list[int] = []
    description: dict[int, Any] = {}
    condition: dict[int, Any] = {}
    medium: dict[int, Any] = {}
    cm: dict[int, Any] = {}
    passthrough: dict[str, dict[int, Any]] = {}
    known = {"position", "pos", "sample", "treatment", "carbon"}

    for row in rows:
        pos = _position_of(row)
        if pos is None:
            continue
        positions.append(pos)
        sample, treatment, carbon = _col(row, "sample"), _col(row, "treatment"), _col(row, "carbon")
        description[pos] = sample
        condition[pos] = (treatment.partition("|")[0].strip() or treatment)
        medium[pos] = carbon
        value = _cm_val(treatment)
        if value is None:
            value = _cm_val(carbon)
        cm[pos] = value if value is not None else (treatment or carbon)
        # Any additional column the old parser discarded becomes a factor —
        # that is the whole point of F1, and it is safe because the legacy
        # meanings above are computed from fixed names, not from position.
        for key, raw_value in row.items():
            if key.strip().lower() not in known and key.strip():
                passthrough.setdefault(key.strip(), {})[pos] = (raw_value or "").strip()

    factors: dict[str, Factor] = {}
    for name, values in (("Description", description), ("Condition", condition),
                         ("Medium", medium), ("Cm", cm), *passthrough.items()):
        numeric, parsed, unit = detect_numeric(list(values.values()))
        if numeric and parsed is not None:
            ordered = [p for p in values if not _is_missing(values[p])]
            values = dict(zip(ordered, parsed, strict=True))
        factors[name] = Factor(name, values, numeric=numeric, unit=unit, source="Metadata.txt")
    _ = headers
    return factors, sorted(set(positions))


#: Factors this module derives rather than reads from a declared column. They
#: rank below declared ones — see ``_varying_by_tier``.
DERIVED_SOURCES = {"mark_and_find"}

#: Factors that are never ``auto`` candidates at any tier. A ``strains.csv``
#: property describes a strain, so it varies wherever ``Species`` does and is
#: not a treatment someone chose to vary: ranked with the sheet's columns it
#: made ``auto`` refuse as ambiguous beside a varying ``Species``. Nor is it a
#: dose: a strain's numeric property with a unit (an MIC) was auto-bound as the
#: dose. An explicit ``group_by: resistance`` or ``dose: <property>``
#: still binds.
NON_CANDIDATE_SOURCES = {STRAINS_FILENAME}


def _is_blocking(name: str) -> bool:
    return name.strip().lower().replace(" ", "_") in BLOCKING_FACTOR_NAMES


def _varying_by_tier(
    factors: dict[str, Factor],
) -> tuple[list[str], list[str], list[str]]:
    """Varying factor names in candidate precedence: treatment, derived, blocking.

    Three tiers rather than two. `Replicate` is declared in the sheet like a
    treatment column but answers a different question, so ranking it alongside
    `Antibiotic_uM` made every real experiment look ambiguous to `auto`.
    """
    declared = [f.name for f in factors.values()
                if f.varies and f.source not in DERIVED_SOURCES | NON_CANDIDATE_SOURCES]
    treatment = sorted(n for n in declared if not _is_blocking(n))
    blocking = sorted(n for n in declared if _is_blocking(n))
    derived = sorted(f.name for f in factors.values()
                     if f.varies and f.source in DERIVED_SOURCES)
    return treatment, derived, blocking


def _auto_candidates(
    role: str, factors: dict[str, Factor]
) -> tuple[list[str], str]:
    """Candidate factor names for ``role``, plus a phrase describing the tier.

    Precedence for a grouping axis is treatment column -> Mark-and-Find naming ->
    nothing. Declared metadata outranks the naming convention: naming groups after
    the first position of each set is one lab's habit, not something every
    experiment carries, so it rescues a sheet that declares nothing and is never a
    peer competing with a declared column. Blocking columns are not candidates at
    any tier — see ``BLOCKING_FACTOR_NAMES`` — and neither is a ``strains.csv``
    property (``NON_CANDIDATE_SOURCES``), for either role.
    """
    if role == "dose":
        # A unit-carrying numeric factor is a dose by construction (§3.4) — but it
        # must also VARY: a dose-response fit through a single x is non-identifiable
        # (same rule as the IC50 / Greulich / screening-length guards). `varies` is
        # load-bearing: configs bind `group_by` beside a CONSTANT `Antibiotic_uM` ([INV-23]).
        return sorted(
            n for n, f in factors.items()
            if f.numeric and f.unit and f.varies
            and f.source not in NON_CANDIDATE_SOURCES
        ), "numeric"
    treatment, derived, _blocking = _varying_by_tier(factors)
    if treatment:
        return treatment, "declared"
    return derived, "derived from position naming"


def _resolve_roles(
    factors: dict[str, Factor],
    config: dict | None,
    warnings: list[str],
    unresolved: dict[str, str] | None = None,
) -> dict[str, str | None]:
    """Bind factors to roles, resolving ``"auto"`` and refusing to GUESS.

    Four kinds of value, and the distinction between the first two is the whole
    point: ``""``/absent and ``"auto"`` both mean *resolve it*,
    ``"none"`` means *pool deliberately*, and anything else is a factor name.

    Refusing is recorded in ``unresolved`` as ``{role: reason}`` — a FIELD, so a
    caller gates on it structurally instead of grepping a warning string. An
    experiment with no varying treatment factor is **not** recorded: pooling is
    the documented, correct behaviour when the dimension is wholly absent, and
    calling that a refusal would fail every genuine single-condition experiment.
    """
    section = ((config or {}).get("analysis") or {}).get("factors") or {}
    unresolved = {} if unresolved is None else unresolved
    roles: dict[str, str | None] = {}

    for role in ROLE_NAMES:
        raw = section.get(role)
        value = raw.strip() if isinstance(raw, str) else raw
        lowered = value.lower() if isinstance(value, str) else ""

        if value and lowered == POOLED:
            roles[role] = None          # declared: pool, and say nothing about it
            continue
        if value and lowered != AUTO:
            # An explicit name is only a binding if the experiment HAS that factor.
            # An unknown one (a typo, a stale name from another experiment's config)
            # used to bind silently: `FactorTable.role` then returned None, every
            # consumer read that as "wholly absent" and pooled at rc=0, and the
            # pre-flight — which gates on `unresolved` — saw nothing to refuse.
            # A name nobody can resolve is neither deliberate pooling nor an absent
            # dimension, so it is recorded as a refusal like an ambiguous `auto`.
            known = _canonical_factor(factors, value)
            if known is not None:
                roles[role] = known     # an explicit factor name, blocking or not
                continue
            if factors:
                roles[role] = None
                unresolved[role] = "unknown"
                warnings.append(
                    f"role {role!r}: no factor named {value!r} — this experiment "
                    f"carries {', '.join(sorted(factors))}; correct "
                    f"analysis.factors.{role}, or set it to '{POOLED}' "
                    f"{ROLE_NONE_MEANS[role]}"
                )
                continue
            # No sample sheet at all: the missing-sheet warning above is the cause,
            # and calling the binding unknown would name the symptom instead.
            roles[role] = value
            continue

        # Legacy schema: `Cm` is both the axis and the dose, and it outranks any
        # other varying column so an experiment processed under the old code
        # resolves exactly what it always did. A sheet's column only: a
        # `strains.csv` property named `cm` is no legacy axis.
        cm = next((n for n, f in factors.items() if n.lower() == "cm"
                   and f.source not in NON_CANDIDATE_SOURCES), None)
        if cm:
            roles[role] = cm if (role != "dose" or factors[cm].numeric) else None
            continue

        candidates, tier = _auto_candidates(role, factors)
        if len(candidates) == 1:
            roles[role] = candidates[0]
            continue
        roles[role] = None
        if not candidates:
            # Wholly absent — legitimate. Not recorded, not warned.
            continue
        unresolved[role] = "ambiguous"
        warnings.append(
            f"role {role!r}: 'auto' is ambiguous — {len(candidates)} {tier} factors "
            f"vary ({', '.join(candidates)}); bind one explicitly in "
            f"analysis.factors.{role}, or set it to '{POOLED}' {ROLE_NONE_MEANS[role]}"
        )
    return roles

def load_factors(
    source_dir: Path,
    config: dict | None = None,
    *,
    strains_path: Path | None = None,
    quiet: bool = False,
) -> FactorTable:
    """Resolve every factor an experiment carries, plus its role bindings.

    Read-only. Never raises for a malformed or absent sheet — an experiment with
    no metadata resolves to an empty table, which callers treat as "group
    ungrouped", the documented behaviour when a dimension is *wholly* absent.

    ``quiet`` keeps the sheet's warnings on ``table.warnings`` without logging
    them: for a SECONDARY read (`growth_channels` asking which channels exist)
    whose stage reports the sheet through its own read, so one stage does not log
    the same per-position warning once per call. The strain registry's
    lines are not logged either (`load_strains`).

    Args:
        source_dir: The experiment's source directory holding the sample sheet
            (``Metadata.txt`` or ``samples.csv``) and, optionally, ``strains.csv``.
        config: The experiment config, or ``None``. ``channels.selected`` (less Phase)
            is what packed per-channel values are split onto,
            ``positions.mark_and_find_groups_detected`` adds a ``Group`` factor, and
            ``analysis.factors`` binds the roles (``group_by``, ``dose``).
        strains_path: A strain registry tried before ``strains.csv`` (see
            `load_strains`); ``None`` uses the default locations.
        quiet: True keeps the warnings on ``table.warnings`` without logging them, as
            described above; False logs each one.
    """
    warnings: list[str] = []
    factors: dict[str, Factor] = {}
    positions: list[int] = []
    source = ""

    channel_hint = [
        c for c in ((config or {}).get("channels") or {}).get("selected", [])
        if isinstance(c, str) and c.lower() != "phase"
    ]

    for name in SAMPLE_SHEET_NAMES:
        sheet = source_dir / name
        if not sheet.is_file():
            continue
        try:
            headers, rows = _read_delimited(sheet)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            warnings.append(f"could not read {name}: {exc}")
            continue
        if _looks_legacy(headers):
            factors, positions = _legacy_metadata_factors(headers, rows)
            source = f"{name} (legacy schema)"
        else:
            factors, positions, sheet_warnings = _factors_from_rows(
                headers, rows, channel_hint
            )
            warnings.extend(sheet_warnings)
            source = name
        break

    if not factors:
        # NO fallback to cm_concentrations.csv (decision 2026-08-01). It is a
        # DERIVED file this pipeline writes itself, so reading it back as an
        # authority is circular: an experiment with no sample sheet silently
        # analysed itself against whatever a previous run had generated, and
        # every axis it produced was named `Cm` regardless of what the experiment
        # actually varied. An experiment without `Metadata.txt` must stop and say
        # so — a wrong axis is worse than no analysis.
        warnings.append(
            f"no sample sheet: expected {' or '.join(SAMPLE_SHEET_NAMES)} in "
            f"{source_dir}. Every grouped analysis needs one — it is the only "
            "statement of what each position actually is. One row per position, "
            "';'- or ','-delimited, first column the position number; every other "
            "column becomes a factor you can bind to `analysis.factors.group_by`."
        )

    warnings.extend(_apply_strain_registry(
        factors, load_strains(source_dir, strains_path, quiet=quiet)
    ))

    group = _group_factor_from_config(config)
    if group is not None:
        if "Group" in factors:
            warnings.append("factor 'Group' from the sheet shadows the Mark-and-Find groups")
        else:
            factors["Group"] = group
            positions = sorted(set(positions) | set(group.values))

    positions = _inherit_chamber_rows(factors, positions, config)

    unresolved: dict[str, str] = {}
    roles = _resolve_roles(factors, config, warnings, unresolved)
    table = FactorTable(factors, roles, positions, source, warnings, unresolved)
    if not quiet:
        for message in warnings:
            logger.warning("factors: %s", message)
    return table


def describe_axes(table: FactorTable) -> str:
    """A human-readable candidate list — the text of the degenerate-axis warning.

    Names the fix rather than only reporting the problem: an experiment whose
    bound axis is constant currently collapses to one group *silently*, which is
    the half of this bug that is not about a missing feature.

    Args:
        table: The resolved factors (`load_factors`). Every factor is listed, varying
            ones first, with up to six of its levels.
    """
    lines = []
    for factor in sorted(table.factors.values(), key=lambda f: (not f.varies, f.name)):
        kind = f"numeric{' ' + factor.unit if factor.unit else ''}" if factor.numeric \
            else "categorical"
        levels = ", ".join(str(v) for v in factor.levels[:6])
        if len(factor.levels) > 6:
            levels += ", …"
        state = "" if factor.varies else "  (constant — would collapse to one group)"
        lines.append(f"    {factor.name:24s} {len(factor.levels):>3} levels, {kind:16s} "
                     f"{levels}{state}")
    return "\n".join(lines)


def write_cell_identity(
    source_dir: Path, config: dict | None, analysis_dir: Path
) -> Path | None:
    """Write `CELL_IDENTITY_RECORD`: the door's per-(position, channel) answer
    (`cell_identity_record`). None when the sheet declares no cells.

    Args:
        source_dir: The experiment's source directory, whose sample sheet is read.
        config: The experiment config, or ``None``; ``channels.selected`` (less Phase)
            names the acquired channels the strains are bound to, GFP and mCherry when
            it names none.
        analysis_dir: The directory ``cell_identity.json`` is written into, atomically
            (normally the experiment's ``Growth_rates_analysis/``).
    """
    record = cell_identity_record(source_dir, config)
    if record is None:
        return None
    path = analysis_dir / CELL_IDENTITY_RECORD
    save_text_atomic(path, json.dumps(record, indent=1, ensure_ascii=False, default=str))
    return path


def cell_identity_record(source_dir: Path, config: dict | None) -> dict[str, Any] | None:
    """The `CELL_IDENTITY_RECORD` content, computed from the sheet now.

    ``experiment`` is the style every experiment-wide figure uses (the most
    common across positions, `experiment_colour_preset`); ``positions`` holds
    each position's cells with their own colour and label; ``unbound`` names
    the positions the sheet does not let the door bind (never guessed), and
    ``unbound_reasons`` why. None when the sheet declares no cells.

    Args:
        source_dir: The experiment's source directory, whose sample sheet is read.
        config: The experiment config, or ``None``; ``channels.selected`` (less Phase)
            names the acquired channels the strains are bound to, GFP and mCherry when
            it names none.
    """
    from .scope import identity_table, other_culture_slots

    cells = cell_identity(source_dir, config)
    if not cells:
        return None
    style = experiment_colour_preset(source_dir, config)
    slots = other_culture_slots(cells)
    positions = {}
    for pos, chans in sorted(cells.items()):
        tab = identity_table(chans, slots)
        positions[f"{pos}"] = {
            ch: {**cell, "label": tab[ch]["label"], "color": tab[ch]["color"]}
            for ch, cell in chans.items()
        }
    sheet_positions = load_factors(source_dir, config).positions
    record = {
        "schema": 1,
        "experiment": {
            "preset": str(style) if style is not None else None,
            "channels": getattr(style, "table", {}) or {},
        },
        "positions": positions,
        "unbound": sorted(int(p) for p in (sheet_positions or []) if int(p) not in cells),
        # Why each declared-but-unbindable position was left out.
        "unbound_reasons": {
            f"{pos}": reason for pos, reason in sorted(unbound_identity(source_dir, config).items())
        },
    }
    return record


def member_cell_identity(
    exp_dir: Path, config: dict | None, analysis_dir: Path
) -> tuple[dict[str, Any] | None, str]:
    """A member experiment's identity for a cross-experiment reader:
    ``(record, source)``. The record its analyses wrote (``"record"``) when
    present — what its figures were coloured and labelled by — else the door's
    answer from its sheet now (``"sheet"``), else ``(None, "")``.

    Args:
        exp_dir: The member experiment's source directory; its sample sheet is read only
            when no record is on disk.
        config: The member's experiment config, or ``None``, for that sheet read.
        analysis_dir: The member's ``Growth_rates_analysis/`` directory, where its
            ``cell_identity.json`` is looked for first.
    """
    record = read_cell_identity(analysis_dir)
    if record is not None:
        return record, "record"
    try:
        live = cell_identity_record(Path(exp_dir), config)
    except (OSError, ValueError):
        live = None
    return (live, "sheet") if live is not None else (None, "")


#: The per-row identity columns a cross-experiment table carries, read from each
#: member's `CELL_IDENTITY_RECORD`: what the cells on that
#: (position, channel) ARE, so a reader labels, colours and groups by the cell,
#: never by the channel name. ``""`` where the member's sheet does not bind it.
IDENTITY_COLUMNS: tuple[str, ...] = (
    "identity_strain", "identity_culture", "identity_role",
    "identity_label", "identity_colour",
)
_IDENTITY_RECORD_KEYS = {
    "identity_strain": "strain", "identity_culture": "culture", "identity_role": "role",
    "identity_label": "label", "identity_colour": "color",
}


def read_cell_identity(analysis_dir: Path) -> dict[str, Any] | None:
    """The `CELL_IDENTITY_RECORD` in *analysis_dir*, or None (absent/unreadable).

    The cross-experiment readers (aggregate, warehouse) take a member's identity
    from this record rather than re-deriving it from the member's sheet: the
    record is what that member's analyses were coloured and labelled by.

    Args:
        analysis_dir: The directory holding ``cell_identity.json`` (an experiment's
            ``Growth_rates_analysis/``). A missing or unreadable file, or one that is
            not a JSON object, gives None.
    """
    path = Path(analysis_dir) / CELL_IDENTITY_RECORD
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def identity_rows(record: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """One dict per (position, channel) in *record*: ``position`` (int),
    ``channel`` and every `IDENTITY_COLUMNS` entry.

    Args:
        record: A parsed identity record (`read_cell_identity`, `cell_identity_record`);
            ``None``, or a record without ``positions``, gives no rows. Rows come out in
            position-number order, channels alphabetical within a position.
    """
    rows: list[dict[str, Any]] = []
    for pos, cells in sorted(
        ((record or {}).get("positions") or {}).items(), key=lambda kv: int(kv[0])
    ):
        for channel, cell in sorted((cells or {}).items()):
            rows.append({
                "position": int(pos), "channel": str(channel),
                **{col: str((cell or {}).get(key) or "")
                   for col, key in _IDENTITY_RECORD_KEYS.items()},
            })
    return rows


def stamp_cell_identity(frame: Any, record: Mapping[str, Any] | None) -> Any:
    """*frame* with `IDENTITY_COLUMNS` filled per row from *record*, joined on
    (position number, channel). Columns already present are replaced, so a
    re-stamp always reflects the record; a row the record does not bind (or no
    record) gets ``""`` — never a guess from the channel name.

    Args:
        frame: A pandas DataFrame with ``position`` (a number or ``PosNN``) and
            ``channel`` columns. It is not modified; a new frame is returned. Without
            either column every identity column is ``""``.
        record: The identity record to join (`read_cell_identity`), or ``None`` (every
            identity column ``""``).
    """
    import pandas as pd

    out = frame.drop(columns=[c for c in IDENTITY_COLUMNS if c in frame.columns])
    lookup = {(r["position"], r["channel"]): r for r in identity_rows(record)}
    if "position" not in out.columns or "channel" not in out.columns:
        for col in IDENTITY_COLUMNS:
            out[col] = ""
        return out
    keys = list(zip(
        [position_number_of(v) for v in out["position"]],
        out["channel"].astype(str), strict=True,
    ))
    for col in IDENTITY_COLUMNS:
        out[col] = pd.Series(
            [str((lookup.get(k) or {}).get(col, "")) for k in keys], index=out.index,
            dtype=object,
        )
    return out


#: The column a STUDY's level statistics group by: the cell type.
CELL_TYPE_COLUMN = "cell_type"
#: Its colour, carried through the replicate collapse (which drops the channel).
CELL_TYPE_COLOUR_COLUMN = "cell_type_colour"


def has_cell_identity(frame: Any) -> bool:
    """Does *frame* carry the per-row identity `friendchip aggregate` stamps? An aggregate built before that has none.

    Args:
        frame: Any table with ``columns`` (a pandas DataFrame); the answer is whether
            ``identity_label`` is among them.
    """
    return "identity_label" in getattr(frame, "columns", ())


def cell_type_of(frame: Any) -> Any:
    """Each row's cell type, the group a STUDY pools by: a swapped
    member's mCherry prototroph pools with the usual
    members' GFP prototrophs, because both are the prototroph.

    Read from ``identity_label`` (`stamp_cell_identity`, one door for what a
    (position, channel) holds). A row the record does not bind is
    ``"<channel> (role not declared)"`` and a label-free channel (Phase) keeps
    its name, so neither pools with a declared type — never a guess from the
    fluorophore. A frame with no identity column at all (an aggregate written
    before the identity columns existed) is grouped by channel;
    `has_cell_identity` lets the caller say so.

    Args:
        frame: A pandas DataFrame of study rows, read for its ``channel`` and
            ``identity_label`` columns.
    """
    import pandas as pd

    from .scope import ROLE_NOT_DECLARED, _is_fluor_channel

    channels = frame["channel"].astype(str) if "channel" in frame.columns else pd.Series(
        "", index=frame.index, dtype=object
    )
    if not has_cell_identity(frame):
        return channels.copy()
    labels = frame["identity_label"].fillna("").astype(str).str.strip()
    fallback = channels.map(
        lambda ch: f"{ch} {ROLE_NOT_DECLARED}" if _is_fluor_channel(ch) else ch
    )
    return labels.where(labels != "", fallback)


def cell_type_token(cell_type: Any) -> str:
    """A cell type as it appears in a file name: ``Prototroph``,
    ``Auxotroph_1``, ``GFP_role_not_declared`` — readable, case kept, like the
    channel tokens it replaces (``tukey_GFP``). Not `factor_token`, whose hash
    suffix guards free-text treatment levels; cell types are a short vocabulary.

    Args:
        cell_type: A cell type as `cell_type_of` gives it (any value, taken as text).
            Each run of characters other than ASCII letters and digits becomes ``_``
            (``Δ`` included), a run at either end is dropped, and an empty result
            reads ``unnamed``.
    """
    token = re.sub(r"[^0-9A-Za-z]+", "_", str(cell_type)).strip("_")
    return token or "unnamed"


def mixed_channels(record: Mapping[str, Any] | None) -> dict[str, list[str]]:
    """``{channel: [cell types]}`` for each channel the record binds to MORE
    than one cell type across the experiment's positions (a plate mixing
    orientations). Empty on every corpus plate (2026-10-25).

    Args:
        record: A parsed identity record (`read_cell_identity`), or ``None`` (no channel
            is mixed). Rows with a blank label are not counted.
    """
    labels: dict[str, set[str]] = {}
    for row in identity_rows(record):
        label = str(row.get("identity_label") or "").strip()
        if label:
            labels.setdefault(row["channel"], set()).add(label)
    return {ch: sorted(ls) for ch, ls in labels.items() if len(ls) > 1}


def experiment_cell_group(
    record: Mapping[str, Any] | None, position: Any, channel: str,
    mixed: Mapping[str, Any] | None = None,
) -> str:
    """One (position, channel)'s level-statistic group within an experiment:
    the channel, or ``<channel>-<cell type token>`` where the channel carries
    two cell types (`experiment_cell_groups`, the frame form). Pass *mixed*
    (`mixed_channels`) when calling in a loop.

    Args:
        record: The experiment's identity record (`read_cell_identity`), or ``None``.
        position: The position, as a number or a label such as ``Pos03``.
        channel: The channel name as the table spells it.
        mixed: The `mixed_channels` of *record*, computed once by the caller; ``None``
            computes it here.
    """
    mixed = mixed_channels(record) if mixed is None else mixed
    if str(channel) not in mixed:
        return str(channel)
    pos = position_number_of(position)
    for row in identity_rows(record):
        if row["position"] == pos and row["channel"] == str(channel):
            label = str(row.get("identity_label") or "").strip()
            return f"{channel}-{cell_type_token(label)}" if label else str(channel)
    return str(channel)


def cell_group_looks(record: Mapping[str, Any] | None) -> dict[str, dict[str, str]]:
    """``{group: {"label", "color"}}`` of an experiment whose plate mixes
    orientations; empty on every other, whose figures keep the channel's own look.

    Such a plate's figures draw one series per (channel, cell type)
    (`experiment_cell_groups`), so one figure holds a prototroph on GFP beside one
    on mCherry. Each is named ``<cell type> (<channel>)`` and takes its cell type's
    colour from the identity record, as everywhere; the second channel carrying the
    same cell type takes a darker shade of it, or two boxes would look the same. A
    channel bound to one cell type throughout is named the same way. The bare name of
    a mixed channel is a position the sheet does not bind: it says so, since the
    experiment's own style names the cell type most positions hold.
    The experiment's style carries the groups (`resolve_expt_config`), so every
    figure that looks a group up through `channel_style` or `channel_color_map`
    draws it so.

    Args:
        record: The experiment's identity record (`member_cell_identity`,
            `cell_identity_record`), or ``None``.
    """
    from matplotlib.colors import to_hex, to_rgb

    from .scope import ROLE_NOT_DECLARED, channel_colour

    mixed = mixed_channels(record)
    if not mixed:
        return {}
    out: dict[str, dict[str, str]] = {
        ch: {"label": f"{ch} {ROLE_NOT_DECLARED}", "color": channel_colour({}, ch)}
        for ch in mixed
    }
    for row in sorted(identity_rows(record), key=lambda r: str(r["channel"])):
        label = str(row.get("identity_label") or "").strip()
        channel = str(row["channel"])
        group = experiment_cell_group(record, row["position"], channel, mixed)
        if not label or group in out:
            continue
        colour = str(row.get("identity_colour") or "") or channel_colour({}, channel)
        twin = any(r["label"].startswith(f"{label} (") for r in out.values())
        # The darker shade a histogram's bar outline takes (growth_analysis).
        red, green, blue = to_rgb(colour)
        darker = to_hex((red * 0.55, green * 0.55, blue * 0.55))
        out[group] = {
            "label": f"{label} ({channel})",
            "color": darker if twin else colour,
        }
    return out


def experiment_cell_groups(frame: Any, record: Mapping[str, Any] | None) -> Any:
    """*frame* with each row's ``channel`` replaced by its level-statistic GROUP
    within one experiment: (channel, cell type).

    That is the channel itself wherever the channel carries one cell type at
    every position — the usual plate — and then *frame* is returned unchanged,
    so outputs and file names keep their channel token. A channel that carries
    two (a plate mixing orientations, which validation warns about)
    is split: its rows become ``<channel>-<cell type token>``
    (``GFP-Prototroph``, ``GFP-Auxotroph``), so the two cell types never pool
    into one statistic, and every name built from the group stays a token. A
    row the record does not bind keeps the bare channel. The fluorophore stays
    in ``fluor_channel``, which `sparse_row_mask` matches the gate's
    (position, channel) pairs on.

    Args:
        frame: A pandas DataFrame with ``position`` and ``channel`` columns. Returned as
            is when no channel is mixed or either column is absent; otherwise a copy
            with ``channel`` rewritten and ``fluor_channel`` added.
        record: The experiment's identity record (`read_cell_identity`), or ``None`` (no
            channel is mixed).
    """
    mixed = mixed_channels(record)
    if not mixed or "channel" not in getattr(frame, "columns", ()) or "position" not in frame.columns:
        return frame
    lookup = {
        (r["position"], r["channel"]): str(r.get("identity_label") or "").strip()
        for r in identity_rows(record)
    }
    out = frame.copy()
    out["fluor_channel"] = out["channel"].astype(str)
    groups = []
    for pos, ch in zip(out["position"], out["channel"].astype(str), strict=True):
        label = lookup.get((position_number_of(pos), ch), "") if ch in mixed else ""
        groups.append(f"{ch}-{cell_type_token(label)}" if label else ch)
    out["channel"] = groups
    return out


def channel_groups(frame: Any, channels: Iterable[str]) -> list[str]:
    """*channels* as the groups `experiment_cell_groups` left in *frame*: each
    channel itself, or — where it was split by cell type — its groups, in the
    channel's place. For a runner that loops a configured channel list.

    Args:
        frame: The table `experiment_cell_groups` returned; without a ``fluor_channel``
            column the channels come back unchanged.
        channels: The configured channel names, in the order the runner loops them.
    """
    if "fluor_channel" not in getattr(frame, "columns", ()):
        return [str(c) for c in channels]
    out: list[str] = []
    for ch in channels:
        groups = sorted(
            frame.loc[frame["fluor_channel"].astype(str) == str(ch), "channel"]
            .astype(str).unique()
        )
        out.extend(groups or [str(ch)])
    return out


def write_profile(table: FactorTable, analysis_dir: Path) -> Path:
    """Record the resolved factors and role bindings beside the outputs.

    Co-located on purpose: a result has to be traceable to the axis that produced
    it, and a record kept only in config can drift from the outputs it describes.

    Args:
        table: The resolved factors and role bindings (`load_factors`), written as its
            ``profile()``.
        analysis_dir: The directory ``factors.json`` is written into, atomically
            (normally the experiment's ``Growth_rates_analysis/``).
    """
    path = analysis_dir / FACTORS_PROFILE
    save_text_atomic(path, json.dumps(table.profile(), indent=1, default=str))
    return path


# ---------------------------------------------------------------------------
# The consumer entry point (F3)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GroupAxis:
    """The factor an analysis groups across, resolved once for every consumer.

    Replaces the four near-duplicate loaders that each read
    ``cm_concentrations.csv`` and did ``float(row.Cm)`` — silently dropping any
    value that was not a number, which is how a categorical experiment came to
    collapse into one group without saying so.
    """

    name: str = "Cm"
    values: dict[int, Any] = field(default_factory=dict)
    numeric: bool = True
    unit: str | None = None
    slug: str = "cm"
    label: str = "Cm"

    def __bool__(self) -> bool:
        return bool(self.values)

    def get(self, position: int | None) -> Any:
        if position is None:
            return None
        return self.values.get(int(position))


def display_label(factor: Factor, table: FactorTable) -> str:
    """The factor's label naming the SUBSTANCE, when the sheet names one.

    ``Antibiotic_uM`` alone gives "Antibiotic (µM)"; a sibling ``Antibiotic`` column
    constant at ``Cm`` gives "Cm (µM)". Two gates: the sibling must be constant (a
    varied drug is a second factor) and must not be the factor itself (else a constant
    ``Medium`` would read "M9"). Filenames keep :attr:`Factor.slug`.

    Args:
        factor: The factor to label (usually the one bound to a role).
        table: The experiment's full factor table, searched for a sibling column named
            after the factor's quantity (``Antibiotic`` beside ``Antibiotic_uM``).
    """
    quantity = factor.quantity
    sibling = table.get(quantity)
    if (
        sibling is not None
        and sibling.name != factor.name
        and not sibling.varies
        and sibling.levels
    ):
        named = str(sibling.levels[0]).strip()
        if named:
            quantity = named
    return f"{quantity} ({factor.unit})" if factor.unit else quantity


def group_axis(source_dir: Path, config: dict | None = None) -> GroupAxis:
    """The bound ``group_by`` factor, or an empty axis when nothing is bound.

    Args:
        source_dir: The experiment's source directory holding the sample sheet.
        config: The experiment config, or ``None``; ``analysis.factors.group_by``
            (``auto``, a factor name or ``none``) picks the factor.
    """
    table = load_factors(source_dir, config)
    factor = table.role("group_by")
    if factor is None:
        return GroupAxis(name="", values={}, slug="", label="")
    return GroupAxis(
        name=factor.name, values=dict(factor.values), numeric=factor.numeric,
        unit=factor.unit, slug=factor.slug, label=display_label(factor, table),
    )


def dose_axis(
    source_dir: Path, config: dict | None = None, *, quiet: bool = False
) -> GroupAxis | None:
    """The bound ``dose`` factor, or None when dose-response does not apply.

    None means *refuse*, not *guess*: an IC50 fitted against five medium names is
    not a weaker measurement, it is a meaningless one. Same discipline as the
    non-identifiable-fit guards already in the repo.

    Args:
        source_dir: The experiment's source directory holding the sample sheet.
        config: The experiment config, or ``None``; ``analysis.factors.dose`` picks the
            factor.
        quiet: True logs nothing: neither the sheet's warnings (`load_factors`) nor
            the line saying a constant dose factor does not apply. For a VERIFIER,
            whose stage logged them when it ran.
    """
    table = load_factors(source_dir, config, quiet=quiet)
    factor = table.role("dose")
    if factor is None or not factor.numeric:
        return None
    if not factor.varies:
        # A curve through a single x is not a fit. Cm=0 everywhere is exactly the
        # case of one study: a dose column exists, but there is no dose
        # RANGE, and an IC50 from it would be fabricated.
        if quiet:
            return None
        logger.info(
            "dose factor %r is constant (%s) — dose-response does not apply",
            factor.name, factor.levels[0] if factor.levels else "empty",
        )
        return None
    return GroupAxis(
        name=factor.name, values=dict(factor.values), numeric=True,
        unit=factor.unit, slug=factor.slug, label=display_label(factor, table),
    )


def build_group_map(
    source_dir: Path,
    config: dict | None = None,
) -> dict[int, Any]:
    """``{position: value}`` for the bound ``group_by`` factor.

    The single replacement for the four identical ``_build_cm_map`` copies in
    single_cell_analysis / growth_depth_analysis / interaction_model /
    lineage_selection (growth_time_analysis imported a fifth). Each parsed
    ``cm_concentrations.csv`` and did ``float(row.Cm)``, so a categorical axis
    came back empty and the runner grouped everything together in silence.

    Values may be numeric OR categorical — they are group KEYS. A caller that
    needs numbers (a dose-response plot) must check ``is_numeric_map`` first;
    grouping, counting and per-level statistics work either way.

    It reads the experiment's sample sheet under ``source_dir`` and nothing else.
    It takes no ``cm_concentrations.csv`` path: the argument that once carried
    ``source_dir`` while ignoring the file is gone.

    Args:
        source_dir: The experiment's source directory holding the sample sheet.
        config: The experiment config, or ``None``; ``analysis.factors.group_by`` picks
            the factor.
    """
    axis = group_axis(source_dir, config)
    if axis.values:
        return {int(k): v for k, v in axis.values.items()}

    # No factor resolved -> EMPTY, never a fallback read of the derived
    # cm_concentrations.csv: it is written BY this pipeline (circular) and can
    # only describe a `Cm` axis. Callers treat {} as fatal.
    return {}


#: The one level every position carries when the grouping axis is POOLED.
POOLED_LEVEL = "all"
#: The axis a pooled run is grouped by: one factor, one level. Named so that a
#: figure's x-axis and a table's level column say what happened ("all"), and
#: `axis_slug` is not `cm` — a pooled monoculture must not write `…_vs_cm.png`.
POOLED_AXIS = GroupAxis(
    name="Pooled", values={}, numeric=False, unit=None, slug="pooled",
    label="All positions",
)


class GroupingUnavailable(ValueError):
    """The grouping axis cannot be resolved; ``reason`` says which way.

    ``"no_sheet"``: no sample sheet at all. ``"unresolved"``: a sheet is there
    and `auto` could not pick a factor (ambiguous) — the message carries the
    candidates. A caller that keeps a legacy fallback for the first (the
    derived `cm_concentrations.csv` a pre-F2 experiment still has) gates on the
    field, not on the text.
    """

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


# Provenance: measured 2026-09-20 on a label-free experiment of 2026-09-15
# (group_by "none").
def group_map_or_pooled(
    source_dir: Path,
    config: dict | None,
    positions: Iterable[int | str],
) -> tuple[GroupAxis, dict[int, Any]]:
    """``(axis, {position: level})`` for a grouped OR a deliberately pooled run.

    `build_group_map` returns ``{}`` for three different situations, and five
    runners treated all three as "Metadata.txt is missing or has no usable
    rows" at rc=1: no sample sheet (a real error), a role `auto` could not
    resolve (a real error, with a different cause), and a POOLED axis —
    ``group_by: "none"``, or a sheet whose only varying column is a blocking
    factor — which is the documented, correct outcome for a single-condition
    experiment (wiki/Experiment-Factors.md). On one experiment with
    `group_by: "none"`, `growth_depth_analysis` returned rc=1 with that message
    against a complete 20-row sheet, and `reanalyse` stopped there.

    Pooled means ONE level for every position analysed — `POOLED_LEVEL` under
    `POOLED_AXIS` — so every per-level table, figure and statistic runs
    unchanged with a single group; dose-response views stay gated on
    `is_numeric_map` and skip with their stated reason. The two real errors
    raise `GroupingUnavailable` naming which one, so a runner reports the
    cause rather than a guess.

    Args:
        source_dir: The experiment's source directory holding the sample sheet.
        config: The experiment config, or ``None``; ``analysis.factors.group_by`` picks
            the factor.
        positions: The positions the run analyses (``3``, ``"03"`` or ``"Pos03"``). Read
            only for a pooled axis, where each gets `POOLED_LEVEL`; a value carrying no
            digits then raises ``ValueError``.
    """
    table = load_factors(source_dir, config)
    axis = group_axis(source_dir, config)
    if axis.values:
        return axis, {int(k): v for k, v in axis.values.items()}
    if not table.source:
        raise GroupingUnavailable(
            "no_sheet",
            f"no sample sheet: expected {' or '.join(SAMPLE_SHEET_NAMES)} in "
            f"{source_dir} — one row per position, the first column the position "
            "number. See wiki/Experiment-Factors.md.",
        )
    reason = table.unresolved.get("group_by")
    if reason:
        detail = next((w for w in table.warnings if "group_by" in w), reason)
        raise GroupingUnavailable(
            "unresolved", f"grouping axis unresolved ({reason}): {detail}"
        )
    values = {int(_position_number(p)): POOLED_LEVEL for p in positions}
    return replace(POOLED_AXIS, values=values), values


def _position_number(position: int | str) -> int:
    """``"Pos03"`` / ``"03"`` / ``3`` → ``3``; a chamber's ``"Pos04-02"`` → 10402.

    A sheet cell holding a chamber's name reads through the one name parser: its first digit run is the IMAGE, whose row every chamber
    inherits, so the chamber's own row would silently land on its image's.
    """
    if isinstance(position, int):
        return position
    if re.search(r"\d-\d", str(position)):
        number = parse_position_index(str(position))
        if number is None:
            raise ValueError(f"position {position!r} names no chamber")
        return number
    digits = re.search(r"\d+", str(position))
    if digits is None:
        raise ValueError(f"position {position!r} carries no number")
    return int(digits.group())


@dataclass(frozen=True)
class LevelCoverage:
    """How completely the sample sheet names a level for these positions.

    ``status``: ``"ungrouped"`` (no position has a level; run pooled silently), ``"grouped"`` (every position has one), or ``"partial"`` (a data
    error; ``missing`` names the uncovered positions, sorted, and is empty otherwise).
    A verdict, not a raise: each caller keeps its own error convention.

    """

    status: str
    missing: tuple[str, ...] = ()


#: Column ``growth_analysis`` writes on every ``growth_data.csv`` row: the median
#: number of tracked cells per frame in that position × channel × split.
SPARSE_CHANNEL_COLUMN = "cells_per_frame_median"

#: Default for ``growth_analysis.min_cells_per_frame`` (mirrors
#: ``config/store.py``): a position x channel whose median cells per frame is
#: below this is not a replicate of the condition. 20 sits in the empty gap
#: measured on one experiment: the one near-monoculture chamber held 2 cells per
#: frame, every real one 114-700.
MIN_CELLS_PER_FRAME = 20.0


def min_cells_per_frame(config: Mapping[str, Any] | None) -> float:
    """THE resolver for ``growth_analysis.min_cells_per_frame``, the threshold
    every caller of :func:`drop_sparse_channels` passes.

    ``is None``, not ``or``: a user's 0 turns the gate off and must survive. No
    config (a study aggregate, which has no single experiment's settings) gates
    at the default; no corpus config overrides it (57 read, 2026-10-15).

    Args:
        config: The experiment config, or ``None`` (the default, 20);
            ``growth_analysis.min_cells_per_frame`` is read.
    """
    raw = _section(config or {}, "growth_analysis").get("min_cells_per_frame")
    return MIN_CELLS_PER_FRAME if raw is None else float(raw)


#: The two ``growth_data.csv`` columns ``growth_analysis`` stamps on every row
#: from ``growth_analysis.excluded_positions``: the row's position
#: was declared out of every level statistic by the user, and why. A study
#: aggregate re-stamps them from each member's CURRENT config.
DECLARED_FLAG_COLUMN = "declared_excluded"
DECLARED_REASON_COLUMN = "declared_exclusion_reason"

#: Channel wildcard in an :class:`ExcludedPairs` set: a declared exclusion is
#: the WHOLE position, both strains, whatever a table calls its channels.
ANY_CHANNEL = "*"

class DeclaredExclusionError(ConfigRefusedError):
    """``growth_analysis.excluded_positions`` cannot be read as written. Raised,
    never defaulted: a declaration the code half-understands is the silent
    partial metadata the repo refuses (fail fast)."""


def format_position(position: int) -> str:
    """``2`` → ``"Pos02"``, ``10402`` → ``"Pos04-02"``: `io.names.position_name`.

    How a declared position is named in every report.

    Args:
        position: A position number (anything ``int()`` accepts).
    """
    return position_name(position)


def declared_exclusions(
    config: Mapping[str, Any] | None, *, quiet: bool = False
) -> dict[int, str]:
    """THE resolver for ``growth_analysis.excluded_positions``:
    ``{position number: reason}``.

    A position the user excludes, with a reason, leaves every pooled / per-level
    statistic, fit and summary figure, exactly as a sparse chamber does, and
    nothing else: its per-position analysis stays, as the proof of the reason.
    The whole position — both strains.

    Raises :class:`DeclaredExclusionError` on anything it cannot read exactly:
    a non-list, an entry without a position number, a blank reason (a reason is
    REQUIRED — an exclusion nobody can explain is not reproducible), the same
    position twice, or a position the experiment does not select
    (``positions.selected`` as the config file holds it, when it lists any; a
    typo must not exclude nothing silently). A run's ``--positions`` narrows the
    run, not the experiment, so it is not what the entry is checked against.
    When the file selects none, a position the tree on disk does not hold is
    WARNED about, never refused (`unknown_declared_positions`). An
    entry naming an image cut into chambers excludes each of its SELECTED
    chambers that has no entry of its own, one selected later included, and the
    log says so; with none of them selected it is refused by the image's name.

    Args:
        config: The experiment config, or ``None`` (nothing excluded);
            ``growth_analysis.excluded_positions`` is read and checked against
            the file's ``positions.selected`` when that list is not empty, else
            against the positions on disk (a warning; no tree, no check).
        quiet: True logs neither note (an image's entry handed to its chambers,
            a position not on disk), for a VERIFIER whose stage logged them when
            it ran; a later read in the same process still logs them. What is refused is refused either way.
    """
    return _position_reasons(
        config, "growth_analysis", "excluded_positions", DeclaredExclusionError,
        quiet=quiet,
    )


def _position_reasons(
    config: Mapping[str, Any] | None,
    section: str,
    key: str,
    error: type[DeclaredExclusionError],
    *,
    quiet: bool = False,
) -> dict[int, str]:
    """``{position number: reason}`` from a ``[{"position", "reason"}]`` list at
    ``<section>.<key>``: the one parser of a declared position list, shared by
    :func:`declared_exclusions` and :func:`reporter_exclusions`. Raises *error*
    (naming the key) on a non-list, an entry naming no position, a blank reason,
    a position named twice, or one the file's ``positions.selected`` does not
    list (`_file_positions_int`: never a run's ``--positions``); with none
    selected, warns about one the tree on disk does not hold. An entry
    naming an image cut into chambers is read as its selected chambers', before
    the check (`_hand_images_to_chambers`). ``quiet``
    logs neither of its two notes."""
    name = f"{section}.{key}"
    form = f'{name} is a list of {{"position": "Pos02", "reason": "<why>"}}'
    raw = _section(config or {}, section).get(key)
    if raw is None:
        return {}
    if not isinstance(raw, list):
        raise error(f"{form}; got {type(raw).__name__}")
    out: dict[int, str] = {}
    for i, entry in enumerate(raw):
        if not isinstance(entry, Mapping):
            raise error(f"{form}; entry {i} is {entry!r}")
        if (shown := shown_chamber_refusal(entry.get("position"))) is not None:
            raise error(f"{name}: {shown}")
        pos = _parse_position_index(entry.get("position", ""))
        if pos is None:
            raise error(
                f"{form}; entry {i} names no position: {entry.get('position')!r}"
            )
        reason = entry.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise error(
                f"{name}: {format_position(pos)} has no reason. A reason is "
                "required — it is what every report and figure says about the "
                "exclusion."
            )
        if pos in out:
            raise error(f"{name} names {format_position(pos)} twice")
        out[pos] = " ".join(reason.split())
    from .scope import _file_positions_int  # one resolver

    selected = _file_positions_int(config or {})
    out = _hand_images_to_chambers(name, out, config or {}, selected, quiet=quiet)
    unknown = unknown_declared_positions(out, selected)
    if unknown:
        raise error(
            f"{name} names {', '.join(map(format_position, unknown))}, not one of "
            f"this experiment's positions ({', '.join(map(format_position, selected))})"
        )
    if out and not selected and not quiet:
        _warn_declared_positions_not_on_disk(name, out, config or {})
    return out


#: (key, source directory, image, chambers given its entry) already named: the
#: parser runs on every gate a stage builds, the warning once per process.
_WARNED_CHAMBER_HANDOFF: set[tuple[str, str, str, tuple[str, ...]]] = set()


def _hand_images_to_chambers(
    name: str,
    declared: Mapping[int, str],
    config: Mapping[str, Any],
    selected: Iterable[int],
    *,
    quiet: bool = False,
) -> dict[int, str]:
    """*declared* with each image cut into chambers handed to its selected chambers.

    An image cut into chambers is not itself a position, its chambers are (user
    decision): its entry excludes each SELECTED chamber without an
    entry of its own, its reason copied verbatim, and the image's own entry
    goes. A chamber's own entry wins. Selected is *selected*, the positions the
    config file selects (`_file_positions_int`), read at every run, so a chamber
    ticked after the entry was written takes it with no save in between (user
    2026-12-07); an empty selection selects every chamber. An
    unselected chamber takes nothing, so it is never refused by a name the user
    never typed. An image none of whose chambers is selected keeps its own
    entry, which the caller refuses by the image's name, as the webapp's
    Pipeline Settings save does: that save keeps the image's line as typed. A
    config an older save rewrote into a line per chamber gives the same map,
    so a stage's job record (`replicate_gate_record`) is the one either
    spelling gives. Named in the log once per process, and not at all when
    ``quiet``, which leaves the naming to a later read.

    Args:
        name: The key, ``<section>.<key>``, for the log line.
        declared: ``{position number: reason}`` as the list declares it.
        config: The experiment config; its chambers are
            `scope.chambered_images`'s.
        selected: The position numbers the config file selects, chambers
            expanded; empty means every position.
        quiet: True hands the entries over without naming them in the log.
    """
    images = chambered_images(config) if declared else {}
    chosen = {int(n) for n in selected}
    out = dict(declared)
    for image, chambers in images.items():
        image_n = _parse_position_index(image)
        if image_n is None or int(image_n) not in out:
            continue
        numbered = [
            (chamber, int(n)) for chamber in chambers
            if (n := _parse_position_index(chamber)) is not None
        ]
        if chosen and not any(n in chosen for _c, n in numbered):
            continue  # refused by the caller, naming the image
        reason = out.pop(int(image_n))
        handed: list[str] = []
        own: list[str] = []
        unselected: list[str] = []
        for chamber, n in numbered:
            if n in declared:
                own.append(chamber)
            elif chosen and n not in chosen:
                unselected.append(chamber)
            else:
                out[n] = reason
                handed.append(chamber)
        from friendchip.config.adapters import source_dir_path

        key = (name, str(source_dir_path(config)), image, tuple(handed))
        if quiet or key in _WARNED_CHAMBER_HANDOFF:
            continue
        _WARNED_CHAMBER_HANDOFF.add(key)
        logger.warning(
            "%s: %s is cut into chambers, so its entry excludes %s (reason: %s)%s%s",
            name, image, ", ".join(handed) or "none of them", reason,
            f"; a chamber's own entry kept: {', '.join(own)}" if own else "",
            f"; not selected: {', '.join(unselected)}" if unselected else "",
        )
    return out


def unknown_declared_positions(
    declared: Iterable[int], known: Iterable[int]
) -> list[int]:
    """The declared positions *known* does not hold, sorted: THE test of "is
    each position a declared exclusion names a real one?".

    One rule for every place that checks a declared position list
    (``growth_analysis.excluded_positions``,
    ``acquisition.reporter_excluded_positions``): the runners against the
    positions the config file selects, the webapp against the positions the
    same save selects, and, when the file selects none, the runners against the
    positions on disk. An empty *known* holds nothing to check against, so
    nothing is unknown.

    Args:
        declared: The position numbers the declaration names.
        known: The position numbers they are checked against.
    """
    have = set(known)
    if not have:
        return []
    return sorted({int(p) for p in declared} - have)


def _positions_on_disk(config: Mapping[str, Any]) -> tuple[list[int], list[str]]:
    """The position numbers this experiment's tree holds, and the roots listed:
    the ``PosNN`` directories under its TIFF root (``paths.tiff_directory``) and
    its tracking root, which is what a stage reads when ``positions.selected``
    lists none. The roots are named as a warning names them (the TIFF root with
    its key), only those that exist. Empty when the config names no source
    directory, neither root exists, or one cannot be listed."""
    from friendchip.config.adapters import source_dir_path

    from .scope import (
        _discover_tracking_positions,
        _resolve_tracking_root,
        _tiff_root,
    )

    src = source_dir_path(config)
    if src is None:
        return [], []
    found: set[int] = set()
    listed: list[str] = []
    try:
        for root, label in (
            (_tiff_root(config, src), " (paths.tiff_directory)"),
            (_resolve_tracking_root(src), ""),
        ):
            if root is not None and root.is_dir():
                # Every folder, a cut image's too: this asks whether a position the
                # sheet declares exists on disk at all.
                found.update(p for p, _ in _discover_tracking_positions(root, config=None))
                listed.append(f"{root}{label}")
    except OSError:
        return [], []
    return sorted(found), listed


#: (key, source directory, unknown positions) already warned about: the check
#: runs on every gate a stage builds, the warning once per process.
_WARNED_NOT_ON_DISK: set[tuple[str, str, tuple[int, ...]]] = set()


def _warn_declared_positions_not_on_disk(
    name: str, declared: Iterable[int], config: Mapping[str, Any]
) -> None:
    """With no positions selected, WARN about a declared position the tree does
    not hold: a warning, never a refusal (a user decision). A run then reads
    every position on disk, so such an entry excludes nothing; a tree that
    holds no position yet checks nothing. The warning names the experiment and
    the roots it listed: a batch log holds many experiments, and
    the TIFF root is ``paths.tiff_directory``, not always ``Tiff/``."""
    on_disk, roots = _positions_on_disk(config)
    unknown = unknown_declared_positions(declared, on_disk)
    if not unknown:
        return
    from friendchip.config.adapters import source_dir_path

    src = source_dir_path(config)
    key = (name, str(src), tuple(unknown))
    if key in _WARNED_NOT_ON_DISK:
        return
    _WARNED_NOT_ON_DISK.add(key)
    logger.warning(
        "%s names %s, not one of the positions on disk in the experiment at %s "
        "(%s: the PosNN folders under %s); positions.selected lists none, so the "
        "entry is not refused, and it excludes nothing — check it for a typo",
        name, ", ".join(map(format_position, unknown)), src,
        ", ".join(map(format_position, on_disk)), " and ".join(roots),
    )


#: The column a per-position reporter table (the depth x time map, its edge and
#: steady-state tables) carries: the row's position is declared out of every
#: pooled REPORTER statistic (``acquisition.reporter_excluded_positions``); its
#: growth rows are untouched.
REPORTER_FLAG_COLUMN = "reporter_excluded"


class ReporterExclusionError(DeclaredExclusionError):
    """``acquisition.reporter_excluded_positions`` cannot be read as written.
    A :class:`DeclaredExclusionError`, so a stage that already refuses an
    unreadable declaration refuses this one too."""


def reporter_exclusions(config: Mapping[str, Any] | None) -> dict[int, str]:
    """THE resolver for ``acquisition.reporter_excluded_positions``:
    ``{position number: reason}``.

    A position listed here keeps its growth, its tracks and every non-reporter
    output; only its REPORTER readout (each reporter minus either background, and
    the promoter activity built on it) leaves every pooled reporter statistic,
    level summary and per-level reporter figure, which name it with the reason.
    Its per-position reporter outputs stay, flagged. For a field-wide glow over
    one position's fluorescence that leaves its Phase, and so its growth, fine.
    Read whether or not ``acquisition.fluorescence_is_expression`` is on (a bad
    entry is refused either way); a stage applies it only when there are
    reporters.

    Raises :class:`ReporterExclusionError` on exactly what
    :func:`declared_exclusions` refuses: a non-list, an entry naming no
    position, a blank reason, a position twice, or one not selected.

    Args:
        config: The experiment config, or ``None`` (nothing excluded);
            ``acquisition.reporter_excluded_positions`` is read and checked
            against the file's ``positions.selected`` when that list is not
            empty, else against the positions on disk (a warning).
    """
    return _position_reasons(
        config, "acquisition", "reporter_excluded_positions", ReporterExclusionError
    )


def reporter_exclusion_details(excluded: Mapping[int, str] | None) -> dict[str, str]:
    """``{"Pos10": reason}`` for a stage's ``details["reporter_excluded"]``: the
    declaration, whether or not the stage's rows held that position.

    Args:
        excluded: ``{position number: reason}`` (:func:`reporter_exclusions`);
            ``None`` gives ``{}``.
    """
    return {format_position(p): r for p, r in sorted((excluded or {}).items())}


def log_reporter_exclusions(
    excluded: Mapping[int, str] | None, stage: str
) -> dict[str, str]:
    """Name each reporter-only exclusion WITH its reason in the run log, once per
    stage, and return :func:`reporter_exclusion_details` for ``details``.

    Args:
        excluded: ``{position number: reason}`` (:func:`reporter_exclusions`).
        stage: The stage name that starts each warning.
    """
    details = reporter_exclusion_details(excluded)
    for label, reason in details.items():
        logger.warning(
            "%s: %s's reporter readout is declared excluded "
            "(acquisition.reporter_excluded_positions) — left out of every pooled "
            "reporter statistic and figure; its growth and per-position outputs "
            "are kept. Reason: %s", stage, label, reason,
        )
    return details


def reporter_row_mask(frame: Any, excluded: Mapping[int, str] | None) -> Any:
    """Per row of ``frame``: is its position's reporter readout declared out
    (:func:`reporter_exclusions`)? A boolean Series on ``frame``'s index; the
    position is read as :func:`declared_row_mask` reads it.

    Args:
        frame: A pandas DataFrame with a ``position_numeric`` or ``position`` column.
        excluded: ``{position number: reason}``; empty or ``None`` matches nothing.
    """
    return declared_row_mask(frame, dict(excluded or {}))


#: The ``growth_data.csv`` / aggregate column a STUDY row carries when its own
#: experiment declared the row's split a dose split (``analysis.factors.dose_splits``);
#: ``growth_aggregate`` re-stamps it from each member's CURRENT config, as it does
#: the declared exclusions.
DOSE_SPLIT_COLUMN = "dose_split"

#: The second threshold the baseline-relative outputs are also read at, beside
#: ``min_cells_per_frame`` (user 2026-11-05: "keep 20 and report the
#: gain at 40 beside it"). Runner-internal on purpose, with NO config key: it is a
#: sensitivity row, not a setting. A user-chosen gate stricter than this keeps its
#: own threshold (:func:`sensitivity_gate`). No chamber leaves any estimate, fit
#: or figure statistic because of it; the rows it makes are tagged ``min_cells_gate``.
SENSITIVITY_MIN_CELLS = 40.0


def dose_splits(config: Mapping[str, Any] | None) -> tuple[str, ...]:
    """THE resolver for ``analysis.factors.dose_splits``: the split
    tokens the dose applies in, spelled as every analysis spells a split
    (``sanitize_split_label``: ``starvedDrug`` -> ``starveddrug``), sorted,
    de-duplicated.

    EMPTY MEANS UNKNOWN, not "no dose": an experiment that has declared nothing
    has not said which of its splits carry the treatment, and a name is no
    declaration. Callers that need the difference say so (``growth_model`` fits
    every split then; the coupled gate applies to none).

    Args:
        config: The experiment config, or ``None`` (nothing declared);
            ``analysis.factors.dose_splits`` is read, blank entries dropped.
    """
    from friendchip.io.splits import sanitize_split_label

    raw = (_section(config or {}, "analysis").get("factors") or {}).get("dose_splits") or []
    return tuple(sorted({
        tok for v in raw if str(v).strip()
        if (tok := sanitize_split_label(str(v)))
    }))


def coupled_partners(
    cells: Mapping[str, Any], channels: Iterable[str] | None = None
) -> frozenset[str]:
    """The channels of ONE position that are a prototroph + auxotroph pair, or
    nothing: exactly one prototroph and at least one auxotroph,
    each by the SAMPLE SHEET's ``Culture`` (``cells`` is one position's
    ``{channel: role or {"role": ...}}``), never by the fluorophore. Auxotroph +
    auxotroph and a monoculture return the empty set.

    ``channels`` restricts to the channels the run selected: a sheet may name a
    strain whose channel was never acquired.

    Args:
        cells: One position's channels and roles, ``{channel: role}`` or ``{channel:
            {"role": role}}`` (the identity record's shape). Roles other than
            ``prototroph`` and ``auxotroph`` are ignored.
        channels: The channels the run selected; ``None`` considers every channel in
            *cells*.
    """
    keep = set(channels) if channels is not None else None

    def role_of(v: Any) -> str:
        return str((v.get("role") if isinstance(v, Mapping) else v) or "")

    protos = [c for c, v in cells.items()
              if role_of(v) == "prototroph" and (keep is None or c in keep)]
    auxos = [c for c, v in cells.items()
             if role_of(v) == "auxotroph" and (keep is None or c in keep)]
    return frozenset(protos + auxos) if len(protos) == 1 and auxos else frozenset()


class ReplicateGate(NamedTuple):
    """Which position x channel rows may enter a LEVEL statistic: the sparse
    threshold, the user's declared exclusions AND the coupling of a
    prototroph + auxotroph pair, carried together so no consumer can apply one
    and not the others. Build it with
    :func:`replicate_gate` (one experiment) or :func:`study_replicate_gate`; no
    other module constructs one (``ACoupledPairLeavesTogetherTests``).

    ``excluded`` is ``{position number: reason}``; ``None`` means the rows carry
    their own declaration (``DECLARED_FLAG_COLUMN`` / ``DECLARED_REASON_COLUMN``,
    stamped per member by ``growth_aggregate``), the study case.

    ``roles`` is ``{position: {channel: role}}`` from the sample sheet and
    ``dose_splits`` the declared dose split tokens (:func:`dose_splits`). For an
    experiment both are resolved here and EMPTY means unknown (no coupling).
    ``None`` is the study case again: the rows carry ``identity_role`` and
    ``DOSE_SPLIT_COLUMN``.
    """

    min_cells: float
    excluded: Mapping[int, str] | None = None
    roles: Mapping[int, Mapping[str, str]] | None = None
    dose_splits: tuple[str, ...] | None = None
    #: ``{chamber number: shown name}`` (`chamber_labels`): how a
    #: figure caption names a chamber the gate or its verdict left out.
    labels: Mapping[int, str] | None = None


def _experiment_roles(
    config: Mapping[str, Any] | None, *, allow_sheet: bool = True, quiet: bool = False
) -> dict[int, dict[str, str]]:
    """``{position: {channel: role}}`` for the coupled gate: the identity record
    the analyses were drawn by, else — only when ``allow_sheet`` — the sheet now
    (the door ``cell_identity``, which WARNS about a sheet it cannot read unless
    ``quiet``; the record is a quiet JSON read, so a gate built where no dose
    split is declared, every ``status`` call, never reads the sheet). Empty when
    the config names no source directory."""
    from friendchip.config.adapters import source_dir_path

    if not config:
        return {}
    src = source_dir_path(config)
    if src is None:
        return {}
    record = read_cell_identity(src / ANALYSIS_DIR_NAME)
    if record is not None:
        return {
            int(pos): {str(ch): str((c or {}).get("role") or "") for ch, c in cells.items()}
            for pos, cells in (record.get("positions") or {}).items()
        }
    if not allow_sheet:
        return {}
    try:
        identity = cell_identity(src, dict(config), quiet=quiet)
    except (OSError, ValueError):
        return {}
    return {
        int(pos): {ch: str(c.get("role") or "") for ch, c in cells.items()}
        for pos, cells in identity.items()
    }


def replicate_gate(
    config: Mapping[str, Any] | None, *, read_sheet: bool = True, quiet: bool = False
) -> ReplicateGate:
    """The gate one experiment's runners pass to :func:`drop_sparse_channels` /
    :func:`sparse_channel_pairs`. Raises :class:`DeclaredExclusionError` on an
    unreadable declaration.

    The roles come from the identity record the analyses were drawn by, else the
    live sheet when a dose split is declared and ``read_sheet`` is True. A STATUS
    read passes ``read_sheet=False``: it judges "armed" from what the analyses
    were drawn with ([INV-21]: it reads, it decides no work), and the sheet reader
    warns on the console, which `friendchip status --json` must not carry.

    Args:
        config: The experiment config, or ``None``. It supplies the threshold
            (``growth_analysis.min_cells_per_frame``), the declared exclusions, the dose
            splits, and the source directory whose identity record (or sample sheet)
            gives the roles.
        read_sheet: False reads only the identity record, never the live sample sheet
            (the status read); True also reads the sheet when there is no record and a
            dose split is declared.
        quiet: True reads the sheet, where ``read_sheet`` lets it, and the declared
            exclusions without logging their warnings: the same roles and
            exclusions, so the same gate, for a VERIFIER whose stage logged them
            when it ran. ``read_sheet=False`` is not that: with no
            identity record it leaves the roles empty, a different gate from the
            one the run recorded.
    """
    splits = dose_splits(config)
    return ReplicateGate(
        min_cells_per_frame(config), declared_exclusions(config, quiet=quiet),
        _experiment_roles(
            config, allow_sheet=bool(splits) and read_sheet, quiet=quiet
        ),
        splits,
        chamber_labels(config) or None,
    )


def study_replicate_gate(min_cells: float | None = None) -> ReplicateGate:
    """The gate for a study aggregate: the default threshold (no single
    experiment's settings apply) and each row's own declaration, role and dose
    split columns. ``min_cells`` overrides the threshold (the CLI's).

    Args:
        min_cells: The cells-per-frame threshold; ``None`` uses the default, 20.
    """
    return ReplicateGate(
        MIN_CELLS_PER_FRAME if min_cells is None else float(min_cells), None, None, None
    )


def count_only_gate(min_cells: float | None) -> ReplicateGate:
    """A gate that judges the COUNT alone: no declaration, no pairing. For a
    reader that reports each effect on its own (the warehouse's
    ``below_min_cells`` flag; ``growth_significance``'s ``gate=None`` off switch,
    ``min_cells`` 0).

    Args:
        min_cells: The cells-per-frame threshold; ``None`` gives 0, which turns the
            count off.
    """
    return ReplicateGate(0.0 if min_cells is None else min_cells, {}, {}, ())


def pair_gate(
    min_cells: float | None,
    roles: Mapping[int, Mapping[str, str]],
    splits: Iterable[str],
    excluded: Mapping[int, str] | None = None,
) -> ReplicateGate:
    """The count AND the pairing for a reader that holds an experiment's roles and
    dose splits as data, not as a config (the warehouse's ``partner_below_min_cells``
    column). ``excluded`` is the member's declared positions: a declared
    chamber leaves before the pairing is judged, as in every runner, so it is never
    also reported as a partner's casualty (the warehouse flag).

    Args:
        min_cells: The cells-per-frame threshold; ``None`` gives 0, which turns the
            count off.
        roles: The experiment's ``{position: {channel: role}}`` (for example from
            `roles_of_identity_rows`).
        splits: The experiment's declared dose split tokens; empty means unknown, so no
            pair is judged.
        excluded: The member's declared ``{position number: reason}``; ``None`` declares
            nothing.
    """
    return ReplicateGate(
        0.0 if min_cells is None else min_cells, dict(excluded or {}),
        dict(roles), tuple(splits),
    )


def roles_of_identity_rows(rows: Iterable[Mapping[str, Any]]) -> dict[int, dict[str, str]]:
    """``{position: {channel: role}}`` from :func:`identity_rows` (the warehouse's
    ``cell_identity`` rows, ``identity_role`` per position x channel).

    Args:
        rows: Mappings with ``position``, ``channel`` and ``identity_role`` (a missing
            role reads ``""``), such as the warehouse's ``cell_identity`` rows.
    """
    out: dict[int, dict[str, str]] = {}
    for row in rows:
        out.setdefault(int(row["position"]), {})[str(row["channel"])] = str(
            row.get("identity_role") or ""
        )
    return out


def default_replicate_gate() -> ReplicateGate:
    """The placeholder a settings dataclass holds before ``_build_settings`` fills
    in the real gate: the default threshold, nothing declared, no pairing."""
    return count_only_gate(MIN_CELLS_PER_FRAME)


def sensitivity_gate(gate: ReplicateGate) -> ReplicateGate:
    """``gate`` with the sensitivity threshold: the SAME door, so the coupling
    comes with it by construction. Never looser than the user's own.

    Args:
        gate: The run's gate (`replicate_gate` or `study_replicate_gate`); only its
            threshold changes, raised to 40 unless it is already higher.
    """
    return gate._replace(min_cells=max(float(gate.min_cells or 0.0), SENSITIVITY_MIN_CELLS))


def coupling_armed(gate: ReplicateGate) -> bool:
    """Can this gate couple anything: a prototroph + auxotroph pair is bound AND
    a dose split is declared. A study gate is armed (its rows decide).

    Args:
        gate: A gate built in this module; a study gate (``roles`` or ``dose_splits`` is
            ``None``) is always armed.
    """
    if gate.roles is None or gate.dose_splits is None:
        return True
    return bool(gate.dose_splits) and any(
        coupled_partners(cells) for cells in gate.roles.values()
    )


def replicate_gate_record(gate: ReplicateGate) -> dict[str, Any]:
    """What a resume / verification record fingerprints of the gate. The
    declaration sits beside the threshold: a record that carried only the
    threshold would call a stage "already done" after the user declared an
    exclusion, and the declaration would never be honoured.

    A key is present only when it applies, so every record written before it
    existed still matches an experiment where it does not — adding a key
    unconditionally would have called each one stale and re-measured, e.g., every
    radius sweep in the corpus. ``excluded_positions`` is there when something is
    declared; ``partner_gate`` (+ the splits it covers, and the sensitivity
    threshold the baseline-relative outputs add) when the coupling is ARMED, i.e.
    a pair is bound and a dose split declared.

    Args:
        gate: The gate the stage ran with.
    """
    record: dict[str, Any] = {
        "min_cells_per_frame": float(gate.min_cells),  # gate-record-exempt: the one builder
    }
    if gate.excluded:
        record["excluded_positions"] = {
            format_position(p): r for p, r in sorted(gate.excluded.items())
        }
    if gate.roles is not None and gate.dose_splits is not None and coupling_armed(gate):  # a study gate: the rows decide
        record["partner_gate"] = "coupled"
        record["partner_gate_splits"] = list(gate.dose_splits)
        record["sensitivity_min_cells"] = SENSITIVITY_MIN_CELLS
    return record


def declared_exclusion_details(gate: ReplicateGate) -> dict[str, str]:
    """``{"Pos02": reason}`` for a stage's ``details["declared_excluded"]`` —
    the declaration, whether or not the stage's rows held that position.

    Args:
        gate: The stage's gate; its ``excluded`` map is read (``None`` gives ``{}``).
    """
    return {format_position(p): r for p, r in sorted((gate.excluded or {}).items())}


def log_declared_exclusions(gate: ReplicateGate, stage: str) -> dict[str, str]:
    """Name each declared exclusion WITH its reason in the run log, once per
    stage, and return :func:`declared_exclusion_details` for ``details``.

    Args:
        gate: The stage's gate; its ``excluded`` map is read.
        stage: The stage name that starts each warning.
    """
    details = declared_exclusion_details(gate)
    for label, reason in details.items():
        logger.warning(
            "%s: %s is declared excluded (growth_analysis.excluded_positions) — "
            "left out of every per-level statistic and summary figure; its "
            "per-position outputs are kept. Reason: %s", stage, label, reason,
        )
    return details


def report_coupled(
    log: Any,
    where: str,
    key: str,
    verdict: SparseChannelVerdict,
    coupled_excluded: dict[str, list[str]],
    notes: dict[str, str],
) -> None:
    """Name what the coupled gate did for one split, once, in the
    run log and in the stage's ``details``: the rows a partner took out go to
    ``coupled_excluded[key]``; a pair that was bound but could not be judged (no
    dose split known) goes to ``notes[key]`` beside the sparse gate's own note,
    never silent. ``log`` is the runner's logger, ``where`` its log prefix.

    Args:
        log: The runner's logger; both warnings go to it.
        where: The log-line prefix naming the stage and split, the split worded by
            `split_log_phrase` (e.g. ``"Depth analysis, split 'starved'"``).
        key: The entry this split is recorded under in *coupled_excluded* and *notes*
            (the split label, ``"root"`` for an unsplit run).
        verdict: The split's `drop_sparse_channels` verdict (``coupled`` and
            ``coupling`` are read).
        coupled_excluded: The stage's per-split ``coupled_excluded`` details; mutated,
            ``coupled_excluded[key]`` set when any row was coupled.
        notes: The stage's per-split gate notes; mutated, the "not applied" reason
            appended to ``notes[key]``.
    """
    if verdict.coupled:
        log.warning(
            "%s: left %d position/channel(s) out of the level statistics because "
            "their prototroph / auxotroph partner is below "
            "growth_analysis.min_cells_per_frame (coupled gate): %s",
            where, len(verdict.coupled), ", ".join(verdict.coupled),
        )
        coupled_excluded[key] = list(verdict.coupled)
    note_coupling(log, where, key, verdict, notes)


#: How each gate's entry in ``details["sparse_gate_notes"]`` starts, so a reader
#: printing one split's notes can tell which gate could not run.
COUPLED_NOTE_PREFIX = "coupled gate "
SPARSE_NOTE_PREFIX = "sparse-channel gate: "


def _add_gate_note(log: Any, where: str, key: str, entry: str, notes: dict[str, str]) -> None:
    """Append ``entry`` to ``notes[key]`` (``"; "``-joined) and log it, unless that
    split already holds it. A substring test, not a split on the separator: a
    reason may itself hold ``"; "``."""
    held = notes.get(key, "")
    if entry in held:
        return
    if log is not None:
        log.warning("%s: %s", where, entry)
    notes[key] = "; ".join(x for x in (held, entry) if x)


def _note_keys(frame: Any) -> list[str]:
    """The split keys a verdict drawn over ``frame`` is noted under: each row's
    ``split_label`` as written, ``"root"`` for a row with none (and for a frame
    without the column)."""
    keys = {"root"}
    if frame is not None and "split_label" in getattr(frame, "columns", ()):
        keys = {
            "root" if v is None or v != v or not str(v).strip() else str(v).strip()  # NaN check
            for v in frame["split_label"].unique()
        } or {"root"}
    return sorted(keys)


def note_coupling(
    log: Any, where: str, key: str, verdict: SparseChannelVerdict, notes: dict[str, str]
) -> None:
    """The coupled gate's "not applied" reason for one split: a pair
    is bound but no dose split is declared, so the partner is judged by nothing.
    Said once per split, in the log and in ``notes[key]`` beside the sparse
    gate's own note (`note_sparse`), under the one key every gating stage
    reports, ``details["sparse_gate_notes"]``; the entry starts with
    ``COUPLED_NOTE_PREFIX`` so it names its gate. A second call for
    the same key and reason adds nothing, so a stage that gates once per metric
    or per figure says it once. `report_coupled` calls it; a stage that names
    its coupled rows its own way calls it directly.

    Args:
        log: The runner's logger, or ``None`` to record the note without a log
            line (a caller that logs once per key itself).
        where: The log-line prefix naming the stage and split.
        key: The split label the note is recorded under (``"root"`` for an
            unsplit run).
        verdict: A `drop_sparse_channels` verdict (``coupling`` is read).
        notes: The stage's per-split gate notes; mutated, the reason appended to
            ``notes[key]``.
    """
    if not verdict.coupling.startswith("not applied"):
        return
    _add_gate_note(log, where, key, COUPLED_NOTE_PREFIX + verdict.coupling, notes)


def note_coupling_by_split(
    log: Any, where: str, frame: Any, verdict: SparseChannelVerdict, notes: dict[str, str]
) -> None:
    """`note_coupling` for each split ``frame`` holds, for a verdict drawn over
    a table that spans splits: the key is the row's ``split_label`` as
    written, ``"root"`` for a row with none (and for a table without the column).

    Args:
        log: The runner's logger, or ``None`` to record without a log line.
        where: The log-line prefix naming the stage; the split is appended.
        frame: The pandas DataFrame the verdict was drawn over; its
            ``split_label`` column is read.
        verdict: That frame's `drop_sparse_channels` verdict.
        notes: The stage's per-split gate notes; mutated.
    """
    if not verdict.coupling.startswith("not applied"):
        return
    for key in _note_keys(frame):
        note_coupling(log, f"{where}, split {key}", key, verdict, notes)


def note_sparse(
    log: Any, where: str, key: str, verdict: SparseChannelVerdict, notes: dict[str, str]
) -> None:
    """The sparse gate's own "could not run" reason for one split: no
    count table, or a table without the cell-count column, so no position was
    judged sparse. Said once per split, in the log and in ``notes[key]`` beside
    the coupled gate's note (`note_coupling`), under the one key every gating
    stage reports, ``details["sparse_gate_notes"]``; the entry starts with
    ``SPARSE_NOTE_PREFIX`` so it names its gate. A gate switched off
    (``min_cells_per_frame`` 0) has no reason and adds nothing, as does a second
    call for the same key and reason (a stage that gates once per metric).

    Args:
        log: The runner's logger, or ``None`` to record the note without a log
            line (a caller that logs once per key itself).
        where: The log-line prefix naming the stage and split.
        key: The split label the note is recorded under (``"root"`` for an
            unsplit run).
        verdict: A `drop_sparse_channels` verdict (``applied`` and ``reason`` are
            read).
        notes: The stage's per-split gate notes; mutated, the reason appended to
            ``notes[key]``.
    """
    if verdict.applied or not verdict.reason:
        return
    _add_gate_note(log, where, key, SPARSE_NOTE_PREFIX + verdict.reason, notes)


def note_sparse_by_split(
    log: Any, where: str, frame: Any, verdict: SparseChannelVerdict, notes: dict[str, str]
) -> None:
    """`note_sparse` for each split ``frame`` holds, for a verdict drawn over a
    table that spans splits: keyed as `note_coupling_by_split` keys.

    Args:
        log: The runner's logger, or ``None`` to record without a log line.
        where: The log-line prefix naming the stage; the split is appended.
        frame: The pandas DataFrame the verdict was drawn over; its
            ``split_label`` column is read.
        verdict: That frame's `drop_sparse_channels` verdict.
        notes: The stage's per-split gate notes; mutated.
    """
    if verdict.applied or not verdict.reason:
        return
    for key in _note_keys(frame):
        note_sparse(log, f"{where}, split {key}", key, verdict, notes)


def declared_row_mask(frame: Any, excluded: Mapping[int, str] | None) -> Any:
    """Per row of ``frame``: is its position declared excluded? ``excluded``
    ``None`` reads the rows' own ``DECLARED_FLAG_COLUMN`` (a study aggregate).
    A boolean Series on ``frame``'s index; a frame without a position column
    (or without the flag, in the study case) matches nothing.

    Args:
        frame: A pandas DataFrame; the position is read from ``position_numeric`` when
            present, else ``position`` (a number or ``PosNN``).
        excluded: ``{position number: reason}`` from the gate. ``None`` reads each row's
            own ``declared_excluded`` flag instead (a study aggregate); an empty map
            matches nothing.
    """
    import pandas as pd  # this module stays importable without pandas

    index = getattr(frame, "index", None)
    if frame is None or frame.empty:
        return pd.Series(False, index=index, dtype=bool)
    if excluded is None:
        if DECLARED_FLAG_COLUMN not in frame.columns:
            return pd.Series(False, index=index, dtype=bool)
        flag = frame[DECLARED_FLAG_COLUMN]
        return flag.map(_truthy).astype(bool)
    if not excluded:
        return pd.Series(False, index=index, dtype=bool)
    pos_col = next((c for c in ("position_numeric", "position") if c in frame.columns), None)
    if pos_col is None:
        return pd.Series(False, index=index, dtype=bool)
    numbers = _position_series(frame[pos_col])
    return numbers.isin(list(excluded)).fillna(False).astype(bool)


def stamp_declared_exclusions(frame: Any, excluded: Mapping[int, str]) -> Any:
    """``frame`` with ``DECLARED_FLAG_COLUMN`` (bool) and
    ``DECLARED_REASON_COLUMN`` (the reason, ``""`` when not declared) from
    ``excluded`` (``{position number: reason}``) — the flag + reason every
    ``growth_data.csv`` row carries, re-stamped by a study aggregate from each
    member's current config. Overwrites any earlier stamp: the declaration is
    config, and the current config is the truth.

    Args:
        frame: A pandas DataFrame of growth rows with a ``position`` column; copied, not
            modified. ``None`` is returned as is.
        excluded: ``{position number: reason}``, the experiment's current declaration
            (`declared_exclusions`).
    """
    if frame is None:
        return frame
    out = frame.copy()
    if out.empty:
        out[DECLARED_FLAG_COLUMN] = []
        out[DECLARED_REASON_COLUMN] = []
        return out
    mask = declared_row_mask(out, excluded)
    nums = (
        _position_series(out["position"]) if "position" in out.columns
        else [float("nan")] * len(out)
    )
    out[DECLARED_FLAG_COLUMN] = mask.to_numpy()
    out[DECLARED_REASON_COLUMN] = [
        (excluded or {}).get(int(n), "") if (m and n == n) else ""  # NaN check
        for n, m in zip(nums, mask.to_numpy(), strict=True)
    ]
    return out


def stamp_dose_splits(frame: Any, splits: Iterable[str]) -> Any:
    """``frame`` with ``DOSE_SPLIT_COLUMN`` (bool): is the row's split one of
    ``splits`` (:func:`dose_splits`, sanitised tokens)? Re-stamped by a study
    aggregate from each member's CURRENT config, like the declared exclusions, so
    the coupled gate reads each row's own experiment.

    Args:
        frame: A pandas DataFrame of growth rows; copied, not modified. Each row's split
            is read from ``split_label``. A row with no split, or a frame without that
            column, is stamped True when *splits* is non-empty and False otherwise.
        splits: The experiment's declared dose split tokens (`dose_splits`, already
            sanitised); empty means none declared.
    """
    from friendchip.io.splits import sanitize_split_label

    out = frame.copy()
    wanted = set(splits)
    # A row with NO split (an unsplit table) is the one growth_model fits as a
    # dose-response whatever the declaration lists, so a member that declares any
    # dose split stamps it True; one that declares none stamps False = unknown.
    if "split_label" not in out.columns or out.empty:
        out[DOSE_SPLIT_COLUMN] = bool(wanted)
        return out
    def _stamp(v: Any) -> bool:
        token = "" if v is None or v != v else sanitize_split_label(str(v))  # NaN check
        return bool(wanted) if not token else token in wanted

    out[DOSE_SPLIT_COLUMN] = out["split_label"].map(_stamp).astype(bool)
    return out


def _position_series(values: Any) -> Any:
    """A position column as numbers, whatever it holds: ``2``, ``2.0`` (a column
    with a NaN reads back float, whose ``str`` "2.0" ends in the digit 0) and
    ``"Pos02"`` alike. Float, NaN where nothing parses."""
    return position_numbers(values)


def _truthy(value: Any) -> bool:
    """A declaration flag read back from a CSV / DuckDB: True, "True", 1."""
    if value is None or value != value:  # NaN check
        return False
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return bool(value)


class ExcludedPairs(frozenset):
    """:func:`sparse_channel_pairs`' ``(position, channel)`` set. A declared
    position is held as ``(position, ANY_CHANNEL)`` — the whole chamber — and
    ``in`` matches it for every channel, so each ``(pos, ch) in pairs`` test and
    :func:`sparse_row_mask` honour it without knowing it exists.

    ``coupled`` rides on the same object (set by :func:`sparse_channel_pairs`): the
    subset of pairs left out ONLY because the partner is below the gate, so a stage threading one ``pairs`` argument through many
    functions can still flag ``coupled_excluded`` apart from ``sparse_excluded``
    (:func:`coupled_pairs_of`). A set built from this one (a union) has none."""

    coupled: frozenset = frozenset()

    def __contains__(self, item: object) -> bool:
        if frozenset.__contains__(self, item):
            return True
        if isinstance(item, tuple) and len(item) == 2:
            return frozenset.__contains__(self, (item[0], ANY_CHANNEL))
        return False


class SparseChannelVerdict(NamedTuple):
    """What :func:`drop_sparse_channels` decided. ``kept`` is the row set that may
    enter a level statistic; ``dropped`` names the SPARSE rows it removed (an
    automatic count), ``declared`` the positions the user declared out, each
    with its reason, and ``coupled`` the rows removed ONLY because
    their prototroph / auxotroph partner is below the gate — kept
    apart because they are different facts; ``applied`` is False when the sparse
    count could not run at all (a declaration applies regardless).

    ``coupling`` says what became of the pairing: ``""`` (no pair was bound, or
    nothing to say), ``"applied"`` (a pair in a dose split was judged), or
    ``"not applied: <why>"`` — a pair is bound but no dose split is known, so
    the partner is judged by nothing. Never silent. ``coupled_rows`` is the
    index of the coupled rows in the frame the gate read; ``partner_unjudged_rows``
    the index of the rows the coupled gate could not judge - inside a dose split, a
    bound pair whose partner has no count (NaN) or no row, and no other member is
    measurably below the gate. They are KEPT (no count is not an empty chamber) and
    a flag over them is NULL, never FALSE, as the sparse flag is NULL on a missing
    count."""

    kept: Any
    dropped: list[str]
    reason: str
    applied: bool
    declared: tuple[str, ...] = ()
    coupled: tuple[str, ...] = ()
    coupling: str = ""
    coupled_rows: Any = None
    partner_unjudged_rows: Any = None
    #: ``((label, kind, split token), ...)`` per chamber (one entry per
    #: ``<acquisition/>PosNN`` and split, never per channel): ``kind`` is ``"sparse"`` (a channel of it is below the
    #: gate) or ``"coupled"`` (a channel left only because its partner is). What a
    #: per-level figure's caption names (:func:`left_out_items`); the
    #: declared positions are not here, they have ``declared``.
    left_out: tuple[tuple[str, str, str], ...] = ()


def _require_gate(gate: Any) -> ReplicateGate:
    if not isinstance(gate, ReplicateGate):
        raise TypeError(
            "the replicate gate takes a ReplicateGate (replicate_gate(config), or "
            "study_replicate_gate() on a study aggregate), not a bare threshold "
            f"({gate!r}): a threshold alone would drop the user's declared "
            "exclusions"
        )
    return gate


def position_number_of(value: Any) -> int | None:
    """One position cell as a number: ``2``, ``2.0``, ``"Pos02"`` — the scalar
    twin of the column parser the declared-exclusion masks use.

    Args:
        value: One position cell: an int, a float (``2.0``; NaN gives None) or a label
            such as ``"Pos02"``. A bool, or anything that does not parse, gives None.
    """
    return _cell_position(value)


def _cell_position(value: Any) -> int | None:
    """A row's position as a number: ``2``, ``2.0`` and ``"Pos02"`` alike (a
    float's ``str`` is ``"2.0"``, whose trailing digit run is ``0``)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, numbers.Real):  # numpy scalars too
        return int(value) if value == value else None  # NaN check
    try:
        return _parse_position_index(value)
    except (TypeError, ValueError):
        return None


def _row_label(row: Any, columns: Iterable[str], keys: tuple[str, ...]) -> str:
    """``date/microscope/PosNN/...`` for one row — `date` / `microscope` exist
    only on a study aggregate's rows, where "Pos02/mCherry" alone does not say
    which acquisition it was."""
    cols = set(columns)
    parts = []
    for c in keys:
        if c not in cols:
            continue
        v = row.get(c)
        if v is None or v != v:  # NaN check without importing pandas
            continue
        if isinstance(v, str) and not v.strip():
            continue  # a blank microscope is no part of the name ("20250529//Pos02")
        if c == "position":
            num = _cell_position(v)
            # A verdict label (details); figures show it through the gate's labels
            # (`active_exclusions`).
            parts.append(format_position(num) if num is not None else str(v))
        else:
            parts.append(str(v))
    return "/".join(parts) if parts else "(unnamed row)"


def _declared_map(rows: Any, excluded: Mapping[int, str] | None) -> dict[str, str]:
    """``{"<acquisition/>PosNN": reason}`` over the declared ``rows`` — per
    position, not per channel or split: the declaration is the whole chamber's."""
    if rows is None or rows.empty:
        return {}
    out: dict[str, str] = {}
    for _, row in rows.iterrows():
        where = _row_label(row, rows.columns, ("date", "microscope", "position"))
        if excluded is not None:
            num = _cell_position(row.get("position", ""))
            why = excluded.get(num, "") if num is not None else ""
        else:
            why = row.get(DECLARED_REASON_COLUMN, "")
            why = "" if why is None or why != why else str(why)  # NaN check
        out[where] = why or "no reason recorded"
    return dict(sorted(out.items()))


def declared_positions(frame: Any, gate: ReplicateGate) -> dict[str, str]:
    """``{"<acquisition/>PosNN": reason}`` for the rows of ``frame`` the gate's
    declaration excludes — what a study stage names (and footnotes) when the
    declaration comes from each row (``gate.excluded is None``).

    Args:
        frame: A pandas DataFrame of rows (a study aggregate's carry ``date`` and
            ``microscope``, which name the acquisition); ``None`` or empty gives ``{}``.
        gate: A `ReplicateGate` (anything else raises ``TypeError``); its ``excluded``
            map, or each row's own flag when that is ``None``.
    """
    gate = _require_gate(gate)
    if frame is None or getattr(frame, "empty", True):
        return {}
    return _declared_map(frame[declared_row_mask(frame, gate.excluded)], gate.excluded)


def _declared_labels(rows: Any, excluded: Mapping[int, str] | None) -> tuple[str, ...]:
    """One ``"<acquisition/>PosNN (declared: <reason>)"`` per declared position."""
    return tuple(
        f"{where} (declared: {why})" for where, why in _declared_map(rows, excluded).items()
    )


# Provenance: measured on a co-culture experiment, 2026-08-27: in its
# drug split one position held 2 cells of a strain per frame against 114-700 in
# the other 19 positions.
def drop_sparse_channels(
    df: Any, gate: ReplicateGate, *, column: str = SPARSE_CHANNEL_COLUMN
) -> SparseChannelVerdict:
    """The ONE door for "may this position × channel enter a LEVEL statistic?".

    Two reasons a row may not, kept apart in what is reported:

    **Declared**: the user excluded the position, with a reason
    (``growth_analysis.excluded_positions``, read by :func:`replicate_gate`;
    on a study aggregate each row's own ``DECLARED_FLAG_COLUMN``). The whole
    position, every channel, whatever its count. Its per-position outputs stay
    — they are the proof of the reason; only level statistics leave it.

    **Sparse**: a chamber holding a handful of cells of one strain is not a
    replicate of the co-culture condition, but its growth rate is a perfectly
    ordinary number and nothing downstream could tell. Measured on one drug
    split: one position held 2 cells of a strain per frame against 114-700 in
    the other 19 positions, and those few cells — re-tracked over 400 frames —
    carried the dose-0 level mean to 0.126 h^-1, against 0.057 h^-1 with that
    position left out, and entered the ANOVA as a replicate. Hence a gate on
    CELLS, which `n_tracks` cannot substitute for: one cell makes hundreds of
    track segments.

    Returns a VERDICT and never raises on data, like :func:`level_coverage` —
    each caller keeps its own error convention (a bare threshold in place of
    the gate is a programming error and raises ``TypeError``). Three rules the
    obvious implementation of the count gets wrong:

    * ``min_cells <= 0`` means the gate is OFF, not "drop everything" (the repo's
      numeric-config rule: a legitimate 0 must survive).
    * An ABSENT column is not an empty chamber. Every ``growth_data.csv`` written
      before this column existed lacks it, so the gate reports that it could not
      run (``applied=False``) rather than passing silently — the caller says so.
    * A NaN count is KEPT. "Unmeasurable" is not "empty"; excluding on a missing
      measurement is the same fabrication as a 0.0 standing in for no data.

    A declared row is named in ``declared`` only, never also as sparse.

    Args:
        df: A pandas DataFrame of growth rows (a ``growth_data.csv``, or a study
            aggregate), read for ``position``, ``channel``, ``split_label`` and the
            count column. ``None`` or empty gives a verdict with ``applied=False``.
        gate: The `ReplicateGate` to apply (`replicate_gate`, `study_replicate_gate`,
            ...); a bare number raises ``TypeError``.
        column: The per-row cell count, median tracked cells per frame; defaults to
            ``cells_per_frame_median``.
    """
    gate = _require_gate(gate)
    if df is None or getattr(df, "empty", False):
        return SparseChannelVerdict(df, [], "", False)
    declared_mask = declared_row_mask(df, gate.excluded)
    declared = _declared_labels(df[declared_mask], gate.excluded)
    rest = df[~declared_mask] if bool(declared_mask.any()) else df
    verdict = _count_gate(rest, gate.min_cells, column)._replace(declared=declared)
    if not verdict.applied:
        return verdict
    coupled_mask, names, note, unjudged_mask = _coupled_rows(
        rest, gate, float(gate.min_cells), column
    )
    unjudged = rest.index[unjudged_mask.to_numpy()]
    counts = rest[column]
    sparse = counts.notna() & (counts < float(gate.min_cells))
    left_out = _left_out_chambers(rest, sparse, coupled_mask)
    if not bool(coupled_mask.any()):
        return verdict._replace(
            coupling=note, partner_unjudged_rows=unjudged, left_out=left_out
        )
    return verdict._replace(
        kept=rest[~sparse & ~coupled_mask], coupled=tuple(names), coupling=note,
        coupled_rows=rest.index[coupled_mask.to_numpy()],
        partner_unjudged_rows=unjudged, left_out=left_out,
    )


def _left_out_chambers(
    rows: Any, sparse_mask: Any, coupled_mask: Any
) -> tuple[tuple[str, str, str], ...]:
    """``((chamber label, kind, split token), ...)`` for the rows the count and
    the pairing removed, one per chamber, kind and split (``<acquisition/>PosNN``;
    a study row names its date and microscope), sorted. The split is the
    sanitised token ("" for an unsplit table): the coupled gate judges per split,
    so one table of several splits has several answers."""
    from friendchip.io.splits import sanitize_split_label

    keys = ("date", "microscope", "position")
    found: set[tuple[str, str, str]] = set()
    has_split = "split_label" in rows.columns
    for mask, kind in ((sparse_mask, "sparse"), (coupled_mask, "coupled")):
        if not bool(mask.any()):
            continue
        for _, row in rows[mask].iterrows():
            raw = row.get("split_label") if has_split else None
            token = "" if raw is None or raw != raw else (  # NaN check
                sanitize_split_label(str(raw)) or ""
            )
            found.add((_row_label(row, rows.columns, keys), kind, token))
    return tuple(sorted(found))


#: What a chamber left the level statistics for, as its figure's caption says it
#: (``{n}`` = the gate's own threshold, never a literal; no factor wording,
#: [INV-22]; a few words naming no role). ``both``: one channel was
#: below the gate and its partner left with it.
LEFT_OUT_REASONS = {
    "sparse": "below {n} cells per frame",
    "coupled": "partner below {n} cells per frame",
    "both": "below {n} cells per frame, with its partner",
}


def left_out_items(
    source: Any, gate: ReplicateGate | None = None, *, split: str | None = None
) -> tuple[tuple[str, str], ...]:
    """``(("Pos02", "below 20 cells per frame"), ...)``: the chambers a split's
    verdict took out of the level statistics, for ``active_exclusions(gate,
    left_out_items(verdict, gate))``. ``source``: a
    :class:`SparseChannelVerdict`, a :class:`SparseChannelPairs` or any iterable
    of them (one split each). One entry per chamber, not per channel: a position
    whose both channels left for one reason is one entry, and a position with a
    sparse channel whose partner left with it says so. ``split`` keeps only that
    split's chambers, for a verdict read over a table of several splits (the
    coupled gate judges per split). Declared positions are
    not here (``active_exclusions`` names them from the gate). Sorted;
    empty when nothing left, so a figure then carries no new text.

    Args:
        source: A `SparseChannelVerdict`, a `SparseChannelPairs`, or an iterable of them
            (one per split); ``None`` gives nothing.
        gate: The gate that made them, whose threshold each reason states; ``None`` (or
            anything that is not a `ReplicateGate`) writes "the minimum" instead.
        split: A split label (sanitised here) whose chambers alone are kept; ``None``
            keeps every split, and ``""`` only the unsplit table's.
    """
    parts = [source] if isinstance(source, (SparseChannelVerdict, SparseChannelPairs)) \
        else list(source or ())
    gate = gate if isinstance(gate, ReplicateGate) else None
    n = f"{gate.min_cells:g}" if gate is not None else "the minimum"
    from friendchip.io.splits import sanitize_split_label

    want = None if split is None else (sanitize_split_label(str(split)) or "")
    kinds: dict[str, set[str]] = {}
    for part in parts:
        verdict = part.verdict if isinstance(part, SparseChannelPairs) else part
        for label, kind, token in getattr(verdict, "left_out", ()) or ():
            if want is None or token == want:
                kinds.setdefault(label, set()).add(kind)
    out = []
    for label in sorted(kinds):
        k = kinds[label]
        key = "both" if len(k) > 1 else next(iter(k))
        out.append((label, LEFT_OUT_REASONS[key].format(n=n)))
    return tuple(out)


_COUPLING_NO_DOSE = (
    "not applied: analysis.factors.dose_splits is not declared, so no split is "
    "known to carry the dose and a partner's count judges nothing"
)
_COUPLING_NO_FLAG = (
    f"not applied: the table has no {DOSE_SPLIT_COLUMN!r} column, so no split is "
    "known to carry the dose (re-run `friendchip aggregate`)"
)


_COUPLING_STUDY_NO_DOSE = (
    f"not applied: no row carries {DOSE_SPLIT_COLUMN}=True, i.e. no member "
    "declares (analysis.factors.dose_splits) a split these rows are in"
)


def _coupled_rows(
    df: Any, gate: ReplicateGate, min_cells: float, column: str
) -> tuple[Any, list[str], str, Any]:
    """``(mask, names, note, unjudged)``: the rows of ``df`` that are not sparse themselves
    but whose prototroph / auxotroph partner at the same position, split (and
    acquisition) is — inside a dose split only.

    Works on the UNIQUE (group, channel) table, not on rows: a growth table holds
    hundreds of track rows per chamber. A partner with no row, or with a NaN
    count, never TRIGGERS (no count is not an empty chamber); a row whose own
    count is NaN is still coupled when its partner is measurably below the gate.
    A declared position never gets here (``drop_sparse_channels`` removes it
    first), so it reads as declared and never as coupled.

    ``unjudged`` is a boolean mask over ``df``: the rows in a dose-split pair whose
    partner's count is NaN (or whose partner has no row) while no member is
    measurably below the gate - the coupled gate could not say either way, so a
    flag over them must be NULL.
    """
    import pandas as pd  # this module stays importable without pandas

    from friendchip.io.splits import sanitize_split_label

    none = pd.Series(False, index=df.index, dtype=bool)
    cols = set(df.columns)
    pos_col = next((c for c in ("position_numeric", "position") if c in cols), None)
    if pos_col is None or "channel" not in cols or column not in cols:
        return none, [], "", none
    study = gate.roles is None
    if study and "identity_role" not in cols:
        return none, [], "", none
    key = pd.DataFrame({
        "pos": _position_series(df[pos_col]),
        "ch": df["channel"].astype(str),
        "n": pd.to_numeric(df[column], errors="coerce"),
    }, index=df.index)
    split_src = df["split_label"] if "split_label" in cols else pd.Series(None, index=df.index)
    tokens = {v: (sanitize_split_label(str(v)) or "") if v == v and v is not None else ""  # NaN check
              for v in split_src.unique()}
    key["split"] = split_src.map(tokens).astype(str)
    group_cols = ["pos", "split"]
    for extra in ("date", "microscope", "scope"):
        if extra in cols:
            key[extra] = df[extra].astype(str)
            group_cols.append(extra)
    if study:
        key["role"] = df["identity_role"].fillna("").astype(str)
    if gate.dose_splits is None:
        has_flag = DOSE_SPLIT_COLUMN in cols
        key["dose"] = (
            df[DOSE_SPLIT_COLUMN].map(_truthy).astype(bool) if has_flag else False
        )
    else:
        has_flag = bool(gate.dose_splits)
        # An UNSPLIT table (split token "") is the table growth_model fits as one
        # dose-response whatever dose_splits lists (`if not labels:`), so when the
        # experiment declares any dose split it is judged as a dose table too.
        key["dose"] = key["split"].isin(list(gate.dose_splits)) | (
            (key["split"] == "") & has_flag
        )
    key = key[key["pos"].notna()]
    if key.empty:
        return none, [], "", none
    aggs = {"n": ("n", "min"), "dose": ("dose", "max")}
    if study:
        aggs["role"] = ("role", "first")
    uniq = key.groupby(group_cols + ["ch"], as_index=False, sort=True).agg(**aggs)
    coupled: dict[tuple, str] = {}
    unjudged: set[tuple] = set()
    pairing_seen = False
    evaluated = False
    for gkey, grp in uniq.groupby(group_cols, sort=True):
        gkey = gkey if isinstance(gkey, tuple) else (gkey,)
        if study:
            cells = dict(zip(grp["ch"], grp["role"], strict=True))
        else:
            cells = (gate.roles or {}).get(int(gkey[0]), {})
        bound = coupled_partners(cells)
        members = bound & set(grp["ch"])
        if len(bound) >= 2 and bool(grp["dose"].max()):
            # The partner's count is unknown: NaN, or no row at all. Not a
            # verdict - recorded here, dropped below where a member is low.
            counts = dict(zip(grp["ch"], grp["n"], strict=True))
            if any(
                counts.get(o) is None or counts[o] != counts[o]
                for o in bound
            ):
                for ch in members:
                    if any(
                        counts.get(o) is None or counts[o] != counts[o]
                        for o in bound - {ch}
                    ):
                        unjudged.add((*gkey, ch))
        if len(members) < 2:
            continue
        pairing_seen = True
        if not bool(grp["dose"].max()):
            continue
        evaluated = True
        sub = grp[grp["ch"].isin(members)]
        low = sub[sub["n"].notna() & (sub["n"] < min_cells)]
        if low.empty:
            continue
        for ch in sub["ch"]:
            if ch not in set(low["ch"]):
                culprit = low.iloc[0]
                coupled[(*gkey, ch)] = f"partner {culprit['ch']}: {culprit['n']:.0f} cells/frame"
    note = ""
    if evaluated:
        note = "applied"
    elif pairing_seen and gate.dose_splits is not None and not gate.dose_splits:
        note = _COUPLING_NO_DOSE
    elif pairing_seen and gate.dose_splits is None and not bool(key["dose"].any()):
        note = _COUPLING_NO_FLAG if not has_flag else _COUPLING_STUDY_NO_DOSE
    idx = pd.MultiIndex.from_frame(key[group_cols + ["ch"]])
    unjudged -= set(coupled)  # a partner measurably below the gate IS a verdict
    unjudged_mask = none.copy()
    if unjudged:
        unjudged_mask.loc[key.index[idx.isin(list(unjudged))]] = True
    if not coupled:
        return none, [], note, unjudged_mask
    hit = idx.isin(list(coupled))
    mask = none.copy()
    mask.loc[key.index[hit]] = True
    names: dict[str, None] = {}
    label_keys = ("date", "microscope", "position", "channel", "split_label")
    rows = df.loc[key.index[hit]]
    seen: set[tuple] = set()
    for (_, row), k in zip(
        rows.iterrows(), idx[hit], strict=True
    ):
        if k in seen:
            continue
        seen.add(k)
        names[f"{_row_label(row, df.columns, label_keys)} ({coupled[k]})"] = None
    return mask, sorted(names), note, unjudged_mask


def _count_gate(df: Any, min_cells: float, column: str) -> SparseChannelVerdict:
    """The sparse COUNT half of :func:`drop_sparse_channels`."""
    if df is None or getattr(df, "empty", False):
        return SparseChannelVerdict(df, [], "", False)
    if min_cells is None or float(min_cells) <= 0:
        return SparseChannelVerdict(df, [], "", False)
    if column not in getattr(df, "columns", ()):
        return SparseChannelVerdict(
            df, [],
            f"{column!r} absent — gate not applied (growth_data.csv predates it; "
            "re-run growth_analysis to populate it)",
            False,
        )
    counts = df[column]
    sparse = counts.notna() & (counts < float(min_cells))
    if not bool(sparse.any()):
        return SparseChannelVerdict(df, [], "", True)
    keys = ("date", "microscope", "position", "channel", "split_label")
    dropped = [
        f"{_row_label(row, df.columns, keys)} ({row[column]:.0f} cells/frame)"
        for _, row in df[sparse].iterrows()
    ]
    return SparseChannelVerdict(
        df[~sparse], sorted(dropped),
        f"below growth_analysis.min_cells_per_frame={float(min_cells):g}", True,
    )


#: The column ``friendchip aggregate`` stamps with each member's data_quality
#: verdict.
DQ_TRUSTWORTHY_COLUMN = "dq_trustworthy"

_DQ_TRUE = frozenset({"true", "1", "1.0", "t"})
_DQ_FALSE = frozenset({"false", "0", "0.0", "f"})


def dq_verdict_of(value: Any) -> bool | None:
    """One ``dq_trustworthy`` cell as the three-valued verdict: True, False, or
    None (the stage never ran, or the cell says nothing).

    A CSV round trip changes the spelling, which is the trap: ``False`` comes
    back as the string ``"False"`` in an object column (beside NaN where a
    member had no verdict), as ``0.0`` in a float one, or as a real bool. A test
    of ``value is False`` passes every one of the first two. Anything that is
    not recognisably true or false is None, and None PASSES (like the
    warehouse's ``IS NOT FALSE``).

    Args:
        value: One ``dq_trustworthy`` cell: a bool, a number, a string, NaN or None.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        try:
            number = float(value)  # bool, numpy bool_, 0.0 / 1.0
        except (TypeError, ValueError):
            return None
        return None if number != number else bool(number)  # NaN check
    text = value.strip().lower()
    if text in _DQ_TRUE:
        return True
    if text in _DQ_FALSE:
        return False
    return None


class DqGateVerdict(NamedTuple):
    """What :func:`drop_untrustworthy_acquisitions` decided: ``kept`` is the rows
    that may enter a study statistic; ``dropped`` names each acquisition
    (``date`` or ``date/microscope``) whose data_quality verdict is False;
    ``applied`` is False when the frame has no such column (an aggregate built
    before the verdict was stamped)."""

    kept: Any
    dropped: list[str]
    applied: bool


def drop_untrustworthy_acquisitions(
    df: Any, *, column: str = DQ_TRUSTWORTHY_COLUMN
) -> DqGateVerdict:
    """The ONE door for "may this acquisition enter a STUDY statistic?" by its
    data_quality verdict, the warehouse's rule: a row whose verdict
    is False leaves, True and None (never ran) stay, and an aggregate without
    the column is an old table that passes silently.

    Reads the verdict through :func:`dq_verdict_of`, so it holds for a bool
    column, the strings ``"True"``/``"False"`` and NaN alike. Returns a verdict
    and never raises on data.

    Args:
        df: A study aggregate as a pandas DataFrame. ``None``, an empty frame, or one
            without *column* passes whole, with ``applied=False``.
        column: The data_quality verdict column; defaults to ``dq_trustworthy``.
    """
    if df is None or getattr(df, "empty", False) or column not in getattr(
        df, "columns", ()
    ):
        return DqGateVerdict(df, [], False)
    bad = df[column].map(dq_verdict_of).map(lambda v: v is False).astype(bool)
    if not bool(bad.any()):
        return DqGateVerdict(df, [], True)
    keys = ("date", "microscope")
    names = sorted({
        _row_label(row, df.columns, keys) for _, row in df[bad].iterrows()
    })
    return DqGateVerdict(df[~bad], names, True)


class SparseChannelPairs(NamedTuple):
    """:func:`sparse_channel_pairs`' answer for one split: ``pairs`` are the
    ``(position number, channel)`` that may not enter a level statistic — the
    sparse ones, the ones whose partner is (``coupled_pairs``, a subset: both
    channels of a coupled position are explicit pairs) and every declared
    position (as ``(pos, ANY_CHANNEL)``, an :class:`ExcludedPairs`) — and
    ``verdict`` is :func:`drop_sparse_channels`' own (``dropped`` names the
    sparse, ``coupled`` the coupled, ``declared`` the declared;
    ``applied=False`` + ``reason`` when the count could not run)."""

    pairs: frozenset[tuple[int, str]]
    verdict: SparseChannelVerdict
    #: The subset of ``pairs`` that is there ONLY because the partner is below the
    #: gate; explicit ``(position, channel)``, never ``ANY_CHANNEL``.
    coupled_pairs: frozenset[tuple[int, str]] = frozenset()


# Provenance: measured in the starvedDrug split of a co-culture experiment, 2026-08-27,
# the 2-cell Pos02 mCherry.
def sparse_channel_pairs(
    analysis_dir: Path, split_token: str | None, gate: ReplicateGate
) -> SparseChannelPairs:
    """:func:`drop_sparse_channels` for a stage that pools LINEAGE tables per
    level (``growth_time_analysis``, ``growth_depth_analysis``).

    Those stages read per-position lineage tables, which carry no cell count;
    the count is ``growth_analysis``'s, on the whole chamber's
    ``growth_data.csv`` under ``analysis_dir`` (read through the scope door,
    ``io.scopes.growth_data_csv``). It describes the whole channel, so one
    answer serves every scope — the interface rows carry the same count on
    purpose. ``split_token`` selects that split's rows (the root token, or
    None, an unsplit table's).

    A (position, channel) with no row here is KEPT, like a NaN count: no count
    is not an empty chamber. A missing table is the count not running, said in
    ``verdict.reason``, never a pass — but a DECLARED position (the gate's) is in ``pairs`` whatever the table holds: the declaration is
    config, not data. Measured on one drug split: a 2-cell chamber drew the
    dose-0 depth profile at ~0.12 h⁻¹ near the mouth where the other four
    chambers read ~0.002 (22 bins, 1,564 cell-frames).

    Args:
        analysis_dir: The experiment's ``Growth_rates_analysis/`` directory; the
            whole-chamber ``growth_data.csv`` under it supplies the counts.
        split_token: The split's token; rows whose sanitised ``split_label`` matches it
            are read. ``None`` (or the root token ``__root__``) selects the rows with no
            split label, and a table without a ``split_label`` column is read whole.
        gate: The `ReplicateGate` to apply (`replicate_gate`); a bare number raises
            ``TypeError``.
    """
    import pandas as pd  # this module stays importable without pandas

    from friendchip.io.scopes import WHOLE_CHAMBER, growth_data_csv
    from friendchip.io.splits import (
        sanitize_split_label,
        split_label_or_none,
    )

    gate = _require_gate(gate)
    declared_pairs = {(int(p), ANY_CHANNEL) for p in (gate.excluded or {})}
    declared_names = tuple(sorted(
        f"{format_position(p)} (declared: {r})" for p, r in (gate.excluded or {}).items()
    ))
    table = growth_data_csv(Path(analysis_dir), WHOLE_CHAMBER)
    if not table.is_file():
        return SparseChannelPairs(ExcludedPairs(declared_pairs), SparseChannelVerdict(
            None, [],
            f"no {table.name} under {Path(analysis_dir).name}/ — gate not applied "
            "(run growth_analysis first)",
            False, declared_names,
        ))
    df = pd.read_csv(table)
    want = split_label_or_none(split_token) if split_token else None
    if "split_label" in df.columns:
        labels = [
            None if (v is None or v != v) else sanitize_split_label(str(v))  # NaN check
            for v in df["split_label"]
        ]
        df = df[[lab == want for lab in labels]]
    verdict = drop_sparse_channels(df, gate)._replace(declared=declared_names)
    if not verdict.dropped and not verdict.coupled:
        return SparseChannelPairs(ExcludedPairs(declared_pairs), verdict)
    excluded = df.loc[
        ~df.index.isin(verdict.kept.index) & ~declared_row_mask(df, gate.excluded)
    ]

    def _pairs(rows: Any) -> set[tuple[int, str]]:
        return {
            (int(p), str(c))
            for p, c in zip(
                _position_series(rows["position"]), rows["channel"], strict=True
            )
            if p == p  # NaN check
        }

    coupled = (
        _pairs(df.loc[verdict.coupled_rows]) if verdict.coupled_rows is not None else set()
    )
    out = ExcludedPairs(_pairs(excluded) | declared_pairs)
    out.coupled = frozenset(coupled)
    return SparseChannelPairs(out, verdict, frozenset(coupled))


def coupled_pairs_of(pairs: Any) -> frozenset[tuple[int, str]]:
    """The coupled subset a :func:`sparse_channel_pairs` ``pairs`` carries (empty
    for any other set).

    Args:
        pairs: Normally the ``pairs`` of a `SparseChannelPairs` (an `ExcludedPairs`);
            any other set has no coupled subset.
    """
    return frozenset(getattr(pairs, "coupled", ()) or ())


def sparse_row_mask(
    frame: Any,
    pairs: frozenset[tuple[int, str]],
    *,
    channel_col: str = "channel",
    only_channel: str | None = None,
) -> Any:
    """Per row of ``frame``: does it belong to a sparse ``(position, channel)``
    in ``pairs`` (:func:`sparse_channel_pairs`)? A boolean Series on
    ``frame``'s index.

    The ONE row filter for the lineage-table gate, shared by depth, radius,
    interaction_model and single_cell. The position is
    read from ``position_numeric`` when present (the zero-padded ``position``
    column of a radius table is a string), else ``position``, a number or a
    ``PosNN`` name either way; the channel from
    ``channel_col`` (``focal_channel`` for a radius matrix row). An unparseable
    position is never sparse. ``only_channel`` restricts the match to that
    channel's rows — interaction_model drops a sparse pair as RECEIVERS while
    the other channel's rows at that position stay donors. A frame without the
    columns, or no pairs, matches nothing.

    Args:
        frame: A pandas DataFrame; ``None`` or empty matches nothing.
        pairs: The excluded ``(position number, channel)`` pairs
            (`sparse_channel_pairs`); an `ExcludedPairs` also matches its declared
            ``(position, "*")`` entries on every channel. Empty matches nothing.
        channel_col: The column holding the channel. When it is ``channel`` and a
            ``fluor_channel`` column exists, the pair is matched on ``fluor_channel``.
        only_channel: Match only rows whose *channel_col* is this channel; ``None``
            matches every channel.
    """
    import pandas as pd  # this module stays importable without pandas

    index = getattr(frame, "index", None)
    if frame is None or frame.empty or not pairs:
        return pd.Series(False, index=index, dtype=bool)
    columns = set(frame.columns)
    pos_col = next((c for c in ("position_numeric", "position") if c in columns), None)
    if pos_col is None or channel_col not in columns:
        return pd.Series(False, index=index, dtype=bool)
    # The one position reader: a "Pos02" column matched no pair under a bare
    # to_numeric, so the gate silently removed nothing from it.
    positions = _position_series(frame[pos_col])
    channels = frame[channel_col].astype(str)
    # A channel split into cell-type groups (`experiment_cell_groups`) keeps its
    # fluorophore beside it: the gate's pairs are (position, fluorophore).
    fluor = (
        frame["fluor_channel"].astype(str)
        if channel_col == "channel" and "fluor_channel" in columns else channels
    )
    hits = [
        p == p  # NaN check
        and (only_channel is None or c == only_channel)
        and (int(p), f) in pairs
        for p, c, f in zip(positions, channels, fluor, strict=True)
    ]
    return pd.Series(hits, index=index, dtype=bool)


def coupled_row_mask(frame: Any, coupled_pairs: frozenset[tuple[int, str]]) -> Any:
    """Per row of ``frame``: does it belong to a ``(position, channel)`` in
    ``coupled_pairs`` (:attr:`SparseChannelPairs.coupled_pairs`) — a row left out
    of level statistics only because its partner is below the gate? For a
    per-position table that flags its rows (``coupled_excluded``), so a coupled
    chamber is not mislabelled sparse: ``sparse_row_mask & ~declared & ~coupled``
    is the sparse flag.

    Args:
        frame: A pandas DataFrame, read as by `sparse_row_mask` (its ``channel``
            column).
        coupled_pairs: The coupled subset (``SparseChannelPairs.coupled_pairs``, or
            `coupled_pairs_of`).
    """
    return sparse_row_mask(frame, coupled_pairs)


def declared_pair_mask(frame: Any, pairs: frozenset[tuple[int, str]]) -> Any:
    """Per row of ``frame``: is its position DECLARED excluded in ``pairs``
    (held as ``(position, ANY_CHANNEL)``)? For a per-position table
    that flags its rows, so a declared chamber is not mislabelled sparse:
    ``sparse_row_mask & ~declared_pair_mask`` is the sparse flag.

    Args:
        frame: A pandas DataFrame with ``position_numeric`` or ``position``; ``None`` or
            empty matches nothing.
        pairs: The excluded pairs (`sparse_channel_pairs`); only the declared
            ``(position, "*")`` entries count.
    """
    import pandas as pd  # this module stays importable without pandas

    index = getattr(frame, "index", None)
    declared = {p for p, c in pairs if c == ANY_CHANNEL} if pairs else set()
    if frame is None or frame.empty or not declared:
        return pd.Series(False, index=index, dtype=bool)
    pos_col = next((c for c in ("position_numeric", "position") if c in frame.columns), None)
    if pos_col is None:
        return pd.Series(False, index=index, dtype=bool)
    return _position_series(frame[pos_col]).isin(list(declared)).fillna(False).astype(bool)


def without_sparse_pairs(
    frame: Any,
    pairs: frozenset[tuple[int, str]],
    *,
    channel_col: str = "channel",
    only_channel: str | None = None,
) -> Any:
    """``frame`` minus the rows :func:`sparse_row_mask` matches — for a LEVEL
    statistic only; per-position tables keep every row.

    Args:
        frame: A pandas DataFrame; returned unchanged when ``None``, empty, or *pairs*
            is empty.
        pairs: The excluded ``(position number, channel)`` pairs
            (`sparse_channel_pairs`).
        channel_col: The column holding the channel, as in `sparse_row_mask`.
        only_channel: Drop only this channel's rows; ``None`` drops every matching
            channel.
    """
    if frame is None or frame.empty or not pairs:
        return frame
    return frame[~sparse_row_mask(
        frame, pairs, channel_col=channel_col, only_channel=only_channel
    )]


def level_coverage(
    positions: Iterable[Any], level_map: Mapping[Any, Any]
) -> LevelCoverage:
    """The ONE door for "does the sheet cover every position?".

    ``positions`` is what the caller is about to analyse; ``level_map`` is
    ``build_group_map``'s output. A position counts as covered when the map holds
    a NON-MISSING value for it — an explicitly blank cell is not coverage, which
    is the case a bare ``in`` test gets wrong.

    Pass the set you will actually ANALYSE, not everything on disk: a runner that
    reduces positions under ``--test`` must judge the reduced set, or it fails
    over positions the run never opens.

    Args:
        positions: The positions about to be analysed (the reduced set under
            ``--test``), keyed as *level_map* is.
        level_map: ``{position: level}`` from `build_group_map` (int keys); a blank or
            NaN value is not coverage.
    """
    wanted = list(positions)
    if not wanted:
        return LevelCoverage("ungrouped")
    missing = [p for p in wanted if _is_missing(level_map.get(p))]
    if not missing:
        return LevelCoverage("grouped")
    if len(missing) == len(wanted):
        return LevelCoverage("ungrouped")
    return LevelCoverage("partial", tuple(sorted(str(p) for p in missing)))


def is_numeric_map(values: dict[int, Any]) -> bool:
    """Can this group map be used as a dose axis (plotted, fitted, ordered)?

    Args:
        values: ``{position: level}`` (`build_group_map`). Missing levels are ignored,
            and a map with none present is not numeric.
    """
    present = [v for v in values.values() if not _is_missing(v)]
    return bool(present) and all(_as_float(v) is not None for v in present)


# The READABLE head of a level slug is capped here. Chosen so every Cm dose and
# every real medium name in use keeps its whole head, and only a packed value (a
# strain pairing) is shortened — measured worst case was 36 chars, in a 128-char
# filename. The digest below is identity, not decoration, so it sits OUTSIDE this
# budget for a head that already fits.
_MAX_LEVEL_TOKEN_CHARS = 17

# Length of the digest that makes a categorical token name exactly one level.
_TOKEN_DIGEST_CHARS = 4

# A slug that already ENDS in a digest tail cannot also stand for itself bare, or
# a level literally named `m9_te_2b8d` would claim another level's digested token.
_DIGEST_TAIL_RE = re.compile(rf"_[0-9a-f]{{{_TOKEN_DIGEST_CHARS}}}$")


def factor_token(value: Any) -> str:
    """A filesystem-safe token for one level of a factor.

    **A token names exactly one level.** Numeric levels keep their compact form
    (``0``, ``12``, ``2.5``) so a Cm experiment's filenames are byte-identical to
    before. A categorical level is slugified, because ``ICH [MKDB9859]-M9`` cannot
    go in a filename as-is — and slugification is LOSSY, so the slug alone cannot
    be the identity: ``M9+TE`` and ``M9-TE`` are distinct levels, distinct
    grouping keys and distinct treatments, and both slugify to ``m9_te``. Each
    then wrote its per-level figure to one path, the second `os.replace`-ing the
    first, and a complete table silently lost a treatment's artifact with no
    collision warning.

    So a categorical token carries a 4-char digest of the FULL value unless the
    value IS its own slug, in which case nothing was lost and the bare slug is
    already unique. ``E. coli SA1-GFP + E. coli SB2-mCherry`` additionally has
    its head shortened, to ``sa1_sb2_9e4b`` rather than 36 characters of path.

    The digest is of the value alone, never of the set of levels present, so a
    token is stable: adding or removing a position cannot rename another level's
    files. That is why a collision is resolved by ENCODING rather than by
    numbering the duplicates — numbering would depend on who else is present.

    Args:
        value: One level. A number, or text that reads as one, keeps its compact numeric
            form; anything else is slugged.
    """
    fv = _as_float(value)
    if fv is not None:
        text = f"{fv:.10g}"
        return text.rstrip("0").rstrip(".") if "." in text else text
    text = str(value)
    slug = _slugify(text)
    if text == slug and not _DIGEST_TAIL_RE.search(slug):
        return slug
    return _cap_token(slug, text)


# Words carrying no information about WHICH level this is (genus/species,
# fluorophores), so dropping them from an over-long token keeps the distinguishing
# part. FIXED list — never derived from the levels present — so tokens stay stable.
_TOKEN_STOPWORDS = frozenset({
    "e", "coli", "escherichia", "b", "subtilis", "bacillus", "sp", "spp",
    "gfp", "mcherry", "mch", "tritc", "yfp", "cfp", "rfp", "mneon",
    "strain", "and", "plus", "the",
})


def _strip_noise(slug: str) -> str:
    """Drop non-distinguishing words from a slug, keeping order and duplicates out."""
    seen: list[str] = []
    for part in slug.split("_"):
        if part and part not in _TOKEN_STOPWORDS and part not in seen:
            seen.append(part)
    return "_".join(seen)


def _cap_token(slug: str, original: str) -> str:
    """Tag a lossy slug with a digest of the original, shortening an over-long head.

    The digest is UNCONDITIONAL here — every caller has already established that
    the slug lost something, and a short lossy slug collides just as silently as a
    long one. A head that fits keeps all of it (``ich_mkdb9859_m9_3742``); only an
    over-long head is trimmed to the budget, which is why the cap is a *head*
    length and not a token length.

    Trimming tries the informative words first: a strain pairing that used to
    become ``e_coli_ta204_<digest>`` — indistinguishable from its two siblings,
    which differed only in the truncated tail — now becomes ``ta204_genc_e954``. The
    digest is retained even when the stripped form would fit, because stripping
    could otherwise map two genuinely different levels onto one name.
    """
    digest = hashlib.sha1(original.encode("utf-8")).hexdigest()[:_TOKEN_DIGEST_CHARS]
    if len(slug) <= _MAX_LEVEL_TOKEN_CHARS:
        return f"{slug.rstrip('_')}_{digest}"
    keep = _MAX_LEVEL_TOKEN_CHARS - len(digest) - 1
    stripped = _strip_noise(slug)
    head = stripped if stripped and len(stripped) <= keep else slug[:keep]
    # Prefer a whole-token head, but only when that keeps most of the budget —
    # trimming "e_coli_ta204" back to "e_coli" would throw away the part that
    # actually distinguishes the strain.
    if len(head) > keep:
        head = head[:keep]
    if len(head) >= keep and "_" in head[1:]:
        trimmed = head[: head.rindex("_")]
        if len(trimmed) >= keep * 0.6:
            head = trimmed
    return f"{head.rstrip('_')}_{digest}"


# Provenance: measured on the 2026-07-01 experiment, 2026-08-03.
def level_key(value: Any) -> Any:
    """Normalise one level for use as a DICT KEY (missing → None).

    The single door for level-keyed lookups. A numeric level rounds to 6 places
    so 12 and 12.000000001 land in the same bucket; a **categorical** level (a
    medium name, a strain pairing) keeps its own string key.

    Returning None for a non-numeric level — which a `float()`-based normaliser
    does — collapses *every* level into one bucket, and nothing raises: the
    lookup simply serves the last-seen level's value for all of them. That is the
    "no error, every level silently sharing one result" case of the categorical-axis
    bug class. It shipped twice, because `growth_radius_analysis` and
    `growth_radius_movies` each kept their own copy and only one was fixed — so
    the movies rendered every strain pairing at one radius while the manifest
    beside them listed six (measured on one experiment).

    Args:
        value: One level, number or text; None, NaN and blank text give None.
    """
    if value is None:
        return None
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return str(value).strip() or None
    return None if math.isnan(fv) else round(fv, 6)


def level_label(value: Any, prefix: str = "Cm") -> str:
    """Human-readable label for one level of the grouping axis.

    ``f"Cm {v:g}"`` crashes with *Unknown format code 'g' for object of type
    'str'* once the axis is categorical, which is how a Medium-grouped run died
    in `growth_depth_analysis`. A numeric level keeps the old rendering exactly
    (``Cm 12``); a categorical one is already self-describing, so it drops the
    prefix rather than reading ``Cm brandX-M9``.

    Args:
        value: One level of the grouping axis, number or text; blank text reads
            ``(unset)``.
        prefix: The word put before a numeric level (default ``"Cm"``); ``""`` gives the
            bare number. A text level never gets it.
    """
    fv = _as_float(value)
    if fv is not None:
        return f"{prefix} {fv:g}".strip() if prefix else f"{fv:g}"
    text = str(value).strip()
    return text or "(unset)"


def level_text(value: Any, axis: GroupAxis | None) -> str:
    """Display text for one level, named by the axis it is a level of.

    ``Cm 12`` on the Cm axis and when nothing is bound (every experiment from
    before the factor model), so those read as they always have; the bare level
    on any other axis (``37`` on a temperature, a medium's own name), because
    :func:`level_label`'s default prefix would call a temperature a Cm dose. The one rule for a legend, tick, panel key or log line
    that shows a level beside its axis.

    Args:
        value: One level of the grouping axis, number or text.
        axis: The bound grouping axis (`group_axis`), or ``None`` (unbound).
    """
    on_cm_axis = axis_slug(axis) == "cm"
    return level_label(value, prefix=axis_title_suffix(axis) if on_cm_axis else "")


#: Decimals of the tidy rendering `level_group_label` tries before falling back
#: to the shortest round-trip text.
_GROUP_LABEL_DECIMALS = 3


def level_group_label(value: Any) -> str:
    """The text a level is GROUPED by — and the tick that names that group.

    Every significance test groups rows by this string, so it must be
    INJECTIVE over the levels present: two distinct numeric levels never share
    a label (0.0001 and 0.0002 once both rendered ``0`` and merged into one
    group). Hence the rule:

    * missing (``None`` or a float NaN) → ``NA``;
    * not convertible to a number (a medium, a strain pairing) → ``str(value)``
      verbatim, unstripped;
    * an integral number → its integer digits (``0``, ``20``, ``1234567``; no
      exponent, and ``-0.0`` is ``0``);
    * otherwise the 3-decimal form with trailing zeros removed, but ONLY when it
      reads back as exactly the same number (``2.5``, ``0.125``);
    * otherwise the shortest round-trip text (``0.0001``, ``0.3333333333333333``).

    Not :func:`level_label`, whose ``%g`` is a DISPLAY rule and is not injective
    (12 and 12.0000001 both read ``12``); the two agree on every integer and
    every exactly-representable ≤ 3-decimal level, which is every level the
    corpus uses. Reconciling them is a separate change.

    Args:
        value: One level: None, a number of any numeric type, numeric text, or other
            text.
    """
    if value is None:
        return "NA"
    if isinstance(value, float) and math.isnan(value):
        return "NA"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if math.isnan(number):
        # A non-Python-float NaN (e.g. numpy.float32): still a missing level.
        return "NA" if not isinstance(value, str) else repr(number)
    if number.is_integer():
        return str(int(number))
    tidy = f"{number:.{_GROUP_LABEL_DECIMALS}f}".rstrip("0").rstrip(".")
    return tidy if float(tidy) == number else repr(number)


def axis_slug(axis: GroupAxis | None) -> str:
    """Filename token for the grouping axis itself.

    ``cm`` when the axis IS Cm or nothing is bound, so every existing
    experiment's filenames are byte-identical; the factor's own slug otherwise,
    so a Medium-grouped run does not write ``…_vs_cm.png`` about media.

    Args:
        axis: The grouping axis (`group_axis`), or ``None`` (unbound).
    """
    return axis.slug if axis is not None and axis.slug else "cm"


#: The factor-neutral name a runner uses for the grouping level in its OWN
#: in-memory frames. It used to be ``cm_concentration`` everywhere, which is how
#: a column holding medium names came to be called a drug concentration — the
#: name asserted a fact about the data that the factor model
#: had already made untrue. Internal frames say ``level``; only the emitted
#: artifact carries the factor's real name (see :func:`axis_column`).
LEVEL_COLUMN = "level"

#: Names the grouping level has been written under on disk. ``cm_concentration``
#: is what every pre-factor-model experiment carries;
#: ``chloramphenicol_concentration`` is the cross-experiment aggregate's spelling.
LEGACY_LEVEL_COLUMNS = ("cm_concentration", "chloramphenicol_concentration")


def find_level_column(df: Any, axis: GroupAxis | None = None) -> str | None:
    """The column holding the grouping level, whatever it is called on disk.

    Readers must not hardcode a name: an emitted table calls the column after the
    bound factor (``medium``), older tables call it ``cm_concentration``, the
    cross-experiment aggregate calls it ``chloramphenicol_concentration``, and a
    frame still in flight calls it ``level``. Every consumer resolves through
    here so a rename is a one-line change rather than a hunt.

    Returns ``None`` when the frame carries no level column at all — an ungrouped
    analysis, which is legitimate and must not be confused with a missing one.

    Args:
        df: A table with ``columns`` (a pandas DataFrame).
        axis: The bound grouping axis; when given, its emitted column name
            (`axis_column`) is tried first. ``None`` tries only ``level`` and the legacy
            names.
    """
    cols = getattr(df, "columns", ())
    candidates = ([axis_column(axis)] if axis is not None else []) + [
        LEVEL_COLUMN,
        *LEGACY_LEVEL_COLUMNS,
    ]
    for name in candidates:
        if name in cols:
            return name
    return None


# Provenance: the medium-named `cm_concentration` column was measured on
# the 2026-07-29 experiment.
def axis_column(axis: GroupAxis | None) -> str:
    """Column name for the grouping level in an emitted table.

    Same discipline as :func:`axis_slug`: ``cm_concentration`` when the axis IS
    Cm or nothing is bound, so every existing experiment's tables and
    ``growth_database``'s normaliser are unchanged; the factor's own slug
    otherwise.

    F4 moved FILENAMES onto the factor slug but left the emitted COLUMN
    hardcoded, so a Medium-grouped run wrote a column called
    ``cm_concentration`` whose values were medium names — measured on one
    experiment, 16 CSVs across four analyses, e.g.
    ``cm_concentration = "ICH [Difco]-M9 + 0.5XTE + 0.5XVit"``. Worse than
    confusing: ``growth_database._normalise`` coerces ``cm_concentration`` into a
    column named ``cm``, filing a medium as a drug dose.

    Args:
        axis: The grouping axis, or ``None`` (unbound, giving ``cm_concentration``).
    """
    slug = axis_slug(axis)
    return "cm_concentration" if slug == "cm" else slug


def name_axis_columns(df: Any, axis: GroupAxis | None) -> Any:
    """Rename the internal ``level`` columns to the bound factor's column name.

    Applied at the WRITE boundary only. The runners carry ``level`` (with
    ``level_label`` and ``level_numeric``) as the internal working name; the name is
    corrected once, where it becomes a durable artifact. On a Cm or unbound axis the
    written name is ``cm_concentration``, as tables have always been written.

    A no-op when none of the columns is present, so it is safe to apply to every
    table a runner writes.

    Args:
        df: The table about to be written (a pandas DataFrame); its ``level``,
            ``level_label`` and ``level_numeric`` columns are renamed in a returned
            copy. ``None`` is returned as is.
        axis: The bound grouping axis; ``None`` or a ``cm`` axis names the column
            ``cm_concentration``.
    """
    if df is None:
        return df
    col = axis_column(axis)
    cols = getattr(df, "columns", ())
    renames = {
        old: new
        for old, new in (
            (LEVEL_COLUMN, col),
            (f"{LEVEL_COLUMN}_label", f"{col}_label"),
            (f"{LEVEL_COLUMN}_numeric", f"{col}_numeric"),
        )
        if old in cols and old != new
    }
    return df.rename(columns=renames) if renames else df


# Provenance: the doubled unit hit the 2026-08-13 experiment and the 2026-04-23 experiment; found 2026-08-18.
def axis_label(axis: GroupAxis | None) -> str:
    """X-axis label for the bound grouping factor.

    The Cm wording (with its µM unit) when the axis IS Cm or nothing is bound, so
    every existing dose plot is unchanged; the factor's own label otherwise.
    F4 moved FILENAMES onto the factor slug but left the on-plot text hardcoded,
    so a Medium-grouped run drew five medium names under an x-axis reading
    the default Cm label (``CM_AXIS_LABEL``) — the plot contradicting its own data.

    ``axis.label`` ALREADY carries the unit — :attr:`Factor.label` is defined as
    ``"<quantity> (<unit>)"`` — so appending ``(unit)`` here was appending it a
    second time: every figure on a ``<Quantity>_<unit>`` factor read
    ``"Antibiotic (µM) (µM)"``. Invisible on a Cm axis (short-circuited above) and
    on Medium/Species (no unit), so it hit exactly the current-schema dose
    experiments, on every figure any runner draws. It was found by LOOKING at a
    figure a factor rename had just produced; [INV-22] cannot see it,
    because the label names the right factor, just twice.

    Args:
        axis: The bound grouping axis, or ``None`` (the default dose label).
    """
    from friendchip.runners._helpers.plotting import (
        CM_AXIS_LABEL,
        CM_CONCENTRATION_UNIT,
    )

    if axis is None or not axis.label:
        return CM_AXIS_LABEL
    if axis.slug == "cm":
        # The legacy wording is a shortcut for ONE unit. A sheet may declare
        # another: `Cm_mM` is an accepted factor shape (`_unit_suffix`), and it
        # resolves to slug `cm`, unit `mM`, magnitudes unchanged — so answering
        # with the µM wording restated 1 mM as 1 µM, a 1000x misstatement of the
        # quantity with no conversion anywhere. `Cm_nM` and `Cm_M`
        # the same. Keep the friendly wording only where it is TRUE; otherwise the
        # factor's own label, which already carries the declared unit.
        raw = str(axis.unit).strip() if axis.unit else ""
        # A unit reaches here either normalised (`_unit_suffix`) or raw (affix
        # stripping keeps a suffix it does not recognise), so compare both ways —
        # an UNRECOGNISED unit is still a declared one and must not be overwritten.
        declared = _normalise_unit(raw) or raw.replace("\u03bc", "\u00b5")
        if not declared or declared == CM_CONCENTRATION_UNIT:
            return CM_AXIS_LABEL
    # `label` is the complete display string. Do not re-append the unit.
    return str(axis.label)


def dose_unit(axis: GroupAxis | None) -> str:
    """The bound dose axis's unit, for a label that states a dose itself (an MIC).

    µM when the axis is Cm or nothing is bound — the legacy convention
    ``axis_label`` keeps too — and the declared unit otherwise (``Cm_mM`` →
    ``mM``), normalised the same way; ``""`` when a non-Cm axis declares none.
    Without it growth_model's MIC bar would print µM whatever the axis said.

    Args:
        axis: The bound dose axis (`dose_axis`), or ``None`` (µM).
    """
    # From the review that unified growth_model.
    from friendchip.runners._helpers.plotting import CM_CONCENTRATION_UNIT

    if axis is None or not axis.label:
        return CM_CONCENTRATION_UNIT
    raw = str(axis.unit).strip() if axis.unit else ""
    if raw:
        return _normalise_unit(raw) or raw.replace("\u03bc", "\u00b5")
    return CM_CONCENTRATION_UNIT if axis.slug == "cm" else ""


#: Column naming the factor each row's level came from — ``Antibiotic_uM``,
#: ``Medium``, ``Cm``. Written by ``growth_aggregate`` beside the level itself,
#: because the level column's NAME is not invertible: ``medium`` could equally be
#: a data column. Absent from any aggregate written before 2026-08-18; readers
#: fall back to the legacy Cm spelling, which is what those all are.
AXIS_FACTOR_COLUMN = "axis_factor"


def resolve_pooled_axis(df: Any) -> tuple[GroupAxis, str | None]:
    """The grouping axis a POOLED, cross-experiment frame varies, and its column.

    The counterpart of :func:`group_axis`, which needs one experiment directory
    and so cannot answer for a frame concatenated from several. Precedence:

    1. :data:`AXIS_FACTOR_COLUMN` — recorded per row by ``growth_aggregate``.
       Authoritative, and the only source that names the FACTOR rather than
       inferring it from a column spelling.
    2. the legacy ``chloramphenicol_concentration`` / ``cm_concentration``
       column via :func:`find_level_column` — every aggregate written before
       that column existed, all of which are Cm by construction.

    Raises when the pooled roots disagree about what they varied: two different
    treatments on one axis is not a comparison, and the failure is otherwise
    silent (each root contributes its own level column, so every row is blank in
    the other's and a reader that picks one analyses half the data).

    Returns ``(axis, level_column)``. ``level_column`` is ``None`` when the frame
    carries no level at all — the caller's cue to skip with a stated reason
    rather than invent one.

    Args:
        df: A frame concatenated from several experiments (a study aggregate), read for
            ``axis_factor`` and the level columns.
    """
    cols = getattr(df, "columns", ())
    if AXIS_FACTOR_COLUMN in cols:
        names = sorted(
            {str(v).strip() for v in df[AXIS_FACTOR_COLUMN].dropna() if str(v).strip()}
        )
        if len(names) > 1:
            raise ValueError(
                f"The aggregated data mixes grouping factors ({', '.join(names)}), "
                "so there is no single axis to test across dates. Re-aggregate "
                "only the experiments that bind the same `analysis.factors.group_by`."
            )
        if names:
            axis = axis_from_factor_name(names[0])
            col = LEVEL_COLUMN if LEVEL_COLUMN in cols else find_level_column(df, axis)
            return axis, col
    return GroupAxis(), find_level_column(df)


#: Each row's level of the factor its experiment binds to the ``dose`` role, and
#: that factor's NAME: written by ``growth_aggregate`` beside ``level`` /
#: ``axis_factor``, which carry the ``group_by`` role. A study's dose-response fit
#: reads these, never the grouping level: the two roles may bind different
#: factors (``group_by: Medium``, ``dose: Antibiotic_uM``). Both blank on
#: a member that binds no dose. Absent from an aggregate written before 2026-11-22.
DOSE_LEVEL_COLUMN = "dose"
DOSE_FACTOR_COLUMN = "dose_factor"


def _cell_text(value: Any) -> str:
    """A cell as stripped text; ``""`` for None, NaN or blank."""
    if value is None or value != value:  # NaN check without importing pandas
        return ""
    return str(value).strip()


def resolve_pooled_dose(df: Any) -> tuple[GroupAxis | None, list[str]]:
    """The dose axis a pooled frame's members bind, from :data:`DOSE_FACTOR_COLUMN`.

    The dose counterpart of :func:`resolve_pooled_axis`, which answers for the
    ``group_by`` role. Returns ``(axis, unbound)``: ``unbound`` names the
    acquisitions (``date[/microscope]``) whose rows bind no dose factor, and
    ``axis`` is the one factor the others bind, or ``None`` when none binds one.
    The levels are the frame's :data:`DOSE_LEVEL_COLUMN`; the axis's ``values``
    stay empty, as :func:`axis_from_factor_name` explains.

    Raises ``ValueError`` when the members bind DIFFERENT dose factors (one
    dose-response through two treatments is not a comparison), and when a row of
    a member that binds one carries no level (partial metadata: a fit would
    silently drop those rows).

    Args:
        df: A frame concatenated from several experiments (a study aggregate),
            carrying :data:`DOSE_FACTOR_COLUMN` and :data:`DOSE_LEVEL_COLUMN`; its
            ``date`` and ``microscope`` columns name each member.
    """
    cols = list(getattr(df, "columns", ()))
    keys = tuple(c for c in ("date", "microscope") if c in cols)
    by_member: dict[str, set[str]] = {}
    for _i, row in df[[*keys, DOSE_FACTOR_COLUMN]].drop_duplicates().iterrows():
        by_member.setdefault(_row_label(row, cols, keys), set()).add(
            _cell_text(row[DOSE_FACTOR_COLUMN])
        )
    bound = {
        member: sorted(n for n in names if n) for member, names in by_member.items()
    }
    names = sorted({n for found in bound.values() for n in found})
    if len(names) > 1:
        listing = "; ".join(
            f"{member}: {', '.join(found) or 'none'}"
            for member, found in sorted(bound.items())
        )
        raise ValueError(
            "The aggregated experiments bind different dose factors "
            f"(analysis.factors.dose) — {listing}. One dose-response curve through "
            "two treatments is not a comparison: aggregate the experiments that "
            "bind the same dose apart."
        )
    unbound = sorted(member for member, names in by_member.items() if "" in names)
    if not names:
        return None, unbound
    if unbound:
        # Named on some rows of a member and blank on others: not "binds none".
        mixed = [m for m in unbound if bound.get(m)]
        if mixed:
            raise ValueError(
                f"{', '.join(mixed)}: the dose factor {names[0]!r} is recorded on "
                "some rows and not on others; re-run `friendchip aggregate`."
            )
        return axis_from_factor_name(names[0]), unbound
    missing = [
        _row_label(row, cols, (*keys, "position"))
        for _i, row in df.loc[[_cell_text(v) == "" for v in df[DOSE_LEVEL_COLUMN]]]
        .drop_duplicates(subset=[*keys, *(["position"] if "position" in cols else [])])
        .iterrows()
    ]
    if missing:
        shown = ", ".join(missing[:10]) + (" …" if len(missing) > 10 else "")
        raise ValueError(
            f"The dose factor {names[0]!r} has no level for {len(missing)} "
            f"position(s): {shown}. A dose-response fit would silently drop them; "
            "complete the sample sheet and re-run growth_analysis and "
            "`friendchip aggregate`."
        )
    return axis_from_factor_name(names[0]), []


def levels_are_dose(values: Any) -> bool:
    """Are these levels usable as an ordered numeric DOSE with a zero?

    Grouping, counting, ANOVA, Tukey, CLD and box plots work on ANY axis and must
    never be gated on this — named levels are exactly what those instruments are
    for. What genuinely needs a dose is anything that normalises to the zero level
    or places levels on a numeric x: a Greulich inhibition fit, an IC50, a
    normalise-to-Cm0, a correlation-vs-dose line. Those skip with a stated reason.

    A zero is required, not merely numeric: normalising to the zero-dose mean is
    undefined without one, and a "dose axis" of 5/10/20 µM has no baseline. Pure
    Python so this module keeps its stdlib-only import surface.

    Args:
        values: The levels present, any iterable. One None, NaN or non-number makes the
            answer False, and so does an empty iterable.
    """
    seen_zero = False
    n = 0
    for v in values:
        if v is None:
            return False
        try:
            f = float(v)
        except (TypeError, ValueError):
            return False
        if f != f:  # NaN
            return False
        n += 1
        if f == 0.0:
            seen_zero = True
    return bool(n) and seen_zero


def axis_from_factor_name(name: str | None, *, numeric: bool = True) -> GroupAxis:
    """Rebuild the grouping axis from a factor NAME alone.

    :func:`group_axis` reads one experiment directory. A CROSS-EXPERIMENT reader
    has no single directory to read: ``growth_significance_multi`` is handed a
    frame pooled from several roots. ``growth_aggregate`` therefore records the
    bound factor's name on every row it writes (``axis_factor``), and this turns
    that one string back into the same ``GroupAxis`` every label / slug / title
    helper already accepts — so a cross-date figure names the factor its inputs
    actually varied instead of asserting Cm.

    Quantity, unit, slug and label are derived exactly as :class:`Factor` derives
    them, so an axis rebuilt here is indistinguishable from one ``group_axis``
    resolved; a Cm (or empty) name returns the plain ``GroupAxis()`` defaults, so
    every legacy aggregate keeps its existing labels and filenames byte for byte.

    ``values`` stays EMPTY by construction. A pooled frame is keyed by
    ``(date, position)``, so a ``position → level`` map would silently collide
    across dates. Nothing that takes a ``GroupAxis`` for LABELLING reads
    ``values``; anything that needs the levels must read them from the frame.

    Args:
        name: The factor name a row records (``axis_factor``); ``None``, blank, or a
            legacy dose name (``cm`` or its long form, any case) gives the default
            ``GroupAxis()``.
        numeric: Whether the rebuilt axis is numeric; ignored when the default axis is
            returned.
    """
    clean = str(name or "").strip()
    if not clean or clean.lower() in {"cm", "chloramphenicol"}:  # lab-term-exempt: the default Cm axis alias
        return GroupAxis()
    pair = _unit_suffix(clean)
    quantity, unit = (pair[0], pair[1]) if pair else (clean, None)
    return GroupAxis(
        name=clean,
        values={},
        numeric=bool(numeric),
        unit=unit,
        slug=_slugify(quantity),
        label=f"{quantity} ({unit})" if unit else quantity,
    )


def axis_title_suffix(axis: GroupAxis | None) -> str:
    """``"Cm"`` or the factor's label — the trailing word in a "… vs X" title.

    DELIBERATELY the label, unit included ("… vs Antibiotic (µM)"), not the bare
    quantity. A title is read away from its axes — in a report, a slide, a
    filename listing — and the unit is the part that makes the number it
    describes meaningful there. Revisit only with a reason; it is a style call,
    not a defect, and changing it moves the title of every figure on a
    unit-carrying factor.

    Args:
        axis: The bound grouping axis, or ``None`` (``"Cm"``).
    """
    if axis is None or not axis.label or axis.slug == "cm":
        return "Cm"
    return str(axis.label)


def axis_vs_phrase(axis: GroupAxis | None) -> str:
    """``" vs <axis>"`` to append to a title, ``""`` when the run is POOLED.

    A pooled run has one level, so "growth rate vs All positions" compares
    nothing; the title just drops the phrase. Only for the "… vs X" shape —
    "per X" and legend-title uses of `axis_title_suffix` need their own wording.

    Args:
        axis: The bound grouping axis, or ``None``; the pooled axis (`POOLED_AXIS`)
            gives ``""``.
    """
    if axis is not None and axis.slug == POOLED_AXIS.slug:
        return ""
    return f" vs {axis_title_suffix(axis)}"


# ---------------------------------------------------------------------------
# Culture composition — the ONE metadata reader for "what is in this chamber".
# Goes through `load_factors` (both sheet schemas); never `"Prot" in text`, which also matches "Prototroph".
# ---------------------------------------------------------------------------

_TROPH_PROTO = "prototroph"
_TROPH_AUXO = "auxotroph"

# Columns that describe the culture, most specific first.
#
# `Culture` is the current schema's dedicated field ("Prototroph + Auxotroph").
# `Condition` is what the LEGACY sheet's packed `Treatment` column decomposes to
# ("Prot + Aux", "Prot") — the legacy schema never reaches a runner as
# `Treatment`, which is why looking for that name found nothing on the 2025-05-29 experiment.
# The rest are fallbacks for hand-made sheets.
_CULTURE_COLUMNS = ("Culture", "Condition", "Treatment", "Sample", "Species")

# Process-scoped cache (the sheet is read-only; `load_factors` re-parses and
# re-logs per call). Keyed on the CHANNEL LIST as well as the path: keyed on the
# path alone, the first caller's channel-less parse won for every later caller.
def _chamber_stamp(config: Mapping[str, Any] | None) -> tuple[tuple[str, str], ...]:
    """The chamber layout, part of every sheet cache key: a chamber's rows are
    its source's (`_inherit_chamber_rows`), so adding one changes the answer."""
    if not config:
        return ()
    return tuple(
        (chamber, source)
        for source, chambers in chambered_images(config).items()
        for chamber in chambers
    )


def _sheet_stamp(source_dir: Path) -> tuple[tuple[str, int, int], ...]:
    """What the sample sheet looks like RIGHT NOW — part of every role cache key.

    The role caches were keyed on the path and the channel list alone, and they
    cache an EMPTY answer as readily as a real one. So opening an experiment
    before its `Metadata.txt` existed cached `{}` for the lifetime of the server
    process, and adding the sheet and refreshing never discovered the preset or
    the composition; editing an existing Culture/Species declaration kept the old
    answer just as durably. One `stat` per candidate name, on a read
    that already touches the disk.

    `(name, size, mtime_ns)` per existing sheet, missing ones simply absent — so
    creating a sheet changes the stamp exactly as editing one does.
    """
    out: list[tuple[str, int, int]] = []
    for name in SAMPLE_SHEET_NAMES:
        try:
            st = (Path(source_dir) / name).stat()
        except OSError:
            continue
        out.append((name, st.st_size, st.st_mtime_ns))
    return tuple(out)


_CULTURE_CACHE: dict[
    tuple[
        str, tuple[str, ...], tuple[tuple[str, int, int], ...],
        tuple[tuple[str, str], ...],
    ],
    dict[int, tuple[str, ...]],
] = {}


def _troph_roles(text: str, *, keep_unknown: bool = False) -> tuple[str, ...]:
    """Trophic roles named by one cell of a culture column.

    ``"Prototroph + Auxotroph"`` → ``("prototroph", "auxotroph")``;
    ``"Prototroph"`` → ``("prototroph",)``; ``"Prot + Aux | Cm 0 μM"`` →
    ``("prototroph", "auxotroph")`` (the dose after ``|`` is not a culture).
    A word that names neither is dropped, unless ``keep_unknown``: then it is
    kept, lower-cased, as its own type (``"Sender + Receiver"`` →
    ``("sender", "receiver")``) — another lab's vocabulary still says how many
    cell types a chamber holds and which.
    """
    head = str(text).split("|", 1)[0]
    roles: list[str] = []
    for part in re.split(r"\+|/|,|&", head):
        low = part.strip().lower()
        if not low:
            continue
        # "auxotroph" does not contain "prot"; check it first anyway so a future
        # spelling that does cannot silently land in the prototroph bucket.
        if "aux" in low:
            roles.append(_TROPH_AUXO)
        elif "prot" in low:
            roles.append(_TROPH_PROTO)
        elif keep_unknown:
            roles.append(re.sub(r"\s+", " ", low))
    return tuple(roles)


#: Sheet columns that name the strains in a chamber. The Culture column gives
#: TROPHIC ROLES; this one names the STRAINS, and the difference matters: a
#: "Auxotroph + Auxotroph" experiment (the 2025-02-13 experiment) has a strain in each channel,
#: so roles cannot say which fluorescence channels are occupied and the species
#: text can — it spells the fluorophore into the strain name.
_SPECIES_COLUMNS = ("Species", "Strains", "Strain")


# Provenance: one study's experiments mix monoculture and
# co-culture positions — the 2026-07-01 experiment is 15 co-culture and 5 monoculture,
# the 2026-08-04 experiment the other way round.
def declared_channels(
    source_dir: Path, config: dict | None = None, *, quiet: bool = False
) -> dict[int, tuple[str, ...]]:
    """``{position: fluorescence channels that hold a strain}``, from the sheet.

    The ONE door for "is there anything to segment in this channel at this
    position?". A monoculture position names one fluorophore
    ("E. coli StrainA-GFP"), a co-culture names two
    ("E. coli StrainA-GFP + E. coli StrainB-mCherry"), and some experiments mix
    the two WITHIN one experiment (e.g. 15 co-culture positions and 5
    monoculture, or the other way round), which is why this is per POSITION and
    not per experiment.

    EMPTY when the sheet has no species column, or when a position's cell names
    none of the selected channels — the caller then has no basis to claim a
    channel is absent, and must behave exactly as it did before. Absence of a
    declaration is not a declaration of absence.

    Args:
        source_dir: The experiment's source directory holding the sample sheet.
        config: The experiment config, or ``None``. ``channels.selected`` names the
            channels looked for in the species text (case-insensitive); with none
            selected the answer is empty.
        quiet: Passed to `load_factors`: True keeps the sheet's warnings out of the log.
    """
    channels = tuple(
        str(c) for c in (_section(config or {}, "channels").get("selected") or ())
    )
    if not channels:
        return {}
    table = load_factors(source_dir, config, quiet=quiet)
    out: dict[int, tuple[str, ...]] = {}
    for name in _SPECIES_COLUMNS:
        factor = table.get(name)
        if factor is None:
            continue
        for pos, value in factor.values.items():
            text = str(value).lower()
            found = tuple(c for c in channels if c.lower() in text)
            if found:
                out[int(pos)] = found
        if out:
            break
    return out


# Provenance: the 2026 rerun wrote one config template for all 38 experiments,
# so `channels.selected` named all three channels on a GFP-only monoculture
# experiment too (2026-07-15, 20 positions of one strain); the radius gate kept reading
# the config and failed the batch (a sibling of the crash on a channel with no
# strain).
def experiment_fluor_channels(
    source_dir: Path, config: dict | None = None, *, quiet: bool = False
) -> set[str]:
    """The fluorescence channels this experiment actually holds a strain in.

    The ONE door for a two-channel stage's "does this experiment have a partner
    at all?" gate. The sheet decides when it can: the union of `declared_channels`
    over every selected position. When the sheet cannot say — no species column,
    or any selected position it does not name a channel for — the answer is the
    CONFIGURED fluorescence channels, exactly as before, because absence of a
    declaration is not a declaration of absence.

    Why the sheet and not the config: one config template may serve many
    experiments, so `channels.selected` can name all three channels on an
    experiment whose 20 positions all hold one GFP strain. Segmentation and
    tracking read the sheet per position for the same reason; a gate
    reading the config fails the batch.

    The config fallback is `configured_growth_channels`, not a fluorophore allow-list
    (`growth_channels` itself narrows by this door). A fluorophore
    allow-list would answer EMPTY on a label-free experiment
    (`channels.selected = ["Phase"]`) — and empty is the one answer this gate reads
    as "cannot tell", so `growth_radius_analysis` failed rc=1 on a perfectly good
    single-strain experiment instead of skipping. One strain channel is a declared
    monoculture whatever it is called; an EMPTY selection still declares nothing,
    and the door returns the pair for it, so that case keeps its rc=1.

    Args:
        source_dir: The experiment's source directory holding the sample sheet.
        config: The experiment config, or ``None``. It supplies the configured strain
            channels (the fallback), ``positions.selected``, and the reporter mode
            (``acquisition.fluorescence_is_expression``), in which the configured
            channels are returned unread.
        quiet: Passed to `load_factors`: True keeps the sheet's warnings out of the log.
    """
    from .scope import (
        _resolve_positions_int,
        configured_growth_channels,
        fluorescence_is_expression,
    )

    configured = set(configured_growth_channels(config or {}))
    # The sheet names the reporters' fluorophores; they are not strains here.
    if fluorescence_is_expression(config or {}):
        return configured
    declared = declared_channels(Path(source_dir), dict(config or {}), quiet=quiet)
    if not declared:
        return configured
    try:
        selected = _resolve_positions_int(config or {})
    except Exception:  # noqa: BLE001 - boundary: an unresolvable selection means "all declared"
        selected = []
    positions = selected or sorted(declared)
    if any(int(p) not in declared for p in positions):
        return configured
    from .scope import NON_STRAIN_CHANNELS

    found = {
        c for p in positions for c in declared[int(p)]
        if c.lower() not in NON_STRAIN_CHANNELS
    }
    return found or configured


def culture_roles(
    source_dir: Path, config: dict | None = None
) -> dict[int, tuple[str, ...]]:
    """``{position: trophic roles}`` from whichever culture column the sheet has.

    A Culture word naming neither prototroph nor auxotroph is kept as its own
    type (``_troph_roles(keep_unknown=True)``), so a co-culture in another lab's
    vocabulary is still a co-culture and names its composition.

    Empty when no culture column is present — the caller then has no basis to
    claim anything about composition, which is the honest answer.

    Args:
        source_dir: The experiment's source directory holding the sample sheet. The
            answer is cached per directory, channel list and sheet size and mtime.
        config: The experiment config, or ``None``; its ``channels.selected`` goes to
            the sheet reader and into the cache key.
    """
    channels = tuple(
        str(c) for c in (_section(config or {}, "channels").get("selected") or ())
    )
    key = (str(source_dir), channels, _sheet_stamp(source_dir), _chamber_stamp(config))
    cached = _CULTURE_CACHE.get(key)
    if cached is not None:
        return cached
    table = load_factors(source_dir, config)
    out: dict[int, tuple[str, ...]] = {}
    for name in _CULTURE_COLUMNS:
        factor = table.get(name)
        if factor is None:
            continue
        found = {
            int(pos): roles
            for pos, value in factor.values.items()
            if (roles := _troph_roles(str(value), keep_unknown=True))
        }
        if found:
            out = found
            break
    _CULTURE_CACHE[key] = out
    return out


#: The colour/label preset every runner receives (`resolve_expt_config`) is the
#: vehicle for the sheet's fluorophore<->role binding: it names WHICH CHANNEL
#: CARRIES THE PROTOTROPH. "ProtAux" = GFP prototroph / mCherry auxotroph (the
#: lab's usual pairing), "AuxProt" = mCherry prototroph / GFP auxotroph (strains
#: the lab has, unused so far), "AuxAux" = no prototroph. The ONE place a preset
#: name is tied to a channel; everything downstream asks `prototroph_channel`.
PRESET_PROTOTROPH_CHANNEL: dict[str, str] = {"ProtAux": "GFP", "AuxProt": "mCherry"}
_FLUOROPHORE_CHANNELS: tuple[str, str] = ("GFP", "mCherry")  # identity-door: the door's fallback vocabulary


def prototroph_channel(expt_config: str | None) -> str | None:
    """Which fluorescence channel carries the prototroph under *expt_config*.

    ``None`` when the preset names no prototroph (``AuxAux``, the generic table,
    unset) — a caller that needs one then REFUSES with the reason, never assumes.

    Args:
        expt_config: A colour/label preset name (``ProtAux``, ``AuxProt``, ...), as
            `resolve_expt_config` gives it; ``None`` or any other name gives None.
    """
    return PRESET_PROTOTROPH_CHANNEL.get(str(expt_config or ""))


def auxotroph_channel(expt_config: str | None) -> str | None:
    """The partner channel of `prototroph_channel` — the auxotroph's — or None.

    Args:
        expt_config: A colour/label preset name (``ProtAux``, ``AuxProt``, ...), as
            `resolve_expt_config` gives it; ``None`` or any other name gives None.
    """
    proto = prototroph_channel(expt_config)
    if proto is None:
        return None
    return next(c for c in _FLUOROPHORE_CHANNELS if c != proto)


_CHANNEL_ROLES_CACHE: dict[
    tuple[
        str, tuple[str, ...], tuple[tuple[str, int, int], ...],
        tuple[tuple[str, str], ...],
    ],
    dict[int, dict[str, str]],
] = {}


def channel_roles(
    source_dir: Path, config: dict | None = None
) -> dict[int, dict[str, str]]:
    """``{position: {channel: trophic role}}`` — the fluorophore<->role binding, from
    the sheet and nothing else (identity assignment v2).

    The sheet already says which is which: the species cell spells the fluorophore
    into each strain name (``E. coli StrainA-GFP + E. coli StrainB-mCherry``) and the
    culture cell spells the roles IN THE SAME ORDER (``Prototroph + Auxotroph``).
    The i-th fluorophore found in the species text, in order of appearance, pairs
    with the i-th role. A position whose counts disagree (two strains, one role)
    is left out rather than guessed; a position with one strain and one role pairs
    them. Empty when either column is missing — absence of a declaration is not a
    declaration, and every caller keeps its previous behaviour.

    Args:
        source_dir: The experiment's source directory holding the sample sheet. The
            answer is cached per directory, fluorophore list and sheet size and mtime.
        config: The experiment config, or ``None``. ``channels.selected`` limits the
            fluorophores looked for to the GFP / mCherry among it (both when it names
            neither).
    """
    channels = tuple(
        str(c) for c in (_section(config or {}, "channels").get("selected") or ())
    )
    fluoro = tuple(c for c in channels if c in _FLUOROPHORE_CHANNELS) or _FLUOROPHORE_CHANNELS
    key = (str(source_dir), fluoro, _sheet_stamp(source_dir), _chamber_stamp(config))
    cached = _CHANNEL_ROLES_CACHE.get(key)
    if cached is not None:
        return cached
    table = load_factors(source_dir, config)
    species = next((f for n in _SPECIES_COLUMNS if (f := table.get(n)) is not None), None)
    culture = next((f for n in _CULTURE_COLUMNS if (f := table.get(n)) is not None), None)
    out: dict[int, dict[str, str]] = {}
    if species is not None and culture is not None:
        for pos, value in species.values.items():
            text = str(value).lower()
            found = sorted(
                (text.find(c.lower()), c) for c in fluoro if c.lower() in text
            )
            roles = _troph_roles(str(culture.values.get(pos, "")))
            if found and len(found) == len(roles):
                out[int(pos)] = {c: r for (_, c), r in zip(found, roles, strict=True)}
    _CHANNEL_ROLES_CACHE[key] = out
    return out


_CHANNEL_STRAINS_CACHE: dict[
    tuple[
        str, tuple[str, ...], tuple[tuple[str, int, int], ...],
        tuple[tuple[str, str], ...],
    ],
    dict[int, dict[str, str]],
] = {}


def channel_strains(
    source_dir: Path, config: dict | None = None
) -> dict[int, dict[str, str]]:
    """``{position: {channel: strain label}}`` — which ORGANISM is on which channel.

    The sibling of `channel_roles`: that one answers "prototroph or auxotroph",
    this one "which strain". Both read the sheet's species cell, which spells the
    fluorophore into each strain name
    (``E. coli StrainA-GFP + E. coli StrainB-mCherry``), so the binding is DECLARED.
    The alternative — reading it off the pairing folder's ``<GFP>+<mCherry>``
    name — assumes an order the folder does not promise, and is the same
    hardcoded role<->fluorophore assumption `channel_roles` refuses; a
    reversed pair or a folder that is not a pairing then names the wrong organism.

    The label is the sheet's text for that strain VERBATIM, for the reason
    `load_strains` keeps its keys opaque: trimming ``E. coli`` off the front and
    ``-GFP`` off the back needs vocabularies of binomials and fluorophores, and a
    mis-trim is a silently wrong organism.

    Each packed part is asked which fluorophore it names, rather than pairing by
    order: a part naming none, or two parts naming the same channel, is left out
    rather than guessed. Empty when the sheet has no species column — absence of
    a declaration is not a declaration of absence.

    Args:
        source_dir: The experiment's source directory holding the sample sheet. The
            answer is cached per directory, fluorophore list and sheet size and mtime.
        config: The experiment config, or ``None``. ``channels.selected`` limits the
            fluorophores looked for to the GFP / mCherry among it (both when it names
            neither).
    """
    channels = tuple(
        str(c) for c in (_section(config or {}, "channels").get("selected") or ())
    )
    fluoro = tuple(c for c in channels if c in _FLUOROPHORE_CHANNELS) or _FLUOROPHORE_CHANNELS
    key = (str(source_dir), fluoro, _sheet_stamp(source_dir), _chamber_stamp(config))
    cached = _CHANNEL_STRAINS_CACHE.get(key)
    if cached is not None:
        return cached
    table = load_factors(source_dir, config)
    species = next((f for n in _SPECIES_COLUMNS if (f := table.get(n)) is not None), None)
    out: dict[int, dict[str, str]] = {}
    if species is not None:
        for pos, value in species.values.items():
            text = str(value or "").strip()
            if not text:
                continue
            per_channel: dict[str, str] = {}
            ambiguous = False
            for part in _split_packed(text):
                named = [c for c in fluoro if c.lower() in part.lower()]
                if len(named) != 1:
                    ambiguous = True
                    continue
                if named[0] in per_channel:
                    ambiguous = True
                    continue
                per_channel[named[0]] = part.strip()
            if per_channel and not ambiguous:
                out[int(pos)] = per_channel
    _CHANNEL_STRAINS_CACHE[key] = out
    return out


def channel_naming_inputs(
    config: Mapping[str, Any], source_dir: Path | None = None
) -> Any:
    """The `NamingInputs` for this experiment: the user's
    ``acquisition.channel_names``, every fluorophore the sample sheet's strain
    names spell (with its spectral family), and the channel folders an earlier
    export already wrote. Built once per run; `NamingInputs.name` applies it.

    Args:
        config: The experiment config; ``acquisition.channel_names`` gives the declared
            names, and its paths locate the sample sheet and the Tiff tree.
        source_dir: The experiment's source directory; ``None`` takes it from *config*.
            When neither gives one, only the declared names are returned.
    """
    from friendchip.config.adapters import source_dir_path
    from friendchip.image.channels import (
        NamingInputs,
        declared_channel_names,
        fluorophore_words,
    )

    from .scope import _tiff_root

    src = Path(source_dir) if source_dir is not None else source_dir_path(config)
    if src is None:
        return NamingInputs(declared=tuple(sorted(declared_channel_names(config).items())))
    words: list[tuple[str, str]] = []
    try:
        table = load_factors(src, dict(config))
        species = next(
            (f for n in _SPECIES_COLUMNS if (f := table.get(n)) is not None), None
        )
    except (OSError, ValueError):
        species = None
    for value in (species.values.values() if species is not None else ()):
        for pair in fluorophore_words(str(value or "")):
            if pair not in words:
                words.append(pair)
    folders: set[str] = set()
    root = _tiff_root(config, src)
    try:
        for pos in root.glob("Pos*"):
            if pos.is_dir():
                folders.update(p.name for p in pos.iterdir() if p.is_dir() and p.name != "meta")
    except OSError:
        pass
    return NamingInputs(
        declared=tuple(sorted(declared_channel_names(config).items())),
        sheet_fluorophores=tuple(words),
        existing_folders=tuple(sorted(folders)),
    )


def colour_preset_for_roles(
    roles: tuple[str, ...],
    by_channel: Mapping[str, str] | None = None,
    strains: Mapping[str, str] | None = None,
) -> str | None:
    """Channel colour/label preset for one position's trophic roles.

    COLOUR FOLLOWS IDENTITY (user, 2026-10-24): the preset
    is chosen from which channel carries which ROLE, never assumed from the
    fluorophore.

    ``by_channel`` (from `channel_roles`) binds roles to channels:
    - a prototroph on GFP → ``ProtAux``, on mCherry → ``AuxProt``;
    - a lone auxotroph → the table that makes ITS channel yellow (``ProtAux``
      on mCherry, ``AuxProt`` on GFP) — it used to be ``AuxAux`` whatever the
      channel, so a GFP auxotroph was indigo;
    - two auxotrophs → the first by strain name (``strains``, from
      `channel_strains`) is yellow: ``AuxAux`` when it is on mCherry,
      ``AuxAuxSwapped`` on GFP (without strain names, ``AuxAux``).

    No binding → ``None``, the generic table, whose labels say the role is not
    declared. It never returns ``ProtAux`` there — that would assume the
    prototroph is on GFP, a guess the colour rule forbids. The preset is a colour
    choice, not a claim about composition — ask `is_coculture` for that.

    Args:
        roles: The position's trophic roles (`culture_roles`); empty gives None.
        by_channel: The position's ``{channel: role}`` (`channel_roles`); ``None`` or
            empty gives None.
        strains: The position's ``{channel: strain}`` (`channel_strains`), read only to
            order two auxotrophs; without it two auxotrophs give ``AuxAux``.
    """
    if not roles or not by_channel:
        return None
    proto = next((c for c, r in by_channel.items() if r == _TROPH_PROTO), None)
    if proto is not None:
        return next(
            (name for name, ch in PRESET_PROTOTROPH_CHANNEL.items() if ch == proto),
            "ProtAux",
        )
    auxo = [c for c, r in by_channel.items() if r == _TROPH_AUXO]
    if len(auxo) == 1:
        # The table whose auxotroph slot is this channel; the other slot is unused.
        return next(
            (name for name, ch in PRESET_PROTOTROPH_CHANNEL.items() if ch != auxo[0]),
            None,
        )
    if len(auxo) >= 2:
        named = {c: str((strains or {}).get(c) or "") for c in auxo}
        if all(named.values()):
            first = min(auxo, key=lambda c: (named[c].lower(), c))
            return "AuxAuxSwapped" if first.lower() == "gfp" else "AuxAux"  # identity-door: preset choice
        return "AuxAux"
    return None


def is_coculture(roles: tuple[str, ...]) -> bool:
    """Does this position hold two strains? The question presets cannot answer.

    Args:
        roles: One position's trophic roles (`culture_roles`).
    """
    return len(roles) >= 2


_CELL_IDENTITY_CACHE: dict[
    tuple[
        str, tuple[str, ...], tuple[tuple[str, int, int], ...],
        tuple[tuple[str, str], ...],
    ],
    dict[int, dict[str, dict[str, str]]],
] = {}


def cell_identity(
    source_dir: Path, config: dict | None = None, *, quiet: bool = False
) -> dict[int, dict[str, dict[str, str]]]:
    """``{position: {channel: {"strain", "culture", "role"}}}`` — THE identity
    door.

    Storage is keyed by channel (what was acquired); meaning is keyed by the
    cell (what the sample sheet says it is). This joins the two, once, from
    Metadata.txt alone:

    - ``Species`` names each strain, ``Culture`` its type, in the SAME order
      (``E. coli StrainA-GFP + E. coli StrainB-mCherry`` / ``Prototroph +
      Auxotroph``).
    - A ``Channel`` column, when the sheet has one, binds the parts to channels
      in that order; otherwise each strain is bound to the ONE acquired channel
      its name spells (``…-GFP``). Never by the config's channel order: a sheet
      that lists the mCherry strain first would bind it to GFP.
    - ``culture`` is the sheet's word verbatim (any lab's vocabulary);
      ``role`` folds it to ``prototroph`` / ``auxotroph`` where it names one,
      else ``""``. ``strain`` is verbatim and never parsed.

    A position the sheet cannot bind (counts disagree, a strain naming no or two
    acquired channels, two strains on one channel) is LEFT OUT, never guessed —
    `friendchip validate` names it. Empty when the sheet has no Species/Culture.

    Args:
        source_dir: The experiment's source directory holding the sample sheet. The
            answer is cached per directory, acquired channels and sheet size and mtime.
        config: The experiment config, or ``None``; ``channels.selected`` (less Phase)
            are the acquired channels strains are bound to, GFP and mCherry when it
            names none.
        quiet: True reads the sheet without logging its warnings (`load_factors`),
            for a verifier whose stage logged them. The answer is the
            same; a quiet read is not cached, so a later read in the process still
            says what is wrong with the sheet.
    """
    acquired = _identity_channels(config)
    key = (str(source_dir), acquired, _sheet_stamp(source_dir), _chamber_stamp(config))
    cached = _CELL_IDENTITY_CACHE.get(key)
    if cached is not None:
        return cached
    out: dict[int, dict[str, dict[str, str]]] = {}
    bound = _bind_sheet_positions(source_dir, config, acquired, quiet=quiet)
    for pos, (cells, _reason) in bound.items():
        if cells is not None:
            out[pos] = cells
    if not quiet:
        _CELL_IDENTITY_CACHE[key] = out
    return out


def position_strains(
    source_dir: Path, config: dict | None = None
) -> dict[int, list[str]]:
    """``{position: [strain, ...]}``: the sheet's Species cell, split on
    ``" + "`` and otherwise verbatim (``E. coli StrainA-GFP-resistant``), in sheet
    order.

    What a viewer is told the cells ARE. Unlike `cell_identity` it binds nothing
    to channels, so a position that door refuses still has its strains named.
    Empty when the sheet has no Species column.

    Args:
        source_dir: The experiment's source directory holding the sample sheet.
        config: The experiment config, or ``None``, passed to the sheet reader
            (`load_factors`).
    """
    table = load_factors(source_dir, config)
    species = next((f for n in _SPECIES_COLUMNS if (f := table.get(n)) is not None), None)
    out: dict[int, list[str]] = {}
    for pos, value in (species.values if species else {}).items():
        if _is_missing(value):
            continue
        strains = [str(x).strip() for x in _split_packed(str(value)) if str(x).strip()]
        if strains:
            out[int(pos)] = strains
    return out


def unbound_identity(source_dir: Path, config: dict | None = None) -> dict[int, str]:
    """``{position: why the sheet cannot bind it}`` — what `cell_identity` left out.

    Only positions that DECLARE something (a Species or Culture value) and still
    cannot be bound; a blank row declares nothing and is not listed. Each reason
    names the fix. Read by `friendchip validate` (an error) and growth_analysis's
    log, and recorded as ``unbound_reasons`` in `CELL_IDENTITY_RECORD`.

    Args:
        source_dir: The experiment's source directory holding the sample sheet.
        config: The experiment config, or ``None``; ``channels.selected`` (less Phase)
            are the acquired channels strains are bound to, GFP and mCherry when it
            names none.
    """
    return {
        pos: reason
        for pos, (cells, reason) in _bind_sheet_positions(
            source_dir, config, _identity_channels(config)
        ).items()
        if cells is None
    }


#: The fix every unbindable position shares: say it explicitly.
_CHANNEL_COLUMN_FIX = (
    "add a Channel column to the sample sheet naming each strain's channel in "
    "the same order (e.g. 'GFP + mCherry')"
)


def _identity_channels(config: dict | None) -> tuple[str, ...]:
    """The acquired fluorescence channels the door binds strains to."""
    return tuple(
        str(c) for c in (_section(config or {}, "channels").get("selected") or ())
        if str(c).lower() != "phase"
    ) or _FLUOROPHORE_CHANNELS


def _bind_sheet_positions(
    source_dir: Path, config: dict | None, acquired: tuple[str, ...],
    *, quiet: bool = False,
) -> dict[int, tuple[dict[str, dict[str, str]] | None, str]]:
    """``{position: (cells, "") or (None, reason)}`` for every position the
    sheet declares cells at — the ONE binding rule behind `cell_identity` and
    `unbound_identity`, so the reason given is the rule that refused. ``quiet``
    reads the sheet without logging its warnings."""
    table = load_factors(source_dir, config, quiet=quiet)
    species = next((f for n in _SPECIES_COLUMNS if (f := table.get(n)) is not None), None)
    culture = next(
        (f for n in _CULTURE_COLUMNS if n not in _SPECIES_COLUMNS
         and (f := table.get(n)) is not None), None,
    )
    explicit = next((f for n in ("Channel", "Channels") if (f := table.get(n)) is not None), None)
    out: dict[int, tuple[dict[str, dict[str, str]] | None, str]] = {}
    positions = sorted(
        set(species.values if species else {}) | set(culture.values if culture else {})
    )
    for pos in positions:
        strains = _split_packed(str((species.values if species else {}).get(pos) or ""))
        words = _split_packed(
            str((culture.values if culture else {}).get(pos) or "").split("|", 1)[0]
        )
        strains = [x.strip() for x in strains if x.strip()]
        words = [w.strip() for w in words if w.strip()]
        n = max(len(strains), len(words))
        if n == 0:
            continue
        out[int(pos)] = _bind_cells(
            strains, words,
            str((explicit.values if explicit else {}).get(pos) or "").strip(),
            acquired,
        )
    return out


def _bind_cells(
    strains: list[str], words: list[str], explicit: str, acquired: tuple[str, ...]
) -> tuple[dict[str, dict[str, str]] | None, str]:
    """One position's cells, or ``(None, reason)`` naming the fix."""
    n = max(len(strains), len(words))
    chans_text = ", ".join(acquired)
    if (words and len(words) not in (1, n)) or (strains and len(strains) != n):
        return None, (
            f"Species names {len(strains)} strain(s) but Culture names {len(words)} "
            "type(s); give one Culture word per strain, in the same order"
        )
    if explicit:
        chans = [c.strip() for c in _split_packed(explicit) if c.strip()]
        if len(chans) != n:
            return None, (
                f"the Channel column names {len(chans)} channel(s) for {n} strain(s); "
                "name one channel per strain, in the same order"
            )
    elif strains:
        bound = bind_strains_to_channels(strains, acquired)
        if bound is None:
            named = {
                s: [c for c in acquired if c.lower() in s.lower()] for s in strains
            }
            bad = next((s for s, cs in named.items() if len(cs) != 1), None)
            if bad is not None:
                what = "no" if not named[bad] else "more than one"
                return None, (
                    f"strain {bad!r} names {what} acquired channel ({chans_text}); "
                    + _CHANNEL_COLUMN_FIX
                )
            return None, (
                f"two strains name the same channel ({chans_text}); "
                + _CHANNEL_COLUMN_FIX
            )
        chans = bound
    elif len(acquired) == 1:
        chans = [acquired[0]] * n
    else:
        return None, (
            f"Culture declares {n} type(s) but there is no Species column to bind "
            f"them to {chans_text}; add a Species column, or "
            + _CHANNEL_COLUMN_FIX
        )
    if "" in chans or len(set(chans)) != n:
        return None, f"two strains share one channel ({', '.join(chans)}); " + _CHANNEL_COLUMN_FIX
    cells: dict[str, dict[str, str]] = {}
    for i, ch in enumerate(chans):
        word = words[i] if len(words) == n else (words[0] if words else "")
        folded = _troph_roles(word)
        cells[ch] = {
            "strain": strains[i] if strains else "",
            "culture": word,
            "role": folded[0] if len(folded) == 1 else "",
        }
    return cells, ""


def position_styles(source_dir: Path, config: dict | None = None) -> dict[int, Any]:
    """``{position: ExperimentStyle}`` — each position's colour/label vocabulary
    from `cell_identity`, named by the preset it matches (else ``"custom"``).

    Args:
        source_dir: The experiment's source directory holding the sample sheet (read
            through `cell_identity`).
        config: The experiment config, or ``None``, passed to `cell_identity`.
    """
    from .scope import (
        COLOUR_PRESETS,
        ExperimentStyle,
        _get_channel_metadata,
        identity_table,
        other_culture_slots,
    )

    presets = {
        name: {ch: (m["color"].upper(), m["label"]) for ch, m in _get_channel_metadata(name).items()}
        for name in COLOUR_PRESETS
    }
    out: dict[int, Any] = {}
    identity = cell_identity(source_dir, config)
    # One experiment-wide order for the Culture words with no built-in colour,
    # so a type keeps its colour at every position.
    slots = other_culture_slots(identity)
    for pos, cells in identity.items():
        tab = identity_table(cells, slots)
        sig = {ch: (m["color"].upper(), m["label"]) for ch, m in tab.items()}
        name = next(
            (p for p, ref in presets.items()
             if all(ref.get(ch) == v for ch, v in sig.items()) and set(sig) <= set(ref)),
            "custom",
        )
        out[pos] = ExperimentStyle(name, tab)
    return out


def merged_style(styles: Iterable[Any]) -> Any | None:
    """One style for a picture showing several positions, or ``None``.

    What an image cut into chambers is drawn in when it is drawn whole: every
    chamber's channel -> colour and label together. ``None`` when two of them
    give one channel different looks (one colour cannot be true of both), or when
    any has no style.

    Args:
        styles: The positions' styles (`position_styles` values), ``None`` for a
            position the sheet does not bind.
    """
    from .scope import ExperimentStyle

    table: dict[str, dict[str, str]] = {}
    names: list[str] = []
    for style in styles:
        if style is None:
            return None
        names.append(str(style))
        for channel, look in style.table.items():
            if table.setdefault(channel, look) != look:
                return None
    if not names:
        return None
    return ExperimentStyle(names[0] if len(set(names)) == 1 else "custom", table)


def experiment_colour_preset(
    source_dir: Path, config: dict | None = None
) -> str | None:
    """One preset for the whole experiment: every position's, which must agree.

    A figure colours a CHANNEL once for the whole run, so a plate whose
    positions disagree about which channel carries which role cannot be
    coloured by role — it is warned about, naming the positions, and the most
    common preset is used (ties: the first position's). It used to take the
    first position's silently. Pooling such a plate's channel is itself an
    analysis defect, not a colour one.

    Args:
        source_dir: The experiment's source directory holding the sample sheet; its name
            also starts the disagreement warning.
        config: The experiment config, or ``None``, passed to `position_styles`.
    """
    from collections import Counter

    styles = position_styles(source_dir, config)
    if not styles:
        return None
    from .scope import ExperimentStyle

    # Positions disagree only when one CHANNEL carries two cell types (colour or
    # label) — a monoculture position declares a subset of a co-culture's
    # channels, which is not a disagreement. Comparing whole tables warned on
    # every mixed mono/co-culture plate (the 2026-07-01 experiment, the 2026-08-04 experiment) and, with the
    # monocultures in the majority, would have coloured the partner channel as
    # "role not declared".
    per_channel: dict[str, dict[tuple[str, str], list[int]]] = {}
    for pos, st in sorted(styles.items()):
        for ch, m in st.table.items():
            per_channel.setdefault(ch, {}).setdefault(
                (m["color"], m["label"]), []
            ).append(pos)
    conflicts = {ch: v for ch, v in per_channel.items() if len(v) > 1}

    def _sig(style: Any) -> tuple:
        return (str(style), tuple(sorted(
            (ch, m["color"], m["label"]) for ch, m in style.table.items()
        )))

    presets = {pos: _sig(st) for pos, st in sorted(styles.items())}
    by_sig = {_sig(st): st for st in styles.values()}
    counts = Counter(presets.values())
    first = presets[min(presets)]
    if not conflicts:
        # One table for every position: the widest, completed from the others.
        base = by_sig[max(counts, key=lambda s: (len(s[1]), counts[s], s == first))]
        merged = dict(base.table)
        for st in styles.values():
            for ch, m in st.table.items():
                merged.setdefault(ch, m)
        return base if merged == base.table else ExperimentStyle(str(base), merged)
    best = max(counts.values())
    chosen = first if counts[first] == best else next(
        p for p in presets.values() if counts[p] == best
    )
    logger.warning(
        "%s: positions disagree about which channel carries which cell type (%s) — "
        "figures colour by %r; the channel-pooled statistics mix strains",
        Path(source_dir).name,
        "; ".join(
            f"{ch} = {label}: {display_position_list(config, poss)}"
            for ch, kinds in sorted(conflicts.items())
            for (_colour, label), poss in kinds.items()
        ),
        str(chosen[0]),
    )
    return by_sig[chosen]


#: The share files experiments as ``<instrument>/<pair>/<date>``, and a strain
#: PAIRING's folder is spelled ``<strainA>+<strainB>[_<medium>_<dose>]``. That
#: separator is the one thing that tells a pairing folder — one of many asking
#: the same question — from a folder that IS the question (``Replication-study``).
_PAIRING_SEPARATOR = "+"
_TROPH_ORDER = {_TROPH_PROTO: 0, _TROPH_AUXO: 1}


def _composition_label(roles: tuple[str, ...]) -> str:
    """``("auxotroph", "prototroph")`` → ``"Prototroph + Auxotroph"``.

    Prototroph first whichever channel carries it, so a swapped pairing
    (mCherry prototroph) lands in the same group as the usual one.
    """
    ordered = sorted(roles, key=lambda r: (_TROPH_ORDER.get(r, 9), r))
    return " + ".join(r.capitalize() for r in ordered)


def humanise_folder_name(name: str) -> str:
    """``Repeat-study`` → ``Repeat study``. Nothing cleverer."""
    return re.sub(r"[-_]+", " ", str(name)).strip()


def experiment_group(
    source_dir: Path | str,
    config: Mapping[str, Any] | None = None,
    strain_condition: str | None = None,
) -> str:
    """The NAMED group an experiment belongs to, for cross-experiment views.

    Twelve strain-pair folders and one question folder is what the corpus looks
    like, and a reader comparing across it needs a level ABOVE the pair: "every
    Prototroph + Auxotroph pairing", or the question folder's own name (user,
    2026-09-13). The ONE door, three sources in precedence order:

    1. ``general.experiment_group`` in the config — an explicit name wins, verbatim.
    2. A strain-PAIRING folder (``StrainA+StrainB_Glu_Dose0-20``: the ``A+B``
       folder convention, the same one ``strain_condition`` already leans on) is one of
       many asking the same question, so its group is the culture COMPOSITION
       the sample sheet declares — ``Prototroph + Auxotroph``, ``Auxotroph +
       Auxotroph``, ``Prototroph + Prototroph``. Co-culture positions decide
       when there are any: an experiment may mix monoculture and co-culture
       chambers, and a mono chamber must not rename the experiment. Among those, the most common composition; ties resolve
       alphabetically so the answer is deterministic.
    3. Any other folder name IS the question: ``Repeat-study`` →
       ``Repeat study``.

    ``""`` when nothing can say — a pairing folder with no sheet. Blank means
    UNKNOWN, and a consumer must not read it as a group of its own.

    Args:
        source_dir: The experiment's source directory. Its parent folder's name is the
            folder judged by default, and its sample sheet gives the culture
            composition.
        config: The experiment config, or ``None``; ``general.experiment_group``, when
            set, is returned verbatim.
        strain_condition: The folder name to judge in place of the source directory's
            parent; ``None`` uses the parent.
    """
    from collections import Counter

    declared = str(_section(config or {}, "general").get("experiment_group") or "").strip()
    if declared:
        return declared
    folder = str(
        strain_condition if strain_condition is not None else Path(source_dir).parent.name
    ).strip()
    if _PAIRING_SEPARATOR not in folder:
        return humanise_folder_name(folder)
    roles = culture_roles(Path(source_dir), dict(config) if config else None)
    if not roles:
        return ""
    co = [r for r in roles.values() if is_coculture(r)]
    counts = Counter(_composition_label(r) for r in (co or list(roles.values())))
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


# Provenance: 31 such log lines opened every `reanalyse` on the 2026-07-01 experiment.
def _read_experiment_type_from_metadata(
    source_dir: Path, config: Mapping[str, Any] | None = None
) -> str | None:
    """Back-compatible name for `experiment_colour_preset` (same contract).

    ``config`` is optional but should be passed: without it `load_factors` has no
    channel list, so a PACKED column ("StrainA-GFP + StrainB-mCherry") cannot be split
    per channel and no role binding is visible. Every caller then logged one
    `N packed values but 0 channel(s)` per position and a flat `role 'group_by'
    unbound — analyses will run pooled` — on an experiment whose `factors.json`
    records the axis bound with NO warnings. 31 such lines opened every
    `reanalyse` on one experiment, which is both noise that buries a real warning
    and, read literally, a false statement about what the run is about to do.
    """
    return experiment_colour_preset(Path(source_dir), dict(config) if config else None)


def resolve_expt_config(
    config: Mapping[str, Any], source_dir: Path | str, section: str
) -> str | None:
    """The experiment type for ``section``: stage key → global → metadata sheet.

    The single door for a four-line ``or`` chain that had been copied into eight
    runners. Three of those copies dropped the ``config`` argument on the final
    call, so on an experiment with no ``general.experiment_type`` they reported a
    BOUND grouping axis as unbound (see `_read_experiment_type_from_metadata`) and
    fell back to the generic channel colour table. The copies could not be kept in
    step by review — they are identical bar the section name, which is exactly the
    shape that drifts. Enforced by a rule in the maintainers' test suite.

    Args:
        config: The experiment config; ``<section>.expt_config`` is read first, then
            ``general.experiment_type``.
        source_dir: The experiment's source directory. Its sample sheet gives the type
            when the config names none, and is always read, so a contradiction is warned
            about.
        section: The stage's config section name (for example ``growth_movies``), also
            the warning's prefix.
    """
    declared = (
        _section(config, section).get("expt_config")
        or _section(config, "general").get("experiment_type")
    )
    from_sheet = _read_experiment_type_from_metadata(Path(source_dir), config)
    if declared and from_sheet and str(declared) != str(from_sheet):
        # The config wins (it is an explicit override) but a preset that disagrees
        # with the sheet about which channel carries the prototroph is exactly the
        # correct-looking wrong label that reading roles from the sheet exists to
        # prevent, so it is never silent.
        logger.warning(
            "%s: experiment type %r from the config contradicts the sample sheet (%r) "
            "— colours, labels and role-dependent outputs follow the config",
            section, declared, from_sheet,
        )
    resolved = declared or from_sheet
    from .scope import ExperimentStyle, figure_colour_overrides

    # Phase as the cells, and a reporter, are drawn as the movie draws them; a
    # co-culture has no override and keeps exactly what resolved.
    overrides = figure_colour_overrides(config)
    # A plate mixing orientations: each (channel, cell type) group's look, so
    # every figure drawing the groups names and colours them by cell type.
    # The bare channel keeps its own look here; only a figure that
    # splits it into groups says it is a position the sheet does not bind.
    try:
        record = cell_identity_record(Path(source_dir), dict(config))
    except (OSError, ValueError):
        record = None
    mixed = mixed_channels(record)
    groups = {
        group: look for group, look in cell_group_looks(record).items()
        if group not in mixed
    }
    if not overrides and not groups:
        return resolved
    return ExperimentStyle(
        str(resolved or ""), dict(getattr(resolved, "table", None) or {}),
        figure_colours=overrides, groups=groups,
    )


def axis_is_numeric(df: Any) -> bool:
    """Is the `level` column a usable continuous (dose) axis?

    A numeric DTYPE alone is not enough: on a categorical experiment the level
    lives in the label column and `level` is float64 and entirely NaN.

    Args:
        df: A pandas DataFrame carrying the internal ``level`` column; without it the
            answer is False.
    """
    import pandas as pd  # keep factors importable without pandas

    if "level" not in df.columns:
        return False
    col = df["level"]
    return bool(pd.api.types.is_numeric_dtype(col) and col.notna().any())


def coverage_message(
    coverage: LevelCoverage,
    axis: GroupAxis | None = None,
    *,
    extra: str = "",
) -> str:
    """The one wording for a PARTIAL level coverage (see `level_coverage`).

    Names the BOUND FACTOR and the sheet that actually supplies it. The message
    used to say "Missing Cm concentration … add them to cm_concentrations.csv",
    which was wrong twice over on a non-Cm axis: it called a missing medium a
    missing drug dose, and it pointed at a DERIVED file the resolver no longer
    reads as an authority — so following the instruction could not change the
    outcome. Only `Metadata.txt` / `samples.csv` are read.

    Args:
        coverage: A ``partial`` `level_coverage` verdict; its ``missing`` positions are
            named.
        axis: The bound grouping axis, whose name the message uses; ``None`` (or an
            unnamed axis) says "level".
        extra: Text appended to the end of the message; ``""`` adds nothing.
    """
    what = (axis.name if axis is not None and axis.name else "") or "level"
    names = ", ".join(_position_label(p) for p in coverage.missing)
    tail = f" {extra.strip()}" if extra else ""
    return (
        f"No {what} for position(s): {names}. "
        f"Add a value for them in {' or '.join(SAMPLE_SHEET_NAMES)} "
        "(one row per position) and re-run. Note that cm_concentrations.csv is "
        f"a file this pipeline WRITES; editing it changes nothing.{tail}"
    )


def _position_label(position: Any) -> str:
    """``3`` -> ``Pos03``; a value that is already a label is passed through.

    Callers reach `level_coverage` with either — a position NUMBER
    (`growth_depth_analysis`) or the position's own label
    (`growth_radius_analysis`, whose experiments carry unpadded directory names).
    A bare `int(p)` raised on the second, which is why those runners kept their
    own copy of this message rather than using the shared one.
    """
    if isinstance(position, bool):
        return str(position)
    try:
        return position_name(int(position))
    except (TypeError, ValueError):
        return str(position)


class PartialLevelCoverage(ValueError):
    """The sample sheet names a level for SOME analysed positions but not all.

    For a runner that decides coverage inside a loader and turns it into a named
    ``rc=1`` at the stage: raise this, catch it by type, return its message. A
    ``ValueError`` subclass, so a caller that already handles a loader's
    ``ValueError`` keeps doing so, while a stage can tell this data error from any
    other ``ValueError`` without matching on text. An exception, not a
    ``None`` return, where ``None`` already means "no level dimension at all":
    collapsing the two let a partly covered sheet be analysed as one pooled group
    at rc=0. The message is `coverage_message`'s, the one wording.

    Args:
        missing: The uncovered positions, as a ``partial`` `level_coverage` verdict
            names them.
        axis: The bound grouping axis, whose name the message uses; ``None`` says
            "level".
        extra: Text appended to the message; ``""`` adds nothing.
    """

    def __init__(
        self,
        missing: Iterable[Any],
        axis: GroupAxis | None = None,
        *,
        extra: str = "",
    ) -> None:
        self.missing: tuple[str, ...] = tuple(str(p) for p in missing)
        #: The uncovered positions as ``PosNN`` labels, for a stage's details.
        self.labels: list[str] = [_position_label(p) for p in self.missing]
        super().__init__(coverage_message(
            LevelCoverage("partial", self.missing), axis, extra=extra,
        ))


# ---------------------------------------------------------------------------
# Per-position channel presence (tracking + lineage scope)
# ---------------------------------------------------------------------------


# Provenance: on the 2026-07-01 experiment, Pos01-15 are Prototroph + Auxotroph and Pos16-20
# Prototroph alone, with no mCherry TIFFs.
def position_has_channel(tiff_root: Path, pos: str, channel: str) -> bool:
    """Was this channel ACQUIRED at this position?

    A co-culture experiment can contain monoculture positions: on one
    experiment, Pos01-15 are ``Prototroph + Auxotroph`` while Pos16-20 are ``Prototroph``
    alone and carry no mCherry TIFFs at all. Tracking built a full
    positions × channels cross product, so those five demanded mCherry masks
    that could never exist and the stage returned rc=1 — aborting the chain on
    an experiment where nothing was actually wrong.

    The source TIFFs are the ground truth, and they separate the two cases the
    guard must keep apart:

    * no TIFFs  → the channel was never acquired here → **not applicable**, skip.
    * TIFFs but no masks → segmentation did not run or failed → **a real
      failure**, and it must stay rc=1.

    Absent a Tiff tree entirely (an imported/relocated experiment) every channel
    is assumed present, so behaviour is unchanged rather than silently skipped.

    Args:
        tiff_root: The experiment's Tiff tree root (``Tiff/``).
        pos: The position directory name (``Pos03``).
        channel: The channel directory name.
    """
    pos_dir = tiff_root / pos  # chamber-source-exempt: given the acquired position
    if not pos_dir.is_dir():
        return True
    ch_dir = pos_dir / channel
    if not ch_dir.is_dir():
        return False
    return any(p.is_file() for p in ch_dir.iterdir())


def sheet_channel_declaration(
    config: Mapping[str, Any],
) -> dict[int, tuple[str, ...]]:
    """The sheet's per-position channel declaration, or empty when it cannot say.

    Empty is the important half: absence of a declaration is not a declaration of
    absence, so an experiment with no metadata behaves exactly as it did.

    Args:
        config: The experiment config; its source directory locates the sample sheet and
            ``channels.selected`` names the channels looked for. No source directory, or
            a sheet that cannot be read, gives ``{}``.
    """
    from friendchip.config.adapters import source_directory

    src = source_directory(config)
    if not src:
        return {}
    try:
        return declared_channels(Path(src), dict(config))
    except Exception as exc:  # noqa: BLE001 - besteffort: metadata must never fail a run
        logger.debug("Could not read the strain declaration: %s", exc)
        return {}


def declared_multi_strain(source_dir: Path, config: Mapping[str, Any]) -> set[int]:
    """Position numbers whose metadata declares MORE THAN ONE strain.

    Keying "not acquired" on the TIFFs alone means a silently-dropped acquisition
    skips quietly instead of failing loudly. The metadata is the independent
    statement of intent: a position whose ``Culture``/``Species`` is a packed
    value ("Prototroph + Auxotroph") was meant to have two fluorescence channels,
    so a missing one there is a real failure, not a monoculture.

    Args:
        source_dir: The experiment's source directory holding the sample sheet.
        config: The experiment config, passed to `load_factors`; a sheet that cannot be
            read gives the empty set.
    """
    declared: set[int] = set()
    try:
        table = load_factors(source_dir, dict(config))
    except Exception as exc:  # noqa: BLE001 - besteffort
        logger.debug("Could not read factors for the acquisition check: %s", exc)
        return declared
    for factor in table.factors.values():
        if _is_shared_environment(factor.name):
            continue
        for pos, value in factor.values.items():
            if isinstance(value, str) and PACK_SEP in value:
                declared.add(int(pos))
    return declared


def no_strain_declared(
    declared: dict[int, tuple[str, ...]] | None, pos_num: int | None, channel: str
) -> bool:
    """Does the sheet say this position holds NO strain in this channel?

    The same question segmentation asks before it refuses to segment a channel, and
    it has to be asked here too: the fluorescence images ARE acquired at a monoculture
    position, so "the channel was never acquired" cannot see this case, and once
    segmentation stopped writing masks there tracking read the pair as "images but no
    masks" — its definition of a real failure.

    Args:
        declared: ``{position: channels holding a strain}`` (`declared_channels`,
            `sheet_channel_declaration`); ``None`` or empty declares nothing, so the
            answer is False.
        pos_num: The position number; ``None``, or a position the sheet does not list,
            gives False.
        channel: The channel name; Phase is never declared strain-free.
    """
    if not declared or pos_num is None or pos_num not in declared:
        return False
    if channel.strip().lower() == "phase":
        return False
    return channel not in declared[pos_num]


def applicable_channel_jobs(
    tiff_root: Path,
    positions: list[str],
    channels: list[str],
    multi_strain: set[int] | None = None,
    declared: dict[int, tuple[str, ...]] | None = None,
    config: Mapping[str, Any] | None = None,
) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """Split positions × channels into jobs, not-acquired skips, and real losses.

    Returns ``(jobs, not_acquired, missing_but_declared)``. The third list is the
    honest half of the guard: a position the metadata declares multi-strain but
    whose images are absent is a **dropped acquisition**, and must fail rather
    than be waved through as a monoculture.

    ``declared`` is the other half, and it is checked FIRST: a channel the sheet says
    holds no strain here is not applicable however many images it has.

    Args:
        tiff_root: The experiment's Tiff tree root, read by `position_has_channel`.
        positions: The position directory names to consider (``Pos03``).
        channels: The channel names to consider at each position.
        multi_strain: Position numbers the sheet declares two-strain
            (`declared_multi_strain`), where a channel with no images is a loss;
            ``None`` counts every such channel as not acquired.
        declared: The sheet's per-position channel declaration
            (`sheet_channel_declaration`); ``None`` skips that check.
        config: The experiment config, so a chamber's TIFFs are looked for under
            its source image (`source_position`); `None` reads each
            position's own.
    """
    jobs: list[tuple[str, str]] = []
    not_acquired: list[str] = []
    missing_but_declared: list[str] = []
    for pos in positions:
        pos_num = _parse_position_index(pos)
        for ch in channels:
            if no_strain_declared(declared, pos_num, ch):
                not_acquired.append(f"{pos}/{ch}")
            elif position_has_channel(tiff_root, source_position(config, pos), ch):
                jobs.append((pos, ch))
            elif multi_strain and pos_num in multi_strain:
                missing_but_declared.append(f"{pos}/{ch}")
            else:
                not_acquired.append(f"{pos}/{ch}")
    return jobs, not_acquired, missing_but_declared


def split_skipped_channels(
    config: Mapping[str, Any], skipped: list[str]
) -> tuple[list[str], list[str]]:
    """``(declared_absent, not_acquired)`` for the skips ``resolve_channel_scope`` returns.

    ``applicable_channel_jobs`` lumps both into one list (a caller unpacks three
    values and the verifier must not drift, [INV-11]). A log that says "not
    acquired" for a channel the sheet declares absent, while its Tiff exists, is
    wrong, so the two are told apart here by the same rule, with
    the declaration checked first as there. ``skipped`` entries are
    ``"PosNN/<channel>"``.

    Args:
        config: The experiment config, whose sample sheet's channel declaration is read
            (`sheet_channel_declaration`).
        skipped: The skipped ``"PosNN/<channel>"`` entries (the ``not_acquired`` list of
            `resolve_channel_scope`).
    """
    declared = sheet_channel_declaration(config)
    declared_absent: list[str] = []
    not_acquired: list[str] = []
    for entry in skipped:
        pos, _, channel = entry.rpartition("/")
        if no_strain_declared(declared, _parse_position_index(pos), channel):
            declared_absent.append(entry)
        else:
            not_acquired.append(entry)
    return declared_absent, not_acquired


def resolve_channel_scope(
    config: Mapping[str, Any], positions: list[str], channels: list[str]
) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """The ONE door for which channels apply at which position ([INV-11]).

    Moved from ``tracking`` so ``lineage`` asks the same question: its
    verifier counted a channel tracking had correctly skipped (a monoculture
    position's never-acquired mCherry) as a lost job, and reported ``partial``.

    Returns the same ``(jobs, not_acquired, missing_but_declared)`` triple to all
    three, because the third element is the one a verifier must not re-derive
    without: ``run`` fails on a declared-but-absent acquisition, and for a while
    verification and the preview called ``applicable_channel_jobs`` WITHOUT
    ``multi_strain`` and threw the loss away. A position the sheet declares
    two-strain but whose mCherry TIFFs are gone then failed the run and verified
    ``complete=True`` over the surviving GFP — and selecting only the lost channel
    verified an empty scope as complete. A loss is reported, never certified.

    Args:
        config: The experiment config; its source directory locates the Tiff tree and
            the sample sheet. With no source directory every position and channel is a
            job; with no Tiff tree every channel counts as acquired, except one the
            sheet declares absent at that position.
        positions: The position directory names (``Pos03``) the stage runs.
        channels: The channel names the stage runs.
    """
    from friendchip.config.adapters import source_directory

    src_raw = source_directory(config)
    if not src_raw:
        return [(p, c) for p in positions for c in channels], [], []
    source_dir = Path(src_raw).expanduser()
    tiff_root = _tiff_root(config, source_dir)
    if tiff_root is None:
        return [(p, c) for p in positions for c in channels], [], []
    return applicable_channel_jobs(
        tiff_root,
        positions,
        channels,
        declared_multi_strain(source_dir, config),
        declared=sheet_channel_declaration(config),
        config=config,
    )
