"""Text for each table column, shared by the table and the filters."""

from __future__ import annotations

import time as _time

from opticflow.snapshot import Flow

# Column titles of the full layout, in order. PORT appears twice.
TITLES = (
    "AGE",
    "CLIENT IP",
    "PORT",
    "SERVER IP",
    "PORT",
    "L4",
    "APPLICATION",
    "UP",
    "DOWN",
    "TOTAL",
    "DOMAIN",
)

BYTE_UNITS = {
    "frame": "whole frames",
    "ip": "IP packets",
    "payload": "transport payload",
}


def human_bytes(count: int) -> str:
    """1536 -> '1.5 KB', as in flowreel."""
    value = float(count)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"  # pragma: no cover - the loop always returns


def age(seconds: float) -> str:
    """Whole seconds, or whole days past 99999: 30.7 -> '30', 132075369 -> '1528d'."""
    whole = int(max(0.0, seconds))
    return str(whole) if whole < 100000 else f"{whole // 86400}d"


def cells(flow: Flow) -> list[str]:
    """The text of every column of the full layout, for one flow."""
    return [
        age(flow.age),
        flow.client.ip,
        str(flow.client.port) if flow.client.port else "",
        flow.server.ip,
        str(flow.server.port) if flow.server.port else "",
        flow.transport.upper(),
        flow.app,
        human_bytes(flow.bytes_up),
        human_bytes(flow.bytes_down),
        human_bytes(flow.bytes_total),
        flow.domain,
    ]


def clock(timestamp: float, with_date: bool) -> str:
    """Local time of a snapshot: '14:03:20', or '2026-12-03 14:03:20'."""
    moment = _time.localtime(timestamp)
    return _time.strftime("%Y-%m-%d %H:%M:%S" if with_date else "%H:%M:%S", moment)


def day(timestamp: float) -> str:
    return _time.strftime("%Y-%m-%d", _time.localtime(timestamp))


def byte_unit(name: str) -> str:
    return BYTE_UNITS.get(name, name)


def seconds(value: float) -> str:
    """30.0 -> '30', 2.5 -> '2.5'."""
    return f"{value:g}"
