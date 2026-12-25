from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from friendchip.io.names import parse_position_index

logger = logging.getLogger("friendchip.image")

CHANNEL_KEYWORDS: dict[str, list[str]] = {
    "Phase": [
        "phase",
        "trans",
        "ph",
        "gray",
        "bf",
        "tl-ph",
        "tl_ph",
        "emp_bf",
        "dia",
        "dic",
        "channel:0:0",
    ],
    "GFP": [  # acquisition-level: microscope filter words
        "gfp",
        "green",
        "488",
        "fitc",
        "fluo--fitc",
        "channel:0:1",
    ],
    "mCherry": [  # acquisition-level: microscope filter words
        "mcherry",
        "tritc",
        "red",
        "561",
        "txr",
        "texas",
        "channel:0:2",
    ],
}


# Which OUTPUT channel name is phase (brightfield / transmitted light). A name is
# split into lower-case alphanumeric tokens; it is phase when any token is one of
# the short words exactly, or starts with one of the long stems (so the camel-case
# `PhaseContrast`, `BrightfieldTL`, `TransmittedLight` still count). The short
# words are exact because as prefixes they would catch ordinary words.
_PHASE_EXACT_TOKENS = frozenset({"bf", "ph", "dic", "dia", "tlph", "embf", "trans"})
_PHASE_TOKEN_STEMS = ("phase", "brightfield", "transmit", "gray", "grey")


def is_phase_channel(name: str) -> bool:
    """THE answer to "is this channel phase?".

    One rule for stabilisation (which directory ECC reads), segmentation (the
    Omnipose model and the GFP-derivation reference), bio2tiff (phase contrast
    adjustment), movies (phase normalisation) and the webapp (the Crop/Stab
    sample). Five rules used to answer it and agreed only on the canonical
    ``Phase``/``GFP``/``mCherry``; the share holds only those (and
    ``mCherry_omnipose``), so this changes nothing there.

    It reads OUTPUT names — the labels ``normalize_channel_names`` produced, or a
    directory/file name — not raw acquisition metadata, which is
    ``CHANNEL_KEYWORDS``' job.

    Args:
        name: A stored channel label, directory or file name (``Phase``,
            ``Phase_raw``, ``Pos01/Phase``); matched token by token, ignoring case
            and separators.
    """
    tokens = [t for t in re.split(r"[^0-9a-z]+", str(name).lower()) if t]
    return any(
        t in _PHASE_EXACT_TOKENS or t.startswith(_PHASE_TOKEN_STEMS) for t in tokens
    )


def get_scene_channel_names(img: Any) -> list[str]:
    """Return channel names for the current scene of a BioImage-like object.

    Args:
        img: An open reader with a ``channel_names`` attribute or method (a list, or a
            mapping by scene). A form that cannot be read gives ``[]``.
    """

    def as_str_list(values: Iterable[object]) -> list[str]:
        result: list[str] = []
        for value in values:
            if isinstance(value, bytes):
                text = value.decode("utf-8", errors="ignore")
            else:
                text = str(value)
            text = text.strip()
            if text:
                result.append(text)
        return result

    try:
        names_attr = getattr(img, "channel_names", None)
        if callable(names_attr):
            names_attr = names_attr()

        if isinstance(names_attr, (list, tuple)):
            return as_str_list(names_attr)

        if isinstance(names_attr, Mapping):
            candidates: list[object] = []
            for attr in ("scene", "current_scene", "_scene", "_scene_index"):
                if hasattr(img, attr):
                    candidates.append(getattr(img, attr))
                    break
            if hasattr(img, "scene_name"):
                candidates.append(getattr(img, "scene_name"))

            for key in list(candidates):
                if isinstance(key, int):
                    candidates.append(str(key))

            for key in candidates:
                if key in names_attr:
                    value = names_attr[key]
                    if isinstance(value, (list, tuple)):
                        return as_str_list(value)
                    if isinstance(value, Mapping):
                        return as_str_list(value.values())

            flattened: list[str] = []
            for value in names_attr.values():
                if isinstance(value, (list, tuple)):
                    flattened.extend(as_str_list(value))
                elif isinstance(value, Mapping):
                    flattened.extend(as_str_list(value.values()))
            if flattened:
                return flattened

        if isinstance(names_attr, (str, bytes)):
            return as_str_list([names_attr])
    except Exception as exc:  # noqa: BLE001 - besteffort
        # Reader metadata shapes vary widely; a parse miss is non-fatal (caller
        # falls back to other channel-name sources), but log it for diagnosis.
        logger.debug("Could not read scene channel names: %s", exc)

    return []


