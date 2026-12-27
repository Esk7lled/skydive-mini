"""Line-command grammar, incremental parser and validation.

Ported (simplified) from Freefall's `commands.py`. One command per line;
a line is executed as soon as it arrives:

    move X Y            click X Y [left|right|middle] [xN]     double X Y
    drag X1 Y1 X2 Y2    scroll X Y DX DY                        type "text"
    press KEY[+KEY]     hold KEY | release KEY                    wait MS
    open "Notepad"      say "short spoken reply"                  note "..."
    point X Y ["label"] (Guide: show, never act)
    detail              (next frame at full resolution)
    crop X1 Y1 X2 Y2    (next frame: that region at full resolution)
    done "summary"      fail "reason"

Coordinates are mapped to the captured screen by agent.py. The parser is lenient with what models
actually write: bullets, numbering, backticks, code fences, commas between
numbers, `click(10, 20)` and smart quotes are accepted. Prose lines that do
not start with a verb are ignored (kept in `prose`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Union

VERBS = {
    "move", "click", "double", "drag", "scroll", "type", "press",
    "hold", "release", "wait", "open", "say", "done", "fail",
    "point", "note", "detail", "crop",
}
VERB_ALIASES = {
    "doubleclick": "double", "double_click": "double", "dblclick": "double",
    "rightclick": "click", "right_click": "click",
    "mouse_move": "move", "hover": "move",
    "key": "press", "hotkey": "press", "keypress": "press",
    "sleep": "wait", "finish": "done", "write": "type",
    "complete": "done", "success": "done", "error": "fail",
}
# Commands that change the outside world (used by safety and guide mode).
MUTATING = {"click", "double", "drag", "type", "press", "hold",
            "release", "scroll", "open"}
# Guide mode shows, it never acts: only these verbs run in guide mode.
# detail/crop only request a better view, so they are observation, not action.
GUIDE_VERBS = {"say", "done", "fail", "note", "wait", "point",
               "detail", "crop"}
STRING_VERBS = {"type", "say", "done", "fail", "note", "open", "point"}
MAX_WAIT_MS = 10_000
MAX_TYPE_CHARS = 2_000
MAX_POINT_CHARS = 200
MAX_OPEN_CHARS = 200
MAX_LABEL_CHARS = 120
# A single model reply should never contain more commands than this. Small
# vision models sometimes degenerate into emitting the same click hundreds
# of times in one reply; the cap keeps the agent responsive instead of
# grinding through hundreds of injected events.
MAX_COMMANDS_PER_RESPONSE = 40

_PREFIX = re.compile(r"^\s*(?:[-*\u2022>]+\s*|\d+[.)]\s+|`+)?")
_NUM = r"-?\d+(?:\.\d+)?"
_SMART = str.maketrans({"\u201c": '"', "\u201d": '"', "\u201e": '"',
                        "\u2018": "'", "\u2019": "'"})


def quote(text: str) -> str:
    """Double-quoted, with the escapes `_unquote` reads."""
    s = (text.replace("\\", "\\\\").replace('"', '\\"')
            .replace("\n", "\\n").replace("\t", "\\t"))
    return f'"{s}"'


@dataclass
class Command:
    verb: str
    args: dict
    raw: str
    index: int = 0

    def summary(self) -> str:
        return self.raw


@dataclass
class Rejected:
    raw: str
    reason: str
    index: int = 0


Parsed = Union[Command, Rejected]


def _unquote(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1]
        out, i = [], 0
        while i < len(s):
            ch = s[i]
            if ch == "\\" and i + 1 < len(s):
                nxt = s[i + 1]
                out.append({"n": "\n", "t": "\t", '"': '"',
                            "'": "'", "\\": "\\"}.get(nxt, "\\" + nxt))
                i += 2
                continue
            out.append(ch)
            i += 1
        return "".join(out)
    return s


def _clean(line: str) -> str:
    s = line.translate(_SMART).strip()
    s = _PREFIX.sub("", s, count=1)
    s = s.rstrip("`").strip()
    # click(10, 20) / click 10,20 -> click 10 20
    s = re.sub(r"^([A-Za-z_]+)\((.*)\)\s*;?$", r"\1 \2", s)
    s = re.sub(r"^([A-Za-z_]+)\s*:\s*", r"\1 ", s)
    return s


def _nums(tokens: list, n: int) -> "list[int] | None":
    if len(tokens) < n:
        return None
    out = []
    for t in tokens[:n]:
        t = t.replace(",", "")
        if not re.fullmatch(_NUM, t):
            return None
        value = float(t)
        if not -(2**31) <= value <= 2**31 - 1:
            return None
        out.append(round(value))
    return out


def _string(tokens: list) -> str:
    """Join the rest of the line, honouring one quoted run."""
    return " ".join(tokens).strip()


def _button(tokens: list) -> "tuple[list, str]":
    """Strip a trailing left|right|middle button word from tokens."""
    if tokens and tokens[-1].lower() in ("left", "right", "middle"):
        return tokens[:-1], tokens[-1].lower()
    return tokens, "left"


def _join_keys(tokens: list) -> str:
    """Join key tokens into a combo string. Handles both 'ctrl+s' (one
    token) and 'ctrl + s' (three tokens, spaced) — the old code took only
    tokens[0], silently dropping '+ shift'."""
    parts = []
    for t in tokens:
        t = t.strip()
        if not t:
            continue
        if t == "+":
            continue  # the separator itself
        parts.append(t)
    return "+".join(parts)


def parse_line(line: str, index: int = 0) -> "Parsed | None":
    """Parse one line into a Command, a Rejected, or None (prose/blank)."""
    s = _clean(line)
    if not s:
        return None
    m = re.match(r"^([A-Za-z_]+)\s*(.*)$", s, re.S)
    if not m:
        return None
    original = m.group(1).lower()
    verb = VERB_ALIASES.get(original, original)
    if verb not in VERBS:
        return None  # prose line: ignored, kept by the caller if it wants
    tail = m.group(2).strip()
    if verb in {"click", "move", "double", "point", "scroll", "drag"}:
        tail = re.sub(r"(?<=\d),\s*(?=-?\d)", " ", tail)
    if original in ("rightclick", "right_click"):
        tail += " right"
    tokens = tail.split()

    try:
        if verb in ("move", "click", "double", "point"):
            return _parse_point(verb, tokens, line, index)
        if verb == "drag":
            nums = _nums(tokens, 4)
            if nums is None:
                return Rejected(line, "drag needs X1 Y1 X2 Y2", index)
            return Command("drag", {"x1": nums[0], "y1": nums[1],
                                    "x2": nums[2], "y2": nums[3]},
                          line, index)
        if verb == "scroll":
            # direction words: "scroll up" / "scroll down" (DY positive = up)
            direction = 0
            toks = list(tokens)
            while toks and toks[0].lower() in ("up", "down"):
                direction = 1 if toks[0].lower() == "up" else -1
                toks = toks[1:]
            nums = _nums(toks, 4)
            if nums is None:
                if toks:
                    return Rejected(line, "scroll needs a direction or X Y DX DY", index)
                # bare "scroll" with no coords: scroll at the pointer
                dy = direction * 3 if direction else -3
                return Command("scroll", {"x": None, "y": None, "dx": 0,
                                          "dy": dy}, line, index)
            return Command("scroll", {"x": nums[0], "y": nums[1],
                                      "dx": nums[2], "dy": nums[3]},
                          line, index)
        if verb == "type":
            text = _unquote(tail) if tail[:1] in ("\"", "'") else tail
            if len(text) > MAX_TYPE_CHARS:
                text = text[:MAX_TYPE_CHARS]
            if not text:
                return Rejected(line, "type with empty text", index)
            return Command("type", {"text": text}, line, index)
        if verb == "press":
            if not tokens:
                return Rejected(line, "press with no key", index)
            return Command("press", {"keys": _join_keys(tokens)}, line, index)
        if verb in ("hold", "release"):
            if not tokens:
                return Rejected(line, f"{verb} with no key", index)
            return Command(verb, {"keys": _join_keys(tokens)}, line, index)
        if verb == "wait":
            if not tokens or not re.fullmatch(_NUM, tokens[0]):
                return Rejected(line, "wait needs milliseconds", index)
            ms = max(0, min(int(float(tokens[0])), MAX_WAIT_MS))
            return Command("wait", {"ms": ms}, line, index)
        if verb == "open":
            name = _unquote(tail) if tail[:1] in ("\"", "'") else tail
            if not name or len(name) > MAX_OPEN_CHARS:
                return Rejected(line, "open needs a name", index)
            return Command("open", {"name": name}, line, index)
        if verb == "detail":
            return Command("detail", {}, line, index)
        if verb == "crop":
            nums = _nums(tokens, 4)
            if nums is None:
                return Rejected(line, "crop needs X1 Y1 X2 Y2", index)
            return Command("crop", {"x1": nums[0], "y1": nums[1],
                                    "x2": nums[2], "y2": nums[3]},
                          line, index)
        if verb in ("say", "note", "done", "fail"):
            text = _unquote(tail) if tail[:1] in ("\"", "'") else tail
            return Command(verb, {"text": text}, line, index)
    except Exception as e:  # noqa: BLE001 - a bad line is feedback, not a crash
        return Rejected(line, f"parse error: {e}", index)
    return Rejected(line, f"unparsed {verb} line", index)


def _parse_point(verb: str, tokens: list, line: str, index: int) -> Parsed:
    nums = _nums(tokens, 2)
    if nums is None:
        return Rejected(line, f"{verb} needs X Y", index)
    args = {"x": nums[0], "y": nums[1], "button": "left", "count": 1}
    rest = tokens[2:]
    if verb == "click":
        rest, button = _button(rest)
        args["button"] = button
        # optional xN repeat
        if rest and re.fullmatch(r"[xX]\d+", rest[-1]):
            args["count"] = min(int(rest[-1][1:]), 20)
            rest = rest[:-1]
    if verb == "point" and rest:
        label = _unquote(" ".join(rest))
        args["label"] = label[:MAX_LABEL_CHARS]
    return Command(verb, args, line, index)


def parse_lines(text: str) -> "tuple[list, list]":
    """Parse a whole model reply: (commands, rejected). Prose lines that do
    not start with a verb are dropped (they are not actions)."""
    commands: list = []
    rejected: list = []
    in_fence = False
    for i, line in enumerate((text or "").splitlines()):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence and not re.match(r"^\s*(move|click|double|drag|scroll|"
                                     r"type|press|hold|release|wait|open|say|"
                                     r"done|fail|point|note|detail|crop|write|key|sleep|"
                                     r"finish|hover|mouse_move|rightclick|"
                                     r"doubleclick|dblclick|complete|success|"
                                     r"error)\b", stripped, re.I):
            continue
        parsed = parse_line(line, index=i)
        if parsed is None:
            continue
        if isinstance(parsed, Command):
            commands.append(parsed)
        else:
            rejected.append(parsed)
    if len(commands) > MAX_COMMANDS_PER_RESPONSE:
        # Degenerate reply (often hundreds of identical clicks): keep the
        # first MAX_COMMANDS_PER_RESPONSE and tell the model why via the
        # rejected list (the agent feeds it back into its history).
        dropped = len(commands) - MAX_COMMANDS_PER_RESPONSE
        commands = commands[:MAX_COMMANDS_PER_RESPONSE]
        rejected.append(Rejected(
            "<reply truncated>",
            f"your reply contained {len(commands) + dropped} commands; "
            f"only the first {MAX_COMMANDS_PER_RESPONSE} were run. "
            "Do not repeat the same command over and over — take a "
            "different approach.", i))
    return commands, rejected
