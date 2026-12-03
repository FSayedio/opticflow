"""The main loop: wait on the snapshot source and the keyboard, print tables."""

from __future__ import annotations

import os
import select
import signal
import sys
import time
from dataclasses import dataclass
from typing import TextIO

from opticflow import __version__
from opticflow.capture import Capture, CaptureError, LogFiles, capture_filter, check_interface
from opticflow.filters import Address, Filters, involves, parse_age, parse_terms
from opticflow.formatting import byte_unit, clock, day
from opticflow.prompt import APPLY, CANCEL, KeyReader, LineEditor
from opticflow.snapshot import FormatError, Snapshot, SnapshotError, check_format, decode, parse
from opticflow.sources import Ended, Line, Notice, Overlong, Source, SourceError, open_source
from opticflow.table import Style, Symbols, TableView, plain, render, rows_for
from opticflow.terminal import Keyboard, Screen, Suspension

TICK = 0.5
QUIET_SNAPSHOTS = 3
STALE_INTERVALS = 3

FILTER_LABEL = "filter (any of, comma-separated; empty clears): "
AGE_LABEL = "max age in seconds (empty clears): "
HELP = [
    "keys:",
    "  f  filter: values separated by commas; a flow shows if any appears in any column",
    "  a  max age: only flows at most this many seconds old",
    "  c  clear both filters",
    "  ?  this help",
    "  q  quit (Ctrl-C also quits)",
    "in a prompt: Enter applies, Esc cancels, Backspace deletes, Ctrl-U clears;",
    "empty input clears that filter",
]


