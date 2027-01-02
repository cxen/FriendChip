<p align="center">
  <img src="src/friendchip/webapp/static/friendchip-logo.png" alt="Animated FriendChip logo: a green and a red cell meet, glow, divide to fill the frame, and resolve into the FriendChip wordmark" width="720">
</p>

<p align="center">
  <a href="https://doi.org/10.5281/zenodo.24727731"><img src="https://img.shields.io/badge/DOI-10.5281%2Fzenodo.24727731-blue" alt="DOI"></a>
  <a href="https://github.com/cxen/FriendChip/releases"><img src="https://img.shields.io/badge/version-1.10.0-informational" alt="version"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-yellow.svg" alt="License: MIT"></a>
  <a href="https://www.python.org"><img src="https://img.shields.io/badge/python-3.11%2B-blue?logo=python&logoColor=white" alt="Python 3.11+"></a>
  <a href="#the-three-environments"><img src="https://img.shields.io/badge/platform-linux%20%7C%20macOS-lightgrey" alt="Platform: linux | macOS"></a>
  <a href="https://pixi.sh"><img src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/prefix-dev/pixi/main/assets/badge/v0.json" alt="Pixi"></a>
</p>

## Single-cell growth rates from microfluidic timelapses of bacteria

FriendChip analyses timelapse microscopy of bacteria growing in microfluidic chambers. You give
it the raw recording, and it exports, stabilises, segments and tracks the cells and rebuilds
their lineages. It then measures how fast each cell grew, where in the chamber it grew, and, in a
co-culture, how its growth relates to its neighbours. It builds on the Image Analysis Applet by
Abhishek Vaidyanathan (see [Acknowledgements](#acknowledgements)).

<p align="center">
  <img src="wiki/images/growth-movie.gif" alt="The demo co-culture over two hours: every cell outlined, the two strains in blue and orange, each cell brighter the faster it grows" width="640">
  <br><sub>The demo co-culture over two hours: the two strains in blue and orange, each cell brighter the faster it grows.</sub>
</p>

FriendChip is for microbiologists who grow one or two strains in family machine chips and want the
same analysis on every experiment. The analyses group positions by whatever your sample sheet says
varies, such as an antibiotic dose, a medium or a strain pairing.

<p align="center">
  <img src="wiki/images/segmentation-steps.png" alt="One frame of the demo co-culture: the Phase image, the green and red fluorescence, and the three segmentation steps that outline every cell on Phase and give each one its strain" width="900">
</p>

```
bio2tiff → crop/stabilise → (denoise) → segment → track → lineage → growth → analyses
```

**Why use it**

- **One config per experiment.** A webapp writes it, one generated script runs every stage in
  order, and every output lands beside the raw data.
- **It sizes itself to your machine.** Segmentation (Omnipose) runs on an NVIDIA GPU, or on the
  CPU without one; tracking (PackTrack) runs on the CPU. Each stage measures the free memory and cores before it
  starts.
- **It checks itself before the statistics.** A quality-control stage recomputes the geometry, the
  lineage links and the growth rates, and gives a TRUSTWORTHY or REVIEW NEEDED verdict.
- **A second growth measure.** The optional optical-flow stage estimates growth from the biomass
  that leaves the chamber, without tracking a cell. On the Phase channel of one experiment (19
  positions) it gave 1.07× the tracked rate of the same part of the chamber.
- **An agent can drive it.** A Claude Code plugin teaches Claude to run the stages and read the
  outputs, and the CLI describes itself in JSON. See
  [Driving it with an agent](#driving-it-with-an-agent).
- **Tested.** More than 8,000 tests and 25 numbered invariants, each with its own regression test.

## Install

```bash
curl -fsSL https://raw.githubusercontent.com/cxen/FriendChip/main/install.sh | bash
```

The installer sets up [pixi](https://pixi.sh) if you do not have it and clones FriendChip's latest
release to `~/.local/share/friendchip`. It then builds the three environments and puts a
`friendchip` command on your PATH. FriendChip runs on Linux (x86-64) and on macOS with Apple
silicon; the full GPU path needs Linux and an NVIDIA card.

- **Updates.** `friendchip self-update` installs the latest release. The webapp says when a newer
  one exists; `FRIENDCHIP_NO_UPDATE_CHECK=1` turns that check off.
- **A shared workstation.** `bash install.sh --shared <dir>` makes one install serve every account,
  instead of about 25 GB each
  ([Getting Started](wiki/Getting-Started.md#one-install-for-every-account-on-a-machine)).
- **Notebooks.** `--with-notebooks` also sets up [uv](https://docs.astral.sh/uv/) and
  [marimo](https://marimo.io) as a global tool. If you already keep your own marimo, the installer
  leaves it alone; a marimo it installed gets any package the notebooks lack. Without the flag, on a
  terminal with no marimo found, the installer asks (Enter means no).

The installer and `friendchip self-update` ask before they update pixi, and before they update uv
and marimo when the installer installed them (Enter means yes).

```bash
curl -fsSL https://raw.githubusercontent.com/cxen/FriendChip/main/install.sh | bash -s -- --with-notebooks
```

To develop FriendChip, or to keep it somewhere specific, clone it and let pixi build the
environments:

```bash
git clone https://github.com/cxen/FriendChip && cd FriendChip
pixi install --all      # a bare `pixi install` sets up none of the three environments
```

### The three environments

Segmentation and tracking need different Python and CUDA versions. FriendChip therefore keeps three
isolated environments, and every command names one. The generated `run_pipeline.sh` picks the right
one for each stage.

| Env | Python | Runs |
|---|---|---|
| `bioio` | 3.14 | bio2tiff · denoising · every analysis · movies · optical flow · the webapp · the database |
| `omnipose` | 3.11 | segmentation · accessory_masks |
| `tracking` | 3.14 | tracking · lineage |

For Tab completion in zsh or bash, source the script that `friendchip completion zsh` (or `bash`)
prints ([how](wiki/Command-completion.md)).

## Quick start

Put the raw timelapse and its sample sheet in a directory of their own:

```
my_experiment/
├── my_experiment.lif     # untouched (Leica .lif or Nikon .nd2)
└── Metadata.txt          # one row per position: strain, medium, dose, ...
```

Only TIFFs, no raw file? Start with `friendchip import-tiffs`, or **Import TIFFs** in the webapp
([how](wiki/Guide-Start-from-TIFF-Files.md)).

The commands below are for a checkout. After the one-line installer, type `friendchip …` from any
directory instead.

**1. Configure.** This opens the webapp and writes `friendchip_config.json` and
`run_pipeline.sh` into the experiment directory.

```bash
pixi run -e bioio friendchip configure --source-dir /path/to/my_experiment
```

**2. Work through the webapp.**

- **Bio2TIFF**: export the positions and channels you want.
- **Crop/Stab**: draw a crop and a stabilisation rectangle on each chamber. **Rotation** turns an
  image of a tilted chip straight, and **Add chamber** cuts an image of two chambers into two
  positions.
- **Pipeline Settings**: check the settings.
- **Movies**: watch a preview. A drifting chamber or a wrong crop shows here, before a night of
  segmentation.

**3. Run the pipeline.** The script runs segmentation, tracking, lineage, the quality-control stage
and every analysis in order, then optical flow if you enabled it. A run takes hours: start it in
`tmux` or `screen`.

```bash
CFG=/path/to/my_experiment/friendchip_config.json
/path/to/my_experiment/run_pipeline.sh
```

**4. Ask what happened.** `status` reads every stage's report and names the stages that never
finished or finished only partly. A stage killed for memory writes no log line, but `status` names
it.

```bash
pixi run -e bioio friendchip status --config $CFG
```

**5. Look at the quality-control montage.** `status` warns until someone has looked at each montage
strip and recorded a verdict with `friendchip montage-review`
([how](wiki/Command-montage-review.md)).

The expensive stages, `bio2tiff`, `segmentation`, `tracking`, `lineage`, `growth_analysis`,
`growth_time_analysis`, `growth_radius_analysis`, `growth_depth_analysis`, `growth_significance`,
`single_cell_analysis`, `interaction_model`, `lineage_selection`, `data_quality`, `optical_flow`,
`growth_movies` and `growth_radius_movies`,
resume from a manifest written beside their outputs. Delete one position's results and re-run, and
only that position's work is done again.

To try FriendChip first, `examples/` holds a one-position co-culture (27 frames, about 170 MB once
fetched) with a complete config: [`examples/README.md`](examples/README.md) says how to fetch and
run it. [Getting Started](wiki/Getting-Started.md) has the full walk-through, with `--test` runs,
re-analysis and SLURM clusters.

## What it measures

Everything after `lineage` reads the same per-cell table. Each analysis has a wiki page on what it
computes, what it writes and how to read its figures.

| Analysis | What it gives you |
|---|---|
| [Growth rates](wiki/Analysis-Growth-Analysis.md) | Per-cell growth rates from a sliding-window ln(area) fit, with a biomass-weighted check and a cell-number rate |
| [Growth over time](wiki/Analysis-Growth-Over-Time.md) | Growth rate through the experiment, per condition |
| [Spatial correlation](wiki/Analysis-Radius-Correlation.md) | The correlation between a cell's growth and its partner fraction at each radius, and the radius where it peaks |
| [Interaction model](wiki/Analysis-Interaction-Model.md) | A screened-diffusion model that fits a screening length from the field each donor cell casts |
| [Chamber depth](wiki/Analysis-Chamber-Depth.md) | Growth against distance from the chamber opening, and depth × time maps |
| [Statistics](wiki/Analysis-Growth-Significance.md) | ANOVA, Tukey, compact letters, Dunnett against the zero-dose level, effect sizes, and the non-parametric cross-check |
| [Single-cell physiology](wiki/Analysis-Single-Cell-Physiology.md) | Filamentation, cell circularity per chamber, division checked against the masks, size homeostasis, heritability and lag |
| [Reporter expression](wiki/Analysis-Reporter-Expression.md) | Each reporter minus four backgrounds over time, and the total each lineage holds |
| [Lineage selection](wiki/Analysis-Lineage-Selection.md) | The Nozoe–Kussell–Wakamoto selection analysis |
| [Dose response](wiki/Analysis-Growth-Model.md) | The Greulich 2015 fit per channel, with confidence intervals and the MIC |
| [Optical flow](wiki/Analysis-Optical-Flow.md) | A growth rate from the biomass flux, without tracking |
| [Data quality](wiki/Analysis-Data-Quality.md) | The TRUSTWORTHY / REVIEW NEEDED verdict and the montage |

Fluorescence can label both strains, or [only one of the
two](wiki/Segmentation-and-Identity.md#one-strain-with-no-fluorescence). With one setting it instead
[measures a reporter in each
cell](wiki/Pipeline-Stage-Commands.md#when-fluorescence-measures-expression).

Across experiments, `friendchip growth-database` builds a DuckDB warehouse of every output, and
`friendchip growth-significance-multi` runs a two-way ANOVA with each acquisition as the replicate.
The webapp has a tracking viewer and a lineage cladogram. Each stage can send a message on Telegram,
Discord or email when it finishes, once you choose a service
([notifications](wiki/Command-notify.md)).

## What it works with

- **Files**: Leica `.lif` (Mark-and-Find groups) and Nikon `.nd2` (multi-scene), read through
  [bioio](https://github.com/bioio-devs/bioio), and plain, ImageJ or OME TIFFs through
  `friendchip import-tiffs`.
- **Chips**: family machine chips, whose chambers open at one end onto a medium channel, with one
  strain or two. Each crop holds one chamber.
- **Segmentation**: [Omnipose](https://github.com/kevinjohncutler/omnipose), licensed for
  non-commercial use only (see [Licence](#licence)).

## Driving it with an agent

An AI agent can run FriendChip for you. Install the
[Claude Code plugin](wiki/Claude-Code-Plugin.md):

```
/plugin install friendchip --marketplace cxen/FriendChip
```

- **The CLI describes itself.** `friendchip describe --json` lists every stage with its environment
  and output root, every command, flag and config key. `friendchip status --json` says what each
  stage's last run did. In these modes (and `plan`, and a stage's `--print-plan` or
  `--dry-run`) stdout carries only the JSON.
- **Look before you run.** `--print-plan` and `--dry-run` show what a stage would do, and
  `--test` runs a reduced stage that writes only under `Verifications/`.
- **No interpretation without your biology.** The plugin knows nothing about your strains or
  media. It refuses to open analysis outputs until it has read your *system description*, a
  Markdown file you keep beside your experiments. Its skill helps you write one.

## Documentation

| Where | What |
|---|---|
| [Wiki home](wiki/Home.md) | Task-first guides first, then one page per command and one per analysis |
| [Process a new experiment](wiki/Guide-Process-a-New-Experiment.md) | Your first experiment, step by step, to the checks that say it is done |
| [Getting Started](wiki/Getting-Started.md) | Install, the workflow, test mode and where outputs go |
| [Pipeline stages](wiki/Pipeline-Stage-Commands.md) | Each stage from export to lineage, and what it writes |
| [Analysis stages](wiki/Analysis-Stage-Commands.md) | Each analysis, its inputs, its outputs and its scopes |
| [Experiment factors](wiki/Experiment-Factors.md) | How the sample sheet tells the analyses what to group by |
| [Configuration and the webapp](wiki/Configuration-and-the-Webapp.md) | Every setting, and how stages size themselves to the hardware |
| [Claude Code plugin](wiki/Claude-Code-Plugin.md) | Have Claude drive FriendChip and read its outputs |
| [CHANGELOG](CHANGELOG.md) | What changed in each release, and why |
| [CONTRIBUTING](CONTRIBUTING.md) | The development contract and its numbered invariants |

## Development

```bash
pixi run -e bioio smoke       # the install works: import, the CLI, one tiny stage run
pixi run -e bioio lint        # ruff
pixi run -e bioio typecheck   # ty
```

[CONTRIBUTING.md](CONTRIBUTING.md) says how to propose a change and lists the numbered invariants.

## Acknowledgements

- **Abhishek Vaidyanathan** wrote the Image Analysis Applet (unpublished). FriendChip builds on
  its ideas for the growth, dose-response and interaction analyses, the tracking momentum and GPU
  path, the growth movies and the tracking viewer, and was checked against its results.
- **Todorov, Miguel Trabajo and van der Meer** wrote STrack
  ([*mSphere* 2023, doi:10.1128/msphere.00658-22](https://doi.org/10.1128/msphere.00658-22)).
  FriendChip's tracking stage builds on its ideas: cells assigned between frames by mask overlap,
  distance and orientation, with division calls.
- **Microbial Systems Ecology** wrote [MIDAP](https://github.com/Microbial-Systems-Ecology/midap)
  (MIT) and its manual track-correction tool,
  [midap_manual_tracking](https://github.com/Microbial-Systems-Ecology/midap_manual_tracking).
  FriendChip borrows MIDAP's stage structure, and its lineage stage writes MIDAP's format:
  `track_output_strack.csv`, `tracking_strack.h5` and `segmentations_strack.h5`.

## Licence

FriendChip is MIT-licensed. [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES) says what code is and is
not included, and lists every dependency with its licence.

**Omnipose is for non-commercial use.** The segmentation stage calls Omnipose as a library, under
the Omnipose NonCommercial License (University of Washington). FriendChip's MIT licence does not
change that: running the segmentation stage is use of Omnipose. Omnipose is installed into the
separate `omnipose` environment and is not shipped with FriendChip.

## Citing FriendChip

If FriendChip contributed to published work, please cite it. GitHub's **"Cite this repository"**
button reads [`CITATION.cff`](CITATION.cff).

> Xenophontos, C. (2026) *FriendChip* (version 1.10.0) [Computer program]. Zenodo. https://doi.org/10.5281/zenodo.24727731

Update the version to match the release you used. The DOI above resolves to the latest
version; each release also has its own on [Zenodo](https://doi.org/10.5281/zenodo.24727731).
The example dataset is citable on its own: https://doi.org/10.5281/zenodo.22143075.

## References

FriendChip runs published methods and standard scientific Python libraries. Please also cite those
behind the stages you relied on.

**Methods**

- **Omnipose** (cell segmentation): Cutler, K.J. et al. (2022). *Omnipose: a high-precision
  morphology-independent solution for bacterial cell segmentation.* Nature Methods 19, 1438–1448.
  [doi:10.1038/s41592-022-01639-4](https://doi.org/10.1038/s41592-022-01639-4)
- **MIDAP** (segmentation/tracking pipeline; FriendChip writes its `tracking_strack` HDF5/CSV
  layout): Microbial Systems Ecology,
  [Microbial-Systems-Ecology/midap](https://github.com/Microbial-Systems-Ecology/midap)
- **STrack** (the cell tracker MIDAP bundles): Todorov, H., Miguel Trabajo, T. & van der Meer,
  J.R. (2023). *STrack: A tool to Simply Track bacterial cells in microscopy time-lapse images.*
  mSphere 8(2):e00658-22.
  [doi:10.1128/msphere.00658-22](https://doi.org/10.1128/msphere.00658-22)
- **Greulich 2-parameter dose–response model** (growth-rate model fit): Greulich, P. et al.
  (2015). *Growth-dependent bacterial susceptibility to ribosome-targeting antibiotics.*
  Molecular Systems Biology 11, 796.
  [doi:10.15252/msb.20145949](https://doi.org/10.15252/msb.20145949)
- **Farnebäck optical flow** (optical-flow stage): Farnebäck, G. (2003). *Two-frame motion
  estimation based on polynomial expansion.* SCIA 2003, LNCS 2749, 363–370.
  [doi:10.1007/3-540-45103-X_50](https://doi.org/10.1007/3-540-45103-X_50)

**Core libraries**

- **NumPy**: Harris, C.R. et al. (2020). Nature 585, 357–362.
  [doi:10.1038/s41586-020-2649-2](https://doi.org/10.1038/s41586-020-2649-2)
- **SciPy**: Virtanen, P. et al. (2020). Nature Methods 17, 261–272.
  [doi:10.1038/s41592-019-0686-2](https://doi.org/10.1038/s41592-019-0686-2)
- **scikit-image**: van der Walt, S. et al. (2014). PeerJ 2, e453.
  [doi:10.7717/peerj.453](https://doi.org/10.7717/peerj.453)
- **Matplotlib**: Hunter, J.D. (2007). Computing in Science & Engineering 9, 90–95.
  [doi:10.1109/MCSE.2007.55](https://doi.org/10.1109/MCSE.2007.55)
- **CuPy** (GPU arrays): Okuta, R. et al. (2017). *CuPy: A NumPy-compatible library for NVIDIA
  GPU calculations.* Workshop on ML Systems (LearningSys), NIPS 2017.
  [paper](http://learningsys.org/nips17/assets/papers/paper_16.pdf)
- **OpenCV** (image transforms, optical flow): Bradski, G. (2000). Dr. Dobb's Journal of
  Software Tools.
- **statsmodels** (ANOVA / effect sizes): Seabold, S. & Perktold, J. (2010). Proc. 9th Python
  in Science Conf. (SciPy 2010), 92–96.
  [doi:10.25080/Majora-92bf1922-011](https://doi.org/10.25080/Majora-92bf1922-011)
- **bioio** (LIF/ND2 reading): BioIO Contributors. *BioIO* (software).
  [github.com/bioio-devs/bioio](https://github.com/bioio-devs/bioio)
  [doi:10.5281/zenodo.22755965](https://doi.org/10.5281/zenodo.22755965)

> These cite each library's reference paper (bioio: its software record), not a specific version;
> to cite the version you ran, check that project's own `CITATION`/`CITATION.cff`.
