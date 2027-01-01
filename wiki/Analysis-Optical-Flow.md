# Analysis: Optical Flow & OF Growth Rates

**Stages:** `optical_flow` + `growth_of` · **Env:** `bioio` · **Disabled by default**

These two stages measure biomass motion and growth **without tracking cells**. `optical_flow` computes a
motion field: the displacement of the image at every pixel between two consecutive frames. `growth_of`
turns the biomass that leaves the chamber into a growth rate. The segmentation masks are still needed,
to say which pixels are biomass.

## What you do with it

Use optical flow:

- where colonies are too dense for reliable single-cell tracking;
- as an independent check on the tracked growth rates;
- when you want the growth of the **bulk biomass**, not of single cells.

Most users leave both stages off and use the tracked growth rates ([[Analysis Growth Analysis]]).

To use them:

1. Turn `optical_flow.enabled` and `growth_of.enabled` on (the webapp's Optical Flow page).
2. Draw each position's crop and stabilisation rectangles. They say which edge of the chamber is open.
3. After segmentation, run the three stages in order. `accessory_masks` writes the `binary` masks that
   optical flow reads by default.

```bash
pixi run -e omnipose friendchip accessory_masks --config <exp>/friendchip_config.json
pixi run -e bioio friendchip optical_flow --config <exp>/friendchip_config.json
pixi run -e bioio friendchip growth_of --config <exp>/friendchip_config.json
```

Then open each job's `flux_decomposition.png` and `growth_rate_plot.png` under
`Optical_flow_GR/PosNN/{mask}_{pairing}/{channel}/[<split>/]`. The kymograph is under
`Optical_flow_analysis/PosNN/{mask}_{pairing}/{channel}/visualizations/`.

`run_pipeline.sh`, `batch pipeline` and the SLURM `final` job end with these three stages. While a stage
is off it returns at once (exit 0), with no notification and no row in `friendchip status`.

## Reading the figures

In these figures, *production* is local growth (the divergence of the flow, in 1/h) and the *flux line*
is the line across the chamber where `growth_of` counts the biomass that leaves.

![Optical-flow growth rate of the demo's Phase channel over two hours, steady around 0.2 per hour, with its distribution beside it](images/optical-flow-growth-rate.png)

*`growth_rate_plot_xROI.png` of the demo experiment in `examples/`, Phase channel: the rate of all the biomass the flux
line encloses. No frame is below zero, as a packed chamber should show.*

![One frame pair of the demo: the frame, its flow vectors, speed, local production, outflow and production against depth, and a time strip](images/optical-flow-frame-sheet.png)

*`flow_analysis_frames_020-021.png` of the same run. In* Outflow vs depth *the speed rises from about zero at the closed
end to a peak inside the chamber, then falls toward the opening: the flow follows the cells.*

| Figure | What it shows | How to read it |
|---|---|---|
| `flow_analysis_frames_<prev>-<curr>.png` | One frame pair: the frame, the flow vectors over it, speed, local production, outflow speed and production against distance from the opening, and a time strip | Read the *Outflow vs depth* panel first. The curve should rise from about zero at the closed end to a peak inside the chamber, then fall toward the opening. A curve that is flat, or negative over the body of the chamber, means the flow does not follow the cells |
| `kymograph_<channel>_farneback.png` | Outflow speed and production as depth against time, with the flux line on both | Shows whether the outflow pattern stays in place or drifts. Flow into the chamber at the mouth has its own colour |
| `mean_magnitude_<channel>_farneback.png` | Mean speed over the whole run, with the opening and the flux line | Shows where the biomass flows out, not when |
| `flow_analysis_<channel>_farneback.mp4` | The per-frame sheets as a movie | As the sheet |
| `flux_decomposition.png` | The flux across each edge of the analysed region: the counted edge in colour, the walls in grey. Below it, the rate split into accumulation and export | In a packed chamber export is nearly the whole rate, and accumulation stays near zero. A wall with a large flux that persists means optical flow is failing at the frame border |
| `growth_rate_plot.png` (`growth_rate_plot_xROI.png` in `multi` mode) | The rate over time, its distribution, and the percentage of frames below zero | The biomass in a packed dead-end chamber does not shrink, so many frames below zero mean a poor measurement |
| `roi_visualization.png` | The analysed region, the opening edge, the flux line and the enclosed region | Check that the opening and the line are where they should be |

Each figure is described in full under *Reference* below.

## How to interpret

- **The rate describes bulk expansion.** It is the growth of all the biomass the flux line encloses, not
  the elongation of single cells.
- **Positive production means a region is expanding.** Negative production means it is shrinking or
  being pushed together. Across the body of the chamber, expect small positive values. You can compare
  production directly with the growth rate, because both are in 1/h.
- **Ignore the band at the opening.** Production turns sharply negative there because cells leave the
  field of view. The band is an artefact, not biology.
- **Compare with all strains, weighted by biomass.** Flow on a Phase channel sees every strain in the
  chamber. Weight each channel's tracked rate by its share of the biomass. If you compare with one
  strain alone, you will see a several-fold difference that is only the other strain's biomass.
- **Expect agreement in rank, with a small positive bias.** The rate shows which chamber grows faster,
  and reads somewhat above the tracked rate of the same region (*How the rate compares with tracked
  growth*, below). Do not read it as unbiased.
- **Do not use a short split.** On a few dozen frames the scatter between frames hides the signal. A few
  hundred frames reduce the scatter to a fraction.
- **Check the flux line in `roi_visualization.png`.** `growth_of.flux_line_depth_frac` (default 0.30)
  places the line 30% of the region's height in from the opening. Much closer to the opening the rate
  reads well below the tracked rate. Much deeper, the rate describes only the slow closed end. The region
  is not the chamber's true depth, because the crop leaves out the entrance.
- **Draw the rectangles.** Without usable crop and stabilisation rectangles, `growth_of` sums the flux
  over all four edges and says so in the log. The walls carry a false inward flux that can make the rate
  negative in a chamber that is growing.

## Next step

Compare the rate with the biomass-weighted rate of every channel from [[Analysis Growth Analysis]], and
the depth bands with the profile in [[Analysis Chamber Depth]].

## Background

### What question it answers

*How fast is the biomass in a chamber growing, and where in the chamber is it expanding, measured without
following any single cell?* `optical_flow` answers "where", with a map of local expansion for every frame
pair. `growth_of` answers "how fast", with one growth rate per frame pair.

### Where the method comes from

| Piece | Origin |
|---|---|
| Dense optical flow by polynomial expansion | Farnebäck (2003), *Image Analysis: SCIA 2003*, Lecture Notes in Computer Science 2749. FriendChip calls OpenCV's implementation, `cv2.calcOpticalFlowFarneback` |
| Contrast-limited adaptive histogram equalisation (CLAHE) on each frame before the flow | Zuiderveld (1994), in *Graphics Gems IV*. OpenCV's implementation |
| Divergence and curl of the field | finite differences (NumPy `np.gradient`) |
| Growth rate from biomass flux | FriendChip's own estimator, derived from the continuity equation (conservation of biomass) below |

### Why it is used here

A chamber is a dead end with a single opening onto the medium channel. Cells grow, push each other
outward, and leave through that opening. Once a chamber is packed, nearly all new biomass leaves it, and
the outflow through the opening measures growth.

Counting the outflow needs no tracked cell. The estimate can therefore check the tracked growth rates,
and it still works where tracking is unreliable. Farnebäck's method gives a vector at every pixel and
handles the small displacements of packed bacteria well.

### The mathematics

**The flow field** (`optical_flow`). In `paired` mode the two images are prepared first
(*What Farneback compares*, below). In `unpaired` mode the two 8-bit masks are compared directly.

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

**Why divergence is growth.** Let ρ be the biomass per unit area, u its velocity and μ its growth rate.
Biomass is conserved except where it is made:

```
∂ρ/∂t + ∇·(ρu) = μρ
```

In a packed chamber ρ is nearly constant, and then ∇·u ≈ μ: local expansion of the flow is local growth.
Integrate the same equation over a region V with boundary ∂V and outward normal n:

```
dM/dt + Φ = μ M        M = ∫_V ρ dA   (biomass inside V)
                        Φ = ∮_∂V ρ u·n dl   (biomass leaving V per unit time)
⇒  μ = (dM/dt + Φ) / M
```

No biomass crosses a wall (u·n = 0). In a dead-end chamber Φ is the flux through the opening alone.

**The estimator** (`growth_of`), for one frame pair, with biomass counted as mask pixels (ρ = 1 inside the
mask, 0 outside):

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

The **ROI** (region of interest) is the field inset by `growth_of.margin` on every side, or
`growth_of.roi` in `single` mode. The **control volume** is the region whose biomass is measured. It runs
from the flux line to the frame edge at the closed end, across the ROI's columns. The flux line is at row
r of the ROI, set by `flux_line_depth_frac` (f):

```
H = ROI height        r = round(H·(1 − f))  if the opening is at the bottom
                      r = round(H·f)        if it is at the top          clamped to [1, H − 2]
```

- With f = 0 the flux is taken across the ROI's opening edge, and M_prev is the mask pixels of the whole
  ROI.
- With no resolved opening, the flux is summed over all four ROI edges.
- Depth slices (bands and columns) always sum the flux over all four of their edges.

ΔM/M_prev is the *accumulation* term of `flux_decomposition.png`, and Φ/M_prev the *export* term. The
rate is a relative change over one pair, not a fitted slope of ln(area) like `growth_analysis`' rates.

### What it cannot tell you

- **Per-cell physiology.** The rate says nothing about single cells, divisions or lineages.
- **Which strain grew.** Flow on a Phase channel sees every strain in the chamber.
- **Anything at the frame border.** Optical flow loses signal where cells leave the field.
- **Mass.** Biomass is mask pixels in one focal plane: a projected area, not a volume or a dry mass.
- **A rate for a chamber whose orientation is unknown.** Without the rectangles the walls are counted,
  and their false flux can drive the rate negative.

## Reference

### `optical_flow`

#### Settings

| Key | Default | What it does |
|---|---|---|
| `optical_flow.enabled` | `false` | Runs the stage. Off, it returns rc=0 with a note. |
| `optical_flow.mask_types` | `["binary"]` | The mask sets to use, one output tree each. `accessory_masks` writes `binary` and `shadow`; segmentation writes `cp_masks`. `outlines` is retired and refused: segmentation writes no outline files any more. |
| `optical_flow.pairing_mode` | `paired` | `paired` compares consecutive images of the channel. `unpaired` compares consecutive masks of the selected type. |
| `optical_flow.denoised_method` | `null` | `paired` mode only. The name of a denoising **method** (`wavelet`, `tv`, …) whose images to read; blank = the raw TIFFs. |
| `optical_flow.save_visualizations` | `true` | Draws the per-frame sheets and their movie. Off, the stage still writes the flow fields, the tables and the two run-level figures, and runs much faster. `--test` never draws the sheets. |

There is one job per position, mask type and selected channel (`channels.selected`). Reporter channels
are left out under `acquisition.fluorescence_is_expression`.

#### What Farneback compares

In `paired` mode each image is prepared in three steps:

1. The image is cropped and shifted into the masks' frame. A denoised image already is.
2. It is scaled to 8 bits over one range for the whole job: the 1st to 99th percentile of the non-zero
   intensities of 10 evenly spaced frames.
3. Its contrast is equalised with CLAHE (clip limit 2.0, 8 × 8 tiles).

Farneback then runs with the fixed parameters listed in *The mathematics*. None of them is a config key.
Vectors slower than the 5th percentile of the speeds inside the later mask are set to zero, wherever they
lie. A pair whose mask holds no cells gets no cut.

The mask does not clip the flow. The stored fields and tables cover the whole frame, background included.
Only the speed, production and depth figures average over biomass.

**Frames and frame pairs:**

- A pair spans one *stride*: the most common step between mask frame numbers (1 for a full export). A
  pair that spans a gap is skipped and named.
- A channel imaged on fewer loops than Phase is compared on its own acquired frames, though its masks are
  on every Phase frame.
- A frame whose mask holds no cells has no speed or production. The value is NaN, the time strip and the
  kymograph show a gap, and the log gives the count.

**Denoised images.** The stage reads the set that the named method writes with `denoising.params` (the
configured method) or with its defaults. If the set is not on disk, the run warns and reads the raw
TIFFs. A position or channel missing from the set is read from the raw TIFFs with no message. Check
`image_source` in `frame_mapping.json` for the folder each job read.

#### What `optical_flow` writes

Each job writes to `Optical_flow_analysis/PosNN/{mask}_{paired|unpaired}/{channel}/`, in `data/` and
`visualizations/`. `data/` holds six fields of the flow after the speed cut, over the whole frame. Flow is
in pixels per frame pair, `direction` in radians (image y points down), and `divergence` and `curl` per
pair. Only the figures convert to µm/h and 1/h.

| Field | Per-pair stack | Mean over the run | Per-frame statistics | Run statistics |
|---|---|---|---|---|
| speed | `magnitude.h5` | `mean_magnitude.npy` | `magnitude.csv` | `magnitude_metadata.json` |
| x component | `flow_x.h5` | `mean_flow_x.npy` | `flow_x.csv` | `flow_x_metadata.json` |
| y component | `flow_y.h5` | `mean_flow_y.npy` | `flow_y.csv` | `flow_y_metadata.json` |
| angle | `direction.h5` | `mean_direction.npy` | `direction.csv` | `direction_metadata.json` |
| expansion | `divergence.h5` | `mean_divergence.npy` | `divergence.csv` | `divergence_metadata.json` |
| rotation | `curl.h5` | `mean_curl.npy` | `curl.csv` | `curl_metadata.json` |

| File | What it holds |
|---|---|
| `.h5` | one plane per frame pair, in a dataset named after the file |
| `.npy` | the mean plane |
| `.csv` | one row per frame (`Frame, Mean, Std, Max, Min` over every pixel) |
| `_metadata.json` | the run's `mean`, `std`, `max` and `min` |
| `summary_table.csv` | per frame, the mean and SD of the speed over the moving pixels, and the mean direction, divergence and curl over every pixel. Moving pixels include background flow above the speed cut, so the speed is not a per-cell figure |
| `frame_mapping.json` | the frames, the pairs, the stride (`frame_stride`), the `pairing_mode`, the `image_source`, and every skipped pair with its reason (`skipped_pairs`) |
| `_job.json` | the record that a re-run and `friendchip verify` check the job against |

| Skip reason | Meaning |
|---|---|
| `gap` | the pair spans a gap in the mask frame numbers |
| `missing_image` | one of the two images is missing |
| `unreadable_image` | one of the two images could not be read |
| `flow_failed` | Farneback failed on the pair |

#### When `optical_flow` fails (rc=1)

- No position or no channel is selected. Under `acquisition.fluorescence_is_expression` a
  `channels.selected` of reporters only leaves no channel: the message names them. Add Phase. `plan`
  and `verify` give the same reason, so `verify` never reports such a stage complete.
- A paired run with no intensity images at all fails with the reason.
- In `paired` mode on raw TIFFs, a position whose crop and stabilisation rectangles cannot be applied
  fails by name. The other positions still run.
- A channel whose images exist and whose masks do not is a failure. A channel absent at a position is
  listed under `not_applicable`.

#### What a re-run does

A finished job is skipped until something that changes its numbers changes: the masks, the image source,
the crop and stabilisation rectangles, the pairing mode or the frame range. Switching
`save_visualizations` on also re-runs it. A change to the splits does not, because the flow covers the
whole frame range.

**Changing a setting that only the figures read does not redraw them.** Run `optical_flow` with `--force`
after changing one of these:

- `growth_of.flux_line_depth_frac`, `growth_of.margin`, `growth_of.roi` or `growth_of.analysis_type`;
- `growth_analysis.pixel_size_um` or `growth_analysis.time_between_images_min`;
- `chamber.chamber_depth_microns`.

`optical_flow` removes its own earlier output for a job it is about to redo. The resume check comes first,
so a job that is already complete is never touched. `growth_of` recomputes every job on each run. It
clears the job's directory once the flow fields have loaded, and replaces the position summary. Both
stages remove only files with their own declared names, so anything else in the directory is left alone.

#### Figures and movies that could not be drawn

A lost figure does not fail the stage (exit code 0). The flow fields and tables are complete, and the log
names the first lost frame pair. A movie is written only when every sheet was drawn.

| In the record | Meaning | What to do |
|---|---|---|
| `figures_not_drawn` | A sheet, the movie, the kymograph or the mean-speed map could not be drawn or saved. The job is not finished: `friendchip verify optical_flow` lists it and does not call the stage complete, and `plan` counts it. | Run the stage again. It redraws the figures from the stored flow fields. If those cannot be read, the job is recomputed. |
| `figures_given_up` | The redraw failed too, for example because an image stays unreadable. Verify lists the job but no longer holds the stage incomplete for it, and a plain re-run skips it. | Fix the cause, then run with `--force`. A change to the job's inputs or settings also redraws the figures. |

A kymograph that the data cannot give (fewer than two measured pairs, or no depth profile) is not counted
as lost.

#### What `friendchip verify` and `status` say

`friendchip verify optical_flow` checks each job against its record, over the same inputs and settings a
re-run compares. It prints how many jobs have figures not drawn and names the first ones; the full lists
are in the report's `details.verification`. A disabled stage verifies complete with a note, and an enabled
stage with no job to check says so. Optical flow is optional: `friendchip status` has no row for it until
the stage has a report.

### The per-frame diagnostic sheet

One `flow_analysis_frames_<prev>-<curr>.png` per frame pair, numbered by the two frames.

| Panel | What it shows |
|---|---|
| Top left | the current frame, with a 10 µm scale bar |
| Top middle | the flow vectors, over biomass only, coloured by speed, with a reference arrow below |
| Top right | speed (µm/h) over biomass, on the same colour scale as the vectors |
| Second row, left | local production (1/h), smoothed for display |
| Second row, middle and right | outflow speed and production against distance from the opening |
| Bottom strip | production and outflow speed of the whole chamber over time, with the current frame marked |

How to read it:

- **The opening edge is yellow and the flux line is cyan.** The line is the row where `growth_of` takes
  the flux. With `growth_of.flux_line_depth_frac` at 0 no line is drawn.
- **The same colour means the same speed** in the vectors, in the speed map beside them and in the
  mean-speed map.
- **Depth is measured from the true chamber opening.** The crop leaves out the entrance, so the axis
  starts at the crop's offset and ends at `chamber.chamber_depth_microns`.
- **The depth profiles are binned.** The shaded band is the 25th to 75th percentile of the rows in a bin.
  Rows with less than 5% biomass are dropped.

Read the **Outflow vs depth** panel first. The speed should rise from about 0 at the closed end to a peak
inside the chamber, then fall toward the opening. The last fall is optical flow losing signal at the frame
border, not biology. The width of that border zone depends on the experiment: read it off your own
kymograph. If the profile is flat, or negative over the body of the chamber, do not trust that position's
growth rate.

**Units.** The sheet, the kymograph and the mean-speed map use `growth_analysis.pixel_size_um` and
`growth_analysis.time_between_images_min`, times the pair's stride. They do not read the recorded frame
times or `growth_of.frame_interval_seconds`, although `growth_of`'s rate can use either. Without both
values the figures stay in pixels per pair, and depth in pixels inside the crop.

### Run-level summaries

Two figures per job, in `visualizations/` beside the sheets. Both are drawn even with
`save_visualizations` off.

- **`kymograph_<channel>_farneback.png`** shows outflow speed and production as **depth against time**,
  with the flux line on both and the whole-chamber means below.
  - The speed scale is centred on zero: flow into the chamber at the mouth has a different colour from
    outflow. That inflow is an artefact of the frame border.
  - Each column covers its pair's real time, and a skipped pair leaves a blank column.
  - When the opening cannot be located, the rows stay in image order, labelled *Image row (chamber
    orientation unresolved)*. The scale is then *Speed* without a direction, and no flux line is drawn.
    Draw the rectangles to get depth.
  - A chamber where nothing moves gets a kymograph that reads zero.
- **`mean_magnitude_<channel>_farneback.png`** shows the mean speed over the whole run in µm/h, with the
  opening, the flux line and a scale bar.

### Movies

The sheets are assembled into `flow_analysis_<channel>_farneback.mp4`, at a fixed 5 frames per second.
`movies.gpu_encode` chooses the encoder ([[Command movies and single-track-movie]] → *Encoder
(`gpu_encode`)*); the other `movies` settings do not apply.

### `growth_of`

`growth_of` computes `mu = (dM + Phi) / M_prev` for every frame pair (*The mathematics*, above). It runs on
every `{mask}_{pairing}` tree that `optical_flow` left under a position, for each selected channel and
split.

#### Settings

| Key | Default | What it does |
|---|---|---|
| `growth_of.enabled` | `false` | Runs the stage. Off, it returns rc=0 with a note. |
| `growth_of.analysis_type` | `multi` | `single`: the whole chamber. `multi`: the whole chamber plus slices. |
| `growth_of.flux_line_depth_frac` | `0.30` | Depth of the flux line, as a fraction of the ROI's height from the opening. `0` takes the flux at the ROI's opening edge. Values are limited to 0–0.45 without a message. |
| `growth_of.margin` | `30` | Inset of the ROI from every edge of the field, in pixels, limited to 0–200 without a message. It is not scaled by the pixel size ([[Configuration and the Webapp]] → *Settings that are in pixels*). |
| `growth_of.roi` | `null` | The ROI in `single` mode only. Blank or invalid = the field minus `margin`, with a warning. `multi` ignores it. |
| `growth_of.h_slices` | `1` | Number of vertical **columns**, 1–10. |
| `growth_of.v_slices` | `5` | Number of horizontal **bands**, stacked along depth, 1–10. |
| `growth_of.frame_interval_seconds` | `null` | Overrides `growth_analysis.time_between_images_min` × 60. Set it when the flow was computed on strided frames, whose spacing differs from the acquisition interval. |

`growth_of.h_slices` and `growth_of.v_slices` are limited to their range without a message.

#### The opening

A dead-end chamber has one opening, and the flux is counted there only. The opening is read from each
position's crop and stabilisation rectangles. The stabilisation rectangle covers the etched label at the
closed end, so the chamber opens away from it. The `Open Sides` column of the position summary says which
edge was counted, or `all`.

#### The clock

When `Tiff/_frame_times.json` times every frame of a job, each pair is scaled by its own recorded
interval. `bio2tiff` writes that file, and `growth_analysis` adds it to an older export. Recorded times
win over `growth_of.frame_interval_seconds`. If one frame is not timed, the whole job uses the configured
interval. The run's metadata JSON says how many jobs used each clock (`frame_times`).

#### Frame pairs that are not measured

`growth_of` drops a pair when its frames span a gap, when the flow was computed from a different start
frame, or when there is no flow for it. The stage message gives the total. The counts per job are
`n_pairs_dropped` and `dropped_pairs` (by reason: `gap`, `interval_mismatch`, `no_flow`), in the
`details.summary` rows of `.friendchip/reports/growth_of.json`. Only a run that succeeded writes them. For
missing flow, run `optical_flow` again over the split's frames.

#### When `growth_of` refuses (rc=1)

| Cause | What to do |
|---|---|
| `paths.source_directory` is unset or missing, or no position or channel is selected. Under `acquisition.fluorescence_is_expression` a `channels.selected` of reporters only leaves no channel, and the message names them. `friendchip verify growth_of` gives the same reason and never reports the stage complete | Complete the config. With reporters only, add Phase. |
| No `Optical_flow_analysis/` or `Segmentation_masks/`, or no flow under any position | Run the missing stage. |
| No interval, or one that is not positive | Set `growth_analysis.time_between_images_min` or `growth_of.frame_interval_seconds`. |
| `splits.selected` names a split with no usable `range` in `splits.split_ranges`. `friendchip verify growth_of` lists it under `unresolved_splits` | Correct the split's name or its `[start, end]`. |
| The flow belongs only to channels outside `channels.selected`. The message names both | Select the channel, or run `optical_flow` on the selected ones. |

`friendchip plan` shows a refusal that comes from the config alone, as the stage's `count_note`. These are
an unset source directory, no position or channel, no usable interval, and an undefined split. A
`growth_of.enabled` that is not `true` or `false` is one too.

An empty `splits.selected` is not an error: the job then covers the whole movie, without splits.

A requested position with no flow data does not fail the run. The message and `positions_without_data`
name it.

#### Verifying

`friendchip verify growth_of` compares each job with its `_job.json`. A result is stale when the flow
fields, `frame_mapping.json`, the masks, the recorded frame times, the ROI, the margin, the slice counts,
the flux line or the interval have changed since. Verify also fails when the only flow found
belongs to channels that are not selected. It names the number of flow trees and the selected channels.

### ROIs: one chamber, or slices of it

With `growth_of.roi` unset, `single` and `multi` report the same whole-chamber rate.

**The key names are the opposite of what they suggest.** `h_slices` divides the chamber's WIDTH into
vertical **columns**. `v_slices` divides its HEIGHT into horizontal **bands**. The ROI figure labels them
`col N` and `band N`.

**Slices are numbered in image order, not by depth.** Columns run left to right and bands top to bottom.
The band at the opening is `Band_1` for a chamber that opens at the top, and the last band for one that
opens at the bottom (see `Open Sides`).

**Use bands, not columns.** A column spans the full depth of the chamber. Its boundary includes the large
flux at the opening and its mass is a narrow strip, and the rates it gives can be physically impossible.
Bands follow the depth profile of `growth_depth_analysis`, under three conditions:

- Keep five bands. Three do not resolve the peak in the chamber interior, and eight add noise per band
  without more detail.
- Discard the band nearest the opening, where the flow loses signal.
- Use a channel with enough biomass. On a sparse strain the rate of the band near the opening grows as
  the bands get thinner, because the flux is divided by very little mass.

#### What `growth_of` writes

Each job writes to `Optical_flow_GR/PosNN/{mask}_{pairing}/{channel}/[<split>/]`. On a split run every
table and figure name ends with the split's token (`growth_rates_xROI_<split>.txt`,
`flux_decomposition_<split>.png`). The names of `_job.json`, the position summary and the metadata JSON
carry no token. The tables are tab-separated, with one row per frame pair.
`Frame_Index` is the absolute number of the pair's later frame. Rates are in 1/h, and fluxes in pixels²
per frame pair. A run leaves one mode's files in the directory:

| `single` | `multi` | What it holds |
|---|---|---|
| `growth_rates.txt` | `growth_rates_xROI.txt` | The whole-chamber growth rate per frame (`Frame_Index`, `Growth_Rate`) |
| `boundary_fluxes.txt` | `boundary_fluxes_xROI.txt` | The biomass flux across each edge of the whole-chamber ROI (`Top`, `Bottom`, `Left`, `Right`) |
| `growth_rate_plot.png` | `growth_rate_plot_xROI.png` | The whole-chamber growth rate over the run |
| — | `column_slice_growth_rates.txt` | The rate of each column (`Col_1` …, from `h_slices`) |
| — | `boundary_fluxes_columns.txt` | Each column's four edge fluxes (`Slice1_Top`, `Slice1_Bottom`, …) |
| — | `band_slice_growth_rates.txt` | The rate of each depth band (`Band_1` …, from `v_slices`) |
| — | `boundary_fluxes_bands.txt` | Each band's four edge fluxes (`Slice1_Top`, …) |
| `flux_decomposition.png` | `flux_decomposition.png` | The edge fluxes, and the rate split into its two terms |
| `roi_visualization.png` | `roi_visualization.png` | The geometry |
| `_job.json` | `_job.json` | The record `friendchip verify growth_of` checks |

With a flux line in use, the edge fluxes in the table do not add up to the reported rate: the rate uses the
flux across the line.

**Per position**, in `Optical_flow_GR/PosNN/`: `position_summary.csv` (`single`) or
`position_summary_xROI.csv` (`multi`), one row per job. Its columns are `Analysis Type`, `Method`,
`Analysis Dir` (the `{mask}_{pairing}` tree), `Channel`, `Split`, `Mean Growth Rate`, `Std Growth Rate`,
`Min Growth Rate`, `Max Growth Rate`, `Number of Frames` and `Open Sides`.

**Per run**, in `Optical_flow_GR/`: `<timestamp>_analysis_metadata.json` (`single`) or
`<timestamp>_analysis_metadata_xROI.json` (`multi`), with the settings, positions, splits and clock.

### `growth_of`'s figures

- **`flux_decomposition.png`**: look here first when a number surprises you. The upper panel shows the flux
  across each ROI edge, the counted edge in colour and the walls in grey. The lower panel splits the rate
  into accumulation (`d(mass)/mass`) and export (`flux/mass`). If all three walls carry inward flux at
  once, optical flow is failing: no biomass can cross a wall.
- **`growth_rate_plot.png`** (`growth_rate_plot_xROI.png` in `multi` mode): the raw rate against time in
  hours, a centred rolling mean, the run mean, and the distribution with the percentage of frames below
  zero. The time axis counts from frame 1 at the configured interval, even when the rates use recorded
  frame times.
- **`roi_visualization.png`**: the ROI rectangles, the opening edge in yellow, the flux line dashed and the
  control volume shaded. The subtitle names the counted edge and the line's depth.

A figure that could not be saved does not fail the job or make the stage incomplete. The run's message
counts such jobs, and `friendchip verify growth_of` lists them under `figures_not_drawn`. The next run
draws the figures again.

### How the rate compares with tracked growth

The comparison was measured on one experiment: 19 positions, both chamber orientations, monocultures and
co-cultures, one split. Each ratio is the optical-flow rate over the biomass-weighted segmentation rate.

| Channel | Segmentation rate of | Ratio (sd) | Correlation across chambers |
|---|---|---|---|
| Phase | the whole chamber | 0.97 (0.13), p = 0.24 against 1 | r = 0.91 |
| GFP, against its own rate | the whole chamber | 1.17 | r = 0.98 |
| Phase | the region the flux line encloses | 1.07 (0.13) | — |
| GFP | the region the flux line encloses | 1.25 (0.08) | — |

The estimate describes only the region the flux line encloses, so the last two rows are the fair
comparison. On an exact synthetic outflow the estimate reads 1.003 times the truth.

### What the advice above rests on

Each number comes from one experiment:

| Advice | Measurement |
|---|---|
| Ignore the band at the opening | Divergence was +0.02 to +0.04 over the body of the chamber, and sharply negative in the first 50–80 px at the opening. In a kymograph the speed peaked 15–20 µm inside the chamber |
| Compare with all strains | The Phase rate against the GFP rate alone, in a co-culture, differed 4 to 8 times |
| Do not use a short split | The scatter between frames was sd 0.10–0.22 on 28 frames and 0.05 on 260 frames |
| Keep the flux line at its default | A line at 0.10 gave 0.52 of the segmentation rate, against 0.88 at 0.25–0.30 |
| Watch the share of frames below zero | About 1% with the flux counted at the opening, up to 28% with all four edges |
| Use five bands and discard the one at the opening | r = +0.65 per position with the depth profile (19 positions, GFP, one split), and +0.49 with that band included |
| Do not use columns | The spread between slices reached CV 2.25 |
| Avoid bands on a sparse strain | The rate of the band near the opening went 0.54, 2.62, 6.78 as the bands got thinner |

## Edge cases

| What you have | What happens, and what to do |
|---|---|
| An `Optical_flow_analysis/` tree with an extra `farneback/` level (`{mask}_{pairing}/farneback/{channel}/`), from an older FriendChip version | `growth_of` and verification still read it. `plan` calls it a redo, and the next `optical_flow` run recomputes it without that level. |
| Flow that an older version computed from a denoised source, with a crop or a shift | The crop and shift were applied twice, and the field does not match the masks. Run `optical_flow` again. |
| A job recorded by a version that did not note its figures | With `save_visualizations` on and no `flow_analysis_*.mp4`, its figures count as not drawn, and a plain re-run redraws them. A job with no record at all is not listed. |
