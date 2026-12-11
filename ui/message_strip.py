"""
ui/message_strip.py - The message strip: the latest messages in binary

Purpose:
    The bottom strip of a component's screen. It shows the component's
    latest messages, sent and received, as the bits that went over the wire,
    with each field coloured as in the PDF, so the structure of a message
    can be read at a glance.

What this file holds:
    - strip_parts(entry)   pure function: one bench HistoryEntry as a list
                           of (text, tag) pieces. Tested without a window
                           (tests/test_message_strip.py). One line reads:
                               time  arrow  bits of each byte  mark  note
                           The tag of a bit piece is the name of its field
                           from protocol.fields(); the colours are in
                           theme.FIELD_COLORS. The checksum byte has its own
                           tag, and a red one when the checksum is wrong.
    - MessageStrip, a card (CTkFrame) with:
        refresh(history)   draws the newest STRIP_ROWS entries of a
                           component's history, oldest first. Nothing is
                           redrawn unless the history changed, so it can be
                           called every 50 ms.
    - Marks: a green check for a good checksum, a red cross and "bad
      checksum" for a wrong one, "echo" for our own message coming back
      (the PC's own copy, not an answer), "not applied" for data the bench
      ignored. The arrow is green: right for To micro, left for To PC.

What this file does NOT do:
    It knows no bit positions: protocol.fields() says where each field is.
    It reads no bench and listens to no events: component_screen passes the
    history. It keeps no messages of its own.
"""

import customtkinter as ctk

import protocol
from component_log import format_time
from models import Direction
from ui import theme

STRIP_ROWS = 3                      # newest messages shown
ARROW_TO_MICRO = "\u2192"           # green, right (PDF)
ARROW_TO_PC = "\u2190"              # green, left (PDF)
TAG_CHECKSUM, TAG_CHECKSUM_BAD = "checksum", "checksum_bad"


def _byte_pieces(index, value, spans, checksum_ok):
    """Cut one byte's 8 bits into (bits, tag) pieces by its fields."""
    bits = format(value, "08b")
    tags = [""] * 8
    for byte, first, end, name in spans:
        if byte == index:
            for column in range(first, end):
                tags[column] = name
    if tags[0] == TAG_CHECKSUM and not checksum_ok:
        tags = [TAG_CHECKSUM_BAD] * 8
    pieces = []
    for bit, tag in zip(bits, tags):
        if pieces and pieces[-1][1] == tag:
            pieces[-1] = (pieces[-1][0] + bit, tag)
        else:
            pieces.append((bit, tag))
    return pieces


def strip_parts(entry):
    """One bench HistoryEntry as the (text, tag) pieces of a strip line.

    Args:
        entry: a bench_core.HistoryEntry (its message may have no bytes).

    Returns:
        A list of (text, tag). Tags: "time", "arrow", "note", "ok", "bad",
        "echo", a field name from protocol.fields(), "checksum",
        "checksum_bad", or "" for plain text.
    """
    message = entry.message
    when = format_time(entry.time)[11:]
    if message is not None and message.direction == Direction.TO_CONVERTER:
        arrow = ARROW_TO_MICRO
    elif message is not None and message.direction == Direction.TO_PC:
        arrow = ARROW_TO_PC
    else:
        arrow = "\u00b7"
    parts = [(when, "time"), ("  ", ""), (arrow, "arrow"), ("  ", "")]

    raw = message.raw if message is not None else b""
    spans = protocol.fields(raw)
    for index, value in enumerate(raw):
        if index:
            parts.append((" ", ""))
        parts.extend(_byte_pieces(index, value, spans, message.checksum_ok))
    if not raw:
        parts.append((entry.text, "note"))

    if message is not None and raw:
        if message.checksum_ok:
            parts.append(("  \u2713", "ok"))
        else:
            parts.append(("  \u2717 bad checksum", "bad"))
    if message is not None and message.echo:
        parts.append(("  echo", "echo"))
    elif entry.warning and message is not None and message.checksum_ok:
        parts.append(("  not applied", "note"))
    return parts


class MessageStrip(ctk.CTkFrame):
    """The strip of coloured binary messages."""

    def __init__(self, parent):
        super().__init__(
            parent, fg_color=theme.SURFACE, border_width=1,
            border_color=theme.BORDER, corner_radius=theme.CARD_RADIUS)
        self._drawn = None          # (count, last entry) as drawn
        self.columnconfigure(0, weight=1)
        pad = theme.CARD_PAD
        ctk.CTkLabel(
            self, text="MESSAGE STRIP", anchor="w", text_color=theme.TEXT_FAINT,
            font=theme.ui_font(theme.SIZE_SMALL, bold=True)
        ).grid(row=0, column=0, sticky="w", padx=pad, pady=(8, 0))
        self._box = ctk.CTkTextbox(
            self, fg_color=theme.BG, border_width=1, border_color=theme.BORDER,
            text_color=theme.TEXT, font=theme.mono_font(theme.SIZE_LOG),
            wrap="none", state="disabled", height=STRIP_ROWS * 20 + 8)
        self._box.grid(row=1, column=0, sticky="ew", padx=pad, pady=(0, 10))
        tags = {name: {"background": colour, "foreground": theme.FIELD_TEXT}
                for name, colour in theme.FIELD_COLORS.items()}
        tags[TAG_CHECKSUM] = {"background": theme.CHECKSUM_FILL,
                              "foreground": theme.FIELD_TEXT}
        tags[TAG_CHECKSUM_BAD] = {"background": theme.CHECKSUM_BAD_FILL,
                                  "foreground": theme.RED}
        tags.update({
            "time": {"foreground": theme.TEXT_MUTED},
            "arrow": {"foreground": theme.GREEN},
            "ok": {"foreground": theme.GREEN},
            "bad": {"foreground": theme.RED},
            "echo": {"foreground": theme.TEXT_FAINT},
            "note": {"foreground": theme.AMBER},
        })
        for name, options in tags.items():
            self._box.tag_config(name, **options)

    def refresh(self, history):
        """Draw the newest messages of a component's history (a deque)."""
        entries = list(history)[-STRIP_ROWS:]
        shown = (len(history), entries[-1] if entries else None)
        if shown == self._drawn:
            return
        self._drawn = shown
        box = self._box
        box.configure(state="normal")
        box.delete("1.0", "end")
        for number, entry in enumerate(entries):
            for text, tag in strip_parts(entry):
                box.insert("end", text, tag or ())
            if number < len(entries) - 1:
                box.insert("end", "\n")
        box.configure(state="disabled")