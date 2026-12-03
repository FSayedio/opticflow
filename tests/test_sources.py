import os
import socket
import threading
import time

import pytest

from opticflow.sources import (
    Ended,
    FileSource,
    Line,
    LineSplitter,
    Notice,
    Overlong,
    SocketSource,
    SourceError,
    StreamSource,
    open_source,
)


def collect(source, until, timeout=5.0):
    """Poll a source until ``until(items)`` is true."""
    items = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items += source.poll()
        if until(items):
            return items
        time.sleep(0.02)
    raise AssertionError(f"gave up waiting; got {items}")


def lines_of(items):
    return [item.data for item in items if isinstance(item, Line)]


def test_splitter_joins_pieces_and_skips_blank_lines():
    splitter = LineSplitter()
    assert splitter.feed(b'{"a":1}\n\n{"b"') == [Line(b'{"a":1}')]
    assert splitter.feed(b":2}\r\n") == [Line(b'{"b":2}')]
    assert splitter.feed(b"tail") == []
    assert splitter.finish() == [Line(b"tail")]


def test_splitter_skips_overlong_lines_and_carries_on():
    splitter = LineSplitter(limit=10)
    assert splitter.feed(b"0123456789AB") == []
    assert splitter.feed(b"CD\nok\n") == [Overlong(14), Line(b"ok")]
    assert splitter.feed(b"x" * 11 + b"\nfine\n") == [Overlong(11), Line(b"fine")]


def test_stdin_like_stream_until_it_ends():
    read_end, write_end = os.pipe()
    source = StreamSource(read_end, "standard input")
    os.write(write_end, b"one\ntwo")
    assert lines_of(collect(source, lambda items: len(items) >= 1)) == [b"one"]
    os.close(write_end)
    items = collect(source, lambda items: any(isinstance(i, Ended) for i in items))
    assert lines_of(items) == [b"two"]
    assert source.fileno() is None
    os.close(read_end)


def test_file_is_read_from_the_start_then_followed(tmp_path):
    path = tmp_path / "snapshots.jsonl"
    path.write_text("first\nsecond\n")
    source = open_source(str(path))
    assert isinstance(source, FileSource)
    assert lines_of(source.poll()) == [b"first", b"second"]
    assert source.poll() == []
    with path.open("a") as handle:
        handle.write("third\n")
    assert lines_of(collect(source, lambda items: items)) == [b"third"]
    source.close()


class FakeEngine:
    """A UNIX socket server like flowspool's: the latest line on connect, then new ones."""

    def __init__(self, path):
        self.path = str(path)
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        self.server.listen()
        self.clients = []
        self.latest = b"latest\n"
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    def _accept(self):
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            client.sendall(self.latest)
            self.clients.append(client)

    def send(self, data):
        for client in self.clients:
            client.sendall(data)

    def drop_clients(self):
        for client in self.clients:
            client.close()
        self.clients.clear()

    def close(self):
        self.drop_clients()
        self.server.close()


@pytest.fixture
def engine(short_dir):
    fake = FakeEngine(short_dir / "s.sock")
    yield fake
    fake.close()


def test_socket_latest_on_connect_then_new_lines(engine):
    source = open_source(engine.path)
    assert isinstance(source, SocketSource)
    assert lines_of(collect(source, lambda items: items)) == [b"latest"]
    engine.send(b"next\n")
    assert lines_of(collect(source, lambda items: items)) == [b"next"]
    source.close()


def test_socket_reconnects_after_the_engine_closes_it(engine, monkeypatch):
    monkeypatch.setattr("opticflow.sources.RECONNECT_EVERY", 0.1)
    source = open_source(engine.path)
    collect(source, lambda items: items)
    engine.drop_clients()
    items = collect(source, lambda items: any(isinstance(i, Notice) for i in items))
    assert "trying again" in [i for i in items if isinstance(i, Notice)][0].text
    assert source.fileno() is None
    engine.latest = b"after restart\n"
    items = collect(source, lambda items: lines_of(items), timeout=8)
    assert any(isinstance(i, Notice) and "again" in i.text for i in items)
    assert lines_of(items) == [b"after restart"]
    source.close()


def test_missing_default_socket_explains(monkeypatch, tmp_path):
    monkeypatch.setattr("opticflow.sources.DEFAULT_SOCKET", str(tmp_path / "none.sock"))
    with pytest.raises(SourceError, match="Is the engine running"):
        open_source(None)


def test_missing_and_odd_paths(tmp_path):
    with pytest.raises(SourceError, match="does not exist"):
        open_source(str(tmp_path / "nothing"))
    with pytest.raises(SourceError, match="not a socket, a named pipe or a file"):
        open_source(str(tmp_path))


def test_socket_nobody_listening(short_dir):
    path = short_dir / "dead.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.close()  # the socket file stays, nothing listens
    with pytest.raises(SourceError, match="nothing is serving snapshots"):
        open_source(str(path))


def test_named_pipe_reads_until_the_writer_closes(tmp_path):
    path = tmp_path / "fifo"
    os.mkfifo(path)

    def writer():
        with open(path, "wb") as handle:
            handle.write(b"piped\n")

    thread = threading.Thread(target=writer)
    thread.start()
    source = open_source(str(path))
    items = collect(source, lambda items: any(isinstance(i, Ended) for i in items))
    assert lines_of(items) == [b"piped"]
    thread.join()
    source.close()
