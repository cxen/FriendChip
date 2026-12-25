from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from friendchip.config.adapters import source_directory


@dataclass(frozen=True)
class FieldDefinition:
    """One setting of a config section: its key, label, kind, default and help."""

    name: str
    label: str
    kind: str = "text"
    required: bool = False
    default: Any = None
    help_text: str = ""


@dataclass(frozen=True)
class SectionDefinition:
    """One section of the config: its key, title, description and settings."""

    name: str
    title: str
    description: str
    fields: tuple[FieldDefinition, ...] = ()


@dataclass(frozen=True)
class RequiredSetting:
    """A setting a stage cannot run without, by its dotted config key."""

    path: str
    label: str
    help_text: str = ""


SECTION_DEFINITIONS: dict[str, SectionDefinition] = {
    "general": SectionDefinition(
        "general",
        "General",
        "Experiment-wide settings shared by all analysis stages.",
        (
            FieldDefinition(
                "experiment_type",
                "Experiment type",
                default=None,
                help_text=(
                    "ProtAux, AuxProt, AuxAux or AuxAuxSwapped: which channel carries "
                    "which cell type. It sets colours and labels (purple = prototroph, "
                    "yellow = auxotroph). Read from Metadata.txt if absent."
                ),
            ),
        ),
    ),
    "experiment": SectionDefinition(
        "experiment",
        "Experiment",
        "Experiment identity and root data location.",
        (
            FieldDefinition("name", "Experiment name"),
            FieldDefinition("source_directory", "Source directory", required=True),
            FieldDefinition("notes", "Notes", kind="textarea"),
        ),
    ),
    "paths": SectionDefinition(
        "paths",
        "Paths",
        "Shared input/output path settings.",
        (
            FieldDefinition("source_directory", "Source directory", required=True),
            # tiff-root-exempt: the key default
            FieldDefinition("tiff_directory", "TIFF directory", default="Tiff"),
        ),
    ),
    "acquisition": SectionDefinition(
        "acquisition",
        "Acquisition",
        "Microscope acquisition settings reused by export and downstream stages.",
        (
            FieldDefinition("digitizer_bits", "Digitizer bits", required=True),
            FieldDefinition(
                "contrast_adjustment",
                "Apply contrast adjustment",
                kind="boolean",
                default=False,
            ),
        ),
    ),
    "positions": SectionDefinition(
        "positions",
        "Positions",
        "Selected positions and Mark-and-Find position/frame metadata.",
    ),
    "channels": SectionDefinition(
        "channels",
        "Channels",
        "Selected channels and channel aliases.",
    ),
    "splits": SectionDefinition(
        "splits",
        "Splits",
        "The frame ranges the analyses are run over, one per medium or phase.",
    ),
    "bio2tiff": SectionDefinition(
        "bio2tiff",
        "Bioimage TIFF Export",
        "Stage-specific microscopy container export settings.",
    ),
    "crop_stabilisation": SectionDefinition(
        "crop_stabilisation",
        "Crop/Stabilisation",
        "Per-position crop and stabilisation rectangles.",
    ),
    "movies": SectionDefinition("movies", "Movies", "Movie export settings."),
    "denoising": SectionDefinition("denoising", "Denoising", "Denoising settings."),
    "segmentation": SectionDefinition(
        "segmentation", "Segmentation", "Omnipose/Cellpose segmentation settings."
    ),
    "tracking": SectionDefinition("tracking", "Tracking", "Cell tracking settings."),
    "optical_flow": SectionDefinition(
        "optical_flow",
        "Optical Flow",
        "Side analysis: dense optical flow between consecutive frames. Disabled by default.",
        (
            FieldDefinition(
                "enabled",
                "Enable optical flow",
                kind="boolean",
                default=False,
                help_text="Run optical flow analysis. Off by default — enable only when needed.",
            ),
            FieldDefinition(
                "mask_types",
                "Mask types",
                default="binary",
                help_text="Comma-separated mask suffixes to process, e.g. binary, cp_masks.",
            ),
            FieldDefinition(
                "pairing_mode",
                "Pairing mode",
                default="paired",
                help_text="paired: flow on the channel's images; the mask sets the low-speed cut and the biomass averaged over. unpaired: flow on the masks.",
            ),
            FieldDefinition(
                "denoised_method",
                "Denoised method",
                help_text="Denoising method to read the images from in paired mode (e.g. wavelet). Leave blank to use raw TIFFs.",
            ),
            FieldDefinition(
                "save_visualizations",
                "Save visualizations",
                kind="boolean",
                default=True,
                help_text="Draw the per-frame diagnostic sheets and their movie. Off: the flow fields, tables and the two run-level figures are still written.",
            ),
        ),
    ),
    "accessory_masks": SectionDefinition(
        "accessory_masks", "Accessory Masks", "Accessory mask settings."
    ),
    "growth_analysis": SectionDefinition(
        "growth_analysis", "Growth Analysis", "Single-cell growth analysis settings."
    ),
    "growth_time_analysis": SectionDefinition(
        "growth_time_analysis",
        "Growth Over Time",
        "Growth-rate time-window analysis settings.",
    ),
    "growth_radius_analysis": SectionDefinition(
        "growth_radius_analysis",
        "Radius Correlation",
        "Partner-density radius correlation analysis settings.",
    ),
    "growth_of": SectionDefinition(
        "growth_of",
        "OF Growth Rates",
        "Side analysis: per-hour growth rates from optical flow data. Disabled by default.",
        (
            FieldDefinition(
                "enabled",
                "Enable OF growth rates",
                kind="boolean",
                default=False,
                help_text="Compute growth rates from optical flow output. Requires optical_flow to have been run.",
            ),
            FieldDefinition(
                "analysis_type",
                "Analysis type",
                default="multi",
                help_text="multi: the whole chamber plus column and band slices of it. single: the whole chamber alone, or the roi below.",
            ),
            FieldDefinition(
                "roi",
                "ROI [x, y, w, h]",
                help_text="Single-mode ROI as a JSON array, e.g. [50, 30, 400, 300]. Read in single mode only; blank or invalid = the field minus the margin.",
            ),
            FieldDefinition(
                "h_slices",
                "Horizontal slices",
                default=1,
                help_text="Columns across the chamber width (multi mode). Clamped to 1–10.",
            ),
            FieldDefinition(
                "v_slices",
                "Vertical slices",
                default=5,
                help_text="Bands along the chamber depth (multi mode). Clamped to 1–10.",
            ),
            FieldDefinition(
                "margin",
                "Margin (px)",
                default=30,
                help_text="Pixels left out at each edge of the field for the whole-chamber ROI (unless a single-mode roi is set) and the slices. Clamped to 0–200.",
            ),
            FieldDefinition(
                "flux_line_depth_frac",
                "Flux line depth",
                default=0.30,
                help_text="Where the flux line sits, as a fraction of the analysed ROI's height in from the chamber opening. 0 = the ROI's opening edge. Clamped to 0–0.45.",
            ),
            FieldDefinition(
                "frame_interval_seconds",
                "Frame interval (s)",
                help_text="Seconds between frames, to convert flow to growth rate in 1/h. Blank = growth_analysis.time_between_images_min × 60.",
            ),
        ),
    ),
    "lineage": SectionDefinition(
        "lineage",
        "Lineage",
        "Build cell lineages from STRACK tracking tables and write MIDAP-style HDF5 output.",
        (
            FieldDefinition(
                "skip_cell_props",
                "Skip cell property calculation",
                kind="boolean",
                default=False,
                help_text="Skip the per-cell measurements (area, centroid and the rest). The table is smaller, and every analysis that reads those columns refuses it.",
            ),
        ),
    ),
    "growth_movies": SectionDefinition(
        "growth_movies",
        "Growth Movies",
        "Render two-channel growth-rate movies from lineage HDF5 + updated tracking CSVs.",
        (
            FieldDefinition(
                "skip_movies",
                "Skip movie rendering",
                kind="boolean",
                default=False,
                help_text=(
                    "Skip MP4 rendering (the stage then has nothing to do; the summary "
                    "figures are growth_analysis's)."
                ),
            ),
        ),
    ),
    "growth_significance": SectionDefinition(
        "growth_significance",
        "Growth Significance",
        "Run ANOVA + Tukey HSD significance tests on aggregated growth data across the bound grouping factor.",
        (
            FieldDefinition(
                "metric",
                "Metric column",
                default="both",
                help_text="both (default: the signed growth_rate_all_windows, the headline, then the positive-only growth_rate), or one column name.",
            ),
            FieldDefinition(
                "alpha",
                "Alpha (significance level)",
                kind="text",
                default="0.05",
                help_text="Significance threshold for Tukey HSD (default: 0.05).",
            ),
        ),
    ),
    "single_cell_analysis": SectionDefinition(
        "single_cell_analysis",
        "Single-Cell Analysis",
        "Per-cell dose-response views (filamentation, division, heritability) from the lineage tables.",
        (
            FieldDefinition(
                "filament_percentile",
                "Filament percentile",
                kind="text",
                default="95.0",
                help_text="A cell is 'filamented' when its long-axis length exceeds this percentile of the zero-dose distribution.",
            ),
            FieldDefinition(
                "long_cell_threshold_um",
                "Long-cell threshold (µm)",
                kind="text",
                default="4.08",
                help_text="Absolute cell length above which the filamentation section counts a cell as long (default 4.08 µm).",
            ),
        ),
    ),
    "interaction_model": SectionDefinition(
        "interaction_model",
        "Interaction Model",
        "Analytic screened-diffusion cross-feeding model (Σ K0(d/ℓ_s) field + Monod growth fit) per strain × dose.",
        (
            FieldDefinition(
                "frame_stride",
                "Frame stride",
                kind="text",
                default="10",
                help_text="Pair donor/receiver cells every Nth frame (bounds the neighbour-query cost; 1 = every frame).",
            ),
            FieldDefinition(
                "screening_length_min_um",
                "ℓ_s min (µm)",
                kind="text",
                default="1.0",
                help_text="Lower bound of the screened-diffusion length ℓ_s grid-scan window.",
            ),
            FieldDefinition(
                "screening_length_max_um",
                "ℓ_s max (µm)",
                kind="text",
                default="50.0",
                help_text="Upper bound of the screened-diffusion length ℓ_s grid-scan window.",
            ),
        ),
    ),
    "lineage_selection": SectionDefinition(
        "lineage_selection",
        "Lineage Selection",
        "Chronological vs retrospective lineage-weighted phenotype distributions → selection strength + fitness landscape (Nozoe–Kussell–Wakamoto).",
        (
            FieldDefinition(
                "n_phenotype_bins",
                "Phenotype bins",
                kind="text",
                default="20",
                help_text="Histogram resolution for the chronological/retrospective distributions and the fitness landscape.",
            ),
            FieldDefinition(
                "min_tracks_per_group",
                "Min tracks / group",
                kind="text",
                default="50",
                help_text="A (channel, level) group with fewer in-window tracks than this is skipped.",
            ),
            FieldDefinition(
                "boundary_margin_um",
                "Boundary margin (µm)",
                kind="text",
                default="5.0",
                help_text="A cell this close to a frame edge is 'at the boundary'; the analysis stops the frame before a colony reaches it. At or below 0, no colony is analysed.",
            ),
        ),
    ),
    "notifications": SectionDefinition(
        "notifications",
        "Notifications",
        "Pipeline event notifications via Telegram, Discord or email.",
        (
            FieldDefinition(
                "backend",
                "Notification service",
                default="none",
                help_text=(
                    "Which service sends: 'telegram', 'discord', 'email', 'none', "
                    "or a list ('none' anywhere turns all off). Each keeps its own "
                    "credentials and switch."
                ),
            ),
            FieldDefinition(
                "telegram_enabled",
                "Enable Telegram notifications",
                kind="boolean",
                default=True,
                help_text="Send a Telegram message after each stage completes.",
            ),
            FieldDefinition(
                "telegram_chat_id",
                "Telegram chat ID",
                default=None,
                help_text=(
                    "Your Telegram chat ID (a number); blank reads the variable named "
                    "in 'Chat ID env var'. To find it, message your bot, then run "
                    "'friendchip notify discover'."
                ),
            ),
            FieldDefinition(
                "telegram_chat_id_env",
                "Chat ID env var",
                default="FRIENDCHIP_TELEGRAM_CHAT_ID",
                help_text=(
                    "Name of the environment variable holding your chat ID, used when "
                    "the chat ID above is blank. The ID is never written to config."
                ),
            ),
            FieldDefinition(
                "telegram_bot_token_env",
                "Bot token env var",
                default="FRIENDCHIP_TELEGRAM_TOKEN",
                help_text=(
                    "Name of the environment variable holding the bot API token. "
                    "The token is never stored in config."
                ),
            ),
            FieldDefinition(
                "telegram_topics",
                "Per-experiment forum topics",
                kind="boolean",
                default=True,
                help_text=(
                    "One forum topic per experiment. Works in a private chat with "
                    "topic mode on (BotFather Mini App), or in a supergroup with "
                    "Topics where the bot may 'Manage Topics'."
                ),
            ),
            FieldDefinition(
                "discord_enabled",
                "Enable Discord notifications",
                kind="boolean",
                default=False,
                help_text="Send a Discord message after each stage completes.",
            ),
            FieldDefinition(
                "discord_webhook_url",
                "Discord webhook URL",
                default=None,
                help_text=(
                    "The webhook URL itself, STORED IN PLAINTEXT in the config. Anyone "
                    "holding it can post, and it travels with every copy of the "
                    "experiment. Use the env var below instead."
                ),
            ),
            FieldDefinition(
                "discord_webhook_url_env",
                "Webhook URL env var",
                default="FRIENDCHIP_DISCORD_WEBHOOK",
                help_text=(
                    "Name of the environment variable holding the webhook URL, used "
                    "when the URL above is blank. The recommended route — the URL "
                    "never reaches the config file."
                ),
            ),
            FieldDefinition(
                "discord_threads",
                "Per-experiment forum threads",
                kind="boolean",
                default=True,
                help_text=(
                    "One forum post per experiment. The webhook must be on a FORUM or "
                    "MEDIA channel; on a text channel, messages go to the channel "
                    "itself."
                ),
            ),
        ),
    ),
    "outputs": SectionDefinition("outputs", "Outputs", "Shared output settings."),
}


