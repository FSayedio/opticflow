"""Where snapshot lines come from: a UNIX socket, standard input, or a file.

Every source is read without blocking, so the main loop can wait on it and on
the keyboard at once with select(). ``poll()`` returns what has arrived since
the last call: whole lines, and notices about the connection.
"""

from __future__ import annotations

import contextlib
import os
import socket
import stat
import time
from dataclasses import dataclass

DEFAULT_SOCKET = "/run/flowspool/snapshots.sock"
MAX_LINE = 64 * 1024 * 1024
RECONNECT_EVERY = 2.0
CHUNK = 1024 * 1024


class SourceError(Exception):
    """The source cannot be opened."""


@dataclass(frozen=True)
class Line:
    data: bytes


@dataclass(frozen=True)
class Overlong:
    size: int


@dataclass(frozen=True)
class Notice:
    text: str


@dataclass(frozen=True)
class Ended:
    pass


Item = Line | Overlong | Notice | Ended


class LineSplitter:
    """Splits a byte stream into lines, skipping any line longer than ``limit``."""

    def __init__(self, limit: int = MAX_LINE) -> None:
        self.limit = limit
        self._buffer = bytearray()
        self._skipping = 0  # bytes of an over-long line skipped so far, or 0

    def feed(self, data: bytes) -> list[Item]:
        items: list[Item] = []
        while data:
            newline = data.find(b"\n")
            piece, data = (data, b"") if newline < 0 else (data[:newline], data[newline + 1 :])
            if self._skipping:
                self._skipping += len(piece)
                if newline >= 0:
                    items.append(Overlong(self._skipping))
                    self._skipping = 0
                continue
            if len(self._buffer) + len(piece) > self.limit:
                self._skipping = len(self._buffer) + len(piece)
                self._buffer.clear()
                if newline >= 0:
                    items.append(Overlong(self._skipping))
                    self._skipping = 0
                continue
            self._buffer += piece
            if newline >= 0:
                line = bytes(self._buffer).rstrip(b"\r")
                self._buffer.clear()
                if line.strip():
                    items.append(Line(line))
        return items

    def finish(self) -> list[Item]:
        """At the end of the stream: a last line without a newline still counts."""
        if self._skipping:
            self._skipping = 0
            return [Overlong(0)]
        if self._buffer.strip():
            line = bytes(self._buffer)
            self._buffer.clear()
            return [Line(line)]
        return []


class Source:
    """Base class. ``fileno()`` is None when the source cannot be waited on."""

    name: str

    def fileno(self) -> int | None:  # pragma: no cover - overridden
        return None

    def poll(self) -> list[Item]:  # pragma: no cover - overridden
        return []

    def close(self) -> None:  # pragma: no cover - overridden
        pass


def _read_available(descriptor: int) -> tuple[bytes, bool]:
    """(data, ended) from a non-blocking descriptor."""
    chunks = []
    while True:
        try:
            chunk = os.read(descriptor, CHUNK)
        except (BlockingIOError, InterruptedError):
            return b"".join(chunks), False
        if not chunk:
            return b"".join(chunks), True
        chunks.append(chunk)
        if len(chunks) >= 16:
            return b"".join(chunks), False


class StreamSource(Source):
    """Standard input or a named pipe: read until it ends."""

    def __init__(self, descriptor: int, name: str, owned: bool = False) -> None:
        self.fd = descriptor
        self.name = name
        self._owned = owned
        self._ended = False
        self._splitter = LineSplitter()
        os.set_blocking(descriptor, False)

    def fileno(self) -> int | None:
        return None if self._ended else self.fd

    def poll(self) -> list[Item]:
        if self._ended:
            return []
        data, ended = _read_available(self.fd)
        items = self._splitter.feed(data)
        if ended:
            self._ended = True
            items += self._splitter.finish()
            items.append(Ended())
        return items

    def close(self) -> None:
        if self._owned:
            with contextlib.suppress(OSError):
                os.close(self.fd)


class FileSource(Source):
    """A regular file: from its first line, then new lines as they are appended."""

    def __init__(self, path: str) -> None:
        self.name = path
        try:
            self.fd = os.open(path, os.O_RDONLY)
        except OSError as error:
            raise SourceError(f"cannot open {path}: {error.strerror}") from None
        self._splitter = LineSplitter()

    def poll(self) -> list[Item]:
        data, _ = _read_available(self.fd)
        return self._splitter.feed(data)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            os.close(self.fd)


def _connect_error(path: str, error: OSError) -> str:
    if isinstance(error, FileNotFoundError):
        return f"no snapshot socket at {path}. Is the engine running? (flowspool status)"
    if isinstance(error, PermissionError):
        return (
            f"not allowed to read {path}. Your user needs to be in the flowspool group: "
            'sudo scripts/setup.sh --capture-user "$USER" in flowspool, then log in again.'
        )
    if isinstance(error, ConnectionRefusedError):
        return f"nothing is serving snapshots at {path}. Is the engine running?"
    return f"cannot connect to {path}: {error.strerror or error}"


class SocketSource(Source):
    """A UNIX stream socket. If it closes after connecting, it is retried every 2 s."""

    def __init__(self, path: str, clock=time.monotonic) -> None:
        self.name = path
        self._clock = clock
        self._socket: socket.socket | None = None
        self._splitter = LineSplitter()
        self._next_try = 0.0
        try:
            self._connect()
        except OSError as error:
            raise SourceError(_connect_error(path, error)) from None

    def _connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(self.name)
        except OSError:
            sock.close()
            raise
        sock.setblocking(False)
        self._socket = sock
        self._splitter = LineSplitter()

    def fileno(self) -> int | None:
        return self._socket.fileno() if self._socket else None

    def poll(self) -> list[Item]:
        if self._socket is None:
            if self._clock() < self._next_try:
                return []
            self._next_try = self._clock() + RECONNECT_EVERY
            try:
                self._connect()
            except OSError:
                return []
            return [Notice(f"connected to {self.name} again")]
        try:
            data, ended = _read_available(self._socket.fileno())
        except OSError:
            data, ended = b"", True
        items = self._splitter.feed(data)
        if ended:
            self._socket.close()
            self._socket = None
            self._next_try = self._clock() + RECONNECT_EVERY
            items.append(
                Notice(f"the engine closed {self.name}; trying again every {RECONNECT_EVERY:g} s")
            )
        return items

    def close(self) -> None:
        if self._socket is not None:
            self._socket.close()
            self._socket = None


def open_source(argument: str | None, stdin_fd: int = 0) -> Source:
    """The source named on the command line (see the README's "Sources")."""
    if argument == "-":
        return StreamSource(stdin_fd, "standard input")
    path = argument or DEFAULT_SOCKET
    try:
        mode = os.stat(path).st_mode
    except FileNotFoundError:
        if argument is None:
            raise SourceError(_connect_error(path, FileNotFoundError())) from None
        raise SourceError(f"{path} does not exist") from None
    except OSError as error:
        raise SourceError(f"cannot read {path}: {error.strerror}") from None
    if stat.S_ISSOCK(mode):
        return SocketSource(path)
    if stat.S_ISFIFO(mode):
        try:
            # Blocks until a writer opens the pipe, as `cat` does; reading then
            # stops when the writer closes it, like standard input.
            descriptor = os.open(path, os.O_RDONLY)
        except OSError as error:
            raise SourceError(f"cannot open {path}: {error.strerror}") from None
        return StreamSource(descriptor, path, owned=True)
    if stat.S_ISREG(mode):
        return FileSource(path)
    raise SourceError(f"{path} is not a socket, a named pipe or a file")
