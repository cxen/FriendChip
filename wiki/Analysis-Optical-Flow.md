# Analysis: Optical Flow & OF Growth Rates

**Stages:** `optical_flow` + `growth_of` · **Env:** `bioio` · **Disabled by default**

An alternative, **tracking-independent** way to measure local biomass motion and growth. Instead of
tracking individual cells, it computes a dense motion field between consecutive frames and turns the
expansion of that field into a growth rate. It still uses the segmentation masks, to say which pixels
are biomass. Both stages are off by default (`enabled: false`); set them
on in the config (the webapp's Optical Flow page) to use them. `run_pipeline.sh`, `batch pipeline`
and the SLURM `final` job end with `accessory_masks`, `optical_flow` and `growth_of`, so once
enabled they run with the rest of the pipeline; off, each returns at once (exit 0) with no
notification and no row in `friendchip status`.

## What you do with it

- Colonies too dense for reliable single-cell tracking.
- As an independent sanity check on the segmentation→track→lineage growth numbers.
- When you care about **bulk biomass dynamics** rather than per-cell physiology.

Most users leave these off and rely on the lineage-based growth ([[Analysis Growth Analysis]]); turn
them on when the per-cell pipeline struggles or you want the cross-check.

To use them, turn `optical_flow.enabled` and `growth_of.enabled` on (the webapp's Optical Flow
page), draw each position's crop and stabilisation rectangles (they say which edge of the chamber
is open), and run the three stages in order once segmentation is done; `accessory_masks` writes the
`binary` masks optical flow reads by default (`optical_flow.mask_types`):

```bash
pixi run -e omnipose friendchip accessory_masks --config <exp>/friendchip_config.json
pixi run -e bioio friendchip optical_flow --config <exp>/friendchip_config.json
pixi run -e bioio friendchip growth_of --config <exp>/friendchip_config.json
```

Then open each job's `flux_decomposition.png` and `growth_rate_plot.png` under
`Optical_flow_GR/PosNN/{mask}_{pairing}/{channel}/[<split>/]`, and the kymograph under
`Optical_flow_analysis/PosNN/{mask}_{pairing}/{channel}/visualizations/`.

## Reading the figures

| Figure | What it shows | How to read it |
|---|---|---|
| `flow_analysis_frames_<prev>-<curr>.png` | One frame pair: the frame, the flow vectors over it, speed, local production, and outflow speed and production against distance from the opening, with a time strip | Read the *Outflow vs depth* panel first: it should rise from about zero at the closed end to a peak inside the chamber, then fall toward the opening. Flat, or negative over the body of the chamber, means the flow is not tracking the cells |
| `kymograph_<channel>_farneback.png` | Outflow speed and production as depth against time, the flux line drawn on both | Shows whether the outflow ramp stands still or drifts; inflow at the mouth shows as its own colour, not as slow |
| `mean_magnitude_<channel>_farneback.png` | Mean speed over the whole run, with the opening and the flux line | The outflow funnel; it says nothing about when |
| `flow_analysis_<channel>_farneback.mp4` | The per-frame sheets as a movie (with `optical_flow.save_visualizations` on, as the sheets) | As the sheet |
| `flux_decomposition.png` | The flux across each ROI edge, the counted edge in colour and the walls in grey, and the rate split into accumulation and export | In a packed chamber export is nearly the whole rate and accumulation sits near zero; a wall with a large persistent flux is optical flow failing at a frame border |
| `growth_rate_plot.png` (`…_xROI` in `multi` mode) | The rate over time, its distribution, and the percentage of frames below zero | A dead-end chamber cannot shrink, so the share of frames below zero is this measurement's health metric |
| `roi_visualization.png` | The ROI, the opening edge, the flux line and the enclosed control volume | The geometry the number depends on |

Each figure is described in full under *Reference* below.

## How to interpret

- **Growth without tracking.** The big advantage: you get a growth-rate field even where individual-cell
  segmentation/tracking is unreliable (dense colonies, poor contrast). It measures bulk expansion
  rather than per-cell elongation.
- **Divergence = local growth, away from the opening.** Positive flow divergence in a region = that
  region is expanding (growing biomass); convergence/negative = shrinking or being pushed. This is
  the one product optical flow gives that tracking does not: a spatially resolved growth map.
  Across the body of the chamber it reads small and positive, and it swings sharply NEGATIVE in
  a band at the opening (*What the advice above rests on*, under Reference) — that band is an
  artifact, not biology,
  because cells leave the field of view there and the flow sees them vanish rather than move.
  Ignore it, and note it is the same border zone that makes a flux line drawn at
  `flux_line_depth_frac` 0.10 read low.
- **Cross-check against tracked growth.** On real data the rate tracks the biomass-weighted
  segmentation rate and which chamber grows faster; against the segmentation rate of the region
  the flux line encloses it runs somewhat above it, so read it as tracking that rate, not as
  unbiased (*How the rate compares with tracked growth* below). It
  uses no tracking and only uses segmentation to say which pixels are biomass, so it is an
  independent check.
- **Compare it against ALL channels, weighted by biomass — not against one channel.** Optical flow
  on Phase sees every strain in the chamber. Comparing it to the GFP rate alone in a co-culture
  manufactures a several-fold "discrepancy" that is purely the mCherry biomass being left out of the
  expectation. Weight each channel's rate by its share of the biomass first.
- **A short split is not usable.** On a split of a few dozen frames the per-frame scatter swamps
  the signal; a split of a few hundred frames brings it down to a fraction. Judge a split by its
  length before reading its number.
