# Decisions

Each decision, why, and a public source for any fact it relies on.

> **Status:** design approved and built 2026-12-03; tried in the VM with a
> phone on the test router the same day. Repository public from 2026-12-03.

## At a glance

```text
                     ┌────────────┐   ┌──────────────┐   ┌───────────────────┐
 engine ──snapshot──▶│ -i device  │──▶│ f and a keys │──▶│ screen + NAME.txt │
 (socket/pipe/file)  │ (required) │   │ (filters)    │   │ (what is shown)   │
                     └────────────┘   └──────────────┘   └───────────────────┘

 lima0 ──packets──▶ dumpcap -f "host DEVICE" ──pipe──▶ opticflow ──▶ NAME.pcap
                    (only with -log)                               (whole device)
```

| Topic | Decision |
| --- | --- |
| Name | `opticflow` |
| Who | one device per run, `-i ADDRESS` required |
| Screen | one table per snapshot, appended, newest flow first |
| Filters | `f` any of, `a` max age, both must pass, `c` clears |
| Capture | `-log NAME`: device-only `NAME.pcap` + `NAME.txt` |
| Runtime | Python 3.10+, standard library only |

---

## 2026-12-03 · Name: opticflow

| Name | PyPI | Result |
| --- | --- | --- |
| flowlens, flowview, flowwatch, tailflow, flowvisor | taken | ✗ |
| **opticflow** | free (also `optic-flow`, `optic_flow`) | ✓ |

- Same name for the command, PyPI package and repository `FSayedio/opticflow` (free).
- Cost: "optic flow" is a vision-science term, so web searches find other things.
- Source: `https://pypi.org/pypi/<name>/json` (404 = free), GitHub search, 2026-12-03.

## 2026-12-03 · One device, appended tables

```bash
opticflow -i 192.0.2.10
```

What it does:

- Shows one device's flows, and captures only that device's packets.
- Appends a table for every snapshot, in the terminal's normal scrollback.
- Filters what is shown.
- Shows what the engine reports.

- **Why one device:** the point is to watch one device on the test router; a
  whole-interface capture would include the VM and every other device.
- **Why appended:** history stays in the scrollback, searchable and copyable, as
  in flowreel's `feed`.

## 2026-12-03 · Gateway mode makes a device visible

| Interface | Device seen as | `-i` useful? |
| --- | --- | --- |
| `lima0` (router side) | its own address, 10.42.0.100–199 by default | ✓ |
| `eth0` (uplink) | the VM's address, after translation | ✗ |

- opticflow does not read flowspool's config or leases, so it cannot check an
  address; it warns instead (see "Matching the device").
- Source: flowspool README and DECISIONS.md, "Gateway mode".

## 2026-12-03 · Only the snapshot format

| Input | Result |
| --- | --- |
| `format` ≠ `"flowsnap"` or `version` > 1 | **stop**: `this is format "X" version N; opticflow reads flowsnap version 1` |
| first line not a JSON object | **stop**: not a snapshot stream |
| later line: bad JSON, missing or wrong-typed field | skip, one-line warning naming the field |
| line over 64 MiB (format asks ≥ 16 MiB) | skip, warning, resume after its end |
| unknown field | ignore |

- No code from flowspool or flowreel.
- `id` is text; order is `start` newest first, then `id` as text.
- `transport` shown as written, in capitals: `TCP`, `ICMPV6`, `IP:2`.
- Optional fields used: `stats.dropped`, `stats.untracked` (notes in the header).
- Source: `SNAPSHOT-FORMAT.md` (draft, 2026-12-03),
  https://github.com/FSayedio/flowspool.

## 2026-12-03 · Sources

```text
opticflow -i ADDRESS [SOURCE]
```

| SOURCE | Read as | When it ends |
| --- | --- | --- |
| *(none)* | `/run/flowspool/snapshots.sock` | reconnect every 2 s, with a notice |
| socket path | that socket | reconnect every 2 s, with a notice |
| `-` | standard input (`flowspool watch \| opticflow -i … -`) | exit 0 |
| file | from line 1, then follow like `tail -f` | keeps waiting |
| named pipe | waits for a writer, then reads | exit 0 when the writer closes |

