"""Vision model client. Talks to any OpenAI-compatible /chat/completions API
(LM Studio, OpenAI, OpenRouter, ollama, vLLM, ...) with vision support."""

import base64
import io
import json
import re

import requests
from PIL import Image


def _raise_with_body(r):
    """raise_for_status, but append the server's error body so the user
    sees *why* a request was rejected (e.g. model has no vision support,
    context overflow, bad model id) instead of a bare 400."""
    try:
        r.raise_for_status()
    except requests.HTTPError:
        detail = ""
        try:
            body = (r.text or "").strip()
            if body:
                detail = ": " + body[:300]
        except Exception:  # noqa: BLE001
            pass
        raise requests.HTTPError(
            f"{r.status_code} {r.reason}{detail}", response=r) from None


class VisionClient:
    def __init__(self, base_url: str, model: str, api_key: str = "not-needed",
                 max_image_width: int = 1280, timeout: int = 300):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.max_image_width = max_image_width
        self.timeout = timeout

    def list_models(self) -> list[str]:
        r = requests.get(f"{self.base_url}/models",
                         headers=self._headers(), timeout=15)
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"}

    def encode_image(self, img: Image.Image) -> tuple[str, float]:
        """Downscale wide screenshots, return (data_url, scale_factor).
        scale_factor = original_width / sent_width; caller uses it to map
        model-reported coordinates back to real screen pixels."""
        if self.max_image_width and img.width > self.max_image_width:
            scale = img.width / self.max_image_width
            img = img.resize((self.max_image_width,
                              round(img.height / scale)), Image.LANCZOS)
        else:
            scale = 1.0
        buf = io.BytesIO()
        img.save(buf, format="PNG", compress_level=1)
        data = base64.b64encode(buf.getvalue()).decode()
        return f"data:image/png;base64,{data}", scale

    def _payload(self, system, user_text, img):
        data_url, scale = self.encode_image(img)
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "text", "text": user_text},
                {"type": "image_url",
                 "image_url": {"url": data_url}},
            ]},
        ]
        payload = {"model": self.model, "messages": messages,
                   "temperature": 0.2, "max_tokens": 1024}
        return payload, scale

    def chat_vision(self, system: str, user_text: str, img: Image.Image) -> tuple[str, float]:
        payload, scale = self._payload(system, user_text, img)
        r = requests.post(f"{self.base_url}/chat/completions",
                          headers=self._headers(), json=payload,
                          timeout=self.timeout)
        _raise_with_body(r)
        reply = r.json()["choices"][0]["message"]["content"] or ""
        return reply.strip(), scale

    def stream_vision(self, system, user_text, img):
        """Yield (text delta, scale). Never retry after receiving any output."""
        payload, scale = self._payload(system, user_text, img)
        url = f"{self.base_url}/chat/completions"
        with requests.post(url, headers=self._headers(), json={**payload, "stream": True},
                           stream=True, timeout=(5, self.timeout)) as response:
            if response.status_code in (400, 415, 422, 501):
                # Older compatible servers may reject the stream parameter.
                response.close()
                with requests.post(url, headers=self._headers(), json=payload,
                                   timeout=(5, self.timeout)) as fallback:
                    _raise_with_body(fallback)
                    yield fallback.json()["choices"][0]["message"]["content"] or "", scale
                return
            _raise_with_body(response)
            if "application/json" in response.headers.get("Content-Type", ""):
                yield response.json()["choices"][0]["message"]["content"] or "", scale
                return
            for raw in response.iter_lines(chunk_size=1):
                if not raw or raw.startswith((b":", b"event:", b"id:", b"retry:")):
                    continue
                data = raw.removeprefix(b"data:").strip()
                if data == b"[DONE]":
                    return
                event = json.loads(data)
                if "error" in event:
                    raise ValueError("model returned a stream error")
                if not event.get("choices"):
                    continue
                choice = event["choices"][0]
                reason = choice.get("finish_reason")
                if reason and reason != "stop":
                    raise ValueError(f"generation interrupted ({reason})")
                delta = choice.get("delta", choice.get("message", {}))
                if delta.get("content"):
                    yield delta["content"], scale
                finished = reason == "stop" or "message" in choice
                if finished:
                    return
            raise ValueError("incomplete model stream")


def extract_action_json(reply: str) -> dict | None:
    """Pull the first JSON object out of a model reply (tolerates
    markdown fences and chatty text around it)."""
    # Prefer fenced blocks
    for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", reply, re.S):
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
    # Fall back to first balanced-ish {...} span
    start = reply.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(reply)):
            if reply[i] == "{":
                depth += 1
            elif reply[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(reply[start:i + 1])
                    except json.JSONDecodeError:
                        break
        start = reply.find("{", start + 1)
    return None