- **Where the flux line sits matters, and the default is calibrated.**
  `growth_of.flux_line_depth_frac` (default 0.30) draws it 30% of the analysed ROI's height in from
  the opening — the ROI is the field inset by `growth_of.margin` on each side (or `growth_of.roi`
  in `single` mode), not the chamber's true depth, since the crop leaves out the entrance — and the growth rate is that of the biomass it *encloses*. Drawn much closer to the
  opening it falls into the frame-border zone where optical flow is attenuated and reads well below
  the segmentation rate; drawn much deeper it encloses only the slow
  deep end and reports that instead. `0` takes the flux at the ROI's opening edge instead of a
  line inside it (all four edges only where the orientation is unresolved, below). Values are
  clamped without a message: `flux_line_depth_frac` to 0–0.45, `h_slices` and `v_slices` to
  1–10, `margin` to 0–200 px. The margin is a pixel value and is not scaled by the pixel size
  ([[Configuration and the Webapp]] → *Settings that are in pixels*).
  `roi_visualization.png` shows it: the opening edge in yellow, the flux line dashed, and the
  control volume it closes shaded; its subtitle names the edge the flux is counted across and
  the line's depth.
- **Orientation must be resolvable.** If a position has no usable crop/stabilisation rectangles the
  stage falls back to summing all four edges and says so in the log. That fallback includes the
  chamber walls, where Farneback puts a large spurious convergent flow — on real data it was enough
  to drive the reported rate negative in a chamber that was packed and growing. Draw the rectangles.

## Next step

Compare the rate with the tracked growth rates of every channel, weighted by biomass, from
[[Analysis Growth Analysis]] (its biomass-weighted rate), and the depth bands with
[[Analysis Chamber Depth]]'s profile.

## Background

### What question it answers

*How fast is the biomass in a chamber growing, and where in the chamber is it expanding,
measured without following any single cell?* `optical_flow` answers the "where": a motion field
for every frame pair and its divergence, a map of local expansion. `growth_of` answers the "how
fast": one growth rate per frame pair, from the biomass the chamber pushes out through its
opening.

### Where the method comes from

| Piece | Origin |
|---|---|
| Dense optical flow by polynomial expansion | Farnebäck (2003), *Image Analysis: SCIA 2003*, Lecture Notes in Computer Science 2749. FriendChip calls OpenCV's implementation, `cv2.calcOpticalFlowFarneback` |
| Contrast-limited adaptive histogram equalisation (CLAHE) on each frame before the flow | Zuiderveld (1994), in *Graphics Gems IV*. OpenCV's implementation |
| Divergence and curl of the field | finite differences (NumPy `np.gradient`) |
| Growth rate from biomass flux | FriendChip's own estimator, derived from the continuity equation (conservation of biomass) below |

### Why it is used here

A chamber is a dead end with a single opening onto the medium channel. Cells grow, push each other
outward, and leave the chamber through that opening. Once a chamber is packed, nearly all new
biomass leaves it, so the outflow through the opening measures growth. Counting that outflow needs
no cell to be followed: segmentation is used only to say which pixels are biomass. That makes the
estimate independent of tracking, so it can check the tracked growth rates, and usable where
tracking is unreliable (dense colonies, poor contrast). Farnebäck's method gives a vector at every
pixel and is the robust choice for the small frame-to-frame displacements of packed bacteria. When
the stages are worth turning on is in [What you do with it](#what-you-do-with-it).

### The mathematics

**The flow field** (`optical_flow`). In `paired` mode each frame is cropped and stabilised into the
masks' frame, scaled to 8 bits over one range for the whole job (the 1st–99th percentile of the
non-zero intensities of 10 evenly spaced frames) and equalised with CLAHE (clip limit 2.0, 8 × 8
tiles). In `unpaired` mode the two 8-bit masks are compared directly.

```
(u_x, u_y)(x, y) = Farnebäck(Iₙ, Iₙ₊₁)       px per frame pair; image y points down
                   pyramid scale 0.5, 10 levels, window 7, 10 iterations, poly_n 7, poly_sigma 1.5

speed cut          s = √(u_x² + u_y²);  τ = 5th percentile of s over the pixels of the later mask
                   u ← 0 wherever s < τ   (anywhere in the frame)

divergence         ∇·u = ∂u_x/∂x + ∂u_y/∂y          (finite differences, np.gradient)
curl               ∂u_y/∂x − ∂u_x/∂y

production         ∇·u · 60 / (Δt · stride)          1/h, Δt = time_between_images_min
                   (the figures' unit; the per-frame sheet's production map is also
                   smoothed with a Gaussian of σ = 2 px, for display only)
```

**Why divergence is growth.** Let ρ be the biomass per unit area and u its velocity. Biomass is
conserved except where it is made:

```
∂ρ/∂t + ∇·(ρu) = μρ
```

In a packed chamber ρ is roughly constant, so ∇·u ≈ μ: local expansion of the flow is local
growth. Integrating the same equation over a region V whose boundary is ∂V, with outward normal n:

```
dM/dt + Φ = μ M        M = ∫_V ρ dA   (biomass inside V)
                        Φ = ∮_∂V ρ u·n dl   (biomass leaving V per unit time)
⇒  μ = (dM/dt + Φ) / M
```

Walls carry no flow across them (u·n = 0), so in a dead-end chamber Φ is the flux through the
opening alone.

**The estimator** (`growth_of`), discretised over one frame pair, with biomass counted as mask
pixels (ρ = 1 inside the mask, 0 outside):

