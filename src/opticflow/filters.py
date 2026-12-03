"""Which flows are shown: the device, then the two filters set with keys."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass

from opticflow.formatting import cells, seconds
from opticflow.snapshot import Flow

Address = ipaddress.IPv4Address | ipaddress.IPv6Address


def parse_address(text: str) -> Address:
    """The device address given with -i. Raises ValueError with a readable message."""
    try:
        return ipaddress.ip_address(text.strip())
    except ValueError:
        raise ValueError(f"{text!r} is not an IPv4 or IPv6 address") from None


def _same(address: Address, text: str) -> bool:
    try:
        return ipaddress.ip_address(text) == address
    except ValueError:
        return False


def involves(flow: Flow, address: Address) -> bool:
    """True if the device is the flow's client or server."""
    return _same(address, flow.client.ip) or _same(address, flow.server.ip)


def parse_terms(text: str) -> tuple[str, ...]:
    """'google.com, UDP,, tls ' -> ('google.com', 'udp', 'tls')."""
    return tuple(term.strip().lower() for term in text.split(",") if term.strip())


def parse_age(text: str) -> float | None:
    """'30' -> 30.0, '' -> None (no limit). Raises ValueError for anything else."""
    text = text.strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{text!r} is not a number of seconds") from None
    if value != value or value < 0 or value == float("inf"):
        raise ValueError(f"{text!r} is not a number of seconds of 0 or more")
    return value


@dataclass(frozen=True)
class Filters:
    """The f and a filters. Both must pass; either may be unset."""

    terms: tuple[str, ...] = ()
    max_age: float | None = None

    @property
    def active(self) -> bool:
        return bool(self.terms) or self.max_age is not None

    def passes(self, flow: Flow) -> bool:
        if self.max_age is not None and flow.age > self.max_age:
            return False
        if self.terms:
            text = "\n".join(cells(flow)).lower()
            return any(term.lower() in text for term in self.terms)
        return True

    def describe(self, unicode: bool = True) -> str:
        """'filter: tls, udp · age ≤ 600 s', or '' when nothing is set."""
        parts = []
        if self.terms:
            parts.append("filter: " + ", ".join(self.terms))
        if self.max_age is not None:
            parts.append(f"age {'≤' if unicode else '<='} {seconds(self.max_age)} s")
        return (" · " if unicode else " - ").join(parts)

    def terms_text(self) -> str:
        return ", ".join(self.terms)

    def age_text(self) -> str:
        return "" if self.max_age is None else seconds(self.max_age)
