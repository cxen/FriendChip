# Getting Started

> First experiment? [[Guide Process a New Experiment]] takes it from the raw file to growth rates,
> step by step.

## What FriendChip does

FriendChip turns raw microscope timelapses of cells growing in microfluidic chips into quantified
biology. The full pipeline is:

```
export TIFFs → crop/stabilise → denoise → segment cells → track → build lineages → compute growth & run analyses
```

Each experiment is **self-contained**: its config, stage reports, run state, and all outputs live
under the experiment's own source directory. FriendChip never writes into the code repository.

## Install

### Requirements

- **Platforms:** Linux (x86-64) and macOS on Apple silicon. The environments are solved for those
  two only, so Windows and Intel Macs are not supported.
- **GPU (optional):** segmentation and tracking use an NVIDIA GPU through CUDA when one is present
  (Linux only; an NVIDIA driver of 525 or newer) and fall back to the CPU when there is none.
- **Disk:** about 30 GB for the three environments, nearly all of it CUDA, PyTorch and the
  scientific Python libraries. Several accounts on one machine can share one install: see
  *One install for every account on a machine* below.
- `git` and `curl` must be on your PATH.

### Recommended — one-line installer

```bash
curl -fsSL https://raw.githubusercontent.com/cxen/FriendChip/main/install.sh | bash
```

Installs Pixi (if absent), clones the repo to `~/.local/share/friendchip` and checks out its
latest release (the highest `v<version>` tag, a pre-release never; a detached HEAD, as
`friendchip self-update` leaves it), resolves all three environments, and writes a `friendchip`
command to `~/.local/bin`. If that directory is not on your PATH, it appends an `export PATH=…`
line to `~/.zshrc` (zsh) or `~/.bashrc` (any other shell); open a new terminal or `source` that
file afterwards. Before the repository has any release it says so and installs the newest `main`
instead; run it again once a release is out.

- **Updating:** run `friendchip self-update` for the latest release (see *Updating* below).
  Re-running the same command moves the existing clone the same way: to the latest release when
  it is behind one, and nothing when it is at or past it; then it re-resolves the environments.
  When Pixi is already installed it asks whether to update Pixi too, and uv and marimo when it
  installed them itself (each recommended: Enter means yes; with no terminal to ask on it asks
  nothing and updates none of them).
- **Another location:** set `FRIENDCHIP_INSTALL_DIR=<dir>` for the installer
  (`curl … | FRIENDCHIP_INSTALL_DIR=<dir> bash`); the `friendchip` command remembers it.
