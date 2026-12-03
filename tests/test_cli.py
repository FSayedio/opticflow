"""The real program, run with plain (non-terminal) output."""

import os
import signal
import subprocess
import sys
import time

import pytest
from conftest import DATA, ROOT, line, local_interface, process_alive, snapshot_dict

from opticflow import __version__

SNAPSHOTS = DATA / "snapshots.jsonl"


def run(args, stdin=b"", cwd=None, env=None, timeout=20):
    environment = dict(os.environ, PYTHONPATH=str(ROOT / "src"), TZ="UTC")
    environment.pop("NO_COLOR", None)
    environment.update(env or {})
    return subprocess.run(
        [sys.executable, "-m", "opticflow", *args],
        input=stdin,
        capture_output=True,
        cwd=cwd,
        env=environment,
        timeout=timeout,
    )


def stdin_with(interface=None) -> bytes:
    text = SNAPSHOTS.read_text()
    if interface:
        text = text.replace('"interface":"lo"', f'"interface":"{interface}"')
    return text.encode()


def test_plain_tables_for_the_device_only():
    result = run(["-i", "192.0.2.10", "-"], stdin_with())
    out = result.stdout.decode()
    assert result.returncode == 0, result.stderr
    assert "\x1b" not in out
    assert out.startswith(f"opticflow {__version__} · device 192.0.2.10 · from standard input")
    assert "bytes counted as whole frames" in out
    assert out.count("╭─") == 3
    assert "2026-01-01 00:00:10" in out and "00:00:20" in out
    assert "192.0.2.20" not in out and "2001:db8" not in out
    assert "2 packets dropped by the capture: counts too low" in out
    assert "keys:" not in out  # no keys without a terminal
    assert "TOTAL" in out and "DOMAIN" in out  # full layout, no width limit


def test_colour_always():
    result = run(["-i", "192.0.2.10", "--color", "always", "-"], stdin_with())
    assert "\x1b[32mQUIC.ExampleVideo" in result.stdout.decode()


def test_ipv6_device():
    out = run(["-i", "2001:DB8::10", "-"], stdin_with()).stdout.decode()
    assert "1 of 1 flows" in out and "ICMPV6" in out


def test_device_with_no_flows():
    out = run(["-i", "192.0.2.99", "-"], stdin_with()).stdout.decode()
    assert out.count("no flows for 192.0.2.99 in this snapshot") == 3


def test_damaged_middle_line_is_skipped():
    good = line(snapshot_dict())
    stdin = good + "\nnot json\n" + good.replace('"ended":false', '"ended":"no"') + "\n" + good
    result = run(["-i", "192.0.2.10", "-"], stdin.encode() + b"\n")
    out = result.stdout.decode()
    assert result.returncode == 0
    assert "skipped a damaged snapshot: the line is not valid JSON" in out
    assert "flows[0].ended must be true or false" in out
    assert out.count("╭─") == 2


@pytest.mark.parametrize(
    ("stdin", "message"),
    [
        (b"hello\n", "does not look like a snapshot stream"),
        (line(snapshot_dict(version=2)).encode() + b"\n", "this is flowsnap version 2"),
        (b"", "ended before any snapshot arrived"),
    ],
)
def test_streams_that_stop_with_a_message(stdin, message):
    result = run(["-i", "192.0.2.10", "-"], stdin)
    assert result.returncode == 1
    assert message in result.stderr.decode()
    assert result.stdout == b""


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ([], "the following arguments are required: -i"),
        (["-i", "nope"], "'nope' is not an IPv4 or IPv6 address"),
        (["-i", "192.0.2.10", "--interface", "lo"], "--interface is only used with -log"),
        (["-i", "192.0.2.10", "-log", " "], "give a name"),
    ],
)
def test_argument_errors(args, message):
    result = run(args)
    assert result.returncode == 2
    assert message in result.stderr.decode()