- File from the start (not the end, as the format suggests): a file is usually
  a recording or test data.
- No snapshot for 3 intervals → notice (the format has no keep-alive).

## 2026-12-03 · Matching the device

| Case | Behaviour |
| --- | --- |
| `-i` missing or not an address | usage message, exit 1 |
| IPv4 or IPv6 | both; compared as addresses (`2001:DB8::A` = `2001:db8::a`) |
| first snapshot has no flow for it | "waiting for flows from …" |
| 3 empty snapshots after flows | warn once: quiet or new address (lease renewal) |

- Source: Python `ipaddress`, https://docs.python.org/3/library/ipaddress.html.

## 2026-12-03 · Filters

| Key | Asks for | Shows | Empty input |
| --- | --- | --- | --- |
| `f` | `google.com, udp, tls` | flows where **any** value appears in **any** column, ignoring case | clears `f` |
| `a` | `30` (decimals OK) | flows with `age` ≤ 30 s | clears `a` |
| `c` | — | clears both | — |

```text
shown = device match  AND  f (any value)  AND  a (age ≤ N)
```

- "Any column" = all columns of the full layout, even ones hidden on a narrow
  terminal, so results never depend on width. Bytes match as shown (`2.8 MB`).
- Values trimmed, empties dropped; plain text, not patterns.
- Bad age input → message, filter unchanged.
- New filter → latest snapshot printed again at once, marked `again, with new filters`.
- `c` never clears the device.

## 2026-12-03 · Table layout

```text
╭─ 14:03:20 · 192.0.2.10 · 5 of 9 flows · 1 new · 2 ended ──────────╮   ← time · device · shown of total · new · ended
 filter: tls, udp · age ≤ 600 s                                         ← only when a filter is set
 2 packets dropped by the capture: counts too low                       ← only when stats say so
```

| Element | Rule |
| --- | --- |
| Columns, groups, colours | as flowreel's `feed` |
| Spacing | one blank line between tables |
| Time | local `HH:MM:SS`; date on the first table and when it changes |
| Ended flow | dimmed **and** `×` at row start (`x` without UTF-8) (approved) |
| Widths | per table; minimums: address 15, port 5, AGE 5, L4 6, bytes 9 |
| APPLICATION | its longest label, 11–24 |
| DOMAIN | the rest; long values cut with `~` |
| Wrapping | never; over-wide lines cut at the edge with `~` (see below) |

### Narrowing: flowreel's columns, never a different layout

| Window | Columns | Needs (sample rows) |
| --- | --- | --- |
| wide | AGE · CLIENT IP PORT · SERVER IP PORT · L4 APP · UP DOWN TOTAL · DOMAIN | ~133 |
| narrower | ~~TOTAL~~ | ~123 |
| narrower still | ~~TOTAL~~ ~~L4~~ | ~116 |
| below that | same, lines cut at the edge with `~` + hint (once): `widen the window to 133 columns to see every column` | any |

- Why: flowreel never fits every column in 80 either. Its `feed` only squeezes
  APPLICATION and DOMAIN and lets the terminal wrap; its `replay` hides TOTAL,
  DOMAIN and L4. A wider window is the answer, as in flowreel. Hiding TOTAL then
  L4 follows the replay; cutting instead of wrapping keeps rows one line each.
- Approved 2026-12-03, in place of a narrow "device layout" that dropped the
  device's address and showed only the other side.
- `NAME.txt` always has every column.
- Source: flowreel `src/flowreel/feed.py` (`FeedTable`) and `src/flowreel/tui.py`
  (`_columns`).

**80 columns (TOTAL and L4 hidden, cut):**

```text
╭─ 14:03:20 · 192.0.2.10 · 5 of 9 flows · 1 new · 2 ended ────────────────────╮
 filter: tls, udp · age ≤ 600 s
 widen the window to 133 columns to see every column
   AGE │ CLIENT IP        PORT │ SERVER IP        PORT │ APPLICATION        │  ~
 ──────┼───────────────────────┼───────────────────────┼────────────────────┼──~
×    2 │ 192.0.2.10      51000 │ 192.0.2.1          53 │ DNS                │  ~
     4 │ 192.0.2.10      50444 │ 198.51.100.20     443 │ QUIC.YouTube       │  ~
    37 │ 192.0.2.10      51001 │ 203.0.113.5       443 │ TLS.GoogleServices │  ~
×   61 │ 203.0.113.9     52100 │ 192.0.2.10       8009 │                    │  ~
   312 │ 192.0.2.10            │ 198.51.100.7          │ ICMP               │  ~
```