- **Start it from a folder you can enter.** Started from one your account cannot enter (another
  user's home, say), `friendchip` stops and names that folder, since a command may name files
  relative to it; `cd` somewhere your own and run it again. `friendchip self-update` runs from
  any folder.
- **Notebooks:** marimo is not installed by default. Add `--with-notebooks`
  (`curl … | bash -s -- --with-notebooks`, or `FRIENDCHIP_WITH_NOTEBOOKS=1`) and the installer
  also sets up uv and marimo as a global tool, and remembers that it did, so a later run and
  `friendchip self-update` offer to update them. If you already keep your own uv or marimo, the
  installer leaves it alone and never offers to update it. See [[Command explore]].
  Without the flag, on a terminal, when it finds no marimo (on the PATH or as a uv tool) it asks
  whether to install it, `[y/N]`: Enter means no. With no terminal it says nothing.
  A marimo the installer installed is checked against what the notebooks import, from uv's
  record of the tool (`uv-receipt.toml`): when something is missing, `--with-notebooks` adds it
  and keeps every package the tool already has; without the flag it prints the one
  `uv tool install` command that does so and changes nothing. With the flag, a marimo of your own
  gets that command printed too, and nothing is installed over it.
  When that record holds something a plain `uv tool install` would drop (a package from git
  or a folder, constraints or settings), it names what is missing and that file, and installs
  nothing.

### One install for every account on a machine

On a shared workstation, install FriendChip once and let every account run it. Each user types
`friendchip`, everyone runs the same version, and the disk holds one copy.

1. Choose a directory on a disk with room for it, such as `/opt/friendchip`, and an account to own
   it. Only that account can change or update the install. The install cannot be moved afterwards:
   its path is written into the environments.
2. As that account, download the installer and run it with `--shared`:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/cxen/FriendChip/main/install.sh | bash -s -- --shared /opt/friendchip
   ```

3. As root, once, put it on every account's PATH:

   ```bash
   ln -s /opt/friendchip/bin/friendchip /usr/local/bin/friendchip
   ```

4. From another account, check it: `friendchip --version`.

The directory holds everything the install needs: the checkout (`app/`), its own Pixi (`bin/`) and
the package cache (`cache/`). Every account can read the checkout and the Pixi, so nobody else
needs Pixi or a clone. The package cache is the owning account's alone: only `friendchip
self-update`, which that account runs, uses it.
Experiments, notification settings, the models Omnipose downloads and marimo stay each user's own;
`--with-notebooks` is refused with `--shared`, so a user who wants notebooks installs marimo
themselves.

- An account with an earlier install of its own keeps running that one while
  `~/.local/bin/friendchip` is there. To switch, remove that file and the old install's directory
  (`~/.local/share/friendchip` unless it was installed elsewhere).
- Start `friendchip` from a folder your account can enter. Started from one it cannot (another
  user's home, say), it stops and names that folder, since a command may name files relative to
  it; `cd` somewhere your own and run it again. `friendchip self-update` runs from any folder.
- Use the `friendchip` command, not `pixi run`: a plain `pixi run` on an install you cannot write
  fails. `friendchip batch` and the `run_pipeline.sh` FriendChip writes already allow for it.
  Scripts from `friendchip generate-slurm` do not: on a cluster, give them an install you own.

### For development — manual Pixi setup

```bash
curl -fsSL https://pixi.sh/install.sh | bash      # or: brew install pixi
git clone https://github.com/cxen/FriendChip
cd FriendChip
pixi install --all      # all three environments; a bare `pixi install` sets up none of them
```

### Checking an install

`pixi run -e <env> verify-env` imports each environment's scientific stack and exits non-zero if
anything is missing; `pixi list` cannot tell you that, since it reports the lock file rather than
opening the packages. Run it once per environment (`bioio`, `omnipose`, `tracking`) after an install
or update, and before a long unattended run. With the one-line installer, add
`--manifest-path ~/.local/share/friendchip/pixi.toml` after `pixi run`.

## Updating

When a newer release exists, the webapp says so at the bottom of its sidebar, above **Pipeline
Status**: the new version beside yours, a short *What's new*, and links to the full changelog and
to this section ([[Configuration and the Webapp]], *The update notice*). `friendchip status` and
`friendchip --version` say so too. To update, run

```bash
friendchip self-update --dry-run    # say which latest release it would move to, change nothing
friendchip self-update
```

(`pixi run -e bioio friendchip self-update` in a clone of your own). It works on any git install,
the one-line installer's clone included: it checks out the latest release (a release tag, never
the newest commit of a branch), runs `pixi install --locked` and `verify-env` for each environment
the checkout has, and prints the release's highlights. At or past the latest release it says "up
to date" and changes nothing. It refuses, saying why and changing nothing, changed files,
unreleased commits of your own, a FriendChip run still going, or a SLURM job
([[Command self-update]]). Re-running the install command moves the clone to the latest release
by the same rule and refuses the same changed files and unreleased commits, but it does not look
for a running FriendChip or a SLURM job, and it does not run `verify-env`: `friendchip
self-update` is the one to use.

A shared install is updated by the account that owns it, for everyone: `friendchip self-update`
as that account, from any folder. From any other account it refuses and names the owner.

Read the release's *Upgrading* notes in the changelog before re-running anything: they say which
stages a new release asks you to re-run, if any.

The check asks GitHub at most once a day per user and never holds anything up; set
`FRIENDCHIP_NO_UPDATE_CHECK=1` (or `DO_NOT_TRACK=1`) in your shell to turn it off
([[CLI Common Flags]], *Environment variables*).

## The three environments (important)

FriendChip uses **three isolated Pixi environments**. Each stage must run in the right one — never
cross-pollinate them. You select an environment with `pixi run -e <env> …`.

| Env | Python | Stages it runs |
|---|---|---|
| `bioio` | 3.14 | bio2tiff · denoising · movies · optical_flow · proximity · **all `growth_*` analyses** · single_cell · interaction_model · lineage_selection · data_quality · aggregate · model · significance |
| `omnipose` | 3.11 | **segmentation** · accessory_masks |
| `tracking` | 3.14 | **tracking** · **lineage** |

So a full run alternates environments. Abridged (the `bioio` analyses after `growth_analysis`
are left out; `run_pipeline.sh` and [[Command reanalyse]] run them all, in order):

```bash
pixi run -e bioio     friendchip bio2tiff       --config <exp>/friendchip_config.json
pixi run -e bioio     friendchip denoising      --config <exp>/friendchip_config.json
pixi run -e omnipose  friendchip segmentation   --config <exp>/friendchip_config.json
pixi run -e tracking  friendchip tracking       --config <exp>/friendchip_config.json
pixi run -e tracking  friendchip lineage        --config <exp>/friendchip_config.json
pixi run -e bioio     friendchip proximity      --config <exp>/friendchip_config.json
pixi run -e bioio     friendchip growth_analysis --config <exp>/friendchip_config.json
```

> If you used the one-line installer, `friendchip` is on your PATH and the environment is selected
> for you per command. The `pixi run -e <env>` form is the explicit developer form and is what the
> rest of this wiki shows, so it is unambiguous which environment each command needs.

## The basic workflow

1. **Configure** — open the webapp, pick your experiment directory, set positions/frame range, crop
   rectangles, and pipeline parameters. See [[Command configure]].
   ```bash
   pixi run -e bioio friendchip configure                          # pick the directory in the UI
   pixi run -e bioio friendchip configure --source-dir <exp>       # …or name it up front
   ```
   `--source-dir` is what creates `<exp>/friendchip_config.json` — the only location a config may
   ever live ([INV-02]) — so it is also the answer to "where do I get a config to point `--config`
   at?". The one committed config is the demo's (`examples/friendchip_config.json`, complete with
   its crop and stabilisation rectangles): its `source_directory` is `"."`, and a relative
   `source_directory` names a directory relative to the config file itself, so it works in any
   clone, and in a copy: run the demo on a copy outside the checkout, since every save stamps
   the config. See `examples/README.md`.
2. **Validate** (optional but recommended) — catch config problems before a long run. On a new
   experiment, check the stage you are about to run: without `--stage`, every later stage reports
   its input directory missing until the stages before it have run.
   ```bash
   pixi run -e bioio friendchip validate --config <exp>/friendchip_config.json --stage bio2tiff
   ```
3. **Run each stage** in its environment (see the table above).
4. **Analyse** — once `lineage` is done, run the downstream analyses individually, or all at once
   with [[Command reanalyse]].
5. **Check it is done** — `friendchip status` says whether every stage finished and verified its
   outputs, `data_quality`'s verdict whether the growth tables match the segmentation, and the
   montage review whether the segmentation matches the cells. All three, in that order:
   [[Guide Is My Experiment Done]].
6. **Read the result** — the headline figure is each strain's growth rate per level and split:
   [[Guide Read the Headline Result]]; then whether the levels differ, and across replicates:
   [[Guide Compare Doses and Replicates]].

A `run_pipeline.sh` script is generated in the experiment directory the first time you set a source
directory in the webapp, with the config path filled in. It runs every stage from `segmentation` on,
each in its environment; the first steps (`bio2tiff`, `denoising`, `movies`) are commented lines,
to run by hand. It ends with the optical-flow stages (`accessory_masks`, `optical_flow`,
`growth_of`), which return at once unless you enable optical flow in the config
([[Analysis Optical Flow]]).
[[Analysis Data Quality]] runs after `lineage`, `proximity` and `growth_analysis`, so every
pipeline run produces a `data_quality_verdict.json` before the growth statistics that depend on it. A `REVIEW NEEDED`
verdict is reported, never fatal (exit 0), so a verdict cannot block the rest of the run under
`set -e`. It still exits 1 when it cannot run: no source directory, tracking output or lineage
table, an invalid `excluded_positions` declaration, or every job failed.

A script FriendChip wrote and you have not edited refreshes itself whenever the webapp opens the
experiment, so a stage added in a newer FriendChip reaches it on its own. A script you have edited,
or one written before FriendChip recorded a digest of it, is yours and is left alone: `friendchip
migrate` (see [[Command validate plan verify]]) or the **Update config** button in the webapp's
config-health banner replaces it with the current version and keeps yours as `run_pipeline.sh.old`.
Editing the script by hand, even to uncomment a line, makes it yours, so it stops refreshing itself.

## Crop & stabilisation — there is no `crop` command

Cropping and ECC stabilisation are **applied on the fly** from the config (the rectangles you draw
in the webapp). They are *not* a separate CLI stage and do not write intermediate image stacks —
only a tiny sidecar JSON of the computed shifts. So you configure crop/stab in the webapp's
Crop/Stab tab; every downstream stage reads the raw `Tiff/` and applies the transform itself.
The one exception is the optional `denoising` stage: it writes its frames to `Denoised_images/`
already cropped and stabilised, so a stage told to read them (segmentation with
`segmentation.use_denoised` on, a denoised movie or optical-flow source) uses them as stored.

**What stabilisation does.** For each position it registers the stabilisation rectangle of every
Phase frame against the same rectangle in the position's **first** Phase frame (with no Phase
channel, the first channel, with a warning). The shift is a translation only, found by ECC; when
ECC fails on a frame, template matching within ±50 px takes over. A frame that cannot be read gets
no shift. The shifts are cached in `Tiff/PosNN/meta/stabilisation_shifts.json` with the rectangle,
the frame numbers and a fingerprint of the Phase TIFFs, and recomputed when the rectangle or the
Phase TIFFs change. A run in which a frame could not be read does not write the cache, so the next
run tries again.

## Test mode

Almost every command accepts `--test`: it processes one position in most stages, the
highest-numbered (and in some stages a reduced frame range; each stage's own reduction is in the
page linked below), of the real tree and writes outputs to a `Verifications/` subdirectory without
touching the real output tree. Use it to confirm a stage's settings before committing hours of
compute. A test previews one stage on the full output of the stage before it, so test and run one
stage at a time. See [[CLI Common Flags]] → *What `--test` reads*.

## Where outputs go

```
my_experiment/
├── my_experiment.lif            # original input — never modified
├── Metadata.txt                 # per-position factors; optional strains.csv beside it
├── friendchip_config.json       # the config (always here)
├── run_pipeline.sh              # generated stage commands
├── .friendchip/                 # stage reports and run state
├── Logs/                        # one log file per stage run, and per refused verify
├── Tiff/                        # bio2tiff export (crop/stab applied on the fly)
├── Denoised_images/             # denoising
├── Segmentation_masks/          # segmentation + accessory_masks
├── Tracking/                    # tracking + lineage (+ per-position lineage/ dirs)
├── Growth_rates_analysis/       # every growth_* analysis, significance, single_cell, etc.
└── Movies/                      # movies (side tool)
```

The optional optical-flow stages add `Optical_flow_analysis/` and `Optical_flow_GR/`; both are
disabled by default.

## Next steps

- Every command of a full run on one page: [[Quick Start]].
- Process your first experiment: [[Guide Process a New Experiment]].
- Draw the crop and stabilisation rectangles: [[Guide Draw Crop and Stabilisation Rectangles]].
- After a run: [[Guide Is My Experiment Done]], then [[Guide Read the Headline Result]].
- Every flag the stage commands share: [[CLI Common Flags]]; each stage: [[Pipeline Stage Commands]].
- How the growth rate is measured: [[Analysis Growth Rate Metric]].