```
μ = (ΔM + Φ) / M_prev · 60 / Δt                 1/h

M_prev = mask pixels of the earlier frame inside the control volume
ΔM     = (mask pixels of the later frame inside it) − M_prev
Φ      = σ · Σ u_y(x, r)    over the ROI's columns x where mask_prev(x, r) > 0;  px² per pair
σ      = +1 when the chamber opens at the bottom of the image, −1 when it opens at the top
Δt     = the pair's recorded interval in minutes when Tiff/_frame_times.json times every frame
         of the job; otherwise growth_of.frame_interval_seconds / 60, else
         growth_analysis.time_between_images_min (this constant does not multiply by the stride)
```

The control volume is closed by a flux line at row r of the ROI (`flux_line_depth_frac` f, default
0.30, clamped to 0–0.45):

```
H = ROI height        r = round(H·(1 − f))  if the opening is at the bottom
                      r = round(H·f)        if it is at the top          clamped to [1, H − 2]
```

The control volume runs from that line to the frame edge at the closed end, across the ROI's
columns. The ROI is the field inset by `growth_of.margin` (default 30 px) on every side, or
`growth_of.roi` in `single` mode. Which side is the opening comes from the position's
crop/stabilisation rectangles. With f = 0 the flux is taken across the ROI's opening edge, and
M_prev is the mask pixels of the whole ROI. With no resolved opening, it is summed over all four
ROI edges. Depth slices (bands and columns) always sum the flux over all four of their edges.

The ratio ΔM/M_prev is a relative change over one pair, not a slope of ln(area). It is the
*accumulation* term of `flux_decomposition.png`, and Φ/M_prev the *export* term.

### What it cannot tell you

- **Per-cell physiology.** It measures bulk biomass, so it says nothing about single cells,
  divisions or lineages.
- **Which strain grew.** Flow on a Phase channel sees every strain in the chamber. Compare it with
  the strains' rates weighted by biomass, not with one strain (*How to interpret*).
- **Anything at the frame border.** Optical flow loses signal where cells leave the field, which is
  why the flux line sits inside the chamber and why the band nearest the opening is discarded
  (*The per-frame diagnostic sheet*, *ROIs: one chamber, or slices of it*).
- **Mass, rather than area.** Biomass is mask pixels in one focal plane: a projected area, not a
  volume or a dry mass.
- **A rate for a chamber whose orientation is unknown.** Without crop/stabilisation rectangles
  the walls are counted, and their spurious flow can drive the rate negative (*How to interpret*).

## Reference

### `optical_flow`

- **Method:** dense Farneback optical flow between consecutive frames, over the whole frame. The
  segmentation masks do not clip the field: they set its low-speed cut (below) and decide which
  pixels the speed, production and depth-profile figures average over. The stored fields and
  tables are not restricted to the mask: they include the background.
- **Output:** HDF5 flow fields in
  `Optical_flow_analysis/PosNN/{mask}_{paired|unpaired}/{channel}/`, with a `_job.json` resume
  record beside them (below). Trees
  written by an older FriendChip version carry an extra `farneback/` level between the mask and the
  channel — Farneback is the sole method, so that directory only ever holds one value. Both stages
  still **read** that shape, so an existing tree needs no re-run; new
  output uses the shorter path.
- **What it captures:** how every patch of biomass moves frame-to-frame — divergence of that flow is
  local expansion.
- **A frame with an empty mask is measured as *unavailable*, not as zero.** The whole-chamber speed
  and production and the depth profiles are averaged over biomass only; where a frame's mask is
  valid and holds no cells, there is no biomass to average, so those values are **NaN** and the
  time strip and kymograph show a gap. The count is named in the log. An empty mask is not treated as
  "no mask available": falling back to the whole field would report a raw paired image's background
  flow as a finite outflow and production, and let it set the plot ranges.
- **Which masks.** `optical_flow.mask_types` (default `["binary"]`) lists the mask sets to
  use, one output tree each (`{mask}_…` above). In `paired` mode the mask supplies only the speed
  cut and the biomass the figures average over; in `unpaired` mode it is also the image Farneback
  compares. `binary` and `shadow` are written by
  the `accessory_masks` stage, so run it first; `cp_masks` and `outlines` come from segmentation.
- **Which channels and which images.** One flow field per selected channel (`channels.selected`;
  reporter channels are left out under `acquisition.fluorescence_is_expression`), from
  that channel's own frames. One job per (position, mask type, channel).
  `optical_flow.pairing_mode` (default `paired`) decides what Farneback compares: `paired`
  compares consecutive intensity images of the channel (its `Tiff/` frames, or a denoised set),
  `unpaired` compares consecutive masks of the selected type, as 8-bit images. The mode is the
  directory suffix (`{mask}_paired` / `{mask}_unpaired`). `optical_flow.denoised_method` (default
  blank = the raw TIFFs) applies to `paired` mode only. When the channel was imaged on fewer
  loops than Phase (the loops `bio2tiff` recorded as not acquired), `paired` compares its acquired
  frames, one stride of that cadence apart, though its masks are on every Phase frame.
- **What is computed.** In `paired` mode each image is put in the masks' frame (cropped and
  shifted; a denoised set already is), scaled to 8 bits over one 1st–99th-percentile range of the
  non-zero intensities of 10 frames sampled evenly across the job, and contrast-equalised (CLAHE,
  clip limit 2.0, 8 × 8 tiles); `unpaired` masks get neither step. Farneback runs with fixed
  parameters (pyramid scale 0.5, 10 levels, window 7, 10 iterations, `poly_n` 7, `poly_sigma`
  1.5); none of them is a config key. The flow vectors whose speed is below the 5th percentile of
  the speeds inside the pair's later mask are then set to zero, wherever they lie; nothing else
  outside the mask is zeroed, and a pair whose mask holds no cells gets no cut. Divergence and
  curl are finite differences of that field (`np.gradient`).
