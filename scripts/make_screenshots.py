"""Draw the README's animated pictures: docs/screenshots/live.svg and filters.svg.

No one's own traffic is used. The demo traffic is a timeline merged from nDPI's
public sample captures (tests/cfgs/default/pcap at nDPI tag 6.0), the same
timeline flowspool's screenshots use. The captures are downloaded to a
temporary folder, checked against fixed SHA-256 sums, and never stored in the
repository. flowspool's probe reads the merged capture and writes flowsnap
snapshots. The host 192.168.1.7 from the netflix.pcap sample becomes the
device: its address is changed to 10.42.0.123, a lease in flowspool's default
gateway range, and its router 192.168.1.1 to 10.42.0.1, the gateway's own
address, so the pictures look like the lab. Nothing else is changed.

The pictures are what the real opticflow prints: it runs in a pseudo-terminal,
snapshots are fed to it on standard input, keys are typed into the terminal,
and its output (colours included) is recorded with the time it appeared. Only
the window chrome and the "$ command" line are drawn here.

Run it where flowspool's probe is installed, such as the flowspool VM:

    python3 scripts/make_screenshots.py
    FLOWSPOOL_PROBE=/path/to/flowspool-probe python3 scripts/make_screenshots.py
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import select
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "screenshots"
PROBE = os.environ.get("FLOWSPOOL_PROBE", "/opt/flowspool/bin/flowspool-probe")

BASE = "https://raw.githubusercontent.com/ntop/nDPI/6.0/tests/cfgs/default/pcap/"
# (file, seconds after the start of the demo, SHA-256), as in flowspool's script
SAMPLES = [
    ("instagram.pcap", 0, "9e328337113dbf369fe6735a648913ee1bce6d74a826e06a0a14459b05ac51a8"),
    ("whatsapp.pcap", 6, "212a217d7465244e214a75fb445db4294b0aa0cdcf343a563aecb305313c9f4d"),
    ("youtube_quic.pcap", 14, "981cc6ec734427cd1cf5cd889bb0905d12d58663e6e7f1d230d69afb5b80b733"),
    ("spotify_tcp.pcap", 20, "88f38c7ffadd30ba7edacadc154c046c3321a20ad162887215304a8db6a2c4b1"),
    ("netflix.pcap", 26, "6aa1d0572fc5beb8efc4cf425d5a3878526a5800e948f343e1b218d482153ccd"),
    ("telegram.pcap", 38, "3f297801ef2f9c7da93de4ad069702206210c5170575104fb881381a406cbf5a"),
    ("reddit.pcap", 46, "99a9a9c073ce47dd01e64c1e42dde997cfc41a6f49e1a64f76e8aea3083b8cac"),
    ("snapchat.pcap", 54, "74fde24965d3eceae84a3723a38bf1962e8827d6febcf88937619ca144a1ebee"),
]
START = 1767276120.0  # 2026-01-01 14:02:00 UTC: the demo's clock
GAP_LIMIT = 3.0  # quiet stretches inside a sample longer than this...
GAP_SHOWN = 0.5  # ...are shortened to this, so years-old samples fit in a minute

DEVICE = "10.42.0.123"
NEW_ADDRESSES = {"192.168.1.7": DEVICE, "192.168.1.1": "10.42.0.1"}
COLUMNS = 150  # the pseudo-terminal's width
SCREEN_ROWS = 34  # rows shown in the picture; older ones scroll away
TYPING = 0.12  # seconds between typed keys

# Colours, the same as flowreel's and flowspool's screenshots.
BG = "#1b1b1a"
TEXT = "#d3d1c7"
DIM = "#7a7974"
FAINT = "#5f5e5a"
BLUE = "#85b7eb"
GREEN = "#5dcaa5"
YELLOW = "#fac775"
ORANGE = "#f0997b"
WHITE = "#ffffff"
MONO = "SFMono-Regular,Menlo,Consolas,'DejaVu Sans Mono',monospace"
SANS = "-apple-system,Segoe UI,Helvetica,Arial,sans-serif"
CHAR = 7.8
LINE = 19.0
TOP = 44.0  # where the screen starts, below the title bar


# --- Snapshots from the public samples --------------------------------------------


def fetch(name: str, digest: str, cache: Path) -> Path:
    path = cache / name
    if not path.exists():
        with urllib.request.urlopen(BASE + name, timeout=60) as response:  # noqa: S310
            path.write_bytes(response.read())
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != digest:
        raise SystemExit(f"{name}: SHA-256 is {actual}, expected {digest}")
    return path


def read_pcap(path: Path) -> list[tuple[float, bytes, int]]:
    """Packets of a classic pcap file with Ethernet frames: (time, data, wire length)."""
    data = path.read_bytes()
    formats = {
        b"\xd4\xc3\xb2\xa1": ("<", 1e6),
        b"\xa1\xb2\xc3\xd4": (">", 1e6),
        b"\x4d\x3c\xb2\xa1": ("<", 1e9),
        b"\xa1\xb2\x3c\x4d": (">", 1e9),
    }
    if data[:4] not in formats:
        raise SystemExit(f"{path.name}: not a classic pcap file")
    endian, scale = formats[data[:4]]
    if struct.unpack(endian + "I", data[20:24])[0] != 1:
        raise SystemExit(f"{path.name}: not Ethernet")
    packets = []
    offset = 24
    while offset + 16 <= len(data):
        seconds, fraction, caplen, length = struct.unpack(
            endian + "IIII", data[offset : offset + 16]
        )
        frame = data[offset + 16 : offset + 16 + caplen]
        packets.append((seconds + fraction / scale, frame, length))
        offset += 16 + caplen
    return packets


def merged_capture(cache: Path) -> Path:
    """One timeline: each sample starts at its offset, with long quiet stretches shortened."""
    timeline: list[tuple[float, bytes, int]] = []
    for name, offset, digest in SAMPLES:
        packets = sorted(read_pcap(fetch(name, digest, cache)), key=lambda p: p[0])
        clock = START + offset
        previous = packets[0][0]
        for when, frame, length in packets:
            gap = when - previous
            clock += GAP_SHOWN if gap > GAP_LIMIT else max(gap, 0.0)
            previous = when
            timeline.append((clock, frame, length))
    timeline.sort(key=lambda p: p[0])
    out = [struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)]
    for when, frame, length in timeline:
        seconds = int(when)
        out.append(struct.pack("<IIII", seconds, int((when - seconds) * 1e6), len(frame), length))
        out.append(frame)
    path = cache / "demo.pcap"
    path.write_bytes(b"".join(out))
    return path


def snapshot_lines() -> list[str]:
    """The probe's snapshots, with the sample host's addresses changed (NEW_ADDRESSES)."""
    with tempfile.TemporaryDirectory(prefix="opticflow-screenshots-") as folder:
        capture = merged_capture(Path(folder))
        result = subprocess.run(
            [PROBE, "-r", str(capture)], capture_output=True, text=True, check=True
        )
    lines = []
    for text in result.stdout.splitlines():
        data = json.loads(text)
        for flow in data["flows"]:
            for side in ("client", "server"):
                ip = flow[side]["ip"]
                flow[side]["ip"] = NEW_ADDRESSES.get(ip, ip)
        lines.append(json.dumps(data, separators=(",", ":")))
    return lines


# --- Recording the real program -----------------------------------------------------

Span = tuple[str, str, bool]  # text, colour, bold


@dataclass
class Version:
    row: int
    spans: list[Span]
    start: float
    end: float | None = None


@dataclass
class Recorder:
    """A small terminal: text, carriage return, newline, erase line and colours.

    That is all opticflow writes. Each row's content is kept with the time it
    appeared and the time it was replaced.
    """

    rows: list[list[Span]] = field(default_factory=lambda: [[]])
    versions: list[Version] = field(default_factory=list)
    current: dict[int, Version] = field(default_factory=dict)
    row: int = 0
    column: int = 0
    sgr: tuple[str, ...] = ()

    TOKEN = re.compile(r"\x1b\[([0-9;]*)([A-Za-z])|\r|\n|[^\x1b\r\n]+")

    def colour(self) -> tuple[str, bool]:
        codes = set(self.sgr)
        if "2" in codes and "37" in codes:
            return FAINT, False
        for code, colour in (("34", BLUE), ("32", GREEN), ("33", YELLOW), ("31", ORANGE)):
            if code in codes:
                return colour, "1" in codes
        if "2" in codes:
            return DIM, False
        if "1" in codes:
            return WHITE, True
        return TEXT, False

    def write(self, text: str) -> None:
        line = self.rows[self.row]
        width = sum(len(t) for t, _, _ in line)
        if self.column < width:  # overwrite from the column: keep what is before it
            kept: list[Span] = []
            room = self.column
            for piece, colour, bold in line:
                if room <= 0:
                    break
                kept.append((piece[:room], colour, bold))
                room -= len(piece)
            line[:] = kept
        colour, bold = self.colour()
        line.append((text, colour, bold))
        self.column += len(text)

    def feed(self, data: str, when: float) -> None:
        for match in self.TOKEN.finditer(data):
            token = match.group(0)
            if token == "\r":
                self.column = 0
            elif token == "\n":
                self.row += 1
                self.column = 0
                if self.row == len(self.rows):
                    self.rows.append([])
            elif match.group(2) == "m":
                codes = tuple(c for c in match.group(1).split(";") if c)
                self.sgr = () if not codes or codes == ("0",) else self.sgr + codes
            elif match.group(2) == "K":  # erase line
                self.rows[self.row] = []
            elif not token.startswith("\x1b"):
                self.write(token)
        self.settle(when)

    def settle(self, when: float) -> None:
        for index, spans in enumerate(self.rows):
            old = self.current.get(index)
            if old and old.spans == spans:
                continue
            if old:
                old.end = when
            if spans:
                version = Version(index, list(spans), when)
                self.versions.append(version)
                self.current[index] = version
            else:
                self.current.pop(index, None)

    def add(self, row: int, spans: list[Span], when: float) -> None:
        """A row drawn here, not by opticflow (the command line)."""
        while len(self.rows) <= row:
            self.rows.append([])
        self.rows[row] = spans
        self.settle(when)


class Session:
    """opticflow in a pseudo-terminal, with snapshots on its standard input."""

    def __init__(self, recorder: Recorder, args: list[str]) -> None:
        import fcntl
        import pty
        import termios

        self.recorder = recorder
        read_end, self.feed = os.pipe()
        environment = {
            key: value for key, value in os.environ.items() if key not in ("NO_COLOR", "COLUMNS")
        }
        environment.update(
            PYTHONPATH=str(ROOT / "src"),
            TZ="UTC",
            TERM="xterm-256color",
            LC_ALL="C.UTF-8",
            PYTHONIOENCODING="utf-8",
        )
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.dup2(read_end, 0)
            fcntl.ioctl(1, termios.TIOCSWINSZ, struct.pack("HHHH", 50, COLUMNS, 0, 0))
            os.execvpe(sys.executable, [sys.executable, "-m", "opticflow", *args], environment)
        os.close(read_end)
        self.clock = 0.0

    def settle(self, quiet: float = 0.4, limit: float = 10.0) -> None:
        """Record what opticflow prints: wait for output, then until it is quiet a while."""
        text = b""
        deadline = time.monotonic() + limit
        last = None
        while time.monotonic() < deadline and (last is None or time.monotonic() - last < quiet):
            ready, _, _ = select.select([self.fd], [], [], 0.05)
            if ready:
                try:
                    chunk = os.read(self.fd, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                text += chunk
                last = time.monotonic()
        self.recorder.feed(text.decode("utf-8", "replace"), self.clock)

    def start(self, pause: float) -> None:
        """Wait for opticflow to start (it says it is waiting for the first snapshot)."""
        self.clock += pause
        self.settle()

    def snapshot(self, line: str, pause: float) -> None:
        self.clock += pause
        os.write(self.feed, line.encode() + b"\n")
        self.settle()

    def keys(self, text: str, pause: float) -> None:
        self.clock += pause
        for index, key in enumerate(text):
            if index:
                self.clock += TYPING
            os.write(self.fd, key.encode())
            self.settle(quiet=0.15)

    def close(self) -> None:
        os.kill(self.pid, 9)
        os.waitpid(self.pid, 0)
        os.close(self.fd)
        os.close(self.feed)


# --- Drawing -----------------------------------------------------------------------


WORDS = re.compile(r"\S+(?: \S+)*")  # runs of text with at most single spaces inside


def text_line(spans: list[Span], x: float, y: float) -> str:
    parts = []
    column = 0
    for text, colour, bold in spans:
        weight = ' font-weight="bold"' if bold else ""
        # Place each run of text by its column, so renderers that collapse
        # spaces still line everything up.
        for match in WORDS.finditer(text):
            parts.append(
                f'<text x="{x + (column + match.start()) * CHAR:.1f}" y="{y:.1f}" '
                f'fill="{colour}"{weight}>{html.escape(match.group(0))}</text>'
            )
        column += len(text)
    return "".join(parts)


def percent(when: float, cycle: float) -> float:
    return min(max(when / cycle * 100, 0.0), 100.0)


def picture(title: str, recorder: Recorder, hold: float = 6.0) -> str:
    versions = recorder.versions
    end = max(v.start for v in versions) + hold
    cycle = end + 1.0
    width = int(COLUMNS * CHAR + 40)
    height = int(TOP + SCREEN_ROWS * LINE + 18)

    rules = []
    body = []
    for index, version in enumerate(versions):
        start = percent(version.start, cycle)
        stop = percent(version.end, cycle) if version.end is not None else percent(end, cycle)
        frames = [f"0%,{max(start - 0.01, 0):.2f}%{{opacity:0}}", f"{start:.2f}%{{opacity:1}}"]
        frames.append(f"{max(stop - 0.01, start):.2f}%{{opacity:1}}")
        frames.append(f"{stop:.2f}%,100%{{opacity:0}}")
        rules.append(
            f"@keyframes v{index}{{{''.join(frames)}}}"
            f".v{index}{{animation:v{index} {cycle:.1f}s infinite;opacity:0}}"
        )
        y = TOP + 14 + version.row * LINE
        body.append(f'<g class="v{index}">{text_line(version.spans, 20, y)}</g>')

    # Scrolling: keep the newest row on screen, as a terminal does.
    times = sorted({v.start for v in versions})
    offsets = []
    for when in times:
        used = 1 + max(v.row for v in versions if v.start <= when)
        offsets.append((when, max(0, used - SCREEN_ROWS)))

    def shift(at: float, rows: int) -> str:
        return f"{percent(at, cycle):.2f}%{{transform:translateY({-rows * LINE:.1f}px)}}"

    frames = [shift(0, 0)]
    previous = 0
    for when, offset in offsets:
        if offset != previous:
            frames += [shift(when, previous), shift(when + 0.15, offset)]
            previous = offset
    frames.append(shift(cycle, previous))
    rules.append(
        f"@keyframes scroll{{{''.join(frames)}}}.scroll{{animation:scroll {cycle:.1f}s infinite}}"
    )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}"><style>{"".join(rules)}</style>'
        f'<defs><clipPath id="screen"><rect x="0" y="{TOP - 4}" width="{width}" '
        f'height="{height - TOP}"/></clipPath></defs>'
        f'<rect width="100%" height="100%" rx="10" fill="{BG}"/>'
        f'<circle cx="20" cy="20" r="6" fill="#ff5f57"/><circle cx="40" cy="20" r="6" '
        f'fill="#febc2e"/><circle cx="60" cy="20" r="6" fill="#28c840"/>'
        f'<text x="{width / 2:.0f}" y="24" fill="{DIM}" font-family="{SANS}" font-size="12" '
        f'text-anchor="middle">{html.escape(title)}</text>'
        f'<g clip-path="url(#screen)"><g class="scroll" font-family="{MONO}" font-size="13" '
        f'xml:space="preserve">{"".join(body)}</g></g></svg>\n'
    )


def command(text: str) -> list[Span]:
    return [("$ ", FAINT, False), (text, WHITE, True)]


def by_time(lines: list[str]) -> dict[int, str]:
    """Snapshot lines by their clock second within the minute (14:02:SS)."""
    return {int(json.loads(text)["time"] - START): text for text in lines}


def live(lines: dict[int, str]) -> Recorder:
    """Three snapshots in a row, each table appended below the last."""
    recorder = Recorder()
    shell = f"flowspool watch | opticflow -i {DEVICE} -"
    recorder.add(0, command(shell), 0.2)
    recorder.row = 1
    recorder.rows.append([])
    session = Session(recorder, ["-i", DEVICE, "-"])
    try:
        session.start(0.6)
        session.snapshot(lines[20], 0.8)
        session.snapshot(lines[30], 3.5)
        session.snapshot(lines[40], 4.0)
    finally:
        session.close()
    return recorder


def filters(lines: dict[int, str]) -> Recorder:
    """The f and a keys, and a table arriving while a prompt is open."""
    recorder = Recorder()
    recorder.add(0, command(f"flowspool watch | opticflow -i {DEVICE} -"), 0.2)
    recorder.row = 1
    recorder.rows.append([])
    session = Session(recorder, ["-i", DEVICE, "-"])
    try:
        session.start(0.6)
        session.snapshot(lines[40], 0.8)
        session.keys("f", 3.0)
        session.keys("netflix, dns", 0.6)
        session.keys("\r", 0.5)
        session.keys("a", 3.0)
        session.keys("15", 0.6)
        session.snapshot(lines[50], 0.6)  # arrives while the prompt is open
        session.keys("\r", 1.4)
    finally:
        session.close()
    return recorder


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    lines = by_time(snapshot_lines())
    pictures = {
        "live.svg": picture("opticflow: one table per snapshot", live(lines)),
        "filters.svg": picture("opticflow: f filter, a max age", filters(lines)),
    }
    for name, svg in pictures.items():
        (OUT / name).write_text(svg)
        print(f"wrote docs/screenshots/{name} ({len(svg)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
