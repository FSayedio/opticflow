"""The terminal: reading single keys, and output with one redrawable last line.

Keys are read from standard input when it is a terminal, otherwise from
/dev/tty, so snapshots can arrive on a pipe. The terminal is put in cbreak mode
(keys arrive one at a time, not echoed; Ctrl-C still interrupts) and put back
on every way out.

Output is appended, never redrawn, except for one short-lived last line: the
prompt, or a status such as "waiting for the first snapshot". Before anything
else is printed that line is erased (carriage return, then ESC [ 2 K, erase
line); afterwards it is drawn again.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
import termios
import tty
from typing import TextIO

ERASE_LINE = "\r\x1b[2K"


class Keyboard:
    """Single keys from the terminal, in cbreak mode while open."""

    def __init__(self, descriptor: int, owned: bool) -> None:
        self.fd = descriptor
        self._owned = owned
        self._saved = termios.tcgetattr(descriptor)
        self._active = False

    @classmethod
    def open(cls, stdin: TextIO | None = None) -> Keyboard | None:
        """The keyboard, or None when there is no terminal to read keys from."""
        stdin = stdin if stdin is not None else sys.stdin
        try:
            if stdin is not None and stdin.isatty():
                return cls(stdin.fileno(), owned=False)
        except (OSError, ValueError):
            pass
        try:
            descriptor = os.open("/dev/tty", os.O_RDONLY | os.O_NOCTTY)
        except OSError:
            return None
        try:
            return cls(descriptor, owned=True)
        except termios.error:
            os.close(descriptor)
            return None

    def start(self) -> None:
        tty.setcbreak(self.fd, termios.TCSANOW)
        self._active = True

    def restore(self) -> None:
        if self._active:
            with contextlib.suppress(termios.error, OSError):
                termios.tcsetattr(self.fd, termios.TCSADRAIN, self._saved)
            self._active = False

    def read(self) -> bytes:
        try:
            return os.read(self.fd, 1024)
        except (BlockingIOError, InterruptedError):
            return b""

    def close(self) -> None:
        self.restore()
        if self._owned:
            with contextlib.suppress(OSError):
                os.close(self.fd)


class Screen:
    """Appends lines to the output, keeping a short-lived last line at the bottom."""

    def __init__(self, out: TextIO, interactive: bool) -> None:
        self.out = out
        self.interactive = interactive
        self._last = ""

    def width(self) -> int | None:
        if not self.interactive:
            return None
        try:
            return os.get_terminal_size(self.out.fileno()).columns
        except (OSError, ValueError):
            return 80

    def write_lines(self, lines: list[str]) -> None:
        """Print lines above the last line, then draw the last line again."""
        text = "".join(line + "\n" for line in lines)
        if self.interactive and self._last:
            text = ERASE_LINE + text + self._last
        self.out.write(text)
        self.out.flush()

    def set_last(self, text: str) -> None:
        """Show (or with "" remove) the short-lived last line."""
        if not self.interactive:
            return
        self.out.write(ERASE_LINE + text)
        self.out.flush()
        self._last = text

    def clear_last(self) -> None:
        if self._last:
            self.set_last("")


class Suspension:
    """Ctrl-Z: give the terminal back before stopping, and take it again on resume."""

    def __init__(self, keyboard: Keyboard, screen: Screen) -> None:
        self.keyboard = keyboard
        self.screen = screen
        self._previous = None

    def install(self) -> None:
        self._previous = signal.signal(signal.SIGTSTP, self._stop)

    def uninstall(self) -> None:
        if self._previous is not None:
            signal.signal(signal.SIGTSTP, self._previous)
            self._previous = None

    def _stop(self, signum: int, frame: object) -> None:
        last = self.screen._last
        self.screen.clear_last()
        self.keyboard.restore()
        signal.signal(signal.SIGTSTP, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTSTP)
        # Execution continues here after SIGCONT.
        signal.signal(signal.SIGTSTP, self._stop)
        self.keyboard.start()
        if last:
            self.screen.set_last(last)
