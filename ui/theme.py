"""
ui/theme.py - Colours, fonts, sizes and spacing for the window

Purpose:
    The only list of colours, fonts and spacing in the app. Every panel
    reads from here, so changing the look means editing this file only.
    Values follow STRUCTURE.md ("Look of the window").

What this file holds:
    - Window title and sizes (starts 1200 x 880, minimum 1140 x 820)
    - Light palette: white page, pale-blue cards, blue borders, navy text
    - Blue header band (HEADER_*) and its navigation buttons (NAV_*)
    - State colours: connected green, disconnected/idle grey, error red,
      timeout amber, accent blue
    - PILL_COLORS: pill background and text colour for each connection state
    - LINK_COLORS: pill colours for a component's link code (00, 01, 10, 11)
    - FIELD_COLORS: the message strip's field colours, as in the PDF
    - PLOT_COLORS: the colours of the analysis plot's series
    - COMM_COLORS: text colour for each communication state
    - DIRECTION_COLORS: one colour per direction (cyan to the PC, violet to
      the converter), used by the diagram light and the log rows
    - Button colours: one (normal, hover) pair per button
    - Diagram colours: box fill, box outline, and the line when resting
    - Fonts: Segoe UI for labels (ui_font) and Consolas for hex and log
      text (mono_font); the log table uses the smaller SIZE_LOG
    - Spacing: 18 px card padding, 14 px gap, 16 px corner radius
    - mix(): blends two colours, used to fade the moving light

What this file does NOT do:
    It draws nothing and creates no widgets.
"""

from models import CommState, ConnectionState, Direction, LinkCode

# ----- window -----
APPEARANCE_MODE = "light"
WINDOW_TITLE = "Protocol monitor"
WINDOW_WIDTH = 1200
WINDOW_HEIGHT = 880
WINDOW_MIN_WIDTH = 1140
WINDOW_MIN_HEIGHT = 820

# ----- page and cards -----
BG = "#FFFFFF"            # white page
SURFACE = "#F3F7FD"       # cards: a very pale blue
SURFACE_ALT = "#E9F0FB"   # every second log row
TABLE_HEAD = "#DCE8F8"    # log column header band
BORDER = "#C9D9EF"
BUTTON_HOVER = "#E2ECFA"

# ----- header band and navigation -----
HEADER_BG = "#1456C8"     # the blue band at the top of the window: left end
HEADER_BG2 = "#3A8BFF"    # ...and its right end (the band is a gradient)
HEADER_TEXT = "#FFFFFF"
NAV_ACTIVE = ("#FFFFFF", "#1456C8")      # (background, text) of the open screen
NAV_IDLE = ("#2F6FDC", "#FFFFFF")        # (background, text) of the others
NAV_IDLE_HOVER = "#4A84E8"

# ----- text -----
TEXT = "#0F2747"
LOG_TEXT = "#000000"      # message log rows
TEXT_MUTED = "#4F6585"
TEXT_FAINT = "#8A9BB5"

# ----- state colours -----
ACCENT = "#1F6FEB"        # primary emphasis
GREY = "#6B7A90"          # disconnected, idle
GREEN = "#1F9D55"         # connected
RED = "#D6453D"           # error
AMBER = "#C27C0E"         # timeout

# soft backgrounds for the status pill and the coloured boxes
GREY_SOFT = "#E8EDF4"
BLUE_SOFT = "#DCE9FD"
GREEN_SOFT = "#DDF3E6"
RED_SOFT = "#FBE3E1"

# (background, text) for the connection pill
PILL_COLORS = {
    ConnectionState.DISCONNECTED: (GREY_SOFT, GREY),
    ConnectionState.DETECTED: (BLUE_SOFT, ACCENT),
    ConnectionState.CONNECTED: (GREEN_SOFT, GREEN),
    ConnectionState.ERROR: (RED_SOFT, RED),
}

# text colour for the communication state
COMM_COLORS = {
    CommState.IDLE: GREY,
    CommState.ACTIVE: ACCENT,
    CommState.TIMEOUT: AMBER,
}

