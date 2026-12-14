"""
ui/message_strip.py - The message strip: the conversation with a component

Purpose:
    The bottom strip of a component's screen. It lists the component's
    messages, sent and received, newest at the bottom, each as the bits that
    went over the wire (every field coloured as in the PDF) and in words.
    It is the readable record of a test (a command, then the answer) and the
    place where a fault shows up with its reason: a bad checksum, an echo,
    data that was not applied.

What this file holds:
    - strip_parts(entry)   pure function: one bench HistoryEntry as a list of
                           (text, tag) pieces. Tested without a window
                           (tests/test_message_strip.py). One line reads:
                               time  arrow  direction  bits  mark  words
                           The tag of a bit piece is the name of its field
                           from protocol.fields(); the colours are in
                           theme.FIELD_COLORS. The checksum byte has its own
                           tag, and a red one when the checksum is wrong. The
                           mark is a green check or a red cross. The words are
                           the message ("ESC/Motor Throttle 55") and, after
                           "!", the reason when the bench had one.
    - line_kind(entry)     LINE_BAD (checksum wrong, red), LINE_ECHO (our own
                           message coming back, grey), LINE_WARNING (not
                           applied, amber) or LINE_NORMAL. It colours the
                           direction and the words, not the bits.
    - MessageStrip, a card (CTkFrame) with:
        refresh(history)   adds the entries of a component's history that are
                           not drawn yet and keeps the newest SHOWN_MESSAGES.
                           It scrolls to the end only if the user was already
                           at the end, so reading older lines is not
                           interrupted. Cheap to call every 50 ms.
        clear()            empties the strip (another component was opened).
      The arrow is green: right for To micro, left for To PC.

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

SHOWN_MESSAGES = 200                # most lines kept in the strip
ARROW_TO_MICRO = "\u2192"           # green, right (PDF)
ARROW_TO_PC = "\u2190"              # green, left (PDF)
LINE_NORMAL, LINE_ECHO, LINE_WARNING, LINE_BAD = "normal", "echo", "warning", "bad"
TAG_CHECKSUM, TAG_CHECKSUM_BAD = "checksum", "checksum_bad"
MARK_OK, MARK_BAD = "\u2713", "\u2717"


def line_kind(entry):
    """How a history entry is coloured: LINE_BAD, LINE_ECHO, LINE_WARNING or LINE_NORMAL."""
    message = entry.message
    if message is not None and not message.checksum_ok:
        return LINE_BAD
    if message is not None and message.echo:
        return LINE_ECHO
    return LINE_WARNING if entry.warning else LINE_NORMAL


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
        entry: a bench_core.HistoryEntry (its message may be None).

    Returns:
        A list of (text, tag). Tags: "time", "arrow", "ok", a LINE_ kind, a
        field name from protocol.fields(), "checksum", "checksum_bad", or ""
        for plain text.
    """
    message = entry.message
    kind = line_kind(entry)
    direction = message.direction if message is not None else None
    if direction == Direction.TO_CONVERTER:
        arrow, word = ARROW_TO_MICRO, Direction.TO_CONVERTER.value
    elif direction == Direction.TO_PC:
        arrow, word = ARROW_TO_PC, Direction.TO_PC.value
    else:
        arrow, word = "\u00b7", ""
    parts = [(format_time(entry.time)[11:], "time"), ("  ", ""), (arrow, "arrow"),
             ("  ", ""), (f"{word:<8}", kind)]

    raw = message.raw if message is not None else b""
    spans = protocol.fields(raw)
    for index, value in enumerate(raw):
        parts.append(("  " if index == 0 else " ", ""))
        parts.extend(_byte_pieces(index, value, spans, message.checksum_ok))
    if raw:
        parts.append(("  " + (MARK_OK if message.checksum_ok else MARK_BAD),
                      "ok" if message.checksum_ok else LINE_BAD))
    parts.append(("  " + entry.text, kind))
    if entry.warning:
        parts.append((f"   ! {entry.warning}", kind))
    return parts


class MessageStrip(ctk.CTkFrame):
    """The scrolling list of coloured binary messages."""

    def __init__(self, parent):
        super().__init__(
            parent, fg_color=theme.SURFACE, border_width=1,
            border_color=theme.BORDER, corner_radius=theme.CARD_RADIUS)
        self._drawn_last = None     # the newest entry drawn
        self._drawn_count = 0       # lines in the box
        pad = theme.CARD_PAD
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        ctk.CTkLabel(
            self, text="MESSAGE STRIP", anchor="w", text_color=theme.TEXT_FAINT,
            font=theme.ui_font(theme.SIZE_SMALL, bold=True)
        ).grid(row=0, column=0, sticky="w", padx=pad, pady=(8, 0))
        self._box = ctk.CTkTextbox(
            self, fg_color=theme.BG, border_width=1, border_color=theme.BORDER,
            text_color=theme.TEXT, font=theme.mono_font(theme.SIZE_LOG),
            wrap="none", state="disabled", height=60)
        self._box.grid(row=1, column=0, sticky="nsew", padx=pad, pady=(0, 10))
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
            LINE_NORMAL: {"foreground": theme.TEXT},
            LINE_ECHO: {"foreground": theme.TEXT_FAINT},
            LINE_WARNING: {"foreground": theme.AMBER},
            LINE_BAD: {"foreground": theme.RED},
        })
        for name, options in tags.items():
            self._box.tag_config(name, **options)

    def clear(self):
        """Empty the strip."""
        self._box.configure(state="normal")
        self._box.delete("1.0", "end")
        self._box.configure(state="disabled")
        self._drawn_last, self._drawn_count = None, 0

    def refresh(self, history):
        """Draw the entries of a component's history that are not drawn yet."""
        entries = list(history)[-SHOWN_MESSAGES:]
        start = 0
        if self._drawn_last is not None:
            for index in range(len(entries) - 1, -1, -1):
                if entries[index] is self._drawn_last:
                    start = index + 1
                    break
            else:
                self.clear()                # the last drawn line fell out of the history
        new = entries[start:]
        if not new:
            return
        box = self._box
        at_bottom = box.yview()[1] >= 0.999
        box.configure(state="normal")
        for entry in new:
            for text, tag in strip_parts(entry):
                box.insert("end", text, tag or ())
            box.insert("end", "\n")
        self._drawn_count += len(new)
        extra = self._drawn_count - SHOWN_MESSAGES
        if extra > 0:                       # keep the box bounded
            box.delete("1.0", f"{extra + 1}.0")
            self._drawn_count = SHOWN_MESSAGES
        box.configure(state="disabled")
        self._drawn_last = new[-1]
        if at_bottom:
            box.see("end")