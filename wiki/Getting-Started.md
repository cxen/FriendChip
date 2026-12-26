# Getting Started

> First experiment? [[Guide Process a New Experiment]] takes it from the raw file to growth rates,
> step by step.

## What FriendChip does

FriendChip measures how cells grow in microfluidic chips, starting from the raw microscope timelapse. It
reads Leica `.lif` and Nikon `.nd2` files. With only TIFFs, see [[Guide Start from TIFF Files]]. The full
pipeline is (denoising is optional):

```
export TIFFs → crop/stabilise → (denoise) → segment cells → track → build lineages → compute growth & run analyses
```

Each experiment is **self-contained**: its config, stage reports, run state and all outputs live under the
experiment's own source directory. FriendChip never writes into the code repository.

## Install

### Requirements

- **Platforms:** Linux (x86-64) and macOS on Apple silicon. Windows and Intel Macs are not supported.
- **GPU (optional):** segmentation, tracking and lineage use an NVIDIA GPU on Linux, with a driver of 535 or
  newer (CUDA 12.2; `nvidia-smi` prints both). With an older driver Pixi refuses to start FriendChip.
  On a Mac, segmentation uses the Apple GPU where PyTorch can, and tracking and lineage the CPU. With no GPU
  all three run on the CPU. On an Apple M6, the Apple GPU segmented 3 to 4 times faster than the CPU.
- **Disk:** about 25 GB for the three environments. Several accounts on one machine can share one install:
  see *One install for every account on a machine* below.
- `git` and `curl` must be on your PATH.

### Recommended: one-line installer

```bash
curl -fsSL https://raw.githubusercontent.com/cxen/FriendChip/main/install.sh | bash
```

The installer:

1. installs Pixi, the environment manager, if you do not have it;
2. clones the repository to `~/.local/share/friendchip` and checks out the latest release (the highest
   `v<version>` tag, never a pre-release);
3. installs all three environments;
4. writes a `friendchip` command to `~/.local/bin`. If that directory is not on your PATH, the installer
   adds an `export PATH=…` line to `~/.zshrc` (zsh) or `~/.bashrc` (any other shell). Open a new terminal
   afterwards.

- **Another location:** set `FRIENDCHIP_INSTALL_DIR=<dir>` for the installer
  (`curl … | FRIENDCHIP_INSTALL_DIR=<dir> bash`). The `friendchip` command remembers the location.
