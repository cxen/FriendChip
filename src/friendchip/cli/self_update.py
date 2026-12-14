"""``friendchip self-update``: move this install to its latest release.

The command the update notice names. It moves the git checkout the running
FriendChip was imported from to the **latest release**, and only to a release:
never to a branch's newest commit (user, 2026-12-01: it checks for releases, it
is not a nightly update).

- **Which checkout.** The one ``friendchip.__file__`` resolves to (the
  ``src/friendchip`` package's repository), never the working directory. It
  fetches the tags from the current branch's remote, else ``origin``.
- **The latest release** is the highest release tag (``v`` and a version, as
  :data:`RELEASE_TAG` spells it; a pre-release is never one). The update notice's
  latest release is GitHub's latest published release of the same repository,
  and each release is published from its tag, so the two name the same version
  once a release is published; between pushing a tag and publishing its release,
  this command sees it first.
- **First the tools, asked.** Once the checkout has passed every refusal, it asks
  whether to update pixi (``pixi self-update``), and uv (``uv self update``) and
  marimo (``uv tool upgrade marimo``) when the installer recorded installing them
  (:func:`friendchip.io.user_dirs.installed_tools`; never a copy the user installed
  themselves). Each is recommended: Enter means yes. All are asked before any runs;
  with no terminal none is asked and none runs. A failed tool update is a warning,
  never a failed FriendChip update (user, 2026-12-04).
- **Up to date** when the installed version (the checkout's own
  ``src/friendchip/__init__.py``) is at or past the latest release: it says
  "up to date (installed X, latest release Y)" and changes nothing in the
  checkout or its environments. A ``main`` past the last release is up to date;
  it is never moved back.
- **Otherwise it checks out the release tag**: a detached HEAD at the release is
  the installed state, and ``git switch <branch>`` returns to development.
- **What it refuses, by name, changing nothing:** a directory that is not a git
  checkout; a run inside a SLURM allocation; any other FriendChip process running
  from this checkout (Linux only), whose workers would import the new code half
  way through a run; an install this account cannot write (a shared one, which its
  owner updates); no ``pixi`` on the PATH; and, when there is a release to move
  to, a tracked file changed or staged, or a commit that is in no release and on
  no remote branch (the user's own work, which the move would leave behind). It
  never stashes, resets or discards. An untracked file does not stop it, though
  git itself refuses a move that would overwrite one.
- **Then the environments.** ``pixi install --locked -e <env>`` for each
  environment this checkout already has under ``.pixi/envs/`` (never one it lacks:
  that is a download of gigabytes nobody asked for, and never ``pixi update``,
  which re-solves and can move a pinned package), then ``pixi run -e <env>
  verify-env`` for each, and ``check-lock`` in ``bioio`` against the commit it
  moved from (did the release move any package backwards). A failed step stops the
  command, names the step and prints the ones still to run.
- **Then the launcher.** When ``~/.local/bin/friendchip`` (the command the
  installer writes) names this checkout, the release's own ``install.sh
  --launcher-only`` rewrites it, so a change to the launcher reaches an install
  the way the code does. A shared install's launcher is the one beside its checkout
  (``<dir>/bin/friendchip``), rewritten with ``--shared <dir>``. A launcher naming another install, or none, is left
  alone; a failed rewrite is a warning, the update itself having succeeded.
- **Then what changed:** the old and new versions, and the new release's
  Highlights from the checkout's own ``CHANGELOG.md``. ``--dry-run`` fetches
  (that is how it learns the latest release), says what it would ask and do, and
  changes nothing else.

It prints for a person and has no machine-readable mode.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from friendchip.io.install import (
    checkout_root,
    is_read_only,
    owner_name,
    pixi_run_argv,
    shared_prefix,
)
from friendchip.io.user_dirs import installed_tools
from friendchip.ui.console import print_error, print_info, print_success, print_warning

#: The branch a detached release checkout is told to switch back to when it was
#: not on a branch: the installer's clone has it.
DEVELOPMENT_BRANCH = "main"
#: A release tag: ``v`` and a version.
RELEASE_TAG = re.compile(r"^v\d+(?:\.\d+)*$")
#: The environment that runs ``check-lock``.
LOCK_CHECK_ENV = "bioio"
#: The name of the last step, the lock check, whose failure is the release's.
LOCK_STEP = "check the lock"

#: The command the installer writes; ``_installed_at=`` in it names its checkout.
LAUNCHER = Path("~/.local/bin/friendchip")

_VERSION_LINE = re.compile(r'(?m)^__version__\s*=\s*["\']([^"\']+)["\']')


class SelfUpdateRefused(Exception):
    """The checkout cannot be moved as it is; the message says why and what to do."""


@dataclass
class Plan:
    """What :func:`self_update` will do to one checkout."""

    root: Path
    current: str
    latest: str  # the latest release's version
    tag: str  # its tag
    back_to: str  # the branch `git switch` returns to
    old_rev: str = "HEAD"
    envs: list[str] = field(default_factory=list)
    git_move: list[str] = field(default_factory=list)

    @property
    def up_to_date(self) -> bool:
        return not self.git_move


def _pixi_exe() -> str | None:
    """The pixi that runs this install: the launching pixi's own, else the PATH's."""
    return os.environ.get("PIXI_EXE") or shutil.which("pixi")


def _run_step(cmd: list[str], root: Path) -> int:
    """Run one pixi step in ``root``, its output going to the terminal; its exit code."""
    return subprocess.run(cmd, cwd=root, check=False, stdin=subprocess.DEVNULL).returncode


@dataclass(frozen=True)
class ToolUpdate:
    """One recommended update to a tool FriendChip runs on: asked, then run."""

    name: str
    question: str
    cmd: list[str]

    @property
    def shown(self) -> str:
        """The command as a person would type it (the program by its name)."""
        return shlex.join([Path(self.cmd[0]).name, *self.cmd[1:]])


def _uv_exe() -> str | None:
    """The PATH's uv, else the one uv's own installer puts in ``~/.local/bin``."""
    found = shutil.which("uv")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "uv"
    return str(local) if local.is_file() and os.access(local, os.X_OK) else None


def _uv_has_marimo(uv: str) -> bool:
    """Whether ``uv tool list`` lists a marimo tool."""
    try:
        listed = subprocess.run([uv, "tool", "list"], capture_output=True, text=True,
                                check=False, stdin=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return any(line.startswith("marimo ") for line in listed.stdout.splitlines())


def tool_updates(pixi: str) -> list[ToolUpdate]:
    """The tool updates to offer: pixi always; uv and marimo only when the installer
    recorded installing them and they are still here.

    Args:
        pixi: The pixi executable that runs this install.
    """
    updates = [ToolUpdate("pixi", "Update pixi?", [pixi, "self-update"])]
    recorded = installed_tools()
    uv = _uv_exe() if recorded & {"uv", "marimo"} else None
    if uv and "uv" in recorded:
        updates.append(ToolUpdate("uv", "Update uv?", [uv, "self", "update"]))
    if uv and "marimo" in recorded and _uv_has_marimo(uv):
        updates.append(ToolUpdate("marimo", "Update marimo?",
                                  [uv, "tool", "upgrade", "marimo"]))
    return updates


def _terminal_answer(prompt: str) -> str | None:
    """The line typed at ``prompt``; ``None`` when there is no terminal to ask on."""
    if not sys.stdin.isatty():
        return None
    try:
        return input(prompt)
    except EOFError:
        return "n"


def choose_tool_updates(updates: list[ToolUpdate]) -> list[ToolUpdate]:
    """Ask each question, all before any runs; Enter, ``y`` or ``yes`` (any case) is
    yes. With no terminal nothing is asked and nothing is chosen.

    Args:
        updates: What :func:`tool_updates` offers.
    """
    chosen = []
    for update in updates:
        answer = _terminal_answer(f"{update.question} (recommended) [Y/n] ")
        if answer is None:
            print_info(f"No terminal to ask on: not asking \"{update.question}\" "
                       f"(run: {update.shown}).")
        elif answer.strip().lower() in ("", "y", "yes"):
            chosen.append(update)
    return chosen


def _run_tool_updates(chosen: list[ToolUpdate], root: Path) -> None:
    for update in chosen:
        print_info(f"· update {update.name}")
        if _run_step(update.cmd, root) != 0:
            print_warning(
                f"`{update.shown}` failed (what it printed says why); the FriendChip "
                "update carries on."
            )


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """One git command in ``root``, never asking for credentials."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(
        ["git", *args], cwd=root, env=env, capture_output=True, text=True,
        check=False, stdin=subprocess.DEVNULL,
    )


