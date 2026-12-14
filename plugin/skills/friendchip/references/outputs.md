# Where each stage writes

`friendchip describe --json` is the authoritative list: each stage's `output_root`, and the
layout block. This page adds what that cannot say: the files worth opening and what their
columns mean. Where the two disagree, `describe` is right and this page is stale.

Paths are relative to the experiment directory. `<scope>` is `whole_chamber`, `interface_<R>um` or
`interface_both_<R>um`; `[<split>/]` is present only for a split experiment. Every growth-analysis
filename also ends `_<scope>[_<split>]`.

## Image processing

| Stage | Output |
|---|---|
| bio2tiff | `Tiff/PosNN/<Channel>/` + `Tiff/_bio2tiff_export.json`, `Tiff/_frame_times.json` (each frame's acquisition time) |
| crop / stab | applied on the fly. Only sidecars in `Tiff/PosNN/meta/`, never a cropped stack |
| denoising | `Denoised_images/<method>_<params>/PosNN/<Channel>/` |
| segmentation | `Segmentation_masks/PosNN/<Channel>/` (+ `identity_frames.json`, `identity_confidence.json` beside derived channels) |
| tracking | `Tracking/PosNN/<Channel>/[split/]tracking_output/` |
| lineage | `Tracking/PosNN/<Channel>/[split/]lineage/` (`track_output_strack.csv`, `tracking_strack.h5`, `segmentations_strack.h5`) |
| proximity | `…/lineage/proximity_strack.csv`: partner and own-strain fraction per cell-frame at each distance (default 5/10/15 µm), row-aligned with `track_output_strack.csv` |

## Growth analyses — `Growth_rates_analysis/`

| Analysis | Output | Scopes |
|---|---|---|
| growth_analysis | `<scope>/growth_data.csv` + `<scope>/plots/` (summary figures, per-position rate histograms); `growth_scopes.json`, `factors.csv`, `cm_concentrations.csv` at the root | all |
| growth_time_analysis | `<scope>/time_analysis/[<split>/]` | all |
| growth_significance | `<scope>/significance/[<split>/]` (ANOVA, Tukey, CLD, Kruskal–Wallis + Dunn) | all |
| growth_depth_analysis | `<scope>/depth_analysis/[<split>/]` (growth vs distance from the chamber opening); whole chamber also `depth_time_map*.png` / `depth_time_map.csv` at the root: depth against time per group (growth, and each reporter minus each background in expression mode), with data_quality's steady-state bars; `depth_time_edges*.csv` / `depth_time_edges_<channel>.png`: per frame, where growth halves against the mouth band (censored when it never does) and each reporter's peak depth, with each split's steady-state depth. A reporter map shows protein held, not current expression | all |
| growth_model | `<scope>/growth_model/[<split>/]`: the Greulich dose-response fit (IC50, MIC, each with a `status` and 95% CIs) beside the normalised growth-rate figures that are its input. Fits only a numeric, varying `analysis.factors.dose`, and only the splits `analysis.factors.dose_splits` names (empty or absent: every split); a split outside it gets the figures without a fit. With no usable dose the stage skips at rc=0, writes nothing and removes an earlier run's fits and figures there | all |
| growth_radius_analysis | `whole_chamber/radius_analysis/[<split>/]`: correlation-vs-radius sweep (incl. annulus), interaction-range (peak radius) table, `distance/manual_<R>um/` bundles | whole chamber |
| partner effect | `whole_chamber/radius_analysis/partner_effect_<R>um_whole_chamber.csv`: growth ~ partner + own + depth | whole chamber |
| interaction_model | `whole_chamber/interaction_model/[<split>/]` (ℓ_s) | whole chamber |
| single_cell_analysis | `whole_chamber/single_cell/[<split>/]` (filamentation, division rates with validation, heritability, size homeostasis, lag) | whole chamber |
| data_quality | `whole_chamber/data_quality/[<split>/]`, each split's own `data_quality_verdict_<split>.json` inside its directory; `data_quality_verdict.json`, the verdict readers trust (every split under `per_split`), sits in `whole_chamber/data_quality/` itself, with the advisory `medium_switch` (candidate switch frames, checked against the declared ones) and `steady_state` (steady / settling / transition / drifting intervals per depth-time panel, and each declared window's frames not steady) blocks, which `friendchip status` prints as lines; pointers set by eye, never a gate | whole chamber |
| lineage_selection | `whole_chamber/lineage_selection/[<split>/]` | whole chamber |
| growth_movies | `whole_chamber/movies/[<split>/]` | whole chamber |
| growth_radius_movies | `interface_both_<R>um/movies/[<split>/]` and, for a donor/receiver pair, `interface_<R>um/movies/[<split>/]`: interface cells coloured by growth, the rest in a faint tint of their strain's colour | interface |

## Columns worth knowing in `growth_data.csv`

- `growth_rate` (positive windows only) and the `…_all_windows` variants: the per-window ln(area)
  slope in **h⁻¹, natural log**. A tool that reports log₂ rates differs by exactly a factor of
  ln 2. Convert before comparing.
- `growth_rate_biomass_weighted_*`: a cross-check beside the reported rate, never a replacement.
- `growth_rate_cell_number_all_windows`: d ln N/dt without division calls, whole chamber only.
- `shared_disturbance_window_share`: the share of the row's windows that hold a frame where at least
  half of the positions jumped at once; `growth_rate_without_shared_disturbance` and
  `growth_rate_all_windows_without_shared_disturbance` are the two rates without those windows, a
  check beside the headline. 0 does not rule out a jolt in that chamber alone; NaN: not assessed.
- `cells_per_frame_median`: a position × channel below `growth_analysis.min_cells_per_frame`
  (default 20) is too sparse to be a replicate and is left out of every per-level statistic.
- `declared_excluded` / `declared_exclusion_reason`: a position the user excluded
  (`growth_analysis.excluded_positions`). Its rows stay; level statistics leave it out.
- `interface_kept_share` (interface scopes): the share of the channel's windows the interface cut
  kept.

## Cross-experiment

| Command | Output |
|---|---|
| `aggregate --study <dir>` | one CSV over the study's members, a `scope` column on every row, + `_study_manifest.json` |
| `growth-database --study <dir>` | a DuckDB warehouse (every scope under a `scope` column) + `study_explore.py` beside it |
| `growth-significance-multi` | `<study>/<scope>/growth_significance_multi/`. Two-way ANOVA with one **acquisition** (date + microscope) as the replicate, grouped by the cell type each channel's sample-sheet role declares, not by channel |
| `study status <dir>` | whether the aggregate and database are still built from what is on disk |
