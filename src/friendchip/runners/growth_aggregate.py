"""
Cross-experiment growth-data aggregation.

Builds on the ideas of the Image Analysis Applet (A. Vaidyanathan): one table
stacking every replicate's growth rates, tagged with the replicate it came from.
Written for FriendChip from a behaviour specification; see THIRD_PARTY_NOTICES.

Reads, per experiment root (`A` = `<root>/Growth_rates_analysis`):
  A/whole_chamber/growth_data.csv     (required per replicate)
  A/growth_scopes.json                (which scopes the member wrote)
  A/<scope>/growth_data.csv           (each interface scope the record names)
  A/factors.json + A/factors.csv      (the bound grouping axis)
  A/cm_concentrations.csv             (legacy fallback, pre-F2 roots only)
  A/whole_chamber/data_quality/data_quality_verdict.json  (→ dq_trustworthy)
  <root>/friendchip_config.json, <root>/Metadata.txt      (identity, type, group)

Roots come from ONE of three places, resolved through the shared `expand_roots`
door (`_helpers/scope.py`):
  base_dir   — the legacy single tree, `<base_dir>/*/` (one microscope's pair folder)
  roots      — explicit globs / paths, any number of trees
  study_dir  — a study registry (`friendchip_study.json`, see `friendchip.study`):
               its include globs + exclusions, spanning every microscope the pair
               was imaged on. The output lands beside the registry and
               `_study_manifest.json` records what it was built from, so
               `friendchip study status` can say whether it is still current.

Writes:
  <base_dir | study_dir | --output>/unified_growth_data.csv — one row per position,
  channel and split for EVERY scope a member wrote, tagged ``scope``
  (``whole_chamber``, ``interface_<R>um``); never pool scopes downstream.
  A member's rows of a split its config no longer declares are left out and
  named (`undeclared_split_rows`)
  unified_growth_time.parquet beside it — the whole chamber's mean growth rate per
  (position, frame) from each member's `growth_time_analysis`, with ``hours`` on
  the acquisition's own clock (`Tiff/_frame_times.json`), for a reader drawing
  growth over time

Every row carries the experiment's bound grouping factor twice over: under the
factor's own column name (`chloramphenicol_concentration` for a Cm axis, the
factor name lowercased otherwise — the long-standing spelling), and under the
readable pair `level` (the value) + `axis_factor` (the factor's NAME). The pair
is what lets a consumer answer "which column is the level, and what factor is
it?" without inverting a naming rule that is not invertible, and it is what
`growth_significance_multi` turns back into a GroupAxis so its figures name the
factor the inputs actually varied. Aggregates written before 2026-08-18 have
neither column and are Cm by construction.

Beside that pair, `dose` + `dose_factor` carry the factor each member binds to
the `dose` role (`analysis.factors.dose`, as its `factors.json` records it),
which need not be the grouping factor: a member grouped by medium can fit a
dose-response over an antibiotic. A study's `growth-model` fits these, never
`level`. Both are blank on a member that binds no dose; a pre-F2
member's legacy Cm table is its dose too.

Each experiment directory becomes one biological replicate: its name is `date`,
its parent's name is `strain_condition` (a study's registry name overrides that,
since the same pair sits under two parents on two microscopes), and `microscope`
is the instrument (`friendchip.study.microscope_of`) — a blocking factor the
layout used to encode only in the path.

Not a pipeline stage — called from cli/main.py:run_aggregate_command() with its own
result handling rather than through the stage registry.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from friendchip.io.scopes import SCOPE_COLUMN as _SCOPE_COLUMN
from friendchip.io.scopes import (
    WHOLE_CHAMBER,
    data_quality_verdict,
    growth_data_csv,
    scopes_available,
)
from friendchip.runners._helpers import (
    ANALYSIS_DIR_NAME,
    AXIS_FACTOR_COLUMN,
    BIOMASS_WEIGHTED_METRICS,
    CELL_NUMBER_COLUMNS,
    DECLARED_FLAG_COLUMN,
    DECLARED_REASON_COLUMN,
    DOSE_FACTOR_COLUMN,
    DOSE_LEVEL_COLUMN,
    LEVEL_COLUMN,
    DeclaredExclusionError,
    ProgressCallback,
    _emit,
    declared_exclusions,
    declared_row_mask,
    dose_splits,
    expand_roots,
    format_position,
    growth_time_clock,
    growth_time_files,
    growth_time_tags,
    member_cell_identity,
    member_config,
    position_number_of,
    read_csv_keeping_text,
    save_csv_atomic,
    save_parquet_atomic,
    stamp_cell_identity,
    stamp_declared_exclusions,
    stamp_dose_splits,
    undeclared_split_rows,
)

logger = logging.getLogger("friendchip.growth_aggregate")


def _axis_frame(factors_csv: Path, date: str) -> Any:
    """``position`` + the experiment's bound grouping factor, or None.

    Reads `factors.csv`, which every post-F2 run writes beside `growth_data.csv`,
    and returns only the column bound to `group_by` — renamed to the factor's own
    name so the aggregate says what it actually varied. The legacy
    `chloramphenicol_concentration` column is still emitted for a Cm axis, because that is the column
    `growth_significance_multi` and the DB views read.

    None means "no factors.csv here" (a pre-F2 root), which is the caller's cue
    to fall back to the legacy Cm table.
    """
    profile = factors_csv.parent / "factors.json"
    if not factors_csv.is_file() or not profile.is_file():
        return None
    try:
        import json

        bound = (json.loads(profile.read_text()).get("roles") or {}).get("group_by")
        if not bound:
            return None
        # Every factor column is a level: kept as the text written.
        fac = read_csv_keeping_text(factors_csv, exclude=("Pos", "position"))
    except Exception as exc:  # noqa: BLE001 - besteffort: aggregation must not die on one root
        logger.warning("factors.csv unusable for %s: %s", date, exc)
        return None
    if "Pos" in fac.columns:
        fac = fac.rename(columns={"Pos": "position"})
    if "position" not in fac.columns or bound not in fac.columns:
        return None
    out = fac[["position", bound]].copy()
    # A Cm axis keeps the long-standing column name so every existing consumer
    # (growth_significance_multi, the DuckDB views) is unchanged.
    name = (
        "chloramphenicol_concentration"
        if str(bound).strip().lower() in {"cm", "chloramphenicol"}  # lab-term-exempt: the default Cm axis alias
        else str(bound).strip().lower().replace(" ", "_")
    )
    out = out.rename(columns={bound: name})
    # Two ADDITIVE columns: the naming rule above (Cm → `chloramphenicol_concentration`,
    # else the lowercased factor name) is not invertible, so record the canonical
    # level and the factor's own name; `aggregate` can then refuse disagreeing roots.
    out[LEVEL_COLUMN] = out[name]
    out[AXIS_FACTOR_COLUMN] = str(bound).strip()
    return out


OUTPUT_FILENAME = "unified_growth_data.csv"
#: The whole chamber's growth time course, beside OUTPUT_FILENAME.
#: Parquet: one row per position x frame x metric is ~50k rows per member.
TIME_OUTPUT_FILENAME = "unified_growth_time.parquet"
#: What a time-course row carries: the keys a reader joins the growth rows'
#: gate verdict on (date, microscope, position, channel, split_label), the
#: member's identity and axis, and the measurement.
_TIME_COLUMNS = (
    "strain_condition", "experiment_group", "date", "microscope", "dq_trustworthy",
    "position", "channel", "cell_group", "split_label", "metric", "frame",
    "hours", "time_source", "mean_growth_rate", "count", LEVEL_COLUMN,
    AXIS_FACTOR_COLUMN,
)
#: The interface-restricted aggregate that used to sit beside the main one
#: (user, 2026-09-12). Retired: the interface scopes' rows are
#: in OUTPUT_FILENAME under SCOPE_COLUMN. Named only so an old copy is removed.
INTERFACE_OUTPUT_FILENAME = "unified_interface_growth_data.csv"
#: Which analysis scope a row describes (`whole_chamber`, `interface_<R>um`);
#: owned by io.scopes, where `frames_by_scope` splits a table back apart.
SCOPE_COLUMN = _SCOPE_COLUMN




def _member_config(exp_dir: Path) -> dict[str, Any]:
    """The member's own config, or ``{}`` — a label must never fail a build."""
    return member_config(exp_dir) or {}