GLOBAL_STAGE_REQUIREMENTS: tuple[RequiredSetting, ...] = (
    RequiredSetting(
        "paths.source_directory",
        "Experiment source directory",
        "Directory containing the source microscopy file and experiment outputs.",
    ),
)

STAGE_REQUIREMENTS: dict[str, tuple[RequiredSetting, ...]] = {
    "bio2tiff": (
        RequiredSetting("acquisition.digitizer_bits", "Digitizer bits"),
        RequiredSetting(
            "acquisition.contrast_adjustment",
            "Contrast adjustment setting",
            "Set to true or false explicitly so job runs do not guess.",
        ),
        RequiredSetting(
            "positions.mark_and_find_groups_selection",
            "Mark-and-Find position/frame selection",
        ),
    ),
    "crop": (
        RequiredSetting(
            "crop_stabilisation.positions",
            "Crop/stabilisation rectangles",
        ),
    ),
    "denoising": (
        RequiredSetting("positions.selected", "Selected positions"),
        RequiredSetting("channels.selected", "Selected channels"),
    ),
    "segmentation": (
        RequiredSetting("positions.selected", "Selected positions"),
        RequiredSetting("channels.selected", "Selected channels"),
    ),
    "tracking": (
        RequiredSetting("positions.selected", "Selected positions"),
        RequiredSetting("channels.selected", "Selected channels"),
    ),
    "lineage": (
        RequiredSetting("positions.selected", "Selected positions"),
        RequiredSetting("channels.selected", "Selected channels"),
    ),
}


