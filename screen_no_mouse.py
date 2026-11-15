#!/usr/bin/env python3
"""Attach to screen with native text selection and terminal scrollback."""

import argparse
import errno
import fcntl
import os
import pty
import re
import select
import signal
import subprocess
import sys
import termios
import time
import tty


MOUSE_MODES = {9, 1000, 1001, 1002, 1003, 1005, 1006, 1015, 1016}
ALT_SCREEN_MODES = {47, 1047, 1049}
RESET_MOUSE = b"".join(f"\x1b[?{mode}l".encode() for mode in sorted(MOUSE_MODES))
# Screen consumes the application's keyboard-mode requests. Set them on the
# outer terminal instead (xterm and Kitty respectively). VTE-based terminals
# may ignore both requests and send the same byte for Enter and Shift+Enter.
ENABLE_KEYS = b"\x1b[>4;2m\x1b[=1u"
RESET_KEYS = b"\x1b[>4;0m\x1b[=0u"
PARTIAL_CSI = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*)?$")
CSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")


class MouseModeFilter:
    """Keep mouse capture and alternate buffers off on the outer terminal.

    Applications must also use their inline renderer: filtering screen's
    display output alone cannot recover an application's virtual history.
    """

    def __init__(self, extended_keys=False):
        self.pending = b""
        self.extended_keys = extended_keys

    def feed(self, data):
        data = self.pending + data
        self.pending = b""
        # A terminal sequence can span multiple reads from the PTY.
        partial = PARTIAL_CSI.search(data)
        if partial:
            self.pending = partial.group()
            data = data[:partial.start()]

        def replace(match):
            params = match[1].split(b";")
            blocked = ALT_SCREEN_MODES | (MOUSE_MODES if match[2] == b"h" else set())
            kept = [p for p in params if not p or int(p) not in blocked]
            return b"\x1b[?" + b";".join(kept) + match[2] if kept else b""

        data = re.sub(rb"\x1b\[\?([0-9;]+)([hl])", replace, data)
        # ED(3) erases saved scrollback, unlike ED(2), which clears the view.
        data = data.replace(b"\x1b[3J", b"")
        if self.extended_keys:
            # Screen resets terminal modes on attach. Buffer switches have
            # already been removed, so the keyboard stays in the main buffer.
            data = re.sub(
                rb"\x1bc|\x1b\[!p",
                lambda match: match[0] + ENABLE_KEYS,
                data,
            )
        return data


class KeyboardFilter:
    """Translate extended keys before screen, leaving pasted text untouched."""

    def __init__(self):
        self.pending = b""
        self.pasting = False
        self.deadline = 0

    def flush(self):
        data, self.pending = self.pending, b""
        return data

    def feed(self, data):
        data = self.pending + data
        self.pending = b""
        partial = PARTIAL_CSI.search(data)
        if partial and len(partial[0]) < 64:
            self.pending = partial[0]
            self.deadline = time.monotonic() + 0.1
            data = data[:partial.start()]

        def replace(match):
            sequence = match[0]
            if sequence == b"\x1b[200~":
                self.pasting = True
            elif sequence == b"\x1b[201~":
                self.pasting = False
            elif not self.pasting:
                return self.translate(sequence)
            return sequence

        return CSI.sub(replace, data)

    @staticmethod
    def translate(sequence):
        kitty = re.fullmatch(rb"\x1b\[(\d+)(?:;(\d+)(?::([123]))?)?u", sequence)
        xterm = re.fullmatch(rb"\x1b\[27;(\d+);(\d+)~", sequence)
        if kitty:
            key = int(kitty[1])
            modifiers = int(kitty[2] or b"1") - 1
            release = kitty[3] == b"3"
        elif xterm:
            key = int(xterm[2])
            modifiers = int(xterm[1]) - 1
            release = False
        else:
            return sequence
        # Caps/Num Lock do not change the meaning of these shortcuts.
        modifiers &= ~192
        if key == 13 and modifiers == 1:
            return b"" if release else b"\n"
        # Keep screen's Ctrl+A prefix and ordinary control shortcuts working
        # even when the outer terminal encodes them using the Kitty protocol.
        if modifiers in (4, 6) and (key == 32 or 64 <= key <= 95 or 97 <= key <= 122):
            control = bytes([key & 31])
            return b"" if release else (b"\x1b" if modifiers == 6 else b"") + control
        if key in (9, 13, 27, 127) and modifiers == 0:
            return b"" if release else bytes([key])
        # Crossterm understands CSI-u more consistently than xterm's format.
        if xterm:
            return f"\x1b[{key};{modifiers + 1}u".encode()
        return sequence


def write_all(fd, data):
    while data:
        data = data[os.write(fd, data):]


def attach(session, extended_keys=False):
    if not os.isatty(0) or not os.isatty(1):
        raise RuntimeError("dołączenie do screena wymaga terminala")

    # Also enlarge the existing window's buffer on reattach. This cannot
    # restore lines already discarded by screen or never emitted by the app.
    subprocess.run(
        ["screen", "-S", session, "-p", "0", "-X", "scrollback", "50000"],
        check=True,
    )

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
    output = MouseModeFilter(extended_keys)
    keyboard = KeyboardFilter() if extended_keys else None
    try:
        previous[signal.SIGWINCH] = signal.signal(signal.SIGWINCH, resize)
        for signum in (signal.SIGHUP, signal.SIGTERM):
            previous[signum] = signal.signal(signum, interrupted)
        tty.setraw(0)
        write_all(1, RESET_MOUSE + (ENABLE_KEYS if extended_keys else b""))
        while True:
            # A standalone Escape must not wait indefinitely for a CSI suffix.
            timeout = max(0, keyboard.deadline - time.monotonic()) if keyboard and keyboard.pending else None
            readable, _, _ = select.select([0, master], [], [], timeout)
            if keyboard and keyboard.pending and 0 not in readable and time.monotonic() >= keyboard.deadline:
                write_all(master, keyboard.flush())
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
                write_all(master, keyboard.feed(data) if keyboard else data)
    finally:
        # Closing only the attaching client's PTY leaves the screen server alive.
        os.close(master)
        termios.tcsetattr(0, termios.TCSADRAIN, original)
        try:
            write_all(1, output.pending + RESET_MOUSE + (RESET_KEYS if extended_keys else b""))
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extended-keys", action="store_true")
    parser.add_argument("session")
    args = parser.parse_args()
    try:
        sys.exit(attach(args.session, args.extended_keys))
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"screen_no_mouse: {error}", file=sys.stderr)
        sys.exit(1)
