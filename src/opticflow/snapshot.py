"""Reading flow snapshots: one JSON object per line, format "flowsnap" version 1.

The format is described in flowspool's SNAPSHOT-FORMAT.md. Only the format is
relied on, so any engine that writes it can be read. Unknown fields are
ignored. A line in a format or version this module does not read raises
``FormatError``, which ends the program; any other problem with a line raises
``SnapshotError``, and the line can be skipped.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

FORMAT = "flowsnap"
VERSION = 1


class FormatError(Exception):
    """The stream is not flowsnap version 1. Reading should stop."""


class SnapshotError(ValueError):
    """One line is damaged or incomplete. It can be skipped."""


@dataclass(frozen=True)
class Endpoint:
    ip: str
    port: int


@dataclass(frozen=True)
class Flow:
    id: str
    start: float
    age: float
    transport: str
    client: Endpoint
    server: Endpoint
    app: str
    domain: str
    bytes_up: int
    bytes_down: int
    ended: bool

    @property
    def bytes_total(self) -> int:
        return self.bytes_up + self.bytes_down


@dataclass(frozen=True)
class Source:
    engine: str
    engine_version: str
    labeler: str
    bytes: str
    interface: str | None


@dataclass(frozen=True)
class Snapshot:
    time: float
    interval: float
    source: Source
    flows: tuple[Flow, ...]
    dropped: int | None = None
    untracked: int | None = None


def _reject_constant(name: str) -> float:
    raise ValueError(f"{name} is not allowed")


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class _Fields:
    """Reads typed fields from one JSON object, naming the field in any error."""

    def __init__(self, data: dict, where: str) -> None:
        self.data = data
        self.where = where

    def _name(self, key: str) -> str:
        return f"{self.where}.{key}" if self.where else key

    def _get(self, key: str) -> object:
        if key not in self.data:
            raise SnapshotError(f"{self._name(key)} is missing")
        return self.data[key]

    def string(self, key: str) -> str:
        value = self._get(key)
        if not isinstance(value, str):
            raise SnapshotError(f"{self._name(key)} must be text")
        return value

    def number(self, key: str) -> float:
        value = self._get(key)
        if not _is_number(value):
            raise SnapshotError(f"{self._name(key)} must be a number")
        return float(value)

    def count(self, key: str) -> int:
        value = self._get(key)
        if not _is_integer(value) or value < 0:
            raise SnapshotError(f"{self._name(key)} must be a whole number of 0 or more")
        return value

    def boolean(self, key: str) -> bool:
        value = self._get(key)
        if not isinstance(value, bool):
            raise SnapshotError(f"{self._name(key)} must be true or false")
        return value

    def obj(self, key: str) -> _Fields:
        value = self._get(key)
        if not isinstance(value, dict):
            raise SnapshotError(f"{self._name(key)} must be an object")
        return _Fields(value, self._name(key))

    def optional_count(self, key: str) -> int | None:
        if key not in self.data:
            return None
        return self.count(key)


def _endpoint(fields: _Fields) -> Endpoint:
    ip = fields.string("ip")
    port = fields.count("port")
    if port > 65535:
        raise SnapshotError(f"{fields.where}.port must be 65535 or less")
    return Endpoint(ip=ip, port=port)


def _flow(fields: _Fields) -> Flow:
    return Flow(
        id=fields.string("id"),
        start=fields.number("start"),
        age=fields.number("age"),
        transport=fields.string("transport"),
        client=_endpoint(fields.obj("client")),
        server=_endpoint(fields.obj("server")),
        app=fields.string("app"),
        domain=fields.string("domain"),
        bytes_up=fields.count("bytes_up"),
        bytes_down=fields.count("bytes_down"),
        ended=fields.boolean("ended"),
    )


def check_format(data: dict) -> None:
    """Raise FormatError unless ``data`` says it is flowsnap version 1 or lower."""
    name = data.get("format")
    version = data.get("version")
    if name != FORMAT:
        shown = json.dumps(name) if name is not None else "missing"
        raise FormatError(
            f"this is not a flowsnap snapshot (format: {shown}); "
            f"opticflow reads {FORMAT} version {VERSION}"
        )
    if not _is_integer(version) or version < 1:
        raise FormatError(f"the snapshot version {json.dumps(version)} is not a version number")
    if version > VERSION:
        raise FormatError(
            f"this is {FORMAT} version {version}; opticflow reads {FORMAT} version {VERSION}. "
            "A newer opticflow may read it."
        )


def decode(line: bytes | str) -> dict:
    """Turn one line into a JSON object, or raise SnapshotError."""
    if isinstance(line, bytes):
        try:
            line = line.decode("utf-8")
        except UnicodeDecodeError as error:
            raise SnapshotError(f"the line is not UTF-8 text ({error.reason})") from None
    try:
        data = json.loads(line, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as error:
        raise SnapshotError(f"the line is not valid JSON ({error})") from None
    if not isinstance(data, dict):
        raise SnapshotError("the line is not a JSON object")
    return data


def parse(line: bytes | str) -> Snapshot:
    """Read one snapshot line. Raises FormatError or SnapshotError."""
    data = decode(line)
    check_format(data)
    fields = _Fields(data, "")
    source = fields.obj("source")
    flows_value = fields._get("flows")
    if not isinstance(flows_value, list):
        raise SnapshotError("flows must be a list")
    flows = []
    for index, item in enumerate(flows_value):
        if not isinstance(item, dict):
            raise SnapshotError(f"flows[{index}] must be an object")
        flows.append(_flow(_Fields(item, f"flows[{index}]")))
    stats_value = data.get("stats")
    dropped = untracked = None
    if stats_value is not None:
        if not isinstance(stats_value, dict):
            raise SnapshotError("stats must be an object")
        stats = _Fields(stats_value, "stats")
        dropped = stats.optional_count("dropped")
        untracked = stats.optional_count("untracked")
    interface = source.data.get("interface")
    if interface is not None and not isinstance(interface, str):
        raise SnapshotError("source.interface must be text")
    return Snapshot(
        time=fields.number("time"),
        interval=fields.number("interval"),
        source=Source(
            engine=source.string("engine"),
            engine_version=source.string("engine_version"),
            labeler=source.string("labeler"),
            bytes=source.string("bytes"),
            interface=interface or None,
        ),
        flows=tuple(flows),
        dropped=dropped,
        untracked=untracked,
    )
