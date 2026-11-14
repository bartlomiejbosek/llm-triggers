#!/usr/bin/env python3
"""Attach to screen through a PTY without enabling terminal mouse reporting."""

import errno
import fcntl
import os
import pty
import re
import select
import signal
import sys
import termios
import tty


MOUSE_MODES = {9, 1000, 1001, 1002, 1003, 1005, 1006, 1015, 1016}
RESET_MOUSE = b"".join(f"\x1b[?{mode}l".encode() for mode in sorted(MOUSE_MODES))


class MouseModeFilter:
    """Remove mouse DECSET parameters, preserving other terminal output."""

    def __init__(self):
        self.pending = b""

    def feed(self, data):
        data = self.pending + data
        self.pending = b""
        # A terminal sequence can span multiple reads from the PTY.
        partial = re.search(rb"\x1b(?:\[(?:\?[0-9;]*)?)?$", data)
        if partial:
            self.pending = partial.group()
            data = data[:partial.start()]

        def replace(match):
            params = match[1].split(b";")
            kept = [p for p in params if not p or int(p) not in MOUSE_MODES]
            return b"\x1b[?" + b";".join(kept) + b"h" if kept else b""

        return re.sub(rb"\x1b\[\?([0-9;]+)h", replace, data)


def write_all(fd, data):
    while data:
        data = data[os.write(fd, data):]


def attach(session):
    if not os.isatty(0) or not os.isatty(1):
        raise RuntimeError("dołączenie do screena wymaga terminala")

    original = termios.tcgetattr(0)
    size = fcntl.ioctl(0, termios.TIOCGWINSZ, b"\0" * 8)
    pid, master = pty.fork()
    if pid == 0:
        fcntl.ioctl(0, termios.TIOCSWINSZ, size)
        os.execlp("screen", "screen", "-x", session)

    def resize(_signum, _frame):
        size = fcntl.ioctl(0, termios.TIOCGWINSZ, b"\0" * 8)
        fcntl.ioctl(master, termios.TIOCSWINSZ, size)

    def interrupted(signum, _frame):
        raise InterruptedError(signum)

    previous = {}
    output = MouseModeFilter()
    try:
        previous[signal.SIGWINCH] = signal.signal(signal.SIGWINCH, resize)
        for signum in (signal.SIGHUP, signal.SIGTERM):
            previous[signum] = signal.signal(signum, interrupted)
        tty.setraw(0)
        write_all(1, RESET_MOUSE)
        while True:
            readable, _, _ = select.select([0, master], [], [])
            if master in readable:
                try:
                    data = os.read(master, 65536)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    break
                if not data:
                    break
                write_all(1, output.feed(data))
            if 0 in readable:
                data = os.read(0, 65536)
                if not data:
                    break
                write_all(master, data)
    finally:
        # Closing only the attaching client's PTY leaves the screen server alive.
        os.close(master)
        termios.tcsetattr(0, termios.TCSADRAIN, original)
        try:
            write_all(1, output.pending + RESET_MOUSE)
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status)


if __name__ == "__main__":
    try:
        sys.exit(attach(sys.argv[1]))
    except (OSError, RuntimeError) as error:
        print(f"screen_no_mouse: {error}", file=sys.stderr)
        sys.exit(1)