def requirement_payload(requirement: RequiredSetting) -> dict[str, Any]:
    """One required setting as the webapp receives it.

    Args:
        requirement: The setting to describe.
    """
    return {
        "path": requirement.path,
        "label": requirement.label,
        "helpText": requirement.help_text,
    }


def stage_requirements(stage_name: str) -> tuple[RequiredSetting, ...]:
    """The settings a stage needs before it can run, the global ones first.

    Args:
        stage_name: A registered stage name, never a hyphenated spelling. A
            stage with no requirements of its own gets the global ones.
    """
    return GLOBAL_STAGE_REQUIREMENTS + STAGE_REQUIREMENTS.get(stage_name, ())


def config_value(config: Mapping[str, Any], dotted_path: str) -> Any:
    """The value a dotted key holds in ``config``, or ``None`` when any part of it is
    absent.

    ``paths.source_directory`` is read as the stages read it, so a setting reported as
    present is the one a run uses.

    Args:
        config: The experiment config.
        dotted_path: The key, such as ``tracking.max_distance``.
    """
    if dotted_path == "paths.source_directory":
        # Validation asks the resolver execution uses, so "is it set?" and
        # "where does the run go?" cannot disagree.
        return source_directory(config)

    value: Any = config
    for part in dotted_path.split("."):
        if not isinstance(value, Mapping):
            return None
        value = value.get(part)
    return value


