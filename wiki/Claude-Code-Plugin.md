# The Claude Code plugin

FriendChip ships a [Claude Code](https://claude.com/claude-code) plugin, `friendchip`. With it, Claude can
run the CLI and read the outputs correctly **outside this repository**: in an experiment directory, in a
paper's repository, or on a network share.

## Install

```
/plugin install friendchip --marketplace cxen/FriendChip
```

This command needs Claude Code 2.1.275 or later. On an older version, run
`/plugin marketplace add cxen/FriendChip`, then `/plugin install friendchip@friendchip`. Both fetch the
plugin from GitHub and need access to the repository there.

To use the plugin from a local checkout without installing it:

```bash
claude --plugin-dir <checkout>/plugin
```

## What it contains

| Part | Path | Does |
|---|---|---|
| Skill | `plugin/skills/friendchip/SKILL.md` | Tells Claude how to run FriendChip and read its outputs: connecting, checking `status` before exit codes, running stages, the output layout, results that look fine and are not, data safety and reporting |
| References | `plugin/skills/friendchip/references/` | `outputs.md` (the files worth opening and their columns), `workflows.md` (worked recipes), `project-setup.md` (everything a new project needs, in order), `system-description.md` (how to write your `lab-biology.md`) |
| Hook | `plugin/hooks/session-start.sh` | At the start of a session, tells Claude that the directory belongs to FriendChip (*The session-start hook*, below) |
| Gate | `plugin/hooks/gate.sh` → `gate_interpretation.py` | Refuses to open analysis outputs until Claude has read your `lab-biology.md` (*The gate*, below) |
| Manifests | `plugin/.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json` | Describe the plugin, and the marketplace this repository provides |

The skill does not copy lists that FriendChip can print. It sends Claude to [[Command describe]]
(`describe --json`) for the stages, environments, output roots, commands, flags and config keys. For what
happened in one experiment it uses [[Command status]] (`status --json`).

**The plugin holds no biology.** It cannot know which channel is which strain, what medium a split is in, or
which way an effect should go. You write that in your **system description**: a plain text file named
`lab-biology.md`, in the lowest directory above every experiment it covers. The skill reads the file before
any interpretation. If there is none, Claude offers to write one by interviewing you. It uses your answers
only, never the names of strains, media, splits or folders.

## Setting up a project

The skill walks a new user through everything a project needs, each with the user's own content
(`references/project-setup.md`):

| What | Where |
|---|---|
| System description | `lab-biology.md`, above the experiments |
| Sample sheet | `<experiment>/Metadata.txt` ([[Experiment Factors]]) |
| Strain table (optional) | `<experiment>/strains.csv` |
| Experiment config, with its design decisions (channel names, what fluorescence means, time segments, what is compared, excluded positions) | `<experiment>/friendchip_config.json`, via [[Command configure]] |
| Experiment record (lab-book notes, incidents, decisions) | `<experiment>/Experimental details.txt` |
| Study registries | `friendchip_study.json`, via [[Command study]] |

## The session-start hook

In a session with many skills installed, Claude may not choose the FriendChip skill by itself. The hook
names the skill at the start of the session. It also names your system description, or says there is none.

- **Where it looks:** for an experiment config, a study registry or a `lab-biology.md` in the working
  directory and every directory above it. Then for experiment configs and study registries one level down.
  It never searches deeper.
- **When it is silent:** when nothing matches, and anywhere inside a FriendChip checkout.

The hook only reads.

## The gate

What the numbers mean depends on your experimental system. The gate makes Claude read your
`lab-biology.md` before it opens a result.

**What is refused.** Any file or directory with one of these names in its path, wherever it sits:

| Kind | Names |
|---|---|
| Growth tables | `growth_data*.csv`, `unified_growth_data.csv`, `unified_growth_time.parquet` |
| Lineage tables | `track_output_strack*`, `proximity_strack.csv` |
| The data-quality verdict | `data_quality_verdict.json` |
| Databases | any file ending `.duckdb` |
| Analysis directories | `Growth_rates_analysis`, `time_analysis`, `radius_analysis`, `depth_analysis`, `single_cell`, `lineage_selection`, `interaction_model`, `significance` |

TIFFs, masks, configs and the lineage directory's HDF5 files have none of these names. Source and
documentation files are not refused either (`.py`, `.md`, `.html`, …), even under `Growth_rates_analysis/`.

**Reading a file** is judged by its path. **A Bash command** is judged by the words in it that look like
paths:

- A word with a slash is matched like a file's path. A word without one is matched against the file names
  only, because the stages share the directories' names.
- A relative path is also joined to the directory the command runs in, after any `cd` or `pushd` before it.
  A `cd` whose target is not written out (`~`, a variable, `-`) counts as leaving the directory.

| Refused | Not refused |
|---|---|
| `cat`, `ls` or `cd` of a path under `Growth_rates_analysis/` | running a stage by name (`friendchip growth_significance`), also with `batch`, `plan` or `--help` |
| `head growth_data.csv` | a `grep` for an analysis name |
| `growth-database --out study.duckdb` | `cat ../../friendchip_config.json` from inside an analysis directory |
| `growth-model --growth-data <path>/growth_data.csv`, or a Python one-liner that opens such a path | |
| `cat anova.csv` from inside an analysis directory, or `cd significance && head x.csv` | |

**What opens the gate, once per session:** reading the whole of a `lab-biology.md`, reading a `lab-biology`
skill's `SKILL.md`, or loading a skill named `lab-biology`. A search or a listing that only names the file
does not open it. When there is no `lab-biology.md`, the refusal tells Claude to offer to write one with
you. If you want no help with interpretation, say so in a `lab-biology.md` of your own.

**What the gate does not catch:** a command that never writes the path out. Examples are
`ls Growth_rates_analysis` (no slash), or a glob, a variable or a split quote that hides the name. From
inside an analysis directory, a bare `ls`, a file name with no extension and a recursive read of `.` also
run. The gate is a reminder, not a lock.

The gate needs `python3` on the PATH. Without it, nothing is refused.

## Running the CLI from outside the checkout

Every command goes through Pixi, pointed at the checkout's manifest:

```bash
pixi run --manifest-path <checkout>/pixi.toml -e bioio friendchip status --config <exp>/friendchip_config.json
```

On a shared install that your account cannot write, `pixi run` fails. Use the install's own `friendchip`
command instead, which picks the environment itself:

```bash
<dir>/bin/friendchip status --config <exp>/friendchip_config.json
```

Claude finds the manifest in this order:

1. **The stage reports.** Each report records the manifest it was written from (`process.manifest`, with
   `pixi_env` and `friendchip_version`). The session-start hook names every distinct one, newest first. It
   says when a path does not exist on this machine, and when it is a linked git worktree (probably a
   development copy). For a shared install that you cannot write, it gives the command to use there.
2. **`run_pipeline.sh`**, on its `MANIFEST=` line.
3. **You.** Claude asks where the checkout is and does not search the disk.

When the reports name more than one checkout, or a worktree, Claude asks you before it runs a processing
stage. Reports from an older FriendChip version name no manifest.

## Keeping it current

Change the skill when a command, a status, a refusal or the output layout changes in a way that
`describe --json` and `status --json` do not already show. Check before committing:

```bash
claude plugin validate .          # the marketplace
claude plugin validate ./plugin   # the plugin
```

Related: [[Command describe]], [[Command status]], [[Command batch]].