- **Start `friendchip` from a folder you can enter.** If your account cannot enter the folder (another
  user's home, say), the command stops and names the folder. Change to a folder of your own and run the
  command again. `friendchip self-update` runs from any folder.
- **Running the installer again** moves the install to the latest release when it is behind one, then
  installs the environments again. On a terminal it asks whether to update Pixi, and also uv and marimo if
  it installed them itself (Enter means yes). With no terminal it asks nothing and updates none of them.
  To update, prefer `friendchip self-update` (*Updating*,
  below).

**Notebooks** ([[Command explore]]) need marimo, which is not installed by default. On a terminal, when the
installer finds no marimo it asks whether to install it (Enter means no). To install it without being
asked, add `--with-notebooks` (`curl … | bash -s -- --with-notebooks`) or set
`FRIENDCHIP_WITH_NOTEBOOKS=1`. The installer then sets up uv and marimo as a global tool. Later runs, and `friendchip self-update`, offer
to update them.

| Your marimo | What the installer does |
|---|---|
| None | Installs uv and marimo, with `--with-notebooks` or when you answer yes. |
| Installed by the installer, and missing a package the notebooks need | With `--with-notebooks`, adds the package and keeps the packages marimo already has. Without the flag, prints the `uv tool install` command and changes nothing. |
| Your own | If you already keep your own uv or marimo, the installer leaves it alone and never offers to update it. With `--with-notebooks` it prints the command that adds what is missing. |
| Holds something a plain `uv tool install` would drop (a package from git or a folder, constraints or settings) | Names the missing packages and marimo's `uv-receipt.toml`, and installs nothing. Add them yourself. |

### One install for every account on a machine

On a shared workstation, install FriendChip once and let every account run it. Each user types
`friendchip`, everyone runs the same version, and the disk holds one copy.

1. Choose a directory on a disk with room for it, such as `/opt/friendchip`, and an account to own it. Only
   that account can change or update the install. The install cannot be moved afterwards, because its path is
   written into the environments.
2. As that account, download the installer and run it with `--shared`:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/cxen/FriendChip/main/install.sh | bash -s -- --shared /opt/friendchip
   ```

3. As root, once, put it on every account's PATH:

   ```bash
   ln -s /opt/friendchip/bin/friendchip /usr/local/bin/friendchip
   ```

4. From another account, check it: `friendchip --version`.

The directory holds the checkout (`app/`), its own Pixi (`bin/`) and the package cache (`cache/`, readable by
the owning account only). Nobody else needs Pixi or a clone. Experiments, notification settings, the models
Omnipose downloads and marimo stay each user's own. `--with-notebooks` is refused with `--shared`: a user who
wants notebooks installs marimo themselves.

- **An account with an earlier install of its own** keeps running that one while `~/.local/bin/friendchip`
  exists. To switch, remove that file and the old install's directory (`~/.local/share/friendchip` unless it
  was installed elsewhere).
- **Use the `friendchip` command, not `pixi run`.** A plain `pixi run` fails on an install you cannot write.
  `friendchip batch` and the `run_pipeline.sh` that FriendChip writes already use the right command.
- **On a cluster, use an install you own.** Scripts from `friendchip generate-slurm` do not work with a shared
  install that you cannot write.

### For development: manual Pixi setup

```bash
curl -fsSL https://pixi.sh/install.sh | bash      # or: brew install pixi
git clone https://github.com/cxen/FriendChip
cd FriendChip
pixi install --all      # all three environments; a bare `pixi install` sets up none of them
```

### Checking an install

`pixi run -e <env> verify-env` imports the environment's scientific libraries and exits non-zero if anything
is missing. Run it for each environment (`bioio`, `omnipose`, `tracking`) after an install or an update, and
before a long unattended run. `pixi list` does not detect a broken environment: it reads the lock file. With
the one-line installer, add `--manifest-path ~/.local/share/friendchip/pixi.toml` after `pixi run`.

After a change to the `omnipose` environment, also run `pixi run -e omnipose check-masks`. It segments a few
stored frames of the demo and compares the cells with a recorded result. It uses the GPU; `--device cpu` runs
it without one.

If you train models in the webapp, run `pixi run -e omnipose check-training` too. It trains Omnipose for a few
steps on those frames and checks that the cells stay as they were.

After a change to the `tracking` environment, run `pixi run -e tracking check-tracks`, and again with
`--device cpu`. It tracks 27 stored frames of the demo and compares the links and divisions with a recorded
result. The exit codes below are the same for all three checks. For `check-tracks`, read "cells" as "links and
divisions".

| Exit code | Meaning |
|---|---|
| 0 | the cells agree with the recorded result |
| 1 | the cells differ; the message names the library versions that changed |
| 2 | the check could not run |

The result was recorded on one Linux machine with an NVIDIA GPU. An Apple M6 gave the same cells pixel for
pixel, on its GPU and on its CPU. On other hardware a small difference may come from the hardware. There, compare two environments on the same machine: run
`--record --reference my.npz` in the old one and `--reference my.npz` in the new one.

## Updating

When a newer release exists, the webapp says so at the bottom of its sidebar, above **Pipeline Status**
([[Configuration and the Webapp]], *The update notice*). `friendchip status` and `friendchip --version` say
so too. To update, run:

```bash
friendchip self-update --dry-run    # say which latest release it would move to, change nothing
friendchip self-update
```

In a clone of your own, run `pixi run -e bioio friendchip self-update`.

The command works on any git install. It checks out the latest release, runs `pixi install --locked` and
`verify-env` for each environment the checkout has, and prints the release's highlights. At or past the latest
release it says "up to date" and changes nothing.

`friendchip self-update` refuses, gives the reason and changes nothing when it finds changed files, unreleased
commits of your own or a FriendChip run still going, and when it is started inside a SLURM job
([[Command self-update]]). Running the
install command again refuses only the first two, and it does not run `verify-env`. Prefer
`friendchip self-update`.

**A shared install** is updated for everyone by the account that owns it, with the same command. From any other
account the command refuses and names the owner.

**After an update**, read the release's *Upgrading* notes in the changelog. They say which stages to run again,
if any.

**The check for a newer release** asks GitHub at most once a day per user. To turn it off, set
`FRIENDCHIP_NO_UPDATE_CHECK=1` (or `DO_NOT_TRACK=1`) in your shell ([[CLI Common Flags]], *Environment
variables*).

## The three environments (important)

FriendChip uses **three isolated Pixi environments**, and each stage must run in the right one. Select an
environment with `pixi run -e <env> …`.

| Env | Python | Stages it runs |
|---|---|---|
| `bioio` | 3.14 | every stage and command not named below: `bio2tiff`, `denoising`, `movies`, `optical_flow`, `proximity`, `data_quality` and **all the growth analyses** |
| `omnipose` | 3.11 | **`segmentation`**, `accessory_masks` |
| `tracking` | 3.14 | **`tracking`**, **`lineage`** |

A full run therefore changes environment several times. This list stops at `growth_analysis`;
`run_pipeline.sh` and [[Command reanalyse]] run the analyses that follow, in order:

```bash
pixi run -e bioio     friendchip bio2tiff       --config <exp>/friendchip_config.json
pixi run -e bioio     friendchip denoising      --config <exp>/friendchip_config.json   # optional
pixi run -e omnipose  friendchip segmentation   --config <exp>/friendchip_config.json
pixi run -e tracking  friendchip tracking       --config <exp>/friendchip_config.json
pixi run -e tracking  friendchip lineage        --config <exp>/friendchip_config.json
pixi run -e bioio     friendchip proximity      --config <exp>/friendchip_config.json
pixi run -e bioio     friendchip growth_analysis --config <exp>/friendchip_config.json
```

> With the one-line installer, type `friendchip <command>` from anywhere: it picks the environment for you.
> This wiki shows the `pixi run -e <env>` form to make clear which environment each command needs.

## The basic workflow

1. **Configure.** Open the webapp, pick your experiment directory, and set the positions, the frame range, the
   crop rectangles and the pipeline parameters. See [[Command configure]].
   ```bash
   pixi run -e bioio friendchip configure                          # pick the directory in the UI
   pixi run -e bioio friendchip configure --source-dir <exp>       # …or name it up front
   ```
   `--source-dir` creates `<exp>/friendchip_config.json`, the only place a config may be.
2. **Validate** (recommended), to find config problems before a long run. Name the stage you are about to run.
   Without `--stage`, every later stage reports that its input directory is missing.
   ```bash
   pixi run -e bioio friendchip validate --config <exp>/friendchip_config.json --stage bio2tiff
   ```
3. **Run each stage** in its environment (see the table above).
4. **Analyse.** After `lineage`, run the analyses one by one, or all at once with [[Command reanalyse]].
5. **Check that it is done**, in this order ([[Guide Is My Experiment Done]]):
   - `friendchip status` says whether every stage finished and verified its outputs;
   - the `data_quality` verdict says whether the growth tables match the segmentation;
   - the montage review says whether the segmentation matches the cells.
6. **Read the result.** Start with each strain's growth rate per level and split:
   [[Guide Read the Headline Result]]. Then see whether the levels differ, and whether replicates agree:
   [[Guide Compare Doses and Replicates]].

**To try FriendChip on the demo**, copy `examples/` outside the checkout and run on the copy, because every save
changes the config. The demo's config, `examples/friendchip_config.json`, already holds its crop and
stabilisation rectangles. Its `source_directory` is `"."`: a relative directory is relative to the config file,
and the copy works wherever you put it. See `examples/README.md`.

### The generated `run_pipeline.sh`

The webapp writes a `run_pipeline.sh` into the experiment directory the first time you set a source directory.
The script runs every stage from `segmentation` on, each in its environment. The first steps (`bio2tiff`,
the optional `denoising`, `movies`) are commented lines, to run by hand. The optical-flow stages at the end
(`accessory_masks`, `optical_flow`, `growth_of`) return at once unless you enable optical flow
([[Analysis Optical Flow]]).

The script runs [[Analysis Data Quality]] before the growth statistics that depend on it. A `REVIEW NEEDED`
verdict does not stop the script (exit 0). `data_quality` exits 1 only when it cannot run: no source directory,
tracking output or lineage table, an invalid `excluded_positions` declaration, or every job failed.

The webapp keeps a script you have not edited up to date with your FriendChip version. A script you have edited,
or one written before FriendChip recorded a digest of it, is yours and is left alone. Uncommenting a line counts
as an edit. To replace such a script with the current version, run `friendchip migrate`
([[Command validate plan verify]]) or press **Update config** in the webapp's config-health banner. Yours is kept
as `run_pipeline.sh.old`.

## Crop & stabilisation: there is no `crop` command

You draw the crop and stabilisation rectangles in the webapp's Crop/Stab tab. Every later stage reads the raw
`Tiff/` and applies them itself. No cropped image stack is written, only a small file with the computed shifts.

The optional `denoising` stage is the exception. It writes its frames to `Denoised_images/` already cropped and
stabilised. A stage told to read them (segmentation with `segmentation.use_denoised` on, or a denoised movie or
optical-flow source) uses them as stored.

**What stabilisation does.** For each position it compares the stabilisation rectangle of every Phase frame with
the same rectangle in the position's **first** Phase frame, and computes the shift (a translation only).

- The method is ECC. When ECC fails on a frame, template matching within ±50 px is used.
- With no Phase channel it uses the first channel, with a warning.
- A frame that cannot be read gets no shift. The shifts are then not saved, and the next run tries again.
- The shifts are saved in `Tiff/PosNN/meta/stabilisation_shifts.json`. They are computed again when the rectangle
  or the Phase TIFFs change.

## Test mode

Almost every command accepts `--test`. Use it to confirm a stage's settings before a long run. In most stages a
test run processes one position, the highest-numbered, and some stages also read fewer frames. The outputs go to a
`Verifications/` subdirectory, and the real outputs stay as they were.

A test run reads the full output of the stage before it. Test one stage, run it, then test the next. Each stage's
own reduction: [[CLI Common Flags]] → *What `--test` reads*.

## Where outputs go

```
my_experiment/
├── my_experiment.lif            # the raw recording (.lif or .nd2) — never modified
├── Metadata.txt                 # per-position factors; optional strains.csv beside it
├── friendchip_config.json       # the config (always here)
├── run_pipeline.sh              # generated stage commands
├── .friendchip/                 # stage reports and run state
├── Logs/                        # one log file per stage run, and per refused verify
├── Tiff/                        # bio2tiff export (crop/stab applied on the fly)
├── Denoised_images/             # denoising
├── Segmentation_masks/          # segmentation + accessory_masks
├── Segmentation_training/       # masks you corrected by hand in the webapp, and models trained on them, if any
├── Tracking/                    # tracking + lineage (+ per-position lineage/ dirs)
├── Growth_rates_analysis/       # every growth_* analysis, significance, single_cell, etc.
└── Movies/                      # movies (side tool)
```

The optional optical-flow stages add `Optical_flow_analysis/` and `Optical_flow_GR/`.

## Next steps

- Every command of a full run on one page: [[Quick Start]].
- Process your first experiment: [[Guide Process a New Experiment]].
- Draw the crop and stabilisation rectangles: [[Guide Draw Crop and Stabilisation Rectangles]].
- After a run: [[Guide Is My Experiment Done]], then [[Guide Read the Headline Result]].
- Every flag the stage commands share: [[CLI Common Flags]]; each stage: [[Pipeline Stage Commands]].
- How the growth rate is measured: [[Analysis Growth Rate Metric]].
