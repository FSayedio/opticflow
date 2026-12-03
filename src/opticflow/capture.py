"""-log NAME: the two files, and a capture of one device with dumpcap.

dumpcap writes the capture to a pipe (``-w -``) and a thread copies it into
NAME.pcap, which opticflow creates itself so an existing file is never
overwritten. If opticflow is killed outright, dumpcap's next write to the pipe
fails and it exits, so a capture is never left running on its own.

dumpcap's messages do not prove a capture started (it prints "Capturing on"
even for an interface that does not exist). What does: the 24-byte pcap file
header arrives, and dumpcap is still running.
"""

from __future__ import annotations

import contextlib
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

HEADER_SIZE = 24
START_TIMEOUT = 3.0
STOP_TIMEOUT = 5.0
FILE_MODE = 0o600
SETUP_HINT = 'In flowspool: sudo scripts/setup.sh --capture-user "$USER", then log in again.'
# dumpcap lines that are progress or noise, not an explanation of a failure.
_NOISE = re.compile(r"^(Capturing on |File: |Packets|dumpcap: '-P' is deprecated)")
_CAPTURED = re.compile(r"Packets captured: (\d+)")
_DROPPED = re.compile(r"Packets received/dropped on interface .*?: (\d+)/(\d+)")
_INTERFACE_NAME = re.compile(r"^[A-Za-z0-9._:-]+$")


class CaptureError(Exception):
    """The capture cannot start. The message says why."""


def capture_filter(address: str) -> str:
    return f"host {address}"


def local_interfaces() -> set[str]:
    try:
        return {name for _, name in socket.if_nameindex()}
    except OSError:  # pragma: no cover - only without any interfaces
        return set()


def check_interface(name: str, known: set[str] | None = None) -> None:
    """Refuse names dumpcap would treat specially, and names not on this machine."""
    if not name or not _INTERFACE_NAME.match(name) or name.startswith("-") or name.isdigit():
        raise CaptureError(
            f"the interface name {name!r} cannot be used for a capture. Give one with --interface."
        )
    known = local_interfaces() if known is None else known
    if name not in known:
        raise CaptureError(
            f"there is no interface {name!r} on this machine. If the engine runs elsewhere, "
            "run opticflow there, or give a local interface with --interface."
        )


@dataclass
class LogFiles:
    """NAME.txt and NAME.pcap, created by opticflow and never overwritten."""

    text_path: Path
    pcap_path: Path
    text: object | None = None
    pcap_fd: int | None = None

    @classmethod
    def for_name(cls, name: str) -> LogFiles:
        return cls(Path(f"{name}.txt"), Path(f"{name}.pcap"))

    def check_free(self) -> None:
        for path in (self.text_path, self.pcap_path):
            if path.exists() or path.is_symlink():
                raise CaptureError(f"{path} already exists; opticflow does not overwrite files")
        for path in (self.text_path, self.pcap_path):
            folder = path.parent if str(path.parent) else Path(".")
            if not folder.is_dir():
                raise CaptureError(f"the folder for {path} does not exist")

    def create(self) -> None:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        try:
            text_fd = os.open(self.text_path, flags, FILE_MODE)
        except FileExistsError:
            raise CaptureError(f"{self.text_path} already exists") from None
        except OSError as error:
            raise CaptureError(f"cannot create {self.text_path}: {error.strerror}") from None
        try:
            self.pcap_fd = os.open(self.pcap_path, flags, FILE_MODE)
        except OSError as error:
            os.close(text_fd)
            os.unlink(self.text_path)
            if isinstance(error, FileExistsError):
                raise CaptureError(f"{self.pcap_path} already exists") from None
            raise CaptureError(f"cannot create {self.pcap_path}: {error.strerror}") from None
        self.text = open(text_fd, "w", encoding="utf-8", newline="\n")  # noqa: SIM115

    def write_text(self, lines: list[str]) -> None:
        if self.text is not None:
            self.text.write("".join(line + "\n" for line in lines))
            self.text.flush()

    def remove(self) -> None:
        """Remove both files again: used only when the capture failed to start."""
        self.close()
        for path in (self.text_path, self.pcap_path):
            with contextlib.suppress(FileNotFoundError):
                path.unlink()

    def close(self) -> None:
        if self.text is not None:
            with contextlib.suppress(OSError):
                self.text.close()
            self.text = None
        if self.pcap_fd is not None:
            with contextlib.suppress(OSError):
                os.fsync(self.pcap_fd)
            with contextlib.suppress(OSError):
                os.close(self.pcap_fd)
            self.pcap_fd = None


@dataclass(frozen=True)
class Summary:
    captured: int | None
    dropped: int | None
    problem: str | None