def _sanitize_channel_token(raw_name: str, fallback: str) -> str:
    token = re.sub(r"[^0-9a-zA-Z]+", "_", str(raw_name).strip()).strip("_")
    if not token:
        return fallback
    if token[0].isdigit():
        token = f"ch_{token}"
    return token.lower()


def normalize_channel_names(
    raw_names: Iterable[str],
    keywords: Mapping[str, list[str]] | None = None,
) -> list[str]:
    """Produce stable output channel labels from acquisition metadata.

    Args:
        raw_names: The raw channel names from the acquisition file, in order.
        keywords: ``{canonical label: [keyword, …]}``; the best-scoring label wins. A
            tie, no match or a label already used keeps the sanitised raw name. ``None``
            uses ``CHANNEL_KEYWORDS``.
    """

    def keyword_score(
        keyword: str,
        lower_text: str,
        compact_text: str,
        token_set: set[str],
    ) -> int:
        kw_lower = keyword.lower()
        if not kw_lower:
            return 0
        if kw_lower.startswith("channel:") and kw_lower in lower_text:
            return 100

        kw_tokens = [t for t in re.split(r"[^0-9a-z]+", kw_lower) if t]
        cleaned_kw = "".join(kw_tokens)
        score = 0
        if kw_tokens and all(token in token_set for token in kw_tokens):
            score = max(score, len(cleaned_kw) + len(kw_tokens))
        if cleaned_kw and cleaned_kw in compact_text:
            score = max(score, len(cleaned_kw))
        if kw_lower in lower_text:
            score = max(score, len(kw_lower))
        return score

    def register_label(label: str, counts: dict[str, int]) -> str:
        if label not in counts:
            counts[label] = 1
            return label

        next_index = counts[label] + 1
        candidate = f"{label}_{next_index}"
        while candidate in counts:
            next_index += 1
            candidate = f"{label}_{next_index}"
        counts[label] = next_index
        counts[candidate] = 1
        return candidate

    mapping = keywords or CHANNEL_KEYWORDS
    raw_list = [str(ch) for ch in raw_names]
    if not raw_list:
        return []

    label_counts: dict[str, int] = {}
    normalized: list[str] = []
    for idx, raw in enumerate(raw_list, start=1):
        lower = raw.lower()
        tokens = [t for t in re.split(r"[^0-9a-z]+", lower) if t]
        token_set = set(tokens)
        compact = "".join(tokens)

        best_label: str | None = None
        best_score = 0
        ambiguous = False
        for canonical, kw_list in mapping.items():
            score = max(
                (
                    keyword_score(keyword, lower, compact, token_set)
                    for keyword in kw_list
                ),
                default=0,
            )
            if score <= 0:
                continue
            if score > best_score:
                best_score = score
                best_label = canonical
                ambiguous = False
            elif score == best_score:
                ambiguous = True

        if best_score == 0 or best_label is None or ambiguous:
            base = _sanitize_channel_token(raw, f"channel{idx}")
            label = register_label(base, label_counts)
        elif best_label not in label_counts:
            label = register_label(best_label, label_counts)
        else:
            fallback = _sanitize_channel_token(raw, f"channel{idx}")
            label = register_label(fallback, label_counts)
        normalized.append(label)

    return normalized


# ---------------------------------------------------------------------------
# Naming acquired channels by the user's word, never the microscope's
# ---------------------------------------------------------------------------
#
# The user declares a channel's fluorophore (user, 2026-10-24);
# `normalize_channel_names` gives only an old export's names. These tables never name a
# channel: they give a word's coarse family (yellow is green, orange is red), to match a
# raw channel to the sheet's one fluorophore of that family.