def _git_out(root: Path, *args: str) -> str:
    """A git command's output; a failure refuses with git's own words."""
    proc = _git(root, *args)
    if proc.returncode != 0:
        said = (proc.stderr or proc.stdout).strip().splitlines()
        raise SelfUpdateRefused(
            f"`git {' '.join(args)}` failed in {root}: {said[-1] if said else 'no message'}"
        )
    return proc.stdout.strip()


def _version_key(text: str):
    from packaging.version import InvalidVersion, Version

    try:
        return Version(text.removeprefix("v"))
    except InvalidVersion:
        return None


def latest_release(tags: Iterable[str]) -> str | None:
    """The latest release among ``tags``: the highest one :data:`RELEASE_TAG`
    spells (``v`` and a version; a pre-release never is one), by version; None
    when there is none.

    The installer, which runs before any Python environment exists, applies the
    same rule in shell (its ``latest_release_tag``), and the maintainers' test
    suite holds the two to one answer.

    Args:
        tags: Tag names, in any order.
    """
    releases = []
    for tag in tags:
        key = _version_key(tag) if RELEASE_TAG.match(tag) else None
        if key is not None and not key.is_prerelease:
            releases.append((key, tag))
    return max(releases)[1] if releases else None


def _version_in(source: str) -> str:
    match = _VERSION_LINE.search(source)
    return match.group(1) if match else "unknown"