class Capture:
    """One dumpcap process writing one device's packets into an open file."""

    def __init__(
        self,
        pcap_fd: int,
        interface: str,
        address: str,
        dumpcap: str | None = None,
        start_timeout: float = START_TIMEOUT,
        stop_timeout: float = STOP_TIMEOUT,
    ) -> None:
        self.pcap_fd = pcap_fd
        self.interface = interface
        self.address = address
        self.dumpcap = dumpcap or os.environ.get("OPTICFLOW_DUMPCAP") or "dumpcap"
        self.start_timeout = start_timeout
        self.stop_timeout = stop_timeout
        self.process: subprocess.Popen | None = None
        self._errors: list[str] = []
        self._threads: list[threading.Thread] = []
        self._write_problem: str | None = None
        self._reported = False

    @property
    def command(self) -> list[str]:
        return [
            self.dumpcap,
            "-q",
            "-i",
            self.interface,
            "-f",
            capture_filter(self.address),
            "-F",
            "pcap",
            "-w",
            "-",
        ]

    def start(self) -> None:
        program = shutil.which(self.dumpcap)
        if program is None:
            raise CaptureError(
                f"{self.dumpcap} is not installed, or not runnable by your user. {SETUP_HINT}"
            )
        command = [program, *self.command[1:]]
        try:
            self.process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,  # Ctrl-C reaches opticflow only
            )
        except PermissionError:
            raise CaptureError(
                f"not allowed to run {program}: your user is not in the wireshark group "
                f"yet. {SETUP_HINT}"
            ) from None
        except OSError as error:
            raise CaptureError(f"cannot start {program}: {error.strerror}") from None
        self._start_thread(self._collect_errors)
        header = self._read_header()
        if len(header) < HEADER_SIZE or self.process.poll() is not None:
            self._kill()
            raise CaptureError(self._failure_message())
        os.write(self.pcap_fd, header)
        self._start_thread(self._copy)

    def _start_thread(self, target) -> None:
        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        self._threads.append(thread)

    def _read_header(self) -> bytes:
        assert self.process is not None and self.process.stdout is not None
        descriptor = self.process.stdout.fileno()
        header = b""
        deadline = time.monotonic() + self.start_timeout
        while len(header) < HEADER_SIZE:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            ready, _, _ = select.select([descriptor], [], [], left)
            if not ready:
                break
            chunk = os.read(descriptor, HEADER_SIZE - len(header))
            if not chunk:
                break
            header += chunk
        if len(header) == HEADER_SIZE:
            # Still running a moment later? A start that fails after the header
            # (rare) is caught here rather than after tables have been printed.
            time.sleep(0.2)
        return header

    def _collect_errors(self) -> None:
        assert self.process is not None and self.process.stderr is not None
        for raw in self.process.stderr:
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                self._errors.append(line)

    def _copy(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        descriptor = self.process.stdout.fileno()
        while True:
            try:
                chunk = os.read(descriptor, 65536)
            except OSError as error:
                self._write_problem = self._write_problem or f"reading the capture: {error}"
                return
            if not chunk:
                return
            if self._write_problem:
                continue  # keep draining so dumpcap does not stall
            try:
                view = memoryview(chunk)
                while view:
                    written = os.write(self.pcap_fd, view)
                    view = view[written:]
            except OSError as error:
                self._write_problem = f"writing the capture file failed: {error.strerror}"

    def _failure_message(self) -> str:
        reasons = [line for line in self._wait_for_errors() if not _NOISE.match(line)]
        reasons = [line.removeprefix("dumpcap: ") for line in reasons]
        if not reasons:
            return (
                f"the capture did not start within {self.start_timeout:g} s "
                f"(dumpcap on {self.interface})"
            )
        return "the capture could not start: " + " ".join(reasons)

    def _wait_for_errors(self) -> list[str]:
        for thread in self._threads[:1]:
            thread.join(timeout=2.0)
        return list(self._errors)

    def _kill(self) -> None:
        if self.process is None:
            return
        if self.process.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                self.process.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.process.wait(timeout=2.0)

    def problem(self) -> str | None:
        """A problem to report once while running: dumpcap exited, or writing failed."""
        if self._reported or self.process is None:
            return None
        message = None
        if self._write_problem:
            message = self._write_problem
        elif self.process.poll() is not None:
            reasons = [line for line in self._errors if not _NOISE.match(line)]
            message = "the capture stopped early" + (": " + " ".join(reasons) if reasons else "")
        if message:
            self._reported = True
        return message

    def stop(self) -> Summary:
        """Stop dumpcap (SIGTERM, then SIGKILL), copy the rest, and summarise."""
        problem = None
        if self.process is None:
            return Summary(None, None, None)
        early = self.process.poll() is not None
        if not early:
            with contextlib.suppress(ProcessLookupError):
                self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(timeout=self.stop_timeout)
            except subprocess.TimeoutExpired:
                problem = f"dumpcap did not stop within {self.stop_timeout:g} s and was killed"
                self._kill()
        for thread in self._threads:
            thread.join(timeout=5.0)
        text = "\n".join(self._errors)
        captured = _CAPTURED.findall(text)
        dropped = _DROPPED.findall(text)
        if early and not self._reported:
            problem = problem or "the capture stopped early"
        problem = problem or self._write_problem
        return Summary(
            captured=int(captured[-1]) if captured else None,
            dropped=sum(int(d) for _, d in dropped) if dropped else None,
            problem=problem,
        )
