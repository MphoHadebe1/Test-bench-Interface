"""
tests/test_analysis_panel.py - Checks the analysis panel (step 3.7)

Purpose:
    Part A proves the pure helpers of ui/component_screen.py with no window:
    plot_coords (scaling, a flat series, cutting a long series down without
    losing a spike; it positions the trend line) and the statistics text.
    Part B builds the real AnalysisPanel on a real SeriesStore and drives it:
    the list of series, plotting them with matplotlib, the statistics, ticking a
    series off, new data arriving, and a component with no data. It needs a display; with
    none it says so and skips, and Part A still decides pass or fail.
    On Linux without a screen, run it as:  xvfb-run -a python -m tests.test_analysis_panel

How to run (from the protocol_monitor folder):
    python -m tests.test_analysis_panel
    or, if that import path fails:
    python tests/test_analysis_panel.py

What this file does NOT do:
    It uses no COM port, no bench and no files.
"""

import os
import sys
import time

# Lets this file also run directly by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import Component, InfoKind  # noqa: E402
from series_store import SeriesKey, SeriesStats, SeriesStore, Source  # noqa: E402
from ui import component_screen as cs  # noqa: E402

ESC = Component.ESC_MOTOR
_failed = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        _failed.append(name)


def part_a():
    box = (0, 0, 100, 50)
    check("plot_coords: the first point is bottom left, the last top right",
          cs.plot_coords([(0, 10), (5, 20)], 0, 5, 10, 20, box) == [0, 50, 100, 0])
    check("plot_coords: a time range of zero puts the point in the middle",
          cs.plot_coords([(3, 10)], 3, 3, 0, 20, box) == [50, 25])
    check("plot_coords: a flat value is drawn halfway up",
          cs.plot_coords([(0, 7), (5, 7)], 0, 5, 7, 7, box) == [0, 25, 100, 25])
    check("plot_coords: no points, no coordinates", cs.plot_coords([], 0, 1, 0, 1, box) == [])

    long = [(i, 0) for i in range(1000)]
    long[500] = (500, 100)                                  # one spike
    coords = cs.plot_coords(long, 0, 999, 0, 100, box)
    check("plot_coords: a long series is cut to a few points per pixel column",
          4 <= len(coords) // 2 <= 4 * 101)
    check("plot_coords: the cut series keeps its spike and its last point",
          min(coords[1::2]) == 0 and coords[-2] == 100)
    check("plot_coords: the cut series keeps its order in x",
          coords[0::2] == sorted(coords[0::2]))

    stats = SeriesStats(count=3, latest=2200, minimum=1200, maximum=2200,
                        average=1633.3333, rate=1.5)
    check("stats_text: both lines show the numbers",
          cs.stats_text(stats) == "latest 2200   min 1200   max 2200\n"
                                  "avg 1633.3   count 3   rate 1.5/s")
    check("stats_text: a missing rate is a dash",
          cs.stats_text(SeriesStats(count=1, latest=5, minimum=5, maximum=5,
                                    average=5.0)).endswith(f"rate {cs.NO_VALUE}"))


def plotted(panel):
    """The lines on the plot, across both axes: [(x values, y values, marker, colour)]."""
    return [(list(line.get_xdata()), list(line.get_ydata()), line.get_marker(), line.get_color())
            for axis in panel._figure.axes for line in axis.lines]


def wait(root, seconds):
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.01)


def part_b():
    try:
        import customtkinter as ctk
        root = ctk.CTk()
        root.geometry("420x560")
    except Exception as error:      # no display
        print(f"SKIP  Part B needs a display ({type(error).__name__}); Part A decides")
        return
    try:
        store = SeriesStore()
        panel = cs.AnalysisPanel(root, store)
        panel.pack(fill="both", expand=True)
        panel.show_component(ESC)
        root.update()
        check("no data: the quiet sentence shows and there is no plot",
              panel._empty.winfo_ismapped() and not panel._plot_widget.winfo_ismapped())

        for step in range(4):
            store.add(ESC, InfoKind.THROTTLE, Source.SENT, 100.0 + step, 10 * step)
            store.add(ESC, InfoKind.RPM, Source.RECEIVED, 100.1 + step, 400 * step)
        panel.refresh()
        wait(root, 0.5)
        labels = [row.box.cget("text") for row in panel._rows.values()]
        check("the available series are listed", labels == ["RPM (received)", "Throttle (sent)"])
        check("with data the sentence is gone and the plot shows",
              not panel._empty.winfo_ismapped() and panel._plot_widget.winfo_ismapped())
        lines = plotted(panel)
        rpm = panel._rows[SeriesKey(InfoKind.RPM, Source.RECEIVED)]
        check("both series are plotted, each against its own axis",
              len(lines) == 2 and len(panel._figure.axes) == 2)
        check("each line has the series' values, time counted from the first point",
              lines[0][1] == [0, 400, 800, 1200] and lines[1][1] == [0, 10, 20, 30]
              and abs(lines[0][0][0] - 0.1) < 1e-9 and lines[1][0][0] == 0)
        check("a short series gets dots, and each line has its series colour",
              all(line[2] == "o" for line in lines) and lines[0][3] == rpm.colour)
        check("the picture really reached the screen (the figure was drawn)",
              panel._plot.get_tk_widget().winfo_width() > 100)

        expected = cs.stats_text(store.stats(ESC, InfoKind.RPM, Source.RECEIVED))
        check("the statistics match the series",
              rpm.stats.cget("text") == f"RPM (received)\n{expected}"
              and "max 1200" in expected and "count 4" in expected)

        rpm.var.set(False)
        panel._redraw()
        root.update()
        check("ticking a series off removes its line and its statistics",
              len(plotted(panel)) == 1 and plotted(panel)[0][1] == [0, 10, 20, 30]
              and not rpm.stats.winfo_ismapped())
        rpm.var.set(True)
        panel._redraw()

        store.add(ESC, InfoKind.RPM, Source.RECEIVED, 110.0, 2000)
        panel.refresh()
        wait(root, 0.5)
        check("new data arriving updates the plot and the statistics",
              plotted(panel)[0][1][-1] == 2000 and "count 5" in rpm.stats.cget("text"))

        for row in panel._rows.values():
            row.var.set(False)
        panel._redraw()
        check("nothing ticked: no line, and a hint instead", plotted(panel) == [])

        panel.show_component(Component.GPS)
        root.update()
        check("another component with no data shows the quiet sentence again",
              panel._empty.winfo_ismapped() and panel._rows == {})
    finally:
        root.destroy()


def main():
    part_a()
    part_b()
    print()
    if _failed:
        print(f"{len(_failed)} check(s) FAILED")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()