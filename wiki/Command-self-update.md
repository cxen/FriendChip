# Command: `self-update`

```bash
friendchip self-update --dry-run    # fetch the releases, then say what it would do
friendchip self-update              # do it
```

In a clone of your own, run it through Pixi from the checkout:
`pixi run -e bioio friendchip self-update`.

## When to use it

The webapp's update notice, `friendchip status` or `friendchip --version` says a newer
FriendChip release exists, and FriendChip is a git checkout: the one-line installer's clone or a
clone of your own. It moves that checkout to the latest release and brings its environments in
line with it, in one command. It only ever moves to a release, never to the newest commit of a
branch. Installed some other way, update it the way you installed it.

## Do this

1. Let any FriendChip run from this install finish, and close its webapp.
2. Run `friendchip self-update --dry-run`. It fetches the release tags and says which latest
   release it would move to, from which version, and every Pixi command it would run.
3. Run `friendchip self-update`. It first asks whether to update pixi, and uv and marimo when the
   installer installed them (see *The tool questions* below); Enter means yes. Then it checks out
   the latest release, then for each environment the
   checkout already has it runs `pixi install --locked`, then `verify-env`, then `check-lock` in
   `bioio` (did the release move any package to an older version than the one you had). When the
   installer's `friendchip` command (`~/.local/bin/friendchip`) belongs to this install, it then
   rewrites that command with the release's own `install.sh --launcher-only`. A shared install
   ([[Getting Started]]) has its command beside the checkout, and that one is rewritten.
   `friendchip self-update` runs in the install's own directory, so it can be started from any
   folder (on a shared install, by its owner). It ends with the
   old and new versions and the release's highlights.
4. Read the release's *Upgrading* notes in `CHANGELOG.md` before re-running anything: they say
   which stages the release asks you to re-run, if any.

## How to judge

- **It says "up to date (installed X, latest release Y)":** the checkout is at or past the latest
  release; the checkout and its environments were not changed (a tool you said yes to was still
  updated).
- **It says a tool's update failed:** pixi, uv or marimo is as that command left it, and the
  FriendChip update went on; what the command printed says why. A pixi installed some other way
  than pixi's own installer cannot update itself: update it the way you installed it.
- **It was refused:** the message names why, and nothing was changed. Do what it says, then run
  it again (see *What it refuses* below).
- **A step failed:** the code is already at the new release; the message names the step and
  prints the commands still to run. Fix what the failed step printed, then run those commands.
- **It says the launcher was not rewritten:** the update is installed; run the command it names
  to bring `friendchip` up to date.
- **Only the lock check failed:** the update is installed and verified, but the release's lock
  moved a package older than you had or holds a known incompatibility. That is the release's to
  fix: report it with what the check printed.

## Next step

Check the install with `friendchip --version`, then carry on from [[Getting Started]]. To see
whether an experiment needs a re-run after the update, ask [[Command status]].

## Reference

### The latest release, and how it moves

It works on the checkout the running FriendChip was imported from, never the working directory.
It fetches the tags from the current branch's remote (else `origin`), and the latest release is
the highest release tag, `v` and a version; a pre-release is never one.

- **At or past the latest release** (the version in the checkout is the latest release's or
  newer, as on a `main` with unreleased work): it says "up to date" and changes nothing in the
  checkout. It never moves a checkout back.
- **Behind it:** it checks out the release tag. The checkout is then a detached HEAD at the
  release, which is the installed state; the message names the `git switch <branch>` that returns
  to development.

The update notice reads the latest release GitHub publishes for the same repository, and every
release is published from its tag, so the two name the same version once a release is out. In
the minutes between a tag being pushed and its release being published, `self-update` sees it
first.

### What it refuses

Each refusal names its reason and changes nothing; it never stashes, resets or discards.

- a directory that is not a git checkout (installed some other way);
- another FriendChip process running from this checkout (a stage, a batch, the webapp): its
  workers would import the new code part way through a run. The message names the process and
  whose it is: on a shared install it may be another user's. It finds them on Linux only; on
  macOS, make sure none is running yourself;
- running inside a SLURM job;
- an install this account cannot write, which is what a shared install is to everyone but the
  account that owns it: the message names that account;
- no `pixi` on the PATH;
- when there is a release to move to: a tracked file changed or staged (commit, stash or
  discard it yourself; an untracked file does not stop it, though git refuses a move that would
  overwrite one);
- when there is a release to move to: a commit of your own, in no release and on no remote
  branch, on the current branch or detached HEAD. Checking out the release would leave it
  behind; keep it on a branch of your own and push it, or drop it yourself.

### The tool questions

Once the checkout has passed every refusal, it asks, all before any runs:

| Question | Asked | On yes it runs |
|---|---|---|
| Update pixi? (recommended) | always | `pixi self-update` |
| Update uv? (recommended) | when the installer installed uv | `uv self update` |
| Update marimo? (recommended) | when the installer installed marimo and it is still a uv tool | `uv tool upgrade marimo` |

Enter, `y` or `yes` is yes; anything else is no. The installer records what it installed in
`installed_tools.txt` in `$XDG_CONFIG_HOME/friendchip/` (else `~/.config/friendchip/`); a uv or
marimo you installed yourself, or one installed before the installer kept that record, is never
asked about. `uv tool upgrade` keeps the libraries marimo was installed with. With no terminal to
ask on, it asks nothing, updates no tool, and names each command to run yourself. A refused
update asks nothing; `--dry-run` lists the questions and asks none.

### What it runs

`pixi install --locked` installs exactly what the release's lock file says and never re-solves,
so it cannot move a package the release pinned; `pixi update` is never run. Only the
environments this checkout already has are installed, so a checkout without `omnipose` does not
download it. `--dry-run` fetches the release tags (that is how it learns the latest release) and
changes nothing else.

### Flags

| Flag | Effect |
|---|---|
| `--dry-run` | fetch the release tags, then print the tool questions, the latest release, the move and the Pixi commands; ask nothing and change nothing else |

### Exit code

0 when updated, already up to date, or after `--dry-run`; 1 when refused or a step failed.