#: Fluorophore words → family. Read in sample-sheet strain names AND raw names.
FLUOROPHORE_FAMILIES: dict[str, str] = {
    **dict.fromkeys(
        (
            "bfp",
            "ebfp",
            "ebfp2",
            "tagbfp",
            "mtagbfp",
            "mtagbfp2",
            "azurite",
            "sirius",
            "mkalama1",
        ),
        "blue",
    ),
    **dict.fromkeys(
        (
            "cfp",
            "ecfp",
            "cerulean",
            "mcerulean",
            "mcerulean3",
            "mturquoise",
            "mturquoise2",
            "mtfp1",
            "amcyan",
            "scfp3a",
        ),
        "cyan",
    ),
    **dict.fromkeys(
        (
            "gfp",
            "egfp",
            "sfgfp",
            "msfgfp",
            "emerald",
            "mneongreen",
            "mclover",
            "mclover3",
            "mwasabi",
            "azamigreen",
            "superfolder",
            "yfp",
            "eyfp",
            "venus",
            "mvenus",
            "citrine",
            "mcitrine",
            "ypet",
            "topaz",
            "syfp2",
            "mgfp",
        ),
        "green",
    ),
    **dict.fromkeys(
        (
            "mcherry",
            "rfp",
            "mrfp",
            "mrfp1",
            "dsred",
            "dsred2",
            "tdtomato",
            "mtomato",
            "tomato",
            "mscarlet",
            "mscarleti",
            "mscarlet3",
            "mkate",
            "mkate2",
            "tagrfp",
            "tagrfpt",
            "mruby",
            "mruby2",
            "mruby3",
            "mapple",
            "mstrawberry",
            "morange",
            "morange2",
            "mko",
            "mko2",
            "turborfp",
            "mcherry2",
        ),
        "red",
    ),
    **dict.fromkeys(
        (
            "mplum",
            "mneptune",
            "mneptune2",
            "e2crimson",
            "mcardinal",
            "irfp",
            "irfp670",
            "irfp713",
            "mmaroon1",
        ),
        "far-red",
    ),
}

#: Microscope words (filters, dyes the filter sets are named after, laser
#: lines, colour words) → family. Read in RAW channel names only: a filter word
#: is evidence of a channel's colour, never of the protein it holds.
MICROSCOPE_FAMILY_WORDS: dict[str, str] = {
    **dict.fromkeys(("dapi", "hoechst", "405", "blue"), "blue"),
    **dict.fromkeys(("445", "458", "cyan"), "cyan"),
    **dict.fromkeys(("fitc", "488", "alexa488", "green", "yellow", "514"), "green"),
    **dict.fromkeys(
        ("tritc", "txr", "texas", "texasred", "561", "594", "cy3", "red", "orange"),
        "red",
    ),
    **dict.fromkeys(("cy5", "640", "647", "farred"), "far-red"),
}


def _words(text: str) -> list[tuple[str, str]]:
    """``(lower, as written)`` for every alphanumeric run of ``text`` and every
    pair of adjacent runs joined (``Texas Red`` → ``texasred``, ``TagRFP-T``)."""
    parts = [p for p in re.split(r"[^0-9A-Za-z]+", str(text)) if p]
    out = [(p.lower(), p) for p in parts]
    out += [((a + b).lower(), a + b) for a, b in zip(parts, parts[1:], strict=False)]
    return out


def fluorophore_words(text: str) -> list[tuple[str, str]]:
    """``(family, word as written)`` for each known fluorophore in ``text`` — a
    sample-sheet strain name
    (``E. coli StrainB-mTomato`` → ``[("red", "mTomato")]``).

    A name written with a separator (``TagRFP-T``, ``mScarlet I``) is ONE
    fluorophore: where two adjacent words joined are a known name, the joined
    word is returned and its parts are not, so a strain is never two candidates
    of one family.

    Args:
        text: Free text to scan word by word, case-insensitively; each
            ``(family, word)`` pair is returned once, in order of appearance.
    """
    # the parts of a joined name were returned too (TagRFP beside
    # TagRFPT), so name_channels saw two red candidates and named neither.
    parts = [p for p in re.split(r"[^0-9A-Za-z]+", str(text)) if p]
    seen: list[tuple[str, str]] = []

    def add(family: str | None, written: str) -> None:
        if family and (family, written) not in seen:
            seen.append((family, written))

    i = 0
    while i < len(parts):
        if i + 1 < len(parts):
            joined = parts[i] + parts[i + 1]
            family = FLUOROPHORE_FAMILIES.get(joined.lower())
            if family:
                add(family, joined)
                i += 2
                continue
        add(FLUOROPHORE_FAMILIES.get(parts[i].lower()), parts[i])
        i += 1
    return seen


def raw_channel_family(raw_name: str) -> str | None:
    """The ONE family a raw channel name's words point to, else None (no word
    known, or words of two families — never resolved by a guess).

    Args:
        raw_name: A raw acquisition channel name; both microscope filter words
            (``FITC``) and fluorophore words (``mCherry``) are recognised.
    """
    families = {
        fam
        for low, _w in _words(raw_name)
        if (fam := MICROSCOPE_FAMILY_WORDS.get(low) or FLUOROPHORE_FAMILIES.get(low))
    }
    return next(iter(families)) if len(families) == 1 else None


