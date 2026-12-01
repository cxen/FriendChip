# Command: `describe`

```bash
pixi run -e bioio friendchip describe --json
```

Prints what this FriendChip contains, as JSON: every stage, every command and flag, every config
key with its default, the parameter help text, and the output-layout conventions. Reads no
experiment, needs no config, and imports no analysis code, so it is cheap enough to run first.

Related: [[Command status]] says what happened in *one experiment*; `describe` says what the
*tool* can do.

## Why it exists

An agent working with FriendChip outside this repository (the Claude Code plugin skill, a script,
a later MCP server) needs to know which stages exist, which environment each runs in and which
flags a command takes. A list written into the skill goes stale the first time a stage or flag is
added. This one cannot: every section is **derived** from the registry it describes, and a test
fails if a registered stage, a default config key, a command or a help entry is missing.

## What it contains

| Section | Derived from | Per item |
|---|---|---|
| `stages` | the stage registry | `name`, `title`, `env` (pixi environment), `config_section`, `upstream_path`, `output_root` (where it writes, relative to the experiment: `PosNN` / `<Channel>` / `<scope>` / `<split>` are placeholders, `[…]` is present only on a split experiment), `reads` (the stages whose output it reads), `pipeline_position` / `reanalyse_position` (1-based; `null` when the stage is not in that sequence), `run` (the command line) |
| `commands` | the CLI's argument parser | `name`, `help`, and each argument's `flags`, `help`, `required`, `choices`, `default`, `takes_value` |
| `config_keys` | `default_config()` | `key` (dotted path), `default`, `type`, `help` (the `parameter_help` keys that explain it) |
| `parameter_help` | the webapp's parameter help | an object, not a list: `keyed_by` and `joined_by` (one sentence each: what an entry's `key` names, and how an entry is joined to its config keys) and `entries`, the list. Each entry: `key`, `icon`, `title`, `text` (markup stripped), `why` (plain text: why the setting is there; empty for an entry without one), `config_keys` (what its control writes; empty for a control that writes none) |
| `layout` | the scope / split naming constants | the analysis root, the scoped output pattern, the scope names, the scope record, and the two "never pool" rules |

The top level also carries `schema` (`friendchip.describe/1`, bumped only when a field is renamed,
removed or changes meaning) and `version`.

A `config_keys` row has an empty `help` when no webapp control writes that key. The first three
rows are of that kind and are **stamps, not settings**: `schema_version` is the config format
(a save keeps the one the file holds; `migrate` raises it), and `last_updated` and
`friendchip_version` are rewritten by every save, so their `default` is only what a save at the
moment of the `describe` call would write (the current time and the installed version). The
"written by" version that `validate` prints is therefore the FriendChip that last *saved* the
config, not the one that created it.

## Where the two joins come from

- **`output_root`** is declared on each stage's registry entry, because `describe` imports no
  runner. A test imports every runner and requires each literal segment of its root to be one of
  that module's constants; the segments a runner spells inline (`Tiff` in bio2tiff, `Tracking` in
  tracking and proximity, `lineage` in proximity) are listed in the test rather than assumed.
- **`config_keys` ↔ `help`** comes from the `data-config-key` attribute beside each
  `data-param-help` button in the webapp page, never from the Python that applies the setting.
  Every button carries one, and every key it names must exist in `default_config()`.

## Exit code

Always `0`. Without `--json` it still prints JSON: its readers are programs. Stdout holds the
JSON and nothing else; any warning goes to stderr.