def live_processes(root: Path) -> list[tuple[int, str]]:
    """(pid, command) of every other FriendChip process running from ``root``.

    A process counts when one of its arguments is this checkout's ``friendchip``
    command or it is a Python of this checkout's environments running ``-m
    friendchip``: their workers import from disk. This process and its ancestors
    (the ``pixi run`` that launched it) never count. Linux only; elsewhere none is
    found.

    Args:
        root: The checkout.
    """
    from friendchip.batch import _ancestor_pids

    proc = Path("/proc")
    if not proc.is_dir():
        return []
    prefix = str(root.resolve()) + os.sep
    mine = _ancestor_pids(os.getpid())
    found: list[tuple[int, str]] = []
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name) in mine:
            continue
        try:
            argv = [a for a in (entry / "cmdline").read_bytes().decode(
                "utf-8", errors="replace").split("\0") if a]
        except OSError:
            continue
        ours = any(
            os.path.basename(a) == "friendchip" and os.path.isabs(a)
            and os.path.realpath(a).startswith(prefix)
            for a in argv
        )
        if not ours and "-m" in argv and "friendchip" in argv:
            # Another account's /proc/<pid>/exe is unreadable, and realpath then
            # answers with the link itself: its argv[0] names the Python instead.
            try:
                exe = os.readlink(entry / "exe")
            except OSError:
                exe = argv[0]
            ours = os.path.isabs(exe) and os.path.realpath(exe).startswith(prefix)
        if ours:
            found.append((int(entry.name), " ".join(argv)[:160]))
    return found


