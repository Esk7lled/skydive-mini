"""Instant commands: a small English grammar matched before any model call.

Ported (simplified) from Freefall's `instant.py`. A match becomes ordinary
command lines that run through the safety gate exactly like lines a model
wrote — no model, network or key is needed for a match:

    scroll up|down [N] | page down | scroll down 2 pages
    next tab | previous tab
    zoom in | zoom out
    find | go back | go forward | reload | new tab | undo
    press <key chord>
    click | double click | right click   (at the pointer)
    type <text>
    open <app or folder>
    again | a little more                 (repeat the last scroll, within 15 s)

Anything else — including a phrase that only looks like one of these
("open the settings and turn on dark mode") — returns None and goes to the
model as a task.
"""

from __future__ import annotations

import re
import time
from commands import quote

REPEAT_WINDOW_S = 15.0
NOTCH_PX = 120          # one scroll notch: 3 lines of 40 px
DEFAULT_NOTCHES = 3
MAX_NOTCHES = 30
PAGE_FRACTION = 0.85    # a page: this much of the frame height

# Words that make a phrase a task for the model rather than an instant command.
_TASKY = re.compile(
    r"\b(and|then|into|onto|to|with|for|from|at|about|after|before|until|"
    r"so|that|which|if)\b|[,;:!?]", re.I)
_SCROLL = re.compile(
    r"^scroll\s+(up|down)(?:\s+(?:by\s+)?(\d{1,3})"
    r"(?:\s+(?:times|notches|steps|lines))?|\s+(?:a\s+(?:little\s+)?bit"
    r"|a\s+little|a\s+lot|more))?$", re.I)
_PAGE_SCROLL = re.compile(
    r"^(?:scroll|go|move)\s+(up|down)\s+(?:by\s+)?"
    r"(?:(half)\s+(?:a\s+|of\s+a\s+)?|"
    r"(?:a|one|two|three|four|five|\d{1,2})\s+(?:full\s+|whole\s+|entire\s+)?)"
    r"(?:page|screen)s?$", re.I)
_PAGE_KEY = re.compile(r"^page\s+(up|down)$", re.I)
_TAB = re.compile(r"^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?"
                  r"(next|previous|prev)\s+tab$", re.I)
_ZOOM = re.compile(r"^zoom\s+(in|out)$", re.I)
_CLICK = re.compile(r"^(?:(double|right)[\s-]+)?click"
                    r"(?:\s+(?:here|there|it|that))?$", re.I)
_PRESS = re.compile(r"^press\s+([a-z0-9 +_-]{1,40})$", re.I)
_TYPE = re.compile(r"^type\s+(.{1,200})$", re.I)
_OPEN = re.compile(r"^open\s+([\w .'&+~/-]{1,60})$", re.I)
_REPEAT = re.compile(r"^(?:(again|once\s+more|one\s+more\s+time|"
                     r"keep\s+(?:going|scrolling)|scroll\s+more|more)"
                     r"|((?:a\s+)?(?:little|tiny|bit|wee)(?:\s+bit)?"
                     r"\s+more))$", re.I)
_SHORTCUT_PHRASES = {
    "find": r"find|find\s+(?:on|in)\s+(?:this\s+|the\s+)?page"
            r"|(?:open|show)\s+(?:the\s+)?find(?:\s+bar)?",
    "back": r"(?:go\s+)?back|go\s+back\s+a\s+page",
    "forward": r"go\s+forward",
    "reload": r"(?:reload|refresh)(?:\s+(?:the|this)\s+page)?",
    "new_tab": r"(?:open\s+)?(?:a\s+)?new\s+tab",
    "undo": r"undo(?:\s+(?:that|it|this))?",
}
_SHORTCUT = re.compile("^(?:" + "|".join(
    f"(?P<{name}>{rx})" for name, rx in _SHORTCUT_PHRASES.items()) + ")$",
    re.I)
_SHORTCUT_KEYS = {"find": "ctrl+f", "back": "alt+left",
                  "forward": "alt+right", "reload": "ctrl+r",
                  "new_tab": "ctrl+t", "undo": "ctrl+z"}


def _pointer() -> "tuple[int, int]":
    try:
        import pyautogui
        x, y = pyautogui.position()
        return int(x), int(y)
    except Exception:  # noqa: BLE001
        return 0, 0


def _scroll_lines(direction: int, notches: float) -> int:
    """Signed wheel clicks: positive = up. One notch is 3 lines."""
    if notches <= 0:
        return 0
    return direction * int(round(notches * 3))