**120 columns (TOTAL hidden):**

```text
╭─ 14:03:20 · 192.0.2.10 · 5 of 9 flows · 1 new · 2 ended ─────────────────────────────────────────────────────────────╮
 filter: tls, udp · age ≤ 600 s
   AGE │ CLIENT IP        PORT │ SERVER IP        PORT │ L4     APPLICATION     │        UP      DOWN │ DOMAIN
 ──────┼───────────────────────┼───────────────────────┼────────────────────────┼─────────────────────┼─────────────────
×    2 │ 192.0.2.10      51000 │ 192.0.2.1          53 │ UDP    DNS             │      80 B     200 B │ video.example
     4 │ 192.0.2.10      50444 │ 198.51.100.20     443 │ UDP    QUIC.YouTube    │   40.0 KB    2.8 MB │ rr4.video.examp~
    37 │ 192.0.2.10      51001 │ 203.0.113.5       443 │ TCP    TLS.GoogleServ~ │    2.9 KB   39.1 KB │ accounts.mail.e~
×   61 │ 203.0.113.9     52100 │ 192.0.2.10       8009 │ TCP                    │     900 B    1.2 KB │
   312 │ 192.0.2.10            │ 198.51.100.7          │ ICMP   ICMP            │      84 B      84 B │
```

**Full width (150 columns):**

```text
   AGE │ CLIENT IP        PORT │ SERVER IP        PORT │ L4     APPLICATION        │        UP      DOWN     TOTAL │ DOMAIN
 ──────┼───────────────────────┼───────────────────────┼───────────────────────────┼───────────────────────────────┼─────────────────────
     4 │ 192.0.2.10      50444 │ 198.51.100.20     443 │ UDP    QUIC.YouTube       │   40.0 KB    2.8 MB    2.8 MB │ rr4.video.example
    37 │ 192.0.2.10      51001 │ 203.0.113.5       443 │ TCP    TLS.GoogleServices │    2.9 KB   39.1 KB   42.0 KB │ accounts.mail.example
```

### Colour and plain text

| Output | Colour | Layout | Keys |
| --- | --- | --- | --- |
| terminal | yes, unless `NO_COLOR` set | fits the width | yes |
| terminal, `--color never` | no | fits the width | yes |
| pipe or file | no (`--color always` forces it) | full, no width limit | no |
| non-UTF-8 | — | ASCII `\| - + x` | — |

