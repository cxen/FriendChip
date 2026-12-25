# FriendChip Wiki

**FriendChip** is a config-first Python pipeline for microfluidics image analysis. It takes raw
Leica `.lif` or Nikon `.nd2` timelapse files, or a folder of TIFFs, all the way to quantified
single-cell growth rates, dose–response curves, spatial cross-feeding interaction lengths, and
statistical comparisons.

```
bio2tiff → crop/stabilise → (denoise) → segment → track → lineage → growth & analysis
```

A single JSON config (`friendchip_config.json`) lives next to each experiment. One webapp
configures every stage; one `friendchip` CLI runs them.

FriendChip builds on the Image Analysis Applet by Abhishek Vaidyanathan, from which its core methods (the sliding-window
growth fit, the partner-fraction radius sweep, momentum tracking and the Greulich dose fit) originate.

---

## Start here: what do you want to do?

Just the commands, from the raw recording to growth rates: **[[Quick Start]]**.

Each guide walks through one task, in order, and says how to tell each step worked:

| I want to… | Guide |
|---|---|
| process my first experiment, from the raw file to growth rates | **[[Guide Process a New Experiment]]** |
| process an experiment when all I have is TIFF files | **[[Guide Start from TIFF Files]]** |
| draw the crop and stabilisation rectangles on every position | **[[Guide Draw Crop and Stabilisation Rectangles]]** |
| know whether an experiment is done and its numbers can be trusted | **[[Guide Is My Experiment Done]]** |
| read the main growth figure and the table behind it | **[[Guide Read the Headline Result]]** |
| test whether doses differ, fit the dose response, pool replicates | **[[Guide Compare Doses and Replicates]]** |
| tell growth, elongation and division apart in stressed cells | **[[Guide Growth Elongation and Division]]** |

The rest of the wiki is the reference these guides draw on.

---

## How this wiki is organised

This wiki has three parts: two for the two ways you interact with FriendChip, and a reference
for the code:

### Part 1 — Commands (how to *run* it)
Every CLI command and every flag, what it does, and when you'd reach for it.

- **[[Getting Started]]** — install, the three Pixi environments, the basic workflow
- **[[Configuration and the Webapp]]** — the config file, the `configure` UI, experiment layout
- **[[Work Locally]]** — optional rclone staging: run the pipeline on local disk, copy results back
- **[[Experiment Factors]]** — grouping axes, the `Metadata.txt` schema, `strains.csv`
- **[[CLI Common Flags]]** — flags shared by every stage command (`--config`, `--test`, …), the environment variables, and `cleanup`, which removes what a killed run left
- **[[Command configure]]** — open the config webapp
- **[[Command import tiffs]]** — start from TIFFs when the `.lif` or `.nd2` file is gone
- **[[Command validate plan verify]]** — pre-flight checks, checkpoint repair, and `migrate` for configs written by an older FriendChip
- **[[Command status]]** — what each stage's report says happened; catches a stage that was killed or finished only partly (`--json` for scripts and agents)
- **[[Command montage-review]]** — list `data_quality`'s montage strips, give each a verdict, and record the look `status` asks for on every new experiment
- **[[Command describe]]** — what this FriendChip contains, as JSON: stages, commands, config keys, parameter help
- **[[Command completion]]** — Tab completion for `friendchip` and `pixi run ... friendchip` in zsh or bash
- **[[Command self-update]]** — move a git install to the latest release and reinstall its environments
- **[[Claude Code Plugin]]** — the `friendchip` plugin: drive FriendChip and read its outputs from Claude Code outside this repository
- **[[Command batch]]** — one stage or the whole pipeline over a list of experiments, one at a time; a stage is done when its whole-run report reads `ok` or `partial`
- **[[Pipeline Stage Commands]]** — bio2tiff, denoising, segmentation, tracking, lineage, accessory_masks, optical_flow, growth_of
- **[[Analysis Stage Commands]]** — proximity, growth_analysis, growth_time_analysis, growth_radius_analysis, growth_depth_analysis, growth_significance, single_cell_analysis, interaction_model, lineage_selection, data_quality, growth_movies, growth_radius_movies, growth_model
- **[[Command reanalyse]]** — re-run everything downstream of lineage in one shot
- **[[Command movies and single-track-movie]]** — timelapse and single-cell movies
- **[[Command growth-model]]** — Greulich dose–response fit (IC50 / MIC)
- **[[Command growth-significance-multi]]** — two-way ANOVA across biological replicates
- **[[Command study]]** — the experiments that belong together across microscopes: a registry of include globs + reasoned exclusions, `sync` from the instrument trees, `status` = are the aggregate/DB still built from what is on disk
- **[[Command aggregate]]** — merge experiments into `unified_growth_data.csv` (one tree, or a study)
- **[[Command growth-database]]** — build the cross-experiment DuckDB database for cross-date queries
- **[[Command explore]]** — install the interactive Marimo notebook
- **[[Command notify]]** — notification setup (Telegram / Discord / email)
- **[[Command generate-slurm]]** — generate HPC / SLURM job scripts

### Part 2 — Analyses (how to *read* it)
Every analysis: where the method comes from, what it measures, and how to interpret the numbers and plots.

