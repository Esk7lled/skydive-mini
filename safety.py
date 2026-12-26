"""Safety gate: allow / confirm / deny every command before it runs.

Ported (simplified) from Freefall's `safety/gate.py`. Freefall uses an LLM
decider for risk scoring; this offline version uses the same rule shape:

1. Hard deny: typed text that pipes a fetch into a shell or interpreter
   (`curl x | sh`, `wget -qO- x | python`), or obvious destructive shell
   text (`rm -rf /`, `format c:`, `Remove-Item -Recurse C:\\`).
2. Always confirm: typed text containing a line break (it presses Return
   mid-text, which can send a message); key combos that close or quit an
   app or window (alt+f4, ctrl+w, ctrl+q); shift+delete (permanent delete).
3. Keyword confirm: typed text mentioning sending, deleting, paying,
   buying, checkout, submitting, credentials, passwords, card or SSN data.
4. `confirmations=False` (the user turned confirmations off) turns every
   confirm into allow, EXCEPT credentials, payments and card data, which
   ask every time whatever the setting.

The confirmer is a callable `confirmer(prompt: str) -> bool`; a missing or
timed-out answer counts as "no".
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import commands as cmd_mod

# Typed text that must never run, however it is spelled.
_FETCH = r"\b(?:curl|wget)\b"
_SHELL = r"(?:(?:ba|z|da|k|a|c|tc|mk|ya)?sh|fish|python[0-9.]*|perl|ruby|node|powershell|pwsh)\b"
_PIPE_TO_SHELL = re.compile(_FETCH + r"[^\r\n]*\|\s*" + _SHELL, re.I)
_DESTRUCTIVE = re.compile(
    r"\brm\s+-[rf]{1,2}\s+/(?:\s|$)|\bformat\s+[cC]:|"
    r"\bdel\s+/[fsq]\s+[cC]:\\|\bRemove-Item\b[^\r\n]*-Recurse"
    r"[^\r\n]*\bC:\\\s*$|\bmkfs\b|\bdd\s+if=.*\bof=/dev/", re.I)

# Typed text that asks for a confirmation (keyword rule).
_RISKY_WORDS = re.compile(
    r"\b(send|sending|sent|delete|deleting|remove|erase|pay|payment|paid|"
    r"purchase|buy|checkout|submit|confirm\s+order|place\s+order|"
    r"password|passwd|credential|credentials|login|log\s+in|sign\s+in|"
    r"sign\s+up|cvv|card\s+number|credit\s+card|ssn|social\s+security|"
    r"transfer|wire|donate|subscribe)\b", re.I)
# Always ask, even with confirmations off: credentials and money.
# No trailing \b: credential words match as prefixes too, so "password123"
# still asks even with confirmations off.
_ALWAYS_ASK = re.compile(
    r"\b(password|passwd|credential|cvv|card\s*number|card\s*no|"
    r"credit\s+card|ssn|social\s+security|pay|payment|purchase|checkout|"
    r"transfer|wire|donate|subscribe|sign\s*in|log\s*in)", re.I)

# Key combos that close, quit or permanently delete: always confirm.
_CLOSE_COMBOS = {
    frozenset({"alt", "f4"}),
    frozenset({"ctrl", "w"}),
    frozenset({"ctrl", "q"}),
    frozenset({"shift", "delete"}),
    frozenset({"ctrl", "shift", "delete"}),
}


@dataclass
class Verdict:
    decision: str          # "allow" | "confirm" | "deny"
    reason: str = ""

    @property
    def allowed(self) -> bool:
        return self.decision != "deny"


def _combo_is_risky(keys: str) -> bool:
    parts = {p.strip().lower() for p in keys.split("+") if p.strip()}
    parts |= {"ctrl"} if "control" in parts else set()
    parts |= {"ctrl"} if "cmd" in parts or "win" in parts or "super" in parts \
        else set()
    return frozenset(parts) in _CLOSE_COMBOS


def check_typed_text(text: str, confirmations: bool) -> Verdict:
    if _PIPE_TO_SHELL.search(text) or _DESTRUCTIVE.search(text):
        return Verdict("deny", "typed text looks like a destructive shell command")
    if "\n" in text or "\r" in text:
        return Verdict("confirm", "typed text contains a line break (presses Return mid-text)")
    if _ALWAYS_ASK.search(text):
        return Verdict("confirm", "typed text mentions credentials, payments or sending")
    if _RISKY_WORDS.search(text):
        if confirmations:
            return Verdict("confirm", "typed text mentions a risky action")
        return Verdict("allow", "")
    return Verdict("allow", "")


def check_keys(keys: str, confirmations: bool) -> Verdict:
    if _combo_is_risky(keys or ""):
        return Verdict("confirm", "key combo closes/quits an app or permanently deletes")
    return Verdict("allow", "")


def check_command(c: "cmd_mod.Command", confirmations: bool) -> Verdict:
    """The gate verdict for one parsed command line."""
    v = c.verb
    if v == "type":
        return check_typed_text(str(c.args.get("text", "")), confirmations)
    if v == "press":
        return check_keys(str(c.args.get("keys", "")), confirmations)
    if v in ("hold", "release"):
        return check_keys(str(c.args.get("keys", "")), confirmations)
    return Verdict("allow", "")


def ask(confirmer, prompt: str) -> bool:
    """Run the confirmer; a missing confirmer or an exception counts as no."""
    if confirmer is None:
        return False
    try:
        return bool(confirmer(prompt))
    except Exception:  # noqa: BLE001 - a failed prompt means "no"
        return False

def may_share_files(command):
    """GUI clicks have no trusted semantic label. Treat activation as possible sharing."""
    if command.verb in {"click", "double", "drag", "open", "hold"}:
        return True
    if command.verb == "press":
        return bool(re.search(r"(^|\+)(enter|return|space|tab|insert|v|o|s|f10|apps)$",
                              command.args.get("keys", "").replace(" ", "").lower()))
    if command.verb == "type":
        return bool(re.search(r"[\\/]|\.\w{1,8}\b|attach|upload|share|send|[\r\n]",
                              command.args.get("text", ""), re.I))
    return False
