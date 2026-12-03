"""A stand-in for dumpcap in tests. Behaviour is chosen with FAKE_DUMPCAP_MODE.

It records its arguments and process id in FAKE_DUMPCAP_RECORD (one JSON line)
and imitates dumpcap's output on standard error. It captures nothing.

Modes:
  good      write a pcap header and one packet, stop on SIGTERM or SIGINT
  nodevice  fail like dumpcap with an interface that does not exist
  silent    write nothing and wait (never starts)
  early     start, then exit with an error after a moment
  stubborn  start, then ignore SIGTERM
"""

import json
import os
import signal
import struct
import sys
import time

mode = os.environ.get("FAKE_DUMPCAP_MODE", "good")
record = os.environ.get("FAKE_DUMPCAP_RECORD")
if record:
    with open(record, "a") as handle:
        handle.write(json.dumps({"argv": sys.argv[1:], "pid": os.getpid()}) + "\n")

interface = sys.argv[sys.argv.index("-i") + 1] if "-i" in sys.argv else "?"
out = sys.stdout.buffer
err = sys.stderr

# pcap global header (nanosecond magic, as dumpcap writes) and one 60-byte packet.
HEADER = struct.pack("<IHHiIII", 0xA1B23C4D, 2, 4, 0, 0, 262144, 1)
PACKET = struct.pack("<IIII", 1767225600, 0, 60, 60) + bytes(60)


def finish(signum, frame):
    err.write("Packets captured: 1\n")
    err.write(f"Packets received/dropped on interface '{interface}': 1/0 (pcap:0/dumpcap:0)\n")
    err.flush()
    out.flush()
    sys.exit(0)


err.write(f"Capturing on '{interface}'\n")
err.flush()

if mode == "nodevice":
    err.write(f'dumpcap: There is no device named "{interface}".\n(No such device exists)\n')
    sys.exit(1)
if mode == "silent":
    time.sleep(60)
    sys.exit(0)

signal.signal(signal.SIGTERM, signal.SIG_IGN if mode == "stubborn" else finish)
signal.signal(signal.SIGINT, finish)
err.write("File: -\n")
out.write(HEADER)
out.flush()
time.sleep(0.3)
try:
    out.write(PACKET)
    out.flush()
except BrokenPipeError:
    sys.exit(0)
if mode == "early":
    err.write("dumpcap: The network adapter went away.\n")
    sys.exit(2)
while True:
    time.sleep(0.1)
