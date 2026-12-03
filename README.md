# opticflow

[![CI](https://github.com/FSayedio/opticflow/actions/workflows/ci.yml/badge.svg)](https://github.com/FSayedio/opticflow/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/FSayedio/opticflow/blob/main/LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)

**Watch one device's network flows live in your terminal: a table every 10
seconds, appended below the last, with an optional capture of just that
device.**

![opticflow printing one table per snapshot](https://raw.githubusercontent.com/FSayedio/opticflow/main/docs/screenshots/live.svg)

```text
 phone ─Wi-Fi─ test router ─▶ flowspool VM (gateway mode)
                                 │ snapshots every 10 s
                                 ▼
                     opticflow -i 10.42.0.123 -log phone
                        │                   │
                        ▼                   ▼
              screen + phone.txt       phone.pcap
              (filtered tables)        (all of that device's packets)
```

Companion to [flowspool](https://github.com/FSayedio/flowspool) (the engine)
and [flowreel](https://github.com/FSayedio/flowreel) (replays captures).

## What it does

| ✓ Does | ✗ Does not |
| --- | --- |
| show one device's flows, newest first | change, block or slow traffic |
| filter them with two keys | label traffic itself (the engine does) |
| save the view as text, the device's packets as pcap | show several devices at once |
| read any engine that writes the [flowsnap format](https://github.com/FSayedio/flowspool/blob/main/SNAPSHOT-FORMAT.md) | need root |

## Which engines it works with

| Engine | Works? |
| --- | --- |
| [flowspool](https://github.com/FSayedio/flowspool) (labels from nDPI) | ✓ the default, tested |
| any other program that writes flowsnap v1 lines | ✓ opticflow reads only the format |
| other nDPI-based tools (ntopng, nDPId, ndpiReader) | ✗ not directly: each writes its own format, not flowsnap |

opticflow never uses nDPI itself, and it doesn't care which library labelled
the traffic. Any engine, built on nDPI or not, works once it writes flowsnap
lines. Another nDPI-based tool needs a small converter to flowsnap first. At
the moment flowspool is the only engine that writes the format.

## What you need

| For | You need |
| --- | --- |
| opticflow | Python 3.10+, nothing else |
| snapshots | flowspool in gateway mode, a device on the test router |
| `-log` | dumpcap via flowspool's `sudo scripts/setup.sh --capture-user "$USER"`, then log in again |

> **Why gateway mode:** there flowspool watches the router side, where each
> device has its own address (10.42.0.100–199 by default). On the uplink every
> device shares the VM's address.

## Install

In the flowspool VM (`limactl shell flowspool`):

```bash
pipx install opticflow
```

Without pipx:

```bash
python3 -m venv ~/.opticflow && ~/.opticflow/bin/pip install opticflow
```

The latest code from GitHub: `pipx install git+https://github.com/FSayedio/opticflow.git`.

(Plain `pip` is refused on Debian: its Python is externally managed, PEP 668.)

## Quick start

```bash
flowspool status                        # engine running?
opticflow -i 10.42.0.123                # the device's flows
opticflow -i 10.42.0.123 -log phone     # + phone.txt and phone.pcap
```

- Device address: the IP address in the phone's Wi-Fi details, or its line in
  `/run/flowspool-gateway/leases`.

## Keys

![Filtering with f and a](https://raw.githubusercontent.com/FSayedio/opticflow/main/docs/screenshots/filters.svg)

| Key | Does |
| --- | --- |
| `f` | filter: `udp`, `example.com, quic`, `203.0.113.`: any of them, in any column |
| `a` | max age in seconds |
| `c` | clear both filters |
| `?` | help |
| `q` | quit |

- Empty input clears that filter, and the latest table is printed again at once.
- A table that arrives while you type is printed above the prompt; the prompt stays.

## Options

```text
opticflow -i ADDRESS [-log NAME] [--interface IFACE] [--color auto|always|never] [SOURCE]
```

| Option | Effect |
| --- | --- |
| `-i ADDRESS` | device to show (required), IPv4 or IPv6 |
| `-log NAME` | write `NAME.txt` and `NAME.pcap` until exit |
| `--interface IFACE` | capture interface when the snapshot names none |
| `--color` | colour in a terminal unless `NO_COLOR` (default `auto`) |
| `SOURCE` | see below |

## Sources

| SOURCE | Reads |
| --- | --- |
| *(none)* | `/run/flowspool/snapshots.sock` (reconnects if the engine restarts) |
| socket path | that socket |
| `-` | stdin: `flowspool watch \| opticflow -i 10.42.0.123 -` (keys still work) |
| named pipe | until the writer closes it |
| file | from line 1, then follows like `tail -f` |

Piped to a file or program: plain tables, no colour, no keys.

## Reading the table

```text
╭─ 14:03:20 · 192.0.2.10 · 5 of 9 flows · 1 new · 2 ended ─────────────────────────────────────────────────────────────╮
 filter: tls, udp · age ≤ 600 s
   AGE │ CLIENT IP        PORT │ SERVER IP        PORT │ L4     APPLICATION     │        UP      DOWN │ DOMAIN
 ──────┼───────────────────────┼───────────────────────┼────────────────────────┼─────────────────────┼─────────────────
×    2 │ 192.0.2.10      51000 │ 192.0.2.1          53 │ UDP    DNS             │      80 B     200 B │ video.example
     4 │ 192.0.2.10      50444 │ 198.51.100.20     443 │ UDP    QUIC.YouTube    │   40.0 KB    2.8 MB │ rr4.video.examp~
```

| Mark | Means |
| --- | --- |
| `×` + dim | flow ended in this interval |
| red line | engine dropped packets: counts too low |

| Window width | Columns |
| --- | --- |
| wide enough (about 130+) | AGE · CLIENT IP PORT · SERVER IP PORT · L4 APPLICATION · UP DOWN TOTAL · DOMAIN |
| narrower | TOTAL, then L4 hidden |
| narrower still | lines cut at the edge, with a hint to widen the window |

The byte unit depends on the engine (flowspool: whole frames) and is shown in
the start line.

## Saving with `-log`

| File | Holds | Follows filters? |
| --- | --- | --- |
| `NAME.txt` | everything printed, no colour, full-width tables | ✓ |
| `NAME.pcap` | **every packet to or from the device, nothing else** | ✗ |

- Never overwrites; both files are readable only by you.
- Captured with dumpcap, filter `host ADDRESS`, on the engine's interface
  (`lima0`); opticflow never runs as root.
- If the capture can't start, opticflow says why and exits before printing
  anything. It always stops the capture cleanly, Ctrl-C included.
- Open with Wireshark or `tcpdump -r NAME.pcap`.

| Not in the capture | Why |
| --- | --- |
| first table's traffic | capture starts after it |
| device's first address request | it has no address yet |
| IPv6 from another device address (link-local) | filter is one address |
| device-to-device traffic on the router | never reaches the VM |

## Status and limitations

- v0.1.0 · tried on Debian 13 arm64 with flowspool gateway mode and a phone on
  the test router · CI on Linux and macOS, Python 3.10 and 3.13
- one device per run (run two copies for two)
- a lease renewal can change the address; opticflow warns when flows stop
- the snapshot format is a draft (version 1)
- no native Windows (`/dev/tty`, cbreak); use WSL

## Traffic and privacy

- Snapshots and captures hold personal data: only watch devices and networks
  you own or may watch.
- No real traffic here: tests use documentation addresses and `.example`
  names only.
- The pictures above are drawn from nDPI's public sample captures, not anyone's
  own traffic ([scripts/make_screenshots.py](https://github.com/FSayedio/opticflow/blob/main/scripts/make_screenshots.py)).
- Don't attach captures or logs to issues.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
```

Tested without an engine or VM: fake engine on a temp socket, fake dumpcap, and
tests driving the real program through a pseudo-terminal.
[DECISIONS.md](https://github.com/FSayedio/opticflow/blob/main/DECISIONS.md) has the details.

## License

[MIT](https://github.com/FSayedio/opticflow/blob/main/LICENSE), copyright 2026 Farhan Sayed.
