# Analysis: Radius Correlation (spatial interaction distance)

**Stage:** `growth_radius_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/radius_analysis/`

This stage asks whether a cell grows faster or slower when more partner-strain cells are near it, and
over what distance that holds. It describes the data without assuming a mechanism. Its model-based
counterpart is [[Analysis Interaction Model]].

Three results together describe growth by amount of partner and by distance:

- the **annulus sweep** of this page: growth against the partner share of each ring around the cell;
- the interaction model's screening length ℓ_s ([[Analysis Interaction Model]]);
- the `partner_effect_<R>um_whole_chamber.csv` tables ([[Analysis Growth Analysis]]).

**The annulus peak is not a second measurement of ℓ_s.** It rises more slowly than ℓ_s and shifts with
the size of the strain patches. Agreement between the two does not confirm ℓ_s.

The interface scopes of [[Analysis Growth Analysis]] are not a distance result either. Each one is a
partner-rich subset of cells, and their disks are nested.

## What you do with it

You have a co-culture and want to know whether partner cells nearby go with faster or slower growth,
before you assume any mechanism.

1. Run `growth_radius_analysis` on the co-culture. A declared monoculture is skipped with a stated
   reason (*A monoculture is a skip, not a failure*, under Reference).
2. Read three things for each channel:
   - the ring (annulus) profile, for the range;
   - the within-frame profile, for a shared time trend;
   - `spearman_partial_self` in the correlations CSV, for own-strain crowding.
3. Read the interaction range (`interaction_range_microns`) in the interaction-range table, only where
   `interaction_range_status` is `ok`. The peak radius beside it is another quantity: read it only where
   `peak_status` is `ok`.
4. For the effect of partner amount adjusted for own density and depth, read
   `partner_effect_<R>um_whole_chamber.csv` at the top of the `radius_analysis/` tree.

## Reading the figures

The base folder, `whole_chamber/radius_analysis/[<split>/]`, holds six radius profiles per channel and
the nearest-donor figure. The six are three kinds of profile, each in a Spearman and a Pearson copy
(`<stat>`). Each `distance/manual_<R>um/` folder, called a bundle here, holds the density figures.
`<prefix>` is `output_prefix` (default `partner_fraction_radius`), and `…` stands for
`_whole_chamber[_<split>]`.

| Figure | What it shows | How to read it |
|---|---|---|
| `partner_fraction_radius_<channel>_<stat>_correlation_radius_whole_chamber[_<split>].png` | Partner–growth correlation against the radius R, with the partner share taken over the whole **disk** | The disks are nested: a close-range effect is carried into every larger radius. The curve cannot say where the influence acts |
| `partner_fraction_radius_<channel>_<stat>_annulus_radius_whole_chamber[_<split>].png` | The same correlation, with the partner share taken over the **ring** between the previous swept radius and R | Read this profile for range: where it is highest, and how far out it falls to zero |
| `partner_fraction_radius_<channel>_<stat>_within_frame_radius_whole_chamber[_<split>].png` | The disk correlation after each frame's mean growth and mean partner share are removed | A disk correlation that vanishes here was a shared time trend. One that survives is spatial |
| `<prefix>_<channel>_nearest_donor….png` | Growth against the distance to the nearest partner cell, one line per level (mean over positions ± 95% CI) | The most direct view of growth against distance. It is not adjusted for own density or depth |
| `partner_growth_density_<channel>_<level token>_radius<R>….png` | Growth against the partner fraction at the bundle's radius, one figure per channel and level. Colour counts the cell-frames; the line is a straight-line fit and the Spearman r is printed | The bundle's partner-fraction bins table gives the same data as numbers |

On the six profiles:

- There is one curve per level of the grouping factor. A point is the mean over positions, and its bar
  is the 95% CI across positions.
- The dashed line is zero. Above it, cells with more partner around them grow faster. Below it, they
  grow slower.
- The enlarged marker is the first maximum of a level's curve. It is drawn even where the
  interaction-range table reports no peak, so check `peak_status`. An experiment with no grouping
  factor has one curve and no enlarged marker.
- No profile controls for own-strain crowding or for depth in the chamber.

## How to interpret

1. **The sign is an association.** Positive: the cells with more partner around them grow faster.
   Negative: they grow slower. Own-strain crowding, depth in the chamber and a dose laid out by position
   block also produce a sign. Before you call it an interaction between the strains, read
   `spearman_partial_self`, the within-frame curve, the control levels and splits, and `partner_effect`.
2. **The peak radius describes the arrangement, not a range of action.** It is the radius where the
   annulus correlation is highest, and it is not a diffusion length. Read it only where `peak_status` is
   `ok`. The mechanistic length is ℓ_s, on [[Analysis Interaction Model]].
3. **Use the own-density partial correlation** (`spearman_partial_self`) to test whether cells only grow
   better where their own strain is sparse. The total-density partial removes almost nothing in a packed
   chamber (*Additional correlation flavours*).
4. **The nearest-donor curve is a raw distance.** It carries the confounds of item 1. A fall-off with
   distance is not by itself evidence of an interaction.

## Next step

- For the screening length ℓ_s and its cross-check against the peak radius, see
  [[Analysis Interaction Model]].
- For `partner_effect` and the interface scopes, see [[Analysis Growth Analysis]].
- To see the interface cells coloured by growth, run `growth_radius_movies`
  ([[Analysis Stage Commands]] → `growth_radius_movies`).
- If a profile is still rising at the edge of the sweep, read [[Analysis Chamber Depth]] before widening
  the sweep.

## Background

### What question it answers

*Do the cells of one strain grow faster or slower when more of the other strain is near them, and
over what distance does that hold?*

