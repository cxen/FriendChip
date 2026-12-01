# The Claude Code plugin

FriendChip ships a [Claude Code](https://claude.com/claude-code) plugin, `friendchip`, so that
Claude can drive the CLI and read the outputs correctly **outside this repository**: in an
experiment directory, in a paper's repository, on a network share.

## Install

```
/plugin install friendchip --marketplace cxen/FriendChip
```

(Claude Code 2.1.275 or later. On an older one, `/plugin marketplace add cxen/FriendChip`, then
`/plugin install friendchip@friendchip`.)
Both fetch the plugin from GitHub, so they need access to the repository there. From a local
checkout, without installing anything:

```bash
claude --plugin-dir <checkout>/plugin
```

## What it contains

| Part | Path | Does |
|---|---|---|
| Skill | `plugin/skills/friendchip/SKILL.md` | How to run FriendChip and read its outputs: connect, ask the tool, `status` before exit codes, running stages, the output layout, where interpretation needs the user's own description of their system, the results that look fine and are not, data safety, reporting |
| References | `plugin/skills/friendchip/references/` | `outputs.md` (the files worth opening and their columns), `workflows.md` (worked recipes), `project-setup.md` (everything a new project needs, in order), `system-description.md` (writing the user's `lab-biology.md`: where, the interview, the template) |
| Hook | `plugin/hooks/session-start.sh` | At session start, if the working directory is inside an experiment, a study or a project holding a `lab-biology.md`, or directly above one or more experiments or studies, says so, names the skill, and names the system description or says there is none |
| Gate | `plugin/hooks/gate.sh` → `gate_interpretation.py` | Refuses a Read that opens, or a Bash command that names by path or file name, analysis outputs (growth tables, `Growth_rates_analysis/`, lineage tables, any `.duckdb` warehouse) until a `lab-biology.md` has been read in the session; names the nearest one, or says to write one |
| Manifests | `plugin/.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json` | The plugin and the one-plugin marketplace this repository is |

The skill is deliberately thin where the tool can speak for itself: it sends Claude to
[[Command describe]] (`describe --json`) for stages, environments, output roots, commands, flags
and config keys, and to [[Command status]] (`status --json`) for what happened in one experiment.
A list copied into the skill would go stale; those two cannot.

**It carries no biology, and helps each user write their own.** It cannot say which channel is
which strain, what a split's medium is or which way an effect should go. That lives in the user's
**system description**, a plain `lab-biology.md` in the lowest directory above every experiment it
covers. The skill reads it before any interpretation. Where there is none, it offers to write one
by interview, from the user's answers only, never from strain, medium, split or folder names.

## Setting up a project

The goal is that anyone can use FriendChip on their own project the way its author does. So the
skill walks a new user through everything a project needs, each with their own content
(`references/project-setup.md`):

| What | Where |
|---|---|
| System description | `lab-biology.md`, above the experiments |
| Sample sheet | `<experiment>/Metadata.txt` ([[Experiment Factors]]) |
| Strain table (optional) | `<experiment>/strains.csv` |
| Experiment config, with its design decisions (channel names, time segments, what is compared, excluded positions) | `<experiment>/friendchip_config.json`, via [[Command configure]] |
| Experiment record (lab-book notes, incidents, decisions) | `<experiment>/Experimental details.txt` |
| Study registries | `friendchip_study.json`, via [[Command study]] |

A plain file at a fixed name, not a Claude skill, because a file is always found, and the hook
names it.

## Why the hook

The skill's description names the files that mark an experiment, so in a session with few skills
Claude picks it on the first question. With a couple of hundred skills installed it did not,
with the description fully visible, on either model: asked "what state is this directory in?",
it read the report files by hand and missed what only `status` reports, such as the unreviewed
montage. With the hook, both models invoked the skill first and answered through `status`.

The hook only reads. It looks for an experiment config, a study registry or a `lab-biology.md`
in the working directory and its ancestors, then for experiment configs and study registries one
level down, never recursively (a session may open at the root of a slow share). It prints
nothing when nothing matches, and stays quiet anywhere inside a FriendChip checkout, so the demo
in its `examples/` is not named as an experiment.

## Why the gate

The author's own repository carries the same rule as a hook, because a sentence was not enough: an
agent holding "read the biology first" in bold skipped it, having filed its task as data
processing, and wrote a confident conclusion that was backwards. The plugin's gate is the generic
version, keyed on the user's own `lab-biology.md`:

- **What it gates:** interpretation-bearing outputs, recognised by name anywhere in a path,
  not by where they sit: a growth table (`growth_data*.csv`), the aggregate's
  `unified_growth_data.csv` and `unified_growth_time.parquet`, the lineage tables
  (`track_output_strack*`) and the `proximity_strack.csv` beside them, the data_quality
  verdict (`data_quality_verdict.json`), any file ending `.duckdb` (a warehouse takes
  whatever name `--out` gives it), `Growth_rates_analysis` and the analysis directory names
  (`time_analysis`, `radius_analysis`, `depth_analysis`, `single_cell`, `lineage_selection`, `interaction_model`,
  `significance`), so a copy elsewhere under one of those names is gated too. Other names are
  not matched: the lineage directory's HDF5 files. A Read is matched on its path, and a source
  or doc file (`.py`, `.md`, `.html`, …) is never gated, even under `Growth_rates_analysis/`. A
  Bash command is matched on its path-like words only, minus those naming a source or doc file.
  A word holding a slash is matched like a Read's path. A word without one is matched only
  against the output file names (the growth, lineage, proximity and aggregate tables, the
  verdict, a `.duckdb` file), never the directory names, because the stages carry the same
  names. A word ends at whitespace, a shell operator, a quote, a parenthesis or `=`. So
  running a stage by name (`friendchip growth_significance`, `batch` / `plan` with it, its
  `--help`) and a `grep` for an analysis name are not refused. A `cat`, `ls` or `cd` of a path
  under `Growth_rates_analysis/`, `head growth_data.csv`, a Python one-liner opening such a
  path, and a launch whose argument names an output (`growth-database --out study.duckdb`,
  `growth-model --growth-data <path>/growth_data.csv`) are.
  The working directory counts as well. A relative word that can name a file (it holds a
  slash, a file extension or a glob character, and is not an option or a URL) is also matched
  after joining it to the directory the command runs in: the session's working directory, moved
  by each `cd` or `pushd` that comes before the word in the command. So `cat anova.csv` run from
  inside an analysis directory and `cd significance && head x.csv` are refused, while
  `cat ../../friendchip_config.json` from there is not, because it leaves the directory. A `cd`
  whose target the command does not spell (`~`, a variable, `-`) counts as leaving. Nothing is
  looked up on disk. From outside an analysis directory a bare name is matched as before.
  TIFFs, masks and configs are never gated.
- **What it does not catch:** a command that never spells the path. A directory named without
  a slash and not entered (`ls Growth_rates_analysis`), a glob, shell variable or spliced quote
  that hides the name, and, from inside an analysis directory, a bare `ls`, a file name with no
  extension and a recursive read of `.` all run. The gate is a prompt to
  read the description at the point of interpretation, not a lock.
- **What clears it, once per session:** a successful Read (or a whole-file `cat`) of a
  `lab-biology.md`, or of a `lab-biology` skill's `SKILL.md`, or loading a skill named
  `lab-biology`. A search or listing that only names the file does not.
- **With no description:** the refusal says to offer writing one. A user who wants no
  interpretation help can say so in a `lab-biology.md` of their own.
- It needs `python3` on the PATH; without one it stays open rather than block every Read.

## Running the CLI from outside the checkout

Every command goes through Pixi, pointed at the checkout's manifest:

```bash
pixi run --manifest-path <checkout>/pixi.toml -e bioio friendchip status --config <exp>/friendchip_config.json
```

Each stage report records the manifest it was written from (`process.manifest`, with `pixi_env`
and `friendchip_version`), and the session-start hook names every distinct one,
newest first, saying when a path does not exist on this machine (a staged copy's reports name the
other machine's disk; it is never offered as runnable) and when it is a linked git worktree (a
likely development copy: a test run from one would otherwise send the next session there). With
more than one, or a worktree, the skill asks the user before running a processing stage. Without one, an experiment's `run_pipeline.sh` names the
manifest on its `MANIFEST=` line. Without either, the skill asks where the checkout is rather than
searching the disk. Reports from an older FriendChip version that did not record it name no manifest, and the hook says nothing.

## Keeping it current

Change the skill when a command, a status, a refusal or the output layout changes in a way
`describe --json` / `status --json` do not already carry. Check before committing:

```bash
claude plugin validate .          # the marketplace
claude plugin validate ./plugin   # the plugin
```

Related: [[Command describe]], [[Command status]], [[Command batch]].
