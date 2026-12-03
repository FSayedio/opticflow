"""One snapshot as a table of text lines, in flowreel's feed style.

Lines are built as lists of styled pieces, so they can be cut to the terminal
width by visible length and then written with or without colour. Nothing here
touches a terminal.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from opticflow.formatting import TITLES, cells

# Field groups of the full layout, as column indexes: age, client, server,
# transport and application, bytes, domain.
GROUPS = ((0,), (1, 2), (3, 4), (5, 6), (7, 8, 9), (10,))
RIGHT = {0, 2, 4, 7, 8, 9}
L4, APP, TOTAL, DOMAIN = 5, 6, 9, 10
# Columns hidden in turn when the window is too narrow, as in flowreel's replay.
HIDE_STEPS: tuple[frozenset[int], ...] = (frozenset(), frozenset({TOTAL}), frozenset({TOTAL, L4}))
MINIMUM = {0: 5, 1: 15, 2: 5, 3: 15, 4: 5, 5: 6, 7: 9, 8: 9, 9: 9}
APP_LIMITS = (11, 24)
DOMAIN_WANTED = 16
DOMAIN_MIN = 6

Piece = tuple[str | None, str]  # (style kind or None, text)
Line = list[Piece]


class Style:
    """ANSI colours for a terminal, or plain text. The codes are flowreel's feed colours."""

    CODES = {
        "rule": "2;37",
        "title": "34",
        "head": "1",
        "app": "32",
        "bytes": "33",
        "ended": "2",
        "note": "31",
    }

    def __init__(self, colour: bool) -> None:
        self.colour = colour

    def __call__(self, kind: str | None, text: str) -> str:
        if not self.colour or not kind or not text:
            return text
        return f"\x1b[{self.CODES[kind]}m{text}\x1b[0m"

    def line(self, pieces: Line) -> str:
        return "".join(self(kind, text) for kind, text in pieces)


@dataclass(frozen=True)
class Symbols:
    divider: str
    cross: str
    rule: str
    corner_left: str
    corner_right: str
    ended: str
    dot: str

    @classmethod
    def for_output(cls, unicode: bool) -> Symbols:
        if unicode:
            return cls(" │ ", "─┼─", "─", "╭─ ", "╮", "×", " · ")
        return cls(" | ", "-+-", "-", "+- ", "+", "x", " - ")


@dataclass
class TableView:
    """Everything one table shows."""

    when: str
    device: str
    rows: list[tuple[list[str], bool]]  # (cells, ended), newest first
    device_flows: int
    new: int = 0
    ended: int = 0
    again: bool = False
    filters: str = ""
    notes: list[str] = field(default_factory=list)


def plain(pieces: Line) -> str:
    return "".join(text for _, text in pieces)


def cut(pieces: Line, width: int, mark: str = "~") -> Line:
    """Cut a line to ``width`` visible characters, ending with ``mark`` if anything was lost."""
    if len(plain(pieces)) <= width:
        return pieces
    out: Line = []
    room = width - len(mark)
    for kind, text in pieces:
        if room <= 0:
            break
        out.append((kind, text[:room]))
        room -= len(text[:room])
    out.append((None, mark))
    return out


def _fit(text: str, size: int, right: bool) -> str:
    if len(text) > size:
        text = text[: size - 1] + "~"
    return text.rjust(size) if right else text.ljust(size)


@dataclass(frozen=True)
class Layout:
    widths: tuple[int, ...]  # 0 hides a column
    too_narrow: bool  # lines are cut at the window edge
    full_width: int  # width the full layout needs, for the widen hint

    @property
    def shown(self) -> tuple[tuple[int, ...], ...]:
        return tuple(
            tuple(i for i in group if self.widths[i])
            for group in GROUPS
            if any(self.widths[i] for i in group)
        )

    @property
    def table_width(self) -> int:
        return _line_width(self.widths)


def _line_width(widths: tuple[int, ...] | list[int]) -> int:
    groups = [[widths[i] for i in group if widths[i]] for group in GROUPS]
    groups = [g for g in groups if g]
    return 1 + sum(sum(g) + len(g) - 1 for g in groups) + 3 * (len(groups) - 1)


