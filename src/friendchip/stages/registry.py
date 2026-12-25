from __future__ import annotations

import dataclasses
import importlib
import inspect
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from friendchip.config.adapters import source_directory
from friendchip.config.schema import (
    config_value,
    missing_stage_requirements,
    stage_requirements,
    value_is_missing,
)
from friendchip.config.store import PIPELINE_STAGE_ORDER
from friendchip.stages.base import (
    ConfigIssue,
    ProgressCallback,
    ResumePreview,
    Runner,
    StagePlan,
    StageResult,
    is_disabled,
    not_counted_note,
)
from friendchip.stages.reports import (
    REFUSED_BEFORE_WRITING,
    refused_before_writing_details,
    write_stage_checkpoint,
    write_stage_result,
    write_verification_result,
)

#: The `upstream_path` marker for "the experiment's TIFF root": a NAME, never
#: joined as written. `validate_stage` resolves it through `_tiff_root`, so a
#: custom `paths.tiff_directory` is the directory checked.
TIFF_UPSTREAM = "Tiff"  # tiff-root-exempt: a marker resolved by _tiff_root, not a path


@dataclass(frozen=True)
class StageDefinition:
    """What FriendChip knows of a stage without importing it: its title, config section,
    runner, environment, inputs and output folder.
    """

    name: str
    title: str
    section: str
    runner_module: str
    upstream_path: str | None = None
    #: Whether the stage attaches figures to its notification. Off by default: a
    #: stage's text message goes out alone. A stage that opts in attaches the
    #: figures its runner names in `details["notification_plots"]`, never its
    #: `key_plots`, which stay the full record in the report. Only growth_analysis
    #: opts in, with its headline figure, one per split (user: one
    #: reanalysis of a 3-split experiment sent 256 figures in 29 albums, most
    #: runners passing every PNG they wrote). data_quality was the first stage
    #: opted out, for its per-position montages (user, 2026-09-08).
    notify_plots: bool = False
    #: The pixi environment the stage runs in. `run_pipeline.sh`'s order
    #: (PIPELINE_STAGE_ORDER) names it too, and a test holds the two equal;
    #: `batch` and `describe` read it from here.
    env: str = ""
    #: Where the stage writes, relative to the experiment directory: ``PosNN`` /
    #: ``<Channel>`` / ``<scope>`` / ``<split>`` are placeholders and ``[…]`` is
    #: present only on a split experiment (on tracking, lineage and proximity, only on
    #: one an older version tracked split by split). Declared here so `describe` can
    #: say it without importing a runner; `OutputRootsMatchTheRunnersTests` holds every
    #: literal segment to a constant of the runner module.
    output_root: str = ""
    #: Whether every selected position needs its cropping AND stabilisation
    #: rectangles. Every stage after the export crops on the fly or reads the
    #: crop for depth; a missing pair used to mean a silent full-frame run,
    #: so `validate_stage` refuses it. Only bio2tiff opts out.
    requires_rois: bool = True
    #: The config key that selects this stage's positions when it is not
    #: ``positions.selected``. The CLI refuses ``--positions`` on such a stage, so
    #: a run that looks narrowed never exports everything under a narrowed report
    #: scope. Only bio2tiff sets it, as it exports the positions of the
    #: selected Mark-and-Find groups. Whether it should honour ``--positions``
    #: instead is the user's decision.
    positions_selected_by: str | None = None
    #: Split-bearing outputs the stage writes besides ``output_root``, spelled like
    #: it (``[<split>/]`` for a split folder, ``<split>`` in a file name).
    #: `split_output_roots` adds ``output_root`` itself when it holds a split.
    extra_split_roots: tuple[str, ...] = ()
    #: Whether `run_stage` also removes the flat files an unsplit run left beside
    #: ``output_root``'s split folders once splits are declared
    #: (`clear_unsplit_root_outputs`), matched against the runner's
    #: own ``_OUTPUT_GLOBS``, a ``_vs_cm`` dose name also under each factor of
    #: the sheet. Only for a stage whose run, with splits declared,
    #: writes nothing flat there: its splits come from the declared door and its
    #: globs name only its own files.
    clears_unsplit_root: bool = False

    def split_output_roots(self) -> tuple[str, ...]:
        """Every output root of this stage that holds one folder or file per split.

        What `run_stage` clears for a split ``splits.split_ranges`` no longer
        declares (`clear_undeclared_split_outputs`).
        """
        own = (self.output_root,) if "[<split>/]" in self.output_root else ()
        return own + self.extra_split_roots


