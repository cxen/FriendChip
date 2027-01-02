---
name: friendchip
description: Use when working in or on a directory that holds `friendchip_config.json`, `Growth_rates_analysis/`, `Tracking/`, `Segmentation_masks/`, `.friendchip/reports/`, a `friendchip_study.json` or a FriendChip growth warehouse `.duckdb`, even when FriendChip is not named — to say what finished and what is left (`friendchip status`), run or re-run stages, read growth-rate, proximity and dose-response outputs without misreading them, or set up a new project (the system description `lab-biology.md`, sample sheets, configs, experiment records, study registries). FriendChip is a config-first microfluidics timelapse pipeline (Leica .lif, Nikon .nd2 or a folder of TIFFs → one TIFF per frame → segmentation → tracking → lineage → per-cell growth rates and spatial / dose-response analyses) driven through its `friendchip` CLI.
---

# Driving FriendChip

FriendChip turns a microscope timelapse of a microfluidic chamber into per-cell growth rates and
the analyses built on them. Each **experiment** is a directory that holds everything about itself:
`friendchip_config.json`, the stage reports under `.friendchip/`, and every output. Nothing lives in
the FriendChip checkout. Run and inspect it through the CLI.

**FriendChip is generic.** What its outputs mean depends on the user's experimental system. The user's
own `lab-biology.md` describes that, and this skill does not (§6). If they have none, help them write one.

**New to FriendChip, or a new project?** `references/project-setup.md` lists everything a project
needs (the system description, the sample sheets, the configs, a record per experiment, the study
registries) and how to make each with the user's own content.

## 1. Connect

Every command runs through Pixi from a FriendChip checkout, in the environment that stage needs:

```bash
pixi run -e bioio friendchip --help                         # also proves the install
pixi run -e bioio friendchip status --config <exp>/friendchip_config.json
```

Outside the checkout (an experiment directory, another repo), point Pixi at it:
`pixi run --manifest-path <checkout>/pixi.toml -e bioio friendchip …`. Take that manifest from the
first of these that names one:

1. **The stage reports.** Each records the manifest that wrote it (`process.manifest` in
   `<exp>/.friendchip/reports/*.json`); the session-start hook names every one, newest first,
   with whether it exists on this machine and whether it is a linked git worktree (a likely
   development copy). If the session opened elsewhere, read that one field from the reports yourself.
   Never use a path that does not exist here: it came with a copy of the experiment. `status` may run
   from any present one. When several are named, or the one named is a worktree, ask the user which
   checkout to use before running a processing stage.
2. **`run_pipeline.sh`**, when the experiment has one: its `MANIFEST=` line.
3. **Ask the user** where their FriendChip checkout is. Do not search the disk for one.

In a shared install, which this account cannot write, a plain `pixi run` fails. Run
`<checkout>/../bin/friendchip …` instead; it picks the environment itself.

Once `status` runs, `status --json` → `checkouts` lists every checkout that wrote the reports, each
with `exists_here`; more than one means they were not all written by the same code.

| Env | For |
|---|---|
| `bioio` | `bio2tiff`, `denoising`, `configure`, every analysis, `movies`, `status`, `batch`, `study`, `growth-database`, `explore` |
| `omnipose` | `segmentation`, `accessory_masks` |
| `tracking` | `tracking`, `lineage` |

`describe --json` names each stage's env (`stages[].env`); `batch` picks it for you.

Never run FriendChip with a global `python`, and never import one env's packages in another.
(`scripts/watch_run.py`, §4, is the one exception: stdlib only, it runs without Pixi.) An
experiment's config lives at `<experiment>/friendchip_config.json` by contract, and FriendChip
refuses to use or write one anywhere else. A refusal means that the config's `source_directory` is
wrong: `friendchip configure --source-dir <experiment>` rewrites it. That command opens the webapp and
blocks until the user finishes in the browser, so hand it to the user. Never place a config by hand. For a new experiment with no config yet, `configure --source-dir <experiment> --init-only`
writes one from the raw file and exits (see `references/project-setup.md` §4).

## 2. Ask the tool, not this skill

FriendChip describes itself. Where these two commands disagree with this page, they are right.

