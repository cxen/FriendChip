#!/usr/bin/env python3
"""Watch a long-running thing and NEVER go silent.

Why this exists
---------------
Twice in one session an agent armed a background watcher to be told when a long
FriendChip run finished, and twice nothing arrived. The run ended at 23:27 and
work did not resume until a human prodded it at 07:18 — roughly eight hours of a
free box lost, with ten commits sitting unverified.

The defect is not either individual bug. It is that **a watcher's silence is
indistinguishable from its subject not having happened yet**. A mechanism whose
failure mode is *no output* cannot carry a signal whose expected value is also
*no output until later*: "still waiting", "the watcher died", "the watcher never
started" and "I was never going to be told" all look identical from outside.

So this is built so silence cannot be mistaken for patience:

* ``ARMED`` prints immediately, so "never started" is visible at once;
* ``HEARTBEAT`` prints every ``--heartbeat`` seconds, so a gap longer than that
  is *evidence* rather than ambiguity — the last line is timestamped and you can
  see how stale it is;
* exactly one terminal line prints on **every** exit path, including being
  killed (``INTERRUPTED``) and being unable to tell (``ERROR``);
* it exits non-zero when the outcome could not be determined, so a caller that
  checks the status cannot read "I don't know" as "fine";
* a probe runs beside the loop, bounded by ``--probe-timeout``, so a hung
  ``squeue`` or stat cannot freeze the heartbeat or ``--timeout``.

Three traps this encodes, each already paid for
-----------------------------------------------
1. ``VAR=1 until ...; do ...; done`` is a shell parse error — an environment
   prefix may precede only a SIMPLE command, never a compound one (``until``,
   ``while``, ``for``, ``if``); it needs ``VAR=1 bash -c 'until ...'``. The
   error is immediate and loud, and it goes to a background task's output file
   that nobody reads, so it presents as silence.
2. Grepping a UTF-8 log under the C locale silently matches nothing: in an ERE a
   ``+`` after a multi-byte character quantifies its last BYTE. Match on ASCII.
3. Filtering a log for ``Traceback`` also catches benign noise whose opening
   lines name no cause, so a real failure is indistinguishable from it
   at exactly the point an alert has to decide. Filter on lines naming a cause.

Stdlib only, and deliberately 3.7-compatible — the property that let
``allocation.py`` be probed on the cluster's ancient system python with nothing
installed.

Usage
-----
    python3 scripts/watch_run.py --pid 12345 --label segmentation
    python3 scripts/watch_run.py --slurm 1483799 --heartbeat 600
    python3 scripts/watch_run.py --match "friendchip tracking"
    python3 scripts/watch_run.py --command 'pgrep -f "[f]riendchip tracking"'

``--match`` is the form to reach for when the subject is "a process whose command
line says X". The pattern is a LITERAL substring of the full command line (no
regex: the ``+`` in a pairing like ``TA204+DgenB`` is a quantifier to ``pgrep``), and
the watcher leaves out every process that is not the subject (``watcher_family``):
itself, the shells that launched it, its own probes and any other ``watch_run.py``.
Those are the processes whose command line contains the pattern because they are
watching for it, and every one of them used to keep a ``pgrep -f`` watcher at "still
running" for as long as it lived. If nothing matches when it is armed, it
says so and exits ERROR, because a misspelt pattern is not a finished run.

``--command`` is the general form, and it is THREE-valued: exit status 0 means
*still running*, 1 means *finished* (what ``pgrep``, ``grep -q`` and ``test``
return for "no"), and anything else is ``ERROR``. A missing executable (127), a
shell syntax error (2), ``pgrep``'s own usage error (2) or a signal all used to
read as "finished" and exit 0 — a broken probe announced as a completion. Override the two sets with ``--running-codes`` / ``--done-codes``.

``--command`` gets the same protection where it can: when the probe prints
process ids (``pgrep``, ``pgrep -a``), the watcher's family is dropped from them,
and a probe whose every match is the watcher's family counts as finished. So the
unbracketed ``pgrep -f "friendchip tracking"`` now works too. It used to match
the watcher's own command line and the shell that launched the watcher, and
report "still running" for as long as the watcher lived (the bracket
trick ``[f]riendchip`` below was the documented fix, and agents kept forgetting
it).
"""