@dataclass(frozen=True)
class ChannelNaming:
    """What `name_channels` decided, per raw channel, in the file's order.

    ``labels[i]`` is the stored name of raw channel ``i`` or None when it is
    unresolved; ``notes`` say how each was named (printed at stage start);
    ``unresolved`` names each raw channel nobody named, with the reason.
    ``sources`` and ``reasons`` say the same per raw channel, aligned with
    ``raw_names``, for a table that shows a row per channel: which rule named it
    (``declared``/``phase``/``sheet``/``folder``, None = nobody) and, for one
    nobody named, why not.
    """

    raw_names: tuple[str, ...]
    labels: tuple[str | None, ...]
    notes: tuple[str, ...]
    unresolved: tuple[str, ...]
    sources: tuple[str | None, ...] = ()
    reasons: tuple[str, ...] = ()

    def mapping(self) -> dict[str, str]:
        return {
            r: lab for r, lab in zip(self.raw_names, self.labels, strict=True) if lab
        }


def name_channels(
    raw_names: Sequence[str],
    *,
    declared: Mapping[str, str] | None = None,
    sheet_fluorophores: Iterable[tuple[str, str]] = (),
    existing_folders: Iterable[str] = (),
) -> ChannelNaming:
    """THE naming of acquired channels. Per raw name, in order:

    1. The user's declaration, ``acquisition.channel_names`` (overrides all).
    2. Phase (brightfield is not a fluorophore; the legacy keyword rule).
    3. The raw name's spectral family matched to EXACTLY ONE fluorophore of that
       family on the sample sheet → the sheet's word (``TRITC → mTomato``).
    4. Back-compat: the legacy keyword name, only when the experiment already
       holds an exported folder of that name (``existing_folders``) — an
       experiment exported before this rule keeps its folders, and is told to
       declare the name.
    5. Otherwise unresolved: the caller refuses the channel and says how to
       declare it. No filter word ever becomes a fluorophore name.

    Args:
        raw_names: The raw channel names from the acquisition file, in order.
        declared: ``acquisition.channel_names`` as ``{raw: name}``
            (:func:`declared_channel_names`); blank names are ignored, ``None``
            declares nothing.
        sheet_fluorophores: ``(family, word)`` pairs from the sample sheet's
            strain names (:func:`fluorophore_words`), for rule 3.
        existing_folders: The channel folders an earlier export already wrote,
            for the back-compat rule 4.
    """
    raw = [str(r) for r in raw_names]
    legacy = normalize_channel_names(raw) if raw else []
    declared = {
        str(k).strip(): str(v).strip()
        for k, v in (declared or {}).items()
        if str(v).strip()
    }
    by_family: dict[str, list[str]] = {}
    for family, word in sheet_fluorophores:
        if word not in by_family.setdefault(family, []):
            by_family[family].append(word)
    folders = set(existing_folders)
    labels: list[str | None] = []
    notes: list[str] = []
    unresolved: list[str] = []
    sources: list[str | None] = []
    reasons: list[str] = []
    used: set[str] = set()
    for i, name in enumerate(raw):
        label: str | None = None
        source: str | None = None
        reason = ""
        if name.strip() in declared:
            label = declared[name.strip()]
            source = "declared"
            notes.append(f"{name} → {label} (declared in acquisition.channel_names)")
        elif legacy[i] == "Phase":
            label = "Phase"
            source = "phase"
            notes.append(f"{name} → Phase (brightfield)")
        else:
            family = raw_channel_family(name)
            candidates = by_family.get(family or "", [])
            if family and len(candidates) == 1:
                label = candidates[0]
                source = "sheet"
                notes.append(f"{name} → {label} ({family}, from the sample sheet)")
            elif legacy[i] in folders:
                label = legacy[i]
                source = "folder"
                notes.append(
                    f"{name} → {label} (the folder an earlier export wrote; declare it "
                    "in acquisition.channel_names — `friendchip migrate` does)"
                )
            elif not family:
                reason = "no known filter or fluorophore word"
            elif not candidates:
                reason = f"{family}, but the sample sheet names no {family} fluorophore"
            else:
                reason = (
                    f"{family}, and the sample sheet names "
                    f"{len(candidates)} ({', '.join(candidates)})"
                )
        if label is not None and label in used:
            reason = f"{label} is already another channel's name"
            notes.pop()
            label = None
            source = None
        if reason:
            unresolved.append(f"{name}: {reason}")
        if label is not None:
            used.add(label)
        labels.append(label)
        sources.append(source)
        reasons.append(reason)
    return ChannelNaming(
        tuple(raw),
        tuple(labels),
        tuple(notes),
        tuple(unresolved),
        tuple(sources),
        tuple(reasons),
    )