def _experiment_group_of(exp_dir: Path, strain_condition: str) -> str:
    """The member's NAMED group, through the one door (`_helpers.experiment_group`).

    Carried for the same reason as `expt_config`: a study directory has no
    sheet and no config, so only the member can state which group it belongs to.
    """
    from friendchip.runners._helpers import experiment_group

    try:
        return experiment_group(exp_dir, _member_config(exp_dir), strain_condition)
    except Exception as exc:  # noqa: BLE001 - besteffort: a label must not fail a build
        logger.debug("experiment group unreadable for %s: %s", exp_dir, exc)
        return ""


def _expt_config_of(exp_dir: Path) -> str | None:
    """The experiment's colour preset (`COLOUR_PRESETS`), or None.

    Read through the one door the per-experiment figures use
    (`resolve_expt_config`: stage key, then `general.experiment_type`, then the
    sample sheet's role binding), so a study plot and an experiment plot of the
    same data use one vocabulary. This kept its own chain, which skipped
    `general.experiment_type` (found by the colour-follows-identity sweep).
    """
    from friendchip.runners._helpers import resolve_expt_config

    cfg = _member_config(exp_dir)
    try:
        return resolve_expt_config(cfg, exp_dir, "growth_significance")
    except Exception as exc:  # noqa: BLE001 - besteffort: a label must not fail a build
        logger.debug("experiment type unreadable for %s: %s", exp_dir, exc)
        return None


