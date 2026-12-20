# Command: `self-update`

Moves a git checkout of FriendChip to the latest release, and updates its environments to match.

```bash
friendchip self-update --dry-run    # fetch the releases, then say what it would do
friendchip self-update              # do it
```

In a clone of your own, run it through Pixi from the checkout:
`pixi run -e bioio friendchip self-update`.

## When to use it

- The webapp's update notice, `friendchip status` or `friendchip --version` says that a newer release exists.
- FriendChip is a git checkout: the one-line installer's clone, or a clone of your own. If you installed it
  some other way, update it that way.

It moves only to a release, never to the newest commit of a branch.

## Do this

1. Let any FriendChip run from this install finish, and close its webapp.
2. Run `friendchip self-update --dry-run`. It names the release it would move to, the version you have, and
   every Pixi command it would run.
3. Run `friendchip self-update`. It first asks whether to update pixi, and uv and marimo when the installer
   installed them (*The tool questions* below). Enter means yes.
4. Read the last lines. They give the old and new versions and the release's highlights.
5. Read the release's *Upgrading* notes in `CHANGELOG.md` before you re-run anything. They say which stages to
   re-run, if any.

You can start it from any folder. On a shared install, its owner runs it ([[Getting Started]]).

## How to judge

| What it says | What it means, and what to do |
|---|---|
| `up to date (installed X, latest release Y)` | The checkout is at the latest release or past it. The checkout and its environments did not change. A tool you said yes to was still updated. |
| A tool's update failed | The FriendChip update went on. The tool's own message says why. A pixi that its own installer did not install cannot update itself: update it the way you installed it. |
| It was refused | Nothing changed. Do what the message says, then run it again (*What it refuses* below). |
| A step failed | The code is already at the new release. The message names the step and prints the commands still to run. Fix the cause, then run those commands. |
| The launcher was not rewritten | The update is installed. Run the command it names to bring `friendchip` up to date. |
| Only the lock check failed | The update is installed and verified. The release's lock file moved a package to an older version than you had, or holds a known incompatibility. Report it with what the check printed. |

## Next step

Check the install with `friendchip --version`, then carry on from [[Getting Started]]. To see whether an
experiment needs a re-run after the update, use [[Command status]].

## Reference

### What it runs

It works on the checkout that the running `friendchip` belongs to, whatever folder you are in. In order:

1. It checks out the release tag.
2. `pixi install --locked`, for every environment this checkout already has. This installs exactly what the
   release's lock file says. An environment you never installed, such as `omnipose`, is not downloaded.
3. `verify-env`, for each of those environments.
4. `check-lock`, once, in `bioio`. It reports a package that moved to an older version than you had.
5. The release's own `install.sh --launcher-only`, when the `friendchip` command belongs to this install. That
   command is `~/.local/bin/friendchip`, or the one beside the checkout on a shared install.

A checkout with no environment installed gets the new code only, and the message tells you to run
`pixi install --all`.

### The latest release

- The latest release is the highest release tag (`v` and a version) on the current branch's remote, or on
  `origin` when the branch has none. A pre-release never counts.
- When the checkout's version is the latest release or newer, it is up to date. `self-update` never moves a
  checkout back.
- After the move the checkout is a detached HEAD at the release. This is normal. The message names the
  `git switch <branch>` that returns you to development.
- For a few minutes after a new tag, `self-update` can see a release that the update notice does not show yet.

### What it refuses

Each refusal names its reason and changes nothing. `self-update` never stashes, resets or discards your work.

| Refused | What to do |
|---|---|
| The install is not a git checkout, or has no `pixi.toml`. | Update it the way you installed it. |
| The checkout has no remote to fetch from, or the remote has no release tag. | It can only update a clone of the published repository ([[Getting Started]]). |
| The checkout's installed version cannot be read, or a git command fails. | Follow the message. |
| Another FriendChip process runs from this checkout: a stage, a batch or the webapp. The message names the process and its user. | Let it finish, or close it. The check works on Linux only. On macOS, make sure yourself that none is running. |
| It runs inside a SLURM job. | Run it from a login shell. |
| Your account cannot write the install, as on a shared install. | Ask the account that the message names. |
| There is no `pixi` on the PATH. | Install pixi, or add it to the PATH. |
| A release is waiting, and a tracked file is changed or staged. | Commit, stash or discard it. An untracked file does not count, but git refuses a move that would overwrite one. |
| A release is waiting, and your branch or detached HEAD holds a commit that is in no release and on no remote branch. | Keep the commit on a branch of your own and push it, or drop it. |

### The tool questions

After every check has passed, and before anything runs, it asks:

| Question | Asked | On yes it runs |
|---|---|---|
| Update pixi? (recommended) | always | `pixi self-update` |
| Update uv? (recommended) | when the installer installed uv | `uv self update` |
| Update marimo? (recommended) | when the installer installed marimo, and it is still a uv tool | `uv tool upgrade marimo` |

- Enter, `y` or `yes` is yes. Anything else is no.
- The installer records what it installed in `installed_tools.txt`, in `$XDG_CONFIG_HOME/friendchip/` or else
  `~/.config/friendchip/`. It never asks about a uv or marimo that is not in that record.
- `uv tool upgrade` keeps the libraries that marimo was installed with.
- With no terminal to ask on, it updates no tool, and names each command for you to run.
- `--dry-run` lists the questions and asks none.

### Flags

| Flag | Effect |
|---|---|
| `--dry-run` | Fetch the release tags. Then print the tool questions, the latest release, the move and the Pixi commands. Nothing else changes. |

### Exit code

0 when updated, already up to date, or after `--dry-run`. 1 when refused, or when a step failed.
