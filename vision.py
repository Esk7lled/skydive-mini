"""Vision model client. Talks to any OpenAI-compatible /chat/completions API
(LM Studio, OpenAI, OpenRouter, ollama, vLLM, ...) with vision support."""

import base64
import io
import json
import re

import requests
from PIL import Image


def _raise_with_body(r, secret=""):
    """raise_for_status, but append the server's error body so the user
    sees *why* a request was rejected (e.g. model has no vision support,
    context overflow, bad model id) instead of a bare 400."""
    try:
        r.raise_for_status()
    except requests.HTTPError:
        detail = ""
        try:
            body = (r.text or "").strip()
            if secret and secret != "not-needed":
                body = ""  # A service could echo a secret in any form.
            if body:
                detail = ": " + body[:300]
        except Exception:  # noqa: BLE001
            pass
        raise requests.HTTPError(
            f"{r.status_code} {r.reason if not secret else 'request failed'}{detail}", response=r) from None


class VisionClient:
    def __init__(self, base_url: str, model: str, api_key: str = "not-needed",
                 max_image_width: int = 1280, timeout: int = 300, api_format="openai"):
        from preferences import endpoint
        self.base_url = endpoint(base_url)
        self.anthropic = api_format == "anthropic"
        self.url = self.base_url + ("/messages" if self.anthropic else "/chat/completions")
        self.model = model
        if api_key and (not api_key.isascii() or not api_key.isprintable() or
                        any(c.isspace() for c in api_key)):
            raise ValueError("Invalid API key format.")
        self.api_key = api_key or "not-needed"
        self.max_image_width = max_image_width
        self.timeout = timeout
        self.http = requests

    def list_models(self) -> list[str]:
        r = self.http.get(f"{self.base_url}/models",
                         headers=self._headers(), allow_redirects=False, timeout=15)
        _raise_with_body(r, self.api_key)
        return [m["id"] for m in r.json().get("data", [])]

    def _headers(self) -> dict:
        if self.anthropic:
            return {"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json"}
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
        if self.anthropic:
            payload["system"] = system
            payload["messages"] = messages[1:]
            messages[1]["content"][1] = {"type": "image", "source": {
                "type": "base64", "media_type": "image/png", "data": data_url.split(",", 1)[1]}}
        return payload, scale

    def _reply(self, response):
        _raise_with_body(response, self.api_key)
        result = response.json()
        if self.anthropic:
            return "".join(block.get("text", "") for block in result["content"])
        return result["choices"][0]["message"]["content"] or ""

    def chat_vision(self, system: str, user_text: str, img: Image.Image) -> tuple[str, float]:
        payload, scale = self._payload(system, user_text, img)
        r = self.http.post(self.url,
                          headers=self._headers(), json=payload, allow_redirects=False,
                          timeout=self.timeout)
        reply = self._reply(r)
        return reply.strip(), scale

    def stream_vision(self, system, user_text, img):
        """Yield (text delta, scale). Never retry after receiving any output."""
        payload, scale = self._payload(system, user_text, img)
        url = self.url
        with self.http.post(url, headers=self._headers(), json={**payload, "stream": True},
                           stream=True, allow_redirects=False, timeout=(5, self.timeout)) as response:
            if response.status_code in (400, 415, 422, 501):
                # Older compatible servers may reject the stream parameter.
                response.close()
                with self.http.post(url, headers=self._headers(), json=payload, allow_redirects=False,
                                   timeout=(5, self.timeout)) as fallback:
                    yield self._reply(fallback), scale
                return
            _raise_with_body(response, self.api_key)
            if "application/json" in response.headers.get("Content-Type", ""):
                yield self._reply(response), scale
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
                if self.anthropic:
                    delta = event.get("delta", {})
                    if delta.get("stop_reason") in ("max_tokens", "refusal"):
                        raise ValueError("generation interrupted")
                    if event.get("type") == "message_stop":
                        return
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        yield delta["text"], scale
                    continue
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
