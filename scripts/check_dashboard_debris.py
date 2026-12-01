#!/usr/bin/env python3
"""Measure live-dashboard debris instead of squinting at it.

Why this exists
---------------
The live dashboard was reported to leave debris on screen — a panel's
last line sharing a physical row with the next panel's first, or a frame
reprinted without the previous one being erased. Every attempt to fix it so far
has been a *hypothesis* checked by running a stage and looking, and "looking" is
not a measurement: the debris is intermittent, it depends on when a log line
lands relative to a redraw, and a clean-looking run proves nothing.

So this script does two things, both of which turn "does it still do it?" into a
number:

``--capture``
    Run a synthetic ``run_jobs_parallel`` dispatch with the dashboard on, inside
    a pty of a chosen geometry, feed the raw byte stream through a small VT
    emulator, and count debris rows. Use it to sweep geometries and job shapes.

``--replay FILE``
    Do the same to a byte stream captured from a REAL run — the case that
    matters, because as of 2026-08-26 no synthetic configuration reproduces the
    bug. Capture one from your own terminal with::

        script -q -c 'friendchip data_quality --config <cfg> --progress on' cap.raw
        python scripts/check_dashboard_debris.py --replay cap.raw --cols "$COLUMNS"

    ``script`` records exactly what the terminal received, escape codes and all,
    so the replay sees what your eyes saw.

Exit status is 1 when debris is found, 0 when the render is clean, and 2 when a
``--capture`` probe did not run to completion (the child failed, or finished
without recording every job) — a stream from a crashed probe holds no dashboard
and so no debris, and must not read as clean. So this can gate a
fix rather than accompany it.

What counts as debris
---------------------
Two shapes, both taken from the bug report rather than invented:

1. a closing box corner (``╮`` / ``╯``) with anything drawn after it on the same
   row — a frame that was not erased before the next one was drawn over it;
2. three or more box corners on one row — two panels sharing a row.

Both are properties of the FINAL emulated screen plus its scrollback, so a
transient mid-frame state is not counted: only what a person would still see.

Stdlib only, so it runs anywhere a terminal does — including a cluster login
node with no pixi (the ``--replay`` half needs nothing but the capture file).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import signal
import sys

# ---------------------------------------------------------------------------
# A minimal scrolling VT emulator
# ---------------------------------------------------------------------------

_CSI = re.compile(r"\x1b\[([0-9;?]*)([@-~])")

#: Box-drawing corners rich uses for panels. Kept as a constant because the
#: detector below is only meaningful for these exact glyphs.
_CORNERS = "╭╮╰╯"
_CLOSERS = "╮╯"
#: Anything after a closing corner that is not padding or a panel edge.
_REAL_CONTENT = re.compile(r"[^\s│┃]")


class Terminal:
    """Enough of a VT to replay rich's ``Live`` output faithfully.

    Handles printable text, CR/LF/BS/TAB, cursor moves (``A B C D G H f``) and
    the two erases ``Live`` actually emits (``J`` and ``K``). SGR and the
    private ``?25`` cursor-visibility pair are ignored, because they change no
    cell. Scrollback is KEPT: debris is text left behind above the live region,
    so a screen-only emulator would score a broken run clean.
    """

    def __init__(self, rows: int, cols: int) -> None:
        self.rows, self.cols = rows, cols
        self.scrollback: list[str] = []
        self.screen: list[str] = [""] * rows
        self.cy = 0
        self.cx = 0

    # -- writing --------------------------------------------------------

    def _put(self, ch: str) -> None:
        line = self.screen[self.cy]
        if len(line) < self.cx:
            line += " " * (self.cx - len(line))
        self.screen[self.cy] = line[: self.cx] + ch + line[self.cx + 1 :]
        self.cx += 1

    def _newline(self) -> None:
        self.cy += 1
        if self.cy >= self.rows:
            self.scrollback.append(self.screen.pop(0))
            self.screen.append("")
            self.cy = self.rows - 1

    def feed(self, data: str) -> None:
        i = 0
        while i < len(data):
            ch = data[i]
            if ch == "\x1b":
                match = _CSI.match(data, i)
                if match:
                    self._csi(match.group(1), match.group(2))
                    i = match.end()
                    continue
                if data[i : i + 2] == "\x1b]":  # OSC — runs to BEL
                    end = data.find("\x07", i)
                    i = len(data) if end < 0 else end + 1
                    continue
                i += 2 if data[i : i + 2] in ("\x1b=", "\x1b>") else 1
                continue
            if ch == "\r":
                self.cx = 0
            elif ch == "\n":
                self._newline()
            elif ch == "\b":
                self.cx = max(0, self.cx - 1)
            elif ch == "\t":
                self.cx = min(self.cols - 1, (self.cx // 8 + 1) * 8)
            elif ch >= " ":
                if self.cx >= self.cols:
                    self.cx = 0
                    self._newline()
                self._put(ch)
            i += 1

    # -- control sequences ----------------------------------------------

    def _csi(self, params: str, final: str) -> None:
        if params.startswith("?"):
            return
        nums = [int(p) if p else 0 for p in params.split(";")] if params else [0]
        n = nums[0] or 1
        if final == "A":
            self.cy = max(0, self.cy - n)
        elif final == "B":
            self.cy = min(self.rows - 1, self.cy + n)
        elif final == "C":
            self.cx = min(self.cols - 1, self.cx + n)
        elif final == "D":
            self.cx = max(0, self.cx - n)
        elif final == "G":
            self.cx = max(0, n - 1)
        elif final in "Hf":
            self.cy = max(0, min(self.rows - 1, (nums[0] or 1) - 1))
            self.cx = max(0, (nums[1] - 1) if len(nums) > 1 and nums[1] else 0)
        elif final == "K":
            self._erase_line(nums[0])
        elif final == "J":
            self._erase_display(nums[0])

    def _erase_line(self, mode: int) -> None:
        line = self.screen[self.cy]
        if mode == 0:
            self.screen[self.cy] = line[: self.cx]
        elif mode == 1:
            self.screen[self.cy] = " " * min(self.cx + 1, len(line)) + line[self.cx + 1 :]
        else:
            self.screen[self.cy] = ""

    def _erase_display(self, mode: int) -> None:
        if mode == 0:
            self.screen[self.cy] = self.screen[self.cy][: self.cx]
            for row in range(self.cy + 1, self.rows):
                self.screen[row] = ""
        elif mode == 1:
            for row in range(self.cy + 1):
                self.screen[row] = ""
        else:
            self.screen = [""] * self.rows

    # -- reading --------------------------------------------------------

    def transcript(self) -> list[str]:
        return [line.rstrip() for line in self.scrollback + self.screen]


# ---------------------------------------------------------------------------
# The detector
# ---------------------------------------------------------------------------


def find_debris(lines: list[str]) -> list[tuple[int, str, str]]:
    """Rows that show an un-erased frame. ``[(index, why, text), ...]``.

    Three shapes, all taken from the bug report and its measurement rather than
    invented:

    ``orphaned panel top``
        a row opening a panel (``╭``) with no row closing one (``╰``) below it.
        This is the metric the debris fix was measured in — 36 tops /
        18 orphaned before the fix, 2 tops / 0 orphaned after — so a
        re-measurement is comparable to that record instead of to a new number.
        It is also the only one of the three that catches the *dominant* damage:
        the stranded text is painted over by the following frame, so the
        surviving evidence is a top with nothing under it.
    ``content after a closing corner``
        a frame that was not erased before the next was drawn over it.
    ``two panels on one row``
        two frames sharing a physical row.
    """
    found: list[tuple[int, str, str]] = []
    for index, raw in enumerate(lines):
        line = raw.rstrip()
        closer = next(
            (
                m
                for m in re.finditer(f"[{_CLOSERS}]", line)
                # Spaces and a vertical edge after a corner are the LEGITIMATE
                # cases — rich pads to the pane width, and a panel drawn inside
                # another ends its row with the outer panel's own `│`. Only real
                # content after a corner is a frame that was drawn over.
                if _REAL_CONTENT.search(line[m.end():])
            ),
            None,
        )
        if closer is not None:
            found.append((index, "content after a closing corner", line))
        elif len(re.findall(f"[{_CORNERS}]", line)) > 2:
            found.append((index, "two panels on one row", line))
    return found + _orphaned_tops(lines)


def _orphaned_tops(lines: list[str]) -> list[tuple[int, str, str]]:
    """Panel tops with no bottom below them.

    A stack, not a difference of counts: `tops - bottoms` is zero whenever an
    orphan is followed by a stray bottom, which is exactly the run this is
    supposed to catch. Scanning downwards and popping on each bottom leaves the
    tops nothing ever closed.

    Only rows whose first visible glyph is a corner are considered, so a panel
    drawn INSIDE another (its corners sit mid-row, after the outer `│`) is not
    counted on either side and cannot make the tally lie.
    """
    stack: list[tuple[int, str]] = []
    for index, raw in enumerate(lines):
        line = raw.lstrip()
        if line.startswith("╭"):
            stack.append((index, raw.rstrip()))
        elif line.startswith("╰") and stack:
            stack.pop()
    return [(index, "orphaned panel top (no bottom below it)", text)
            for index, text in stack]


# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------


_WORKER_SOURCE = '''\
import os, sys, time
def _work(job):
    # Write at fd 1 and fd 2 DURING the job. This is the trigger, not decoration:
    # Omnipose/cellpose, torch and any C extension write straight at the file
    # descriptors — no logger, no lock, no idea a rich Live owns the screen — and
    # that foreign write is what shifts the screen so the next erase falls short.
    # A probe whose workers stay silent measures nothing: it would score clean
    # even with the fd sink removed.
    os.write(1, b"[fake-library] loading model for job %d\\n" % job)
    time.sleep(0.05 + (job % 7) * 0.06)
    os.write(2, b"[fake-library] job %d done\\n" % job)
    return job
if __name__ == "__main__":
    os.environ.setdefault("FRIENDCHIP_PROGRESS", "on")
    from friendchip.runners._helpers import run_jobs_parallel
    from friendchip.ui.console import make_runner_callbacks
    if os.environ.get("FC_NO_SINK"):
        # NEGATIVE CONTROL. Force the driver's `painting` test False so no
        # output_sink is handed to the workers, i.e. the debris fix is off.
        from friendchip.runners._helpers import dashboard as _dash
        from friendchip.runners._helpers import parallel as _par
        _par.terminal_overlay_active = lambda: False
        _dash.LiveDashboard.will_render = lambda self: False
    n, cap = int(os.environ["FC_N"]), int(os.environ["FC_CAP"])
    callback, progress = make_runner_callbacks("dashboard_probe")
    with progress:
        results, failures = run_jobs_parallel(
            list(range(n)), _work,
            config={"compute": {"backend": "native", "max_cpus": cap}}, cap=cap,
            on_result=lambda job, res: callback(f"Validated Pos{job:02d}/GFP"),
            progress_callback=callback,
        )
    # Written LAST, to a file rather than the terminal (the stream is what is
    # being measured): its absence means the dispatch never completed, so a
    # debris-free stream proves nothing.
    import json
    with open(os.environ["FC_DONE_PATH"], "w", encoding="utf-8") as handle:
        json.dump({"results": len(results), "failures": len(failures)}, handle)
'''


class ProbeFailed(RuntimeError):
    """The synthetic dispatch did not run to completion, so its stream cannot
    be scored: a crash before the dashboard starts draws no panel and leaves
    no debris, which would otherwise read as a clean render."""


def capture(
    rows: int,
    cols: int,
    jobs: int,
    cap: int,
    *,
    no_sink: bool = False,
    worker_source: str = _WORKER_SOURCE,
) -> bytes:
    """Run a synthetic dispatch under a pty and return the raw byte stream.

    The dispatch is wrapped in ``make_runner_callbacks``'s Progress on purpose:
    that is the CLI's shape, so the dashboard starts SECOND and has to suspend
    an outer live. Driving ``run_jobs_parallel`` bare — the obvious way to write
    this — exercises a combination no real stage runs.
    """
    import fcntl
    import pty
    import struct
    import tempfile
    import termios

    with tempfile.TemporaryDirectory() as tmp:
        script = os.path.join(tmp, "probe.py")
        done_path = os.path.join(tmp, "done.json")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(worker_source)
        pid, fd = pty.fork()
        if pid == 0:  # pragma: no cover - child never returns
            os.environ.update(
                COLUMNS=str(cols), LINES=str(rows), TERM="xterm-256color",
                FC_N=str(jobs), FC_CAP=str(cap), FC_DONE_PATH=done_path,
            )
            if no_sink:
                os.environ["FC_NO_SINK"] = "1"
            else:
                os.environ.pop("FC_NO_SINK", None)
            os.execv(sys.executable, [sys.executable, script])
        chunks: list[bytes] = []
        status: int | None = None
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            while True:
                try:
                    data = os.read(fd, 65536)
                except OSError:  # the pty closes when the child exits
                    break
                if not data:
                    break
                chunks.append(data)
            _, status = os.waitpid(pid, 0)
        finally:
            os.close(fd)
            if status is None:  # we left the loop by an exception: reap it
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
        raw = b"".join(chunks)
        tail = raw[-600:].decode("utf-8", "replace").strip()
        code = os.waitstatus_to_exitcode(status)
        if code != 0:
            raise ProbeFailed(
                f"the probe child exited {code}; its stream cannot be scored. "
                f"Last output:\n{tail}"
            )
        try:
            with open(done_path, encoding="utf-8") as handle:
                done = json.load(handle)
        except (OSError, ValueError) as exc:
            raise ProbeFailed(
                f"the probe exited 0 but never recorded completion ({exc}); "
                f"its stream cannot be scored. Last output:\n{tail}"
            ) from exc
        if done.get("results") != jobs or done.get("failures"):
            raise ProbeFailed(
                f"the probe completed {done.get('results')} of {jobs} job(s) "
                f"with {done.get('failures')} failure(s); its stream cannot be "
                "scored as a full dispatch"
            )
        return raw


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def analyse(raw: bytes, rows: int, cols: int) -> list[tuple[int, str, str]]:
    term = Terminal(rows, cols)
    term.feed(raw.decode("utf-8", "replace"))
    return find_debris(term.transcript())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--replay", metavar="FILE",
        help="analyse a byte stream captured from a real run (see the docstring)",
    )
    parser.add_argument("--rows", type=int, default=25)
    parser.add_argument("--cols", type=int, default=100)
    parser.add_argument("--jobs", type=int, default=40, help="--capture only")
    parser.add_argument("--cap", type=int, default=8, help="--capture only")
    parser.add_argument(
        "--save", metavar="FILE",
        help="write the captured raw stream here, so a failure can be re-analysed",
    )
    parser.add_argument(
        "--show", type=int, default=6, help="how many debris rows to print",
    )
    parser.add_argument(
        "--no-sink", action="store_true",
        help=(
            "NEGATIVE CONTROL (--capture only): disable the debris fix's fd sink, so "
            "workers write straight at the terminal. Expect a NON-ZERO count — a "
            "zero here means the probe is not exercising the bug and a clean "
            "ordinary run proves nothing."
        ),
    )
    args = parser.parse_args(argv)

    if args.replay:
        with open(args.replay, "rb") as handle:
            raw = handle.read()
        where = args.replay
    else:
        try:
            raw = capture(
                args.rows, args.cols, args.jobs, args.cap, no_sink=args.no_sink
            )
        except ProbeFailed as exc:
            print(f"PROBE FAILED — not a verdict on the dashboard: {exc}")
            return 2
        where = f"synthetic {args.jobs} job(s), cap {args.cap}"
        if args.no_sink:
            where += " [fd sink DISABLED — expect debris]"
        if args.save:
            with open(args.save, "wb") as handle:
                handle.write(raw)

    debris = analyse(raw, args.rows, args.cols)
    print(f"{where}: {args.rows}x{args.cols}, {len(raw)} bytes, {len(debris)} debris row(s)")
    for index, why, line in debris[: args.show]:
        print(f"  row {index}: {why}")
        print(f"    {line[:120]}")
    if len(debris) > args.show:
        print(f"  ... and {len(debris) - args.show} more")
    return 1 if debris else 0


if __name__ == "__main__":
    raise SystemExit(main())