```bash
pixi run -e bioio friendchip describe --json      # schema friendchip.describe/1
pixi run -e bioio friendchip status --config <exp>/friendchip_config.json --json   # friendchip.status/2
```

`describe --json` lists every stage (its pixi env, its place in the `pipeline` and `reanalyse`
orders, its output root), every command with every flag (a nested command's under `subcommands`),
every config key with its default, the help text behind each webapp parameter, and the output layout
with its two rules. Read a config key's meaning from `parameter_help`, never guess it from the key's
name: each entry's `text` says what the setting does and its `why` why it is there (empty when the
entry gives none), and its `config_keys` name the keys it explains. `status --json` carries the same
verdicts as the table below, as fields, with the same exit code. On an experiment where no stage has
a report yet, `status` exits 1 and says so: that is "nothing has run", not a failure.

## 3. Start with `status`, always

```bash
pixi run -e bioio friendchip status --config <exp>/friendchip_config.json [--all] [--json]
```

This answers "did it run?". A stage's exit code does not.

| Status | Meaning |
|---|---|
| `ok` | finished, verified |
| `partial` | finished with verification gaps. **rc was 0**, so this is the only place the gap shows |
| `failed` | non-zero exit |
| `running` | no result yet and the writing process is alive. Healthy |
| `never finished` | no result and the process is gone: crashed, or killed for memory, **which writes no log line** |
| `unknown` | written on another host (SLURM); liveness not checkable here |
| `not run` | no report (shown with `--all`) |

A row reading `ok` can still describe the wrong thing. Read the warnings under the table (the
`--json` field is in brackets):

- **The stage last ran BEFORE a stage it reads ran again** (`stale_generation`): its output
  describes a previous generation of its input.
- **It reports success but reads a stage that did not complete** (`built_on_incomplete_input`).
- **It ran under another declaration of excluded positions** (`declaration_stale`).
- **It ran before the coupled replicate gate, which is armed for this experiment**
  (`coupled_gate_stale`; the gate is explained in §5): its level statistics may still hold a chamber
  the gate now leaves out. Re-run it.
- **data_quality's verdict is REVIEW NEEDED** (`data_quality_verdict`): a QC job or split produced
  no result, or a ground-truth check failed.
- **The reports were written on more than one machine** (`multiple_hosts`): they do not all
  describe one run. A report copied in with the experiment is not a verdict on this machine's run.
- **data_quality's montage has not been reviewed** (`montage_review`): see §4. A newly processed
  experiment is not done until someone has looked.
- **The reports were written by more than one FriendChip checkout, or by one absent from this
  machine** (`multiple_checkouts`, `checkouts[].exists_here`): not all the same code, or code
  this machine cannot run.
- **The excluded-positions declaration cannot be read** (`declaration_error`): every analysis
  stage refuses the config until it is fixed.
- **Tracking split folders were written without the split's `+`** (`tracking_folders_without_sign`):
  lineage and every analysis leave them unread. Rename each as the warning says to read it as
  that split, or delete it and re-track.
- **Channels still tracked per split** (`tracking_layout.per_split`): the older layout, read as it
  is; re-track to get the whole-movie layout, where `growth_analysis` cuts each split out of one
  tree per channel.
- **The experiment's generated SLURM scripts are older than this FriendChip's generator**
  (`stale_slurm_scripts`): regenerate them (`friendchip generate-slurm --config …`) before the
  next cluster run; an old script can fail on the cluster without a visible error.

`wiki/Command-status.md` in the checkout explains every other warning. `status` never decides work;
re-running is your call.

The table's cells can be cut off when its output is captured by a tool; `--json` holds them whole.

`status`, `status --json`, `describe --json`, `plan`, `validate` and `montage-review` without
`--sheet` / `--record` only read, so they are fine under a read-only instruction. Do not read
`.friendchip/reports/*.json` by hand instead: the files hold none of the warnings above.

## 4. Running stages

```
bio2tiff (export)                         crop/stab is applied on the fly; denoising is optional
→ segmentation → tracking → lineage       `batch pipeline` starts here
→ proximity → growth_analysis → data_quality → the other growth analyses → movies → growth_model
                                          `reanalyse` is this line
→ accessory_masks → optical_flow → growth_of      off by default; not in `reanalyse`
```