def _trustworthy_of(analysis_root: Path) -> Any:
    """The data_quality verdict for one experiment, or None if it never ran.

    Three-valued on purpose. True/False are the stage's own answer; None means
    the stage produced no verdict, which is NOT the same as passing and must not
    read as it. A consumer that wants the database's behaviour filters on
    ``!= False``; one that wants only vouched-for data filters on ``== True``.
    """
    import json

    p = data_quality_verdict(analysis_root)
    if not p.is_file():
        return None
    try:
        return bool(json.loads(p.read_text(encoding="utf-8")).get("trustworthy"))
    except (OSError, ValueError) as exc:
        logger.warning("data_quality_verdict.json unreadable at %s: %s", p, exc)
        return None


def _acquisition_key(date: str, microscope: str | None) -> str:
    """`date`, or `date (instrument)` when one is recorded.

    Identity for anything keyed per experiment in this runner. The bare date is
    not unique: the same pair imaged on the same day on two instruments is
    normal input since cross-microscope studies, and this corpus has three such
    (pair, date) keys (the same class as the database's experiment_id collision).
    """
    scope = str(microscope or "").strip()
    return f"{date} ({scope})" if scope else str(date)


def _split_labels_of(df: Any) -> frozenset[str]:
    """The distinct non-empty ``split_label`` values in one experiment's table.

    An empty set means the experiment is unsplit — which is itself a split scheme
    and must match its siblings (see the cross-date check in ``aggregate``).
    """
    if "split_label" not in df.columns:
        return frozenset()
    return frozenset(
        str(v).strip() for v in df["split_label"].dropna().unique() if str(v).strip()
    )


def _experiment_roots(
    base_dir: Path | None,
    roots: list[str] | None,
    registry: Path | None,
    exclude: Mapping[str, str] | None,
) -> list[Path]:
    """The experiment directories to read, from whichever source was given."""
    patterns: list[str] = list(roots or [])
    if base_dir is not None:
        patterns.append(str(Path(base_dir).expanduser().resolve() / "*"))
    return expand_roots(patterns, registry, exclude=list((exclude or {}).keys()))


def _member_time_course(
    exp_dir: Path, frame: Any, label: str, files: list[tuple[str | None, Path]]
) -> Any:
    """The member's whole-chamber growth time course, or ``None``.

    ``files`` are the ``all_positions_*.csv`` `growth_time_analysis` wrote under
    ``whole_chamber/time_analysis/`` for the splits the member declares
    (`growth_time_files`), tagged through the shared door
    (`growth_time_tags`), clocked (`growth_time_clock`), and given each
    position's level, axis and identity from the member's growth rows
    (``frame``), so the time course and the growth table cannot disagree on
    what a position is. ``label`` is the member's date, for the log.
    """
    import pandas as pd

    whole = (
        frame[frame[SCOPE_COLUMN] == WHOLE_CHAMBER]
        if SCOPE_COLUMN in frame.columns else frame
    )
    channels = (
        {str(c) for c in whole["channel"].dropna().unique()}
        if "channel" in whole.columns else set()
    )
    pieces = []
    for split, path in files:
        try:
            piece = pd.read_csv(path)
        except Exception as exc:  # noqa: BLE001 - besteffort: one unreadable file costs its rows
            logger.warning("%s: could not read %s: %s", label, path, exc)
            continue
        piece = growth_time_tags(piece, path, split, WHOLE_CHAMBER, channels)
        if piece is None or piece.empty:
            continue
        piece["split_label"] = split
        pieces.append(piece)
    if not pieces:
        return None
    course = growth_time_clock(
        pd.concat(pieces, ignore_index=True), exp_dir, _member_config(exp_dir)
    )
    per_position = [
        c for c in (
            "position", LEVEL_COLUMN, AXIS_FACTOR_COLUMN, "strain_condition",
            "experiment_group", "date", "microscope", "dq_trustworthy",
        ) if c in whole.columns
    ]
    # One position NUMBER on both sides: a growth table may spell it `Pos01`.
    course["position"] = [position_number_of(v) for v in course["position"]]
    if "position" in per_position:
        stamp = whole[per_position].copy()
        stamp["position"] = [position_number_of(v) for v in stamp["position"]]
        course = course.merge(
            stamp.dropna(subset=["position"]).drop_duplicates("position"),
            on="position", how="left",
        )
    return course[[c for c in _TIME_COLUMNS if c in course.columns]]