@dataclass(frozen=True)
class NamingInputs:
    """Everything `name_channels` needs besides the raw names — built once per run
    from the config and the experiment (`factors.channel_naming_inputs`), plain
    tuples so a worker process can receive it."""

    declared: tuple[tuple[str, str], ...] = ()
    sheet_fluorophores: tuple[tuple[str, str], ...] = ()
    existing_folders: tuple[str, ...] = ()

    def name(self, raw_names: Sequence[str]) -> ChannelNaming:
        return name_channels(
            raw_names,
            declared=dict(self.declared),
            sheet_fluorophores=self.sheet_fluorophores,
            existing_folders=self.existing_folders,
        )


def declared_channel_names(config: Mapping[str, Any]) -> dict[str, str]:
    """``acquisition.channel_names`` as ``{raw: name}``. Stored as a LIST of
    ``{"raw", "name"}`` because the settings patch deep-merges maps, so a map
    could never lose an entry from the UI (the `excluded_positions` reason).

    Args:
        config: The experiment config; ``acquisition.channel_names`` is read, and a
            row with a blank raw name or name is skipped.
    """
    acq = config.get("acquisition") if isinstance(config, Mapping) else None
    rows = acq.get("channel_names") if isinstance(acq, Mapping) else None
    out: dict[str, str] = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, Mapping):
            raw, name = (
                str(row.get("raw") or "").strip(),
                str(row.get("name") or "").strip(),
            )
            if raw and name:
                out[raw] = name
    return out


def select_declared_channels(config: dict[str, Any]) -> list[str]:
    """Select, in place, each channel the scan could not name and the user has
    since declared. Returns ``"<raw> → <name>"`` per channel added.

    A scan (``friendchip configure``, the webapp's Scan) selects only the channels
    it can name, and records the raw channels it could not in
    ``bio2tiff.unnamed_raw_channels``: those were never OFFERED for selection, so
    leaving one out of ``channels.selected`` is not a choice anyone made. Once
    ``acquisition.channel_names`` declares one, its name is selected and the raw
    channel leaves the record — so a later deselection of it (in the webapp, or by
    hand) is the user's and sticks. A channel the scan named and the user
    deselected is never in the record and is never touched. Without the record
    (a config scanned before it existed) nothing is selected here; bio2tiff then
    says which named channel is not exported.

    Args:
        config: The experiment config, MUTATED: ``channels.selected``,
            ``bio2tiff.unnamed_raw_channels`` and ``bio2tiff.detected_channels``
            are updated in place; ``acquisition.channel_names`` is read. The
            caller saves it.
    """
    b2t = config.get("bio2tiff")
    if not isinstance(b2t, dict):
        return []
    unnamed = b2t.get("unnamed_raw_channels")
    if not isinstance(unnamed, list) or not unnamed:
        return []
    declared = declared_channel_names(config)
    still = [r for r in unnamed if str(r).strip() not in declared]
    if len(still) == len(unnamed):
        return []
    chans = config.get("channels")
    if not isinstance(chans, dict):
        chans = config["channels"] = {}
    selected = [str(s) for s in chans.get("selected") or []]
    added: list[str] = []
    for raw in unnamed:
        name = declared.get(str(raw).strip())
        if name and name.casefold() not in {s.casefold() for s in selected}:
            selected.append(name)
            added.append(f"{str(raw).strip()} → {name}")
    chans["selected"] = selected
    b2t["unnamed_raw_channels"] = still
    detected = b2t.get("detected_channels")
    if isinstance(detected, list):
        for item in added:
            name = item.split(" → ", 1)[1]
            if name not in detected:
                detected.append(name)
    if added:
        logger.warning(
            "channels.selected: added %s — declared in acquisition.channel_names after "
            "the scan, which could not name and so never offered them. "
            "`friendchip migrate` or opening the webapp saves this to the config.",
            ", ".join(added),
        )
    return added


