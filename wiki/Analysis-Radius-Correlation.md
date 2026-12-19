# Analysis: Radius Correlation (spatial interaction distance)

**Stage:** `growth_radius_analysis` · **Env:** `bioio` · **Output:** `Growth_rates_analysis/whole_chamber/radius_analysis/`

The spatial-interaction workhorse. It answers: **does a cell grow faster (or slower) when it has more
partner-strain cells nearby, and over what distance does that hold?** This is the model-free,
data-driven description of how growth and partner proximity go together over distance. (Its mechanistic counterpart is
[[Analysis Interaction Model]].)

**The headline amount × distance readout** is this page's **annulus** sweep together
with the interaction model's ℓ_s and `partner_effect_<R>um_whole_chamber.csv`. The annulus sweep
counts each distance once (growth against the partner occupancy of each ring). Its peak radius is
not a second measurement of ℓ_s: it rises with ℓ_s only sublinearly and is shifted by the patch scale, so
agreement with ℓ_s does not confirm it. The interface scopes of [[Analysis Growth Analysis]] are a partner-rich subset of
cells, not this: their discs are nested.

## What you do with it

You have a co-culture and want to know whether a cell grows faster or slower when more of the
partner strain is near it, and over what distance that holds, before assuming any mechanism.

- Run the `growth_radius_analysis` stage on the co-culture; a declared monoculture is a stated skip
  (*A monoculture is a skip, not a failure*, under Reference).
- Read the ring (annulus) profile for range, the within-frame profile for whether a correlation is
  a shared time trend, and `spearman_partial_self` in the correlations CSV for own-strain crowding.
- Read the peak radius in the interaction-range table only where `peak_status` is `ok`.
- For the growth effect of partner amount adjusted for own density and depth, read
  `partner_effect_<R>um_whole_chamber.csv` at the top of the `radius_analysis/` tree.

## Reading the figures

The base folder, `whole_chamber/radius_analysis/[<split>/]`, holds six radius profiles per channel
(three kinds, each in a Spearman and a Pearson copy, `<stat>`) and the nearest-donor figure; each
`distance/manual_<R>um/` bundle holds the density panels. `<prefix>` is `output_prefix` (default
`partner_fraction_radius`), and `…` stands for `_whole_chamber[_<split>]` (*Files and columns*,
under Reference).

| Figure | What it shows | How to read it |
|---|---|---|
| `partner_fraction_radius_<channel>_<stat>_correlation_radius_whole_chamber[_<split>].png` | The partner↔growth correlation against the radius R, the partner share taken over the whole **disk**; one curve per level, each point the mean over positions with its 95% CI | The disks are nested, so a close-range effect is carried into every larger radius: this curve cannot say where the influence acts |
| `partner_fraction_radius_<channel>_<stat>_annulus_radius_whole_chamber[_<split>].png` | The same correlation, the partner share taken over the **ring** between the previous swept radius and R | The profile to read for range: where it is highest, and how far out it falls to zero. The enlarged marker is the curve's first maximum |
| `partner_fraction_radius_<channel>_<stat>_within_frame_radius_whole_chamber[_<split>].png` | The disk correlation after each frame's mean growth and mean partner share are removed | A disk correlation that vanishes here was a shared time trend; one that survives is spatial |
| `<prefix>_<channel>_nearest_donor….png` | Growth against the distance to the nearest partner-strain cell (A2), one line per level | The most direct view of growth against distance, with no own-density or depth adjustment |
| `partner_growth_density_<channel>_<level token>_radius<R>….png` | Growth against the partner fraction at the bundle's radius, as a density of cell-frames, one panel per channel and level | The bundle's partner-fraction bins table is its readable form |

The dashed line on a profile is zero. A positive correlation says the cells with more partner around
them grow faster, a negative one slower. None of the six profiles controls for own-strain crowding
or for depth in the chamber (*Reading the correlation-vs-radius plots*, under Reference).

## How to interpret

1. **Sign of the correlation.** Positive: the cells with more partner around them grow faster;
   negative: slower. It is an association. Own-strain crowding (in a packed chamber partner ≈
   total − self), depth in the chamber and a dose laid out by position block produce a sign too, so
   read `spearman_partial_self`, the within-frame curve, the control levels and splits, and
   `partner_effect` before calling it an interaction between the strains.
2. **The peak radius describes the arrangement, not a range of action.** It is where the annulus
   correlation is highest, read only where `peak_status` is `ok`; it is not a diffusion length.
   The mechanistic length is [[Analysis Interaction Model]]'s ℓ_s.
3. **Use the own-density partial correlation** (`spearman_partial_self`) to rule out "they just grow
   better where their own strain is sparse". The total-density partial removes almost nothing in a
   packed chamber (see *Additional correlation flavours*).
4. **A2 nearest-donor** is the most intuitive plot: it shows directly how growth changes with the
   distance to the nearest partner. It is a raw distance with no own-density or depth adjustment,
   so it carries the confounds of item 1; a fall-off with distance is not by itself evidence of an
   interaction.

## Next step

- For the mechanistic screening length ℓ_s, and its cross-check against the peak radius, see
  [[Analysis Interaction Model]].
- For `partner_effect` and the interface scopes, see [[Analysis Growth Analysis]].
- To see the interface cells coloured by growth, run `growth_radius_movies`
  ([[Analysis Stage Commands]] → `growth_radius_movies`).
- If a profile is still rising at the edge of the sweep, read [[Analysis Chamber Depth]] before
  widening it.

## Background

### What question it answers

*Do the cells of one strain grow faster or slower when more of the other strain is near them, and
over what distance does that hold?* For each cell, the stage measures how much of a disk of radius
*R* around it the **partner strain** covers, correlates that share with the cell's growth rate, and
repeats this over a range of radii. The result is one correlation per radius. The radius where the
ring (annulus) correlation peaks is reported as the **interaction length**. It describes how the
strains are arranged around a growing cell; it is not a measurement of the diffusion length ℓ_s
(for that, see [[Analysis Interaction Model]]). The
other outputs ask related questions of the same cells: how growth changes with the distance to the
nearest partner (A2).

In the running example the question is asked of each channel in turn: do the mCherry cells with
more GFP around them grow faster or slower than those with less, and up to what radius does that
hold? The answer is one correlation per radius. Its sign and reach describe how the strains sit
around the growing cells; what produces them (a partner effect, crowding, depth in the chamber) is
for the controls below and [[Analysis Interaction Model]] to separate.

### Where the method comes from

The sweep follows Dal Co et al. (2020), *Nature Ecology & Evolution* 4:366–375
(doi:10.1038/s41559-019-1080-2). That study grew two cross-feeding *E. coli* auxotrophs in the
same kind of chamber, correlated each cell's growth rate with the share of partner within
increasing distances (Spearman), and called the distance where that correlation peaks the
interaction range. FriendChip inherits the sweep from the Image Analysis Applet, on which it builds.
One measurement differs: FriendChip (after the Applet) measures a disk around the cell's
**centroid**, while Dal Co measure from the cell's **perimeter**. Selecting interface cells by this
fraction (the `interface_<R>um` scopes) is FriendChip's own step: neither Dal Co paper selects them.

| Piece | Origin |
|---|---|
| Growth against the partner share within *R*; the range at the correlation peak | Dal Co et al. (2020), *Nat. Ecol. Evol.* |
| Spearman's rank correlation | Spearman (1904), *Am. J. Psychol.* |
| Pearson's product-moment correlation | Pearson (1896), *Phil. Trans. R. Soc. A* |
| The partial, within-frame and annulus variants and the nearest-donor curve | standard constructions assembled for FriendChip; no single source |