STAGES: dict[str, StageDefinition] = {
    "bio2tiff": StageDefinition(
        "bio2tiff",
        "Bioimage TIFF Export",
        "bio2tiff",
        "friendchip.runners.bio2tiff",
        # tiff-root-exempt: the default layout, shown to the user, never joined
        output_root="Tiff/PosNN/<Channel>/",
        env="bioio",
        requires_rois=False,
        positions_selected_by="positions.mark_and_find_groups_selection",
    ),
    "denoising": StageDefinition(
        "denoising",
        "Denoising",
        "denoising",
        "friendchip.runners.denoising",
        upstream_path=TIFF_UPSTREAM,
        output_root="Denoised_images/<method>_<params>/PosNN/<Channel>/",
        env="bioio",
    ),
    "segmentation": StageDefinition(
        "segmentation",
        "Segmentation",
        "segmentation",
        "friendchip.runners.segmentation",
        upstream_path=TIFF_UPSTREAM,
        output_root="Segmentation_masks/PosNN/<Channel>/",
        env="omnipose",
    ),
    "tracking": StageDefinition(
        "tracking",
        "Tracking",
        "tracking",
        "friendchip.runners.tracking",
        upstream_path="Segmentation_masks",
        output_root="Tracking/PosNN/<Channel>/[<split>/]tracking_output/",
        env="tracking",
    ),
    "optical_flow": StageDefinition(
        "optical_flow",
        "Optical Flow",
        "optical_flow",
        "friendchip.runners.optical_flow",
        upstream_path="Segmentation_masks",
        output_root="Optical_flow_analysis/PosNN/<mask>_<pairing>/<Channel>/",
        env="bioio",
    ),
    "accessory_masks": StageDefinition(
        "accessory_masks",
        "Accessory Masks",
        "accessory_masks",
        "friendchip.runners.accessory_masks",
        upstream_path="Segmentation_masks",
        output_root="Segmentation_masks/PosNN/<Channel>/",
        env="omnipose",
    ),
    # Partner/own fraction per cell-frame at every distances_microns radius, from
    # masks + tracks alone. Its distances live in the Radius
    # Correlation section until the config cleanup gives
    # proximity its own.
    "proximity": StageDefinition(
        "proximity",
        "Proximity",
        "growth_radius_analysis",
        "friendchip.runners.proximity",
        upstream_path="Tracking",
        output_root="Tracking/PosNN/<Channel>/[<split>/]lineage/",
        env="bioio",
    ),
    "growth_analysis": StageDefinition(
        "growth_analysis",
        "Growth Analysis",
        "growth_analysis",
        "friendchip.runners.growth_analysis",
        upstream_path="Tracking",
        notify_plots=True,
        output_root="Growth_rates_analysis/<scope>/",
        env="bioio",
        extra_split_roots=(
            "Growth_rates_analysis/<scope>/plots/[<split>/]",
            "Growth_rates_analysis/<scope>/growth_data_<split>.csv",
        ),
    ),
    "growth_time_analysis": StageDefinition(
        "growth_time_analysis",
        "Growth Over Time",
        "growth_time_analysis",
        "friendchip.runners.growth_time_analysis",
        upstream_path="Tracking",
        output_root="Growth_rates_analysis/<scope>/time_analysis/[<split>/]",
        env="bioio",
        clears_unsplit_root=True,
    ),
    "growth_radius_analysis": StageDefinition(
        "growth_radius_analysis",
        "Radius Correlation",
        "growth_radius_analysis",
        "friendchip.runners.growth_radius_analysis",
        upstream_path="Tracking",
        output_root="Growth_rates_analysis/whole_chamber/radius_analysis/[<split>/]",
        env="bioio",
    ),
    "growth_of": StageDefinition(
        "growth_of",
        "OF Growth Rates",
        "growth_of",
        "friendchip.runners.growth_of",
        upstream_path="Optical_flow_analysis",
        output_root="Optical_flow_GR/PosNN/<mask>_<pairing>/<Channel>/[<split>/]",
        env="bioio",
    ),
    "lineage": StageDefinition(
        "lineage",
        "Lineage",
        "lineage",
        "friendchip.runners.lineage",
        upstream_path="Tracking",
        output_root="Tracking/PosNN/<Channel>/[<split>/]lineage/",
        env="tracking",
    ),
    "growth_movies": StageDefinition(
        "growth_movies",
        "Growth Movies",
        "growth_movies",
        "friendchip.runners.growth_movies",
        upstream_path="Tracking",
        output_root="Growth_rates_analysis/whole_chamber/movies/[<split>/]",
        env="bioio",
    ),
    "growth_radius_movies": StageDefinition(
        "growth_radius_movies",
        "Radius Movies",
        "growth_radius_movies",
        "friendchip.runners.growth_radius_movies",
        upstream_path="Growth_rates_analysis",
        output_root="Growth_rates_analysis/interface[_both]_<R>um/movies/[<split>/]",
        env="bioio",
    ),
    # Path-driven AND config-driven: the `friendchip growth-model` CLI still fits a
    # whole study from a path, while `run(config)` fits the one experiment. It is a
    # registry stage so it reaches `run_pipeline.sh`, `batch pipeline` and the SLURM
    # `final` case from GROWTH_ANALYSIS_STAGE_ORDER like every sibling — as a
    # CLI-private adapter it was in none of them and never ran on the rerun.
    "growth_model": StageDefinition(
        "growth_model",
        "Growth Model",
        "growth_model",
        "friendchip.runners.growth_model",
        upstream_path="Growth_rates_analysis",
        output_root="Growth_rates_analysis/<scope>/growth_model/[<split>/]",
        env="bioio",
    ),
    "growth_significance": StageDefinition(
        "growth_significance",
        "Growth Significance",
        "growth_significance",
        "friendchip.runners.growth_significance",
        upstream_path="Growth_rates_analysis",
        output_root="Growth_rates_analysis/<scope>/significance/[<split>/]",
        env="bioio",
    ),
    "single_cell_analysis": StageDefinition(
        "single_cell_analysis",
        "Single-Cell Analysis",
        "single_cell_analysis",
        "friendchip.runners.single_cell_analysis",
        upstream_path="Tracking",
        output_root="Growth_rates_analysis/<scope>/single_cell/[<split>/]",
        env="bioio",
    ),
    "growth_depth_analysis": StageDefinition(
        "growth_depth_analysis",
        "Depth Analysis",
        "growth_depth_analysis",
        "friendchip.runners.growth_depth_analysis",
        upstream_path="Tracking",
        output_root="Growth_rates_analysis/<scope>/depth_analysis/[<split>/]",
        env="bioio",
    ),
    "interaction_model": StageDefinition(
        "interaction_model",
        "Interaction Model",
        "interaction_model",
        "friendchip.runners.interaction_model",
        upstream_path="Tracking",
        output_root="Growth_rates_analysis/whole_chamber/interaction_model/[<split>/]",
        env="bioio",
        clears_unsplit_root=True,
    ),
    "data_quality": StageDefinition(
        "data_quality",
        "Data Quality",
        "data_quality",
        "friendchip.runners.data_quality",
        upstream_path="Tracking",
        output_root="Growth_rates_analysis/whole_chamber/data_quality/[<split>/]",
        env="bioio",
        # A run --positions narrowed writes here instead.
        extra_split_roots=(
            "Growth_rates_analysis/whole_chamber/data_quality_selected_positions/[<split>/]",
        ),
    ),
    "lineage_selection": StageDefinition(
        "lineage_selection",
        "Lineage Selection",
        "lineage_selection",
        "friendchip.runners.lineage_selection",
        upstream_path="Tracking",
        output_root="Growth_rates_analysis/whole_chamber/lineage_selection/[<split>/]",
        env="bioio",
        clears_unsplit_root=True,
    ),
}

