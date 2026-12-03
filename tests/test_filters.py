import pytest

from opticflow.filters import Filters, involves, parse_address, parse_age, parse_terms
from opticflow.snapshot import Endpoint, Flow


def make_flow(**changes) -> Flow:
    values = dict(
        id="1",
        start=100.0,
        age=12.0,
        transport="udp",
        client=Endpoint("192.0.2.10", 50000),
        server=Endpoint("198.51.100.20", 443),
        app="QUIC.ExampleVideo",
        domain="rr4.video.example",
        bytes_up=41000,
        bytes_down=2900000,
        ended=False,
    )
    values.update(changes)
    return Flow(**values)


def test_device_on_either_side():
    device = parse_address("192.0.2.10")
    assert involves(make_flow(), device)
    flipped = make_flow(client=Endpoint("203.0.113.9", 52100), server=Endpoint("192.0.2.10", 80))
    assert involves(flipped, device)
    assert not involves(make_flow(client=Endpoint("192.0.2.11", 1)), device)


def test_ipv6_compared_as_addresses():
    device = parse_address("2001:DB8::A")
    assert involves(make_flow(client=Endpoint("2001:db8:0::a", 1)), device)
    assert not involves(make_flow(), device)


def test_unparseable_engine_address_does_not_match():
    assert not involves(make_flow(client=Endpoint("not-an-ip", 1)), parse_address("192.0.2.10"))


@pytest.mark.parametrize("text", ["nope", "192.0.2", "", "192.0.2.10/24"])
def test_bad_device_address(text):
    with pytest.raises(ValueError, match="not an IPv4 or IPv6 address"):
        parse_address(text)


def test_terms_are_trimmed_lowercased_and_empties_dropped():
    assert parse_terms(" Google.com, UDP,, tls ,") == ("google.com", "udp", "tls")
    assert parse_terms("  ") == ()


@pytest.mark.parametrize(("text", "value"), [("30", 30.0), (" 2.5 ", 2.5), ("0", 0.0), ("", None)])
def test_age_values(text, value):
    assert parse_age(text) == value


@pytest.mark.parametrize("text", ["-1", "abc", "nan", "inf", "1e999"])
def test_age_refusals(text):
    with pytest.raises(ValueError):
        parse_age(text)


def test_any_term_in_any_column_ignoring_case():
    flow = make_flow()
    assert Filters(("nothing", "VIDEO")).passes(flow)  # domain or app
    assert Filters(("udp",)).passes(flow)  # L4 column
    assert Filters(("198.51.100.",)).passes(flow)  # address
    assert Filters(("2.8 mb",)).passes(flow)  # bytes as shown
    assert Filters(("443",)).passes(flow)  # port
    assert not Filters(("tcp", "dns")).passes(flow)


def test_hidden_columns_are_still_searched():
    # TOTAL and L4 are hidden on narrow terminals; filters do not depend on width.
    flow = make_flow()
    assert Filters(("2.8 mb",)).passes(flow)
    assert Filters(("udp",)).passes(flow)


def test_age_limit_and_both_together():
    flow = make_flow(age=12.0)
    assert Filters(max_age=12.0).passes(flow)
    assert not Filters(max_age=11.9).passes(flow)
    assert Filters(("udp",), 30).passes(flow)
    assert not Filters(("tcp",), 30).passes(flow)
    assert not Filters(("udp",), 5).passes(flow)


def test_descriptions():
    assert Filters().describe() == ""
    assert not Filters().active
    assert Filters(("tls", "udp"), 600).describe() == "filter: tls, udp · age ≤ 600 s"
    assert Filters((), 2.5).describe(unicode=False) == "age <= 2.5 s"
    assert Filters(("a", "b"), 1).terms_text() == "a, b"
    assert Filters(max_age=30).age_text() == "30"