For each cell, the stage measures how much of a disk of radius *R* around the cell the **partner strain**
covers. It correlates that share with the cell's growth rate and repeats this over a range of radii. The
result is one correlation per radius. The radius where the ring (annulus) correlation is highest is
reported as the **peak radius**.

The question is asked of each channel in turn. In the running example: do the mCherry cells with more GFP
around them grow faster or slower than those with less, and up to what radius?

A second, related question uses the same cells: how does growth change with the distance to the nearest
partner cell (A2, the nearest-donor analysis)?

### Where the method comes from

The sweep follows Dal Co et al. (2020), *Nature Ecology & Evolution* 4:366–375
(doi:10.1038/s41559-019-1080-2). That study grew two cross-feeding *E. coli* auxotrophs in the same kind
of chamber. It correlated each cell's growth rate with the share of partner within increasing distances
(Spearman), and called the distance where the correlation peaks the interaction range. FriendChip
inherits the sweep from the Image Analysis Applet, on which it builds.

Two steps differ from Dal Co et al.:

- FriendChip, after the Applet, measures a disk around the cell's **centroid**. Dal Co et al. measure from
  the cell's **perimeter**.
- Selecting cells by their surroundings is not in either Dal Co paper. The Applet does it with an upper
  limit: by default its growth rates keep the cell-frames whose disk is at most 70% mCherry (the cell
  itself not counted), whichever strain the cell is. FriendChip's `interface_<R>um` scopes use a lower
  limit on the **partner** share instead (0.1, 0.2 and 0.3 at 5, 10 and 15 µm by default), and keep the
  unselected whole chamber beside them.

| Piece | Origin |
|---|---|
| Growth against the partner share within *R*; the range at the correlation peak | Dal Co et al. (2020), *Nat. Ecol. Evol.* |
| Spearman's rank correlation | Spearman (1904), *Am. J. Psychol.* |
| Pearson's product-moment correlation | Pearson (1896), *Phil. Trans. R. Soc. A* |
| The partial, within-frame and annulus variants and the nearest-donor curve | Standard constructions assembled for FriendChip; no single source |

### Why it is used here

- **It assumes no mechanism.** A correlation profile describes the data without saying what carries an
  influence between cells. That makes it the first look at an experiment.
- **Ranks suit single-cell rates.** A sliding-window rate is noisy and can be negative. Spearman picks up
  any steadily rising or falling relation, and a few extreme cells barely move it. Pearson beside it shows
  when they do.
- **The chamber is the replicate.** One correlation is computed per position, and the level curves average
  positions. A chamber with many cells counts once.
- **The variants answer the chamber's own confounds:**

| Confound | Variant that answers it |
|---|---|
| In a packed chamber, more partner means less of the cell's own strain (`partner ≈ total − self`) | The partial correlation on own-strain occupancy |
| Over a split the chamber fills while growth follows the medium | The within-frame correlation |
| Disks are nested, so a close effect reaches every larger radius | The annulus, which counts each distance once |

### The mathematics

**Notation**, for cell *i* at one frame and one radius *R*:

- D_R = the disk of radius *R* (pixels) around the rounded centroid, clipped to the frame and to the
  measured chamber walls. |D_R| is its pixel count, and it **includes the cell's own pixels**.
- P_R = partner-channel mask pixels in D_R.
- O_R = own-channel mask pixels in D_R, with the cell's own label left out.
- g = the cell-frame's `growth_rate_sliding_window` (h⁻¹, signed: ln-area slope).

```
Shares (raw table)   partner_fraction  p_R = P_R / |D_R|
                     self_fraction     s_R = O_R / |D_R|
                     local_density         = (O_R + P_R) / |D_R|
                     annulus           a_R = max(0, P_R − P_R′) / max(0, |D_R| − |D_R′|)
                                       R′ = the next smaller swept radius; at the smallest, a_R = p_R;
                                       blank where the ring has no in-frame pixel

Per (position, channel, R), over the split's cell-frames that have both p_R and g
  spearman_corr              corr(rank p_R, rank g)              (average ranks for ties)
  pearson_corr               corr(p_R, g)
  spearman_partial_self      corr(e_p, e_g), e = the residual of rank p_R (or rank g) after a
                             straight-line fit on rank s_R
  spearman_partial_density   the same with local_density in place of s_R
  *_within_frame             x − x̄_t for x = p_R and x = g, x̄_t = that frame's mean;
                             then Pearson, or Spearman on the ranks of the remainders
  *_annulus                  corr(a_R, g), on ranks for Spearman
  every one is blank when either side has under 2 values or is constant

Level curve    ρ̄(R) = mean over k positions;  bar = t₀.₉₇₅,ₖ₋₁ · SD/√k   (no bar when k = 1)

Interaction range (reported), from the perimeter profile ρ̄(d) of one channel and level
  range          argmax ρ̄(d) over distances ≥ MIN_PEAK_POSITIONS positions measured;
                 kept only if ρ̄ > min_peak_correlation
  ρ̄(d)           mean over positions of Spearman(partner share within d of the
                 outline, growth), one point per cell, every PERIMETER_FRAME_STRIDE-th
                 frame, step PERIMETER_STEP_UM up to PERIMETER_MAX_UM

Ring peak, from the annulus Spearman profile ρ̄(R) of one channel and level
  peak radius    argmax ρ̄(R) over radii that ≥ MIN_PEAK_POSITIONS positions measured;
                 kept only if ρ̄ > min_peak_correlation
  weighted mean  Σ R·|ρ̄(R)| / Σ |ρ̄(R)|

Neighbourhood (cell centroids on every NEIGHBOURHOOD_FRAME_STRIDE-th frame, only cells with a
rate; R_top = the widest swept radius)
  A2   dᵢ = distance to the nearest partner centroid; Spearman and Pearson of (d, g),
       blank under 3 values;
       curve = mean g per bin, _A2_DISTANCE_BINS equal bins over [0, R_top] plus an open [R_top, ∞)

Per condition (R = one entry of distances_microns)
  partner-fraction bins   PARTNER_FRACTION_N_BINS fixed equal bins over [0, 1], the last closed;
                          per bin n, mean p_R, mean g, SD g
```