# (background, text) for a component's link code
LINK_COLORS = {
    LinkCode.NONE: (GREY_SOFT, GREY),
    LinkCode.RECEIVE_ONLY: (BLUE_SOFT, ACCENT),
    LinkCode.SEND_ONLY: (BLUE_SOFT, ACCENT),
    LinkCode.BOTH: (GREEN_SOFT, GREEN),
}

# ----- directions -----
DIRECTION_COLORS = {
    Direction.TO_PC: "#0B8FB5",          # teal blue
    Direction.TO_CONVERTER: "#6B4FD8",   # violet
    Direction.BOTH: ACCENT,
}

# ----- buttons: (normal, hover) -----
BUTTON_TEXT = "#FFFFFF"
BTN_CLEAR = ("#1F6FEB", "#3B82F2")
BTN_PAUSE = ("#1F6FEB", "#3B82F2")
BTN_RESUME = ("#0B4FC4", "#1F63D6")
BTN_SAVE = ("#1F6FEB", "#3B82F2")
BTN_SCROLL_ON = ("#0B4FC4", "#1F63D6")
BTN_SCROLL_OFF = ("#7FA8F0", "#6C98E8")

# ----- message strip: the colours of the fields, as in the PDF -----
# Keys are the field names protocol.fields() returns. The PDF colours the
# header bits (connection red, GPS magenta, ESC/Motor green, Lidar cyan,
# Strobes grey), the package pairs (Strobes red, GPS magenta, ESC/Motor green,
# Lidar cyan) and the information bits (RPM red). Throttle is amber: the PDF
# gives it no bit yet. "value" has no colour.
FIELD_COLORS = {
    "connection": "#F26B6B",
    "gps": "#E27AE2", "esc_motor": "#5FD068", "lidar": "#57D8E8", "strobes": "#B4BCC8",
    "strobes_link": "#F26B6B", "gps_link": "#E27AE2",
    "esc_motor_link": "#5FD068", "lidar_link": "#57D8E8",
    "rpm": "#F26B6B", "throttle": "#F5B942",
}
FIELD_TEXT = "#000000"               # the bits on a coloured field
CHECKSUM_FILL = BLUE_SOFT            # the checksum byte, when it is right
CHECKSUM_BAD_FILL = RED_SOFT         # ...and when it is wrong

# ----- analysis plot: one colour per series, in order of first appearance -----
PLOT_COLORS = ("#1F6FEB", "#E8890C", "#1F9D55", "#8A4FD6")

# ----- diagram -----
BOX_FILL = "#EAF1FB"
BOX_OUTLINE = "#9FB8DD"
LINE_REST = "#9DB3D3"
LINE_CONNECTED = GREEN
LINE_ERROR = RED

# ----- fonts -----
FONT_UI = "Segoe UI"
FONT_MONO = "Consolas"

SIZE_SMALL = 12
SIZE_BODY = 14
SIZE_LARGE = 18
SIZE_LOG = 13             # the log table is a size smaller than the rest


def ui_font(size=SIZE_BODY, bold=False):
    """Return a label font as a (family, size, weight) tuple."""
    return (FONT_UI, size, "bold" if bold else "normal")


def mono_font(size=SIZE_BODY, bold=False):
    """Return the fixed-width font used for hex and log text."""
    return (FONT_MONO, size, "bold" if bold else "normal")


def mix(colour_a, colour_b, amount):
    """Blend two '#RRGGBB' colours.

    Args:
        colour_a: the colour at amount 0.
        colour_b: the colour at amount 1.
        amount: 0.0 to 1.0 (values outside are clamped).
    """
    amount = max(0.0, min(1.0, amount))
    a = [int(colour_a[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(colour_b[i:i + 2], 16) for i in (1, 3, 5)]
    r, g, bl = (round(x + (y - x) * amount) for x, y in zip(a, b))
    return f"#{r:02X}{g:02X}{bl:02X}"


# ----- spacing and shape -----
PAD = 20              # outside edge of the window
GAP = 14              # between cards
CARD_PAD = 18         # inside a card
CARD_RADIUS = 16
BUTTON_HEIGHT = 40
BUTTON_RADIUS = 10