#: `STAGES` is walked in the order a run takes the stages: the export and denoising,
#: which `run_pipeline.sh` leaves to the user, then `PIPELINE_STAGE_ORDER`. `plan`,
#: `validate`, `describe` and the command-line help list the stages in this order.
_RUN_POSITION = {stage: i for i, (_env, stage) in enumerate(PIPELINE_STAGE_ORDER)}
STAGES = dict(sorted(STAGES.items(), key=lambda item: _RUN_POSITION.get(item[0], -1)))

#: The stage aliases, each a subcommand the CLI builds from this table and a
#: word every other stage argument (``verify``, ``validate --stage``,
#: ``plan --stage``, ``batch``) reads as its stage. Nothing else is
#: accepted: a stage is spelled with underscores, and the hyphenated commands
#: that exist (``growth-model``, ...) are other tools.
ALIASES = {
    "segment": "segmentation",
    "track": "tracking",
}


def normalize_stage_name(name: str) -> str:
    """The registered stage a name or alias stands for.

    Args:
        name: A stage name as registered, or one of ``ALIASES``; anything else is
            returned unchanged (``get_stage`` then refuses it).
    """
    return ALIASES.get(name, name)


def get_stage(name: str) -> StageDefinition:
    """The definition of a stage, by its name or an accepted alias.

    Args:
        name: The stage name.

    Raises:
        KeyError: There is no such stage.
    """
    normalized = normalize_stage_name(name)
    try:
        return STAGES[normalized]
    except KeyError as exc:
        raise KeyError(f"Unknown stage: {name}") from exc


#: The stages the config can switch off, each with the switch that turns it on.
#: accessory_masks has none of its own: it is on when optical flow is and reads
#: its masks (`_helpers.accessory_masks_not_needed`).
SWITCHED_STAGES: dict[str, str] = {
    "optical_flow": "optical_flow.enabled",
    "growth_of": "growth_of.enabled",
    "accessory_masks": "optical_flow.enabled",
}


def stage_switched_off(config: Mapping[str, Any], stage_name: str) -> bool:
    """Whether the config switches *stage_name* off, so a run returns at once.

    The same reading the runner makes before any work; `validate_stage` asks it
    so a switched-off stage is never refused for the inputs it will not read. A
    switch that is not a JSON bool reads as on here, and the runner refuses it
    by name.

    Args:
        config: The experiment config.
        stage_name: A registered stage name.
    """
    if stage_name not in SWITCHED_STAGES:
        return False
    # Lazy and numpy-free, so `friendchip status` runs on a login node whose
    # numpy cannot import (the maintainers' test suite pins the import cost).
    from friendchip.runners._helpers import accessory_masks_not_needed, config_switch

    try:
        if stage_name == "accessory_masks":
            return accessory_masks_not_needed(config) is not None
        return not config_switch(config, SWITCHED_STAGES[stage_name])
    except ValueError:
        return False