import argparse
import contextlib
import os
import re
import signal
import subprocess
import sys
import threading
import time

#: Terminal reasons, so a caller branches on the word instead of parsing prose.
DONE = "DONE"
INTERRUPTED = "INTERRUPTED"
ERROR = "ERROR"

EXIT_CODES = {DONE: 0, INTERRUPTED: 130, ERROR: 2}


#: A command line that NAMES the watcher script (``watch_run.py`` as a word, not
#: ``test_watch_run.py``): the only kind of launcher whose text can hold the
#: pattern because of the watcher rather than because it is the subject.
_NAMES_WATCHER = re.compile(r"(?:^|[\s/'\"=])watch_run\.py(?:$|[\s'\";&|)])")

#: Seconds a single probe may take before it counts as "could not ask" (ERROR).
#: Set by --probe-timeout; module-level so the probe helpers need no plumbing.
PROBE_TIMEOUT = 120.0

# Probe children still running, so an exiting watcher can kill them. Each runs in
# its OWN session, so killing its group can never reach the watched job.
_ACTIVE_PROBES = set()
_ACTIVE_LOCK = threading.Lock()


def _probe(argv, *, shell=False):
    """Run one probe command, bounded by PROBE_TIMEOUT. Returns (rc, stdout, stderr).

    A probe used to block without limit — a hung squeue or NFS stat left the
    watcher at ARMED forever, with no heartbeat and no --timeout, which is the
    silence this script exists to prevent. On timeout the probe's
    whole process group is killed and reaped, and RuntimeError is raised: "I
    could not ask" is ERROR, never a verdict.
    """
    proc = subprocess.Popen(
        argv, shell=shell, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True,
    )
    with _ACTIVE_LOCK:
        _ACTIVE_PROBES.add(proc)
    try:
        out, err = proc.communicate(timeout=PROBE_TIMEOUT)
    except subprocess.TimeoutExpired:
        _kill_probe(proc)
        raise RuntimeError(
            f"probe did not answer within {PROBE_TIMEOUT:g}s (killed): {argv!r}"
        ) from None
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_PROBES.discard(proc)
    return proc.returncode, out, err


def _kill_probe(proc):
    with contextlib.suppress(OSError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired, ValueError, OSError):
        proc.communicate(timeout=5)


def _kill_active_probes():
    with _ACTIVE_LOCK:
        probes = list(_ACTIVE_PROBES)
    for proc in probes:
        _kill_probe(proc)


def _stamp():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _say(event, message):
    """One event, one line, flushed — a watcher that buffers its heartbeat has
    reintroduced the silence it exists to prevent."""
    sys.stdout.write(f"{_stamp()} {event} {message}\n")
    sys.stdout.flush()


def elapsed(seconds):
    seconds = int(seconds)
    return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m{seconds % 60:02d}s"