- **[[Segmentation and Identity]]** — how cells are outlined and given a strain, each guard and why it is needed (read before any per-strain number)
- **[[Analysis Growth Rate Metric]]** — the core ln(area) sliding-window growth rate (read this first)
- **[[Analysis Growth Analysis]]** — per-cell growth tables and the dose–response curve
- **[[Analysis Growth Over Time]]** — growth-rate time series
- **[[Analysis Growth Significance]]** — ANOVA, Tukey HSD, CLD, effect sizes, strain views, mixed-effects
- **[[Analysis Growth Model]]** — Greulich fit, IC50, MIC
- **[[Analysis Two-Way ANOVA]]** — biological-replicate two-way ANOVA
- **[[Analysis Radius Correlation]]** — growth vs partner proximity at the configured distances, peak radius, nearest donor
- **[[Analysis Chamber Depth]]** — growth vs distance from the chamber opening, in µm
- **[[Analysis Interaction Model]]** — screened-diffusion cross-feeding model (mechanistic ℓ_s), plus the joint across-dose donor-emission fit
- **[[Analysis Lineage Selection]]** — Nozoe–Kussell–Wakamoto fitness landscape
- **[[Analysis Single-Cell Physiology]]** — filamentation, division, heritability, size homeostasis, intensity
- **[[Analysis Reporter Expression]]** — how bright each reporter is over time, per level and per lineage, when fluorescence measures expression
- **[[Analysis Data Quality]]** — ground-truth QC of the per-cell columns
- **[[Analysis Optical Flow]]** — flow-field biomass growth
- **[[Analysis Cross-Experiment Aggregation]]** — pooling replicates

#### Which analysis answers which question

Each analysis page opens with a *Background*: the question it answers, where the method comes
from, why it is used, its formulas, and what it cannot tell you.

| Question | Analysis |
|---|---|
| How fast is a cell growing, and how is that measured? | [[Analysis Growth Rate Metric]] |
| What is the growth rate of each strain in each chamber, over the whole chamber and at the interface between strains? | [[Analysis Growth Analysis]] |
| How does growth change through each media period? | [[Analysis Growth Over Time]] |
| Do the doses (or other levels) differ in growth within one experiment, and by how much? | [[Analysis Growth Significance]] |
| Does a dose effect replicate across independent acquisitions? | [[Analysis Two-Way ANOVA]] |
| What dose-response curve fits the data, and what are its half-inhibition dose and MIC? | [[Analysis Growth Model]] |
| Does a cell grow differently with more of the other strain nearby, and over what distance? | [[Analysis Radius Correlation]] |
| What interaction length does a diffusion model of exchanged metabolites give? | [[Analysis Interaction Model]] |
| How does growth change with distance from the chamber opening? | [[Analysis Chamber Depth]] |
| How do growth and expression change with depth over the movie, and where are the edges? | [[Analysis Chamber Depth]] |
| Where did the medium switch, and is each analysis window steady? | [[Analysis Data Quality]] |
| How do cell size, division, and the cell cycle change? | [[Analysis Single-Cell Physiology]] |
| How much of a reporter do the cells hold, and when does that change? | [[Analysis Reporter Expression]] |
| Is there selection between lineages, and on which trait? | [[Analysis Lineage Selection]] |
| Can the per-cell numbers be trusted? | [[Analysis Data Quality]] |
| Does an estimate of biomass growth made without tracking agree? | [[Analysis Optical Flow]] |
| How are experiments pooled for cross-replicate statistics? | [[Analysis Cross-Experiment Aggregation]] |

Cells stressed, filamenting or dividing oddly? **[[Guide Growth Elongation and Division]]** says
which of these outputs tells growth, elongation and division apart, and how to read each.

### Part 3 — API reference (how the code is organised)
Generated from the source each time the wiki is published, so it is never edited by hand.

- **[[API reference|API]]** — the public functions, classes and constants of every area, and a
  Developer reference for the shared runner helpers (`friendchip.runners._helpers`)

---

## The experiment this wiki uses as a running example

Many pages refer to a co-culture experiment to make the interpretation concrete:

- **The prototroph** (Strain A, on the GFP channel in this example) — makes its own amino acids.
- **The auxotroph** (Strain B, on mCherry here) — cannot make
  one amino acid, so its only source is what the prototroph **leaks**.
- **Which channel carries which strain is the sample sheet's to say, never the fluorophore's.** A
  swapped pairing (prototroph on mCherry) is analysed, coloured and grouped by cell type exactly
  like the usual one — see [[Experiment Factors]].
- **The drug** (the `Cm` dose factor by default) is an **environmental variable** swept across
  sub-inhibitory doses (a zero and a few doses below the MIC), *not* an MIC assay.

> **Resistance does not follow from either role.** A prototroph can be **sensitive** or
> resistant, and so can an auxotroph. Which partner is resistant depends on the strains in each
> pairing, not on the channel — see [[Experiment Factors]].

The scientific question is **cross-feeding**: does the prototroph feed the auxotroph, and over what
spatial range? Keep this in mind when a page talks about
"donor", "receiver", or "interaction length" (the peak radius, ℓ_s).

> **Tip:** the most important single concept in the whole pipeline is the growth-rate metric and the
> distinction between the *positive-only* and *signed* trajectories. Start with
> **[[Analysis Growth Rate Metric]]**.