- **Per-frame sheets and movie.** `optical_flow.save_visualizations` (default `true`) draws the
  per-frame diagnostic sheets and the movie assembled from them, described below. Off, the HDF5
  fields, the tables and the two run-level figures are still written, and the run is much faster.
  `--test` never draws them. Switching it on re-runs a finished position, because the resume
  record includes it.
- **The figures' own settings do not re-run a finished job.** The resume record covers what
  changes the numbers (masks, image source, crop/stabilisation rectangles, pairing mode, frame
  range) and `save_visualizations`. It leaves out the splits, because the flow is computed over the
  whole frame range and never reads one (`growth_of` applies the splits to it): adding, removing or
  renaming a split does not re-run a finished job. It also leaves out what only the figures read:
  `growth_of`'s flux-line settings (`flux_line_depth_frac`, `margin`, `roi`, `analysis_type`),
  `growth_analysis.pixel_size_um`, `growth_analysis.time_between_images_min` and
  `chamber.chamber_depth_microns`. After changing one of them a plain re-run skips the finished job
  and its sheets, kymograph, mean-speed map and movie stay as drawn; re-run `optical_flow` with
  `--force` to redraw them.

#### What `optical_flow` writes

Each job directory holds `data/` and `visualizations/`; the resume record, `_job.json`, sits
inside `data/`. In `data/`, six fields of
the Farneback flow after the speed cut, over the whole frame (the mask does not clip them), each
stored raw: flow in pixels per frame pair, `direction` in radians
(image y points down), `divergence` and `curl` per pair. Only the figures convert to µm/h and 1/h.

| Field | Per-pair stack | Mean over the run | Per-frame statistics | Run statistics |
|---|---|---|---|---|
| speed | `magnitude.h5` | `mean_magnitude.npy` | `magnitude.csv` | `magnitude_metadata.json` |
| x component | `flow_x.h5` | `mean_flow_x.npy` | `flow_x.csv` | `flow_x_metadata.json` |
| y component | `flow_y.h5` | `mean_flow_y.npy` | `flow_y.csv` | `flow_y_metadata.json` |
| angle | `direction.h5` | `mean_direction.npy` | `direction.csv` | `direction_metadata.json` |
| expansion | `divergence.h5` | `mean_divergence.npy` | `divergence.csv` | `divergence_metadata.json` |
| rotation | `curl.h5` | `mean_curl.npy` | `curl.csv` | `curl_metadata.json` |

The `.h5` holds one plane per frame pair (a dataset named after the file); the `.npy` is the mean
plane; the `.csv` has one row per frame (`Frame, Mean, Std, Max, Min` over every pixel); the
`_metadata.json` holds the run's `mean`, `std`, `max` and `min`. Beside them,
`summary_table.csv` gives per frame the mean and SD of the speed over the moving pixels (speed
above zero, anywhere in the frame, so background flow above the cut counts too; it is not a
per-cell figure) and the mean direction, divergence and curl over every pixel, and `frame_mapping.json` the frames, the pairs, the stride
and every skipped pair with its reason (`gap`, `missing_image`, `unreadable_image`, or
`flow_failed` when Farneback raised on the pair). `visualizations/` holds the figures and movie
described below.

#### Re-running a stage clears what it supersedes

`optical_flow` removes its own previous output for a job it is about to redo — after the resume
check, so a job that is already complete is never touched. `growth_of` has no resume check: it
recomputes every job whose flow and masks it can read on each run, clearing the job's directory
once the flow fields have loaded, and replaces the position summary of each position that
produced rows. Its `_job.json` serves `friendchip verify growth_of` only. Both remove only files
matching the runner's own declared names, so anything else in the directory is left alone.

Two cases this exists for. Narrowing the experiment's frame range would otherwise leave the wider run's
per-frame sheets in `visualizations/`, with nothing on disk saying which range either belonged
to. And `growth_of`'s single- and multi-ROI modes write to the *same* directory under different
filenames, so changing `growth_of.analysis_type` would otherwise leave both rate files — and both
per-position summaries — side by side, each internally consistent and disagreeing.

### `growth_of`

- **Method:** biomass-flux continuity — `mu = (dM + Phi) / M_prev`, where `Phi` is the biomass flux
  leaving the ROI, for a single ROI or multiple ROIs. `dM` is the change in mask pixels over one
  frame pair, `Phi` the biomass-weighted flow across the counted edge or line in pixels², and
  `M_prev` the mask pixels at the pair's first frame inside the region the flux closes (with the
  flux line, the biomass the line encloses); the ratio is scaled to **1/h** by the pair's
  interval. The derivation is in *Background* above. It is a relative rate over one pair, not a fitted ln(area) slope like
  `growth_analysis`' rates.
- **The flux is counted across the chamber opening only, and is weighted by biomass.** A dead-end
  chamber has one opening; the other three ROI edges are walls where no biomass can cross. Which
  edge it is varies per position and is read from that position's own crop/stabilisation rectangles
  (the stabilisation rect covers the etched label band at the *closed* end, so the chamber opens
  away from it). The `Open Sides` column in `position_summary_xROI.csv` (`position_summary.csv`
  in `single` mode) records what was counted.
- **Reads:** `Optical_flow_analysis/…/data/`. **Output:**
  `Optical_flow_GR/PosNN/{mask}_{pairing}/{channel}/[<split>/]`, mirroring the flow tree; a split
  run writes under the sanitised split token with it as a filename suffix
  (`starveddrug/growth_rates_xROI_starveddrug.txt`), as every analysis does. It has no mask
  selection of its own: it runs every `{mask}_{pairing}` tree `optical_flow` left under the
  position, for each selected channel.
