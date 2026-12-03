"""Keys from the terminal: single-key commands, and a one-line editor for prompts.

Both work on raw bytes as they arrive from a terminal in cbreak mode, so they
can be tested by feeding bytes, without a terminal.
"""

from __future__ import annotations

import codecs

ESC = "\x1b"
APPLY = "apply"
CANCEL = "cancel"
CHANGED = "changed"


class KeyReader:
    """Turns bytes into keys, skipping escape sequences such as arrow keys.

    An Esc that ends a read, or is followed by an ordinary character, is the
    Esc key itself. ``ESC [`` starts a sequence that ends at a byte from ``@``
    to ``~``; ``ESC O`` is followed by one more character.
    """

    NORMAL, CSI, SS3 = range(3)

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._state = self.NORMAL

    def feed(self, data: bytes) -> list[str]:
        text = self._decoder.decode(data)
        keys: list[str] = []
        index = 0
        while index < len(text):
            char = text[index]
            index += 1
            if self._state == self.CSI:
                if "@" <= char <= "~":
                    self._state = self.NORMAL
                continue
            if self._state == self.SS3:
                self._state = self.NORMAL
                continue
            if char == ESC and index < len(text) and text[index] in "[O":
                self._state = self.CSI if text[index] == "[" else self.SS3
                index += 1
                continue
            keys.append(char)
        return keys


class LineEditor:
    """The text typed after f or a, with the usual editing keys.

    Enter applies, Esc cancels, Backspace deletes a character, Ctrl-U clears.
    Other control characters are ignored.
    """

    def __init__(self, label: str, text: str = "") -> None:
        self.label = label
        self.text = text

    def key(self, char: str) -> str | None:
        """Handle one key. Returns APPLY, CANCEL, CHANGED or None."""
        if char in ("\r", "\n"):
            return APPLY
        if char == ESC:
            return CANCEL
        if char in ("\x7f", "\b"):
            if self.text:
                self.text = self.text[:-1]
                return CHANGED
            return None
        if char == "\x15":  # Ctrl-U
            if self.text:
                self.text = ""
                return CHANGED
            return None
        if char < " " or char == "\x7f":
            return None
        self.text += char
        return CHANGED

    def display(self, width: int | None) -> str:
        """The prompt line, showing only the end of the text if it is too long."""
        line = f"{self.label}{self.text}_"
        if width is None or len(line) <= width - 1:
            return line
        room = width - 1 - len(self.label) - 2  # "<" before, "_" after
        tail = self.text[-room:] if room > 0 else ""
        return f"{self.label}<{tail}_"[: max(1, width - 1)]