- **Which cells, and which rate.** A cell enters the sweep at a frame where
  `track_output_strack_updated.csv` gives it a `growth_rate_sliding_window`, the signed rate of the window
  centred on that frame ([[Analysis Growth Rate Metric]]). Every window of every jump-gate segment counts,
  and negative and zero rates are kept.
- **Cells with no rate.** A cell-frame with no window centred on it (near a track's start or end) is not a
  row of the raw table. Its mask pixels still count as partner or own-strain occupancy around other cells.
- **What the share is a share of.** |D_R| includes the cell's own pixels, so `partner_fraction` is a share
  of the **disk**, not of the cell's surroundings. It cannot reach 1: its ceiling is 1 minus the cell's
  own share of the disk. The effect is small (*Why the fraction is a share of the disk*, under Reference).
- **The crowding control.** `self_fraction` comes from the cell's own channel with **the cell itself left
  out**, the one own-density definition FriendChip uses. The `proximity` stage's `proximity_strack.csv`
  holds the same shares per cell-frame at the `distances_microns` distances.
- The capitalised names in the formulas are constants (*Constants*, under Reference).

### What it cannot tell you

- **What causes a correlation.** Own-strain crowding, depth, a shared time trend and a dose laid out by
  position block all give a sign. Read the controls first (*What none of the six controls for*, under
  Reference).
- **A diffusion length.** The peak radius describes the arrangement. Even agreement with ℓ_s does not
  validate ℓ_s ([[Analysis Interaction Model]] → *The length cross-check*).
- **A depth-adjusted effect.** Nothing on this page adjusts for depth. The table
  `partner_effect_<R>um_whole_chamber.csv` fits partner, own density and depth together
  ([[Analysis Growth Analysis]]).
- **Cell-level inference.** The cell-frame rows are overlapping windows of the same tracks. Only the bars
  across positions treat replicates correctly.

## Reference

### Every radius is configured in microns

| Key | Default | Effect |
|---|---|---|
| `growth_radius_analysis.radius_range_um` | `[1.3, 26]` | The swept range of radii, µm. A range written high to low is read low to high, without a message |
| `growth_radius_analysis.radius_step_um` | `2.6` | The step between swept radii, µm |
| `growth_radius_analysis.distances_microns` | `[5, 10, 15]` | The fixed distances, µm. Each is added to the sweep and gets a bundle, a `partner_effect` table and the interface scopes |
| `growth_radius_analysis.interface_threshold` | `0.1` / `0.2` / `0.3` at 5 / 10 / 15 µm | The partner share at which a cell-frame counts as interface, one cut per distance |
| `growth_radius_analysis.output_prefix` | `partner_fraction_radius` | The `<prefix>` of the sweep's and the bundles' tables and figures (below) |
| `growth_radius_analysis.density_radius_tolerance` | `1.0` | How far (µm) a condition's radius may lie from a swept radius and still be read there. The tolerance applied is the larger of this and one sweep step |
| `growth_radius_analysis.min_peak_correlation` | `0.05` | The mean annulus correlation a peak must exceed to be reported (*The peak radius*) |
| `growth_radius_analysis.selected_splits` | `null` | Restrict the stage to some splits (below) |

Set them in Pipeline Settings (*Radius sweep* and *Interface distances*) or in the config file.

**`distances_microns`**:

| Value | Meaning |
|---|---|
| Absent | 5, 10 and 15 µm |
| `[]` | No distance: no bundle, no `partner_effect` table and no interface scope. The `proximity` stage then skips at rc=0. This is the only way to turn the distances off |
| Not a list | 5, 10 and 15 µm, with one warning in the log naming the value |
| An entry that is not a number above 0 | The entry is dropped, with one warning naming it; the others are used |

**`interface_threshold`**. A wider disk reaches more of the partner, so the cuts rise with distance to keep
roughly the closest quarter of cells at each one. A single number means the same cut at every distance. At
a uniform cut, wider disks admit cells deep in their own colony, and the interface difference appears to
shrink with distance. A configured distance with no cut is an error.

**`output_prefix`** names the sweep's and the bundles' tables and figures. These keep their own names:
`interaction_index`, `partner_growth_density_*`, `partner_effect_*`, each bundle's `manifest.json`, and the
job records (`_job.json`, `_level_views_job.json`, `_split_outputs_job.json`, `_partner_effect_job.json`). Change the prefix together
with a re-run: the sweep is measured again, and the Radius Correlation tab of `explore` looks for the name
the config holds now. The warehouse and `interaction_model` find the tables under any prefix.

#### Restricting to some splits

`growth_radius_analysis.selected_splits` (Pipeline Settings → Radius sweep → *Restrict to splits*) limits
which splits the stage sweeps and fits for `partner_effect`. Blank or `null` means every split.

- `friendchip verify` checks only the selected splits' folders, and `growth_radius_movies` renders only
  their conditions.
- Folders an earlier run wrote for other splits stay on disk, neither checked nor rendered.
- In the config file the value is a JSON list (`["starvedDrug"]`). Any other value, a comma-separated
  string included, means every split, with one warning in the log. **Save Raw JSON** in the webapp refuses
  such a value and names the key.
- `growth_analysis.selected_splits` is a separate key, shared by the growth tables, `proximity` and the
  depth analysis. The time series has `growth_time_analysis.selected_splits`.

### One frame window: the split

The stage reads every frame of the split, over the two channels' common span. There is no frame-range key
for this stage.

Within that span a frame is read when **either** channel holds it. Where one channel has no cells in a
frame, the partner share of the other channel's cells is a real value, read from the masks. A channel with
no rows in the whole split is an absent channel, and nothing is measured.

### The fixed distances are the question

The stage was built to answer one question: **how do cells of each strain grow at R µm from the
partner**. `distances_microns` names those R. The same list defines the `proximity` stage's per-cell table
and `growth_analysis`'s interface scopes (`interface_<R>um`, `interface_both_<R>um`), so all three answer
at the same R. Each R is also added to the sweep, so a bundle is measured at exactly R.

### Output structure

`Growth_rates_analysis/whole_chamber/radius_analysis/` has three parts. Distance is defined over every
cell, so the tree exists for the whole chamber only.

| Part | Where | Holds |
|---|---|---|
| Top | `radius_analysis/` | `partner_effect_<R>um_whole_chamber.csv` and its record `_partner_effect_job.json`, over every split ([[Analysis Growth Analysis]]) |
| Base | `radius_analysis/[<split>/]` | The sweep tables and profiles, the interaction-range table, the nearest-donor tables and figure, `interaction_index`, and the records `_job.json`, `_level_views_job.json` and `_split_outputs_job.json` |
| Bundle | `[<split>/]distance/manual_<R>um/` | The density figures, the partner-fraction bins table and `manifest.json`, for one entry of `distances_microns` |

Each file name also carries its scope and split, as in
`partner_fraction_radius_correlations_whole_chamber_starveddrug.csv`.

**The folder name rounds R to whole micrometres**, half to even: 7.5 µm is `manual_8um` and 12.5 µm is
`manual_12um`. A density figure's `radius<R>` rounds the same way. The `manifest.json`, the `proximity`
column, the interface scope and the `partner_effect` table keep the exact R (`7p5um`).

**Two distances that round to the same name share one bundle**, measured at the first one listed. The other
gets no bundle, but keeps its own interface scope and `partner_effect` table. The stage warns in its log
and message, and records the pair in `details.distance_name_collisions`. Pipeline Settings and
`friendchip status` give the same warning before a run.

#### Files and columns

| File | Where | One row per | Columns |
|---|---|---|---|
| `<prefix>_raw….csv` | base | cell-frame × swept radius | `position`, `position_numeric`, `channel`, `track_id`, `frame`, `circle_radius` (px), `circle_radius_microns`, `partner_fraction`, `self_fraction`, `local_density` (self + partner share), `growth_rate`, `cm_concentration`, `split_descriptor`, `annulus_partner_fraction`, `level` |
| `<prefix>_correlations….csv` | base | position × channel × radius | `position`, `position_numeric`, `channel`, `circle_radius`, `circle_radius_microns`, the eight correlations (below), `n_cells`, `level`, `split_descriptor` |
| `<prefix>_interaction_range….csv` | base | channel × level | See *The peak radius* |
| `<prefix>_interaction_profile….csv` | base | position × channel × distance | `position`, `position_numeric`, `channel`, `distance_microns`, `spearman_perimeter`, `n_cells`, `level`, `split_descriptor`. The profile the reported interaction range is read from, and what `<prefix>_<channel>_interaction_profile….png` draws |
| `<prefix>_nearest_donor….csv` | base | position × channel | `channel`, `spearman`, `pearson` of growth against the distance to the nearest partner, `n_cells` |
| `<prefix>_nearest_donor_curve….csv` | base | position × channel × distance bin | `channel`, `distance_bin_lo_microns`, `distance_bin_hi_microns`, `distance_bin_microns` (blank for the open last bin), `mean_growth`, `n` |
| `<prefix>_partner_fraction_bins….csv` | bundle | position × channel × level × bin | `position`, `channel`, the level, `condition_radius_microns`, `radius_source`, `partner_fraction_bin` (0–9), `partner_fraction_lo`, `partner_fraction_hi`, `n`, `partner_fraction_mean`, `growth_rate_mean`, `growth_rate_sd` (blank for a single row), `local_density_mean` |
| `manifest.json` | bundle | — | The condition, and per (channel, level): `radius_microns`, `radius_source`, `fit_r_squared` |
| `interaction_index….parquet` | base | one value | See *The index of every radius* |

The nearest-donor tables also start with `position`, `position_numeric`, `level` and `split_descriptor`.

- **`growth_rate`** in the raw table is the cell-frame's `growth_rate_sliding_window`.
- **`track_id`** is the cell's label in the mask stack (the original track), not the jump-gate segment id
  of the lineage table's `trackID`.
- **The level is written twice in the raw table.** `cm_concentration` and `level` both hold the grouping
  level, on any axis, and they agree. The bins table names its level column after the bound factor
  (`cm_concentration` when the factor is the Cm dose or none is bound).
- **The partner-fraction bins** are `PARTNER_FRACTION_N_BINS` equal bins over 0–1, the same in every
  experiment, so a study can average them. [[Command explore]] draws the table (Radius Correlation tab),
  and [[Command growth-database]] reads it as `partner_fraction_bins`.

#### Nearest donor (A2)

The nearest-donor analysis uses cell **centroids**, not mask pixels. It reads every
`NEIGHBOURHOOD_FRAME_STRIDE`-th frame and only cells with a growth rate at that frame, as cell or as
partner. The sweep's partner share, in contrast, counts the pixels of every segmented cell.

The curve uses `_A2_DISTANCE_BINS` equal bins from 0 to the widest swept radius, the same for every
position. Distances beyond the sweep go into one open last bin, which is in the CSV but not in the figure.
The figure has one line per level, or a single line when nothing varies.

#### The index of every radius

`interaction_index_whole_chamber[_<split>].parquet` collects every condition's radii and summary values in
nine columns: `condition`, `channel`, `level`, `position`, `radius_microns`, `measured_radius_microns`,
`radius_source`, `metric`, `value`. If the Parquet write fails, a CSV of the same name is written instead.
A later successful Parquet write removes that CSV.

| `condition` | `metric` | One row per | `value` |
|---|---|---|---|
| `base` | `peak_radius_microns`, `weighted_mean_radius_microns` | channel, level (no position) | The interaction-range table's column of that name. A blank one gives no row |
| `manual_<R>um` | `resolved_radius` | channel, level | The condition's radius, µm |
| `manual_<R>um` | `spearman`, `pearson` | channel, level, position | `spearman_corr` / `pearson_corr` at that radius |

`radius_microns` is the radius the condition asked for, and `measured_radius_microns` the swept radius the
value came from. For a `manual_<R>um` condition the two agree.

**Only the `base` rows pass the sparse-chamber gate.** The per-position rows keep every position. Filter
them before you pool by level, or the chambers the per-level views leave out come back
(*A chamber too sparse to be a replicate*).

#### Additional correlation flavours (columns)

| Column | What it controls for | Use |
|---|---|---|
| `spearman_partial_self` | Own-strain occupancy | **The crowding control to read.** If it collapses toward zero while `spearman_corr` is large, the apparent partner effect was crowding |
| `spearman_partial_density` | Total occupancy (self + partner) | Weak in a packed chamber: the total barely varies there, so the value stays close to the raw correlation |
| `spearman_within_frame`, `pearson_within_frame` | Whole-frame time trends | See the plots below |
| `spearman_annulus`, `pearson_annulus` | Nested disks | See the plots below |

With `spearman_corr` and `pearson_corr` these are the eight correlations. In a full chamber partner and
own-strain occupancy are nearly complementary (`partner ≈ total − self`). A raw partner–growth correlation
is then largely a crowding correlation with its sign flipped.

A blank partial correlation is a refusal, not a zero. The covariate did not vary, or partner and self were
perfectly collinear.

### Reading the correlation-vs-radius plots

The base folder holds six figures per channel: the same chart for three partner measures (`<kind>`) and two
statistics (`<stat>`: `spearman` or `pearson`).

| `<kind>` | Partner share measured in | Columns in the correlations table |
|---|---|---|
| `correlation` | The whole **disk** of radius R | `spearman_corr`, `pearson_corr` |
| `annulus` | Only the **ring** between the previous swept radius and R | `spearman_annulus`, `pearson_annulus` |
| `within_frame` | The whole disk, after removing each frame's mean | `spearman_within_frame`, `pearson_within_frame` |

**The axes.** The x axis is R in µm: the swept radii plus each configured distance. The y axis is a
correlation coefficient. The title names the channel whose cells are described.

**One correlation.** Every cell-frame with a rate gives two numbers, its growth rate and its partner share
at radius R. They are correlated over all cell-frames of one position and channel.

**Pearson or Spearman.** Pearson measures how well a straight line fits the raw values. Spearman does the
same on ranks, so it picks up any steadily rising or falling relation. A Pearson much stronger than the
Spearman means a few outlying cells drive it.

**The three partner measures:**

- **Disk (`correlation`).** The 15 µm disk contains the 5 µm one. These curves are smooth, change slowly,
  and cannot say where the influence acts.
- **Ring (`annulus`).** Each distance counts once, so the profile asks whether partner **at** this distance
  still matters. A thin ring holds few pixels, so the profile is noisier than the disk's.
- **Within-frame (`within_frame`).** Each frame's mean growth and mean partner share are subtracted before
  correlating, so each cell is compared only with cells imaged at the same moment. Two quantities that both
  drift over a split correlate without any neighbour effect, and this removes that.

**The rings are not all one width.** Configured distances are swept radii too. On the default settings
the rings beside them are narrower (3.9–5, 5–6.5, 9.1–10, 10–11.7, 14.3–15 and 15–16.9 µm, against 2.6 µm
elsewhere). The range end is always swept, so the last default ring is 24.7–26 µm. The smallest radius is
its own disk. The peak radius and the weighted-mean radius use these radii, so changing `distances_microns`
can move both.

**Reading them together:**

| What you see | What it says |
|---|---|
| A disk correlation that vanishes within-frame | A shared time trend, not a neighbour effect |
| A disk correlation that survives within-frame | It is spatial; the ring profile says over what distance |
| A ring profile flat near zero under a disk curve that is not | The disk curve carries a close-range effect outward, or a time trend |

**What none of the six controls for:**

- **Own-strain crowding.** `spearman_partial_self` in the correlations CSV removes it. It has no figure.
- **Position in the chamber.** Local density also follows how deep in the chamber a cell sits.
  `partner_effect_<R>um_whole_chamber.csv` adjusts for own density and depth together.
- **Layout.** A dose laid out by position block moves a profile too. Compare the level curves with the
  control levels and splits, not with zero. A positive peak alone is not evidence of an interaction.

### The peak radius: a result, not a radius source

The peak radius is reported, and it sets no distance: the distances are the configured ones.

**The peak** is the radius with the highest **positive** mean annulus Spearman correlation. Only radii that
at least `MIN_PEAK_POSITIONS` positions measured count, and the peak must exceed `min_peak_correlation`.

| `peak_status` | Meaning |
|---|---|
| `ok` | A peak was found |
| `no_positive_peak` | No mean correlation exceeds `min_peak_correlation`; `peak_radius_microns` is blank |
| `too_few_positions` | No radius was measured by enough positions; `peak_radius_microns` is blank |

The interaction-range table (`<prefix>_interaction_range_whole_chamber[_<split>].csv`) has one row per
(channel, level). It is computed over the chambers the sparse-chamber gate keeps.

| Column | Meaning |
|---|---|
| `n_radii` | Radii in the profile |
| `n_positions` | The most positions at any radius |
| `interaction_range_microns` | **The reported interaction range**: where growth and the partner's share of the biomass within a distance of the cell's **outline** correlate most, one point per cell (Dal Co et al.'s estimator) |
| `interaction_range_spearman`, `interaction_range_status`, `interaction_range_n_positions`, `interaction_range_n_cells` | Its mean ρ, why there is no range (same words as `peak_status`), and what it rests on |
| `peak_radius_microns`, `peak_spearman_annulus` | The **ring peak**: the same question asked of one ring at a time, from the cell's centre. A different quantity, and the shorter of the two |
| `peak_status`, `n_positions_at_peak` | The table above, and the positions measured at the peak |
| `weighted_mean_radius_microns` | Σ r·\|ρ\| ÷ Σ \|ρ\| over the whole profile |

**The default floor is a noise floor.** A profile of pure noise still has a positive maximum somewhere. The
default sits above what noise alone typically gives, and some noise peaks still clear it. To see the noise
level on your own data, read the peaks in a split where you expect no interaction. With the floor at 0, any
positive peak is kept.

**A kept peak is not evidence of an interaction between the strains.** Compare a level's peak with the same
strain's peak at dose 0 in the same split.

**A profile that rises, peaks and falls is a result.** The peak radius describes such a hump. It may lie
near the interaction model's ℓ_s, but on simulated chambers with a planted ℓ_s that agreement happened
whatever the true ℓ_s was. The peak radius is therefore not a measurement of ℓ_s.

#### "No interaction radius here" is an answer

A group with no positive peak gets no length, and no number is filled in. The highest point of a profile
that is negative at every radius is only where the weakest negative value falls. Across doses such points
could look like a dose-dependent range. The negative profile itself is in the correlations table and the
annulus figures.

**Widening the sweep is usually the wrong response.** 26 µm is already about 43% of a 60 µm chamber. A
profile still rising there is more likely to follow chamber-scale structure than an interaction length
([[Analysis Chamber Depth]]).

#### The interface movies drawn at that radius

`growth_radius_movies` renders one movie per position and condition. Cells whose partner share reaches the
interface cut at the condition's radius are coloured by growth rate. The stage's command, smoothing and
brightness keys are on [[Analysis Stage Commands]].

| View | Cells coloured by growth | File |
|---|---|---|
| Both strains | Both strains' interface cells at R | `interface_both_<R>um/movies/[<split>/]PosNN_partner_movie_interface_both_<R>um[_<split>].mp4` |
| Default interface scope, drawn only with a prototroph/auxotroph pair | Every prototroph cell, and the auxotroph's interface cells | `interface_<R>um/movies/[<split>/]PosNN_partner_movie_interface_<R>um[_<split>].mp4` |

**What a frame shows:**

- Cells below the cut have a **faint tint** of their strain's colour (purple prototroph, yellow
  auxotroph), so you can still check the strain calls.
- An interface cell with no growth rate at that frame has the dark **unmeasured** colour.
- The caption names the condition, each channel's radius and how it was set, the channel drawn whole
  (`GFP whole chamber`) and the tint.
- Each movie spans its own split's frames. Each view has its own brightness ramp, fitted per position and
  split and shared by that split's conditions.

**Compare an interface set across levels only at one radius.** Partner share rises steeply with the
radius, so one cut at two radii selects populations of different size. A `manual_<R>um` condition uses one
radius for every level.

Which cells are at the interface comes from `proximity_strack.csv`, at the condition's exact radius. The
two strains' channel folders are found by name; other folders under `Tracking/PosNN/` are ignored.

**When a movie is missing:**

| Situation | Result | Where it is named |
|---|---|---|
| The proximity table has no cell of the split, or lacks the condition's distance (re-run `proximity`) | Skip | `positions_skipped_no_interface_data`, and `skipped` in the directory's `_movies_manifest.json` |
| The condition's frame span holds nothing to draw | Skip | `positions_no_movie_produced`, and `skipped` |
| One strain was never tracked at the position | Skip | `positions_without_labels` |
| A frame or the encoding fails | rc=1 | `details.movies_lost` |
| A strain's `tracking_strack.h5` is missing, unreadable or does not match its frame record (run `lineage` again) | rc=1. None of the position's interface movies is drawn; on a tree tracked per split, only that split's movies are lost | `details.movies_lost`, and `movies_lost` in `_movies_manifest.json`, with the reason |
| One split's label frames are another size than the first split's: the crop was redrawn and only some splits were tracked again (run `tracking`, then `lineage`, again for the position) | rc=1. That split's movies are lost, the others are drawn | The stage message, with both sizes, and the two places above |
| No distance for a condition in `interface_threshold`, or a second condition at the same radius | The condition is skipped | The log |

A run that can render nothing at all ends rc=1. The stage message names a position only when it got no movie
under any condition.

**What `_movies_manifest.json` records** beside the movies:

| Field | Meaning |
|---|---|
| `condition`, `view` | The bundle the radius came from, and which of the two views |
| `radii_microns` | The radius each movie was rendered at. Read this one: the bundle's own `manifest.json` names the current radii |
| `partner_fraction_threshold` | The interface cut |
| `skipped`, `positions_without_labels`, `movies_lost` | The positions with no movie, and why |

A movie is in the manifest only if it is on disk. `friendchip verify` reports the skips, and counts a lost
movie as missing until a run draws it.

**Old movies are removed** when their position rendered last time and not this time, in a directory where
this run rendered something. A condition where the run rendered nothing clears nothing. A movie the run
owed and lost keeps its older file, which the manifest no longer names.

**`--test`** renders the first position only, `_TEST_FRAMES_PER_MOVIE` frames of each movie and therefore
some of every split, under `Growth_rates_analysis/Verifications/`.

**Which movies a re-run renders again.** A movie whose record still matches is kept. The log names each
movie (`Running interface_both_10um/Pos01 (starved)`) with the reason.

| What changed | Movies rendered again |
|---|---|
| A split's growth, label or proximity tables, or its frames | That split's. On a position tracked over the whole movie, its splits share one label stack and one proximity table, so all of them |
| A distance added to a split, or an `interface_threshold` cut | Every movie of that split and view: they share one brightness ramp |
| The caption, the colours (the sheet's cell types or `growth_radius_movies.expt_config`), the smoothing keys or `growth_movies.brightness_scale` | Every movie |
| An upgrade from a FriendChip version that recorded less | Every movie, once. `friendchip plan` says so, and `friendchip verify` calls them stale until then |
| `--force`, for use after changing the drawing code | Every movie |

With `--positions`, what the record says of the other positions is carried over.

#### A monoculture is a skip, not a failure

Partner proximity needs two fluorescence channels. The **sample sheet** decides whether the experiment has
a partner, from the strains declared at the selected positions. `channels.selected` is read only when the
sheet cannot say.

- A declared monoculture is skipped at rc=0 with a stated reason, even with no `Tracking/` folder, and its
  verification passes.
- A declared co-culture with a channel missing on disk fails.

The interface movies follow the same rule.

#### Which positions the message names as lost

*"N without partner data in any split"* names positions that produced nothing under every split. The
message counts positions and position-splits separately (*"10 position(s) OK (30 position-split(s))"*). In
`details`, `positions_ok` counts position-splits and `positions_with_output` counts positions.

#### A chamber too sparse to be a replicate

Three gates leave chambers out of the **per-level** views: the level curves, the interaction-range table,
the nearest-donor figure, the density figures and `partner_effect`. The per-position tables (correlations,
raw, nearest-donor, partner-fraction bins) keep every row.

| Left out | Rule | Named in |
|---|---|---|
| A sparse chamber | Its `cells_per_frame_median` for that split in the whole chamber's `growth_data.csv` is below `growth_analysis.min_cells_per_frame` (default 20, `0` = off) | `details.sparse_excluded`, the log and the stage message |
| Both strains of a pair with either strain sparse | Where the coupled gate is armed ([[Analysis Growth Analysis]] → *A pair leaves together*) | `details.coupled_excluded` |
| A position you declared excluded | `growth_analysis.excluded_positions`, with a reason; both strains ([[Analysis Growth Analysis]] → *A position you exclude*) | `details.declared_excluded`, and each per-level figure's foot caption |

A level's curve averages its positions, so a chamber with a couple of cells per frame would weigh as much
as a full one. A level left with no position draws no curve, and the log says so. With no `growth_data.csv`
the sparse gate cannot run, and `details.sparse_gate_notes` says so.

#### The grouping axis

Every per-level view follows the factor bound to `analysis.factors.group_by`: a dose, a medium or a strain
pairing ([[Experiment Factors]]). No view here needs a numeric axis.

### What a re-run measures again

The sweep is the slow part (about 2 h for a split). A split's sweep is reused only when its two records,
its raw table and its correlations table all match:

| What changed | What happens |
|---|---|
| The split's inputs or a sweep setting | Measured again (`_job.json`) |
| `growth_analysis.min_cells_per_frame`, a declared exclusion, or the pairing of the coupled gate | Measured again (`_level_views_job.json`) |
| Any position's grouping level: a changed dose, two positions swapped, a map added or removed | Measured again. The log says that the grouping map changed and names the moved positions. Figures for a level that no longer exists are removed |
| The last run was stopped or failed part-way | Measured again: the records are written only when every output of the split is on disk |
| Only what the outputs beside the sweep are drawn from (below) | The sweep is reused. The radius profiles, the interaction-range table, the bundles and the index are drawn again from it. The nearest-donor tables and figure stay as they were |
| Nothing | The split is kept whole, and `details.splits_reused` names it |

**What the other outputs are drawn from.** `_split_outputs_job.json` records it, with every file of the split:

- the sweep's raw and correlations tables;
- `min_peak_correlation`, `density_radius_tolerance` and `output_prefix`;
- the chambers of **this** split that the sparse or coupled gate left out, which can move with `growth_data.csv` while the
  threshold stays;
- the grouping factor and its levels, the channels' colours and names, and a chamber's shown name;
- the chamber depth, the crop's height and the measured back wall.

A split analysed before this record existed is drawn once more, not measured. After changing the code that draws these files, use
`--force`: it measures and draws every split.

`friendchip plan` counts the sweeps: it reports a split that will be measured again, not one that will only be drawn. `friendchip
verify` calls the output stale in both cases.

**`partner_effect` is fitted again on every run**, because it reads every split. Its own record,
`_partner_effect_job.json`, lies beside its tables. A change to any of
these makes the tables stale until the stage is re-run:

- the sparse threshold, the pairing or a declared exclusion;
- `analysis.factors.dose_splits`, on a grouped experiment that declares some;
- the grouping factor, or a switch between grouped and ungrouped;
- the measured back wall of a position the run analysed ([[Analysis Chamber Depth]] → *Anchoring to the
  back wall*). A position `positions.selected` leaves out is neither measured nor recorded.

**Superseded files are removed.**

- An optional table with a fixed name is removed, with a line in the log, when a successful run has nothing
  to write for it. Two doses becoming one is an example. The removal needs the table's input to be
  available, so the reuse case above is untouched.
- Each run removes, from the folder it writes, the interaction-range, raw and correlations tables written
  under another `output_prefix`, for the same split or in the older spelling without scope and split. A raw or
  correlations file in that older spelling goes only when its header is a sweep table's (a `channel` and a
  radius column): your own `notes_raw.csv` stays.

### Why the fraction is a share of the disk

`partner_fraction` divides by the whole disk, the cell's own pixels included. The cell's own pixels fill
3–7% of a 5 µm disk (about 12% only for cells over 12 µm). Dividing by the disk minus the cell instead moves
the growth-against-partner slope by about 5%.

### Constants

| Constant | Value |
|---|---|
| `friendchip.runners.growth_radius_analysis.MIN_PEAK_POSITIONS` | 2 (positions at a radius) |
| `friendchip.runners.growth_radius_analysis.NEIGHBOURHOOD_FRAME_STRIDE` | 15 (every Nth frame for the centroid analyses) |
| `friendchip.runners.growth_radius_analysis._A2_DISTANCE_BINS` | 8 (equal distance bins) |
| `friendchip.runners.growth_radius_analysis.PARTNER_FRACTION_N_BINS` | 10 (bins over 0–1) |
| `friendchip.runners.growth_radius_movies._TEST_FRAMES_PER_MOVIE` | 10 (frames per movie, under `--test`) |

## Edge cases

### Output from an older FriendChip version

| What you have | What to do |
|---|---|
| A `distance/auto/` bundle, whose radius differed per channel and level | Nothing. The next run removes it. `growth_radius_movies` skips and names it until then. Its movies cannot be compared across levels |
| An `interaction_index` with `radius_source = 'refused'` | Drop the rows where `radius_source = 'refused'` and `metric != 'resolved_radius'`: they are labelled radius 0 and are not results |
| A range table with `correlation_length_um`, `amp`, `fit_r_squared`, `profile_monotone` or `correlation_length_usable` | These belong to the retired correlation length ξ. Do not read them; the next run rewrites the table without them |
| A `manual_<R>um/` bundle whose values were measured at the nearest swept radius (3.9 µm for `manual_5um/` on the old default sweep) | Re-run the stage |
| A tree grouped by a factor that is not a dose, with every level pooled as one | Re-run the stage. The pooled numbers are wrong and nothing in them shows it |
| A sweep that read only frames both channels hold | The next run measures it again |
| No partner-fraction bins table | Re-run the stage. The sweep is reused and the bundles are redrawn |
| A `radius_analysis/` folder at the root of `Growth_rates_analysis/` | It is not read, and a run names it as stale. The first run of the stage measures again |
| Movies in a bundle folder, with `_whole_chamber` in the name | A run of `growth_radius_movies` removes them and renders them in their scope |
| A `plots/` family of interface figures and tables in a bundle | Read the same figures in the interface scopes (`<scope>/plots/`), where `growth_analysis` draws them. A run of `growth_radius_movies` removes the old copies |

### Config keys from an older version

`friendchip migrate` rewrites these, and `config_health()` lists the removed ones under `superseded_keys`.

| Key | What happens |
|---|---|
| `radius_range`, `radius_step` (pixels) | Converted to `radius_range_um` and `radius_step_um` with the config's own pixel size. The sweep does not move |
| `configs` (a list of radii in pixels) | Merged into `distances_microns`, then removed |
| `growth_radius_movies.partner_fraction_threshold` | Replaced by `growth_radius_analysis.interface_threshold` |
| `interface_threshold` of `0.1`, the older default | Rewritten to the per-distance cuts. Any other single number stays a uniform cut |
| `min_peak_correlation` of `0` in a config older than schema 11 | Rewritten to the default. Set `0` again to accept any positive peak |
| `mixing_radius_microns`, `growth_radius_analysis.mixing_frame_stride`, `growth_radius_analysis.exclude_self`, `growth_analysis.exclude_self`, `growth_analysis.circle_radius` | Removed; nothing reads them |
| `growth_radius_movies.channels`, `growth_radius_movies.radius_tolerance_microns`, `growth_radius_movies.radius_analysis_prefix` | Removed; the movies always draw the two strains at the exact radius |

### Retired analyses

Nothing writes the files below now. Every run removes them from the directories it writes. A run that ends
at rc=0 also removes them from every other split and distance folder on disk. The log names each file, and
`retired_files_removed` lists those outside the directories the run wrote. A `--test` run removes nothing
from the real tree.

| Analysis | Files removed | Read instead |
|---|---|---|
| Dose × proximity | `<prefix>_dose_proximity_interaction….csv`, `<prefix>_<channel>_dose_proximity_r<R>….png` | `partner_effect` ([[Analysis Growth Analysis]]). The old fit had no chamber term and far too narrow intervals |
| Correlation length ξ | `<prefix>_<channel>_interaction_range….png` | The peak radius, or ℓ_s ([[Analysis Interaction Model]]) |
| Strain mixing | `<prefix>_mixing….csv`, `<prefix>_mixing_vs_<factor>….png`, `<prefix>_mixing_vs_time….png` | — |
| Interaction matrix and time lag | `<prefix>_interaction_matrix….csv`, `<prefix>_interaction_matrix[_<level>]….png`, `<prefix>_time_lag….csv`, `<prefix>_time_lag….png` | — |
| Mark correlation | `<prefix>_mark_correlation….csv`, `<prefix>_<channel>_mark_correlation….png` | — |

The warehouse leaves out an older index's `assortment_index`, `a3_spearman_neighbour_<channel>` and
`a5_spearman_lag<L>` rows, and no longer has a `radius_mark_correlation` table.