def _natural(rows: list[list[str]], limit_app: bool) -> list[int]:
    widths = []
    for index, title in enumerate(TITLES):
        longest = max([len(title), *(len(row[index]) for row in rows)])
        widths.append(max(longest, MINIMUM.get(index, 0)))
    if limit_app:
        low, high = APP_LIMITS
        widths[APP] = max(low, min(high, widths[APP]))
    widths[DOMAIN] = max(DOMAIN_MIN, widths[DOMAIN])
    return widths


def layout(rows: list[list[str]], width: int | None) -> Layout:
    """Column widths for these rows. With no width (a file or pipe), nothing is cut."""
    if width is None:
        natural = _natural(rows, limit_app=False)
        return Layout(tuple(natural), False, _line_width(natural))
    natural = _natural(rows, limit_app=True)
    wanted_domain = min(natural[DOMAIN], DOMAIN_WANTED)
    full = list(natural)
    full[DOMAIN] = wanted_domain
    full_width = _line_width(full)
    for hidden in HIDE_STEPS:
        widths = [0 if i in hidden else size for i, size in enumerate(natural)]
        widths[DOMAIN] = wanted_domain
        if _line_width(widths) <= width:
            room = width - (_line_width(widths) - wanted_domain)
            widths[DOMAIN] = max(wanted_domain, min(natural[DOMAIN], room))
            return Layout(tuple(widths), False, full_width)
    widths = [0 if i in HIDE_STEPS[-1] else size for i, size in enumerate(natural)]
    widths[DOMAIN] = wanted_domain
    return Layout(tuple(widths), True, full_width)


def _row(
    values: list[str], lay: Layout, symbols: Symbols, kinds: list[str | None], marker: str
) -> Line:
    pieces: Line = [(None, marker)]
    for number, group in enumerate(lay.shown):
        if number:
            pieces.append(("rule", symbols.divider))
        for position, index in enumerate(group):
            if position:
                pieces.append((None, " "))
            pieces.append((kinds[index], _fit(values[index], lay.widths[index], index in RIGHT)))
    return pieces


def render(view: TableView, width: int | None, symbols: Symbols) -> tuple[list[Line], Layout]:
    """The table as styled lines, and the layout used."""
    lay = layout([row for row, _ in view.rows], width)
    span = lay.table_width if width is None else min(lay.table_width, width)
    summary = symbols.dot.join(
        [
            view.when,
            view.device,
            f"{len(view.rows)} of {view.device_flows} flows",
            f"{view.new} new",
            f"{view.ended} ended",
        ]
    )
    if view.again:
        summary += symbols.dot + "again, with new filters"
    filler = max(3, span - len(symbols.corner_left) - len(summary) - 1 - len(symbols.corner_right))
    title: Line = [
        ("rule", symbols.corner_left),
        ("title", summary),
        ("rule", " " + symbols.rule * filler + symbols.corner_right),
    ]
    lines: list[Line] = [title]
    if view.filters:
        lines.append([("title", " " + view.filters)])
    for note in view.notes:
        lines.append([("note", " " + note)])
    if not view.rows:
        if view.device_flows:
            message = f"   no flows match the filters ({view.device_flows} hidden)"
        else:
            message = f"   no flows for {view.device} in this snapshot"
        lines.append([("ended", message)])
    else:
        lines.append(_row(list(TITLES), lay, symbols, ["head"] * len(TITLES), " "))
        rule: Line = [("rule", " ")]
        for number, group in enumerate(lay.shown):
            size = sum(lay.widths[i] for i in group) + len(group) - 1
            rule.append(("rule", (symbols.cross if number else "") + symbols.rule * size))
        lines.append(rule)
        live: list[str | None] = [None] * len(TITLES)
        live[APP] = "app"
        live[7] = live[8] = live[9] = "bytes"
        for values, ended in view.rows:
            if ended:
                text = plain(_row(values, lay, symbols, [None] * len(TITLES), symbols.ended))
                lines.append([("ended", text)])
            else:
                lines.append(_row(values, lay, symbols, live, " "))
    finished = []
    for line in lines:
        line = _rstrip(line)
        if width is not None:
            line = cut(line, width)
        finished.append(line)
    return finished, lay


def _rstrip(pieces: Line) -> Line:
    out = list(pieces)
    while out:
        kind, text = out[-1]
        stripped = text.rstrip()
        if stripped:
            out[-1] = (kind, stripped)
            break
        out.pop()
    return out


def rows_for(flows: list) -> list[tuple[list[str], bool]]:
    """Table rows for flows already sorted newest first."""
    return [(cells(flow), flow.ended) for flow in flows]