- **When it refuses (rc=1):** `paths.source_directory` unset or missing, no position or channel
  selected, no `Optical_flow_analysis/` or `Segmentation_masks/`, no interval (neither
  `growth_of.frame_interval_seconds` nor `growth_analysis.time_between_images_min` set, or a
  non-positive one), a selected split with no frame range, no flow found under any position, or
  flow only for channels outside `channels.selected`. A disabled stage returns rc=0 with a note.
- **Acquisition interval:** defaults to `growth_analysis.time_between_images_min × 60`. Set
  `growth_of.frame_interval_seconds` only to override it — e.g. when optical flow was computed on
  strided/sub-ranged frames, so the pair spacing differs from the raw acquisition interval.
- **Recorded frame times:** when `Tiff/_frame_times.json` times every frame of a job (bio2tiff
  writes it; `growth_analysis` backfills it), each flow pair is scaled by its own recorded
  interval instead — all or nothing per job, like `growth_analysis`' growth fits, so the rate and
  the biomass-weighted rate it is compared with run on one clock. The run's
  `*_analysis_metadata*.json` says how many jobs used each (`frame_times`). The recorded times win
  over the interval above, `frame_interval_seconds` included: a strided pair's recorded interval
  already spans its stride.
- **Frame pairs:** a flow pair spans ONE stride of the mask set (the most common frame step — 1 for a
  full export whatever its start frame). `optical_flow` does not compute a flow across a gap in the
  mask frame numbers; it names the skipped pairs in the log and in `frame_mapping.json`
  (`frame_stride`, `skipped_pairs`). `growth_of` matches a flow field on **both** of its frames and
  drops any pair that is a gap or was computed from a different start frame. The stage message
  gives the total count; the per-job `n_pairs_dropped` and `dropped_pairs` (by reason) are in the
  stage report's `details.summary` rows (`.friendchip/reports/growth_of.json`), written only by a
  run that succeeded, and in neither `position_summary*.csv` nor the metadata JSON. A gap is
  dropped, not rescaled: a flow over three frames is not three one-frame flows. A pair is also
  skipped when its intensity image is missing (`missing_image`) or will not decode
  (`unreadable_image`) — a segmentation mask is never substituted for an image — or when
  Farneback raises on it (`flow_failed`). A paired run with no intensity images at all
  FAILS with a stated reason rather than quietly computing mask-to-mask flow under a `_paired/`
  directory; `frame_mapping.json` records the `pairing_mode` actually computed and the
  `image_source` it read.
- **A selected split must have a frame range.** If `splits.selected` names a split that
  `splits.split_ranges` does not define — renamed, deleted, or an entry whose `range` is not a
  two-element `[start, end]` — the stage **fails with that name** (rc=1) instead of running. Falling back
  to *every* frame would write the result under the requested split's folder, labelling a whole
  experiment's growth as one media regime. Deliberately unsplit work (an empty
  `splits.selected`) is unaffected. `friendchip verify growth_of` reports the same names under
  `unresolved_splits` rather than calling the tree complete.
- **Verification asks the run's own question.** `friendchip verify optical_flow` checks each
  job against the record beside its outputs, over the same dependency set `plan` and `run` use
  — the masks, the image source, the crop/stabilisation geometry, the pairing mode, the frame
  range and the split selection, so a record written for frames 1–10 does not verify clean
  under a configuration saying 1–20. It also makes the run's
  "channel not present at this position" call, so a legitimately absent channel is listed
  under `not_applicable` instead of being reported as a missing output; a channel whose
  **images** are present and whose masks are not is a failure, not an experiment shape; and an
  enabled stage with no applicable job says so rather than passing over nothing. A job whose
  numbers are complete but which lost a frame sheet, its movie or a run-level summary is listed under
  `figures_not_drawn` (see *Movies*), and under `figures_given_up` once a redraw could not draw
  them either; only the first keeps the stage from verifying complete. A disabled
  stage verifies complete with a note. Optical flow is optional: an experiment that has no
  `Optical_flow_analysis/` tree and no report of a run is not called stale, partial or missing by
  `friendchip status`, which has no row for the stage until it has a report. `friendchip verify`
  prints the count of jobs with figures not drawn and the first of them, whether it passes or
  fails; the full lists are in the report's `details.verification`.
- **`plan --stage optical_flow` predicts the directory the run writes.** A tree in an older
  version's `…/<mask>_<pairing>/farneback/<channel>/` layout is a **redo**, because that
  is what the run does with it — it recomputes into the current layout. The legacy path is
  still read by consumers (`growth_of`, the verifier); it is not used to predict this stage.
- **`growth_of`'s record names the flows.** Its verification record fingerprints the
  optical-flow HDF5s and `frame_mapping.json` alongside the masks, and its parameters cover
  the ROI, margin, slice counts and frame interval. Re-running `optical_flow`, or changing any
  of those, contradicts an existing growth-rate file instead of leaving it looking fresh.
- **`growth_of` refuses an empty scope.** Flow that exists only for a channel outside
  `channels.selected` would produce zero jobs and write nothing. The run fails with a reason
  naming the discovered channels against the selected ones; `friendchip verify growth_of` fails
  naming how many flow trees it found and the selected channels. A requested position with no optical-flow data is named in
  the message and under `positions_without_data`.
- **A denoised source is used as stored.** `denoising` already bakes the crop and the stabilisation
  shift into `Denoised_images/`, so when `optical_flow.denoised_method` names one, no further
  transform is applied. The setting is a **method** name (`wavelet`, `tv`, …): it reads the set that
  method writes with `denoising.params` (the configured method) or its defaults. A set that is not
  on disk is not a failure: the run warns and reads the raw TIFFs. A position or channel the set
  does not cover falls back to the raw TIFFs with no message; `image_source` in
  `frame_mapping.json` records which folder each job read. (An older
  FriendChip version applied the transform twice: the field came out mis-registered against the
  masks, and smaller than them wherever a crop was configured. Re-run any flow that version computed
  from a denoised source with a crop or a non-zero shift.)