`friendchip plan --config …` lists every stage in the order a run takes them, the optional and the
switched-off ones included. `describe --json` gives each stage's `pipeline_position` /
`reanalyse_position`. Prefer them over this sketch.

- **Only TIFFs, no `.lif` or `.nd2`:** `friendchip import-tiffs --source-dir <exp> --from <folder> --dry-run`
  prints how it reads the file names; without `--dry-run` it sets the experiment up and exports it.
  Read `wiki/Guide-Start-from-TIFF-Files.md` in the checkout first.
- **Denoising is optional.** Nothing reads its frames unless `segmentation.use_denoised`,
  `optical_flow.denoised_method` or `movies.tiff_source` says so.
- **Export first:** `bio2tiff` is not part of `pipeline`. Run it (`batch bio2tiff …`), and set the
  crop/stab ROIs in `friendchip configure`, before `batch pipeline`.
- **One experiment, everything after lineage:** `friendchip reanalyse --config …`.
- **Many experiments, or any loop:** `friendchip batch <stage|pipeline> --list exps.tsv --log batch.log`.
  The list is one experiment directory per line (or `<label><TAB><path>`; `#` comments), each
  already holding its config. `batch` skips stages that already read `ok`, waits for a live run on the
  same experiment, and judges completion by the stage report, not the exit code. Never write a `for`
  loop instead.
- **Before a run:** `friendchip validate` / `friendchip plan` ("will this run?"). **After:** `status`.
- **Until a `lab-biology.md` has been read (§6), a command that names an analysis output is refused.**
  Every stage still launches, plans and prints its `--help`. An output is a path under
  `Growth_rates_analysis/` or an analysis directory (an `ls` or `cd` included), an output file's name
  (`growth_data.csv`, any `.duckdb`, so also `growth-database --out study.duckdb`), or any file named
  from inside an analysis directory. Read the description first.
- **After processing a new experiment, look at the montage.** `data_quality` draws strips of the
  lowest- and highest-growth cells of every channel in every split, and its verdict certifies the
  tables against the segmentation, not against the cells. `friendchip montage-review --config …`
  lists the strips, which are PNGs; open each one. `--sheet` writes `montage_review.csv` beside
  the montage; fill one verdict per strip (`artefact` / `real` / `unsure`), then `--record
  --reviewer "<who>"` reads it. **Never record a verdict for a strip you have not opened**; if your
  tools cannot show you an image, leave the review to the user and say so.
- **`--test`** runs a reduced scope into `Verifications/` and writes no stage report. It is not
  evidence about the real outputs.
- **Waiting on a run:** `python3 <checkout>/scripts/watch_run.py --pid <pid>` (or `--slurm <job>`) prints
  `ARMED`, heartbeats, and exactly one final line. A hand-written watcher that fails is silent.

**Assume a shared machine.** Never run two heavy stages (or a stage beside the test suite) at
once: each sizes itself to the whole machine, and together they run out of memory. Read the
`effective cap=` line a stage logs before you leave it overnight. To see what is running, read the
`running` row of `status`, or `ps -u "$USER"` by eye. Never kill by `pgrep -f` pattern: it matches
itself and other users' processes.

**After a killed run**, `friendchip cleanup` lists the temp dirs it left, and `--apply` deletes them.
With `--config` it also covers that experiment's:

- orphaned temporary files (`*.partial`, `tmp*.tmp`) and staging folders;
- per-split tracking folders that a re-track replaced;
- stale split cuts of a split that `growth_analysis.selected_splits` leaves out;
- outline files (`<stem>_cp_outlines.tif`) that an earlier version wrote beside the masks, only when you
  add `--outlines`;
- macOS junk files;
- mask, exported-TIFF and denoised directories of every channel that the sample sheet declares holds no
  strain.

While a run holds that config, the first four are listed and kept, even with `--apply`. **The last two
are deleted all the same.** Run it without `--apply` first and read the list (§8).

## 5. Reading outputs — the layout is the contract