def pid_alive(pid):
    """Is this process still DOING something?

    `os.kill(pid, 0)` is the obvious test and it is not enough: a process that
    has exited but whose parent has not reaped it is a ZOMBIE, and signal 0
    succeeds against a zombie because the pid still exists. A watcher built on
    that alone waits forever on a subject that finished — silence again, this
    time produced by the watcher's own probe. Caught by the watcher's test in
    the maintainers' suite, which hung on it.

    So the zombie state is read from /proc where that exists, and from
    `ps -o stat=` where it does not (macOS has no /proc: the same test then
    hung on the Mac CI runner against a child that had exited 0.3 s in). Only
    if neither can answer does the signal answer stand.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Somebody else's process: it EXISTS, which is the question asked.
        return True
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            fields = handle.read().rsplit(b")", 1)[-1].split()
        # State is the first field after the parenthesised comm.
        if fields and fields[0] == b"Z":
            return False
    except OSError:
        # No /proc (macOS), or it vanished between the two calls. Ask ps; its
        # STAT column starts with Z for a zombie on every BSD and GNU ps.
        try:
            rc, out, _ = _probe(["ps", "-o", "stat=", "-p", str(pid)])
            state = out.decode("utf-8", "replace").strip()
            if rc == 0 and state.startswith("Z"):
                return False
        except OSError:
            # No ps either: the signal check above is all there is.
            pass
    return True


def slurm_alive(job_id):
    """True while the job is in the queue.

    Raises when squeue cannot be run: "I could not ask" must never collapse into
    "it is gone", which would turn a broken probe into a completion notice.
    """
    rc, out, err = _probe(["squeue", "-h", "-j", str(job_id), "-o", "%T"])
    if rc != 0:
        raise RuntimeError(
            f"squeue failed (rc={rc}): {err.decode('utf-8', 'replace').strip()}"
        )
    return bool(out.decode("utf-8", "replace").strip())


def process_table():
    """{pid: (ppid, full command line)} for every process we can see.

    /proc where it exists; ``ps`` otherwise (macOS has no /proc). The command
    line is argv joined by spaces, which is what ``pgrep -f`` matches against.
    """
    table = {}
    if os.path.isdir("/proc/self"):
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                with open(f"/proc/{entry}/cmdline", "rb") as handle:
                    argv = handle.read().split(b"\0")
                with open(f"/proc/{entry}/stat", "rb") as handle:
                    fields = handle.read().rsplit(b")", 1)[-1].split()
            except OSError:
                continue  # it exited while we looked, or it is not ours to read
            # fields: state, ppid, ...; a zombie is not running (see pid_alive).
            if not fields or fields[0] == b"Z":
                continue
            command = b" ".join(part for part in argv if part).decode("utf-8", "replace")
            table[int(entry)] = (int(fields[1]), command)
        return table
    rc, out, err = _probe(["ps", "-axww", "-o", "pid=,ppid=,stat=,command="])
    if rc != 0:
        raise RuntimeError(f"ps failed (rc={rc}): {err.decode('utf-8', 'replace').strip()}")
    for line in out.decode("utf-8", "replace").splitlines():
        parts = line.split(None, 3)
        if len(parts) < 3 or not parts[0].isdigit() or parts[2].startswith("Z"):
            continue
        table[int(parts[0])] = (int(parts[1]), parts[3] if len(parts) > 3 else "")
    return table


def watcher_family(table, me=None):
    """The pids whose command line may hold the pattern only because they watch it.

    Every watcher (this one and any other ``watch_run.py``, since two watchers on
    one pattern otherwise keep each other alive), each watcher's ancestors (the
    shell, or ``zsh -c '... watch_run.py ...'`` wrapper, that launched it) and
    each watcher's descendants (its probes). Never a launcher's OTHER children.
    """
    me = os.getpid() if me is None else me
    children = {}
    for p, (ppid, _) in table.items():
        children.setdefault(ppid, []).append(p)

    def holds_watcher(p):
        # RUNNING the script — `python [opts] .../watch_run.py ...` or the script
        # itself — not merely naming it: a shell whose command text mentions
        # watch_run.py, or the test of it, is not a watcher.
        words = table[p][1].split()
        if words and os.path.basename(words[0]).startswith("python"):
            words = [w for w in words[1:] if not w.startswith("-")][:1]
        return bool(words) and os.path.basename(words[0]) == "watch_run.py"

    # A watcher is the innermost process running watch_run.py: the shell that
    # wraps one also names it, but its other children are not watchers.
    watchers = {me} | {
        p for p in table
        if holds_watcher(p) and not any(holds_watcher(c) for c in children.get(p, ()))
    }
    # An ancestor is family only while it NAMES the watcher (the ``sh -c '...
    # watch_run.py --match X'`` wrapper). Any other ancestor is a process that
    # happens to have started a watcher, and it may be the subject: the full
    # suite runs the watcher's own test, whose watcher subprocesses made the
    # suite's own python a "launcher" and dropped it from the match, so a
    # watcher on the suite said DONE while its last module ran.
    family = set()
    for w in watchers:
        p = table.get(w, (0, ""))[0]
        while p in table and p not in family and p > 1:
            if _NAMES_WATCHER.search(table[p][1]):
                family.add(p)  # its launchers
            p = table[p][0]
    # Descendants are walked from the watchers only, never from a launcher: a job
    # started from the same shell as its watcher is that shell's child, and it is
    # the subject.
    seen = set()
    stack = list(watchers)
    while stack:
        p = stack.pop()
        if p not in seen:
            seen.add(p)
            stack.extend(children.get(p, ()))
    return family | seen


def matching_processes(pattern, table=None):
    """{pid: command} of the processes whose command line contains ``pattern``
    literally, the watcher's family left out."""
    table = process_table() if table is None else table
    family = watcher_family(table)
    return {
        pid: cmd for pid, (_, cmd) in table.items()
        if pattern in cmd and pid not in family
    }