def value_is_missing(value: Any) -> bool:
    """True for ``None`` and for an empty text, list or mapping; 0 and ``False`` are
    values.

    Args:
        value: The value a setting holds.
    """
    return value is None or value == "" or value == [] or value == {}


def missing_stage_requirements(
    config: Mapping[str, Any],
    stage_name: str,
) -> tuple[RequiredSetting, ...]:
    """The settings ``stage_name`` needs that ``config`` leaves empty.

    Args:
        config: The experiment config.
        stage_name: The stage asked about.
    """
    return tuple(
        requirement
        for requirement in stage_requirements(stage_name)
        if value_is_missing(config_value(config, requirement.path))
    )


def schema_payload() -> dict[str, Any]:
    """Every config section, and what each stage requires, as the webapp receives them."""
    sections: list[dict[str, Any]] = []
    for section in SECTION_DEFINITIONS.values():
        sections.append(
            {
                "name": section.name,
                "title": section.title,
                "description": section.description,
                "fields": [
                    {
                        "name": field.name,
                        "label": field.label,
                        "kind": field.kind,
                        "required": field.required,
                        "default": field.default,
                        "helpText": field.help_text,
                    }
                    for field in section.fields
                ],
            }
        )
    return {
        "sections": sections,
        "stageRequirements": {
            stage: [requirement_payload(requirement) for requirement in requirements]
            for stage, requirements in STAGE_REQUIREMENTS.items()
        },
        "globalStageRequirements": [
            requirement_payload(requirement)
            for requirement in GLOBAL_STAGE_REQUIREMENTS
        ],
    }


def section_statuses(config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """For each config section: its title, whether it holds anything, and which required
    settings are empty.

    Args:
        config: The experiment config.
    """
    statuses: dict[str, dict[str, Any]] = {}
    for name, definition in SECTION_DEFINITIONS.items():
        section = config.get(name)
        non_empty = isinstance(section, Mapping) and any(
            value not in ({}, [], "", None) for value in section.values()
        )
        missing_fields: list[str] = []
        if isinstance(section, Mapping):
            for field in definition.fields:
                if field.required and value_is_missing(section.get(field.name)):
                    missing_fields.append(field.name)
        else:
            missing_fields = [
                field.name for field in definition.fields if field.required
            ]
        statuses[name] = {
            "title": definition.title,
            "complete": non_empty and not missing_fields,
            "hasData": non_empty,
            "missing": missing_fields,
        }
    return statuses
