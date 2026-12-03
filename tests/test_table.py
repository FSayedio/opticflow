from opticflow.filters import involves, parse_address
from opticflow.formatting import age, clock, human_bytes
from opticflow.snapshot import parse
from opticflow.table import Style, Symbols, TableView, cut, layout, plain, render, rows_for

UNICODE = Symbols.for_output(True)
ASCII = Symbols.for_output(False)


def view_of(lines, index=1, **changes):
    snapshot = parse(lines[index])
    device = parse_address("192.0.2.10")
    mine = sorted(
        (flow for flow in snapshot.flows if involves(flow, device)),
        key=lambda flow: (-flow.start, flow.id),
    )
    values = dict(
        when="00:00:20",
        device="192.0.2.10",
        rows=rows_for(mine),
        device_flows=len(mine),
        new=1,
        ended=1,
    )
    values.update(changes)
    return TableView(**values)


def text(lines_out):
    return [plain(line) for line in lines_out]


FULL = [
    "╭─ 00:00:20 · 192.0.2.10 · 5 of 5 flows · 1 new · 1 ended ────────────────────────────"
    "────────────────────────────────────────────────────╮",
    "   AGE │ CLIENT IP        PORT │ SERVER IP        PORT │ L4     APPLICATION         │ "
    "       UP      DOWN     TOTAL │ DOMAIN",
    " ──────┼───────────────────────┼───────────────────────┼────────────────────────────┼─"
    "──────────────────────────────┼──────────────────────",
    "     5 │ 192.0.2.10      50445 │ 198.51.100.20     443 │ UDP    QUIC.ExampleVideo   │ "
    "  40.0 KB    2.8 MB    2.8 MB │ rr4.video.example",
    "×    8 │ 192.0.2.10      51001 │ 192.0.2.1          53 │ UDP    DNS                 │ "
    "     80 B     200 B     280 B │ video.example",
    "    19 │ 192.0.2.10      51001 │ 203.0.113.5       443 │ TCP    TLS.ExampleServices │ "
    "   2.9 KB   39.1 KB   42.0 KB │ accounts.mail.example",
    "    71 │ 203.0.113.9     52100 │ 192.0.2.10       8009 │ TCP                        │ "
    "    900 B    1.2 KB    2.1 KB │",
    "   319 │ 192.0.2.10            │ 198.51.100.7          │ ICMP   ICMP                │ "
    "    168 B     168 B     336 B │",
]


def test_full_layout_without_a_width(lines):
    out, lay = render(view_of(lines), None, UNICODE)
    assert text(out) == FULL
    assert not lay.too_narrow


def test_wide_terminal_matches_the_full_layout(lines):
    out, _ = render(view_of(lines), 150, UNICODE)
    assert text(out) == FULL


def test_narrower_hides_total_first(lines):
    out, lay = render(view_of(lines), 126, UNICODE)
    head = text(out)[1]
    assert "TOTAL" not in head and "L4" in head
    assert all(len(line) <= 126 for line in text(out))
    assert not lay.too_narrow


def test_narrower_still_hides_l4(lines):
    out, _ = render(view_of(lines), 120, UNICODE)
    lines_out = text(out)
    assert "L4" not in lines_out[1] and "TOTAL" not in lines_out[1]
    assert "accounts.mail.exam~" in lines_out[5]  # DOMAIN takes what is left
    assert all(len(line) <= 120 for line in lines_out)


def test_80_columns_cuts_lines_and_reports_the_width_needed(lines):
    out, lay = render(view_of(lines), 80, UNICODE)
    lines_out = text(out)
    assert lay.too_narrow
    assert lay.full_width == 134
    assert all(len(line) <= 80 for line in lines_out)
    assert lines_out[3].endswith("~")
    assert "APPLICATION" in lines_out[1]


def test_header_lines_for_filters_notes_and_again(lines):
    view = view_of(
        lines,
        again=True,
        filters="filter: tls, udp · age ≤ 600 s",
        notes=["2 packets dropped by the capture: counts too low"],
    )
    out = text(render(view, None, UNICODE)[0])
    assert "· again, with new filters" in out[0]
    assert out[1] == " filter: tls, udp · age ≤ 600 s"
    assert out[2] == " 2 packets dropped by the capture: counts too low"


def test_empty_tables(lines):
    nothing = view_of(lines, rows=[], device_flows=0)
    last = text(render(nothing, None, UNICODE)[0])[-1]
    assert last == "   no flows for 192.0.2.10 in this snapshot"
    hidden = view_of(lines, rows=[], device_flows=5)
    assert "no flows match the filters (5 hidden)" in text(render(hidden, None, UNICODE)[0])[-1]


def test_ascii_output(lines):
    out = text(render(view_of(lines), None, ASCII)[0])
    joined = "\n".join(out)
    assert joined.isascii()
    assert out[0].startswith("+- 00:00:20 - 192.0.2.10")
    assert out[4].startswith("x    8 | ")


def test_ipv6_widens_the_address_columns():
    data = (
        '{"format":"flowsnap","version":1,"time":10,"interval":10,'
        '"source":{"engine":"e","engine_version":"1","labeler":"l","bytes":"ip"},'
        '"flows":[{"id":"1","start":5,"age":5,"transport":"icmpv6",'
        '"client":{"ip":"2001:db8:1234:5678:9abc:def0:1234:5678","port":0},'
        '"server":{"ip":"2001:db8::1","port":0},"app":"","domain":"","bytes_up":1,'
        '"bytes_down":2,"ended":false}]}'
    )
    snapshot = parse(data)
    lay = layout([cells for cells, _ in rows_for(list(snapshot.flows))], None)
    assert lay.widths[1] == len("2001:db8:1234:5678:9abc:def0:1234:5678")
    assert lay.widths[3] == 15  # minimum width kept


def test_colour_codes_and_dimmed_ended_rows(lines):
    style = Style(colour=True)
    out, _ = render(view_of(lines), None, UNICODE)
    coloured = [style.line(line) for line in out]
    assert "\x1b[34m" in coloured[0]  # blue header
    assert "\x1b[32mQUIC.ExampleVideo" in coloured[3]  # green application
    assert coloured[4].startswith("\x1b[2m×")  # the ended row is dimmed as a whole
    assert Style(colour=False).line(out[3]) == plain(out[3])


def test_cut_keeps_styles_and_marks_the_cut():
    pieces = [("app", "abcdef"), (None, "ghij")]
    assert cut(pieces, 20) == pieces
    assert cut(pieces, 5) == [("app", "abcd"), (None, "~")]
    assert plain(cut(pieces, 8)) == "abcdefg~"


def test_formatting_helpers():
    assert human_bytes(80) == "80 B"
    assert human_bytes(1536) == "1.5 KB"
    assert human_bytes(5 * 1024**4) == "5120.0 GB"
    assert age(30.7) == "30"
    assert age(132075369) == "1528d"
    assert clock(1767225610.0, with_date=False) == "00:00:10"
    assert clock(1767225610.0, with_date=True) == "2026-01-01 00:00:10"