def _listed_pids(text):
    """The pids a probe printed, or None when its output is not a pid listing.

    ``pgrep`` prints one pid per line, ``pgrep -a``/``-l`` the pid then the
    command. Any line that does not start with a number means the output is
    something else, and it is left alone.
    """
    pids = []
    for line in text.splitlines():
        if not line.strip():
            continue
        head = line.split(None, 1)[0]
        if not head.isdigit():
            return None
        pids.append(int(head))
    return pids or None


#: ``--command`` exit statuses: 0 = still running, 1 = finished, else ERROR.
RUNNING_CODES = (0,)
DONE_CODES = (1,)


def command_alive(command, running_codes=RUNNING_CODES, done_codes=DONE_CODES):
    """True while running, False once finished; raises when the probe broke.

    Two-valued was the bug: every non-zero status meant "finished",
    so a typo'd command exited 127 and the watcher printed DONE with status 0.
    """
    rc, out, err = _probe(command, shell=True)
    text = out.decode("utf-8", "replace")
    # The probe's own output is not the watcher's to swallow.
    sys.stdout.write(text)
    sys.stderr.write(err.decode("utf-8", "replace"))
    if rc in running_codes:
        listed = _listed_pids(text)
        if listed is not None:
            # A pgrep that matched only the watcher and its launcher is a finished
            # subject, not a running one. A listed pid already gone
            # is the probe's own shell, or a subject that has just exited.
            table = process_table()
            family = watcher_family(table)
            if all(pid in family or pid not in table for pid in listed):
                _say("NOTE", "every pid the probe listed is this watcher's own "
                             f"family ({sorted(listed)}), not the subject")
                return False
        return True
    if rc in done_codes:
        return False
    raise RuntimeError(
        f"probe command exited {rc}, which is neither a running status "
        f"{sorted(running_codes)} nor a finished one {sorted(done_codes)}"
    )


def _codes(text):
    try:
        codes = tuple(int(part) for part in text.split(",") if part.strip())
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a list of integers: {text!r}") from None
    if not codes:
        raise argparse.ArgumentTypeError("at least one exit status is required")
    return codes


