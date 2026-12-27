"""Shared colour palette for Skydive-mini.

One source of truth so the launcher window, the blob overlay and the
status bar stay visually consistent. Import from here instead of
hardcoding hex strings anywhere else.
"""

# ---- core surfaces ----
BG = "#080f1e"        # window background
SURFACE = "#101c30"   # cards / panels
INPUT = "#0a1425"     # entries / text boxes
FG = "#f1f6ff"        # primary text
MUTED = "#a7b9d3"     # secondary text
DIM = "#879cb9"        # hints (raised from #52525b for WCAG AA contrast)
ZINC = "#213657"      # neutral buttons (caret etc.)

RAIL = "#0b1527"
SELECTED = "#102f56"
SKY = "#55bcff"
GLOW = "#328cff"
STOP = "#cb364e"
# ---- semantic colours ----
ACCENT = "#7dd3fc"    # cyan accent (titles, listening)
GREEN = "#14532d"     # start / success
RED = "#7f1d1d"       # stop / danger
BLUE = "#1167ed"      # action buttons

# hover variants (lighter than their base)
GREEN_HI = "#1d6b3d"
RED_HI = "#a12626"
BLUE_HI = "#277afe"
ACCENT_HI = "#a5e2fd"

# status-text colours (readable on BG)
RED_TEXT = "#fca5a5"
GREEN_TEXT = "#86efac"
AMBER_TEXT = "#fcd34d"

FONT = "Consolas"
UI_FONT = "Segoe UI"
BORDER = "#263954"
HOVER = "#182b48"
ON_COLOR = "#ffffff"
STATUS_COLORS = {
    "info": MUTED, "error": RED_TEXT,
    "success": GREEN_TEXT, "done": GREEN_TEXT,
    "listening": ACCENT, "voice": ACCENT,
}


def _rgb(hex_color: str) -> tuple:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, r)):02x}{max(0, min(255, g)):02x}" \
           f"{max(0, min(255, b)):02x}"


def lighten(hex_color: str, amount: float = 0.25) -> str:
    """Blend a colour toward white by `amount` (0..1)."""
    r, g, b = _rgb(hex_color)
    return _hex(int(r + (255 - r) * amount),
                int(g + (255 - g) * amount),
                int(b + (255 - b) * amount))


def mix(hex_a: str, hex_b: str, t: float) -> str:
    """Linear interpolation between two colours; t=0 -> a, t=1 -> b."""
    ra, ga, ba = _rgb(hex_a)
    rb, gb, bb = _rgb(hex_b)
    return _hex(int(ra + (rb - ra) * t),
                int(ga + (gb - ga) * t),
                int(ba + (bb - ba) * t))


# ---- blob animation ramps (derived from the semantic colours so the
# blob and the launcher never drift apart) ----
LISTEN_RAMP = [mix(ACCENT, "#ffffff", t) for t in (0.45, 0.25, 0.0, 0.2, 0.4)]
SPEAK_RAMP = [mix(BLUE, "#ffffff", t) for t in (0.45, 0.25, 0.0, 0.2, 0.4)]
IDLE_RAMP = [mix(BLUE, ACCENT, t) for t in (0.5, 0.35, 0.2, 0.1, 0.0)]