### Why it is used here

- **It assumes no mechanism.** A correlation profile describes the data without saying what
  carries an influence between cells, which makes it the first look at an experiment.
  [[Analysis Interaction Model]] is the model-based counterpart.
- **Ranks suit single-cell rates.** A sliding-window rate is noisy and can be negative. Spearman
  picks up any steadily rising or falling relation, and a few extreme cells barely move it; Pearson
  beside it shows when they do.
- **The chamber is the replicate.** One correlation is computed per position, and the level curves
  average positions, so a chamber with many cells counts once.
- **The variants answer the chamber's own confounds.** In a packed chamber more partner means less
  of the cell's own strain (`partner ≈ total − self`), hence the partial correlation on own-strain
  occupancy. Over a split the chamber fills while growth follows the medium, hence the
  within-frame version. Disks are nested, so a close effect is carried to every larger radius,
  hence the annulus, which counts each distance once.

### The mathematics

**Notation**, for cell *i* at one frame and one radius *R*:

- D_R = the disk of radius *R* (pixels) around the rounded centroid, clipped to the frame. |D_R|
  is its in-frame pixel count, and it **includes the cell's own pixels**.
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

Interaction range, from the annulus Spearman profile ρ̄(R) of one channel and level
  peak radius    argmax ρ̄(R) over radii that ≥ MIN_PEAK_POSITIONS positions measured;
                 kept only if ρ̄ > min_peak_correlation
  weighted mean  Σ R·|ρ̄(R)| / Σ |ρ̄(R)|

Neighbourhood (cell centroids on every NEIGHBOURHOOD_FRAME_STRIDE-th frame, only cells with a
rate; R_top = the widest swept radius)
  A2   dᵢ = distance to the nearest partner centroid; Spearman and Pearson of (d, g);
       curve = mean g per bin, _A2_DISTANCE_BINS equal bins over [0, R_top] plus an open [R_top, ∞)

Per condition (R = one entry of distances_microns)
  partner-fraction bins   PARTNER_FRACTION_N_BINS fixed equal bins over [0, 1], the last closed;
                          per bin n, mean p_R, mean g, SD g