def build_parser():
    parser = argparse.ArgumentParser(
        description="Watch something long-running without ever going silent."
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--pid", type=int, help="local process id to watch")
    target.add_argument("--slurm", help="SLURM job id to watch (via squeue)")
    target.add_argument(
        "--match",
        help="watch every process whose command line contains this LITERAL text "
             "(the watcher's own family left out)",
    )
    target.add_argument(
        "--command",
        help="shell command; exit 0 = STILL RUNNING, 1 = finished, else ERROR",
    )
    parser.add_argument(
        "--running-codes", type=_codes, default=RUNNING_CODES,
        help="--command exit statuses meaning still running (default 0)",
    )
    parser.add_argument(
        "--done-codes", type=_codes, default=DONE_CODES,
        help="--command exit statuses meaning finished (default 1)",
    )
    parser.add_argument("--label", default="", help="name used in the log lines")
    parser.add_argument(
        "--heartbeat", type=float, default=300.0,
        help="seconds between HEARTBEAT lines (default 300)",
    )
    parser.add_argument(
        "--poll", type=float, default=15.0,
        help="seconds between checks (default 15)",
    )
    parser.add_argument(
        "--timeout", type=float, default=0.0,
        help="give up after this many seconds; 0 (default) means never",
    )
    parser.add_argument(
        "--probe-timeout", type=float, default=PROBE_TIMEOUT,
        help="a single probe that takes longer than this is an ERROR (default 120)",
    )
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if set(args.running_codes) & set(args.done_codes):
        parser.error("--running-codes and --done-codes must not overlap")

    if args.pid is not None:
        subject = f"pid {args.pid}"

        def alive():
            return pid_alive(args.pid)
    elif args.slurm is not None:
        subject = f"slurm job {args.slurm}"

        def alive():
            return slurm_alive(args.slurm)
    elif args.match is not None:
        subject = f"processes matching {args.match!r}"
        try:
            found = matching_processes(args.match)
        except (OSError, RuntimeError) as exc:
            _say(ERROR, f"{args.label or subject}: cannot list processes: {exc}")
            return EXIT_CODES[ERROR]
        if not found:
            _say(ERROR, f"{args.label or subject}: nothing matches {args.match!r} "
                        "now, so there is nothing to watch (a misspelt pattern is "
                        "not a finished run)")
            return EXIT_CODES[ERROR]
        for pid, cmd in sorted(found.items()):
            _say("MATCH", f"{pid} {cmd[:200]}")

        def alive():
            return bool(matching_processes(args.match))
    else:
        subject = f"command {args.command!r}"

        def alive():
            return command_alive(args.command, args.running_codes, args.done_codes)

    label = args.label or subject
    state = {"finished": False}

    def terminal(reason, message):
        """Exactly one terminal line, whatever the exit path."""
        if state["finished"]:
            return
        state["finished"] = True
        _say(reason, f"{label}: {message}")

    def on_signal(signum, _frame):
        _kill_active_probes()
        terminal(
            INTERRUPTED,
            f"watcher killed by signal {signum} — the subject's state is "
            "UNKNOWN, re-check it yourself",
        )
        sys.exit(EXIT_CODES[INTERRUPTED])

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    global PROBE_TIMEOUT
    PROBE_TIMEOUT = args.probe_timeout

    started = time.time()
    _say("ARMED", f"{label}: watching {subject}, heartbeat every {args.heartbeat:g}s")
    last_beat = started
    tick = min(args.poll, args.heartbeat, 1.0)
    try:
        while True:
            # The probe runs in a thread so the heartbeat and --timeout keep their
            # schedule while it is in flight: a hung probe once froze
            # both.
            # The probe itself is bounded by --probe-timeout.
            result = {}

            def ask(result=result):
                try:
                    result["alive"] = alive()
                except Exception as exc:  # noqa: BLE001 - boundary
                    result["error"] = exc

            asker = threading.Thread(target=ask, daemon=True)
            asker.start()
            asked_at = time.time()
            while True:
                asker.join(tick)
                now = time.time()
                if not asker.is_alive():
                    break
                if args.timeout and now - started >= args.timeout:
                    terminal(
                        ERROR,
                        f"the WATCHER timed out after {elapsed(now - started)} while its "
                        "probe was still running; the subject's state is UNKNOWN",
                    )
                    return EXIT_CODES[ERROR]
                if now - last_beat >= args.heartbeat:
                    last_beat = now
                    _say("HEARTBEAT", f"{label}: waiting on the probe for "
                                      f"{elapsed(now - asked_at)} ({elapsed(now - started)} in)")
            if "error" in result:
                terminal(ERROR, f"cannot determine state: {result['error']}")
                return EXIT_CODES[ERROR]
            still = result["alive"]
            now = time.time()
            if not still:
                terminal(DONE, f"finished after {elapsed(now - started)}")
                return EXIT_CODES[DONE]
            if args.timeout and now - started >= args.timeout:
                terminal(
                    ERROR,
                    f"still running after {elapsed(now - started)} — the WATCHER timed out; the subject "
                    "is NOT finished",
                )
                return EXIT_CODES[ERROR]
            if now - last_beat >= args.heartbeat:
                last_beat = now
                _say("HEARTBEAT", f"{label}: still running after {elapsed(now - started)}")
            time.sleep(args.poll)
    finally:
        _kill_active_probes()
        # A crash inside the loop must not exit quietly either.
        terminal(ERROR, "watcher stopped without reaching a verdict")


if __name__ == "__main__":
    sys.exit(main())