def test_log_writes_text_and_capture(tmp_path, fake_dumpcap):
    result = run(
        ["-i", "192.0.2.10", "-log", "phone", "-"], stdin_with(local_interface()), cwd=tmp_path
    )
    assert result.returncode == 0, result.stderr
    out = result.stdout.decode()
    text = (tmp_path / "phone.txt").read_text()
    assert "saving phone.txt and phone.pcap (dumpcap on" in out
    assert "host 192.0.2.10" in out
    assert out.rstrip().endswith("saved phone.txt and phone.pcap (1 packet)")
    assert "\x1b" not in text
    assert text.count("╭─") == 3
    assert "saved phone.txt and phone.pcap" in text
    assert (tmp_path / "phone.pcap").read_bytes()[:4] == bytes.fromhex("4d3cb2a1")
    assert oct((tmp_path / "phone.pcap").stat().st_mode & 0o777) == "0o600"
    assert not process_alive(fake_dumpcap.calls()[0]["pid"])


def test_log_text_is_full_width_even_when_coloured(tmp_path, fake_dumpcap):
    result = run(
        ["-i", "192.0.2.10", "-log", "phone", "--color", "always", "-"],
        stdin_with(local_interface()),
        cwd=tmp_path,
    )
    assert result.returncode == 0
    text = (tmp_path / "phone.txt").read_text()
    assert "\x1b" not in text and "TOTAL" in text


def test_log_refuses_existing_files_and_prints_nothing(tmp_path, fake_dumpcap):
    (tmp_path / "phone.txt").write_text("keep")
    result = run(["-i", "192.0.2.10", "-log", "phone", "-"], stdin_with(), cwd=tmp_path)
    assert result.returncode == 1
    assert result.stdout == b""
    assert "phone.txt already exists" in result.stderr.decode()
    assert (tmp_path / "phone.txt").read_text() == "keep"
    assert fake_dumpcap.calls() == []


def test_capture_that_cannot_start_prints_nothing_and_leaves_no_files(tmp_path, fake_dumpcap):
    fake_dumpcap.mode("nodevice")
    result = run(
        ["-i", "192.0.2.10", "-log", "phone", "-"], stdin_with(local_interface()), cwd=tmp_path
    )
    assert result.returncode == 1
    assert result.stdout == b""
    assert "There is no device named" in result.stderr.decode()
    assert sorted(os.listdir(tmp_path)) == ["dumpcap", "dumpcap-record.jsonl"]


def test_unknown_interface_in_snapshot_asks_for_interface(tmp_path, fake_dumpcap):
    result = run(["-i", "192.0.2.10", "-log", "phone", "-"], stdin_with("nosuch0"), cwd=tmp_path)
    assert result.returncode == 1
    assert "--interface" in result.stderr.decode()
    assert fake_dumpcap.calls() == []
    ok = run(
        ["-i", "192.0.2.10", "-log", "phone", "--interface", local_interface(), "-"],
        stdin_with("nosuch0"),
        cwd=tmp_path,
    )
    assert ok.returncode == 0, ok.stderr


def test_sigterm_stops_the_capture_cleanly(tmp_path, fake_dumpcap):
    data = tmp_path / "snapshots.jsonl"
    data.write_bytes(stdin_with(local_interface()))
    environment = dict(os.environ, PYTHONPATH=str(ROOT / "src"), TZ="UTC")
    process = subprocess.Popen(
        [sys.executable, "-m", "opticflow", "-i", "192.0.2.10", "-log", "phone", str(data)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=tmp_path,
        env=environment,
    )
    text = tmp_path / "phone.txt"
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if text.exists() and text.read_text().count("╭─") == 3:
            break
        time.sleep(0.1)
    else:
        pytest.fail("the three tables never reached phone.txt")
    process.send_signal(signal.SIGTERM)
    out, err = process.communicate(timeout=15)
    assert process.returncode == 128 + signal.SIGTERM, err
    assert b"saved phone.txt and phone.pcap" in out
    assert not process_alive(fake_dumpcap.calls()[0]["pid"])
