# Analysis Stage Commands

These stages turn the lineage tables into growth rates, statistics and figures. They all run in the **`bioio`**
environment and take the standard stage flags ([[CLI Common Flags]]). Run one at a time as below, or all at once with
[[Command reanalyse]].

Run the stages in this order:

1. `lineage`, and before it `segmentation` and `tracking` ([[Pipeline Stage Commands]]).
2. `proximity`, which reads the lineage output.
3. `growth_analysis`, which reads the lineage and proximity tables. It writes the two tables the other stages read:
   `growth_data.csv` per scope, and `track_output_strack_updated.csv` (each cell's growth rate per frame) beside each
   lineage table.
4. Any other stage on this page, with `growth_radius_analysis` before `interaction_model` and `growth_radius_movies`.

The *Interpretation* column links the page that says what each analysis means and how to read it.

| Stage | Reads | Writes under `Growth_rates_analysis/` | Interpretation |
|---|---|---|---|
| `proximity` | `track_output_strack.csv` + `tracking_strack.h5`, both channels | *(under `Tracking/`)* `lineage/proximity_strack.csv` | [[Analysis Radius Correlation]] |
| `growth_analysis` | lineage CSVs + the `proximity` table | `whole_chamber/`, `interface_<R>um/` and `interface_both_<R>um/` (`growth_data.csv` + plots each) | [[Analysis Growth Analysis]] |
| `growth_time_analysis` | `_updated.csv` + `tracking_strack.h5` (+ `proximity_strack.csv` for the interface scopes) | `<scope>/time_analysis/[<split>/]` | [[Analysis Growth Over Time]] |
| `growth_radius_analysis` | `_updated.csv` + `tracking_strack.h5` (+ `proximity_strack.csv` for `partner_effect`) | `whole_chamber/radius_analysis/` | [[Analysis Radius Correlation]] |
| `growth_depth_analysis` | `_updated.csv` + crop/stab (+ `proximity_strack.csv` for the interface scopes) | `<scope>/depth_analysis/` | [[Analysis Chamber Depth]] |
| `growth_significance` | `<scope>/growth_data.csv` (+ `_updated.csv` for the whole chamber's per-cell views and for the violins, and `proximity_strack.csv` for the violins of interface cells) | `<scope>/significance/` | [[Analysis Growth Significance]] |
| `single_cell_analysis` | `_updated.csv` + `segmentations_strack.h5` (+ `proximity_strack.csv` for the interface circularity and cell length) | `whole_chamber/single_cell/`; circularity and cell length also `<scope>/single_cell/` | [[Analysis Single-Cell Physiology]] |
| `interaction_model` | `_updated.csv` + the radius range table | `whole_chamber/interaction_model/` | [[Analysis Interaction Model]] |
| `lineage_selection` | `_updated.csv` + `segmentations_strack.h5` | `whole_chamber/lineage_selection/` | [[Analysis Lineage Selection]] |
| `data_quality` | `track_output_strack.csv` + `_updated.csv` + `tracking_strack.h5` | `whole_chamber/data_quality/` | [[Analysis Data Quality]] |
| `growth_movies` | `_updated.csv` + `tracking_strack.h5` | `whole_chamber/movies/<split>/` | (movie output) |
| `growth_radius_movies` | `_updated.csv` + `tracking_strack.h5` + the proximity table + each condition's `manifest.json` + `growth_scopes.json` | `interface_both_<R>um/movies/[<split>/]` and, with a prototroph/auxotroph pair, `interface_<R>um/movies/[<split>/]` | (movie output; `growth_analysis` draws the interface figures) |
| `growth_model` | `<scope>/growth_data.csv` | `<scope>/growth_model/[<split>/]` | [[Analysis Growth Model]] |

In the table, `_updated.csv` stands for `track_output_strack_updated.csv`. Where the per-cell files are depends on how the
channel was tracked:

| Channel tracked | `track_output_strack_updated.csv` | The h5 files and `proximity_strack.csv` |
|---|---|---|
| over the whole movie | `Tracking/PosNN/<Channel>/lineage/splits/<split>/` | `Tracking/PosNN/<Channel>/lineage/` |
| once per split, or without splits | `Tracking/PosNN/<Channel>/[<split>/]lineage/` | the same folder |

## When to use it

- **To run or re-run one analysis**: after changing one of its settings, after it failed, or to add an analysis an earlier
  run skipped.
- **To re-run every analysis**, after a change that reaches all of them (a new split declaration, re-tracked positions), use
  [[Command reanalyse]]. It runs these stages in their order.
- **To know what a stage reads and writes before you run it**: the table above.

## Do this

1. Make sure `lineage` has finished for every position ([[Command status]]).
2. Run `proximity`, then `growth_analysis`:

```bash
pixi run -e bioio friendchip proximity --config <exp>/friendchip_config.json
pixi run -e bioio friendchip growth_analysis --config <exp>/friendchip_config.json
```

3. Preview the analysis you want with `--test` (it writes under `Verifications/` only), then run it in full:

```bash
pixi run -e bioio friendchip growth_significance --config <exp>/friendchip_config.json --test
pixi run -e bioio friendchip growth_significance --config <exp>/friendchip_config.json
```

4. Check that the stage finished with `friendchip status`. It also warns when a stage reports success but a stage it reads
   did not complete, or ran again since ([[Command status]]).

## Next step

- Read the result on the analysis page the table links for the stage (its *How to interpret*).
- Every analysis at once: [[Command reanalyse]]. Did each one finish: [[Command status]].
- The flags every stage takes (`--test`, `--positions`, `--print-plan`): [[CLI Common Flags]].
- The stages before these (export, segmentation, tracking, lineage): [[Pipeline Stage Commands]].

## Reference

### Splits on a whole-movie tree

With splits declared, tracking and lineage run once per position and channel, over the whole span of the declared splits
([[Pipeline Stage Commands]] → `tracking`). `growth_analysis` then **cuts** each declared split's rows out of the movie's
lineage table, and runs the jump gate and the growth fit on the cut. A split's statistics therefore come from its own frames
only.

The cut is the folder `lineage/splits/<split>/`:

| File | What it holds |
|---|---|
| `track_output_strack.csv` | the split's rows of the movie's lineage table |
| `track_output_strack_updated.csv` | the same rows with their growth rates |
| `_split_cut.json` | the split's window, the cut rule, and the movie table it was cut from (its size and modification time) |

**The cut rule:**

- A cell alive before the split's first frame becomes a founder: it has no mother, and its `first_frame` is the split's first.
- A track whose mother has no row in the split has no mother.
- `last_frame` stops at the split's last frame.
- A division none of whose daughters has a row in the split is no division. Its daughter ids are empty on every row.
- `trackID` stays as lineage wrote it, so the movie's h5 files and `proximity_strack.csv` serve every split.

**When a stage refuses a cut.** A stage reads a cut only while `_split_cut.json` is current. The record is out of date when
you moved the split in the config, when lineage rebuilt the movie table, or when the tree was copied without its timestamps.
The stage then stops with rc=1, and `friendchip verify` refuses in the same way. The message names the cut and its cure:

| The message says | What to do |
|---|---|
| `re-run growth_analysis` | Run `growth_analysis`: it cuts the split again |
| `not cut yet: run growth_analysis` | The same: the split was never cut |
| `…; re-run tracking and lineage` | The split lies outside the frames the movie was tracked over. Run `tracking`, `lineage` and `growth_analysis` |
| `growth_analysis.selected_splits leaves it out, so no stage cuts it again` | Remove the out-of-date cut with `friendchip cleanup --config <config> --apply`, and the split is skipped. Or select the split in `growth_analysis.selected_splits` and re-run `growth_analysis` (`tracking` and `lineage` first when the split lies outside the tracked frames) |

`friendchip cleanup --config <config>` without `--apply` only lists such cuts, and `friendchip status` names them too
([[CLI Common Flags]] → *`--config` — stale cuts of a split `growth_analysis` leaves out*).

**A split that `growth_analysis.selected_splits` leaves out and that has no cut** is skipped, not refused, with a warning
naming it (`not cut, growth_analysis.selected_splits leaves it out: skipped`).

**Splits no longer declared.** A real `growth_analysis` run removes their cuts and lists them in `details.cleared_split_cuts`.
A `--test` run cuts into a scratch folder, never the real tree.

**On an unsplit tree, or one tracked once per split, there is no cut.** `growth_analysis` writes
`track_output_strack_updated.csv` beside the lineage table it fitted, and records that table. Once `lineage` has rebuilt the
table, the rates on disk belong to the cells of an earlier tracking. The same stages then refuse, naming each position and
channel:

    growth table(s) of an earlier lineage run not readable: Pos01/GFP, Pos01/mCherry: track_output_strack.csv is not the table it was fitted from; re-run growth_analysis

For a split that `growth_analysis.selected_splits` leaves out, the message names the way out: select it there and re-run
`growth_analysis`.

`friendchip single-track-movie`, `friendchip movies` and the Tracking Viewer do not need the rates. They warn and read the
table `lineage` wrote.

### Which split folders a stage reads

| Stage | Where its splits come from |
|---|---|
| A stage with its own `selected_splits` set | That list, as it stands |
| `growth_significance`, `growth_model` | `growth_data.csv` |
| `growth_movies` | `splits.split_ranges` |
| `growth_radius_movies` | The splits `growth_radius_analysis` swept |
| Every other stage here | The lineage folders on disk, limited to the splits `splits.split_ranges` declares. With none declared, every folder is a split |

`growth_analysis`'s list: [[Analysis Growth Analysis]] → *Restricting to some splits*.

**Folders of an earlier run.** Once `splits.split_ranges` declares splits, two kinds of folder are an earlier run's: that of a
split the config no longer declares (one since renamed), and the channel's own `lineage/` from an unsplit run. Each stage
names them, the unsplit one as `(root)`, in its message and in `details.stale_split_folders`. It reads and writes nothing in
them, and its return code stays the same. Delete the folders to silence the note.

**Outputs of an undeclared split are removed.** After a successful real run, a stage removes what its earlier runs wrote for a
split the config no longer declares, in every scope. A `--test` run never does.

- It removes the `<analysis>/<split>/` folder; for `growth_analysis`, `plots/<split>/` and `growth_data_<split>.csv`.
- A folder goes only if it holds an output of that split and nothing FriendChip did not write there. Otherwise it is left and
  named in a log warning. So is a folder the filesystem refuses to delete, which never fails the stage.
- A split that a stage's own `selected_splits` names is kept, declared or not.
- The message says how many went, and `details.undeclared_split_outputs_removed` lists them.
- Tracking and lineage folders are never removed.

**Removing every split.** To go back to one analysis of the whole movie, empty `splits.split_ranges` and run again from
`tracking`. Tracking and lineage then hold one unsplit run, and each stage that follows writes its files without a split
folder and removes the old split folders by the rules above. `growth_analysis` also removes the cuts.

- Until tracking and lineage have run again, an experiment tracked split by split is still read split by split, and nothing is
  removed. An old `Tracking/PosNN/<Channel>/<split>/` folder beside the new run is named in the stage message, not read.
- A stage you do not run again keeps its old split folders. The database and the aggregate leave them out once that stage's
  unsplit files stand beside them.

**Files of an unsplit run.** `growth_time_analysis`, `lineage_selection` and `interaction_model` also remove the files an
unsplit run wrote directly in the analysis folder, once a declared split's folder stands beside them.
`details.unsplit_root_outputs_removed` lists them. Only names the stage writes, or once wrote, go:

- A retired name goes only as a `.csv` or `.png`.
- A dose figure goes under any grouping factor (`_vs_cm`, `…_vs_antibiotic_whole_chamber.png`), with or without the
  scope in its name, and whether or not the sample sheet still has that factor.
- A dose figure whose factor has several words (`…_vs_drug_dose.png`) goes only when the unsplit run's own `_job.json` lists
  it. By name alone it could be your own copy of a figure, such as `…_vs_cm_old.png`, which stays.

**A `+` split written without its sign.** An older tracking wrote the split `+CA` into a folder `CA/`. Stages name that folder
and do not read it as a split `ca`. Rename it: `friendchip status` lists each rename. Where another declared split owns the
name (a real `CA` beside `+CA`), that split is analysed. But a position whose `CA/` records `+CA` in its
`tracking_manifest.json` is not read for it, and the log names the folder.

### `proximity`

```bash
pixi run -e bioio friendchip proximity --config <exp>/friendchip_config.json
```

For every cell in every frame, `proximity` measures how much of the disk around the cell is covered by the **partner** strain
(`partner_fraction_<R>um`) and by **other cells of its own** strain (`own_fraction_<R>um`). It measures at each distance in
`growth_radius_analysis.distances_microns` (default 5, 10 and 15 µm). Only the part of the disk inside the frame and the
chamber walls counts ([[Analysis Growth Analysis]] → *The mathematics*). The stage needs only masks and tracks, no growth
rate. The radius sweep of `growth_radius_analysis` uses the same measurement and agrees exactly at these distances.

**What it writes.** `proximity_strack.csv` beside each channel's lineage tables, in
`Tracking/PosNN/<Channel>/[<split>/]lineage/`. On a whole-movie tree there is one per position, in `lineage/`, for every split.

- One row per cell-frame of `track_output_strack.csv`, sorted by frame, then `trackID`. A row with no `trackID` or `frame` is
  not carried.
- Join the table on (`trackID`, `frame`), never by row position.
- NaN means that the density could not be measured: the centroid lies outside the frame, or one channel's stack does not hold
  the frame. 0 is a real density.

`_proximity_job.json` beside it records, under `measured_under`, the distances, the pixel size and the density definition. The
stage's verification reports the table stale when any of them, or either channel's lineage output, has changed since. The stage
never resumes: every run measures again.

Under `--test` both files go to a `Verifications/` folder **inside** the lineage directory
(`…/lineage/Verifications/proximity_strack.csv`).

**Skips and failures:**

| Situation | Result |
|---|---|
| A declared monoculture | skipped (rc=0) |
| An explicit empty `growth_radius_analysis.distances_microns` (`[]`). An absent key means 5, 10 and 15 µm | skipped (rc=0) |
| No `Tracking/` tree | fails (rc=1) |
| No position × split with both channels' `track_output_strack.csv` and `tracking_strack.h5` | fails (rc=1) |
| A position with one channel tracked over the whole movie and the other per split | the position is named and not measured |

### `growth_analysis`

```bash
pixi run -e bioio friendchip growth_analysis --config <exp>/friendchip_config.json
```

Fits each cell's growth rate from its area over time, writes **`growth_data.csv`** for the statistics, and draws the basic
dose–response plots. It also cuts each split on a whole-movie tree (above).
→ [[Analysis Growth Analysis]]

### `growth_time_analysis`

```bash
pixi run -e bioio friendchip growth_time_analysis --config <exp>/friendchip_config.json
```

Draws each strain's growth rate over the timelapse, once per scope `growth_analysis` recorded. A re-run redoes only the splits
whose curves would come out different.
→ [[Analysis Growth Over Time]]

### `growth_radius_analysis`

```bash
pixi run -e bioio friendchip growth_radius_analysis --config <exp>/friendchip_config.json
```

Correlates a cell's growth with the share of a disk of radius R around it that the partner strain covers. It sweeps R to find
the **peak radius**, and adds a nearest-donor analysis. It writes a base bundle and one `distance/<condition>/` bundle per
distance. A re-run keeps the splits whose outputs are current.

It also fits the `partner_effect` model at each distance, from the `_updated.csv` and `proximity` tables. Its files are at the
`radius_analysis/` root, not per split:

- `partner_effect_<R>um_whole_chamber.csv`
- `partner_effect_<channel>_<R>um_whole_chamber.png`
- `_partner_effect_job.json`, their record

A table with no `proximity_strack.csv` beside it is named in the progress output and left out of the fit.
→ [[Analysis Radius Correlation]]

### `growth_depth_analysis`

```bash
pixi run -e bioio friendchip growth_depth_analysis --config <exp>/friendchip_config.json
```

Correlates each cell's growth with its distance from the chamber opening (µm), and draws a growth-against-depth profile per
dose. Depth counts from the true opening: the entrance that the crop leaves out is added back from the nominal
`chamber.chamber_depth_microns`. A re-run writes again only the splits whose outputs are out of date, and the whole-movie
maps when any split changed.
→ [[Analysis Chamber Depth]]

### `growth_significance`

```bash
pixi run -e bioio friendchip growth_significance --config <exp>/friendchip_config.json
```

Tests the dose–response: one-way ANOVA, Tukey HSD with compact letters, Dunnett against the drug-free level and effect sizes.
It also draws the strain-overlay, paired-scatter and single-cell distribution views, and fits a mixed-effects (hierarchical)
dose–response. It never changes `growth_data.csv`. A re-run redoes only the splits whose outputs are out of date.
→ [[Analysis Growth Significance]]

### `single_cell_analysis`

```bash
pixi run -e bioio friendchip single_cell_analysis --config <exp>/friendchip_config.json
```

Measures single-cell physiology per dose from the lineage tables:

- shape: filamentation, cell size over time, mean cell size in complete lineage trees;
- division: validation against the masks, division rate, generation time, cell-cycle completion, elongation without division;
- inheritance: mother-to-daughter growth heritability and its decay, growth autocorrelation, adder/sizer/timer size control;
- the lag before growth resumes, and a track-quality panel;
- fluorescence intensity (off by default), or each reporter's expression when fluorescence measures expression.

→ [[Analysis Single-Cell Physiology]]

### `interaction_model`

```bash
pixi run -e bioio friendchip interaction_model --config <exp>/friendchip_config.json
```

A cross-feeding model with screened diffusion. It predicts the metabolite field at each receiver cell as a sum over the donor
cells. It then fits `growth ~ Monod(field)` per (channel, dose level) and reports a **screening length ℓ_s**, the model's
counterpart of the radius analysis's peak radius.

The stage skips (rc=0) when no position holds two co-cultured channels; two monoculture positions, one per channel, are a skip
too. It fails when no split fits and a co-cultured split had too little data.
→ [[Analysis Interaction Model]]

### `lineage_selection`

```bash
pixi run -e bioio friendchip lineage_selection --config <exp>/friendchip_config.json
```

The Nozoe–Kussell–Wakamoto selection analysis. It compares chronological with retrospective phenotype distributions across each
colony's genealogy to measure **selection strength** and the **fitness landscape** for growth. Fluorescence intensity is
optional; when fluorescence measures expression, each reporter's expression is used instead. The stage works on one channel
alone. It marks itself **non-applicable** on chambers that fill the field of view (its page explains the geometry). A
re-run redoes only the splits whose outputs are out of date.
→ [[Analysis Lineage Selection]]

### `data_quality`

```bash
pixi run -e bioio friendchip data_quality --config <exp>/friendchip_config.json
```

Checks the basic per-cell columns: geometry, lineage links, growth rates computed again, cell measurements against the h5
files, and the source TIFFs registered again. It writes `data_quality_verdict.json` (TRUSTWORTHY or REVIEW NEEDED) and
summaries. [[Command reanalyse]] runs it **third**, after `proximity` and `growth_analysis`, whose table it checks, and before
the statistics.
→ [[Analysis Data Quality]]

### `growth_movies`

```bash
pixi run -e bioio friendchip growth_movies --config <exp>/friendchip_config.json
```

Renders two-channel movies in which each cell's brightness follows its growth rate. Every cell is shown, whole chamber only.
**Run `growth_analysis` first.** The summary figures come from `growth_analysis` and `growth_model`, not from this stage.

**What it writes.** One movie per position and split, in `Growth_rates_analysis/whole_chamber/movies/<split>/`. An unsplit
experiment has no split folder and no split in the name.

| File | What it shows |
|---|---|
| `<pos>_growth_movie_whole_chamber[_<split>].mp4` | The position's cells over the split's frames, each coloured by its smoothed growth rate |
| `<pos>_unfiltered_whole_chamber[_<split>].mp4` | Every tracked cell in its strain's fixed colour, without growth rate, to check the segmentation and the strain calls. Turn it off with `growth_movies.unfiltered_movies` (default `true`; webapp: *Unfiltered movies*) |
| `_movies_manifest.json` | The record a later run reads to reuse a current movie, and that verification checks the folder against. Not written under `--test` |

Splits are never joined into one movie, because a growth rate is not defined across a medium switch. For the whole timelapse in
one file, use [[Command movies and single-track-movie]].

`growth_movies.skip_movies` leaves this stage nothing to do.

**Under `--test`** the stage renders the first position's movies, each split cut to its first `growth_movies._TEST_FRAMES`
frames, into `Growth_rates_analysis/Verifications/whole_chamber/movies/`. It first removes the test movies of an earlier
`--test` run. Its verification checks the test movies; the real tree is untouched.

**What it reads.** Each channel's `lineage/tracking_strack.h5` (the label stack and its frame numbers), and the
`growth_rate_sliding_window` column of `track_output_strack_updated.csv`. Without that table, or when `lineage` ran again since
it was fitted, the stage reads the raw `track_output_strack.csv`. That table has no growth rate: every cell is drawn as a dark
ghost, and the stage still ends with rc=0.

#### When a movie is missing or refused

| Situation | Result |
|---|---|
| There is no `Tracking/` tree | The stage fails, rc=1 |
| A position has no `Tracking/PosNN/` folder or no lineage output | No movie, rc=0. The message names the position and the reason |
| One channel has no lineage output | The movie shows the other channel alone |
| A channel has lineage output, but its `tracking_strack.h5` is missing, unreadable or does not match its own frame record | Neither movie of the split is drawn, rc=1. The message names the position, the split, each channel and its file. Run `lineage` again for the position |
| The two channels' stacks cannot be paired: different frame sizes, no shared frame, only one records frame numbers, neither does and their lengths differ, or a stack's frame record does not label it in order | The split's movie is refused and named, rc=1 |
| Some frames are in one channel only | Those frames are dropped, and the log gives the count |

The stage report lists the gaps:

| Key | What it lists |
|---|---|
| `details.positions_without_movie` | Each position without a movie under any split. It is not counted in `positions_processed` |
| `details.movie_skips` | Each position or split found on disk that gave no movie |
| `details.movie_records_dropped` | The record entries dropped. A split no longer on disk at all shows only here |

**An old movie is no longer vouched for.** Where a run drew nothing for a split, the split's earlier movies lose their entries in
`_movies_manifest.json`. The MP4 files stay on disk, and verification lists them as not in the record.

#### Which movies a re-run renders again

A movie whose record still matches is kept, and only the others are rendered. The log gives the reason
(`Skipping Pos01 (baseline) — complete`, `Running Pos01 (starved) — inputs changed`). A movie is rendered again when its file is
gone, or when any of this differs:

| What | When it changes |
|---|---|
| The split's own tables | that position's growth table was rewritten with other contents for this split (the growth movie only: the unfiltered one shows no rate) |
| The label stacks | the position was tracked or its lineage built again. A position tracked over the whole movie has one stack for all its splits, so all of them follow |
| The frames | the split was moved, on a position tracked over the whole movie |
| The strains drawn | `growth_movies.channels`, or a channel that gained or lost its tracking output |
| The colours | a cell type in the sample sheet, or `growth_movies.expt_config` |
| How the rate is shown | the smoothing keys or `growth_movies.brightness_scale` (the growth movie only) |

A stopped run keeps the movies it finished. `--force` renders every movie again: use it after changing the code that draws them.

#### Colours and channels

- **Colour.** Each strain takes its cell type's colour from the position's own sample-sheet row (purple prototroph, yellow
  auxotroph), for any fluorophore pair. Where two masks overlap, the prototroph is drawn on top.
- **Override.** `growth_movies.expt_config`, else `general.experiment_type`, overrides the sheet for every position. The log warns
  when it contradicts the sheet. The webapp's *Cell types* control sets both.
- **Channels.** `growth_movies.channels` (default empty) names the `Tracking/PosNN/` channel folders to read; empty reads every
  one. Only the two strain channels have a place in the movie. Any other folder is passed over without a message.

#### Brightness

A cell's brightness is its growth rate placed in a window, which `growth_movies.brightness_scale` sets for this stage and for
`growth_radius_movies`. The block has three keys: `mode`, `range` and `clamp`.

| `growth_movies.brightness_scale.mode` | The window |
|---|---|
| `hybrid` (default) | The `range` percentiles (`[5, 95]`) of the channel's own rates, kept inside the `clamp` bounds (`[0, 0.7]` h⁻¹). A small channel keeps its contrast, and no window goes beyond a plausible rate |
| `percentile` | The same percentiles without the clamp |
| `absolute` | `range` read as h⁻¹. The same brightness means the same rate in every movie and experiment |
| `legacy` | The look of renders from older FriendChip versions. Its ceiling of 1.0 h⁻¹ draws these movies too dark |

- The window is fitted per position and split. The interface movies use the interface cells' own rates.
- In the webapp, *Range low* / *Range high* and the two clamp boxes take −10 to 100. A value outside is saved at
  the nearest end, and the page says so.
- **Set `range` yourself for `absolute`.** Changing the mode does not change `range`. While it is still
  `SHIPPED_PERCENTILE_RANGE`, or missing, `absolute` draws with `ABSOLUTE_DEFAULT_WINDOW`, and the log and the manifest say so.
- **A cell without a growth rate on a frame is a neutral dark ghost**, not a cell with zero growth. A channel with no rate at all
  is drawn as ghosts throughout.
- The windows are logged and recorded in the manifest, so a changed scale renders the movies again.
- In the webapp (Pipeline Settings → Growth Visualization & Statistics), the hint beside *Range low* / *Range high* names
  the unit the mode reads (`percentile`, `h⁻¹`, or `not read` under `legacy`). In `absolute` mode a line below names the window drawn while Range is still
  the default pair.

| Constant | Value |
|---|---|
| `friendchip.runners.growth_movies.SHIPPED_PERCENTILE_RANGE` | (5.0, 95.0) (percentiles, the default `range`) |
| `friendchip.runners.growth_movies.ABSOLUTE_DEFAULT_WINDOW` | (0.0, 0.7) (h⁻¹, low and high) |
| `friendchip.runners.growth_movies._TEST_FRAMES` | 10 (frames per split in a growth-movie test) |
| `friendchip.runners.growth_movies.NONINTERFACE_LIGHTNESS` | 20.0 (CIE L*, the interface movies' cells beyond the radius) |

#### Smoothing

Each cell's rate is smoothed along its own track, over frames that have a rate. Smoothing never crosses a split or a jump-gate
step.

| Config key | Default | Effect |
|---|---|---|
| `growth_movies.movie_smoothing_window` | 3 | How many consecutive rated entries are combined; 1 turns smoothing off. At a track's ends the window shifts inward and keeps its length where the track is long enough |
| `growth_movies.movie_smoothing_method` | `moving_average` | `moving_average`, `median` or `ema` |
| `growth_movies.movie_smoothing_min_obs` | 1 | A window with fewer measured rates leaves the cell's own rate |

### `growth_radius_movies`

```bash
pixi run -e bioio friendchip growth_radius_movies --config <exp>/friendchip_config.json
```

Renders movies of the interface cells, to *see* which cells the radius analysis counts as near the partner.

| Cell | How it is drawn |
|---|---|
| At the interface (partner fraction ≥ the threshold at that radius) | coloured by its growth rate |
| At the interface, without a growth rate on the frame | the dark unmeasured colour |
| Any other | a faint, greyed tint of its strain's colour, at one lightness (`NONINTERFACE_LIGHTNESS`, CIE L*) whatever the strain and the brightness scale |

**What it writes.** One set of movies per distance, each folder with a `_movies_manifest.json`
([[Analysis Radius Correlation]] → *The interface movies drawn at that radius*):

- `Growth_rates_analysis/interface_both_<R>um/movies/[<split>/]`: both strains' interface cells.
- `Growth_rates_analysis/interface_<R>um/movies/[<split>/]`, with a prototroph/auxotroph pair: the prototroph over the whole
  chamber and the auxotroph's interface cells. It is drawn only at a distance whose scope `growth_scopes.json` records.

**What it needs.** `proximity`, `growth_analysis` and `growth_radius_analysis` must have run. The stage reads the proximity table,
each condition's `manifest.json` for R, each channel's `tracking_strack.h5` and the rates in `_updated.csv`. With no `Tracking/`
tree it fails (rc=1), unless `skip_movies` is set.

| Config key | Default | Effect |
|---|---|---|
| `growth_radius_movies.movie_smoothing_window` | 3 | as for `growth_movies` |
| `growth_radius_movies.movie_smoothing_method` | `moving_average` | as for `growth_movies` |
| `growth_radius_movies.movie_smoothing_min_obs` | 1 | as for `growth_movies` |
| `growth_radius_movies.expt_config` | none | as `growth_movies.expt_config` |
| `growth_radius_movies.skip_movies` | `false` | renders nothing; the report says how many movies were due |

The brightness is `growth_movies.brightness_scale`. The movies always draw the two strains.

**What its report says.** It counts the movies rendered and the movies reused from a current record apart (a fully resumed run reads
*Rendered 0 …, reused N*). `friendchip reanalyse --skip-movies` sets `skip_movies` for that run only.

### `growth_model`

```bash
pixi run -e bioio friendchip growth_model --config <exp>/friendchip_config.json
```

Fits the Greulich dose–response (half-inhibition dose, MIC) per scope, from each scope's `growth_data.csv`, into
`<scope>/growth_model/[<split>/]`. [[Command reanalyse]] runs it last. It fits only the splits `analysis.factors.dose_splits`
names, or every split when none is declared. It skips (rc=0), with the reason, when the grouping axis has no numeric dose. The
study-wide `growth-model` command and the fit's details: [[Command growth-model]].
→ [[Analysis Growth Model]]

## Edge cases

Output and configs from an older FriendChip version:

| What you have | What happens |
|---|---|
| A `track_output_strack_updated.csv` with no record of the table it was fitted from, or a tree whose timestamps were all lost in a copy (no split cuts) | The table is read as it stands |
| Growth movies in a `movies/` folder at the `Growth_rates_analysis/` root, per split or over the full span | A `growth_movies` run removes its positions' movies from it |
| A movie whose record holds less than today's | It is rendered once again. `friendchip plan` gives the reason, and `friendchip verify` calls it stale until then |
| `growth_radius_movies.channels` in the config | The key is ignored, and `friendchip migrate` drops it |
