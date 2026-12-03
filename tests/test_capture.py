import os
import time

import pytest
from conftest import local_interface, process_alive

from opticflow.capture import (
    HEADER_SIZE,
    Capture,
    CaptureError,
    LogFiles,
    capture_filter,
    check_interface,
)


@pytest.fixture
def logs(tmp_path):
    files = LogFiles.for_name(str(tmp_path / "phone"))
    files.check_free()
    files.create()
    yield files
    files.close()


def test_the_command_captures_only_the_device(logs):
    capture = Capture(logs.pcap_fd, "lima0", "192.0.2.10", dumpcap="dumpcap")
    assert capture.command == [
        "dumpcap", "-q", "-i", "lima0", "-f", "host 192.0.2.10", "-F", "pcap", "-w", "-",
    ]  # fmt: skip
    assert capture_filter("2001:db8::10") == "host 2001:db8::10"


def test_good_start_writes_the_capture_and_stops_cleanly(logs, fake_dumpcap):
    capture = Capture(logs.pcap_fd, local_interface(), "192.0.2.10")
    capture.start()
    call = fake_dumpcap.calls()[0]
    assert call["argv"][call["argv"].index("-f") + 1] == "host 192.0.2.10"
    time.sleep(0.6)  # the fake writes one packet after 0.3 s
    assert capture.problem() is None
    summary = capture.stop()
    logs.close()
    assert summary.captured == 1 and summary.dropped == 0 and summary.problem is None
    data = logs.pcap_path.read_bytes()
    assert data[:4] == bytes.fromhex("4d3cb2a1") and len(data) == HEADER_SIZE + 16 + 60
    assert not process_alive(call["pid"])


def test_files_are_private_and_never_overwritten(tmp_path):
    files = LogFiles.for_name(str(tmp_path / "phone"))
    files.create()
    assert oct(files.pcap_path.stat().st_mode & 0o777) == "0o600"
    assert oct(files.text_path.stat().st_mode & 0o777) == "0o600"
    files.close()
    again = LogFiles.for_name(str(tmp_path / "phone"))
    with pytest.raises(CaptureError, match="already exists"):
        again.check_free()
    with pytest.raises(CaptureError, match="already exists"):
        again.create()


def test_only_the_pcap_existing_is_also_refused(tmp_path):
    (tmp_path / "phone.pcap").write_bytes(b"keep")
    with pytest.raises(CaptureError, match="phone.pcap already exists"):
        LogFiles.for_name(str(tmp_path / "phone")).check_free()
    assert (tmp_path / "phone.pcap").read_bytes() == b"keep"


def test_missing_folder(tmp_path):
    with pytest.raises(CaptureError, match="folder"):
        LogFiles.for_name(str(tmp_path / "nowhere" / "phone")).check_free()


def test_missing_interface_reports_dumpcaps_reason(logs, fake_dumpcap):
    fake_dumpcap.mode("nodevice")
    capture = Capture(logs.pcap_fd, local_interface(), "192.0.2.10")
    with pytest.raises(CaptureError) as caught:
        capture.start()
    message = str(caught.value)
    assert 'There is no device named "' in message
    assert "Capturing on" not in message


def test_no_header_in_time_is_a_failure(logs, fake_dumpcap):
    fake_dumpcap.mode("silent")
    capture = Capture(logs.pcap_fd, local_interface(), "192.0.2.10", start_timeout=0.5)
    with pytest.raises(CaptureError, match="did not start within 0.5 s"):
        capture.start()
    assert not process_alive(fake_dumpcap.calls()[0]["pid"])


def test_early_exit_is_reported_once(logs, fake_dumpcap):
    fake_dumpcap.mode("early")
    capture = Capture(logs.pcap_fd, local_interface(), "192.0.2.10")
    capture.start()
    deadline = time.monotonic() + 5
    problem = None
    while problem is None and time.monotonic() < deadline:
        problem = capture.problem()
        time.sleep(0.05)
    assert problem and "stopped early" in problem and "adapter went away" in problem
    assert capture.problem() is None
    capture.stop()


def test_stubborn_dumpcap_is_killed(logs, fake_dumpcap):
    fake_dumpcap.mode("stubborn")
    capture = Capture(logs.pcap_fd, local_interface(), "192.0.2.10", stop_timeout=0.5)
    capture.start()
    summary = capture.stop()
    assert "was killed" in summary.problem
    assert not process_alive(fake_dumpcap.calls()[0]["pid"])


def test_dumpcap_not_installed(logs, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("OPTICFLOW_DUMPCAP", raising=False)
    with pytest.raises(CaptureError, match="not installed"):
        Capture(logs.pcap_fd, "lo", "192.0.2.10").start()


def test_dumpcap_not_allowed(logs, tmp_path, monkeypatch):
    locked = tmp_path / "dumpcap"
    locked.write_text("#!/bin/sh\n")
    locked.chmod(0o644)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("OPTICFLOW_DUMPCAP", raising=False)
    # shutil.which skips files that are not executable, so this reads as "not installed
    # or not runnable", which is what a user outside the wireshark group sees.
    with pytest.raises(CaptureError, match="not runnable by your user"):
        Capture(logs.pcap_fd, "lo", "192.0.2.10").start()


@pytest.mark.parametrize(
    "name",
    ["-", "-i", "3", "rpcap://host/eth0", "TCP@host:1234", "", "eth0 eth1", "a/b"],
)
def test_special_interface_names_are_refused(name):
    with pytest.raises(CaptureError, match="cannot be used for a capture"):
        check_interface(name, known={name})


def test_unknown_interface_is_refused():
    with pytest.raises(CaptureError, match="no interface 'nosuch0'"):
        check_interface("nosuch0", known={"lo"})
    check_interface("eth0.10", known={"eth0.10"})
    check_interface(local_interface())


def test_remove_deletes_both_files(tmp_path):
    files = LogFiles.for_name(str(tmp_path / "x"))
    files.create()
    files.remove()
    assert os.listdir(tmp_path) == []