def newly_named_channels(
    config: Mapping[str, Any], named: ChannelNaming
) -> list[tuple[str, str]]:
    """``(raw, name)`` for each raw channel the scan could not name
    (``bio2tiff.unnamed_raw_channels``) that ``named`` — a run's naming, with the
    sample sheet as it is NOW — does name, and whose name is not selected yet.

    `select_declared_channels` covers a channel declared in
    ``acquisition.channel_names``; this covers one a later SAMPLE-SHEET edit made
    nameable (the sheet now names the one fluorophore of its family), which
    bio2tiff would otherwise report as "NOT exported". Same contract:
    only a channel never offered for selection; a deselection the user made
    sticks. Without the record (an experiment scanned before the scan recorded
    its unnamed channels) nothing is returned.

    Args:
        config: The experiment config; ``bio2tiff.unnamed_raw_channels`` and
            ``channels.selected`` are read, nothing is changed.
        named: This run's :func:`name_channels` result.
    """
    b2t = config.get("bio2tiff") if isinstance(config, Mapping) else None
    unnamed = b2t.get("unnamed_raw_channels") if isinstance(b2t, Mapping) else None
    if not isinstance(unnamed, list) or not unnamed:
        return []
    pending = {str(r).strip() for r in unnamed}
    chans = config.get("channels")
    selected = (
        [str(s) for s in (chans.get("selected") or [])]
        if isinstance(chans, Mapping)
        else []
    )
    taken = {str(s).casefold() for s in selected}
    out: list[tuple[str, str]] = []
    for raw, lab in zip(named.raw_names, named.labels, strict=True):
        if lab and str(raw).strip() in pending and lab.casefold() not in taken:
            out.append((str(raw).strip(), lab))
            taken.add(lab.casefold())
    return out


#: The stored channel of a co-culture strain with no fluorescence
#: (``acquisition.nonfluorescent_strain``): its masks are the Phase cells the labelled
#: strain's marker does not call. The ONE spelling: it names folders and
#: fills the tables' ``channel`` column. It has no images of its own (`image_folder`).
NONFLUOR_CHANNEL = "NonFluor"


def is_nonfluor_channel(name: str) -> bool:
    """Is *name* the non-fluorescent strain's stored channel, whatever its case?

    Args:
        name: A stored channel name.
    """
    return str(name).strip().casefold() == NONFLUOR_CHANNEL.casefold()


def strain_channel(strain: str, channels: Iterable[str]) -> list[str]:
    """The channels a sheet's strain name spells, among *channels*.

    A name that spells none is the non-fluorescent strain's when *channels* holds
    `NONFLUOR_CHANNEL`: the one rule every reader of the sheet asks.

    Args:
        strain: One strain of the sheet's species cell.
        channels: The experiment's channel names.
    """
    text = str(strain).lower()
    names = [str(c) for c in channels]
    spelt = [c for c in names if c.lower() in text]
    return spelt or [c for c in names if is_nonfluor_channel(c)]


def image_folder(pos_dir: Path, channel: str) -> Path:
    """The folder of *pos_dir* that holds *channel*'s images: its own, or Phase's for
    the non-fluorescent strain, which is imaged in Phase alone.

    Args:
        pos_dir: One position's export directory.
        channel: The stored channel name.
    """
    if is_nonfluor_channel(channel) and pos_dir.is_dir():
        for child in sorted(pos_dir.iterdir()):
            if child.is_dir() and is_phase_channel(child.name):
                return child
    return pos_dir / channel


#: The Phase-geometry identity derivation's two roles, by spectral family:
#: the TARGET is derived from Phase (it was "the GFP channel"), the
#: SOURCE is Omnipose-segmented and decides which Phase cells are its strain (it
#: was "the mCherry channel"). Keyed on the family, never on the word the user
#: chose for the channel.
DERIVATION_TARGET_FAMILY = "green"
DERIVATION_SOURCE_FAMILY = "red"


def without_channel_number(text: str) -> str:
    """``text`` with each word's closing number dropped (``GFP2`` → ``GFP``,
    ``mCh1_raw`` → ``mCh_raw``): a numbered channel is its fluorophore's.

    The ONE spelling of that rule, read by `_name_family` and
    `_helpers.scope._is_fluor_channel`. Both try the name as written first, so a
    dye whose number is its name (``Cy5``) is still found.

    Args:
        text: A channel name; a digit run is dropped where it directly follows
            a letter and is followed by neither a letter nor a digit.
    """
    return re.sub(r"(?<=[A-Za-z])\d+(?![0-9A-Za-z])", "", str(text))


def _name_family(text: str) -> str | None:
    """The family ``text``'s words spell; a numbered name (``GFP2``) is its
    fluorophore's (`without_channel_number`)."""
    family = raw_channel_family(text)
    if family is None:
        family = raw_channel_family(without_channel_number(text))
    return family


