"""
ui/counters.py - Displays the live communication counters.

Purpose:
    Displays the counters owned by MonitorCore:
        - Bytes received To PC
        - Bytes sent To micro
        - Time elapsed since the last chunk in each direction

This file only displays the values. It does not count bytes or
maintain a separate copy of the counters.
"""

import time


class CountersDisplay:
    """Refreshes the counter label using values from MonitorCore."""

    def __init__(self, core, label):
        """
        Args:
            core: The MonitorCore instance.
            label: The CTkLabel used to display the counters.
        """
        self.core = core
        self.label = label
        self._shown = None      # the text on screen, so unchanged text is not redrawn

    def refresh(self):
        """Update the label with the latest counter values."""

        counters = self.core.counters

        bytes_to_pc = counters.bytes_to_pc
        bytes_to_converter = counters.bytes_to_converter
        now = time.time()

        def ago(moment):
            if moment is None:
                return "—"
            return f"{max(0.0, now - moment):.1f} s ago"

        text = (
            f"To PC: {bytes_to_pc:,} bytes (last {ago(counters.last_to_pc_time)})"
            f"        To micro: {bytes_to_converter:,} bytes "
            f"(last {ago(counters.last_to_micro_time)})"
        )

        if text != self._shown:
            self.label.configure(text=text)
            self._shown = text