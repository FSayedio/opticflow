import copy
import json
import os
import socket
import sys
import time
from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data"
ROOT = Path(__file__).parent.parent
DEVICE = "192.0.2.10"

BASE = {
    "format": "flowsnap",
    "version": 1,
    "time": 1767225610.0,
    "interval": 10.0,
    "source": {
        "engine": "testengine",
        "engine_version": "1.0",
        "labeler": "hand-written",
        "interface": "lo",
        "bytes": "frame",
    },
    "flows": [
        {
            "id": "1",
            "start": 1767225600.2,
            "age": 9.8,
            "transport": "tcp",
            "client": {"ip": DEVICE, "port": 51001},
            "server": {"ip": "198.51.100.20", "port": 443},
            "app": "TLS",
            "domain": "www.example",
            "bytes_up": 3000,
            "bytes_down": 40000,
            "ended": False,
        }
    ],
}


@pytest.fixture(autouse=True)
def utc(monkeypatch):
    """Snapshot times print in local time; tests use UTC."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    time.tzset()


def snapshot_dict(**changes) -> dict:
    data = copy.deepcopy(BASE)
    data.update(changes)
    return data


def line(data: dict) -> str:
    return json.dumps(data, separators=(",", ":"))


@pytest.fixture
def lines() -> list[str]:
    return (DATA / "snapshots.jsonl").read_text().splitlines()


def local_interface() -> str:
    """An interface that exists here (lo on Linux, lo0 on macOS)."""
    names = [name for _, name in socket.if_nameindex()]
    for wanted in ("lo", "lo0"):
        if wanted in names:
            return wanted
    return names[0]


@pytest.fixture
def fake_dumpcap(tmp_path, monkeypatch):
    """Point opticflow at tests/fake_dumpcap.py. Returns a function setting its mode."""
    wrapper = tmp_path / "dumpcap"
    script = Path(__file__).parent / "fake_dumpcap.py"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    wrapper.chmod(0o755)
    record = tmp_path / "dumpcap-record.jsonl"
    monkeypatch.setenv("OPTICFLOW_DUMPCAP", str(wrapper))
    monkeypatch.setenv("FAKE_DUMPCAP_RECORD", str(record))

    class Fake:
        path = wrapper

        @staticmethod
        def mode(name: str) -> None:
            monkeypatch.setenv("FAKE_DUMPCAP_MODE", name)

        @staticmethod
        def calls() -> list[dict]:
            if not record.exists():
                return []
            return [json.loads(text) for text in record.read_text().splitlines()]

    Fake.mode("good")
    return Fake


def process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover
        return True
    # A finished child not yet reaped is a zombie: treat it as gone.
    try:
        finished, _ = os.waitpid(pid, os.WNOHANG)
        return finished == 0
    except ChildProcessError:
        return _not_zombie(pid)


def _not_zombie(pid: int) -> bool:
    status = Path(f"/proc/{pid}/status")
    if status.exists():
        return "State:\tZ" not in status.read_text()
    import subprocess

    result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    state = result.stdout.strip()
    return bool(state) and not state.startswith("Z")


@pytest.fixture
def short_dir(tmp_path):
    """A folder short enough for a UNIX socket path (macOS allows about 100 bytes)."""
    if len(str(tmp_path)) < 80:
        yield tmp_path
        return
    import shutil
    import tempfile

    folder = Path(tempfile.mkdtemp(prefix="opticflow-", dir="/tmp"))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)