def stored_channel_family(name: str, config: Mapping[str, Any]) -> str | None:
    """The spectral family of a STORED channel name (a folder under ``Tiff/PosNN/``).

    The family its own name spells (``GFP`` → green, ``mTomato`` → red, ``Green`` →
    green), else the family of the raw acquisition name the user declared it
    from in ``acquisition.channel_names`` (``Strain1`` ← ``FITC`` → green). None
    for Phase, and for a name neither of them places — never a guess.

    Args:
        name: The stored channel name (a ``Tiff/PosNN/`` folder).
        config: The experiment config; ``acquisition.channel_names`` is read.
    """
    if is_phase_channel(name):
        return None
    own = _name_family(name)
    if own is not None:
        return own
    key = str(name).strip().casefold()
    families = {
        fam
        for raw, stored in declared_channel_names(config).items()
        if stored.casefold() == key and (fam := _name_family(raw)) is not None
    }
    return next(iter(families)) if len(families) == 1 else None


@dataclass(frozen=True)
class DerivationChannels:
    """Which channel plays each role of the Phase derivation.

    ``target`` is the one green-family channel, ``source`` the one red-family
    channel; each is None when no channel, or more than one, resolves to its
    family — the halves are independent, so a run that has the target but no
    source still says "cannot derive" for it, as before. ``problems`` names, per
    missing role, why (an unplaced channel included), for the run's warning.
    """

    target: str | None
    source: str | None
    problems: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return self.target is not None and self.source is not None


def derivation_channels(
    config: Mapping[str, Any], channels: Iterable[str]
) -> DerivationChannels:
    """THE door for the derivation's channels, shared by segmentation
    (what it derives, what it reads, where Omnipose's masks go) and lineage (which
    channels carry the identity confidence).

    ``channels`` is the experiment's channel set — the caller passes
    ``channels.selected``, or the channels at hand when nothing is selected. Each
    non-Phase channel is placed by `stored_channel_family`; a role takes the ONE
    channel of its family. A channel of no known family takes no part.

    Args:
        config: The experiment config; ``acquisition.channel_names`` is read, to
            place a channel by the raw name it was declared from.
        channels: The experiment's channel names (see above); Phase and blank
            names are ignored.
    """
    fluor = [
        str(c) for c in channels if str(c).strip() and not is_phase_channel(str(c))
    ]
    dark = next((c for c in fluor if is_nonfluor_channel(c)), None)
    if dark is not None:
        # One marker, either colour: it is the source, whatever its family.
        markers = [c for c in fluor if c != dark]
        if len(markers) == 1:
            return DerivationChannels(dark, markers[0], ())
        return DerivationChannels(
            dark,
            None,
            (
                f"{len(markers)} fluorescence channels beside the non-fluorescent strain "
                f"({', '.join(markers) or 'none'}); it needs exactly one",
            ),
        )
    by_family: dict[str, list[str]] = {}
    unplaced: list[str] = []
    placed: list[str] = []
    for name in fluor:
        family = stored_channel_family(name, config)
        placed.append(f"{name} ({family or 'no family'})")
        if family is None:
            unplaced.append(name)
        elif name not in by_family.setdefault(family, []):
            by_family[family].append(name)
    declared = declared_channel_names(config)
    problems: list[str] = []
    picked: dict[str, str | None] = {}
    for role, family in (
        ("target", DERIVATION_TARGET_FAMILY),
        ("source", DERIVATION_SOURCE_FAMILY),
    ):
        found = by_family.get(family, [])
        picked[role] = found[0] if len(found) == 1 else None
        if len(found) > 1:
            problems.append(
                f"{len(found)} {family}-family channels ({', '.join(found)}) — the "
                f"derivation needs exactly one"
            )
        elif not found:
            problems.append(
                f"no {family}-family channel among {', '.join(placed) or 'none'}"
            )
    if problems:
        for name in unplaced:
            raws = [
                r
                for r, s in declared.items()
                if s.casefold() == name.strip().casefold()
            ]
            problems.append(
                f"{name}: no known fluorophore or filter word in its name"
                + (
                    f" or in the raw name it was declared from ({', '.join(raws)})"
                    if raws
                    else " and no acquisition.channel_names declaration"
                )
            )
    return DerivationChannels(picked["target"], picked["source"], tuple(problems))