def local_envs(root: Path) -> list[str]:
    """The manifest's environments this checkout has installed, in manifest order.

    Args:
        root: The checkout.
    """
    try:
        manifest = tomllib.loads((root / "pixi.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return []
    names = list(manifest.get("environments", {}))
    return [n for n in names if (root / ".pixi" / "envs" / n).is_dir()]


def plan_update(root: Path) -> Plan:
    """Check that ``root`` can be moved, fetch, and say how and to what.

    Raises :class:`SelfUpdateRefused` with the reason when it cannot. Fetching is
    the only change it makes.

    Args:
        root: The checkout.
    """
    from friendchip.runners._helpers import _under_slurm

    if _under_slurm():
        raise SelfUpdateRefused(
            "running inside a SLURM allocation: update from a login shell, outside any job"
        )
    root = root.resolve()
    if not (root / "pixi.toml").is_file():
        raise SelfUpdateRefused(f"{root} has no pixi.toml: it is not a FriendChip checkout")
    if is_read_only(root):
        raise SelfUpdateRefused(
            f"{root} is an install this account cannot change: it belongs to the account "
            f"{owner_name(root)}, which updates it for everyone who uses it"
        )
    top = _git(root, "rev-parse", "--show-toplevel")
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != root:
        raise SelfUpdateRefused(
            f"{root} is not a git checkout: update FriendChip the way it was installed"
        )
    running = live_processes(root)
    if running:
        listed = "; ".join(
            f"pid {pid} ({owner_name(Path('/proc') / str(pid))}): {cmd}"
            for pid, cmd in running
        )
        raise SelfUpdateRefused(
            f"FriendChip is running from this checkout ({listed}): its workers would "
            "import the new code mid-run. Update once it has finished"
        )
    if _pixi_exe() is None:
        raise SelfUpdateRefused("pixi is not on the PATH, and it installs the environments")
    branch = _git(root, "symbolic-ref", "-q", "--short", "HEAD").stdout.strip()
    remote = _git(root, "config", f"branch.{branch}.remote").stdout.strip() if branch else ""
    remotes = _git_out(root, "remote").split()
    remote = remote if remote in remotes else ("origin" if "origin" in remotes else "")
    if not remote:
        raise SelfUpdateRefused("the checkout has no remote to fetch the releases from")
    _git_out(root, "fetch", "--quiet", "--tags", remote)
    tag = latest_release(_git_out(root, "tag", "--list", "v*").split())
    if tag is None:
        raise SelfUpdateRefused(f"{remote} has no release tag (v<version>) to update to")
    latest_key = _version_key(tag)
    assert latest_key is not None  # latest_release returns only a readable version
    current = _version_in((root / "src" / "friendchip" / "__init__.py").read_text(
        encoding="utf-8"))
    current_key = _version_key(current)
    if current_key is None:
        raise SelfUpdateRefused(f"the installed version {current!r} cannot be read")
    plan = Plan(
        root=root, current=current, latest=str(latest_key), tag=tag,
        back_to=branch or DEVELOPMENT_BRANCH,
        old_rev=_git_out(root, "rev-parse", "HEAD"), envs=local_envs(root),
    )
    if current_key >= latest_key:
        return plan
    # Not stripped: a porcelain line's status may open with a space (" M path").
    status = _git(root, "status", "--porcelain", "--untracked-files=no")
    if status.returncode != 0:
        raise SelfUpdateRefused(f"`git status` failed in {root}: {status.stderr.strip()}")
    changed = [line for line in status.stdout.splitlines() if line.strip()]
    if changed:
        files = ", ".join(line[3:] for line in changed)
        raise SelfUpdateRefused(
            f"tracked files have changes ({files}): commit, stash or discard them "
            "yourself, then run it again. Nothing was changed"
        )
    own = int(_git_out(root, "rev-list", "--count", "HEAD", "--not", "--tags",
                       "--remotes"))
    if own:
        where = f"branch {branch!r}" if branch else "the detached HEAD"
        raise SelfUpdateRefused(
            f"{where} has {own} commit(s) in no release and on no remote branch: "
            f"checking out the latest release {tag} would leave them behind. Keep them "
            "on a branch of your own and push it, or drop them yourself, then run it "
            "again. Nothing was changed"
        )
    plan.git_move = ["-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach",
                     tag]
    return plan


def _steps(plan: Plan, pixi: str) -> list[tuple[str, list[str]]]:
    manifest = str(plan.root / "pixi.toml")
    steps = [
        (f"install {env}", [pixi, "install", "--locked", "--manifest-path", manifest,
                            "-e", env])
        for env in plan.envs
    ]
    steps += [
        (f"verify {env}", [pixi, *pixi_run_argv(plan.root / "pixi.toml", env,
                                                "verify-env")[1:]])
        for env in plan.envs
    ]
    if LOCK_CHECK_ENV in plan.envs:
        steps.append((LOCK_STEP, [pixi, *pixi_run_argv(
            plan.root / "pixi.toml", LOCK_CHECK_ENV, "check-lock", "--base",
            plan.old_rev)[1:]]))
    return steps


def launcher_for(root: Path) -> Path | None:
    """The installed ``friendchip`` launcher when it names the checkout at ``root``,
    else ``None`` (no launcher, an unreadable one, or one for another install). A
    shared install's is the one beside its checkout.

    Args:
        root: The checkout.
    """
    prefix = shared_prefix(root)
    launcher = prefix / "bin" / "friendchip" if prefix else LAUNCHER.expanduser()
    try:
        text = launcher.read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r"(?m)^_installed_at=(.+)$", text)
    if match is None:
        return None
    try:
        named = shlex.split(match.group(1))
    except ValueError:
        return None
    if len(named) != 1:
        return None
    return launcher if Path(named[0]).resolve() == root.resolve() else None


def launcher_command(root: Path) -> list[str]:
    """The command that rewrites this install's launcher with its own installer.

    Args:
        root: The checkout.
    """
    prefix = shared_prefix(root)
    shared = ["--shared", str(prefix)] if prefix else []
    return ["bash", str(root / "install.sh"), *shared, "--launcher-only"]


def release_highlights(changelog: str, version: str) -> list[str]:
    """The ``### Highlights`` bullets of ``version``'s CHANGELOG section, as text.

    Args:
        changelog: The CHANGELOG's text.
        version: The release, e.g. ``1.1.0``.
    """
    from friendchip.update_check import parse_highlights

    heading = re.search(rf"(?m)^## \[{re.escape(version)}\][^\n]*\n", changelog)
    if heading is None:
        return []
    rest = changelog[heading.end():]
    end = re.search(r"(?m)^## ", rest)
    section = rest[: end.start()] if end else rest
    if not re.search(r"(?mi)^\s*###\s+Highlights\s*$", section):
        return []
    return list(parse_highlights(section))


def self_update(root: Path, *, dry_run: bool) -> int:
    """Move the checkout at ``root`` to its latest release and rebuild its
    environments; 0 when done or already up to date, 1 when refused or a step fails.

    Args:
        root: The checkout (:func:`friendchip.io.install.checkout_root` from the CLI).
        dry_run: Fetch and say what would be done; change nothing else.
    """
    try:
        plan = plan_update(root)
    except SelfUpdateRefused as exc:
        print_error(f"self-update refused: {exc}.")
        return 1
    pixi = _pixi_exe() or "pixi"
    updates = tool_updates(pixi)
    if dry_run:
        for update in updates:
            print_info(f"Would ask \"{update.question}\" (recommended) and on yes run: "
                       f"{update.shown}")
    else:
        _run_tool_updates(choose_tool_updates(updates), plan.root)
    if plan.up_to_date:
        print_success(
            f"FriendChip is up to date (installed {plan.current}, latest release "
            f"{plan.latest})."
        )
        return 0
    steps = _steps(plan, pixi)
    if not plan.envs:
        print_warning(
            f"No environment is installed under {plan.root / '.pixi' / 'envs'}: only the "
            "code moves. Install them afterwards with `pixi install --all`."
        )
    if dry_run:
        print_info(
            f"Would update FriendChip {plan.current} -> {plan.latest} (latest release "
            f"{plan.tag}) in {plan.root}:"
        )
        print_info(f"  check out the release tag {plan.tag} (a detached HEAD at the release)")
        for name, cmd in steps:
            print_info(f"  {name}: {' '.join(cmd)}")
        launcher = launcher_for(plan.root)
        if launcher is not None:
            print_info(f"  rewrite the launcher {launcher}: "
                       f"{shlex.join(launcher_command(plan.root))}")
        print_info("Nothing was changed (--dry-run); the fetch updated the remote's refs only.")
        return 0
    print_info(
        f"Updating FriendChip {plan.current} -> {plan.latest}: checking out the latest "
        f"release {plan.tag}"
    )
    moved = _git(plan.root, *plan.git_move)
    if moved.returncode != 0:
        print_error(
            f"self-update stopped: git could not check out {plan.tag}: "
            f"{(moved.stderr or moved.stdout).strip()}. The checkout is unchanged."
        )
        return 1
    lock_failed = False
    for i, (name, cmd) in enumerate(steps):
        print_info(f"· {name}")
        if _run_step(cmd, plan.root) != 0:
            if name == LOCK_STEP:
                # The code and every environment are already at the release; what
                # the lock check found (a package older than the install had, or a
                # known incompatibility that has become real) is the release's to
                # fix, not the user's.
                lock_failed = True
                continue
            print_error(
                f"self-update stopped at '{name}': the code is at {plan.latest}, but "
                "this step failed. Fix what it printed, then run what is left:"
            )
            for _, left in steps[i:]:
                print_error(f"  {' '.join(left)}")
            return 1
    launcher = launcher_for(plan.root)
    if launcher is not None:
        print_info(f"· rewrite the launcher {launcher}")
        refresh = launcher_command(plan.root)
        if _run_step(refresh, plan.root) != 0:
            print_warning(
                f"The update is installed, but {launcher} was not rewritten: run "
                f"`{' '.join(refresh)}` to bring it up to date."
            )
    print_success(f"FriendChip {plan.current} -> {plan.latest}")
    print_info(
        f"The checkout is at the release tag {plan.tag}, a detached HEAD: that is the "
        f"installed state. `git switch {plan.back_to}` returns to development."
    )
    changelog = plan.root / "CHANGELOG.md"
    try:
        highlights = release_highlights(changelog.read_text(encoding="utf-8"), plan.latest)
    except OSError:
        highlights = []
    if highlights:
        print_info("What's new:")
        for line in highlights:
            print_info(f"  - {line}")
    print_warning(
        f"Read the release's Upgrading notes in {changelog} before re-running anything: "
        "they say which stages it asks you to re-run, if any."
    )
    if lock_failed:
        print_error(
            f"The update is installed, but the lock check failed on {plan.tag}'s lock "
            "(what it printed above says which package). That is the release's to fix: "
            "report it to the maintainers with that output."
        )
        return 1
    return 0


def self_update_command(args: argparse.Namespace) -> int:
    """``friendchip self-update [--dry-run]`` on the install this command runs from.

    Args:
        args: The parsed arguments: ``dry_run``.
    """
    return self_update(checkout_root(), dry_run=bool(args.dry_run))
