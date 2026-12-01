"""Minimal client for the local Ollama HTTP API (http://127.0.0.1:11434).

Only talks to the configured local URL. No shell commands, no model downloads: pulling a model
is left to the user (`ollama pull <name>`) because models are multi-GB.
"""
from __future__ import annotations

import json
import logging

import httpx

log = logging.getLogger(__name__)


class OllamaUnavailable(RuntimeError):
    """Ollama isn't running, the model isn't installed, or it timed out."""


class OllamaClient:
    def __init__(self, base_url: str, model: str, timeout: float = 120.0, transport: httpx.BaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._transport = transport  # injectable for tests

    def _client(self, timeout: float | None = None) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=timeout or self.timeout, transport=self._transport)

    def status(self) -> dict:
        try:
            with self._client(timeout=3) as c:
                r = c.get("/api/tags")
                r.raise_for_status()
                models = [m["name"] for m in r.json().get("models", [])]
        except Exception as exc:
            return {"available": False, "error": f"Ollama not reachable at {self.base_url} ({type(exc).__name__})",
                    "models": [], "model": self.model, "model_installed": False}
        return {"available": True, "models": models, "model": self.model,
                "model_installed": self.model in models or f"{self.model}:latest" in models}

    def chat_json(self, messages: list[dict], schema: dict, model: str | None = None) -> dict:
        """Chat with structured output. Returns the parsed JSON object."""
        payload = {"model": model or self.model, "messages": messages, "stream": False, "format": schema,
                   "options": {"temperature": 0.1, "num_ctx": 8192}, "keep_alive": "15m"}
        try:
            with self._client() as c:
                r = c.post("/api/chat", json=payload)
        except httpx.TimeoutException as exc:
            raise OllamaUnavailable("The local model took too long to answer.") from exc
        except httpx.HTTPError as exc:
            raise OllamaUnavailable(f"Ollama not reachable at {self.base_url}.") from exc
        if r.status_code == 404:
            raise OllamaUnavailable(f"Model '{model or self.model}' is not installed. Run: ollama pull {model or self.model}")
        if r.status_code >= 400:
            raise OllamaUnavailable(f"Ollama error {r.status_code}: {r.text[:200]}")
        content = r.json().get("message", {}).get("content", "")
        try:
            data = json.loads(content)
        except json.JSONDecodeError as exc:
            raise OllamaUnavailable("The model returned invalid JSON.") from exc
        if not isinstance(data, dict):
            raise OllamaUnavailable("The model returned an unexpected shape.")
        return data
