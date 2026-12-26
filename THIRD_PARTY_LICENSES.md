# Third-party licenses and attribution

## Freefall — MIT License

Parts of this project are derivatives of [Freefall](https://github.com/walidboulanouar/freefall)
v0.3.1 by Freefall contributors. The ported and adapted modules are:

| File here | Derived from Freefall |
|---|---|
| `commands.py` | `src/freefall/commands.py` (line-command grammar, lenient parsing) |
| `typed_text.py` | `src/freefall/typed_text.py` (typed-text scrubbing) |
| `safety.py` | `src/freefall/safety/gate.py` (allow / confirm / deny rules) |
| `instant.py` | `src/freefall/instant.py` (instant command matching) |
| `wininput.py` | `src/freefall/act/interrupt_win.py` (low-level input hooks, "your input wins") |

Freefall's license, reproduced in full as MIT requires:

```
MIT License

Copyright (c) 2026 Freefall contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

The ports are simplified rewrites, not verbatim copies: Freefall's LLM risk
decider, accessibility-element table, macOS client, drawing overlay and
multi-task scheduler are not included.

## Other dependencies

- `pyautogui`, `mss`, `pillow`, `requests`, `keyboard`, `numpy` — see
  `requirements.txt`; each carries its own open-source license.
- `SpeechRecognition` — Apache 2.0.
- `pyttsx3` — Mozilla Public License 2.0.
- `sounddevice` — MIT.
- `PyInstaller` (build-time only) — GPL with PyInstaller bootloader exception;
  the resulting executable may be distributed under its own terms.

## Names and trademarks

This project is **not affiliated with, endorsed by, or connected to** OpenAI,
ChatGPT, or Freefall. All product names, logos and brands are the property of
their respective owners and are used here only to describe what this software
is inspired by.

## Setup and updates

- The country flags come from [FlagCDN](https://flagcdn.com/) by Flagpedia. The alpine header was generated for this project.
- cryptography is distributed under Apache 2.0 or BSD terms. pywin32 provides the Windows credential API.
- Direct model loading uses llama-cpp-python and llama.cpp. Models are separate downloads from the lmstudio-community Qwen3-VL repositories on Hugging Face and remain subject to their respective model licenses.
- The installer was compiled using [Inno Setup](https://jrsoftware.org/isinfo.php).
