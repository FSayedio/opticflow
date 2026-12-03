import json

import pytest
from conftest import line, snapshot_dict

from opticflow.snapshot import FormatError, SnapshotError, parse

REQUIRED_TOP = ["time", "interval", "source", "flows"]
REQUIRED_SOURCE = ["engine", "engine_version", "labeler", "bytes"]
REQUIRED_FLOW = [
    "id",
    "start",
    "age",
    "transport",
    "client",
    "server",
    "app",
    "domain",
    "bytes_up",
    "bytes_down",
    "ended",
]


def test_reads_the_sample_lines(lines):
    snapshots = [parse(text) for text in lines]
    assert len(snapshots) == 3
    first = snapshots[0]
    assert first.interval == 10.0
    assert first.source.engine == "testengine"
    assert first.source.interface == "lo"
    assert len(first.flows) == 7
    flow = first.flows[1]
    assert flow.client.ip == "192.0.2.10" and flow.server.port == 443
    assert flow.bytes_total == flow.bytes_up + flow.bytes_down
    assert snapshots[1].dropped == 2


def test_unknown_fields_are_ignored():
    data = snapshot_dict(extra={"anything": 1})
    data["flows"][0]["packets_up"] = 4
    data["flows"][0]["something_new"] = [1, 2]
    data["source"]["new"] = "x"
    assert parse(line(data)).flows[0].id == "1"


def test_bytes_and_text_lines_both_work():
    text = line(snapshot_dict())
    assert parse(text) == parse(text.encode())


@pytest.mark.parametrize("name", [None, "zeekconn", 3])
def test_another_format_stops(name):
    data = snapshot_dict(format=name) if name is not None else snapshot_dict()
    if name is None:
        del data["format"]
    with pytest.raises(FormatError, match="opticflow reads flowsnap version 1"):
        parse(line(data))


def test_a_newer_version_stops_with_a_clear_message():
    with pytest.raises(FormatError, match="this is flowsnap version 2"):
        parse(line(snapshot_dict(version=2)))


@pytest.mark.parametrize("version", [0, "1", 1.0, None, True])
def test_a_version_that_is_not_a_version_number_stops(version):
    with pytest.raises(FormatError):
        parse(line(snapshot_dict(version=version)))


@pytest.mark.parametrize("field", REQUIRED_TOP)
def test_each_required_top_field(field):
    data = snapshot_dict()
    del data[field]
    with pytest.raises(SnapshotError, match=f"^{field} is missing"):
        parse(line(data))


@pytest.mark.parametrize("field", REQUIRED_SOURCE)
def test_each_required_source_field(field):
    data = snapshot_dict()
    del data["source"][field]
    with pytest.raises(SnapshotError, match=f"source.{field} is missing"):
        parse(line(data))


@pytest.mark.parametrize("field", REQUIRED_FLOW)
def test_each_required_flow_field(field):
    data = snapshot_dict()
    del data["flows"][0][field]
    with pytest.raises(SnapshotError, match=rf"flows\[0\].{field} is missing"):
        parse(line(data))


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("time",), "now", "time must be a number"),
        (("flows",), {}, "flows must be a list"),
        (("flows", 0, "bytes_up"), -1, "bytes_up must be a whole number"),
        (("flows", 0, "bytes_up"), 1.5, "bytes_up must be a whole number"),
        (("flows", 0, "ended"), "yes", "ended must be true or false"),
        (("flows", 0, "client", "port"), 70000, "port must be 65535 or less"),
        (("flows", 0, "client"), "x", "client must be an object"),
        (("flows", 0, "start"), True, "start must be a number"),
        (("source", "interface"), 5, "source.interface must be text"),
        (("stats",), [], "stats must be an object"),
    ],
)
def test_wrong_types_name_the_field(path, value, message):
    data = snapshot_dict(stats={"dropped": 0})
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(SnapshotError, match=message):
        parse(line(data))


@pytest.mark.parametrize(
    "text",
    ["", "not json", "[1, 2]", '"text"', "\xff".encode("latin-1"), '{"time": NaN}'],
)
def test_lines_that_are_not_json_objects(text):
    with pytest.raises(SnapshotError):
        parse(text)


def test_optional_stats_and_empty_interface():
    data = snapshot_dict(stats={"dropped": 3, "untracked": 7, "packets": 1})
    data["source"]["interface"] = ""
    snapshot = parse(line(data))
    assert (snapshot.dropped, snapshot.untracked) == (3, 7)
    assert snapshot.source.interface is None


def test_no_flows_is_fine():
    assert parse(json.dumps(snapshot_dict(flows=[]))).flows == ()