def _attach_axis(
    frame: Any, analysis_root: Path, label: str, no_axis: list[str]
) -> Any:
    """``frame`` with the member's grouping axis joined on ``position``.

    The bound factor from ``factors.csv`` when the member has one. Otherwise the
    pre-F2 ``cm_concentrations.csv``; ``label`` (the member's date) is appended
    to ``no_axis`` when that table is absent or cannot be joined, and the rows
    are then returned without axis columns.
    """
    import pandas as pd

    axis = _axis_frame(analysis_root / "factors.csv", label)
    if axis is not None:
        # Unguarded on purpose: a position dtype clash surfaces as pandas' error.
        carried = [c for c in axis.columns if c != "position" and c in frame.columns]
        return frame.drop(columns=carried).merge(axis, on="position", how="left")

    legacy_table = analysis_root / "cm_concentrations.csv"
    # derived-table-fallback: a pre-F2 root has no factors.csv, so this table is
    # the only statement of its axis — it is read here, never gated on.
    if not legacy_table.exists():
        no_axis.append(label)
        return frame
    try:
        legacy = pd.read_csv(legacy_table).rename(
            columns={"Pos": "position", "Cm": "chloramphenicol_concentration"}
        )
        if "position" not in legacy.columns or "position" not in frame.columns:
            logger.warning(
                "%s: no position column to join %s on", label, legacy_table.name
            )
            no_axis.append(label)
            return frame
        joined = frame.drop(
            columns=[c for c in ["chloramphenicol_concentration"] if c in frame.columns]
        ).merge(legacy, on="position", how="left")
        if "chloramphenicol_concentration" in joined.columns:
            joined[LEVEL_COLUMN] = joined["chloramphenicol_concentration"].copy()
            joined[AXIS_FACTOR_COLUMN] = "Cm"
    except Exception as exc:  # noqa: BLE001 - besteffort: an unjoinable legacy table costs the axis, not the rows
        logger.warning("%s: could not merge %s: %s", label, legacy_table, exc)
        no_axis.append(label)
        return frame
    return joined


def _attach_dose(frame: Any, analysis_root: Path, label: str) -> Any:
    """``frame`` with the member's dose binding, `dose` + `dose_factor`.

    The factor the member's ``factors.json`` binds to the ``dose`` role, with each
    position's level from ``factors.csv``: the binding the member's own
    growth_model fit reads, which need not be its ``group_by``. A member with no
    ``factors.json`` (pre-F2) took its axis from the legacy Cm table, which is its
    dose too. Both columns blank: the member binds no dose (``dose`` unbound or
    ``none``, or its record is unreadable, which is warned). A bound factor that
    ``factors.csv`` lacks keeps its name over blank levels, so growth_model refuses
    it by name instead of reading it as "binds no dose". ``label`` (the member's
    date) is for the log.
    """
    import json

    out = frame.drop(columns=[DOSE_LEVEL_COLUMN, DOSE_FACTOR_COLUMN], errors="ignore")
    profile = analysis_root / "factors.json"
    if not profile.is_file():
        legacy = (
            out[LEVEL_COLUMN] if {LEVEL_COLUMN, AXIS_FACTOR_COLUMN} <= set(out.columns)
            else None
        )
        out[DOSE_LEVEL_COLUMN] = legacy
        out[DOSE_FACTOR_COLUMN] = out[AXIS_FACTOR_COLUMN] if legacy is not None else None
        return out
    try:
        bound = (json.loads(profile.read_text()).get("roles") or {}).get("dose")
    except (OSError, ValueError) as exc:
        logger.warning("%s: factors.json unreadable, no dose recorded: %s", label, exc)
        bound = None
    name = str(bound).strip() if bound else ""
    if not name:
        out[DOSE_LEVEL_COLUMN] = None
        out[DOSE_FACTOR_COLUMN] = None
        return out
    levels = None
    factors_csv = analysis_root / "factors.csv"
    try:
        # Every factor column is a level: kept as the text written.
        fac = read_csv_keeping_text(factors_csv, exclude=("Pos", "position"))
    except (OSError, ValueError) as exc:
        logger.warning("%s: factors.csv unreadable, dose %r has no levels: %s",
                       label, name, exc)
    else:
        fac = fac.rename(columns={"Pos": "position"})
        if "position" in fac.columns and name in fac.columns:
            levels = fac[["position", name]].rename(columns={name: DOSE_LEVEL_COLUMN})
        else:
            logger.warning("%s: factors.csv has no %r column for the dose", label, name)
    if levels is not None and "position" in out.columns:
        # Unguarded, as the axis join is: a position dtype clash is pandas' error.
        out = out.merge(levels, on="position", how="left")
    else:
        out[DOSE_LEVEL_COLUMN] = None
    out[DOSE_FACTOR_COLUMN] = name
    return out


