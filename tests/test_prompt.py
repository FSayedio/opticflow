from opticflow.prompt import APPLY, CANCEL, CHANGED, ESC, KeyReader, LineEditor


def test_keys_skip_escape_sequences():
    reader = KeyReader()
    assert reader.feed(b"f\x1b[Aab\x1bOBc") == ["f", "a", "b", "c"]
    assert reader.feed(b"\x1b[1;5Cx") == ["x"]


def test_lone_esc_is_a_key():
    assert KeyReader().feed(b"\x1b") == [ESC]
    assert KeyReader().feed(b"\x1bq") == [ESC, "q"]


def test_sequence_split_across_reads():
    reader = KeyReader()
    assert reader.feed(b"\x1b[1;") == []
    assert reader.feed(b"5Dz") == ["z"]


def test_utf8_split_across_reads():
    reader = KeyReader()
    encoded = "é".encode()
    assert reader.feed(encoded[:1]) == []
    assert reader.feed(encoded[1:]) == ["é"]


def type_into(editor, text):
    return [editor.key(char) for char in text]


def test_typing_backspace_ctrl_u_enter():
    editor = LineEditor("filter: ")
    assert type_into(editor, "udq") == [CHANGED] * 3
    assert editor.key("\x7f") == CHANGED
    type_into(editor, "p")
    assert editor.text == "udp"
    assert editor.key("\x15") == CHANGED and editor.text == ""
    assert editor.key("\x7f") is None
    assert editor.key("\x15") is None
    type_into(editor, "tls")
    assert editor.key("\r") == APPLY
    assert editor.text == "tls"


def test_esc_cancels_and_controls_are_ignored():
    editor = LineEditor("a: ", "30")
    assert editor.key("\x01") is None
    assert editor.key("\t") is None
    assert editor.key(ESC) == CANCEL
    assert editor.key("\n") == APPLY


def test_display_shows_the_end_of_long_input():
    editor = LineEditor("filter: ", "x" * 50 + "END")
    assert editor.display(None) == "filter: " + "x" * 50 + "END_"
    shown = editor.display(30)
    assert len(shown) <= 29
    assert shown.startswith("filter: <") and shown.endswith("END_")
    assert LineEditor("f: ", "ab").display(80) == "f: ab_"