def validate_stage(
    config: Mapping[str, Any],
    stage_name: str,
    *,
    check_upstream: bool = True,
) -> list[ConfigIssue]:
    """Everything that stops a stage from running with this config; an empty list when
    nothing does.

    Args:
        config: The experiment config.
        stage_name: The stage to check.
        check_upstream: Also require the folder the stage reads to exist.
    """
    stage = get_stage(stage_name)
    issues: list[ConfigIssue] = []
    source_dir_text = source_directory(config)
    if not source_dir_text:
        issues.append(
            ConfigIssue(
                stage.name,
                "Config is missing paths.source_directory.",
                path="paths.source_directory",
            )
        )
        return issues
    source_dir = Path(source_dir_text).expanduser()
    if not source_dir.exists():
        issues.append(
            ConfigIssue(
                stage.name,
                f"Source directory does not exist: {source_dir}",
                path="paths.source_directory",
            )
        )
    # A switched-off stage returns at once, rc=0: refusing it for a setting or
    # an upstream it will not read ended every pipeline run at growth_of when
    # optical flow was off. A quoted reporter switch is still refused.
    switched_off = stage_switched_off(config, stage.name)
    if not switched_off:
        for requirement in missing_stage_requirements(config, stage.name):
            issues.append(
                ConfigIssue(
                    stage.name,
                    f"Missing required setting: {requirement.path}",
                    path=requirement.path,
                )
            )

    issue = _reporter_switch_issue(config, stage.name)
    if issue is not None:
        issues.append(issue)
    if switched_off:
        return issues

    if stage.requires_rois and source_dir.exists():
        issue = _missing_rois_issue(config, stage.name, source_dir)
        if issue is not None:
            issues.append(issue)

    if check_upstream and stage.upstream_path:
        if stage.upstream_path == TIFF_UPSTREAM:
            # Lazy, like the ROI check: read-only commands keep their import
            # cost low (the maintainers' test suite pins it).
            from friendchip.runners._helpers.scope import _tiff_root

            upstream = _tiff_root(config, source_dir)
        else:
            upstream = source_dir / stage.upstream_path
        if not upstream.exists():
            issues.append(
                ConfigIssue(
                    stage.name,
                    f"Required upstream output is missing: {upstream}",
                    path=stage.upstream_path,
                )
            )
    return issues


def _reporter_switch_issue(
    config: Mapping[str, Any], stage_name: str
) -> ConfigIssue | None:
    """A quoted ``acquisition.fluorescence_is_expression`` or
    ``acquisition.nonfluorescent_strain``, refused by name.

    Every stage, because almost every runner reaches the switch through its
    channel scope (`_resolve_channels`), and a raise from there would name no
    stage. Refused here, rc=1 before any runner starts. Imported
    lazily, like the ROI check.
    """
    from friendchip.runners._helpers.scope import (
        fluorescence_is_expression,
        nonfluorescent_strain,
    )

    for read, path in (
        (fluorescence_is_expression, "acquisition.fluorescence_is_expression"),
        (nonfluorescent_strain, "acquisition.nonfluorescent_strain"),
    ):
        try:
            read(config)
        except ValueError as exc:
            return ConfigIssue(stage_name, str(exc), path=path)
    return None


def _missing_rois_issue(
    config: Mapping[str, Any], stage_name: str, source_dir: Path
) -> ConfigIssue | None:
    """Name every selected position without both rectangles.

    Exempt: the legacy pre-cropped tree, whose frames need no rectangle.
    Imported lazily: the read-only commands keep their import cost low (the
    maintainers' test suite pins it).
    """
    from friendchip.runners._helpers.scope import (
        positions_without_rois,
        uses_legacy_cropped_tree,
    )

    if uses_legacy_cropped_tree(config, source_dir):
        return None
    missing = positions_without_rois(config)
    if not missing:
        return None
    # "Missing required setting" on purpose: the webapp sidebar reads that prefix
    # as not-yet-configured (`_NOT_YET_ISSUE`, app.js), which a fresh experiment
    # with no rectangles drawn is; `validate` and `run_stage` still refuse.
    return ConfigIssue(
        stage_name,
        "Missing required setting: crop_stabilisation.positions: "
        f"{len(missing)} selected position(s) have no cropping and/or stabilisation "
        f"rectangle: {', '.join(missing)}. Draw or Import them in the webapp's "
        "Crop/Stab tab, or deselect the positions.",
        path="crop_stabilisation.positions",
    )