def aggregate(
    base_dir: Path | None = None,
    output_path: Path | None = None,
    progress_callback: ProgressCallback | None = None,
    *,
    roots: list[str] | None = None,
    registry: Path | None = None,
    study_dir: Path | None = None,
) -> dict[str, Any]:
    """Stack every member's growth tables into one cross-experiment CSV.

    One row set per (member, scope), tagged with the member's identity, axis and
    quality verdict. A member's rows of a split its config no longer declares
    are left out and named (`undeclared_split_rows`); every other split is
    kept for the members that have it, and a split some members lack is named
    with its member count. Returns the counts and lists the CLI reports.

    Args:
        base_dir: A pair folder whose child directories are the experiments
            (`<base_dir>/*/`); the output defaults into it, and, when neither `roots`
            nor `study_dir` is given, its name becomes every row's pair (with
            `study_dir` the study's name is used, otherwise each member's own
            pair). `None` when the members come only from `roots`
            or `study_dir`.
        output_path: Where to write the CSV. `None` puts `unified_growth_data.csv` in
            `base_dir`, else beside the study registry; with neither (only `roots`), it
            is required.
        progress_callback: Called with each progress message (one string); `None` sends
            them to the log at INFO instead.
        roots: Experiment directories or globs (`~` expanded, `**` allowed), added to
            whatever `base_dir` and `study_dir` contribute; `None` adds none.
        registry: A file listing more roots (a JSON array of paths, or one path per line
            with `#` comments); `None` for none.
        study_dir: A study directory holding `friendchip_study.json`: its include globs
            join the roots, its exclusions are dropped, the output defaults beside it,
            its name becomes every row's pair, and `_study_manifest.json` is written
            there.
            `None` for no study.
    """
    import pandas as pd

    # --- §1: where the members come from and where the table goes ----------
    study = None
    study_root: Path | None = None
    patterns: list[str] = list(roots or [])
    exclusions: dict[str, str] | None = None
    if study_dir is not None:
        from friendchip.study import load_study

        study_root = Path(study_dir).expanduser().resolve()
        study = load_study(study_root)
        patterns += list(study.include)
        exclusions = dict(study.exclude)

    base_root = Path(base_dir).expanduser().resolve() if base_dir is not None else None
    home = base_root if base_root is not None else study_root

    if output_path is not None:
        out_path = Path(output_path).expanduser().resolve()
    elif home is not None:
        out_path = home / OUTPUT_FILENAME
    else:
        raise ValueError(
            "aggregate(roots=…) needs an explicit output_path — there is no "
            "directory to default to."
        )

    if study is not None:
        pair_override: str | None = study.name
    elif base_root is not None and not patterns:
        pair_override = base_root.name
    else:
        pair_override = None

    experiment_dirs = _experiment_roots(base_dir, patterns, registry, exclusions)
    #: {directory: reason} a study build left out of an include glob's matches.
    study_skipped: dict[str, str] = {}
    if study is not None:
        # A study build reads what `study status` can call a member
        #: an `_old` copy or a growth table with no config,
        # sample sheet or raw file under an include glob is skipped, one the
        # caller named is not.
        from friendchip.study import study_build_dirs, study_skip_notes

        experiment_dirs, study_skipped = study_build_dirs(
            experiment_dirs,
            _experiment_roots(base_dir, list(roots or []), registry, None),
        )
        for note in study_skip_notes(study_skipped):
            _emit(progress_callback, note)
    if not experiment_dirs:
        where = "<root>" if (patterns or registry is not None) else str(base_root)
        raise FileNotFoundError(
            f"No experiment directories found: expected "
            f"{where}/*/{ANALYSIS_DIR_NAME}/growth_data.csv"
        )

    # --- §2: which members have a table to contribute ----------------------
    # Unanalysed = the membership rule's content half; its name half
    # is a study build's, applied above by `study_build_dirs`.
    from friendchip.study import holds_experiment

    candidates: list[Path] = []
    unanalysed: list[str] = []
    for exp_dir in experiment_dirs:
        if growth_data_csv(exp_dir / ANALYSIS_DIR_NAME).is_file():
            candidates.append(exp_dir)
        elif holds_experiment(exp_dir):
            unanalysed.append(str(exp_dir))

    if not candidates:
        n_dirs = len(experiment_dirs)
        noun = "directory" if n_dirs == 1 else "directories"
        pending = f" ({len(unanalysed)} not yet analysed)" if unanalysed else ""
        raise FileNotFoundError(
            f"No growth_data.csv files found under {n_dirs} experiment {noun}"
            f"{pending}. Expected: <experiment>/{ANALYSIS_DIR_NAME}/growth_data.csv"
        )

    found_line = f"Found {len(candidates)} replicate(s)"
    if pair_override is not None:
        found_line += f" under {pair_override}"
    if unanalysed:
        found_line += f"; {len(unanalysed)} experiment(s) not yet analysed"
    _emit(progress_callback, found_line)

    # --- §3–§5: one frame per member ----------------------------------------
    from friendchip.study import describe_member

    descriptors: list[Any] = []
    member_frames: list[Any] = []
    schemes: dict[str, frozenset[str]] = {}
    no_axis: list[str] = []
    #: Members analysed before the identity record existed.
    no_identity: list[str] = []
    unreadable: list[str] = []
    #: {"<date>/<microscope>/PosNN": reason}: every member's declared exclusion,
    #: as its CURRENT config states it.
    declared_excluded: dict[str, str] = {}
    #: Members whose growth table was analysed under another declaration.
    declaration_stale: list[str] = []
    #: Each member's whole-chamber time course, and the members with none.
    time_frames: list[Any] = []
    no_time_course: list[str] = []
    #: {"<date>/<microscope>": [folder, ...]}: time-course folders of splits the
    #: member's config no longer declares, not read.
    time_stale_folders: dict[str, list[str]] = {}
    #: {"<date>/<microscope>": [split label, ...]}: growth rows of splits the
    #: member's config no longer declares, not read.
    growth_stale_splits: dict[str, list[str]] = {}
    #: Acquisitions whose every growth row was of such a split: not loaded.
    without_declared_rows: list[str] = []

    for exp_dir in candidates:
        member = describe_member(exp_dir)
        descriptors.append(member)
        pair = pair_override if pair_override is not None else member.strain_condition
        loading = f"  Loading {member.date}"
        if member.microscope:
            loading += f" ({member.microscope})"
        _emit(progress_callback, loading)

        analysis_root = exp_dir / ANALYSIS_DIR_NAME
        # sparse-gate-exempt: copies member rows as written (less an undeclared
        # split's), with `cells_per_frame_median`, so every reader of the
        # aggregate gates.
        whole_table = growth_data_csv(analysis_root)
        try:
            pieces = []
            for scope_name in scopes_available(analysis_root):
                table_path = (
                    whole_table
                    if scope_name == WHOLE_CHAMBER
                    else growth_data_csv(analysis_root, scope_name)
                )
                if not table_path.is_file():
                    continue
                piece = pd.read_csv(table_path)
                piece[SCOPE_COLUMN] = scope_name
                piece["source_file"] = str(table_path)
                pieces.append(piece)
            frame = pd.concat(pieces, ignore_index=True)
        except Exception as exc:  # noqa: BLE001 - besteffort: one bad member must not sink the aggregate
            logger.warning("Could not read %s: %s", whole_table, exc)
            unreadable.append(member.date)
            continue

        acquisition = "/".join(x for x in (member.date, member.microscope) if x)
        # Before the split scheme is read: an earlier run's split must not enter
        # the split guard or the member counts.
        frame, left_out = undeclared_split_rows(
            frame, _member_config(exp_dir), "growth_analysis", "split_label"
        )
        if left_out:
            growth_stale_splits[acquisition] = left_out
        if frame.empty and left_out:
            # Kept as an empty member, it would read as an unsplit one.
            without_declared_rows.append(acquisition)
            continue

        frame = _attach_axis(frame, analysis_root, member.date, no_axis)
        frame = _attach_dose(frame, analysis_root, member.date)

        frame["strain_condition"] = pair
        frame["date"] = member.date
        frame["microscope"] = member.microscope
        frame["dq_trustworthy"] = _trustworthy_of(analysis_root)
        frame["expt_config"] = _expt_config_of(exp_dir) or ""
        frame["experiment_group"] = _experiment_group_of(exp_dir, pair)
        # The member's declared exclusions, re-stamped from its
        # CURRENT config — the flag on its rows is what the table was analysed
        # under, the config is the truth — so every reader of the aggregate
        # (growth_significance_multi, growth-model --base-dir, unified_explore)
        # leaves the chamber out of its level statistics through the same gate.
        try:
            excluded = declared_exclusions(_member_config(exp_dir))
        except DeclaredExclusionError as exc:
            raise ValueError(f"{member.date} ({exp_dir}): {exc}") from exc
        if DECLARED_FLAG_COLUMN in frame.columns:
            analysed_under = {
                position_number_of(v)
                for v in frame.loc[declared_row_mask(frame, None), "position"]
            } - {None}
            if analysed_under != set(excluded):
                declaration_stale.append(member.date)
        elif excluded:
            declaration_stale.append(member.date)
        # Dropped and re-stamped, so the two columns always sit with the other
        # member annotations, whether or not the member's table carried them.
        frame = stamp_declared_exclusions(
            frame.drop(columns=[DECLARED_FLAG_COLUMN, DECLARED_REASON_COLUMN],
                       errors="ignore"),
            excluded,
        )
        # What the cells on each (position, channel) ARE, from the member's own
        # identity record: readers label, colour and group by
        # these, never by the channel name or the pairing folder's order.
        identity, identity_source = member_cell_identity(
            exp_dir, _member_config(exp_dir), analysis_root
        )
        if identity_source != "record":
            no_identity.append(member.date)
        frame = stamp_cell_identity(frame, identity)
        # Which of this member's splits it declared a DOSE split, from its
        # CURRENT config: the coupled replicate gate reads each
        # row's own experiment, as it does the declared exclusions above. A
        # member that declares none stamps False everywhere = unknown, not "no".
        frame = stamp_dose_splits(frame, dose_splits(_member_config(exp_dir)))
        for pos, reason in sorted(excluded.items()):
            declared_excluded[f"{acquisition}/{format_position(pos)}"] = reason

        schemes[_acquisition_key(member.date, member.microscope)] = _split_labels_of(
            frame
        )
        member_frames.append(frame)
        time_files, time_stale = growth_time_files(
            analysis_root, WHOLE_CHAMBER, _member_config(exp_dir)
        )
        if time_stale:
            time_stale_folders[acquisition] = time_stale
        course = _member_time_course(exp_dir, frame, member.date, time_files)
        if course is not None:
            time_frames.append(course)
        else:
            no_time_course.append(member.date)

    if not member_frames:
        emptied = (
            f"; {', '.join(sorted(without_declared_rows))} hold rows only of "
            "splits splits.split_ranges does not declare"
            if without_declared_rows else ""
        )
        raise ValueError(
            f"No valid growth_data.csv files could be loaded from "
            f"{len(candidates)} candidate(s){emptied}."
        )

    # --- §6: members are compared within a split, never across one ---------
    # A split some members lack is KEPT for the members that have it, and each
    # split's member count is reported (user decision 2026-11-22): a
    # study-wide drop cost a whole pair its built-in negative control over one
    # member without it. Rows are never pooled across splits downstream, so a
    # split with fewer members is fewer replicates in that split, not a bias.
    split_members: dict[str, list[str]] = {}
    splits_partial: dict[str, list[str]] = {}
    if len(set(schemes.values())) > 1:
        shared = frozenset.intersection(*schemes.values())
        detail = "; ".join(
            f"{key}: {', '.join(sorted(labels))}" if labels else f"{key}: (unsplit)"
            for key, labels in sorted(schemes.items())
        )
        if not shared:
            # Still refused: an unsplit member pools media the others separate,
            # and members with disjoint splits have no window in common at all.
            raise ValueError(
                "Experiments share no split at all, so they have no common window "
                f"to compare — {detail}. Splits are media switches. Re-run the "
                "mismatched experiment(s) with matching splits, or aggregate only "
                "the dates that agree."
            )
        union = frozenset.union(*schemes.values())
        for split in sorted(union):
            split_members[split] = sorted(k for k, s in schemes.items() if split in s)
            lacking = sorted(k for k, s in schemes.items() if split not in s)
            if lacking:
                splits_partial[split] = lacking
        partial_text = "; ".join(
            f"{split} ({len(split_members[split])} of {len(schemes)} members; "
            f"absent from {', '.join(lacking)})"
            for split, lacking in splits_partial.items()
        )
        logger.warning(
            "Split schemes differ across members (%s); keeping every split, "
            "each for the members that have it: %s",
            detail,
            partial_text,
        )
        _emit(
            progress_callback,
            f"Split schemes differ: every split kept for the members that have it; "
            f"{partial_text}",
        )
        # A blank label in a split member's table is no split: those rows go.
        member_frames = [
            f[f["split_label"].astype(str).str.strip().isin(union)]
            if "split_label" in f.columns
            else f
            for f in member_frames
        ]
        # The time course keeps the same rows, so the two outputs agree.
        time_frames = [
            f[f["split_label"].astype(str).str.strip().isin(union)]
            for f in time_frames
        ]
    else:
        only = next(iter(schemes.values()))
        split_members = {s: sorted(schemes) for s in sorted(only)}

    # --- §7: one table, one grouping factor ---------------------------------
    table = pd.concat(member_frames, ignore_index=True)

    if AXIS_FACTOR_COLUMN in table.columns:
        bound = table[["date", AXIS_FACTOR_COLUMN]].dropna()
        pairs = sorted(
            {(str(d), str(f)) for d, f in bound.itertuples(index=False, name=None)}
        )
        if len({f for _d, f in pairs}) > 1:
            listing = "; ".join(f"{d}: {f}" for d, f in pairs)
            raise ValueError(
                "Experiments do not share a grouping factor, so they cannot be "
                f"compared across dates — {listing}. Aggregating them would put two "
                "different treatments on one axis. Bind the same "
                "`analysis.factors.group_by` in each experiment's config, or "
                "aggregate only the dates that agree."
            )

    for where, reason in sorted(declared_excluded.items()):
        _emit(progress_callback, f"Declared excluded (kept in the table, flagged): "
              f"{where} — {reason}")
    if declaration_stale:
        _emit(
            progress_callback,
            "Note: the growth tables of " + ", ".join(sorted(declaration_stale))
            + " were analysed under another excluded_positions declaration; the "
            "aggregate carries the current one. Re-run their analysis stages so "
            "each member's own outputs agree.",
        )

    if no_identity:
        logger.warning(
            "No cell_identity.json for %s: their identity columns come from the "
            "sample sheet as it reads now (blank where it binds nothing). Re-run "
            "growth_analysis there so the record matches their figures.",
            ", ".join(sorted(no_identity)),
        )
        _emit(
            progress_callback,
            "Note: " + ", ".join(sorted(no_identity)) + " predate the identity "
            "record (cell_identity.json); re-run growth_analysis there so the "
            "aggregate can say which strain is on which channel.",
        )

    # --- §8: columns a consumer expects, back-filled when no member had them
    if "cells_per_frame_median" not in table.columns:
        table["cells_per_frame_median"] = float("nan")
        logger.warning(
            "cells_per_frame_median missing from every member — the sparse-channel "
            "gate cannot run on these replicates; re-run growth_analysis."
        )
    if (
        "growth_rate_all_windows" not in table.columns
        and "growth_rate" in table.columns
    ):
        table["growth_rate_all_windows"] = float("nan")
        logger.warning("growth_rate_all_windows missing from inputs — added as NaN.")
        _emit(
            progress_callback,
            "Warning: growth_rate_all_windows missing from inputs — added as NaN.",
        )
    for column in (*BIOMASS_WEIGHTED_METRICS.values(), *CELL_NUMBER_COLUMNS):
        if column not in table.columns:
            table[column] = float("nan")
        absent = table[column].isna()
        lacking = sorted({str(v) for v in table.loc[absent, "date"]})
        if lacking and bool(absent.all()):
            _emit(
                progress_callback,
                f"Note: {column} absent from every member — re-run growth_analysis "
                "to populate it.",
            )
        elif lacking:
            logger.info(
                "%s missing for %s (members analysed before the column existed)",
                column,
                ", ".join(lacking),
            )

    # --- §10: write, then the side effects ----------------------------------
    _emit(progress_callback, f"Writing {len(table)} rows → {out_path}")
    save_csv_atomic(out_path, table, index=False)

    # The time course beside it; a stale one goes when no member has one.
    time_path = out_path.with_name(TIME_OUTPUT_FILENAME)
    time_rows = 0
    if time_frames:
        course = pd.concat(time_frames, ignore_index=True)
        # One type per column across members: a level is TEXT (the categorical
        # axis rule), and parquet refuses a column mixing str and float.
        for col in (LEVEL_COLUMN, AXIS_FACTOR_COLUMN, "split_label", "date",
                    "microscope", "cell_group", "time_source"):
            if col in course.columns:
                course[col] = course[col].astype("string")
        time_rows = len(course)
        _emit(progress_callback, f"Writing {time_rows} time-course rows → {time_path}")
        save_parquet_atomic(time_path, course)
    elif time_path.is_file():
        time_path.unlink()
    if no_time_course and time_frames:
        _emit(
            progress_callback,
            "Note: no growth_time_analysis output for "
            + ", ".join(sorted(no_time_course))
            + "; they are absent from the time course.",
        )
    for where, labels in sorted(growth_stale_splits.items()):
        _emit(
            progress_callback,
            f"Note: {where}: not in {out_path.name}: growth_data rows of splits "
            "splits.split_ranges does not declare (an earlier run's): "
            + ", ".join(labels) + "; they go when growth_analysis runs there again.",
        )
    if without_declared_rows:
        _emit(
            progress_callback,
            "Note: " + ", ".join(sorted(without_declared_rows)) + " left out: "
            "every growth row is of a split splits.split_ranges does not declare.",
        )
    for where, folders in sorted(time_stale_folders.items()):
        _emit(
            progress_callback,
            f"Note: {where}: not in the time course: growth_time_analysis "
            "output of splits splits.split_ranges does not declare (an earlier "
            "run's): " + ", ".join(folders) + ".",
        )

    interface_removed: str | None = None
    retired = out_path.parent / INTERFACE_OUTPUT_FILENAME
    if retired.is_file():
        try:
            retired.unlink()
        except OSError as exc:
            logger.warning("Could not remove the retired %s: %s", retired, exc)
        else:
            interface_removed = str(retired)
            _emit(
                progress_callback,
                f"Removed the retired {INTERFACE_OUTPUT_FILENAME}: interface rows "
                f"are now in {out_path.name} under `{SCOPE_COLUMN}`",
            )

    if home is not None:
        try:
            from friendchip.notebooks import install_notebook

            install_notebook("unified_explore.py", home)
        except Exception as exc:  # noqa: BLE001 - besteffort: the notebook is a convenience
            logger.debug("unified_explore.py not installed in %s: %s", home, exc)
        else:
            _emit(
                progress_callback, "Unified explorer notebook ready: unified_explore.py"
            )

    if study_root is not None:
        from friendchip.study import record_output

        record_output(
            study_root,
            out_path.name,
            [m for m in descriptors if m.date not in unreadable],
            output_path=out_path,
        )

    return {
        "replicates_found": len(candidates),
        "replicates_loaded": len(member_frames),
        "split_members": split_members,
        "splits_partial": splits_partial,
        "replicates_missing_cm": no_axis,
        "replicates_skipped": unreadable,
        "replicates_unanalysed": unanalysed,
        "study_skipped": study_skipped,
        "rows": len(table),
        "output_path": str(out_path),
        "scopes": sorted({str(v) for v in table[SCOPE_COLUMN].dropna().unique()}),
        "interface_removed": interface_removed,
        "declared_excluded": declared_excluded,
        "declaration_stale": sorted(declaration_stale),
        "time_rows": time_rows,
        "time_output_path": str(time_path) if time_rows else None,
        "replicates_without_time_course": sorted(no_time_course),
        "time_course_stale_splits": time_stale_folders,
        "growth_stale_splits": growth_stale_splits,
        "replicates_without_declared_rows": sorted(without_declared_rows),
    }