### The per-frame diagnostic sheet

One `flow_analysis_frames_<prev>-<curr>.png` per frame pair, numbered by the two frames. Six panels plus a time strip. Top row: the current frame with a 10 µm scale bar, the flow vectors
over it, and speed (µm/h, clipped to biomass). Second row: local production, and two profiles
against **distance from the chamber opening** — outflow speed and production. The opening edge is
drawn in yellow and the flux line `growth_of` integrates across in cyan, so the picture and the
number refer to the same geometry: the line sits `flux_line_depth_frac` of the way into
`growth_of`'s chamber ROI (the field minus `growth_of.margin`, or `growth_of.roi` in `single`
mode), exactly the row the number is taken across. With `flux_line_depth_frac: 0` (the flux taken
at the ROI's opening edge) no line is drawn.

**Units.** The sheet, the kymograph and the mean-speed map convert with
`growth_analysis.pixel_size_um` and `growth_analysis.time_between_images_min`: a pair lasts that
nominal interval times the pair's stride. They do not read the recorded frame times or
`growth_of.frame_interval_seconds`, either of which `growth_of`'s rate can use. Without both values the
figures stay in pixels per pair.

Four things to know about reading it:

- **The vectors are coloured by speed and carry a reference arrow** under the panel. Arrow length
  alone means nothing without that key, and the arrows are drawn over biomass only — background
  flow is not transport of anything. The colour ramp is viridis **trimmed to 25–85%**: it is drawn
  over a greyscale image, and the untrimmed map's dark-navy end disappears into the cells while its
  bright-yellow end washes out against them. The same ramp is used by the speed map beside it and
  by the run-level mean map, so an arrow and a pixel of the same colour mean the same speed.
- **Production is divergence expressed in 1/h**, which makes it directly comparable to the growth
  rate the stage reports, and it is smoothed for display. At full resolution a divergence map of a
  phase image is a map of cell OUTLINES, not of production.
- **Depth is measured from the true chamber opening**, like every other depth FriendChip reports:
  the crop leaves out the entrance, so the axis starts at the crop's offset (for example ≈ 11–13 µm
  on one chamber design) and ends at the nominal `chamber.chamber_depth_microns`, and the flux line is drawn
  at its depth on that scale. Uncalibrated (no pixel size or frame interval) it stays pixels inside
  the crop.
- **The depth profiles are binned, with a 25–75% band** across the rows in each bin, and rows whose
  biomass coverage is below 5% are dropped rather than averaged — at the very mouth of the chamber
  a "row mean" over two pixels is arbitrary and enormous.
- **The strip at the bottom says where this frame sits in the run**: whole-chamber production and
  outflow speed over time, with the current frame marked. A field with no context cannot tell you
  whether the moment you are looking at is typical.

Read the **Outflow vs depth** panel first. It should rise from ~0 at the closed end to a peak
inside the chamber, then fall toward the opening — that last drop is optical flow losing signal at
the frame border, not biology, and it is why the flux line sits 30% of the way into the analysed
ROI rather than at the edge. How wide that border zone is depends on the experiment; the widths
quoted on this page (a kymograph's speed peak, a divergence map's negative band) are separate
measurements on single experiments, not one calibrated width. Read it off your own kymograph.
A profile that is flat, or negative over the body of the chamber, means
the flow is not tracking the cells and that position's growth rate should not be trusted.

### Run-level summaries

Two figures per job (position, mask type, channel), in `visualizations/` beside the frames. They
are drawn even with `save_visualizations` off:

- **`kymograph_<channel>_farneback.png`** — outflow speed and production as **depth against time**,
  with the flux line drawn on both, and the whole-chamber means beneath. This is the figure that
  shows whether the outflow ramp is a standing structure or something that drifts, and it makes the
  border attenuation visible directly: on one experiment the speed peaked 15–20 µm inside the chamber
  and fell toward the opening (one measurement, not a general width), which is why the flux line sits 30% of the way into the ROI. The
  speed panel is diverging about zero, so episodes of INFLOW at the mouth — the spurious convergence the control
  volume exists to step past — show as a distinct colour rather than as "slow". Each column is
  drawn over its pair's real time; a skipped pair leaves a blank column rather than stretching its
  neighbours across it.

  **Without a resolved chamber orientation it says less, on purpose.** When the crop/stabilisation
  geometry does not locate the opening, the same fallback the per-frame sheet uses applies
  here: the rows are left in image order and labelled *Image row (chamber orientation unresolved)*,
  the scale is an unsigned *Speed* on a sequential map, and no flux line is drawn. There is no
  depth, no outflow direction and no control volume to report, so the figure claims none of them.
  Draw the rectangles to get the depth-resolved version.

  **A stationary chamber gets a kymograph too.** Zero motion is a measurement and is drawn as zero,
  not omitted. If a requested figure cannot be rendered the stage says so at WARNING, so a
  missing figure and a figure that was never requested do not look the same.

  **A summary that fails to save is redrawn.** When the kymograph or the mean-speed map raises
  while it is drawn or saved (a full disk, an unwritable directory), the job's record names it
  under `figures_not_drawn`, and the job is not finished: verify lists it, `plan` counts it and a
  plain re-run redraws the figures from the stored flow fields, as for a lost frame sheet (see
  *Movies*). A kymograph the data cannot make (fewer than two measured pairs, no depth profile) is
  not drawn and not owed: there is nothing to draw.