- Colours (flowreel's): dim rules · blue header · bold titles · green app ·
  yellow bytes · red notes · dim ended rows.
- Source: https://no-color.org/.

## 2026-12-03 · Keys and prompt, no full-screen library

| Key | Action |
| --- | --- |
| `f` | filter prompt |
| `a` | age prompt |
| `c` | clear both filters |
| `?` | help |
| `q` / Ctrl-C | quit |

**In a prompt:** starts with the current value · type · Backspace · Ctrl-U clears · Enter applies · Esc cancels ·
arrow keys ignored · UTF-8 decoded · long input shows its end only.

**A table arrives while typing:**

```text
 before                      after
 ───────────────────────     ──────────────────────────────
 …previous table…            …previous table…
 filter: tls, ud_            ╭─ 14:03:30 · … (new table) ─╮
                             …rows…
                             filter: tls, ud_      ← redrawn, nothing lost
```

(erase line: `\r` + `ESC [ 2 K`, print table, redraw prompt)

| Concern | Decision |
| --- | --- |
| where keys come from | stdin if it is a terminal, else `/dev/tty`; none → say so once |
| key mode | cbreak (`tty.setcbreak`): no echo, one key at a time, Ctrl-C still works (`ISIG` kept) |
| waiting | `select.select()` on source + terminal |
| restoring | on every exit (q, Ctrl-C, SIGTERM, SIGHUP, errors); Ctrl-Z restores, resume re-applies |
| status lines | "waiting…", "reconnecting…" use the same erase/redraw; never logged |
| width change | from the next table |

**Why `select()` — measured on macOS 27.0.1, Python 3.13:**

| Call on `/dev/tty` | macOS | Linux |
| --- | --- | --- |
| kqueue (Python's default selector) | ✗ `Invalid argument` | n/a |
| `poll()` | ✗ `POLLNVAL` | ✓ |
| `select()` | ✓ | ✓ |

- The format's "`select()` or `poll()`" advice is half right on macOS; flowspool's
  document is not changed by this project.
- Sources: Python `tty`, `select`; termios(3) `ISIG`; macOS poll(2) BUGS ("does
  not support devices"); ECMA-48 Erase in Line.
  https://docs.python.org/3/library/tty.html ·
  https://docs.python.org/3/library/select.html ·
  https://man7.org/linux/man-pages/man3/termios.3.html ·
  https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man2/poll.2.html ·
  https://ecma-international.org/publications-and-standards/standards/ecma-48/

## 2026-12-03 · `-log NAME`

| File | Holds | Follows filters? |
| --- | --- | --- |
| `NAME.txt` | every printed line, no colour codes, tables at full width (approved 2026-12-03) | ✓ |
| `NAME.pcap` | every packet to or from the device, nothing else | ✗ |

```text
dumpcap -q -i IFACE -f "host ADDRESS" -F pcap -w -
```

### Lifecycle

```text
check names free ─▶ first snapshot ─▶ check IFACE ─▶ create files ─▶ start dumpcap
                                                     O_EXCL, 0600         │
                     ┌──────────── 24-byte header within 3 s, still running? ┘
                     ├─ yes ─▶ print tables … ─▶ exit: SIGTERM ─(5 s)─▶ SIGKILL
                     │                                 drain pipe, sync, summary
                     └─ no ──▶ show dumpcap's error, delete empty files, exit 1
```

### Why each choice — measured in the VM (Debian 13, dumpcap 4.4.19)

| Choice | Because |
| --- | --- |
| dumpcap | `wireshark` group, `cap_net_admin,cap_net_raw=eip`, mode 0754 → never root |
| opticflow creates the file | dumpcap silently overwrites existing files |
| `-w -` through a pipe | if opticflow is killed, dumpcap dies by SIGPIPE at its next write |
| not the parent-death signal | Linux clears it for programs with file capabilities |
| header = started | `Capturing on 'nosuch0'` is printed even for a missing interface; a good start writes 24 bytes at once, a bad one writes nothing and exits 1 |
| own session | Ctrl-C reaches opticflow only; it stops dumpcap in order |
| SIGTERM | SIGTERM and SIGINT both close the file properly, exit 0 |

### Interface checks

| IFACE | Accepted? |
| --- | --- |
| `source.interface` or `--interface` | required, one of them |
| letters, digits, `. _ - :`, exists (`socket.if_nameindex()`) | ✓ |
| `-` (stdin), all digits (index), `rpcap://…`, `TCP@host:port` | ✗ dumpcap gives these special meanings |

### Not in the capture (README says so)

- the first table's traffic (capture starts after it)
- the device's first address request (no address yet)
- IPv6 from another address of the device, e.g. link-local
- traffic between two devices on the router
- on a quiet interface, the SIGPIPE stop waits for the next device packet

### Errors while running

| Problem | Behaviour |
| --- | --- |
| dumpcap missing / not allowed | message: run flowspool `setup.sh --capture-user`, log in again |
| dumpcap exits early, disk full | red notice, tables and text log go on, exit 1 at the end |

- Sources: dumpcap(1) (`-w`: "Use "-" for stdout"),
  https://www.wireshark.org/docs/man-pages/dumpcap.html ·
  pcap-filter(7) `host`, https://www.tcpdump.org/manpages/pcap-filter.7.html ·
  prctl(2) `PR_SET_PDEATHSIG`, https://man7.org/linux/man-pages/man2/prctl.2.html ·
  pipe(7), https://man7.org/linux/man-pages/man7/pipe.7.html ·
  open(2) `O_EXCL`, https://man7.org/linux/man-pages/man2/open.2.html ·
  flowspool DECISIONS.md, "Viewers capture with dumpcap".

## 2026-12-03 · Start, messages, exit status

```text
1 args ok? ─▶ 2 first snapshot ─▶ 3 capture ok? (with -log) ─▶ 4 start line ─▶ tables
     ✗ exit 1        ("waiting…")          ✗ exit 1, nothing printed
```

- Start line: version · device · source · engine + labeler · byte unit ·
  (log files, interface, filter). Printed again if `source` changes.

| Exit | Status |
| --- | --- |
| `q`, end of stdin or pipe | 0 |
| Ctrl-C | 130 (as flowreel; approved) |
| SIGTERM, SIGHUP | 143, 129 (128 + signal; the capture is still stopped cleanly) |
| error, or the capture failed while running | 1 (stderr, and the text log) |

## 2026-12-03 · Standard library, Python 3.10+

| Item | Choice |
| --- | --- |
| Runtime deps | none |
| Dev | pytest, ruff |
| Packaging, ruff rules, CI matrix | as flowreel (Linux + macOS × Python 3.10, 3.13) |
| VM install | venv or `pipx`, not system `pip` (Debian's Python is externally managed) |

- Source: PEP 668, https://peps.python.org/pep-0668/.

## 2026-12-03 · Parts

| Module | Does | Needs |
| --- | --- | --- |
| `snapshot.py` | parse and check a line | nothing |
| `formatting.py` | column text (bytes, age, time) | nothing |
| `filters.py` | device, `f`, `a` | nothing |
| `table.py` | text at a width, colour/ASCII | nothing |
| `prompt.py` | line editor: bytes → events | nothing |
| `sources.py` | socket, stdin, file; reconnect | sockets, files |
| `capture.py` | `NAME.txt`/`NAME.pcap` files; dumpcap start/check/stop, pipe copy | a child process |
| `terminal.py` | cbreak, `/dev/tty`, signals, redraw | a terminal |
| `app.py`, `cli.py` | `select()` loop, options | all |

- Why: logic and layout tested headless; one test drives the real program, as in flowreel.

## 2026-12-03 · Testing without an engine or VM

| Area | How |
| --- | --- |
| Test data | hand-written lines, RFC 5737 / RFC 3849 addresses, `.example` names; device `192.0.2.10` |
| Format | each required field missing, wrong types, unknown fields, format/version, bad first line, bad middle line, over-long line |
| Filters | IPv4/IPv6 match either side, `f` any-of/case/commas/hidden columns, `a` decimals/refusals, combined, `c` |
| Layout | exact text at 80, 116, 123, 133 and no width; cut lines + widen hint; colour on/off; ASCII; ended; IPv6; empty; notes |
| Prompt | typing, Backspace, Ctrl-U, Esc, Enter, arrow sequences, split UTF-8 |
| Sources | fake engine on a temp UNIX socket (latest on connect, close, return); stdin EOF; growing file |
| Capture | fake `dumpcap` (`tests/fake_dumpcap.py`, chosen with the `OPTICFLOW_DUMPCAP` variable): good start, missing interface, no header, early exit, ignores SIGTERM; checks args, no overwrite, cleanup, bad names, no leftover process |
| Real program | `pty.fork()`, snapshots on stdin, keys from the pty (below) |
| CI | `ruff check`, `ruff format --check`, pytest — Linux + macOS × 3.10, 3.13 |

**Pseudo-terminal test:**

```text
type  f "udp" ⏎  → table again, UDP only, filter line shown
      a "30"  ⏎  → only flows ≤ 30 s
      c          → all flows
      q          → exit 0
again with -log + fake dumpcap:
      NAME.txt has no escape codes · NAME.pcap starts with the header · Ctrl-C stops the capture
```

**By hand in the VM:**

| Date | Check | Result |
| --- | --- | --- |
| 2026-12-03 | live socket, real dumpcap on `lima0`, an unused documentation address | starts and stops cleanly; the pcap holds only its 24-byte header; existing files refused |
| 2026-12-03 | the owner's phone on the test router, keys and `-log` | reported working ("it works clean"); the phone's address and traffic stay out of the repository |

**Found while drawing the screenshots:** without `-log`, the "waiting for the
first snapshot" line was drawn again below every table (with `-log` the capture
start cleared it). Fixed; a pseudo-terminal test checks the line appears once.

- Sources: RFC 5737 https://www.rfc-editor.org/rfc/rfc5737 ·
  RFC 3849 https://www.rfc-editor.org/rfc/rfc3849 ·
  RFC 2606 https://www.rfc-editor.org/rfc/rfc2606

## 2026-12-03 · No real traffic in the repository

| Ignored by git from the first commit | Tracked |
| --- | --- |
| `*.pcap`, `*.pcapng`, `*.txt` logs, snapshot recordings | hand-written test lines only |

- Why: traffic contains personal data. Source: RFC 5737, RFC 3849, RFC 2606.

## 2026-12-03 · Animated screenshots from public samples

```text
nDPI 6.0 sample pcaps ──sha256──▶ merged timeline ──flowspool-probe -r──▶ flowsnap lines
  (downloaded to a temp folder,      (as flowspool's      (192.168.1.7 → 10.42.0.123,
   never stored here)                 screenshots)         192.168.1.1 → 10.42.0.1)
                                                                  │
            docs/screenshots/*.svg ◀──recorded output◀── real opticflow in a pty
```

| Choice | Why |
| --- | --- |
| nDPI's public sample captures, not the owner's phone | no real traffic in git (rule above); the phone's run would publish its addresses and the domains it visited |
| the netflix.pcap host as the device | 3 → 14 → 26 → 44 flows over four snapshots, with ended flows, DNS and several applications: fits a window |
| addresses moved into flowspool's lab range | the pictures match the README's setup; only those two addresses change |
| the real program in a pseudo-terminal, output recorded | the pictures show what opticflow really prints, colours included; only the window and `$` line are drawn |
| animated SVG (CSS keyframes), flowreel's colours and fonts | sharp at any size, small, renders on GitHub, same look as the sibling projects |
| `scripts/make_screenshots.py`, run in the VM | needs flowspool's probe; anyone can redraw them |

- Sources: nDPI sample captures https://github.com/ntop/nDPI/tree/6.0/tests/cfgs/default/pcap ·
  flowspool's screenshot script https://github.com/FSayedio/flowspool/blob/main/scripts/make_screenshots.py

## 2026-12-03 · Which engines: the claim in the README

| Claim | True? |
| --- | --- |
| works with any engine that writes flowsnap v1, nDPI-based or not | ✓ opticflow reads only the format, checks its name and version, ignores unknown fields |
| works with any nDPI-based tool | ✗ ntopng, nDPId and ndpiReader each write their own output, not flowsnap; they need a converter |
| works with flowspool | ✓ tested in the VM |

- Wording: the README says "any engine that writes the flowsnap format" and
  names the nDPI-based tools it does not read directly, so no one expects more
  than it does.
- Sources: SNAPSHOT-FORMAT.md https://github.com/FSayedio/flowspool/blob/main/SNAPSHOT-FORMAT.md ·
  nDPId https://github.com/utoni/nDPId · ntopng https://github.com/ntop/ntopng ·
  ndpiReader https://github.com/ntop/nDPI/tree/dev/example

## 2026-12-03 · Releases on PyPI, as flowreel

```text
git tag v0.1.0 ─push─▶ release.yml: tag = __version__? ─▶ README links pinned to the tag
                        ─▶ build + twine check --strict ─▶ tests on the built wheel
                        ─▶ PyPI trusted publishing (environment "pypi")
```

| Choice | Why |
| --- | --- |
| trusted publishing, no API token | GitHub gives the job a short-lived identity for one upload; nothing secret is stored |
| tag must equal `__version__` | a tag can't publish a different version by mistake |
| README links absolute, pinned to the tag in the packaged copy | relative links break on PyPI; each release's page keeps its own pictures |
| tests run on the built wheel | proves the package works as installed, not only from the checkout |

- Source: PyPI trusted publishers https://docs.pypi.org/trusted-publishers/

| Version | Date | Change |
| --- | --- | --- |
| 0.1.0 | 2026-12-03 | first release |
| 0.1.1 | 2026-12-03 | README: "What it does" as a plain list |