```
Growth_rates_analysis/<scope>/<analysis>/<split>/<name>_<scope>_<split>.ext
```

- **Scope:** `whole_chamber` (every cell), `interface_both_<R>um` (both strains' cells whose
  partner fraction within R µm passes that distance's cut) and `interface_<R>um` (the receiving
  strain's interface cells beside the donor's whole-chamber row; written only when the experiment
  declares a donor/receiver pair). The scopes written are listed in
  `Growth_rates_analysis/growth_scopes.json`; read that, never the config.
- **Split:** one per configured time segment of the timelapse, typically one per medium condition.
  An unsplit experiment has neither the subdirectory nor the suffix.
- The per-scope table is `<scope>/growth_data.csv`. Experiment-level tables (`factors.csv`,
  `cm_concentrations.csv`) sit at the `Growth_rates_analysis/` root.
- **Never pool scopes, and never pool splits.** A scope is a different population; a split is a
  different condition and a different time window.
- **Some positions are deliberately left out of the pooled numbers**, by three rules:
  - *sparse*: a position × channel below `growth_analysis.min_cells_per_frame` (default 20 cells per
    frame) is too sparse to be a replicate (`sparse_excluded`);
  - *coupled*: in a split listed in `analysis.factors.dose_splits`, both strains of a prototroph +
    auxotroph position leave when either is sparse (`coupled_excluded`). With that list empty the rule is
    not applied, and each stage says so;
  - *declared*: `growth_analysis.excluded_positions` holds positions the user excluded with a reason
    (`declared_excluded`).

  All three are dropped from every per-level statistic, fit and summary figure and kept in every
  per-position output, flagged there or named in the stage's report. A per-position table therefore holds
  rows the summary does not: a mean you compute yourself without the three rules is not the stage's.

Where each analysis writes: `references/outputs.md`.

## 6. Interpretation needs the user's biology, not this skill

FriendChip cannot tell you which channel is which strain, what each split's medium is, which strain
carries which resistance, or which way an effect is expected to go. File and directory names cannot
either. Before writing any interpretive sentence:

1. **Read the user's system description, `lab-biology.md`**, in the experiment directory or
   the nearest directory above it (the session-start hook names it), and read all of it. If there
   is none, look for one they point you to; otherwise **offer to write it with them**
   (`references/system-description.md`). Never replace it with a guess from names. The plugin's gate
   enforces this: analysis outputs stay closed until a `lab-biology.md` has been read in the session,
   with Read or a whole-file `cat` (a search or a listing does not count). Do not work around a
   refusal with another tool.
2. **Read the experiment's declared roles,** never assume them: the experiment type and
   `strains.csv` / `Metadata.txt` factors, which FriendChip reads into `factors.csv`.
3. **Check the grouping factor in `factors.csv`.** It may be a numeric dose or categorical (a
   medium, a strain pairing). Dose-response views only exist for a numeric factor with a zero.

Tool-level facts that hold for any experiment:

- **Splits are separate conditions.** Analyse within one split. A cross-split difference confounds
  the condition with time, cell age and chamber fill.
- **Positions are technical replicates.** When a treatment is assigned by block of positions, it is
  confounded with position, and **single-experiment statistics are descriptive**. Inference needs
  replicate acquisitions: `growth-significance-multi` uses one date + microscope as the replicate.
- **Local density is not a clean crowding variable in a packed, one-exit chamber.** It partly
  encodes how far from the opening a cell sits. That is why the partner-effect table adjusts for
  own-strain density and depth.
- **Amount × distance.** How far a partner still matters is answered by `interaction_model`'s ℓ_s,
  the annulus correlation sweep in `growth_radius_analysis`, and
  `partner_effect_<R>um_whole_chamber.csv`. **The interface scopes are not a distance result**: the
  5/10/15 µm discs are nested, so a trend across them cannot separate many far partners from few
  close ones.
- **Fluorescence is a strain label by default**, not a phenotype. Two settings change what a channel
  means, so read both in the config first:
  - `acquisition.fluorescence_is_expression` on: fluorescence is the measurement. Read each reporter against
    all four backgrounds (`wiki/Analysis-Reporter-Expression.md`), and never `intensity_mean`, which is
    then Phase brightness.
  - `acquisition.nonfluorescent_strain` on: one strain has no colour. Its cells are the channel `NonFluor`.