```

- **Which cells, and which rate.** A cell enters the sweep at a frame only where its lineage table
  (`track_output_strack_updated.csv`) gives it a growth rate there: `growth_rate_sliding_window`,
  the signed rate of the sliding window centred on that frame ([[Analysis Growth Rate Metric]]),
  taken from every window of every jump-gate segment. Negative and zero rates are kept; there is no
  positive-only selection. A cell-frame with no rate (no kept window is centred on it, as near a
  track's start or end) is not a row of the raw table, but its mask pixels still count as partner
  and own-strain occupancy around the cells that are.
- **What the fraction is a share OF.** Because |D_R| includes the cell's own pixels,
  `partner_fraction` is the share of the **disk** covered by partner, not the share of the cell's
  **surroundings** (disk minus the cell): it cannot reach 1, and its ceiling is 1 − the cell's own
  share of the disk. The cell's own pixels are never in the numerator, which counts the other
  channel's mask. The effect is small (*Why the fraction is a share of the disk*, under
  Reference), so the disk is kept deliberately. `self_fraction` (the crowding control) is taken from the
  cell's own channel with **the cell itself left out**, the one own-density definition FriendChip
  uses everywhere. The same numbers per cell-frame, at the `distances_microns` distances, are in
  the `proximity` stage's `proximity_strack.csv`.
- The fixed numbers in these formulas are module constants (*Constants*, under Reference).

### What it cannot tell you

- **What causes a correlation.** Own-strain crowding, depth in the chamber, a shared time trend and
  a dose laid out by position block all give a sign. Read the controls first (*How to interpret*
  item 1, and *What none of the six controls for* under *Reading the correlation-vs-radius plots*).
- **A diffusion length.** The peak radius describes the arrangement; even agreement with ℓ_s
  does not validate it (*The peak radius*; [[Analysis Interaction Model]] → *The length
  cross-check*).
- **A depth-adjusted effect.** Nothing on this page adjusts for depth;
  `partner_effect_<R>um_whole_chamber.csv` fits partner, own density and depth together
  ([[Analysis Growth Analysis]]).
- **Cell-level inference.** The cell-frame rows are overlapping windows of the same tracks; only
  the across-position bars treat replicates correctly.

## Reference

### The distances are the configured ones

> **The distances are the configured ones.** An older FriendChip version also wrote a derived
> `auto` condition (`distance/auto/`); it is no longer produced, and the next run removes a bundle
> an older version left. Passages below that mention `auto` describe such older output.

### The correlation length ξ is retired

> **The correlation length ξ is retired.** An older FriendChip version also fitted an exponential
> decay length ξ to the annulus profile (`correlation_length_um` and its gate in the
> interaction-range table, and a `<prefix>_<channel>_interaction_range….png` figure). It was a
> measurement in almost no group (an exponential cannot describe a humped profile), so nothing
> writes it now; see *Retired analyses*. The physical **screening length ℓ_s** belongs to
> [[Analysis Interaction Model]].

### Every radius is configured in microns

The sweep is
`growth_radius_analysis.radius_range_um` (default **1.3 – 26 µm**) in steps of
`radius_step_um` (default **2.6 µm**), beside `distances_microns`. A config from an older version holding `radius_range` /
`radius_step` in **pixels** (config schema 6 moved them to µm) is converted on its next
migration with its own `growth_analysis.pixel_size_um`, so its sweep does not move. The default
equals a 10–200 px / 20 px sweep at 0.13 µm/px. A range written high to low (`[26, 1.3]`) is read
low to high, without a message.

**`distances_microns`** (Pipeline Settings → *Interface distances*) is a list of µm. Absent from
the config, it means **5, 10, 15**; an explicit empty list `[]` means none, which is the only way to
turn the distances off: no bundle, no `partner_effect` table and no interface scope, so the whole
chamber only, and the `proximity` stage skips at rc=0 with nothing to measure. A value that is not a
list means 5, 10, 15, and an entry that is not a number, or is not above 0, is dropped; either
way the stage log carries one warning naming the value, and the run goes on with what is left.
Each bundle's folder names its R rounded to whole micrometres (see *Per-condition* below).

The per-pixel `configs` radius list is merged into `distances_microns` by the same migration (its
whole-micron names deduplicated, the µm distance winning) and removed. `growth_analysis.circle_radius`
(100 px — 13 µm, which is none of 5/10/15) belonged to a density filter that no longer exists and is removed too.

The interface threshold is `growth_radius_analysis.interface_threshold` (replacing the older
`growth_radius_movies.partner_fraction_threshold`): one cut per distance, default **0.1 / 0.2 / 0.3 at 5 / 10 / 15 µm** — a wider circle reaches more of the partner, so each distance keeps roughly the closest quarter of cells. Measured, not guessed: over four experiments (82 split × strain × dose groups) the cut that keeps the closest 25 % has median 0.09 / 0.22 / 0.30, rounded here; the quarter is anchored on what a uniform 0.1 keeps at 5 µm. A uniform 0.1 keeps ~38 % of cells at 10 µm and ~51 % at 15 µm, so the wider circles admit cells deep in their own colony and the interface premium looks as if it shrinks with distance; under the per-distance cuts it does not. One number still means the same cut everywhere; a configured distance with no cut is an error. Schema 7 rewrites a stored scalar 0.1
(the uncalibrated older default) to these cuts; any other scalar is kept as a uniform choice.

**Removed keys.** `mixing_radius_microns` was accepted in the config and never read, and
`growth_radius_analysis.mixing_frame_stride` went with the strain-mixing index (see *Retired
analyses*); the centroid analyses now sample every `NEIGHBOURHOOD_FRAME_STRIDE`-th frame, the
key's old default. Both are removed (`config_health()` reports them under `superseded_keys`;
`friendchip migrate` drops them). `growth_radius_analysis.exclude_self` is removed too, never read. (`growth_analysis.exclude_self`
went with the density filter in schema 6: own-strain density ALWAYS leaves the focal cell out.)

**Restricting to some splits.** `growth_radius_analysis.selected_splits` (Pipeline Settings →
Radius sweep → *Restrict to splits*, comma-separated split names; blank or `null` = every split, the
default) limits what a run of this stage sweeps and fits for `partner_effect` to those splits.
`verify` and `growth_radius_movies` read the same list: `verify` checks only the selected splits'
folders under `whole_chamber/radius_analysis/`, and the movies render only the selected splits'
conditions. Folders an earlier run wrote for other splits stay on disk; they are neither checked
nor rendered, and nothing removes them. In the config file it is a JSON list (`["starvedDrug"]`); any other value,
a comma-separated string included, also means every split, and the run's log names the key and
the value once (a warning). The webapp's **Save Raw JSON** refuses such a value and names the key.
It is separate from `growth_analysis.selected_splits`,
which the growth tables, `proximity` and the depth analysis share (the time series has its own,
`growth_time_analysis.selected_splits`).

**The other sweep settings** (Pipeline Settings → Radius sweep, or the `growth_radius_analysis`
section of the config file):

| Key | Default | Effect |
|---|---|---|
| `growth_radius_analysis.output_prefix` | `partner_fraction_radius` | The `<prefix>` the sweep's and the bundles' tables and figures start with (`<prefix>_raw.csv`, `<prefix>_correlations.csv`, the bundles' `<prefix>_partner_fraction_bins.csv`, …). Not prefixed: `interaction_index`, the density panels (`partner_growth_density_*`), `partner_effect_*`, each bundle's `manifest.json` and the job records (`_job.json`, `_level_views_job.json`, `_partner_effect_job.json`). The sweep is reused only when its raw and correlations tables exist under the current prefix, so a new prefix re-measures. The warehouse and `interaction_model` find the tables under any prefix; a re-run removes the range, raw and correlations tables another prefix left in its folder (*The peak radius*), and the `explore` notebook's Radius Correlation tab reads this key from the experiment's config. Change it together with a re-run of this stage: the notebook looks for the name the config holds now |
| `growth_radius_analysis.density_radius_tolerance` | `1.0` | How far (µm) a condition's radius may lie from a swept radius and still be read at it. The tolerance applied is the larger of this and one sweep step, so on the default grid it is the step |
| `growth_radius_analysis.min_peak_correlation` | `0.05` | The mean annulus correlation a group's peak must exceed to be reported; see *The peak radius* |

### One frame window: the split

The analysis reads every frame of the split it is run for, over the two channels' common span.
Within it a frame is read when **either** channel holds it (the proximity stage's rule): a frame
where one channel has no
rows is a real partner share for the other channel's cells, read from the masks. A channel with no
rows at all in the split is an absent channel and measures nothing. Reading only the frames both
channels hold (the intersection) would instead drop a channel's cell-frames wherever the other
channel's rows stop, typically where one chamber is too sparse to track while its partner is not;
the two rules agree wherever both channels cover the same frames. A sweep written by an older
FriendChip version (which intersected) re-measures.
There is no per-stage frame range (`growth_radius_analysis.frame_range` is not read): narrowing
only the correlation sweep would leave the point-pattern outputs on
every frame, two frame populations in one bundle. The window is the split alone, resolved once
per position and applied to both channels' tables before any consumer sees them.

### Output structure

A distance-**independent base** plus per-condition `distance/<condition>/` bundles:

#### Base (always)
| Output | What it is |
|---|---|
| correlation-vs-radius sweep CSVs + plots | partner↔growth correlation (Spearman & Pearson) as a function of radius |
| **A1 — interaction-range table** | the peak radius and the weighted-mean radius of the annulus correlation profile per (channel, level); see *The peak radius* |
| **A2 — nearest-donor** | growth vs distance to the nearest partner-strain cell, binned on a **fixed** physical-distance grid spanning the swept radii — shared by every position, so a point's error bar really is across positions. Donor distances beyond the swept range get one open `[max, ∞)` bin: counted in the CSV (`distance_bin_lo_microns` / `distance_bin_hi_microns`), not drawn, because an open interval has no centre |
| `interaction_index.parquet` | one long table of every condition's radii and summary statistics (columns and metrics under *Reading `interaction_index`* below). A CSV of the same name is written only when the Parquet write fails, and removed once Parquet lands |

> **Reading `interaction_index`.** `radius_microns` is the radius the condition *asked for*;
> `measured_radius_microns` is the swept radius the value actually came from. Every configured
> distance is added to the sweep, so for a `manual_<R>um` condition they agree; they differ in an
> index from an older version's `auto` condition, whose radius was fitted and so landed between
> grid steps and snapped. A group that condition **refused** carries its `resolved_radius` row and
> nothing else — no Spearman, no Pearson. In an index from an older version the snap could also be
> applied to a refusal's radius of 0 (on the default grid the smallest swept radius, 1.3 µm, is
> inside the snap tolerance of zero), so a refused group came out with real correlation rows
> labelled `radius_microns=0, radius_source=refused`. In such an index, drop the rows where `radius_source = 'refused'` and `metric != 'resolved_radius'`.

`interaction_index_whole_chamber[_<split>].parquet` has nine columns: `condition`, `channel`,
`level`, `position`, `radius_microns`, `measured_radius_microns`, `radius_source`, `metric`,
`value`. One row is one value:

| `condition` | `metric` | One row per | `value` |
|---|---|---|---|
| `base` | `peak_radius_microns`, `weighted_mean_radius_microns` | channel, level (no position) | the interaction-range table's column of that name; a blank one gives no row |
| `manual_<R>um` | `resolved_radius` | channel, level | the condition's radius, µm |
| `manual_<R>um` | `spearman`, `pearson` | channel, level, position | `spearman_corr` / `pearson_corr` of the correlations table at that radius |

**Only the `base` rows pass the sparse-chamber gate.** They come from the interaction-range table,
which is built from the gated level curves; every per-position row comes from a table that keeps
every position (see *A chamber too sparse to be a replicate*). Pooling the per-position rows by
level brings back the chambers the per-level views leave out; filter them first.

#### Per-condition `distance/<condition>/`
- density panels.
- **`<prefix>_partner_fraction_bins_whole_chamber[_<split>].csv`** — growth per **fixed** partner-fraction bin
  (`PARTNER_FRACTION_N_BINS` equal bins over 0–1) at this condition's radius, one row per (position, channel, level, bin)
  with `n`, `partner_fraction_mean`, `growth_rate_mean`, `growth_rate_sd` and
  `local_density_mean`. It is the readable form of the density panels: the per-cell table
  behind them is gigabytes per split, so no notebook or warehouse can open it. The bins are
  fixed rather than quantiles because quantile centres land
  somewhere different in every experiment, and a study cannot average curves whose x differs.
  Read by [[Command explore]] (Radius Correlation tab) and ingested by [[Command growth-database]]
  as `partner_fraction_bins`. An experiment analysed by an older version gains it on a
  re-run, which reuses the sweep and only redraws the condition bundles.
- **What a reuse run redraws, and what it leaves.** When the per-split sweep is reused (the
  raw and correlations CSVs are current, and no position's grouping level moved: see *The grouping
  axis*), the density and partner-fraction
  outputs are recomputed from that reused table and their figures are refreshed: the whole
  bundle. The base nearest-donor (A2) tables are computed from the cell centroids, read only on
  the recompute path, so a reuse run leaves that figure and those tables exactly as they were.
- **A table this run measured nothing for is removed, not left behind.** The optional tables
  have fixed names and are written only when non-empty, so a successful run that legitimately
  has nothing to write (two doses becoming one, a numeric axis becoming categorical) would
  otherwise leave the previous measurement sitting beside a fresh manifest, indistinguishable
  from a current result. It is deleted, by name, with a
  line in the log — but only when the input to that family was available, so the reuse case
  above is untouched.
- One condition per entry in `distances_microns` (**default 5, 10, 15 µm**), each
  **`manual_<R>um`** with a `manifest.json` recording the radius used — the fixed distances this
  analysis exists to answer for. There is no derived per-(channel, level) radius; a
  `distance/auto/` an older version left is removed on the next run. The peak radius is
  still measured and reported in the interaction-range table below.
- **The folder name rounds R to whole micrometres**, half to even: 7.5 µm is `manual_8um`, 12.5 µm
  is `manual_12um`. The `manifest.json` inside keeps the exact R, and
  the density panels' `radius<R>` rounds the same way, while the `proximity` column, the
  interface scope and the `partner_effect` table spell it exactly (`7p5um`). Two distances that
  round to the same name share one bundle, measured at the first one listed; the other gets no
  bundle, though it keeps its own interface scope and `partner_effect` table. The stage warns in
  its log and its message, naming both distances and the shared name, and records them in
  `details.distance_name_collisions` (the name, then the distance measured first); no folder is
  renamed. The same sentence appears under *Interface distances* when Pipeline Settings opens and whenever they are saved
  (the save still goes through) and in `friendchip status`, which reads it from the config, so it is
  said before the stage runs.

#### Retired analyses

Earlier versions wrote these; nothing writes them now. Every run removes them from the directories
it writes (each split's base directory and each `distance/<condition>/` bundle); a run that
finishes cleanly (rc=0) also removes them from every other one on disk, a split `selected_splits`
leaves out and a distance no longer in `distances_microns` included. The run log names each file
and its analysis, and the stage's `retired_files_removed` lists the ones from directories it did
not write. A `--test` run removes nothing from the real tree.

| Analysis | Files removed | Where | Why it went |
|---|---|---|---|
| dose × proximity | `<prefix>_dose_proximity_interaction….csv`, `<prefix>_<channel>_dose_proximity_r<R>….png` | bundle | an ordinary least-squares fit of growth on level × partner fraction over pooled cell-frames, with no chamber term and intervals far too narrow; `partner_effect` is the adjusted fit of growth on partner amount ([[Analysis Growth Analysis]]) |
| correlation length ξ | `<prefix>_<channel>_interaction_range….png` | base | an exponential decay length fitted to the annulus profile, a measurement in almost no group; the interaction-range table stays, for the peak radius, and is rewritten without its ξ columns |
| strain mixing | `<prefix>_mixing….csv`, `<prefix>_mixing_vs_<factor>….png`, `<prefix>_mixing_vs_time….png` | bundle | the assortment index (other-strain share of each cell's neighbours over its random expectation); nothing read it. Its frame stride, `growth_radius_analysis.mixing_frame_stride`, is a removed key: the centroid analyses that shared it sample every `NEIGHBOURHOOD_FRAME_STRIDE`-th frame, its old default, and an older index's `assortment_index` rows are left out of the warehouse |
| interaction matrix and time lag | `<prefix>_interaction_matrix….csv`, `<prefix>_interaction_matrix[_<level>]….png`, `<prefix>_time_lag….csv`, `<prefix>_time_lag….png` | bundle | the A3 2×2 correlation of growth with each strain's neighbour count and the A5 correlation of the partner count with the same cell's growth a few frames later; nothing read them. An older index's `a3_spearman_neighbour_<channel>` and `a5_spearman_lag<L>` rows are left out of the warehouse |
| mark correlation | `<prefix>_mark_correlation….csv`, `<prefix>_<channel>_mark_correlation….png` | base | the A4 growth mark correlation g(r) with a permutation band; it was undefined wherever a strain's mean growth is near zero (every drug-split auxotroph), and only the warehouse read it, whose `radius_mark_correlation` table goes with it |

#### Files and columns

Every name below starts with `<prefix>` (`output_prefix`, default `partner_fraction_radius`) unless
it says otherwise, and ends with `_whole_chamber[_<split>]` before the extension, written `…` here.
*Base* is `radius_analysis/[<split>/]`, *bundle* is its `distance/manual_<R>um/`.

| File | Where | One row per | Columns |
|---|---|---|---|
| `<prefix>_raw….csv` | base | cell-frame × swept radius | `position`, `position_numeric`, `channel`, `track_id`, `frame`, `circle_radius` (px), `circle_radius_microns`, `partner_fraction`, `self_fraction`, `local_density` (self + partner share), `growth_rate`, `cm_concentration`, `split_descriptor`, `annulus_partner_fraction`, `level` |
| `<prefix>_correlations….csv` | base | position × channel × radius | `position`, `position_numeric`, `channel`, `circle_radius`, `circle_radius_microns`, the eight correlations (`spearman_corr`, `pearson_corr`, `spearman_partial_density`, `spearman_partial_self`, `spearman_within_frame`, `pearson_within_frame`, `spearman_annulus`, `pearson_annulus`), `n_cells`, `level`, `split_descriptor` |
| `<prefix>_interaction_range….csv` | base | channel × level | see *The peak radius* |
| `<prefix>_nearest_donor….csv` | base | position × channel | A2: `channel`, `spearman`, `pearson` of growth against the distance to the nearest partner, `n_cells` |
| `<prefix>_nearest_donor_curve….csv` | base | position × channel × distance bin | A2: `channel`, `distance_bin_lo_microns`, `distance_bin_hi_microns`, `distance_bin_microns` (blank for the open last bin), `mean_growth`, `n` |
| `<prefix>_partner_fraction_bins….csv` | bundle | position × channel × level × bin | `position`, `channel`, the level, `condition_radius_microns`, `radius_source`, `partner_fraction_bin` (0–9), `partner_fraction_lo`, `partner_fraction_hi`, `n`, `partner_fraction_mean`, `growth_rate_mean`, `growth_rate_sd` (blank for a single row), `local_density_mean` |
| `manifest.json` | bundle | — | the condition and one entry per (channel, level): `radius_microns`, `radius_source`, `fit_r_squared` |

The A2 tables also lead with `position`, `position_numeric`, `level` and `split_descriptor`.
Notes on the columns:

- **`growth_rate`** in the raw table is the cell-frame's `growth_rate_sliding_window` (see
  *Background*). **`track_id`** is the cell's label in the mask stack, the original track, not the
  jump-gate segment id of the lineage table's `trackID`.
- **The level is written twice in the raw table.** `cm_concentration` holds the grouping level
  the row was measured under, on any axis (a medium name too), and `level` the level under the
  current map; since a moved level re-measures the split, the two agree in a table this version
  wrote. The bins table names its level column after the bound factor
  (`cm_concentration` when that factor is the Cm dose or no factor is bound); the other tables call
  it `level`.
- Figures: the six radius profiles per channel (*Reading the correlation-vs-radius plots*),
  `<prefix>_<channel>_nearest_donor….png` at the base; in each bundle
  `partner_growth_density_<channel>_<level token>_radius<R>….png` (one per channel and level, no
  prefix).

#### How the neighbourhood outputs are measured

A2 does not use the masks. They work on cell **centroids**, every
`NEIGHBOURHOOD_FRAME_STRIDE`-th frame, and only on cells with a growth rate at that frame (the
raw table's rule), so the neighbours they count are the rate-having cells, while the sweep's
partner fraction counts the mask pixels of every segmented cell.

- **A2** (base): each cell's distance to the nearest partner centroid. The curve bins it on
  `_A2_DISTANCE_BINS` equal bins from 0 to the widest swept radius, plus the open last bin.
#### Additional correlation flavours (columns)
- **`spearman_partial_self`** — partner↔growth correlation **controlling for same-channel occupancy**.
  **This is the crowding control to read.** In a confluent chamber the neighbourhood is ~87 % full, so
  partner and same-channel occupancy are near-complementary (`partner ≈ total − self`): a raw
  partner↔growth correlation is substantially a *self-crowding* correlation with the sign flipped.
  This column separates them. If it collapses toward zero while `spearman_corr` is large, the apparent
  partner effect was crowding.
- `spearman_partial_density` — the same idea controlling **total** local occupancy (self + partner).
  Kept for continuity, but in a packed monolayer that total is near-constant — it varies 2–4× less
  than either component — so it removes very little and stays close to the raw correlation. Prefer
  `spearman_partial_self`.
- `*_within_frame` — correlation after demeaning per frame (removes whole-frame time trends, isolating
  the spatial signal at each instant). Explained with the plots below.
- `*_annulus` — correlation with the partner share of a **ring**, not a disk. Explained below.

> Both partials return **blank** when their covariate has no variation to control for (a constant
> covariate, or perfect collinearity between partner and self). That is a refusal, not a zero.

### Reading the correlation-vs-radius plots

The base folder holds six figures per channel, the same chart drawn six ways, named
`partner_fraction_radius_<channel>_<stat>_<kind>_radius_whole_chamber[_<split>].png` (the disk's pair is
`<prefix>_<channel>_{spearman,pearson}_correlation_radius….png`):

| `<kind>` | Partner share measured in | Column in `…_correlations*.csv` |
|---|---|---|
| `correlation` | the whole **disk** of radius R | `spearman_corr`, `pearson_corr` |
| `annulus` | only the **ring** between the previous swept radius and R | `spearman_annulus`, `pearson_annulus` |
| `within_frame` | the whole disk, after removing each frame's mean | `spearman_within_frame`, `pearson_within_frame` |

`<stat>` is `spearman` or `pearson`.

**What is on the chart.** The x axis is the radius R in µm (the swept range, `radius_range_um` in
`radius_step_um` steps, plus each configured distance). The y axis is a correlation coefficient, from −1 to +1. The figure is for
the cells of the channel in its title. There is one curve per level of the grouping factor. Each point is the
**mean over positions** of the per-position correlations at that radius, and its bar is the **95%
CI across positions**: the chamber is the replicate. The enlarged marker is the curve's first
maximum. The dashed line is zero.

**What one correlation is.** Every tracked cell in every frame of the split gives two numbers: its
growth rate, and its partner share around it at radius R. Over all the cell-frames of one
position and channel, these two numbers are correlated, giving one value per (position, channel,
radius). **Positive**: the cells with more partner around them grow faster. **Negative**: they grow
slower. **Near zero**: no relation at that radius.

**Pearson or Spearman.** Pearson measures how well a straight line fits the raw values. Spearman does the same
on their ranks, so it picks up any steadily rising or falling relation and a few extreme cells do not
move it much. When Pearson is much stronger than Spearman, a handful of outlying cells is driving it.

**The three partner measures.**

- **Disk (`correlation`)** — the partner share of the whole disk of radius R. The disks are
  **nested**: the 15 µm disk contains the 5 µm one, so whatever happens close to the cell is carried
  into every larger radius. These curves are smooth and rise or fall slowly, and they cannot say
  *where* the influence acts.
- **Ring (`annulus`)** — the partner share of the ring between the previous swept radius and R
  (with the default sweep, e.g. 16.9–19.5 µm; the smallest radius is its own disk). The ring's
  partner pixels and area are the disk at R minus the disk below it. Each distance is counted
  once, so it asks **whether partner at this distance still matters**. The rings are not all
  one width. The configured distances are swept radii too, so on the default settings the
  rings beside them are narrower (3.9–5, 5–6.5, 9.1–10, 10–11.7, 14.3–15 and 15–16.9 µm, against
  2.6 µm elsewhere), and the range end is always swept, so the default grid's last ring is 24.7–26 µm.
  The peak radius and the weighted-mean radius below are both computed on these radii, so
  changing `distances_microns` can move them. This is the profile to read
  for range: where it is highest, and how far out it falls to zero. It is noisier than the disk,
  because a thin ring holds few pixels. The peak radius below is read from it.
- **Within-frame (`within_frame`)** — the disk share again, but before correlating, each frame's
  mean growth and mean partner share are subtracted from every cell in that frame (Spearman then
  ranks the remainders). This removes **time**. Over a split the chamber fills, so the partner share rises,
  while growth changes as the medium does: two quantities that both drift with time correlate
  without any neighbour effect. Within-frame compares each cell only with the other cells imaged
  at the same moment.

**Reading them together.**

- A disk correlation that **vanishes within-frame** was a shared time trend, not a neighbour effect.
- One that **survives within-frame** is spatial; the ring profile then says over what distance it
  acts.
- A ring profile that is flat near zero while the disk curve is not: the disk curve is carrying a
  close-range effect outward, or a time trend.

**What none of the six controls for.**

- **Own-strain crowding.** In a packed chamber more partner means less of the cell's own strain
  (`partner ≈ total − self`), so a partner correlation is partly a crowding correlation with the
  sign flipped. `spearman_partial_self` in the correlations CSV removes it; it has no figure.
- **Position in the chamber.** Local density also tracks how deep in the chamber a cell sits
  (its distance from the opening). `partner_effect_<R>um_whole_chamber.csv` adjusts for own density
  and depth together.
- **A positive peak is not by itself evidence of an interaction.** Layout, depth and a dose design
  laid out by position block move the profile too; compare the level curves against the control
  levels and splits, not against zero.

### The fixed distances are the question

The analysis was built to answer one thing: **what is the growth of each partner at R µm from the
interface**. `distances_microns` names those R (default **5, 10, 15 µm**) and each gets a full
`distance/manual_<R>um/` bundle (R rounded to whole µm in the folder name, two distances that round
alike sharing one: see *Per-condition*). The same distances define the `proximity` stage's per-cell table
and `growth_analysis`'s interface scopes (`interface_<R>um`, `interface_both_<R>um`), so all three answer at the same R.

Each R in `distances_microns` is added to the sweep so the bundle is **measured at R** rather than
at the nearest grid radius. Snapping instead would not fail, because the snap tolerance is a whole
sweep step: at the default 10–200 px / 20 px grid and 0.13 µm/px, a `manual_5um/` bundle would hold
data measured at **3.9 µm**. A bundle from an older version whose radii do not land on the sweep
grid may have snapped this way; re-run the stage to correct it.

> The per-pixel `configs` list (an older spelling of the same thing) is merged into
> `distances_microns` and removed by the schema-6 migration; set radii in **Interface distances
> (µm)**.

### The peak radius — a result, not a radius source

The correlation peak does not pick a radius: the distances are the configured ones. It is reported
in the interaction-range table (`interaction_model` cross-checks its screening length against it),
with the weighted-mean radius beside it.

**The peak** is the radius with the most **positive** mean annulus correlation, among the radii
that at least `MIN_PEAK_POSITIONS` positions measured, and it must exceed `min_peak_correlation` (default **0.05**, a
noise floor; 0 = "must be positive"). Otherwise the group has no peak: `peak_radius_microns` is blank and `peak_status` says
why (`no_positive_peak`, `too_few_positions`); `n_positions_at_peak` is beside it. Taking the
largest |mean ρ| instead would let a far ring with a negative mean win: a weak anti-correlation
at the edge of the sweep window would be reported as the group's peak radius. A floor of 0 does not
cure it either, since a far ring of positive noise then replaces the negative one: a profile of
pure noise still has a positive maximum somewhere. Hence the default floor, the smallest mean
correlation reported as a peak, set above what noise alone typically produces (some noise peaks
still clear it). To see that noise level on
your own data, read the peaks in a split where you expect no interaction. It is a
floor only: **a kept peak is not evidence of an interaction between the strains**. Compare a level's
peak with the same strain's peak at dose 0 within the same split. A config older than schema 11 holding the
back-filled 0 is read as the default and rewritten to it by `friendchip migrate`; set 0 again to accept
any positive peak.
A negative profile is still in the correlations table and the annulus figures; it is not a peak.

**A profile that peaks and then falls is a result, not a failure.** A profile can rise with the
radius, peak at an intermediate radius and decay again towards zero at the far rings. A hump is not a decay, and
the **peak** radius describes it. The peak radius may lie near [[Analysis Interaction Model]]'s
screening length ℓ_s, but on planted chambers that agreement happens whatever the true ℓ_s, so it
is not a measurement of ℓ_s.

The interaction-range table (`<prefix>_interaction_range_whole_chamber[_<split>].csv`) has one row
per (channel, level): `n_radii`, `n_positions` (the most positions at any radius),
`peak_radius_microns`, `peak_spearman_annulus` (the peak's mean ρ), `peak_status`,
`n_positions_at_peak` and `weighted_mean_radius_microns` (Σ r·|ρ| ÷ Σ |ρ| over the profile). The
profile is the per-position mean annulus Spearman at each radius, over the chambers the
sparse-chamber gate keeps. A table from an older FriendChip version also carries the retired ξ
columns (`correlation_length_um`, `amp`, `fit_r_squared`, `profile_monotone`,
`correlation_length_usable`); the next run rewrites it without them. Each run also removes, from the same
folder, a range table written under another `growth_radius_analysis.output_prefix` (or an older
spelling without the scope and split), so [[Analysis Interaction Model]], which finds the table by
its name, reads the current one. It removes the sweep's `<prefix>_raw…csv` and
`<prefix>_correlations…csv` written there under another prefix, for the same split or in the
spelling without the scope and split (`<prefix>_raw.csv`), so the warehouse does not read them
beside the current ones. A file in that spelling goes only when its header is a sweep table's
(a `channel` and a radius column), so a file of your own named, say, `notes_raw.csv` stays. The
current prefix's own tables stay in every spelling.

#### "No interaction radius here" is an answer

A group with no positive peak gets no length: `peak_radius_microns` is blank and `peak_status`
says why. That is reported, never filled in with
a number. (An older version's `auto` bundle recorded such a group in its `manifest.json` with
`radius_microns: 0.0`, `radius_source: "refused"` and a `refusal_reason`, rather than omitting it,
because the movie renderer falls back to "any level's radius for this channel" when a level is
*missing*.)

Refusing is often the correct answer: a group whose profile has no positive peak has no
interaction length to report, and inventing a radius for it manufactures a result. Which channel
is which strain comes from the sample sheet, never from the fluorophore.

**Why the peak must be positive.** A "peak" taken from a profile with no positive correlation at
all reads like a measurement and is not. For illustration (invented numbers, not a measurement):
a channel whose profile is negative at every radius, with its least negative ring moving from
about 9 to 14 to 20 µm across three doses, would report "peak" radii that look like a
dose-dependent interaction range; they are only where the weakest negative value happens to fall
in the sweep window. Such groups have no peak, while a channel whose profile is positive over the same doses
keeps its peaks where they are.

**Widening the sweep is usually the wrong response.** 26 µm is already ~43% of a 60 µm chamber, so
a profile still rising there is more likely picking up chamber-scale structure (how growth
varies with depth, see [[Analysis Chamber Depth]]) than an interaction length.

#### The interface movies drawn at that radius

The sibling stage `growth_radius_movies` renders one movie per position
per condition, colouring every cell above the interface cut at the condition's radius
by its growth rate. A movie shows a *selection* of cells (both strains' interface cells at R),
so it lives in that scope, `Growth_rates_analysis/interface_both_<R>um/movies/[<split>/]`
(`PosNN_partner_movie_interface_both_<R>um[_<split>].mp4`); this stage's
condition folder stays the source of R. Where the experiment has a prototroph/auxotroph pair, a
second view is rendered beside it, the default interface scope's: the prototroph drawn over the
whole chamber (every cell coloured by growth) and only the auxotroph's interface cells coloured, in
`interface_<R>um/movies/[<split>/]`. Each view has its own brightness ramp, fitted per position **and split**
and shared by that split's conditions; the caption names the channel kept
whole (`GFP whole chamber`). Movies an older version left in the condition folder with a
`_whole_chamber` name are cleared by a run, which renders them again in their scope. Which cells those are comes from the **proximity table**
(`proximity_strack.csv`), the same definition every interface scope uses: an interface cell with
no growth rate at that frame (near a track's
start or end, or a split edge) is drawn in the dark **unmeasured** colour. (This stage's raw table
holds only cells that have a rate, so reading it would draw such a cell as if it
were far from the partner.) Cells below the threshold are drawn in a **faint channel tint** — grey with a hint of
the channel's cell-type colour (purple for the prototroph, yellow for the auxotroph) — rather than one grey for both channels:
one grey makes strain identity invisible exactly where a viewer judges segmentation by
channel, and grey mCherry cells beyond the radius read as uncoloured GFP cells. The burned-in
caption names the tint. Things to know when reading them:

- **Compare an interface set across levels only at one radius.** The threshold is absolute, and
  partner occupancy in a disc climbs steeply with radius, so the same threshold at different radii
  selects a different-sized population. **For a cross-level comparison use a `manual_<R>um`
  condition**, which pins one radius for every level and is comparable by construction. Every
  frame carries a burned-in
  caption naming its condition, each channel's radius and how it was resolved, and
  `_movies_manifest.json` records `radii_microns` per movie and the condition's
  `partner_fraction_threshold` (whether a movie is cross-level comparable is in its caption, not
  in that file). Movies from an older
  version's `auto` condition used a radius per (channel, level), so their interface set is a
  WITHIN-level quantity: a wider radius calls a larger share of cell-frames interface, so levels
  drawn at different radii differ in that share because of the radius alone. Thresholding the
  *annulus* column instead does **not** fix this, since annulus occupancy also rises with the
  radius (faster than the disc's), nor does normalising by ambient occupancy, which leaves a
  radius-dependent residual.
- **The interface figures and tables are in the scopes.** The interface scopes hold the interface
  rows — equal to the last digit, on a real experiment, to the per-condition `plots/` family an
  older version drew here (`growth_rates_<variant>_*`,
  `PosNN_sliding_window_distribution_<variant>`, `growth_data_<variant>`,
  `interface_growth_summary`) — and `growth_analysis` draws the family there (`<scope>/plots/`).
  The **chamber-vs-interface**
  comparison (the prototroph's whole-chamber rows against the auxotroph's interface rows) is the
  default `interface_<R>um` scope itself; the both-strains view is
  `interface_both_<R>um`. A run clears an older run's copies here; the warehouse
  still reads them from trees an older version analysed. This stage renders movies
  only.
- **A position with no interface data gets no movie.** Rendered anyway, it would be
  every cell in the faint non-interface tint, which is indistinguishable from a real "no interface here" result. Such a
  position is skipped, named in the stage message, and listed in the condition's
  `_movies_manifest.json` with a reason. If a position you expected is absent, that file says why.
- **A movie the run submitted but did not produce is reported, not recorded.** The renderer draws
  each condition's frames into a temp directory and encodes them; a condition whose frame span held
  nothing to draw leaves that directory empty, and the encoder logs and returns rather than
  failing. Recording it anyway would name an absent file in `_movies_manifest.json`, so
  verification would report it MISSING under a log that said everything had finished. A
  movie reaches the manifest, the resume record and the stage count only if it is on disk; one
  that did not is named in the stage message, listed in `positions_no_movie_produced`, and written
  into the manifest's `skipped` list with its reason — so `friendchip verify` surfaces it instead
  of demanding it.
- **`--test` truncates each movie, not the stitched timeline.** Splits share one stitched frame
  index, so capping the *stack* at `_TEST_FRAMES_PER_MOVIE` frames would leave all of them inside whichever split
  sorted first: every later split's conditions would render nothing, and a `--test` run would
  silently cover one split. The cap is applied per movie, against each condition's own frame span, so a
  test run touches every split. Its output still goes under `Growth_rates_analysis/Verifications/`
  ([INV-24]) and never into the real tree.
- **Movies and figures from a previous run are cleared, and the radii are recorded.** A movie file
  name (`PosNN_partner_movie_interface_both_<R>um[_<split>].mp4`) carries its scope's distance but not a radius that moved within it, so a re-render overwrites it — but a
  position that rendered *last* time and not this one would leave a movie classified at the old
  radius sitting beside current ones. Those are removed, and `_movies_manifest.json` records
  `radii_microns` per movie: the radius each one was actually rendered at. Read that rather than
  the condition's own `manifest.json`, which the analysis stage rewrites every run and so always
  names the *current* radii. The same applies to the analysis stage's per-condition figures, whose
  names carry the grouping level and the radius: a panel from a superseded level or radius is
  cleared rather than orphaned. One exception by design — a condition where this run rendered
  nothing clears nothing, so a run that failed cannot delete the output of one that worked.
- **Which movies a re-run renders again.** A movie whose record still matches is kept as it
  stands; the log names each one with why, as
  `Running interface_both_10um/Pos01 (starved) — inputs changed`. A change to one split renders
  that split's movies alone: its growth, label and proximity tables. A position tracked over the
  whole movie has one label stack and one proximity table for all its splits, so a change to those
  renders all of them, and a change to one split's frames that split. A distance added to
  a split, or one whose cut (`interface_threshold`) changed, renders every movie of that split and
  view, since they share one brightness ramp. The caption, the colours (the sheet's cell types or
  `growth_radius_movies.expt_config`), the smoothing keys and `growth_movies.brightness_scale`
  render every movie again. So does an upgrade from a FriendChip version that recorded less, once:
  `friendchip plan` says so, and `friendchip verify` calls those movies stale until the stage has
  run. With `--positions`, what the record says of the other positions is carried over. `--force`
  renders every movie; use it after changing the code that draws them.
- **The radius is the condition's own, exactly.** The proximity stage measures every
  `distances_microns` entry, so there is no swept radius to snap to; the
  `growth_radius_movies.radius_tolerance_microns` and `radius_analysis_prefix` keys are removed.
  A condition whose manifest names more than one radius (an older version's `auto`)
  is skipped and named; re-running `growth_radius_analysis` (not this stage) removes such a
  condition. A proximity table missing the
  condition's distance is a named skip too: re-run `proximity`.
- **The movies always draw the two strains.** Every channel folder under `Tracking/PosNN/` is
  read; the two strains' folders are matched by name, whatever their case, and other folders are
  ignored. The `growth_radius_movies.channels` key that named the folders is retired: no list could
  change what was drawn. A config that still holds it renders the same movies, and
  `friendchip migrate` drops it.
- **A label stack that does not load fails the position.** When one strain has lineage output
  and its `tracking_strack.h5` is missing, unreadable or does not match its frame record, none of
  that position's interface movies are drawn: the other strain alone is not an interface. The
  run ends rc=1 and names the position, the channel and the file; run `lineage` again for it. A
  strain never tracked at a position is a skip instead (rc=0), listed under
  `positions_without_labels`.

#### A monoculture is a skip, not a failure

Partner proximity needs two fluorescence channels. The question "does this
experiment hold a partner at all?" is answered by the **sample sheet** (the union of each
selected position's declared strains, the same `declared_channels` door segmentation and
tracking use), and only falls back to `channels.selected` when the sheet cannot say — a config
generated from one template names every channel on a monoculture experiment too, and would
otherwise stop a batch with an rc=1 "produced no output for any position/split". A declared
monoculture returns rc=0 with
a stated skip, decided before the tracking tree is read, so one with no `Tracking/` folder
skips too, and its verification passes it the same way; a declared co-culture missing a channel
on disk still fails. The interface
movies use the same door.

#### Which positions the message names as lost

*"N without partner data in any split"* names a position that produced **nothing under every
split** — the per-split skips minus the positions that produced output somewhere. The union of
the per-split skips alone would, on a split-range export that does
not cover every position, name a position as partnerless while it contributed data. The message
gives positions and position-splits separately (*"10 position(s) OK (30 position-split(s))"*);
in `details`, `positions_ok` stays the position-split count and `positions_with_output` is the
per-position one.

#### A chamber too sparse to be a replicate

Every **per-level** view leaves out a position × channel whose `cells_per_frame_median` in the whole
chamber's `growth_data.csv` (that split's row) is below `growth_analysis.min_cells_per_frame`
(default 20, `0` = off): the level curves of the correlation sweep (a mean over
positions), the interaction-range table read from them, the nearest-donor
figure, the per-condition density
views, and `partner_effect`. The per-position CSVs (correlations, raw, nearest-donor,
partner-fraction bins) keep every row. A level left with no position draws no curve and says so in the log.
The pairs are named in the log, the stage message and `details.sparse_excluded`; with no
`growth_data.csv` the gate cannot run, and `details.sparse_gate_notes` says so. The threshold is
not in the sweep's `_job.json`; it is in the per-split `_level_views_job.json`, with any declared
exclusions and, where the coupled gate is armed, the pairing. A reuse needs that record to match
as well, so a changed threshold re-measures the whole split (~2 h), raw and correlations tables
included: the nearest-donor tables are computed only when the sweep measures.

The same holds for the partner: where the coupled gate is armed, a pair with either strain below the threshold leaves the per-level views and `partner_effect` for both strains, named in `details.coupled_excluded` ([[Analysis Growth Analysis]] → *A pair leaves together*). The threshold and the pairing are both in the per-split `_level_views_job.json` and in `_partner_effect_job.json` at the `radius_analysis/` root, so a changed declaration re-measures.

A position the user **declared excluded** (`growth_analysis.excluded_positions`, with its reason) leaves the same per-level views and `partner_effect`, both strains, through the same pairs; the per-position tables keep it. It is named with its reason in `details.declared_excluded`, on each per-level figure's foot caption (with the reason where the line has room), and in `_partner_effect_job.json` / `_level_views_job.json` (a changed declaration re-measures) ([[Analysis Growth Analysis]] → *A position you exclude*).

`_partner_effect_job.json` also holds what the table's `level_applies` column was read from: the declared `analysis.factors.dose_splits` on a grouped experiment that declares some, and that the axis is pooled on one with no grouping factor (where `level_applies` is always blank). It names the factor the `level` column is a level of: the factor's slug on an experiment grouped by a factor other than `Cm` (a record without one is a `Cm` record). A changed `dose_splits` list, a switch between grouped and ungrouped, or a switch from one grouping factor to another reads the partner-effect tables stale until this stage is re-run.

Why: a level's curve is the mean of its positions' correlations, so a chamber holding a couple of
cells per frame, whose own correlation over its few cell-frames can be large and of either sign,
weighs as much as a full chamber and can pull the level's curve, and with it the peak radius, on
its own.

#### The grouping axis

Everything above is **per level of whatever factor is bound to `analysis.factors.group_by`** — a
dose, a medium, a strain pairing. See [[Experiment Factors]].

Radius output from an older FriendChip version on a non-dose axis may have resolved its grouping
through the **dose** role, which is unbound whenever no numeric dose exists, and so analysed every
level as one pooled population — silently, with no warning, and looking exactly like an experiment
that varies nothing (on a four-strain experiment, one sweep averaged three different co-cultures).
If you have such output, **re-run the stage** — the pooled numbers are not
wrong-looking, they are just wrong.

No view here needs a numeric axis. The sweep, the interaction-range table, the peak radius,
the density panels and the interface movies are all per-level and work on any axis.

**The A2 figure is per level too**: one line per level, and an experiment that varies nothing
keeps its single curve. The CSVs beside it always carry `level`.

**Re-running after changing `cm_concentrations.csv` / the sample sheet re-measures.** The sweep's
`_job.json` does not record the grouping map, but every table the sweep writes carries each row's
`level`. When any position's level under the **current** map differs from the one its
correlations table was written under (a changed dose, two positions swapped, a map added or
removed), the split takes the recompute path and the run log names the moved positions
(`Running radius measurement, … — the grouping map changed since the sweep was measured, for N
position(s): …`). The raw and correlations CSVs, the nearest-donor tables, every per-level figure and `interaction_index.parquet` are then
rewritten under one map, and a per-level figure for a level that no longer exists is removed.
Reusing instead would leave all of those under the old levels, and the warehouse and the explore
notebooks would read them. Only an experiment whose map actually changed pays for the
re-measurement: an unchanged map still reuses. `friendchip plan` reports such a split as
recomputed, and the stage's verification reads stale until it is re-run.

**A run stopped part-way re-measures.** The sweep's two records (`_job.json` and
`_level_views_job.json`) are removed when a split starts measuring and written only after every
table, figure and `interaction_index.parquet` of that split is on disk. A run killed or failed
before then leaves neither, so the next run measures that split again instead of reusing a sweep
whose neighbourhood tables were never redrawn.

### Companions

- **Visualise it:** `growth_radius_movies` colours the interface cells (the proximity table's
  partner fraction ≥ threshold at the condition's distance) by growth — a visual check of the metric, in
  `interface_both_<R>um/movies/[<split>/]`. Each movie spans **only its own
  split's frames**: a condition folder under `radius_analysis/<split>/distance/` belongs to one split,
  and rendering the whole stitched timelapse there would leave the rest of the movie a preamble
  of other splits' frames with no cell coloured by growth.
- **Mechanistic version:** [[Analysis Interaction Model]] fits a physical screening length ℓ_s
  with a diffusion model, a different quantity from the peak radius, rather than reading a length
  off a correlation profile — and writes `interaction_model_length_cross_check.{csv,png}`, which
  puts ℓ_s against this page's peak radius on a 1:1 plot. Agreement there does not validate ℓ_s.
  See *The length cross-check* there.

### Where the output lives

`Growth_rates_analysis/whole_chamber/radius_analysis/` on an unsplit experiment, and
`…/whole_chamber/radius_analysis/<split>/` when the experiment has splits — the same
`<scope>/<analysis>/<split>/` layout as every other analysis, with `_whole_chamber` and the split
token kept in each filename (`partner_fraction_radius_correlations_whole_chamber_starveddrug.csv`; the
interface movies are not here but in their scope, `interface_both_<R>um/movies/`;
the bundle's density panels carry both tokens too). Distance is defined over every cell, so this tree is
whole chamber only; `growth_radius_movies`, `aggregate`, `interaction_model` and the warehouse read it
there only (a root-level `radius_analysis/` from an older version is not read, and a run names it as
stale). The first run on such an experiment re-measures: the resume records live in the tree. The partner-effect tables
(`partner_effect_<R>um_whole_chamber.csv`, written by this stage beside
its record `_partner_effect_job.json`; one level, `all`, on an ungrouped experiment;
see [[Analysis Growth Analysis]]) sit at the top of this
tree; the warehouse ingests them as `partner_effect`. The split is never affixed to the
*directory* (`radius_analysis_<split>/`), so no consumer has to glob `radius_analysis*/`.

### Why the fraction is a share of the disk

`partner_fraction` divides by the whole disk, the cell's own pixels included, rather than by the
disk minus the cell. On real data the difference is small: the cell's own pixels fill 3–7% of a
5 µm disk (about 12% only for cells over 12 µm), and dividing by disk − self instead moves the
growth-vs-partner slope by about 5%.

### Constants

The fixed numbers in the formulas under *Background* and in the text are module constants,
checked against the code; the text names them:

| Constant | Value |
|---|---|
| `friendchip.runners.growth_radius_analysis.MIN_PEAK_POSITIONS` | 2 (positions at a radius) |
| `friendchip.runners.growth_radius_analysis.NEIGHBOURHOOD_FRAME_STRIDE` | 15 (every Nth frame for the centroid analyses) |
| `friendchip.runners.growth_radius_analysis._A2_DISTANCE_BINS` | 8 (equal distance bins) |
| `friendchip.runners.growth_radius_analysis.PARTNER_FRACTION_N_BINS` | 10 (bins over 0–1) |
| `friendchip.runners.growth_radius_movies._TEST_FRAMES_PER_MOVIE` | 10 (frames per movie, under `--test`) |
