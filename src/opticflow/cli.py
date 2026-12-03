"""Command line: opticflow -i ADDRESS [-log NAME] [--interface IFACE] [--color] [SOURCE]."""

from __future__ import annotations

import argparse
import sys

from opticflow import __version__
from opticflow.filters import parse_address
from opticflow.sources import DEFAULT_SOCKET

DESCRIPTION = (
    "Watch one device's network flows live: a table per flow snapshot, appended "
    "below the last. Keys: f filter, a max age, c clear, ? help, q quit."
)
EPILOG = f"""\
sources:
  (none)        the engine's socket, {DEFAULT_SOCKET}
  PATH          a socket, a named pipe, or a file of snapshot lines
  -             standard input: flowspool watch | opticflow -i ADDRESS -

-log NAME writes NAME.txt (what is printed, without colour) and NAME.pcap
(every packet to or from the device, captured with dumpcap) until opticflow
exits. Neither file is ever overwritten.
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opticflow",
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-i",
        dest="address",
        metavar="ADDRESS",
        required=True,
        help="the device to show (required): its IPv4 or IPv6 address",
    )
    parser.add_argument(
        "-log",
        dest="log",
        metavar="NAME",
        help="write NAME.txt and NAME.pcap (that device's packets) until exit",
    )
    parser.add_argument(
        "--interface",
        metavar="IFACE",
        help="interface for the -log capture, when the snapshots name none",
    )
    parser.add_argument(
        "--color",
        choices=("auto", "always", "never"),
        default="auto",
        help="colour in a terminal unless NO_COLOR is set (default: auto)",
    )
    parser.add_argument("--version", action="version", version=f"opticflow {__version__}")
    parser.add_argument("source", nargs="?", metavar="SOURCE", help="where snapshots come from")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    try:
        address = parse_address(arguments.address)
    except ValueError as problem:
        parser.error(f"-i: {problem}")
    if arguments.log is not None and not arguments.log.strip():
        parser.error("-log: give a name, such as -log phone")
    if arguments.interface is not None and arguments.log is None:
        parser.error("--interface is only used with -log")

    from opticflow.app import Options, run

    return run(
        Options(
            address=address,
            source=arguments.source,
            log=arguments.log,
            interface=arguments.interface,
            color=arguments.color,
        )
    )


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