class Stop(Exception):
    """Leave the loop with this exit status."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class Fatal(Exception):
    """An error that ends the program with status 1."""


@dataclass
class Options:
    address: Address
    source: str | None = None
    log: str | None = None
    interface: str | None = None
    color: str = "auto"


def _signal_stop(signum: int, frame: object) -> None:
    raise Stop(128 + signum)


class App:
    def __init__(self, options: Options, out: TextIO, err: TextIO, stdin: TextIO | None) -> None:
        self.options = options
        self.out = out
        self.err = err
        self.stdin = stdin
        self.device = str(options.address)
        interactive = _isatty(out)
        if options.color == "auto":
            colour = interactive and not os.environ.get("NO_COLOR")
        else:
            colour = options.color == "always"
        encoding = (getattr(out, "encoding", None) or "").lower().replace("-", "")
        self.unicode = encoding in ("utf8", "utf8sig")
        self.style = Style(colour)
        self.symbols = Symbols.for_output(self.unicode)
        self.screen = Screen(out, interactive)
        self.keyboard: Keyboard | None = None
        self.keys = KeyReader()
        self.editor: LineEditor | None = None
        self.editing: str | None = None
        self.filters = Filters()
        self.source: Source | None = None
        self.logs: LogFiles | None = None
        self.capture: Capture | None = None
        self.latest: Snapshot | None = None
        self.last_source = None
        self.last_day: str | None = None
        self.last_arrival = time.monotonic()
        self.stale_noticed = False
        self.seen_device = False
        self.quiet = 0
        self.narrow_hinted = False
        self.failed = False
        self.started = False
        self.pending: list = []  # items read but not yet handled

    # Output ------------------------------------------------------------------

    def emit(self, screen_lines: list[str], log_lines: list[str] | None = None) -> None:
        """Lines for the history: on screen, and in NAME.txt (plain text)."""
        self.screen.write_lines(screen_lines)
        if self.logs is not None:
            self.logs.write_text(log_lines if log_lines is not None else screen_lines)

    def say(self, text: str, kind: str | None = None) -> None:
        line = [(kind, text)]
        self.emit([self.style.line(line)], [text])

    def error(self, text: str) -> None:
        self.screen.clear_last()
        self.err.write(f"opticflow: {text}\n")
        self.err.flush()
        if self.logs is not None:
            self.logs.write_text([f"opticflow: {text}"])

    def status(self, text: str) -> None:
        """A short-lived last line, never kept in the history or the log."""
        if self.editor is None:
            self.screen.set_last(text[: max(1, (self.screen.width() or 80) - 1)])

    # Start -------------------------------------------------------------------

    def run(self) -> int:
        previous = {
            sig: signal.signal(sig, _signal_stop) for sig in (signal.SIGTERM, signal.SIGHUP)
        }
        suspension = None
        status = 0
        try:
            if self.options.log:
                self.logs = LogFiles.for_name(self.options.log)
                self.logs.check_free()
            self.source = open_source(self.options.source)
            if self.screen.interactive:
                self.keyboard = Keyboard.open(self.stdin)
                if self.keyboard is not None:
                    self.keyboard.start()
                    suspension = Suspension(self.keyboard, self.screen)
                    suspension.install()
            first = self.wait_for_first()
            self.screen.clear_last()  # the "waiting for the first snapshot" line
            if self.logs is not None:
                self.start_capture(first)
            self.started = True
            self.print_start(first)
            if self.keyboard is None and self.screen.interactive:
                self.say("no terminal to read keys from: keys are off")
            self.show(first)
            self.loop()
        except Stop as stop:
            status = stop.status
        except KeyboardInterrupt:
            status = 130
        except (Fatal, SourceError, CaptureError, FormatError) as problem:
            self.error(str(problem))
            status = 1
        finally:
            self.screen.clear_last()
            if suspension is not None:
                suspension.uninstall()
            if self.keyboard is not None:
                self.keyboard.close()
            status = self.finish(status)
            if self.source is not None:
                self.source.close()
            for sig, handler in previous.items():
                signal.signal(sig, handler)
        return status

    def wait_for_first(self) -> Snapshot:
        assert self.source is not None
        first_line = True
        self.status(f"waiting for the first snapshot from {self.source.name} ...")
        while True:
            items = self.wait()
            while items:
                item = items.pop(0)
                if isinstance(item, Ended):
                    raise Fatal(f"{self.source.name} ended before any snapshot arrived")
                if isinstance(item, Notice):
                    self.status(item.text)
                    continue
                if isinstance(item, Overlong):
                    if first_line:
                        raise Fatal(f"{self.source.name} does not look like a snapshot stream")
                    continue
                try:
                    data = decode(item.data)
                except SnapshotError:
                    if first_line:
                        raise Fatal(
                            f"{self.source.name} does not look like a snapshot stream "
                            "(the first line is not a JSON object)"
                        ) from None
                    continue
                first_line = False
                check_format(data)
                try:
                    snapshot = parse(item.data)
                except SnapshotError as problem:
                    self.status(f"skipped a damaged snapshot: {problem}")
                    continue
                self.pending = items  # the rest of this read, handled by the loop
                return snapshot

    def start_capture(self, first: Snapshot) -> None:
        assert self.logs is not None
        interface = self.options.interface or first.source.interface
        if not interface:
            raise Fatal("the snapshots name no interface; give one with --interface for -log")
        check_interface(interface)
        self.logs.create()
        try:
            self.status(f"starting the capture on {interface} ...")
            assert self.logs.pcap_fd is not None
            self.capture = Capture(self.logs.pcap_fd, interface, self.device)
            self.capture.start()
        except BaseException:
            self.capture = None
            self.logs.remove()
            self.logs = None
            raise
        self.screen.clear_last()

    def print_start(self, snapshot: Snapshot) -> None:
        source = snapshot.source
        dot = self.symbols.dot
        parts = [
            f"opticflow {__version__}",
            f"device {self.device}",
            f"from {self.source.name if self.source else '?'}",
            f"{source.engine} {source.engine_version}",
            f"labels by {source.labeler}",
            f"bytes counted as {byte_unit(source.bytes)}",
        ]
        self.say(dot.join(parts), "title")
        if self.logs is not None and self.capture is not None:
            self.say(
                f"saving {self.logs.text_path} and {self.logs.pcap_path} "
                f"(dumpcap on {self.capture.interface}, {capture_filter(self.device)})",
                "title",
            )
        if self.keyboard is not None:
            self.say(f"keys: f filter{dot}a max age{dot}c clear{dot}? help{dot}q quit", "rule")
        self.last_source = source

    # Loop --------------------------------------------------------------------

    def wait(self) -> list:
        """Wait up to one tick for the source or the keyboard, and handle keys."""
        assert self.source is not None
        descriptors = []
        source_fd = self.source.fileno()
        if source_fd is not None:
            descriptors.append(source_fd)
        if self.keyboard is not None:
            descriptors.append(self.keyboard.fd)
        # select(), not poll() or the default selector: on macOS only select()
        # accepts /dev/tty (see DECISIONS.md).
        timeout = 0 if self.pending else TICK
        try:
            ready, _, _ = select.select(descriptors, [], [], timeout)
        except InterruptedError:  # pragma: no cover - retried by Python since 3.5
            ready = []
        if self.keyboard is not None and self.keyboard.fd in ready:
            self.handle_keys(self.keyboard.read())
        items, self.pending = self.pending + self.source.poll(), []
        return items

    def loop(self) -> None:
        while True:
            for item in self.wait():
                if isinstance(item, Line):
                    self.handle_line(item.data)
                elif isinstance(item, Overlong):
                    self.say("skipped a line longer than 64 MiB", "note")
                elif isinstance(item, Notice):
                    self.say(item.text, "note")
                elif isinstance(item, Ended):
                    raise Stop(1 if self.failed else 0)
            self.check_health()

    def handle_line(self, data: bytes) -> None:
        try:
            snapshot = parse(data)
        except SnapshotError as problem:
            self.say(f"skipped a damaged snapshot: {problem}", "note")
            return
        if snapshot.source != self.last_source:
            self.print_start(snapshot)
        self.show(snapshot)

    def check_health(self) -> None:
        if self.latest is not None and not self.stale_noticed:
            silent = time.monotonic() - self.last_arrival
            if silent > STALE_INTERVALS * max(self.latest.interval, 1.0):
                self.say(f"no snapshot for {int(silent)} s", "note")
                self.stale_noticed = True
        if self.capture is not None:
            problem = self.capture.problem()
            if problem:
                self.failed = True
                self.say(problem + "; the text log continues", "note")

    # Tables ------------------------------------------------------------------

    def show(self, snapshot: Snapshot, again: bool = False) -> None:
        if not again:
            self.latest = snapshot
            self.last_arrival = time.monotonic()
            self.stale_noticed = False
        mine = [flow for flow in snapshot.flows if involves(flow, self.options.address)]
        mine.sort(key=lambda flow: (-flow.start, flow.id))
        shown = [flow for flow in mine if self.filters.passes(flow)]
        start_of_interval = snapshot.time - snapshot.interval
        today = day(snapshot.time)
        view = TableView(
            when=clock(snapshot.time, with_date=today != self.last_day),
            device=self.device,
            rows=rows_for(shown),
            device_flows=len(mine),
            new=sum(1 for flow in shown if flow.start >= start_of_interval),
            ended=sum(1 for flow in shown if flow.ended),
            again=again,
            filters=self.filters.describe(self.unicode),
            notes=self.notes(snapshot),
        )
        self.last_day = today
        screen_lines, layout = render(view, self.screen.width(), self.symbols)
        if layout.too_narrow and not self.narrow_hinted:
            self.say(f"widen the window to {layout.full_width} columns to see every column", "note")
            self.narrow_hinted = True
        elif not layout.too_narrow:
            self.narrow_hinted = False
        log_lines = None
        if self.logs is not None:
            log_lines = [plain(line) for line in render(view, None, self.symbols)[0]]
        self.emit([""] + [self.style.line(line) for line in screen_lines], [""] + (log_lines or []))
        if not again:
            self.track_device(bool(mine))

    def notes(self, snapshot: Snapshot) -> list[str]:
        notes = []
        if snapshot.dropped:
            notes.append(f"{snapshot.dropped} packets dropped by the capture: counts too low")
        if snapshot.untracked:
            notes.append(
                f"{snapshot.untracked} packets not counted (the engine's flow table was full)"
            )
        return notes

    def track_device(self, present: bool) -> None:
        if present:
            self.seen_device = True
            self.quiet = 0
            return
        if not self.seen_device:
            return
        self.quiet += 1
        if self.quiet == QUIET_SNAPSHOTS:
            self.say(
                f"no flows for {self.device} in the last {QUIET_SNAPSHOTS} snapshots: "
                "the device may be quiet, or have a new address",
                "note",
            )

    # Keys --------------------------------------------------------------------

    def handle_keys(self, data: bytes) -> None:
        for key in self.keys.feed(data):
            if self.editor is not None:
                self.edit(key)
            elif key == "q":
                raise Stop(1 if self.failed else 0)
            elif key == "f":
                self.open_editor("filter", FILTER_LABEL, self.filters.terms_text())
            elif key == "a":
                self.open_editor("age", AGE_LABEL, self.filters.age_text())
            elif key == "c":
                if self.filters.active:
                    self.filters = Filters()
                    self.reshow()
                else:
                    self.say("no filters to clear")
            elif key == "?":
                self.emit(HELP)

    def open_editor(self, what: str, label: str, text: str) -> None:
        self.editing = what
        self.editor = LineEditor(label, text)
        self.screen.set_last(self.editor.display(self.screen.width()))

    def edit(self, key: str) -> None:
        assert self.editor is not None
        result = self.editor.key(key)
        if result is None:
            return
        if result == CANCEL:
            self.close_editor()
            return
        if result != APPLY:
            self.screen.set_last(self.editor.display(self.screen.width()))
            return
        text, what = self.editor.text, self.editing
        self.close_editor()
        if what == "filter":
            changed = Filters(parse_terms(text), self.filters.max_age)
        else:
            try:
                changed = Filters(self.filters.terms, parse_age(text))
            except ValueError as problem:
                self.say(f"{problem}; the age filter is unchanged", "note")
                return
        if changed != self.filters:
            self.filters = changed
            self.reshow()

    def close_editor(self) -> None:
        self.editor = None
        self.editing = None
        self.screen.clear_last()

    def reshow(self) -> None:
        if self.latest is not None:
            self.show(self.latest, again=True)

    # End ---------------------------------------------------------------------

    def finish(self, status: int) -> int:
        if self.capture is not None:
            summary = self.capture.stop()
            self.capture = None
            details = []
            if summary.captured is not None:
                details.append(_packets(summary.captured))
            if summary.dropped:
                details.append(f"{summary.dropped} dropped by the capture")
            message = f"saved {self.logs.text_path} and {self.logs.pcap_path}" if self.logs else ""
            if details:
                message += " (" + ", ".join(details) + ")"
            if summary.problem:
                self.failed = True
                message += f"; {summary.problem}"
            self.say(message, "note" if summary.problem else "title")
        if self.logs is not None:
            self.logs.close()
        if self.failed and status == 0:
            return 1
        return status


def _packets(count: int) -> str:
    return f"{count} packet" if count == 1 else f"{count} packets"


def _isatty(stream: TextIO) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


def run(options: Options) -> int:
    return App(options, sys.stdout, sys.stderr, sys.stdin).run()
