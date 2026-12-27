"""Read-only window-hierarchy probe (Win32 enumeration, not the UIA COM tree).

Enumerates visible top-level windows and their child controls, reporting
text, class, bounds and enabled state. This gives the agent structured
interface information (button names, field labels, positions) without a
screenshot when the information is available — vision remains the
fallback. Read-only by design: this module never sends input.

Honest scope: this is Win32 `EnumChildWindows` enumeration, not a full
UI Automation accessibility tree. Controls that only expose their name
through UIA (e.g. many modern web/app controls) will not appear here;
the agent must fall back to vision for those. Enable with `"uia": true`
in config.json (default off).
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

# Classes worth reporting even when they have no window text (buttons and
# edit fields often carry their label only through UIA).
_INTERESTING_CLASSES = {
    "button", "edit", "combobox", "listbox", "treeview32", "syslistview32",
    "sysheader32", "tabcontrol", "richedit20w", "richedit20a", "msctls_updown32",
}


def _window_text(hwnd) -> str:
    try:
        import win32gui
        return win32gui.GetWindowText(hwnd) or ""
    except Exception:  # noqa: BLE001
        return ""


def _window_class(hwnd) -> str:
    try:
        import win32gui
        return win32gui.GetClassName(hwnd) or ""
    except Exception:  # noqa: BLE001
        return ""


def _window_rect(hwnd):
    try:
        import win32gui
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        return (left, top, right, bottom)
    except Exception:  # noqa: BLE001
        return None


def _enabled(hwnd) -> bool:
    try:
        import win32gui
        return bool(win32gui.IsWindowEnabled(hwnd))
    except Exception:  # noqa: BLE001
        return True


def list_controls(hwnd=None, max_children: int = 40, max_depth: int = 2) -> list:
    """Return a compact list of visible controls for `hwnd` (default: the
    foreground window). Each entry: {"text", "class", "rect", "enabled"}.
    Bounded by `max_children` and `max_depth`; returns [] on any failure."""
    try:
        import win32gui
    except ImportError:
        return []
    if hwnd is None:
        try:
            hwnd = win32gui.GetForegroundWindow()
        except Exception:  # noqa: BLE001
            return []
    if not hwnd:
        return []
    out: list = []

    def visit(parent, depth):
        if len(out) >= max_children or depth > max_depth:
            return
        children = []

        def _cb(child, _lparam):
            children.append(child)
            return True

        try:
            win32gui.EnumChildWindows(parent, _cb, 0)
        except Exception:  # noqa: BLE001
            return
        for child in children:
            if len(out) >= max_children:
                return
            try:
                if not win32gui.IsWindowVisible(child):
                    continue
            except Exception:  # noqa: BLE001
                continue
            text = _window_text(child)
            cls = _window_class(child)
            if text or cls.lower() in _INTERESTING_CLASSES:
                out.append({"text": text, "class": cls,
                            "rect": _window_rect(child),
                            "enabled": _enabled(child)})
            if depth < max_depth:
                visit(child, depth + 1)

    try:
        visit(hwnd, 0)
    except Exception:  # noqa: BLE001
        return out
    return out


def describe(hwnd=None, max_children: int = 40) -> str:
    """One-line-per-control summary for the model prompt, or "" if there
    is nothing usable. Coordinates are physical virtual-screen pixels."""
    lines = []
    for c in list_controls(hwnd, max_children=max_children):
        rect = c["rect"]
        where = f" at {rect}" if rect else ""
        state = "" if c["enabled"] else " (disabled)"
        label = c["text"] or f"<{c['class']}>"
        lines.append(f"- {label}{where}{state}")
    return "\n".join(lines)
