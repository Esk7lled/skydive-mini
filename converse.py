"""Conversational fast-path: answer greetings and small talk locally.

A spoken "hello" is not a screen task. Sending it to the vision model
makes the model emit `done` (or prose the parser rejects) instead of
answering. `reply_for` handles clearly conversational utterances with a
short, natural reply and returns None for anything that might be a real
task, so those still go through the normal agent loop.

Replies are deliberately short and spoken-friendly. This module never
touches the screen, the model, or any settings.
"""

from __future__ import annotations

import re

_GREETING_RE = re.compile(
    r"^(?:hello|hi|hey|hola|bonjour|hallo|hej|hei|ciao|olá|dzień dobry"
    r"|good (?:morning|afternoon|evening))"
    r"(?:\s+there)?[\s!,.]*$",
    re.IGNORECASE)

_THANKS_RE = re.compile(
    r"^(?:thank(?:s| you| you very much)|thanks a lot|tack|merci|gracias)"
    r"[\s!,.]*$", re.IGNORECASE)

_BYE_RE = re.compile(
    r"^(?:bye|goodbye|see you|good night|later)[\s!,.]*$", re.IGNORECASE)

_ACK_RE = re.compile(r"^(?:ok|okay|alright|sure|yes|yeah|yep)[\s!,.]*$",
                     re.IGNORECASE)

_WHO_RE = re.compile(
    r"^(?:who are you|what are you|what is this|your name\??|who am i talking to\??)"
    r"[\s!,.]*$", re.IGNORECASE)

_HOW_RE = re.compile(
    r"^(?:how are you|how's it going|how is it going|how do you feel)"
    r"[\s!,.]*$", re.IGNORECASE)

_CAPABILITIES_RE = re.compile(
    r"^(?:what can you do|what can skydive do|what do you do|help|what are you able to do)"
    r"[\s!,.]*$", re.IGNORECASE)

_GREETING_REPLIES = (
    "Hello! What can I do for you?",
    "Hi there! Just tell me what you'd like me to do.",
    "Hey! I'm listening — what shall we do?",
)

_CAPABILITIES = (
    "I can control your computer by voice: open apps and websites, "
    "click, type, scroll, and draw. Try 'open Notepad and type hello', "
    "or 'open YouTube and search for something'."
)


def reply_for(text: str):
    """A short reply for a clearly conversational utterance, or None if
    the utterance might be a task (in which case the agent loop handles
    it). Matching is whole-utterance only: 'type hello' is a task, not
    a greeting."""
    t = (text or "").strip()
    if not t:
        return None
    if _GREETING_RE.match(t) or t.lower().rstrip("!,. ") == "hello world":
        return _GREETING_REPLIES[hash(t) % len(_GREETING_REPLIES)]
    if _THANKS_RE.match(t):
        return "You're welcome!"
    if _BYE_RE.match(t):
        return "Goodbye! Just say hello when you need me again."
    if _ACK_RE.match(t):
        return "Okay."
    if _WHO_RE.match(t):
        return ("I'm Skydive Mini, a voice-controlled desktop assistant. "
                "I watch your screen and act on it when you ask.")
    if _HOW_RE.match(t):
        return "I'm doing well, thanks! Ready when you are."
    if _CAPABILITIES_RE.match(t):
        return _CAPABILITIES
    return None
