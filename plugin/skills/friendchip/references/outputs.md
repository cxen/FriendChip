# Where each stage writes

`friendchip describe --json` lists each stage's `output_root` and the layout, and is right where this
page disagrees. This page adds the files to open and what their columns mean.

Paths are relative to the experiment directory. `<scope>` is `whole_chamber`, `interface_<R>um` or
`interface_both_<R>um`; `[<split>/]` is present only for a split experiment. An analysis's figures and
tables usually end `_<scope>[_<split>]`; `growth_data.csv`, `data_quality_verdict.json`, `manifest.json`
and the records (names starting `_`) do not.

## Image processing

| Stage | Output |
|---|---|
| bio2tiff | `Tiff/PosNN/<Channel>/` + `Tiff/_bio2tiff_export.json`, `Tiff/_frame_times.json` (each frame's acquisition time) |
| crop / stab | applied on the fly. Only sidecars in `Tiff/PosNN/meta/`, never a cropped stack |
| denoising | `Denoised_images/<method>_<params>/PosNN/<Channel>/` |
| segmentation | `Segmentation_masks/PosNN/<Channel>/` (+ `identity_frames.json`, `identity_confidence.json` beside derived channels) |
| tracking | `Tracking/PosNN/<Channel>/tracking_output/`, the whole movie |
| lineage | `Tracking/PosNN/<Channel>/lineage/` (`track_output_strack.csv`, `tracking_strack.h5`, `segmentations_strack.h5`), the whole movie |
| proximity | `Tracking/PosNN/<Channel>/lineage/proximity_strack.csv`: partner and own-strain fraction per cell-frame at each distance (default 5/10/15 µm). One row per row of `track_output_strack.csv`, but in another order: join on (`trackID`, `frame`), never by row position |

**One split's cells** are in `Tracking/PosNN/<Channel>/lineage/splits/<split>/`: `growth_analysis` cuts each
split out of the whole movie there. `track_output_strack_updated.csv` holds the growth rate of every cell (in
`lineage/` itself on an unsplit experiment). Only an experiment that an older version tracked split by split
has `Tracking/PosNN/<Channel>/<split>/` folders; the `[<split>/]` in `describe` means those.

## Optical flow (off by default)

| Stage | Output |
|---|---|
| accessory_masks | `Segmentation_masks/PosNN/<Channel>/`, beside segmentation's masks |
| optical_flow | `Optical_flow_analysis/PosNN/<mask>_<pairing>/<Channel>/` |
| growth_of | `Optical_flow_GR/PosNN/<mask>_<pairing>/<Channel>/[<split>/]`: a growth rate from the biomass that leaves the chamber, without tracking. It needs the segmentation masks |

## Growth analyses — `Growth_rates_analysis/`

| Analysis | Output | Scopes |
|---|---|---|
| growth_analysis | `<scope>/growth_data.csv` + `<scope>/plots/` (summary figures, per-position rate histograms); `growth_scopes.json`, `factors.csv`, `cm_concentrations.csv` at the root | all |
| growth_time_analysis | `<scope>/time_analysis/[<split>/]` | all |
| growth_significance | `<scope>/significance/[<split>/]` (ANOVA, Tukey, CLD, Kruskal–Wallis + Dunn; Dunnett against level 0 on a numeric dose with a zero); `percell_growth_violins_*`, over every split, in `<scope>/significance/` itself | all |
| growth_depth_analysis | `<scope>/depth_analysis/[<split>/]` (growth vs distance from the chamber opening); whole chamber also `depth_time_map*.png` / `depth_time_map.csv` at the root: depth against time per group (growth, and each reporter minus each background in expression mode), with data_quality's steady-state bars; `depth_time_edges*.csv` / `depth_time_edges_<channel>.png`: per frame, where growth halves against the mouth band (censored when it never does) and each reporter's peak depth, with each split's steady-state depth. A reporter map shows protein held, not current expression | all |
| growth_model | `<scope>/growth_model/[<split>/]`: the Greulich dose-response fit (`half_inhibition_dose`, the potency, and the MIC, with 95% CIs and one `status` per row; the `IC50` column is the model's scale, not the potency) beside the normalised growth-rate figures that are its input. Fits only a numeric, varying `analysis.factors.dose`, and only the splits `analysis.factors.dose_splits` names (empty or absent: every split); a split outside it gets the figures without a fit. With no usable dose the stage skips at rc=0, writes nothing and removes an earlier run's fits and figures there | all |
| growth_radius_analysis | `whole_chamber/radius_analysis/[<split>/]`: correlation-vs-radius sweep (incl. annulus), interaction-range (peak radius) table, `distance/manual_<R>um/` bundles | whole chamber |
| partner effect | `whole_chamber/radius_analysis/partner_effect_<R>um_whole_chamber.csv`: growth ~ partner + own + depth | whole chamber |
| interaction_model | `whole_chamber/interaction_model/[<split>/]` (ℓ_s) | whole chamber |
| single_cell_analysis | `<scope>/single_cell/[<split>/]`: in `whole_chamber`, filamentation, division rates with validation, heritability, size homeostasis, lag, cell circularity and length, and reporter expression (`acquisition.fluorescence_is_expression`). In each interface scope only circularity and length | all |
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
- In a split listed in `analysis.factors.dose_splits`, a prototroph + auxotroph position leaves the level
  statistics for both strains when either is too sparse. No column of this table says so: the stage's
  report names them (`coupled_excluded`), and so does the warehouse (`partner_below_min_cells`).
- `declared_excluded` / `declared_exclusion_reason`: a position the user excluded
  (`growth_analysis.excluded_positions`). Its rows stay; level statistics leave it out.
- `interface_kept_share` (interface scopes): the share of the channel's windows the interface cut
  kept.

## Cross-experiment

| Command | Output |
|---|---|
| `aggregate --study <dir>` | `unified_growth_data.csv` over the study's members, a `scope` column on every row; `unified_growth_time.parquet`, the whole chamber's rate per frame; `unified_explore.py`, the notebook that reads them; `_study_manifest.json` |
| `growth-database --study <dir>` | a DuckDB warehouse (every scope under a `scope` column) + `study_explore.py` beside it |
| `growth-significance-multi` | `<study>/<scope>/growth_significance_multi/`. Two-way ANOVA with one **acquisition** (date + microscope) as the replicate, grouped by the cell type each channel's sample-sheet role declares, not by channel. An acquisition whose data_quality verdict is REVIEW NEEDED is left out and named |
| `growth-model --base-dir <study>` | `<study>/<scope>/growth_model/`: the dose-response fit per cell type across dates |
| `study status <dir>` | whether the aggregate, the database, `growth-significance-multi` and the study's `growth-model` fits are still built from what is on disk |