def stage_statuses(config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """For each stage: its title, whether its required settings are filled in, and which
    are not.

    Args:
        config: The experiment config.
    """
    statuses: dict[str, dict[str, Any]] = {}
    for name, stage in STAGES.items():
        missing = missing_stage_requirements(config, name)
        section = config.get(stage.section)
        has_section_data = isinstance(section, Mapping) and any(
            value not in ({}, [], "", None) for value in section.values()
        )
        has_required_data = any(
            not value_is_missing(config_value(config, requirement.path))
            for requirement in stage_requirements(name)
        )
        statuses[name] = {
            "title": stage.title,
            "complete": not missing,
            "hasData": has_section_data or has_required_data,
            "missing": [requirement.path for requirement in missing],
        }
    return statuses


def _stage_resumes_work(runner_module: str) -> bool:
    """Does this stage skip work that is already complete?

    Reads the runner's own ``RESUMES_WORK`` declaration. Importing the module is
    cheap here (``plan`` does no work) and the alternative — inferring from source
    — is what got this wrong before: ``tracking`` resumes through a LOCAL
    ``_split_is_complete``, so a grep for the shared ``job_is_complete`` reported it
    as having no resume support at all.

    A runner that cannot be imported (a stage whose env is not the current one —
    segmentation lives in ``omnipose``, tracking in ``tracking``) reports False
    rather than raising: ``plan`` must answer from any environment, and
    under-reporting is the safe direction. It is only ever a display value.
    """
    try:
        module = importlib.import_module(runner_module)
    except Exception:  # noqa: BLE001 - probe: plan runs outside the stage's own env
        return False
    return bool(getattr(module, "RESUMES_WORK", False))


def _stage_resume_preview(
    runner_module: str, config: Mapping[str, Any], *, expensive: bool = False
) -> ResumePreview | None:
    """The NUMBERS behind ``RESUMES_WORK``, when the runner can produce them.

    ``None`` means this runner exposes no ``preview_resume`` yet — a different
    fact from "nothing to skip", and reported as such rather than as zeros. Such a runner may expose ``config_refusal(config)``
    instead, why its run would refuse the config: that is the note. Same import caveat as ``_stage_resumes_work``: ``plan``
    must answer from any environment, so a runner whose env is not the current
    one simply has no numbers.

    A preview that RAISES is also None with the reason attached, never a partial
    count: half a tally is the status-record lie this whole feature is built to
    avoid.
    """
    try:
        module = importlib.import_module(runner_module)
    except Exception:  # noqa: BLE001 - probe: plan runs outside the stage's own env
        return None
    preview = getattr(module, "preview_resume", None)
    if preview is None:
        refuses = getattr(module, "config_refusal", None)
        refusal = refuses(config) if refuses is not None else None
        if refusal is None:
            return None
        stage = runner_module.rsplit(".", 1)[-1]
        return ResumePreview(stage, note=f"{stage} would refuse to run: {refusal}")
    # An EXPENSIVE preview is one whose answer costs a data read rather than a
    # directory walk, and it is opt-in. Today only `bio2tiff` is gated whole: its
    # count opens each raw file's header (78 s on a 20-position experiment, its
    # own `PREVIEW_COST`). A `plan` that takes minutes by default is a
    # worse tool than one that answers in a second and says what it left out,
    # which is what the note below does — the count is never silently absent. A
    # gated runner names its own cost; the fallback claims no measurement.
    if getattr(module, "PREVIEW_IS_EXPENSIVE", False) and not expensive:
        cost = getattr(
            module,
            "PREVIEW_COST",
            "counting this stage reads its input data rather than a directory listing",
        )
        return ResumePreview(
            runner_module.rsplit(".", 1)[-1], note=not_counted_note(cost)
        )
    # A preview whose cost depends on what is on disk takes the flag itself and
    # gates only the experiments where its count would read data (growth_analysis
    # without `Tiff/_frame_times.json` opens the raw files).
    try:
        kwargs = (
            {"count_expensive": expensive}
            if "count_expensive" in inspect.signature(preview).parameters
            else {}
        )
        result = preview(config, **kwargs)
    except Exception as exc:  # noqa: BLE001 - besteffort: plan must not fail on a count
        return ResumePreview(
            getattr(module, "__name__", runner_module).rsplit(".", 1)[-1],
            note=f"could not be counted: {exc}",
        )
    return result if isinstance(result, ResumePreview) else None


def plan_stage(
    config: Mapping[str, Any],
    stage_name: str,
    *,
    count: bool = True,
    count_expensive: bool = False,
) -> StagePlan:
    """One stage's plan. ``count=False`` skips the resume SKIP/REDO tally.

    The tally is the expensive half — it asks each stage's own resume decision
    about every job it would dispatch, which stats that stage's input tree. On a
    local experiment that is milliseconds; over SMB it is the same directory
    walk the stage itself pays at start-up. `plan --no-count` exists so the
    cheap answer stays available.

    Args:
        config: The experiment config; validated for the stage, and its
            ``source_directory`` named in the plan. Nothing is run or written.
        stage_name: A registered stage name or alias (``segment``, ``track``);
            an unknown one, a hyphenated spelling included, raises ``KeyError``.
        count: Ask the runner's ``preview_resume`` how many jobs it would skip or
            redo; ``False`` leaves ``resume_preview`` as ``None``.
        count_expensive: Also count a stage whose preview has to read data (``plan
            --count-all``). Otherwise it gets a "not counted" note.
    """
    stage = get_stage(stage_name)
    source_dir_text = source_directory(config)
    source_dir = Path(source_dir_text).expanduser() if source_dir_text else None
    command = ("friendchip", stage.name, "--config", "<config>")
    checks = tuple(issue.message for issue in validate_stage(config, stage.name))
    return StagePlan(
        stage=stage.name,
        title=stage.title,
        source_directory=source_dir,
        runner_module=stage.runner_module,
        checks=checks,
        command=command,
        resumes_work=_stage_resumes_work(stage.runner_module),
        resume_preview=(
            _stage_resume_preview(
                stage.runner_module, config, expensive=count_expensive
            )
            if count
            else None
        ),
    )


def run_stage(
    config: Mapping[str, Any],
    stage_name: str,
    *,
    test: bool = False,
    progress_callback: ProgressCallback | None = None,
) -> StageResult:
    """Run one stage: check the config, call its runner, record the result and notify.

    A config the stage cannot use is refused before the runner is loaded. After a
    successful real run, outputs of splits the config no longer declares are removed.

    Args:
        config: The experiment config.
        stage_name: The stage to run.
        test: Run the reduced test, whose outputs go under ``Verifications/`` and
            which leaves no report.
        progress_callback: Called with each progress message.
    """
    # [INV-22] Forget the previous stage's grouping axis. `reanalyse` runs all
    # stages in ONE process, so a leaked axis would police the wrong stage's
    # figures — a guard that is wrong is worse than one that is absent. A runner
    # that plots per level re-declares it via set_active_axis().
    from friendchip.runners._helpers.plotting import clear_active_axis
    from friendchip.runners._helpers.scope import forget_sheet_narrowing

    clear_active_axis()
    # Same reason: each stage's log states its own sheet-declared channel skip
    # once, instead of only the first stage of a `reanalyse`.
    forget_sheet_narrowing()
    stage = get_stage(stage_name)
    # What a refusal may say of the report it replaces, read before the start
    # record below replaces it: empty when the refusal would hide an earlier
    # failed or killed run.
    refusal_details = {} if test else refused_before_writing_details(config, stage.name)
    issues = validate_stage(config, stage.name)
    if issues:
        # Refused before the runner is imported: nothing was written, removed or
        # moved. The report says so unless that would hide an earlier failure,
        # so `friendchip status` neither calls the readers built on missing
        # input nor dates the outputs at the refusal, as for the export's own
        # refusals.
        result = StageResult(
            stage.name,
            1,
            "\n".join(issue.message for issue in issues),
            refusal_details,
        )
        if not test:
            write_stage_result(config, result, checkpoint="failed")
        return result
    # Test mode writes NO stage record — not the "started" line, not the result, and
    # not a `--positions` shard. Its outputs go to Verifications/ ([INV-24]), so a
    # record vouching for a position from a 10-frame test render is exactly the
    # status-record lie [INV-21] bans: measured 2026-09-06, a `--test --positions
    # Pos01` shard read `partial … 19 produced NO report` over a verified full run
    # for a day. The movies side tool made the same decision first.
    if not test:
        write_stage_checkpoint(config, stage.name, "started", message="Stage started.")
    # Pre-create the per-experiment Telegram topic now, while the box is calm,
    # rather than letting the end-of-stage notification create it under load
    # (where the create request can time out → silent General-thread fallback).
    # Never raises; once cached, notify_stage_result reuses it with no network call.
    from friendchip.notify import ensure_experiment_topic

    ensure_experiment_topic(config)
    module = importlib.import_module(stage.runner_module)
    # Every runner module satisfies the Runner protocol (a module-level run() with the
    # canonical signature); the cast lets the type checker verify the call without
    # runtime signature introspection. progress_callback is part of the contract so it
    # is passed unconditionally, and run() returns a StageResult by contract — hence no
    # int|None return-tolerance shim.
    runner = cast("Runner", module)
    result = runner.run(config, test=test, progress_callback=progress_callback)
    if not test and not refusal_details and REFUSED_BEFORE_WRITING in result.details:
        # The runner's own refusal (an export with no raw file) over a run that
        # failed or never finished: the outputs may be what that run
        # left, so the report does not call them untouched and their readers stay
        # named.
        result = dataclasses.replace(
            result,
            details={
                key: value
                for key, value in result.details.items()
                if key not in (REFUSED_BEFORE_WRITING, "outputs_changed")
            },
        )
    from friendchip.notify import notify_stage_result

    # The runner's notification set, never `key_plots`: a stage that opts in names
    # exactly what goes to the phone, and one that names nothing sends text alone.
    _raw_plots = (
        result.details.get("notification_plots")
        if stage.notify_plots and isinstance(result.details, Mapping)
        else None
    )
    from friendchip.runners._helpers.plotting import figure_is_uninformative
    from friendchip.runners._helpers.scope import logger

    _all_plots = [Path(p) for p in (_raw_plots or []) if isinstance(p, str)]
    # A figure the runner stamped as carrying no result (a placeholder, a refused
    # fit, a zero line) stays on disk and in the report, but not on the phone.
    _plot_paths = [p for p in _all_plots if figure_is_uninformative(p) is None]
    if len(_plot_paths) != len(_all_plots):
        logger.info(
            "%s: %d of %d figure(s) marked uninformative — not attached to the notification",
            stage.name,
            len(_all_plots) - len(_plot_paths),
            len(_all_plots),
        )
    if (
        not test
        and result.return_code == 0
        and not is_disabled(result.details)
        and stage.split_output_roots()
    ):
        # A split removed from the config leaves its folders in every scope and its
        # per-split table, which readers that glob the tables still read.
        # Cleared after a successful real run only: a switched-off stage ran
        # nothing and deletes nothing.
        from friendchip.runners._helpers.scope import clear_undeclared_split_outputs

        removed = clear_undeclared_split_outputs(config, stage.split_output_roots())
        if removed:
            result = dataclasses.replace(
                result,
                message=(
                    f"{result.message.rstrip()} Removed {len(removed)} output "
                    "folder(s) or table(s) of splits splits.split_ranges no longer "
                    "declares."
                ).strip(),
                details={
                    **dict(result.details or {}),
                    "undeclared_split_outputs_removed": [str(p) for p in removed],
                },
            )
        if stage.clears_unsplit_root:
            # The unsplit run's flat files beside the split folders,
            # matched against the runner's own declaration of what it writes.
            from friendchip.runners._helpers.scope import clear_unsplit_root_outputs

            flat = clear_unsplit_root_outputs(
                config,
                stage.output_root,
                getattr(module, "_OUTPUT_GLOBS", ()),
            )
            if flat:
                result = dataclasses.replace(
                    result,
                    message=(
                        f"{result.message.rstrip()} Removed {len(flat)} file(s) "
                        "the unsplit run left from before splits were declared."
                    ).strip(),
                    details={
                        **dict(result.details or {}),
                        "unsplit_root_outputs_removed": [str(p) for p in flat],
                    },
                )
    notify_stage_result(config, result, plot_paths=_plot_paths)
    if not test:
        write_stage_result(config, result)
    return result


# The keys a verifier lists its stale records under: outputs whose own record
# (a manifest beside them) disagrees with disk or with the current settings.
_STALE_KEYS = ("stale", "stale_jobs", "stale_records", "stale_record")


def _stale_reasons(result_dict: Mapping[str, Any]) -> list[str]:
    """Every stale reason a verifier reported, in key order.

    A string (one runner joins its per-scope reasons) counts as one reason.
    """
    return _listed(result_dict, _STALE_KEYS)


# The keys a verifier lists its missing and its empty output files under:
# accessory_masks spells both after the masks it checks.
_MISSING_KEYS = ("missing_files", "missing", "missing_binary_masks")
_EMPTY_KEYS = ("empty_files", "empty_binary_masks")


def _listed(result_dict: Mapping[str, Any], keys: Sequence[str]) -> list[str]:
    """Every entry a verifier listed under ``keys``, in key order.

    A string counts as one entry.

    Args:
        result_dict: The verdict a runner's verify function returned.
        keys: The keys to read; an absent or empty one contributes nothing.
    """
    entries: list[str] = []
    for key in keys:
        value = result_dict.get(key)
        if not value:
            continue
        if isinstance(value, str):
            entries.append(value)
        else:
            entries.extend(str(v) for v in value)
    return entries


# What a failed verdict says besides its complaints. Anything else non-empty is
# read as one, so a key not listed here keeps the failure on record.
_NOT_A_COMPLAINT = frozenset(
    {
        "found",
        "growth_data_files",
        "positions_in_csv",
        "scopes",
        "metrics",
        "channels",
        "analysis_dir",
        "expected_from",
        "expected_outputs",
        "note",
        "reason",
        "not_applicable",
        "partial_derivations",
        "unreadable_sources",
    }
)


def _only_config_refusals(
    result_dict: Mapping[str, Any], raised: Sequence[str]
) -> list[str]:
    """The config refusals that are ALL a failed verdict complains of, else ``[]``.

    Such a verdict judged no output: the verifier stopped at a config value the
    stage refuses, or could not read its own settings to compare the records
    with. One other complaint (a missing file, a stale record, a position refused
    for its rectangles) and it did judge.

    Args:
        result_dict: The verdict a runner's verify function returned.
        raised: The refusals raised while it ran (`recorded_config_refusals`). A
            verdict quotes one as it is, or after a label: ``<split>: <refusal>``.
            A label holding ``"; "`` is another reason joined before it, read
            as a verdict on the outputs.
    """

    def quotes(complaint: str, refusal: str) -> bool:
        label = complaint.removesuffix(f": {refusal}")
        return complaint == refusal or (label != complaint and "; " not in label)

    complaints = _listed(
        result_dict,
        [
            key
            for key, value in result_dict.items()
            if key not in _NOT_A_COMPLAINT
            and isinstance(value, (str, list, tuple, set, dict))
        ],
    )
    quoted: list[str] = []
    for complaint in complaints:
        refusal = next((r for r in raised if quotes(complaint, r)), None)
        if refusal is None:
            return []
        if refusal not in quoted:
            quoted.append(refusal)
    return quoted


def _not_judged(stage_name: str, refusals: Sequence[str]) -> StageResult:
    """The result of a verification the config refused: rc=1, and no report.

    It says nothing about the run, whose report stays as it was.
    ``details.config_refused`` is how a caller tells it from a failed one.
    """
    return StageResult(
        stage_name,
        1,
        f"Verification not done — the config is refused: "
        f"{'; '.join(r.rstrip('. ') for r in refusals)}. No output was judged, and "
        "the stage's report was left as it was.",
        {"config_refused": list(refusals)},
    )


def _failure_message(result_dict: Mapping[str, Any]) -> str:
    """The message of a failed verification, naming every reason it gave.

    Missing or empty files are counted, stale records counted with the first
    reason quoted, the verdict's ``error`` quoted as written, and refused jobs counted with the first quoted unless the error
    already quotes it: a failure carried only by one of these
    never reads as "0 expected output file(s) missing or empty". An error or a
    refusal carries no re-run hint, because some (an unset source directory, a
    turned image with no crop) are not cured by one.

    Args:
        result_dict: The verdict a runner's verify function returned.
    """
    missing = _listed(result_dict, _MISSING_KEYS) + _listed(result_dict, _EMPTY_KEYS)
    stale = _stale_reasons(result_dict)
    errors = [e.rstrip(". ") for e in _listed(result_dict, ("error",))]
    owed = _listed(result_dict, ("figures_not_drawn",))
    refused = _listed(result_dict, ("refused",))
    parts = []
    if missing:
        parts.append(f"{len(missing)} expected output file(s) missing or empty")
    if stale:
        parts.append(
            f"{len(stale)} output set(s) stale, first: {stale[0]} — re-run the stage"
        )
    if errors:
        parts.append(f"error: {'; '.join(errors)}")
    # Segmentation and denoising also say their refusals in ``error``.
    if refused and not any(refused[0].rstrip(". ") in e for e in errors):
        parts.append(f"{len(refused)} job(s) refused, first: {refused[0]}")
    if owed:
        parts.append(
            f"{len(owed)} job(s) with figures not drawn, first: {owed[0]} "
            "— re-run the stage"
        )
    if not parts:
        parts.append(
            "the verifier named no missing file, stale record, refusal or "
            "error (see details.verification)"
        )
    return f"Verification failed — {'; '.join(parts)}."


def verify_stage(
    config: Mapping[str, Any],
    stage_name: str,
    *,
    test: bool = False,
) -> StageResult:
    """Call the stage's verify function and update the checkpoint without re-running.

    Args:
        config: The experiment config, passed to the runner's ``verify_outputs``
            (or ``verify_<stage>_outputs``); the stage report is written under its
            ``source_directory``.
        stage_name: A registered stage name. A stage whose runner has no verify
            function returns rc=2 without writing anything.
        test: Check test-mode outputs, where the runner's verify function takes
            ``test=``. No report is then written, nor when the config itself is refused
            (rc=1).
    """
    stage = get_stage(stage_name)
    module = importlib.import_module(stage.runner_module)

    # Runners with complex verify signatures expose a thin verify_outputs(config) wrapper.
    # Runners whose existing verify_*_outputs already takes (config, *, test=) match by name.
    verify_fn = getattr(module, "verify_outputs", None)
    if verify_fn is None:
        verify_fn = getattr(module, f"verify_{stage.name}_outputs", None)
    if verify_fn is None:
        return StageResult(
            stage_name,
            2,
            f"Stage '{stage_name}' does not support output verification. "
            "Run the stage normally to re-generate outputs.",
        )
    # A verifier resolves the channel scope as its run does, so a quoted reporter
    # switch is refused here, as `run_stage` refuses it, rather than raised out of
    # the runner; nothing is written.
    issue = _reporter_switch_issue(config, stage.name)
    if issue is not None:
        return _not_judged(stage_name, [issue.message])

    # Every other config refusal comes out of the verifier: raised, or caught
    # there and returned among the verdict's complaints. Either way no output was
    # judged, so the run's report is left alone: written as a failed
    # verification, it turned a good run's record into a failed one.
    from friendchip.runners._helpers.scope import (
        ConfigRefusedError,
        recorded_config_refusals,
    )

    sig = inspect.signature(verify_fn)
    with recorded_config_refusals() as raised:
        try:
            if "test" in sig.parameters:
                result_dict = verify_fn(config, test=test)
            else:
                result_dict = verify_fn(config)
        except ConfigRefusedError as exc:
            return _not_judged(stage_name, [str(exc)])

    ok = bool(result_dict.get("ok") or result_dict.get("complete", False))
    if not ok and (refusals := _only_config_refusals(result_dict, raised)):
        return _not_judged(stage_name, refusals)

    if ok:
        n = len(result_dict.get("found", [])) or result_dict.get("verified_files", 0)
        message = f"Verification passed — {n} output file(s) present and non-empty."
        if result_dict.get("skipped") is True and not n:
            # The run's own rc=0 skip (a declared monoculture, no channel to
            # denoise) writes nothing, so nothing is owed.
            reason = result_dict.get("reason") or result_dict.get("skipped_reason")
            message = "Verification passed — nothing to verify" + (
                f" ({str(reason).replace('_', ' ')})." if reason else "."
            )
        # Figures a verifier names without failing on them (given up after a
        # redraw, or drawn again by every run) are still said, with the first.
        named = _listed(result_dict, ("figures_given_up", "figures_not_drawn"))
        if named:
            message += (
                f" {len(named)} job(s) with figures not drawn, first: {named[0]} "
                "(see details.verification)."
            )
    else:
        message = _failure_message(result_dict)

    stage_result = StageResult(
        stage_name,
        0 if ok else 1,
        message,
        {"verification": result_dict},
    )
    # Same rule as run_stage: a --test verification describes the
    # Verifications/ outputs, so it must not replace the production record
    # `status` and `batch` read. A real one keeps what the run that
    # made the outputs recorded: when it ran and which process ran it, whatever
    # that run's outcome; its declaration and coupled-gate
    # details when it succeeded, or when the report is a skip, which
    # failed verifications do not end. With no whole-stage report
    # it names a producer only when every shard agrees on one.
    if not test:
        write_verification_result(config, stage_result)
    return stage_result