- **`mean_magnitude_<channel>_farneback.png`** — mean speed over the whole run in µm/h, with the
  opening, the flux line and a scale bar. It shows the outflow funnel; it says nothing about when.

### Movies

Each visualisation set is also assembled into `flow_analysis_<channel>_farneback.mp4`, at a fixed
5 frames per second (`movies.fps` is not read). Encoding goes
through FriendChip's shared writer, so it uses the GPU (`h264_nvenc`) when NVENC is available and
degrades to `libx264` and then cv2's `mp4v` when it is not — controlled by the same
**`movies.gpu_encode`** setting (`auto` / `gpu` / `cpu`) as every other movie. Through
`h264_nvenc` or `libx264` the movie is H.264: smaller than an `mp4v` encode, and it plays in a
browser.

A movie that lost a frame is not written: when a frame's sheet cannot be drawn (or one of its two
images cannot be read), the per-frame PNGs that were drawn stay, the log names the first lost
frame pair and says the video was not written, and the stage still finishes with exit code 0. A
failed encode is the same. The job's `_job.json` then names what was not drawn
(`figures_not_drawn`), so the job is not finished: the run's summary counts it,
`friendchip verify optical_flow` lists it under `figures_not_drawn` and does not call the stage
complete, and `plan` counts it as work to redo. A plain re-run redraws the job's figures (the
run-level ones, every sheet and the movie) from the flow fields already in `data/`; the flow is
not computed again and `data/` is left as it is, apart from the record. If the stored fields
cannot be read, the job is recomputed in full.

A redraw reads no image to compute anything: the flow is the stored one, so only the sheets load
and prepare their two images. A redraw is tried once. When the redraw cannot draw the sheets, the
movie or a run-level summary either (an image that stays unreadable, an encoder that is not
there), the record names them under `figures_given_up`
in place of `figures_not_drawn`: the log and the run's summary say so,
`friendchip verify optical_flow` lists the job under `figures_given_up` and no longer holds the
stage incomplete for it, and a plain re-run skips the job. `--force`, or a change to the job's
inputs or settings, recomputes the job and draws its figures again.

A job recorded by a version that did not yet note its figures is read against the disk: with
`save_visualizations` on and no `flow_analysis_*.mp4` beside its `data/`, its figures count as not
drawn, so verify lists it under `figures_not_drawn` and a plain re-run redraws them from the
stored fields. A job with no record at all is never listed.

### ROIs: one chamber, or slices of it

`growth_of.analysis_type` is `single` (the whole chamber) or `multi` (the whole chamber **plus**
slices). Both report the same whole-chamber number — `multi` adds slices, it does not change the
headline — as long as `growth_of.roi` is unset. `roi` is read in `single` mode only (a blank or
invalid one falls back to the field minus `growth_of.margin`, with a warning); `multi`'s
whole-chamber ROI is always the field minus `margin`.

**Mind the slice names.** `h_slices` divides the chamber's WIDTH into vertical **columns**;
`v_slices` divides its HEIGHT into horizontal **bands** stacked along depth. That is the opposite
of what the names suggest, and the keys keep their spelling for compatibility. The ROI figure
labels them `col N` / `band N` so the picture is unambiguous.

**Slices are numbered in image order, not by depth.** Columns run left to right and bands top to
bottom of the frame, whichever way the chamber opens, so the band at the opening is `Band_1` for a
chamber that opens at the top and the last band for one that opens at the bottom (the `Open Sides`
column of the position summary says which). **Every slice sums the flux across all four of its
edges**: its edges are interior lines biomass crosses. Only the whole-chamber ROI is counted
across the opening alone or across the flux line, once the orientation is resolved.

**Use bands, not columns.** Measured on 19 positions of one experiment (the GFP channel, one split), the depth bands reproduce the
`growth_depth_analysis` profile — growth peaking in the chamber interior and falling toward the
closed end — at **r = +0.65 per position with 5 bands**, once the band nearest the opening is
discarded. Columns are unusable: a column spans the full chamber depth, so its boundary includes
the opening's large flux while its mass is a narrow strip, and the per-slice spread runs to
**CV 2.25** with physically impossible rates. Combining both does not help, because the column half
is the unusable half.

**Five bands is the sweet spot**, not three and not eight: three is too coarse to resolve the peak,
eight adds per-band noise without adding structure. Discard the band nearest the opening — that is
the border-attenuation zone, and including it drops the correlation from +0.65 to +0.49. Bands are
also only usable on a channel with enough biomass: on the sparse strain the near-opening band goes
0.54 → 2.62 → 6.78 as bands thin, which is flux divided by an ever-smaller mass.

#### What `growth_of` writes

Per job, in `Optical_flow_GR/PosNN/{mask}_{pairing}/{channel}/[<split>/]`. On a split run every
table and figure name below takes the split suffix, the sanitised split token after any `_xROI`
(`growth_rates_xROI_<split>.txt`, `flux_decomposition_<split>.png`); `_job.json`, the position
summary and the metadata JSON do not. Tab-separated `.txt` tables, one row per frame pair,
`Frame_Index` being the absolute number of the pair's later frame. Rates are in 1/h; fluxes are the
biomass-weighted flow summed along an ROI edge, in pixels² per frame pair. The two modes write
different names into the same directory, so only one set is present after a run:

| `single` | `multi` | What it holds |
|---|---|---|
| `growth_rates.txt` | `growth_rates_xROI.txt` | The whole-chamber growth rate per frame (`Frame_Index`, `Growth_Rate`) |
| `boundary_fluxes.txt` | `boundary_fluxes_xROI.txt` | The biomass flux across each edge of the whole-chamber ROI (`Top`, `Bottom`, `Left`, `Right`) |
| `growth_rate_plot.png` | `growth_rate_plot_xROI.png` | The whole-chamber growth rate over the run |
| — | `column_slice_growth_rates.txt` | The rate of each column (`Col_1` …, from `h_slices`) |
| — | `boundary_fluxes_columns.txt` | Each column's four edge fluxes (`Slice1_Top`, `Slice1_Bottom`, …) |
| — | `band_slice_growth_rates.txt` | The rate of each depth band (`Band_1` …, from `v_slices`) |
| — | `boundary_fluxes_bands.txt` | Each band's four edge fluxes (`Slice1_Top`, …) |

The edge fluxes of the whole-chamber ROI do not add up to its reported rate when the flux line is
in use (`flux_line_depth_frac` above 0 and the opening resolved): the rate is then taken across the
line, while the table still holds the ROI's edges.

Both modes also draw `flux_decomposition.png` and `roi_visualization.png` (below), and write
`_job.json`, the record `friendchip verify growth_of` checks the directory against. The inputs are
the `flow_x.h5` and `flow_y.h5` fields and `frame_mapping.json` from the job's
`Optical_flow_analysis/…/data/`, and the masks. One level up, in `Optical_flow_GR/PosNN/`,
`position_summary.csv` (`single`) or `position_summary_xROI.csv` (`multi`) has one row per job
(`Analysis Type`, `Method`, `Analysis Dir`, `Channel`, `Split`, the `Mean`, `Std`, `Min` and
`Max Growth Rate`, `Number of Frames`, `Open Sides`). `Analysis Dir` names the `{mask}_{pairing}`
tree the row was measured on (`binary_unpaired`, …), so with two mask types each tree has its own
row. At `Optical_flow_GR/`, each run adds a
`<timestamp>_analysis_metadata.json` (`_xROI` in `multi` mode) with the analysis type, ROI, slice
counts, margin, frame interval, the 1/h scaling, positions, splits and which clock the jobs used.

### `growth_of`'s figures

Three per (position, channel, split), each name with the split suffix on a split run, and the
first is the one to look at when a number surprises you:

- **`flux_decomposition.png`** — the flux across each of the four ROI edges, the counted edge in
  colour and the walls in grey, and beneath it the reported rate split into its accumulation
  (`d(mass)/mass`) and export (`flux/mass`) terms. A wall carrying a large *persistent* flux is the
  signature of optical flow failing at a frame border, and all three walls carrying inward flux at
  once is impossible — that is the shape a four-sided sum over the walls produces. In a packed chamber the export term should be nearly the whole rate and
  accumulation should sit near zero.
- **`growth_rate_plot.png`** (`growth_rate_plot_xROI.png` in `multi` mode) — the rate against
  time in hours, counted from frame 1 at the configured interval even when the rates themselves use
  recorded frame times, raw plus a centred rolling mean and
  the run mean, with the distribution beside it and **the percentage of frames below zero**. A
  dead-end chamber cannot shrink, so that percentage is the health metric for this measurement: measured
  on one experiment, it is ~1% with the opening-only control volume against up to 28% with a
  four-sided sum.
- **`roi_visualization.png`** — the ROI rectangles *and the geometry the number depends on*: the
  opening edge, the flux line, and the enclosed control volume shaded.

**If a figure could not be saved, the stage says so.** The three figures are drawn after the
tables and a failed save does not fail the job. The job's `_job.json` then lists the file names
under `figures_not_drawn`, the run's message counts the jobs, each job's row in the report's
`summary` carries the same list (empty when all three were saved), and
`friendchip verify growth_of` lists the job under `figures_not_drawn`. It does not make the stage
incomplete: the tables are whole, and every run of `growth_of` recomputes each job and draws its
figures again.

**If frames are missing from the growth-rate series, the stage says so.** A mask frame with no
optical-flow field is dropped and counted, with a warning naming how many and what to do
(re-run `optical_flow` over the split's frames). Pairing them with the LAST available flow field
instead would produce a full-length series of which most rows are fabricated — in one measured
case, 261 growth rates from 40 frames of flow.

### What the advice above rests on

The numbers behind *How to interpret*, each from one experiment:

- **The opening band.** The divergence reads +0.02..+0.04 across the body of the chamber and
  swings sharply negative in the first ~50-80 px at the opening.
- **Biomass weighting.** Comparing the Phase rate with the GFP rate alone in a co-culture gave a
  4–8x "discrepancy", all of it the mCherry biomass left out of the expectation.
- **Split length.** On a 28-frame split the per-frame scatter was sd 0.10–0.22; on a 260-frame
  split it was 0.05.
- **The flux line's depth.** A line at `flux_line_depth_frac` 0.10 gave 0.52 of the segmentation
  rate, against 0.88 at 0.25–0.30.

### How the rate compares with tracked growth

- **Cross-check against tracked growth — validated.** Measured on one experiment over 19 positions
  spanning both chamber orientations and both monoculture and co-culture (one split), the Phase OF rate
  is **0.97x (sd 0.13) of the biomass-weighted segmentation rate** (p = 0.24 against 1), and it
  tracks which chamber grows faster (r = 0.91; GFP against its own rate, 1.17 and r = 0.98). Those
  ratios use the whole chamber as the reference, while the estimate describes only the biomass the
  flux line encloses. Against the segmentation rate of that same region the figures are **1.07x**
  (sd 0.13) for Phase and **1.25x** (sd 0.08) for GFP, so read it as tracking the
  segmentation rate and running somewhat above it, not as unbiased. The control volume includes
  the closed-end margin band: on an exact synthetic outflow field, leaving that band out read 1.11x
  the truth, and the estimate reads 1.003x. That makes it a genuine independent check: it uses no tracking and only uses
  segmentation to say which pixels are biomass.
