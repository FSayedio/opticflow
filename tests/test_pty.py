"""The real program in a pseudo-terminal, driven with keys.

Snapshots arrive on a pipe (standard input), as with `flowspool watch |
opticflow -i ADDRESS -`, so keys must come from the terminal itself. On macOS
this also checks that waiting on /dev/tty works (only select() accepts it).
"""

import contextlib
import fcntl
import os
import select
import struct
import sys
import termios
import time

import pytest
from conftest import DATA, ROOT, local_interface, process_alive

pty = pytest.importorskip("pty")

LINES = (DATA / "snapshots.jsonl").read_text().splitlines()


class Terminal:
    """opticflow running in a pseudo-terminal, 150 columns wide."""

    def __init__(self, args, cwd=None, interface=None):
        read_end, self.feed = os.pipe()
        environment = dict(
            os.environ,
            PYTHONPATH=str(ROOT / "src"),
            TZ="UTC",
            TERM="xterm",
            NO_COLOR="1",
        )
        self.interface = interface
        self.pid, self.fd = pty.fork()
        if self.pid == 0:  # the child: stdin is the pipe, the pty is its terminal
            os.dup2(read_end, 0)
            fcntl.ioctl(1, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 150, 0, 0))
            if cwd:
                os.chdir(cwd)
            os.execvpe(sys.executable, [sys.executable, "-m", "opticflow", *args], environment)
        os.close(read_end)
        self.seen = ""
        self.cursor = 0

    def send_snapshot(self, index):
        text = LINES[index]
        if self.interface:
            text = text.replace('"interface":"lo"', f'"interface":"{self.interface}"')
        os.write(self.feed, text.encode() + b"\n")

    def type(self, keys):
        os.write(self.fd, keys.encode())

    def _read(self, timeout):
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if not ready:
            return True
        try:
            chunk = os.read(self.fd, 65536)
        except OSError:
            return False
        if not chunk:
            return False
        self.seen += chunk.decode("utf-8", "replace")
        return True

    def expect(self, wanted, timeout=10.0):
        """Read until ``wanted`` appears after the last match, then until output is quiet.

        Returns the text from the last match up to now, so a whole table printed
        with its header is included.
        """
        start = self.cursor
        deadline = time.monotonic() + timeout
        while wanted not in self.seen[start:]:
            left = deadline - time.monotonic()
            if left <= 0 or not self._read(min(left, 0.2)):
                break
        if wanted not in self.seen[start:]:
            pytest.fail(f"did not see {wanted!r}; got:\n{self.seen[start:]}")
        quiet_until = time.monotonic() + 0.3
        while time.monotonic() < quiet_until:
            before = len(self.seen)
            if not self._read(0.1):
                break
            if len(self.seen) != before:
                quiet_until = time.monotonic() + 0.3
        self.cursor = self.seen.index(wanted, start) + len(wanted)
        return self.seen[start:]

    def wait(self, timeout=10.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            finished, status = os.waitpid(self.pid, os.WNOHANG)
            if finished:
                return os.waitstatus_to_exitcode(status)
            with contextlib.suppress(OSError):
                ready, _, _ = select.select([self.fd], [], [], 0.1)
                if ready:
                    self.seen += os.read(self.fd, 65536).decode("utf-8", "replace")
        pytest.fail("the program did not exit")

    def close(self):
        with contextlib.suppress(ProcessLookupError):
            os.kill(self.pid, 9)
        with contextlib.suppress(ChildProcessError):
            os.waitpid(self.pid, 0)
        for descriptor in (self.fd, self.feed):
            with contextlib.suppress(OSError):
                os.close(descriptor)


def table_after(text, marker):
    """The table that starts at the header line containing ``marker``."""
    start = text.rfind("╭─", 0, text.index(marker))  # the start of that header line
    end = text.find("╭─", start + 1)
    return text[start : end if end >= 0 else len(text)]


@pytest.fixture
def terminal():
    started = []

    def start(*args, **options):
        term = Terminal(list(args), **options)
        started.append(term)
        return term

    yield start
    for term in started:
        term.close()


def test_keys_f_a_c_q(terminal):
    term = terminal("-i", "192.0.2.10", "-")
    term.send_snapshot(0)
    first = term.expect("QUIC.ExampleVideo")
    assert "keys: f filter · a max age · c clear · ? help · q quit" in first
    assert "5 of 5 flows" in first

    term.type("f")
    term.expect("filter (any of, comma-separated; empty clears): _")
    term.type("udp\r")
    shown = term.expect("again, with new filters")
    table = table_after(shown, "again, with new filters")
    assert "2 of 5 flows" in table and "filter: udp" in table
    assert "UDP" in table and "TCP" not in table

    term.type("a")
    term.expect("max age in seconds (empty clears): _")
    term.type("7\r")
    shown = term.expect("age ≤ 7 s")
    table = table_after(shown, "1 of 5 flows")
    assert "filter: udp · age ≤ 7 s" in table
    assert "QUIC.ExampleVideo" in table and "DNS" not in table

    term.type("c")
    shown = term.expect("5 of 5 flows")
    table = table_after(shown, "5 of 5 flows")
    assert "again, with new filters" in table and "filter:" not in table

    term.type("q")
    assert term.wait() == 0


def test_the_waiting_line_goes_once_the_first_snapshot_arrives(terminal):
    term = terminal("-i", "192.0.2.10", "-")
    term.expect("waiting for the first snapshot from standard input")
    term.send_snapshot(0)
    term.expect("QUIC.ExampleVideo")
    term.send_snapshot(1)
    term.expect("00:00:20")
    assert term.seen.count("waiting for the first snapshot") == 1
    term.type("q")
    assert term.wait() == 0


def test_a_table_arriving_while_typing_keeps_the_prompt(terminal):
    term = terminal("-i", "192.0.2.10", "-")
    term.send_snapshot(0)
    term.expect("QUIC.ExampleVideo")
    term.type("f")
    term.expect("_")
    term.type("tl")
    term.expect("tl_")
    term.send_snapshot(1)
    shown = term.expect("00:00:20")
    assert shown.index("00:00:20") < shown.rindex(
        "filter (any of, comma-separated; empty clears): tl_"
    )  # the prompt is drawn again below the new table
    term.type("s\r")
    shown = term.expect("filter: tls")
    assert "again, with new filters" in shown
    term.type("?")
    assert "c  clear both filters" in term.expect("q  quit")
    term.type("a")
    term.expect("_")
    term.type("abc\r")
    assert "not a number of seconds" in term.expect("unchanged")
    term.type("f\x1b")  # Esc cancels without changing anything
    term.type("q")
    assert term.wait() == 0


def test_log_and_ctrl_c(terminal, tmp_path, fake_dumpcap):
    term = terminal(
        "-i", "192.0.2.10", "-log", "phone", "-", cwd=tmp_path, interface=local_interface()
    )
    term.send_snapshot(0)
    shown = term.expect("QUIC.ExampleVideo")
    assert "saving phone.txt and phone.pcap" in shown
    term.type("f")
    term.expect("_")
    term.type("dns\r")
    term.expect("filter: dns")
    time.sleep(0.5)  # let the fake capture write its packet
    term.type("\x03")  # Ctrl-C
    assert term.wait() == 130
    assert "saved phone.txt and phone.pcap (1 packet)" in term.seen
    text = (tmp_path / "phone.txt").read_text()
    assert "\x1b" not in text
    assert "filter: dns" in text and "again, with new filters" in text
    assert "filter (any of" not in text  # the prompt is never logged
    assert (tmp_path / "phone.pcap").read_bytes()[:4] == bytes.fromhex("4d3cb2a1")
    assert not process_alive(fake_dumpcap.calls()[0]["pid"])
