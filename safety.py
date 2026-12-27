"""Safety gate: allow / confirm / deny every command before it runs.

Policy (user-facing, keep it simple):

1. Hard deny: typed text that pipes a fetch into a shell or interpreter
   (`curl x | sh`, `wget -qO- x | python`), or obvious destructive shell
   text (`rm -rf /`, `format c:`, `Remove-Item -Recurse C:\\`).
2. Confirm: typed text that looks like sensitive content — a card number
   (Luhn-valid), credentials or payments (password, CVV, credit card,
   SSN, pay/purchase/checkout/transfer...), or sending an email/message
   (an email address together with a send-ish word).
3. Everything else is allowed without asking: moving the mouse, clicking,
   pressing keys (including alt+f4 / ctrl+w), typing ordinary text,
   opening apps, scrolling, dragging. Basic actions never prompt.

The confirmer is a callable `confirmer(prompt: str) -> bool`; a missing or
timed-out answer counts as "no". The `confirmations` parameter is kept
for signature compatibility; sensitive content always asks regardless of
it, and basic actions never ask regardless of it.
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

# Always ask: credentials and money. No trailing \b: credential words
# match as prefixes too, so "password123" still asks.
_ALWAYS_ASK = re.compile(
    r"\b(password|passwd|credential|cvv|card\s*number|card\s*no|"
    r"credit\s+card|ssn|social\s+security|pay|payment|purchase|checkout|"
    r"transfer|wire|donate|subscribe|sign\s*in|log\s*in)", re.I)

# Sending an email/message: an address plus a send-ish word.
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
_SENDISH_RE = re.compile(
    r"\b(send|sending|email|e-mail|mail|message|submit)\b", re.I)

# Candidate card numbers: 13-19 digits, possibly spaced or dashed.
_CARD_CANDIDATE = re.compile(r"\d[\d\s-]{12,22}\d")


@dataclass
class Verdict:
    decision: str          # "allow" | "confirm" | "deny"
    reason: str = ""

    @property
    def allowed(self) -> bool:
        return self.decision != "deny"


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def _has_card_number(text: str) -> bool:
    for candidate in _CARD_CANDIDATE.findall(text or ""):
        digits = re.sub(r"[\s-]", "", candidate)
        if 13 <= len(digits) <= 19 and digits.isdigit() and _luhn_ok(digits):
            return True
    return False


def check_typed_text(text: str, confirmations: bool = True) -> Verdict:
    """Gate for `type` commands. `confirmations` is accepted for
    signature compatibility; sensitive content always asks."""
    if _PIPE_TO_SHELL.search(text) or _DESTRUCTIVE.search(text):
        return Verdict("deny", "typed text looks like a destructive shell command")
    if _has_card_number(text):
        return Verdict("confirm", "typed text contains a card number")
    if _ALWAYS_ASK.search(text):
        return Verdict("confirm", "typed text mentions credentials or payments")
    if _EMAIL_RE.search(text) and _SENDISH_RE.search(text):
        return Verdict("confirm", "typed text looks like sending an email or message")
    return Verdict("allow", "")


def check_command(c: "cmd_mod.Command", confirmations: bool = True) -> Verdict:
    """The gate verdict for one parsed command line. Only `type` can
    confirm or deny; every other verb (mouse, keyboard, open, scroll,
    drag, wait...) is allowed without asking."""
    if c.verb == "type":
        return check_typed_text(str(c.args.get("text", "")), confirmations)
    return Verdict("allow", "")


def ask(confirmer, prompt: str) -> bool:
    """Run the confirmer; a missing confirmer or an exception counts as no."""
    if confirmer is None:
        return False
    try:
        return bool(confirmer(prompt))
    except Exception:  # noqa: BLE001 - a failed prompt means "no"
        return False