## 7. Ways a result can look fine and not be

| Looks like | Actually check |
|---|---|
| A stage exited 0 | `status` says `ok`, not `partial` |
| `status` says `ok` | no stale-generation, incomplete-input or declaration warning names it (§3) |
| A Greulich dose-response row (potency, MIC) | Take the potency from `half_inhibition_dose` with its 95% CI. The `IC50` column is the model's concentration scale, **not** the dose that halves growth. `half_inhibition_dose_extrapolated` true: that dose lies past the highest one tested |
| The same row's fit | its one `status`, before any number. `fit ok` is a fit; `unconstrained…` is provisional (a parameter sits on its bound, or the IC50's SE exceeds it); `refused: …` (no dose response, `R² ≤ 0`; `lack of fit`) and `skipped: …` (`non-monotone dose-response`, `fewer than 4 concentrations`) are not results. A refusal can itself be the finding; what it means depends on the system (§6) |
| A 95% CI on a dose-response parameter | `ci_basis`: an interval from one date (`positions`) is within-day precision, not between-day. An open end (0 or `inf`) means the data do not bound it |
| The annulus peak radius in the radius tables | it describes the arrangement; its agreement with ℓ_s does not confirm ℓ_s. A ξ (`correlation_length_um`) in an older range table is a retired estimator that fails humped profiles: ignore it |
| ℓ_s, the fitted distance over which one partner's contribution fades (`interaction_model`) | `fit_status` is `ok` and `identifiable` is 1; then `saturation_status`: `saturation_degenerate` (a negative amplitude, i.e. more partner field with *less* growth, or K_m far below the field) leaves ℓ_s in the table and `fit_status` unchanged, so it is not screened out for you; then `ell_s_support`: `weak` is a flat profile: the fit cannot tell that length from a field flat across the chamber, so read it as weakly identified. Only the joint across-dose emission fit refuses a negative amplitude regardless of R² (`joint_status` `amplitude_negative`) |
| Division rates, cycle statistics | the keep fraction beside them. Rates are refused when validation keeps < 0.50 of divisions **or** < 0.85× the share kept at the reference level (level 0, else the best-kept level). `unvalidated` rows mean no mask stack was available, not zero |
| An interface-scope growth rate | a partner-rich subset; read `interface_kept_share`. Not a distance effect |
| `lineage_selection` reports not applicable | correct when the chamber fills the field of view. Not a bug |
| A difference between levels in a split where the treatment is absent | position-to-position noise: the floor for judging the treated split |
| One mean for a split that starts with a medium switch | it may average a transient and a steady state. Look at the time course (`time_analysis/`) first |

A refused number is shown as refused. Never re-fit it, re-derive it or average it back in.

## 8. Data safety

- **Never delete or modify raw `.lif` / `.nd2` files.** Eyeball every cleanup list; move first,
  delete second.
- **`friendchip cleanup --config … --apply` deletes exported TIFFs**: the TIFF, mask and denoised
  directories of each channel the sample sheet declares holds no strain. Run it without `--apply`,
  read the list against the sheet, then apply.
- Writes go through FriendChip (`friendchip configure`, `friendchip migrate`), never by hand-editing
  `friendchip_config.json` or a stage report. The throwaway copy below is the one exception.
- To try something that writes, use a **throwaway copy** of an experiment (recipe in
  `references/workflows.md`). In the copy's config set `paths.source_directory` and
  `experiment.source_directory` to `"."` and `notifications.backend` to `"none"`. Otherwise the copy
  is refused for naming another directory, and every stage you run on it sends the owner a
  notification.
- Back up anything a run will overwrite in place before running it.

## 9. Report what was established

Name the experiment path, the scope and split every number came from, the grouping factor, and what
was **not** checked: *"Whole chamber, split `X`, channel `Y`: mean rate rises from level A to
level B; one acquisition, so descriptive"*. Do not name a mechanism from one experiment.

Worked recipes: `references/workflows.md`.
