# Analysis Stage Commands

These stages turn the lineage tables into quantified biology. They all run in the **`bioio`**
environment and share the standard stage flags ([[CLI Common Flags]]). `proximity` reads the
`lineage/` output, so **run `lineage` first** (and `segmentation`/`tracking` before that).
`growth_analysis` reads the lineage tables and the `proximity` table, and writes two things the
rest read: `growth_data.csv` per scope, and the cleaned `track_output_strack_updated.csv` (with the
per-frame growth rate) beside each lineage table. So **run `proximity` and `growth_analysis` before
any other stage here**. `friendchip status` warns when a stage reports success but a stage it reads
did not complete ([[Command status]]).

For *what each analysis means and how to interpret it*, follow the "Interpretation" link in each
section — those go to Part 2 of the wiki.

You can run these one at a time (below) or all at once with [[Command reanalyse]].

| Stage | Reads | Writes under `Growth_rates_analysis/` | Interpretation |
|---|---|---|---|
| `proximity` | `track_output_strack.csv` + `tracking_strack.h5`, both channels | *(under `Tracking/`)* `lineage/proximity_strack.csv` | [[Analysis Radius Correlation]] |
| `growth_analysis` | lineage CSVs + the `proximity` table | `whole_chamber/`, `interface_<R>um/` and `interface_both_<R>um/` (`growth_data.csv` + plots each) | [[Analysis Growth Analysis]] |
| `growth_time_analysis` | `_updated.csv` + `tracking_strack.h5` (+ `proximity_strack.csv` for the interface scopes) | `<scope>/time_analysis/[<split>/]` | [[Analysis Growth Over Time]] |
| `growth_radius_analysis` | `_updated.csv` + `tracking_strack.h5` (+ `proximity_strack.csv` for `partner_effect`) | `whole_chamber/radius_analysis/` | [[Analysis Radius Correlation]] |
| `growth_depth_analysis` | `_updated.csv` + crop/stab (+ `proximity_strack.csv` for the interface scopes) | `<scope>/depth_analysis/` | [[Analysis Chamber Depth]] |
| `growth_significance` | `<scope>/growth_data.csv` (+ `_updated.csv` for the whole chamber's per-cell views) | `<scope>/significance/` | [[Analysis Growth Significance]] |
| `single_cell_analysis` | `_updated.csv` + `segmentations_strack.h5` (+ `proximity_strack.csv` for the interface circularity) | `whole_chamber/single_cell/`; circularity also `<scope>/single_cell/` | [[Analysis Single-Cell Physiology]] |
| `interaction_model` | `_updated.csv` + the radius range table | `whole_chamber/interaction_model/` | [[Analysis Interaction Model]] |
| `lineage_selection` | `_updated.csv` | `whole_chamber/lineage_selection/` | [[Analysis Lineage Selection]] |
| `data_quality` | `track_output_strack.csv` + `_updated.csv` + `tracking_strack.h5` | `whole_chamber/data_quality/` | [[Analysis Data Quality]] |
| `growth_movies` | `_updated.csv` + `tracking_strack.h5` | `whole_chamber/movies/<split>/` | (movie output) |
| `growth_radius_movies` | `_updated.csv` + `tracking_strack.h5` + the proximity table + each condition's `manifest.json` + `growth_scopes.json` | `interface_both_<R>um/movies/[<split>/]` and, with a prototroph/auxotroph pair, `interface_<R>um/movies/[<split>/]` | interface movies only (the interface figures are drawn per scope by `growth_analysis`) |
| `growth_model` | `<scope>/growth_data.csv` | `<scope>/growth_model/[<split>/]` | [[Analysis Growth Model]] |

`_updated.csv` is `Tracking/PosNN/<Channel>/[<split>/]lineage/track_output_strack_updated.csv`, the
table `growth_analysis` writes; the h5 files and `proximity_strack.csv` sit beside it. On a channel
tracked over the whole movie a split's `_updated.csv` is in its cut folder,
`Tracking/PosNN/<Channel>/lineage/splits/<split>/`, and the h5 files and `proximity_strack.csv` are
the movie's, in `lineage/` (below).

## When to use it

- **To run or re-run one analysis**: after changing one of its settings, after one stage failed,
  or to add an analysis an earlier run skipped. Each stage below is one command.
- **To re-run every analysis at once**, after a change that reaches all of them (a new split
  declaration, re-tracked positions), use [[Command reanalyse]] instead: it runs these stages in
  their order.
- **To know what a stage reads and writes before you run it**: the table above.

## Do this

1. Make sure `lineage` has finished for every position ([[Command status]]).
2. Run `proximity`, then `growth_analysis`: every other stage here reads what they write.

```bash
pixi run -e bioio friendchip proximity --config <exp>/friendchip_config.json
pixi run -e bioio friendchip growth_analysis --config <exp>/friendchip_config.json
```

3. Preview the analysis you want with `--test` (it writes under `Verifications/` only), then run
   it in full:

```bash
pixi run -e bioio friendchip growth_significance --config <exp>/friendchip_config.json --test
pixi run -e bioio friendchip growth_significance --config <exp>/friendchip_config.json
```

4. Check the stage finished: `friendchip status` (it also warns when a stage reports success but a
   stage it reads did not complete, or ran again since).

## Next step

- Read the result on the analysis page the table links for the stage (its *How to interpret*).
- Every analysis at once: [[Command reanalyse]]. Did each one finish: [[Command status]].
- The flags every stage takes (`--test`, `--positions`, `--print-plan`): [[CLI Common Flags]].
- The stages before these (export, segmentation, tracking, lineage): [[Pipeline Stage Commands]].

## Reference

### Splits on a whole-movie tree

With splits declared, tracking and lineage run once per
position and channel over the declared split span ([[Pipeline Stage Commands]] → `tracking`).
`growth_analysis` then cuts each declared split's rows out of the movie's lineage table into
`lineage/splits/<split>/` (`track_output_strack.csv` and its `_updated.csv`, with
`_split_cut.json`, written last), and runs the jump gate and the growth fit on the cut: a split's
statistics come from its own frames only. The cut rule: a cell alive before the split's first
frame is a founder (no mother, its `first_frame` the split's first), a track whose mother has no
row in the split has no mother, `last_frame` stops at the split's last frame, and a division none
of whose daughters has a row in the split is no division (its daughter ids are left empty on
every row). `trackID` is kept as lineage wrote it, so the movie's h5 files and
`proximity_strack.csv` serve every split.
`_split_cut.json` records the split's window, the cut rule and the movie table it was cut from
(its size and modification time). A stage reads a cut only while that record is current: a split
moved in the config, a movie table lineage rebuilt, or a tree copied without its timestamps makes
every stage that reads the split refuse (rc=1, a run and `friendchip verify` alike), naming the cut and
ending `re-run growth_analysis`, which cuts it again. A split not cut yet reads
`not cut yet: run growth_analysis` (one declared outside the frames the movie was tracked over
reads `…; re-run tracking and lineage`), unless `growth_analysis.selected_splits` leaves it out: then
`growth_analysis` never cuts it, and a stage that reads it skips it with a warning naming it
(`not cut, growth_analysis.selected_splits leaves it out: skipped`), as on a per-split tree; a
stale cut of such a split is still refused, its reason ending
`growth_analysis.selected_splits leaves it out, so no stage cuts it again` and then naming the
two ways out: `friendchip cleanup --config <config>` lists it and with `--apply` removes it, so
the split is skipped, or select it in `growth_analysis.selected_splits` and re-run
`growth_analysis` (`tracking, lineage and growth_analysis` when the split lies outside the
frames the movie was tracked over). `friendchip status` names such a cut, and
`friendchip cleanup --config` removes it with `--apply` ([[CLI Common Flags]] → *`--config` —
stale cuts of a split `growth_analysis` leaves out*). A real `growth_analysis` run also removes
the cuts of splits no longer declared (`details.cleared_split_cuts`); a `--test` run cuts into a
scratch folder, never the real tree.

On an unsplit tree, or an older one tracked once per split, there is no cut: `growth_analysis` writes
its rates (`track_output_strack_updated.csv`) beside the lineage table it fitted, and records that
table. Once `lineage` has rebuilt the table, the rates on disk belong to another tracking's cells, so
the same stages refuse in the same way, naming each position and channel:

    growth table(s) of an earlier lineage run not readable: Pos01/GFP, Pos01/mCherry: track_output_strack.csv is not the table it was fitted from; re-run growth_analysis

A split `growth_analysis.selected_splits` leaves out is named with the way out: select it there and
re-run `growth_analysis`. A table with no such record (fitted by an older FriendChip version), and a
tree whose timestamps were all lost in a copy, are read as before. `friendchip single-track-movie`,
`friendchip movies` and the Tracking Viewer do not need the rates: they warn and read the table
`lineage` wrote.

### Which split folders a stage reads

Without a split list of its own, every stage here except
`growth_significance` and `growth_model` (which read `growth_data.csv`) and `growth_movies` (which
follows `splits.split_ranges`) takes its splits from the lineage folders on disk;
`growth_radius_movies` renders the bundles of the splits `growth_radius_analysis` swept. Once
`splits.split_ranges` declares splits, a folder of a split the config no longer declares (one since
renamed) and the channel's own `lineage/` (an unsplit run from before the splits were added) are an
earlier run's: each stage names them, the unsplit one as `(root)`, in its message and in
`details.stale_split_folders`, reads and writes nothing in them, and keeps its return code.
Delete them to silence the note. What an earlier run of the stage wrote for a split the config
no longer declares is removed after the stage's next successful run (never a `--test` run): its
`<analysis>/<split>/` folder in every scope and, for `growth_analysis`, its `plots/<split>/` and
`growth_data_<split>.csv`. A folder goes only if it holds an output of that split and nothing
FriendChip did not write there (one that does is left and named in a log warning), and a split
a stage's own `selected_splits` names is kept, declared or not. A delete the filesystem refuses
is left and named in a warning; it never fails the stage. The message says how many went and
`details.undeclared_split_outputs_removed` lists them. For `growth_time_analysis`, `lineage_selection` and
`interaction_model`, the files an unsplit run wrote directly in the analysis folder, from before
splits were declared, go too: only names the stage itself writes or once wrote (a retired name only as a `.csv` or `.png`, and a dose figure under any grouping factor, `_vs_cm` included, whether or not the sample sheet still carries it; the sheet is not read; with or without the scope after it, `…_vs_antibiotic_whole_chamber.png`. A factor whose name is several words, `…_vs_drug_dose.png`, goes only when the unsplit run's own `_job.json` lists the file, since by name it is also a copy of a figure with something added, `…_vs_cm_old.png`, which stays), and only once a declared split's
folder is beside them; they are listed in `details.unsplit_root_outputs_removed`. Tracking and lineage folders are never
removed. A folder an older tracking
wrote a `+` split into without its sign (`CA/` for `+CA`) is named with them and not read as a
split `ca`: rename it (`friendchip status` lists each rename). Where another declared split owns
that name (a real `CA` beside `+CA`), the split is analysed, but a position whose `CA/` records
`+CA` in its `tracking_manifest.json` is not read for it, and the log names that folder. A split list you set is taken
as it stands, and with no split declared every folder is a split as before (`growth_analysis`:
[[Analysis Growth Analysis]] → *Restricting to some splits*).


### `proximity`

```bash
pixi run -e bioio friendchip proximity --config <exp>/friendchip_config.json
```

Runs first. For every cell in every frame it measures how much of the disk around the cell is
covered by the **partner** strain (`partner_fraction_<R>um`) and by **other cells of its own**
strain (`own_fraction_<R>um` — the cell itself is left out), at each distance in
`growth_radius_analysis.distances_microns` (default 5, 10 and 15 µm). The disk is clipped to the
frame and divides by what it can see. It needs only masks and tracks, no growth rate.

It writes `proximity_strack.csv` beside each channel's lineage tables
(`Tracking/PosNN/<Channel>/[<split>/]lineage/`; on a whole-movie tree once per position, into
`lineage/`, for every split; a position whose two channels are in different layouts is named and
not measured), one row per cell-frame of
`track_output_strack.csv` (a row with no `trackID` or `frame` is not carried), keyed by (`trackID`,
`frame`) and sorted by frame, then trackID. Join it on those two columns, never by row position.
NaN means the density could not be measured (a centroid outside the frame, or a frame that either
channel's stack does not hold) — never 0, which is a real density.
`_proximity_job.json` beside it records (under `measured_under`) the distances, pixel size and
density definition the values were measured under. The stage's verification reports the table stale
when any of them, or either channel's lineage output, has changed since. That file is a
verification record, not a resume record: the stage never resumes, so every run measures again.
Under `--test` both files go to a `Verifications/` folder **inside** that lineage directory
(`…/lineage/Verifications/proximity_strack.csv`), the reverse of `lineage --test`'s
`…/Verifications/lineage/`.

**Skips and failures.** A declared monoculture skips it (rc=0), and so does an explicit empty
`growth_radius_analysis.distances_microns` (`[]`; an absent key means 5, 10 and 15 µm). It fails
(rc=1) when there is no `Tracking/` tree, or when no position × split has both channels'
`track_output_strack.csv` and `tracking_strack.h5`.

The radius sweep in `growth_radius_analysis` uses the same measurement, so the two agree exactly at
these distances.

### `growth_analysis`

```bash
pixi run -e bioio friendchip growth_analysis --config <exp>/friendchip_config.json
```

The foundational analysis. Computes per-cell growth rates from the lineage area trajectories and
materialises the canonical **`growth_data.csv`** that the statistics stages consume, plus the basic
dose–response plots. On a whole-movie tree it is also the one writer of each split's cut
(*Splits on a whole-movie tree*, above), so it runs before every stage that reads a split.
→ [[Analysis Growth Analysis]]

### `growth_time_analysis`

```bash
pixi run -e bioio friendchip growth_time_analysis --config <exp>/friendchip_config.json
```

Growth-rate **time series** — how the growth rate of each strain evolves over the timelapse, drawn once per
scope `growth_analysis` recorded (the whole chamber and any interface scopes). A re-run redoes only
the splits whose curves would come out different.
→ [[Analysis Growth Over Time]]

### `growth_radius_analysis`

```bash
pixi run -e bioio friendchip growth_radius_analysis --config <exp>/friendchip_config.json
```

The spatial-interaction workhorse: how a cell's growth correlates with the share of a disk of
radius R around it covered by the partner strain, swept over R to read the **peak radius** of the profile, plus
a nearest-donor analysis. Writes a base bundle
plus `distance/<condition>/` bundles. It also fits the density-adjusted `partner_effect` model per
distance, from the `_updated.csv` tables joined to the `proximity` table, and writes
`partner_effect_<R>um_whole_chamber.csv`, `partner_effect_<channel>_<R>um_whole_chamber.png` and
their record `_partner_effect_job.json` at the `radius_analysis/` root, not per split. A table with
no `proximity_strack.csv` beside it is named in the run's progress output and left out of the fit.
→ [[Analysis Radius Correlation]]

### `growth_depth_analysis`

```bash
pixi run -e bioio friendchip growth_depth_analysis --config <exp>/friendchip_config.json
```

The chamber-depth analysis: correlates per-cell growth against distance from the chamber
opening (in µm, derived from the crop/stab orientation), with a binned growth-vs-depth profile per
dose. Depth is measured from the true opening: the cropped-out entrance is added back from the
nominal `chamber.chamber_depth_microns`.
→ [[Analysis Chamber Depth]]

### `growth_significance`

```bash
pixi run -e bioio friendchip growth_significance --config <exp>/friendchip_config.json
```

The statistics stage: one-way ANOVA + Tukey HSD + compact-letter-display + Dunnett against the
drug-free level + effect sizes on the
dose–response, strain-overlay and paired-scatter views, single-cell distributions, and a
mixed-effects (hierarchical) dose–response fit. Reads `growth_data.csv` (read-only).
A re-run redoes only the splits whose outputs are out of date.
→ [[Analysis Growth Significance]]

### `single_cell_analysis`

```bash
pixi run -e bioio friendchip single_cell_analysis --config <exp>/friendchip_config.json
```

Per-cell dose-response physiology from the lineage tables: filamentation/shape, cell size over time,
division validation against the masks, division rate & generation time, elongation÷division
decoupling, mother→daughter growth heritability and its decay, growth autocorrelation,
adder/sizer/timer size homeostasis, cell-cycle completion, mean cell size in complete lineage
trees, growth-resumption lag and a track-QC panel; optionally fluorescence
intensity (off by default), or each reporter's expression when fluorescence measures expression.
→ [[Analysis Single-Cell Physiology]]

### `interaction_model`

```bash
pixi run -e bioio friendchip interaction_model --config <exp>/friendchip_config.json
```

A mechanistic screened-diffusion cross-feeding model: predicts each receiver cell's metabolite field
as a sum of Bessel-function contributions from donor cells, fits `growth ~ Monod(field)` per
(channel, dose level), and reports a fitted **screening length ℓ_s**. The model-based counterpart to the
radius analysis's empirical peak radius. Single-channel-safe: it skips at rc=0 when no position holds two
co-cultured channels (two monoculture positions, one per channel, are a skip too), but fails when
no split fits and a co-cultured split had too little data.
→ [[Analysis Interaction Model]]

### `lineage_selection`

```bash
pixi run -e bioio friendchip lineage_selection --config <exp>/friendchip_config.json
```

Nozoe–Kussell–Wakamoto selection analysis: contrasts chronological vs retrospective phenotype
distributions across each colony's genealogy to quantify **selection strength** and the **fitness
landscape** for growth (plus, opt-in, fluorescence intensity, or each reporter's expression when
fluorescence measures expression). Per-channel-safe. Note: it flags itself **non-applicable** on
FOV-filling microfluidic chambers (see its page for the important geometry caveat).
→ [[Analysis Lineage Selection]]

### `data_quality`

```bash
pixi run -e bioio friendchip data_quality --config <exp>/friendchip_config.json
```

Ground-truth QC of the basic per-cell columns: geometry, lineage links, growth-rate recompute parity,
regionprops-vs-h5 parity, and source-TIFF re-registration parity. Produces a
`data_quality_verdict.json` (TRUSTWORTHY / REVIEW NEEDED) plus summaries. Runs **third** in
`reanalyse`, after `proximity` and `growth_analysis` (whose cleaned track table its L3 layer validates) and
before the statistics. → [[Analysis Data Quality]]

### `growth_movies`

```bash
pixi run -e bioio friendchip growth_movies --config <exp>/friendchip_config.json
```

Two-channel growth-rate movies (cells coloured by growth rate over time) into
`whole_chamber/movies/` — every cell, so whole chamber only. Movies only: the experiment-level
summary figures in `<scope>/plots/` are drawn by `growth_analysis`, so
`growth_movies.skip_movies` leaves this stage nothing to do. A run removes its positions' movies
from a `movies/` directory at the `Growth_rates_analysis/` root, where an older FriendChip version wrote them.
With `--test` it renders and encodes the first position's movies, each split cut to its first
`growth_movies._TEST_FRAMES` frames, into
`Growth_rates_analysis/Verifications/whole_chamber/movies/`, after removing the test movies an
earlier `--test` run left there, and its verification checks those; the real tree is untouched.

**What it reads.** Each channel's `lineage/tracking_strack.h5` (the label stack and its frame
numbers), and the growth rate from the `growth_rate_sliding_window` column of
`track_output_strack_updated.csv`, which `growth_analysis` writes. Without that table, or when
`lineage` has re-run since it was fitted, it falls back to the raw `track_output_strack.csv`, which
has no growth rate: every cell is then drawn as a ghost (below) and the stage still ends rc=0. **Run `growth_analysis` first.**

**One movie per split**, following the same layout as every other analysis here:

```
Growth_rates_analysis/whole_chamber/movies/<split>/<pos>_growth_movie_whole_chamber_<split>.mp4
```

Each `<pos>_growth_movie_whole_chamber[_<split>].mp4` shows that position's segmented cells over the
split's frames, each cell coloured by its smoothed growth rate (below). Each movie directory also
holds `_movies_manifest.json` (not under `--test`), the record a later
run reads to reuse a movie that is still current and that verification checks the directory against.

**Which movies a re-run renders again.** A movie whose record still matches is kept as it stands,
and only the others are rendered: a change to one split renders that split's movies alone. The log
says which, and why (`Skipping Pos01 (baseline) — complete`,
`Running Pos01 (starved) — inputs changed`). A movie is rendered again when any of this differs, or
when its file is gone:

| What | When it changes |
|---|---|
| The split's own tables | that position's growth table was rewritten with other contents for this split (the growth movie only: the unfiltered one shows no rate) |
| The label stacks | the position was tracked or its lineage built again. A position tracked over the whole movie has one stack for all its splits, so all of them follow |
| The frames | the split was moved, on a position tracked over the whole movie |
| The strains drawn | `growth_movies.channels`, or a channel that gained or lost its tracking output |
| The colours | a cell type in the sample sheet, or `growth_movies.expt_config` |
| How the rate is shown | the smoothing keys or `growth_movies.brightness_scale` (the growth movie only) |

Each movie is also rendered once after an upgrade from a FriendChip version that recorded less:
`friendchip plan` gives the reason, and `friendchip verify` calls those movies stale until the stage
has run. A movie's entry leaves the record before its file is replaced and returns when the new
file is complete, so a stopped run keeps what it finished. `--force` renders every movie again; use
it after changing the code that draws them.

**A position passed over is named, and its old movie is no longer vouched for.** A position with
no `Tracking/PosNN/` directory or no lineage output under it yields no movie. The run still ends rc=0, but it
says so: the message names each position that got no movie under any split, with why, and the
stage report lists them under `details.positions_without_movie`, each position or split found on
disk that gave no movie under `details.movie_skips`, and the record entries this dropped under
`details.movie_records_dropped` (a split no longer on disk at all shows only there). Such a
position is not counted in `positions_processed`. Its earlier growth and unfiltered movies for
every split it rendered nothing in lose
their entries in `_movies_manifest.json`, so neither verification nor the next run's resume treats
them as current; the MP4 files themselves are left on disk, as after a failed render, and
verification lists them as not in the record.

**A label stack that does not load fails the split's movie.** When a channel has lineage output
and its `tracking_strack.h5` is missing, unreadable or does not match its own frame record, neither
movie of that split is drawn, because the other strain alone would look like a monoculture. This
holds whether one channel's stack or both fail. The run ends rc=1 and names the position, the
split, each channel and its file; the old movies lose their record entries as above. Run `lineage` again for
that position. A position where one channel has no lineage output at all is drawn from the channel
it has.

An unsplit experiment gets no subdirectory and no suffix. The splits are **not** joined into one
full-span movie, because a growth rate is only measurable within a single exponential regime — a
movie spanning a medium switch would colour cells by a quantity that is not defined over its own
span, the same reason split means are never pooled. For a whole-timelapse view use the raw
`movies` side tool ([[Command movies and single-track-movie]]), which is one continuous file with a
per-frame condition overlay.

Re-rendering removes any full-span movie an older FriendChip version left, so a directory cannot end up
holding both layouts with nothing to say which run produced which.

**Colours follow the cells**: each strain is drawn in its cell type's colour from
the position's own sample-sheet row (purple prototroph, yellow auxotroph), for any fluorophore
pair. A `growth_movies.expt_config` in the config (the webapp's *Cell types* control sets it together
with `general.experiment_type`), else a `general.experiment_type`, overrides the sheet for every
position, with a warning in the log when it contradicts the sheet. The
prototroph's cells are drawn over the auxotroph's where two masks overlap.

**Channels.** `growth_movies.channels` (default empty) names the `Tracking/PosNN/` channel folders
to read; empty reads every channel folder there. Only the two strain channels have a place in the
movie: any other folder is passed over without a message.

**When a split's movie is not drawn.** The two channels are paired on the acquisition frames both
hold; frames only one channel has are dropped, and the count is logged. The split's movie is
**refused** — named in the run message, nothing rendered for that split, and the stage ends rc=1 —
when the channels' frame dimensions differ, when they share no frame, when one channel's stack
records frame numbers and the other's does not, when neither does and their lengths differ, or when
a stack's frame record does not label it in order. A split where only one channel has a stack is
drawn as a monoculture, not refused.

**Brightness**: each cell's brightness is its sliding-window growth rate
normalised into a window set by `growth_movies.brightness_scale` (`growth_radius_movies`
reads the same key). `hybrid` (default) takes the `range` percentiles (`[5, 95]`) of each
channel's own rate distribution — the interface movies use the interface cells' own
distribution — and clamps them into the `clamp` absolute bounds (`[0, 0.7]` h⁻¹), so a
small channel keeps its contrast but no window stretches past the physical ceiling;
`percentile` is the unclamped window; `absolute` (`range` in h⁻¹) fixes one window so the
same brightness means the same rate across movies and experiments (the interface movies fit their
window per position and split, as the growth movies do). `range` is read as percentiles in `hybrid`
and `percentile` but as h⁻¹ bounds in `absolute`, and changing the mode does not change it. Read
as h⁻¹ the default percentile pair would draw every cell at the dimmest level, so while `range`
is still `SHIPPED_PERCENTILE_RANGE` (or is missing) `absolute` draws with
`ABSOLUTE_DEFAULT_WINDOW` instead, both movie stages say so in the log, and the manifest records
the window drawn; any other `range` is the window as written. `legacy` reproduces
renders from older FriendChip versions, whose 1.0 h⁻¹ ceiling was calibrated for log₂ doublings/h and leaves
ln-unit movies systematically dark. Cells with **no growth measurement** at a frame render
as neutral dark ghosts rather than impersonating zero growth — including when the channel
measured *nothing at all*, where the whole frame is ghosts, so a channel with no eligible window does not look like a
fully arrested population. The resolved windows are
logged at render time and recorded in the movie manifest, so changing the scale re-renders.
The mode is `growth_movies.brightness_scale.mode`, beside `range` and `clamp` in the same block.
In the webapp (Pipeline Settings → Growth Movies) the hint beside *Range low* / *Range high* names
the unit the chosen mode reads them in (`percentile`, `h⁻¹`, or `not read` under `legacy`), and in
`absolute` mode a line under the fields names the window drawn while Range is still the default
pair; the stored values are never rewritten by a change of mode.

| Constant | Value |
|---|---|
| `friendchip.runners.growth_movies.SHIPPED_PERCENTILE_RANGE` | (5.0, 95.0) (percentiles, the default `range`) |
| `friendchip.runners.growth_movies.ABSOLUTE_DEFAULT_WINDOW` | (0.0, 0.7) (h⁻¹, low and high) |
| `friendchip.runners.growth_movies._TEST_FRAMES` | 10 (frames per split in a growth-movie test) |
| `friendchip.runners.growth_movies.NONINTERFACE_LIGHTNESS` | 20.0 (CIE L*, the interface movies' cells beyond the radius) |

**Smoothing.** A cell's rate is smoothed over `growth_movies.movie_smoothing_window` (default 3;
1 turns smoothing off) consecutive rated entries of its own track: the frames that have a
growth rate, so a gap in the track is not a gap in the window, and at a track's ends the window
is shifted inward rather than shortened (when the track has that many). The statistic is
`growth_movies.movie_smoothing_method` (`moving_average`, `median` or `ema`). A window holding
fewer measured rates than `growth_movies.movie_smoothing_min_obs` (default 1) leaves the
cell's own rate. Smoothing never crosses a split or a jump-gate step.

**The unfiltered movie.** `growth_movies.unfiltered_movies` (default `true`; webapp:
*Unfiltered movies*) also renders, per position and split, `<pos>_unfiltered_whole_chamber[_<split>].mp4`:
every tracked cell in its strain's fixed colour, with no growth rate drawn, to check the
segmentation and the strain calls against the growth movie beside it.

**When to use:** to visualise the spatial/temporal pattern of growth. The summary figures come from
`growth_analysis` and `growth_model`, not from this stage.

### `growth_radius_movies`

```bash
pixi run -e bioio friendchip growth_radius_movies --config <exp>/friendchip_config.json
```

Interface-only movies: cells within the interaction range (partner fraction ≥ threshold at the
resolved radius) coloured by growth rate, every other cell in a faint tint of its strain's colour,
greyed and drawn dark at one lightness, `NONINTERFACE_LIGHTNESS` (CIE L*), whatever the strain and
the brightness scale, and an interface cell with no growth rate at that frame in the dark unmeasured colour — one movie set per condition, written to
that distance's both-strains scope, `Growth_rates_analysis/interface_both_<R>um/movies/[<split>/]`.
With a prototroph/auxotroph pair it also writes the default scope's view to
`interface_<R>um/movies/[<split>/]`: the prototroph over the whole chamber, the auxotroph's
interface cells. Requires `proximity`, `growth_analysis` and `growth_radius_analysis` to have run:
it reads the proximity table, each condition's `manifest.json` for R, each channel's
`tracking_strack.h5` and the growth rates in `_updated.csv`. The `interface_<R>um` view is drawn
only at a distance whose scope `growth_analysis` recorded in `growth_scopes.json`. With no
`Tracking/` tree the stage fails (rc=1), unless `skip_movies` is set. Each movie directory holds a
`_movies_manifest.json` ([[Analysis Radius Correlation]] → *The interface movies drawn at that
radius* says what it records).

Its smoothing has its own keys, read the same way as `growth_movies`':
`growth_radius_movies.movie_smoothing_window` (default 3),
`growth_radius_movies.movie_smoothing_method` (default `moving_average`) and
`growth_radius_movies.movie_smoothing_min_obs` (default 1). Its
brightness reads `growth_movies.brightness_scale`. `growth_radius_movies.expt_config` is read the
way `growth_movies.expt_config` is. The movies always draw the two strains; the retired
`growth_radius_movies.channels` key is ignored, and `friendchip migrate` drops it.

**When to use:** to *see* the interface cells the radius analysis quantifies — a visual check that
the proximity metric is picking out the boundary between strains.

**What its report says:** how many movies it rendered and how many it reused from a current record,
counted apart (a fully resumed run reads *Rendered 0 …, reused N*). With `skip_movies` set (or
`friendchip reanalyse --skip-movies`, which sets it for that run only) it renders nothing and says
how many movies were due and left unrendered, so the report never certifies a render that did not
happen.

### `growth_model`

```bash
pixi run -e bioio friendchip growth_model --config <exp>/friendchip_config.json
```

The Greulich dose–response fit (half-inhibition dose, MIC), per scope, into
`<scope>/growth_model/[<split>/]`. Its table is each scope's `growth_data.csv`, so it needs
`growth_analysis`, and it runs last in `reanalyse`. It fits only the splits
`analysis.factors.dose_splits` names (every split when none is declared) and skips at rc=0, with the reason, when the grouping axis has no numeric dose. The study-wide
`growth-model` command and the fit's details: [[Command growth-model]].
→ [[Analysis Growth Model]]
