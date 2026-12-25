# Command: `describe`

Prints what this FriendChip installation can do, as JSON, for a program, a script or an agent to read.

```bash
pixi run -e bioio friendchip describe --json
```

## When to use it

- A script or an agent must know the stages, the environment of each, the flags of a command, or every config
  key with its default and help text.
- You need no experiment for it. `describe` reads no config and loads no analysis code.

[[Command status]] says what happened in *one experiment*. `describe` says what the *tool* can do.

## Do this

1. Run `friendchip describe --json` and read its standard output as JSON. Warnings go to standard error.
2. Look up what you need by section:
   - `stages`: where a stage runs and writes
   - `commands`: the flags
   - `config_keys`: the defaults
   - `parameter_help`: what a setting means
3. Check `schema` before you rely on a field. It is `friendchip.describe/1`, and changes only when a field is
   renamed, removed or changes meaning.

## Next step

To see which stages have run in one experiment, and whether they finished, use [[Command status]]. For Tab
completion of the same commands in a shell, see [[Command completion]].

## Reference

### What it contains

The top level has `schema`, `version` (of FriendChip) and five sections. Each section is read from the code it
describes, so it always matches the installed version.

| Section | Read from | What it holds |
|---|---|---|
| `stages` | the stage registry | one entry per stage (next table), in the order a run takes them |
| `commands` | the command-line parser | for each command `name` and `help`, and for each argument `flags`, `help`, `required`, `choices`, `default` and `takes_value`. `study` and `notify` also have `subcommands`, a list of the same shape |
| `config_keys` | the default config | `key` (dotted path), `default`, `type`, and `help` (the `parameter_help` keys that explain it) |
| `parameter_help` | the webapp's parameter help | `keyed_by`, `joined_by` and `entries` (below) |
| `layout` | the code's folder and scope names | the config file's name, the analysis root, the scoped output pattern, the scope names and their record, the growth table, the lineage folder, and two rules on what never to pool |

Each entry of `stages` has:

| Field | Meaning |
|---|---|
| `name`, `title` | the stage's command and its display name |
| `env` | the Pixi environment it runs in |
| `config_section` | its section of the config |
| `upstream_path` | the folder it needs from an earlier stage |
| `output_root` | where it writes, relative to the experiment. `PosNN`, `<Channel>`, `<scope>` and `<split>` are placeholders. A part in `[…]` is there only on a split experiment (for `tracking`, `lineage` and `proximity`, see below). |
| `reads` | the stages whose output it reads |
| `reads_when` | the stages it reads only under a setting, each with that setting. `segmentation` reads `denoising` only under `segmentation.use_denoised`. |
| `pipeline_position`, `reanalyse_position` | its place in each sequence, counted from 1; `null` when it is not in that sequence |
| `run` | the command line |

On `tracking`, `lineage` and `proximity` the split folder is there only on an experiment that an older version
tracked split by split. Today the whole movie is tracked once, and `growth_analysis` writes each split's tables to
`Tracking/PosNN/<Channel>/lineage/splits/<split>/`.

In `parameter_help`, `keyed_by` says what an entry's `key` names, and `joined_by` says how an entry is joined
to its config keys. Each entry has `key`, `icon`, `title`, `text`, `why` and `config_keys`:

- `text` is the help text without markup.
- `why` says why the setting exists. It is empty for an entry without a reason.
- `config_keys` lists what the webapp control writes. It is empty for a control that writes no key.

A `config_keys` row has an empty `help` when no webapp control writes that key.

### Stamps, not settings

The first three `config_keys` rows are written by FriendChip:

- `schema_version` is the config format. A save keeps the one in the file, and `migrate` raises it.
- `last_updated` and `friendchip_version` are rewritten by every save. Their `default` is the time of the
  `describe` call and the installed version.

The "written by" version that `validate` prints is therefore the FriendChip that last *saved* the config, which
may not be the one that created it.

### Exit code

Always `0`. Without `--json` it prints the same JSON.

## For maintainers

- `describe` imports no runner, so each stage declares its `output_root` in the registry. A test compares it
  with the runner's own constants.
- The link between a config key and its help comes from the `data-config-key` attribute beside each
  `data-param-help` button in the webapp page. Every button carries one.
- A test fails when a registered stage, a default config key, a command or a help entry is missing.