def declared_for_position(
    declared: Mapping[int, tuple[str, ...]], pos: str
) -> tuple[str, ...] | None:
    """The channels the sheet says hold a strain at this position, or ``None`` when
    it says nothing at all (no sheet, no Species column, a position the sheet does
    not cover).

    ``declared`` is `runners._helpers.sheet_channel_declaration` of the config — the
    one reader, read once per run, preview or verification by the caller rather than
    once per question (it loads the sheet). One reader, so "declared absent" and "declared
    present" cannot disagree — they are the two halves of the same answer and both
    are False when it is ``None``.

    Args:
        declared: `runners._helpers.sheet_channel_declaration` of the config:
            ``{position number: channels holding a strain}``; empty when there is
            no sheet or no Species column.
        pos: The position name (``Pos03``); one the sheet does not cover counts
            as undeclared.
    """
    if not declared:
        return None
    idx = parse_position_index(pos)
    if idx is None or idx not in declared:
        return None
    return tuple(declared[idx])


def channel_has_no_strain(
    declared: Mapping[int, tuple[str, ...]], pos: str, channel: str
) -> bool:
    """Does the sheet say this position holds NO strain in this channel?

    True only for a positive declaration that names other channels and not this
    one. Everything else — no sheet, no species column, a position the sheet does
    not cover, a Phase-like channel — is False, so a run with no metadata behaves
    exactly as before. Absence of a declaration is not a declaration of absence.

    Args:
        declared: `runners._helpers.sheet_channel_declaration` of the config:
            ``{position number: channels holding a strain}``; empty when there is
            no sheet or no Species column.
        pos: The position name (``Pos03``); one the sheet does not cover counts
            as undeclared.
        channel: The stored channel name to ask about.
    """
    if is_phase_channel(channel):
        return False
    declared_here = declared_for_position(declared, pos)
    return declared_here is not None and channel not in declared_here


def position_pair(
    pair: DerivationChannels,
    declared: Mapping[int, tuple[str, ...]],
    pos: str,
) -> DerivationChannels:
    """``pair`` as it applies at ``pos``: the experiment's derivation pair, minus a
    target the sheet declares absent HERE.

    A derivation with no target derives nothing, so the source (red) channel is
    segmented directly into its own directory and cleaned like any tracked mask,
    instead of going to ``<channel>_omnipose`` as evidence for a derivation that
    never runs at this position — which left a mCherry-only position on a mixed
    plate with no tracked masks at all. The mirror of ``mch_absent``. Lives here, with
    `derivation_channels`, so lineage asks the same question. The ONE per-position decision: run, preview and verify all call
    it ([INV-11]). A position with its target present, or undeclared, gets ``pair``
    itself, so its directories and resume params do not move.

    Args:
        pair: The experiment's derivation pair (:func:`derivation_channels`).
        declared: `runners._helpers.sheet_channel_declaration` of the config:
            ``{position number: channels holding a strain}``; empty when there is
            no sheet or no Species column.
        pos: The position name (``Pos03``); one the sheet does not cover counts
            as undeclared.
    """
    if pair.target is not None and channel_has_no_strain(declared, pos, pair.target):
        return DerivationChannels(None, pair.source, pair.problems)
    return pair


def legacy_channel_declarations(
    config: Mapping[str, Any],
) -> list[dict[str, str]] | None:
    """The declaration an experiment exported before channels were named by the
    user's word stands for — None when it already declares names,
    or nothing can be recovered.

    The raw acquisition names survive in a pre-schema-12 per-channel
    ``growth_analysis.pixel_size_um`` map (Detect keyed it by them). Each raw
    name the LEGACY keyword rule turned into a selected channel is that
    channel's declaration: exactly what its folders are called, so nothing is
    renamed. Applied by `carry_legacy_values` (migrate, webapp startup and every
    stage run), before the schema-12 collapse drops the map.

    Args:
        config: The experiment config; ``acquisition.channel_names``,
            ``growth_analysis.pixel_size_um`` and ``channels.selected`` are read,
            nothing is changed.
    """
    if declared_channel_names(config):
        return None
    ga = config.get("growth_analysis") if isinstance(config, Mapping) else None
    pixel = ga.get("pixel_size_um") if isinstance(ga, Mapping) else None
    if not isinstance(pixel, Mapping):
        return None
    chans = config.get("channels") if isinstance(config, Mapping) else None
    selected = (
        [str(c) for c in ((chans or {}).get("selected") or [])]
        if isinstance(chans, Mapping)
        else []
    )
    placeholders = {"DIA", "FITC", "TRITC", "_default", *selected}
    raw = [str(k) for k in pixel if str(k) not in placeholders]
    if not raw:
        return None
    rows = [
        {"raw": r, "name": label}
        for r, label in zip(raw, normalize_channel_names(raw), strict=True)
        if label in selected and label != "Phase"
    ]
    return rows or None