def _open_name(low: str):
    """The name in a bare `open <name>` utterance, or None. Shared by
    `match` and `open_name` so both agree on what counts as an open."""
    m = _OPEN.match(low)
    if m and not _TASKY.search(m.group(1)):
        return m.group(1).strip()
    return None


def open_name(text: str):
    """The name if `text` is a bare `open <name>` command, else None.
    Used by the agent to route opens through the model (keyboard search)
    first, keeping the instant alias-open as a fallback."""
    s = (text or "").strip().strip(".!")
    return _open_name(s.lower()) if s else None


def match(text: str, *, last_scroll: "tuple[float, int] | None" = None,
          frame_h: int = 1080) -> "list[str] | None":
    """The instant command `text` asks for as command lines, or None (send
    it to the model as a task)."""
    s = (text or "").strip().strip(".!")
    if not s:
        return None
    low = s.lower()

    # --- scroll up/down N, page down, half a page ---
    m = _SCROLL.match(low)
    if m:
        direction = -1 if m.group(1) == "down" else 1
        if m.group(2):
            notches = min(int(m.group(2)), MAX_NOTCHES)
        else:
            notches = DEFAULT_NOTCHES
        dy = _scroll_lines(direction, notches)
        px, py = _pointer()
        return [f"scroll {px} {py} 0 {dy}"]

    m = _PAGE_SCROLL.match(low)
    if m:
        direction = -1 if m.group(1) == "down" else 1
        if m.group(2):  # half
            notches = 0.5 * frame_h * PAGE_FRACTION / NOTCH_PX / 3
        else:
            notches = 1.0
        dy = _scroll_lines(direction, notches)
        px, py = _pointer()
        return [f"scroll {px} {py} 0 {dy}"]

    if _PAGE_KEY.match(low):
        direction = -1 if "down" in low else 1
        dy = _scroll_lines(direction, frame_h * PAGE_FRACTION / NOTCH_PX / 3)
        px, py = _pointer()
        return [f"scroll {px} {py} 0 {dy}"]

    # --- tabs ---
    if _TAB.match(low):
        nxt = low.split()[0] if not low.startswith(("go", "switch")) else \
            low.split()[-2]
        combo = "ctrl+tab" if "next" in low or nxt.startswith("next") \
            else "ctrl+shift+tab"
        return [f"press {combo}"]

    # --- zoom ---
    if _ZOOM.match(low):
        return [f"press ctrl+{'=' if 'in' in low else '-'}"]

    # --- browser shortcuts ---
    m = _SHORTCUT.match(low)
    if m:
        name = m.lastgroup
        return [f"press {_SHORTCUT_KEYS[name]}"]

    # --- press <chord> ---
    m = _PRESS.match(low)
    if m:
        chord = re.sub(r"\bcontrol\b", "ctrl", m.group(1))
        chord = re.sub(r"\bwindows(?: key)?\b", "win", chord)
        chord = re.sub(r"\b(page|back) (up|down|space)\b", r"\1\2", chord)
        chord = re.sub(r"\s*\+\s*|\s+plus\s+", "+", chord)
        chord = re.sub(r"\b(ctrl|shift|alt|win)\s+", r"\1+", chord)
        if " " not in chord:
            return [f"press {chord}"]
        return None

    # --- click at the pointer ---
    m = _CLICK.match(low)
    if m:
        px, py = _pointer()
        if m.group(1):
            verb = "double" if m.group(1) == "double" else "click"
            if verb == "click":
                return [f"click {px} {py} right"]
            return [f"{verb} {px} {py}"]
        return [f"click {px} {py}"]

    # --- type <text> ---
    m = _TYPE.match(s)
    if m and not _TASKY.search(m.group(1)):
        body = m.group(1).strip()
        if len(body) <= 200:
            return [f"type {quote(body)}"]

    # --- open <app> ---
    name = _open_name(low)
    if name:
        return [f'open "{name}"']

    # --- again: repeat the last scroll within 15 s ---
    if _REPEAT.match(low) and last_scroll:
        t, dy = last_scroll
        if time.monotonic() - t <= REPEAT_WINDOW_S:
            scale = 0.5 if "little" in low or "tiny" in low or "bit" in low \
                else 1.0
            px, py = _pointer()
            return [f"scroll {px} {py} 0 {int(round(dy * scale))}"]

    return None
